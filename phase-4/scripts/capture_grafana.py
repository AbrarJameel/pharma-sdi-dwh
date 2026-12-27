"""Real screenshots of the running Grafana (docker compose up) -> docs/img/gf_*.png, used by the report and the Excel files.

    python scripts/capture_grafana.py            needs: pip install playwright + Microsoft Edge or Chrome
"""
import base64
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from playwright.sync_api import sync_playwright

IMG = Path(__file__).resolve().parents[1] / "docs" / "img"
URL = os.getenv("GRAFANA_URL", "http://localhost:3000")
AUTH = os.getenv("GRAFANA_USER", "admin") + ":" + os.getenv("GF_SECURITY_ADMIN_PASSWORD", "admin")
SUFFIX = os.getenv("SHOT_SUFFIX", "")     # e.g. _R1: keep the state after refresh 1 as evidence
SHOTS = {  # file: (dashboard path, height)
    "gf_inv_control.png": ("inv-bi-control", 1700), "gf_inv_stock.png": ("inv-bi-stock", 1560), "gf_inv_expiry.png": ("inv-bi-expiry", 1240),
    "gf_inv_fefo.png": ("inv-bi-fefo", 900), "gf_inv_position.png": ("inv-bi-position?var-wh=WH006&var-med=MED007", 900),
    "gf_inv_position_stockout.png": ("inv-bi-position?var-wh=WH002&var-med=MED022", 900), "gf_inv_de.png": ("inv-de", 1300),
    # Phase 3
    "gf_trc_control.png": ("trc-bi-control", 1640), "gf_trc_live.png": ("trc-bi-live", 2320), "gf_trc_carrier.png": ("trc-bi-carrier", 1500),
    "gf_trc_lot.png": (f"trc-bi-lot?var-lot={os.getenv('LOT', 'WHLOT-0000999')}", 1360), "gf_trc_de.png": ("trc-de", 1300),
    # Phase 4
    "gf_ent_360.png": ("ent-bi-360", 2740), "gf_ent_de.png": ("ent-de", 2080)}


def shot(item):
    name, (path, h) = item
    with sync_playwright() as p:
        b = p.chromium.launch(channel=os.getenv("BROWSER_CHANNEL", "msedge"))
        pg = b.new_context(viewport={"width": 1600, "height": h}, device_scale_factor=1.5,
                           extra_http_headers={"Authorization": "Basic " + base64.b64encode(AUTH.encode()).decode()}).new_page()
        pg.goto(f"{URL}/d/{path}{'&' if '?' in path else '?'}kiosk&theme=light&refresh=", wait_until="networkidle", timeout=60000)
        calm = 0
        while calm < 4:          # the refresh button reads "Cancel" while any panel still loads
            pg.wait_for_timeout(700)
            calm = 0 if pg.get_by_text("Cancel", exact=True).count() or not pg.get_by_text("Refresh", exact=True).count() else calm + 1
        name = name.replace(".png", SUFFIX + ".png")
        pg.screenshot(path=str(IMG / name))
        b.close()
    return name


if __name__ == "__main__":
    todo = {k: v for k, v in SHOTS.items() if len(sys.argv) < 2 or any(a in k for a in sys.argv[1:])}
    with ThreadPoolExecutor(2) as ex:
        for n in ex.map(shot, todo.items()):
            print("saved", n)
