#!/usr/bin/env bash
# ECR pull 시크릿(ecr-cred) 생성·갱신. ECR 로그인 토큰은 12시간 뒤 만료되므로 실험 직전에 다시 실행한다.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
REGION="${AWS_REGION:-ap-northeast-2}"
REG="$(cat "$ROOT/.ecr-registry")"
kubectl -n shop create secret docker-registry ecr-cred \
  --docker-server="$REG" --docker-username=AWS \
  --docker-password="$(aws ecr get-login-password --region "$REGION")" \
  --dry-run=client -o yaml | kubectl apply -f -
echo "ecr-cred 갱신 완료 (12시간 유효)"
