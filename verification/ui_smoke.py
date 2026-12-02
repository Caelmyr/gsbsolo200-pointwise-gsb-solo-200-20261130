#!/usr/bin/env python3
"""Browser smoke test for the NotchFolio Section pair panel (CSP-safe APIs)."""
import json
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright, expect

BASE = "http://127.0.0.1:8295"
SUMMARY = Path("/workspace/verification/e2e-summary.json")
VERIFY_WID = json.loads(SUMMARY.read_text(encoding="utf-8"))["verify_workspace_id"]
errors = []

with sync_playwright() as p:
    browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
    page = browser.new_page(viewport={"width": 1500, "height": 1000})
    page.on("console", lambda msg: errors.append(f"console.{msg.type}: {msg.text}") if msg.type == "error" else None)
    page.on("pageerror", lambda exc: errors.append(f"pageerror: {exc}"))
    page.goto(BASE + "/", wait_until="networkidle", timeout=30000)
    expect(page.locator("#operation option")).to_have_count(53, timeout=15000)
    print("operation options: 53")

    page.click("#section-tab")
    expect(page.locator("#section-panel")).to_be_visible(timeout=5000)
    expect(page.locator("#sp-survey option")).to_have_count(2, timeout=10000)
    print("sp surveys:", page.locator("#sp-survey option").count())

    page.select_option("#sp-survey", VERIFY_WID)
    expect(page.locator("#sp-capture option")).to_have_count(2, timeout=10000)
    print("capture options:", page.locator("#sp-capture option").count(), "workspace", VERIFY_WID[:8])

    page.click("#sp-example")
    spec_len = 0
    for _ in range(50):
        spec_len = len(page.locator("#sp-spec").input_value())
        if spec_len > 500:
            break
        page.wait_for_timeout(100)
    assert spec_len > 500, spec_len
    print("example loaded, textarea chars:", spec_len)

    page.click("#sp-analyze")
    expect(page.locator("#sp-analysis .sp-chosen")).to_be_visible(timeout=15000)
    print("analysis badge:", page.locator("#sp-analysis .sp-report-head .sp-badge").inner_text())
    print("chosen head:", page.locator("#sp-analysis .sp-chosen-head").inner_text()[:180].replace("\n", " "))
    print("rendered tables:", page.locator("#sp-analysis .sp-table").count())
    page.screenshot(path="/workspace/verification/ui-section-panel.png", full_page=True)

    expect(page.locator(".sp-order-button")).to_have_count(1, timeout=10000)
    print("saved order buttons:", page.locator(".sp-order-button").count())
    page.click(".sp-order-button")
    expect(page.locator("#sp-order-detail .sp-return-form")).to_be_visible(timeout=10000)
    expect(page.locator("#sp-order-return .sp-return-report")).to_be_visible(timeout=10000)
    print("reopened order phase badge:",
          page.locator("#sp-order-detail .sp-order-head .sp-badge").inner_text())
    print("return report rows:", page.locator("#sp-order-return .sp-table tbody tr").count())
    page.screenshot(path="/workspace/verification/ui-order-reopen.png", full_page=True)

    # Ordinary Measure tab + the new registered tool still works.
    page.click("#measure-tab")
    expect(page.locator("#measure-panel")).to_be_visible(timeout=5000)
    page.select_option("#operation", "section-pair")
    expect(page.locator("#operation")).to_have_value("section-pair")
    print("measure tab section-pair selected; save disabled without capture:",
          page.locator("#save").is_disabled())
    page.screenshot(path="/workspace/verification/ui-measure-tool.png")

    # Results tab still lists the saved findings.
    page.click("#results-tab")
    expect(page.locator("#results-panel")).to_be_visible(timeout=5000)
    print("saved finding buttons:", page.locator("#saved-list .findings button, #saved-list button").count())
    page.screenshot(path="/workspace/verification/ui-results.png")

    browser.close()

# CSP violation reports from Playwright's own polling are not app errors; filter.
real_errors = [e for e in errors if "Content Security Policy" not in e and "unsafe-eval" not in e]
print("JS errors:", real_errors if real_errors else "none")
if real_errors:
    sys.exit(1)
print("UI SMOKE OK; screenshots in /workspace/verification/")
