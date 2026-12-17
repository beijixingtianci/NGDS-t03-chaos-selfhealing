"""기말 반복 실험 집계: results/*.json → 구성별 평균(최소~최대) 표 (summary.md, summary.json)"""
import glob, json, os, statistics

HERE = os.path.dirname(os.path.abspath(__file__))
rows = [json.load(open(f)) for f in sorted(glob.glob(os.path.join(HERE, "results", "[AB]-*-[0-9].json")))]
groups = {}
for r in rows:
    mode = r["mode"] + ("-rec" if "-rec-" in r["name"] else "")
    groups.setdefault((r["scenario"], mode), []).append(r)

def stat(vals, fmt="{:.1f}", none="미복구"):
    vals = [v for v in vals if v is not None]
    if not vals: return none
    m = statistics.mean(vals)
    return fmt.format(m) if min(vals) == max(vals) else f"{fmt.format(m)} ({fmt.format(min(vals))}~{fmt.format(max(vals))})"

metrics = [
    ("회차 수", lambda g: str(len(g))),
    ("MTTR (초)", lambda g: stat([r["mttr_s"] for r in g], "{:.0f}") + ("" if all(r["mttr_s"] is not None for r in g) else f" · 미복구 {sum(r['mttr_s'] is None for r in g)}회")),
    ("오류율 최대 (%)", lambda g: stat([r["error_peak"] * 100 for r in g])),
    ("주입 후 가용성 (%)", lambda g: stat([r["availability_after_inject"] * 100 for r in g], "{:.2f}")),
    ("장애 중 p95 (ms)", lambda g: stat([r["fault_p95_ms"] for r in g], "{:.0f}")),
    ("장애 중 0.5초 초과 주문 (%)", lambda g: stat([r["fault_slow_share_500ms"] * 100 for r in g])),
    ("기준선 p95 (ms)", lambda g: stat([r["baseline_p95_ms"] for r in g])),
]
extra_b = [
    ("서킷 오픈까지 (초)", lambda g: stat([r.get("circuit_open_s_after_inject") for r in g], none="- (서킷 없음)")),
    ("장애 후 실제 결제 회복 (초)", lambda g: stat([r.get("payment_201_back_s_after_fault") for r in g], "{:.0f}")),
]
def pending_end(g):  # 재결제가 없으면 202로 받은 주문이 끝까지 대기로 남는다
    return stat([r.get("backlog_at_end", r["codes_after_inject"].get("202", 0)) for r in g], "{:.0f}")
extra_rec = [
    ("결제 대기 주문 최대 (건)", lambda g: stat([r.get("backlog_peak", r["codes_after_inject"].get("202", 0)) for r in g], "{:.0f}")),
    ("실험 끝 결제 대기 남은 주문 (건)", pending_end),
    ("장애 후 대기 주문 0건까지 (초)", lambda g: "- (대기 없음)" if all(r.get("backlog_peak", r["codes_after_inject"].get("202", 0)) == 0 for r in g)
        else stat([r.get("backlog_zero_s_after_fault") for r in g], "{:.0f}", none="안 줄어듦 (끝까지 대기)")),
]
out = ["# 기말 반복 실험 결과 (로컬 Envoy 1.36 + 팀 실제 주문·결제 코드)", "",
       "팀 규약 5·6절 타임라인(300초, T0+60초 장애 주입)과 지표 정의를 그대로 적용. 값 = 3회 평균 (최소~최대).", ""]
for scen, title in (("A", "시나리오 A — 결제 Pod 1개 강제 종료"), ("B", "시나리오 B — 결제 응답 2초 지연 120초")):
    cols = [(k, lab) for k, lab in (("off", "OFF"), ("on", "ON"), ("on-rec", "ON + 자동 재결제")) if groups.get((scen, k))]
    if not cols: continue
    out += [f"## {title}", "", "| 지표 | " + " | ".join(l for _, l in cols) + " |", "| --- |" + " --- |" * len(cols)]
    for name, fn in metrics + (extra_b if scen == "B" else []) + extra_rec:
        out.append(f"| {name} | " + " | ".join(fn(groups[(scen, k)]) for k, _ in cols) + " |")
    out.append("")
open(os.path.join(HERE, "results", "summary.md"), "w").write("\n".join(out))
json.dump(rows, open(os.path.join(HERE, "results", "summary.json"), "w"), ensure_ascii=False, indent=1)
print("\n".join(out))
