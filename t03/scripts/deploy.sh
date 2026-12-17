#!/usr/bin/env bash
# OFF/ON 구성 배포·전환 (담당: 유일연)
#   ./scripts/deploy.sh off|on            로컬(kind에 로드한) 이미지
#   IMAGE_SOURCE=ecr ./scripts/deploy.sh on   ECR 이미지
#   RESTART=1 ./scripts/deploy.sh off       같은 구성으로 파드만 새로 (반복 측정 사이)
# OFF와 ON은 같은 이름의 리소스 집합을 가지므로, 전환하면 이전 구성이 남지 않고 덮어써진다.
# 배포 정보는 shop/t03-deploy-info ConfigMap에 기록된다 → 실험 러너가 리포트에 함께 남긴다.
set -euo pipefail
MODE="${1:-}"; [[ "$MODE" == off || "$MODE" == on ]] || { echo "사용법: $0 off|on"; exit 1; }
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SRC="${IMAGE_SOURCE:-local}"
SETTLE="${SETTLE_SECONDS:-20}"
TAG="$(cat "$ROOT/.image-tag" 2>/dev/null)" || { echo ".image-tag가 없습니다. 먼저 build_images.sh를 실행하세요."; exit 1; }
REG=""
if [[ "$SRC" == ecr ]]; then REG="$(cat "$ROOT/.ecr-registry")/"; fi

kubectl config use-context kind-t03 >/dev/null
kubectl kustomize "$ROOT/k8s/overlays/$MODE" \
  | sed -e "s#image: t03/order:dev#image: ${REG}t03/order:${TAG}#" \
        -e "s#image: t03/payment:dev#image: ${REG}t03/payment:${TAG}#" \
  | kubectl apply -f -

kubectl -n shop create configmap t03-deploy-info \
  --from-literal=mode="$MODE" --from-literal=image_tag="$TAG" --from-literal=image_source="$SRC" \
  --from-literal=deployed_at="$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
  --dry-run=client -o yaml | kubectl apply -f - >/dev/null

# 반복 측정 사이에는 RESTART=1 로 같은 구성의 파드를 새로 띄워 이전 회차의 영향을 지운다.
if [[ "${RESTART:-0}" == 1 ]]; then kubectl -n shop rollout restart deploy/order deploy/payment; fi
for d in postgres order payment; do kubectl -n shop rollout status deploy/"$d" --timeout=300s; done
# 이전 구성의 파드가 완전히 사라질 때까지 대기 (ON→OFF 전환 시 3개 → 1개)
want="$(kubectl -n shop get deploy payment -o jsonpath='{.spec.replicas}')"
for _ in $(seq 1 60); do
  have="$(kubectl -n shop get pods -l app=payment --no-headers 2>/dev/null | wc -l | tr -d ' ')"
  [[ "$have" == "$want" ]] && break; sleep 2
done
echo "Envoy 설정 전파 대기 ${SETTLE}s ..."; sleep "$SETTLE"
echo; echo "배포 완료: mode=$MODE tag=$TAG source=$SRC"
kubectl -n shop get pods -o wide
