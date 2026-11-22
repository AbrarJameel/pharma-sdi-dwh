"""Ingestion API (FastAPI) - optional REST entry point into the same pipeline.

  POST /files            upload an Excel/CSV batch file  -> written atomically to landing/ (file-watcher picks it up)
  POST /ingest/{name}    synchronously ingest a file already in landing/ (same code path as the DAG)
  POST /events           push one POS sales event -> appended to the stream buffer
  GET  /health           liveness + count of pending landing files
Run:  docker compose --profile api up ingest-api   ->  http://localhost:8000/docs
"""
import csv
import sys
from pathlib import Path

from fastapi import FastAPI, HTTPException, UploadFile

sys.path.insert(0, "/opt/airflow/include")
from sdi import config  # noqa: E402
from sdi.domains import domain_for_file  # noqa: E402
from sdi.ingestion import ingest_file  # noqa: E402

app = FastAPI(title="SDI Ingestion API", version="1.0")


@app.get("/health")
def health():
    config.ensure_dirs()
    return {"status": "ok", "pending_files": len([p for p in config.LANDING_DIR.iterdir() if not p.name.startswith(".")])}


@app.post("/files")
async def upload(file: UploadFile):
    if domain_for_file(file.filename) is None:
        raise HTTPException(400, "file name must start with a domain code 01-07, e.g. 05_pharmacy_sales_xxx.xlsx")
    tmp = config.LANDING_DIR / f".{file.filename}.tmp"
    tmp.write_bytes(await file.read())
    tmp.rename(config.LANDING_DIR / file.filename)
    return {"landed": file.filename}


@app.post("/ingest/{name}")
def ingest(name: str):
    p = config.LANDING_DIR / name
    if not p.exists():
        raise HTTPException(404, "not in landing zone")
    return ingest_file(str(p), "api")


@app.post("/events")
def event(ev: dict):
    buf = config.STREAM_BUFFER_DIR / "pos_events_R900_api.csv"
    new = not buf.exists()
    with open(buf, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(ev.keys()))
        if new:
            w.writeheader()
        w.writerow(ev)
    return {"queued": ev.get("SalesTransactionID")}
