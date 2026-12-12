"""CSV ingestion and row-level validation for stands and flights."""

from __future__ import annotations

import csv
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from config import (
    DEFAULT_CONFIG,
    FLIGHT_REQUIRED_COLUMNS,
    FLIGHTS_CSV_PATH,
    STAND_REQUIRED_COLUMNS,
    STANDS_CSV_PATH,
    AllocationConfig,
)
from models import (
    AircraftSize,
    DataIssue,
    Flight,
    IssueAction,
    LoaderResult,
    Stand,
    StandType,
)


def _sanitize_raw_row(raw_row: dict[Any, Any]) -> dict[str, Any]:
    """Convert DictReader's None overflow key into a string key for Pydantic validation."""
    return {
        ("_extra_columns" if key is None else str(key)): value
        for key, value in raw_row.items()
    }


def _validate_headers(fieldnames: list[str] | None, required: tuple[str, ...], source_file: str) -> None:
    """Ensure the CSV header contains all required columns."""
    if fieldnames is None:
        raise ValueError(f"{source_file} is empty or missing a header row")
    missing = [col for col in required if col not in fieldnames]
    if missing:
        raise ValueError(f"{source_file} is missing required columns: {', '.join(missing)}")


def _has_structural_error(raw_row: dict[Any, Any], required: tuple[str, ...]) -> bool:
    """Return True if a row has extra overflow columns or missing column values."""
    return None in raw_row or any(raw_row.get(col) is None for col in required)


def _extract_required_text(
    raw_row: dict[str, Any],
    field_name: str,
    fix_notes: list[str],
    uppercase: bool = False,
) -> tuple[str | None, str | None]:
    """Trim and optionally uppercase a required string field, recording normalization."""
    raw_value = str(raw_row.get(field_name, ""))
    cleaned = raw_value.strip()
    if not cleaned:
        return None, f"missing required field '{field_name}'"

    normalized = cleaned.upper() if uppercase else cleaned
    if normalized != raw_value:
        fix_notes.append(f"normalized '{field_name}' from '{raw_value}' to '{normalized}'")
    return normalized, None


def _parse_iso_utc(
    raw_value: str,
    field_name: str,
    fix_notes: list[str],
) -> tuple[datetime | None, str | None]:
    """Parse an ISO-8601 timestamp with explicit timezone into UTC (Python 3.10+ safe)."""
    cleaned = raw_value.strip()
    if not cleaned:
        return None, f"missing required field '{field_name}'"
    if "T" not in cleaned and "t" not in cleaned:
        return None, f"malformed ISO-8601 UTC timestamp in '{field_name}': '{cleaned}'"

    iso_candidate = f"{cleaned[:-1]}+00:00" if cleaned.endswith(("Z", "z")) else cleaned
    try:
        parsed = datetime.fromisoformat(iso_candidate)
    except ValueError:
        return None, f"malformed ISO-8601 UTC timestamp in '{field_name}': '{cleaned}'"

    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None, f"timestamp in '{field_name}' lacks timezone (expected UTC '...Z'): '{cleaned}'"

    utc_dt = parsed.astimezone(timezone.utc)
    if not cleaned.endswith("Z") or cleaned != raw_value:
        fix_notes.append(
            f"normalized '{field_name}' ('{raw_value}') to UTC '{utc_dt.strftime('%Y-%m-%dT%H:%M:%SZ')}'"
        )
    return utc_dt, None


def _make_issue(
    source_file: str,
    row_number: int,
    raw_row: dict[Any, Any],
    action: IssueAction,
    reason: str,
) -> DataIssue:
    """Create a sanitized DataIssue audit record."""
    return DataIssue(
        source_file=source_file,
        row_number=row_number,
        raw_row=_sanitize_raw_row(raw_row),
        action=action,
        reason=reason,
    )


def load_stands(stands_path: Path = STANDS_CSV_PATH) -> tuple[list[Stand], list[DataIssue], int]:
    """Load and validate stands.csv, returning valid stands, issues, and total data rows."""
    stands: list[Stand] = []
    issues: list[DataIssue] = []
    seen_ids: dict[str, int] = {}
    total_rows = 0
    source_file = stands_path.name

    with stands_path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        _validate_headers(reader.fieldnames, STAND_REQUIRED_COLUMNS, source_file)

        for row_number, raw_row in enumerate(reader, start=2):
            total_rows += 1
            if _has_structural_error(raw_row, STAND_REQUIRED_COLUMNS):
                issues.append(
                    _make_issue(
                        source_file,
                        row_number,
                        raw_row,
                        IssueAction.DROPPED,
                        "malformed CSV row: unexpected or missing columns",
                    )
                )
                continue

            fix_notes: list[str] = []
            stand_id, err = _extract_required_text(raw_row, "stand_id", fix_notes, uppercase=True)
            if err or stand_id is None:
                issues.append(_make_issue(source_file, row_number, raw_row, IssueAction.DROPPED, err or ""))
                continue

            raw_type, err = _extract_required_text(raw_row, "stand_type", fix_notes, uppercase=True)
            if err or raw_type is None:
                issues.append(_make_issue(source_file, row_number, raw_row, IssueAction.DROPPED, err or ""))
                continue

            try:
                stand_type = StandType(raw_type)
            except ValueError:
                issues.append(
                    _make_issue(
                        source_file,
                        row_number,
                        raw_row,
                        IssueAction.DROPPED,
                        f"invalid stand_type '{raw_type}'; expected one of PLB, REMOTE",
                    )
                )
                continue

            raw_size, err = _extract_required_text(raw_row, "max_size", fix_notes, uppercase=True)
            if err or raw_size is None:
                issues.append(_make_issue(source_file, row_number, raw_row, IssueAction.DROPPED, err or ""))
                continue

            try:
                max_size = AircraftSize(raw_size)
            except ValueError:
                issues.append(
                    _make_issue(
                        source_file,
                        row_number,
                        raw_row,
                        IssueAction.DROPPED,
                        f"invalid max_size '{raw_size}'; expected one of S, M, L",
                    )
                )
                continue

            if stand_id in seen_ids:
                issues.append(
                    _make_issue(
                        source_file,
                        row_number,
                        raw_row,
                        IssueAction.DROPPED,
                        f"duplicate stand_id '{stand_id}' (first seen at row {seen_ids[stand_id]})",
                    )
                )
                continue

            seen_ids[stand_id] = row_number
            stands.append(Stand(stand_id=stand_id, stand_type=stand_type, max_size=max_size))
            if fix_notes:
                issues.append(
                    _make_issue(
                        source_file,
                        row_number,
                        raw_row,
                        IssueAction.FIXED,
                        "; ".join(fix_notes),
                    )
                )

    return stands, issues, total_rows


def _validate_flight_row(
    raw_row: dict[Any, Any],
    config: AllocationConfig,
) -> tuple[Flight | None, list[str], str | None]:
    """Validate and normalize a single flight CSV row without duplicate tracking."""
    if _has_structural_error(raw_row, FLIGHT_REQUIRED_COLUMNS):
        return None, [], "malformed CSV row: unexpected or missing columns"

    fix_notes: list[str] = []
    flight_id, err = _extract_required_text(raw_row, "flight_id", fix_notes, uppercase=True)
    if err or flight_id is None:
        return None, fix_notes, err

    raw_size, err = _extract_required_text(raw_row, "aircraft_size", fix_notes, uppercase=True)
    if err or raw_size is None:
        return None, fix_notes, err

    try:
        aircraft_size = AircraftSize(raw_size)
    except ValueError:
        return None, fix_notes, f"invalid aircraft_size '{raw_size}'; expected one of S, M, L"

    arrival_time, err = _parse_iso_utc(str(raw_row["arrival_time"]), "arrival_time", fix_notes)
    if err or arrival_time is None:
        return None, fix_notes, err

    departure_time, err = _parse_iso_utc(str(raw_row["departure_time"]), "departure_time", fix_notes)
    if err or departure_time is None:
        return None, fix_notes, err

    if departure_time < arrival_time:
        return None, fix_notes, "departure_time is before arrival_time"

    ground_seconds = (departure_time - arrival_time).total_seconds()
    if ground_seconds == 0:
        return None, fix_notes, "departure_time equals arrival_time (zero ground time)"
    if ground_seconds < config.min_ground_minutes * 60:
        return (
            None,
            fix_notes,
            f"ground time {ground_seconds / 60:.1f}m is below minimum {config.min_ground_minutes}m",
        )

    if arrival_time < config.window_start or departure_time > config.window_end:
        win_start_str = config.window_start.strftime("%Y-%m-%dT%H:%M:%SZ")
        win_end_str = config.window_end.strftime("%Y-%m-%dT%H:%M:%SZ")
        return (
            None,
            fix_notes,
            f"flight schedule falls outside planning window {win_start_str} to {win_end_str}",
        )

    flight = Flight(
        flight_id=flight_id,
        aircraft_size=aircraft_size,
        arrival_time=arrival_time,
        departure_time=departure_time,
    )
    return flight, fix_notes, None


def load_flights(
    flights_path: Path = FLIGHTS_CSV_PATH,
    config: AllocationConfig = DEFAULT_CONFIG,
) -> tuple[list[Flight], list[DataIssue], int]:
    """Load and validate flights.csv, recording every dropped or fixed row."""
    flights: list[Flight] = []
    issues: list[DataIssue] = []
    seen_ids: dict[str, int] = {}
    total_rows = 0
    source_file = flights_path.name

    with flights_path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        _validate_headers(reader.fieldnames, FLIGHT_REQUIRED_COLUMNS, source_file)

        for row_number, raw_row in enumerate(reader, start=2):
            total_rows += 1
            flight, fix_notes, error_reason = _validate_flight_row(raw_row, config)
            if error_reason or flight is None:
                issues.append(
                    _make_issue(
                        source_file,
                        row_number,
                        raw_row,
                        IssueAction.DROPPED,
                        error_reason or "invalid flight row",
                    )
                )
                continue

            if flight.flight_id in seen_ids:
                issues.append(
                    _make_issue(
                        source_file,
                        row_number,
                        raw_row,
                        IssueAction.DROPPED,
                        f"duplicate flight_id '{flight.flight_id}' (first seen at row {seen_ids[flight.flight_id]})",
                    )
                )
                continue

            seen_ids[flight.flight_id] = row_number
            flights.append(flight)
            if fix_notes:
                issues.append(
                    _make_issue(
                        source_file,
                        row_number,
                        raw_row,
                        IssueAction.FIXED,
                        "; ".join(fix_notes),
                    )
                )

    return flights, issues, total_rows


def load_data(
    stands_path: Path = STANDS_CSV_PATH,
    flights_path: Path = FLIGHTS_CSV_PATH,
    config: AllocationConfig = DEFAULT_CONFIG,
) -> LoaderResult:
    """Load and validate both stands and flights CSV datasets."""
    stands, stand_issues, total_stand_rows = load_stands(stands_path)
    flights, flight_issues, total_flight_rows = load_flights(flights_path, config=config)
    return LoaderResult(
        stands=stands,
        flights=flights,
        issues=[*stand_issues, *flight_issues],
        total_stand_rows=total_stand_rows,
        total_flight_rows=total_flight_rows,
        stands_source=stands_path.name,
        flights_source=flights_path.name,
    )
