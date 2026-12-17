"""결제 서비스 (Team 03, 담당: 유일연)

- 상태를 저장하지 않는다. 결제 요청을 받으면 짧은 처리 시간 뒤 승인 결과를 돌려준다.
- 재시도·타임아웃·서킷브레이커는 Istio가 담당하므로 코드에 넣지 않는다.
- STARTUP_DELAY_SECONDS: 실제 앱의 초기화(설정·캐시 로딩)를 흉내낸다. uvicorn은 lifespan 시작이
  끝난 뒤에 포트를 열기 때문에, 이 시간 동안 접속하면 연결이 거부된다. readiness probe의 효과
  (시나리오 A)를 확인하기 위한 실험 조건이며, OFF/ON에서 같은 값을 쓴다.
"""
import asyncio
import os
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI
from pydantic import BaseModel, Field

STARTUP_DELAY_SECONDS = float(os.getenv("STARTUP_DELAY_SECONDS", "0"))
PROCESSING_MS = float(os.getenv("PROCESSING_MS", "20"))


@asynccontextmanager
async def lifespan(app: FastAPI):
    await asyncio.sleep(STARTUP_DELAY_SECONDS)
    yield


app = FastAPI(title="payment", lifespan=lifespan)


class PaymentIn(BaseModel):
    order_id: str = Field(min_length=1)
    amount: int = Field(gt=0)


@app.post("/payments")
async def create_payment(p: PaymentIn):
    await asyncio.sleep(PROCESSING_MS / 1000)
    return {"payment_id": str(uuid.uuid4()), "order_id": p.order_id, "status": "APPROVED"}


@app.get("/healthz")
async def healthz():
    """liveness: 프로세스가 살아 있는지만 본다."""
    return {"status": "ok"}


@app.get("/readyz")
async def readyz():
    """readiness: 이 응답이 온다는 것은 초기화가 끝나 포트가 열렸다는 뜻이다."""
    return {"status": "ready"}
