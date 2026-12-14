"""Operational KPIs and sweep-line concurrency metrics for stand allocations."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime

from config import DEFAULT_CONFIG, AllocationConfig
from models import (
    AircraftSize,
    AllocationStatus,
    Flight,
    FlightAllocation,
    IssueAction,
    LoaderResult,
    MetricsResponse,
    Stand,
    StandOccupancyMetric,
    StandScheduleFlight,
    StandType,
)


def compute_peak_concurrent_demand(
    flights: list[Flight],
    config: AllocationConfig = DEFAULT_CONFIG,
) -> tuple[int, datetime | None, datetime | None]:
    """Compute peak simultaneous flights on ground via an exact half-open sweep-line.

    Flights are clipped to [window_start, window_end]. Departures are processed at
    timestamp t before arrivals at timestamp t so back-to-back handoffs are not double-counted.
    """
    deltas_by_time: dict[datetime, int] = defaultdict(int)
    for flight in flights:
        clipped_start = max(flight.arrival_time, config.window_start)
        clipped_end = min(flight.departure_time, config.window_end)
        if clipped_end <= clipped_start:
            continue
        deltas_by_time[clipped_start] += 1
        deltas_by_time[clipped_end] -= 1

    if not deltas_by_time:
        return 0, None, None

    timestamps = sorted(deltas_by_time)
    current_demand = 0
    peak_demand = 0
    peak_start: datetime | None = None
    peak_end: datetime | None = None

    for idx, ts in enumerate(timestamps[:-1]):
        current_demand += deltas_by_time[ts]
        next_ts = timestamps[idx + 1]
        if current_demand > peak_demand:
            peak_demand = current_demand
            peak_start = ts
            peak_end = next_ts

    return peak_demand, peak_start, peak_end


def _compute_stand_occupancy(
    stands: list[Stand],
    stand_schedules: dict[str, list[StandScheduleFlight]],
    config: AllocationConfig,
) -> tuple[list[StandOccupancyMetric], float]:
    """Compute physical occupancy rates per stand and overall across the planning window."""
    window_minutes = config.window_duration_minutes
    per_stand: list[StandOccupancyMetric] = []
    total_occupied_minutes = 0.0

    for stand in stands:
        flights = stand_schedules.get(stand.stand_id, [])
        occupied = 0.0
        for flight in flights:
            clipped_start = max(flight.arrival_time, config.window_start)
            clipped_end = min(flight.departure_time, config.window_end)
            if clipped_end > clipped_start:
                occupied += (clipped_end - clipped_start).total_seconds() / 60.0

        occupied_rounded = round(occupied, 2)
        rate = min(1.0, round(occupied / window_minutes, 4)) if window_minutes > 0 else 0.0
        total_occupied_minutes += occupied
        per_stand.append(
            StandOccupancyMetric(
                stand_id=stand.stand_id,
                stand_type=stand.stand_type,
                max_size=stand.max_size,
                assigned_flights=len(flights),
                occupied_minutes=occupied_rounded,
                window_minutes=window_minutes,
                occupancy_rate=rate,
            )
        )

    total_capacity_minutes = len(stands) * window_minutes
    overall_rate = (
        min(1.0, round(total_occupied_minutes / total_capacity_minutes, 4))
        if total_capacity_minutes > 0
        else 0.0
    )
    return per_stand, overall_rate


def _compute_turnaround_gaps(
    stand_schedules: dict[str, list[StandScheduleFlight]],
) -> tuple[float | None, float | None]:
    """Compute min and average turnaround gap across consecutive stand assignments."""
    gaps = [
        flight.gap_from_previous_minutes
        for flights in stand_schedules.values()
        for flight in flights
        if flight.gap_from_previous_minutes is not None
    ]
    if not gaps:
        return None, None
    return round(min(gaps), 2), round(sum(gaps) / len(gaps), 2)


def _compute_stand_type_occupancy(
    per_stand_occupancy: list[StandOccupancyMetric],
    stand_type: StandType,
) -> tuple[float, float, float]:
    """Compute occupied minutes, window capacity minutes, and occupancy rate by stand type."""
    subset = [s for s in per_stand_occupancy if s.stand_type == stand_type]
    occupied = round(sum(s.occupied_minutes for s in subset), 2)
    capacity = round(sum(s.window_minutes for s in subset), 2)
    rate = min(1.0, round(occupied / capacity, 4)) if capacity > 0 else 0.0
    return occupied, capacity, rate


def _compute_passenger_metrics(
    assigned: list[FlightAllocation],
    config: AllocationConfig,
) -> tuple[int, int, int, float, float]:
    """Estimate PLB vs. remote passenger counts and shares from aircraft size tiers."""
    plb_pax = sum(
        config.estimate_passengers(a.aircraft_size.value)
        for a in assigned
        if a.stand_type == StandType.PLB
    )
    remote_pax = sum(
        config.estimate_passengers(a.aircraft_size.value)
        for a in assigned
        if a.stand_type == StandType.REMOTE
    )
    total_pax = plb_pax + remote_pax
    plb_share = round(plb_pax / total_pax, 4) if total_pax > 0 else 0.0
    remote_share = round(remote_pax / total_pax, 4) if total_pax > 0 else 0.0
    return plb_pax, remote_pax, total_pax, plb_share, remote_share


def compute_metrics(
    loader_result: LoaderResult,
    allocations: list[FlightAllocation],
    stand_schedules: dict[str, list[StandScheduleFlight]],
    config: AllocationConfig = DEFAULT_CONFIG,
) -> MetricsResponse:
    """Compute allocation, PLB share, stand occupancy, data rejection, and demand KPIs."""
    total_valid_flights = len(loader_result.flights)
    assigned = [a for a in allocations if a.status == AllocationStatus.ASSIGNED]
    assigned_count = len(assigned)
    unassigned_count = total_valid_flights - assigned_count

    plb_count = sum(1 for a in assigned if a.stand_type == StandType.PLB)
    remote_count = assigned_count - plb_count

    assignment_rate = round(assigned_count / total_valid_flights, 4) if total_valid_flights > 0 else 0.0
    plb_share = round(plb_count / assigned_count, 4) if assigned_count > 0 else 0.0

    dropped_flights = max(0, loader_result.total_flight_rows - total_valid_flights)
    fixed_flights = sum(
        1
        for issue in loader_result.issues
        if issue.source_file == loader_result.flights_source and issue.action == IssueAction.FIXED
    )
    dropped_stands = max(0, loader_result.total_stand_rows - len(loader_result.stands))
    fixed_stands = sum(
        1
        for issue in loader_result.issues
        if issue.source_file == loader_result.stands_source and issue.action == IssueAction.FIXED
    )

    total_flight_rows = loader_result.total_flight_rows
    total_stand_rows = loader_result.total_stand_rows
    total_all_rows = total_flight_rows + total_stand_rows

    data_rejection_rate = (
        round(dropped_flights / total_flight_rows, 4) if total_flight_rows > 0 else 0.0
    )
    overall_rejection_rate = (
        round((dropped_flights + dropped_stands) / total_all_rows, 4) if total_all_rows > 0 else 0.0
    )

    per_stand_occupancy, overall_occupancy_rate = _compute_stand_occupancy(
        loader_result.stands, stand_schedules, config
    )
    plb_occ_min, plb_cap_min, plb_occ_rate = _compute_stand_type_occupancy(
        per_stand_occupancy, StandType.PLB
    )
    _, _, remote_occ_rate = _compute_stand_type_occupancy(
        per_stand_occupancy, StandType.REMOTE
    )
    plb_pax, remote_pax, total_pax, plb_pax_share, remote_pax_share = _compute_passenger_metrics(
        assigned, config
    )
    pax_assumptions = {
        size.value: config.estimate_passengers(size.value) for size in AircraftSize
    }
    peak_demand, peak_start, peak_end = compute_peak_concurrent_demand(loader_result.flights, config)
    min_gap, avg_gap = _compute_turnaround_gaps(stand_schedules)

    return MetricsResponse(
        window_start=config.window_start,
        window_end=config.window_end,
        window_duration_minutes=config.window_duration_minutes,
        total_valid_stands=len(loader_result.stands),
        total_valid_flights=total_valid_flights,
        assigned_flights=assigned_count,
        unassigned_flights=unassigned_count,
        plb_assigned_flights=plb_count,
        remote_assigned_flights=remote_count,
        assignment_rate=assignment_rate,
        plb_share=plb_share,
        overall_occupancy_rate=overall_occupancy_rate,
        total_flight_rows=total_flight_rows,
        dropped_flight_rows=dropped_flights,
        fixed_flight_rows=fixed_flights,
        data_rejection_rate=data_rejection_rate,
        total_stand_rows=total_stand_rows,
        dropped_stand_rows=dropped_stands,
        fixed_stand_rows=fixed_stands,
        overall_data_rejection_rate=overall_rejection_rate,
        peak_concurrent_demand=peak_demand,
        peak_demand_window_start=peak_start,
        peak_demand_window_end=peak_end,
        min_turnaround_gap_minutes=min_gap,
        average_turnaround_gap_minutes=avg_gap,
        plb_estimated_passengers=plb_pax,
        remote_estimated_passengers=remote_pax,
        total_assigned_estimated_passengers=total_pax,
        plb_passenger_share=plb_pax_share,
        remote_passenger_share=remote_pax_share,
        plb_occupied_minutes=plb_occ_min,
        plb_window_capacity_minutes=plb_cap_min,
        plb_occupancy_rate=plb_occ_rate,
        remote_occupancy_rate=remote_occ_rate,
        pax_estimation_assumptions=pax_assumptions,
        per_stand_occupancy=per_stand_occupancy,
    )
