"""Draws docs/img/ent_constellation.png and ent_architecture.png (Phase 4)."""
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch

IMG = Path(__file__).resolve().parents[1] / "docs" / "img"
C = {"sales": "#DCE9FB", "inv": "#FDE9C8", "trc": "#DDF2E3", "ent": "#E6DDF8", "dim": "#FFFFFF", "live": "#FBE0D9"}
E = {"sales": "#2F6FC4", "inv": "#C97A12", "trc": "#2E8B57", "ent": "#6B4BB8", "dim": "#56616C", "live": "#C4502F"}


def box(ax, x, y, w, h, head, body="", k="dim", fs=8.4, lw=1.2):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0,rounding_size=.8", fc=C[k], ec=E[k], lw=lw, zorder=3))
    n = body.count("\n") + 1 if body else 0
    ax.text(x + w / 2, y + h / 2 + n * 1.25, head, ha="center", va="center", fontsize=fs + .7, weight="bold", color="#12355b", zorder=4)
    if n:
        ax.text(x + w / 2, y + h / 2 - 1.5, body, ha="center", va="center", fontsize=fs, color="#222", linespacing=1.25, zorder=4)


def frame(ax, x, y, w, h, title, k):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0,rounding_size=1.2", fc="none", ec=E[k], lw=1.4, ls="--", zorder=1))
    ax.text(x + 1.5, y + h - 1.8, title, ha="left", va="top", fontsize=9.6, weight="bold", color=E[k])


def arrow(ax, a, b, col="#56616C", lw=1.6):
    ax.add_patch(FancyArrowPatch(a, b, arrowstyle="-|>", mutation_scale=13, lw=lw, color=col, shrinkA=0, shrinkB=0, zorder=2))


def constellation():
    f, ax = plt.subplots(figsize=(16.5, 7.4)); ax.set_xlim(-.6, 168.6); ax.set_ylim(-.6, 79); ax.axis("off")
    frame(ax, 0, 53, 50, 25, "Sales & demand (Phase 1)", "sales"); box(ax, 2, 55, 22, 16, "FactPharmacySales", "1 row = 1 sale", "sales"); box(ax, 26, 55, 22, 16, "FactHospitalDemand", "1 row = 1 medicine in\n1 hospital in 1 month", "sales")
    frame(ax, 0, 27, 50, 25, "Inventory (Phase 2)", "inv"); box(ax, 2, 29, 15, 16, "FactInventory\nSnapshot", "", "inv"); box(ax, 17.7, 29, 15, 16, "FactInbound\nDelivery", "", "inv"); box(ax, 33.4, 29, 14.8, 16, "FactManufac-\nturingBatch", "", "inv")
    frame(ax, 0, 0, 50, 26, "Cold chain (Phase 3)", "trc"); box(ax, 2, 10.6, 22, 8.6, "FactSensorReading", "", "trc"); box(ax, 26, 10.6, 22, 8.6, "FactHourlyExposure", "", "trc"); box(ax, 2, 1.2, 22, 8.6, "FactExcursionEvent", "", "trc"); box(ax, 26, 1.2, 22, 8.6, "FactLotExposure", "", "trc")
    ax.text(74.5, 77, "Shared dimensions", ha="center", va="top", fontsize=10, weight="bold", color="#12355b")
    for y, (h, b) in zip((62, 49.5, 37, 24.5, 12, -.5), (("DimMedicine", "sales · stock · cold chain"), ("DimDate", "all facts"), ("DimWarehouse", "sales · stock · cold chain"), ("DimBatch", "stock · cold chain"), ("DimCarrier", "deliveries · cold chain"), ("BridgeHospitalSupply", "NEW: which warehouse\nsupplies which hospital"))):
        box(ax, 62, y + 1, 25, 10.4, h, b, "ent" if "NEW" in b else "dim", 8)
    for y in (65.5, 39.5, 13):
        ax.plot([50, 56], [y, y], color="#56616C", lw=1.6, zorder=1)
    ax.plot([56, 56], [5.8, 68.2], color="#56616C", lw=1.6, zorder=1)
    for y in (68.2, 55.7, 43.2, 30.7, 18.2, 5.8):
        ax.plot([56, 62], [y, y], color="#56616C", lw=1.1, zorder=1); ax.plot([87, 93], [y, y], color="#56616C", lw=1.1, zorder=1)
    ax.plot([93, 93], [5.8, 68.2], color="#56616C", lw=1.6, zorder=1)
    frame(ax, 100, 27, 40, 51, "Enterprise (Phase 4)", "ent")
    box(ax, 102, 56, 36, 15, "FactNetworkMonth", "1 row = 1 medicine in 1 warehouse\nin 1 month: supply, stock, demand,\ncold chain side by side", "ent", 8)
    box(ax, 102, 29, 36, 15, "FactInventoryDecision", "1 row = 1 medicine in 1 warehouse\nafter 1 refresh: safe stock, need,\naction, priority", "ent", 8)
    arrow(ax, (93, 63.5), (102, 63.5)); arrow(ax, (93, 36.5), (102, 36.5)); arrow(ax, (120, 56), (120, 44), E["ent"]); ax.text(121.5, 50, "safe stock =\nbook stock – blocked", fontsize=8, va="center", color=E["ent"], weight="bold")
    frame(ax, 100, 0, 40, 25, "Live (24/7)", "live"); box(ax, 102, 2, 36, 15, "FactLiveEvent", "1 row = 1 live event (sale, shipment,\nstock count, batch, sensor reading)", "live", 8); arrow(ax, (93, 9.5), (102, 9.5)); arrow(ax, (120, 29), (120, 17), E["live"]); ax.text(121.5, 23.2, "carries out the plan", fontsize=8, va="center", color=E["live"], weight="bold")
    box(ax, 147, 50, 21, 26, "Dashboard 20", "360° inventory\nintelligence\n(business)", "ent", 8.6); box(ax, 147, 14, 21, 26, "Dashboard 21", "health of the whole\ndata platform\n(engineering)", "live", 8.6); arrow(ax, (140, 63), (147, 63), E["ent"]); arrow(ax, (140, 27), (147, 27), E["live"])
    f.savefig(IMG / "ent_constellation.png", dpi=190, bbox_inches="tight", facecolor="white", pad_inches=.04)


def architecture():
    f, ax = plt.subplots(figsize=(14, 4.3)); ax.set_xlim(-.6, 168.6); ax.set_ylim(0, 51); ax.axis("off")
    ax.text(0, 50.5, "ent_99_enterprise_master: one click", fontsize=10, weight="bold", color="#12355b", va="top")
    steps = [("Generate", "new quarter,\n7 files", "dim"), ("Batch files", "check, load", "dim"), ("Sales stream", "live sales", "dim"), ("Sales mart", "sdi_03", "sales"), ("Inventory mart", "inv_04", "inv"), ("Sensor stream", "iot_05", "dim"), ("Cold-chain mart", "trc_06", "trc")]
    for i, (h, b, k) in enumerate(steps):
        box(ax, i * 24, 33, 20.5, 12, h, b, k, 8.2)
        if i:
            arrow(ax, (i * 24 - 3.5, 39), (i * 24, 39))
    for i, k in ((3, "sales"), (4, "inv"), (6, "trc")):
        box(ax, i * 24, 19.5, 20.5, 8, "sensor", 'waits for "ready"', k, 7.6); arrow(ax, (i * 24 + 10.2, 33), (i * 24 + 10.2, 27.5), E[k])
    box(ax, 0, 19.5, 44, 8, "ent_07 starts together with the refresh", "its sensors hold it back", "ent", 7.8)
    arrow(ax, (44, 23.5), (72, 23.5), E["ent"])
    for i, (h, b) in enumerate((("Join", "each fact summed\nfirst, then joined"), ("Decide", "safe stock,\npatients first"), ("Forecast", "3 plans, 40 days"), ("Check", "14 cross-mart checks,\n6 safety rules"), ("Publish", "Parquet, Postgres"))):
        box(ax, 34 + i * 27, 4, 23, 11, h, b, "ent", 8)
        if i:
            arrow(ax, (34 + i * 27 - 4, 9.5), (34 + i * 27, 9.5), E["ent"])
    for i in (3, 4, 6):
        ax.plot([i * 24 + 10.2] * 2, [19.5, 17.3], color=E["ent"], lw=1.6)
    ax.plot([45.5, 154.2], [17.3, 17.3], color=E["ent"], lw=1.6); arrow(ax, (45.5, 17.3), (45.5, 15), E["ent"])
    box(ax, 0, 4, 28, 11, "Simulator (24/7)", "5 producers, 1 writer,\nrestarts by itself", "live", 7.8)
    ax.plot([153.5, 153.5], [4, 1.2], color=E["live"], lw=1.6); ax.plot([14, 153.5], [1.2, 1.2], color=E["live"], lw=1.6); arrow(ax, (14, 1.2), (14, 4), E["live"]); ax.text(84, 2, "the live simulation carries out the new plan", ha="center", fontsize=8, color=E["live"], weight="bold", va="bottom")
    f.savefig(IMG / "ent_architecture.png", dpi=190, bbox_inches="tight", facecolor="white", pad_inches=.04)


if __name__ == "__main__":
    constellation(); architecture(); print("drawn")
