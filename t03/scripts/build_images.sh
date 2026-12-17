#!/usr/bin/env bash
# 이미지 빌드 + kind 클러스터에 로드 (담당: 유일연)
# 태그 = git 커밋 해시(변경 사항이 있으면 -dirty-시각). 결과는 .image-tag 에 저장되고 deploy.sh가 읽는다.
# 'latest'·'dev' 같은 가변 태그로 배포하지 않는 이유: 실험 결과가 어떤 코드로 나온 것인지 추적할 수 있어야 한다.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
CLUSTER=t03
if git -C "$ROOT" rev-parse --short HEAD >/dev/null 2>&1; then
  TAG="$(git -C "$ROOT" rev-parse --short HEAD)"
  if [[ -n "$(git -C "$ROOT" status --porcelain -- services)" ]]; then TAG="$TAG-dirty-$(date +%m%d%H%M)"; fi
else
  TAG="nogit-$(date +%m%d%H%M)"
fi
for svc in order payment; do
  docker build -t "t03/$svc:$TAG" "$ROOT/services/$svc"
done
kind load docker-image "t03/order:$TAG" "t03/payment:$TAG" --name "$CLUSTER"
echo "$TAG" > "$ROOT/.image-tag"
echo "빌드·로드 완료: 태그 $TAG  (다음: ./scripts/deploy.sh off|on)"
