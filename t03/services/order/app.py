"""주문 서비스 (Team 03, 코드 담당: 유일연 / 폴백 효과 검증·튜닝: 장양)

흐름: POST /orders → 결제 서비스 호출 → 결과에 따라 주문 상태 저장 → 응답
  결제 성공               → PAID,            201
  결제 실패 + 폴백 켜짐    → PAYMENT_PENDING, 202  (「결제 대기」로 접수, 나중에 결제)
  결제 실패 + 폴백 꺼짐    → PAYMENT_FAILED,  502

결제 실패로 보는 경우: 결제 서비스의 2xx가 아닌 모든 응답(Istio 타임아웃 504, 서킷 오픈·연결 실패 503 포함)과
연결 오류·타임아웃 예외.

설계 원칙
- 재시도·타임아웃은 Istio가 담당한다. 코드에서 재시도하면 「복구 기능 OFF」가 진짜 OFF가 아니게 된다.
- httpx의 기본 타임아웃(5초)이 실험을 오염시키지 않도록 PAYMENT_TIMEOUT_SECONDS(기본 30초)로 크게 잡는다.
- 비동기(async)로 작성해, 결제가 느려질 때 결과가 스레드 풀 크기 같은 임의의 설정에 좌우되지 않게 한다.

환경 변수
  DATABASE_URL             postgresql://user:pw@host:5432/db  또는  memory://  (테스트용)
  PAYMENT_URL              기본 http://payment:8080
  PAYMENT_TIMEOUT_SECONDS  기본 30
  FALLBACK_ENABLED         true / false (기본 false)
  RECONCILE_ENABLED        true / false (기본 false) — 결제 대기 주문 자동 재결제, reconciler.py (장양)
"""
import asyncio
import os
import sys
import uuid
from collections import Counter
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from reconciler import Reconciler  # noqa: E402

STATUS_CODE = {"PAID": 201, "PAYMENT_PENDING": 202, "PAYMENT_FAILED": 502}


def env_bool(name, default="false"):
    return os.getenv(name, default).strip().lower() in ("1", "true", "yes", "on")


# ------------------------------------------------------------------ 저장소
class MemoryRepo:
    """테스트용 인메모리 저장소."""

    def __init__(self):
        self.rows = {}

    async def start(self):
        pass

    async def close(self):
        pass

    async def save(self, row):
        self.rows[row["id"]] = row

    async def get(self, order_id):
        return self.rows.get(order_id)

    async def ping(self):
        return True

    # --- 재결제(reconciler)용 ---
    async def claim_pending(self, limit):
        rows = sorted((r for r in self.rows.values() if r["status"] == "PAYMENT_PENDING"),
                      key=lambda r: r["created_at"])[:limit]
        for r in rows:
            r["status"] = "RECONCILING"
        return [dict(r) for r in rows]

    async def mark_paid(self, order_id):
        r = self.rows[order_id]
        r.update(status="PAID", reason=None, attempts=r.get("attempts", 0) + 1)

    async def release(self, order_id, reason, count_attempt=True):
        r = self.rows[order_id]
        r["status"] = "PAYMENT_PENDING"
        if reason:
            r["reason"] = reason
        if count_attempt:
            r["attempts"] = r.get("attempts", 0) + 1

    async def count_by_status(self):
        return dict(Counter(r["status"] for r in self.rows.values()))


class PostgresRepo:
    SCHEMA = """
    CREATE TABLE IF NOT EXISTS orders (
        id          TEXT PRIMARY KEY,
        item        TEXT NOT NULL,
        amount      INTEGER NOT NULL,
        status      TEXT NOT NULL,
        reason      TEXT,
        created_at  TIMESTAMPTZ NOT NULL
    );
    ALTER TABLE orders ADD COLUMN IF NOT EXISTS attempts   INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE orders ADD COLUMN IF NOT EXISTS claimed_at TIMESTAMPTZ;
    CREATE INDEX IF NOT EXISTS orders_pending_idx ON orders (created_at)
        WHERE status IN ('PAYMENT_PENDING', 'RECONCILING');"""
    CLAIM_TTL_SECONDS = 30   # 선점한 파드가 죽었을 때 다른 파드가 다시 잡기까지

    def __init__(self, dsn):
        self.dsn = dsn
        self.pool = None

    async def start(self, attempts=30, wait=2.0):
        import asyncpg  # 테스트 환경에서는 필요 없도록 지연 import

        last = None
        for _ in range(attempts):  # DB가 아직 준비되지 않았을 수 있어 기동 시에만 재시도
            try:
                self.pool = await asyncpg.create_pool(self.dsn, min_size=1, max_size=10)
                async with self.pool.acquire() as con:
                    await con.execute(self.SCHEMA)
                return
            except Exception as e:  # noqa: BLE001
                last = e
                await asyncio.sleep(wait)
        raise RuntimeError(f"PostgreSQL 연결 실패: {last}")

    async def close(self):
        if self.pool:
            await self.pool.close()

    async def save(self, row):
        async with self.pool.acquire() as con:
            await con.execute(
                "INSERT INTO orders (id, item, amount, status, reason, created_at) VALUES ($1,$2,$3,$4,$5,$6)",
                row["id"], row["item"], row["amount"], row["status"], row["reason"], row["created_at"],
            )

    async def get(self, order_id):
        async with self.pool.acquire() as con:
            r = await con.fetchrow("SELECT * FROM orders WHERE id=$1", order_id)
        return dict(r) if r else None

    # --- 재결제(reconciler)용 ---
    async def claim_pending(self, limit):
        sql = f"""
        UPDATE orders SET status='RECONCILING', claimed_at=now()
        WHERE id IN (
            SELECT id FROM orders
            WHERE status='PAYMENT_PENDING'
               OR (status='RECONCILING' AND claimed_at < now() - interval '{self.CLAIM_TTL_SECONDS} seconds')
            ORDER BY created_at LIMIT $1
            FOR UPDATE SKIP LOCKED)
        RETURNING id, amount, created_at"""
        async with self.pool.acquire() as con:
            rows = await con.fetch(sql, limit)
        return sorted((dict(r) for r in rows), key=lambda r: r["created_at"])

    async def mark_paid(self, order_id):
        async with self.pool.acquire() as con:
            await con.execute("UPDATE orders SET status='PAID', reason=NULL, attempts=attempts+1, claimed_at=NULL "
                              "WHERE id=$1 AND status='RECONCILING'", order_id)

    async def release(self, order_id, reason, count_attempt=True):
        async with self.pool.acquire() as con:
            await con.execute("UPDATE orders SET status='PAYMENT_PENDING', claimed_at=NULL, "
                              "reason=COALESCE($2, reason), attempts=attempts+$3 "
                              "WHERE id=$1 AND status='RECONCILING'", order_id, reason, 1 if count_attempt else 0)

    async def count_by_status(self):
        async with self.pool.acquire() as con:
            rows = await con.fetch("SELECT status, count(*) AS n FROM orders GROUP BY status")
        return {r["status"]: r["n"] for r in rows}

    async def ping(self):
        try:
            async with self.pool.acquire(timeout=1) as con:
                await con.fetchval("SELECT 1", timeout=1)
            return True
        except Exception:  # noqa: BLE001
            return False


def repo_from_env():
    url = os.getenv("DATABASE_URL", "memory://")
    return MemoryRepo() if url.startswith("memory://") else PostgresRepo(url)


# ------------------------------------------------------------------ 앱
class OrderIn(BaseModel):
    item: str = Field(min_length=1, max_length=100)
    amount: int = Field(gt=0)


def create_app(repo=None, http_client=None, payment_url=None, fallback_enabled=None, reconcile_enabled=None):
    payment_url = payment_url or os.getenv("PAYMENT_URL", "http://payment:8080")
    fallback = env_bool("FALLBACK_ENABLED") if fallback_enabled is None else fallback_enabled
    timeout = float(os.getenv("PAYMENT_TIMEOUT_SECONDS", "30"))
    reconcile = env_bool("RECONCILE_ENABLED") if reconcile_enabled is None else reconcile_enabled

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.repo = repo or repo_from_env()
        await app.state.repo.start()
        # 연결 수 한도를 넉넉히: 앱의 연결 풀이 먼저 병목이 되어 실험 결과를 왜곡하지 않도록
        app.state.client = http_client or httpx.AsyncClient(
            timeout=httpx.Timeout(timeout),
            limits=httpx.Limits(max_connections=1000, max_keepalive_connections=200),
        )
        app.state.reconciler = Reconciler(app.state.repo, app.state.client, payment_url)
        if reconcile:
            app.state.reconciler.start()
        yield
        await app.state.reconciler.stop()
        if http_client is None:
            await app.state.client.aclose()
        await app.state.repo.close()

    app = FastAPI(title="order", lifespan=lifespan)
    app.state.fallback_enabled = fallback
    app.state.reconcile_enabled = reconcile

    @app.post("/orders")
    async def create_order(o: OrderIn):
        order_id = str(uuid.uuid4())
        try:
            r = await app.state.client.post(f"{payment_url}/payments",
                                            json={"order_id": order_id, "amount": o.amount})
            ok, reason = 200 <= r.status_code < 300, f"payment_http_{r.status_code}"
        except httpx.HTTPError as e:
            ok, reason = False, f"payment_{type(e).__name__}"

        app.state.reconciler.observe(ok)   # 실시간 결제 결과 = 재결제 문지기의 건강 신호
        if ok:
            status, reason = "PAID", None
        elif app.state.fallback_enabled:
            status = "PAYMENT_PENDING"
        else:
            status = "PAYMENT_FAILED"

        row = {"id": order_id, "item": o.item, "amount": o.amount, "status": status,
               "reason": reason, "created_at": datetime.now(timezone.utc)}
        await app.state.repo.save(row)
        body = {"order_id": order_id, "status": status, "reason": reason}
        return JSONResponse(status_code=STATUS_CODE[status], content=body,
                            headers={"x-order-status": status})

    @app.get("/stats/orders")
    async def order_stats():
        """상태별 주문 수 + 재결제 통계. 실험에서 「대기 주문이 모두 PAID로 돌아왔는가」 확인용."""
        return {"by_status": await app.state.repo.count_by_status(),
                "reconcile_enabled": app.state.reconcile_enabled,
                "reconciler": app.state.reconciler.stats}

    @app.get("/orders/{order_id}")
    async def get_order(order_id: str):
        row = await app.state.repo.get(order_id)
        if not row:
            raise HTTPException(404, "order not found")
        for k in ("created_at", "claimed_at"):
            if row.get(k) is not None:
                row[k] = row[k].isoformat()
        return row

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok"}

    @app.get("/readyz")
    async def readyz():
        if await app.state.repo.ping():
            return {"status": "ready"}
        return JSONResponse(status_code=503, content={"status": "db_unavailable"})

    return app


app = create_app()
