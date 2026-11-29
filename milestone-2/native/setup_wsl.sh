#!/usr/bin/env bash
# One-time native setup inside Ubuntu (WSL): PostgreSQL + Python venv + Airflow 2.10.5 + project deps.
# Run from Ubuntu:   bash /mnt/c/<path-to>/pharma-sdi-dwh/native/setup_wsl.sh
set -euo pipefail
SRC="$(cd "$(dirname "$0")/.." && pwd)"            # repo on the Windows drive
REPO="$HOME/pharma-sdi-dwh"                          # working copy inside Linux (much faster I/O)
DATASET="${DATASET:-$SRC/../../Pharma.Supply.Chain.Dataset/Pharma.Supply.Chain.Dataset}"

echo "== 1/6 system packages"
sudo apt-get update -y
sudo apt-get install -y postgresql postgresql-contrib python3-venv python3-pip python3-dev build-essential libpq-dev

echo "== 2/6 start PostgreSQL and create user/databases (airflow / airflow)"
sudo service postgresql start
sudo -u postgres psql -tc "SELECT 1 FROM pg_roles WHERE rolname='airflow'" | grep -q 1 || \
  sudo -u postgres psql -c "CREATE USER airflow WITH PASSWORD 'airflow' SUPERUSER;"
for db in airflow pharma_dwh; do
  sudo -u postgres psql -tc "SELECT 1 FROM pg_database WHERE datname='$db'" | grep -q 1 || \
    sudo -u postgres createdb -O airflow "$db"
done

echo "== 3/6 copy project into Linux home ($REPO)"
mkdir -p "$REPO"
cp -r "$SRC"/. "$REPO"/
mkdir -p "$REPO/data/source"
if [ -d "$DATASET" ]; then cp "$DATASET"/*.csv "$REPO/data/source/"; fi
ls "$REPO/data/source"/*.csv >/dev/null 2>&1 || echo "!! copy the 7 dataset CSVs into $REPO/data/source before running the pipeline"

echo "== 4/6 Python venv + Airflow (official constraints) + project requirements"
python3 -m venv "$HOME/sdi-venv"
source "$HOME/sdi-venv/bin/activate"
pip install --upgrade pip wheel
PYV="$(python -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
pip install "apache-airflow[postgres]==2.10.5" \
  --constraint "https://raw.githubusercontent.com/apache/airflow/constraints-2.10.5/constraints-${PYV}.txt"
pip install -r "$REPO/requirements.txt"

echo "== 5/6 environment file"
cat > "$HOME/sdi_env.sh" <<ENV
source "$HOME/sdi-venv/bin/activate"
export REPO="$REPO"
export AIRFLOW_HOME="$HOME/airflow"
export AIRFLOW__CORE__DAGS_FOLDER="$REPO/dags"
export AIRFLOW__CORE__LOAD_EXAMPLES=False
export AIRFLOW__CORE__EXECUTOR=LocalExecutor
export AIRFLOW__DATABASE__SQL_ALCHEMY_CONN="postgresql+psycopg2://airflow:airflow@localhost:5432/airflow"
export AIRFLOW__API__AUTH_BACKENDS="airflow.api.auth.backend.basic_auth"
export AIRFLOW__WEBSERVER__SECRET_KEY="sdi-local-secret"
export AIRFLOW__SCHEDULER__MIN_FILE_PROCESS_INTERVAL=15
export PYTHONPATH="$REPO/include:$REPO/dags"
export SDI_PG_DSN="host=localhost port=5432 dbname=pharma_dwh user=airflow password=airflow"
export SDI_DATA_DIR="$REPO/data"
export SDI_WAREHOUSE_DIR="$REPO/warehouse"
ENV

echo "== 6/6 Airflow metadata DB + admin user"
source "$HOME/sdi_env.sh"
airflow db migrate
airflow users create -u admin -p admin -r Admin -f SDI -l Team -e sdi@example.com || true
echo
echo "DONE. Start Airflow with:  bash $REPO/native/start_airflow.sh"
