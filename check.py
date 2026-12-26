"""Send a Telegram message when a new movie appears at Scene Cinemas District 5."""

import html
import json
import os
import sys
import time
from pathlib import Path

import requests

CINEMA = "Scene Cinemas District 5"
PAGE = "https://scenecinemas.com/english/d5"
DATA_MARKER = "window.SCENE_BRANCH_PROGRAM = "
SEEN_FILE = Path(__file__).with_name("seen.json")
HEADERS = {"User-Agent": "CinemaBot/1.0 (personal new-movie notifier)"}


def setting(*names):
    for name in names:
        value = os.environ.get(name, "").strip()
        if value:
            return value
    sys.exit(f"Missing secret: {' or '.join(names)}")


def fetch_page():
    try:
        response = requests.get(PAGE, headers=HEADERS, timeout=30)
    except requests.RequestException as error:
        sys.exit(f"Could not reach the cinema site: {type(error).__name__}")
    if not response.ok:
        sys.exit(f"The cinema site answered HTTP {response.status_code}.")
    return response.text


def parse_movies(page):
    """Return the movies that have at least one showtime this week."""
    start = page.find(DATA_MARKER)
    if start == -1:
        sys.exit("Movie data not found: blocked, or the site changed.")
    program, _ = json.JSONDecoder().raw_decode(page[start + len(DATA_MARKER):])

    movies = []
    for film in program["films"]:
        # An empty "days" can arrive as a list instead of an object.
        days = film.get("days") or {}
        dates = sorted(d for d, halls in days.items() if halls) if days else []
        if not dates:
            continue
        details = [film.get(k) for k in ("age", "genre", "runtime", "language")]
        movies.append({
            "id": film["id"],
            "title": film["title"],
            "details": " | ".join(d for d in details if d),
            "date": dates[0],
            "times": [
                f"{hall['format']}: {', '.join(dict.fromkeys(hall['times']))}"
                for hall in days[dates[0]]
            ],
            "url": film["url"],
        })
    return movies


def movie_message(movie):
    lines = [
        f"🎬 <b>فيلم جديد في {CINEMA}</b>\n",
        f"<b>{html.escape(movie['title'])}</b>",
        html.escape(movie["details"]),
        f"\n🕐 مواعيد يوم {movie['date']}:",
        *(html.escape(t) for t in movie["times"]),
        f"\n{html.escape(movie['url'])}",
    ]
    return "\n".join(lines)


def send(text):
    token = setting("TELEGRAM_BOT_TOKEN", "TOKEN")
    chat_id = setting("TELEGRAM_CHAT_ID", "CHAT_ID")
    try:
        response = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat_id, "text": text, "parse_mode": "HTML"},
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
    movies = parse_movies(fetch_page())
    print(f"Found {len(movies)} movies")
    if not movies:
        return

    if not SEEN_FILE.exists():
        # First run: one summary message instead of one message per movie.
        titles = "\n".join(f"• {html.escape(m['title'])}" for m in movies)
        send(f"✅ <b>البوت اشتغل</b>\n\nالمعروض في {CINEMA}:\n{titles}")
        save_seen({m["id"] for m in movies})
        return

    seen = set(json.loads(SEEN_FILE.read_text(encoding="utf-8")))
    for movie in movies:
        if movie["id"] in seen:
            continue
        send(movie_message(movie))
        seen.add(movie["id"])
        save_seen(seen)  # after each send, so a later failure repeats nothing
        print(f"New: {movie['title']}")


if __name__ == "__main__":
    main()
