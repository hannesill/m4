from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]


def _load_compare():
    spec = importlib.util.spec_from_file_location(
        "benchmark_compare", ROOT / "benchmark/lib/compare.py"
    )
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules["benchmark_compare"] = module
    spec.loader.exec_module(module)
    return module


def _load_evaluate():
    spec = importlib.util.spec_from_file_location(
        "benchmark_evaluate", ROOT / "benchmark/evaluate.py"
    )
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules["benchmark_evaluate"] = module
    spec.loader.exec_module(module)
    return module


def _write_csv(path: Path, rows: list[dict]) -> None:
    pd.DataFrame(rows).to_csv(path, index=False)


def test_compare_penalizes_extra_agent_keys(tmp_path):
    compare = _load_compare()
    truth = tmp_path / "truth.csv"
    agent = tmp_path / "agent.csv"
    _write_csv(truth, [{"stay_id": 1, "score": 4}, {"stay_id": 2, "score": 5}])
    _write_csv(
        agent,
        [
            {"stay_id": 1, "score": 4},
            {"stay_id": 2, "score": 5},
            {"stay_id": 3, "score": 99},
        ],
    )

    result = compare.compare_derived_tables(
        str(agent), str(truth), key_columns=["stay_id"], value_columns=["score"]
    )

    assert result["score"]["matched"] == 2
    assert result["score"]["total"] == 3
    assert result["score"]["extra_rows"] == 1
    assert result["score"]["match_rate"] == 2 / 3


def test_compare_penalizes_duplicate_agent_keys(tmp_path):
    compare = _load_compare()
    truth = tmp_path / "truth.csv"
    agent = tmp_path / "agent.csv"
    _write_csv(truth, [{"stay_id": 1, "score": 4}, {"stay_id": 2, "score": 5}])
    _write_csv(
        agent,
        [
            {"stay_id": 1, "score": 4},
            {"stay_id": 1, "score": 4},
            {"stay_id": 2, "score": 5},
        ],
    )

    result = compare.compare_derived_tables(
        str(agent), str(truth), key_columns=["stay_id"], value_columns=["score"]
    )

    assert result["score"]["matched"] == 2
    assert result["score"]["total"] == 3
    assert result["score"]["agent_duplicates"] == 1
    assert result["score"]["match_rate"] == 2 / 3


def test_compare_missing_null_truth_key_is_not_a_match(tmp_path):
    compare = _load_compare()
    truth = tmp_path / "truth.csv"
    agent = tmp_path / "agent.csv"
    _write_csv(truth, [{"stay_id": 1, "score": None}, {"stay_id": 2, "score": 5}])
    _write_csv(agent, [{"stay_id": 2, "score": 5}])

    result = compare.compare_derived_tables(
        str(agent), str(truth), key_columns=["stay_id"], value_columns=["score"]
    )

    assert result["score"]["matched"] == 1
    assert result["score"]["missing_rows"] == 1
    assert result["score"]["match_rate"] == 0.5


def test_compare_blank_agent_key_counts_as_extra_row(tmp_path):
    compare = _load_compare()
    truth = tmp_path / "truth.csv"
    agent = tmp_path / "agent.csv"
    _write_csv(truth, [{"stay_id": 1, "score": 4}, {"stay_id": 2, "score": 5}])
    _write_csv(
        agent,
        [
            {"stay_id": 1, "score": 4},
            {"stay_id": 2, "score": 5},
            {"stay_id": None, "score": 7},
        ],
    )

    result = compare.compare_derived_tables(
        str(agent), str(truth), key_columns=["stay_id"], value_columns=["score"]
    )

    assert result["score"]["matched"] == 2
    assert result["score"]["extra_rows"] == 1
    assert result["score"]["match_rate"] == 2 / 3


def test_compare_blank_agent_timestamp_key_counts_as_extra_row(tmp_path):
    compare = _load_compare()
    truth = tmp_path / "truth.csv"
    agent = tmp_path / "agent.csv"
    _write_csv(
        truth,
        [
            {"stay_id": 1, "charttime": "2150-01-01 10:00:00", "rate": 1.5},
            {"stay_id": 1, "charttime": "2150-01-01 11:00:00", "rate": 2.0},
        ],
    )
    _write_csv(
        agent,
        [
            {"stay_id": 1, "charttime": "2150-01-01 10:00:00", "rate": 1.5},
            {"stay_id": 1, "charttime": "2150-01-01 11:00:00", "rate": 2.0},
            {"stay_id": 1, "charttime": None, "rate": 0.0},
        ],
    )

    result = compare.compare_derived_tables(
        str(agent),
        str(truth),
        key_columns=["stay_id", "charttime"],
        value_columns=["rate"],
    )

    assert result["rate"]["matched"] == 2
    assert result["rate"]["extra_rows"] == 1
    assert result["rate"]["match_rate"] == 2 / 3


def test_scored_value_columns_includes_required_clinical_fields():
    compare = _load_compare()

    score_columns = compare.scored_value_columns(
        {
            "key_columns": ["stay_id", "ventilation_seq"],
            "value_columns": ["ventilation_status"],
            "required_columns": [
                "stay_id",
                "ventilation_seq",
                "starttime",
                "endtime",
                "ventilation_status",
            ],
        }
    )

    assert score_columns == ["ventilation_status", "starttime", "endtime"]


def test_scored_value_columns_excludes_identifier_metadata():
    compare = _load_compare()

    score_columns = compare.scored_value_columns(
        {
            "key_columns": ["stay_id"],
            "value_columns": ["meld"],
            "required_columns": ["subject_id", "hadm_id", "stay_id", "meld"],
        }
    )

    assert score_columns == ["meld"]


def test_compare_numeric_tolerance_handles_nullable_truth(tmp_path):
    compare = _load_compare()
    truth = tmp_path / "truth.csv"
    agent = tmp_path / "agent.csv"
    _write_csv(
        truth,
        [
            {"stay_id": 1, "scr_baseline": 1.0},
            {"stay_id": 2, "scr_baseline": None},
        ],
    )
    _write_csv(
        agent,
        [
            {"stay_id": 1, "scr_baseline": 1.04},
            {"stay_id": 2, "scr_baseline": None},
        ],
    )

    result = compare.compare_derived_tables(
        str(agent),
        str(truth),
        key_columns=["stay_id"],
        value_columns=["scr_baseline"],
        tolerance={"scr_baseline": 0.05},
    )

    assert result["scr_baseline"]["matched"] == 2
    assert result["scr_baseline"]["match_rate"] == 1.0


def test_compare_preserves_literal_none_label(tmp_path):
    compare = _load_compare()
    truth = tmp_path / "truth.csv"
    agent = tmp_path / "agent.csv"
    _write_csv(truth, [{"stay_id": 1, "ventilation_status": "None"}])
    _write_csv(agent, [{"stay_id": 1, "ventilation_status": ""}])

    result = compare.compare_derived_tables(
        str(agent),
        str(truth),
        key_columns=["stay_id"],
        value_columns=["ventilation_status"],
    )

    assert result["ventilation_status"]["matched"] == 0
    assert result["ventilation_status"]["match_rate"] == 0.0


def test_metric_rounding_preserves_near_perfect_mismatch():
    evaluate = _load_evaluate()

    rounded = evaluate._round_metric(200858 / 200859)

    assert rounded == 0.99999502
    assert rounded < 1.0


def test_pytest_failures_cap_continuous_reward():
    evaluate = _load_evaluate()

    assert evaluate._pytest_failed({"failed": 1, "errors": 0})
    assert evaluate._pytest_failed({"failed": 0, "errors": 1})
    assert not evaluate._pytest_failed({"failed": 0, "errors": 0})
