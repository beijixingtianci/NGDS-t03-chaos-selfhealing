# Team 03 · Chaos Engineering 기반 자가 치유 마이크로서비스 플랫폼

[中文版 README](README_CN.md)

차세대분산시스템 3팀 텀프로젝트 (2026학년도 2학기). 

결제 서비스에 장애(파드 종료 / 응답 2초 지연)를 주입하고, 자동 복구 기능 OFF와 ON을 같은 부하에서 비교해 복원력을 **MTTR · 오류율 · p95** 로 정량화합니다.

## 1. 프로젝트 소개

마이크로서비스 기반 분산 시스템에서는 Pod 종료, 네트워크 지연과 같은 장애가 일상적으로 발생하며, 서비스 간 의존성 때문에 하나의 장애가 전체로 연쇄 확산될 수 있습니다. 많은 시스템은 장애에 사후적·수동적으로 대응하고, 이중화나 자동 복구 설정이 실제 장애 상황에서 의도대로 동작하는지 검증되지 않은 경우가 많습니다.

본 프로젝트는 **장애를 계획적으로 주입하는 카오스 엔지니어링(Chaos Engineering)** 으로 시스템의 자동 복구 능력을 검증하고, 그 복원력을 수치로 증명합니다. 실험 대상은 주문(`order`)·결제(`payment`) 2개 서비스로 구성된 간단한 주문 시스템이며, PostgreSQL은 장애 대상에서 제외합니다.

핵심(MVP) 범위는 다음 두 가지입니다.

- 동일 장애·동일 부하에서 복구 기능 **OFF / ON** 을 각 3회 이상 반복 측정
- **복구 기능 ON** 에서 시나리오 A는 오류율 최대치와 MTTR이, 시나리오 B는 p95와 오류율 최대치가 개선됨을 리포트로 증명

## 2. 팀원과 역할

| 이름 | 학번 | 역할 | 담당 내용 |
|---|---|---|---|
| **유일연** (팀장) | 202313536 | 인프라 · 배포 | kind 다중 노드 클러스터 구축, 주문·결제 서비스 개발·컨테이너화(ECR), Deployment/Service/Probe 구성, k6 부하 시나리오 |
| **유흠** | 202313537 | 실험 · 분석 | Chaos Mesh 시나리오(PodChaos·NetworkChaos), 실험 러너·중단 조건, Prometheus 지표 수집, MTTR 판정·복원력 리포트 |
| **장양** | 202313538 | 복구 메커니즘 | 다중 복제 분산 배치, Istio 타임아웃·재시도·서킷브레이커, 주문 서비스 폴백, Grafana 대시보드 |

상세 담당 경로는 [`팀_인터페이스_규약.md`](t03/팀_인터페이스_규약.md) 7절을 참고하세요.

## 3. 기술 스택

| 구분 | 사용 기술 |
|---|---|
| 클러스터 | Docker, kind v0.30.0 (Kubernetes 1.34), 1 control-plane + 3 worker |
| 서비스 메시 | Istio 1.31.4 (타임아웃·재시도·outlierDetection) |
| 장애 주입 | Chaos Mesh 2.8.9 (PodChaos, NetworkChaos) |
| 관측 | Prometheus (5초 수집), Grafana |
| 부하 | k6 v1.0.0 (초당 50건 고정 도착률) |
| 애플리케이션 | Python FastAPI, PostgreSQL (단일 인스턴스) |
| 클라우드(확장) | Amazon ECR, AWS EKS |

## 4. 실험 설계

**구성 비교** — OFF는 `k8s/base`, ON은 `k8s/overlays/on` 패치 4종입니다.

| 항목 | OFF | ON |
|---|---|---|
| 결제 복제 | 1 | 3 (워커마다 1개) |
| 결제 probe | 없음 | readiness + liveness |
| 주문→결제 재시도 | 0회 | 2회 (연결 실패·503만) |
| 주문→결제 타임아웃 | 없음 | 1초 |
| 서킷브레이커 | 없음 | outlierDetection |
| 주문 폴백 | `false` | `true` (202 PAYMENT_PENDING) |

**장애 시나리오**

- **A · PodChaos** (`chaos/scenario-a-pod-kill.yaml`): 결제 Pod 1개 종료 (`action: pod-kill`, `mode: one`). OFF는 1개뿐이라 전부 종료, ON은 2개가 남아 요청을 받아냅니다.
- **B · NetworkChaos** (`chaos/scenario-b-delay.yaml`): 결제 응답을 2초 지연 (`action: delay`, `target: order`, `duration: 120s`). `direction: to` + `target: order`라 probe에는 영향이 없습니다.

**타임라인** (k6 시작 = T0, 총 5분) — T0+30~60s 기준선, **T0+60s 장애 주입**, T0+300s 종료. 오류율 30% 초과가 1분 지속되면 장애를 즉시 해제합니다(안전 중단).

**지표 정의** — 성공은 2xx(201, 202), 오류는 그 외(5xx, `response_code="0"` 포함).

- 기준선 p95 = T0+30~60s 구간 p95의 중앙값
- 복구 시점 = 「오류율 ≤ 1% **그리고** p95 ≤ 기준선 × 1.2」가 30초 이상 연속 유지되기 **시작한** 시점
- MTTR = 복구 시점 − 장애 주입 시점 (미복구 시 값을 만들지 않고 「미복구」로 기록)

## 5. 문서

| 문서 | 내용 |
|---|---|
| [`팀_인터페이스_규약.md`](t03/팀_인터페이스_규약.md) | 이름·포트·API·OFF/ON 정의·실험 타임라인·지표·담당. **작업 전 필독** |
| [`기술_난점_및_결정.md`](t03/기술_난점_및_결정.md) | 인프라 설계 결정과 함정, 검증 상태 |
| 이 README | 프로젝트 개요와 로컬 실행 방법 |

## 6. 저장소 구조

```
cluster/        kind 설정(1+3 노드), setup.sh(플랫폼 일괄 설치), teardown.sh
services/       order · payment (FastAPI), 테스트
k8s/base/       공통 매니페스트 = 복구 기능 OFF
k8s/overlays/   off(=base), on(=base + 복구 기능 패치 4개)
scripts/        build_images · deploy · smoke · push_ecr · ecr_secret
load/           k6 부하 스크립트 (초당 50건 고정 도착률)
chaos/          장애 시나리오 2종 (scenario-a-pod-kill, scenario-b-delay)   ← 유흠
runner/         실험 러너, 중단 조건, MTTR 계산, Prometheus 조회            ← 유흠
results/        회차별 리포트, k6 요약·CSV                                ← 유흠
dashboards/     Grafana 대시보드 JSON                                      ← 장양
```

## 7. 실행 방법

Windows는 **WSL2(Ubuntu) + Docker Desktop** (Settings → Resources → WSL integration 켜기)에서 실행합니다. 아래 명령은 모두 WSL 터미널 기준입니다.

### 준비물

| 도구 | 버전 | 비고 |
|---|---|---|
| Docker | Desktop 최신 | **메모리 12GB 이상 할당** (Istio·Prometheus·Chaos Mesh + 노드 4개) |
| kind | v0.30.0 | |
| kubectl | 1.33 이상 | |
| helm | 3.x | Chaos Mesh 설치 |
| k6 | v1.0.0 이상 | 부하 생성 |
| python3, git, curl | | |
| aws CLI v2 | | ECR 사용 시에만 (`aws configure`) |

```bash
# kind
curl -Lo ./kind https://kind.sigs.k8s.io/dl/v0.30.0/kind-linux-amd64 && chmod +x kind && sudo mv kind /usr/local/bin/
# kubectl
curl -LO https://dl.k8s.io/release/v1.34.0/bin/linux/amd64/kubectl && chmod +x kubectl && sudo mv kubectl /usr/local/bin/
# helm
curl -fsSL https://raw.githubusercontent.com/helm/helm/main/scripts/get-helm-3 | bash
# k6
curl -sSL https://github.com/grafana/k6/releases/download/v1.0.0/k6-v1.0.0-linux-amd64.tar.gz | tar xz \
  && sudo mv k6-v1.0.0-linux-amd64/k6 /usr/local/bin/
```

### 실행 순서

```bash
./cluster/setup.sh            # ① 클러스터 + Istio + Prometheus(5초) + Grafana + Chaos Mesh  (첫 실행 10~15분)
./scripts/build_images.sh     # ② 이미지 빌드, kind에 로드 (태그 = git 커밋 해시)
./scripts/deploy.sh off       # ③ 복구 기능 OFF로 배포   (ON: ./scripts/deploy.sh on)
./scripts/smoke.sh            # ④ 주문 5건 → 201 확인, Prometheus 지표 확인
k6 run -e DURATION=1m load/order_load.js    # ⑤ 부하 시험 (기본 초당 50건)
```

반복 측정 사이: `RESTART=1 ./scripts/deploy.sh off` (같은 구성, 파드만 새로).

ECR 이미지로 배포(최종 실험·시연):

```bash
export AWS_REGION=ap-northeast-2
./scripts/push_ecr.sh                     # ECR 업로드 + pull 시크릿 생성
IMAGE_SOURCE=ecr ./scripts/deploy.sh on
./scripts/ecr_secret.sh                   # 토큰이 12시간이라 다음 날 실험 전 갱신
```

접속: 주문 API `http://localhost:30080` · Prometheus `http://localhost:30090` · Grafana `http://localhost:30030`

### 정상 동작 체크리스트

- [ ] `kubectl get nodes` → 4개 모두 `Ready`
- [ ] `kubectl -n shop get pods` → order·payment `READY 2/2` (앱 + 사이드카), postgres `1/1`
- [ ] `./scripts/deploy.sh on` 후 payment 파드 3개가 서로 다른 워커에
- [ ] `./scripts/smoke.sh` → `OK`
- [ ] Prometheus → Status → Configuration 에 `scrape_interval: 5s`
- [ ] `kubectl -n chaos-mesh get pods` → 모두 `Running`

### 로컬 테스트 (클러스터 없이)

```bash
cd services
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
pytest -q                       # 19개 테스트
```

### 문제 해결

| 증상 | 원인 · 해결 |
|---|---|
| `setup.sh`에서 포트 30080 사용 중 | 다른 프로그램이 포트 사용. 종료하거나 `./cluster/teardown.sh` 후 재실행 |
| 파드 `Pending` | Docker 메모리 부족. 할당량 증가 |
| `ImagePullBackOff` | `build_images.sh` 미실행 또는 클러스터 재생성 후 이미지 미로드 → 재실행 |
| ECR 사용 중 401 | ECR 토큰 만료 → `./scripts/ecr_secret.sh` |
| 파드가 `1/1` | 사이드카 미주입. `istio-injection=enabled` 확인 후 `RESTART=1 ./scripts/deploy.sh <mode>` |
| Prometheus 지표 없음 | 요청 직후 5~15초 소요. 계속 없으면 사이드카 확인 |
| `chaos-daemon` CrashLoopBackOff | containerd 소켓 경로 문제. `setup.sh`로 설치했는지 확인 |

## 8. 검증 상태

- 서비스 단위 테스트 **19개 통과**, k6 스크립트 로컬 실행(정상·결제 2초 지연·결제 중단 폴백 on/off)
- OFF/ON 매니페스트 렌더링 및 스키마 검증 (Kubernetes 1.34 + Istio CRD, 24개 리소스)
- 기말 실험: **12회 자동 실행 (시나리오 2 × 구성 2 × 3회), 12회 모두 복구 판정 통과, 미복구 0회, 실시간 중단 0회**
- kind 클러스터 위 동작은 실제 PC에서 확인 — 확인 목록은 `기술_난점_및_결정.md` 마지막 절

## 참고 문헌

- A. Basiri et al., "Chaos Engineering," *IEEE Software*, 33(3), 2016.
- V. Heorhiadi et al., "Gremlin: Systematic Resilience Testing of Microservices," *IEEE ICDCS*, 2016.
- Chaos Mesh https://chaos-mesh.org · Istio https://istio.io · kind https://kind.sigs.k8s.io · k6 https://k6.io
