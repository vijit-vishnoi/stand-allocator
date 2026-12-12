"""Deterministic seeded generator for airport stands and morning-peak flight data."""

from __future__ import annotations

import argparse
import csv
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

from config import (
    DEFAULT_SEED,
    FLIGHT_REQUIRED_COLUMNS,
    FLIGHTS_CSV_PATH,
    GROUND_TIME_RANGES_MINUTES,
    STAND_REQUIRED_COLUMNS,
    STANDS_CSV_PATH,
    WINDOW_END,
    WINDOW_START,
)


def _format_utc(dt: datetime) -> str:
    """Format a UTC datetime as ISO-8601 with trailing Z."""
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_stands() -> list[dict[str, str]]:
    """Return the fixed 9-stand inventory with scarce PLB and L-size capacity."""
    return [
        {"stand_id": "P1", "stand_type": "PLB", "max_size": "S"},
        {"stand_id": "P2", "stand_type": "PLB", "max_size": "M"},
        {"stand_id": "P3", "stand_type": "PLB", "max_size": "M"},
        {"stand_id": "P4", "stand_type": "PLB", "max_size": "L"},
        {"stand_id": "R1", "stand_type": "REMOTE", "max_size": "S"},
        {"stand_id": "R2", "stand_type": "REMOTE", "max_size": "S"},
        {"stand_id": "R3", "stand_type": "REMOTE", "max_size": "M"},
        {"stand_id": "R4", "stand_type": "REMOTE", "max_size": "M"},
        {"stand_id": "R5", "stand_type": "REMOTE", "max_size": "L"},
    ]


def _sample_valid_flight(
    rng: random.Random,
    flight_num: int,
    arrival_offset_min: int,
    size: str,
    window_start: datetime,
    window_end: datetime,
) -> dict[str, str]:
    """Build a single valid flight row bounded inside the planning window."""
    arrival = window_start + timedelta(minutes=arrival_offset_min)
    low, high = GROUND_TIME_RANGES_MINUTES[size]
    ground_minutes = rng.randint(low, high)
    departure = min(arrival + timedelta(minutes=ground_minutes), window_end)
    if departure <= arrival:
        arrival = window_end - timedelta(minutes=low)
        departure = window_end
    return {
        "flight_id": f"FL{flight_num:03d}",
        "aircraft_size": size,
        "arrival_time": _format_utc(arrival),
        "departure_time": _format_utc(departure),
    }


def _generate_wave_specs(rng: random.Random) -> list[tuple[int, str]]:
    """Create (arrival_offset_min, aircraft_size) specs across early, peak, and late waves."""
    specs: list[tuple[int, str]] = []

    # Early shoulder (06:00Z - 07:25Z): 8 flights with moderate spacing.
    early_sizes = ["S", "M", "S", "L", "M", "S", "M", "S"]
    for idx, size in enumerate(early_sizes):
        offset = idx * 10 + rng.randint(0, 4)
        specs.append((offset, size))

    # Morning peak (07:30Z - 09:25Z): 18 flights creating PLB overflow and L contention.
    # Includes an explicit same-minute arrival tie (offset 90) and dense L arrivals.
    peak_offsets_and_sizes = [
        (90, "S"),
        (90, "L"),  # Same arrival minute as FL009 to exercise L > S tie-break.
        (96, "M"),
        (102, "M"),
        (108, "L"),
        (114, "S"),
        (120, "M"),
        (124, "L"),
        (128, "M"),
        (134, "S"),
        (140, "M"),
        (145, "L"),
        (152, "S"),
        (158, "M"),
        (165, "M"),
        (172, "S"),
        (182, "M"),
        (195, "S"),
    ]
    for base_offset, size in peak_offsets_and_sizes:
        jitter = 0 if base_offset == 90 else rng.randint(-2, 2)
        specs.append((base_offset + jitter, size))

    # Late shoulder (09:35Z - 11:10Z): 9 UTC-Z flights.
    late_sizes = ["M", "S", "L", "M", "S", "M", "S", "L", "M"]
    for idx, size in enumerate(late_sizes):
        offset = 215 + idx * 11 + rng.randint(0, 3)
        specs.append((offset, size))

    return specs


def _build_injected_issue_rows() -> list[tuple[int, dict[str, str]]]:
    """Return deterministic bad/normalizable rows paired with target insertion indices."""
    plus_two = timezone(timedelta(hours=2))
    offset_arr = datetime(2027, 1, 15, 10, 45, 0, tzinfo=timezone.utc).astimezone(plus_two)
    offset_dep = datetime(2027, 1, 15, 11, 25, 0, tzinfo=timezone.utc).astimezone(plus_two)

    return [
        # 1. Safely fixable: explicit +02:00 offset converted to UTC (10:45Z - 11:25Z).
        (
            35,
            {
                "flight_id": "FL036",
                "aircraft_size": "S",
                "arrival_time": offset_arr.isoformat(),
                "departure_time": offset_dep.isoformat(),
            },
        ),
        # 2. Dropped: departure_time before arrival_time.
        (
            6,
            {
                "flight_id": "FL901",
                "aircraft_size": "M",
                "arrival_time": "2027-01-15T08:40:00Z",
                "departure_time": "2027-01-15T08:05:00Z",
            },
        ),
        # 3. Dropped: zero-minute ground time.
        (
            12,
            {
                "flight_id": "FL902",
                "aircraft_size": "S",
                "arrival_time": "2027-01-15T07:50:00Z",
                "departure_time": "2027-01-15T07:50:00Z",
            },
        ),
        # 4. Dropped: invalid aircraft_size.
        (
            18,
            {
                "flight_id": "FL903",
                "aircraft_size": "XL",
                "arrival_time": "2027-01-15T08:10:00Z",
                "departure_time": "2027-01-15T09:30:00Z",
            },
        ),
        # 5. Dropped: missing timestamp.
        (
            24,
            {
                "flight_id": "FL904",
                "aircraft_size": "M",
                "arrival_time": "2027-01-15T09:05:00Z",
                "departure_time": "",
            },
        ),
        # 6. Dropped: malformed / timezone-naive timestamp.
        (
            29,
            {
                "flight_id": "FL905",
                "aircraft_size": "L",
                "arrival_time": "2027-01-15 09:15",
                "departure_time": "2027-01-15T10:45:00Z",
            },
        ),
        # 7. Dropped: duplicate flight_id.
        (
            33,
            {
                "flight_id": "FL005",
                "aircraft_size": "M",
                "arrival_time": "2027-01-15T10:00:00Z",
                "departure_time": "2027-01-15T10:50:00Z",
            },
        ),
        # 8. Dropped: starts before planning window (06:00Z).
        (
            2,
            {
                "flight_id": "FL906",
                "aircraft_size": "S",
                "arrival_time": "2027-01-15T05:25:00Z",
                "departure_time": "2027-01-15T06:10:00Z",
            },
        ),
        # 9. Dropped: extends past planning window (12:00Z).
        (
            42,
            {
                "flight_id": "FL907",
                "aircraft_size": "M",
                "arrival_time": "2027-01-15T11:25:00Z",
                "departure_time": "2027-01-15T12:20:00Z",
            },
        ),
    ]


def build_flights(
    seed: int = DEFAULT_SEED,
    window_start: datetime = WINDOW_START,
    window_end: datetime = WINDOW_END,
) -> list[dict[str, str]]:
    """Generate 35 UTC-Z flights plus 9 injected issue rows (1 fixable, 8 droppable)."""
    rng = random.Random(seed)
    rows = [
        _sample_valid_flight(rng, idx, offset, size, window_start, window_end)
        for idx, (offset, size) in enumerate(_generate_wave_specs(rng), start=1)
    ]

    for target_idx, row in sorted(_build_injected_issue_rows(), key=lambda item: item[0]):
        bounded_idx = min(target_idx, len(rows))
        rows.insert(bounded_idx, row)

    return rows


def _write_csv(
    path: Path,
    fieldnames: tuple[str, ...],
    rows: list[dict[str, str]],
) -> None:
    """Write CSV rows deterministically with LF line endings."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def generate_datasets(
    stands_path: Path = STANDS_CSV_PATH,
    flights_path: Path = FLIGHTS_CSV_PATH,
    seed: int = DEFAULT_SEED,
) -> tuple[Path, Path]:
    """Generate stands.csv and flights.csv deterministically and return their paths."""
    _write_csv(stands_path, STAND_REQUIRED_COLUMNS, build_stands())
    _write_csv(flights_path, FLIGHT_REQUIRED_COLUMNS, build_flights(seed=seed))
    return stands_path, flights_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate seeded airport stand and flight CSVs.")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="Random seed for flight generation.")
    args = parser.parse_args()
    stands_path, flights_path = generate_datasets(seed=args.seed)
    print(f"Generated {stands_path} and {flights_path} (seed={args.seed}).")


if __name__ == "__main__":
    main()
