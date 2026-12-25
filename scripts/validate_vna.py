"""Offline VNA cross-check. Run python -m scripts.validate_vna from the repository."""
import argparse
import hashlib
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from qltwin.touchstone import TouchstoneError, analyze_touchstone, read_touchstone

REFERENCE = {"fr_hz": 7e9, "qi": 50000., "qc": 2500.}


def validate(path, *, source, plane, reference, kind="unverified"):
    """Report signed errors only for independently supplied reference quantities."""
    path = Path(path)
    if not source.strip() or not plane.strip():
        raise ValueError("请提供来源和参考面")
    if not set(reference) <= REFERENCE.keys() or not all(
        math.isfinite(x) and x > 0 for x in reference.values()
    ):
        raise ValueError("参考频率与品质因数须为有限正数")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    data = read_touchstone(path)
    fit = analyze_touchstone(path)
    if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError("分析期间输入文件发生变化")
    delta = {k: getattr(fit, k) - v for k, v in reference.items()}
    return {
        "kind": kind, "source": source, "reference_plane": plane,
        "file": path.name, "sha256": digest, "hardware_verified": False,
        "input_unit": data.frequency_unit, "format": data.data_format,
        "points": len(data), "band_hz": [data.freq_hz[0], data.freq_hz[-1]],
        "reference": reference, "fit": fit.to_dict(), "signed_error": delta,
        "relative_error_pct": {k: 100 * v / reference[k] for k, v in delta.items()},
    }


def demo():
    # Independent hanger fixture, distinct reverse path to detect port swaps.
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "synthetic.s2p"
        freq = np.linspace(6950, 7050, 501)
        s21 = 1 - 20 / (21 + 2j * 50000 * (freq - 7000) / 7000)

        def write(values):
            rows = (f"{f} 0 0 {v.real:.16g} {v.imag:.16g} 0.01 0 0 0\n"
                    for f, v in zip(freq, values))
            path.write_bytes(("# MHz S RI R 50\n" + "".join(rows)).encode())

        write(s21)
        result = validate(path, source="analytical hanger", plane="ideal sample ports",
                          reference=REFERENCE, kind="synthetic")
        wrong = path.with_suffix(".s1p")
        wrong.write_text("# MHz S RI R 50\n6950 0 0\n7050 0 0\n", encoding="ascii")
        write(np.ones_like(s21))
        result["negative_controls"] = {}
        for name, file in (("flat", path), ("one_port", wrong)):
            try:
                analyze_touchstone(file)
            except TouchstoneError as exc:
                result["negative_controls"][name] = str(exc)
            else:
                raise RuntimeError(f"错误接受反例 {name}")
        return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path, nargs="?", help="本地 .s2p，省略则运行合成对照")
    parser.add_argument("--source")
    parser.add_argument("--plane")
    parser.add_argument("--kind", choices=["unverified", "synthetic", "measured"])
    for key in REFERENCE:
        parser.add_argument("--" + key.replace("_", "-"), type=float)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    ref = {k: getattr(args, k) for k in REFERENCE if getattr(args, k) is not None}
    if args.file is None and (ref or args.source or args.plane or args.kind):
        parser.error("元数据和参考值仅用于指定的文件")
    if args.file and not (args.source and args.plane):
        parser.error("本地文件须提供 --source 与 --plane")
    try:
        result = demo() if args.file is None else validate(
            args.file, source=args.source, plane=args.plane,
            reference=ref, kind=args.kind or "unverified")
        payload = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with args.out.open("x", encoding="utf8") as stream:
            stream.write(payload + "\n")
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(result["kind"], args.out, "RMS (dB)", result["fit"]["fit_rms_db"])


if __name__ == "__main__":
    main()
