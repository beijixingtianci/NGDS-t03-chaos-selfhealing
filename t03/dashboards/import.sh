#!/usr/bin/env bash
# Grafana(http://localhost:30030)에 대시보드 가져오기 (담당: 장양)
#   ./dashboards/import.sh
# Istio 애드온 Grafana는 익명 관리자 접근이 켜져 있어 인증 없이 API로 넣을 수 있다.
# 안 되면 수동: Grafana → Dashboards → New → Import → t03-resilience.json 업로드
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
GRAFANA="${GRAFANA_URL:-http://localhost:30030}"
python3 - "$DIR/t03-resilience.json" > /tmp/t03-dash-payload.json <<'PY'
import json, sys
print(json.dumps({"dashboard": json.load(open(sys.argv[1])), "overwrite": True, "folderId": 0}))
PY
curl -fsS -X POST -H "Content-Type: application/json" \
  --data @/tmp/t03-dash-payload.json "$GRAFANA/api/dashboards/db"
echo; echo "열기: $GRAFANA/d/t03-resilience"
