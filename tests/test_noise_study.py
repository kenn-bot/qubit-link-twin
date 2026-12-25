import json
from pathlib import Path

import pytest


@pytest.fixture
def study(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from scripts import noise_study
    return noise_study


def test_reproducible_paired_trials(study):
    result = study.study(2)
    assert json.dumps(result, allow_nan=False) == json.dumps(study.study(2), allow_nan=False)
    assert len(result["groups"]) == 12
    for group in result["groups"]:
        assert [r["seed"] for r in group["trials"]] == [20261220, 20261221]
        assert sum(group["summary"]["counts"].values()) == 2
        if group["case"] in ("noise_only", "through"):
            assert group["summary"]["false_positive_rate"] == 0
            assert group["summary"]["median_p95"] is None


def test_loss_accounting(study):
    ok = dict(status="fitted", truth={"qc": 2500}, abs_fr_hz=0, abs_qi_pct=0, abs_qc_pct=0)
    rows = [ok, dict(ok, abs_fr_hz=4e6), dict(status="fit_failed"), dict(status="screened")]
    stats = study.summarize(rows)
    assert stats["attempted"] == 3 and stats["fit_failure_rate"] == pytest.approx(1 / 3)
    assert stats["missed_rate"] == .5
    assert stats["within_linewidth_rate"] == .25
    assert stats["outside_linewidth"] == 1
    assert stats["median_p95"]["abs_fr_hz"] == pytest.approx([2e6, 3.8e6])


def test_fit_exception_retained(monkeypatch, study):
    def fail(*args):
        raise RuntimeError("no fit")

    monkeypatch.setattr(study, "fit_resonator", fail)
    row = study.trial("nominal", 0.001, 1)
    assert row["reason"] == "no fit" and row["status"] == "fit_failed"
    assert study.summarize([row])["fit_failure_rate"] == 1


def test_no_trials(study):
    with pytest.raises(ValueError):
        study.study(0)
