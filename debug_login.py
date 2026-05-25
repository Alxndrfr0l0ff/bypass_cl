"""
Запусти: python debug_login.py
Відкриється браузер — подивись що відбувається і введи що бачиш.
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
        browser = await pw.chromium.launch(headless=False, slow_mo=500)
        context = await browser.new_context()
        page = await context.new_page()

        print(f"Відкриваємо {TB_URL}/app/faces/login.jspx ...")
        await page.goto(f"{TB_URL}/app/faces/login.jspx", timeout=60000)
        await page.wait_for_load_state("networkidle", timeout=30000)
        print("Сторінка завантажена")

        print("Заповнюємо логін...")
        await page.locator('input[name="username"]').wait_for(state="visible", timeout=20000)
        await page.locator('input[name="username"]').fill(TB_USER)
        print(f"Логін заповнено: {TB_USER}")

        await page.get_by_role("tabpanel", name="Логін").locator('input[type="password"]').fill(TB_PASS)
        print("Пароль заповнено")

        # Знаходимо чекбокс
        print("Шукаємо чекбокс...")
        cb_count = await page.locator(".p-checkbox-box").count()
        print(f"Знайдено .p-checkbox-box: {cb_count}")
        
        cb_count2 = await page.locator("p-checkbox div").count()
        print(f"Знайдено p-checkbox div: {cb_count2}")

        # Скріншот перед кліком
        await page.screenshot(path="debug_before_checkbox.png")
        print("Скріншот збережено: debug_before_checkbox.png")

        input("Натисни Enter щоб клікнути чекбокс вручну або почекай...")

        # Клік
        if cb_count > 0:
            await page.locator(".p-checkbox-box").first.click()
            print("Клікнули .p-checkbox-box")
        elif cb_count2 > 0:
            await page.locator("p-checkbox div").nth(2).click()
            print("Клікнули p-checkbox div nth(2)")

        await page.screenshot(path="debug_after_checkbox.png")
        print("Скріншот після чекбоксу: debug_after_checkbox.png")

        btn = page.get_by_role("button", name="Вхід")
        is_enabled = await btn.is_enabled()
        print(f"Кнопка Вхід enabled: {is_enabled}")

        input("Натисни Enter щоб закрити браузер...")
        await browser.close()

asyncio.run(main())
