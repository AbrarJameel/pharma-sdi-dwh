# Pharma Cold-Chain DWH — Phase 3: Traceability & IoT Telemetry Data Mart

> **Phase 3 folder** – the full pipeline (sales mart, inventory mart) **plus the traceability mart**, refreshed twice.
> Run everything from inside this folder (`cd phase-3`). Phase 2 is in [`../phase-2`](../phase-2).

> **Bonus part (all marts combined):** [`../phase-4`](../phase-4) – report, Excel, dashboards 20 and 21.

**Goal:** regulatory compliance, cold-chain integrity of every batch, and alarms when a limit is broken. Inputs: `03` deliveries,
`04` warehouse stock, `07` sensor readings (+ conformed DimMedicine, DimVehicle, DimDevice).

**Deliverables (in `docs/`):** `Phase.3.Report.pdf` (5 pages: drill-down story, both refreshes, every dashboard, assumptions) · `Phase.3.DWH.Excel.xlsx` ·
`Phase.3.BI.Excel.xlsx` (live formulas, limits you can change; start with `Drilldown_Story`) · Power BI report in `powerbi/` · demo video (link below).

```
 data/source (7 csv) ── sdi_00 generator: +1 quarter of all 7 files per refresh (03, 04 and 07 keep matching keys)
        ▼                                            ▼
  sdi_01 batch files ─► Postgres ods          iot_05_sensor_stream (every 2 min): micro-batches, dynamic range check,
        │                                            alerts, newest value per sensor ─► Postgres ods / ops
        └───────────────────┬────────────────────────┘
                            ▼
  trc_06_traceability_mart: extract ─► load_dimensions ─► load_readings ─► build_exposure (hourly table, alarms, lots per alarm)
        ─► finalize_and_dq (13 checks) ─► publish: 19 gold result tables (4 rules must hold) ─► Parquet lake + Postgres mart_serving.trc_*
                            ▼
  Power BI (final business dashboard, 4 pages)  ·  Grafana 15-18 (live, 10 s refresh)  ·  Grafana 19 (pipeline)
```

## Data mart (DuckDB)
| Table | Type | Grain (what one row means) |
|---|---|---|
| `dwh.fact_sensor_reading` | transaction | **Every row of this fact table is one reading from one sensor.** It shows the temperature, humidity and shock, and how far the temperature was outside the limit. |
| `dwh.fact_hourly_exposure` | aggregate | **Every row of this fact table is one sensor in one hour.** It shows the lowest, average and highest temperature, and how many minutes were outside the limit. |
| `dwh.fact_excursion_event` | accumulating snapshot | **Every row of this fact table is one alarm of one sensor, from start to end.** The alarm can be for temperature, humidity, shock, or a sensor that stopped sending data. |
| `dwh.fact_lot_exposure` | bridge | **Every row of this fact table is one lot that was affected by one alarm.** It shows the packs and their value, and what we suggest to QA (quality team). |
| `dwh.dim_device`, `dim_storage_zone`, `dim_vehicle`, `dim_telemetry_profile`, `dim_hour` | new dimensions | vehicle = carrier × transport mode (the files have no truck number) |
| `dim_medicine`, `dim_batch`, `dim_warehouse`, `dim_carrier`, `dim_date` | conformed | shared with Phases 1 and 2 |

## Dashboards
| Dashboard | Question it answers |
|---|---|
| **Power BI** 1 Summary · 2 Heat maps · 3 Carriers · 4 Actions | Can we prove the temperature? Where was it too warm? Which carrier keeps its promise? What do we do? |
| 15 Control tower | What must QA block or recall now? A click on a lot opens dashboard 18 |
| 16 Live heat maps | Temperature and humidity per room and vehicle, live |
| 17 Carriers & freight | OTIF, freight per pack-mile, air freight that was not needed |
| 18 Lot passport | One lot from the plant to the pharmacy |
| 19 Pipeline (DE) | Batch, stream, delay, quality checks, storage, query speed |

## Refresh plan
| Refresh | Period | Event put in on purpose (the BI must find it) |
|---|---|---|
| 0 | 2023-01 → 2025-12 | history |
| 1 | Q1-2026 | cooling failure in a room of WH006 · one insulin trip too warm, but the delivery paper says "no excursion" |
| 2 | Q2-2026 | heat wave at WH004 · one sensor silent for 4 days |

## Quick start with Docker Desktop
1. Copy the 7 dataset CSVs into `data/source/` (git-ignored – too large for GitHub).
2. `copy .env.example .env` (macOS/Linux: `cp`), then `docker compose up -d --build`. The ports are set in `.env`
   (other ports let this folder run next to Phase 2).
3. Airflow → http://localhost:8080 · Grafana → http://localhost:3000 (both admin/admin), folder *Pharma DWH*.
4. Trigger **`sdi_99_master_refresh`** with `{"refresh_no": 0}`, wait for success, then `{"refresh_no": 1}` and `{"refresh_no": 2}`.
5. Clean slate: `docker compose exec airflow-scheduler python /opt/airflow/scripts/reset_pipeline.py`.

**Power BI:** `powerbi/ColdChain.pbix` opens directly with the data of refresh 2 inside. To load new data, run `python scripts/build_powerbi.py` (it writes the path of your folder into the project), open `powerbi/ColdChain.pbip` in
Power BI Desktop and press **Refresh**. After each pipeline refresh, press **Refresh** again to see the new quarter.

**Without Docker:** Postgres 16 + `pip install -r requirements.txt`, set `SDI_PG_DSN`, `SDI_DATA_DIR`, `SDI_WAREHOUSE_DIR`, then
`python scripts/run_local.py 0`, `1`, `2`.

## Repository layout
| Path | What it is |
|---|---|
| `dags/` | `sdi_00..03`, `inv_04`, **`iot_05_sensor_stream.py`** (every 2 minutes), **`trc_06_traceability_mart.py`**, `sdi_99_master_refresh.py` |
| `include/sdi/` | **`iot_stream.py`** (micro-batches, range check), **`traceability.py`** (mart), plus the modules of Phases 1 and 2 |
| `include/sdi/sql/` | **`ddl_traceability.sql`**, **`gold_traceability.sql`**, **`serving_traceability.sql`** (+ earlier phases) |
| `grafana/dashboards/` | 01-14 (earlier phases) + **15-19** (`scripts/build_traceability_dashboards.py`) |
| `powerbi/` | Power BI project, written by `scripts/build_powerbi.py`; page backgrounds drawn by `scripts/powerbi_design.py` (needs `duckdb`, `pillow`, `numpy`) |
| `scripts/` | `build_phase3_excels.py`, `build_phase3_report.py`, `draw_phase3_diagrams.py`, `save_refresh_state.py`, `capture_grafana.py`, `run_local.py`, `reset_pipeline.py` |
| `docs/` | Phase.3 report and workbooks, `img/` |

## Group & demo video
* Abrar Jameel Khatri (ERP 36241) · Muhammad Taqi Salehi (ERP 36235) – see GROUP_MEMBERS.md
* Demo video – Phase 3: [Watch on Google Drive](https://drive.google.com/file/d/1-s6dmzV6c2FRIkjxTWFmPgdXOABIqD8C/view?usp=sharing)
