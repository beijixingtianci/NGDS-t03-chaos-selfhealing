#!/usr/bin/env bash
# 장양 담당 부분(복구 메커니즘) VM 테스트 — Ubuntu 22.04/24.04 x86_64 기준
#
#   ./vm_test.sh          단위 테스트 28개만 (약 1분, 설치 포함)
#   ./vm_test.sh demo     + 로컬 Envoy 실험 1회: 시나리오 B, ON + 자동 재결제 (약 5분)
#   ./vm_test.sh ab       + A·B × OFF·ON 각 1회 (약 21분)
#   ./vm_test.sh all      + 기말 전체: 12회 + 재결제 4회 → summary.md (약 1시간 25분)
#
# 필요: python3(3.10+) · python3-venv · curl. Envoy는 없으면 자동으로 받는다.
set -euo pipefail
MODE=${1:-test}
ROOT=$(cd "$(dirname "$0")" && pwd)
LE="$ROOT/recovery/local-envoy"
ENVOY_VERSION=${ENVOY_VERSION:-1.36}
say() { printf '\n\033[1;36m== %s\033[0m\n' "$*"; }

say "1) 파이썬 가상환경 + 패키지"
if ! python3 -c 'import venv, ensurepip' 2>/dev/null; then
  echo "python3-venv 설치 필요 → sudo apt-get update && sudo apt-get install -y python3-venv python3-pip curl"
  sudo apt-get update -y && sudo apt-get install -y python3-venv python3-pip curl
fi
[ -d "$ROOT/.venv" ] || python3 -m venv "$ROOT/.venv"
# shellcheck disable=SC1091
source "$ROOT/.venv/bin/activate"
pip install -q --upgrade pip
pip install -q -r "$ROOT/services/requirements-dev.txt" -r "$ROOT/services/payment/requirements.txt"

say "2) 단위 테스트 (주문 · 결제 · 자동 재결제)"
(cd "$ROOT/services" && python -m pytest -q)
[ "$MODE" = test ] && { say "끝 — 28 passed면 정상. 실험까지: ./vm_test.sh demo"; exit 0; }

say "3) Envoy ${ENVOY_VERSION}.x 준비"
ENVOY=${ENVOY:-$ROOT/.bin/envoy}
if [ ! -x "$ENVOY" ]; then
  mkdir -p "$(dirname "$ENVOY")"
  URL=$(curl -fsSL "https://api.github.com/repos/envoyproxy/envoy/releases?per_page=100" | python3 -c "
import json,sys
for r in json.load(sys.stdin):
    if r['tag_name'].startswith('v$ENVOY_VERSION.'):
        for a in r['assets']:
            if a['name'].endswith('linux-x86_64'): print(a['browser_download_url']); sys.exit()" || true)
  if [ -n "${URL:-}" ]; then
    echo "다운로드: $URL"; curl -fL --progress-bar -o "$ENVOY" "$URL"
  elif command -v docker >/dev/null; then
    echo "GitHub에서 못 받음 → Docker 이미지에서 꺼냄"
    docker run --rm --entrypoint cat "envoyproxy/envoy:v${ENVOY_VERSION}-latest" /usr/local/bin/envoy > "$ENVOY"
  else
    echo "Envoy를 받지 못했습니다. https://github.com/envoyproxy/envoy/releases 에서 envoy-${ENVOY_VERSION}.*-linux-x86_64를 받아"
    echo "  ENVOY=/경로/envoy ./vm_test.sh $MODE  로 다시 실행하세요."; exit 1
  fi
  chmod +x "$ENVOY"
fi
"$ENVOY" --version | tail -1
export ENVOY

cleanup() { pkill -f "uvicorn app:app" 2>/dev/null || true; pkill -f delay_proxy.py 2>/dev/null || true; pkill -x envoy 2>/dev/null || true; sleep 2; }
one() {  # one SCEN MODE RECONCILE RUN
  cleanup
  say "실험 $1 / $2$( [ "$3" = on ] && echo ' + 자동 재결제') (300초)"
  (cd "$LE" && SCEN=$1 MODE=$2 RECONCILE=$3 RUN=$4 python3 run_final.py | python3 -c "
import json,sys
r=json.loads(sys.stdin.read().strip().splitlines()[-1])
k=['mttr_s','error_peak','availability_after_inject','fault_p95_ms','fault_slow_share_500ms','circuit_open_s_after_inject','backlog_at_end','backlog_zero_s_after_fault']
print(r['name'], {x:r.get(x) for x in k})")
}
trap cleanup EXIT

case "$MODE" in
  demo) one B on on vm ;;
  ab)   for s in A B; do for m in off on; do one $s $m off vm; done; done ;;
  all)  cleanup; (cd "$LE" && ./run_all.sh && ./run_rec.sh) ;;
  *)    echo "알 수 없는 모드: $MODE (test|demo|ab|all)"; exit 1 ;;
esac
(cd "$LE" && python3 aggregate.py >/dev/null)
say "끝 — 결과: recovery/local-envoy/results/ (요약 summary.md, 회차별 *.json)"
