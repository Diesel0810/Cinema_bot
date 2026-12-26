"""Send a Telegram message when a new movie appears at VOX City Centre Almaza."""

import html
import json
import os
import sys
import time
from pathlib import Path

import requests
from bs4 import BeautifulSoup

SITE = "https://egy.voxcinemas.com"
PAGE = f"{SITE}/showtimes/city-centre-almaza"
SEEN_FILE = Path(__file__).with_name("seen.json")
HEADERS = {"User-Agent": "AlmazaMovieBot/1.0 (personal new-movie notifier)"}


def fetch_page():
    response = requests.get(PAGE, headers=HEADERS, timeout=30)
    if response.status_code in (403, 429):
        sys.exit(f"VOX refused the request (HTTP {response.status_code}).")
    response.raise_for_status()
    return response.text


def parse_movies(page):
    soup = BeautifulSoup(page, "html.parser")
    if not soup.select_one("section.showtimes"):
        sys.exit("The page does not look as expected: blocked, or the site changed.")

    movies = []
    for card in soup.select("article.movie-compare[data-slug]"):
        title = card.select_one("h2")
        rating = card.select_one(".classification")
        details = [rating] if rating else []
        details += card.select(".tag")

        times = []
        for group in card.select("ol.showtimes > li"):
            name = group.find("strong")
            slots = [a.get_text(strip=True) for a in group.select("a.showtime")]
            if name and slots:
                times.append(f"{name.get_text(strip=True)}: {', '.join(slots)}")

        slug = card["data-slug"]
        movies.append({
            "slug": slug,
            "title": title.get_text(strip=True) if title else slug,
            "details": " | ".join(d.get_text(strip=True) for d in details),
            "times": times,
        })
    return movies


def movie_message(movie):
    lines = [f"🎬 <b>فيلم جديد في VOX ألماظة</b>\n\n<b>{html.escape(movie['title'])}</b>"]
    if movie["details"]:
        lines.append(html.escape(movie["details"]))
    if movie["times"]:
        lines.append("\n🕐 مواعيد النهارده:")
        lines += [html.escape(t) for t in movie["times"]]
    lines.append(f"\n{SITE}/movies/{movie['slug']}")
    return "\n".join(lines)


def send(text):
    token = os.environ["TELEGRAM_BOT_TOKEN"].strip()
    chat_id = os.environ["TELEGRAM_CHAT_ID"].strip()
    try:
        response = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat_id, "text": text[:4000], "parse_mode": "HTML"},
            timeout=30,
        )
    except requests.RequestException as error:
        # The full error contains the URL, which contains the token.
        sys.exit(f"Could not reach Telegram: {type(error).__name__}")
    if not response.ok:
        sys.exit(f"Telegram error {response.status_code}: {response.text}")
    time.sleep(1)


def save_seen(seen):
    SEEN_FILE.write_text(json.dumps(sorted(seen), indent=2) + "\n", encoding="utf-8")


def main():
    for name in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"):
        if not os.environ.get(name):
            sys.exit(f"Missing secret: {name}")

    movies = parse_movies(fetch_page())
    print(f"Found {len(movies)} movies")
    if not movies:
        return

    if not SEEN_FILE.exists():
        # First run: one summary message instead of one message per movie.
        titles = "\n".join(f"• {html.escape(m['title'])}" for m in movies)
        send(f"✅ <b>البوت اشتغل</b>\n\nالمعروض النهارده في VOX ألماظة:\n{titles}")
        save_seen({m["slug"] for m in movies})
        return

    seen = set(json.loads(SEEN_FILE.read_text(encoding="utf-8")))
    for movie in movies:
        if movie["slug"] in seen:
            continue
        send(movie_message(movie))
        seen.add(movie["slug"])
        save_seen(seen)  # after each send, so a later failure repeats nothing
        print(f"New: {movie['title']}")


if __name__ == "__main__":
    main()
