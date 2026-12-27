"""Streaming Ingestion Layer - real-time POS sales events (micro-batch consumer).

A producer thread replays pending POS events from the stream buffer at a target rate (with a
realistic +/-35 % wave so throughput is not flat), stamping each event with its creation time.
A consumer thread validates every event inside try/except, groups valid events into micro-batches
and COPYs them into ods.src_05_pharmacy_sales (_ingest_mode='stream').  Per event we measure
end-to-end latency = DB commit time - event creation time; per second we record throughput.
Malformed events (schema mismatch / null keys / non-numeric price) are counted and quarantined.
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
from sdi.db import pg_conn, pg_copy_df
from sdi.domains import DOMAINS
from sdi.ingestion import META_COLS, ensure_ods_table

DOM = DOMAINS["05"]
_SENTINEL = object()


def _corrupt(ev: dict, rng: random.Random) -> dict:
    ev = dict(ev)
    k = rng.randint(0, 3)
    if k == 0:
        ev["MedicineID"] = None                      # null SKU
    elif k == 1:
        ev["UnitRetailPriceUSD"] = "N/A"             # type mismatch
    elif k == 2:
        ev.pop("SalesTransactionID", None)           # missing key field
    else:
        ev["SalesDate"] = "31/31/2026"               # unparsable date
    return ev


def _parse(ev: dict, columns: list[str]) -> dict:
    """Schema validation; raises ValueError on malformed events."""
    missing = [c for c in ("SalesTransactionID", "MedicineID", "PharmacyID", "SalesDate") if not ev.get(c)]
    if missing:
        raise ValueError(f"null/missing key: {missing}")
    if set(columns) - set(ev):
        raise ValueError("schema mismatch")
    if float(ev["UnitRetailPriceUSD"]) <= 0 or int(ev["QuantitySoldPacks"]) <= 0:
        raise ValueError("non-positive price/qty")
    datetime.strptime(ev["SalesDate"], "%Y-%m-%d")
    return ev


def pending_buffer():
    files = sorted(config.STREAM_BUFFER_DIR.glob("pos_events_R*.csv"))
    return files[0] if files else None


def run_stream(dag_run_id: str = "manual", max_seconds: int | None = None) -> dict:
    max_seconds = max_seconds or config.STREAM_MAX_SECONDS
    buf = pending_buffer()
    if buf is None:
        return {"status": "NO_EVENTS"}
    df = pd.read_csv(buf, dtype=str, keep_default_na=False)
    columns = list(df.columns)
    refresh_no = int(buf.stem.split("_R")[-1])
    events = df.to_dict(orient="records")
    rng = random.Random(config.RANDOM_SEED)
    q: queue.Queue = queue.Queue(maxsize=10_000)
    started = datetime.now(timezone.utc)

    with pg_conn() as c, c.cursor() as cur:
        ensure_ods_table(DOM, columns, c)
        cur.execute("""INSERT INTO ops.stream_run_log (dag_run_id, refresh_no, started_at, status)
                       VALUES (%s,%s,%s,'RUNNING') RETURNING stream_run_id""", (dag_run_id, refresh_no, started))
        run_id = cur.fetchone()[0]

    emitted = {"n": 0}

    def producer():
        t0 = time.perf_counter()
        for i, ev in enumerate(events):
            el = time.perf_counter() - t0
            if el > max_seconds:
                break
            eps = config.STREAM_TARGET_EPS * (1 + 0.35 * math.sin(el / 9.0))
            if rng.random() < config.STREAM_MALFORMED_RATE:
                ev = _corrupt(ev, rng)
            q.put((ev, datetime.now(timezone.utc)))
            emitted["n"] = i + 1
            time.sleep(max(0.0, rng.expovariate(eps)))
        q.put(_SENTINEL)

    per_sec: dict[str, dict] = {}
    lat_all: list[float] = []
    stats = {"ok": 0, "bad": 0}

    def flush(batch, bad):
        if batch:
            frame = pd.DataFrame([b[0] for b in batch])
            frame["_load_id"] = -run_id
            frame["_source_file"] = f"stream:{buf.name}"
            frame["_ingest_mode"] = "stream"
            frame["_event_created_at"] = [b[1].isoformat() for b in batch]
            with pg_conn() as c:
                pg_copy_df(frame, f"ods.{DOM.ods_table}", columns + META_COLS + ["_event_created_at"], conn=c)
            commit = datetime.now(timezone.utc)
            sec = commit.replace(microsecond=0).isoformat()
            lats = [(commit - b[1]).total_seconds() * 1000 for b in batch]
            lat_all.extend(lats)
            s = per_sec.setdefault(sec, {"n": 0, "bad": 0, "lat": []})
            s["n"] += len(batch); s["lat"].extend(lats)
        if bad:
            now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
            per_sec.setdefault(now, {"n": 0, "bad": 0, "lat": []})["bad"] += len(bad)
            rej = pd.DataFrame({"load_id": -run_id, "source": "stream", "domain_code": "05",
                                "business_key": [str(e.get("SalesTransactionID")) for e, _ in bad],
                                "reason": [r for _, r in bad],
                                "raw_record": [json.dumps(e, default=str) for e, _ in bad]})
            with pg_conn() as c:
                pg_copy_df(rej, "ods.rejected_records", list(rej.columns), conn=c)

    def consumer():
        batch, bad, last = [], [], time.perf_counter()
        while True:
            try:
                item = q.get(timeout=0.25)
            except queue.Empty:
                item = None
            if item is _SENTINEL:
                flush(batch, bad)
                return
            if item is not None:
                ev, created = item
                try:
                    batch.append((_parse(ev, columns), created)); stats["ok"] += 1
                except Exception as exc:  # malformed counter (try/except validation)
                    bad.append((ev, str(exc))); stats["bad"] += 1
            if len(batch) >= config.STREAM_MICROBATCH or (time.perf_counter() - last) > 0.5:
                flush(batch, bad); batch, bad, last = [], [], time.perf_counter()

    tp, tc = threading.Thread(target=producer), threading.Thread(target=consumer)
    tp.start(); tc.start(); tp.join(); tc.join()
    ended = datetime.now(timezone.utc)
    dur = (ended - started).total_seconds()

    # leftovers stay in the buffer for the next micro-batch DAG run
    rest = df.iloc[emitted["n"]:]
    if len(rest):
        rest.to_csv(buf, index=False)
    else:
        buf.rename(config.ARCHIVE_DIR / f"{buf.stem}_{started:%Y%m%d%H%M%S}.csv")

    lat = np.array(lat_all) if lat_all else np.array([0.0])
    with pg_conn() as c, c.cursor() as cur:
        for sec, s in sorted(per_sec.items()):
            cur.execute("""INSERT INTO ops.stream_metrics_sec VALUES (%s,%s,%s,%s,%s,%s)
                           ON CONFLICT (stream_run_id, second_ts) DO UPDATE SET
                           events_ingested = ops.stream_metrics_sec.events_ingested + EXCLUDED.events_ingested,
                           events_malformed = ops.stream_metrics_sec.events_malformed + EXCLUDED.events_malformed""",
                        (run_id, sec, s["n"], s["bad"], float(np.mean(s["lat"])) if s["lat"] else None,
                         float(np.max(s["lat"])) if s["lat"] else None))
        cur.execute("""UPDATE ops.stream_run_log SET ended_at=%s, duration_sec=%s, events_emitted=%s,
                       events_ingested=%s, events_malformed=%s, throughput_eps=%s, avg_latency_ms=%s,
                       p95_latency_ms=%s, max_latency_ms=%s, status='SUCCESS' WHERE stream_run_id=%s""",
                    (ended, round(dur, 3), emitted["n"], stats["ok"], stats["bad"],
                     round(stats["ok"] / max(dur, 1e-6), 2), round(float(lat.mean()), 2),
                     round(float(np.percentile(lat, 95)), 2), round(float(lat.max()), 2), run_id))
    return dict(stream_run_id=run_id, emitted=emitted["n"], ingested=stats["ok"], malformed=stats["bad"],
                duration_sec=round(dur, 2), throughput_eps=round(stats["ok"] / max(dur, 1e-6), 1),
                avg_latency_ms=round(float(lat.mean()), 1), remaining=len(rest))
