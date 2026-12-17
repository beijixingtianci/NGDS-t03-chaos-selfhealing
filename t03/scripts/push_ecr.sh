#!/usr/bin/env bash
# 현재 태그(.image-tag)의 이미지를 Amazon ECR에 올리고, 클러스터의 pull 시크릿을 갱신한다 (담당: 유일연)
# 필요: aws CLI 로그인 상태 (aws configure). 리전은 AWS_REGION (기본 ap-northeast-2, 서울).
# 저장소는 태그 불변(IMMUTABLE)으로 만든다: 같은 태그에 다른 이미지가 덮어써지는 일을 막는다.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
REGION="${AWS_REGION:-ap-northeast-2}"
TAG="$(cat "$ROOT/.image-tag" 2>/dev/null)" || { echo ".image-tag가 없습니다. 먼저 build_images.sh를 실행하세요."; exit 1; }
ACCOUNT="$(aws sts get-caller-identity --query Account --output text)"
REG="$ACCOUNT.dkr.ecr.$REGION.amazonaws.com"
aws ecr get-login-password --region "$REGION" | docker login --username AWS --password-stdin "$REG"
for svc in order payment; do
  repo="t03/$svc"
  aws ecr describe-repositories --region "$REGION" --repository-names "$repo" >/dev/null 2>&1 \
    || aws ecr create-repository --region "$REGION" --repository-name "$repo" --image-tag-mutability IMMUTABLE >/dev/null
  if aws ecr describe-images --region "$REGION" --repository-name "$repo" --image-ids imageTag="$TAG" >/dev/null 2>&1; then
    echo "$repo:$TAG 이미 있음 — 건너뜀"
  else
    docker tag "t03/$svc:$TAG" "$REG/$repo:$TAG"
    docker push "$REG/$repo:$TAG"
  fi
done
echo "$REG" > "$ROOT/.ecr-registry"
"$ROOT/scripts/ecr_secret.sh"
echo "ECR 업로드 완료. ECR 이미지로 배포: IMAGE_SOURCE=ecr ./scripts/deploy.sh off|on"
