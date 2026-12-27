"""Run from the project venv. No arguments tests site/ and the offline bundle;
--public instead checks the published GitHub Pages site. All inputs are synthetic.
"""
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
import sys
from threading import Thread
from urllib.parse import urlsplit

from playwright.sync_api import Error, expect, sync_playwright

BUILD = Path(__file__).resolve().parents[1] / "build"
SITE = BUILD.parent / "site"
OFFLINE = BUILD.parent / "dist" / "QLTwin-Lab.html"


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def fixture(name):
    lines = (SITE / name).read_bytes().splitlines()
    return b"\n".join(line for line in lines if not line.lstrip().startswith(b"!")) + b"\n"


def check(browser, url, prefix):
    errors, requests = [], []
    page = browser.new_page(viewport={"width": 1360, "height": 900}, locale="en-US")
    page.set_default_timeout(8500)
    page.on("pageerror", lambda exc: errors.append(str(exc)[:200]))
    page.on("console", lambda msg: errors.append(msg.text[:200]) if msg.type == "error" else None)
    page.on("request", lambda req: requests.append(req.url) if urlsplit(req.url).scheme in ("http", "https") else None)
    loc = page.locator
    for attempt in range(3):
        errors.clear()
        requests.clear()
        try:
            response = page.goto(url, wait_until="networkidle", timeout=40000)
            if response and not response.ok:
                raise RuntimeError(f"{prefix} HTTP {response.status}")
            page.wait_for_selector("#graph polyline")
            break
        except (Error, RuntimeError):
            if attempt == 2 or prefix != "public":
                raise
            page.wait_for_timeout(1200)
    initial = len(requests)

    def switch(lang):
        if not page.locator("html").get_attribute("lang").startswith(lang):
            page.click("#language")
        expect(loc("html")).to_have_attribute("lang", re.compile("^" + lang))
        assert bool(re.search("[\u4e00-\u9fff]", page.inner_text("h1"))) == (lang == "zh")

    def width(w, h):
        page.set_viewport_size({"width": w, "height": h})
        page.wait_for_timeout(150)
        sw = page.evaluate("document.documentElement.scrollWidth")
        assert sw <= w, (prefix, "horizontal overflow", w, sw)

    def shot(label):
        page.mouse.move(1, 1)
        page.evaluate("window.scrollTo(0,0)")
        page.screenshot(path=BUILD / f"r4-{prefix}-{label}.png", full_page=True)

    def select(selector, content, filename):
        with page.expect_file_chooser() as picker:
            page.click(selector)
        picker.value.set_files({"name": filename, "mimeType": "text/plain", "buffer": content})

    def results():
        txt = "\n".join(page.inner_text(sel) for sel in ["#evidence", "#metrics", "#analysis"])
        assert not re.search(r"NaN|undefined|Infinity", txt), txt[:500]
        return txt.replace(",", "").replace("＋", "+").replace("\u2212", "-")

    def validate_file():
        values = results()
        assert all(v in values for v in ["2.13", "8.01", "7018"]), values[:720]
        assert page.inner_text("#checks").strip(), "No prioritized checks"
        assert page.inner_text("#suggestion").strip(), "No recommendation"

    expect(loc("#local")).to_be_visible()
    expect(loc("#analysis")).to_be_visible()
    switch("en")
    shot("en")
    switch("zh")
    shot("zh")
    for w, h in [(390, 844), (320, 640), (900, 850), (1360, 900)]:
        width(w, h)
        if w == 390:
            shot("mobile")

    fault = fixture("01-fault-synthetic.s2p")
    baseline = fixture("02-reference-synthetic.s2p")
    assert "7018" in results() and "+18" not in results()
    page.click("#sample-ref")
    assert "+18" in results() and "4.41" in results()
    with page.expect_download() as synthetic:
        page.click("#report")
    target=BUILD / f"QLTwin-R4-{prefix}.html"
    synthetic.value.save_as(target)
    report_page=browser.new_page()
    report_page.on("request",lambda req: requests.append(req.url) if urlsplit(req.url).scheme in ("http","https") else None)
    report_page.goto(target.as_uri())
    expect(report_page.locator("svg")).to_have_count(2)
    expect(report_page.locator("script")).to_have_count(0)
    expect(report_page.locator("body")).to_contain_text("4.41")
    report_page.close()
    page.click("#remove-ref")
    assert "4.41" not in results()
    with page.expect_download() as sample:
        page.click('#try')
    assert Path(sample.value.path()).read_bytes()==(SITE / '01-fault-synthetic.s2p').read_bytes()
    select("#choose", fault, "mystery.s2p")
    expect(loc("#filename")).to_contain_text("mystery.s2p")
    expect(loc("#remove-ref")).to_be_hidden()
    validate_file()
    assert "0.61" in results() and "7.40" in results() and "+18" not in results()
    page.click('[data-trace="s11"]')
    page.focus("#graph")
    page.keyboard.press("ArrowLeft")
    assert "S11" in page.inner_text("#readout")
    page.click('[data-trace="s21"]')
    select("#baseline", baseline, "known.s2p")
    expect(loc("#remove-ref")).to_be_visible()
    expect(loc("#ref-label")).to_contain_text("known.s2p")
    validate_file()
    txt = results()
    assert "+18" in txt and "+5.00" in txt, txt[:900]
    shot("ref")
    with page.expect_download() as d:
        page.click("#report")
    report = d.value
    assert report.suggested_filename.lower().endswith(".html"), report.suggested_filename
    html = Path(report.path()).read_text(encoding="utf-8-sig")
    assert "<html" in html.lower() and "2.13" in html and "8.01" in html and "7018" in html.replace(",", "")
    assert not re.search(r'<(?:script|img|link)\b[^>]+(?:src|href)\s*=\s*["\x27]https?://', html, re.I)
    page.click("#remove-ref")
    expect(loc("#ref-label")).to_be_hidden()
    expect(loc("#remove-ref")).to_be_hidden()
    assert "known.s2p" not in results()
    validate_file()
    page.click("#design-toggle")
    expect(loc("#design")).to_be_visible()
    for field, value in [("targetMHz", "7000"), ("toleranceMHz", "2"), ("maxVswr", "1.5"), ("maxLossDB", "5")]:
        page.fill("#" + field, value)
    width(320, 640)
    width(1360, 900)
    page.click("#apply-design")
    expect(loc("#design-error")).to_be_hidden()
    expect(loc("#applied")).to_be_visible()
    validate_file()
    assert "+18" in results(), results()[:900]
    shot("design")
    page.click('#design-toggle')
    page.fill('#targetMHz','')
    page.click('#apply-design')
    expect(loc('#design-error')).to_be_visible()
    assert '+18' in results()
    page.click('#preset')
    page.click('#apply-design')
    expect(loc('#graph .prediction')).to_be_visible()
    expect(loc('#model-label')).to_be_visible()
    with page.expect_download() as csv:
        page.click('#csv')
    lines=Path(csv.value.path()).read_text('utf-8').splitlines()
    assert 'design_S21_dB' in lines[0] and len(lines)==1002
    assert abs(float(lines[501].split(',')[-1])+19.48)<1e-6
    page.click('[data-trace="s11"]')
    expect(loc('#model-label')).to_be_hidden()
    with page.expect_download() as modreport:
        page.click('#report')
    static=Path(modreport.value.path()).read_text('utf-8')
    assert static.count('<svg ')==2 and '<script' not in static and 'class="series prediction"' in static
    assert '16.48' in static and '7000' in static
    expect(loc('#readout')).to_contain_text('S11')
    assert '5.00' in results()
    page.click('#design-toggle')
    page.click('#clear-design')
    expect(loc('#applied')).to_be_hidden()
    assert '+18' not in results()
    switch("en")
    validate_file()
    select('#choose',b'# MHz S RI R 50\n1 0.1 0 0.1','bad.s2p')
    expect(loc('#error')).to_be_visible()
    expect(loc('#filename')).to_contain_text('mystery.s2p')
    def station(data):
        out=['freq_hz,s11_real,s11_imag,s21_real,s21_imag']
        for row in data.decode().splitlines()[1:]:
            v=row.split()
            out.append(','.join([str(float(v[0])*1e6),*v[1:5]]))
        return '\n'.join(out).encode()
    select('#choose',station(fault),'sweep.csv')
    expect(loc('#filename')).to_contain_text('sweep.csv')
    validate_file()
    select('#baseline',baseline,'wrong-type.s2p')
    expect(loc('#error')).to_be_visible()
    expect(loc('#ref-label')).to_be_hidden()
    select('#baseline',station(baseline),'reference.csv')
    expect(loc('#ref-label')).to_contain_text('reference.csv')
    assert '4.41' in results() and '+18' in results()
    assert "mystery" not in page.url and "known.s2p" not in page.url
    page.click("#reset")
    expect(loc("#cases")).to_be_visible()
    expect(loc("#local")).to_be_hidden()
    for case in ["normal", "detuned", "reflection", "weak", "loss", "bias", "drift", "mixed"]:
        page.click(f'[data-case="{case}"]')
        assert page.inner_text("#result-title").strip()
        assert "NaN" not in page.inner_text("#readout")
    page.wait_for_timeout(200)
    assert len(requests) == initial, (prefix, "interaction traffic", requests[initial:])
    assert not errors, errors[:3]
    print(f"{prefix} PASS · EN/ZH · 4 widths · single, reference +18 MHz / +5.00 dB, design, report, gallery · 0 interaction requests")
    page.close()


if __name__ == "__main__":
    if sys.argv[1:] not in ([], ["--public"]):
        raise SystemExit("Use --public to check GitHub Pages or omit for local testing")
    BUILD.mkdir(exist_ok=True)
    with sync_playwright() as pw:
        edge = pw.chromium.launch(channel="msedge", headless=True)
        try:
            if len(sys.argv) > 1:
                check(edge, "https://kenn-bot.github.io/qubit-link-twin/?lang=zh&case=diagnose", "public")
            else:
                with ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=str(SITE))) as srv:
                    Thread(target=srv.serve_forever, daemon=True).start()
                    try:
                        check(edge, f"http://127.0.0.1:{srv.server_port}/", "lab")
                        check(edge, OFFLINE.as_uri(), "offline")
                    finally:
                        srv.shutdown()
        finally:
            edge.close()
