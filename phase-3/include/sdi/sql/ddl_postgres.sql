-- =====================================================================
--  Postgres: ODS (staging / bronze), OPS (pipeline observability), SERVING
-- =====================================================================
CREATE SCHEMA IF NOT EXISTS ods;
CREATE SCHEMA IF NOT EXISTS ops;
CREATE SCHEMA IF NOT EXISTS mart_serving;

-- ---------- generator audit (oversampling layer) -------------------
CREATE TABLE IF NOT EXISTS ops.generation_log (
    gen_id          BIGSERIAL PRIMARY KEY,
    refresh_no      INT          NOT NULL,
    domain_code     CHAR(2)      NOT NULL,
    domain_name     TEXT,
    file_name       TEXT,
    target          TEXT,                 -- 'batch' | 'stream'
    rows_generated  INT,
    bad_rows_injected INT DEFAULT 0,
    period_start    DATE,
    period_end      DATE,
    generated_at    TIMESTAMPTZ DEFAULT now()
);

-- ---------- file registry used by the file-watcher (idempotency) ----
CREATE TABLE IF NOT EXISTS ops.file_registry (
    file_hash       TEXT PRIMARY KEY,
    file_name       TEXT NOT NULL,
    first_seen_at   TIMESTAMPTZ DEFAULT now(),
    status          TEXT NOT NULL,         -- 'processing' | 'loaded' | 'failed'
    load_id         BIGINT
);

-- ---------- batch ingestion metrics (dashboard 1) -------------------
CREATE TABLE IF NOT EXISTS ops.batch_load_log (
    load_id         BIGSERIAL PRIMARY KEY,
    dag_run_id      TEXT,
    refresh_no      INT,
    file_name       TEXT,
    domain_code     CHAR(2),
    domain_name     TEXT,
    file_type       TEXT,
    file_size_mb    NUMERIC(10,3),
    rows_read       INT,
    rows_loaded     INT,
    rows_rejected   INT,
    read_seconds    NUMERIC(10,3),
    validate_seconds NUMERIC(10,3),
    insert_seconds  NUMERIC(10,3),
    duration_sec    NUMERIC(10,3),
    rows_per_sec    NUMERIC(12,1),
    started_at      TIMESTAMPTZ,
    ended_at        TIMESTAMPTZ,
    status          TEXT,                  -- SUCCESS | FAILED
    error_msg       TEXT
);

CREATE TABLE IF NOT EXISTS ods.rejected_records (
    reject_id       BIGSERIAL PRIMARY KEY,
    load_id         BIGINT,
    source          TEXT,                  -- 'batch' | 'stream'
    domain_code     CHAR(2),
    business_key    TEXT,
    reason          TEXT,
    raw_record      JSONB,
    rejected_at     TIMESTAMPTZ DEFAULT now()
);

-- ---------- streaming ingestion metrics (dashboard 2) ---------------
CREATE TABLE IF NOT EXISTS ops.stream_run_log (
    stream_run_id   BIGSERIAL PRIMARY KEY,
    dag_run_id      TEXT,
    refresh_no      INT,
    started_at      TIMESTAMPTZ,
    ended_at        TIMESTAMPTZ,
    duration_sec    NUMERIC(10,3),
    events_emitted  INT,
    events_ingested INT,
    events_malformed INT,
    throughput_eps  NUMERIC(10,2),
    avg_latency_ms  NUMERIC(12,2),
    p95_latency_ms  NUMERIC(12,2),
    max_latency_ms  NUMERIC(12,2),
    status          TEXT
);

CREATE TABLE IF NOT EXISTS ops.stream_metrics_sec (
    stream_run_id   BIGINT,
    second_ts       TIMESTAMPTZ,
    events_ingested INT,
    events_malformed INT,
    avg_latency_ms  NUMERIC(12,2),
    max_latency_ms  NUMERIC(12,2),
    PRIMARY KEY (stream_run_id, second_ts)
);

-- ---------- storage metrics (dashboard 3) ----------------------------
CREATE TABLE IF NOT EXISTS ops.storage_snapshot (
    snapshot_id     BIGSERIAL,
    snapshot_ts     TIMESTAMPTZ DEFAULT now(),
    refresh_no      INT,
    layer           TEXT,          -- 'ODS (Postgres)' | 'DWH (DuckDB)' | 'Lake (Parquet)' | 'Serving (Postgres)'
    object_name     TEXT,
    domain_name     TEXT,
    object_type     TEXT,          -- staging | dimension | fact | aggregate | file
    row_count       BIGINT,
    size_mb         NUMERIC(12,3),
    min_date        DATE,
    max_date        DATE,
    distinct_months INT,
    coverage_days   INT
);

-- ---------- query layer metrics (dashboard 4) ------------------------
CREATE TABLE IF NOT EXISTS ops.query_log (
    query_log_id    BIGSERIAL PRIMARY KEY,
    run_id          TEXT,
    refresh_no      INT,
    widget          TEXT,
    query_name      TEXT,
    engine          TEXT,          -- duckdb | postgres
    variant         TEXT,          -- 'raw star join' | 'pre-aggregated' | 'materialized view'
    started_at      TIMESTAMPTZ,
    duration_ms     NUMERIC(12,3),
    rows_returned   INT,
    status          TEXT,
    error_msg       TEXT
);

-- ---------- transformation / data quality ----------------------------
CREATE TABLE IF NOT EXISTS ops.transform_log (
    transform_id    BIGSERIAL PRIMARY KEY,
    dag_run_id      TEXT,
    refresh_no      INT,
    step            TEXT,
    target_table    TEXT,
    rows_inserted   INT,
    rows_updated    INT,
    duration_sec    NUMERIC(10,3),
    logged_at       TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE IF NOT EXISTS ops.dq_results (
    dq_id           BIGSERIAL PRIMARY KEY,
    dag_run_id      TEXT,
    refresh_no      INT,
    check_name      TEXT,
    target_table    TEXT,
    failed_rows     BIGINT,
    status          TEXT,
    checked_at      TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE IF NOT EXISTS ops.pipeline_state (
    k TEXT PRIMARY KEY,
    v TEXT
);
INSERT INTO ops.pipeline_state VALUES ('current_refresh_no','0') ON CONFLICT DO NOTHING;

-- Phase 2: one row per FactInventorySnapshot partition (SnapshotDate month) loaded by inv_04_inventory_mart
CREATE TABLE IF NOT EXISTS ops.inv_partition_log (
    id              BIGSERIAL PRIMARY KEY,
    dag_run_id      TEXT,
    refresh_no      INT,
    partition_month TEXT,
    rows_loaded     BIGINT,
    duration_sec    NUMERIC(10,3),
    loaded_at       TIMESTAMPTZ DEFAULT now()
);

-- Phase 3: sensor stream (iot_05_sensor_stream)
ALTER TABLE ops.stream_run_log ADD COLUMN IF NOT EXISTS stream_name TEXT DEFAULT 'POS sales';
CREATE TABLE IF NOT EXISTS ops.iot_live (               -- newest reading of every fixed sensor / active trip
    device_id       TEXT PRIMARY KEY,
    asset_type      TEXT,
    warehouse_id    TEXT,
    place           TEXT,                               -- storage zone or shipment
    event_ts        TIMESTAMP,
    temperature_c   NUMERIC(6,2),
    humidity_pct    NUMERIC(5,2),
    min_temp_c      NUMERIC(4,1),
    max_temp_c      NUMERIC(4,1),
    status          TEXT,                               -- 'In range' | 'Too warm' | 'Too cold' | 'Humid' | 'Shock'
    received_at     TIMESTAMPTZ DEFAULT now()
);
CREATE TABLE IF NOT EXISTS ops.iot_alert_log (          -- one row per reading outside its limits, written while streaming
    alert_id        BIGSERIAL PRIMARY KEY,
    stream_run_id   BIGINT,
    refresh_no      INT,
    device_id       TEXT,
    place           TEXT,
    warehouse_id    TEXT,
    event_ts        TIMESTAMP,
    alert_type      TEXT,
    measured        NUMERIC(8,2),
    limit_text      TEXT,
    severity        TEXT,
    raised_at       TIMESTAMPTZ DEFAULT now()
);
