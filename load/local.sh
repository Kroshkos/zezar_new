#!/bin/bash
set -euo pipefail
export PYTHONPATH=$PWD
export DATA_DIR=$(mktemp -d "$PWD/load-data.XXXXXX")
export DATABASE_URL="sqlite:///$DATA_DIR/db.sqlite3"
export SESSION_SECRET="$(openssl rand -hex 32)" BACKUP_WORKER=false LOAD_FIXTURE=yes
unset TELEGRAM_BOT_TOKEN
export LOAD_ACCOUNTS="$DATA_DIR/accounts.json"
python load/seed.py
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -keyout "$DATA_DIR/key.pem" -out "$DATA_DIR/cert.pem" -subj /CN=localhost >/dev/null 2>&1
server_prefix=()
if [[ -n "${SERVER_CPUSET:-}" ]]; then server_prefix=(taskset -c "$SERVER_CPUSET"); fi
"${server_prefix[@]}" python -m uvicorn app.main:app --host 127.0.0.1 --port 9443 --ssl-keyfile "$DATA_DIR/key.pem" --ssl-certfile "$DATA_DIR/cert.pem" --log-level warning --no-access-log &
server=$!
trap 'kill "$server" 2>/dev/null || true' EXIT
for i in {1..50}; do curl --noproxy '*' -ksf https://127.0.0.1:9443/ready >/dev/null && break; sleep .2; done
locust -f load/locustfile.py --headless -u 30 -r 10 -t "${LOAD_DURATION:-25s}" --host https://127.0.0.1:9443 --csv "${LOAD_REPORT_PREFIX:-docs/locust}" --only-summary
