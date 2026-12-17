#!/usr/bin/env bash
# 클러스터 삭제 (모든 실험 데이터가 사라진다)
set -euo pipefail
kind delete cluster --name t03
