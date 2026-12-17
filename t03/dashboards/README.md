# dashboards/ — 담당: 장양

Grafana(`http://localhost:30030`) 대시보드. 가져오기: `./dashboards/import.sh` → `http://localhost:30030/d/t03-resilience`

| 패널 | PromQL 기준 | 보는 것 |
|---|---|---|
| 오류율 · p95 응답 시간 | 규약 6절 **그대로** (실험 러너와 같은 값) | 복구 판정 (오류율 ≤ 1%, p95 ≤ 기준선 × 1.2) |
| 주문 응답 코드별 처리량 | 게이트웨이 → 주문, `reporter="source"` | 201 / 202(폴백) / 502 / 0 비율 |
| 주문→결제 호출 결과 | 주문 → 결제, `response_flags`별 | UT(타임아웃) · UH(서킷 오픈) · UF(연결 실패) · URX(재시도 소진) |
| 서킷 오픈 신호 | `response_flags="UH"` | 시나리오 B에서 서킷이 열렸는지 (규약 8절 12/4 확인 항목) |
| 트래픽 받는 결제 파드 수 | 결제 사이드카, 파드별 | OFF 1 / ON 3, 종료·제외 시 감소 |
| 결제 응답 시간 p95 | 주문 사이드카 기준 | ON에서 타임아웃 1초로 잘리는지 |

- 추가 설치 없음: Istio 기본 지표(`istio_requests_total`)의 `response_flags` 레이블로 서킷 상태를 본다 (Envoy 내부 통계를 따로 수집할 필요 없음).
- 데이터 소스는 변수(`DS`)로 고르므로 Grafana의 Prometheus 데이터 소스 이름이 달라도 동작한다.
