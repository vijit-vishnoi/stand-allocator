"""FastAPI HTTP service exposing stand allocations, stand schedules, metrics, and data issues."""

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse

from allocator import allocate_flights, build_stand_schedules
from config import (
    DEFAULT_CONFIG,
    FLIGHTS_CSV_PATH,
    INDEX_HTML_PATH,
    STANDS_CSV_PATH,
    AllocationConfig,
)
from loader import load_data
from metrics import compute_metrics
from models import (
    AllocationsResponse,
    AllocationStatus,
    AppState,
    DataIssuesResponse,
    IssueAction,
    MetricsResponse,
    StandScheduleResponse,
)


def build_app_state(
    stands_path: Path = STANDS_CSV_PATH,
    flights_path: Path = FLIGHTS_CSV_PATH,
    config: AllocationConfig = DEFAULT_CONFIG,
) -> AppState:
    """Load CSV data, allocate flights to stands, and compute operational metrics."""
    loader_result = load_data(stands_path=stands_path, flights_path=flights_path, config=config)
    allocations = allocate_flights(loader_result.stands, loader_result.flights, config=config)
    stand_schedules = build_stand_schedules(loader_result.stands, allocations)
    metrics = compute_metrics(loader_result, allocations, stand_schedules, config=config)

    return AppState(
        stands_by_id={stand.stand_id: stand for stand in loader_result.stands},
        allocations=allocations,
        stand_schedules=stand_schedules,
        metrics=metrics,
        issues=loader_result.issues,
    )


def create_app(
    stands_path: Path = STANDS_CSV_PATH,
    flights_path: Path = FLIGHTS_CSV_PATH,
    config: AllocationConfig = DEFAULT_CONFIG,
) -> FastAPI:
    """Create a configured FastAPI instance with startup lifespan initialization."""

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        application.state.allocator_state = build_app_state(
            stands_path=stands_path,
            flights_path=flights_path,
            config=config,
        )
        yield

    application = FastAPI(
        title="Airport Stand Allocator API",
        description="Deterministic stand allocation, validation auditing, and operational metrics.",
        version="0.1.0",
        lifespan=lifespan,
    )

    def get_state(request: Request) -> AppState:
        state: AppState | None = getattr(request.app.state, "allocator_state", None)
        if state is None:
            state = build_app_state(
                stands_path=stands_path,
                flights_path=flights_path,
                config=config,
            )
            request.app.state.allocator_state = state
        return state

    @application.get("/", include_in_schema=False)
    def serve_dashboard() -> FileResponse:
        if not INDEX_HTML_PATH.is_file():
            raise HTTPException(status_code=404, detail="Dashboard UI not found")
        return FileResponse(INDEX_HTML_PATH, media_type="text/html")

    @application.get("/allocations", response_model=AllocationsResponse)
    def get_allocations(
        state: Annotated[AppState, Depends(get_state)],
        status: Annotated[
            AllocationStatus | None,
            Query(
                description=(
                    "Optional filter ('assigned' or 'unassigned'); "
                    "summary counts always reflect the full valid schedule."
                )
            ),
        ] = None,
    ) -> AllocationsResponse:
        total_flights = len(state.allocations)
        assigned_count = sum(1 for a in state.allocations if a.status == AllocationStatus.ASSIGNED)
        unassigned_count = total_flights - assigned_count
        filtered = (
            [a for a in state.allocations if a.status == status]
            if status is not None
            else state.allocations
        )
        return AllocationsResponse(
            total_flights=total_flights,
            assigned_count=assigned_count,
            unassigned_count=unassigned_count,
            allocations=filtered,
        )

    @application.get("/stands/{stand_id}", response_model=StandScheduleResponse)
    def get_stand_schedule(
        stand_id: str,
        state: Annotated[AppState, Depends(get_state)],
    ) -> StandScheduleResponse:
        normalized_id = stand_id.strip().upper()
        stand = state.stands_by_id.get(normalized_id)
        if stand is None:
            raise HTTPException(status_code=404, detail=f"Stand '{stand_id}' not found")

        flights = state.stand_schedules.get(normalized_id, [])
        return StandScheduleResponse(
            stand=stand,
            assigned_count=len(flights),
            flights=flights,
        )

    @application.get("/metrics", response_model=MetricsResponse)
    def get_metrics(state: Annotated[AppState, Depends(get_state)]) -> MetricsResponse:
        return state.metrics

    @application.get("/data-issues", response_model=DataIssuesResponse)
    def get_data_issues(state: Annotated[AppState, Depends(get_state)]) -> DataIssuesResponse:
        dropped_count = sum(1 for i in state.issues if i.action == IssueAction.DROPPED)
        fixed_count = sum(1 for i in state.issues if i.action == IssueAction.FIXED)
        return DataIssuesResponse(
            total_issues=len(state.issues),
            dropped_count=dropped_count,
            fixed_count=fixed_count,
            issues=state.issues,
        )

    return application


app = create_app()
