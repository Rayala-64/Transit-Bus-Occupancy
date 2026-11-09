# PHASE 2 PRD: Apache Kafka Architecture & Event-Streaming Pipeline

**Project:** Real-Time Public Transport Occupancy Prediction & Agentic Transit Intelligence  
**Academic Alignment:** `AI372IA` (Stream Processing & Analytics — Units I, IV, V) & *Kafka: The Definitive Guide* (Ch. 1, 3, 4).

> **Legend:** `[Doc]` = Derived from Phase-1 slides & Kafka reference texts | `[Rec]` = Architectural recommendation tailored for a lightweight, demonstrable academic prototype.

---

## 1. Kafka Architecture & Role in the System

Kafka is **not** treated merely as a transient message pipe; it acts as a **distributed, append-only commit log** and durable state backbone `[Doc]`:
1. **Decoupling & Buffering:** The Python Simulator (Producer) writes at its own clock speed without waiting for Spark ML inference or TimescaleDB writes.
2. **Deterministic Replayability:** Disk-based log retention allows Spark Structured Streaming to replay historical bus events after a crash or model update.
3. **Partition-Level Ordering:** Guarantees that state-mutating events (`O(t) = O(t-1) + B - A`) for a specific bus are processed in strict chronological sequence.
4. **KRaft Mode Deployment `[Doc]/[Rec]`:** Runs a single Kafka broker acting as both `broker` and `controller` using Raft consensus (eliminating ZooKeeper memory overhead on student laptops).

```text
[Python Simulator] 
   │  (acks=all, enable.idempotence=true, key=vehicle_id)
   ▼
┌─────────────────────────────────────────────────────────────────────────┐
│                  Apache Kafka Broker (KRaft Mode)                       │
│  Input Topics (3 Partitions):   vehicle-telemetry | passenger-flow      │
│  Output Topics (3 Partitions):  occupancy-state | predictions | alerts  │
└──────────────┬───────────────────────────────────────────┬──────────────┘
               │ (Spark Checkpoint Offsets)                │ (Group: fastapi-ws)
               ▼                                           ▼
[Spark Structured Streaming]                   [FastAPI WebSocket Bridge]
(Dedup, Watermark, State, LightGBM)            (Pushes Live State/Alerts to UI)
```

---

## 2. Topic Configuration Specification

**Are additional topics necessary?** **No `[Rec]`.** The 5 topics from your Phase-1 presentation cover the full lifecycle. Dead-letter or schema-registry topics are omitted to avoid unnecessary operational bloat; invalid payloads are logged and filtered in Spark.

| Topic Name `[Doc]` | Purpose | Producer | Consumer (Group) | Key | Value Format | Partitions | Repl. Factor | Retention Policy `[Rec]` | Ordering Requirement |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `vehicle-telemetry` | Raw GPS, speed, delay | Python Simulator | Spark (`spark-transit- pipeline`) | `vehicle_id` | JSON (`VEHICLE_TELEMETRY`) | `3` | `1` (Local) / `3` (Prod) | `delete` (24 hrs / 500 MB) | Strict per `vehicle_id` |
| `passenger-flow` | Stop boarding & alighting | Python Simulator | Spark (`spark-transit- pipeline`) | `vehicle_id` | JSON (`PASSENGER_FLOW`) | `3` | `1` (Local) / `3` (Prod) | `delete` (24 hrs / 500 MB) | Strict per `vehicle_id` |
| `occupancy-state` | Validated live occupancy | Spark Streaming | FastAPI (`fastapi-live`) | `vehicle_id` | JSON (`OCCUPANCY_STATE`) | `3` | `1` (Local) / `3` (Prod) | `compact,delete` (12 hrs) | Strict per `vehicle_id` |
| `predictions` | LightGBM +5m forecasts | Spark Streaming | FastAPI (`fastapi-live`) | `vehicle_id` | JSON (`OCCUPANCY_PREDICTION`) | `3` | `1` (Local) / `3` (Prod) | `delete` (12 hrs) | Per `vehicle_id` |
| `alerts` | Overcrowding ($\ge 85\%$) | Spark Streaming | FastAPI (`fastapi-live`) | `route_id` | JSON (`TRANSIT_ALERT`) | `3` | `1` (Local) / `3` (Prod) | `delete` (48 hrs) | Per `route_id` |

---

## 3. Partitioning Strategy (`vehicle_id` Evaluation)

* **Why `vehicle_id` is the Optimal Key `[Doc]`:** Occupancy calculation ($O(t) = O(t-1) + B(t) - A(t)$) and lagged feature generation (`lag_1_occupancy`) are strictly **stateful per bus**. Keying by `vehicle_id` ensures all events for `BMTC_R1_01` land in the exact same partition.
* **How Ordering is Preserved `[Doc]`:** Kafka guarantees append-only offset ordering *within* a single partition (not across an entire topic). Since a single `vehicle_id` always maps to one partition, its events are never processed out of sequence by competing consumer threads.
* **Distribution Across Partitions (Murmur2 Hash) `[Doc]`:** Kafka's default partitioner hashes the key bytes:
  $$\text{Partition} = \text{abs}(\text{murmur2}(\text{key\_bytes})) \pmod{N_{\text{partitions}}}$$
  As observed in your **Phase-1 Slide 6 EDA**, hashing 30 `vehicle_id` strings across 3 partitions naturally creates a slightly uneven distribution (e.g., 12 buses on `P0`, 10 on `P1`, 8 on `P2`), which is a great talking point during your viva!
* **Parallel Consumption & Consumer-to-Partition Ratio `[Doc]`:** A partition can be assigned to **at most one consumer instance** within a consumer group. If you have 3 partitions:
  * **1 Consumer:** Reads `P0, P1, P2` sequentially.
  * **3 Consumers:** Each reads 1 partition in parallel (optimal $1:1$ throughput).
  * **$>3$ Consumers:** Extra consumers sit completely idle `[Doc: Kafka Part 2, Fig 4-4]`.
* **What Happens if Partitions Increase Later? `[Doc]`:** Changing $N_{\text{partitions}}$ (e.g., $3 \rightarrow 5$) alters the modulo math $\pmod{N}$. New messages for `BMTC_R1_01` may route to `P4` while historical messages remain on `P1`, **breaking per-vehicle ordering and corrupting stateful lag calculations**. Thus, partition count is fixed at creation.
* **Recommended Partition Count:** **3 Partitions `[Doc]`.** Matches your 3 BMTC routes, supports 30 buses easily, and allows a clean $1 \rightarrow 3$ consumer scaling demo without starving laptop CPU cores.

---

## 4. Producer Design (`simulator/kafka_publisher.py`)

### 4.1 Internal Pipeline Mechanics `[Doc: Kafka Part 2, Fig 3-1]`
1. **`ProducerRecord` Creation:** Wraps `topic`, `key` (`vehicle_id`), `value` (JSON payload), and `timestamp` (`event_timestamp` in epoch ms).
2. **Serialization:** `KeySerializer` encodes `vehicle_id` string to `UTF-8` bytes; `ValueSerializer` converts the validated dictionary to `UTF-8` JSON bytes.
3. **Partitioner:** Computes `murmur2(key)` to select Partition `0`, `1`, or `2`.
4. **Batching & Buffering:** Records accumulate in per-partition memory buffers (`batch.size` / `linger.ms`) and are sent asynchronously by a background I/O thread.
5. **Delivery Callbacks:** Asynchronous `on_delivery(err, msg)` callback logs partition/offset metadata or flags non-retriable exceptions without blocking the simulation loop.

### 4.2 Configuration Trade-offs & Environment Profiles

* **`acks` Trade-offs `[Doc]`:**
  * `acks=0`: Fire-and-forget; highest throughput, zero durability guarantee.
  * `acks=1`: Leader broker writes to disk before replying; fast, but data can be lost if leader crashes before follower replication.
  * `acks=all` (`-1`): Waits for all in-sync replicas (ISRs) to acknowledge; highest durability and required for `enable.idempotence=true`.
* **Idempotence & Ordering (`enable.idempotence=true`) `[Doc]`:** Assigns a Producer ID (`PID`) and monotonically increasing sequence number to every batch. If a network glitch triggers a retry of an already-written batch, the broker detects the duplicate sequence number and discards it—preventing network-level duplicates and preserving batch ordering (with `max.in.flight.requests.per.connection <= 5`).

| Parameter | Local Academic Prototype (1 Broker) | Multi-Broker Production (3+ Brokers) | Technical Justification |
| :--- | :--- | :--- | :--- |
| `bootstrap.servers` | `localhost:9092` | `broker1:9092,broker2:9092,broker3:9092` | Initial cluster discovery endpoints. |
| `client.id` | `bmtc-sim-producer` | `bmtc-telemetry-ingest-prod` | Logical identifier for broker logs/metrics. |
| `acks` | `all` | `all` | Required for idempotent producer semantics. |
| `enable.idempotence` | `True` | `True` | Prevents duplicate writes on network retries. |
| `retries` | `5` (or governed by timeout) | `2147483647` (Infinite within timeout) | Automatically recovers from transient leader elections. |
| `delivery.timeout.ms`| `30000` (30s) | `120000` (120s) | Upper bound on time from `send()` to broker ack. |
| `linger.ms` | `10` | `20` | Waits 10ms to group bus events into efficient batches. |
| `batch.size` | `16384` (16 KB) | `65536` (64 KB) | Memory allocated per partition batch. |
| `compression.type` | `lz4` (or `snappy`) | `lz4` | Low-CPU compression reducing network/disk I/O. |

---

## 5. Consumer Design & Live Demonstration Strategy

### 5.1 How Spark Structured Streaming Consumes Kafka `[Doc]/[Rec]`
* **No Custom Consumer Needed for Core Pipeline:** Spark Structured Streaming natively embeds the Kafka Consumer API. Do **not** write a separate Python `KafkaConsumer` in front of Spark.
* **Offset Management (Spark Checkpoints vs. `_consumer_offsets`):** Standard consumers commit offsets via `enable.auto.commit=true` (timer-based, prone to duplicate/lost records on crash) or manual `commitSync()`. Spark disables `enable.auto.commit` and tracks exact partition offsets inside its **Write-Ahead Log (WAL) checkpoint directory**, committing only after micro-batch state updates succeed.
* **Handling Late & Duplicate Data:** Spark reads `event_timestamp`, applies `.withWatermark("event_timestamp", "2 minutes")`, and runs `.dropDuplicates(["event_id"])` to filter simulator-injected duplicates.

### 5.2 How to Demonstrate Consumer Groups & Rebalancing Easily `[Rec]`
While Spark manages partitions internally across threads, demonstrating Kafka's **Cooperative Sticky Rebalancing** (`P0, P1, P2` shifting across processes) in a viva is clearest using a lightweight 30-line CLI monitor script (`tools/demo_consumer_group.py` with `group.id="spark-occupancy-demo"` and `ConsumerRebalanceListener` printing `on_assign` and `on_revoke` events in real time):

1. **Step 1 (1 Consumer):** Run Terminal 1 $\rightarrow$ Logs show: `Assigned: [P0, P1, P2]`.
2. **Step 2 (Scale to 3 Consumers):** Open Terminals 2 & 3 $\rightarrow$ Rebalance triggers; Terminal 1 keeps `[P0]`, Terminal 2 gets `[P1]`, Terminal 3 gets `[P2]`.
3. **Step 3 (Failure):** Press `Ctrl+C` (or `kill -9`) on Terminal 3 $\rightarrow$ Group coordinator detects stop/heartbeat timeout and reassigns `[P2]` to Terminal 1 or 2.
4. **Step 4 (Recovery):** Restart Terminal 3 $\rightarrow$ Rejoins group, reclaims `[P2]`, and resumes from the last committed offset in `_consumer_offsets`.

---

## 6. Kafka Reliability, Fault Tolerance & Viva Priority Matrix

### 6.1 Critical Distinction for Viva Evaluation `[Doc]`
Examiners frequently ask why you need both Kafka Idempotence and Spark Deduplication. Use this 3-tier explanation:

| Guarantee Tier | Mechanism | What It Protects Against | Scope |
| :--- | :--- | :--- | :--- |
| **1. Producer Idempotence** | Kafka `enable.idempotence=true` (`PID` + Seq #) | Network ack timeouts between Producer and Broker causing the same packet to be written twice. | **Transport Layer** (Producer $\rightarrow$ Kafka) |
| **2. Application Deduplication** | Spark `.dropDuplicates(["event_id"])` + Watermark | Buggy IoT/GPS hardware or our Simulator intentionally sending two distinct packets with the same `event_id`. | **Business Logic Layer** (Inside Spark) |
| **3. End-to-End Exactly-Once** | Spark Checkpoint + TimescaleDB `ON CONFLICT (vehicle_id, event_time) DO UPDATE` | Spark crashing mid-batch and re-processing offsets from the last checkpoint upon restart. | **Pipeline-Wide** (Kafka $\rightarrow$ Spark $\rightarrow$ DB) |

### 6.2 Feature Evaluation & Demo Priority Matrix

| Feature | Problem Solved | How It Works | Viva Priority | How to Showcase in Presentation |
| :--- | :--- | :--- | :--- | :--- |
| **Idempotent Producer & `acks=all`** | Duplicate messages during network retries. | Broker tracks `(PID, SequenceNumber)` per partition and drops duplicate retries. | **COMPULSORY** | **Code Inspection:** Show producer config dict + delivery callback logs (`partition`, `offset`). |
| **Partition Ordering (`vehicle_id`)** | Out-of-order bus updates corrupting $O(t)$ math. | `murmur2(vehicle_id)` routes all events of one bus to the same partition. | **COMPULSORY** | **CLI / Dashboard:** Show partition distribution chart (Slide 6) & ordered offsets per bus. |
| **App-Level Dedup & Watermarks** | Upstream sensor/simulator duplicates & late packets. | Simulator injects 5% duplicate `event_id`s; Spark drops them within a 2-min watermark. | **COMPULSORY** | **Logs / DB Query:** Show simulator counter (`Sent: 105, Unique: 100`) vs. TimescaleDB row count (`100`). |
| **Consumer Group Rebalancing** | Scaling consumption & surviving consumer crashes. | Group Coordinator revokes and reassigns `P0, P1, P2` across active group members. | **COMPULSORY** | **Live Terminal Demo:** Run 1 $\rightarrow$ 3 consumers and stop one live; show `kafka-consumer-groups.sh --describe`. |
| **Spark Crash & Retention Recovery** | Downstream processor failure while buses keep moving. | Kafka retains unread messages on disk; Spark restarts from checkpoint offset. | **COMPULSORY** | **Live Demo:** Stop Spark for 20s while Simulator runs; restart Spark and watch lag drop to `0`. |
| **Consumer Lag Monitoring** | Detecting if stream processing falls behind ingestion. | Compares `Log-End-Offset` vs. `Current-Offset` per partition. | **OPTIONAL (High Value)** | **Backend Command / UI Badge:** Run `kafka-consumer-groups.sh` or expose `/api/kafka/lag` on UI. |
| **Invalid Event Filtering** | Malformed JSON crashing the streaming query. | Spark checks schema (`event_id IS NOT NULL`, valid capacity) and drops/logs bad rows. | **OPTIONAL (Easy)** | **Code Inspection:** Show filter condition in Spark script. |
| **Multi-Broker Replication & `min.insync.replicas`** | Physical broker machine disk/node failure. | Followers replicate leader log; requires $K$ replicas in-sync before `acks=all` succeeds. | **UNNECESSARY (Local Demo)** | **Explain Verbally Only:** Keep `replication.factor=1` locally to save RAM; explain `RF=3, min.insync=2` for production. |
| **Dead-Letter Topic (DLQ)** | Routing poison-pill messages to a separate Kafka topic. | Secondary producer writes failed records to `telemetry-dlq`. | **UNNECESSARY (Overkill)** | **Skip:** Adds extra topic clutter; console warning log in Spark is sufficient. |

---

## 7. Phase 2 Testing & Acceptance Criteria

| Test ID | Test Scenario | Verification Command / Method | Acceptance Criterion |
| :--- | :--- | :--- | :--- |
| **TC-K01** | **KRaft & Topic Init** | `kafka-topics.sh --describe --bootstrap-server localhost:9092` | All 5 topics exist with `PartitionCount: 3`, `ReplicationFactor: 1`, and clean leader assignment (`Leader: 1`). |
| **TC-K02** | **Key Partition Determinism** | Publish 50 events for `BMTC_R1_01` and inspect partition metadata in callback. | 100% of events for `BMTC_R1_01` land on the exact same partition with strictly increasing offsets. |
| **TC-K03** | **Rebalance Lifecycle** | Scale `demo_consumer_group.py` from $1 \rightarrow 3 \rightarrow 2$ instances. | Partition ownership transitions cleanly (`[0,1,2]` $\rightarrow$ `[0],[1],[2]` $\rightarrow$ `[0,2],[1]`) within $<5$ seconds. |
| **TC-K04** | **Retention & Crash Replay** | Stop consumer for 30s (150 new simulator events buffered in Kafka), then restart. | Consumer lag spikes to ~150 while stopped, then drains to `0` upon restart with zero lost events. |
| **TC-K05** | **Spark Readiness (optional script)** | Run `tools/spark_readiness_check.py` (PySpark + `spark-sql-kafka`). | Reads 10 messages from `vehicle-telemetry`; clear PASS/FAIL output. Not part of the core pipeline. |

---

## 8. Approved Amendments (2026-11-08) — THESE OVERRIDE ANY CONFLICTING TEXT ABOVE

| # | Decision |
| :--- | :--- |
| B1 | Python client: **`confluent-kafka`** (supports idempotence). Set `partitioner='murmur2_random'` explicitly, because librdkafka defaults to CRC32. |
| B2 | Consumer group names: Spark = `spark-transit-pipeline`; FastAPI = `fastapi-live`; demo script = `spark-occupancy-demo`. (Fixes the stray space and the `fastapi-ws` / `spark-occupancy` inconsistencies.) |
| B3 | Kafka image: official `apache/kafka`, single-node KRaft, via one `docker-compose.yml`. No Kafka UI initially. |
| B4 | Topic creation by `infra/kafka/create_topics.py`; event schemas follow Phase 1 §5 + Phase 1 §7 amendments (`direction_id`). |
| B5 | Partition spread of the 30 buses is whatever murmur2 gives; the actual split is reported, not assumed (the 12/10/8 example is illustrative only). |
| B6 | Prediction horizon ("next stop" in Master vs "+5m" here) is a Phase 3 decision — deferred. |
| B7 | **Broker (`docker-compose.yml`):** `apache/kafka:4.1.1` (pinned, never `latest`), one node that is both broker and controller. One `PLAINTEXT` listener advertised as `localhost:9092`, because every client runs on the host. `auto.create.topics.enable=false`, so only `create_topics.py` creates topics. Data lives on the named volume `kafka-data` (survives `docker compose down`; `down -v` wipes it). Heap 512 MB. `group.initial.rebalance.delay.ms=0`. |
| B8 | **One config file:** `config/kafka_config.yaml` (validated by `simulator/models/kafka_config.py`) holds the address, producer settings, the 5 topics, group names and demo-consumer settings. `KAFKA_BOOTSTRAP_SERVERS` overrides the address. `create_topics.py`, the publisher and the demos all read it. |
| B9 | **Publisher (`simulator/kafka_publisher.py`):** topic by `event_type`, key = `vehicle_id`, value = the event JSON. Never blocks the simulation unless the local queue is full, in which case it waits for room (back-pressure) instead of dropping. **Fail fast:** a message Kafka permanently refuses, or a fatal client error, makes the next `publish()` raise `PublishError`, and the controller stops with exit code 1. `close()` flushes and raises if anything was lost. Deliberate simulator duplicates are separate `produce()` calls, so Kafka stores them; only Spark removes them. |
| B10 | **TC-K03 timing.** "Under 5 s" applies to a clean leave or join. A crashed consumer is noticed only after `session.timeout.ms`, so that is set to the broker minimum (6000 ms) and the crash criterion is "under 15 s". `heartbeat.interval.ms` is 1000 because a member hears about a rebalance on its next heartbeat and cooperative-sticky needs two rounds. The 2-consumer result is checked as "all 3 partitions covered, no overlap, sizes 2 and 1", not as a fixed `[0,2],[1]` (the PRD example is illustrative). **Measured:** 1 to 3 consumers 2.2 s; 3 to 2 consumers 1.0 s; crash recovery 6.7 s. |
| B11 | **Test markers:** tests needing the broker are marked `kafka` and are **skipped, not passed,** when no broker is reachable. Spark tests are marked `spark`. Tests that publish use throw-away topics (`test-<id>-...`), never the real five. |
| B12 | **Kafka message timestamp (revised 2026-11-09, supersedes PRD 4.1).** The producer sets no custom timestamp, so Kafka records the real send time. The simulated `event_timestamp` stays inside the JSON and Spark uses that. **Why:** Kafka 4.x rejects a message whose timestamp is more than `message.timestamp.after.max.ms` (default 1 hour) ahead of the broker clock. The simulated clock is labelled `Z` but is not real UTC (Phase 1 A16), so a start time of 08:00 while the real UTC time was 06:42 was refused (`INVALID_TIMESTAMP`). Verified: now, now minus 30 days and now plus 30 minutes were accepted; now plus 2 hours and plus 6 hours were refused. Decided with the project owner. |
| B13 | The partition formula is `(murmur2(key) & 0x7fffffff) % N`, not `abs(murmur2(key)) % N` as written in section 3. They agree except for the single hash value -2^31. `simulator/kafka_publisher.py` has a pure-Python `murmur2` (checked against Kafka's own test values, and against the live broker for all 30 buses). **Measured spread of the 30 buses:** partition 0 = 7, partition 1 = 15, partition 2 = 8. |
| B14 | **Windows note:** Git Bash rewrites Linux paths such as `/opt/kafka/bin/...` in `docker compose exec`. Prefix the command with `MSYS_NO_PATHCONV=1`, or use PowerShell. |
| B15 | **TC-K05 status (2026-11-09): NOT PASSED, blocked by the machine, not by Kafka.** PySpark 4.3.0 and Java 17 are installed and the check reaches Spark, but Spark fails to start on this Windows machine: `HADOOP_HOME and hadoop.home.dir are unset` (Spark needs Hadoop's `winutils.exe` to copy the downloaded connector JAR). `tools/spark_readiness_check.py` reports this as `FAIL` with exit code 2 and the test is skipped with that reason. The reading side was not exercised. To close it: install a matching `winutils.exe` and set `HADOOP_HOME`, or run the check inside Docker or WSL. **Phase 3 needs Spark to run on this machine, so this must be solved there.** |
| B16 | **Second Kafka listener for Docker clients (2026-11-09, approved by the project owner for Phase 3 M4).** `docker-compose.yml` now advertises two doors to the same broker: `PLAINTEXT://localhost:9092` (unchanged, for the simulator, tests and demo consumers on the Windows host) and `INTERNAL://kafka:29092` (for containers such as Spark, where "localhost" would mean the container itself). `KAFKA_INTER_BROKER_LISTENER_NAME` is set to `PLAINTEXT`. Topics and data survived the container re-creation (named volume). After the change the Phase 2 Kafka tests were re-run live: 24 passed (TC-K01 to TC-K04 included; partition spread still 7/15/8; consumer lag 0 -> 150 -> 0; crash recovery 6.19 s). The host-side setting in `kafka_config.yaml` is unchanged; a container sets `KAFKA_BOOTSTRAP_SERVERS=kafka:29092`. |
