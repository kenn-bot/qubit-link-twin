"""Verify the checked-in synthetic lab data and offline artifact reproducibility."""
from __future__ import annotations

import hashlib
from pathlib import Path
import shutil
import tempfile

from scripts import build_lab


def main() -> None:
    original = build_lab.SITE
    original_root = build_lab.ROOT
    try:
        with tempfile.TemporaryDirectory(prefix="qltwin-lab-check-") as folder:
            root = Path(folder)
            build_lab.ROOT, build_lab.SITE = root, root / "site"
            shutil.copytree(original, build_lab.SITE)
            build_lab.build_gallery()
            build_lab.standalone()
            for filename in ("examples.js", "example.s2p"):
                expected = (original / filename).read_bytes()
                actual = (build_lab.SITE / filename).read_bytes()
                if actual != expected:
                    raise RuntimeError(f"{filename} differs from generated synthetic data; regenerate with python -m scripts.build_lab")
            artifact = root / "dist" / "QLTwin-Lab.html"
            declared = artifact.with_suffix(".html.sha256").read_text(encoding="ascii").split()[0]
            actual = hashlib.sha256(artifact.read_bytes()).hexdigest()
            if declared != actual:
                raise RuntimeError("Offline lab checksum mismatch")
            # Publish a verified copy only after all checks pass.
            dist = original_root / "dist"
            dist.mkdir(exist_ok=True)
            shutil.copy2(artifact, dist / artifact.name)
            shutil.copy2(artifact.with_suffix(".html.sha256"), dist / "QLTwin-Lab.html.sha256")
            print(f"Offline lab verified: {actual}")
    finally:
        build_lab.ROOT, build_lab.SITE = original_root, original


if __name__ == "__main__":
    main()
