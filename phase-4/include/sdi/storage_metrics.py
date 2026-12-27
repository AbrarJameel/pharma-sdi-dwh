"""Storage & Staging metrics: row counts, physical footprint (MB) and date coverage per layer/domain."""
from __future__ import annotations

import os

from sdi import config
from sdi.db import duck, pg_conn, pg_query
from sdi.domains import DOMAINS

DWH_OBJECTS = {  # table -> (object_type, date expression, domain label)
    "dwh.fact_pharmacy_sales": ("fact", "sales_date_key", "Pharmacy Sales"),
    "dwh.fact_hospital_demand": ("fact", "demand_month_key", "Hospital Demand"),
    "dwh.dim_medicine": ("dimension", None, "Master Data"),
    "dwh.dim_pharmacy": ("dimension", None, "Pharmacy Sales"),
    "dwh.dim_hospital": ("dimension", None, "Hospital Demand"),
    "dwh.dim_sales_profile": ("dimension", None, "Pharmacy Sales"),
    "dwh.dim_date": ("dimension", None, "Calendar"),
    # Phase 2 - inventory, expiry & replenishment mart
    "dwh.fact_inventory_snapshot": ("fact", "snapshot_date_key", "Warehouse Inventory"),
    "dwh.fact_manufacturing_batch": ("fact", "order_date_key", "Manufacturing"),
    "dwh.fact_inbound_delivery": ("fact", "dispatch_date_key", "Manufacturer Delivery"),
    "dwh.dim_warehouse": ("dimension", None, "Warehouse Inventory"),
    "dwh.dim_batch": ("dimension", None, "Manufacturing"),
    "dwh.dim_plant": ("dimension", None, "Manufacturing"),
    "dwh.dim_carrier": ("dimension", None, "Manufacturer Delivery"),
    "dwh.dim_inventory_profile": ("dimension", None, "Warehouse Inventory"),
    # Phase 3 - traceability & cold chain mart
    "dwh.fact_sensor_reading": ("fact", "event_date_key", "IoT Telemetry"),
    "dwh.fact_hourly_exposure": ("fact", "exposure_date_key", "IoT Telemetry"),
    "dwh.fact_excursion_event": ("fact", "start_date_key", "IoT Telemetry"),
    "dwh.fact_lot_exposure": ("fact", "exposure_date_key", "IoT Telemetry"),
    "dwh.dim_device": ("dimension", None, "IoT Telemetry"),
    "dwh.dim_storage_zone": ("dimension", None, "Warehouse Inventory"),
    "dwh.dim_vehicle": ("dimension", None, "Manufacturer Delivery"),
    "dwh.dim_telemetry_profile": ("dimension", None, "IoT Telemetry"),
    # Phase 4 - enterprise constellation
    "dwh.fact_network_month": ("fact", "month_key", "Enterprise"),
    "dwh.fact_inventory_decision": ("fact", "decision_date_key", "Enterprise"),
    "dwh.fact_live_event": ("fact", "event_date_key", "Enterprise"),
    "dwh.bridge_hospital_supply": ("dimension", None, "Enterprise"),
}


def _dir_size_mb(path) -> float:
    total = 0
    for root, _, files in os.walk(path):
        total += sum(os.path.getsize(os.path.join(root, f)) for f in files)
    return round(total / 1e6, 3)


def snapshot(refresh_no: int | None = None) -> list[dict]:
    rows: list[dict] = []
    # ---- ODS (Postgres): COUNT(*), pg_total_relation_size, date coverage of the business date column
    for d in DOMAINS.values():
        t = f"ods.{d.ods_table}"
        if pg_query("SELECT to_regclass(%s) IS NOT NULL e", (t,)).e[0] is False:
            continue
        dc = d.date_col.lower()
        q = pg_query(f"""SELECT count(*) n, pg_total_relation_size('{t}')/1e6 mb,
                         min(left({dc},10)) FILTER (WHERE {dc} ~ '^\\d{{4}}-\\d{{2}}-\\d{{2}}') mn,
                         max(left({dc},10)) FILTER (WHERE {dc} ~ '^\\d{{4}}-\\d{{2}}-\\d{{2}}') mx,
                         count(DISTINCT left({dc},7)) FILTER (WHERE {dc} ~ '^\\d{{4}}-\\d{{2}}') months
                         FROM {t}""").iloc[0]
        rows.append(dict(layer="ODS (Postgres)", object_name=t, domain_name=d.name, object_type="staging",
                         row_count=int(q.n), size_mb=round(float(q.mb), 3), min_date=q.mn, max_date=q.mx,
                         distinct_months=int(q.months)))
    q = pg_query("SELECT count(*) n, coalesce(sum(pg_total_relation_size(c.oid)),0)/1e6 mb FROM pg_class c "
                 "JOIN pg_namespace s ON s.oid=c.relnamespace WHERE s.nspname='mart_serving' AND c.relkind IN ('r','m')").iloc[0]
    rows.append(dict(layer="Serving (Postgres)", object_name="mart_serving.*", domain_name="All", object_type="aggregate",
                     row_count=None, size_mb=round(float(q.mb), 3), min_date=None, max_date=None, distinct_months=None))
    # ---- DWH (DuckDB): row counts + blocks used per table; total = os.path.getsize(db file)
    if config.DUCKDB_PATH.exists():
        con = duck(read_only=True)
        existing = {f"{r[0]}.{r[1]}" for r in con.execute("SELECT schema_name, table_name FROM duckdb_tables()").fetchall()}
        for t, (otype, dexpr, dom) in DWH_OBJECTS.items():
            if t not in existing:
                continue
            n = con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
            blocks = con.execute(f"SELECT count(DISTINCT block_id) FROM pragma_storage_info('{t}') WHERE block_id >= 0").fetchone()[0]
            mn = mx = months = None
            if dexpr:
                mn, mx, months = con.execute(f"""SELECT strptime(min({dexpr})::VARCHAR, '%Y%m%d')::DATE,
                        strptime(max({dexpr})::VARCHAR, '%Y%m%d')::DATE, count(DISTINCT {dexpr} // 100)
                        FROM {t} WHERE {dexpr} > 0""").fetchone()
            rows.append(dict(layer="DWH (DuckDB)", object_name=t, domain_name=dom, object_type=otype, row_count=int(n),
                             size_mb=round(blocks * 262144 / 1e6, 3), min_date=mn, max_date=mx, distinct_months=months))
        for t in [r[0] for r in con.execute("SELECT table_name FROM duckdb_tables() WHERE schema_name='gold'").fetchall()]:
            n = con.execute(f"SELECT count(*) FROM gold.{t}").fetchone()[0]
            rows.append(dict(layer="DWH (DuckDB)", object_name=f"gold.{t}", domain_name="Gold aggregates",
                             object_type="aggregate", row_count=int(n), size_mb=None, min_date=None, max_date=None,
                             distinct_months=None))
        con.close()
        rows.append(dict(layer="DWH (DuckDB)", object_name="sdi_mart.duckdb (file)", domain_name="All",
                         object_type="file", row_count=None, size_mb=round(os.path.getsize(config.DUCKDB_PATH) / 1e6, 3),
                         min_date=None, max_date=None, distinct_months=None))
    if (config.LAKE_DIR / "gold").exists():
        rows.append(dict(layer="Lake (Parquet)", object_name="lake/gold", domain_name="All", object_type="file",
                         row_count=None, size_mb=_dir_size_mb(config.LAKE_DIR / "gold"), min_date=None, max_date=None,
                         distinct_months=None))
    with pg_conn() as c, c.cursor() as cur:
        for r in rows:
            cov = None
            if r["min_date"] and r["max_date"]:
                cur.execute("SELECT %s::date - %s::date", (r["max_date"], r["min_date"]))
                cov = cur.fetchone()[0]
            cur.execute("""INSERT INTO ops.storage_snapshot (refresh_no, layer, object_name, domain_name, object_type,
                           row_count, size_mb, min_date, max_date, distinct_months, coverage_days)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                        (refresh_no, r["layer"], r["object_name"], r["domain_name"], r["object_type"], r["row_count"],
                         r["size_mb"], r["min_date"], r["max_date"], r["distinct_months"], cov))
    return rows
