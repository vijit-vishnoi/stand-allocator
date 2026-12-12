"""Tests for deterministic seeded dataset generation."""

from __future__ import annotations

from pathlib import Path

from config import DEFAULT_SEED, FLIGHTS_CSV_PATH, STANDS_CSV_PATH
from generate_data import generate_datasets
from loader import load_data


def test_generate_datasets_is_deterministic(tmp_path: Path) -> None:
    stands_a, flights_a = generate_datasets(
        stands_path=tmp_path / "a_stands.csv",
        flights_path=tmp_path / "a_flights.csv",
        seed=DEFAULT_SEED,
    )
    stands_b, flights_b = generate_datasets(
        stands_path=tmp_path / "b_stands.csv",
        flights_path=tmp_path / "b_flights.csv",
        seed=DEFAULT_SEED,
    )

    assert stands_a.read_bytes() == stands_b.read_bytes()
    assert flights_a.read_bytes() == flights_b.read_bytes()


def test_different_seeds_produce_different_flights(tmp_path: Path) -> None:
    _, flights_42 = generate_datasets(
        stands_path=tmp_path / "s1.csv",
        flights_path=tmp_path / "f1.csv",
        seed=42,
    )
    _, flights_99 = generate_datasets(
        stands_path=tmp_path / "s2.csv",
        flights_path=tmp_path / "f2.csv",
        seed=99,
    )

    assert flights_42.read_bytes() != flights_99.read_bytes()


def test_committed_data_matches_default_seed_and_contains_required_stand_mix(tmp_path: Path) -> None:
    stands_gen, flights_gen = generate_datasets(
        stands_path=tmp_path / "stands.csv",
        flights_path=tmp_path / "flights.csv",
        seed=DEFAULT_SEED,
    )
    assert stands_gen.read_bytes() == STANDS_CSV_PATH.read_bytes()
    assert flights_gen.read_bytes() == FLIGHTS_CSV_PATH.read_bytes()

    result = load_data(STANDS_CSV_PATH, FLIGHTS_CSV_PATH)
    stand_types = {s.stand_type.value for s in result.stands}
    stand_sizes = {s.max_size.value for s in result.stands}

    assert stand_types == {"PLB", "REMOTE"}
    assert stand_sizes == {"S", "M", "L"}
    assert len(result.stands) == 9
    assert len(result.flights) >= 30
