"""결제 대기 주문 자동 재결제 (담당: 장양)"""
import importlib.util
import sys
from pathlib import Path

import httpx
import pytest

ORDER_DIR = Path(__file__).parents[1] / "order"
sys.path.insert(0, str(ORDER_DIR))
spec = importlib.util.spec_from_file_location("order_app_r", ORDER_DIR / "app.py")
order = importlib.util.module_from_spec(spec)
spec.loader.exec_module(order)
from reconciler import Reconciler  # noqa: E402

pytestmark = pytest.mark.asyncio
ORDER = {"item": "book", "amount": 12000}


class SwitchPayment:
    """결제 대역. ok=False면 503(서킷 오픈처럼), True면 200. 호출을 기록."""

    def __init__(self, ok=False):
        self.ok = ok
        self.calls = []

    def client(self):
        def handler(req):
            self.calls.append(req)
            return httpx.Response(200 if self.ok else 503, json={})
        return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def make_pending(n, pay):
    """폴백 ON + 결제 장애 상태에서 주문 n건 → 모두 PAYMENT_PENDING."""
    repo = order.MemoryRepo()
    app = order.create_app(repo=repo, http_client=pay.client(), payment_url="http://p",
                           fallback_enabled=True, reconcile_enabled=False)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            for _ in range(n):
                assert (await c.post("/orders", json=ORDER)).status_code == 202
    return repo


async def test_pending_orders_become_paid_after_payment_recovers():
    pay = SwitchPayment(ok=False)
    repo = await make_pending(5, pay)
    pay.ok = True
    rec = Reconciler(repo, pay.client(), "http://p", interval=0, batch=100, concurrency=3)
    assert await rec.run_once() == 5
    assert await repo.count_by_status() == {"PAID": 5}
    assert all(r["attempts"] == 1 and r["reason"] is None for r in repo.rows.values())


async def test_still_broken_payment_aborts_tick_after_one_probe():
    """결제가 아직 아프면 1건만 시험하고 멈춘다 — 아픈 서비스에 재결제 폭탄을 보내지 않음."""
    pay = SwitchPayment(ok=False)
    repo = await make_pending(10, pay)
    pay.calls.clear()
    rec = Reconciler(repo, pay.client(), "http://p", interval=0, batch=100, concurrency=10)
    assert await rec.run_once() == 0
    assert len(pay.calls) == 1
    assert await repo.count_by_status() == {"PAYMENT_PENDING": 10}   # 선점이 모두 풀렸다
    assert sum(r.get("attempts", 0) for r in repo.rows.values()) == 1
    assert rec.stats["aborted_ticks"] == 1


async def test_batch_limit_and_oldest_first():
    pay = SwitchPayment(ok=False)
    repo = await make_pending(7, pay)
    oldest = sorted(repo.rows.values(), key=lambda r: r["created_at"])[:3]
    pay.ok = True
    rec = Reconciler(repo, pay.client(), "http://p", interval=0, batch=3, concurrency=2)
    assert await rec.run_once() == 3
    assert all(repo.rows[r["id"]]["status"] == "PAID" for r in oldest)
    assert (await repo.count_by_status())["PAYMENT_PENDING"] == 4


async def test_idempotency_key_is_order_id():
    pay = SwitchPayment(ok=False)
    repo = await make_pending(2, pay)
    pay.ok = True
    pay.calls.clear()
    await Reconciler(repo, pay.client(), "http://p", interval=0).run_once()
    assert sorted(c.headers["idempotency-key"] for c in pay.calls) == sorted(repo.rows)


async def test_background_loop_inside_app_and_stats_endpoint():
    """RECONCILE_ENABLED=true면 앱이 스스로 대기 주문을 PAID로 돌린다. /stats/orders로 확인."""
    import asyncio
    pay = SwitchPayment(ok=False)
    app = order.create_app(repo=order.MemoryRepo(), http_client=pay.client(), payment_url="http://p",
                           fallback_enabled=True, reconcile_enabled=True)
    async with app.router.lifespan_context(app):
        app.state.reconciler.interval = 0.01
        app.state.reconciler.quiet = 0
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            ids = [(await c.post("/orders", json=ORDER)).json()["order_id"] for _ in range(4)]
            await asyncio.sleep(0.05)
            assert (await c.get("/stats/orders")).json()["by_status"] == {"PAYMENT_PENDING": 4}  # 장애 중엔 손대지 않음
            pay.ok = True
            assert (await c.post("/orders", json=ORDER)).status_code == 201   # 실시간 주문 성공 → 문지기 열림
            for _ in range(200):
                s = (await c.get("/stats/orders")).json()
                if s["by_status"] == {"PAID": 5}:
                    break
                await asyncio.sleep(0.01)
            assert s["by_status"] == {"PAID": 5} and s["reconcile_enabled"] is True
            got = (await c.get(f"/orders/{ids[0]}")).json()
            assert got["status"] == "PAID" and got["attempts"] == 1


async def test_reconcile_off_by_default(monkeypatch):
    """OFF(기본)는 재결제하지 않는다 — 복구 기능 OFF가 진짜 OFF."""
    monkeypatch.delenv("RECONCILE_ENABLED", raising=False)
    pay = SwitchPayment(ok=False)
    app = order.create_app(repo=order.MemoryRepo(), http_client=pay.client(), payment_url="http://p",
                           fallback_enabled=True)
    assert app.state.reconcile_enabled is False
    async with app.router.lifespan_context(app):
        assert app.state.reconciler._task is None


class FakeClock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


async def test_gate_sends_nothing_while_live_orders_fail():
    """장애 중(실시간 결제 실패 중)에는 재결제 요청을 한 건도 보내지 않는다 — 서킷을 다시 열지 않기 위해."""
    pay = SwitchPayment(ok=False)
    repo = await make_pending(5, pay)
    pay.calls.clear()
    clk = FakeClock()
    rec = Reconciler(repo, pay.client(), "http://p", quiet=5, clock=clk)
    rec.observe(False)
    assert await rec.run_once() == 0 and pay.calls == [] and rec.stats["gated_ticks"] == 1
    clk.t += 1; rec.observe(True)          # 성공 1건 — 하지만 마지막 실패 뒤 5초가 안 됨
    assert rec.gate() is False
    clk.t += 5                             # 실패 없이 5초 + 최근 성공 → 열림
    assert rec.gate() is True
    rec.observe(False)                     # 다시 실패 → 닫힘
    assert rec.gate() is False


async def test_gate_idle_falls_back_to_probe():
    clk = FakeClock()
    rec = Reconciler(order.MemoryRepo(), None, "http://p", quiet=5, clock=clk)
    rec.observe(False)
    assert rec.gate() is False
    clk.t += 31                            # 실시간 주문이 30초 넘게 없음 → 시험 결제 1건으로 확인
    assert rec.gate() is True


async def test_failed_retry_closes_gate():
    pay = SwitchPayment(ok=False)
    repo = await make_pending(3, pay)
    clk = FakeClock()
    rec = Reconciler(repo, pay.client(), "http://p", quiet=5, clock=clk)
    rec.observe(True)
    assert await rec.run_once() == 0       # 시험 결제 실패
    assert rec.gate() is False             # 재결제 실패도 「아직 아픔」 신호
