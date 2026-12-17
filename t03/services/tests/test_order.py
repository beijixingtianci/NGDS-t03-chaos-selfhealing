import importlib.util
from pathlib import Path

import httpx
import pytest

spec = importlib.util.spec_from_file_location("order_app", Path(__file__).parents[1] / "order" / "app.py")
order = importlib.util.module_from_spec(spec)
spec.loader.exec_module(order)

pytestmark = pytest.mark.asyncio


def payment_stub(status=200, exc=None, calls=None):
    """결제 서비스 대역. status 코드로 응답하거나 exc 예외를 던진다. calls에 호출 횟수를 기록."""
    def handler(request):
        if calls is not None:
            calls.append(request)
        if exc is not None:
            raise exc("stub", request=request)
        return httpx.Response(status, json={"status": "APPROVED"} if status < 300 else {"error": status})
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def call(app, method, path, **kw):
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            return await c.request(method, path, **kw), app


ORDER = {"item": "book", "amount": 12000}


async def test_payment_ok_returns_201_paid():
    repo = order.MemoryRepo()
    app = order.create_app(repo=repo, http_client=payment_stub(200), payment_url="http://p", fallback_enabled=False)
    r, _ = await call(app, "POST", "/orders", json=ORDER)
    assert r.status_code == 201 and r.json()["status"] == "PAID"
    assert r.headers["x-order-status"] == "PAID"
    assert repo.rows[r.json()["order_id"]]["status"] == "PAID"


@pytest.mark.parametrize("code", [500, 502, 503, 504, 400])
async def test_any_non_2xx_without_fallback_is_502(code):
    app = order.create_app(repo=order.MemoryRepo(), http_client=payment_stub(code), payment_url="http://p",
                           fallback_enabled=False)
    r, _ = await call(app, "POST", "/orders", json=ORDER)
    assert r.status_code == 502
    assert r.json() == {**r.json(), "status": "PAYMENT_FAILED", "reason": f"payment_http_{code}"}


@pytest.mark.parametrize("code", [503, 504])  # Istio: 서킷 오픈/연결 실패 503, 타임아웃 504
async def test_istio_errors_with_fallback_are_202_pending(code):
    repo = order.MemoryRepo()
    app = order.create_app(repo=repo, http_client=payment_stub(code), payment_url="http://p", fallback_enabled=True)
    r, _ = await call(app, "POST", "/orders", json=ORDER)
    assert r.status_code == 202 and r.json()["status"] == "PAYMENT_PENDING"
    assert repo.rows[r.json()["order_id"]]["status"] == "PAYMENT_PENDING"


@pytest.mark.parametrize("exc", [httpx.ReadTimeout, httpx.ConnectError, httpx.RemoteProtocolError])
async def test_transport_errors(exc):
    for fallback, expected in [(True, 202), (False, 502)]:
        app = order.create_app(repo=order.MemoryRepo(), http_client=payment_stub(exc=exc), payment_url="http://p",
                               fallback_enabled=fallback)
        r, _ = await call(app, "POST", "/orders", json=ORDER)
        assert r.status_code == expected
        assert r.json()["reason"] == f"payment_{exc.__name__}"


async def test_no_application_level_retry():
    """재시도는 Istio 담당. 앱은 결제 서비스를 정확히 한 번만 호출해야 OFF가 진짜 OFF다."""
    calls = []
    app = order.create_app(repo=order.MemoryRepo(), http_client=payment_stub(503, calls=calls),
                           payment_url="http://p", fallback_enabled=False)
    await call(app, "POST", "/orders", json=ORDER)
    assert len(calls) == 1


async def test_invalid_order_is_422_and_payment_not_called():
    calls = []
    app = order.create_app(repo=order.MemoryRepo(), http_client=payment_stub(200, calls=calls),
                           payment_url="http://p", fallback_enabled=False)
    r, _ = await call(app, "POST", "/orders", json={"item": "book", "amount": 0})
    assert r.status_code == 422 and calls == []


async def test_get_order_roundtrip_and_404():
    repo = order.MemoryRepo()
    app = order.create_app(repo=repo, http_client=payment_stub(200), payment_url="http://p", fallback_enabled=False)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            oid = (await c.post("/orders", json=ORDER)).json()["order_id"]
            got = await c.get(f"/orders/{oid}")
            assert got.status_code == 200 and got.json()["status"] == "PAID"
            assert (await c.get("/orders/nope")).status_code == 404


async def test_readiness_reflects_database():
    class DownRepo(order.MemoryRepo):
        async def ping(self):
            return False
    app = order.create_app(repo=order.MemoryRepo(), http_client=payment_stub(), payment_url="http://p")
    assert (await call(app, "GET", "/readyz"))[0].status_code == 200
    app = order.create_app(repo=DownRepo(), http_client=payment_stub(), payment_url="http://p")
    assert (await call(app, "GET", "/readyz"))[0].status_code == 503
    assert (await call(app, "GET", "/healthz"))[0].status_code == 200   # liveness는 DB와 무관


async def test_default_client_timeout_is_30s_not_httpx_5s(monkeypatch):
    monkeypatch.delenv("PAYMENT_TIMEOUT_SECONDS", raising=False)
    app = order.create_app(repo=order.MemoryRepo())
    async with app.router.lifespan_context(app):
        t = app.state.client.timeout
        assert t.read == 30 and t.connect == 30 and t.pool == 30


async def test_fallback_flag_from_env(monkeypatch):
    for value, expected in [("true", True), ("TRUE", True), ("1", True), ("false", False), ("", False)]:
        monkeypatch.setenv("FALLBACK_ENABLED", value)
        assert order.create_app(repo=order.MemoryRepo()).state.fallback_enabled is expected
