# Pharma Cold-Chain DWH + BI — DAWH Fall 2026 (IBA Karachi)

Automated DWH + BI pipeline for a pharmaceutical cold supply chain, orchestrated by **Apache Airflow**
(Postgres staging → DuckDB star schema → Grafana dashboards). Each milestone is a self-contained folder.

**Group:** Abrar Jameel Khatri (ERP 36241) · Muhammad Taqi Salehi (ERP 36235) — see [GROUP_MEMBERS.md](GROUP_MEMBERS.md)

## Phase 1 — Sales & Demand Intelligence (SDI) data mart

| Milestone | Scope | Report | Excel | Demo video |
|---|---|---|---|---|
| [**Milestone 1**](milestone-1) | SDI up to the analytical query layer (4 DE dashboards) | [Phase.1.Report.pdf](milestone-1/docs/Phase.1.Report.pdf) | [SDI.Excel.xlsx](milestone-1/docs/SDI.Excel.xlsx) | [Watch](https://drive.google.com/file/d/1MtFXZ5AStiq-OhJRx97FTPJOgQ9o_z7l/view?usp=sharing) |
| [**Milestone 2**](milestone-2) | SDI up to the BI layer, refreshed twice (4 DE + 4 BI dashboards) | [Phase.1.BI.Report.pdf](milestone-2/docs/Phase.1.BI.Report.pdf) | [SDI.Excel.BI.xlsx](milestone-2/docs/SDI.Excel.BI.xlsx) | [Watch](https://drive.google.com/file/d/1WtenzEDszIKYSrhNBbbocfUaDVcngTEM/view?usp=sharing) |

Milestone 2 builds on Milestone 1: its folder contains the full pipeline plus the BI layer
(15 gold tables, Postgres serving layer, 4 Grafana BI dashboards).

## Run a milestone
1. Copy the 7 dataset CSVs into `<milestone>/data/source/` (git-ignored, too large for GitHub).
2. `cd milestone-2` (or `milestone-1`), then `copy .env.example .env` and `docker compose up -d --build`.
3. Airflow http://localhost:8080 · Grafana http://localhost:3000 (both admin/admin).
4. Trigger `sdi_99_master_refresh` with `{"refresh_no": 0}`, then `1`, then `2`.

Run one milestone at a time: both use ports 8080 / 5432 / 3000. Full instructions are in each folder's README.
