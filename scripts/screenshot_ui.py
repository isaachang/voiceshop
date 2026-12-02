"""Capture UI screenshots for docs/slides (needs a running UI: scripts/run_ui.sh).
Uses the locally installed Google Chrome through Playwright (channel="chrome").

  python scripts/screenshot_ui.py "What's the current price of the LEGO Classic World Fun set?" docs/img/ui_live_price.png
"""
import sys
import time
from urllib.parse import quote

from playwright.sync_api import sync_playwright

query = sys.argv[1] if len(sys.argv) > 1 else "Recommend an eco-friendly wooden toy for my two year old under twenty dollars"
out = sys.argv[2] if len(sys.argv) > 2 else "docs/img/ui.png"
tab = sys.argv[3] if len(sys.argv) > 3 else None

with sync_playwright() as p:
    b = p.chromium.launch(channel="chrome", headless=True)
    page = b.new_page(viewport={"width": 1500, "height": 1300}, device_scale_factor=1)
    page.goto(f"http://localhost:8501/?q={quote(query)}", wait_until="networkidle", timeout=120000)
    page.wait_for_selector("text=Recommendation", timeout=180000)
    time.sleep(2)
    if tab:
        page.get_by_role("tab", name=tab).click()
        time.sleep(1)
        for exp in page.locator("[data-testid='stExpander'] summary").all()[:0]:
            exp.click()
    page.screenshot(path=out, full_page=True)
    b.close()
print("saved", out)
