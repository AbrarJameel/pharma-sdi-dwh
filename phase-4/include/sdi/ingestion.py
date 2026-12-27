"""Batch Data Ingestion Layer - Python file-watcher + loader into the ODS (Postgres staging).

API (used by the Airflow DAG, the watchdog script and the FastAPI service alike):
    discover_new_files()          -> list[Path]   files in landing/ not yet loaded (sha256 registry)
    ingest_file(path, dag_run_id) -> dict         read -> validate -> COPY into ods.<table> -> metrics
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from sdi import config
from sdi.db import Timer, pg_conn, pg_copy_df, pg_query
from sdi.domains import Domain, domain_for_file
from sdi.validation import validate

META_COLS = ["_load_id", "_source_file", "_ingest_mode"]
SUPPORTED = (".xlsx", ".xls", ".csv")


# ------------------------------------------------------------------ file watcher
def file_hash(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def discover_new_files() -> list[str]:
    """Poke function of the file-watcher sensor: new, complete, routable files in landing/."""
    config.ensure_dirs()
    # a set: while a file is being renamed, a shared Windows folder can list it twice, and it would be loaded twice
    candidates = sorted({p for p in config.LANDING_DIR.iterdir()
                        if p.is_file() and not p.name.startswith(".") and p.suffix.lower() in SUPPORTED
                        and domain_for_file(p.name) is not None})
    if not candidates:
        return []
    loaded = set(pg_query("SELECT file_hash FROM ops.file_registry WHERE status='loaded'").file_hash)
    new = []
    for p in candidates:
        if file_hash(p) in loaded:          # duplicate drop -> archive without reloading
            shutil.move(str(p), config.ARCHIVE_DIR / f"dup_{p.name}")
        else:
            new.append(str(p))
    # master data first so dimension changes are present before facts reference them
    return sorted(new, key=lambda x: Path(x).name[:2])


# ------------------------------------------------------------------ ODS DDL
def ensure_ods_table(domain: Domain, columns: list[str], conn) -> None:
    cols = ",\n  ".join(f'"{c.lower()}" TEXT' for c in columns)
    with conn.cursor() as cur:
        cur.execute(f"""CREATE TABLE IF NOT EXISTS ods.{domain.ods_table} (
              _ods_row_id BIGSERIAL PRIMARY KEY,
              {cols},
              _load_id BIGINT, _source_file TEXT, _ingest_mode TEXT DEFAULT 'batch',
              _event_created_at TIMESTAMPTZ, _ingested_at TIMESTAMPTZ DEFAULT clock_timestamp())""")
        cur.execute("SELECT column_name FROM information_schema.columns WHERE table_schema='ods' AND table_name=%s",
                    (domain.ods_table,))
        existing = {r[0] for r in cur.fetchall()}
        for c in columns:  # schema drift: new source columns are added, never dropped
            if c.lower() not in existing:
                cur.execute(f'ALTER TABLE ods.{domain.ods_table} ADD COLUMN "{c.lower()}" TEXT')
        cur.execute(f"CREATE INDEX IF NOT EXISTS ix_{domain.ods_table}_load ON ods.{domain.ods_table} (_load_id)")


# ------------------------------------------------------------------ loader
def read_file(path: Path) -> pd.DataFrame:
    if path.suffix.lower() == ".csv":
        return pd.read_csv(path, dtype=str, keep_default_na=False)
    return pd.read_excel(path, dtype=str, keep_default_na=False, engine="openpyxl")


def ingest_file(path: str, dag_run_id: str = "manual") -> dict:
    path = Path(path)
    domain = domain_for_file(path.name)
    m = re.search(r"_R(\d+)_", path.name)
    refresh_no = int(m.group(1)) if m else None
    if not path.exists() and (config.ARCHIVE_DIR / path.name).exists():      # another task was faster: nothing left to do
        return dict(load_id=None, file=path.name, domain=domain.name, rows_read=0, rows_loaded=0, rows_rejected=0, duration_sec=0.0)
    fh = file_hash(path)
    started = datetime.now(timezone.utc)
    with pg_conn() as c, c.cursor() as cur:
        cur.execute("""INSERT INTO ops.batch_load_log (dag_run_id, refresh_no, file_name, domain_code, domain_name,
                       file_type, file_size_mb, started_at, status) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'RUNNING')
                       RETURNING load_id""",
                    (dag_run_id, refresh_no, path.name, domain.code, domain.name, path.suffix.lower()[1:],
                     round(path.stat().st_size / 1e6, 3), started))
        load_id = cur.fetchone()[0]
        cur.execute("""INSERT INTO ops.file_registry (file_hash, file_name, status, load_id) VALUES (%s,%s,'processing',%s)
                       ON CONFLICT (file_hash) DO UPDATE SET status='processing', load_id=EXCLUDED.load_id""",
                    (fh, path.name, load_id))
    try:
        with Timer() as t_read:
            df = read_file(path)
        rows_read = len(df)
        with Timer() as t_val:
            valid, rejected = validate(df, domain)
        with Timer() as t_ins, pg_conn() as c:
            ensure_ods_table(domain, list(df.columns), c)
            valid = valid.assign(_load_id=load_id, _source_file=path.name, _ingest_mode="batch")
            pg_copy_df(valid, f"ods.{domain.ods_table}", list(df.columns) + META_COLS, conn=c)
            if len(rejected):
                key = domain.pk[0]
                rej = pd.DataFrame({
                    "load_id": load_id, "source": "batch", "domain_code": domain.code,
                    "business_key": rejected[key].astype(str), "reason": rejected["_reason"],
                    "raw_record": rejected.drop(columns="_reason").apply(lambda r: json.dumps(r.to_dict()), axis=1),
                })
                pg_copy_df(rej, "ods.rejected_records", list(rej.columns), conn=c)
        ended = datetime.now(timezone.utc)
        dur = (ended - started).total_seconds()
        res = dict(load_id=load_id, file=path.name, domain=domain.name, rows_read=rows_read,
                   rows_loaded=len(valid), rows_rejected=len(rejected), duration_sec=round(dur, 3))
        with pg_conn() as c, c.cursor() as cur:
            cur.execute("""UPDATE ops.batch_load_log SET rows_read=%s, rows_loaded=%s, rows_rejected=%s,
                           read_seconds=%s, validate_seconds=%s, insert_seconds=%s, duration_sec=%s,
                           rows_per_sec=%s, ended_at=%s, status='SUCCESS' WHERE load_id=%s""",
                        (rows_read, len(valid), len(rejected), round(t_read.seconds, 3), round(t_val.seconds, 3),
                         round(t_ins.seconds, 3), round(dur, 3), round(rows_read / max(dur, 1e-6), 1), ended, load_id))
            cur.execute("UPDATE ops.file_registry SET status='loaded' WHERE file_hash=%s", (fh,))
        shutil.move(str(path), config.ARCHIVE_DIR / path.name)
        return res
    except Exception as exc:  # failure is recorded (success-rate KPI) then re-raised for Airflow retry
        ended = datetime.now(timezone.utc)
        with pg_conn() as c, c.cursor() as cur:
            cur.execute("""UPDATE ops.batch_load_log SET ended_at=%s, duration_sec=%s, status='FAILED', error_msg=%s
                           WHERE load_id=%s""", (ended, (ended - started).total_seconds(), str(exc)[:500], load_id))
            cur.execute("UPDATE ops.file_registry SET status='failed' WHERE file_hash=%s", (fh,))
        raise
