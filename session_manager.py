"""
Автоматичне оновлення сесії taxblock через Playwright.
Запускається у фоні, оновлює cookies/TB_SID кожні N хвилин.
"""
import asyncio
import logging
import os
from datetime import datetime
from pathlib import Path
from dotenv import load_dotenv, set_key

# Завжди завантажуємо .env з директорії цього файлу
# Шукаємо .env: спочатку поруч з файлом, потім у CWD
_env_path = Path(__file__).parent / ".env"
if not _env_path.exists():
    _env_path = Path.cwd() / ".env"
load_dotenv(dotenv_path=_env_path)

log = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO)

TB_URL      = os.getenv("TB_BASE_URL", "http://taxblock.sts.local")
TB_USER     = os.getenv("TB_USER", "")
TB_PASS     = os.getenv("TB_PASS", "")
REFRESH_MIN = int(os.getenv("SESSION_REFRESH_MIN", "30"))
ENV_FILE    = Path(__file__).parent / ".env"

# Поточна активна сесія (зберігається в пам'яті)
_session = {
    "cookies": os.getenv("TB_COOKIES", ""),
    "tb_sid":  os.getenv("TB_SID", ""),
    "updated": None,
    "ok":      False,
}


def _run_playwright_sync() -> bool:
    """Запускає Playwright у новому ProactorEventLoop (для Windows)."""
    import asyncio
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        return loop.run_until_complete(_playwright_login())
    finally:
        loop.close()


async def _playwright_login() -> bool:
    """Власне логін через Playwright."""
    try:
        from playwright.async_api import async_playwright, expect
        import asyncio as _aio
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True, args=["--no-sandbox"])
            context = await browser.new_context(
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:150.0) Gecko/20100101 Firefox/150.0"
            )
            page    = await context.new_page()

            await page.goto(f"{TB_URL}/app/faces/login.jspx", timeout=60000)
            await page.wait_for_load_state("networkidle", timeout=30000)

            # Заповнюємо поля
            await page.locator('input[name="username"]').wait_for(state="visible", timeout=20000)
            await page.locator('input[name="username"]').fill(TB_USER)
            await page.get_by_role("tabpanel", name="Логін").locator('input[type="password"]').fill(TB_PASS)

            # Чекбокс "Ознайомлений" — чекаємо і клікаємо
            cb = page.locator(".p-checkbox-box").first
            await cb.wait_for(state="visible", timeout=20000)
            await cb.click()
            await _aio.sleep(0.5)

            # Кнопка "Вхід" має стати активною
            btn = page.get_by_role("button", name="Вхід")
            await expect(btn).to_be_enabled(timeout=10000)
            await btn.click()
            await page.wait_for_load_state("networkidle", timeout=60000)

            # Збираємо cookies
            all_cookies = await context.cookies()
            cookie_str = "; ".join(f"{c['name']}={c['value']}" for c in all_cookies)

            # Перехоплюємо TB_SID та отримуємо crdpayer cookies через API запит
            tb_sid = ""
            captured_sids = []
            page.on("request", lambda req: captured_sids.append(req.headers.get("tb_sid", "")))

            # Переходимо на головну сторінку застосунку
            try:
                await page.goto(f"{TB_URL}/app/faces/index.jspx",
                                timeout=30000, wait_until="domcontentloaded")
                import asyncio as _sl
                await _sl.sleep(2)
            except Exception:
                pass

            # Потім на сторінку санкцій
            try:
                await page.goto(f"{TB_URL}/app/ui/ta/splatp/opened",
                                timeout=30000, wait_until="domcontentloaded")
                await _sl.sleep(3)
            except Exception:
                pass

            # Робимо API запит щоб отримати crdpayer cookies
            try:
                await page.evaluate(f"""
                    fetch('{TB_URL}/app/api/ta/basic/splatp?cSti=9&tin=0&st=&vb=&shot=&src=opened&page=0')
                """)
                await _sl.sleep(2)
            except Exception:
                pass

            tb_sid = next((s for s in captured_sids if s), "")

            # Збираємо ВСІ cookies
            all_cookies = await context.cookies()
            cookie_str = "; ".join(f"{c['name']}={c['value']}" for c in all_cookies)

            # Якщо TB_SID не перехопили з запитів — беремо з auth::idsession cookie
            if not tb_sid:
                for c in all_cookies:
                    if c["name"] in ("auth::idsession", "crdpayer_auth::idsession"):
                        tb_sid = c["value"]
                        log.info(f"[session] TB_SID взято з cookie {c['name']}")
                        break

            await browser.close()

            _session["cookies"] = cookie_str
            _session["tb_sid"]  = tb_sid
            _session["updated"] = datetime.now().isoformat(timespec="seconds")
            _session["ok"]      = True

            set_key(str(ENV_FILE), "TB_COOKIES", cookie_str)
            if tb_sid:
                set_key(str(ENV_FILE), "TB_SID", tb_sid)

            log.info(f"[session] Оновлено о {_session['updated']}, cookies: {len(all_cookies)}, SID: {'є' if tb_sid else 'немає'}")
            return True
    except Exception as e:
        log.error(f"[session] Playwright login error: {e}")
        _session["ok"] = False
        return False


def get_session() -> dict:
    """Повертає поточну активну сесію."""
    return _session


async def refresh_session() -> bool:
    """Логін через Playwright, оновлення сесії."""
    if not TB_USER or not TB_PASS:
        log.warning("[session] TB_USER/TB_PASS не вказані в .env — автооновлення вимкнено")
        return False

    import sys, concurrent.futures
    if sys.platform == "win32":
        # На Windows uvicorn використовує SelectorEventLoop який не підтримує
        # subprocess — запускаємо Playwright у окремому потоці з ProactorEventLoop
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(_run_playwright_sync)
            try:
                return future.result(timeout=120)
            except Exception as e:
                log.error(f"[session] Помилка оновлення: {e}")
                return False
    else:
        return await _playwright_login()


async def session_refresh_loop():
    """Фонова задача — оновлює сесію кожні REFRESH_MIN хвилин."""
    log.info(f"[session] Авто-оновлення кожні {REFRESH_MIN} хв. Перший запуск через 10 сек.")
    await asyncio.sleep(10)  # Чекаємо поки сервер повністю стартує
    while True:
        await refresh_session()
        await asyncio.sleep(REFRESH_MIN * 60)
