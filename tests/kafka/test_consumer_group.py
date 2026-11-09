"""TC-K03: consumer-group rebalancing as consumers join, leave and crash."""

from __future__ import annotations

import re
import subprocess
import sys
import threading
import time
import uuid

import pytest

from tools.demo_consumer_group import GroupMember

ALL = {0, 1, 2}
GRACEFUL_LIMIT_SEC = 5  # PRD TC-K03: a clean transition takes under 5 seconds
CRASH_LIMIT_SEC = 15  # amendment B10: a crash is noticed after session.timeout.ms (6 s), then one rebalance


def wait_until(condition, limit_sec: float) -> float:
    """Seconds until the condition holds. Fails the test if it never does."""
    started = time.monotonic()
    while not condition():
        if time.monotonic() - started > limit_sec:
            pytest.fail(f"condition not reached within {limit_sec:.0f} s")
        time.sleep(0.02)
    return time.monotonic() - started


@pytest.fixture
def group(scratch_settings):
    """(settings, topic, unique group id, members started so far). Members are always stopped afterwards."""
    topic = scratch_settings.topic_for_event("VEHICLE_TELEMETRY").name
    members: list[GroupMember] = []
    yield scratch_settings, topic, f"test-group-{uuid.uuid4().hex[:8]}", members
    for member in members:
        try:
            member.stop()
        except Exception:
            pass  # cleanup must never hide the real test result


def join(group, name: str) -> GroupMember:
    settings, topic, group_id, members = group
    member = GroupMember(settings, name, topic, group_id, emit=lambda line: None)
    members.append(member)
    member.start()
    return member


def test_tc_k03_scale_from_one_to_three_to_two_consumers(group, capsys):
    c1 = join(group, "c1")
    first = wait_until(lambda: c1.owned == ALL, 15)

    c2, c3 = join(group, "c2"), join(group, "c3")
    one_each = lambda: all(len(m.owned) == 1 for m in (c1, c2, c3)) and c1.owned | c2.owned | c3.owned == ALL
    scale_up = wait_until(one_each, 15)
    assert scale_up < GRACEFUL_LIMIT_SEC

    c3.stop()  # a clean leave, like Ctrl+C
    two_left = lambda: {len(c1.owned), len(c2.owned)} == {1, 2} and c1.owned | c2.owned == ALL
    scale_down = wait_until(two_left, 15)
    assert scale_down < GRACEFUL_LIMIT_SEC
    assert not c1.owned & c2.owned, "a partition must never have two owners"

    with capsys.disabled():
        print(f"\n[TC-K03] 1 consumer owns all in {first:.2f}s; 1->3 consumers in {scale_up:.2f}s; "
              f"3->2 consumers in {scale_down:.2f}s (limit {GRACEFUL_LIMIT_SEC}s)")


def test_tc_k03_cooperative_rebalance_keeps_the_partitions_that_do_not_move(group):
    c1 = join(group, "c1")
    wait_until(lambda: c1.owned == ALL, 15)
    c2 = join(group, "c2")
    wait_until(lambda: c1.owned and c2.owned and c1.owned | c2.owned == ALL, 15)

    revoked = {p for e in c1.events if e.kind == "REVOKED" for p in e.partitions}
    kept = c1.owned
    assert revoked.isdisjoint(kept), "only partitions that move should be revoked, not the ones c1 keeps"
    assert revoked == ALL - kept


def test_tc_k03_a_crashed_consumer_is_replaced_after_the_session_timeout(group, capsys):
    """Kills a separate process outright (no goodbye to the group), which a thread cannot imitate."""
    settings, topic, group_id, _ = group
    survivor = join(group, "survivor")
    wait_until(lambda: survivor.owned == ALL, 15)

    victim = subprocess.Popen(
        [sys.executable, "-m", "tools.demo_consumer_group", "--name", "victim", "--topic", topic, "--group", group_id],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
    )
    owned_by_victim: set[int] = set()

    def read_victim_output():
        for line in victim.stdout:
            match = re.search(r"owns \[([\d, ]*)\]", line)
            if match:
                owned_by_victim.clear()
                owned_by_victim.update(int(n) for n in match.group(1).split(",") if n.strip())

    reader = threading.Thread(target=read_victim_output, daemon=True)
    reader.start()
    try:
        wait_until(lambda: owned_by_victim and survivor.owned and survivor.owned | owned_by_victim == ALL, 30)

        victim.kill()  # TerminateProcess: the group is not told
        crash_recovery = wait_until(lambda: survivor.owned == ALL, CRASH_LIMIT_SEC + 5)
    finally:
        victim.kill()
        victim.wait(10)

    session_sec = settings.demo_consumer.session_timeout_ms / 1000
    with capsys.disabled():
        print(f"\n[TC-K03] crash of one consumer: partitions reassigned after {crash_recovery:.2f}s "
              f"(session timeout {session_sec:.0f}s)")
    assert crash_recovery > 3, "this was meant to be a crash; a clean leave would be much faster"
    assert crash_recovery < CRASH_LIMIT_SEC
