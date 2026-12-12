"""Tests for stand allocation hard constraints, soft preferences, and edge cases."""

from __future__ import annotations

from allocator import allocate_flights, build_stand_schedules
from config import DEFAULT_CONFIG, FLIGHTS_CSV_PATH, STANDS_CSV_PATH, AllocationConfig
from loader import load_data
from models import AircraftSize, AllocationStatus, StandType
from tests.conftest import make_flight, make_stand


def test_buffer_boundary_14_minutes_rejected_15_minutes_accepted() -> None:
    stands = [make_stand("P1", StandType.PLB, AircraftSize.M)]

    # 14-minute gap: 07:00 -> 07:14 must fail on the sole compatible stand.
    flights_14m = [
        make_flight("F1", AircraftSize.S, (6, 20), (7, 0)),
        make_flight("F2", AircraftSize.S, (7, 14), (7, 50)),
    ]
    alloc_14m = allocate_flights(stands, flights_14m, DEFAULT_CONFIG)
    assert alloc_14m[0].status == AllocationStatus.ASSIGNED
    assert alloc_14m[1].status == AllocationStatus.UNASSIGNED
    assert "buffer" in (alloc_14m[1].reason or "").lower()

    # 15-minute gap: 07:00 -> 07:15 must succeed on the same stand.
    flights_15m = [
        make_flight("F1", AircraftSize.S, (6, 20), (7, 0)),
        make_flight("F2", AircraftSize.S, (7, 15), (7, 50)),
    ]
    alloc_15m = allocate_flights(stands, flights_15m, DEFAULT_CONFIG)
    assert [a.status for a in alloc_15m] == [AllocationStatus.ASSIGNED, AllocationStatus.ASSIGNED]
    assert [a.stand_id for a in alloc_15m] == ["P1", "P1"]


def test_custom_buffer_configuration_is_respected() -> None:
    stands = [make_stand("P1", StandType.PLB, AircraftSize.M)]
    cfg = AllocationConfig(buffer_minutes=20)

    flights = [
        make_flight("F1", AircraftSize.S, (6, 20), (7, 0)),
        make_flight("F_19M", AircraftSize.S, (7, 19), (7, 50)),
        make_flight("F_20M", AircraftSize.S, (7, 20), (7, 55)),
    ]
    allocs = {a.flight_id: a for a in allocate_flights(stands, flights, cfg)}

    assert allocs["F1"].status == AllocationStatus.ASSIGNED
    assert allocs["F_19M"].status == AllocationStatus.UNASSIGNED
    assert allocs["F_20M"].status == AllocationStatus.ASSIGNED


def test_size_compatibility_rules() -> None:
    stands = [
        make_stand("P_S", StandType.PLB, AircraftSize.S),
        make_stand("P_M", StandType.PLB, AircraftSize.M),
    ]
    flights = [
        make_flight("F_L", AircraftSize.L, (7, 0), (8, 30)),
        make_flight("F_M", AircraftSize.M, (7, 0), (7, 50)),
        make_flight("F_S1", AircraftSize.S, (7, 0), (7, 40)),
        make_flight("F_S2", AircraftSize.S, (7, 5), (7, 45)),
    ]
    # Add an L stand occupied at 07:00 to confirm S can still use M/L when S stand is busy.
    stands_with_l = [*stands, make_stand("R_L", StandType.REMOTE, AircraftSize.L)]
    flights_with_l = [
        make_flight("F_S1", AircraftSize.S, (7, 0), (7, 40)),
        make_flight("F_S2", AircraftSize.S, (7, 5), (7, 45)),
        make_flight("F_S3", AircraftSize.S, (7, 10), (7, 50)),
    ]
    s_allocs = {a.flight_id: a for a in allocate_flights(stands_with_l, flights_with_l, DEFAULT_CONFIG)}
    assert s_allocs["F_S1"].stand_id == "P_S"
    assert s_allocs["F_S2"].stand_id == "P_M"
    assert s_allocs["F_S3"].stand_id == "R_L"

    # L flight never fits S or M stands.
    no_l_allocs = {a.flight_id: a for a in allocate_flights(stands, flights, DEFAULT_CONFIG)}
    assert no_l_allocs["F_L"].status == AllocationStatus.UNASSIGNED
    assert "does not" in (no_l_allocs["F_L"].reason or "").lower() or "supports" in (no_l_allocs["F_L"].reason or "").lower()
    assert no_l_allocs["F_M"].stand_id == "P_M"


def test_soft_preferences_plb_smallest_size_and_tightest_packing() -> None:
    # 1. Prefer PLB over REMOTE, and smallest fitting max_size within PLB.
    stands = [
        make_stand("R_S", StandType.REMOTE, AircraftSize.S),
        make_stand("P_L", StandType.PLB, AircraftSize.L),
        make_stand("P_S", StandType.PLB, AircraftSize.S),
    ]
    f_small = [make_flight("F1", AircraftSize.S, (7, 0), (7, 35))]
    alloc_small = allocate_flights(stands, f_small, DEFAULT_CONFIG)
    assert alloc_small[0].stand_id == "P_S"

    # 2. Prefer tightest packing (smaller gap on used stand over larger gap or empty stand).
    stands_pack = [
        make_stand("P1", StandType.PLB, AircraftSize.M),
        make_stand("P2", StandType.PLB, AircraftSize.M),
        make_stand("P3", StandType.PLB, AircraftSize.M),
    ]
    flights_pack = [
        make_flight("F_EARLY_P1", AircraftSize.M, (6, 0), (6, 30)),  # lands on P1
        make_flight("F_LATE_P2", AircraftSize.M, (6, 15), (7, 0)),   # overlaps P1, lands on P2
        make_flight("F_NEXT", AircraftSize.M, (7, 20), (8, 0)),      # gap on P2=20m vs P1=50m vs P3=empty
    ]
    alloc_pack = {a.flight_id: a for a in allocate_flights(stands_pack, flights_pack, DEFAULT_CONFIG)}
    assert alloc_pack["F_NEXT"].stand_id == "P2"


def test_arrival_tie_break_prioritizes_larger_aircraft() -> None:
    stands = [make_stand("P_L", StandType.PLB, AircraftSize.L)]
    flights = [
        make_flight("F_S", AircraftSize.S, (7, 0), (7, 35)),
        make_flight("F_L", AircraftSize.L, (7, 0), (8, 20)),
    ]
    allocs = allocate_flights(stands, flights, DEFAULT_CONFIG)
    assert allocs[0].flight_id == "F_L"
    assert allocs[0].status == AllocationStatus.ASSIGNED
    assert allocs[1].flight_id == "F_S"
    assert allocs[1].status == AllocationStatus.UNASSIGNED


def test_greedy_size_upgrade_blocking_example() -> None:
    """Demonstrates how PLB > max_size greedy order lets an M flight starve a later L flight."""
    stands = [
        make_stand("P_L", StandType.PLB, AircraftSize.L),
        make_stand("R_M", StandType.REMOTE, AircraftSize.M),
    ]
    flights = [
        make_flight("F_M", AircraftSize.M, (7, 0), (8, 0)),
        make_flight("F_L", AircraftSize.L, (7, 5), (8, 30)),
    ]
    allocs = {a.flight_id: a for a in allocate_flights(stands, flights, DEFAULT_CONFIG)}
    assert allocs["F_M"].stand_id == "P_L"
    assert allocs["F_L"].status == AllocationStatus.UNASSIGNED


def test_committed_dataset_invariants_never_violated() -> None:
    loaded = load_data(STANDS_CSV_PATH, FLIGHTS_CSV_PATH)
    stands_by_id = {s.stand_id: s for s in loaded.stands}
    allocs = allocate_flights(loaded.stands, loaded.flights, DEFAULT_CONFIG)
    schedules = build_stand_schedules(loaded.stands, allocs)

    assigned = [a for a in allocs if a.status == AllocationStatus.ASSIGNED]
    unassigned = [a for a in allocs if a.status == AllocationStatus.UNASSIGNED]

    assert len(assigned) > 0
    assert len(unassigned) > 0  # Peak contention intentionally triggers real unassigned flights.
    assert all(a.reason for a in unassigned)

    for alloc in assigned:
        assert alloc.stand_id is not None
        stand = stands_by_id[alloc.stand_id]
        assert alloc.aircraft_size.rank <= stand.max_size.rank

    for flights in schedules.values():
        for idx in range(1, len(flights)):
            prev_f = flights[idx - 1]
            curr_f = flights[idx]
            assert prev_f.departure_time <= curr_f.arrival_time
            gap = (curr_f.arrival_time - prev_f.departure_time).total_seconds() / 60.0
            assert gap >= DEFAULT_CONFIG.buffer_minutes
            assert curr_f.gap_from_previous_minutes == round(gap, 2)
