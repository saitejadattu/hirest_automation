import time
import random
import csv
from pathlib import Path
from playwright.sync_api import sync_playwright

# ===================== CONFIG =====================
BASE_URL = "https://www.hirist.tech"
SEARCH_URL = (
    "https://www.hirist.tech/search/python-developer-jobs"
    "?query=python-developer-jobs&minexp=0&maxexp=1&loc=&sort=&industry="
)

AUTH_FILE = "hirist_auth.json"
OUTPUT_FILE = "jobs.csv"

KEYWORDS = ["python"]
MAX_JOBS = 20
# =================================================


def human_sleep(a=2, b=5):
    time.sleep(random.uniform(a, b))


def save_jobs(jobs):
    if not jobs:
        return
    exists = Path(OUTPUT_FILE).exists()
    with open(OUTPUT_FILE, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=jobs[0].keys())
        if not exists:
            writer.writeheader()
        writer.writerows(jobs)


def login_if_needed(page, context):
    if Path(AUTH_FILE).exists():
        return

    page.goto(BASE_URL, wait_until="domcontentloaded", timeout=60000)
    print("👉 Login manually, solve CAPTCHA if any.")
    input("✅ Press ENTER after login...")
    context.storage_state(path=AUTH_FILE)
    print("💾 Session saved.")


def scrape_jobs(page):
    page.goto(SEARCH_URL, wait_until="domcontentloaded", timeout=60000)

    # allow React app to render
    page.wait_for_timeout(5000)

    # scroll to trigger lazy loading
    page.mouse.wheel(0, 5000)
    page.wait_for_timeout(3000)

    links = page.query_selector_all("a[href]")
    print(f"🔍 Total links found: {len(links)}")

    jobs = []
    seen = set()

    for link in links:
        if len(jobs) >= MAX_JOBS:
            break

        try:
            href = link.get_attribute("href")
            title = link.inner_text().strip()

            if not href or not title:
                continue

            # identify job links
            if ("/j/" in href or "/job/" in href) and any(
                k in title.lower() for k in KEYWORDS
            ):
                full_url = href if href.startswith("http") else BASE_URL + href

                if full_url in seen:
                    continue

                jobs.append({
                    "title": title,
                    "link": full_url
                })
                seen.add(full_url)

        except:
            continue

    return jobs


def open_apply_pages(page, jobs):
    for job in jobs:
        print(f"\n➡ Opening: {job['title']}")
        page.goto(job["link"], wait_until="domcontentloaded", timeout=60000)
        human_sleep(4, 8)

        try:
            page.click("text=Apply", timeout=7000)
            print("✔ Apply page opened — submit manually")
        except:
            print("⚠️ Apply button not found (maybe already applied)")

        input("⏸ Press ENTER after reviewing/submitting...")


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        context = (
            browser.new_context(storage_state=AUTH_FILE)
            if Path(AUTH_FILE).exists()
            else browser.new_context()
        )

        page = context.new_page()

        login_if_needed(page, context)

        jobs = scrape_jobs(page)

        if not jobs:
            print("❌ No matching jobs found.")
            browser.close()
            return

        print(f"🔎 Found {len(jobs)} matching jobs")
        save_jobs(jobs)

        open_apply_pages(page, jobs)

        browser.close()


if __name__ == "__main__":
    main()
