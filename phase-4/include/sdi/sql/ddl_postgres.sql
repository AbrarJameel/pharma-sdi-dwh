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

-- =====================================================================
--  Phase 4: dependencies between marts, SLA monitoring, retries, 24/7 live operations
-- =====================================================================
CREATE TABLE IF NOT EXISTS ops.mart_status (            -- a mart reports "complete for refresh n"; the cross-mart sensors wait for it
    mart TEXT, refresh_no INT, run_id TEXT, completed_at TIMESTAMPTZ DEFAULT now(), PRIMARY KEY (mart, refresh_no));
CREATE TABLE IF NOT EXISTS ops.sensor_wait (            -- how long each cross-mart sensor waited
    run_id TEXT, sensor TEXT, waiting_for TEXT, refresh_no INT, waited_sec NUMERIC(10,1), passed_at TIMESTAMPTZ DEFAULT now());
CREATE TABLE IF NOT EXISTS ops.sla_policy (
    rule TEXT PRIMARY KEY, kind TEXT, target TEXT, limit_value NUMERIC(12,2), unit TEXT, why TEXT);
CREATE TABLE IF NOT EXISTS ops.sla_check (
    checked_at TIMESTAMPTZ, rule TEXT, kind TEXT, target TEXT, limit_value NUMERIC(12,2), actual_value NUMERIC(14,2), unit TEXT, status TEXT);
CREATE INDEX IF NOT EXISTS ix_sla_check ON ops.sla_check (checked_at DESC);
CREATE TABLE IF NOT EXISTS ops.dag_health (             -- copied from the Airflow metadata database by ent_09_sla_monitor
    dag_id TEXT PRIMARY KEY, last_state TEXT, last_start TIMESTAMPTZ, last_minutes NUMERIC(10,2), runs_24h INT, failed_24h INT, retries_24h INT, success_pct_24h NUMERIC(5,1), sla_minutes NUMERIC(8,1), updated_at TIMESTAMPTZ);
CREATE TABLE IF NOT EXISTS ops.task_event (             -- written by the retry / failure callbacks of every task
    event_id BIGSERIAL PRIMARY KEY, happened_at TIMESTAMPTZ DEFAULT now(), dag_id TEXT, task_id TEXT, run_id TEXT, try_number INT, event TEXT, message TEXT);
CREATE TABLE IF NOT EXISTS ops.live_event (
    live_event_id BIGSERIAL PRIMARY KEY, session_no INT, domain TEXT, event_type TEXT, business_key TEXT, sim_ts TIMESTAMP, warehouse_id TEXT, medicine_id TEXT, qty_packs INT, value_usd NUMERIC(14,2),
    measure NUMERIC(10,2), status TEXT, created_at TIMESTAMPTZ, committed_at TIMESTAMPTZ DEFAULT clock_timestamp());
CREATE INDEX IF NOT EXISTS ix_live_created ON ops.live_event (created_at DESC);
CREATE TABLE IF NOT EXISTS ops.live_thread (            -- heartbeat of every simulator thread
    thread TEXT PRIMARY KEY, started_at TIMESTAMPTZ, last_beat TIMESTAMPTZ, events BIGINT, malformed BIGINT, restarts INT, state TEXT);
CREATE TABLE IF NOT EXISTS ops.live_stock (
    warehouse_id TEXT, medicine_id TEXT, generic_name TEXT, start_packs BIGINT, now_packs BIGINT, in_packs BIGINT, out_packs BIGINT, missed_packs BIGINT, demand_day NUMERIC(12,2), reorder_point BIGINT, unit_usd NUMERIC(12,2),
    status TEXT, updated_at TIMESTAMPTZ DEFAULT now(), PRIMARY KEY (warehouse_id, medicine_id));
CREATE TABLE IF NOT EXISTS ops.live_minute (            -- one row per domain and real minute (kept, while single events are pruned)
    minute_ts TIMESTAMPTZ, domain TEXT, events INT, malformed INT, avg_latency_ms NUMERIC(12,2), max_latency_ms NUMERIC(12,2), PRIMARY KEY (minute_ts, domain));
CREATE TABLE IF NOT EXISTS ops.live_state (id INT PRIMARY KEY DEFAULT 1, session_no INT, refresh_no INT, sim_start TIMESTAMP, sim_now TIMESTAMP, started_at TIMESTAMPTZ, updated_at TIMESTAMPTZ);
