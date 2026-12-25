"""Paired complex S21 noise trials. Run python -m scripts.noise_study."""
import argparse
import json
from pathlib import Path

import numpy as np

from qltwin.resonator_fit import fit_resonator

FREQ = np.linspace(6.95e9, 7.05e9, 501)
FR = 7.00007e9  # deliberately between samples
QI = 50000.
QC = 2500.
LEVELS = (0.001, 0.01, 0.05)
ERRORS = ("abs_fr_hz", "abs_qi_pct", "abs_qc_pct")


def trial(case, sigma, seed):
    rng = np.random.default_rng(seed)
    noise = sigma * (rng.normal(size=len(FREQ)) + 1j * rng.normal(size=len(FREQ)))
    row = {"case": case, "sigma": sigma, "seed": seed}
    if case == "noise_only":
        signal = noise
    elif case == "through":
        signal = 1 + noise
    else:
        qc = QC if case == "nominal" else 5e6
        signal = 1 - (QI / qc) / (1 + QI / qc + 2j * QI * (FREQ - FR) / FR) + noise
        row["truth"] = {"fr_hz": FR, "qi": QI, "qc": qc}

    # Study-only screen, using the known injected quadrature noise.
    mag = np.abs(signal)
    baseline = np.median(np.r_[mag[:60], mag[-60:]])
    row["dip"] = float(baseline - mag.min())
    if row["dip"] <= 5 * sigma:
        return dict(row, status="screened")
    try:
        fit = fit_resonator(FREQ, signal)
    except (ValueError, RuntimeError, ArithmeticError, np.linalg.LinAlgError) as exc:
        return dict(row, status="fit_failed", reason=str(exc))
    if not fit.converged or not np.isfinite([fit.fr_hz, fit.qi, fit.qc, fit.fit_rms_db]).all():
        return dict(row, status="fit_failed", reason="non-convergence or non-finite")
    row.update(fr_hz=fit.fr_hz, qi=fit.qi, qc=fit.qc, rms_db=fit.fit_rms_db)
    if "truth" not in row:
        return dict(row, status="false_positive")
    row.update(abs_fr_hz=abs(fit.fr_hz - FR), abs_qi_pct=100 * abs(fit.qi / QI - 1),
               abs_qc_pct=100 * abs(fit.qc / qc - 1))
    return dict(row, status="fitted")


def summarize(rows):
    n = len(rows)
    ok = [r for r in rows if r["status"] == "fitted"]
    counts = {k: sum(r["status"] == k for r in rows)
              for k in ("fitted", "fit_failed", "screened", "false_positive")}
    assert sum(counts.values()) == n
    attempted = n - counts["screened"]
    outside = sum(r["abs_fr_hz"] > FR * (1 / QI + 1 / r["truth"]["qc"]) for r in ok)
    return dict(total=n, counts=counts, attempted=attempted,
                outside_linewidth=outside if "truth" in rows[0] else None,
                within_linewidth_rate=(len(ok) - outside) / n if "truth" in rows[0] else None,
                fit_failure_rate=counts["fit_failed"] / attempted if attempted else None,
                missed_rate=1 - len(ok) / n if "truth" in rows[0] else None,
                false_positive_rate=counts["false_positive"] / n if "truth" not in rows[0] else None,
                median_p95={k: np.percentile([r[k] for r in ok], [50, 95]).tolist()
                            for k in ERRORS} if ok else None)


def study(n=50):
    if n < 1:
        raise ValueError("种子数必须大于零")
    result = {"kind": "synthetic", "sigma_unit": "linear S21, SD per I/Q component",
              "freq_hz": [float(FREQ[0]), float(FREQ[-1])], "points": len(FREQ),
              "screen": "dip > 5 * sigma", "groups": []}
    for case in ("nominal", "weak", "through", "noise_only"):
        for sigma in LEVELS:
            rows = [trial(case, sigma, seed) for seed in range(20261220, 20261220 + n)]
            result["groups"].append(dict(case=case, sigma=sigma, summary=summarize(rows), trials=rows))
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seeds", type=int, default=50)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        payload = json.dumps(study(args.seeds), indent=2, allow_nan=False)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with args.out.open("x", encoding="utf8") as stream:
            stream.write(payload + "\n")
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(args.out)


if __name__ == "__main__":
    main()
