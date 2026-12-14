"""Tests for KPI metric definitions, formulas, and edge cases."""

from __future__ import annotations

from allocator import allocate_flights, build_stand_schedules
from config import DEFAULT_CONFIG, AllocationConfig
from metrics import compute_metrics, compute_peak_concurrent_demand
from models import AircraftSize, DataIssue, IssueAction, LoaderResult, StandType
from tests.conftest import make_flight, make_stand, utc_dt


def test_hand_calculated_metrics_and_back_to_back_sweep_line() -> None:
    stands = [
        make_stand("P1", StandType.PLB, AircraftSize.M),
        make_stand("R1", StandType.REMOTE, AircraftSize.M),
    ]
    # F1 (07:00-08:00, 60m) -> P1
    # F2 (08:15-09:15, 60m) -> P1 (15m gap after F1)
    # F3 (08:00-09:00, 60m) -> R1 (back-to-back with F1 at 08:00 -> concurrency only 2 during 08:15-09:00!)
    # F4 (08:20-08:50, 30m) -> unassigned (both stands busy)
    flights = [
        make_flight("F1", AircraftSize.M, (7, 0), (8, 0)),
        make_flight("F2", AircraftSize.M, (8, 15), (9, 15)),
        make_flight("F3", AircraftSize.M, (8, 0), (9, 0)),
        make_flight("F4", AircraftSize.S, (8, 20), (8, 50)),
    ]
    issues = [
        DataIssue(
            source_file="flights.csv",
            row_number=6,
            raw_row={"flight_id": "BAD"},
            action=IssueAction.DROPPED,
            reason="invalid aircraft_size 'XL'",
        )
    ]
    loader_result = LoaderResult(
        stands=stands,
        flights=flights,
        issues=issues,
        total_stand_rows=2,
        total_flight_rows=5,
    )

    allocs = allocate_flights(stands, flights, DEFAULT_CONFIG)
    schedules = build_stand_schedules(stands, allocs)
    metrics = compute_metrics(loader_result, allocs, schedules, DEFAULT_CONFIG)

    assert metrics.assignment_rate == 0.75  # 3 / 4
    assert metrics.plb_share == round(2 / 3, 4)  # P1 has F1 & F2; R1 has F3
    assert metrics.data_rejection_rate == 0.2  # 1 / 5
    assert metrics.overall_data_rejection_rate == round(1 / 7, 4)
    assert metrics.overall_occupancy_rate == 0.25  # (120 + 60) / (2 * 360)
    assert metrics.peak_concurrent_demand == 3  # F2, F3, F4 all on ground during 08:20-08:50
    assert metrics.peak_demand_window_start == utc_dt(8, 20)
    assert metrics.peak_demand_window_end == utc_dt(8, 50)
    assert metrics.min_turnaround_gap_minutes == 15.0
    assert metrics.average_turnaround_gap_minutes == 15.0
    assert metrics.plb_estimated_passengers == 320
    assert metrics.remote_estimated_passengers == 160
    assert metrics.total_assigned_estimated_passengers == 480
    assert metrics.plb_passenger_share == round(320 / 480, 4)
    assert metrics.remote_passenger_share == round(160 / 480, 4)
    assert metrics.plb_occupied_minutes == 120.0
    assert metrics.plb_window_capacity_minutes == 360.0
    assert metrics.plb_occupancy_rate == round(120 / 360, 4)
    assert metrics.remote_occupancy_rate == round(60 / 360, 4)
    assert metrics.pax_estimation_assumptions == {"S": 80, "M": 160, "L": 300}

    occ_by_stand = {item.stand_id: item for item in metrics.per_stand_occupancy}
    assert occ_by_stand["P1"].occupied_minutes == 120.0
    assert occ_by_stand["P1"].occupancy_rate == round(120 / 360, 4)
    assert occ_by_stand["R1"].occupied_minutes == 60.0
    assert occ_by_stand["R1"].occupancy_rate == round(60 / 360, 4)


def test_sweep_line_treats_exact_handoff_as_non_concurrent() -> None:
    flights = [
        make_flight("F1", AircraftSize.S, (7, 0), (8, 0)),
        make_flight("F2", AircraftSize.S, (8, 0), (9, 0)),
    ]
    peak, start, end = compute_peak_concurrent_demand(flights, DEFAULT_CONFIG)
    assert peak == 1
    assert start == utc_dt(7, 0)
    assert end == utc_dt(8, 0)


def test_empty_schedule_metrics_are_safe() -> None:
    loader_result = LoaderResult(
        stands=[],
        flights=[],
        issues=[],
        total_stand_rows=0,
        total_flight_rows=0,
    )
    metrics = compute_metrics(loader_result, [], {}, DEFAULT_CONFIG)

    assert metrics.assignment_rate == 0.0
    assert metrics.plb_share == 0.0
    assert metrics.overall_occupancy_rate == 0.0
    assert metrics.data_rejection_rate == 0.0
    assert metrics.peak_concurrent_demand == 0
    assert metrics.peak_demand_window_start is None
    assert metrics.peak_demand_window_end is None
    assert metrics.min_turnaround_gap_minutes is None
    assert metrics.average_turnaround_gap_minutes is None
    assert metrics.plb_estimated_passengers == 0
    assert metrics.remote_estimated_passengers == 0
    assert metrics.total_assigned_estimated_passengers == 0
    assert metrics.plb_passenger_share == 0.0
    assert metrics.remote_passenger_share == 0.0
    assert metrics.plb_occupied_minutes == 0.0
    assert metrics.plb_window_capacity_minutes == 0.0
    assert metrics.plb_occupancy_rate == 0.0
    assert metrics.remote_occupancy_rate == 0.0


def test_custom_passenger_assumptions_are_respected() -> None:
    stands = [
        make_stand("P1", StandType.PLB, AircraftSize.L),
        make_stand("R1", StandType.REMOTE, AircraftSize.S),
    ]
    flights = [
        make_flight("F_L", AircraftSize.L, (7, 0), (8, 15)),
        make_flight("F_S1", AircraftSize.S, (7, 10), (7, 45)),
    ]
    cfg = AllocationConfig(pax_by_size={"S": 50, "M": 100, "L": 250})
    loader_result = LoaderResult(
        stands=stands,
        flights=flights,
        issues=[],
        total_stand_rows=2,
        total_flight_rows=2,
    )
    allocs = allocate_flights(stands, flights, cfg)
    schedules = build_stand_schedules(stands, allocs)
    metrics = compute_metrics(loader_result, allocs, schedules, cfg)

    assert metrics.plb_estimated_passengers == 250
    assert metrics.remote_estimated_passengers == 50
    assert metrics.total_assigned_estimated_passengers == 300
    assert metrics.plb_passenger_share == round(250 / 300, 4)
    assert metrics.remote_passenger_share == round(50 / 300, 4)
    assert metrics.pax_estimation_assumptions == {"S": 50, "M": 100, "L": 250}
