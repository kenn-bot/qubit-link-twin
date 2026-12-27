"""Verify the checked-in synthetic lab data and offline artifact reproducibility."""
from __future__ import annotations

import base64
import hashlib
from pathlib import Path
import re
import shutil
import tempfile

from scripts import build_lab


def verify_bundle(artifact: Path) -> None:
    """Require the same ordered scripts and CSP permissions in both lab editions."""
    html = artifact.read_text(encoding="utf-8")
    scripts = re.findall(r"<script>(.*?)</script>", html, flags=re.DOTALL)
    sources = [(build_lab.SITE / name).read_text(encoding="utf-8") for name in build_lab.SCRIPTS]
    if scripts != sources or '<script src="' in html:
        raise RuntimeError("Offline bundle must include each lab script in document order")
    hashes = ["'sha256-" + base64.b64encode(hashlib.sha256(s.encode()).digest()).decode() + "'"
              for s in scripts]
    policy = re.search(r'<meta http-equiv="Content-Security-Policy" content="([^"]+)">', html)
    if (not policy or "connect-src 'none'" not in policy[1]
            or "script-src " + " ".join(hashes) + ";" not in policy[1]):
        raise RuntimeError("Offline script hashes or local-only policy differ from bundle contents")
    if 'href="data:text/plain;base64,' not in html or 'href="style.css"' in html:
        raise RuntimeError("Offline bundle is missing a local asset")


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
            for filename in ("examples.js", "example.s2p", "samples.js", *build_lab.SAMPLE_FILES.values()):
                expected = (original / filename).read_bytes()
                actual = (build_lab.SITE / filename).read_bytes()
                if actual != expected:
                    raise RuntimeError(f"{filename} differs from generated synthetic data; regenerate with python -m scripts.build_lab")
            artifact = root / "dist" / "QLTwin-Lab.html"
            verify_bundle(artifact)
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
