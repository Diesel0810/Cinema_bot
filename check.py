"""Send a Telegram message when a movie is added or removed at a Scene Cinemas branch,
or when showtimes open for a new day."""

import html
import json
import os
import sys
import time
from datetime import date
from pathlib import Path

import requests

# The last part of each branch's address: https://scenecinemas.com/english/<branch>
BRANCHES = ["d5", "cfc"]
SITE = "https://scenecinemas.com/english"
CHECKS_BEFORE_REMOVED = 2  # a movie must be missing this many checks in a row
DAY_NAMES = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]
DATA_MARKER = "window.SCENE_BRANCH_PROGRAM = "
SEEN_FILE = Path(__file__).with_name("seen.json")
HEADERS = {"User-Agent": "CinemaBot/1.0 (personal new-movie notifier)"}


class BranchError(Exception):
    """One branch could not be read; the others can still be checked."""


def setting(*names):
    for name in names:
        value = os.environ.get(name, "").strip()
        if value:
            return value
    sys.exit(f"Missing secret: {' or '.join(names)}")


def fetch_page(branch):
    try:
        response = requests.get(f"{SITE}/{branch}", headers=HEADERS, timeout=30)
    except requests.RequestException as error:
        raise BranchError(f"could not reach the site: {type(error).__name__}")
    if not response.ok:
        raise BranchError(f"the site answered HTTP {response.status_code}")
    return response.text


def parse_movies(page):
    """Return the branch name and its movies with a showtime this week."""
    start = page.find(DATA_MARKER)
    if start == -1:
        raise BranchError("movie data not found: blocked, or the site changed")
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
            "dates": dates,
            "times": [
                f"{hall['format']}: {', '.join(dict.fromkeys(hall['times']))}"
                for hall in days[dates[0]]
            ],
            "url": film["url"],
        })
    return f"Scene Cinemas {program['branchName']}", movies


def day_name(day):
    day = date.fromisoformat(day)
    return f"{DAY_NAMES[day.weekday()]} {day.day}/{day.month}"


def day_names(days):
    return "، ".join(day_name(d) for d in sorted(days))


def movie_message(cinema, movie):
    lines = [
        f"🎬 <b>فيلم جديد في {html.escape(cinema)}</b>\n",
        f"<b>{html.escape(movie['title'])}</b>",
        html.escape(movie["details"]),
        f"\n🕐 مواعيد {day_name(movie['date'])}:",
        *(html.escape(t) for t in movie["times"]),
        f"\n📅 الأيام المتاحة: {day_names(movie['dates'])}",
        f"\n{html.escape(movie['url'])}",
    ]
    return "\n".join(lines)


def removed_message(cinema, title):
    return (
        f"❌ <b>فيلم اتشال من {html.escape(cinema)}</b>\n\n"
        f"<b>{html.escape(title)}</b>\n"
        "مابقاش ليه مواعيد على الموقع."
    )


def new_days_message(cinema, branch, new_days):
    """new_days is a list of (title, days); movies with the same days are grouped."""
    groups = {}
    for title, days in new_days:
        groups.setdefault(tuple(sorted(days)), []).append(title)

    lines = [f"🎟 <b>مواعيد جديدة نزلت في {html.escape(cinema)}</b>"]
    for days, titles in sorted(groups.items()):
        lines.append(f"\n📅 <b>{day_names(days)}</b>")
        lines += [f"• {html.escape(t)}" for t in titles]
    lines.append(f"\n{SITE}/{branch}")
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
    text = json.dumps(seen, ensure_ascii=False, indent=2, sort_keys=True)
    SEEN_FILE.write_text(text + "\n", encoding="utf-8")


def load_seen():
    """Return {"branch:movie id": {"title", "missed", "dates"}}.

    "missed" counts checks in a row without the movie; "dates" are the days
    already reported.
    """
    if not SEEN_FILE.exists():
        return {}
    saved = json.loads(SEEN_FILE.read_text(encoding="utf-8"))
    if isinstance(saved, list):
        # Older versions saved a list of ids; ids without a branch are District 5.
        keys = (key if ":" in key else f"d5:{key}" for key in saved)
        return {key: {"title": "", "missed": 0} for key in keys}
    return {key: entry for key, entry in saved.items() if not key.startswith("week:")}


def check_branch(branch, seen):
    cinema, movies = parse_movies(fetch_page(branch))
    print(f"{cinema}: found {len(movies)} movies")
    if not movies:
        return  # more likely a site problem than every movie being removed

    current = {f"{branch}:{m['id']}": m for m in movies}
    known = [key for key in seen if key.startswith(f"{branch}:")]
    first_day = min(m["dates"][0] for m in movies)

    if not known:
        # First run for this branch: one summary instead of one message per movie.
        last_day = max(m["dates"][-1] for m in movies)
        titles = "\n".join(f"• {html.escape(m['title'])}" for m in movies)
        send(
            f"✅ <b>البوت بيتابع {html.escape(cinema)}</b>\n\n"
            f"المعروض:\n{titles}\n\n📅 المواعيد نازلة لحد {day_name(last_day)}"
        )

    # New movies: one message each, which already lists their days.
    for key, movie in current.items():
        if key in seen:
            continue
        if known:
            send(movie_message(cinema, movie))
            print(f"New: {movie['title']}")
        seen[key] = {"title": movie["title"], "missed": 0, "dates": movie["dates"]}
        save_seen(seen)  # after each send, so a later failure repeats nothing

    # New days for movies we already know: one message for the whole branch.
    new_days = []
    for key, movie in current.items():
        days = set(movie["dates"]) - set(seen[key].get("dates", []))
        if days:
            new_days.append((movie["title"], days))
    if new_days:
        send(new_days_message(cinema, branch, new_days))
        print(f"New days for {len(new_days)} movies")
    for key, movie in current.items():
        # Keep a day that vanished for now, so its return is not reported as new.
        kept = {d for d in seen[key].get("dates", []) if d >= first_day}
        seen[key] = {
            "title": movie["title"],
            "missed": 0,
            "dates": sorted(kept | set(movie["dates"])),
        }
    save_seen(seen)

    for key in known:
        if key in current:
            continue
        seen[key]["missed"] += 1
        if seen[key]["missed"] >= CHECKS_BEFORE_REMOVED:
            title = seen[key]["title"]
            if title:  # entries from older versions have no title to show
                send(removed_message(cinema, title))
                print(f"Removed: {title}")
            del seen[key]
        save_seen(seen)


def main():
    seen = load_seen()
    failed = False
    for branch in BRANCHES:
        try:
            check_branch(branch, seen)
        except BranchError as error:
            print(f"{branch}: {error}")
            failed = True
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
