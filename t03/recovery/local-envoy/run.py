"""시나리오 B 재현: 주문(실제 코드) → Envoy(장양 설정) → 지연 프록시 → 결제(실제 코드)
usage: python3 run.py on|off"""
import asyncio, os, signal, subprocess, sys, time, statistics, collections
MODE = sys.argv[1]; N = 3 if MODE == "on" else 1
SVC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../services"); ET = "/tmp/et"
DUR, INJ, INJ_LEN, RATE = int(os.getenv("DUR","180")), 20, 60, 50
BASE_EJ = os.getenv("BASE_EJ","10s")
os.makedirs(ET, exist_ok=True)
for f in (f"{ET}/delay", f"{ET}/access-{MODE}.log"):
    if os.path.exists(f): os.remove(f)
procs = []
def start(cmd, env=None, log=None):
    p = subprocess.Popen(cmd, env={**os.environ, **(env or {})}, stdout=open(log or os.devnull, "w"), stderr=subprocess.STDOUT)
    procs.append(p); return p
for i in range(N):
    start([sys.executable, "-m", "uvicorn", "app:app", "--app-dir", f"{SVC}/payment", "--port", str(9001+i), "--log-level", "warning"],
          {"STARTUP_DELAY_SECONDS": "0", "PROCESSING_MS": "20"})
    start([sys.executable, "-I", os.path.join(os.path.dirname(os.path.abspath(__file__)), "delay_proxy.py"), str(9101+i), str(9001+i)])
cfgf = os.path.join(os.path.dirname(os.path.abspath(__file__)), f"envoy-{MODE}.yaml")
if MODE == "on" and BASE_EJ != "10s":
    import yaml
    c = yaml.safe_load(open(cfgf)); c["static_resources"]["clusters"][0]["outlier_detection"]["base_ejection_time"] = BASE_EJ
    cfgf = f"{ET}/envoy-on-{BASE_EJ}.yaml"; yaml.safe_dump(c, open(cfgf, "w"))
if MODE == "on" and os.getenv("TIMEOUT"):
    import yaml
    c = yaml.safe_load(open(cfgf)); c["static_resources"]["listeners"][0]["filter_chains"][0]["filters"][0]["typed_config"]["route_config"]["virtual_hosts"][0]["routes"][0]["route"]["timeout"] = os.environ["TIMEOUT"]
    cfgf = f"{ET}/envoy-on-{BASE_EJ}-{os.environ['TIMEOUT']}.yaml"; yaml.safe_dump(c, open(cfgf, "w"))
start([os.getenv("ENVOY", "envoy"), "-c", cfgf, "--log-level", "warn"], log=f"{ET}/envoy-{MODE}.log")
start([sys.executable, "-m", "uvicorn", "app:app", "--app-dir", f"{SVC}/order", "--port", "8080", "--log-level", "warning"],
      {"DATABASE_URL": "memory://", "PAYMENT_URL": "http://127.0.0.1:10000",
       "FALLBACK_ENABLED": "true" if MODE == "on" else "false", "PAYMENT_TIMEOUT_SECONDS": "30"})
time.sleep(4)

import httpx
results = []  # (t_rel, code, latency_ms)
async def one(c, t0):
    s = time.time()
    try:
        r = await c.post("http://127.0.0.1:8080/orders", json={"item": "book", "amount": 12000}, timeout=10)
        code = r.status_code
    except httpx.HTTPError:
        code = 0
    results.append((s - t0, code, (time.time() - s) * 1000))
async def load():
    limits = httpx.Limits(max_connections=1000, max_keepalive_connections=200)
    async with httpx.AsyncClient(limits=limits) as c:
        t0 = time.time(); tasks = []; k = 0; injected = removed = False
        while (now := time.time() - t0) < DUR:
            if not injected and now >= INJ: open(f"{ET}/delay", "w").close(); injected = True
            if not removed and now >= INJ + INJ_LEN: os.remove(f"{ET}/delay"); removed = True
            while k < now * RATE:  # 고정 도착률 (open model)
                tasks.append(asyncio.create_task(one(c, t0))); k += 1
            await asyncio.sleep(0.005)
        await asyncio.gather(*tasks)
        return t0
t0 = asyncio.run(load())
time.sleep(1)
for p in procs: p.send_signal(signal.SIGTERM)
time.sleep(1)

# ---- 분석 (규약 6절 방식: 15초 창, 5초 간격)
flags = collections.defaultdict(collections.Counter)
for line in open(f"{ET}/access-{MODE}.log"):
    ts, code, fl, *_ = line.split()
    flags[int((float(ts) - t0) // 5) * 5][f"{code} {fl}"] += 1
def window(a, b):
    w = [r for r in results if a <= r[0] < b]
    if not w: return None
    err = sum(1 for _, c, _ in w if not 200 <= c < 300) / len(w)
    lat = sorted(x for *_, x in w); p95 = lat[int(len(lat) * 0.95) - 1]
    return err, p95, collections.Counter(c for _, c, _ in w)
base = statistics.median(window(t, t + 15)[1] for t in range(0, INJ - 14, 5))
print(f"=== mode={MODE} timeout={os.getenv('TIMEOUT','1s')} baseEjectionTime={BASE_EJ if MODE=='on' else '-'}  결제 {N}개  총 {len(results)}건  기준선 p95={base:.0f}ms  (장애 {INJ}~{INJ+INJ_LEN}s)")
print(" 구간(s)  오류율   p95(ms)  주문 응답          Envoy(결제 호출) 플래그")
rows = []
for t in range(0, DUR - 14, 5):
    err, p95, codes = window(t, t + 15)
    rows.append((t + 15, err, p95))
    f = " ".join(f"{k}:{v}" for k, v in sorted(flags[t].items()))
    print(f" {t:3d}-{t+15:3d}  {err*100:5.1f}%  {p95:7.0f}   {dict(sorted(codes.items()))!s:18s} {f}")
ok = [(t, e <= 0.01 and p <= base * 1.2) for t, e, p in rows if t > INJ]
rec = None
for i, (t, g) in enumerate(ok):
    if g and all(x for _, x in ok[i:i+7]) and len(ok[i:i+7]) == 7: rec = t; break
allc = collections.Counter(c for _, c, _ in results)
fault = [r for r in results if INJ <= r[0] < INJ + INJ_LEN]
fl = sum((flags[t] for t in flags), collections.Counter())
print(f"\n전체 응답: {dict(sorted(allc.items()))}")
print(f"장애 구간 오류율: {sum(1 for _,c,_ in fault if not 200<=c<300)/len(fault)*100:.1f}%  "
      f"장애 구간 p95: {sorted(x for *_,x in fault)[int(len(fault)*.95)-1]:.0f}ms")
print(f"Envoy 플래그 합계: {dict(fl)}")
pay_ok = next((t for t in range(INJ+INJ_LEN, DUR-14, 5) if (w:=window(t,t+15)) and w[2].get(201,0) >= 0.95*sum(w[2].values())), None)
slow = sum(1 for r in fault if r[2] > 500)
print(f"장애 구간 500ms 넘는 주문: {slow}건 ({slow/len(fault)*100:.1f}%)")
print(f"장애 해제 후 실제 결제(201) 95% 회복까지: {f'{pay_ok-(INJ+INJ_LEN)}초' if pay_ok is not None else '관측 시간 내 미회복'}")
print(f"MTTR(규약 정의: 오류율≤1% & p95≤기준선×1.2 가 30초 연속): {f'{rec-INJ}초' if rec else '미복구'}")
