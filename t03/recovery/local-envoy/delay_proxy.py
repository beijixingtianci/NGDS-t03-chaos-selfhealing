"""TCP 프록시: /tmp/et/delay 파일이 있으면 결제 → 주문 방향 응답을 2초 지연 (NetworkChaos direction:to 흉내)"""
import asyncio, os, sys
LISTEN, TARGET = int(sys.argv[1]), int(sys.argv[2])
FLAG = "/tmp/et/delay"
async def pipe(r, w, delay):
    # netem처럼 「도착 시각 + 2초」에 내보냄: 조각마다 지연이 누적되지 않고 순서는 유지
    q = asyncio.Queue()
    async def reader():
        try:
            while data := await r.read(65536):
                due = asyncio.get_running_loop().time() + (2.0 if delay and os.path.exists(FLAG) else 0)
                await q.put((due, data))
        except Exception:
            pass
        await q.put((0, None))
    async def writer():
        try:
            while True:
                due, data = await q.get()
                if data is None: break
                wait = due - asyncio.get_running_loop().time()
                if wait > 0: await asyncio.sleep(wait)
                w.write(data); await w.drain()
        except Exception:
            pass
        finally:
            try: w.close()
            except Exception: pass
    await asyncio.gather(reader(), writer())
async def handle(cr, cw):
    try:
        sr, sw = await asyncio.open_connection("127.0.0.1", TARGET)
    except Exception:
        cw.close(); return
    await asyncio.gather(pipe(cr, sw, False), pipe(sr, cw, True))
async def main():
    srv = await asyncio.start_server(handle, "127.0.0.1", LISTEN)
    async with srv: await srv.serve_forever()
asyncio.run(main())
