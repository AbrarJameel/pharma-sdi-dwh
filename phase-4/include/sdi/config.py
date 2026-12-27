"""Central configuration for the SDI (Sales & Demand Intelligence) pipeline.

Every path / connection is read from environment variables so the same code runs
inside the Airflow Docker containers and on a laptop (scripts/run_local.py).
"""
from __future__ import annotations

import os
from pathlib import Path

# ---------------------------------------------------------------- paths
DATA_DIR = Path(os.getenv("SDI_DATA_DIR", "/opt/airflow/data"))
SOURCE_DIR = DATA_DIR / "source"            # original 7 csv files (seed / bootstrap pool)
LANDING_DIR = DATA_DIR / "landing"          # file-watcher drop zone (Excel / CSV batches)
ARCHIVE_DIR = DATA_DIR / "archive"          # successfully ingested files
REJECTED_DIR = DATA_DIR / "rejected"        # files that failed + rejected-row extracts
STREAM_BUFFER_DIR = DATA_DIR / "stream_buffer"  # pending POS events for the stream simulator
LAKE_DIR = DATA_DIR / "lake"                # medallion lake (gold parquet, partitioned)
STATE_FILE = DATA_DIR / "generator_state.json"

WAREHOUSE_DIR = Path(os.getenv("SDI_WAREHOUSE_DIR", "/opt/airflow/warehouse"))
DUCKDB_PATH = WAREHOUSE_DIR / "sdi_mart.duckdb"

# ---------------------------------------------------------------- postgres (ODS + ops + serving)
PG_DSN = os.getenv(
    "SDI_PG_DSN", "host=postgres port=5432 dbname=pharma_dwh user=airflow password=airflow"
)

# ---------------------------------------------------------------- generator
HISTORY_END = "2025-12-31"           # last date in the provided dataset
REFRESH_ANCHOR = "2026-01-01"        # refresh 1 = Q1-2026, refresh 2 = Q2-2026, ...
SALES_BASE_MONTHLY = 15_000          # 2025 transactions / 12
SALES_ANNUAL_GROWTH = 1.08           # 2023->2025 CAGR of revenue (8.4 %) / transactions (7.8 %)
DEMAND_ANNUAL_GROWTH = 1.04          # hospital demand growth assumption
STREAM_SHARE_DAYS = 7                # last N days of each refresh are streamed, not batched
IOT_STREAM_DAYS = 14                 # Phase 3: last N days of sensor readings of each refresh are streamed
DQ_INJECTION_RATE = 0.003            # 0.3 % deliberately bad rows in batch files (validation demo)
RANDOM_SEED = int(os.getenv("SDI_SEED", "42"))

# ---------------------------------------------------------------- streaming simulator
STREAM_TARGET_EPS = float(os.getenv("SDI_STREAM_EPS", "250"))   # events / second
STREAM_MICROBATCH = int(os.getenv("SDI_STREAM_MICROBATCH", "200"))
STREAM_MALFORMED_RATE = float(os.getenv("SDI_STREAM_MALFORMED", "0.015"))
STREAM_MAX_SECONDS = int(os.getenv("SDI_STREAM_MAX_SECONDS", "240"))

# Phase 3: sensor stream (iot_05_sensor_stream, a micro-batch every 2 minutes)
IOT_STREAM_EPS = float(os.getenv("SDI_IOT_STREAM_EPS", "40"))
IOT_STREAM_MAX_SECONDS = int(os.getenv("SDI_IOT_STREAM_MAX_SECONDS", "60"))

# ---------------------------------------------------------------- query layer
QUERY_REPETITIONS = int(os.getenv("SDI_QUERY_REPS", "3"))
QUERY_FAULT_INJECTION = float(os.getenv("SDI_QUERY_FAULTS", "0.02"))  # observability test


def ensure_dirs() -> None:
    for d in (LANDING_DIR, ARCHIVE_DIR, REJECTED_DIR, STREAM_BUFFER_DIR, LAKE_DIR, WAREHOUSE_DIR):
        d.mkdir(parents=True, exist_ok=True)
