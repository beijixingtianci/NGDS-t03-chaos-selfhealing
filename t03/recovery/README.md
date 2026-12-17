# recovery/ — 복구 메커니즘 (담당: 장양) · 규약 v1.0 대응

## 0. 기말 추가 (12/13)

### ① 결제 대기 주문 자동 재결제 — `services/order/reconciler.py` (신규)
폴백은 결제가 안 될 때 주문을 PAYMENT_PENDING(202)으로 「접수만」 한다. 지금까지는 그 주문을 다시 결제하는 곳이 없어
**장애가 끝나도 대기 주문이 영원히 남았다** (시나리오 B ON: 실험 끝 6,005건 대기, 중간발표 Q10의 한계).
재결제기(reconciler)가 결제가 돌아오면 대기 주문을 자동으로 다시 결제해 PAID로 바꾼다.

| 단계 | 내용 |
|---|---|
| 문지기(gate) | 실시간 주문의 결제가 다시 성공하고, 마지막 실패 뒤 5초 동안 실패가 없을 때만 시작. **장애 중에는 재결제 요청 0건** |
| 선점(claim) | PostgreSQL `FOR UPDATE SKIP LOCKED` → 주문 파드 2개가 같은 주문을 동시에 잡지 않음. 잡은 파드가 죽으면 30초 뒤 다른 파드가 다시 잡음 |
| 시험 1건 → 나머지 | 첫 건이 실패하면 전부 되돌리고 중단(2중 안전장치). 성공하면 동시 5건씩 결제 |
| 이중 결제 방지 | `Idempotency-Key: <order_id>` 헤더. 지금 결제 서비스는 상태가 없어 쓰지 않지만 실제 PG사는 같은 키 중복 결제를 막음 |

- 켜기: `RECONCILE_ENABLED=true` (ON 오버레이 `order-fallback.yaml`에 추가). **기본 false → OFF는 그대로.**
- 확인: `GET /stats/orders` → 상태별 주문 수 + 재결제 통계.
- DB: 기존 `orders` 테이블에 `attempts`, `claimed_at` 열을 `ADD COLUMN IF NOT EXISTS`로 추가 (기존 데이터 그대로).
- 테스트: `services/tests/test_reconciler.py` 9개 (전체 28개 통과). PostgreSQL 16 실제 DB로 선점 중복 없음·TTL 재선점·스키마 이전 확인.
- **주문 서비스 코드(유일연 담당)를 건드렸다**: `app.py`에 재결제기 연결 4곳(import·lifespan·observe 1줄·`/stats/orders`). 기존 동작·기존 테스트 19개는 그대로. 리뷰 부탁.

**문지기를 넣은 이유 (실험으로 찾은 문제)**: 첫 구현은 장애 중에도 2초마다 시험 결제 1건을 보냈다. 그 1초 타임아웃이
Envoy의 파드 제외를 다시 일으켜(제외 시간 10·20·30…초로 증가) 서킷이 장애 후 52초나 더 열려 있었다 →
시나리오 B MTTR 93초 → **135초로 악화**. 「실시간 주문이 곧 건강 검사」로 바꾼 뒤 93초로 돌아왔다.

### ② 반복 실험 (팀 규약 5·6절 그대로, 로컬 Envoy 1.36 + 팀 실제 주문·결제 코드) — `local-envoy/run_final.py`
결과 전체: `local-envoy/results/summary.md`. 값 = 3회 평균.

| | A OFF | A ON | B OFF | B ON | B ON + 재결제 |
|---|---|---|---|---|---|
| MTTR | 22초 | **1초** | 137초 | **93초** | **93초** |
| 오류율 최대 | 41.8% | **0%** | 0% | 0% | 0% |
| 장애 중 p95 | 24ms | 25ms | 2027ms | **1003ms** | 1005ms |
| 0.5초 초과 주문 | 0% | 0% | 100% | **9.8%** | 9.8% |
| 서킷 오픈까지 | - | - | - | 2.3초 | 2.2초 |
| 실험 끝 결제 대기 남은 주문 | 0 | 0 | 0 | 6,005건 | **0건** (장애 후 98초에 0) |

- 재결제 중(장애 후 약 100초) 실시간 주문 p95 25 → 29ms (+15%). 복구 기준(기준선 × 1.2) 안이라 MTTR에 영향 없음.
- 다시 돌리기: `ENVOY=/path/envoy ./local-envoy/run_all.sh` (12회, 약 1시간) · `./local-envoy/run_rec.sh` (재결제 4회) → `python3 local-envoy/aggregate.py`

### ③ 남은 일
- 팀 클러스터(kind + Istio + Chaos Mesh)에서 `verify_on.sh` + 러너 3회 — 로컬 결과와 비교.
- 클러스터 확인 항목 추가: 주문 파드 2개에서 재결제 중복 없음 (`/stats/orders`의 PAID 합 = 주문 수).


## 1. 내 파일과 이번 변경

| 파일 | 상태 | 변경 |
|---|---|---|
| `k8s/overlays/on/payment-replicas.yaml` | 수정 | **`nodeTaintsPolicy: Honor` 추가** (아래 ①) |
| `k8s/overlays/on/payment-traffic.yaml` | 수정 | **`baseEjectionTime` 15s → 10s** (로컬 Envoy 실험 근거), `minHealthPercent: 0` 명시 (아래 ②) |
| `k8s/overlays/on/order-fallback.yaml` | 변경 없음 | — |
| `dashboards/t03-resilience.json`, `import.sh` | 신규 | 복원력 대시보드 9패널 |
| `recovery/verify_on.sh`, `verify-delay.yaml` | 신규 | 12/4 넘김 항목(폴백 202 · 서킷 오픈) 자동 확인 |

OFF 정의(`k8s/base`), 다른 사람 담당 파일은 건드리지 않았다. OFF/ON 리소스 이름 집합도 그대로다.

### ① 결제 분산 배치의 교착 (payment-replicas)
`DoNotSchedule` + 기본 `nodeTaintsPolicy: Ignore` 조합이면 taint가 있는 control-plane도 분산 도메인으로 계산된다(파드 0개 → 전역 최솟값 0). 평소 3개는 워커마다 하나씩 들어가지만 **`RESTART=1 ./scripts/deploy.sh on`의 롤링 업데이트에서 4번째 surge 파드가 Pending → 롤아웃이 멈춘다.** `Honor`로 control-plane을 계산에서 뺐다.

### ② 서킷이 시나리오 B에서 열리는가 (규약 D2)
Envoy 기본 모드(`split_external_local_origin_errors=false`)는 타임아웃·리셋·연결 실패를 5xx와 같은 카운터로 센다. **로컬 Envoy 1.36으로 실제 주문·결제 코드를 돌려 확인했다**: 지연 시작 약 1초 뒤 504 UT → 3개 모두 제외 → 503 UH → 폴백 202, 장애 내내 오류율 0%. 상세·파라미터 비교는 `RESULTS-local-envoy.md`.

## 2. 팀에 확인 요청 (내 담당 밖이라 고치지 않음)

**⚠️ 시나리오 B의 지연이 probe까지 지연시킬 수 있음 — 유흠·유일연**
- NetworkChaos를 `target` 없이 쓰면 결제 파드에서 나가는 **모든** 트래픽이 2초 지연되고, kubelet probe 응답도 포함된다(Istio가 probe를 사이드카 15020으로 바꿔도 같음).
- probe `timeoutSeconds` 기본값은 1초 → ON에서만 readiness·liveness가 실패한다. readiness 실패로 결제 파드가 모두 빠지고, liveness는 15초 뒤 컨테이너를 재시작한다. 재시작해도 지연은 계속되므로 재시작이 반복되고, CrashLoopBackOff에 빠질 수 있다.
- 결과: ON의 시나리오 B가 「서킷브레이커 효과」가 아니라 「probe가 파드를 빼고 죽인 효과」로 측정되고, 장애가 끝난 뒤에도 백오프 때문에 복구가 늦어질 수 있다.
- 제안 (둘 중 하나, 또는 둘 다)
  1. **유흠** `chaos/scenario-b-delay.yaml`에 `direction: to` + `target: {selector: {app: order}}` → 주문으로 가는 응답만 지연 (현실적인 「의존 서비스 지연」, probe 영향 없음). `recovery/verify-delay.yaml`이 이 방식이다.
  2. **유일연** `payment-probes.yaml`에 `timeoutSeconds: 3` (지연 2초보다 길게).

**참고 — 유흠**: 규약 6절 PromQL은 `reporter` 조건이 없어 게이트웨이(source)와 주문 사이드카(destination)가 같은 요청을 두 번 센다. 비율(오류율)·p95는 거의 같지만, 건수를 셀 때는 `reporter="source"`를 권장한다. 대시보드의 오류율·p95 패널은 러너와 숫자가 같도록 규약 PromQL을 그대로 썼다.

**시나리오 B 성공 기준 — 전원**: OFF도 오류율이 0%라(2초 지연은 타임아웃보다 짧음) 「B 오류율 개선」은 보일 수 없다. B는 p95·느린 주문 비율로 증명하자고 제안 (`RESULTS-local-envoy.md`).

**타임아웃 0.5초 — 전원**: 장애 중 p95 1006 → 504ms. 규약 4절 값 변경이라 클러스터 기준선 확인 후 합의.

## 3. 검증 방법 (클러스터에서)

```bash
./dashboards/import.sh          # 대시보드 → http://localhost:30030/d/t03-resilience
./recovery/verify_on.sh off     # 비교용: 502가 나와야 정상, 202는 0
./recovery/verify_on.sh on      # PASS 4개: 202 · UT · UH · 오류율 ≤ 1%
```

ON에서 `UT`는 있는데 `UH`가 0이면 서킷이 안 열린 것 → `consecutive5xxErrors`를 3으로 낮추거나 `interval`을 2s로 줄여 다시 확인.

## 4. 검증 상태

- ✅ OFF/ON 렌더링 + 스키마 검증 (Kubernetes 1.34 + Istio · Chaos Mesh CRD)
- ✅ 대시보드 PromQL 7개 문법 검사 (promtool), JSON 구조 확인
- ✅ 결제 3개 복제 · probe의 「파드 종료 시 무중단」 효과는 별도 단일 노드 클러스터에서 실측 (OFF: 1개 종료 시 오류율 최대 100%·약 3초 / ON: 3개 중 2개 종료에도 실패 0건, 3회 반복)
- ✅ 타임아웃 · 서킷 오픈 · 폴백: 로컬 Envoy 1.36 + 실제 주문·결제 코드로 시나리오 B 재현 (`local-envoy/`, OFF 1회 + ON 5개 설정)
- ✅ 기말: 규약 타임라인 반복 실험 A/B × OFF/ON × 3회 + 자동 재결제 4회 (로컬 Envoy, 위 0절)
- ✅ 기말: 자동 재결제 단위 테스트 9개 + PostgreSQL 16 실제 DB 확인
- ⏳ Istio 컨트롤 플레인·probe·Chaos Mesh까지 포함한 확인은 kind에서 `verify_on.sh`
