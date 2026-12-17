// Team 03 부하 시나리오 (담당: 유일연)
//
// 고정 도착률(open model): 서버가 느려져도 초당 RATE건을 그대로 보낸다.
// 가상 사용자 방식(closed model)은 응답이 느려지면 k6도 덜 보내서 장애 중 부하가 줄고,
// 오류율이 실제보다 좋아 보인다 → OFF/ON을 같은 부하로 비교할 수 없다.
//
// 실행 예:
//   k6 run load/order_load.js                                  # 기본: 50건/초, 5분
//   k6 run -e RATE=50 -e DURATION=5m -e SUMMARY=results/k6-A-off-1.json load/order_load.js
//   k6 run --out csv=results/k6-A-off-1.csv load/order_load.js   # 요청 단위 기록(교차 검증용)
//
// 환경 변수: BASE_URL(기본 http://localhost:30080), RATE(초당 요청 수), DURATION, REQ_TIMEOUT, SUMMARY
import http from 'k6/http';
import { check } from 'k6';
import { Counter } from 'k6/metrics';

const BASE_URL = __ENV.BASE_URL || 'http://localhost:30080';
const RATE = parseInt(__ENV.RATE || '50', 10);
const DURATION = __ENV.DURATION || '5m';
// 클라이언트 타임아웃 10초: 이보다 오래 걸리면 사용자가 포기한 것으로 보고 오류(status 0)로 센다.
const REQ_TIMEOUT = __ENV.REQ_TIMEOUT || '10s';

const byStatus = {
  paid: new Counter('orders_paid_201'),
  pending: new Counter('orders_pending_202'),
  failed: new Counter('orders_failed'),
};

export const options = {
  scenarios: {
    orders: {
      executor: 'constant-arrival-rate',
      rate: RATE,
      timeUnit: '1s',
      duration: DURATION,
      // 동시에 진행 중인 요청 수 = 도착률 × 응답 시간. 50건/초 × 10초(타임아웃) = 500
      preAllocatedVUs: Math.max(50, RATE * 2),
      maxVUs: Math.max(200, RATE * 12),
    },
  },
  summaryTrendStats: ['avg', 'p(50)', 'p(95)', 'p(99)', 'max'],
  // 장애를 일부러 일으키는 실험이므로 임계값으로 실행을 실패 처리하지 않는다.
  thresholds: {},
};

const body = JSON.stringify({ item: 'book', amount: 12000 });
const params = {
  headers: { 'Content-Type': 'application/json' },
  timeout: REQ_TIMEOUT,
  tags: { name: 'POST /orders' },
};

export default function () {
  const res = http.post(`${BASE_URL}/orders`, body, params);
  if (res.status === 201) byStatus.paid.add(1);
  else if (res.status === 202) byStatus.pending.add(1);
  else byStatus.failed.add(1);           // 5xx, 그리고 타임아웃·연결 끊김(status 0)
  check(res, { 'success (2xx)': (r) => r.status >= 200 && r.status < 300 });
}

export function handleSummary(data) {
  const m = data.metrics;
  const total = m.http_reqs ? m.http_reqs.values.count : 0;
  const failed = m.orders_failed ? m.orders_failed.values.count : 0;
  const d = m.http_req_duration ? m.http_req_duration.values : {};
  const line = [
    `requests=${total}`,
    `paid_201=${m.orders_paid_201 ? m.orders_paid_201.values.count : 0}`,
    `pending_202=${m.orders_pending_202 ? m.orders_pending_202.values.count : 0}`,
    `failed=${failed} (${total ? ((100 * failed) / total).toFixed(2) : 0}%)`,
    `p95=${d['p(95)'] !== undefined ? d['p(95)'].toFixed(0) : '-'}ms`,
    `dropped_iterations=${m.dropped_iterations ? m.dropped_iterations.values.count : 0}`,
  ].join('  ');
  const out = { stdout: `\n[t03] ${line}\n` };
  out[__ENV.SUMMARY || 'k6-summary.json'] = JSON.stringify(data, null, 2);
  return out;
}
