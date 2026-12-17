#!/bin/bash
# 기말 반복 실험: (A,B) x (off,on) x 3회, 회차를 섞어서 순서 효과를 줄임
cd "$(dirname "$0")"
for r in 1 2 3; do
  for s in A B; do
    for m in off on; do
      pkill -f uvicorn; pkill -f delay_proxy; pkill -f "/tmp/envoy"; sleep 2
      echo "$(date +%T) start $s-$m-$r"
      SCEN=$s MODE=$m RUN=$r ENVOY=${ENVOY:-/tmp/envoy} python3 run_final.py > results/$s-$m-$r.log 2>&1
      echo "$(date +%T) done  $s-$m-$r"
    done
  done
done
echo ALLDONE
