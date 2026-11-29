#!/usr/bin/env bash
# Start PostgreSQL + Airflow scheduler + webserver (http://localhost:8080, admin/admin). Ctrl+C stops all.
source "$HOME/sdi_env.sh"
sudo service postgresql start
mkdir -p "$AIRFLOW_HOME/logs"
airflow scheduler > "$AIRFLOW_HOME/logs/scheduler.out" 2>&1 &
SCHED=$!
trap 'kill $SCHED 2>/dev/null' EXIT
echo "scheduler running (log: $AIRFLOW_HOME/logs/scheduler.out); starting webserver on http://localhost:8080 ..."
airflow webserver -p 8080
