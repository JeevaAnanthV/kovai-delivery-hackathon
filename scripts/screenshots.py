"""Screenshots of the replay page at a few moments of the mission, for the README (docs/img/)."""
from __future__ import annotations

import os
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
PAGE = (ROOT / "docs" / "replay" / "index.html").as_uri()
SHOTS = {120: "replay-t120-storm-hold.png", 206: "replay-t206-clear-flying.png", 268: "replay-t268-one-way-trips.png", 999: "replay-t999-final.png"}


def main() -> None:
    exe = os.environ.get("CHROMIUM_PATH")  # optional: a specific Chromium binary
    out = ROOT / "docs" / "img"
    out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=exe) if exe else p.chromium.launch()
        page = browser.new_page(viewport={"width": 1600, "height": 960}, device_scale_factor=1.5)
        for t, name in SHOTS.items():
            page.goto(f"{PAGE}?t={t}")
            page.wait_for_timeout(400)
            page.screenshot(path=str(out / name))
            print("wrote", out / name)
        browser.close()


if __name__ == "__main__":
    sys.exit(main())
