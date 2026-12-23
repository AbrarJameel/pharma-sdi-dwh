"""Transformation & Dimensional Modelling Layer (ODS/Postgres -> star schema/DuckDB).

Incremental by design: each ODS table is read from its high-water mark (_ods_row_id), so the
warehouse is only ever *appended to / versioned* - history is never truncated.
  * DimDate        Type 0, generated calendar 2023-2030, role-playing views
  * DimMedicine    SCD Type 2 (price / pack / supplier / Rx class) + Type 1 (names, storage text)
  * DimPharmacy    SCD Type 2 (type / location) - conformed between both facts
  * DimHospital    SCD Type 2 (beds / type / trauma level)
  * DimSalesProfile Junk dimension (10 low-cardinality flags)
  * FactPharmacySales   transactional fact, point-in-time SCD2 lookups, unknown member -1
  * FactHospitalDemand  periodic (monthly) snapshot fact, semi-additive stock balances
"""
from __future__ import annotations

import tempfile
import time
from datetime import datetime
from pathlib import Path

from sdi import config
from sdi.db import duck, duck_run_file, pg_conn, pg_export_csv, pg_query
from sdi.domains import DOMAINS

REGION_CASE = """CASE {c}
  WHEN 'PA' THEN 'Northeast' WHEN 'NY' THEN 'Northeast' WHEN 'MA' THEN 'Northeast' WHEN 'CT' THEN 'Northeast'
  WHEN 'NJ' THEN 'Northeast' WHEN 'IL' THEN 'Midwest' WHEN 'MI' THEN 'Midwest' WHEN 'OH' THEN 'Midwest'
  WHEN 'MN' THEN 'Midwest' WHEN 'MO' THEN 'Midwest' WHEN 'TX' THEN 'South' WHEN 'GA' THEN 'South'
  WHEN 'FL' THEN 'South' WHEN 'NC' THEN 'South' WHEN 'TN' THEN 'South' WHEN 'MD' THEN 'South'
  WHEN 'VA' THEN 'South' WHEN 'CO' THEN 'West' WHEN 'CA' THEN 'West' WHEN 'NV' THEN 'West'
  WHEN 'WA' THEN 'West' WHEN 'AZ' THEN 'West' WHEN 'OR' THEN 'West' ELSE 'Other' END"""

SALES_PROFILE_COLS = ["saleschannel", "customersegment", "payertype", "paymentmethod", "promotioncode",
                      "prescriptionrequiredflag", "ecommercedeliverystatus", "salestatus", "returnflag",
                      "deliveryotifflag", "sourcesystem"]


class Transformer:
    def __init__(self, dag_run_id: str = "manual", refresh_no: int | None = None):
        self.dag_run_id = dag_run_id
        self.refresh_no = refresh_no
        self.con = duck()
        self.log: list[dict] = []
        self.tmp = Path(tempfile.mkdtemp(prefix="sdi_"))

    # ---------------------------------------------------------------- utils
    def _step(self, step: str, table: str, sql: str, count_sql: str | None = None) -> int:
        t0 = time.perf_counter()
        before = self.con.execute(count_sql).fetchone()[0] if count_sql else None
        self.con.execute(sql)
        after = self.con.execute(count_sql).fetchone()[0] if count_sql else None
        n = (after - before) if count_sql else 0
        self.log.append(dict(step=step, target_table=table, rows_inserted=n, rows_updated=0,
                             duration_sec=round(time.perf_counter() - t0, 3)))
        return n

    def _count(self, t: str) -> int:
        return self.con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]

    # ---------------------------------------------------------------- 0 schema
    def ensure_schema(self) -> None:
        duck_run_file(self.con, "ddl_duckdb.sql")
        if self._count("dwh.dim_date") == 0:
            self.con.execute("""
            INSERT INTO dwh.dim_date
            SELECT CAST(strftime(d, '%Y%m%d') AS INT), d::DATE, day(d), dayname(d), isodow(d), isodow(d) >= 6,
                   weekofyear(d), month(d), monthname(d), left(monthname(d), 3), strftime(d, '%Y-%m'),
                   date_trunc('month', d)::DATE, day(d) = 1, quarter(d), 'Q' || quarter(d) || '-' || year(d), year(d),
                   CASE WHEN month(d) IN (12,1,2) THEN 'Winter' WHEN month(d) IN (3,4,5) THEN 'Spring'
                        WHEN month(d) IN (6,7,8) THEN 'Summer' ELSE 'Autumn' END
            FROM range(DATE '2023-01-01', DATE '2031-01-01', INTERVAL 1 DAY) t(d);
            INSERT INTO dwh.dim_date VALUES (-1, NULL, NULL, 'Unknown', NULL, NULL, NULL, NULL, 'Unknown', 'Unk',
                   'Unknown', NULL, NULL, NULL, 'Unknown', NULL, 'Unknown');""")
        if self._count("dwh.dim_medicine") == 0:
            self.con.execute("""
            INSERT INTO dwh.dim_medicine (medicine_key, medicine_id, generic_name, disease_category, therapeutic_class,
                   effective_from, effective_to, is_current, version_no)
              VALUES (-1, 'UNKNOWN', 'Unknown medicine', 'Unknown', 'Unknown', DATE '1900-01-01', DATE '9999-12-31', true, 1);
            INSERT INTO dwh.dim_pharmacy (pharmacy_key, pharmacy_id, pharmacy_name, pharmacy_type, region,
                   effective_from, effective_to, is_current, version_no)
              VALUES (-1, 'UNKNOWN', 'Unknown pharmacy', 'Unknown', 'Unknown', DATE '1900-01-01', DATE '9999-12-31', true, 1);
            INSERT INTO dwh.dim_hospital (hospital_key, hospital_id, hospital_name, hospital_type, region,
                   effective_from, effective_to, is_current, version_no)
              VALUES (-1, 'N/A', 'Not applicable (non-hospital pharmacy)', 'Not applicable', 'Not applicable',
                      DATE '1900-01-01', DATE '9999-12-31', true, 1);
            INSERT INTO dwh.dim_sales_profile (sales_profile_key, sales_channel, profile_hash)
              VALUES (-1, 'Unknown', 'UNKNOWN');""")

    # ---------------------------------------------------------------- 1 extract deltas from ODS
    def extract(self) -> dict[str, int]:
        sizes = {}
        for code in ("01", "05", "06"):
            t = DOMAINS[code].ods_table
            exists = pg_query("SELECT to_regclass(%s) IS NOT NULL AS e", (f"ods.{t}",)).e[0]
            wm = self.con.execute("SELECT last_row_id FROM meta.etl_watermark WHERE source_table=?", [t]).fetchone()
            wm = wm[0] if wm else 0
            path = self.tmp / f"{t}.csv"
            if exists:
                buf = pg_export_csv(f"SELECT * FROM ods.{t} WHERE _ods_row_id > {wm} ORDER BY _ods_row_id")
                path.write_text(buf.getvalue())
                self.con.execute(f"CREATE OR REPLACE TEMP TABLE stg_{code} AS SELECT * FROM "
                                 f"read_csv('{path}', all_varchar=true, header=true)")
            else:
                self.con.execute(f"CREATE OR REPLACE TEMP TABLE stg_{code} AS SELECT NULL::VARCHAR AS _ods_row_id WHERE false")
            sizes[code] = self._count(f"stg_{code}")
        self.delta_sizes = sizes
        # GTIN repair map (master GTIN is corrupted to 9.506E+12 by Excel)
        parts = [f"SELECT upper(trim(medicineid)) medicine_id, gtin14 FROM stg_{c}" for c in ("05", "06") if sizes[c]]
        union = " UNION ".join(parts) if parts else "SELECT NULL::VARCHAR medicine_id, NULL::VARCHAR gtin14 WHERE false"
        self.con.execute(f"""CREATE OR REPLACE TEMP TABLE gtin_map AS
            SELECT medicine_id, max(lpad(gtin14, 14, '0')) gtin14 FROM ({union}) WHERE length(gtin14) >= 13 GROUP BY 1""")
        return sizes

    # ---------------------------------------------------------------- 2 dimensions
    def load_dim_medicine(self) -> None:
        if not self.delta_sizes["01"]:
            return
        c = self.con
        c.execute(r"""
        CREATE OR REPLACE TEMP TABLE src_med AS
        WITH l AS (SELECT * FROM stg_01
                   QUALIFY row_number() OVER (PARTITION BY upper(trim(medicineid)) ORDER BY _ods_row_id::BIGINT DESC) = 1),
        s AS (
          SELECT upper(trim(l.medicineid)) medicine_id, trim(l.internalsku) internal_sku,
                 coalesce(g.gtin14, d.gtin14) gtin14, trim(l.genericname) generic_name,
                 trim(l.fictionalbrandname) brand_name, trim(l.diseasecategory) disease_category,
                 l.icd10category icd10_category, l.atccode atc_code,
                 CASE left(l.atccode, 1) WHEN 'A' THEN 'Alimentary tract and metabolism'
                      WHEN 'B' THEN 'Blood and blood forming organs' WHEN 'C' THEN 'Cardiovascular system'
                      WHEN 'J' THEN 'Anti-infectives for systemic use' WHEN 'M' THEN 'Musculo-skeletal system'
                      WHEN 'N' THEN 'Nervous system' WHEN 'R' THEN 'Respiratory system' ELSE 'Other' END atc_anatomical_group,
                 trim(l.therapeuticclass) therapeutic_class, trim(l.dosageform) dosage_form, trim(l.strength) strength,
                 TRY_CAST(regexp_extract(l.strength, '^([0-9.]+)', 1) AS DECIMAL(10,2)) strength_value,
                 trim(regexp_replace(l.strength, '^[0-9.,/ ]+', '')) strength_unit,
                 trim(l.routeofadministration) route_of_administration, TRY_CAST(l.packsize AS SMALLINT) pack_size,
                 l.baseunitofmeasure base_unit_of_measure, l.prescriptionclass prescription_class,
                 l.controlledmedicineflag = 'Y' is_controlled, l.coldchainflag = 'Y' is_cold_chain,
                 CASE WHEN TRY_CAST(l.storagemaxtempc AS DOUBLE) <= 8 THEN 'Cold chain (2-8 C)'
                      ELSE 'Controlled room temperature (15-25 C)' END storage_condition,
                 TRY_CAST(l.storagemintempc AS DECIMAL(4,1)) storage_min_temp_c,
                 TRY_CAST(l.storagemaxtempc AS DECIMAL(4,1)) storage_max_temp_c,
                 TRY_CAST(l.maxhumiditypct AS DECIMAL(4,1)) max_humidity_pct,
                 TRY_CAST(l.shelflifemonths AS TINYINT) shelf_life_months,
                 TRY_CAST(l.minimumremainingshelflifedays AS SMALLINT) min_remaining_shelf_life_days,
                 l.primarysupplierid primary_supplier_id, l.primaryplantid primary_plant_id,
                 TRY_CAST(l.manufacturingleadtimedays AS SMALLINT) manufacturing_lead_time_days,
                 TRY_CAST(l.standardbatchsizepacks AS INT) standard_batch_size_packs,
                 TRY_CAST(l.safetystockdays AS SMALLINT) safety_stock_days,
                 TRY_CAST(l.reorderreviewcycledays AS SMALLINT) reorder_review_cycle_days,
                 TRY_CAST(l.unitmanufacturingcostusd AS DECIMAL(10,2)) unit_manufacturing_cost_usd,
                 TRY_CAST(l.wholesalepriceusd AS DECIMAL(10,2)) wholesale_price_usd,
                 TRY_CAST(l.recommendedretailpriceusd AS DECIMAL(10,2)) recommended_retail_price_usd,
                 CASE WHEN TRY_CAST(l.recommendedretailpriceusd AS DOUBLE) < 5 THEN 'Low (<$5)'
                      WHEN TRY_CAST(l.recommendedretailpriceusd AS DOUBLE) <= 20 THEN 'Medium ($5-20)'
                      ELSE 'High (>$20)' END price_band,
                 l.productstatus product_status,
                 strptime(l.effectivefromdate, '%d/%m/%Y')::DATE eff
          FROM l LEFT JOIN gtin_map g ON g.medicine_id = upper(trim(l.medicineid))
                 LEFT JOIN dwh.dim_medicine d ON d.medicine_id = upper(trim(l.medicineid)) AND d.is_current)
        SELECT *, md5(concat_ws('|', pack_size, base_unit_of_measure, prescription_class, is_controlled,
                                primary_supplier_id, primary_plant_id, unit_manufacturing_cost_usd,
                                wholesale_price_usd, recommended_retail_price_usd, product_status)) scd2_hash,
                  md5(concat_ws('|', internal_sku, gtin14, generic_name, brand_name, disease_category, icd10_category,
                                atc_code, therapeutic_class, dosage_form, strength, route_of_administration,
                                is_cold_chain, storage_min_temp_c, storage_max_temp_c, max_humidity_pct,
                                shelf_life_months, min_remaining_shelf_life_days, manufacturing_lead_time_days,
                                standard_batch_size_packs, safety_stock_days, reorder_review_cycle_days)) scd1_hash
        FROM s""")
        cols = ("medicine_id, internal_sku, gtin14, generic_name, brand_name, disease_category, icd10_category, "
                "atc_code, atc_anatomical_group, therapeutic_class, dosage_form, strength, strength_value, "
                "strength_unit, route_of_administration, pack_size, base_unit_of_measure, prescription_class, "
                "is_controlled, is_cold_chain, storage_condition, storage_min_temp_c, storage_max_temp_c, "
                "max_humidity_pct, shelf_life_months, min_remaining_shelf_life_days, primary_supplier_id, "
                "primary_plant_id, manufacturing_lead_time_days, standard_batch_size_packs, safety_stock_days, "
                "reorder_review_cycle_days, unit_manufacturing_cost_usd, wholesale_price_usd, "
                "recommended_retail_price_usd, price_band, product_status, scd1_hash, scd2_hash")
        t1_cols = ["internal_sku", "gtin14", "generic_name", "brand_name", "disease_category", "icd10_category",
                   "atc_code", "atc_anatomical_group", "therapeutic_class", "dosage_form", "strength",
                   "strength_value", "strength_unit", "route_of_administration", "is_cold_chain",
                   "storage_condition", "storage_min_temp_c", "storage_max_temp_c", "max_humidity_pct",
                   "shelf_life_months", "min_remaining_shelf_life_days", "manufacturing_lead_time_days",
                   "standard_batch_size_packs", "safety_stock_days", "reorder_review_cycle_days", "scd1_hash"]
        cnt = "SELECT count(*) FROM dwh.dim_medicine"
        # (a) SCD-2: changed tracked attributes -> expire current version, insert new version
        c.execute("""CREATE OR REPLACE TEMP TABLE chg_med AS
                     SELECT s.*, d.medicine_key old_key, d.version_no old_ver,
                            greatest(s.eff, d.effective_from + 1) new_from
                     FROM src_med s JOIN dwh.dim_medicine d ON d.medicine_id = s.medicine_id AND d.is_current
                     WHERE d.scd2_hash <> s.scd2_hash""")
        n_chg = self._count("chg_med")
        c.execute("""UPDATE dwh.dim_medicine d SET effective_to = c.new_from - 1, is_current = false
                     FROM chg_med c WHERE d.medicine_key = c.old_key""")
        self._step("SCD2 new versions", "dwh.dim_medicine", f"""
            INSERT INTO dwh.dim_medicine ({cols}, medicine_key, effective_from, effective_to, is_current, version_no)
            SELECT {cols}, nextval('dwh.seq_medicine_key'), new_from, DATE '9999-12-31', true, old_ver + 1 FROM chg_med""", cnt)
        # (b) SCD-1: overwrite descriptive attributes on all versions
        sets = ", ".join(f"{x} = s.{x}" for x in t1_cols)
        # (no RETURNING here: it makes DuckDB rewrite whole rows, which then fails on the primary key)
        n1 = c.execute(f"""UPDATE dwh.dim_medicine d SET {sets} FROM src_med s
                          WHERE d.medicine_id = s.medicine_id AND coalesce(d.scd1_hash,'') <> s.scd1_hash""").fetchone()[0]
        # (c) new members
        self._step("new members", "dwh.dim_medicine", f"""
            INSERT INTO dwh.dim_medicine ({cols}, medicine_key, effective_from, effective_to, is_current, version_no)
            SELECT {cols}, nextval('dwh.seq_medicine_key'), eff, DATE '9999-12-31', true, 1 FROM src_med s
            WHERE NOT EXISTS (SELECT 1 FROM dwh.dim_medicine d WHERE d.medicine_id = s.medicine_id)""", cnt)
        self.log.append(dict(step="SCD2 expired / SCD1 overwritten", target_table="dwh.dim_medicine",
                             rows_inserted=0, rows_updated=n_chg + n1, duration_sec=0))

    def _scd2_generic(self, dim: str, key: str, nk: str, src: str, cols: str) -> None:
        """Generic SCD-2 merge for pharmacy / hospital (all tracked attributes in scd2_hash)."""
        c = self.con
        cnt = f"SELECT count(*) FROM {dim}"
        c.execute(f"""CREATE OR REPLACE TEMP TABLE chg AS
                      SELECT s.*, d.{key} old_key, d.version_no old_ver, greatest(s.eff, d.effective_from + 1) new_from
                      FROM {src} s JOIN {dim} d ON d.{nk} = s.{nk} AND d.is_current
                      WHERE d.scd2_hash <> s.scd2_hash""")
        n_chg = self._count("chg")
        c.execute(f"UPDATE {dim} d SET effective_to = c.new_from - 1, is_current = false FROM chg c WHERE d.{key} = c.old_key")
        seq = {"dwh.dim_pharmacy": "dwh.seq_pharmacy_key", "dwh.dim_hospital": "dwh.seq_hospital_key"}[dim]
        self._step("SCD2 new versions", dim, f"""INSERT INTO {dim} ({cols}, {key}, effective_from, effective_to, is_current, version_no)
            SELECT {cols}, nextval('{seq}'), new_from, DATE '9999-12-31', true, old_ver + 1 FROM chg""", cnt)
        self._step("new members", dim, f"""INSERT INTO {dim} ({cols}, {key}, effective_from, effective_to, is_current, version_no)
            SELECT {cols}, nextval('{seq}'), DATE '2023-01-01', DATE '9999-12-31', true, 1 FROM {src} s
            WHERE NOT EXISTS (SELECT 1 FROM {dim} d WHERE d.{nk} = s.{nk})""", cnt)
        self.log.append(dict(step="SCD2 expired", target_table=dim, rows_inserted=0, rows_updated=n_chg, duration_sec=0))

    def load_dim_pharmacy(self) -> None:
        if not self.delta_sizes["05"]:
            return
        self.con.execute(rf"""
        CREATE OR REPLACE TEMP TABLE src_ph AS
        WITH a AS (
          SELECT upper(trim(pharmacyid)) pharmacy_id, pharmacygln pharmacy_gln, trim(pharmacyname) pharmacy_name,
                 regexp_replace(trim(pharmacyname), '\s+\d+$', '') pharmacy_brand, pharmacytype pharmacy_type,
                 pharmacytype = 'Hospital Pharmacy' is_hospital_pharmacy,
                 coalesce(nullif(hospitalid, ''), 'N/A') linked_hospital_id,
                 trim(pharmacycity) city, upper(trim(pharmacystate)) state,
                 {REGION_CASE.format(c='upper(trim(pharmacystate))')} region, countrycode country_code,
                 min(TRY_CAST(salesdate AS DATE)) eff, max(TRY_CAST(salesdate AS DATE)) last_seen
          FROM stg_05 GROUP BY ALL)
        SELECT * EXCLUDE (last_seen),
               md5(concat_ws('|', pharmacy_name, pharmacy_type, linked_hospital_id, city, state, country_code)) scd2_hash
        FROM a QUALIFY row_number() OVER (PARTITION BY pharmacy_id ORDER BY last_seen DESC) = 1""")
        self._scd2_generic("dwh.dim_pharmacy", "pharmacy_key", "pharmacy_id", "src_ph",
                           "pharmacy_id, pharmacy_gln, pharmacy_name, pharmacy_brand, pharmacy_type, "
                           "is_hospital_pharmacy, linked_hospital_id, city, state, region, country_code, scd2_hash")

    def load_dim_hospital(self) -> None:
        if not self.delta_sizes["06"]:
            return
        self.con.execute(rf"""
        CREATE OR REPLACE TEMP TABLE src_h AS
        WITH a AS (
          SELECT upper(trim(hospitalid)) hospital_id, hospitalgln hospital_gln, trim(hospitalname) hospital_name,
                 hospitaltype hospital_type, hospitalpharmacyid hospital_pharmacy_id, trim(city) city,
                 upper(trim(state)) state, {REGION_CASE.format(c='upper(trim(state))')} region, countrycode country_code,
                 TRY_CAST(licensedbeds AS SMALLINT) licensed_beds, TRY_CAST(icubeds AS SMALLINT) icu_beds,
                 CASE WHEN TRY_CAST(licensedbeds AS INT) < 400 THEN 'Small (<400)'
                      WHEN TRY_CAST(licensedbeds AS INT) < 700 THEN 'Medium (400-699)' ELSE 'Large (700+)' END bed_size_band,
                 TRY_CAST(averageoccupancyratepct AS DECIMAL(5,2)) average_occupancy_rate_pct,
                 CASE WHEN traumalevel IN ('', 'None') THEN 'Non-trauma' ELSE traumalevel END trauma_level,
                 TRY_CAST(catchmentpopulation AS INT) catchment_population,
                 CASE WHEN TRY_CAST(catchmentpopulation AS INT) < 1000000 THEN 'Under 1M'
                      WHEN TRY_CAST(catchmentpopulation AS INT) <= 1500000 THEN '1M-1.5M' ELSE 'Over 1.5M' END catchment_band,
                 min(TRY_CAST(demandmonth AS DATE)) eff, max(TRY_CAST(demandmonth AS DATE)) last_seen
          FROM stg_06 WHERE TRY_CAST(demandmonth AS DATE) IS NOT NULL GROUP BY ALL)
        SELECT * EXCLUDE (last_seen),
               md5(concat_ws('|', hospital_name, hospital_type, city, state, licensed_beds, icu_beds,
                             average_occupancy_rate_pct, trauma_level, catchment_population)) scd2_hash
        FROM a QUALIFY row_number() OVER (PARTITION BY hospital_id ORDER BY last_seen DESC) = 1""")
        self._scd2_generic("dwh.dim_hospital", "hospital_key", "hospital_id", "src_h",
                           "hospital_id, hospital_gln, hospital_name, hospital_type, hospital_pharmacy_id, city, state, "
                           "region, country_code, licensed_beds, icu_beds, bed_size_band, average_occupancy_rate_pct, "
                           "trauma_level, catchment_population, catchment_band, scd2_hash")

    def load_dim_sales_profile(self) -> None:
        if not self.delta_sizes["05"]:
            return
        h = "md5(concat_ws('|', " + ", ".join(SALES_PROFILE_COLS) + "))"
        self._step("junk combinations", "dwh.dim_sales_profile", f"""
        INSERT INTO dwh.dim_sales_profile
        SELECT nextval('dwh.seq_profile_key'), saleschannel, customersegment, payertype, paymentmethod,
               CASE WHEN promotioncode IN ('', 'None') THEN 'No Promotion' ELSE promotioncode END,
               CASE WHEN promotioncode IN ('', 'None') THEN 'None'
                    ELSE upper(left(promotioncode, 1)) || lower(regexp_extract(promotioncode, '^[A-Z]([A-Z]+)', 1)) END,
               coalesce(TRY_CAST(regexp_extract(promotioncode, '([0-9]+)$', 1) AS TINYINT), 0),
               CASE WHEN prescriptionrequiredflag = 'Y' THEN 'Rx' ELSE 'OTC' END,
               ecommercedeliverystatus, salestatus, returnflag = 'Y', deliveryotifflag = 'Y', sourcesystem, ph
        FROM (SELECT DISTINCT {", ".join(SALES_PROFILE_COLS)}, {h} ph FROM stg_05) s
        WHERE NOT EXISTS (SELECT 1 FROM dwh.dim_sales_profile d WHERE d.profile_hash = s.ph)""",
                   "SELECT count(*) FROM dwh.dim_sales_profile")

    # ---------------------------------------------------------------- 3 facts
    def load_fact_sales(self, batch_id: int) -> int:
        if not self.delta_sizes["05"]:
            return 0
        h = "md5(concat_ws('|', " + ", ".join("s." + x for x in SALES_PROFILE_COLS) + "))"
        return self._step("incremental insert", "dwh.fact_pharmacy_sales", f"""
        INSERT INTO dwh.fact_pharmacy_sales
        WITH s AS (SELECT *, TRY_CAST(salesdate AS DATE) sd FROM stg_05
                   QUALIFY row_number() OVER (PARTITION BY salestransactionid ORDER BY _ods_row_id::BIGINT DESC) = 1)
        SELECT nextval('dwh.seq_sales_key'),
               coalesce(CAST(strftime(s.sd, '%Y%m%d') AS INT), -1),
               coalesce(CAST(strftime(TRY_CAST(s.pharmacydeliverydate AS DATE), '%Y%m%d') AS INT), -1),
               coalesce(CAST(strftime(TRY_CAST(s.batchexpirydate AS DATE), '%Y%m%d') AS INT), -1),
               coalesce(m.medicine_key, mc.medicine_key, -1),
               coalesce(p.pharmacy_key, pc.pharmacy_key, -1),
               coalesce(hc.hospital_key, -1),
               coalesce(sp.sales_profile_key, -1),
               s.salestransactionid, TRY_CAST(replace(s.salestimestamputc, 'Z', '') AS TIMESTAMP),
               coalesce(nullif(s.prescriptionid, ''), 'N/A'), s.pharmacyorderid, s.pharmacydeliveryid,
               s.warehouselotid, s.sourcewarehouseid, s.productionbatchid,
               s.quantitysoldpacks::SMALLINT, s.returnedquantitypacks::SMALLINT,
               s.quantitysoldpacks::SMALLINT - s.returnedquantitypacks::SMALLINT, 1,
               s.unitretailpriceusd::DECIMAL(10,2), s.grosssalesamountusd::DECIMAL(12,2),
               s.discountamountusd::DECIMAL(12,2), s.netsalesamountusd::DECIMAL(12,2), s.salestaxusd::DECIMAL(12,2),
               s.costofgoodssoldusd::DECIMAL(12,2), s.grossmarginusd::DECIMAL(12,2),
               TRY_CAST(s.daystoexpiryatsale AS SMALLINT), s._ingest_mode, s._ods_row_id::BIGINT, {batch_id},
               now()::TIMESTAMP
        FROM s
        LEFT JOIN dwh.dim_medicine m ON m.medicine_id = s.medicineid AND s.sd BETWEEN m.effective_from AND m.effective_to
        LEFT JOIN dwh.dim_medicine mc ON mc.medicine_id = s.medicineid AND mc.is_current
        LEFT JOIN dwh.dim_pharmacy p ON p.pharmacy_id = s.pharmacyid AND s.sd BETWEEN p.effective_from AND p.effective_to
        LEFT JOIN dwh.dim_pharmacy pc ON pc.pharmacy_id = s.pharmacyid AND pc.is_current
        LEFT JOIN dwh.dim_hospital hc ON hc.hospital_id = nullif(s.hospitalid, '') AND hc.is_current
        LEFT JOIN dwh.dim_sales_profile sp ON sp.profile_hash = {h}
        WHERE NOT EXISTS (SELECT 1 FROM dwh.fact_pharmacy_sales f WHERE f.sales_transaction_id = s.salestransactionid)
        ORDER BY 2""", "SELECT count(*) FROM dwh.fact_pharmacy_sales")

    def load_fact_demand(self, batch_id: int) -> int:
        if not self.delta_sizes["06"]:
            return 0
        return self._step("incremental insert", "dwh.fact_hospital_demand", """
        INSERT INTO dwh.fact_hospital_demand
        WITH s AS (SELECT *, TRY_CAST(demandmonth AS DATE) dm FROM stg_06
                   QUALIFY row_number() OVER (PARTITION BY hospitaldemandrecordid ORDER BY _ods_row_id::BIGINT DESC) = 1)
        SELECT nextval('dwh.seq_demand_key'), coalesce(CAST(strftime(s.dm, '%Y%m%d') AS INT), -1),
               coalesce(h.hospital_key, hc.hospital_key, -1), coalesce(p.pharmacy_key, -1),
               coalesce(m.medicine_key, mc.medicine_key, -1),
               s.hospitaldemandrecordid, s.medicationrequeststatus, s.formularystatus,
               s.estimateddiseasecases::INT, s.diseaserelatedadmissions::INT, s.outpatientencounters::INT,
               s.forecastdemandpacks::INT, s.requestedquantitypacks::INT, s.approvedquantitypacks::INT,
               s.receivedquantitypacks::INT, s.emergencyrequestquantitypacks::INT, s.openingstockpacks::INT,
               s.dispensedquantitypacks::INT, s.consumedquantitypacks::INT, s.wastagequantitypacks::INT,
               s.closingstockpacks::INT, s.unfulfilleddemandpacks::INT, s.stockoutdays::TINYINT,
               s.forecastdemandpacks::INT - s.consumedquantitypacks::INT,
               abs(s.forecastdemandpacks::INT - s.consumedquantitypacks::INT),
               s.servicelevelpct::DECIMAL(5,2), s.averageleadtimedays::DECIMAL(5,1), s.demandtrendindex::DECIMAL(6,3),
               s._ods_row_id::BIGINT, """ + str(batch_id) + """, now()::TIMESTAMP
        FROM s
        LEFT JOIN dwh.dim_hospital h ON h.hospital_id = s.hospitalid AND s.dm BETWEEN h.effective_from AND h.effective_to
        LEFT JOIN dwh.dim_hospital hc ON hc.hospital_id = s.hospitalid AND hc.is_current
        LEFT JOIN dwh.dim_pharmacy p ON p.pharmacy_id = s.hospitalpharmacyid AND p.is_current
        LEFT JOIN dwh.dim_medicine m ON m.medicine_id = s.medicineid AND s.dm BETWEEN m.effective_from AND m.effective_to
        LEFT JOIN dwh.dim_medicine mc ON mc.medicine_id = s.medicineid AND mc.is_current
        WHERE NOT EXISTS (SELECT 1 FROM dwh.fact_hospital_demand f WHERE f.hospital_demand_record_id = s.hospitaldemandrecordid)
        ORDER BY 2""", "SELECT count(*) FROM dwh.fact_hospital_demand")

    def advance_watermarks(self) -> None:
        for code in ("01", "05", "06"):
            t = DOMAINS[code].ods_table
            mx = self.con.execute(f"SELECT max(_ods_row_id::BIGINT) FROM stg_{code}").fetchone()[0]
            if mx is not None:
                self.con.execute("""INSERT INTO meta.etl_watermark VALUES (?, ?, now())
                                    ON CONFLICT (source_table) DO UPDATE SET last_row_id = excluded.last_row_id,
                                    updated_at = excluded.updated_at""", [t, mx])

    # ---------------------------------------------------------------- 4 data quality
    DQ_CHECKS = [
        ("unknown medicine key (-1)", "dwh.fact_pharmacy_sales", "SELECT count(*) FROM dwh.fact_pharmacy_sales WHERE medicine_key = -1"),
        ("unknown pharmacy key (-1)", "dwh.fact_pharmacy_sales", "SELECT count(*) FROM dwh.fact_pharmacy_sales WHERE pharmacy_key = -1"),
        ("unknown sales date (-1)", "dwh.fact_pharmacy_sales", "SELECT count(*) FROM dwh.fact_pharmacy_sales WHERE sales_date_key = -1"),
        ("gross <> qty x price", "dwh.fact_pharmacy_sales",
         "SELECT count(*) FROM dwh.fact_pharmacy_sales WHERE abs(gross_sales_amount_usd - quantity_sold_packs*unit_retail_price_usd) > 0.011"),
        ("net <> gross - discount", "dwh.fact_pharmacy_sales",
         "SELECT count(*) FROM dwh.fact_pharmacy_sales WHERE abs(net_sales_amount_usd - (gross_sales_amount_usd - discount_amount_usd)) > 0.011"),
        ("margin <> net - cogs", "dwh.fact_pharmacy_sales",
         "SELECT count(*) FROM dwh.fact_pharmacy_sales WHERE abs(gross_margin_usd - (net_sales_amount_usd - cost_of_goods_sold_usd)) > 0.011"),
        ("duplicate sales_transaction_id", "dwh.fact_pharmacy_sales",
         "SELECT count(*) - count(DISTINCT sales_transaction_id) FROM dwh.fact_pharmacy_sales"),
        ("stock identity: closing = opening + received - dispensed - wastage", "dwh.fact_hospital_demand",
         "SELECT count(*) FROM dwh.fact_hospital_demand WHERE closing_stock_packs <> opening_stock_packs + received_quantity_packs - dispensed_quantity_packs - wastage_quantity_packs"),
        ("duplicate hospital x medicine x month grain", "dwh.fact_hospital_demand",
         "SELECT count(*) FROM (SELECT demand_month_key, hospital_key, medicine_key FROM dwh.fact_hospital_demand GROUP BY ALL HAVING count(*) > 1)"),
        ("unknown medicine key (-1)", "dwh.fact_hospital_demand", "SELECT count(*) FROM dwh.fact_hospital_demand WHERE medicine_key = -1"),
        ("more than one current version", "dwh.dim_medicine",
         "SELECT count(*) FROM (SELECT medicine_id FROM dwh.dim_medicine WHERE is_current GROUP BY 1 HAVING count(*) > 1)"),
        ("overlapping SCD2 validity", "dwh.dim_medicine",
         "SELECT count(*) FROM dwh.dim_medicine a JOIN dwh.dim_medicine b ON a.medicine_id=b.medicine_id AND a.medicine_key<b.medicine_key AND a.effective_from <= b.effective_to AND b.effective_from <= a.effective_to"),
        ("more than one current version", "dwh.dim_pharmacy",
         "SELECT count(*) FROM (SELECT pharmacy_id FROM dwh.dim_pharmacy WHERE is_current GROUP BY 1 HAVING count(*) > 1)"),
        ("orphan fact rows (RI)", "dwh.fact_pharmacy_sales",
         "SELECT count(*) FROM dwh.fact_pharmacy_sales f LEFT JOIN dwh.dim_medicine m USING (medicine_key) WHERE m.medicine_key IS NULL"),
    ]

    def data_quality(self) -> list[dict]:
        res = []
        for name, table, sql in self.DQ_CHECKS:
            n = self.con.execute(sql).fetchone()[0]
            res.append(dict(check_name=name, target_table=table, failed_rows=int(n), status="PASS" if n == 0 else "WARN"))
        with pg_conn() as c, c.cursor() as cur:
            for r in res:
                cur.execute("""INSERT INTO ops.dq_results (dag_run_id, refresh_no, check_name, target_table, failed_rows, status)
                               VALUES (%s,%s,%s,%s,%s,%s)""",
                            (self.dag_run_id, self.refresh_no, r["check_name"], r["target_table"], r["failed_rows"], r["status"]))
        return res

    # ---------------------------------------------------------------- orchestration helpers
    def run_dimensions_and_facts(self) -> dict:
        started = datetime.utcnow()
        self.ensure_schema()
        sizes = self.extract()
        batch_id = (self.con.execute("SELECT coalesce(max(etl_batch_id), 0) + 1 FROM meta.etl_batch").fetchone()[0])
        self.con.execute("BEGIN TRANSACTION")
        try:
            self.load_dim_medicine()
            self.load_dim_pharmacy()
            self.load_dim_hospital()
            self.load_dim_sales_profile()
            ns = self.load_fact_sales(batch_id)
            nd = self.load_fact_demand(batch_id)
            self.advance_watermarks()
            self.con.execute("INSERT INTO meta.etl_batch VALUES (?,?,?,?,now(),?,?)",
                             [batch_id, self.dag_run_id, self.refresh_no, started, ns, nd])
            self.con.execute("COMMIT")
        except Exception:
            self.con.execute("ROLLBACK")
            raise
        self.flush_log()
        return dict(delta_rows=sizes, sales_inserted=ns, demand_inserted=nd, etl_batch_id=batch_id)

    def flush_log(self) -> None:
        with pg_conn() as c, c.cursor() as cur:
            for r in self.log:
                cur.execute("""INSERT INTO ops.transform_log (dag_run_id, refresh_no, step, target_table, rows_inserted,
                               rows_updated, duration_sec) VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                            (self.dag_run_id, self.refresh_no, r["step"], r["target_table"], r["rows_inserted"],
                             r["rows_updated"], r["duration_sec"]))
        self.log = []

    def close(self):
        self.con.close()
