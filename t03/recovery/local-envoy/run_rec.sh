#!/bin/bash
# 자동 재결제(RECONCILE=on) 추가 실험: B-on-rec ×3, A-on-rec ×1
cd "$(dirname "$0")"
for spec in "B 1" "B 2" "B 3" "A 1"; do
  set -- $spec
  pkill -f "uvicorn app:app" ; pkill -f delay_proxy.py ; pkill -x envoy ; sleep 2
  echo "$(date +%T) start $1-on-rec-$2"
  SCEN=$1 MODE=on RUN=$2 RECONCILE=on ENVOY=${ENVOY:-/tmp/envoy} python3 run_final.py > results/$1-on-rec-$2.log 2>&1
  echo "$(date +%T) done  $1-on-rec-$2"
done
echo ALLDONE
