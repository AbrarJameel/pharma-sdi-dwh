# Pharma Cold-Chain DWH + BI — DAWH Fall 2026 (IBA Karachi)

Automated DWH + BI pipeline for a pharmaceutical cold supply chain, orchestrated by **Apache Airflow**
(Postgres staging → DuckDB star schema → Grafana dashboards). Each milestone / phase is a self-contained folder.

**Group:** Abrar Jameel Khatri (ERP 36241) · Muhammad Taqi Salehi (ERP 36235) — see [GROUP_MEMBERS.md](GROUP_MEMBERS.md)

## Phase 1 — Sales & Demand Intelligence (SDI) data mart

| Milestone | Scope | Report | Excel | Demo video |
|---|---|---|---|---|
| [**Milestone 1**](milestone-1) | SDI up to the analytical query layer (4 DE dashboards) | [Phase.1.Report.pdf](milestone-1/docs/Phase.1.Report.pdf) | [SDI.Excel.xlsx](milestone-1/docs/SDI.Excel.xlsx) | [Watch](https://drive.google.com/file/d/1MtFXZ5AStiq-OhJRx97FTPJOgQ9o_z7l/view?usp=sharing) |
| [**Milestone 2**](milestone-2) | SDI up to the BI layer, refreshed twice (4 DE + 4 BI dashboards) | [Phase.1.BI.Report.pdf](milestone-2/docs/Phase.1.BI.Report.pdf) | [SDI.Excel.BI.xlsx](milestone-2/docs/SDI.Excel.BI.xlsx) | [Watch](https://drive.google.com/file/d/1WtenzEDszIKYSrhNBbbocfUaDVcngTEM/view?usp=sharing) |

Milestone 2 builds on Milestone 1: its folder contains the full pipeline plus the BI layer
(15 gold tables, Postgres serving layer, 4 Grafana BI dashboards).

## Phase 2 — Inventory, Expiry & Replenishment data mart

| Folder | Scope | Report | Excel | Demo video |
|---|---|---|---|---|
| [**phase-2**](phase-2) | Inventory mart (02 manufacturing, 03 deliveries, 04 warehouse snapshots) with DWH + BI, refreshed twice (DE dashboard 9, BI dashboards 10-12) | [Phase.2.Report.pdf](phase-2/docs/Phase.2.Report.pdf) | [Phase.2.DWH.Excel.xlsx](phase-2/docs/Phase.2.DWH.Excel.xlsx) · [Phase.2.BI.Excel.xlsx](phase-2/docs/Phase.2.BI.Excel.xlsx) | [Watch](https://drive.google.com/file/d/1OnsSZ8tieBmoMg2PvDlp9Ig3LbR1YHz-/view?usp=sharing) |

Phase 2 builds on Phase 1: its folder runs the whole pipeline (SDI mart + BI) and adds the inventory mart, conformed with
Phase 1 through DimMedicine and DimDate (stockout vs overstock, near-expiry risk matrix, FEFO compliance).

## Phase 3 — Traceability & IoT Telemetry data mart

| Folder | Scope | Report | Excel | Demo video |
|---|---|---|---|---|
| [**phase-3**](phase-3) | Traceability mart (03 deliveries, 04 warehouse, 07 sensor stream), refreshed twice. Final dashboard in Power BI, live view in Grafana (15-19) | [Phase.3.Report.pdf](phase-3/docs/Phase.3.Report.pdf) | [Phase.3.DWH.Excel.xlsx](phase-3/docs/Phase.3.DWH.Excel.xlsx) · [Phase.3.BI.Excel.xlsx](phase-3/docs/Phase.3.BI.Excel.xlsx) | [Watch](https://drive.google.com/file/d/1-s6dmzV6c2FRIkjxTWFmPgdXOABIqD8C/view?usp=sharing) |

Phase 3 builds on Phase 2: it links every temperature alarm to the lots in the room or on the trip, and shows how well the carriers deliver.

## Run a milestone or phase
1. Copy the 7 dataset CSVs into `<folder>/data/source/` (git-ignored, too large for GitHub).
2. `cd phase-3` (or `phase-2`, `milestone-2`, `milestone-1`), then `copy .env.example .env` and `docker compose up -d --build`.
3. Airflow http://localhost:8080 · Grafana http://localhost:3000 (both admin/admin).
4. Trigger `sdi_99_master_refresh` with `{"refresh_no": 0}`, then `1`, then `2`.

Run one folder at a time: all use ports 8080 / 5432 / 3000. Full instructions are in each folder's README.
