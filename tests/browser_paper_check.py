"""Explicit offline Chrome check of the generated paper account report."""

import argparse
from pathlib import Path

from playwright.sync_api import sync_playwright


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, default=Path("charts/paper/strategy-review.html"))
    args = parser.parse_args()
    path = args.report.resolve()
    if not path.exists():
        raise SystemExit(
            "Generate it offline: python examples/paper_report.py "
            "--output charts/paper/strategy-review.html"
        )
    output = Path("charts/paper/visual-checks")
    output.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(viewport={"width": 1280, "height": 950}, device_scale_factor=1)
        errors = []
        page.on("pageerror", lambda err: errors.append(str(err)))
        page.route(
            "**/*",
            lambda route: (
                route.continue_() if route.request.url.startswith("file:") else route.abort()
            ),
        )
        page.goto(path.as_uri())
        page.locator("#overview-metrics .kpi dd").first.wait_for()
        assert page.locator("#overview-metrics .kpi").count() == 4
        assert page.get_by_role("heading", name="Session summary").is_visible()
        assert page.locator("canvas").count() == 1
        page.emulate_media(media="print")
        assert page.get_by_role("heading", name="Session summary").is_visible()
        assert not page.locator("#portfolio-details").is_visible()
        page.emulate_media(media="screen")
        page.get_by_text("Show full report", exact=True).click()
        page.locator("#positions").wait_for()
        assert page.locator("#fields").is_visible()
        page.emulate_media(media="print")
        assert page.locator("#fields").is_visible()
        assert not page.get_by_text("Hide full report", exact=True).is_visible()
        page.emulate_media(media="screen")
        options = page.locator("#run-select option").count()
        if options:
            page.select_option("#run-select", index=0)
            page.select_option("#run-select", index=options - 1)
            assert page.locator("#run-orders table").count() <= 1
            page.locator("section").filter(has=page.locator("#run-select")).screenshot(
                path=str(output / "strategy-runs-desktop.png")
            )
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.locator("main").evaluate("el => el.scrollWidth <= el.clientWidth")
        page.screenshot(path=str(output / "account-mobile.png"), full_page=True)
        page.set_viewport_size({"width": 1280, "height": 950})
        page.screenshot(path=str(output / "account-desktop.png"), full_page=True)
        assert not errors, errors
        browser.close()
    print("PASS: standalone summary, full report, run selection, mobile width and no JS errors")


if __name__ == "__main__":
    main()
