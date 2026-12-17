#!/usr/bin/env bash
# Team 03 실험 플랫폼 일괄 설치 (담당: 유일연)
#   kind 클러스터(1+3) → Istio → Prometheus(5초 수집)·Grafana → Chaos Mesh → shop 네임스페이스
# 여러 번 실행해도 안전하다 (이미 있는 것은 건너뛰거나 갱신).
set -euo pipefail

ISTIO_VERSION="${ISTIO_VERSION:-1.31.4}"
CHAOS_MESH_VERSION="${CHAOS_MESH_VERSION:-2.8.9}"
CLUSTER=t03
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TOOLS="$ROOT/.tools"

say() { printf '\n\033[1;36m== %s\033[0m\n' "$*"; }
need() { command -v "$1" >/dev/null 2>&1 || { echo "필요한 도구가 없습니다: $1 (README의 준비 단계 참고)"; exit 1; }; }
for t in docker kind kubectl helm curl python3; do need "$t"; done
docker info >/dev/null 2>&1 || { echo "Docker가 실행 중이 아닙니다."; exit 1; }

say "1/5 kind 클러스터 ($CLUSTER: control-plane 1 + worker 3)"
if kind get clusters 2>/dev/null | grep -qx "$CLUSTER"; then
  echo "이미 있음 — 건너뜀"
else
  kind create cluster --config "$ROOT/cluster/kind-config.yaml"
fi
kubectl config use-context "kind-$CLUSTER" >/dev/null
kubectl get nodes -o wide

say "2/5 Istio $ISTIO_VERSION"
ISTIO_DIR="$TOOLS/istio-$ISTIO_VERSION"
if [[ ! -x "$ISTIO_DIR/bin/istioctl" ]]; then
  mkdir -p "$TOOLS"
  (cd "$TOOLS" && curl -sL https://istio.io/downloadIstio | ISTIO_VERSION="$ISTIO_VERSION" sh -)
fi
ISTIOCTL="$ISTIO_DIR/bin/istioctl"
# holdApplicationUntilProxyStarts: 사이드카가 준비되기 전에 앱이 먼저 떠서 DB·결제 연결에 실패하는 것을 막는다.
"$ISTIOCTL" install -y --set profile=default \
  --set meshConfig.defaultConfig.holdApplicationUntilProxyStarts=true
# 인그레스 게이트웨이를 NodePort 30080으로 고정 → kind 포트 매핑으로 localhost:30080
kubectl -n istio-system patch svc istio-ingressgateway --type merge \
  -p '{"spec":{"type":"NodePort"}}' >/dev/null
kubectl -n istio-system patch svc istio-ingressgateway \
  -p '{"spec":{"ports":[{"port":80,"nodePort":30080}]}}' >/dev/null

say "3/5 Prometheus (수집 주기 5초) · Grafana"
python3 "$ROOT/cluster/patch_prometheus.py" "$ISTIO_DIR/samples/addons/prometheus.yaml" > "$TOOLS/prometheus-5s.yaml"
kubectl apply -f "$TOOLS/prometheus-5s.yaml" >/dev/null
kubectl apply -f "$ISTIO_DIR/samples/addons/grafana.yaml" >/dev/null
kubectl -n istio-system patch svc prometheus --type merge -p '{"spec":{"type":"NodePort"}}' >/dev/null
kubectl -n istio-system patch svc prometheus -p '{"spec":{"ports":[{"port":9090,"nodePort":30090}]}}' >/dev/null
kubectl -n istio-system patch svc grafana --type merge -p '{"spec":{"type":"NodePort"}}' >/dev/null
kubectl -n istio-system patch svc grafana -p '{"spec":{"ports":[{"port":3000,"nodePort":30030}]}}' >/dev/null

say "4/5 Chaos Mesh $CHAOS_MESH_VERSION (kind = containerd 런타임)"
helm repo add chaos-mesh https://charts.chaos-mesh.org >/dev/null 2>&1 || true
helm repo update chaos-mesh >/dev/null
# kind 노드는 containerd를 쓴다. 런타임·소켓을 지정하지 않으면 NetworkChaos 등이 주입되지 않는다.
helm upgrade --install chaos-mesh chaos-mesh/chaos-mesh -n chaos-mesh --create-namespace \
  --version "$CHAOS_MESH_VERSION" \
  --set chaosDaemon.runtime=containerd \
  --set chaosDaemon.socketPath=/run/containerd/containerd.sock \
  --set dashboard.securityMode=false \
  --wait --timeout 10m

say "5/5 shop 네임스페이스 (istio-injection=enabled)"
kubectl apply -f "$ROOT/k8s/base/namespace.yaml"

say "설치 확인"
for d in istiod istio-ingressgateway prometheus grafana; do
  kubectl -n istio-system rollout status deploy/"$d" --timeout=300s
done
kubectl -n chaos-mesh get pods
cat <<EOF

완료. 다음 단계:
  ./scripts/build_images.sh        # 이미지 빌드 + kind에 로드
  ./scripts/deploy.sh off          # 또는 on
  ./scripts/smoke.sh               # 동작 확인
접속:  주문 API http://localhost:30080   Prometheus http://localhost:30090   Grafana http://localhost:30030
EOF
