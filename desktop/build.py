"""Build the Windows x64 folder from a trusted project venv and pinned WebView2 SDK."""
import hashlib
from pathlib import Path
import os
import shutil
import subprocess
import sys
import urllib.request
import zipfile

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
OUT = ROOT / "dist" / ("release" if "--release" in sys.argv else "") / "QLTwin"
RUNTIME = OUT / "runtime"
SITE = RUNTIME / "Lib" / "site-packages"
SDK = "microsoft.web.webview2"
VERSION = "1.0.2903.40"
DIGEST = "ef128016dd1e51c59178c827ed5b8aa3322c57afa8675d930f8109505542ad74"


def bundle_python():
    base = Path(sys.base_prefix)
    RUNTIME.mkdir(parents=True)
    for item in [base / "python.exe", base / "LICENSE.txt", *base.glob("*.dll")]:
        shutil.copy2(item, RUNTIME)
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "test", "tests", "site-packages",
                                    "idlelib", "ensurepip", "tkinter", "turtledemo", "venv",
                                    "direct_url.json", "*.pdb")
    for sub in ("Lib", "DLLs"):
        shutil.copytree(base / sub, RUNTIME / sub, ignore=ignore)
    SITE.mkdir()
    # LAN SCPI uses the standard library. Never transfer editable links, pip or browser tools.
    packages = set("""numpy scipy matplotlib mpl_toolkits pylab.py contourpy cycler dateutil
        python_dateutil fontTools kiwisolver packaging PIL pillow pyparsing pandas tzdata
        skrf scikit_rf qiskit qiskit_aer qutip rustworkx dill stevedore psutil markdown
        typing_extensions typing_extensions.py""".lower().split())
    for src in (Path(sys.prefix) / "Lib" / "site-packages").iterdir():
        name = src.name.lower()
        package = name.split("-")[0] if name.endswith(".dist-info") else name.removesuffix(".libs")
        if package in packages:
            if src.is_dir():
                shutil.copytree(src, SITE / src.name, ignore=ignore)
            else:
                shutil.copy2(src, SITE)
    (RUNTIME / "python313._pth").write_text(".\nDLLs\nLib\nLib/site-packages\n", encoding="ascii")


def sdk():
    archive = BUILD / "webview.zip"
    if not archive.exists():
        urllib.request.urlretrieve(
            f"https://api.nuget.org/v3-flatcontainer/{SDK}/{VERSION}/{SDK}.{VERSION}.nupkg", archive)
    if hashlib.sha256(archive.read_bytes()).hexdigest() != DIGEST:
        raise ValueError("WebView2 SDK checksum mismatch")
    with zipfile.ZipFile(archive) as z:
        for path in ["lib/net462/Microsoft.Web.WebView2." + kind + ".dll" for kind in ("Core", "WinForms")] + [
                "runtimes/win-x64/native/WebView2Loader.dll", "LICENSE.txt", "NOTICE.txt"]:
            (OUT / Path(path).name).write_bytes(z.read(path))


def compile_app():
    # The same pulse motif as the dashboard, including low-resolution taskbar sizes.
    img = Image.new("RGBA", (256, 256))
    pen = ImageDraw.Draw(img)
    pen.rounded_rectangle((0, 0, 255, 255), 58, fill="#0c192e")
    pen.line([(30, 133), (70, 133), (98, 57), (146, 198), (175, 115), (225, 115)],
             fill="#47e4ce", width=17, joint="curve")
    pen.ellipse((205, 98, 239, 132), fill="#ffffff")
    img.save(BUILD / "QLTwin.ico", sizes=[(n, n) for n in (16, 24, 32, 48, 64, 128, 256)])
    csc = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    subprocess.run([str(csc), "/nologo", "/target:winexe", "/platform:x64", "/codepage:65001",
                    "/optimize+", "/win32icon:" + str(BUILD / "QLTwin.ico"),
                    "/out:" + str(OUT / "QLTwin.exe"),
                    *["/reference:" + str(p) for p in OUT.glob("Microsoft.Web.WebView2.*.dll")],
                    str(ROOT / "desktop/QLTwin.cs")], check=True)


if __name__ == "__main__":
    if sys.platform != "win32" or sys.version_info[:2] != (3, 13) or sys.prefix == sys.base_prefix:
        raise SystemExit("Use a 64-bit Windows Python 3.13 project venv")
    BUILD.mkdir(exist_ok=True)
    if "--refresh" not in sys.argv:
        bundle_python()
    elif not (RUNTIME / "python.exe").is_file():
        raise SystemExit("Missing runtime, make a full build before --refresh")
    shutil.copytree(ROOT / "src/qltwin", SITE / "qltwin", dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("__pycache__"))
    sdk()
    compile_app()
    subprocess.run([sys.executable, "-m", "scripts.build_lab", "--bundle-only"], cwd=ROOT, check=True)
    shutil.copy2(ROOT / "dist/QLTwin-Lab.html", OUT)
    shutil.copy2(ROOT / "desktop/使用说明.txt", OUT)
    shutil.copy2(ROOT / "docs/真实台架接入.md", OUT)
    shutil.copy2(ROOT / "LICENSE", OUT / "QLTwin-MIT.txt")
    shutil.copytree(ROOT / "desktop/licenses", OUT / "licenses", dirs_exist_ok=True)
    if "--zip" in sys.argv:
        archive = Path(shutil.make_archive(str(OUT.parent / "QLTwin-Windows-x64"),
                                           "zip", OUT.parent, OUT.name))
        with zipfile.ZipFile(archive) as z:
            if z.testzip() is not None:
                raise ValueError("Damaged release archive")
        with archive.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        archive.with_suffix(".zip.sha256").write_bytes(f"{digest}  {archive.name}\n".encode("ascii"))
    print(OUT / "QLTwin.exe")
