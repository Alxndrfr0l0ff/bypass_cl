from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from contextlib import asynccontextmanager
import uvicorn
from database import init_db
from routers import taxpayers, stats, import_data, protocols

@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    # Запускаємо фонові задачі
    import asyncio
    from session_manager import session_refresh_loop

    async def debt_refresh_loop():
        """Оновлює кеш боргу з Oracle кожні 60 хв."""
        import logging
        log = logging.getLogger("debt_cache")
        while True:
            await asyncio.sleep(3600)  # чекаємо годину
            try:
                from database import refresh_debt_cache, SessionLocal
                db = SessionLocal()
                count = refresh_debt_cache(db)
                db.close()
                log.info(f"[debt_cache] Оновлено {count} записів")
            except Exception as e:
                log.error(f"[debt_cache] Помилка: {e}")

    task1 = asyncio.create_task(session_refresh_loop())
    task2 = asyncio.create_task(debt_refresh_loop())
    yield
    task1.cancel()
    task2.cancel()

app = FastAPI(title="Обхідні листи ПП", lifespan=lifespan)
from starlette.middleware.gzip import GZipMiddleware
app.add_middleware(GZipMiddleware, minimum_size=1000)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

app.include_router(taxpayers.router,   prefix="/api/taxpayers", tags=["taxpayers"])
app.include_router(stats.router,       prefix="/api/stats",     tags=["stats"])
app.include_router(import_data.router, prefix="/api/import",    tags=["import"])
app.include_router(protocols.router,   prefix="/api/protocols", tags=["protocols"])

app.mount("/static", StaticFiles(directory="static"), name="static")

@app.get("/")
async def root():
    return FileResponse("static/index.html")

if __name__ == "__main__":
    import sys
    if sys.platform == "win32":
        import asyncio
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
