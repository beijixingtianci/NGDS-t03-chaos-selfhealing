"""
기말용 반복 실험 — 팀 규약 5·6절 타임라인과 지표 정의 그대로 (로컬 Envoy + 팀 실제 주문·결제 코드)

usage: SCEN=A|B MODE=on|off RUN=1 ENVOY=/path/to/envoy python3 run_final.py
  T0 ~ T0+30s   워밍업 (지표 제외)
  T0+30 ~ +60s  기준선
  T0+60s        장애 주입
     A: 결제 Pod 1개 강제 종료(SIGKILL) → 1초 뒤 재시작, 앱 초기화 5초 (Kubernetes 재생성 흉내)
     B: 결제→주문 응답 2초 지연, 120초 (T0+60 ~ T0+180)
  T0+300s       종료
  RECONCILE=on (MODE=on일 때만) → 주문 서비스 자동 재결제 켬, 결과 이름 끝에 -rec
결과: results/<SCEN>-<MODE>[-rec]-<RUN>.json (요약) / .csv (요청 단위)
"""
import asyncio, collections, csv, json, os, signal, statistics, subprocess, sys, time
import httpx

HERE = os.path.dirname(os.path.abspath(__file__))
SVC = os.path.join(HERE, "../../services")
SCEN, MODE, RUN = os.getenv("SCEN", "B"), os.getenv("MODE", "on"), os.getenv("RUN", "1")
ENVOY = os.getenv("ENVOY", "envoy")
DUR, INJ, B_LEN, RATE = int(os.getenv("DUR", "300")), 60, 120, 50
N = 3 if MODE == "on" else 1
ET = "/tmp/et"; OUT = os.path.join(HERE, "results"); os.makedirs(ET, exist_ok=True); os.makedirs(OUT, exist_ok=True)
REC = MODE == "on" and os.getenv("RECONCILE", "off") == "on"
NAME = f"{SCEN}-{MODE}{'-rec' if REC else ''}-{RUN}"
for f in (f"{ET}/delay", f"{ET}/access-{MODE}.log"):
    if os.path.exists(f): os.remove(f)

procs = []
def start(cmd, env=None, log=None):
    p = subprocess.Popen(cmd, env={**os.environ, **(env or {})}, stdout=open(log or os.devnull, "w"), stderr=subprocess.STDOUT)
    procs.append(p); return p
def payment(i, startup="0"):
    return start([sys.executable, "-m", "uvicorn", "app:app", "--app-dir", f"{SVC}/payment", "--port", str(9001 + i), "--log-level", "warning"],
                 {"STARTUP_DELAY_SECONDS": startup, "PROCESSING_MS": "20"})

pays = [payment(i) for i in range(N)]
for i in range(N):
    start([sys.executable, "-I", os.path.join(HERE, "delay_proxy.py"), str(9101 + i), str(9001 + i)])
start([ENVOY, "-c", os.path.join(HERE, f"envoy-{MODE}.yaml"), "--log-level", "warn"], log=f"{ET}/envoy-{MODE}.log")
start([sys.executable, "-m", "uvicorn", "app:app", "--app-dir", f"{SVC}/order", "--port", "8080", "--log-level", "warning"],
      {"DATABASE_URL": "memory://", "PAYMENT_URL": "http://127.0.0.1:10000",
       "FALLBACK_ENABLED": "true" if MODE == "on" else "false", "PAYMENT_TIMEOUT_SECONDS": "30",
       "RECONCILE_ENABLED": "true" if REC else "false"})
time.sleep(5)

results = []  # (t_rel, code, latency_ms)
backlog = []  # (t_rel, 결제 대기+재결제 중 주문 수) — 1초마다 /stats/orders
async def one(c, t0):
    s = time.time()
    try:
        code = (await c.post("http://127.0.0.1:8080/orders", json={"item": "book", "amount": 12000}, timeout=10)).status_code
    except httpx.HTTPError:
        code = 0
    results.append((s - t0, code, (time.time() - s) * 1000))

async def watch(c, t0):
    while time.time() - t0 < DUR:
        try:
            st = (await c.get("http://127.0.0.1:8080/stats/orders", timeout=2)).json()["by_status"]
            backlog.append((time.time() - t0, st.get("PAYMENT_PENDING", 0) + st.get("RECONCILING", 0), st.get("PAID", 0)))
        except (httpx.HTTPError, ValueError, KeyError):
            pass
        await asyncio.sleep(1)

async def load():
    async with httpx.AsyncClient(limits=httpx.Limits(max_connections=1000, max_keepalive_connections=200)) as c:
        t0 = time.time(); tasks = []; k = 0; injected = ended = False
        watcher = asyncio.create_task(watch(c, t0))
        while (now := time.time() - t0) < DUR:
            if not injected and now >= INJ:
                injected = True
                if SCEN == "B":
                    open(f"{ET}/delay", "w").close()
                else:  # A: 결제 Pod 1개 강제 종료 → 1초 뒤 재시작(초기화 5초)
                    pays[0].kill()
                    asyncio.get_running_loop().call_later(1.0, lambda: pays.__setitem__(0, payment(0, startup="5")))
            if SCEN == "B" and not ended and now >= INJ + B_LEN:
                os.remove(f"{ET}/delay"); ended = True
            while k < now * RATE:
                tasks.append(asyncio.create_task(one(c, t0))); k += 1
            await asyncio.sleep(0.005)
        await asyncio.gather(*tasks)
        await watcher
        return t0

t0 = asyncio.run(load())
time.sleep(1)
for p in procs:
    try: p.send_signal(signal.SIGTERM)
    except Exception: pass
time.sleep(1)

# ---------- 지표 (팀 규약 6절)
results.sort()
def window(end):  # [end-15, end)
    w = [r for r in results if end - 15 <= r[0] < end]
    if not w: return None
    err = sum(1 for _, c, _ in w if not 200 <= c < 300) / len(w)
    lat = sorted(x for *_, x in w)
    return err, lat[max(0, int(len(lat) * 0.95) - 1)], collections.Counter(c for _, c, _ in w)
ends = list(range(45, DUR + 1))
W = {e: window(e) for e in ends}
base = statistics.median(W[e][1] for e in range(45, 61))
good = {e: (W[e] is not None and W[e][0] <= 0.01 and W[e][1] <= base * 1.2) for e in ends}
rec = None
for e in range(INJ + 1, DUR - 29):
    if all(good[x] for x in range(e, e + 31)):
        rec = e; break
fault_end = INJ + (B_LEN if SCEN == "B" else 60)
fault = [r for r in results if INJ <= r[0] < fault_end]
after = [r for r in results if INJ <= r[0] < DUR]
flags = collections.Counter()
for line in open(f"{ET}/access-{MODE}.log"):
    parts = line.split()
    if len(parts) >= 3 and INJ <= float(parts[0]) - t0 < DUR:
        flags[f"{parts[1]} {parts[2]}"] += 1
summary = {
    "name": NAME, "scenario": SCEN, "mode": MODE, "run": RUN, "payment_pods": N,
    "requests": len(results), "baseline_p95_ms": round(base, 1),
    "mttr_s": (rec - INJ) if rec is not None else None,
    "error_peak": round(max(W[e][0] for e in ends if e > INJ and W[e]), 4),
    "availability_after_inject": round(sum(1 for _, c, _ in after if 200 <= c < 300) / len(after), 5),
    "fault_p95_ms": round(sorted(x for *_, x in fault)[int(len(fault) * 0.95) - 1], 1),
    "fault_slow_share_500ms": round(sum(1 for r in fault if r[2] > 500) / len(fault), 4),
    "codes_after_inject": dict(collections.Counter(c for _, c, _ in after)),
    "envoy_flags_after_inject": dict(flags),
}
if SCEN == "B":
    pay_ok = next((e for e in range(fault_end + 15, DUR + 1) if W[e] and W[e][2].get(201, 0) >= 0.95 * sum(W[e][2].values())), None)
    summary["payment_201_back_s_after_fault"] = (pay_ok - 15 - fault_end) if pay_ok else None
    uh = [float(l.split()[0]) - t0 for l in open(f"{ET}/access-{MODE}.log") if len(l.split()) > 2 and l.split()[2] == "UH"]
    summary["circuit_open_s_after_inject"] = round(min(uh) - INJ, 2) if uh else None
if backlog:
    summary["backlog_peak"] = max(b for _, b, _ in backlog)
    summary["backlog_at_end"] = backlog[-1][1]
    fe = INJ + B_LEN if SCEN == "B" else INJ
    zero = next((t for t, b, _ in backlog if t > fe and b == 0), None)
    summary["backlog_zero_s_after_fault"] = round(zero - fe, 1) if zero is not None and summary["backlog_peak"] > 0 else None
    summary["backlog_series"] = [[round(t), b] for t, b, _ in backlog]
json.dump(summary, open(f"{OUT}/{NAME}.json", "w"), ensure_ascii=False, indent=1)
with open(f"{OUT}/{NAME}.csv", "w", newline="") as f:
    wr = csv.writer(f); wr.writerow(["t_s", "code", "latency_ms"])
    wr.writerows((round(t, 3), c, round(l, 1)) for t, c, l in results)
print(json.dumps(summary, ensure_ascii=False))
