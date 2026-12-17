# runner_v1.py —— 「중단 조건」안전 장치 추가
# 【교체①】【교체②】【교체③】은 나중에 실제 컴포넌트로 교체할 부분

import json
import os

# ===== 설정: 데이터셋 전환 =====
# "metrics_fake.json"  = 장애 후 자기 치유 (복구 판정 테스트)
# "metrics_abort.json" = 장애 후 오류율 급등 (중단 조건 테스트)
DATA_FILE = "metrics_fake.json"

# 【교체①】나중에 Prometheus query_range로 변경하여 구간 전체 지표 조회
def load_metrics():
    with open(DATA_FILE, encoding="utf-8") as f:
        return json.load(f)

# 【교체②】나중에 kubectl apply -f podchaos.yaml 로 변경
def inject_fault(t):
    print(f"[{t}s] 장애 주입: 결제 응답 2초 지연 (모의)")

# 【교체②】중단 시 장애 즉시 해제 — 나중에 kubectl delete -f podchaos.yaml 로 변경
def stop_fault(t):
    print(f"[{t}s] !! 중단 조건 발생, 장애 자동 해제 (모의)")

# 【교체③】나중에 k6 실행으로 변경
def start_load(t):
    print(f"[{t}s] 부하 시작 (모의)")

# ===== 판정 파라미터 (제안서와 동일) =====
ABORT_ERR = 30.0       # 오류율 > 30%
ABORT_STREAK = 12      # 연속 12회 × 5초 = 60초 → 중단
OK_ERR = 1.0           # 복구: 오류율 <= 1%
OK_P95_FACTOR = 1.2    # 그리고 p95 <= 기준선 × 1.2
OK_STREAK = 6          # 연속 6회 × 5초 = 30초 → 복구 판정

samples = load_metrics()
baseline = sum(s[2] for s in samples[:3]) / 3   # 기준선 = 주입 전 3회 p95 평균

start_load(samples[0][0])

injected = False
inject_t = None
ok_streak = 0
abort_streak = 0
max_err = 0
max_p95 = 0
mttr = None
result = "미판정"      # 안전장치: 변수 미정의 상태로 출력되는 것 방지

for t, err, p95 in samples:
    max_err = max(max_err, err)
    max_p95 = max(max_p95, p95)

    if not injected and t >= 10:
        inject_fault(t)
        injected = True
        inject_t = t

    if not injected:
        continue

    # —— 중단 먼저 확인 (안전 우선) ——
    abort_streak = abort_streak + 1 if err > ABORT_ERR else 0
    if abort_streak >= ABORT_STREAK:
        stop_fault(t)
        result = "중단: 오류율 과다로 실험이 안전하게 중단됨"
        break

    # —— 그다음 복구 확인 ——
    ok_streak = ok_streak + 1 if (err <= OK_ERR and p95 <= baseline * OK_P95_FACTOR) else 0
    if ok_streak >= OK_STREAK:
        mttr = t - inject_t
        result = "복구 판정 통과"
        break

print("\n===== 복원력 리포트 (mock v1) =====")
print(f"데이터셋: {DATA_FILE}")
print(f"기준선 p95 : {baseline:.0f} ms")
print(f"최대 오류율 : {max_err:.1f}%   |   최대 p95 : {max_p95} ms")
print(f"장애 주입   : {inject_t}s")
if mttr is not None:
    print(f"MTTR       : {mttr}s")
print(f"결론       : {result}")

# ===== 복원력 리포트 저장 (results/) =====
report = {
    "dataset": DATA_FILE,
    "baseline_p95_ms": baseline,
    "max_err_pct": max_err,
    "max_p95_ms": max_p95,
    "inject_t_s": inject_t,
    "mttr_s": mttr,
    "result": result,
    "deploy_info": "mock (실제 클러스터 미연결)"
}
name = DATA_FILE.replace("metrics_", "").replace(".json", "")
os.makedirs("../results", exist_ok=True)
with open(f"../results/mock-{name}.json", "w", encoding="utf-8") as f:
    json.dump(report, f, ensure_ascii=False, indent=2)
print(f"\n리포트 저장: ../results/mock-{name}.json")
