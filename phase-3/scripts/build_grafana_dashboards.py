"""Generates the 4 provisioned Grafana data-engineering dashboards (JSON) from one readable Python spec.

    python scripts/build_grafana_dashboards.py   ->  grafana/dashboards/*.json
All panels query the Postgres datasource (uid 'sdi-pg') - the ops.* observability tables;
the panels refresh automatically.  Every dashboard auto-refreshes every 10 s, so the demo shows
panels moving while Airflow loads a refresh.
"""
import json
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "grafana" / "dashboards"
DS = {"type": "grafana-postgresql-datasource", "uid": "sdi-pg"}


def panel(pid, title, ptype, sql, x, y, w, h, fmt="table", unit=None, desc="", options=None, field=None):
    p = {"id": pid, "title": title, "type": ptype, "datasource": DS, "description": desc,
         "gridPos": {"x": x, "y": y, "w": w, "h": h},
         "targets": [{"refId": "A", "datasource": DS, "rawQuery": True, "editorMode": "code",
                      "format": fmt, "rawSql": sql}],
         "fieldConfig": {"defaults": {}, "overrides": []}, "options": options or {}}
    if unit:
        p["fieldConfig"]["defaults"]["unit"] = unit
    if field:
        p["fieldConfig"]["defaults"].update(field)
    return p


def stat(pid, title, sql, x, y, w=4, h=4, unit=None, desc="", thresholds=None):
    f = {"color": {"mode": "thresholds"}}
    # plain counts get a single neutral colour (Grafana's default turns everything > 80 red)
    f["thresholds"] = {"mode": "absolute", "steps": thresholds or [{"color": "green", "value": None}]}
    return panel(pid, title, "stat", sql, x, y, w, h, unit=unit, desc=desc, field=f,
                 options={"reduceOptions": {"calcs": ["lastNotNull"], "values": False}, "colorMode": "background",
                          "graphMode": "none", "textMode": "value_and_name"})


def bars(pid, title, sql, x, y, w, h, horizontal=False, unit=None, desc="", stacking="none"):
    return panel(pid, title, "barchart", sql, x, y, w, h, unit=unit, desc=desc,
                 options={"orientation": "horizontal" if horizontal else "vertical", "showValue": "auto",
                          "stacking": stacking, "legend": {"displayMode": "list", "placement": "bottom"},
                          "xTickLabelRotation": 0 if horizontal else -30})


def ts(pid, title, sql, x, y, w, h, unit=None, desc="", draw="line"):
    return panel(pid, title, "timeseries", sql, x, y, w, h, fmt="time_series", unit=unit, desc=desc,
                 field={"custom": {"drawStyle": draw, "lineWidth": 2, "fillOpacity": 10, "showPoints": "auto"}},
                 options={"legend": {"displayMode": "list", "placement": "bottom"}, "tooltip": {"mode": "multi"}})


def table(pid, title, sql, x, y, w, h, desc=""):
    return panel(pid, title, "table", sql, x, y, w, h, desc=desc, options={"showHeader": True})


def pie(pid, title, sql, x, y, w, h, desc="", unit=None):
    return panel(pid, title, "piechart", sql, x, y, w, h, unit=unit, desc=desc,
                 options={"pieType": "donut", "reduceOptions": {"calcs": ["lastNotNull"], "values": True},
                          "legend": {"displayMode": "table", "placement": "right", "values": ["percent"]}})


def dashboard(uid, title, panels, time_from="now-6h", desc=""):
    return {"uid": uid, "title": title, "description": desc, "tags": ["dawh", "sdi", "phase1"], "timezone": "utc",
            "refresh": "10s", "schemaVersion": 39, "editable": True, "time": {"from": time_from, "to": "now"},
            "panels": panels}


GOOD = [{"color": "red", "value": None}, {"color": "orange", "value": 95}, {"color": "green", "value": 99}]
LAST = "(SELECT max(snapshot_ts) FROM ops.storage_snapshot)"

DASHBOARDS = {
    "01_batch_ingestion": dashboard("sdi-batch", "SDI | 1. Batch Ingestion (File-watcher -> ODS)", [
        stat(1, "Batch success rate %", "SELECT round(100.0*count(*) FILTER (WHERE status='SUCCESS')/nullif(count(*),0),2) AS \"Success %\" FROM ops.batch_load_log", 0, 0, unit="percent", thresholds=GOOD,
             desc="Successful runs / attempted runs x 100"),
        stat(2, "Files ingested", "SELECT count(*) AS \"Files\" FROM ops.batch_load_log WHERE status='SUCCESS'", 4, 0),
        stat(3, "Rows loaded", "SELECT sum(rows_loaded) AS \"Rows\" FROM ops.batch_load_log", 8, 0, unit="short"),
        stat(4, "Rows rejected (validation)", "SELECT sum(rows_rejected) AS \"Rejected\" FROM ops.batch_load_log", 12, 0,
             thresholds=[{"color": "green", "value": None}, {"color": "orange", "value": 1}]),
        stat(5, "Avg load duration (s)", "SELECT round(avg(duration_sec),2) AS \"Seconds\" FROM ops.batch_load_log WHERE status='SUCCESS'", 16, 0, unit="s"),
        stat(6, "Last refresh loaded", "SELECT max(refresh_no) AS \"Refresh #\" FROM ops.batch_load_log WHERE status='SUCCESS'", 20, 0),
        bars(7, "Load duration (s) per source file - latest load of each domain",
             "SELECT DISTINCT ON (domain_code) domain_code || ' ' || domain_name || ' (R' || refresh_no || ')' AS source, duration_sec AS \"Load duration (s)\" "
             "FROM ops.batch_load_log WHERE status='SUCCESS' ORDER BY domain_code, load_id DESC", 0, 4, 12, 9, horizontal=True, unit="s",
             desc="Timestamp_end - Timestamp_start per file load (read + validate + COPY)"),
        bars(8, "Rows processed per batch (file)", "SELECT 'R' || refresh_no || ' ' || domain_code || ' ' || domain_name AS batch, rows_loaded AS \"Loaded\", rows_rejected AS \"Rejected\" "
             "FROM ops.batch_load_log ORDER BY refresh_no, domain_code", 12, 4, 12, 9, stacking="normal", unit="short",
             desc="len(df) read from each Excel/CSV file, split into loaded vs rejected rows"),
        bars(9, "Duration breakdown per load phase (s)", "SELECT 'R' || refresh_no || ' ' || domain_code AS batch, read_seconds AS \"Read/parse\", validate_seconds AS \"Validate\", insert_seconds AS \"COPY insert\" "
             "FROM ops.batch_load_log WHERE status='SUCCESS' ORDER BY refresh_no, domain_code", 0, 13, 12, 8, stacking="normal", unit="s"),
        bars(10, "Throughput (rows/s) per file type", "SELECT file_type AS \"type\", round(avg(rows_per_sec)) AS \"rows/s\" FROM ops.batch_load_log WHERE status='SUCCESS' AND rows_read > 1000 GROUP BY 1", 12, 13, 6, 8),
        bars(11, "Rejected rows by validation rule", "SELECT reason, count(*) AS rows FROM ods.rejected_records WHERE source='batch' GROUP BY 1 ORDER BY 2 DESC", 18, 13, 6, 8, horizontal=True),
        table(12, "Load audit log", "SELECT load_id, refresh_no, file_name, file_type, file_size_mb, rows_read, rows_loaded, rows_rejected, duration_sec, rows_per_sec, status, started_at, dag_run_id "
              "FROM ops.batch_load_log ORDER BY load_id DESC LIMIT 50", 0, 21, 24, 9),
    ], desc="Batch ingestion of Excel/CSV files into the Postgres ODS"),

    "02_stream_ingestion": dashboard("sdi-stream", "SDI | 2. Streaming Ingestion (POS events)", [
        stat(1, "Throughput - last run (events/s)", "SELECT throughput_eps AS \"events/s\" FROM ops.stream_run_log WHERE stream_name='POS sales' AND status='SUCCESS' ORDER BY stream_run_id DESC LIMIT 1", 0, 0, w=5),
        stat(2, "Avg end-to-end latency (ms)", "SELECT avg_latency_ms AS \"ms\" FROM ops.stream_run_log WHERE stream_name='POS sales' AND status='SUCCESS' ORDER BY stream_run_id DESC LIMIT 1", 5, 0, w=5, unit="ms"),
        stat(3, "p95 latency (ms)", "SELECT p95_latency_ms AS \"ms\" FROM ops.stream_run_log WHERE stream_name='POS sales' AND status='SUCCESS' ORDER BY stream_run_id DESC LIMIT 1", 10, 0, w=4, unit="ms"),
        stat(4, "Events ingested (all runs)", "SELECT sum(events_ingested) AS \"events\" FROM ops.stream_run_log WHERE stream_name='POS sales'", 14, 0, w=5),
        stat(5, "Malformed / dropped", "SELECT sum(events_malformed) AS \"dropped\" FROM ops.stream_run_log WHERE stream_name='POS sales'", 19, 0, w=5,
             thresholds=[{"color": "green", "value": None}, {"color": "orange", "value": 1}]),
        ts(6, "Stream throughput (events per second) during the simulation", "SELECT second_ts AS time, 'run ' || stream_run_id AS metric, events_ingested AS value FROM ops.stream_metrics_sec WHERE stream_run_id IN (SELECT stream_run_id FROM ops.stream_run_log WHERE stream_name='POS sales') ORDER BY 1",
           0, 4, 24, 9, desc="Records committed per second; a stable band = healthy consumer"),
        ts(7, "End-to-end latency (ms): DB commit - event creation", "SELECT second_ts AS time, avg_latency_ms AS \"avg ms\", max_latency_ms AS \"max ms\" FROM ops.stream_metrics_sec WHERE stream_run_id IN (SELECT stream_run_id FROM ops.stream_run_log WHERE stream_name='POS sales') AND avg_latency_ms IS NOT NULL ORDER BY 1",
           0, 13, 14, 8, unit="ms"),
        bars(8, "Malformed events by reason", "SELECT left(reason,40) AS reason, count(*) AS events FROM ods.rejected_records WHERE source='stream' AND domain_code='05' GROUP BY 1 ORDER BY 2 DESC", 14, 13, 10, 8, horizontal=True),
        table(9, "Stream runs", "SELECT stream_run_id, refresh_no, started_at, duration_sec, events_emitted, events_ingested, events_malformed, "
              "round(100.0*events_malformed/nullif(events_emitted,0),2) AS drop_rate_pct, throughput_eps, avg_latency_ms, p95_latency_ms, max_latency_ms, status FROM ops.stream_run_log WHERE stream_name='POS sales' ORDER BY 1 DESC", 0, 21, 24, 7),
    ], time_from="now-24h", desc="Micro-batch stream consumer for point-of-sale events"),

    "03_storage": dashboard("sdi-storage", "SDI | 3. Storage & Staging", [
        stat(1, "ODS rows (all 7 domains)", f"SELECT sum(row_count) AS rows FROM ops.storage_snapshot WHERE snapshot_ts={LAST} AND layer='ODS (Postgres)'", 0, 0, w=5),
        stat(2, "ODS footprint (MB)", f"SELECT sum(size_mb) AS mb FROM ops.storage_snapshot WHERE snapshot_ts={LAST} AND layer='ODS (Postgres)'", 5, 0, w=5, unit="decmbytes"),
        stat(3, "DuckDB mart file (MB)", f"SELECT size_mb AS mb FROM ops.storage_snapshot WHERE snapshot_ts={LAST} AND object_type='file' AND layer='DWH (DuckDB)'", 10, 0, w=5, unit="decmbytes"),
        stat(4, "Fact rows in DWH", f"SELECT sum(row_count) AS rows FROM ops.storage_snapshot WHERE snapshot_ts={LAST} AND object_type='fact'", 15, 0, w=5),
        stat(5, "Months covered", f"SELECT max(distinct_months) AS months FROM ops.storage_snapshot WHERE snapshot_ts={LAST} AND object_type='fact'", 20, 0, w=4),
        pie(6, "Storage breakdown: % of ODS rows by source domain", f"SELECT domain_name AS metric, row_count AS value FROM ops.storage_snapshot WHERE snapshot_ts={LAST} AND layer='ODS (Postgres)' ORDER BY 1",
            0, 4, 8, 10),
        pie(7, "Storage breakdown: % of ODS MB by source domain", f"SELECT domain_name AS metric, size_mb AS value FROM ops.storage_snapshot WHERE snapshot_ts={LAST} AND layer='ODS (Postgres)' ORDER BY 1",
            8, 4, 8, 10, unit="decmbytes"),
        bars(8, "Footprint by layer (MB)", f"SELECT layer, sum(size_mb) AS mb FROM ops.storage_snapshot WHERE snapshot_ts={LAST} AND (object_type IN ('staging','file','aggregate')) GROUP BY 1",
             16, 4, 8, 10, unit="decmbytes"),
        ts(9, "Cumulative rows per refresh (history is appended, never truncated)", "SELECT snapshot_ts AS time, object_name AS metric, row_count AS value FROM ops.storage_snapshot WHERE object_type IN ('fact','staging') AND row_count IS NOT NULL ORDER BY 1",
           0, 14, 14, 9, draw="line"),
        table(10, "Date coverage span per table (validation of 2023-2026 range)", f"SELECT layer, object_name, row_count, size_mb, min_date, max_date, coverage_days, distinct_months FROM ops.storage_snapshot WHERE snapshot_ts={LAST} AND min_date IS NOT NULL ORDER BY 1,2",
              14, 14, 10, 9),
        table(11, "Dimension & fact tables (DuckDB)", f"SELECT object_name, object_type, row_count, size_mb FROM ops.storage_snapshot WHERE snapshot_ts={LAST} AND layer='DWH (DuckDB)' ORDER BY object_type, object_name",
              0, 23, 24, 8),
    ], time_from="now-24h", desc="Row counts, physical footprint and date coverage across ODS, DWH, lake and serving"),

    "04_query": dashboard("sdi-query", "SDI | 4. Analytical Query Layer & Optimisation", [
        stat(1, "Daily active query count (today)", "SELECT count(*) AS queries FROM ops.query_log WHERE started_at::date = current_date", 0, 0, w=6),
        stat(2, "Query error rate %", "SELECT round(100.0*count(*) FILTER (WHERE status='FAILED')/nullif(count(*),0),2) AS \"error %\" FROM ops.query_log", 6, 0, w=6, unit="percent",
             thresholds=[{"color": "green", "value": None}, {"color": "orange", "value": 2}, {"color": "red", "value": 5}]),
        stat(3, "Avg execution time (ms)", "SELECT round(avg(duration_ms),2) AS ms FROM ops.query_log WHERE status='SUCCESS'", 12, 0, w=6, unit="ms"),
        stat(4, "Slowest widget p95 (ms)", "SELECT round(percentile_cont(0.95) WITHIN GROUP (ORDER BY duration_ms)::numeric,2) AS ms FROM ops.query_log WHERE status='SUCCESS'", 18, 0, w=6, unit="ms"),
        bars(5, "Average query execution time (ms) per dashboard widget: raw star join vs pre-aggregated vs MV",
             "SELECT widget, round(avg(duration_ms) FILTER (WHERE variant='raw star join'),2) AS \"raw star join (DuckDB)\", "
             "round(avg(duration_ms) FILTER (WHERE variant='pre-aggregated'),2) AS \"pre-aggregated gold (DuckDB)\", "
             "round(avg(duration_ms) FILTER (WHERE variant LIKE 'materialized%'),2) AS \"MV / indexed (Postgres)\" "
             "FROM ops.query_log WHERE status='SUCCESS' GROUP BY 1 ORDER BY 1", 0, 4, 24, 11, unit="ms"),
        ts(6, "Execution time per benchmark run (ms)", "SELECT date_trunc('second', started_at) AS time, variant AS metric, avg(duration_ms) AS value FROM ops.query_log WHERE status='SUCCESS' GROUP BY 1,2 ORDER BY 1",
           0, 15, 12, 8, unit="ms", draw="points"),
        bars(7, "Queries per refresh & status", "SELECT 'Refresh ' || refresh_no AS refresh, count(*) FILTER (WHERE status='SUCCESS') AS success, count(*) FILTER (WHERE status='FAILED') AS failed FROM ops.query_log GROUP BY refresh_no ORDER BY refresh_no",
             12, 15, 12, 8, stacking="normal"),
        table(8, "Failed queries (syntax / missing column / timeout)", "SELECT started_at, widget, variant, engine, error_msg FROM ops.query_log WHERE status='FAILED' ORDER BY started_at DESC LIMIT 30", 0, 23, 24, 7),
    ], time_from="now-24h", desc="Execution time, query count and error rate of the dashboard SQL"),

}

if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    for name, d in DASHBOARDS.items():
        (OUT / f"{name}.json").write_text(json.dumps(d, indent=2))
        print("wrote", name, len(d["panels"]), "panels")
