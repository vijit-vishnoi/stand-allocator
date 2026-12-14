"""End-to-end API tests covering dashboard HTML route, all 4 HTTP endpoints, and error handling."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from api import app, create_app
from tests.conftest import write_text_csv


def test_get_dashboard_returns_html() -> None:
    with TestClient(app) as client:
        resp = client.get("/")
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/html")
        assert "Airport Stand Allocation Console" in resp.text
        assert "kpi-remote-pax" in resp.text
        assert "kpi-plb-usage" in resp.text

        openapi_paths = client.get("/openapi.json").json()["paths"]
        assert "/" not in openapi_paths


def test_get_allocations_and_status_filter_preserve_full_counts() -> None:
    with TestClient(app) as client:
        all_resp = client.get("/allocations")
        assert all_resp.status_code == 200
        all_data = all_resp.json()

        assert all_data["total_flights"] == all_data["assigned_count"] + all_data["unassigned_count"]
        assert all_data["assigned_count"] > 0
        assert all_data["unassigned_count"] > 0
        assert len(all_data["allocations"]) == all_data["total_flights"]

        assigned_resp = client.get("/allocations?status=assigned")
        assert assigned_resp.status_code == 200
        assigned_data = assigned_resp.json()
        assert assigned_data["total_flights"] == all_data["total_flights"]
        assert assigned_data["assigned_count"] == all_data["assigned_count"]
        assert assigned_data["unassigned_count"] == all_data["unassigned_count"]
        assert len(assigned_data["allocations"]) == all_data["assigned_count"]
        assert all(item["status"] == "assigned" and item["stand_id"] for item in assigned_data["allocations"])

        unassigned_resp = client.get("/allocations?status=unassigned")
        assert unassigned_resp.status_code == 200
        unassigned_data = unassigned_resp.json()
        assert unassigned_data["total_flights"] == all_data["total_flights"]
        assert len(unassigned_data["allocations"]) == all_data["unassigned_count"]
        assert all(
            item["status"] == "unassigned" and item["stand_id"] is None and item["reason"]
            for item in unassigned_data["allocations"]
        )


def test_get_stand_schedule_chronological_and_404() -> None:
    with TestClient(app) as client:
        ok_resp = client.get("/stands/p1")
        assert ok_resp.status_code == 200
        payload = ok_resp.json()
        assert payload["stand"]["stand_id"] == "P1"
        flights = payload["flights"]
        assert payload["assigned_count"] == len(flights)

        arrivals = [f["arrival_time"] for f in flights]
        assert arrivals == sorted(arrivals)
        for flight in flights[1:]:
            assert flight["gap_from_previous_minutes"] >= 15.0

        missing_resp = client.get("/stands/NONEXISTENT")
        assert missing_resp.status_code == 404
        assert "not found" in missing_resp.json()["detail"].lower()


def test_get_stand_empty_schedule_returns_200(tmp_path: Path) -> None:
    stands_path = write_text_csv(
        tmp_path / "stands.csv",
        """
stand_id,stand_type,max_size
P1,PLB,S
R9,REMOTE,L
        """,
    )
    flights_path = write_text_csv(
        tmp_path / "flights.csv",
        """
flight_id,aircraft_size,arrival_time,departure_time
FL001,S,2027-01-15T07:00:00Z,2027-01-15T07:30:00Z
        """,
    )

    test_app = create_app(stands_path=stands_path, flights_path=flights_path)
    with TestClient(test_app) as client:
        resp = client.get("/stands/R9")
        assert resp.status_code == 200
        data = resp.json()
        assert data["assigned_count"] == 0
        assert data["flights"] == []


def test_get_metrics_consistency_with_allocations_and_issues() -> None:
    with TestClient(app) as client:
        metrics = client.get("/metrics").json()
        allocations = client.get("/allocations").json()
        issues = client.get("/data-issues").json()

        assert 0.0 <= metrics["assignment_rate"] <= 1.0
        assert 0.0 <= metrics["plb_share"] <= 1.0
        assert 0.0 <= metrics["overall_occupancy_rate"] <= 1.0
        assert 0.0 <= metrics["data_rejection_rate"] <= 1.0
        assert metrics["total_valid_flights"] == allocations["total_flights"]
        assert metrics["assigned_flights"] == allocations["assigned_count"]
        assert metrics["unassigned_flights"] == allocations["unassigned_count"]
        assert metrics["dropped_flight_rows"] + metrics["fixed_flight_rows"] == issues["total_issues"]
        assert metrics["peak_concurrent_demand"] >= 1
        assert len(metrics["per_stand_occupancy"]) == metrics["total_valid_stands"]
        assert (
            metrics["plb_estimated_passengers"] + metrics["remote_estimated_passengers"]
            == metrics["total_assigned_estimated_passengers"]
        )
        assert 0.0 <= metrics["plb_passenger_share"] <= 1.0
        assert 0.0 <= metrics["remote_passenger_share"] <= 1.0
        assert 0.0 <= metrics["plb_occupancy_rate"] <= 1.0
        assert 0.0 <= metrics["remote_occupancy_rate"] <= 1.0
        assert metrics["pax_estimation_assumptions"] == {"S": 80, "M": 160, "L": 300}


def test_get_data_issues_surfaces_bad_rows_and_extra_columns_safely(tmp_path: Path) -> None:
    with TestClient(app) as client:
        resp = client.get("/data-issues")
        assert resp.status_code == 200
        data = resp.json()
        assert data["dropped_count"] >= 5
        assert data["fixed_count"] == 1
        assert data["total_issues"] == len(data["issues"])
        assert all(issue["reason"].strip() for issue in data["issues"])

    stands_path = write_text_csv(
        tmp_path / "stands.csv",
        """
stand_id,stand_type,max_size
P1,PLB,S
        """,
    )
    flights_path = write_text_csv(
        tmp_path / "flights.csv",
        """
flight_id,aircraft_size,arrival_time,departure_time
FL_EXTRA,S,2027-01-15T07:00:00Z,2027-01-15T07:40:00Z,trailing_garbage
        """,
    )
    test_app = create_app(stands_path=stands_path, flights_path=flights_path)
    with TestClient(test_app) as client:
        issues_resp = client.get("/data-issues")
        assert issues_resp.status_code == 200
        issue = issues_resp.json()["issues"][0]
        assert issue["action"] == "dropped"
        assert "_extra_columns" in issue["raw_row"]
