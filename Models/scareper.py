import sys
import io
import asyncio
import random
import re
import json
import os
import pandas as pd
from bs4 import BeautifulSoup


try:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    else:
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
        sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")
except Exception:
    pass


START_YEAR = 2010
END_YEAR   = 2025
OUTPUT_DIR = r"d:\Uni\4-1\Research\data collection"

PAGE_DELAY  = (8, 15)
LOC_DELAY   = (20, 35)
MAX_PAGES   = 1300


TOPIC_URLS = [
    "https://www.tripadvisor.com/Attraction_Review-g644047-d3331573-Reviews-Jungle_Beach-Unawatuna_Galle_District_Southern_Province.html"
]

os.makedirs(OUTPUT_DIR, exist_ok=True)

PROGRESS_FILE = os.path.join(OUTPUT_DIR, "progress.txt")


def get_location_name(url):
    part = url.split("-Reviews-")[-1].replace(".html", "")
    part = re.sub(r"^or\d+-", "", part)
    return part.split("-")[0].replace("_", " ")

def get_location_id(url):
    m = re.search(r"-d(\d+)-", url)
    return m.group(1) if m else ""

def get_paginated_url(base_url, page_num):
    if page_num == 1:
        return base_url
    offset = (page_num - 1) * 10
    clean = re.sub(r"-Reviews-or\d+-", "-Reviews-", base_url)
    return clean.replace("-Reviews-", f"-Reviews-or{offset}-")

def parse_year(date_str):
    if not date_str:
        return None
    m = re.search(r"\b(20\d{2})\b", str(date_str))
    return int(m.group(1)) if m else None

def in_date_range(date_str):
    year = parse_year(date_str)
    if year is None:
        return False
    return START_YEAR <= year <= END_YEAR

def past_end_year(date_str):
    """True only when we are certain the review is AFTER END_YEAR."""
    year = parse_year(date_str)
    if year is None:
        return False
    return year > END_YEAR


def all_before_start(reviews):
    dated = [r for r in reviews if parse_year(r["published_date"])]
    if len(dated) < 3:
        return False
    return all(parse_year(r["published_date"]) < START_YEAR for r in dated)

def page_has_review_signals(html):
    signals = [
        "reviewBody",
        "reviewCard",
        "reviewText",
        "datePublished",
        "publishedDate",
        "ratingValue",
    ]
    return any(s in html for s in signals)

def parse_reviews(html, url):

    soup     = BeautifulSoup(html, "lxml")
    loc_name = get_location_name(url)
    loc_id   = get_location_id(url)

    reviews = []

    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data  = json.loads(script.string or "")
            items = data if isinstance(data, list) else [data]

            for item in items:
                raw = []
                if item.get("@type") == "Review":
                    raw = [item]
                elif "review" in item:
                    raw = item["review"]

                for r in raw:
                    date = r.get("datePublished", "")
                    body = r.get("reviewBody", "").strip()
                    rtg  = str(r.get("reviewRating", {}).get("ratingValue", ""))
                    lang = r.get("inLanguage", "en")

                    if body and in_date_range(date):
                        reviews.append({
                            "location_name":  loc_name,
                            "location_id":    loc_id,
                            "review_text":    body,
                            "rating":         rtg,
                            "published_date": date,
                            "language":       lang,
                        })
        except Exception:
            continue

    if reviews:
        print(f"      [JSON-LD] {len(reviews)}")
        return reviews

    nd_tag = soup.find("script", id="_NEXT_DATA_")

    if nd_tag:
        try:
            nd_str  = nd_tag.string or ""
            bodies  = re.findall(r'"reviewBody"\s*:\s*"((?:[^"\\]|\\.)*)"', nd_str)
            ratings = re.findall(r'"ratingValue"\s*:\s*"?(\d+(?:\.\d+)?)"?', nd_str)
            dates   = re.findall(r'"(?:publishedDate|datePublished)"\s*:\s*"([^"]+)"', nd_str)
            langs   = re.findall(r'"language"\s*:\s*"([a-z]{2})"', nd_str)

            print(f"      [NEXT_DATA] bodies={len(bodies)} dates={len(dates)}")

            for i, body in enumerate(bodies):
                try:
                    text = body.encode().decode("unicode_escape")
                except Exception:
                    text = body

                date = dates[i] if i < len(dates) else ""

                if text.strip() and in_date_range(date):
                    reviews.append({
                        "location_name":  loc_name,
                        "location_id":    loc_id,
                        "review_text":    text.strip(),
                        "rating":         ratings[i] if i < len(ratings) else "",
                        "published_date": date,
                        "language":       langs[i] if i < len(langs) else "en",
                    })

        except Exception as e:
            print(f"      [NEXT_DATA error] {e}")

    if reviews:
        return reviews

    cards = soup.find_all("div", attrs={"data-automation": "reviewCard"})
    print(f"      [DOM cards] {len(cards)}")

    for card in cards:

        text = ""
        el = card.find(attrs={"data-automation": "reviewText"})
        if el:
            text = el.get_text(" ", strip=True)

        if not text:
            for tag in card.find_all(["p", "span"]):
                t = tag.get_text(" ", strip=True)
                if len(t) > 80:
                    text = t
                    break

        rating = ""
        for el in card.find_all(attrs={"aria-label": True}):
            m = re.search(r"(\d+(?:\.\d+)?)\s*of\s*5", el["aria-label"])
            if m:
                rating = m.group(1)
                break

        date = ""

        el = card.find(attrs={"data-automation": "reviewedDate"})
        if el:
            date = el.get_text(" ", strip=True)

        if not date:
            time_el = card.find("time")
            if time_el:
                date = time_el.get("datetime", "") or time_el.get_text(strip=True)

        if not date:
            for el in card.find_all(["span", "div", "time", "p"]):
                t = el.get_text(strip=True)
                if re.search(
                    r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\w*\s+20\d{2}",
                    t,
                    re.I,
                ) and len(t) < 60:
                    date = t
                    break

        if not date:
            for el in card.find_all(["span", "div", "time"]):
                t = el.get_text(strip=True)
                if re.search(r"\b20\d{2}-\d{2}-\d{2}\b", t):
                    date = t
                    break

        date = re.sub(r"\s*[•·].*$", "", date).strip()

        lang = "en"
        lel  = card.find(attrs={"lang": True})
        if lel:
            lang = lel.get("lang", "en")


        if text and in_date_range(date):
            reviews.append({
                "location_name":  loc_name,
                "location_id":    loc_id,
                "review_text":    text,
                "rating":         rating,
                "published_date": date,
                "language":       lang,
            })

    return reviews

async def fetch_page(page, url):
    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=60_000)

        for sel in [
            "div[data-automation='reviewCard']",
            "script[type='application/ld+json']",
            "div[class*='review']",
        ]:
            try:
                await page.wait_for_selector(sel, timeout=12_000)
                break
            except Exception:
                continue

        for pct in [0.2, 0.4, 0.6, 0.8, 1.0]:
            await page.evaluate(
                "(position) => window.scrollTo(0, document.body.scrollHeight * position)",
                pct,
            )
            await asyncio.sleep(random.uniform(0.8, 1.4))

        await asyncio.sleep(random.uniform(1.0, 1.5))

        return await page.content()

    except Exception as e:
        print(f"      [fetch error] {e}")
        return ""

async def scrape_location(page, base_url):

    loc_name = get_location_name(base_url)
    loc_id   = get_location_id(base_url)

    print(f"\n{'='*60}")
    print(f"  LOCATION : {loc_name} (ID: {loc_id})")

    all_reviews = []
    page_num    = 1
    consecutive_empty = 0

    while page_num <= MAX_PAGES:

        url = get_paginated_url(base_url, page_num)
        print(f"  Page {page_num:>3} ...", end=" ", flush=True)

        html = await fetch_page(page, url)
        size = len(html)
        print(f"HTML={size:,} bytes", end=" ")

        if page_num == 1:
            debug_path = os.path.join(OUTPUT_DIR, "debug_page.html")
            with open(debug_path, "w", encoding="utf-8") as f:
                f.write(html)
            print(f"\n  [DEBUG] Saved HTML → {debug_path}")

        if size < 15_000:
            print("BLOCKED — stopping")
            break

        if not page_has_review_signals(html):
            print("NO REVIEW SIGNALS")
            if page_num == 1:
                print(f"\n  WRONG URL for '{loc_name}'")
            break

        reviews = parse_reviews(html, url)
        in_range_count = sum(1 for r in reviews if in_date_range(r["published_date"]))
        print(f"-> {len(reviews)} parsed / {in_range_count} in range")

        if not reviews:
            consecutive_empty += 1
            print(f"      No reviews parsed (empty count: {consecutive_empty})")
            if consecutive_empty >= 2:
                print("      2 consecutive empty pages — stopping")
                break
        else:
            consecutive_empty = 0
            all_reviews.extend(reviews)

            if all_before_start(reviews):
                print(f"      All dated reviews are pre-{START_YEAR} — stopping")
                break

            after_end = [r for r in reviews if past_end_year(r["published_date"])]
            if after_end:
                print(f"      [{len(after_end)} reviews after {END_YEAR} — skipping those]")

        page_num += 1
        delay = random.uniform(*PAGE_DELAY)
        print(f"      Pausing {delay:.1f}s ...")
        await asyncio.sleep(delay)

    filtered = [
        r for r in all_reviews
        if in_date_range(r["published_date"])
    ]

    print(f"  TOTAL ({START_YEAR}-{END_YEAR}): {len(filtered)} reviews")
    return filtered

def save_csv(reviews, loc_name):
    if not reviews:
        return 0

    safe = re.sub(r'[\\/*?:"<>|]', "", loc_name).strip()
    path = os.path.join(OUTPUT_DIR, f"{safe}.csv")

    if os.path.exists(path):
        from datetime import datetime
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        path  = os.path.join(OUTPUT_DIR, f"{safe}_{stamp}.csv")

    df = pd.DataFrame(reviews, columns=[
        "location_name",
        "location_id",
        "review_text",
        "rating",
        "published_date",
        "language",
    ])

    df.to_csv(path, index=False, encoding="utf-8-sig")
    print(f"  Saved {len(df)} reviews → {os.path.basename(path)}")
    return len(df)

async def main():

    from playwright.async_api import async_playwright

    start_index = 0
    if os.path.exists(PROGRESS_FILE):
        with open(PROGRESS_FILE, "r") as f:
            start_index = int(f.read().strip())

    print(f"\nStarting from location index: {start_index}")
    print("Starting browser...")

    async with async_playwright() as pw:

        browser = await pw.chromium.launch(
            headless=False,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
                "--disable-dev-shm-usage",
            ],
        )

        context = await browser.new_context(
            viewport   = {"width": 1366, "height": 768},
            user_agent = (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
            locale      = "en-US",
            timezone_id = "Asia/Colombo",
            extra_http_headers = {
                "Accept-Language": "en-US,en;q=0.9",
                "Accept-Encoding": "gzip, deflate, br",
            },
        )

        await context.add_init_script("""
            Object.defineProperty(navigator,'webdriver',{get:()=>undefined});
            Object.defineProperty(navigator,'plugins',{get:()=>[1,2,3]});
        """)

        page = await context.new_page()

        print("Warming up...")
        await page.goto(
            "https://www.tripadvisor.com",
            wait_until="domcontentloaded",
            timeout=30_000,
        )
        await asyncio.sleep(random.uniform(3, 5))

        summary = []

        for i in range(start_index, len(TOPIC_URLS)):

            url      = TOPIC_URLS[i]
            loc_name = get_location_name(url)

            reviews = await scrape_location(page, url)
            count   = save_csv(reviews, loc_name)

            summary.append((loc_name, get_location_id(url), count))

            with open(PROGRESS_FILE, "w") as f:
                f.write(str(i + 1))

            if i < len(TOPIC_URLS) - 1:
                delay = random.uniform(*LOC_DELAY)
                print(f"  Waiting {delay:.0f}s ...\n")
                await asyncio.sleep(delay)

        await browser.close()

    if os.path.exists(PROGRESS_FILE):
        os.remove(PROGRESS_FILE)

    print(f"\n{'='*60}")
    print("FINAL SUMMARY")
    print(f"{'='*60}")
    print(f"  {'Location':<40} {'ID':<12} {'Reviews':>8} {'Status'}")
    print(f"  {'-'*70}")

    total = 0
    for loc, lid, cnt in summary:
        status = "OK" if cnt > 0 else "CHECK URL"
        print(f"  {loc:<40} {lid:<12} {cnt:>8} {status}")
        total += cnt

    print(f"  {'-'*70}")
    print(f"  {'TOTAL':<40} {'':12} {total:>8}")
    print(f"\n  Output folder: {OUTPUT_DIR}")


if __name__ == "__main__":
    asyncio.run(main())
