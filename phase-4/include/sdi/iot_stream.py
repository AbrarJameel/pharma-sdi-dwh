"""Phase 3 - Streaming ingestion of sensor readings (micro-batches, 07 IoT telemetry).

A producer thread replays the pending sensor events, a consumer thread checks every event and COPYs micro-batches into
ods.src_07_iot (_ingest_mode='stream').  Dynamic range check while streaming: each reading is compared with the limits
of the medicines it protects (storage zone -> DimMedicine, shipment -> medicines on board), not with a fixed number.
A reading outside its limits goes to ops.iot_alert_log at once, and ops.iot_live always holds the newest state of every
sensor, so the live dashboard moves before the mart is rebuilt.  Throughput, latency and malformed events are logged in
the same tables as the POS stream (dashboard 2).
"""
from __future__ import annotations

import json
import math
import queue
import random
import threading
import time
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from sdi import config
from sdi.db import pg_conn, pg_copy_df, pg_query
from sdi.domains import DOMAINS
from sdi.ingestion import META_COLS, ensure_ods_table

DOM = DOMAINS["07"]
_END = object()


def pending_buffer():
    files = sorted(config.STREAM_BUFFER_DIR.glob("iot_events_R*.csv"))
    return files[0] if files else None


def load_limits() -> tuple[dict, dict]:
    """(zone type -> limits, shipment -> limits), both from the medicine master."""
    num = "nullif({c}, '')::numeric"
    m = f"""(SELECT DISTINCT ON (medicineid) medicineid, coldchainflag, {num.format(c='storagemintempc')} lo, {num.format(c='storagemaxtempc')} hi,
              {num.format(c='maxhumiditypct')} hum FROM ods.src_01_master ORDER BY medicineid, _ods_row_id DESC) m"""
    z = pg_query(f"SELECT coldchainflag, max(lo) lo, min(hi) hi, min(hum) hum FROM {m} GROUP BY 1")
    s = pg_query(f"""SELECT d.shipmentid, max(lo) lo, min(hi) hi, min(hum) hum FROM ods.src_03_mfr_delivery d JOIN {m} USING (medicineid)
                     WHERE d.dispatchdate >= to_char(current_date - 1500, 'YYYY-MM-DD') GROUP BY 1""")
    zones = {("COLD" if r.coldchainflag == "Y" else "AMB"): (float(r.lo), float(r.hi), float(r.hum)) for r in z.itertuples()}
    return zones, {r.shipmentid: (float(r.lo), float(r.hi), float(r.hum)) for r in s.itertuples()}


def parse(ev: dict, columns: list[str]) -> dict:
    """Schema check; raises ValueError for a malformed event."""
    missing = [c for c in ("SensorReadingID", "DeviceID", "EventTimestampUTC") if not ev.get(c)]
    if missing:
        raise ValueError(f"null/missing key: {missing}")
    if set(columns) - set(ev):
        raise ValueError("schema mismatch")
    if not -40 <= float(ev["TemperatureC"]) <= 60:
        raise ValueError("implausible temperature")
    datetime.strptime(ev["EventTimestampUTC"][:19], "%Y-%m-%dT%H:%M:%S")
    return ev


def range_check(ev: dict, zones: dict, ships: dict) -> tuple[str, list[tuple], tuple]:
    """Returns (status, alerts, limits); an alert is (type, measured, limit, severity)."""
    lim = ships.get(ev["ShipmentID"]) if ev["ShipmentID"] else zones.get(ev["StorageZoneID"].split("-")[1])
    lim = lim or (float(ev["StorageMinTempC"]), float(ev["StorageMaxTempC"]), float(ev["MaxHumidityPct"]))
    t, h, g = float(ev["TemperatureC"]), float(ev["RelativeHumidityPct"]), float(ev["ShockG"] or 0)
    alerts, status = [], "In range"
    if g > 2.5:
        status = "Shock"
        alerts.append(("Shock", g, "2.5 g", "Critical" if g > 3.5 else "Warning"))
    if h > lim[2]:
        status = "Humid"
        alerts.append(("Humidity", h, f"{lim[2]:g} %", "Warning"))
    dev = max(t - lim[1], lim[0] - t)
    if dev > 0:
        status = "Too warm" if t > lim[1] else "Too cold"
        alerts.append(("Temperature", t, f"{lim[0]:g}-{lim[1]:g} C", "Critical" if dev >= 3 else "Warning"))
    return status, alerts, lim


def _corrupt(ev: dict, rng: random.Random) -> dict:
    ev, k = dict(ev), rng.randint(0, 2)
    if k == 0:
        ev["DeviceID"] = None
    elif k == 1:
        ev["TemperatureC"] = "ERR"
    else:
        ev["EventTimestampUTC"] = "not-a-date"
    return ev


def run_stream(dag_run_id: str = "manual", max_seconds: int | None = None, eps: float | None = None) -> dict:
    max_seconds, eps = max_seconds or config.IOT_STREAM_MAX_SECONDS, eps or config.IOT_STREAM_EPS
    buf = pending_buffer()
    if buf is None:
        return {"status": "NO_EVENTS"}
    df = pd.read_csv(buf, dtype=str, keep_default_na=False)
    columns, refresh_no = list(df.columns), int(buf.stem.split("_R")[-1])
    events = df.to_dict(orient="records")
    zones, ships = load_limits()
    rng = random.Random(config.RANDOM_SEED + 7 + len(df))
    q: queue.Queue = queue.Queue(maxsize=5_000)
    started = datetime.now(timezone.utc)
    with pg_conn() as c, c.cursor() as cur:
        ensure_ods_table(DOM, columns, c)
        cur.execute("""INSERT INTO ops.stream_run_log (dag_run_id, refresh_no, started_at, status, stream_name)
                       VALUES (%s,%s,%s,'RUNNING','IoT sensors') RETURNING stream_run_id""", (dag_run_id, refresh_no, started))
        run_id = cur.fetchone()[0]
    emitted, stats, errors = {"n": 0}, {"ok": 0, "bad": 0, "alerts": 0}, []
    per_sec: dict = {}
    lat_all: list[float] = []

    def producer():
        t0 = time.perf_counter()
        for i, ev in enumerate(events):
            el = time.perf_counter() - t0
            if el > max_seconds or errors:
                break
            q.put((_corrupt(ev, rng) if rng.random() < config.STREAM_MALFORMED_RATE else ev, datetime.now(timezone.utc)))
            emitted["n"] = i + 1
            time.sleep(rng.expovariate(eps * (1 + 0.35 * math.sin(el / 9.0))))
        q.put(_END)

    def flush(batch, bad):
        sec = datetime.now(timezone.utc).replace(microsecond=0)
        s = per_sec.setdefault(sec, {"n": 0, "bad": 0, "lat": []})
        with pg_conn() as c, c.cursor() as cur:
            if batch:
                frame = pd.DataFrame([b[0] for b in batch])
                frame["_load_id"], frame["_source_file"], frame["_ingest_mode"] = -run_id, f"stream:{buf.name}", "stream"
                frame["_event_created_at"] = [b[1].isoformat() for b in batch]
                pg_copy_df(frame, f"ods.{DOM.ods_table}", columns + META_COLS + ["_event_created_at"], conn=c)
                live = {}
                for ev, _ in batch:
                    status, alerts, lim = range_check(ev, zones, ships)
                    place, ts = ev["StorageZoneID"] or ev["ShipmentID"], ev["EventTimestampUTC"][:19]
                    live[ev["DeviceID"]] = (ev["DeviceID"], ev["AssetType"], ev["WarehouseID"] or None, place, ts, ev["TemperatureC"],
                                            ev["RelativeHumidityPct"], lim[0], lim[1], status)
                    for typ, val, limit, sev in alerts:
                        cur.execute("""INSERT INTO ops.iot_alert_log (stream_run_id, refresh_no, device_id, place, warehouse_id, event_ts, alert_type,
                                       measured, limit_text, severity) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                                    (run_id, refresh_no, ev["DeviceID"], place, ev["WarehouseID"] or None, ts, typ, val, limit, sev))
                        stats["alerts"] += 1
                cur.executemany("""INSERT INTO ops.iot_live VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,now()) ON CONFLICT (device_id) DO UPDATE SET
                                   event_ts=EXCLUDED.event_ts, temperature_c=EXCLUDED.temperature_c, humidity_pct=EXCLUDED.humidity_pct,
                                   status=EXCLUDED.status, received_at=now() WHERE ops.iot_live.event_ts <= EXCLUDED.event_ts""", list(live.values()))
            if bad:
                rej = pd.DataFrame({"load_id": -run_id, "source": "stream", "domain_code": "07", "business_key": [str(e.get("SensorReadingID")) for e, _ in bad],
                                    "reason": [r for _, r in bad], "raw_record": [json.dumps(e, default=str) for e, _ in bad]})
                pg_copy_df(rej, "ods.rejected_records", list(rej.columns), conn=c)
        done = datetime.now(timezone.utc)
        lats = [(done - b[1]).total_seconds() * 1000 for b in batch]
        lat_all.extend(lats)
        s["n"] += len(batch); s["bad"] += len(bad); s["lat"].extend(lats)

    def consumer():
        batch, bad, last = [], [], time.perf_counter()
        try:
            while True:
                try:
                    item = q.get(timeout=0.25)
                except queue.Empty:
                    item = None
                if item is _END:
                    flush(batch, bad)
                    return
                if item is not None:
                    try:
                        batch.append((parse(item[0], columns), item[1])); stats["ok"] += 1
                    except Exception as exc:  # malformed counter
                        bad.append((item[0], str(exc))); stats["bad"] += 1
                if (batch or bad) and (len(batch) >= config.STREAM_MICROBATCH or time.perf_counter() - last > 1.0):
                    flush(batch, bad); batch, bad, last = [], [], time.perf_counter()
        except Exception as exc:              # a database error must fail the task, not hang it
            errors.append(exc)
            while q.get() is not _END:
                pass

    tp, tc = threading.Thread(target=producer), threading.Thread(target=consumer)
    tp.start(); tc.start(); tp.join(); tc.join()
    ended = datetime.now(timezone.utc)
    dur = (ended - started).total_seconds()
    if errors:
        with pg_conn() as c, c.cursor() as cur:
            cur.execute("UPDATE ops.stream_run_log SET ended_at=%s, status='FAILED' WHERE stream_run_id=%s", (ended, run_id))
        raise errors[0]
    rest = df.iloc[emitted["n"]:]
    if len(rest):
        rest.to_csv(buf, index=False)         # the next micro-batch continues here
    else:
        buf.rename(config.ARCHIVE_DIR / f"{buf.stem}_{started:%Y%m%d%H%M%S}.csv")
    lat = np.array(lat_all or [0.0])
    with pg_conn() as c, c.cursor() as cur:
        for sec, s in sorted(per_sec.items()):
            cur.execute("INSERT INTO ops.stream_metrics_sec VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                        (run_id, sec, s["n"], s["bad"], float(np.mean(s["lat"])) if s["lat"] else None, float(np.max(s["lat"])) if s["lat"] else None))
        cur.execute("""UPDATE ops.stream_run_log SET ended_at=%s, duration_sec=%s, events_emitted=%s, events_ingested=%s, events_malformed=%s,
                       throughput_eps=%s, avg_latency_ms=%s, p95_latency_ms=%s, max_latency_ms=%s, status='SUCCESS' WHERE stream_run_id=%s""",
                    (ended, round(dur, 3), emitted["n"], stats["ok"], stats["bad"], round(stats["ok"] / max(dur, 1e-6), 2),
                     round(float(lat.mean()), 2), round(float(np.percentile(lat, 95)), 2), round(float(lat.max()), 2), run_id))
    return dict(stream_run_id=run_id, emitted=emitted["n"], ingested=stats["ok"], malformed=stats["bad"], alerts=stats["alerts"],
                duration_sec=round(dur, 1), throughput_eps=round(stats["ok"] / max(dur, 1e-6), 1), remaining=len(rest))
