"""
Запусти: python debug_cookies.py
Показує всі cookies після логіну та навігації
"""
import asyncio
from pathlib import Path
from dotenv import load_dotenv
import os

load_dotenv(Path(__file__).parent / ".env")

TB_URL  = os.getenv("TB_BASE_URL", "http://10.9.19.250")
TB_USER = os.getenv("TB_USER", "")
TB_PASS = os.getenv("TB_PASS", "")

async def main():
    from playwright.async_api import async_playwright
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=False, slow_mo=300)
        context = await browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:150.0) Gecko/20100101 Firefox/150.0"
        )
        page = await context.new_page()

        print("1. Логін...")
        await page.goto(f"{TB_URL}/app/faces/login.jspx", timeout=60000)
        await page.wait_for_load_state("networkidle")
        await page.locator('input[name="username"]').fill(TB_USER)
        await page.get_by_role("tabpanel", name="Логін").locator('input[type="password"]').fill(TB_PASS)
        cb = page.locator(".p-checkbox-box").first
        await cb.wait_for(state="visible", timeout=20000)
        await cb.click()
        from playwright.async_api import expect
        btn = page.get_by_role("button", name="Вхід")
        await expect(btn).to_be_enabled(timeout=15000)
        await btn.click()
        await page.wait_for_load_state("networkidle", timeout=60000)

        cookies = await context.cookies()
        print(f"\n2. Cookies після логіну ({len(cookies)} шт):")
        for c in cookies:
            print(f"   {c['name']} = {c['value'][:40]}...")

        print("\n3. Переходимо на сторінку санкцій...")
        await page.goto(f"{TB_URL}/app/ui/ta/splatp/opened", timeout=30000)
        await page.wait_for_load_state("networkidle", timeout=20000)

        cookies2 = await context.cookies()
        print(f"\n4. Cookies після навігації ({len(cookies2)} шт):")
        for c in cookies2:
            print(f"   {c['name']} = {c['value'][:50]}")

        print("\n5. Повний рядок cookies:")
        print("; ".join(f"{c['name']}={c['value']}" for c in cookies2))

        input("\nНатисни Enter щоб закрити...")
        await browser.close()

asyncio.run(main())
