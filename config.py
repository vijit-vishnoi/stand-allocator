"""Centralized configuration, file paths, and allocation rule constants."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
STATIC_DIR = BASE_DIR / "static"
STANDS_CSV_PATH = DATA_DIR / "stands.csv"
FLIGHTS_CSV_PATH = DATA_DIR / "flights.csv"
INDEX_HTML_PATH = STATIC_DIR / "index.html"

PLANNING_DATE = date(2027, 1, 15)
WINDOW_START = datetime(2027, 1, 15, 6, 0, 0, tzinfo=timezone.utc)
WINDOW_END = datetime(2027, 1, 15, 12, 0, 0, tzinfo=timezone.utc)

BUFFER_MINUTES = 15
MIN_GROUND_MINUTES = 1

SIZE_RANK: dict[str, int] = {
    "S": 1,
    "M": 2,
    "L": 3,
}

STAND_TYPE_PRIORITY: dict[str, int] = {
    "PLB": 0,
    "REMOTE": 1,
}

STAND_REQUIRED_COLUMNS: tuple[str, ...] = ("stand_id", "stand_type", "max_size")
FLIGHT_REQUIRED_COLUMNS: tuple[str, ...] = (
    "flight_id",
    "aircraft_size",
    "arrival_time",
    "departure_time",
)

DEFAULT_SEED = 42
GROUND_TIME_RANGES_MINUTES: dict[str, tuple[int, int]] = {
    "S": (30, 45),
    "M": (45, 70),
    "L": (75, 105),
}


@dataclass(frozen=True)
class AllocationConfig:
    """Configurable operational parameters for loading, allocation, and metrics."""

    buffer_minutes: int = BUFFER_MINUTES
    window_start: datetime = WINDOW_START
    window_end: datetime = WINDOW_END
    min_ground_minutes: int = MIN_GROUND_MINUTES

    def __post_init__(self) -> None:
        if self.buffer_minutes < 0:
            raise ValueError("buffer_minutes must be non-negative")
        if self.window_end <= self.window_start:
            raise ValueError("window_end must be strictly after window_start")
        if self.min_ground_minutes < 1:
            raise ValueError("min_ground_minutes must be at least 1")

    @property
    def buffer_delta(self) -> timedelta:
        """Minimum required turnaround gap between consecutive flights on a stand."""
        return timedelta(minutes=self.buffer_minutes)

    @property
    def window_duration_minutes(self) -> float:
        """Total duration of the planning window in minutes."""
        return (self.window_end - self.window_start).total_seconds() / 60.0


DEFAULT_CONFIG = AllocationConfig()
