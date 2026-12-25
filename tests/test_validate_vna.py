import json
from pathlib import Path

import pytest


@pytest.fixture
def vna(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from scripts import validate_vna
    return validate_vna


def test_hanger_and_controls(vna):
    record = vna.demo()
    assert not record["hardware_verified"] and record["kind"] == "synthetic"
    assert record["input_unit"] == "mhz"
    assert abs(record["signed_error"]["fr_hz"]) < 1
    assert max(map(abs, record["relative_error_pct"].values())) < 0.001
    assert record["fit"]["fit_rms_db"] < 1e-6
    assert set(record["negative_controls"]) == {"flat", "one_port"}


def test_external_file_without_assumed_q(tmp_path, vna):
    path = tmp_path / "input.s2p"
    rows = ["# MHz S RI R 50"]
    for f in range(6950, 7051):
        v = 1 - .8 / (1 + 1j * (f - 7000) / 3)
        rows.append(f"{f} 0 0 {v.real} {v.imag} 0 0 0 0")
    path.write_text("\n".join(rows), encoding="ascii")
    out = tmp_path / "vna.json"
    args = [str(path), "--source", "fixture", "--plane", "port", "--fr-hz", "6999000000",
            "--out", str(out)]
    vna.main(args)
    data = json.loads(out.read_text(encoding="utf8"))
    assert data["kind"] == "unverified" and data["source"] == "fixture"
    assert data["signed_error"] == pytest.approx({"fr_hz": 1e6}, abs=1)
    with pytest.raises(SystemExit):
        vna.main(args)


@pytest.mark.parametrize("ref", [0, -1, float("inf"), float("nan")])
def test_invalid_reference(tmp_path, ref, vna):
    with pytest.raises(ValueError):
        vna.validate(tmp_path / "file.s2p", source="fixture", plane="sample", reference={"qi": ref})
