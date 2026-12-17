# runner_prom.py —— 실제 Prometheus 지표로 복원력을 판정하는 러너
# 장양의 클러스터(kind + Istio + Prometheus)에서 실행합니다.
# 사용법: python runner_prom.py <T0_unix> <회차명> [a|b]
#   예: python runner_prom.py 1765700000 A-off-1 a
#
# 판정 로직은 runner_v1.py 와 동일합니다. 데이터 출처만 JSON → Prometheus 입니다.

import json
import math
import os
import statistics
import subprocess
import sys

import requests

# ===== 설정 =====
PROM_URL = os.environ.get("PROM_URL", "http://localhost:30090")
STEP = "5s"
WINDOW = 300          # T0 ~ T0+300s (규약 5절)
INJECT_AT = 60        # T0+60s 장애 주입 (규약 5절)
BASE_FROM, BASE_TO = 30, 60   # 기준선 구간 (규약 6절: 중앙값)
AUTO_FAULT = os.environ.get("AUTO_FAULT", "0") == "1"   # 1이면 kubectl 자동 실행

# 규약 6절의 PromQL 그대로
QUERY_ERR = (
    'sum(rate(istio_requests_total{source_workload="istio-ingressgateway",'
    'destination_service_name="order",response_code!~"2.."}[15s]))'
    ' / '
    'sum(rate(istio_requests_total{source_workload="istio-ingressgateway",'
    'destination_service_name="order"}[15s]))'
)
QUERY_P95 = (
    'histogram_quantile(0.95, sum by (le) (rate('
    'istio_request_duration_milliseconds_bucket{'
    'source_workload="istio-ingressgateway",destination_service_name="order"}[15s])))'
)

# 판정 파라미터 (runner_v1.py 와 동일)
ABORT_ERR = 30.0
ABORT_STREAK = 12
OK_ERR = 1.0
OK_P95_FACTOR = 1.2
OK_STREAK = 6

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RESULTS = os.path.join(ROOT, "results")
CHAOS = {
    "a": "chaos/scenario-a-pod-kill.yaml",
    "b": "chaos/scenario-b-delay.yaml",
}


def log(msg):
    print(msg, flush=True)


# 【교체①】실제 구현: Prometheus query_range 로 구간 전체 지표 조회
def fetch_range(query, start, end):
    r = requests.get(
        f"{PROM_URL}/api/v1/query_range",
        params={"query": query, "start": start, "end": end, "step": STEP},
        timeout=30,
    )
    r.raise_for_status()
    body = r.json()
    if body.get("status") != "success":
        raise RuntimeError(f"Prometheus 응답 오류: {body.get('error', body)}")
    result = body.get("data", {}).get("result", [])
    if not result:
        raise RuntimeError("PromQL 결과가 비어 있습니다. 먼저 쿼리가 나오는지 확인하세요.")
    values = result[0].get("values", [])
    if not values:
        raise RuntimeError("시계열 값이 없습니다.")

    # NaN / +Inf 는 버리고 유효한 숫자만 유지
    out = {}
    for ts, val in values:
        try:
            v = float(val)
        except (ValueError, TypeError):
            continue
        if math.isfinite(v):
            out[int(ts)] = v
    if not out:
        raise RuntimeError("유효한 숫자 값이 하나도 없습니다.")
    return out


def load_metrics(t0):
    """오류율과 p95 를 같은 시간축으로 맞춰 [t, err(%), p95(ms)] 로 반환."""
    err = fetch_range(QUERY_ERR, t0, t0 + WINDOW)
    p95 = fetch_range(QUERY_P95, t0, t0 + WINDOW)
    common = sorted(set(err) & set(p95))
    if not common:
        raise RuntimeError("오류율/p95 시계열의 시간축이 겹치지 않습니다.")
    return [[ts - t0, err[ts] * 100.0, p95[ts]] for ts in common]


def baseline_of(samples):
    """규약 6절: T0+30s~T0+60s 구간 p95 의 중앙값."""
    vals = [p95 for t, _, p95 in samples if BASE_FROM <= t < BASE_TO]
    if len(vals) < 3:
        raise RuntimeError(
            f"기준선 구간({BASE_FROM}~{BASE_TO}s) 데이터가 {len(vals)}개뿐입니다."
        )
    return statistics.median(vals)


# 【교체②】실제 구현: kubectl 로 장애 주입 / 해제
def _kubectl(action, relpath):
    full = os.path.join(ROOT, relpath)
    cmd = ["kubectl", action, "-f", full]
    log(f"[명령] {' '.join(cmd)}")
    if not AUTO_FAULT:
        log("  → AUTO_FAULT=0 이므로 실제 실행 안 함 (수동 실행 필요)")
        return
    try:
        subprocess.run(cmd, check=True, timeout=30)
        log("  → 실행 완료")
    except Exception as e:
        log(f"  → kubectl 실패: {e}")


def read_deploy_info():
    """규약 6절: 리포트에 t03-deploy-info 를 함께 기록."""
    try:
        out = subprocess.check_output(
            ["kubectl", "-n", "shop", "get", "cm", "t03-deploy-info",
             "-o", "jsonpath={.data}"],
            timeout=10, text=True,
        )
        return out if out.strip() else "t03-deploy-info 값이 비어 있음"
    except Exception:
        return "확인 불가 (kubectl 미사용 또는 ConfigMap 없음)"


def main():
    if len(sys.argv) < 3:
        log("사용법: python runner_prom.py <T0_unix> <회차명> [a|b]")
        log("예: python runner_prom.py 1765700000 A-off-1 a")
        sys.exit(2)

    t0 = int(sys.argv[1])
    round_name = sys.argv[2]
    scenario = sys.argv[3] if len(sys.argv) > 3 else "a"
    chaos_path = CHAOS.get(scenario)
    if not chaos_path:
        log(f"시나리오는 a 또는 b 만 가능합니다. 받은 값: {scenario}")
        sys.exit(2)

    log(f"=== {round_name} | 시나리오 {scenario.upper()} ===")
    log(f"Prometheus: {PROM_URL}")

    samples = load_metrics(t0)
    baseline = baseline_of(samples)
    log(f"데이터 포인트: {len(samples)}개")
    log(f"기준선 p95 (중앙값): {baseline:.1f} ms")

    injected = False
    inject_t = None
    ok_streak = 0
    abort_streak = 0
    max_err = 0
    max_p95 = 0
    mttr = None
    result = "미판정"

    for t, err, p95 in samples:
        max_err = max(max_err, err)
        max_p95 = max(max_p95, p95)

        if not injected and t >= INJECT_AT:
            log(f"[{t}s] 장애 주입 시점 (T0+{INJECT_AT}s)")
            _kubectl("apply", CHAOS[scenario])
            injected = True
            inject_t = INJECT_AT

        if not injected:
            continue

        # —— 중단 먼저 확인 (안전 우선) ——
        abort_streak = abort_streak + 1 if err > ABORT_ERR else 0
        if abort_streak >= ABORT_STREAK:
            log(f"[{t}s] 중단 조건 발생 (오류율 {err:.1f}%)")
            _kubectl("delete", CHAOS[scenario])
            result = "중단: 오류율 과다로 실험이 안전하게 중단됨"
            break

        # —— 그다음 복구 확인 ——
        ok_streak = ok_streak + 1 if (
            err <= OK_ERR and p95 <= baseline * OK_P95_FACTOR
        ) else 0
        if ok_streak >= OK_STREAK:
            mttr = t - inject_t
            result = "복구 판정 통과"
            log(f"[{t}s] 복구 판정 통과, MTTR {mttr}s")
            break

    report = {
        "run": round_name,
        "scenario": scenario.upper(),
        "source": "prometheus",
        "prom_url": PROM_URL,
        "t0_unix": t0,
        "inject_t_s": inject_t,
        "baseline_p95_ms": round(baseline, 2),
        "max_err_pct": round(max_err, 2),
        "max_p95_ms": round(max_p95, 2),
        "mttr_s": mttr,
        "result": result,
        "deploy_info": read_deploy_info(),
    }
    os.makedirs(RESULTS, exist_ok=True)
    out_path = os.path.join(RESULTS, f"{round_name}.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    log(f"\n리포트 저장: {out_path}")
    log(f"결론: {result}")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        log(f"[오류] {type(e).__name__}: {e}")
        log("장양에게 오류 원문과 Prometheus 쿼리 결과를 보내주세요.")
        sys.exit(1)
