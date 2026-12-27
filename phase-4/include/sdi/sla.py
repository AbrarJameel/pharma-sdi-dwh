"""Phase 4 - SLA monitoring: the promises of the pipeline, checked every two minutes (DAG ent_09_sla_monitor)."""
from __future__ import annotations

from datetime import datetime, timezone

import psycopg2

from sdi import config
from sdi.db import pg_conn, pg_query

# rule, kind, target, limit, unit, why. A duration rule looks at the newest run of the DAG.
POLICY = [
    ("Master refresh finishes", "duration", "ent_99_enterprise_master", 25, "min", "One quarter of data must be on the dashboards in 25 minutes"),
    ("Batch files are loaded", "duration", "sdi_01_batch_ingestion", 10, "min", "File watcher and checks for all seven files"),
    ("Sales mart is ready", "duration", "sdi_03_transform_load", 5, "min", "Later marts wait for it"),
    ("Inventory mart is ready", "duration", "inv_04_inventory_mart", 6, "min", "Later marts wait for it"),
    ("Cold-chain mart is ready", "duration", "trc_06_traceability_mart", 6, "min", "Lots to block must be known quickly"),
    ("Enterprise plan is ready", "duration", "ent_07_enterprise_constellation", 25, "min", "Includes the time its sensors wait for the marts"),
    ("Live events reach the warehouse", "duration", "ent_08_live_operations", 2, "min", "The next run comes after two minutes"),
    ("Newest live event", "freshness", "ops.live_event", 60, "s", "24/7: the stream may not stop"),
    ("Live events not yet in the warehouse", "backlog", "dwh.fact_live_event", 15, "min", "Age of the oldest event that waits; longer while a refresh runs"),
    ("Event to database", "latency", "ops.live_minute", 2000, "ms", "Average of the last 5 minutes"),
    ("Simulator threads alive", "heartbeat", "ops.live_thread", 0, "dead", "Five producers, one writer, one status thread"),
    ("Broken live events", "quality", "ops.live_minute", 3, "%", "Share of the last hour"),
    ("Failed tasks", "failure", "all DAGs", 0, "tasks", "Tasks that failed after all retries in the last 24 hours"),
    ("Marts agree with each other", "quality", "mart_serving.ent_reconcile", 0, "checks", "Cross-mart checks without an explanation"),
]


def _airflow(sql: str):
    """Airflow keeps its own database (airflow) in the same Postgres server."""
    dsn = config.PG_DSN.replace("dbname=pharma_dwh", "dbname=airflow")
    con = psycopg2.connect(dsn)
    try:
        with con.cursor() as cur:
            cur.execute(sql)
            return cur.fetchall()
    finally:
        con.close()


def copy_airflow_health() -> int:
    rows = _airflow("""
        WITH r AS (SELECT dag_id, run_id, state, start_date, extract(epoch FROM coalesce(end_date, now()) - start_date) / 60 AS minutes, row_number() OVER (PARTITION BY dag_id ORDER BY start_date DESC) AS nr
                   FROM dag_run WHERE start_date > now() - interval '24 hours'),
        t AS (SELECT dag_id, sum(greatest(try_number - 1, 0)) FILTER (WHERE state IN ('success', 'failed', 'running')) AS retries, count(*) FILTER (WHERE state = 'failed') AS failed FROM task_instance WHERE start_date > now() - interval '24 hours' GROUP BY 1)
        SELECT d.dag_id, l.state, l.start_date, l.minutes, count(r.run_id), count(*) FILTER (WHERE r.state = 'failed'), coalesce(max(t.retries), 0), 100.0 * count(*) FILTER (WHERE r.state = 'success') / nullif(count(*) FILTER (WHERE r.state IN ('success', 'failed')), 0)
        FROM dag d LEFT JOIN r ON r.dag_id = d.dag_id LEFT JOIN r l ON l.dag_id = d.dag_id AND l.nr = 1 LEFT JOIN t ON t.dag_id = d.dag_id WHERE d.is_active GROUP BY d.dag_id, l.state, l.start_date, l.minutes""")
    lim = {p[2]: p[3] for p in POLICY if p[1] == "duration"}
    with pg_conn() as c, c.cursor() as cur:
        cur.executemany("""INSERT INTO ops.dag_health VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,now()) ON CONFLICT (dag_id) DO UPDATE SET last_state=EXCLUDED.last_state, last_start=EXCLUDED.last_start, last_minutes=EXCLUDED.last_minutes,
                           runs_24h=EXCLUDED.runs_24h, failed_24h=EXCLUDED.failed_24h, retries_24h=EXCLUDED.retries_24h, success_pct_24h=EXCLUDED.success_pct_24h, sla_minutes=EXCLUDED.sla_minutes, updated_at=now()""", [(*r, lim.get(r[0])) for r in rows])
    return len(rows)


def check_promises() -> dict:
    one = lambda sql: (lambda v: None if v is None or v != v else float(v))(pg_query(sql).iloc[0, 0])  # noqa: E731
    dur = {d: float(m) for d, m in _airflow("""SELECT DISTINCT ON (dag_id) dag_id, extract(epoch FROM coalesce(end_date, now()) - start_date) / 60 FROM dag_run WHERE state IN ('success', 'failed', 'running') AND start_date IS NOT NULL ORDER BY dag_id, start_date DESC""") if m is not None}
    actual = {
        "Newest live event": one("SELECT extract(epoch FROM now() - max(committed_at)) FROM ops.live_event"),
        "Live events not yet in the warehouse": one("SELECT coalesce(extract(epoch FROM now() - min(created_at)) / 60, 0) FROM ops.live_event WHERE live_event_id > coalesce((SELECT v::bigint FROM ops.pipeline_state WHERE k = 'live_loaded_id'), 0)"),
        "Event to database": one("SELECT sum(avg_latency_ms * (events + malformed)) / nullif(sum(events + malformed), 0) FROM ops.live_minute WHERE minute_ts > now() - interval '5 minutes'"),
        "Simulator threads alive": one("SELECT count(*) FILTER (WHERE last_beat < now() - interval '60 seconds' OR state <> 'running') FROM ops.live_thread"),
        "Broken live events": one("SELECT 100.0 * sum(malformed) / nullif(sum(events + malformed), 0) FROM ops.live_minute WHERE minute_ts > now() - interval '1 hour'"),
        "Failed tasks": one("SELECT count(*) FROM ops.task_event WHERE event = 'FAILED' AND happened_at > now() - interval '24 hours'"),
        "Marts agree with each other": one("SELECT CASE WHEN to_regclass('mart_serving.ent_reconcile') IS NULL THEN NULL ELSE 0 END"),
    }
    if actual["Marts agree with each other"] is not None:
        actual["Marts agree with each other"] = one("SELECT count(*) FROM mart_serving.ent_reconcile WHERE status = 'WARN'")
    now, rows = datetime.now(timezone.utc), []
    for rule, kind, target, limit, unit, _ in POLICY:
        v = dur.get(target) if kind == "duration" else actual[rule]
        rows.append((now, rule, kind, target, limit, None if v is None else round(v, 2), unit, "NO DATA" if v is None else "OK" if v <= limit else "BROKEN"))
    with pg_conn() as c, c.cursor() as cur:
        cur.executemany("INSERT INTO ops.sla_policy VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (rule) DO UPDATE SET kind=EXCLUDED.kind, target=EXCLUDED.target, limit_value=EXCLUDED.limit_value, unit=EXCLUDED.unit, why=EXCLUDED.why", POLICY)
        cur.executemany("INSERT INTO ops.sla_check VALUES (%s,%s,%s,%s,%s,%s,%s,%s)", rows)
        cur.execute("DELETE FROM ops.sla_check WHERE checked_at < now() - interval '7 days'")
    return {"kept": sum(r[7] == "OK" for r in rows), "broken": [r[1] for r in rows if r[7] == "BROKEN"], "no_data": [r[1] for r in rows if r[7] == "NO DATA"]}
