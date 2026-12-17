"""결제 대기 주문 자동 재결제 (Reconciler) — 담당: 장양

왜 필요한가
  폴백(FALLBACK_ENABLED)은 결제가 안 될 때 주문을 PAYMENT_PENDING(202)으로 「접수만」 한다.
  나중에 누가 결제를 다시 하지 않으면 이 주문은 영원히 대기 상태로 남는다(중간발표 Q10의 한계).
  이 모듈은 결제 서비스가 돌아오면 대기 주문을 자동으로 다시 결제해 PAID로 바꾼다
  = 요청 단위 복구(폴백) 다음의 「데이터 단위 자가 치유」.

동작 (RECONCILE_INTERVAL_SECONDS마다 한 회차)
  0. 문지기(gate): 「실제 주문의 결제가 다시 성공하고, 마지막 실패 뒤 QUIET(5초) 동안 실패가 없을 때」만 시작한다.
     실시간 주문이 곧 건강 검사다. 장애 중에는 재결제 요청을 한 건도 보내지 않는다.
     (첫 구현은 장애 중에도 2초마다 시험 결제 1건을 보냈는데, 그 1초 타임아웃이 Envoy의 파드 제외를
      다시 일으켜 서킷이 더 오래 열렸다 — 로컬 실험에서 시나리오 B MTTR 93초 → 135초. 그래서 문지기를 넣었다.)
     실시간 주문이 30초 넘게 없을 때만 시험 결제 1건으로 직접 확인한다.
  1. 대기 주문을 최대 RECONCILE_BATCH건 「선점(claim)」한다 → 상태 RECONCILING
     - PostgreSQL: FOR UPDATE SKIP LOCKED → 주문 파드가 2개여도 같은 주문을 동시에 잡지 않는다.
     - 선점한 파드가 죽으면 CLAIM_TTL(30초) 뒤 다른 파드가 다시 잡는다.
  2. 먼저 1건만 시험 결제(probe). 실패하면 결제가 아직 아픈 것 → 전부 PAYMENT_PENDING으로 되돌리고
     이번 회차 중단. 아픈 결제 서비스에 재결제 폭탄을 보내지 않는다(서킷브레이커와 같은 생각).
  3. 시험이 성공하면 나머지를 동시 RECONCILE_CONCURRENCY건씩 결제한다.
     성공 → PAID, 실패 → PAYMENT_PENDING(attempts+1).

  결제 요청에는 Idempotency-Key: <order_id> 헤더를 붙인다. 지금 결제 서비스는 상태가 없어
  이 헤더를 쓰지 않지만, 실제 결제사(PG)는 같은 키의 중복 결제를 막는다(이중 결제 방지 약속).

환경 변수
  RECONCILE_ENABLED              true / false (기본 false — OFF는 그대로)
  RECONCILE_INTERVAL_SECONDS     기본 1
  RECONCILE_BATCH                기본 100
  RECONCILE_CONCURRENCY          기본 5   (실시간 주문의 p95를 해치지 않도록 작게)
  RECONCILE_QUIET_SECONDS        기본 5
"""
import asyncio
import logging
import os
import time

import httpx

log = logging.getLogger("reconciler")


class Reconciler:
    IDLE_SECONDS = 30   # 실시간 주문이 이만큼 없으면 시험 결제로 직접 확인

    def __init__(self, repo, client, payment_url, interval=None, batch=None, concurrency=None, quiet=None,
                 clock=time.monotonic):
        self.repo = repo
        self.client = client
        self.payment_url = payment_url
        self.batch = int(batch if batch is not None else os.getenv("RECONCILE_BATCH", "100"))
        self.concurrency = int(concurrency if concurrency is not None else os.getenv("RECONCILE_CONCURRENCY", "5"))
        self.quiet = float(quiet if quiet is not None else os.getenv("RECONCILE_QUIET_SECONDS", "5"))
        self.interval = float(interval if interval is not None else os.getenv("RECONCILE_INTERVAL_SECONDS", "1"))
        self.clock = clock
        self.last_ok = self.last_fail = None
        self.stats = {"ticks": 0, "gated_ticks": 0, "paid": 0, "failed": 0, "aborted_ticks": 0}
        self._task = None

    def observe(self, ok):
        """실시간 주문의 결제 결과를 알려 준다 (app.py의 POST /orders가 호출)."""
        if ok:
            self.last_ok = self.clock()
        else:
            self.last_fail = self.clock()

    def gate(self):
        """지금 재결제를 시작해도 되는가."""
        now = self.clock()
        idle = all(t is None or now - t > self.IDLE_SECONDS for t in (self.last_ok, self.last_fail))
        if idle:
            return True                                  # 실시간 주문이 없음 → 시험 결제로 확인
        if self.last_ok is None:
            return False                                 # 실패만 보임
        if self.last_fail is None:
            return True
        return self.last_ok > self.last_fail and now - self.last_fail >= self.quiet

    async def pay(self, row):
        try:
            r = await self.client.post(f"{self.payment_url}/payments",
                                       json={"order_id": row["id"], "amount": row["amount"]},
                                       headers={"Idempotency-Key": row["id"]})
            return 200 <= r.status_code < 300, f"payment_http_{r.status_code}"
        except httpx.HTTPError as e:
            return False, f"payment_{type(e).__name__}"

    async def settle(self, row):
        ok, reason = await self.pay(row)
        if ok:
            await self.repo.mark_paid(row["id"])
            self.stats["paid"] += 1
        else:
            await self.repo.release(row["id"], reason)
            self.stats["failed"] += 1
            self.last_fail = self.clock()               # 재결제 실패도 「아직 아픔」 신호 → 문지기가 다시 닫힘
        return ok

    async def run_once(self):
        """한 회차. 결제한 건수를 돌려준다."""
        self.stats["ticks"] += 1
        if not self.gate():
            self.stats["gated_ticks"] += 1
            return 0
        rows = await self.repo.claim_pending(self.batch)
        if not rows:
            return 0
        first, rest = rows[0], rows[1:]
        if not await self.settle(first):          # 시험 결제 실패 → 이번 회차 중단 (2중 안전장치)
            for r in rest:
                await self.repo.release(r["id"], None, count_attempt=False)
            self.stats["aborted_ticks"] += 1
            return 0
        sem = asyncio.Semaphore(self.concurrency)

        async def one(r):
            async with sem:
                return await self.settle(r)
        results = await asyncio.gather(*(one(r) for r in rest))
        return 1 + sum(results)

    async def loop(self):
        while True:
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 — 재결제 실패가 주문 서비스를 죽이면 안 된다
                log.exception("reconcile tick failed")
            await asyncio.sleep(self.interval)

    def start(self):
        self._task = asyncio.create_task(self.loop())

    async def stop(self):
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
