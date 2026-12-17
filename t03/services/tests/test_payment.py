import importlib.util
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

PAYMENT_DIR = Path(__file__).parents[1] / "payment"
spec = importlib.util.spec_from_file_location("payment_app", PAYMENT_DIR / "app.py")
payment = importlib.util.module_from_spec(spec)
spec.loader.exec_module(payment)


@pytest.mark.asyncio
async def test_payment_api():
    app = payment.app
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            r = await c.post("/payments", json={"order_id": "o1", "amount": 100})
            assert r.status_code == 200 and r.json()["status"] == "APPROVED" and r.json()["order_id"] == "o1"
            assert (await c.post("/payments", json={"order_id": "o1", "amount": 0})).status_code == 422
            assert (await c.post("/payments", json={"order_id": "", "amount": 5})).status_code == 422
            assert (await c.get("/healthz")).status_code == 200
            assert (await c.get("/readyz")).status_code == 200


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def port_open(port):
    with socket.socket() as s:
        s.settimeout(0.2)
        return s.connect_ex(("127.0.0.1", port)) == 0


def test_port_stays_closed_during_startup_delay():
    """시나리오 A의 전제: 초기화 중에는 포트가 닫혀 있어, readiness probe가 없으면 연결 거부가 발생한다."""
    port = free_port()
    env = {**os.environ, "STARTUP_DELAY_SECONDS": "3"}
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app:app", "--port", str(port), "--log-level", "warning"],
                            cwd=PAYMENT_DIR, env=env)
    try:
        t0 = time.time()
        closed_samples = []
        while time.time() - t0 < 2.0:          # 지연 3초 중 처음 2초 동안은 계속 닫혀 있어야 함
            closed_samples.append(not port_open(port))
            time.sleep(0.2)
        assert all(closed_samples), "초기화 중에 포트가 열렸습니다"
        deadline = time.time() + 10
        while time.time() < deadline and not port_open(port):
            time.sleep(0.1)
        assert httpx.get(f"http://127.0.0.1:{port}/readyz", timeout=2).status_code == 200
        print(f"ready after {time.time() - t0:.1f}s")
    finally:
        proc.terminate()
        proc.wait(timeout=10)
