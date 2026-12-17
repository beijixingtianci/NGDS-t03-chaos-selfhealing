#!/usr/bin/env bash
# 장양 — 복구 메커니즘 검증 (규약 8절 12/4: 시나리오 B 조건에서 폴백 202 · 서킷 오픈 확인)
#   ./recovery/verify_on.sh on      # ON 검증 (기본)
#   ./recovery/verify_on.sh off     # 비교용 OFF
# 흐름: deploy.sh <mode> → k6 150초(초당 50건) → +30초에 결제 2초 지연 60초 → Prometheus로 집계 → 판정
set -euo pipefail
MODE="${1:-on}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PROM="${PROM_URL:-http://localhost:30090}"
OUT="$ROOT/results/verify-$MODE-$(date +%m%d-%H%M)"
mkdir -p "$ROOT/results"
cd "$ROOT"

./scripts/deploy.sh "$MODE"
echo "== k6 시작 (150초)"
k6 run -e RATE=50 -e DURATION=150s load/order_load.js > "$OUT-k6.txt" 2>&1 &
K6=$!
sleep 30
echo "== $(date +%T) 결제 응답 2초 지연 주입 (60초)"
kubectl apply -f recovery/verify-delay.yaml
sleep 65
kubectl delete -f recovery/verify-delay.yaml --ignore-not-found >/dev/null
echo "== $(date +%T) 지연 해제, k6 종료 대기"
wait $K6 || true
sleep 10   # 마지막 수집(5초 주기) 반영

python3 - "$PROM" "$MODE" "$OUT" <<'PY'
import json, sys, urllib.parse, urllib.request
prom, mode, out = sys.argv[1:]
def q(expr):
    url = f"{prom}/api/v1/query?" + urllib.parse.urlencode({"query": expr})
    return json.load(urllib.request.urlopen(url, timeout=10))["data"]["result"]
W = "[3m]"
pay = q('sum by (response_code, response_flags) (increase(istio_requests_total{reporter="source",'
        'source_workload="order",destination_service_name="payment"}' + W + '))')
ing = q('sum by (response_code) (increase(istio_requests_total{reporter="source",'
        'source_workload="istio-ingressgateway",destination_service_name="order"}' + W + '))')
lines = [f"# 복구 메커니즘 검증 — mode={mode}", "", "## 사용자가 받은 주문 응답 (게이트웨이 → 주문)"]
user = {r["metric"].get("response_code", "?"): float(r["value"][1]) for r in ing}
tot = sum(user.values()) or 1
for c, v in sorted(user.items()):
    lines.append(f"- {c}: {v:.0f}건 ({v/tot*100:.1f}%)")
lines += ["", "## 주문 → 결제 호출 결과 (Envoy 플래그)"]
flags = {}
for r in pay:
    k = f'{r["metric"].get("response_code","?")} {r["metric"].get("response_flags","-")}'
    flags[k] = float(r["value"][1]); lines.append(f"- {k}: {flags[k]:.0f}건")
err = sum(v for c, v in user.items() if not c.startswith("2"))
p202 = user.get("202", 0)
uh = sum(v for k, v in flags.items() if k.endswith(" UH"))
ut = sum(v for k, v in flags.items() if k.endswith(" UT"))
lines += ["", "## 판정"]
if mode == "on":
    checks = [("폴백 202가 나왔다", p202 > 0),
              ("타임아웃(UT)이 발생했다 — 1초 타임아웃 동작", ut > 0),
              ("서킷 오픈(UH)이 발생했다 — 결제 파드 전부 제외", uh > 0),
              ("사용자 오류율 1% 이하", err / tot <= 0.01)]
    for name, ok in checks:
        lines.append(f"- {'PASS' if ok else 'FAIL'}  {name}")
    if ut > 0 and uh == 0:
        lines.append("  → 타임아웃은 났는데 서킷이 안 열림: consecutive5xxErrors·interval 조정 필요")
else:
    lines.append(f"- OFF 참고: 사용자 오류 {err:.0f}건 ({err/tot*100:.1f}%), 202 {p202:.0f}건(0이어야 정상)")
text = "\n".join(lines)
print(text); open(out + ".md", "w").write(text + "\n")
PY
echo; echo "저장: $OUT.md , $OUT-k6.txt"
