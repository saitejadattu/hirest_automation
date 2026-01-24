import time
import random
import os
from pathlib import Path
import yaml

from dotenv import load_dotenv
from playwright.sync_api import sync_playwright, TimeoutError

# ===================== CONFIG =====================
BASE_URL = "https://www.hirist.tech"
SEARCH_URL = (
    "https://www.hirist.tech/search/python-developer-jobs"
    "?query=python-developer-jobs&minexp=0&maxexp=1&loc=&sort=&industry="
)

AUTH_FILE = "hirist_auth.json"
ESSAYS_FILE = "essays.yaml"

MAX_JOBS = 20
APPLY_WAIT_MIN = 25
APPLY_WAIT_MAX = 45
# ==================================================

load_dotenv()

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
AI_ASSIST_MODE = (os.getenv("AI_ASSIST_MODE", "YES").lower() == "yes")

# ==================================================
# LOGGING
# ==================================================
def log(msg):
    ts = time.strftime("%H:%M:%S")
    print(f"[{ts}] {msg}")


def env(key):
    return os.getenv(key)


YES_VALUES = {"yes", "y", "true", "1"}


def env_yes(key):
    return (env(key) or "").lower() in YES_VALUES


# ==================================================
# LOAD YAML DATA
# ==================================================
with open(ESSAYS_FILE, "r", encoding="utf-8") as f:
    YAML_DATA = yaml.safe_load(f)

AUTOFILL = YAML_DATA["job_application_autofill"]
RESUME = YAML_DATA["resume"]


# ==================================================
# LOGIN (MANUAL ONCE)
# ==================================================
def login_if_needed(page, context):
    if Path(AUTH_FILE).exists():
        log("🔐 Using saved login session")
        return

    page.goto(BASE_URL, wait_until="domcontentloaded", timeout=60000)
    log("👉 Login manually, then press ENTER")
    input()
    context.storage_state(path=AUTH_FILE)
    log("💾 Login session saved")


# ==================================================
# QUESTION CLASSIFICATION
# ==================================================
FIELD_CAPABILITIES = [
    ("current ctc", "CURRENT_CTC"),
    ("expected ctc", "EXPECTED_CTC"),
    ("ctc", "EXPECTED_CTC"),
    ("notice", "NOTICE_PERIOD_DAYS"),
    ("experience", "TOTAL_EXPERIENCE_YEARS"),
    ("available", "HIRING_DRIVE_AVAILABLE"),
    ("onsite", "ONSITE_OK"),
    ("location", "CURRENT_LOCATION"),
]

ESSAY_KEYWORDS = [
    "why",
    "describe",
    "explain",
    "tell us",
    "motivation",
    "reason",
]


def detect_env_key(question):
    q = question.lower()
    for k, env_key in FIELD_CAPABILITIES:
        if k in q:
            return env_key
    return None


def is_real_essay(question):
    q = question.lower()
    return any(k in q for k in ESSAY_KEYWORDS)


# ==================================================
# CHATGPT (SAFE, GROUNDED)
# ==================================================
def generate_ai_answer(question):
    """
    Generates a resume-grounded answer using ChatGPT-style prompting
    WITHOUT hallucination.
    """
    # 1️⃣ Exact match
    exact = AUTOFILL["exact_question_answers"].get(question)
    if exact:
        return exact

    # 2️⃣ Resume-grounded fallback
    base_answer = AUTOFILL["universal_fallbacks"]["fallback_long_answer"]

    if not AI_ASSIST_MODE or not OPENAI_API_KEY:
        return base_answer

    # 🔒 HARD CONSTRAINT PROMPT (no hallucination)
    prompt = f"""
You are assisting with a job application.

Rules:
- Use ONLY the resume content provided
- Do NOT add new skills, companies, or experience
- Keep answer concise (2–4 lines)
- Professional and honest tone

Resume:
Profile: {RESUME['profile']}
Experience Years: {RESUME['experience_years']}
Skills: {RESUME['skills']}
Projects: {RESUME['projects']}
Constraints: {RESUME['constraints']}

Question:
{question}

Answer:
"""

    try:
        from openai import OpenAI
        client = OpenAI(api_key=OPENAI_API_KEY)

        response = client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.3,
            max_tokens=150,
        )

        answer = response.choices[0].message.content.strip()
        return answer if answer else base_answer

    except Exception as e:
        log(f"⚠️ AI failed, using fallback ({e})")
        return base_answer


# ==================================================
# JOB SCRAPING
# ==================================================
def scrape_jobs(page):
    log("🔍 Opening job search page")
    page.goto(SEARCH_URL, wait_until="domcontentloaded", timeout=60000)

    page.wait_for_timeout(5000)
    page.mouse.wheel(0, 6000)
    page.wait_for_timeout(3000)

    jobs = []
    seen = set()

    for a in page.query_selector_all("a[href]"):
        if len(jobs) >= MAX_JOBS:
            break

        try:
            href = a.get_attribute("href")
            title = a.inner_text().strip()
            if not href or not title:
                continue

            if "/job/" in href or "/j/" in href:
                url = href if href.startswith("http") else BASE_URL + href
                if url in seen:
                    continue

                jobs.append({
                    "company": "Unknown",
                    "title": title,
                    "link": url,
                })
                seen.add(url)
        except Exception:
            continue

    log(f"✅ Jobs collected: {len(jobs)}")
    return jobs


# ==================================================
# FORM HANDLING (ENV + YAML + CHATGPT)
# ==================================================
def handle_form(page):
    questions = page.locator("text=/\\?$/")
    count = questions.count()
    log(f"📝 Found {count} form fields")

    failures = []

    for i in range(count):
        q = questions.nth(i)
        q_text = q.inner_text().strip()
        log(f"\nFIELD [{i+1}/{count}] → {q_text}")

        inputs = q.locator(
            "xpath=following::input | following::textarea"
        ).all()[:5]

        if not inputs:
            log("  ❌ No input detected")
            failures.append(q_text)
            continue

        # 1️⃣ ENV-based structured fields
        env_key = detect_env_key(q_text)
        if env_key and env(env_key):
            for inp in inputs:
                try:
                    inp.fill(env(env_key))
                    log(f"  ✔ Filled from ENV → {env(env_key)} ({env_key})")
                    break
                except Exception:
                    continue
            continue

        # 2️⃣ Essay / narrative → ChatGPT
        if is_real_essay(q_text):
            log("  🤖 Generating answer using ChatGPT/YAML")
            answer = generate_ai_answer(q_text)
            for inp in inputs:
                try:
                    inp.fill(answer)
                    log("  ✔ Filled AI-generated answer")
                    break
                except Exception:
                    continue
            continue

        # 3️⃣ Unknown but text → safe fallback
        log("  ⚠️ Unknown text field, using safe fallback")
        answer = AUTOFILL["universal_fallbacks"]["fallback_short_answer"]
        try:
            inputs[0].fill(answer)
            log("  ✔ Filled fallback answer")
        except Exception:
            failures.append(q_text)

    if failures:
        log("\n🚫 Some fields may need review:")
        for f in failures:
            log(f"   - {f}")
        return False

    return True


# ==================================================
# APPLY FLOW
# ==================================================
def apply_jobs(page, jobs):
    for idx, job in enumerate(jobs, 1):
        log(f"\n🚀 [{idx}/{len(jobs)}] {job['title']}")
        page.goto(job["link"], wait_until="domcontentloaded", timeout=60000)
        time.sleep(random.uniform(4, 7))

        try:
            page.locator("text=Apply").first.click(timeout=7000)
        except TimeoutError:
            log("⚠️ Apply button not found")
            continue

        page.wait_for_timeout(3000)

        ok = handle_form(page)
        if not ok:
            log("⚠️ Applied with partial/manual review")
        else:
            log("✅ Applied with full automation")

        time.sleep(random.randint(APPLY_WAIT_MIN, APPLY_WAIT_MAX))


# ==================================================
# MAIN
# ==================================================
def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        context = browser.new_context(
            storage_state=AUTH_FILE if Path(AUTH_FILE).exists() else None
        )
        page = context.new_page()

        login_if_needed(page, context)

        jobs = scrape_jobs(page)
        if not jobs:
            log("❌ No jobs found")
            browser.close()
            return

        apply_jobs(page, jobs)

        browser.close()
        log("✅ Finished safely")


if __name__ == "__main__":
    main()
