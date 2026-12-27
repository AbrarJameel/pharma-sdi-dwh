# Pharma Cold-Chain DWH — Phase 4 (bonus): Enterprise Fact Constellation

> **Phase 4 folder** – all three marts joined into one plan, a master workflow, SLA monitoring and a 24/7 live simulation.
> Run everything from inside this folder (`cd phase-4`). Phases 1 to 3 are in their own folders.

**The problem it solves:** the inventory mart says which shelves are empty, the cold-chain mart says which stock was too warm, the sales and demand mart
says which hospitals run out. Only together do they give the right plan: **only safe stock counts, transfers before orders, patients first.**

**Deliverables (in `docs/`):** `Phase.4.Bonus.Report.pdf` · `Phase.4.Bonus.Excel.xlsx` (live formulas; start with `Story`) · Grafana dashboards **20** and **21**.

```
 ent_99_enterprise_master (one click)
   generate ─► batch files ─► sales stream ─► sales mart ─► inventory mart ─► sensor stream ─► cold-chain mart
      │                                          │ ready         │ ready                            │ ready
      └─► ent_07_enterprise_constellation: [ sensor ]        [ sensor ]                         [ sensor ]
             └─► join ─► decide ─► 40-day forecast ─► 14 cross-mart checks ─► 6 safety rules ─► publish
                                                                                                  ▼
 ent_08_live_operations (every 2 min) ◄── simulator (24/7, 5 producer threads) ◄── carries out the new plan
 ent_09_sla_monitor     (every 2 min) ──► 14 promises, health of every DAG
```

## New tables (DuckDB)
| Table | Type | Grain (what one row means) |
|---|---|---|
| `dwh.fact_network_month` | aggregate, drill-across | **Every row of this fact table is one medicine in one warehouse in one month.** Supply, stock, demand and cold chain side by side. |
| `dwh.fact_inventory_decision` | periodic snapshot | **Every row of this fact table is one medicine in one warehouse after one refresh.** Safe stock, need, action and priority. |
| `dwh.fact_live_event` | transaction | **Every row of this fact table is one live event of the simulation.** |
| `dwh.bridge_hospital_supply` | bridge | **Every row of this table is one warehouse that supplies one hospital.** |

The nine facts and the shared dimensions of Phases 1 to 3 stay as they are.

## Dashboards
| Dashboard | Question it answers |
|---|---|
| **20 · 360° inventory intelligence** | Can we trust the stock on paper? What does the whole chain look like? What do we do today? What happens right now? |
| **21 · Health of the data platform** | Are the promises kept? Did every DAG run? Is the live stream healthy? Do the marts agree? |
| 1–19 | The dashboards of Phases 1 to 3 |

## Quick start with Docker Desktop
1. Copy the 7 dataset CSVs into `data/source/` (git-ignored – too large for GitHub).
2. `copy .env.example .env` (macOS/Linux: `cp`), then `docker compose up -d --build`.
3. Airflow → http://localhost:8084 · Grafana → http://localhost:3004 (both admin/admin), folder *Pharma DWH*. The ports are set in `.env`.
4. Trigger **`ent_99_enterprise_master`** with `{"refresh_no": 0}`, wait for success, then `{"refresh_no": 1}` and `{"refresh_no": 2}` (5 to 10 minutes each).
   `{"refresh_no": 1, "test_retry": true}` lets one task fail once, to show the retry policy.
5. The simulator starts by itself after the first refresh and starts again from the new plan after every refresh.
6. Clean slate: `docker compose exec airflow-scheduler python /opt/airflow/scripts/reset_pipeline.py`.

## Where to find it
| Path | What it is |
|---|---|
| `dags/ent_99_enterprise_master.py`, `ent_07_…`, `ent_08_…`, `ent_09_…` | master workflow, constellation, live loads, SLA monitor |
| `dags/ent_sensors.py`, `dags/sdi_common.py` | cross-mart sensor, retry policies and callbacks |
| `include/sdi/enterprise.py`, `sql/enterprise_constellation.sql`, `sql/gold_enterprise*.sql` | joined model, decisions, forecast, checks and safety rules |
| `include/sdi/live_ops.py` | 24/7 multi-threaded simulation |
| `include/sdi/sla.py` | the 14 promises |
| `scripts/build_enterprise_dashboards.py`, `build_phase4_report.py`, `build_phase4_excel.py` | dashboards 20 and 21, report, Excel |
| `scripts/verify_enterprise.py` | repeats the main results with independent code |

* Abrar Jameel Khatri (ERP 36241) · Muhammad Taqi Salehi (ERP 36235) – see [GROUP_MEMBERS.md](GROUP_MEMBERS.md)
