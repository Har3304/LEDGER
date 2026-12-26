"""Browser tests against the built frontend served by a real uvicorn process (Chrome via Playwright).

Run:  pytest tests/test_browser.py -m browser        (needs `npm run build` in frontend/ first)
Screenshots of the actual implementation are written to docs/screenshots/.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
import pytest
from test_acceptance import INPUTS, derive

ROOT = Path(__file__).resolve().parents[2]
SHOTS = ROOT / "docs" / "screenshots"
PORT = 8765
BASE = f"http://127.0.0.1:{PORT}"
CHROME = os.environ.get("LEDGER_CHROME") or shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chromium-browser")
PRESETS = ["neural-nexus", "porcelain", "blueprint", "copper-atelier", "orchid", "field-notes"]
pytestmark = [pytest.mark.browser, pytest.mark.skipif(not (ROOT / "frontend/dist/index.html").exists() or not CHROME, reason="needs frontend/dist and Chrome")]


@pytest.fixture(scope="module")
def server():
    tmp = tempfile.mkdtemp(prefix="ledger-browser-")
    env = {**os.environ, "LEDGER_DATA_DIR": tmp, "LEDGER_DATABASE_URL": f"sqlite:///{tmp}/b.db"}
    for k in list(env):
        if k.startswith("LEDGER_LLM"):
            del env[k]
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "ledger.main:app", "--port", str(PORT), "--log-level", "warning"], cwd=ROOT / "backend", env=env)
    for _ in range(80):
        try:
            if httpx.get(BASE + "/api/health", timeout=1).status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.25)
    else:
        proc.kill()
        pytest.fail("server did not start")
    yield BASE
    proc.terminate()
    proc.wait(timeout=10)


@pytest.fixture(scope="module")
def browser():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=CHROME, args=["--no-sandbox", "--disable-background-networking", "--no-proxy-server"])
        yield b
        b.close()


@pytest.fixture
def page(browser, server):
    ctx = browser.new_context(bypass_csp=True, viewport={"width": 1440, "height": 900}, accept_downloads=True)
    pg = ctx.new_page()
    pg.errors = []
    pg.on("pageerror", lambda e: pg.errors.append(str(e)))
    pg.on("console", lambda m: pg.errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
    yield pg
    assert pg.errors == [], f"browser errors: {pg.errors}"
    ctx.close()


def open_demo(pg, month_end=False, wait_run=True):
    pg.goto(BASE + "/")
    pg.get_by_role("button", name="Demo with a month-end sample" if month_end else "Open the demo", exact=True).click()
    pg.wait_for_selector(".kpis")
    if wait_run:
        pg.wait_for_selector(".steps .chip-ok")


def api(pg, path, method="GET", body=None):
    token = pg.evaluate("localStorage.getItem('ledger.token')")
    r = httpx.request(method, BASE + "/api" + path, headers={"Authorization": f"Bearer {token}"}, json=body, timeout=20)
    return r.json()


def kpis(pg):
    return [re.sub(r"[^\d.]", "", t) for t in pg.locator(".kpi-v").all_inner_texts()]


def shot(pg, name):
    SHOTS.mkdir(parents=True, exist_ok=True)
    pg.screenshot(path=str(SHOTS / f"{name}.png"), full_page=True)


def no_overflow(pg):
    """Compares against the configured device width: on mobile the layout viewport silently widens to fit overflowing content."""
    return pg.evaluate("(w) => document.documentElement.scrollWidth <= w + 1 && window.innerWidth <= w + 1", pg.viewport_size["width"])


def set_preset(pg, preset):
    pg.get_by_label("Appearance preset").select_option(preset)
    pg.wait_for_function(f"document.documentElement.getAttribute('data-preset') === '{preset}'")


def test_ledger_04_ui_flow_matches_api_and_export(page, tmp_path):
    exp = derive(INPUTS)
    open_demo(page)
    assert kpis(page) == [str(INPUTS["payment"]), str(exp["residual"]), str(exp["pending"])]
    assert page.locator(".bench svg.links path").count() == 2, "one selectable link per allocation"
    assert page.get_by_text("Quarantined duplicate").count() == exp["quarantined"]
    page.get_by_role("button", name="Policy A", exact=True).click()
    page.wait_for_selector("text=Draft · internal")
    assert page.url.endswith("#/approval")
    page.get_by_role("button", name="Submit for approval").click()
    page.wait_for_selector("text=Waiting for a second reviewer")
    assert page.get_by_role("button", name="Approve", exact=True).is_disabled()
    assert page.get_by_text("You prepared this batch; a different person must approve it.").is_visible()

    # all six presets while the review is open: the open batch and its state stay put
    batch_before = api(page, "/batches")["batches"][0]["id"]
    for preset in PRESETS:
        set_preset(page, preset)
        assert page.get_by_text("Waiting for a second reviewer").is_visible() and page.url.endswith("#/approval")
        assert no_overflow(page)
        shot(page, f"approval-review-open-{preset}")
    assert api(page, "/batches")["batches"][0]["id"] == batch_before
    set_preset(page, "porcelain")

    page.get_by_label("Acting as").select_option("approver")
    page.wait_for_function("document.querySelector('.demobar select').value === 'approver'")
    page.goto(BASE + "/#/approval")
    page.get_by_role("button", name="Approve", exact=True).click()
    page.wait_for_selector("text=Approved · not yet posted")
    assert "Ravi Menon" in page.locator(".approval").inner_text()
    page.get_by_role("button", name="Post simulated batch").click()
    page.wait_for_selector("text=Posted · simulated")
    b = api(page, "/batches")["batches"][0]
    assert b["status"] == "posted" and b["balance_hash"][:10] in page.locator(".card-aside .mono").first.inner_text()
    with page.expect_download() as dl:
        page.get_by_role("button", name="JSON", exact=True).click()
    path = tmp_path / "pack.json"
    dl.value.save_as(path)
    pack = json.loads(path.read_text())
    assert pack["summary"]["INR"]["allocated_minor"] == exp["allocated"] * 100 and pack["summary"]["INR"]["pending_receipt_minor"] == exp["pending"] * 100
    assert pack["batch"]["balance_hash"] == b["balance_hash"] and pack["export"]["simulated"] is True
    shot(page, "03-batch-approval-posted-1440")

    page.get_by_role("button", name="Reverse whole batch").click()
    page.wait_for_selector("text=Reversed · history kept")
    page.get_by_role("button", name="Replay batch").click()
    page.wait_for_selector("text=Posted · simulated")
    batches = api(page, "/batches")["batches"]
    assert [x["status"] for x in batches] == ["posted", "reversed"] and batches[0]["balance_hash"] == batches[1]["balance_hash"] == b["balance_hash"]
    assert page.locator(".timeline li").count() >= 1
    led = api(page, "/ledger")
    assert led["balances"]["INR"]["allocated_minor"] == exp["allocated"] * 100
    page.goto(BASE + "/#/workbench")
    page.wait_for_selector("text=Settled (simulated)")
    assert page.get_by_text("Posted (simulated)").count() == 1

    # one-click reset returns to the starting position
    page.get_by_label("Acting as").select_option("preparer")
    page.wait_for_function("document.querySelector('.demobar select').value === 'preparer'")
    page.get_by_role("button", name="Reset demo").click()
    page.wait_for_selector("text=Demo reset.")
    # wait for the fresh rehearsal started by the reset, not for the chip left over from the previous run
    page.wait_for_function("document.querySelector('.kpi-meta .kpi-l')?.innerText.startsWith('Rehearsal') && !document.body.innerText.includes('Posted (simulated)')")
    assert api(page, "/batches")["batches"] == [] and kpis(page) == ["1000", "0", "40"]


def test_ledger_03_ask_before_and_after_changed_evidence(page):
    open_demo(page)
    page.goto(BASE + "/#/exceptions")
    page.get_by_role("button", name="Ask why").click()
    page.get_by_role("button", name="Why is ₹40.00 pending when the payment balances?").click()
    page.wait_for_selector(".answer")
    first = page.locator(".answer").inner_text()
    assert "₹40.00 is held pending receipt" in first and "4 of 4 statements match the evidence" in first and "Rule planner · no model" in first
    assert page.locator(".path-i").all_inner_texts() == ["Position", "Order lines", "Allocations", "Duplicates"]
    shot(page, "ask-run-1-before-change")
    page.get_by_role("button", name=re.compile("Preview: Record goods received")).click()
    dlg = page.get_by_role("dialog")
    dlg.wait_for(state="visible")
    page.wait_for_selector(".dialog .tbl tbody tr td.r")
    cells = dlg.locator("tbody td.r").all_inner_texts()
    assert cells == ["₹40.00", "₹20.00"], "preview shows before and after without writing"
    assert api(page, "/ledger")["balances"]["INR"]["pending_receipt_minor"] == 4000
    dlg.get_by_role("button", name="Confirm change").click()
    dlg.wait_for(state="hidden")
    page.wait_for_function("document.querySelectorAll('.kpi-v')[2].innerText.includes('20')")
    assert kpis(page) == ["1000", "0", "20"], "the payment figures did not move"
    page.locator("#ask-q").fill("Why is ₹40 pending when the payment balances?")
    page.get_by_role("complementary", name="Ask LEDGER").get_by_role("button", name="Ask", exact=True).click()
    page.wait_for_selector(".answer")
    second = page.locator(".answer").inner_text()
    assert "₹20.00 is held pending receipt" in second and "Your question assumes something the records do not show" in second and "₹20.00" in second
    assert page.locator(".path-i").all_inner_texts() == ["Position", "Order lines", "Receipt history", "Allocations", "Duplicates"]
    assert page.locator(".path-new").all_inner_texts() == ["Receipt history"]
    shot(page, "ask-run-2-after-change")
    page.get_by_role("complementary", name="Ask LEDGER").get_by_role("button", name="Close", exact=True).click()
    page.goto(BASE + "/#/runs")
    page.wait_for_selector("text=Investigation")
    page.locator(".row", has_text="Investigation").first.click()
    page.wait_for_selector("text=Rules, no model")
    assert "receipt_history" in page.locator(".tbl").inner_text()
    shot(page, "runs-trace-1440")


def test_slider_previews_without_posting_and_diff_is_data_driven(page):
    open_demo(page, month_end=True)
    before = api(page, "/ledger")
    assert page.locator(".diff .count").inner_text() == "2"
    rows = page.locator(".diff tbody tr").all_inner_texts()
    assert any("BL-0002" in r and "-₹2.00" in r for r in rows) and any("BL-0003" in r and "\t2\t" in r for r in rows)
    slider = page.get_by_label(re.compile("Policy B amount tolerance"))
    slider.focus()
    for _ in range(12):
        page.keyboard.press("ArrowLeft")
    page.wait_for_function("document.querySelector('.diff .count') && document.querySelector('.diff .count').innerText === '1'")
    assert "₹0.00" in page.locator(".slider b").first.inner_text()
    after = api(page, "/ledger")
    assert after["balance_hash"] == before["balance_hash"] and after["input_hash"] == before["input_hash"], "preview changed nothing"
    assert api(page, "/batches")["batches"] == []
    page.get_by_role("button", name="Policy B · tolerant").click()
    assert page.get_by_text("Newly accepted by B").count() == 1
    shot(page, "01-payment-matching-month-end-policy-b-1440")
    # chart and its data table agree with the API
    page.goto(BASE + "/#/exceptions")
    page.get_by_role("button", name="Show data table").click()
    table = page.locator("table:has(caption)").inner_text()
    flow = [r for r in after["cashflow"] if r["currency"] == "INR"]
    for r in flow:
        v = r["due_minor"] or r["held_minor"]
        assert f"₹{v / 100:,.2f}" in table
    page.get_by_role("button", name="Show chart").click()
    label = page.locator("svg.chart").get_attribute("aria-label")
    assert all(f"₹{(r['due_minor'] or r['held_minor']) / 100:,.2f}" in label for r in flow)
    shot(page, "02-exception-review-month-end-1440")


def test_theme_switch_keeps_filters_selection_scroll_edits_and_running_work(page):
    open_demo(page, month_end=True)
    page.get_by_label("Filter bank lines").fill("BL-000")
    page.locator("[data-bank]").nth(1).click()
    page.get_by_role("button", name="Step through").click()
    page.wait_for_selector("text=Next step: snapshot")
    page.get_by_role("button", name=re.compile("Next step: snapshot")).click()
    page.wait_for_selector("text=Next step: duplicates")
    page.evaluate("window.scrollTo(0, 240)")
    run_before = api(page, "/runs")["runs"][0]
    row_top = page.evaluate("document.querySelectorAll('[data-bank]')[1].getBoundingClientRect().top")
    for preset in PRESETS:
        set_preset(page, preset)
        page.wait_for_timeout(200)
        assert page.get_by_label("Filter bank lines").input_value() == "BL-000"
        assert page.locator("[data-bank]").nth(1).get_attribute("aria-pressed") == "true"
        assert page.get_by_role("button", name=re.compile("Next step: duplicates")).is_visible()
        # presets differ slightly in label metrics; the browser's scroll anchoring keeps the content the user was reading in place
        assert abs(page.evaluate("window.scrollY") - 240) <= 12
        assert abs(page.evaluate("document.querySelectorAll('[data-bank]')[1].getBoundingClientRect().top") - row_top) <= 12
    run_after = api(page, "/runs")["runs"][0]
    assert run_after["id"] == run_before["id"] and run_after["status"] == "paused", "the paused run was not restarted or lost"
    page.get_by_role("button", name=re.compile("Next step: duplicates")).click()
    page.wait_for_selector("text=Next step: match a")
    page.get_by_role("button", name="Cancel").click()
    page.wait_for_selector("text=Cancelled")


def test_theme_persists_without_flash_and_studio_preview_undo_import(page, tmp_path):
    open_demo(page)
    page.get_by_role("button", name="Open appearance studio").click()
    dlg = page.get_by_role("dialog")
    dlg.get_by_role("radio", name="Orchid").click()
    assert page.evaluate("document.documentElement.dataset.preset") == "orchid" and dlg.get_by_text("Previewing").is_visible()
    dlg.get_by_role("button", name="Undo").click()
    assert page.evaluate("document.documentElement.dataset.preset") == "porcelain"
    dlg.get_by_role("radio", name="Orchid").click()
    dlg.get_by_label("Density").select_option("compact")
    dlg.get_by_label("Light or dark").select_option("dark")
    dlg.get_by_role("button", name="Keep").click()
    page.wait_for_function("!document.querySelector('.dialog .chip-info')")
    assert api(page, "/me")["prefs"]["appearance"]["preset"] == "orchid", "saved as a personal preference on the server"
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"version": 1, "preset": "orchid", "tokens": {"--text": "url(x)"}, "font_scale": 9}))
    dlg.locator("input[type=file]").set_input_files(str(bad))
    alert = dlg.get_by_role("alert")
    assert "unknown key" in alert.inner_text() and "font_scale" in alert.inner_text()
    good = tmp_path / "good.json"
    good.write_text(json.dumps({"version": 1, "preset": "blueprint", "mode": "dark", "contrast": "high", "density": "spacious", "motion": "off", "font_scale": 1.1, "accent": None}))
    dlg.locator("input[type=file]").set_input_files(str(good))
    page.wait_for_function("document.documentElement.dataset.preset === 'blueprint'")
    assert page.evaluate("getComputedStyle(document.querySelector('.btn')).transitionDuration") in ("0s", "0s, 0s, 0s"), "motion off removes transitions"
    dlg.get_by_role("button", name="Undo").click()
    assert page.evaluate("document.documentElement.dataset.preset") == "orchid"
    page.keyboard.press("Escape")
    # reload with the application bundle blocked: only the tiny boot script runs, and the saved theme is already applied
    page.route("**/assets/*.js", lambda r: r.abort())
    page.reload()
    page.wait_for_load_state("domcontentloaded")
    state = page.evaluate("[document.documentElement.dataset.preset, document.documentElement.dataset.scheme, document.documentElement.dataset.density, getComputedStyle(document.documentElement).getPropertyValue('--canvas').trim()]")
    assert state == ["orchid", "dark", "compact", "#211633"], state
    assert page.evaluate("getComputedStyle(document.body).backgroundColor") == "rgb(33, 22, 51)"
    page.errors.clear()
    page.unroute("**/assets/*.js")
    page.reload()
    page.wait_for_selector(".kpis")
    assert page.evaluate("document.documentElement.dataset.preset") == "orchid"
    page.get_by_role("button", name="Open appearance studio").click()
    page.get_by_role("dialog").get_by_role("button", name="Reset to workspace default").click()
    page.wait_for_function("document.documentElement.dataset.preset === 'porcelain'")
    assert "appearance" not in api(page, "/me")["prefs"]


def _contrast(fg, bg):
    def lum(c):
        r, g, b = [int(x) / 255 for x in re.findall(r"\d+", c)[:3]]
        f = lambda v: v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4  # noqa: E731
        return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)
    a, b = lum(fg), lum(bg)
    return (max(a, b) + 0.05) / (min(a, b) + 0.05)


PROBE = """() => {
  const bgOf = (el) => { for (let e = el; e; e = e.parentElement) { const c = getComputedStyle(e).backgroundColor; if (c && !c.includes('rgba(0, 0, 0, 0)') && c !== 'transparent') return c; } return getComputedStyle(document.documentElement).backgroundColor; };
  const pick = ['h1', '.kpi-v', '.kpi-l', '.row-sub', '.chip-ok', '.chip-warn', '.chip-danger', '.chip-info', '.btn-primary', '.btn-ghost', '.hint', '.eyebrow', '.top nav a.on', '.top nav a:not(.on)', '.step-done', '.group-h b', '.count'];
  return pick.map((s) => { const el = document.querySelector(s); if (!el) return null; const cs = getComputedStyle(el); return [s, cs.color, bgOf(el)]; }).filter(Boolean);
}"""


def test_six_presets_light_dark_rendered_contrast_and_screenshots(page):
    open_demo(page)
    seen = {}
    for preset in PRESETS:
        set_preset(page, preset)
        for mode in ("light", "dark"):
            page.get_by_role("button", name="Open appearance studio").click()
            page.get_by_role("dialog").get_by_label("Light or dark").select_option(mode)
            keep = page.get_by_role("dialog").get_by_role("button", name="Keep")
            if keep.is_enabled():
                keep.click()
            page.keyboard.press("Escape")
            page.wait_for_function(f"document.documentElement.dataset.scheme === '{mode}'")
            page.wait_for_timeout(250)
            probes = page.evaluate(PROBE)
            assert len(probes) >= 14
            for sel, fg, bg in probes:
                ratio = _contrast(fg, bg)
                assert ratio >= 4.5, f"{preset}/{mode} {sel}: {ratio:.2f} ({fg} on {bg})"
            seen[(preset, mode)] = page.evaluate("getComputedStyle(document.body).backgroundColor")
            assert no_overflow(page)
            assert page.locator(".bench svg.links path").count() == 2, "links are redrawn in every theme"
            shot(page, f"theme-{preset}-{mode}-1440")
    assert len(set(seen.values())) == 12, "twelve distinct canvases"


def test_high_contrast_reduced_motion_density_and_type_size(browser, server):
    ctx = browser.new_context(bypass_csp=True, viewport={"width": 1440, "height": 900}, reduced_motion="reduce")
    pg = ctx.new_page()
    open_demo(pg)
    assert pg.evaluate("document.documentElement.dataset.motion") == "reduced", "system reduced-motion is honoured by default"
    assert pg.evaluate("getComputedStyle(document.querySelector('.btn')).transitionDuration").startswith("0.06s")
    assert pg.evaluate("getComputedStyle(document.querySelector('.steps .step')).animationName") == "none"
    row_h = pg.evaluate("document.querySelector('.row').getBoundingClientRect().height")
    pg.get_by_role("button", name="Open appearance studio").click()
    d = pg.get_by_role("dialog")
    d.get_by_label("Contrast").select_option("high")
    d.get_by_label("Density").select_option("spacious")
    d.get_by_label(re.compile("Type size")).fill("1.3")
    d.get_by_role("button", name="Keep").click()
    pg.keyboard.press("Escape")
    assert pg.evaluate("getComputedStyle(document.documentElement).fontSize") == "20.8px"
    assert pg.evaluate("document.querySelector('.row').getBoundingClientRect().height") > row_h
    for sel, fg, bg in pg.evaluate(PROBE):
        assert _contrast(fg, bg) >= 7 or sel in (".btn-primary",) and _contrast(fg, bg) >= 4.5, (sel, fg, bg)
    assert no_overflow(pg)
    shot(pg, "high-contrast-spacious-130pct-1440")
    ctx.close()


def test_keyboard_operation_and_focus_management(page):
    open_demo(page)
    page.keyboard.press("Tab")
    assert page.evaluate("document.activeElement.className") == "skip"
    page.keyboard.press("Enter")
    assert page.evaluate("location.hash") == "#main"
    page.goto(BASE + "/#/workbench")
    page.locator("[data-bank]").first.focus()
    page.keyboard.press("Enter")
    assert page.locator("[data-bank]").first.get_attribute("aria-pressed") == "true"
    assert "Bank line BL-0001" in page.locator(".evidence").inner_text()
    link = page.locator("svg.links path").first
    link.focus()
    assert page.evaluate("document.activeElement.tagName") == "path"
    page.keyboard.press("Enter")
    assert link.get_attribute("aria-pressed") == "true" and "Match" in page.locator(".evidence").inner_text()
    assert "Allocation of ₹600.00 from BL-0001 to invoice 101" == link.get_attribute("aria-label")
    outline = page.evaluate("(() => { const b = document.querySelector('.btn'); b.focus(); return getComputedStyle(b).outlineStyle + ' ' + getComputedStyle(b).outlineWidth; })()")
    page.keyboard.press("Tab")
    page.keyboard.press("Shift+Tab")
    assert page.evaluate("getComputedStyle(document.activeElement).outlineWidth") == "3px", outline
    opener = page.get_by_role("button", name="Open appearance studio")
    opener.focus()
    page.keyboard.press("Enter")
    page.get_by_role("dialog").wait_for()
    assert page.evaluate("document.querySelector('.dialog').contains(document.activeElement)")
    for _ in range(40):
        page.keyboard.press("Tab")
        assert page.evaluate("document.querySelector('.dialog').contains(document.activeElement)"), "focus stays inside the dialog"
    page.keyboard.press("Escape")
    assert page.evaluate("document.activeElement.getAttribute('aria-label')") == "Open appearance studio", "focus returns to the opener"
    # the tolerance slider is operable from the keyboard and announces its value
    s = page.get_by_label(re.compile("Policy B amount tolerance"))
    s.focus()
    page.keyboard.press("ArrowRight")
    assert s.get_attribute("aria-valuetext") == "₹5.50"


@pytest.mark.parametrize("width", [390, 768, 1440])
def test_responsive_screens_have_no_overflow_or_overlap(browser, server, width):
    ctx = browser.new_context(bypass_csp=True, viewport={"width": width, "height": 900}, has_touch=width < 800, is_mobile=width < 500)
    pg = ctx.new_page()
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    open_demo(pg, month_end=True)
    for name, route in [("01-payment-matching", "workbench"), ("02-exception-review", "exceptions"), ("03-batch-approval", "approval"), ("04-import", "imports"), ("05-settings", "settings")]:
        pg.goto(BASE + f"/#/{route}")
        pg.wait_for_selector("h1")
        pg.wait_for_timeout(350)
        assert no_overflow(pg), f"{route} overflows horizontally at {width}px"
        rects = pg.evaluate("Array.from(document.querySelectorAll('main#main > *')).map(e => { const r = e.getBoundingClientRect(); return [r.top + scrollY, r.bottom + scrollY]; })")
        for (_, bottom), (top, _) in zip(rects, rects[1:], strict=False):
            assert top >= bottom - 1, f"{route}: sections overlap at {width}px"
        clipped = pg.evaluate("Array.from(document.querySelectorAll('.kpi-v, h1, .btn')).filter(e => e.scrollWidth > e.clientWidth + 2 && getComputedStyle(e).overflow !== 'visible').length")
        assert clipped == 0
        shot(pg, f"{name}-{width}")
    pg.goto(BASE + "/#/workbench")
    if width < 1100:
        assert pg.locator("svg.links path").count() == 0 and pg.locator(".alloc").count() >= 2, "narrow layout lists allocations as text instead of drawing links"
    if width < 720:
        assert pg.locator(".tabbar").is_visible() and not pg.locator(".top nav").is_visible()
        small = pg.evaluate("Array.from(document.querySelectorAll('.btn, .row, .tabbar a, select, .seg button')).filter(e => e.offsetParent && e.getBoundingClientRect().height < 43.5).map(e => e.className + ':' + Math.round(e.getBoundingClientRect().height))")
        assert small == [], f"touch targets under 44px: {small[:5]}"
        pg.locator(".tabbar a", has_text="Exception").click()
        pg.wait_for_selector("h1:has-text('Exception review')")
    assert errors == []
    ctx.close()


def test_empty_denied_offline_stale_and_presenter_states(page):
    # fresh workspace created through the UI: empty, no sample records
    page.goto(BASE + "/")
    page.get_by_role("button", name="New workspace").click()
    page.get_by_label("Workspace name").fill("Fresh Co")
    page.get_by_label("Your name").fill("Nia")
    page.get_by_label("Email").fill(f"nia-{int(time.time() * 1000)}@example.test")
    page.get_by_label(re.compile("Password")).fill("a-long-passphrase")
    page.get_by_role("button", name="Create an empty workspace").click()
    page.wait_for_selector("text=This workspace has no records yet")
    assert api(page, "/ledger")["bank_lines"] == []
    shot(page, "state-empty-workspace")
    page.goto(BASE + "/#/approval")
    page.wait_for_selector("text=No batch yet")
    page.goto(BASE + "/#/settings")
    page.wait_for_selector("text=No model provider")
    assert page.get_by_text("LEDGER has no bank, ERP or payment writer").is_visible(), "unavailable functions are stated plainly"
    page.get_by_role("button", name="Sign out").click()
    page.wait_for_selector("text=Rehearse the close before you post it.")

    open_demo(page, month_end=True)
    # stale: data changes after the rehearsal
    api(page, "/actions/apply", "POST", {"action": "record_receipt", "params": {"po_number": "77", "line_no": "1", "qty": "1"}})
    page.get_by_role("button", name="Refresh", exact=True).click()
    page.wait_for_selector("text=Ledger data changed after this rehearsal")
    assert page.get_by_role("button", name="Policy A", exact=True).is_disabled()
    shot(page, "state-stale-rehearsal")
    # offline with retry
    page.route("**/api/ledger", lambda r: r.abort())
    page.get_by_role("button", name="Refresh", exact=True).click()
    page.wait_for_selector("text=Showing the last data received")
    assert page.locator(".kpis").is_visible(), "last data stays on screen"
    shot(page, "state-offline")
    page.unroute("**/api/ledger")
    page.locator(".offline").get_by_role("button", name="Retry").click()
    page.wait_for_selector(".offline", state="detached")
    # denied: viewer cannot run or draft; presenter view hides names and images
    page.get_by_label("Acting as").select_option("viewer")
    page.wait_for_function("document.querySelector('.demobar select').value === 'viewer'")
    assert page.get_by_role("button", name="Run rehearsal").is_disabled() and page.get_by_label(re.compile("Policy B amount tolerance")).is_disabled()
    page.get_by_label("Acting as").select_option("presenter")
    page.wait_for_selector("text=Presenter view · details hidden")
    body = page.locator(".bench").inner_text()
    assert "Supplier" not in body and "Party " in body and "hidden in presenter view" in body
    page.locator("[data-inv]").first.click()
    page.wait_for_selector("text=The page image is hidden in this view.")
    shot(page, "state-presenter-view")
    page.errors.clear()


def test_import_through_the_ui_preview_correct_commit(page, tmp_path):
    open_demo(page)
    page.goto(BASE + "/#/imports")
    f = tmp_path / "extra.csv"
    f.write_text("line_id,posting_date,amount,currency,counterparty,reference\nBL-9,2026-11-30,12.345,INR,Supplier Q,INV Q-1\nBL-10,2026-11-30,90.00,INR,Supplier Q,INV Q-2\n")
    page.locator("input[type=file]").set_input_files(str(f))
    page.wait_for_selector("text=finer than INR minor units")
    assert page.get_by_role("button", name="Commit 1 row(s)").is_visible()
    page.get_by_role("button", name="Correct").first.click()
    page.get_by_role("dialog").get_by_label("amount").fill("12.35")
    page.get_by_role("dialog").get_by_role("button", name="Save correction").click()
    page.wait_for_selector("text=Human correction")
    shot(page, "04-import-preview-corrected-1440")
    page.get_by_role("button", name="Commit 2 row(s)").click()
    page.wait_for_selector("text=Committed 2 record(s)")
    assert len(api(page, "/ledger")["bank_lines"]) == 3
    page.goto(BASE + "/#/history")
    page.wait_for_selector("text=import correct row")


def test_pages_are_served_with_a_restrictive_content_security_policy(server):
    """The browser contexts above bypass CSP only so Playwright can evaluate probes; the header itself is checked here."""
    r = httpx.get(BASE + "/")
    csp = r.headers["content-security-policy"]
    assert "script-src 'self'" in csp and "unsafe-eval" not in csp and "frame-ancestors 'none'" in csp
    assert "<script src=\"/boot.js\">" in r.text and "onclick" not in r.text, "no inline script is needed"
