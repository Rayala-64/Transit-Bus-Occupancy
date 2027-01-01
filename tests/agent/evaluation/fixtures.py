"""Small variations of one fixed GTFS and fleet snapshot."""
from tests.agent.test_service import seed_bus
from tests.api.seed import alert, leg_stop_ids, put

A, B = "BMTC_R9_01", "BMTC_R9_02"


def seed_snapshot(db, stops, variant):
    if variant == "empty":
        return
    load_a = {"unknown": None, "healthy": 12, "recovered": 12}.get(variant, 53)
    forecast_a = {"no_forecast": None, "healthy": 20, "tie": 33}.get(variant, 91)
    if variant == "trend":
        for seq, load, seconds in [(16, 22, 360), (17, 34, 480)]:
            seed_bus(db, stops, A, seq, load, seconds=seconds)
    seq_a = {"at_stop": 20, "past": 22}.get(variant, 18)
    seed_bus(db, stops, A, seq_a, load_a, forecast=forecast_a,
             status="AT_STOP" if variant == "at_stop" else "IN_TRANSIT", delay=600)
    if variant != "single":
        direction = int(variant == "reverse")
        leg = leg_stop_ids(db, direction=direction) if direction else stops
        seed_bus(db, leg, B, 10, 20, forecast=None if variant == "no_forecast" else 33,
                 direction=direction, status="COMPLETED" if variant == "completed" else "IN_TRANSIT")
    spacing = {"boundary": (180, 900), "two_bunched": (120, 140)}.get(variant, (120, 960))
    with db.cursor() as cursor:
        if variant == "eta":
            # Use the real geometry of the two stops the buses have just left.
            cursor.execute("""UPDATE vehicle_telemetry t SET latitude = s.stop_lat, longitude = s.stop_lon
                              FROM gtfs_stops s WHERE s.stop_id = t.current_stop_id""")
        for vehicle, headway in zip((A, B), spacing):
            cursor.execute("UPDATE occupancy_state SET headway_sec=%s WHERE vehicle_id=%s", (headway, vehicle))
    if variant in ("alerts", "recovered"):
        put(db, "alerts", [alert(1, 300, vehicle=A, stop_id=stops[16]),
                           alert(2, 240, vehicle="BMTC_R2_03", route="1066",
                                 stop_id=leg_stop_ids(db, "1066")[2])])
    db.commit()
