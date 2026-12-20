#!/bin/bash
set -euo pipefail
export PYTHONPATH=$PWD
export DATA_DIR=$(mktemp -d "$PWD/load-data.XXXXXX")
export DATABASE_URL="sqlite:///$DATA_DIR/db.sqlite3"
export SESSION_SECRET="$(openssl rand -hex 32)" BACKUP_WORKER=false KANBAN_WORKER=false LOAD_FIXTURE=yes LOAD_SCHEDULER=yes FEATURE_DILTS="${FEATURE_DILTS:-true}"
unset TELEGRAM_BOT_TOKEN
export LOAD_ACCOUNTS="$DATA_DIR/accounts.json"
python load/seed.py
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -keyout "$DATA_DIR/key.pem" -out "$DATA_DIR/cert.pem" -subj /CN=localhost >/dev/null 2>&1
server_prefix=()
if [[ -n "${SERVER_CPUSET:-}" ]]; then server_prefix=(taskset -c "$SERVER_CPUSET"); fi
"${server_prefix[@]}" python load/harness.py &
server=$!
trap 'kill "$server" 2>/dev/null || true' EXIT
for i in {1..100}; do curl --noproxy '*' -ksf https://127.0.0.1:9443/ready >/dev/null && break; sleep .2; done
# Continue after Locust request failures to retain the measured evidence.
locust -f load/locustfile.py --headless -u 30 -r 10 -t 45s --host https://127.0.0.1:9443 --csv docs/ld08 --only-summary || true
if [[ -f "$DATA_DIR/scheduler-result.json" ]]; then cp "$DATA_DIR/scheduler-result.json" docs/ld08_scheduler.json; else echo '{"error":"scheduler did not complete during the run"}' >docs/ld08_scheduler.json; fi
# Exit nonzero if the scheduler gate, or HTTP transport reliability, fails.
python - <<'PY'
import json,csv
x=json.load(open("docs/ld08_scheduler.json"))
print(x)
stats=list(csv.DictReader(open("docs/ld08_stats.csv")))
assert x.get("processed")==5000 and x.get("reporting_overdue")==5000 and x.get("elapsed_seconds",999)<30 and not x.get("error")
assert int(stats[-1]["Failure Count"])==0
PY
