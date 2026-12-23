"""Phase 2 - Inventory, Expiry & Replenishment mart (ODS/Postgres -> DuckDB star schema -> gold -> serving).

Airflow DAG inv_04_inventory_mart calls these functions, one per task:
  extract()                 ODS deltas of 02/03/04 (watermark on _ods_row_id) -> DuckDB schema `stage`;
                            returns the list of snapshot partitions (months) that received new days
  load_dimensions_and_facts DimWarehouse, DimPlant, DimCarrier (SCD1), DimBatch (incl. inferred members),
                            DimInventoryProfile (junk), FactManufacturingBatch, FactInboundDelivery
  load_partition(month)     FactInventorySnapshot rows for one SnapshotDate month (dynamic task mapping)
  finalize()                watermarks, data-quality checks, gold metrics, partitioned lake, Postgres serving
Conformed with Phase 1: DimMedicine (SCD2, point-in-time key on the snapshot date) and DimDate (role-playing:
snapshot, expiry, order, release, dispatch, promised and delivery dates).
"""
from __future__ import annotations

import shutil
import time
from datetime import datetime

from sdi import config
from sdi.db import duck, duck_run_file, pg_conn, pg_export_csv, pg_query
from sdi.domains import DOMAINS

CODES = ("02", "03", "04")
DK = "coalesce(CAST(strftime(TRY_CAST({c} AS DATE), '%Y%m%d') AS INT), -1)"     # date -> dim_date smart key
REGION = """CASE {c} WHEN 'PA' THEN 'Northeast' WHEN 'NY' THEN 'Northeast' WHEN 'MA' THEN 'Northeast'
  WHEN 'NJ' THEN 'Northeast' WHEN 'IL' THEN 'Midwest' WHEN 'OH' THEN 'Midwest' WHEN 'TX' THEN 'South'
  WHEN 'GA' THEN 'South' WHEN 'FL' THEN 'South' WHEN 'NC' THEN 'South' WHEN 'CA' THEN 'West' WHEN 'NV' THEN 'West'
  WHEN 'AZ' THEN 'West' WHEN 'WA' THEN 'West' ELSE 'Other' END"""
PROFILE_COLS = ["inventorystatus", "storagecondition", "stockoutflag", "nearexpiryflag", "fefocomplianceflag",
                "cyclecountperformedflag", "warehouseactivitystatus"]
PROFILE_HASH = "md5(" + " || '|' || ".join(f"coalesce({c}, '')" for c in PROFILE_COLS) + ")"

GOLD_TABLES = ["inv_daily", "inv_warehouse_daily", "inv_status_latest", "inv_expiry_matrix", "inv_expiry_trend",
               "inv_fefo_monthly", "inv_shelf_life", "inv_supply_monthly", "inv_carrier_otif", "inv_kpi_snapshot",
               "inv_refresh_history", "inv_partition_stats"]
ACTION_TABLES = ["inv_position_plan", "inv_transfer_plan", "inv_action_plan", "inv_expiry_lots", "inv_receipt_cover",
                 "inv_writeoff_trace", "inv_alert_backtest", "inv_problem_summary"]
GOLD_TABLES += ACTION_TABLES
# business rules the advice must respect: a violation stops the publish, so wrong advice never reaches a dashboard
GOLD_RULES = {
    "a donor pack is promised twice": """SELECT count(*) FROM (SELECT 1 FROM gold.inv_transfer_plan GROUP BY from_warehouse_id, medicine_id
                                         HAVING sum(transfer_packs) > max(donor_spare_packs))""",
    "a receiver gets more than it needs": """SELECT count(*) FROM (SELECT 1 FROM gold.inv_transfer_plan GROUP BY to_warehouse_id, medicine_id
                                             HAVING sum(transfer_packs) > max(receiver_need_packs))""",
    "levers do not add up to the need": """SELECT count(*) FROM gold.inv_action_plan WHERE need_packs <>
                                           from_transit_packs + from_transfer_packs + from_open_order_packs + new_order_packs""",
    "projected waste outside 0..packs": "SELECT count(*) FROM gold.inv_expiry_lots WHERE projected_waste_packs NOT BETWEEN 0 AND packs",
}
DIM_TABLES = ["dim_warehouse", "dim_plant", "dim_carrier"]


def _log(rows: list[dict], dag_run_id: str, refresh_no) -> None:
    with pg_conn() as c, c.cursor() as cur:
        for r in rows:
            cur.execute("""INSERT INTO ops.transform_log (dag_run_id, refresh_no, step, target_table, rows_inserted,
                           rows_updated, duration_sec) VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                        (dag_run_id, refresh_no, r["step"], r["target_table"], r["rows"], 0, r["sec"]))


class InventoryMart:
    def __init__(self, dag_run_id: str = "manual", refresh_no: int | None = None, read_only: bool = False):
        self.dag_run_id, self.refresh_no = dag_run_id, refresh_no
        self.con = duck(read_only=read_only)
        self.log: list[dict] = []

    def close(self):
        if self.log:
            _log(self.log, self.dag_run_id, self.refresh_no)
        self.con.close()

    def _step(self, step: str, table: str, sql: str, params=None) -> int:
        t0 = time.perf_counter()
        before = self.con.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        self.con.execute(sql, params or [])
        n = self.con.execute(f"SELECT count(*) FROM {table}").fetchone()[0] - before
        self.log.append(dict(step=step, target_table=table, rows=n, sec=round(time.perf_counter() - t0, 3)))
        return n

    # ------------------------------------------------------------------ schema
    def ensure_schema(self) -> None:
        duck_run_file(self.con, "ddl_inventory.sql")
        if self.con.execute("SELECT count(*) FROM dwh.dim_warehouse").fetchone()[0] == 0:
            self.con.execute("""
            INSERT INTO dwh.dim_warehouse VALUES (-1, 'UNKNOWN', NULL, 'Unknown warehouse', NULL, NULL, 'Unknown', 'Unknown', NULL, now());
            INSERT INTO dwh.dim_plant VALUES (-1, 'UNKNOWN', NULL, 'Unknown plant');
            INSERT INTO dwh.dim_carrier VALUES (-1, 'UNKNOWN', 'Unknown carrier');
            INSERT INTO dwh.dim_batch (batch_key, production_batch_id, medicine_id, is_inferred, updated_at)
                   VALUES (-1, 'UNKNOWN', 'UNKNOWN', false, now());
            INSERT INTO dwh.dim_inventory_profile (inventory_profile_key, inventory_status, profile_hash)
                   VALUES (-1, 'Unknown', 'UNKNOWN');""")

    # ------------------------------------------------------------------ 1 extract
    def extract(self) -> list[str]:
        """Copy each ODS delta (rows above the watermark) into stage.inv_0x; return new snapshot months."""
        self.ensure_schema()
        for code in CODES:
            t = DOMAINS[code].ods_table
            t0 = time.perf_counter()
            exists = pg_query("SELECT to_regclass(%s) IS NOT NULL AS e", (f"ods.{t}",)).e[0]
            wm = self.con.execute("SELECT last_row_id FROM meta.etl_watermark WHERE source_table=?", [t]).fetchone()
            wm = wm[0] if wm else 0
            path = config.WAREHOUSE_DIR / f".stage_{t}.csv"
            if exists:
                path.write_text(pg_export_csv(f"SELECT * FROM ods.{t} WHERE _ods_row_id > {wm} ORDER BY _ods_row_id").getvalue())
                self.con.execute(f"CREATE OR REPLACE TABLE stage.inv_{code} AS SELECT * FROM "
                                 f"read_csv('{path}', all_varchar=true, header=true)")
                path.unlink()
            else:
                self.con.execute(f"CREATE OR REPLACE TABLE stage.inv_{code} AS SELECT NULL::VARCHAR AS _ods_row_id WHERE false")
            n = self.con.execute(f"SELECT count(*) FROM stage.inv_{code}").fetchone()[0]
            self.log.append(dict(step="extract ODS delta", target_table=f"stage.inv_{code}", rows=n,
                                 sec=round(time.perf_counter() - t0, 3)))
        if self.con.execute("SELECT count(*) FROM stage.inv_04").fetchone()[0] == 0:
            return []
        return [r[0] for r in self.con.execute(
            "SELECT DISTINCT left(snapshotdate, 7) FROM stage.inv_04 WHERE TRY_CAST(snapshotdate AS DATE) IS NOT NULL ORDER BY 1").fetchall()]

    # ------------------------------------------------------------------ 2 dimensions + supply facts
    def load_dimensions_and_facts(self) -> dict:
        self.ensure_schema()
        c = self.con
        batch_id = c.execute("SELECT coalesce(max(etl_batch_id), 0) + 1 FROM meta.inv_etl_batch").fetchone()[0]
        c.execute("INSERT INTO meta.inv_etl_batch (etl_batch_id, dag_run_id, refresh_no, started_at) VALUES (?,?,?,now())",
                  [batch_id, self.dag_run_id, self.refresh_no])
        has = {k: c.execute(f"SELECT count(*) FROM stage.inv_{k}").fetchone()[0] for k in CODES}
        c.execute("BEGIN TRANSACTION")
        try:
            # DimWarehouse - SCD1: attributes from 04 (name, GLN, capacity) + 03 (city/state of the destination)
            if has["04"] or has["03"]:
                parts = []
                if has["04"]:
                    parts.append("""SELECT warehouseid id, warehousegln gln, warehousename nm, NULL city, NULL st,
                                    max(TRY_CAST(warehousetotalcapacitypacks AS INT)) cap FROM stage.inv_04
                                    WHERE warehouseid ~ '^WH[0-9]{3}$' GROUP BY 1,2,3""")
                if has["03"]:
                    parts.append("""SELECT DISTINCT destinationwarehouseid, destinationwarehousegln, destinationwarehousename,
                                    destinationcity, destinationstate, NULL::INT FROM stage.inv_03""")
                c.execute(f"""CREATE OR REPLACE TEMP TABLE src_wh AS
                    SELECT id, max(gln) gln, max(nm) nm, max(city) city, max(st) st, max(cap) cap
                    FROM ({' UNION ALL '.join(parts)}) GROUP BY id""")
                self._step("SCD1 upsert", "dwh.dim_warehouse", f"""
                    INSERT INTO dwh.dim_warehouse
                    SELECT nextval('dwh.seq_warehouse_key'), id, gln, nm, city, st, {REGION.format(c='st')},
                           CASE WHEN nm ILIKE '%cold chain%' THEN 'Cold-chain hub' ELSE 'Regional DC' END, cap, now()
                    FROM src_wh WHERE id NOT IN (SELECT warehouse_id FROM dwh.dim_warehouse)""")
                c.execute(f"""UPDATE dwh.dim_warehouse w SET
                        warehouse_gln = coalesce(s.gln, w.warehouse_gln), warehouse_name = coalesce(s.nm, w.warehouse_name),
                        city = coalesce(s.city, w.city), state = coalesce(s.st, w.state),
                        region = {REGION.format(c='coalesce(s.st, w.state)')},
                        total_capacity_packs = coalesce(s.cap, w.total_capacity_packs), updated_at = now()
                    FROM src_wh s WHERE s.id = w.warehouse_id""")
            # DimPlant / DimCarrier - SCD1
            if has["02"] or has["03"]:
                parts = []
                if has["02"]:
                    parts.append("SELECT DISTINCT plantid id, NULL gln, NULL nm FROM stage.inv_02")
                if has["03"]:
                    parts.append("SELECT DISTINCT originplantid, originplantgln, originplantname FROM stage.inv_03")
                self._step("SCD1 upsert", "dwh.dim_plant", f"""
                    INSERT INTO dwh.dim_plant SELECT nextval('dwh.seq_plant_key'), id, gln, nm FROM (
                        SELECT id, max(gln) gln, max(nm) nm FROM ({' UNION ALL '.join(parts)})
                        WHERE id <> '' AND id NOT IN (SELECT plant_id FROM dwh.dim_plant) GROUP BY id)""")
                if has["03"]:
                    c.execute("""UPDATE dwh.dim_plant p SET plant_gln = s.g, plant_name = s.n
                                 FROM (SELECT originplantid i, max(originplantgln) g, max(originplantname) n FROM stage.inv_03 GROUP BY 1) s
                                 WHERE s.i = p.plant_id""")
                    self._step("SCD1 upsert", "dwh.dim_carrier", """
                        INSERT INTO dwh.dim_carrier SELECT nextval('dwh.seq_carrier_key'), id, nm FROM (
                            SELECT carrierid id, max(carriername) nm FROM stage.inv_03
                            WHERE carrierid NOT IN (SELECT carrier_id FROM dwh.dim_carrier) GROUP BY 1)""")
            # DimBatch - full rows from 02; keys seen first in 03/04 become inferred members (late-arriving dim)
            if has["02"]:
                c.execute("""CREATE OR REPLACE TEMP TABLE src_b AS
                    SELECT productionbatchid id, medicineid med, plantid plant, manufacturingorderid mo,
                           TRY_CAST(batchreleasedate AS DATE) rel, TRY_CAST(expirydate AS DATE) exp,
                           batchstatus bs, qualityteststatus qs FROM stage.inv_02
                    QUALIFY row_number() OVER (PARTITION BY productionbatchid ORDER BY _ods_row_id::BIGINT DESC) = 1""")
                c.execute("""UPDATE dwh.dim_batch b SET medicine_id = s.med, plant_id = s.plant, manufacturing_order_id = s.mo,
                        batch_release_date = s.rel, batch_expiry_date = s.exp, shelf_life_days = datediff('day', s.rel, s.exp),
                        batch_status = s.bs, quality_test_status = s.qs, is_inferred = false, updated_at = now()
                    FROM src_b s WHERE s.id = b.production_batch_id AND b.is_inferred""")
                self._step("insert (from 02)", "dwh.dim_batch", """
                    INSERT INTO dwh.dim_batch SELECT nextval('dwh.seq_batch_key'), id, med, plant, mo, rel, exp,
                           datediff('day', rel, exp), bs, qs, false, now()
                    FROM src_b WHERE id NOT IN (SELECT production_batch_id FROM dwh.dim_batch)""")
            inferred = []
            if has["03"]:
                inferred.append("SELECT productionbatchid id, medicineid med, originplantid plant, manufacturingorderid mo, NULL::DATE exp FROM stage.inv_03")
            if has["04"]:
                inferred.append("""SELECT productionbatchid, medicineid, split_part(productionbatchid, '-', 2), NULL,
                                   TRY_CAST(batchexpirydate AS DATE) FROM stage.inv_04""")
            if inferred:
                self._step("insert inferred members", "dwh.dim_batch", f"""
                    INSERT INTO dwh.dim_batch (batch_key, production_batch_id, medicine_id, plant_id, manufacturing_order_id,
                                               batch_expiry_date, is_inferred, updated_at)
                    SELECT nextval('dwh.seq_batch_key'), id, med, plant, mo, exp, true, now() FROM (
                        SELECT id, max(med) med, max(plant) plant, max(mo) mo, max(exp) exp FROM ({' UNION ALL '.join(inferred)})
                        WHERE id <> '' AND id NOT IN (SELECT production_batch_id FROM dwh.dim_batch) GROUP BY id)""")
            # DimInventoryProfile - junk dimension of the 7 low-cardinality flags / statuses
            if has["04"]:
                self._step("insert new combinations", "dwh.dim_inventory_profile", f"""
                    INSERT INTO dwh.dim_inventory_profile
                    SELECT nextval('dwh.seq_inv_profile_key'), {', '.join(PROFILE_COLS)}, h FROM (
                        SELECT DISTINCT {', '.join(PROFILE_COLS)}, {PROFILE_HASH} h FROM stage.inv_04)
                    WHERE h NOT IN (SELECT profile_hash FROM dwh.dim_inventory_profile)""")
            nm = self._load_fact_manufacturing(batch_id) if has["02"] else 0
            nd = self._load_fact_delivery(batch_id) if has["03"] else 0
            c.execute("UPDATE meta.inv_etl_batch SET mfg_rows=?, delivery_rows=? WHERE etl_batch_id=?", [nm, nd, batch_id])
            c.execute("COMMIT")
        except Exception:
            c.execute("ROLLBACK")
            raise
        return {"etl_batch_id": batch_id, "mfg_inserted": nm, "delivery_inserted": nd, "delta_rows": has}

    def _load_fact_manufacturing(self, batch_id: int) -> int:
        d = lambda col: DK.format(c=f"s.{col}")  # noqa: E731
        return self._step("incremental insert", "dwh.fact_manufacturing_batch", f"""
            INSERT INTO dwh.fact_manufacturing_batch
            WITH s AS (SELECT * FROM stage.inv_02 QUALIFY row_number() OVER (PARTITION BY manufacturingorderid ORDER BY _ods_row_id::BIGINT DESC) = 1)
            SELECT nextval('dwh.seq_mfg_key'), {d('orderdate')}, {d('plannedstartdate')}, {d('actualstartdate')},
                   {d('plannedcompletiondate')}, {d('actualcompletiondate')}, {d('batchreleasedate')}, {d('expirydate')},
                   coalesce(m.medicine_key, mc.medicine_key, -1), coalesce(p.plant_key, -1), coalesce(b.batch_key, -1),
                   s.manufacturingorderid, s.demandsignalsource, s.planningruntype, s.manufacturingpriority, s.batchstatus,
                   s.qualityteststatus, s.deviationflag, s.deviationcategory, nullif(s.delayreason, ''),
                   TRY_CAST(s.plannedquantitypacks AS INT), TRY_CAST(s.actualquantitypacks AS INT),
                   TRY_CAST(s.rejectedquantitypacks AS INT), TRY_CAST(s.releasedquantitypacks AS INT),
                   TRY_CAST(s.yieldpct AS DECIMAL(5,2)), TRY_CAST(s.manufacturingleadtimedays AS SMALLINT),
                   datediff('day', TRY_CAST(s.orderdate AS DATE), TRY_CAST(s.batchreleasedate AS DATE)),
                   TRY_CAST(s.delaydays AS SMALLINT), TRY_CAST(s.setuphours AS DECIMAL(6,2)), TRY_CAST(s.runhours AS DECIMAL(6,2)),
                   TRY_CAST(s.downtimehours AS DECIMAL(6,2)), TRY_CAST(s.laborcostusd AS DECIMAL(12,2)),
                   TRY_CAST(s.materialcostusd AS DECIMAL(12,2)), TRY_CAST(s.overheadcostusd AS DECIMAL(12,2)),
                   TRY_CAST(s.totalmanufacturingcostusd AS DECIMAL(12,2)), TRY_CAST(s.costperreleasedpackusd AS DECIMAL(10,4)),
                   s._ods_row_id::BIGINT, {batch_id}, now()::TIMESTAMP
            FROM s
            LEFT JOIN dwh.dim_medicine m ON m.medicine_id = s.medicineid AND TRY_CAST(s.orderdate AS DATE) BETWEEN m.effective_from AND m.effective_to
            LEFT JOIN dwh.dim_medicine mc ON mc.medicine_id = s.medicineid AND mc.is_current
            LEFT JOIN dwh.dim_plant p ON p.plant_id = s.plantid
            LEFT JOIN dwh.dim_batch b ON b.production_batch_id = s.productionbatchid
            WHERE s.manufacturingorderid NOT IN (SELECT manufacturing_order_id FROM dwh.fact_manufacturing_batch)""")

    def _load_fact_delivery(self, batch_id: int) -> int:
        d = lambda col: DK.format(c=f"s.{col}")  # noqa: E731
        return self._step("incremental insert", "dwh.fact_inbound_delivery", f"""
            INSERT INTO dwh.fact_inbound_delivery
            WITH s AS (SELECT * FROM stage.inv_03
                       QUALIFY row_number() OVER (PARTITION BY shipmentid, shipmentlinenumber ORDER BY _ods_row_id::BIGINT DESC) = 1)
            SELECT nextval('dwh.seq_delivery_key'), {d('dispatchdate')}, {d('promiseddeliverydate')}, {d('actualdeliverydate')},
                   coalesce(m.medicine_key, mc.medicine_key, -1), coalesce(p.plant_key, -1), coalesce(w.warehouse_key, -1),
                   coalesce(ca.carrier_key, -1), coalesce(b.batch_key, -1),
                   s.shipmentid, TRY_CAST(s.shipmentlinenumber AS SMALLINT), s.manufacturingorderid, s.transportmode,
                   s.coldchainrequiredflag, s.shipmentstatus, s.ontimedeliveryflag, s.infulldeliveryflag, s.otifflag,
                   s.temperatureexcursionflag, nullif(s.deliveryexceptionreason, ''),
                   TRY_CAST(s.shippedquantitypacks AS INT), TRY_CAST(s.receivedquantitypacks AS INT),
                   TRY_CAST(s.damagedquantitypacks AS INT), TRY_CAST(s.shortquantitypacks AS INT),
                   TRY_CAST(s.distancemiles AS INT), TRY_CAST(s.transithours AS INT),
                   TRY_CAST(s.freightcostusd AS DECIMAL(12,2)), TRY_CAST(s.freightcostperpackusd AS DECIMAL(10,4)),
                   s._ods_row_id::BIGINT, {batch_id}, now()::TIMESTAMP
            FROM s
            LEFT JOIN dwh.dim_medicine m ON m.medicine_id = s.medicineid AND TRY_CAST(s.dispatchdate AS DATE) BETWEEN m.effective_from AND m.effective_to
            LEFT JOIN dwh.dim_medicine mc ON mc.medicine_id = s.medicineid AND mc.is_current
            LEFT JOIN dwh.dim_plant p ON p.plant_id = s.originplantid
            LEFT JOIN dwh.dim_warehouse w ON w.warehouse_id = s.destinationwarehouseid
            LEFT JOIN dwh.dim_carrier ca ON ca.carrier_id = s.carrierid
            LEFT JOIN dwh.dim_batch b ON b.production_batch_id = s.productionbatchid
            WHERE NOT EXISTS (SELECT 1 FROM dwh.fact_inbound_delivery f
                              WHERE f.shipment_id = s.shipmentid AND f.shipment_line_number = TRY_CAST(s.shipmentlinenumber AS SMALLINT))""")

    # ------------------------------------------------------------------ 3 one snapshot partition (month)
    def load_partition(self, month: str) -> dict:
        t0 = time.perf_counter()
        batch_id = self.con.execute("SELECT max(etl_batch_id) FROM meta.inv_etl_batch").fetchone()[0]
        n = self._step(f"partition {month}", "dwh.fact_inventory_snapshot", f"""
            INSERT INTO dwh.fact_inventory_snapshot
            WITH s AS (SELECT *, TRY_CAST(snapshotdate AS DATE) sd, {PROFILE_HASH} ph FROM stage.inv_04
                       WHERE left(snapshotdate, 7) = ?
                       QUALIFY row_number() OVER (PARTITION BY warehouselotid, snapshotdate ORDER BY _ods_row_id::BIGINT DESC) = 1)
            SELECT nextval('dwh.seq_inventory_key'), {DK.format(c='s.snapshotdate')}, {DK.format(c='s.batchexpirydate')},
                   coalesce(w.warehouse_key, -1), coalesce(m.medicine_key, mc.medicine_key, -1), coalesce(b.batch_key, -1),
                   coalesce(ip.inventory_profile_key, -1),
                   s.inventorysnapshotid, s.warehouselotid, s.inboundshipmentid, s.storagezoneid,
                   s.openingquantitypacks::INT, s.receivedquantitypacks::INT, s.putawayquantitypacks::INT,
                   s.quarantinequantitypacks::INT, s.availablequantitypacks::INT, s.reservedquantitypacks::INT,
                   s.pickedquantitypacks::INT, s.shippedquantitypacks::INT, s.transferinquantitypacks::INT,
                   s.transferoutquantitypacks::INT, s.damagedquantitypacks::INT, s.expiredquantitypacks::INT,
                   s.adjustmentquantitypacks::INT, s.closingquantitypacks::INT, s.cyclecountvariancepacks::INT,
                   TRY_CAST(s.docktostockhours AS DECIMAL(6,2)), TRY_CAST(s.orderpickingaccuracypct AS DECIMAL(5,2)),
                   s.allocatedbincapacitypacks::INT, TRY_CAST(s.daystoexpiry AS SMALLINT),
                   coalesce(m.wholesale_price_usd, mc.wholesale_price_usd),
                   s.closingquantitypacks::INT * coalesce(m.wholesale_price_usd, mc.wholesale_price_usd),
                   s._ods_row_id::BIGINT, {batch_id}, now()::TIMESTAMP
            FROM s
            LEFT JOIN dwh.dim_warehouse w ON w.warehouse_id = s.warehouseid
            LEFT JOIN dwh.dim_medicine m ON m.medicine_id = s.medicineid AND s.sd BETWEEN m.effective_from AND m.effective_to
            LEFT JOIN dwh.dim_medicine mc ON mc.medicine_id = s.medicineid AND mc.is_current
            LEFT JOIN dwh.dim_batch b ON b.production_batch_id = s.productionbatchid
            LEFT JOIN dwh.dim_inventory_profile ip ON ip.profile_hash = s.ph
            WHERE NOT EXISTS (SELECT 1 FROM dwh.fact_inventory_snapshot f
                              WHERE f.warehouse_lot_id = s.warehouselotid AND f.snapshot_date_key = {DK.format(c='s.snapshotdate')})
            ORDER BY 2, 4, 5""", [month])
        sec = round(time.perf_counter() - t0, 3)
        with pg_conn() as c, c.cursor() as cur:
            cur.execute("""INSERT INTO ops.inv_partition_log (dag_run_id, refresh_no, partition_month, rows_loaded, duration_sec)
                           VALUES (%s,%s,%s,%s,%s)""", (self.dag_run_id, self.refresh_no, month, n, sec))
        return {"partition": month, "rows": n, "seconds": sec}

    # ------------------------------------------------------------------ 4 finalize
    DQ_CHECKS = [
        ("stock identity: closing = opening + in - out + adj", "dwh.fact_inventory_snapshot",
         """SELECT count(*) FROM dwh.fact_inventory_snapshot WHERE closing_qty_packs <> opening_qty_packs + received_qty_packs
            + transfer_in_qty_packs - shipped_qty_packs - transfer_out_qty_packs - damaged_qty_packs - expired_qty_packs + adjustment_qty_packs"""),
        ("closing = available + reserved + quarantine", "dwh.fact_inventory_snapshot",
         "SELECT count(*) FROM dwh.fact_inventory_snapshot WHERE closing_qty_packs <> available_qty_packs + reserved_qty_packs + quarantine_qty_packs"),
        ("duplicate lot x day grain", "dwh.fact_inventory_snapshot",
         "SELECT count(*) FROM (SELECT warehouse_lot_id, snapshot_date_key FROM dwh.fact_inventory_snapshot GROUP BY ALL HAVING count(*) > 1)"),
        ("negative closing stock", "dwh.fact_inventory_snapshot", "SELECT count(*) FROM dwh.fact_inventory_snapshot WHERE closing_qty_packs < 0"),
        ("unknown medicine key (-1)", "dwh.fact_inventory_snapshot", "SELECT count(*) FROM dwh.fact_inventory_snapshot WHERE medicine_key = -1"),
        ("unknown warehouse key (-1)", "dwh.fact_inventory_snapshot", "SELECT count(*) FROM dwh.fact_inventory_snapshot WHERE warehouse_key = -1"),
        ("days_to_expiry <> expiry - snapshot", "dwh.fact_inventory_snapshot",
         """SELECT count(*) FROM dwh.fact_inventory_snapshot f JOIN dwh.dim_date s ON s.date_key = f.snapshot_date_key
            JOIN dwh.dim_date e ON e.date_key = f.expiry_date_key WHERE f.days_to_expiry <> greatest(datediff('day', s.full_date, e.full_date), 0)"""),
        ("expired stock still available to pick", "dwh.fact_inventory_snapshot",
         "SELECT count(*) FROM dwh.fact_inventory_snapshot WHERE days_to_expiry = 0 AND available_qty_packs > 0"),
        ("orphan batch key (RI)", "dwh.fact_inventory_snapshot",
         "SELECT count(*) FROM dwh.fact_inventory_snapshot f LEFT JOIN dwh.dim_batch b USING (batch_key) WHERE b.batch_key IS NULL"),
        ("duplicate shipment line", "dwh.fact_inbound_delivery",
         "SELECT count(*) - count(DISTINCT shipment_id || '#' || shipment_line_number) FROM dwh.fact_inbound_delivery"),
        ("received > shipped", "dwh.fact_inbound_delivery", "SELECT count(*) FROM dwh.fact_inbound_delivery WHERE received_qty_packs > shipped_qty_packs"),
        ("released = actual - rejected", "dwh.fact_manufacturing_batch",
         "SELECT count(*) FROM dwh.fact_manufacturing_batch WHERE released_qty_packs <> actual_qty_packs - rejected_qty_packs"),
        ("inferred batch members (info)", "dwh.dim_batch", "SELECT count(*) * 0 FROM dwh.dim_batch WHERE is_inferred"),
    ]

    def finalize(self) -> dict:
        c = self.con
        t0 = time.perf_counter()
        for code in CODES:  # advance watermarks only after every partition is in
            t = DOMAINS[code].ods_table
            mx = c.execute(f"SELECT max(_ods_row_id::BIGINT) FROM stage.inv_{code}").fetchone()[0]
            if mx is not None:
                c.execute("""INSERT INTO meta.etl_watermark VALUES (?, ?, now()) ON CONFLICT (source_table)
                             DO UPDATE SET last_row_id = excluded.last_row_id, updated_at = excluded.updated_at""", [t, mx])
        bid = c.execute("SELECT max(etl_batch_id) FROM meta.inv_etl_batch").fetchone()[0]
        snap = c.execute("SELECT count(*) FROM dwh.fact_inventory_snapshot WHERE etl_batch_id = ?", [bid]).fetchone()[0]
        parts = c.execute("""SELECT CASE WHEN min(d.year_month) = max(d.year_month) THEN min(d.year_month)
                                    ELSE min(d.year_month) || ' to ' || max(d.year_month) END FROM dwh.fact_inventory_snapshot f
                             JOIN dwh.dim_date d ON d.date_key = f.snapshot_date_key WHERE f.etl_batch_id = ?""", [bid]).fetchone()[0]
        c.execute("UPDATE meta.inv_etl_batch SET ended_at = now(), snapshot_rows = ?, partitions = ? WHERE etl_batch_id = ?",
                  [snap, parts, bid])
        for code in CODES:
            c.execute(f"DELETE FROM stage.inv_{code}")
        dq = []
        for name, table, sql in self.DQ_CHECKS:
            n = c.execute(sql).fetchone()[0]
            dq.append(dict(check_name=name, target_table=table, failed_rows=int(n), status="PASS" if n == 0 else "WARN"))
        inferred = c.execute("SELECT count(*) FROM dwh.dim_batch WHERE is_inferred").fetchone()[0]
        with pg_conn() as pg, pg.cursor() as cur:
            for r in dq:
                cur.execute("""INSERT INTO ops.dq_results (dag_run_id, refresh_no, check_name, target_table, failed_rows, status)
                               VALUES (%s,%s,%s,%s,%s,%s)""",
                            (self.dag_run_id, self.refresh_no, r["check_name"], r["target_table"], r["failed_rows"], r["status"]))
        self.log.append(dict(step="watermarks + DQ", target_table="meta.etl_watermark", rows=0, sec=round(time.perf_counter() - t0, 3)))
        return {"etl_batch_id": bid, "snapshot_rows": snap, "partitions": parts, "inferred_batches": inferred, "dq": dq}


# ---------------------------------------------------------------------- gold, lake, serving
def build_gold() -> dict:
    con = duck()
    t0 = time.perf_counter()
    duck_run_file(con, "gold_inventory.sql")
    duck_run_file(con, "gold_inventory_actions.sql")
    broken = [name for name, sql in GOLD_RULES.items() if con.execute(sql).fetchone()[0]]
    if broken:
        con.close()
        raise ValueError(f"inventory advice breaks its rules, nothing published: {broken}")
    rows = {t: con.execute(f"SELECT count(*) FROM gold.{t}").fetchone()[0] for t in GOLD_TABLES}
    con.close()
    return {"seconds": round(time.perf_counter() - t0, 2), "rows": rows}


def export_lake() -> dict:
    """FactInventorySnapshot partitioned by SnapshotDate (year / month Hive partitions) in the parquet lake."""
    con = duck(read_only=True)
    out = config.LAKE_DIR / "gold"
    fact_dir = out / "fact_inventory_snapshot"
    if fact_dir.exists():
        shutil.rmtree(fact_dir)
    out.mkdir(parents=True, exist_ok=True)
    con.execute(f"""COPY (SELECT f.*, d.year AS snapshot_year, d.month_no AS snapshot_month
                         FROM dwh.fact_inventory_snapshot f JOIN dwh.dim_date d ON d.date_key = f.snapshot_date_key)
                    TO '{fact_dir}' (FORMAT PARQUET, PARTITION_BY (snapshot_year, snapshot_month), COMPRESSION ZSTD)""")
    for t in ("fact_manufacturing_batch", "fact_inbound_delivery"):
        con.execute(f"COPY dwh.{t} TO '{out / (t + '.parquet')}' (FORMAT PARQUET)")
    for t in GOLD_TABLES:
        con.execute(f"COPY gold.{t} TO '{out / (t + '.parquet')}' (FORMAT PARQUET)")
    con.close()
    return {"partitions": len(list(fact_dir.glob("snapshot_year=*/snapshot_month=*")))}


def publish() -> dict:
    """Gold inventory tables + inventory dimensions -> Postgres mart_serving, then indexes + materialized view."""
    from sdi.db import pg_run_file
    from sdi.serving import publish_tables
    res = publish_tables([("gold", t) for t in GOLD_TABLES] + [("dwh", t) for t in DIM_TABLES])
    pg_run_file("serving_inventory.sql")
    with pg_conn() as pg, pg.cursor() as cur:
        cur.execute("REFRESH MATERIALIZED VIEW mart_serving.mv_inv_status_by_warehouse")
    return res


def run_all(dag_run_id: str = "manual", refresh_no: int | None = None) -> dict:
    """Same steps as the Airflow DAG, in one call (scripts/run_local.py)."""
    started = datetime.utcnow()
    m = InventoryMart(dag_run_id, refresh_no)
    try:
        months = m.extract()
        res = m.load_dimensions_and_facts()
        res["partitions"] = [m.load_partition(mo) for mo in months]
        res.update(m.finalize())
    finally:
        m.close()
    res["gold"] = build_gold()
    res["lake"] = export_lake()
    res["serving"] = publish()
    res["seconds"] = (datetime.utcnow() - started).total_seconds()
    return res
