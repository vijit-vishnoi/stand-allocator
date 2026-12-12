"""Greedy airport stand allocation engine with explicit hard-constraint checks."""

from __future__ import annotations

from datetime import timedelta

from config import DEFAULT_CONFIG, AllocationConfig
from models import (
    AllocationStatus,
    Flight,
    FlightAllocation,
    Stand,
    StandScheduleFlight,
)


def sort_flights_for_allocation(flights: list[Flight]) -> list[Flight]:
    """Order flights by arrival_time ascending, breaking ties by larger aircraft first."""
    return sorted(
        flights,
        key=lambda f: (
            f.arrival_time,
            -f.aircraft_size.rank,
            f.departure_time,
            f.flight_id,
        ),
    )


def _flights_conflict(a: Flight, b: Flight, required_gap: timedelta) -> bool:
    """Return True if two flights overlap or violate the required turnaround buffer."""
    return not (
        a.departure_time + required_gap <= b.arrival_time
        or b.departure_time + required_gap <= a.arrival_time
    )


def _is_stand_eligible(
    stand: Stand,
    flight: Flight,
    assigned: list[Flight],
    buffer_delta: timedelta,
) -> bool:
    """Check size compatibility and non-overlapping buffered occupancy on a stand."""
    if flight.aircraft_size.rank > stand.max_size.rank:
        return False
    return all(not _flights_conflict(existing, flight, buffer_delta) for existing in assigned)


def _tightest_packing_key(flight: Flight, assigned: list[Flight]) -> tuple[int, float]:
    """Score stand packing tightness: prefer already-used stands with smallest adjacent gap."""
    if not assigned:
        return (1, 0.0)

    gaps_seconds: list[float] = []
    predecessors = [f for f in assigned if f.departure_time <= flight.arrival_time]
    successors = [f for f in assigned if f.arrival_time >= flight.departure_time]

    if predecessors:
        nearest_prev = max(predecessors, key=lambda f: f.departure_time)
        gaps_seconds.append((flight.arrival_time - nearest_prev.departure_time).total_seconds())
    if successors:
        nearest_next = min(successors, key=lambda f: f.arrival_time)
        gaps_seconds.append((nearest_next.arrival_time - flight.departure_time).total_seconds())

    return (0, min(gaps_seconds))


def _stand_preference_key(
    stand: Stand,
    flight: Flight,
    assigned: list[Flight],
) -> tuple[int, int, tuple[int, float], str]:
    """Soft-preference ranking: PLB > REMOTE, smallest fitting max_size, tightest packing."""
    return (
        stand.stand_type.priority,
        stand.max_size.rank,
        _tightest_packing_key(flight, assigned),
        stand.stand_id,
    )


def _explain_unassigned_reason(
    stands: list[Stand],
    flight: Flight,
    schedule_by_stand: dict[str, list[Flight]],
    config: AllocationConfig,
) -> str:
    """Return a specific planner-readable reason why no stand could host the flight."""
    size_compatible = [s for s in stands if flight.aircraft_size.rank <= s.max_size.rank]
    if not size_compatible:
        return f"No stand in inventory supports aircraft size '{flight.aircraft_size.value}'"

    stand_ids = ", ".join(s.stand_id for s in size_compatible)
    arr_str = flight.arrival_time.strftime("%H:%MZ")
    dep_str = flight.departure_time.strftime("%H:%MZ")

    # Check if any stand had zero direct overlap and failed solely due to turnaround buffer.
    zero_buffer = timedelta(0)
    blocked_only_by_buffer = any(
        all(not _flights_conflict(existing, flight, zero_buffer) for existing in schedule_by_stand[s.stand_id])
        for s in size_compatible
    )
    if blocked_only_by_buffer:
        return (
            f"All size-compatible stands ({stand_ids}) conflict within the "
            f"{config.buffer_minutes}-minute turnaround buffer around {arr_str}-{dep_str}"
        )

    return f"All size-compatible stands ({stand_ids}) are occupied during {arr_str}-{dep_str}"


def allocate_flights(
    stands: list[Stand],
    flights: list[Flight],
    config: AllocationConfig = DEFAULT_CONFIG,
) -> list[FlightAllocation]:
    """Greedily allocate valid flights to stands while enforcing all hard constraints."""
    schedule_by_stand: dict[str, list[Flight]] = {stand.stand_id: [] for stand in stands}
    allocations: list[FlightAllocation] = []

    for flight in sort_flights_for_allocation(flights):
        eligible = [
            stand
            for stand in stands
            if _is_stand_eligible(
                stand,
                flight,
                schedule_by_stand[stand.stand_id],
                config.buffer_delta,
            )
        ]

        if eligible:
            chosen = min(
                eligible,
                key=lambda s: _stand_preference_key(s, flight, schedule_by_stand[s.stand_id]),
            )
            schedule_by_stand[chosen.stand_id].append(flight)
            allocations.append(
                FlightAllocation(
                    flight_id=flight.flight_id,
                    aircraft_size=flight.aircraft_size,
                    arrival_time=flight.arrival_time,
                    departure_time=flight.departure_time,
                    status=AllocationStatus.ASSIGNED,
                    stand_id=chosen.stand_id,
                    stand_type=chosen.stand_type,
                    reason=None,
                )
            )
        else:
            reason = _explain_unassigned_reason(stands, flight, schedule_by_stand, config)
            allocations.append(
                FlightAllocation(
                    flight_id=flight.flight_id,
                    aircraft_size=flight.aircraft_size,
                    arrival_time=flight.arrival_time,
                    departure_time=flight.departure_time,
                    status=AllocationStatus.UNASSIGNED,
                    stand_id=None,
                    stand_type=None,
                    reason=reason,
                )
            )

    return allocations


def build_stand_schedules(
    stands: list[Stand],
    allocations: list[FlightAllocation],
) -> dict[str, list[StandScheduleFlight]]:
    """Group assigned flights per stand in chronological order with turnaround gaps."""
    grouped: dict[str, list[FlightAllocation]] = {stand.stand_id: [] for stand in stands}
    for alloc in allocations:
        if alloc.status == AllocationStatus.ASSIGNED and alloc.stand_id in grouped:
            grouped[alloc.stand_id].append(alloc)

    schedules: dict[str, list[StandScheduleFlight]] = {}
    for stand_id, items in grouped.items():
        ordered = sorted(items, key=lambda a: (a.arrival_time, a.departure_time, a.flight_id))
        stand_flights: list[StandScheduleFlight] = []
        prev_departure = None
        for item in ordered:
            ground_minutes = round((item.departure_time - item.arrival_time).total_seconds() / 60.0, 2)
            gap_minutes = (
                round((item.arrival_time - prev_departure).total_seconds() / 60.0, 2)
                if prev_departure is not None
                else None
            )
            stand_flights.append(
                StandScheduleFlight(
                    flight_id=item.flight_id,
                    aircraft_size=item.aircraft_size,
                    arrival_time=item.arrival_time,
                    departure_time=item.departure_time,
                    ground_minutes=ground_minutes,
                    gap_from_previous_minutes=gap_minutes,
                )
            )
            prev_departure = item.departure_time
        schedules[stand_id] = stand_flights

    return schedules
