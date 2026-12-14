"""Pydantic v2 domain models, enums, and API response schemas."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field

from config import SIZE_RANK, STAND_TYPE_PRIORITY


class AircraftSize(str, Enum):
    """Aircraft and stand size categories ordered S < M < L."""

    S = "S"
    M = "M"
    L = "L"

    @property
    def rank(self) -> int:
        """Numeric size rank used for compatibility and sorting."""
        return SIZE_RANK[self.value]


class StandType(str, Enum):
    """Airport stand access type."""

    PLB = "PLB"
    REMOTE = "REMOTE"

    @property
    def priority(self) -> int:
        """Preference priority (lower is more preferred)."""
        return STAND_TYPE_PRIORITY[self.value]


class IssueAction(str, Enum):
    """Action taken when a CSV row fails or requires normalization."""

    DROPPED = "dropped"
    FIXED = "fixed"


class AllocationStatus(str, Enum):
    """Allocation outcome for a valid flight."""

    ASSIGNED = "assigned"
    UNASSIGNED = "unassigned"


class Stand(BaseModel):
    """Normalized airport parking stand."""

    stand_id: str
    stand_type: StandType
    max_size: AircraftSize


class Flight(BaseModel):
    """Validated flight turnaround within the planning window."""

    flight_id: str
    aircraft_size: AircraftSize
    arrival_time: datetime
    departure_time: datetime

    @property
    def ground_minutes(self) -> float:
        """Scheduled on-stand duration in minutes."""
        return (self.departure_time - self.arrival_time).total_seconds() / 60.0


class DataIssue(BaseModel):
    """Audit record for any dropped or normalized input CSV row."""

    source_file: str
    row_number: int = Field(ge=1)
    raw_row: dict[str, Any]
    action: IssueAction
    reason: str = Field(min_length=1)


class LoaderResult(BaseModel):
    """Validated dataset plus row counts and recorded data issues."""

    stands: list[Stand]
    flights: list[Flight]
    issues: list[DataIssue]
    total_stand_rows: int = Field(ge=0)
    total_flight_rows: int = Field(ge=0)
    stands_source: str = "stands.csv"
    flights_source: str = "flights.csv"


class FlightAllocation(BaseModel):
    """Allocation decision for a single valid flight."""

    flight_id: str
    aircraft_size: AircraftSize
    arrival_time: datetime
    departure_time: datetime
    status: AllocationStatus
    stand_id: str | None = None
    stand_type: StandType | None = None
    reason: str | None = None


class AllocationsResponse(BaseModel):
    """Response payload for GET /allocations."""

    total_flights: int = Field(ge=0)
    assigned_count: int = Field(ge=0)
    unassigned_count: int = Field(ge=0)
    allocations: list[FlightAllocation]


class StandScheduleFlight(BaseModel):
    """Flight entry within a stand's chronological schedule."""

    flight_id: str
    aircraft_size: AircraftSize
    arrival_time: datetime
    departure_time: datetime
    ground_minutes: float
    gap_from_previous_minutes: float | None = None


class StandScheduleResponse(BaseModel):
    """Response payload for GET /stands/{stand_id}."""

    stand: Stand
    assigned_count: int = Field(ge=0)
    flights: list[StandScheduleFlight]


class StandOccupancyMetric(BaseModel):
    """Occupancy breakdown for an individual stand."""

    stand_id: str
    stand_type: StandType
    max_size: AircraftSize
    assigned_flights: int = Field(ge=0)
    occupied_minutes: float = Field(ge=0.0)
    window_minutes: float = Field(gt=0.0)
    occupancy_rate: float = Field(ge=0.0, le=1.0)


class MetricsResponse(BaseModel):
    """Response payload for GET /metrics."""

    window_start: datetime
    window_end: datetime
    window_duration_minutes: float = Field(gt=0.0)
    total_valid_stands: int = Field(ge=0)
    total_valid_flights: int = Field(ge=0)
    assigned_flights: int = Field(ge=0)
    unassigned_flights: int = Field(ge=0)
    plb_assigned_flights: int = Field(ge=0)
    remote_assigned_flights: int = Field(ge=0)
    assignment_rate: float = Field(ge=0.0, le=1.0)
    plb_share: float = Field(ge=0.0, le=1.0)
    overall_occupancy_rate: float = Field(ge=0.0, le=1.0)
    total_flight_rows: int = Field(ge=0)
    dropped_flight_rows: int = Field(ge=0)
    fixed_flight_rows: int = Field(ge=0)
    data_rejection_rate: float = Field(ge=0.0, le=1.0)
    total_stand_rows: int = Field(ge=0)
    dropped_stand_rows: int = Field(ge=0)
    fixed_stand_rows: int = Field(ge=0)
    overall_data_rejection_rate: float = Field(ge=0.0, le=1.0)
    peak_concurrent_demand: int = Field(ge=0)
    peak_demand_window_start: datetime | None = None
    peak_demand_window_end: datetime | None = None
    min_turnaround_gap_minutes: float | None = None
    average_turnaround_gap_minutes: float | None = None
    plb_estimated_passengers: int = Field(ge=0)
    remote_estimated_passengers: int = Field(ge=0)
    total_assigned_estimated_passengers: int = Field(ge=0)
    plb_passenger_share: float = Field(ge=0.0, le=1.0)
    remote_passenger_share: float = Field(ge=0.0, le=1.0)
    plb_occupied_minutes: float = Field(ge=0.0)
    plb_window_capacity_minutes: float = Field(ge=0.0)
    plb_occupancy_rate: float = Field(ge=0.0, le=1.0)
    remote_occupancy_rate: float = Field(ge=0.0, le=1.0)
    pax_estimation_assumptions: dict[str, int]
    per_stand_occupancy: list[StandOccupancyMetric]


class DataIssuesResponse(BaseModel):
    """Response payload for GET /data-issues."""

    total_issues: int = Field(ge=0)
    dropped_count: int = Field(ge=0)
    fixed_count: int = Field(ge=0)
    issues: list[DataIssue]


class AppState(BaseModel):
    """In-memory service state computed at startup."""

    stands_by_id: dict[str, Stand]
    allocations: list[FlightAllocation]
    stand_schedules: dict[str, list[StandScheduleFlight]]
    metrics: MetricsResponse
    issues: list[DataIssue]
