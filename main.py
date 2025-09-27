"""
multi_dashboard_screenshot_bot.py

Собирает скриншоты с нескольких URL (Superset) и отправляет их в Telegram.
Сразу при старте отправляет тестовый прогон со всеми отчётами.
Ежедневно в 00:01 отправляет все отчёты.
Добавлена задержка для полной загрузки отчётов.
"""

import io
import time
import requests
import traceback
from datetime import datetime

try:
    from PIL import Image
    PIL_AVAILABLE = True
except Exception:
    PIL_AVAILABLE = False

import schedule
from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

# === НАСТРОЙКИ ===
CHROME_DRIVER_PATH = "chromedriver.exe"
BOT_TOKEN = "8288974120:AAE66cfA0NXy8II3Q0JJ9HJenj9hd1Gd_yk"
CHAT_ID = "588639996"

BASE_URL = "https://analytics.int.vkusvill.ru"
LOGIN_URL = f"{BASE_URL}/login/"
USERNAME = "akhusa30"
PASSWORD = "qZeHBa8rJM"

# === URL + подписи + индивидуальные параметры обрезки ===
DASHBOARD_URLS = [
    {
        "url": "https://analytics.int.vkusvill.ru/superset/dashboard/p/NAB62EY9Bp5/",
        "caption": "📊 Выручка за прошлый день (сравнение недели)",
        "crop": {"top_crop": 350, "left_crop": 280, "bottom_crop": 1700, "right_crop": 850}
    },
    {
        "url": "https://analytics.int.vkusvill.ru/superset/dashboard/p/Ek0DWRqvjxY/",
        "caption": "🧾 Кол-во чеков за прошлый день (сравнение недели)",
        "crop": {"top_crop": 390, "left_crop": 1050, "bottom_crop": 1600, "right_crop":120}
    },
    {
        "url": "https://analytics.int.vkusvill.ru/superset/dashboard/p/2x0VOY6dLw9/",
        "caption": "⭐ Рейтинг сборщиков за прошлый день",
        "crop": {"top_crop": 800, "left_crop": 250, "bottom_crop": 800, "right_crop": 70}
    },
    {
        "url": "https://analytics.int.vkusvill.ru/superset/dashboard/p/AR0kqPXMBN4/",
        "caption": "❌ Процент несборки",
        "crop": {"top_crop": 1450, "left_crop": 270, "bottom_crop": 1200, "right_crop": 70}
    }
]

# Параметры окна и скриншота
WINDOW_WIDTH = 1920
MAX_FULLPAGE_HEIGHT = 20000
JPEG_QUALITY = 85
MAX_TELEGRAM_BYTES = 18 * 1024 * 1024
WAIT_AFTER_LOGIN = 5        # задержка после логина
WAIT_AFTER_PAGE_LOAD = 12    # задержка после загрузки каждого отчета

# === Вспомогательные функции ===
def create_driver(headless=True, width=WINDOW_WIDTH, height=900):
    options = Options()
    if headless:
        try:
            options.add_argument("--headless=new")
        except Exception:
            options.add_argument("--headless")
    options.add_argument(f"--window-size={width},{height}")
    options.add_argument("--disable-gpu")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_experimental_option("excludeSwitches", ["enable-logging"])
    return webdriver.Chrome(service=Service(CHROME_DRIVER_PATH), options=options)

def login_simple(driver, timeout=20):
    driver.get(LOGIN_URL)
    try:
        WebDriverWait(driver, timeout).until(EC.presence_of_element_located((By.NAME, "username"))).send_keys(USERNAME)
        driver.find_element(By.NAME, "password").send_keys(PASSWORD)
        login_button = WebDriverWait(driver, timeout).until(
            EC.element_to_be_clickable((By.CSS_SELECTOR, "form button, form input[type='submit']"))
        )
        driver.execute_script("arguments[0].click();", login_button)
        WebDriverWait(driver, timeout).until(EC.presence_of_element_located((By.TAG_NAME, "body")))
        time.sleep(WAIT_AFTER_LOGIN)  # Ждем, чтобы все виджеты успели загрузиться
    except Exception as e:
        print("⚠️ login_simple: форма логина не найдена:", e)

def make_fullpage_screenshot_png(driver, url, max_height=MAX_FULLPAGE_HEIGHT):
    driver.get(url)
    time.sleep(WAIT_AFTER_PAGE_LOAD)  # Ждем загрузку всех графиков
    total_height = driver.execute_script(
        "return Math.max(document.body.scrollHeight, document.documentElement.scrollHeight, "
        "document.body.offsetHeight, document.documentElement.offsetHeight);"
    )
    total_height = int(min(total_height, max_height))
    driver.set_window_size(WINDOW_WIDTH, total_height)
    time.sleep(0.5)
    return driver.get_screenshot_as_png()

def crop_with_offsets(png_bytes, top_crop=0, left_crop=0, bottom_crop=0, right_crop=0):
    if not PIL_AVAILABLE:
        raise RuntimeError("Pillow не установлен. pip install pillow")
    img = Image.open(io.BytesIO(png_bytes))
    w, h = img.size
    left = max(0, left_crop)
    top = max(0, top_crop)
    right = max(0, w - right_crop)
    bottom = max(0, h - bottom_crop)
    cropped = img.crop((left, top, right, bottom))
    out = io.BytesIO()
    cropped.save(out, format="PNG")
    return out.getvalue()

def maybe_compress_image(png_bytes, max_bytes=MAX_TELEGRAM_BYTES):
    if len(png_bytes) <= max_bytes:
        return png_bytes, "image/png"
    img = Image.open(io.BytesIO(png_bytes))
    if img.mode in ("RGBA", "LA"):
        bg = Image.new("RGB", img.size, (255, 255, 255))
        bg.paste(img, mask=img.split()[3])
        img = bg
    max_w = 1600
    if img.width > max_w:
        new_h = int(img.height * (max_w / img.width))
        img = img.resize((max_w, new_h), Image.LANCZOS)
    out = io.BytesIO()
    img.save(out, format="JPEG", quality=JPEG_QUALITY, optimize=True)
    return out.getvalue(), "image/jpeg"

def send_photo_bytes_to_telegram(photo_bytes, mime_type, caption):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendPhoto"
    ext = "jpg" if mime_type == "image/jpeg" else "png"
    files = {"photo": (f"screenshot.{ext}", photo_bytes, mime_type)}
    data = {"chat_id": CHAT_ID, "caption": caption}
    resp = requests.post(url, data=data, files=files, timeout=60)
    resp.raise_for_status()
    return resp.json()

# === Основная функция ===
def process_url(driver, target_url, caption, crop_params):
    full_png = make_fullpage_screenshot_png(driver, target_url)
    try:
        cropped_png = crop_with_offsets(
            full_png,
            top_crop=crop_params.get("top_crop", 0),
            left_crop=crop_params.get("left_crop", 0),
            bottom_crop=crop_params.get("bottom_crop", 0),
            right_crop=crop_params.get("right_crop", 0),
        )
    except Exception:
        cropped_png = full_png
    final_bytes, mime = maybe_compress_image(cropped_png)
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    send_photo_bytes_to_telegram(final_bytes, mime, caption=f"{caption}\n⏰ {now}")
    print(f"✅ Отправлено: {caption}")

def daily_report():
    driver = create_driver(headless=True, width=WINDOW_WIDTH, height=900)
    try:
        login_simple(driver)
        for item in DASHBOARD_URLS:
            try:
                process_url(driver, item["url"], item["caption"], item.get("crop", {}))
            except Exception:
                tb = traceback.format_exc()
                print("Ошибка:", item["caption"], tb)
                try:
                    requests.post(
                        f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
                        data={"chat_id": CHAT_ID, "text": f"❌ Ошибка {item['caption']}:\n{tb[:3000]}"},
                        timeout=15
                    )
                except:
                    print("Не удалось отправить текст об ошибке в Telegram.")
    finally:
        driver.quit()

# === Запуск ===
if __name__ == "__main__":
    print("🚀 Старт мониторинга...")

    # Тестовый прогон всех отчётов сразу при старте
    daily_report()

    # Планирование ежедневного отчёта в 00:01
    schedule.every().day.at("00:01").do(daily_report)

    while True:
        schedule.run_pending()
        time.sleep(20)
