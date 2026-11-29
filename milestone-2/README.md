# Pharma Cold-Chain DWH — Phase 1: Sales & Demand Intelligence (SDI) Data Mart

> **Milestone 2 folder** – SDI up to the **BI layer**, with refreshing. Run everything from inside this folder (`cd milestone-2`). Milestone 1 (as submitted) is in [`../milestone-1`](../milestone-1).

Automated DWH + BI pipeline orchestrated by **Apache Airflow 2.10** (Milestone 1: up to the analytical query layer · **Milestone 2: BI layer + refreshing**): oversampling generator → file-watcher
batch ingestion + streaming ingestion → **Postgres ODS** → **DuckDB star schema** (SCD2, junk, role-playing dims)
→ pre-aggregated query layer / partitioned parquet lake / Postgres materialized views → **Grafana**: 4 data-engineering dashboards +
**4 SDI BI dashboards** (auto-refresh 10 s, so every pipeline refresh is visible live).

```
 data/source (7 csv)                         ┌──────────── Airflow (LocalExecutor) ─────────────┐
        │  sdi_00_data_generator  ──────────►│ landing/*.xlsx      stream_buffer/pos_events.csv │
        ▼                                     └───────┬──────────────────────┬───────────────────┘
  sdi_01_batch_ingestion (sensor, every 2 min)        │ sdi_02_stream_ingestion (every 5 min)
  read → validate → COPY                              │ producer/consumer, micro-batch 200
        ▼                                             ▼
  Postgres  ods.src_01..07  (bronze, append-only)  +  ops.* metrics (batch/stream/storage/query/DQ)
        ▼  sdi_03_transform_load (watermark = _ods_row_id)
  DuckDB  dwh.dim_* (SCD2) + fact_pharmacy_sales (transaction) + fact_hospital_demand (periodic snapshot)
        ▼  gold.agg_* (pre-aggregated)  ──►  lake/gold/*.parquet (Hive-partitioned year/month)
        ▼                               ──►  Postgres mart_serving.* + materialized views
  Grafana DE: 1 Batch · 2 Streaming · 3 Storage · 4 Query
  Grafana BI: 5 Overview · 6 (A) Hospital forecast vs actual · 7 (B) Channels & margin · 8 (C) Fast/slow movers
```

## Repository layout
| Path | What it is |
|---|---|
| `dags/` | 5 thin DAG files (`sdi_00` generator, `sdi_01` batch, `sdi_02` stream, `sdi_03` transform, `sdi_99` master) |
| `include/sdi/` | all logic, one module per pipeline pillar (`generator`, `ingestion`, `validation`, `streaming`, `transform`, `serving`, `storage_metrics`, `query_layer`) |
| `include/sdi/sql/` | `ddl_postgres.sql` (ODS/ops), `ddl_duckdb.sql` (star schema), `gold.sql`, `serving_postgres.sql` |
| `grafana/` | provisioned datasource + 4 DE dashboards (`scripts/build_grafana_dashboards.py`) + 4 BI dashboards (`scripts/build_bi_dashboards.py`) |
| `scripts/` | `run_local.py` (no-Airflow run), `file_watcher.py` (watchdog → Airflow REST), `ingestion_api.py` (FastAPI), `reset_pipeline.py`, report / Excel builders |
| `docs/` | **Milestone 2:** Phase.1.BI.Report.pdf, SDI.Excel.BI.xlsx, `bi_snapshots/` (serving tables after R0/R1/R2) · **Milestone 1:** Phase.1.Report.pdf, SDI.Excel.xlsx · Oversampling.Report.pdf |

## Option A (recommended): Quick start with Docker Desktop (Windows / macOS / Linux, ≥ 6 GB RAM for Docker)
1. Copy the 7 dataset CSVs into `data/source/` (they are git-ignored – too large for GitHub).
2. `cp .env.example .env` (Windows: `copy .env.example .env`).
3. `docker compose up -d --build` – first build ≈ 3–5 min.
4. Airflow → http://localhost:8080 (admin/admin) · Grafana → http://localhost:3000 (admin/admin), folder *Pharma DWH – Phase 1* (8 dashboards).
5. Trigger **`sdi_99_master_refresh`** with config `{"refresh_no": 0}` (history 2023-2025), wait for success (~3–4 min),
   then `{"refresh_no": 1}` (Q1-2026) and `{"refresh_no": 2}` (Q2-2026). Watch the Grafana dashboards change.

Optional: `python scripts/file_watcher.py` (event-driven trigger), `docker compose --profile api up ingest-api` (http://localhost:8000/docs).

**Without Docker:** Postgres 16 running + `pip install -r requirements.txt`, set `SDI_PG_DSN`, `SDI_DATA_DIR`,
`SDI_WAREHOUSE_DIR`, then `python scripts/run_local.py 0`, `… 1`, `… 2`.

## Option B: native install without Docker (Windows + WSL Ubuntu)
Airflow does not run natively on Windows (Linux/macOS only), so the native route runs Airflow + PostgreSQL in
Ubuntu (WSL) and Grafana with the official Windows installer. Scripts are in `native/`. Stop Docker first
(`docker compose down`), because both use ports 8080 / 5432 / 3000.

1. **Ubuntu (WSL):** in PowerShell run `wsl --install -d Ubuntu`, then open "Ubuntu" from the Start menu and create a user.
2. **One-time setup** (installs PostgreSQL, a Python venv, Airflow 2.10.5 + project packages, creates users/DBs, copies
   the repo + dataset CSVs to `~/pharma-sdi-dwh`). In Ubuntu, run:
   `bash "/mnt/c/Users/Abrar/Desktop/abrar/iba/Data Analytics and Warehousing/Project/Phase1_BI_Submission/pharma-sdi-dwh-github/milestone-2/native/setup_wsl.sh"`
3. **Start Airflow** (keep this window open): `bash ~/pharma-sdi-dwh/native/start_airflow.sh` → http://localhost:8080 (admin/admin).
4. **Grafana:** install the Windows OSS installer from grafana.com/grafana/download?platform=windows. Copy
   `native/grafana/sdi-datasource.yml` → `C:\Program Files\GrafanaLabs\grafana\conf\provisioning\datasources\` and
   `native/grafana/sdi-dashboards.yml` → `...\provisioning\dashboards\` (edit the path inside if your folder differs).
   Restart the "Grafana" service (services.msc) → http://localhost:3000 (admin/admin). Windows reaches WSL's PostgreSQL on localhost:5432.
5. **Run:** trigger `sdi_99_master_refresh` with refresh_no 0, 1, 2 exactly as with Docker. Clean slate: `bash ~/pharma-sdi-dwh/native/reset_pipeline.sh`.

## Milestone 2 – SDI BI layer
After every refresh `sdi_03_transform_load` rebuilds **15 gold tables** in DuckDB (`include/sdi/sql/gold.sql`), publishes them to
Postgres `mart_serving` with 3 materialized views, and the BI dashboards pick up the new data within 10 s.

| Dashboard | Business question it answers |
|---|---|
| 5 · Executive overview | KPI tiles (net sales, GM %, forecast accuracy, fill rate, unfulfilled packs, data-as-of), refresh history, shortage watchlist |
| 6 · A Hospital forecast vs actual | Do hospitals forecast well? Where is demand unmet? (accuracy, bias, fill rate, unfulfilled by hospital / disease, stock cover) |
| 7 · B Channels & margin | Revenue split and gross margin for Retail vs Hospital vs E-commerce, promotion effect, regions |
| 8 · C Fast/slow movers | Top-10 fast and slow medicines by therapeutic class (90-day velocity), cold-chain portfolio |

Filters: `$year`, `$disease`. The story each dashboard tells, and the decisions it supports, are in `docs/Phase.1.BI.Report.pdf`;
the data behind every panel, KPI formulas and the refresh evidence (R0 → R1 → R2) are in `docs/SDI.Excel.BI.xlsx`.

## Refresh plan (oversampling)
| Refresh | Period | Sales rows (batch + stream) | Hospital rows | Business scenario (exercises the DWH) |
|---|---|---|---|---|
| 0 | 2023-01 → 2025-12 | 500,000 | 27,216 | historical baseline |
| 1 | Q1-2026 | 45,362 + 3,332 | 2,268 | price rise on 5 SKUs (SCD2), HOSP005 +120 beds (SCD2) |
| 2 | Q2-2026 | 42,605 + 3,603 | 2,304 | new cold-chain SKU MED064, Semaglutide shortage, PHR030 relocates (SCD2) |

0.3 % deliberately invalid rows are injected into each batch file and ~1.5 % malformed stream events, so the
validation and observability panels have something real to show.

## Re-running from scratch
`docker compose exec airflow-scheduler python /opt/airflow/scripts/reset_pipeline.py` wipes staging, warehouse and generated
files (source CSVs and Airflow history are kept); then trigger refresh_no 0, 1, 2 again.
Full wipe including Airflow history: `docker compose down -v` and delete `warehouse/sdi_mart.duckdb`, `data/generator_state.json`
and the contents of `data/landing|archive|stream_buffer|lake`.

## Group & demo video
* Abrar Jameel Khatri (ERP 36241) · Muhammad Taqi Salehi (ERP 36235) - see GROUP_MEMBERS.md
* Demo video – Milestone 1 (up to query layer): [Watch on Google Drive](https://drive.google.com/file/d/1MtFXZ5AStiq-OhJRx97FTPJOgQ9o_z7l/view?usp=sharing)
* Demo video – Milestone 2 (BI layer, refreshed twice): [Watch on Google Drive](https://drive.google.com/file/d/1WtenzEDszIKYSrhNBbbocfUaDVcngTEM/view?usp=sharing)
