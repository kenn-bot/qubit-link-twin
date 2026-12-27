"""Optional Edge/Playwright smoke test of the bilingual console. No hardware."""
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import re

from playwright.sync_api import sync_playwright

from qltwin.webui import AppState, make_server


def check(browser, url):
    page = browser.new_page(viewport={"width": 1350, "height": 860})
    page.set_default_timeout(60000)
    issues, posts = [], []
    page.on("pageerror", lambda e: issues.append(str(e)))
    page.on("request", lambda r: posts.append(r.url) if r.method == "POST" else None)
    loc = page.locator

    def switch(lang):
        before = len(posts)
        page.click(f'button[data-lang="{lang}"]')
        assert loc("html").get_attribute("lang") == lang
        assert loc("#languages [aria-pressed=true]").get_attribute("data-lang") == lang
        assert len(posts) == before, "Switching languages must not submit a job"

    def inspect(name):
        # Reports are evidence. Always show their original text.
        text = page.evaluate("""() => {
            const page = document.querySelector('.page:not([hidden])');
            return [...page.querySelectorAll('*'), ...document.querySelectorAll('nav a, .topbar h1')]
              .filter(e => !e.closest('#rp-body, #st-ids, [translate=no]') && e.getClientRects().length)
              .flatMap(e => [...e.childNodes].filter(n => n.nodeType === 3).map(n => n.data.trim()));
        }""")
        missing = {s for s in text if re.search(r"[\u3400-\u9fff]", s)}
        if missing:
            issues.append((name, sorted(missing)[:25]))
        for width in (800, 1024, 1350):
            page.set_viewport_size({"width": width, "height": 860})
            extra = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
            if extra > 1:
                issues.append((name, "overflow", width, extra))
        if name in ("overview", "mixed"):
            page.screenshot(path=Path("build") / f"desktop-en-{name}.png")

    page.goto(url)
    page.wait_for_selector("#ov-cards .kpi")
    assert loc("#page-title").inner_text() == "总览"
    switch("en")
    assert loc("#page-title").inner_text() == "Overview"
    inspect("overview")
    page.reload()
    page.wait_for_selector("#ov-cards .kpi")
    assert loc("#page-title").inner_text() == "Overview"
    for name, image in [("link", "lk-fig-s21"), ("qubit", "qb-fig-qk")]:
        page.click(f'[data-page="{name}"]')
        page.wait_for_selector(f"#{image}[src]")
        assert loc(f"#{image}").evaluate("img => img.decode().then(() => img.naturalWidth)") > 0
        inspect(name)
        switch("zh-CN")
        assert loc("#page-title").inner_text() in ("链路仿真", "比特仿真")
        switch("en")
    page.click('[data-page="lab"]')
    page.check("#lb-guarded")
    inspect("lab")
    page.click("#lab-run")
    switch("zh-CN")
    switch("en")
    page.wait_for_selector("#lab-verdict:not(.hidden)")
    inspect("verdict")
    page.click("#lab-open-report")
    page.wait_for_selector("#rp-body h1, #rp-body h2")
    original = loc("#rp-body").inner_text()
    switch("zh-CN")
    assert loc("#rp-body").inner_text() == original
    switch("en")
    inspect("report")
    page.click('[data-page="audit"]')
    page.wait_for_selector("#au-badge.ok")
    inspect("audit")
    page.click("#au-tamper")
    page.wait_for_selector("#au-badge.bad")
    inspect("audit-copy")
    page.click('[data-page="lab"]')
    page.uncheck("#lb-guarded")
    page.click("#lab-run")
    page.wait_for_selector("#lab-run:enabled")
    page.wait_for_selector("#lab-verdict:not(.hidden)")
    inspect("unguarded")
    page.click('[data-page="overview"]')
    page.wait_for_selector("#ov-runs [data-open-report]")
    inspect("history")
    page.click('[data-page="station"]')
    page.wait_for_selector("#st-run:enabled")
    assert loc("button[data-mode=single]").is_disabled()
    cases = loc("#st-case option").evaluate_all("options => options.map(x => x.value)")
    assert {"normal", "mixed", "bias", "weak", "dual", "timeout"} <= set(cases)
    for case in cases:
        page.select_option("#st-case", case)
        page.click("#st-run")
        page.wait_for_selector("#st-run:enabled")
        page.wait_for_selector("#st-result [data-status]")
        inspect(case)
        status = loc("#st-result [data-status]").first.get_attribute("data-status")
        switch("zh-CN")
        assert loc("#st-case").input_value() == case
        assert loc("#page-title").inner_text() == "联合测控"
        switch("en")
        assert loc("#st-result [data-status]").first.get_attribute("data-status") == status
    page.click("#st-replay")
    page.wait_for_selector('#st-result[data-replay="yes"]')
    inspect("replay")
    page.click("#st-params summary")
    page.fill('[data-key="points"]', "777")
    switch("zh-CN")
    assert loc('[data-key="points"]').input_value() == "777"
    assert loc("button[data-mode=single]").is_disabled()
    assert not any("/api/station/single" in path for path in posts)
    page.close()
    assert not issues, issues
    print(f"Console PASS · 7 pages, {len(cases)} simulations, replay, 3 widths and language switching")


if __name__ == "__main__":
    with TemporaryDirectory() as out, sync_playwright() as pw:
        server = make_server(AppState(out), "127.0.0.1", 0)
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            edge = pw.chromium.launch(channel="msedge", headless=True)
            check(edge, f"http://127.0.0.1:{server.server_port}/")
        finally:
            server.shutdown()
            server.server_close()
