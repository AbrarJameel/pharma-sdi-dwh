"""Phase 3 - End-to-End Traceability & Cold Chain mart (ODS/Postgres -> DuckDB star schema -> gold -> serving).

Airflow DAG trc_06_traceability_mart calls these functions, one per task:
  extract()               ODS delta of 07 (watermark on _ods_row_id) -> stage.trc_07
  load_dimensions()       DimDevice, DimStorageZone, DimVehicle (SCD1), DimTelemetryProfile (junk), DimHour
  load_readings()         FactSensorReading with a dynamic range check: every reading is compared with the limits of
                          the medicine it protects (DimMedicine), not with the flag in the file
  build_exposure()        FactHourlyExposure, FactExcursionEvent, FactLotExposure for the devices that sent data
  finalize()              watermark, batch log, data-quality checks
Conformed with Phase 1 / 2: DimMedicine, DimDate, DimBatch, DimWarehouse, FactInboundDelivery (03) and
FactInventorySnapshot (04), so one lot can be followed from the plant to the pharmacy.
"""
from __future__ import annotations

import shutil
import time

from sdi import config
from sdi.db import duck, duck_run_file, pg_conn, pg_export_csv, pg_query
from sdi.domains import DOMAINS

ODS = DOMAINS["07"].ods_table
TS = "TRY_CAST(replace(left({c}, 19), 'T', ' ') AS TIMESTAMP)"
DK = "CAST(strftime({c}, '%Y%m%d') AS INT)"

# quality rules (assumptions, listed in the report and in the Excel sheet Thresholds)
CRITICAL_DEV_C = 3.0        # degrees outside the range
CRITICAL_HOURS = 6.0        # hours outside the range
HOLD_DEV_AMBIENT_C = 5.0    # room-temperature lots: hold above 30 C / below 10 C; a shorter, smaller breach is released with a note
SHOCK_WARNING_G, SHOCK_CRITICAL_G = 2.5, 3.5
MKT_K = 10000.0             # activation energy 83.144 kJ/mol divided by the gas constant (mean kinetic temperature)

GOLD_TABLES = ["trc_kpi", "trc_refresh_history", "trc_zone_day", "trc_zone_status", "trc_events", "trc_lot_exposure",
               "trc_alarm_monthly", "trc_coverage_monthly", "trc_sensor_plan", "trc_shipment", "trc_delivery_line", "trc_carrier_scorecard",
               "trc_carrier_quarter", "trc_air_review", "trc_lot_passport", "trc_lot_timeline", "trc_downstream",
               "trc_hold_list", "trc_trip_hour"]
DIM_TABLES = ["dim_device", "dim_storage_zone", "dim_vehicle"]
GOLD_RULES = {      # a violation stops the publish, so a wrong list never reaches a dashboard
    "a sensor is moved twice": "SELECT count(*) - count(DISTINCT device_id) FROM gold.trc_sensor_plan WHERE device_id IS NOT NULL",
    "a watched zone receives a second sensor": """SELECT count(*) FROM gold.trc_sensor_plan p JOIN gold.trc_zone_status z
                                                  ON z.storage_zone_id = p.to_zone WHERE z.has_sensor""",
    "a lot on the QA list has no stock and sent nothing out": "SELECT count(*) FROM gold.trc_hold_list WHERE packs_on_hand <= 0 AND packs_shipped_after <= 0",
    "coverage outside 0-100 %": "SELECT count(*) FROM gold.trc_coverage_monthly WHERE covered_pct NOT BETWEEN 0 AND 100",
}


def ready() -> bool:
    """The mart needs the Phase-1 and Phase-2 dimensions and facts first."""
    con = duck(read_only=True)
    try:
        n = con.execute("""SELECT count(*) FROM duckdb_tables() WHERE schema_name = 'dwh' AND table_name IN
                           ('dim_medicine', 'fact_inbound_delivery', 'fact_inventory_snapshot')""").fetchone()[0]
    finally:
        con.close()
    return n == 3


class TraceabilityMart:
    def __init__(self, dag_run_id: str = "manual", refresh_no: int | None = None):
        self.dag_run_id, self.refresh_no = dag_run_id, refresh_no
        self.con = duck()
        self.log: list[dict] = []

    def close(self) -> None:
        if self.log:
            from sdi.inventory import _log
            _log(self.log, self.dag_run_id, self.refresh_no)
        self.con.close()

    def _step(self, step: str, table: str, sql: str) -> int:
        t0 = time.perf_counter()
        before = self.con.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        self.con.execute(sql)
        n = self.con.execute(f"SELECT count(*) FROM {table}").fetchone()[0] - before
        self.log.append(dict(step=step, target_table=table, rows=n, sec=round(time.perf_counter() - t0, 3)))
        return n

    # ------------------------------------------------------------------ 1 extract
    def extract(self) -> int:
        duck_run_file(self.con, "ddl_traceability.sql")
        t0 = time.perf_counter()
        wm = self.con.execute("SELECT last_row_id FROM meta.etl_watermark WHERE source_table = ?", [ODS]).fetchone()
        wm = wm[0] if wm else 0
        if not pg_query("SELECT to_regclass(%s) IS NOT NULL AS e", (f"ods.{ODS}",)).e[0]:
            self.con.execute("CREATE OR REPLACE TABLE stage.trc_07 AS SELECT NULL::VARCHAR AS _ods_row_id WHERE false")
            return 0
        path = config.WAREHOUSE_DIR / f".stage_{ODS}.csv"
        path.write_text(pg_export_csv(f"SELECT * FROM ods.{ODS} WHERE _ods_row_id > {wm} ORDER BY _ods_row_id").getvalue())
        self.con.execute(f"CREATE OR REPLACE TABLE stage.trc_07 AS SELECT * FROM read_csv('{path}', all_varchar=true, header=true)")
        path.unlink()
        n = self.con.execute("SELECT count(*) FROM stage.trc_07").fetchone()[0]
        self.log.append(dict(step="extract ODS delta", target_table="stage.trc_07", rows=n, sec=round(time.perf_counter() - t0, 3)))
        return n

    # ------------------------------------------------------------------ 2 dimensions
    def load_dimensions(self) -> dict:
        c = self.con
        if c.execute("SELECT count(*) FROM dwh.dim_hour").fetchone()[0] == 0:
            c.execute("""
            INSERT INTO dwh.dim_hour SELECT h, lpad(h::VARCHAR, 2, '0') || ':00', CASE WHEN h < 6 THEN 'Night' WHEN h < 12 THEN 'Morning'
                   WHEN h < 18 THEN 'Afternoon' ELSE 'Evening' END FROM range(24) t(h);
            INSERT INTO dwh.dim_device VALUES (-1, 'UNKNOWN', NULL, NULL, NULL, NULL, NULL, now());
            INSERT INTO dwh.dim_storage_zone VALUES (-1, 'NOT IN A WAREHOUSE', NULL, 'In transit', NULL, NULL, NULL, false, now());
            INSERT INTO dwh.dim_vehicle VALUES (-1, 'NOT ON THE ROAD', NULL, NULL, 'In warehouse', false, now());
            INSERT INTO dwh.dim_telemetry_profile (telemetry_profile_key, alert_severity, profile_hash) VALUES (-1, 'Unknown', 'UNKNOWN');""")
        out = {}
        out["devices"] = self._step("SCD1 upsert", "dwh.dim_device", """
            INSERT INTO dwh.dim_device
            SELECT nextval('dwh.seq_device_key'), deviceid, max(devicetype), max(assettype), max(coalesce(nullif(storagezoneid, ''), shipmentid)),
                   CASE WHEN max(assettype) = 'WarehouseZone' THEN 180 ELSE 60 END, max(sourcestream), now()
            FROM stage.trc_07 WHERE deviceid NOT IN (SELECT device_id FROM dwh.dim_device) GROUP BY deviceid""")
        # every zone that holds stock (04) or a sensor (07); limits come from the medicines of that storage type
        c.execute("""CREATE OR REPLACE TEMP TABLE lim AS SELECT is_cold_chain AS cold, max(storage_min_temp_c) lo, min(storage_max_temp_c) hi,
                     min(max_humidity_pct) hum FROM dwh.dim_medicine WHERE is_current AND medicine_key > 0 GROUP BY 1""")
        out["zones"] = self._step("SCD1 upsert", "dwh.dim_storage_zone", """
            INSERT INTO dwh.dim_storage_zone
            SELECT nextval('dwh.seq_zone_key'), z, left(z, 5), CASE WHEN l.cold THEN 'Cold room (2-8 C)' ELSE 'Ambient (15-25 C)' END,
                   l.lo, l.hi, l.hum, false, now()
            FROM (SELECT DISTINCT storage_zone_id z FROM dwh.fact_inventory_snapshot
                  UNION SELECT DISTINCT storagezoneid FROM stage.trc_07) JOIN lim l ON l.cold = contains(z, '-COLD-')
            WHERE z <> '' AND z NOT IN (SELECT storage_zone_id FROM dwh.dim_storage_zone) ORDER BY z""")
        c.execute("""UPDATE dwh.dim_storage_zone SET min_temp_c = l.lo, max_temp_c = l.hi, max_humidity_pct = l.hum
                     FROM lim l WHERE zone_key > 0 AND l.cold = contains(storage_zone_id, '-COLD-')""")
        c.execute("""UPDATE dwh.dim_storage_zone SET has_sensor = true
                     WHERE storage_zone_id IN (SELECT home_id FROM dwh.dim_device WHERE asset_type = 'WarehouseZone')""")
        out["vehicles"] = self._step("SCD1 upsert", "dwh.dim_vehicle", """
            INSERT INTO dwh.dim_vehicle
            SELECT nextval('dwh.seq_vehicle_key'), v, carrier_id, carrier_name, transport_mode, transport_mode ILIKE 'refrig%', now() FROM (
                SELECT DISTINCT c.carrier_id || '-' || upper(replace(d.transport_mode, ' ', '_')) v, c.carrier_id, c.carrier_name, d.transport_mode
                FROM dwh.fact_inbound_delivery d JOIN dwh.dim_carrier c USING (carrier_key) WHERE c.carrier_key > 0)
            WHERE v NOT IN (SELECT vehicle_id FROM dwh.dim_vehicle) ORDER BY v""")
        return out

    # ------------------------------------------------------------------ 3 readings
    def load_readings(self) -> dict:
        c = self.con
        bid = c.execute("SELECT coalesce(max(etl_batch_id), 0) + 1 FROM meta.trc_etl_batch").fetchone()[0]
        c.execute("INSERT INTO meta.trc_etl_batch (etl_batch_id, dag_run_id, refresh_no, started_at) VALUES (?,?,?,now())",
                  [bid, self.dag_run_id, self.refresh_no])
        num = lambda col: f"TRY_CAST(s.{col} AS DOUBLE)"  # noqa: E731
        c.execute("""CREATE OR REPLACE TEMP TABLE ship AS
            SELECT d.shipment_id, max(m.storage_min_temp_c) lo, min(m.storage_max_temp_c) hi, min(m.max_humidity_pct) hum,
                   max(d.warehouse_key) warehouse_key, max(v.vehicle_key) vehicle_key
            FROM dwh.fact_inbound_delivery d JOIN dwh.dim_medicine m USING (medicine_key) JOIN dwh.dim_carrier ca USING (carrier_key)
            LEFT JOIN dwh.dim_vehicle v ON v.carrier_id = ca.carrier_id AND v.transport_mode = d.transport_mode GROUP BY 1""")
        c.execute(f"""CREATE OR REPLACE TEMP TABLE rd AS
            WITH s AS (SELECT * FROM stage.trc_07 QUALIFY row_number() OVER (PARTITION BY sensorreadingid ORDER BY _ods_row_id::BIGINT DESC) = 1),
            b AS (SELECT s.sensorreadingid, {TS.format(c='s.eventtimestamputc')} ets, dv.device_key, coalesce(z.zone_key, -1) zone_key,
                       coalesce(sh.warehouse_key, w.warehouse_key, -1) warehouse_key, coalesce(sh.vehicle_key, -1) vehicle_key,
                       nullif(s.shipmentid, '') shipment_id, {num('temperaturec')} t, {num('relativehumiditypct')} h, {num('shockg')} g,
                       {num('batterylevelpct')} bat, TRY_CAST(s.signalstrengthdbm AS SMALLINT) sig, {num('latitude')} lat, {num('longitude')} lon,
                       coalesce(z.min_temp_c, sh.lo, {num('storagemintempc')}) lo, coalesce(z.max_temp_c, sh.hi, {num('storagemaxtempc')}) hi,
                       coalesce(z.max_humidity_pct, sh.hum, {num('maxhumiditypct')}) hmax,
                       s.temperaturebreachflag tf, s.humiditybreachflag hf, s.dooropenflag = 'Y' door, s.readingquality rq,
                       s.latearrivalflag = 'Y' late, TRY_CAST(s.datalatencyseconds AS INT) lat_s, coalesce(s._ingest_mode, 'batch') AS ing_mode,
                       s._ods_row_id::BIGINT rid
                  FROM s JOIN dwh.dim_device dv ON dv.device_id = s.deviceid
                  LEFT JOIN dwh.dim_storage_zone z ON z.storage_zone_id = nullif(s.storagezoneid, '')
                  LEFT JOIN dwh.dim_warehouse w ON w.warehouse_id = nullif(s.warehouseid, '')
                  LEFT JOIN ship sh ON sh.shipment_id = nullif(s.shipmentid, ''))
            SELECT *, round(greatest(t - hi, lo - t, 0), 2) dev, h > hmax hb, g > {SHOCK_WARNING_G} gb,
                   CASE WHEN t > hi THEN 'Too warm' WHEN t < lo THEN 'Too cold' ELSE 'In range' END ts_,
                   CASE WHEN greatest(t - hi, lo - t) >= {CRITICAL_DEV_C} OR g > {SHOCK_CRITICAL_G} THEN 'Critical'
                        WHEN greatest(t - hi, lo - t) > 0 OR h > hmax OR g > {SHOCK_WARNING_G} THEN 'Warning' ELSE 'Normal' END sev,
                   NULL::VARCHAR ph
            FROM b WHERE ets IS NOT NULL AND t IS NOT NULL""")
        c.execute("UPDATE rd SET ph = md5(concat_ws('|', sev, ts_, hb, gb, door, rq, late))")
        c.execute("BEGIN TRANSACTION")
        try:
            self._step("insert new combinations", "dwh.dim_telemetry_profile", """
                INSERT INTO dwh.dim_telemetry_profile SELECT nextval('dwh.seq_tel_profile_key'), sev, ts_, hb, gb, door, rq, late, ph
                FROM (SELECT DISTINCT sev, ts_, hb, gb, door, rq, late, ph FROM rd) WHERE ph NOT IN (SELECT profile_hash FROM dwh.dim_telemetry_profile)""")
            n = self._step("incremental insert", "dwh.fact_sensor_reading", f"""
                INSERT INTO dwh.fact_sensor_reading
                SELECT nextval('dwh.seq_reading_key'), {DK.format(c='ets')}, hour(ets), device_key, zone_key, warehouse_key, vehicle_key,
                       p.telemetry_profile_key, sensorreadingid, shipment_id, ets, t, h, g, bat, sig, lat, lon, lo, hi, hmax, dev,
                       (tf = 'Y') <> (dev > 0) OR (hf = 'Y') <> hb, lat_s, ing_mode, rid, {bid}, now()::TIMESTAMP
                FROM rd JOIN dwh.dim_telemetry_profile p ON p.profile_hash = rd.ph
                WHERE NOT EXISTS (SELECT 1 FROM dwh.fact_sensor_reading f WHERE f.sensor_reading_id = rd.sensorreadingid)
                ORDER BY ets, device_key""")
            c.execute(f"""UPDATE meta.trc_etl_batch SET reading_rows = {n}, first_event = (SELECT min(ets) FROM rd), last_event = (SELECT max(ets) FROM rd),
                          ingest_modes = (SELECT string_agg(DISTINCT ing_mode, '+') FROM rd) WHERE etl_batch_id = {bid}""")
            c.execute("COMMIT")
        except Exception:
            c.execute("ROLLBACK")
            raise
        return {"etl_batch_id": bid, "readings_inserted": n}

    # ------------------------------------------------------------------ 4 hourly exposure, events, lots
    def build_exposure(self) -> dict:
        """Rebuild the derived facts for every device that sent data: the newest reading of a device can only be judged
        when the next one arrives (how long did it last, is the event over), so its rows are replaced, not appended."""
        c = self.con
        c.execute("BEGIN TRANSACTION")
        try:
            # open batches, not only the last one: if a run stopped half-way, the next run also repairs its devices
            c.execute("""CREATE OR REPLACE TEMP TABLE dev AS SELECT DISTINCT device_key FROM dwh.fact_sensor_reading
                         WHERE etl_batch_id IN (SELECT etl_batch_id FROM meta.trc_etl_batch WHERE ended_at IS NULL)""")
            c.execute("""CREATE OR REPLACE TEMP TABLE r AS
                SELECT f.*, d.interval_minutes iv, d.asset_type, lead(event_ts) OVER w AS nx,
                       least(coalesce(datediff('minute', event_ts, lead(event_ts) OVER w), d.interval_minutes), d.interval_minutes) AS mins,
                       humidity_pct > max_humidity_pct AS hb, CASE WHEN temperature_c > max_temp_c THEN 1 WHEN temperature_c < min_temp_c THEN -1 ELSE 0 END AS side
                FROM dwh.fact_sensor_reading f JOIN dwh.dim_device d USING (device_key)
                WHERE f.device_key IN (SELECT device_key FROM dev) WINDOW w AS (PARTITION BY f.device_key ORDER BY event_ts, reading_key)""")
            c.execute("DELETE FROM dwh.fact_hourly_exposure WHERE device_key IN (SELECT device_key FROM dev)")
            hours = self._step("hourly thermal exposure", "dwh.fact_hourly_exposure", """
                INSERT INTO dwh.fact_hourly_exposure
                SELECT device_key, max(zone_key), max(vehicle_key), CAST(strftime(date_trunc('hour', event_ts), '%Y%m%d') AS INT), hour(date_trunc('hour', event_ts)),
                       date_trunc('hour', event_ts), max(shipment_id), count(*), min(temperature_c), avg(temperature_c), max(temperature_c), avg(humidity_pct),
                       max(shock_g), count(*) FILTER (WHERE p.door_open), sum(CASE WHEN temp_deviation_c > 0 THEN mins ELSE 0 END), sum(temp_deviation_c * mins / 60.0)
                FROM r JOIN dwh.dim_telemetry_profile p USING (telemetry_profile_key) GROUP BY device_key, date_trunc('hour', event_ts)""")
            c.execute("DELETE FROM dwh.fact_excursion_event WHERE device_key IN (SELECT device_key FROM dev)")
            for typ, cond, dev, val in (("Temperature", "side <> 0", "temp_deviation_c", "temperature_c"),
                                        ("Humidity", "hb", "humidity_pct - max_humidity_pct", "humidity_pct"),
                                        ("Shock", f"shock_g > {SHOCK_WARNING_G}", f"shock_g - {SHOCK_WARNING_G}", "shock_g")):
                grp = "side" if typ == "Temperature" else f"({cond})::INT"
                dur = "0" if typ == "Shock" else "sum(mins) / 60.0"
                crit = {"Temperature": f"max({dev}) >= {CRITICAL_DEV_C} OR sum(mins) / 60.0 >= {CRITICAL_HOURS}",
                        "Humidity": "false", "Shock": f"max(shock_g) > {SHOCK_CRITICAL_G}"}[typ]
                self._step(f"detect {typ.lower()} events", "dwh.fact_excursion_event", f"""
                    INSERT INTO dwh.fact_excursion_event
                    WITH a AS (SELECT *, row_number() OVER (PARTITION BY device_key ORDER BY event_ts, reading_key)
                                       - row_number() OVER (PARTITION BY device_key, {grp} ORDER BY event_ts, reading_key) AS isl FROM r),
                    e AS (SELECT device_key, max(zone_key) zone_key, max(warehouse_key) warehouse_key, max(vehicle_key) vehicle_key, max(shipment_id) shipment_id,
                                 min(event_ts) t0, max(event_ts) t1, arg_max(nx, event_ts) nx, arg_max(iv, event_ts) iv, count(*) n, {dur} hrs, max(side) mx, min(side) mn,
                                 CASE WHEN max(side) > 0 OR '{typ}' <> 'Temperature' THEN max({val}) ELSE min({val}) END peak, max({dev}) dv,
                                 sum(({dev}) * mins / 60.0) dh, min(latency_seconds) FILTER (WHERE latency_seconds IS NOT NULL) lat, max(max_temp_c) hi, ({crit}) crit
                          FROM a WHERE {cond} GROUP BY device_key, {grp}, isl)
                    SELECT nextval('dwh.seq_event_key'), '{typ}', device_key, zone_key, warehouse_key, vehicle_key, CAST(strftime(t0, '%Y%m%d') AS INT),
                           CAST(strftime(t0 + to_seconds(coalesce(lat, 0)), '%Y%m%d') AS INT), CASE WHEN nx IS NULL AND zone_key > 0 THEN -1 ELSE CAST(strftime(coalesce(nx, t1), '%Y%m%d') AS INT) END,
                           shipment_id, t0, t0 + to_seconds(coalesce(lat, 0)), CASE WHEN nx IS NULL AND zone_key > 0 THEN NULL ELSE least(coalesce(nx, t1), t1 + to_minutes(iv::BIGINT)) END,
                           CASE WHEN nx IS NULL AND zone_key > 0 THEN 'Open' ELSE 'Closed' END, CASE WHEN crit THEN 'Critical' ELSE 'Warning' END,
                           CASE WHEN '{typ}' = 'Temperature' THEN CASE WHEN mx > 0 THEN 'Too warm' ELSE 'Too cold' END END,
                           n, hrs, peak, dv, CASE WHEN '{typ}' = 'Temperature' THEN dh END, NULL, CASE WHEN '{typ}' = 'Temperature' THEN hi END, now()::TIMESTAMP FROM e""")
            self._step("detect silent sensors", "dwh.fact_excursion_event", """
                INSERT INTO dwh.fact_excursion_event
                SELECT nextval('dwh.seq_event_key'), 'Sensor silent', device_key, zone_key, warehouse_key, vehicle_key, CAST(strftime(event_ts + to_minutes(iv::BIGINT), '%Y%m%d') AS INT),
                       CAST(strftime(event_ts + to_minutes(2 * iv::BIGINT), '%Y%m%d') AS INT), CAST(strftime(nx, '%Y%m%d') AS INT), shipment_id, event_ts + to_minutes(iv::BIGINT),
                       event_ts + to_minutes(2 * iv::BIGINT), nx, 'Closed', CASE WHEN datediff('minute', event_ts, nx) - iv >= 1440 THEN 'Critical' ELSE 'Warning' END, NULL, 0,
                       (datediff('minute', event_ts, nx) - iv) / 60.0, NULL, NULL, NULL, NULL, NULL, now()::TIMESTAMP
                FROM r WHERE nx IS NOT NULL AND datediff('minute', event_ts, nx) > 2 * iv""")
            # mean kinetic temperature: 24 h before the end of the event for cold rooms, 30 days for ambient, whole trip for a shipment
            c.execute(f"""CREATE OR REPLACE TEMP TABLE k AS
                SELECT e.event_key, {MKT_K} / -ln(avg(exp(-{MKT_K} / (f.temperature_c + 273.15)))) - 273.15 mkt
                FROM dwh.fact_excursion_event e JOIN dwh.fact_sensor_reading f ON f.device_key = e.device_key
                 AND (e.shipment_id IS NOT NULL OR f.event_ts BETWEEN coalesce(e.end_ts, now()::TIMESTAMP) - CASE WHEN e.max_allowed_c <= 8 THEN INTERVAL 24 HOUR ELSE INTERVAL 30 DAY END
                                                                  AND coalesce(e.end_ts, now()::TIMESTAMP))
                WHERE e.event_type = 'Temperature' AND e.device_key IN (SELECT device_key FROM dev) GROUP BY 1""")
            c.execute("UPDATE dwh.fact_excursion_event e SET mean_kinetic_temp_c = round(k.mkt, 2) FROM k WHERE k.event_key = e.event_key")
            lots = self._lot_exposure()
            c.execute("COMMIT")
        except Exception:
            c.execute("ROLLBACK")
            raise
        ev = dict(c.execute("SELECT event_type, count(*) FROM dwh.fact_excursion_event GROUP BY 1").fetchall())
        return {"devices": c.execute("SELECT count(*) FROM dev").fetchone()[0], "hourly_rows": hours, "events": ev, "lot_exposures": lots}

    def _lot_exposure(self) -> int:
        """Which lots were in the zone (04) or on the vehicle (03) while the alarm was running?"""
        disp = f"""CASE WHEN e.event_type = 'Temperature' AND (e.mean_kinetic_temp_c > e.max_allowed_c OR e.duration_hours >= {CRITICAL_HOURS}
                             OR e.peak_deviation >= {HOLD_DEV_AMBIENT_C} OR (e.max_allowed_c <= 8 AND e.severity = 'Critical')) THEN 'Hold for QA'
                        WHEN e.event_type = 'Shock' AND e.severity = 'Critical' THEN 'Inspect on arrival'
                        WHEN e.event_type = 'Humidity' AND e.duration_hours >= {CRITICAL_HOURS} THEN 'Inspect packaging'
                        WHEN e.event_type = 'Sensor silent' THEN 'No evidence: check' ELSE 'Release with note' END"""
        self.con.execute("DELETE FROM dwh.fact_lot_exposure")
        return self._step("lots exposed per event", "dwh.fact_lot_exposure", f"""
            INSERT INTO dwh.fact_lot_exposure
            SELECT e.event_key, arg_max(f.medicine_key, f.snapshot_date_key), max(f.batch_key), max(f.warehouse_key), -1, e.start_date_key, 'In warehouse',
                   f.warehouse_lot_id, max(f.inbound_shipment_id), max(f.closing_qty_packs + f.shipped_qty_packs),
                   max((f.closing_qty_packs + f.shipped_qty_packs) * f.unit_value_usd), {disp}
            FROM dwh.fact_excursion_event e JOIN dwh.dim_storage_zone z USING (zone_key)
            JOIN dwh.fact_inventory_snapshot f ON f.storage_zone_id = z.storage_zone_id AND f.closing_qty_packs + f.shipped_qty_packs > 0
             AND f.snapshot_date_key BETWEEN e.start_date_key AND CASE WHEN e.end_date_key = -1 THEN 99991231 ELSE e.end_date_key END
            WHERE e.zone_key > 0 GROUP BY ALL
            UNION ALL
            SELECT e.event_key, d.medicine_key, d.batch_key, d.warehouse_key, d.carrier_key, e.start_date_key, 'In transit', l.lot, e.shipment_id,
                   d.shipped_qty_packs, d.shipped_qty_packs * m.wholesale_price_usd, {disp}
            FROM dwh.fact_excursion_event e JOIN dwh.fact_inbound_delivery d ON d.shipment_id = e.shipment_id JOIN dwh.dim_medicine m USING (medicine_key)
            LEFT JOIN (SELECT inbound_shipment_id s, batch_key b, max(warehouse_lot_id) lot FROM dwh.fact_inventory_snapshot GROUP BY 1, 2) l
                   ON l.s = d.shipment_id AND l.b = d.batch_key
            WHERE e.shipment_id IS NOT NULL""")

    # ------------------------------------------------------------------ 5 finalize
    DQ_CHECKS = [
        ("duplicate sensor reading id", "dwh.fact_sensor_reading", "SELECT count(*) - count(DISTINCT sensor_reading_id) FROM dwh.fact_sensor_reading"),
        ("two readings of one device at the same time", "dwh.fact_sensor_reading",
         "SELECT count(*) FROM (SELECT device_key, event_ts FROM dwh.fact_sensor_reading GROUP BY ALL HAVING count(*) > 1)"),
        ("reading without a date in DimDate", "dwh.fact_sensor_reading",
         "SELECT count(*) FROM dwh.fact_sensor_reading f LEFT JOIN dwh.dim_date d ON d.date_key = f.event_date_key WHERE d.date_key IS NULL"),
        ("fixed sensor without a zone / warehouse", "dwh.fact_sensor_reading",
         "SELECT count(*) FROM dwh.fact_sensor_reading WHERE shipment_id IS NULL AND (zone_key = -1 OR warehouse_key = -1)"),
        ("transport reading without its shipment in 03", "dwh.fact_sensor_reading",
         "SELECT count(*) FROM dwh.fact_sensor_reading WHERE shipment_id IS NOT NULL AND vehicle_key = -1"),
        ("breach flag in file differs from our range check", "dwh.fact_sensor_reading", "SELECT count(*) FROM dwh.fact_sensor_reading WHERE file_flag_differs"),
        ("two hourly rows for one device and hour", "dwh.fact_hourly_exposure",
         "SELECT count(*) FROM (SELECT 1 FROM dwh.fact_hourly_exposure GROUP BY device_key, exposure_hour_ts HAVING count(*) > 1)"),
        ("hourly table covers every reading", "dwh.fact_hourly_exposure",
         "SELECT abs((SELECT count(*) FROM dwh.fact_sensor_reading) - (SELECT sum(readings) FROM dwh.fact_hourly_exposure))"),
        ("every out-of-range reading belongs to one event", "dwh.fact_excursion_event",
         """SELECT abs((SELECT count(*) FROM dwh.fact_sensor_reading WHERE temp_deviation_c > 0)
                       - (SELECT coalesce(sum(readings), 0) FROM dwh.fact_excursion_event WHERE event_type = 'Temperature'))"""),
        ("event ends before it starts", "dwh.fact_excursion_event", "SELECT count(*) FROM dwh.fact_excursion_event WHERE end_ts < start_ts"),
        ("lot exposure without event", "dwh.fact_lot_exposure",
         "SELECT count(*) FROM dwh.fact_lot_exposure l LEFT JOIN dwh.fact_excursion_event e USING (event_key) WHERE e.event_key IS NULL"),
        ("delivery says no excursion, logger shows one", "dwh.fact_lot_exposure",
         """SELECT count(DISTINCT e.shipment_id) FROM dwh.fact_excursion_event e JOIN dwh.fact_inbound_delivery d USING (shipment_id)
            WHERE e.event_type = 'Temperature' AND d.temperature_excursion_flag = 'N'"""),
        ("OTIF flag differs from dates and quantities", "dwh.fact_inbound_delivery",
         """SELECT count(*) FROM dwh.fact_inbound_delivery WHERE (otif_flag = 'Y') <>
            (actual_delivery_date_key <= promised_date_key AND received_qty_packs >= shipped_qty_packs)"""),
    ]
    TABLES = ("dwh.fact_sensor_reading", "dwh.fact_hourly_exposure", "dwh.fact_excursion_event", "dwh.fact_lot_exposure")

    def finalize(self) -> dict:
        c = self.con
        t0 = time.perf_counter()
        mx = c.execute("SELECT max(_ods_row_id::BIGINT) FROM stage.trc_07").fetchone()[0]
        if mx is not None:
            c.execute("""INSERT INTO meta.etl_watermark VALUES (?, ?, now()) ON CONFLICT (source_table)
                         DO UPDATE SET last_row_id = excluded.last_row_id, updated_at = excluded.updated_at""", [ODS, mx])
        c.execute("UPDATE meta.trc_etl_batch SET ended_at = now() WHERE ended_at IS NULL")
        c.execute("DELETE FROM stage.trc_07")
        dq = []
        for name, table, sql in self.DQ_CHECKS:
            n = int(c.execute(sql).fetchone()[0])
            dq.append(dict(check_name=name, target_table=table, failed_rows=n, status="PASS" if n == 0 else "WARN"))
        with pg_conn() as pg, pg.cursor() as cur:
            for r in dq:
                cur.execute("""INSERT INTO ops.dq_results (dag_run_id, refresh_no, check_name, target_table, failed_rows, status)
                               VALUES (%s,%s,%s,%s,%s,%s)""",
                            ("trc:" + self.dag_run_id, self.refresh_no, r["check_name"], r["target_table"], r["failed_rows"], r["status"]))
        self.log.append(dict(step="watermark + DQ", target_table="meta.etl_watermark (07)", rows=0, sec=round(time.perf_counter() - t0, 3)))
        return {"dq": dq}


# ---------------------------------------------------------------------- gold, lake, serving
def build_gold() -> dict:
    con = duck()
    t0 = time.perf_counter()
    try:
        duck_run_file(con, "gold_traceability.sql")
        broken = [name for name, sql in GOLD_RULES.items() if con.execute(sql).fetchone()[0]]
        if broken:
            raise ValueError(f"traceability results break their rules, nothing published: {broken}")
        rows = {t: con.execute(f"SELECT count(*) FROM gold.{t}").fetchone()[0] for t in GOLD_TABLES}
    finally:
        con.close()
    return {"seconds": round(time.perf_counter() - t0, 2), "rows": rows}


def export_lake() -> dict:
    """FactSensorReading partitioned by event year / month; gold tables as parquet (also the source of the Power BI file)."""
    con = duck(read_only=True)
    out = config.LAKE_DIR / "gold"
    fact_dir = out / "fact_sensor_reading"
    if fact_dir.exists():
        shutil.rmtree(fact_dir)
    out.mkdir(parents=True, exist_ok=True)
    con.execute(f"""COPY (SELECT *, year(event_ts) AS event_year, month(event_ts) AS event_month FROM dwh.fact_sensor_reading)
                    TO '{fact_dir}' (FORMAT PARQUET, PARTITION_BY (event_year, event_month), COMPRESSION ZSTD)""")
    for t in ("fact_hourly_exposure", "fact_excursion_event", "fact_lot_exposure"):
        con.execute(f"COPY dwh.{t} TO '{out / (t + '.parquet')}' (FORMAT PARQUET)")
    for t in GOLD_TABLES:
        con.execute(f"COPY gold.{t} TO '{out / (t + '.parquet')}' (FORMAT PARQUET)")
    # conformed dimensions for Power BI (current version, one row per business key)
    for t, cols, cond in (("dim_date", "*", "date_key > 0"), ("dim_warehouse", "*", "warehouse_key > 0"), ("dim_carrier", "*", "carrier_key > 0"),
                          ("dim_medicine", "* EXCLUDE (scd2_hash)", "is_current AND medicine_key > 0")):
        con.execute(f"COPY (SELECT {cols} FROM dwh.{t} WHERE {cond}) TO '{out / (t + '.parquet')}' (FORMAT PARQUET)")
    con.close()
    return {"partitions": len(list(fact_dir.glob("event_year=*/event_month=*")))}


def publish() -> dict:
    from sdi.db import pg_run_file
    from sdi.serving import publish_tables
    res = publish_tables([("gold", t) for t in GOLD_TABLES] + [("dwh", t) for t in DIM_TABLES])
    pg_run_file("serving_traceability.sql")
    return res


def run_all(dag_run_id: str = "manual", refresh_no: int | None = None) -> dict:
    """Same steps as the Airflow DAG, in one call (scripts/run_local.py)."""
    m = TraceabilityMart(dag_run_id, refresh_no)
    try:
        res = {"extracted": m.extract()}
        res.update(m.load_dimensions())
        res.update(m.load_readings())
        res.update(m.build_exposure())
        res.update(m.finalize())
    finally:
        m.close()
    res["gold"] = build_gold()
    res["lake"] = export_lake()
    res["serving"] = publish()
    return res
