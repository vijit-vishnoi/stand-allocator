"""Shared fixtures and builders for the stand-allocator test suite."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from config import PLANNING_DATE
from models import AircraftSize, Flight, Stand, StandType


def utc_dt(hour: int, minute: int = 0) -> datetime:
    """Create a UTC datetime on the default planning date."""
    return datetime(
        PLANNING_DATE.year,
        PLANNING_DATE.month,
        PLANNING_DATE.day,
        hour,
        minute,
        0,
        tzinfo=timezone.utc,
    )


def make_stand(
    stand_id: str,
    stand_type: StandType = StandType.PLB,
    max_size: AircraftSize = AircraftSize.M,
) -> Stand:
    """Build a Stand model for unit tests."""
    return Stand(stand_id=stand_id, stand_type=stand_type, max_size=max_size)


def make_flight(
    flight_id: str,
    size: AircraftSize,
    arr_hm: tuple[int, int],
    dep_hm: tuple[int, int],
) -> Flight:
    """Build a Flight model on the planning date from (hour, minute) tuples."""
    return Flight(
        flight_id=flight_id,
        aircraft_size=size,
        arrival_time=utc_dt(*arr_hm),
        departure_time=utc_dt(*dep_hm),
    )


def write_text_csv(path: Path, content: str) -> Path:
    """Write raw CSV content to a temporary path with UTF-8 encoding."""
    path.write_text(content.strip() + "\n", encoding="utf-8")
    return path
