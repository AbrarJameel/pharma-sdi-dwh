# Pharma Cold-Chain DWH — Phase 2: Inventory, Expiry & Replenishment Data Mart

> **Phase 2 folder** – the full pipeline (Phase-1 SDI mart + BI) **plus the Phase-2 inventory mart**, refreshed twice.
> Run everything from inside this folder (`cd phase-2`). Phase 1 is in [`../milestone-1`](../milestone-1) and [`../milestone-2`](../milestone-2).

**Goal:** eliminate warehouse stockouts, overstocking and product-expiry waste. Inputs: `02_manufacturing_data`,
`03_manufacturer_delivery_data`, `04_warehouse_data` (+ conformed DimMedicine / DimDate from Phase 1).

**Deliverables (in `docs/`):** `Phase.2.Report.pdf` (drill-down story, every dashboard explained, assumptions) · `Phase.2.DWH.Excel.xlsx` (22 sheets) · `Phase.2.BI.Excel.xlsx`
(26 sheets, live formulas, editable thresholds; start with `Drilldown_Story`) · demo video (link below) · group members (`GROUP_MEMBERS.md`).

```
 data/source (7 csv) ── sdi_00 generator: +1 coherent quarter of 02/03/04 per refresh (keys re-issued, stock identity kept)
        ▼
  sdi_01 file-watcher batch ingestion ── validate (dates, qty >= 0, SKU / WH patterns) ──► Postgres ods.src_02/03/04
        ▼  sdi_03 SDI transform (DimMedicine SCD2, DimDate ...)  ──►  inv_04_inventory_mart (@daily + triggered by sdi_99):
  ready_to_run (guard)
  ─► extract_snapshot_days (watermark) ─► load_dims_and_supply ─► load_snapshot_partition [mapped: 1 task / SnapshotDate month]
        ─► finalize_and_dq (13 checks) ─► publish: gold.inv_* ─► lake (snapshot_year=/snapshot_month=) + Postgres mart_serving.inv_* + MV
        ▼
  Grafana  DE: 1 Batch · 2 Streaming · 3 Storage · 4 Query · 9 Inventory pipeline
           BI: 5-8 SDI (Phase 1) · 10 Stockout vs overstock · 11 Near-expiry risk matrix · 12 FEFO compliance
               13 Control tower (start here) · 14 Position drill-through
```

## Phase 2 data mart (DuckDB)
| Table | Type | Grain (what one row means) / notes |
|---|---|---|
| `dwh.fact_inventory_snapshot` | periodic snapshot | **Every row of this fact table is one lot in one warehouse on one day.** It shows how many packs were there, how many came in and went out, their value, and the days left until expiry. |
| `dwh.fact_manufacturing_batch` | accumulating snapshot | **Every row of this fact table is one manufacturing order.** It shows the important dates (from order to release and expiry), the packs planned and produced, the delay, and the cost. |
| `dwh.fact_inbound_delivery` | transaction | **Every row of this fact table is one line of a shipment from a plant to a warehouse.** It shows the packs sent and received, damaged or missing packs, if it came on time and in full, and the freight cost. |
| `dwh.dim_warehouse`, `dim_plant`, `dim_carrier` | SCD Type 1 | |
| `dwh.dim_batch` | SCD1 + **inferred members** | batch keys first seen in a lot snapshot are created from it and upgraded when the 02 row arrives |
| `dwh.dim_inventory_profile` | junk dimension | 7 status flags (stockout, near-expiry, FEFO, cycle count, ...) |
| `dwh.dim_medicine`, `dim_date` | **conformed** with Phase 1 | SCD2 point-in-time key on the snapshot date; DimDate plays 7 roles |

Gold metrics (`include/sdi/sql/gold_inventory.sql`): days of cover = available / 28-day average daily shipments;
**Stockout** (nothing available, demand > 0) · **At risk** (< 14 days) · **Overstock** (> 180 days or no demand); reorder point =
demand × (lead time + transit + safety-stock days); near-expiry buckets 0-30 / 31-60 / 61-90 days
with value at risk; **FEFO compliance %** = FEFO-compliant picking lines / picking lines; days remaining shelf life.

Action layer (`include/sdi/sql/gold_inventory_actions.sql`, 8 tables): turns the metrics into decisions. Demand is measured on in-stock days
only, so a stockout no longer hides itself. A position's need is met in this order: goods in transit → **transfer** → open production order →
new order. `inv_expiry_lots` projects what is left when each lot expires; `inv_receipt_cover`, `inv_writeoff_trace` and `inv_alert_backtest` show the
cause. Four rules (for example: no pack is promised twice) are checked on every run, and nothing is published if one fails.
`python scripts/verify_inventory_actions.py` repeats the main results with independent day-by-day code.

| Dashboard | Question it answers |
|---|---|
| **13 · Control tower** | Start here: how big is the problem, where, why, and what do we do today? Rows open dashboard 14 |
| 9 · Inventory pipeline (DE) | Did each refresh land? partitions, rows per partition, rejected rows, 13 DQ checks, step timings |
| 10 · Stockout vs overstock | Which warehouse is running out of what, which sits on too much, what to order or transfer |
| 11 · Near-expiry risk matrix | What expires within 30 / 60 / 90 days, where, and what it is worth |
| 12 · FEFO compliance | Is each warehouse shipping the earliest-expiring lots first? |
| 14 · Position drill-through | One medicine in one warehouse: stock curve, other warehouses, lots and action |

## Refresh plan
| Refresh | Period | 04 snapshot rows | Scenario (what the BI must detect) |
|---|---|---|---|
| 0 | 2023-01 → 2025-12 | 112,184 | historical baseline |
| 1 | Q1-2026 | 12,761 | MRP over-plan floods WH002 with MED012/MED021 (overstock) · WMS change breaks FEFO at WH004 |
| 2 | Q2-2026 | 11,752 | Semaglutide shortage → stockout at WH006 · launch of MED064 · recall pulls WH006 cold-chain expiry forward |

## Quick start with Docker Desktop
1. Copy the 7 dataset CSVs into `data/source/` (git-ignored – too large for GitHub).
2. `copy .env.example .env` (macOS/Linux: `cp`), then `docker compose up -d --build`.
3. Airflow → http://localhost:8080 (admin/admin) · Grafana → http://localhost:3000 (admin/admin), folder *Pharma DWH* (14 dashboards).
4. Trigger **`sdi_99_master_refresh`** with `{"refresh_no": 0}`, wait for success, then `{"refresh_no": 1}` and `{"refresh_no": 2}`.
5. Clean slate: `docker compose exec airflow-scheduler python /opt/airflow/scripts/reset_pipeline.py`.

Only run one folder's stack at a time (all use ports 8080 / 5432 / 3000). **Without Docker:** Postgres 16 + `pip install -r requirements.txt`,
set `SDI_PG_DSN`, `SDI_DATA_DIR`, `SDI_WAREHOUSE_DIR`, then `python scripts/run_local.py 0`, `1`, `2`. A WSL-native route is in `native/`.

## Repository layout
| Path | What it is |
|---|---|
| `dags/` | `sdi_00..03` + `sdi_99` (Phase 1, master now also triggers inventory) + **`inv_04_inventory_mart.py`** (daily schedule + guard) |
| `include/sdi/` | pipeline modules; **`inventory.py`** (Phase-2 mart), generator with the coherent 02/03/04 quarter |
| `include/sdi/sql/` | `ddl_inventory.sql`, `gold_inventory.sql`, `gold_inventory_actions.sql`, `serving_inventory.sql` (+ Phase-1 SQL) |
| `grafana/dashboards/` | 01-08 (Phase 1) + **09-14** (`scripts/build_inventory_dashboards.py`) |
| `scripts/` | `build_phase2_excels.py`, `build_phase2_report.py`, `capture_grafana.py` (dashboard screenshots; `SHOT_SUFFIX=_R1` keeps the state after a refresh), `verify_inventory_actions.py`, `render_inventory_previews.py`, `run_local.py`, `reset_pipeline.py` |
| `docs/` | Phase.2.Report.pdf, Phase.2.DWH.Excel.xlsx, Phase.2.BI.Excel.xlsx, `img/` |

## Group & demo video
* Abrar Jameel Khatri (ERP 36241) · Muhammad Taqi Salehi (ERP 36235) – see GROUP_MEMBERS.md
* Demo video – Phase 2: [Watch on Google Drive](https://drive.google.com/file/d/1OnsSZ8tieBmoMg2PvDlp9Ig3LbR1YHz-/view?usp=sharing)
