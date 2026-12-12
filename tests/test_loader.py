"""Tests for CSV ingestion, strict validation, and data-issue tracking."""

from __future__ import annotations

from datetime import timezone
from pathlib import Path

import pytest

from config import FLIGHTS_CSV_PATH, STANDS_CSV_PATH
from loader import load_data, load_flights, load_stands
from models import IssueAction
from tests.conftest import write_text_csv


def test_load_flights_catches_all_bad_row_types_and_preserves_valid_boundaries(tmp_path: Path) -> None:
    csv_path = write_text_csv(
        tmp_path / "flights.csv",
        """
flight_id,aircraft_size,arrival_time,departure_time
FL_START,S,2027-01-15T06:00:00Z,2027-01-15T06:35:00Z
FL_END,M,2027-01-15T11:10:00Z,2027-01-15T12:00:00Z
FL_REV,M,2027-01-15T09:00:00Z,2027-01-15T08:30:00Z
FL_ZERO,S,2027-01-15T08:00:00Z,2027-01-15T08:00:00Z
FL_SIZE,XL,2027-01-15T08:10:00Z,2027-01-15T09:00:00Z
FL_MISSING,M,2027-01-15T08:15:00Z,
FL_NAIVE,L,2027-01-15T08:20:00,2027-01-15T09:30:00Z
FL_BAD_TS,S,not-a-timestamp,2027-01-15T09:30:00Z
FL_START,S,2027-01-15T09:00:00Z,2027-01-15T09:35:00Z
FL_EARLY,S,2027-01-15T05:45:00Z,2027-01-15T06:20:00Z
FL_LATE,M,2027-01-15T11:30:00Z,2027-01-15T12:05:00Z
FL_OFFSET,M,2027-01-15T10:30:00+02:00,2027-01-15T11:15:00+02:00
FL_EXTRA,S,2027-01-15T07:00:00Z,2027-01-15T07:40:00Z,unexpected_col
FL_SHORT,S,2027-01-15T07:00:00Z
        """,
    )

    flights, issues, total_rows = load_flights(csv_path)

    assert total_rows == 14
    assert [f.flight_id for f in flights] == ["FL_START", "FL_END", "FL_OFFSET"]

    offset_flight = flights[2]
    assert offset_flight.arrival_time.tzinfo == timezone.utc
    assert offset_flight.arrival_time.hour == 8
    assert offset_flight.arrival_time.minute == 30

    dropped = [i for i in issues if i.action == IssueAction.DROPPED]
    fixed = [i for i in issues if i.action == IssueAction.FIXED]

    assert len(dropped) == 11
    assert len(fixed) == 1
    assert all(i.reason.strip() for i in issues)

    reasons_text = " | ".join(i.reason for i in dropped)
    assert "before arrival_time" in reasons_text
    assert "zero ground time" in reasons_text
    assert "invalid aircraft_size" in reasons_text
    assert "missing required field 'departure_time'" in reasons_text
    assert "lacks timezone" in reasons_text
    assert "malformed ISO-8601" in reasons_text
    assert "duplicate flight_id 'FL_START'" in reasons_text
    assert "outside planning window" in reasons_text
    assert "unexpected or missing columns" in reasons_text

    extra_issue = next(i for i in dropped if i.raw_row.get("flight_id") == "FL_EXTRA")
    assert "_extra_columns" in extra_issue.raw_row
    assert None not in extra_issue.raw_row


def test_load_stands_validates_bad_rows_and_duplicates(tmp_path: Path) -> None:
    csv_path = write_text_csv(
        tmp_path / "stands.csv",
        """
stand_id,stand_type,max_size
P1,PLB,S
,REMOTE,M
R1,BUS,M
R2,REMOTE,XXL
P1,REMOTE,L
        """,
    )

    stands, issues, total_rows = load_stands(csv_path)

    assert total_rows == 5
    assert [s.stand_id for s in stands] == ["P1"]
    assert len(issues) == 4
    assert all(i.action == IssueAction.DROPPED and i.reason for i in issues)


def test_missing_csv_headers_raise_value_error(tmp_path: Path) -> None:
    bad_path = write_text_csv(
        tmp_path / "bad_headers.csv",
        """
flight_id,aircraft_size,arrival_time
FL001,S,2027-01-15T07:00:00Z
        """,
    )
    with pytest.raises(ValueError, match="missing required columns: departure_time"):
        load_flights(bad_path)


def test_committed_dataset_surfaces_at_least_five_distinct_bad_row_types() -> None:
    result = load_data(STANDS_CSV_PATH, FLIGHTS_CSV_PATH)
    dropped = [i for i in result.issues if i.action == IssueAction.DROPPED]
    fixed = [i for i in result.issues if i.action == IssueAction.FIXED]

    assert len(dropped) >= 5
    assert len(fixed) == 1
    assert all(i.reason.strip() for i in result.issues)
    assert len({i.reason.split("'")[0].strip() for i in dropped}) >= 5
