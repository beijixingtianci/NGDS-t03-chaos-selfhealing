#!/usr/bin/env bash
# 동작 확인: 주문 API → 결제 → DB, 그리고 Prometheus에 Istio 지표가 들어오는지 (담당: 유일연)
set -euo pipefail
BASE="${BASE_URL:-http://localhost:30080}"
PROM="${PROM_URL:-http://localhost:30090}"
mode="$(kubectl -n shop get cm t03-deploy-info -o jsonpath='{.data.mode}' 2>/dev/null || echo '?')"
echo "현재 구성: $mode"
fail=0
for _ in 1 2 3 4 5; do
  code="$(curl -s -o /tmp/t03-smoke.json -w '%{http_code}' -X POST "$BASE/orders" \
          -H 'content-type: application/json' -d '{"item":"book","amount":12000}')"
  echo "POST /orders → $code $(cat /tmp/t03-smoke.json)"
  [[ "$code" == 201 ]] || fail=1
done
id="$(python3 -c 'import json;print(json.load(open("/tmp/t03-smoke.json"))["order_id"])')"
echo "GET /orders/$id → $(curl -s "$BASE/orders/$id")"
sleep 6   # Prometheus 수집 주기 5초
n="$(curl -s "$PROM/api/v1/query" --data-urlencode \
     'query=sum(istio_requests_total{source_workload="istio-ingressgateway",destination_service_name="order"})' \
     | python3 -c 'import json,sys;r=json.load(sys.stdin)["data"]["result"];print(r[0]["value"][1] if r else 0)')"
echo "Prometheus: 게이트웨이→주문 누적 요청 수 = $n"
[[ "$n" != 0 ]] || { echo "경고: Prometheus에 Istio 지표가 아직 없습니다 (1분 뒤 다시 확인)"; fail=1; }
[[ $fail == 0 ]] && echo "OK" || { echo "확인 필요"; exit 1; }
