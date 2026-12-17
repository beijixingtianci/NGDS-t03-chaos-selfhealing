#!/usr/bin/env bash
# 장양 복구 메커니즘 — 가상머신(Ubuntu 22.04/24.04, x86_64) 한 번에 테스트
#
#   bash recovery/vm_test.sh          # 1) 단위 테스트 28개  2) 실험 1회 (B · ON · 자동 재결제, 5분)
#   bash recovery/vm_test.sh quick    # 단위 테스트만 (10초)
#   bash recovery/vm_test.sh all      # 단위 테스트 + 비교 실험 4회 (B OFF / B ON / B ON+재결제 / A ON+재결제, 약 21분)
#
# 처음 실행할 때만 인터넷이 필요하다 (pip 패키지 + Envoy 바이너리 약 86MB).
set -euo pipefail
MODE_ARG=${1:-demo}
ROOT=$(cd "$(dirname "$0")/.." && pwd)
VENV=$ROOT/.venv
ENVOY_VER=1.36.2
ENVOY_BIN=$ROOT/recovery/local-envoy/envoy

step() { echo; echo "==== $* ===="; }

step "0. 환경 확인"
[ "$(uname -m)" = "x86_64" ] || { echo "x86_64 가상머신이 필요합니다 (Envoy 바이너리)."; exit 1; }
command -v python3 >/dev/null || { echo "python3 없음 → sudo apt install -y python3 python3-venv"; exit 1; }
python3 -c 'import sys; assert sys.version_info >= (3, 10)' || { echo "Python 3.10 이상이 필요합니다."; exit 1; }
if [ ! -x "$VENV/bin/python" ]; then
  python3 -m venv "$VENV" || { echo "venv 실패 → sudo apt install -y python3-venv 후 다시 실행"; exit 1; }
fi
PY=$VENV/bin/python
"$PY" -m pip install -q --upgrade pip
"$PY" -m pip install -q -r "$ROOT/services/requirements-dev.txt"
echo "Python: $("$PY" --version)"

step "1. 단위 테스트 (주문 19개 + 자동 재결제 9개 = 28개)"
(cd "$ROOT/services" && "$PY" -m pytest -q)

[ "$MODE_ARG" = "quick" ] && { echo; echo "끝: 단위 테스트만 실행했습니다."; exit 0; }

step "2. Envoy 준비"
if [ ! -x "$ENVOY_BIN" ]; then
  echo "Envoy $ENVOY_VER 다운로드 중 (약 86MB)…"
  curl -fL --progress-bar -o "$ENVOY_BIN" \
    "https://github.com/envoyproxy/envoy/releases/download/v$ENVOY_VER/envoy-$ENVOY_VER-linux-x86_64"
  chmod +x "$ENVOY_BIN"
fi
"$ENVOY_BIN" --version | tail -1 || true

cd "$ROOT/recovery/local-envoy"
cleanup() { pkill -f "uvicorn app:app" 2>/dev/null || true; pkill -f delay_proxy.py 2>/dev/null || true; pkill -f "$ENVOY_BIN" 2>/dev/null || true; }
trap cleanup EXIT
run() {  # SCEN MODE RECONCILE
  cleanup; sleep 2
  local name="$1-$2$([ "$3" = on ] && echo -rec)-vm"
  echo "$(date +%T) 실험 $name 시작 (300초)…"
  SCEN=$1 MODE=$2 RECONCILE=$3 RUN=vm ENVOY="$ENVOY_BIN" "$PY" run_final.py > "results/$name.log" 2>&1 \
    || { echo "실패 → results/$name.log 확인"; tail -20 "results/$name.log"; exit 1; }
  "$PY" - "results/$name.json" <<'EOF'
import json, sys
r = json.load(open(sys.argv[1]))
f = lambda v, d="미복구": d if v is None else v
print(f"  MTTR {f(r['mttr_s'])}초 · 오류율 최대 {r['error_peak']*100:.1f}% · 장애 중 p95 {r['fault_p95_ms']:.0f}ms"
      f" · 0.5초 초과 {r['fault_slow_share_500ms']*100:.1f}%")
if r["scenario"] == "B":
    print(f"  서킷 오픈 {f(r.get('circuit_open_s_after_inject'), '-')}초 · 결제 대기 최대 {r.get('backlog_peak', 0)}건"
          f" → 실험 끝 {r.get('backlog_at_end', 0)}건 (0건까지 {f(r.get('backlog_zero_s_after_fault'), '-')}초)")
EOF
}

step "3. 실험 (팀 규약 타임라인: 0~30초 워밍업, 30~60초 기준선, 60초 장애 주입, 300초 종료)"
if [ "$MODE_ARG" = "all" ]; then
  run B off off; run B on off; run B on on; run A on on
else
  run B on on
fi

echo
echo "끝. 결과 파일: recovery/local-envoy/results/*-vm.json (요약) · *-vm.csv (요청 하나하나)"
echo "기준값(3회 평균): B ON+재결제 → MTTR 93초 · 오류율 0% · p95 약 1005ms · 0.5초 초과 9.8% · 대기 약 6000건 → 0건 (약 98초)"
