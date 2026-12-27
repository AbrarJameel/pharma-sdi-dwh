"""Draws docs/img/trc_architecture.png, trc_star_schema.png (Excel) and trc_star_report.png (compact, for the report)."""
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch

IMG = Path(__file__).resolve().parents[1] / "docs" / "img"
C = {"src": "#E8F0FA", "ing": "#FDF3DC", "dwh": "#E4F4EA", "gold": "#F1E9FA", "bi": "#FBE6E3", "dim": "#E8F0FA", "fact": "#FDE9C8", "old": "#EEF1F4"}


def box(ax, x, y, w, h, head, body, col, fs=9):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0,rounding_size=.8", fc=col, ec="#7C8894", lw=1))
    ax.text(x + w / 2, y + h - 1.6, head, ha="center", va="top", fontsize=fs + 1, weight="bold", color="#12355b")
    ax.text(x + w / 2, y + h - 5.2, body, ha="center", va="top", fontsize=fs, color="#222", linespacing=1.35)


def arrow(ax, a, b, col="#56616C"):
    ax.add_patch(FancyArrowPatch(a, b, arrowstyle="-|>", mutation_scale=13, lw=1.4, color=col, shrinkA=0, shrinkB=0))


def architecture():
    f, ax = plt.subplots(figsize=(15, 5.0))
    ax.set_xlim(0, 150); ax.set_ylim(0, 50); ax.axis("off")
    box(ax, 0, 28, 24, 20, "Batch files", "01 medicine master\n03 deliveries\n04 warehouse lots\n07 sensor history", C["src"])
    box(ax, 0, 3, 24, 20, "Sensor stream", "07 live readings\nwarehouse sensors and\ntransport loggers\nevery 2 minutes", C["src"])
    box(ax, 31, 28, 24, 20, "File watcher", "sdi_01: checks every row,\nbad rows go to a reject file,\nfile hash stops double loads", C["ing"])
    box(ax, 31, 3, 24, 20, "Micro-batches", "iot_05: range check against\nthe medicine limits,\nalert at once,\nnewest state per sensor", C["ing"])
    box(ax, 62, 3, 24, 45, "Warehouse (DuckDB)", "trc_06: only new rows\n\nFactSensorReading\nFactHourlyExposure\nFactExcursionEvent\nFactLotExposure\n\n+ shared dimensions\nand facts of Phases 1, 2\n\nquality checks", C["dwh"])
    box(ax, 93, 3, 24, 45, "Results (gold)", "19 result tables:\nlots to block, sensor plan,\ncarrier score, heat maps,\nlot passport\n\n4 rules must hold,\nor nothing is published\n\nParquet files and\nPostgres tables", C["gold"])
    box(ax, 124, 28, 26, 20, "Power BI", "final business dashboard\n4 pages, reads the\nParquet result tables", C["bi"])
    box(ax, 124, 3, 26, 20, "Grafana", "live view every 10 seconds\ndashboards 15 to 19", C["bi"])
    for a, b in (((24, 38), (31, 38)), ((24, 13), (31, 13)), ((55, 38), (62, 38)), ((55, 13), (62, 13)), ((86, 25), (93, 25)), ((117, 38), (124, 38)), ((117, 13), (124, 13))):
        arrow(ax, a, b)
    f.savefig(IMG / "trc_architecture.png", dpi=150, bbox_inches="tight", facecolor="white", pad_inches=.05)


def star():
    f, ax = plt.subplots(figsize=(15, 9.2))
    ax.set_xlim(0, 150); ax.set_ylim(0, 92); ax.axis("off")
    facts = {"r": (37, 62, "FactSensorReading", "1 row = 1 reading\ntemperature, humidity, shock,\nbattery, limits, deviation"), "h": (83, 62, "FactHourlyExposure", "1 row = 1 sensor in 1 hour\nmin/avg/max, minutes outside,\ndegree-hours"),
             "e": (37, 26, "FactExcursionEvent", "1 row = 1 alarm, 1 sensor\nstart, detected, end,\npeak, mean kinetic temp."), "l": (83, 26, "FactLotExposure", "1 row = 1 lot in 1 alarm\npacks and value exposed,\ndecision for QA")}
    dims = {"DimDevice": (0, 76, "new", "sensor or logger"), "DimStorageZone": (0, 60, "new", "room, limits, sensor yes/no"), "DimVehicle": (0, 44, "new", "carrier x transport mode"), "DimTelemetryProfile": (0, 28, "new", "7 flags (junk)"),
            "DimDate / DimHour": (59, 82, "old", "date is shared, hour is new"), "DimWarehouse": (124, 76, "old", "shared (Phase 2)"), "DimMedicine": (124, 60, "old", "shared (Phase 1, SCD2)"), "DimBatch": (124, 44, "old", "shared (Phase 2)"), "DimCarrier": (124, 28, "old", "shared (Phase 2)")}
    links = {"r": ["DimDevice", "DimStorageZone", "DimVehicle", "DimTelemetryProfile", "DimDate / DimHour"], "h": ["DimDate / DimHour"], "e": ["DimDevice", "DimStorageZone", "DimVehicle"], "l": ["DimWarehouse", "DimMedicine", "DimBatch", "DimCarrier"]}
    W, H, w, h = 30, 18, 26, 9
    for k, ds in links.items():
        x, y = facts[k][:2]
        for d in ds:
            dx, dy = dims[d][:2]
            if dx < x and dx < 30:
                ax.plot([dx + w, x], [dy + h / 2, y + H / 2], color="#A9B4BF", lw=1.1, zorder=0)
            elif dx > 110:
                ax.plot([dx, x + W], [dy + h / 2, y + H / 2], color="#A9B4BF", lw=1.1, zorder=0)
            else:
                ax.plot([dx + 16, x + W / 2], [dy, y + H], color="#A9B4BF", lw=1.1, zorder=0)
    arrow(ax, (67, 71), (83, 71)); arrow(ax, (52, 62), (52, 44)); arrow(ax, (67, 35), (83, 35))
    ax.text(75, 72.3, "per hour", ha="center", fontsize=8.5); ax.text(53, 52, "consecutive readings\noutside the limit", fontsize=8.5, va="center"); ax.text(75, 36.3, "stock that day", ha="center", fontsize=8.5)
    for x, y, t, b in facts.values():
        box(ax, x, y, W, H, t, b, C["fact"], 9)
    for t, (x, y, kind, b) in dims.items():
        ax.add_patch(FancyBboxPatch((x, y), w if x != 59 else 32, h, boxstyle="round,pad=0,rounding_size=.6", fc=C["dim"] if kind == "new" else C["old"], ec="#7C8894", lw=1))
        ax.text(x + (w if x != 59 else 32) / 2, y + 6.2, t, ha="center", va="center", fontsize=10, weight="bold", color="#12355b"); ax.text(x + (w if x != 59 else 32) / 2, y + 2.6, b, ha="center", va="center", fontsize=8.5)
    box(ax, 37, 2, 30, 16, "FactInventorySnapshot", "Phase 2, file 04:\nwhich lot was in the room?", C["old"], 9)
    box(ax, 83, 2, 30, 16, "FactInboundDelivery", "Phase 2, file 03: which lot\nwas on the trip? OTIF, freight", C["old"], 9)
    arrow(ax, (67, 14), (90, 26)); arrow(ax, (98, 18), (98, 26))
    ax.text(0, 8, "Blue = new dimension\nGrey = shared with Phase 1 or 2\nOrange = new fact table", fontsize=9.5, va="center")
    f.savefig(IMG / "trc_star_schema.png", dpi=140, bbox_inches="tight", facecolor="white", pad_inches=.05)


# which dimensions each new fact uses (same keys as in the warehouse tables dwh.fact_*)
STAR = {"FactSensorReading": "Device StorageZone Vehicle TelemetryProfile Date Hour Warehouse", "FactHourlyExposure": "Device StorageZone Vehicle Date Hour",
        "FactExcursionEvent": "Device StorageZone Vehicle Date Warehouse", "FactLotExposure": "Medicine Batch Carrier Date Warehouse"}


def star_report():
    """The same star schema on a strip that is readable in the PDF: a line to a frame means a link to every fact inside it."""
    f, ax = plt.subplots(figsize=(10, 3.75))
    ax.set_xlim(0, 160); ax.set_ylim(0, 60); ax.axis("off")
    ln = lambda *p, z=1: ax.plot([a for a, _ in p], [b for _, b in p], color="#7C8894", lw=1, zorder=z)  # noqa: E731

    def b(x, y, w, h, head, body, col, fs=7):
        ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0,rounding_size=.8", fc=col, ec="#7C8894", lw=.9, zorder=3))
        n = body.count("\n") + 1 if body else 0
        ax.text(x + w / 2, y + h / 2 + n * 1.45, head, ha="center", va="center", fontsize=fs + .6, weight="bold", color="#12355b", zorder=4)
        if n:
            ax.text(x + w / 2, y + h / 2 - 1.7, body, ha="center", va="center", fontsize=fs, color="#222", linespacing=1.25, zorder=4)
    ax.add_patch(FancyBboxPatch((33, 13.5), 65, 33, boxstyle="round,pad=0,rounding_size=1", fc="#FFF9EE", ec="#E0A84A", lw=1, ls="--", zorder=0))
    b(35, 23, 27, 14, "FactSensorReading", "1 row = 1 reading", C["fact"]); b(69, 33, 27, 11, "FactHourlyExposure", "1 row = 1 sensor in 1 hour", C["fact"])
    b(69, 16, 27, 11, "FactExcursionEvent", "1 row = 1 alarm, 1 sensor", C["fact"]); b(106, 16, 25, 11, "FactLotExposure", "1 row = 1 lot in 1 alarm", C["fact"])
    for y, t, d in ((39, "DimDevice", "sensor or logger"), (28.5, "DimStorageZone", "room and its limits"), (18, "DimVehicle", "carrier x transport mode")):     # used by all three facts in the frame
        b(0, y, 26, 8.5, t, d, C["dim"], 6.8); ln((26, y + 4.2), (29.5, y + 4.2))
    ln((29.5, 22.2), (29.5, 43.2)); ln((29.5, 32.7), (33, 32.7))
    b(0, 2, 26, 8.5, "DimTelemetryProfile", "alarm and quality flags", C["dim"], 6.8); ln((26, 6.2), (41, 6.2), (41, 23))
    b(35, 51.5, 27, 7, "DimHour", "", C["dim"]); ln((48.5, 51.5), (48.5, 37)); ln((62, 53.5), (65.5, 53.5), (65.5, 41), (69, 41))
    b(75, 51.5, 56, 7, "DimDate", "", C["old"]); ln((84, 51.5), (84, 46.5)); ln((118.5, 51.5), (118.5, 27))
    b(66, 2, 33, 7, "DimWarehouse", "", C["old"]); ln((66, 5.5), (52, 5.5), (52, 23)); ln((82.5, 9), (82.5, 16)); ln((99, 5.5), (102.5, 5.5), (102.5, 18.5), (106, 18.5))
    for y, t, d in ((33, "DimMedicine", "limits, price"), (17.2, "DimBatch", "production batch"), (2, "DimCarrier", "")):
        b(139, y, 21, 8.5 if d else 7, t, d, C["old"], 7.2); ln((139, y + (4.2 if d else 3.5)), (135, y + (4.2 if d else 3.5)))
    ln((135, 5.5), (135, 37.2)); ln((131, 21.4), (135, 21.4))
    b(106, 2, 25, 9, "Facts of Phase 2", "stock and deliveries", C["old"], 7.2)
    for p, q in (((62, 32), (69, 36.5)), ((62, 28), (69, 23)), ((96, 23), (106, 23)), ((118.5, 11), (118.5, 16))):
        arrow(ax, p, q, "#C46A00")
    for x, t, c in ((139, "new fact", C["fact"]), (139, "new dimension", C["dim"]), (139, "shared, Phases 1-2", C["old"])):
        y = {"new fact": 56, "new dimension": 52, "shared, Phases 1-2": 48}[t]
        ax.add_patch(FancyBboxPatch((x, y), 3, 2.4, boxstyle="round,pad=0,rounding_size=.3", fc=c, ec="#7C8894", lw=.8)); ax.text(x + 4.2, y + 1.1, t, fontsize=7, va="center")
    f.savefig(IMG / "trc_star_report.png", dpi=260, bbox_inches="tight", facecolor="white", pad_inches=.03)


if __name__ == "__main__":
    architecture(); star(); star_report(); print("drawn")
