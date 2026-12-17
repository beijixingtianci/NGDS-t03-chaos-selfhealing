# local-envoy — 클러스터 없이 서킷브레이커·폴백 재현 (장양)

Istio 사이드카는 Envoy이므로, `payment-traffic.yaml`(VirtualService·DestinationRule)을 Envoy 설정으로 같은 의미로 옮겨
**실제 주문·결제 코드**로 시나리오 B(결제 응답 2초 지연, 60초)를 재현한다.

```
k6 대신 고정 도착률 50건/초 → 주문(실제 코드, FALLBACK) → Envoy(타임아웃·재시도·outlierDetection) → 지연 프록시 → 결제 ×3(실제 코드)
```

실행 (Envoy 바이너리: https://github.com/envoyproxy/envoy/releases 의 envoy-*-linux-x86_64)
```bash
pip install -r ../../services/requirements-dev.txt
ENVOY=./envoy python3 run.py off                 # OFF: 결제 1개, 재시도·타임아웃·서킷 없음, 폴백 꺼짐
ENVOY=./envoy python3 run.py on                  # ON (현재 설정: 타임아웃 1s, baseEjectionTime 10s)
ENVOY=./envoy TIMEOUT=0.5s BASE_EJ=10s python3 run.py on   # 파라미터 비교
```

한계: Istio 컨트롤 플레인·kube-proxy·probe·Chaos Mesh는 없다(데이터 플레인 동작만 확인). 각 설정 1회 측정.

## 기말 반복 실험 (팀 규약 5·6절 타임라인)

| 파일 | 용도 |
|---|---|
| `run_final.py` | 1회 실험. `SCEN=A\|B MODE=on\|off RUN=1 [RECONCILE=on] ENVOY=... python3 run_final.py` (300초) |
| `run_all.sh` | A/B × OFF/ON × 3회 = 12회 (약 1시간) |
| `run_rec.sh` | 자동 재결제 켠 ON: B 3회 + A 1회 |
| `aggregate.py` | `results/*.json` → `results/summary.md` (평균·최소~최대) |

A는 결제 프로세스 1개를 SIGKILL 후 1초 뒤 재시작(초기화 5초) — Kubernetes 파드 재생성 흉내.
B는 delay_proxy로 결제 → 주문 응답만 2초 지연 (probe는 지연되지 않음 = `verify-delay.yaml`과 같은 조건).
