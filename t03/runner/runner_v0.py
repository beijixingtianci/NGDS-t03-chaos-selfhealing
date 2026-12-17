# runner_v0.py —— 가짜 데이터로 전체 흐름 검증 (네트워크·시스템 미사용)
# "나중에 실제로 교체할 세 곳"은 【교체】로 표시

import json 
import time

# 【교체①】나중에 requests.get("http://prometheus:9090/api/v1/query", ...) 로 변경
def read_metrics(i):
    # 【교체①】나중에 여기를 requests.get(PROM_URL).json() 로 변경
    with open("metrics_fake.json", encoding="utf-8") as f:
        data = json.load(f)
    t, err, p95 = data[i]
    return t, err, p95

# 【교체②】나중에 Chaos Mesh 호출로 변경 (kubectl apply -f podchaos.yaml)
def inject_fault(t):
    print(f"[{t}s] 장애 주입: 결제 응답 2초 지연 (모의)")

# 【교체③】나중에 k6 실행으로 변경
def start_load(t):
    print(f"[{t}s] 부하 시작 (모의)")

# ---------- 메인 흐름: 이 부분은 나중에도 거의 변경 없음 ----------
ABORT_ERR = 30.0       # 오류율 >30% 1분 지속 → 중단
OK_ERR = 1.0           # 복구 기준: 오류율 <=1%
OK_P95_FACTOR = 1.2    # 그리고 p95 <= 기준선 * 1.2
OK_STREAK = 6          # 연속 6회 샘플링 (5초 간격 = 30초)

samples = [read_metrics(i) for i in range(13)]
baseline = sum(s[2] for s in samples[:3]) / 3   # 기준선 = 처음 3회 p95 평균

start_load(samples[0][0])
injected = False
inject_t = None
streak = 0
max_err = 0
max_p95 = 0

for t, err, p95 in samples:
    max_err = max(max_err, err)
    max_p95 = max(max_p95, p95)
    if not injected and t >= 10:
        inject_fault(t)
        injected = True
        inject_t = t
    if injected:
        ok = (err <= OK_ERR and p95 <= baseline * OK_P95_FACTOR)
        streak = streak + 1 if ok else 0
        if streak >= OK_STREAK:
            print(f"[{t}s] 복구 판정: 30초 연속 기준 충족")
            mttr = t - inject_t
            break

print("\n===== 복원력 리포트 (가짜 데이터 v0) =====")
print(f"기준선 p95: {baseline:.0f} ms")
print(f"최대 오류율: {max_err:.1f}%  |  최대 p95: {max_p95} ms")
print(f"장애 주입: {inject_t}s  |  MTTR: {mttr}s")
print("결론: 복구 판정 통과 (가짜 데이터로 알고리즘 검증)")
