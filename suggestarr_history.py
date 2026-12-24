#!/usr/bin/env python3
"""Copy Yamtrack titles into SuggestArr watch history.

Completed titles are not recommended again, but can still suggest similar ones.
Dropped and in-progress titles are remembered as watched and are not used as
the source of new suggestions. Ratings are left empty. Pending suggestions for
any of these titles are removed.
"""

import json
import os
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

YAMTRACK_DB = os.getenv("YAMTRACK_DB", "/yamtrack/db/db.sqlite3")
SUGGESTARR_DB = os.getenv("SUGGESTARR_DB", "/suggestarr/requests.db")
PLAN_STATE = Path(os.getenv("PLAN_STATE", "/suggestarr/yamtrack-planned.json"))
TZ = ZoneInfo(os.getenv("TZ", "Asia/Jerusalem"))
SYNC_HOUR = int(os.getenv("SYNC_HOUR", "22"))
YAMTRACK_USER = os.getenv("YAMTRACK_USER", "").strip()
APPROVED = ("queued", "submitting", "submitted")

QUERIES = (
    ("movie", "completed", 0, """
        SELECT i.media_id, i.title, m.end_date
        FROM app_movie m
        JOIN app_item i ON m.item_id = i.id
        WHERE lower(i.source) = 'tmdb'
          AND lower(trim(m.status)) = 'completed'
    """),
    ("tv", "completed", 0, """
        SELECT i.media_id, i.title, NULL
        FROM app_tv tv
        JOIN app_item i ON tv.item_id = i.id
        WHERE lower(i.source) = 'tmdb'
          AND i.media_type = 'tv'
          AND lower(trim(tv.status)) = 'completed'
    """),
    ("movie", "in progress", 1, """
        SELECT i.media_id, i.title, m.end_date
        FROM app_movie m
        JOIN app_item i ON m.item_id = i.id
        WHERE lower(i.source) = 'tmdb'
          AND lower(trim(m.status)) = 'in progress'
    """),
    ("tv", "dropped", 1, """
        SELECT i.media_id, i.title, NULL
        FROM app_tv tv
        JOIN app_item i ON tv.item_id = i.id
        WHERE lower(i.source) = 'tmdb'
          AND i.media_type = 'tv'
          AND lower(trim(tv.status)) = 'dropped'
    """),
    ("tv", "in progress", 1, """
        SELECT i.media_id, i.title, NULL
        FROM app_tv tv
        JOIN app_item i ON tv.item_id = i.id
        WHERE lower(i.source) = 'tmdb'
          AND i.media_type = 'tv'
          AND lower(trim(tv.status)) = 'in progress'
    """),
)


def read_titles():
    """Return (tmdb_id, media_type) -> (title, watched_at, excluded)."""
    titles = {}
    counts = {}
    uri = f"file:{YAMTRACK_DB}?mode=ro"
    with sqlite3.connect(uri, uri=True, timeout=30) as db:
        for media_type, status, excluded, query in QUERIES:
            found = 0
            for media_id, title, watched_at in db.execute(query):
                tmdb_id = str(media_id or "").strip()
                name = str(title or "").strip()[:500]
                if not tmdb_id.isdigit() or not name:
                    continue
                when = str(watched_at).strip() if watched_at else None
                current = titles.get((tmdb_id, media_type))
                if current and current[2] == 1:
                    continue
                titles[(tmdb_id, media_type)] = (name, when or None, excluded)
                found += 1
            counts[(media_type, status)] = found
    return titles, counts


def identities(db):
    return [
        row[0]
        for row in db.execute(
            "SELECT id FROM media_user_identities WHERE provider = 'jellyfin' ORDER BY id"
        )
    ]


def sync():
    titles, counts = read_titles()
    added = 0
    hidden = 0
    removed = 0
    with sqlite3.connect(SUGGESTARR_DB, timeout=30) as db:
        db.execute("PRAGMA busy_timeout = 30000")
        users = identities(db)
        if not users:
            print("в SuggestArr нет пользователей Jellyfin, загрузка пропущена")
            return
        for user_id in users:
            for (tmdb_id, media_type), (title, watched_at, excluded) in titles.items():
                cursor = db.execute(
                    """
                    INSERT OR IGNORE INTO watched_media
                        (media_user_identity_id, tmdb_id, media_type, title,
                         rating, source, excluded, watched_at)
                    VALUES (?, ?, ?, ?, NULL, 'csv_import', ?, ?)
                    """,
                    (user_id, tmdb_id, media_type, title, excluded, watched_at),
                )
                added += cursor.rowcount
                if excluded:
                    cursor = db.execute(
                        """
                        UPDATE watched_media
                        SET excluded = 1, updated_at = CURRENT_TIMESTAMP
                        WHERE media_user_identity_id = ?
                          AND tmdb_id = ?
                          AND media_type = ?
                          AND excluded = 0
                        """,
                        (user_id, tmdb_id, media_type),
                    )
                    hidden += cursor.rowcount
        for tmdb_id, media_type in titles:
            cursor = db.execute(
                """
                DELETE FROM pending_requests
                WHERE status = 'awaiting_approval'
                  AND tmdb_id = ?
                  AND media_type = ?
                """,
                (tmdb_id, media_type),
            )
            removed += cursor.rowcount
        db.commit()
    print(
        "Yamtrack: "
        f"просмотренных фильмов {counts.get(('movie', 'completed'), 0)}, "
        f"сериалов {counts.get(('tv', 'completed'), 0)}, "
        f"брошенных {counts.get(('tv', 'dropped'), 0)}, "
        f"недосмотренных {counts.get(('tv', 'in progress'), 0) + counts.get(('movie', 'in progress'), 0)}. "
        f"Добавлено {added}, убрано из рекомендаций {removed}"
    )


def yamtrack_user(db):
    if YAMTRACK_USER:
        row = db.execute(
            "SELECT id FROM users_user WHERE username = ?",
            (YAMTRACK_USER,),
        ).fetchone()
        if row:
            return row[0]
    return 1


def suggestion_label(db, tmdb_id, media_type):
    translated = db.execute(
        """
        SELECT title FROM metadata_translations
        WHERE media_id = ? AND media_type = ? AND language = 'ru'
        """,
        (tmdb_id, media_type),
    ).fetchone()
    meta = db.execute(
        "SELECT title, poster_path FROM metadata WHERE media_id = ? AND media_type = ?",
        (tmdb_id, media_type),
    ).fetchone()
    title = (translated[0] if translated and translated[0] else None) or (meta[0] if meta else None)
    image = meta[1] if meta and meta[1] else ""
    if len(image) > 200:
        image = ""
    return (title or f"TMDB {tmdb_id}")[:500], image


def remember_planned(seen):
    PLAN_STATE.write_text(json.dumps(sorted(seen)), encoding="utf-8")


def plan_approved():
    """Add titles approved in SuggestArr to Yamtrack as Planning."""
    try:
        seen = set(json.loads(PLAN_STATE.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError):
        seen = set()
    uri = f"file:{SUGGESTARR_DB}?mode=ro"
    with sqlite3.connect(uri, uri=True, timeout=30) as source:
        rows = source.execute(
            f"""
            SELECT id, tmdb_id, media_type
            FROM pending_requests
            WHERE status IN ({",".join("?" for _ in APPROVED)})
            """,
            APPROVED,
        ).fetchall()
        pending = []
        for row_id, tmdb_id, media_type in rows:
            if row_id in seen or media_type not in ("movie", "tv"):
                continue
            tmdb_id = str(tmdb_id or "").strip()
            if not tmdb_id.isdigit():
                seen.add(row_id)
                continue
            pending.append((row_id, tmdb_id, media_type, *suggestion_label(source, tmdb_id, media_type)))
    if not pending and not PLAN_STATE.exists():
        remember_planned(seen)
        return
    if not pending:
        return
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    with sqlite3.connect(YAMTRACK_DB, timeout=30) as target:
        target.execute("PRAGMA busy_timeout = 30000")
        user_id = yamtrack_user(target)
        for row_id, tmdb_id, media_type, title, image in pending:
            existing = target.execute(
                f"""
                SELECT t.status
                FROM {"app_movie" if media_type == "movie" else "app_tv"} t
                JOIN app_item i ON i.id = t.item_id
                WHERE t.user_id = ?
                  AND i.media_id = ?
                  AND i.source = 'tmdb'
                  AND i.media_type = ?
                  AND i.season_number IS NULL
                  AND i.episode_number IS NULL
                """,
                (user_id, tmdb_id, media_type),
            ).fetchone()
            if existing:
                print(f"уже в Yamtrack ({existing[0]}): {title}")
                seen.add(row_id)
                continue
            item = target.execute(
                """
                SELECT id FROM app_item
                WHERE media_id = ? AND source = 'tmdb' AND media_type = ?
                  AND season_number IS NULL AND episode_number IS NULL
                """,
                (tmdb_id, media_type),
            ).fetchone()
            if item:
                item_id = item[0]
            else:
                cursor = target.execute(
                    """
                    INSERT INTO app_item
                        (media_type, title, image, season_number, episode_number, source, media_id)
                    VALUES (?, ?, ?, NULL, NULL, 'tmdb', ?)
                    """,
                    (media_type, title, image, tmdb_id),
                )
                item_id = cursor.lastrowid
            if media_type == "movie":
                target.execute(
                    """
                    INSERT INTO app_movie
                        (score, status, end_date, notes, user_id, start_date,
                         progress, item_id, progressed_at, created_at)
                    VALUES (NULL, 'Planning', NULL, '', ?, NULL, 0, ?, ?, ?)
                    """,
                    (user_id, item_id, now, now),
                )
            else:
                target.execute(
                    """
                    INSERT INTO app_tv (score, notes, user_id, status, item_id, created_at)
                    VALUES (NULL, '', ?, 'Planning', ?, ?)
                    """,
                    (user_id, item_id, now),
                )
            seen.add(row_id)
            print(f"в Yamtrack «планирую»: {title}")
        target.commit()
    remember_planned(seen)


def sleep_until_hour():
    now = datetime.now(TZ)
    target = now.replace(hour=SYNC_HOUR, minute=0, second=0, microsecond=0)
    if now >= target:
        target += timedelta(days=1)
    print(f"следующая загрузка {target.strftime('%Y-%m-%d %H:%M')}")
    remaining = (target - now).total_seconds()
    while remaining > 0:
        time.sleep(min(remaining, 60))
        try:
            plan_approved()
        except Exception as error:
            print(f"подтверждение не перенесено в Yamtrack: {error}")
        remaining = (target - datetime.now(TZ)).total_seconds()


def main():
    if not 0 <= SYNC_HOUR <= 23:
        raise SystemExit("SYNC_HOUR должен быть от 0 до 23")
    print(f"загрузка истории Yamtrack в SuggestArr каждый день в {SYNC_HOUR:02d}:00")
    print("подтверждённые рекомендации добавляются в Yamtrack как «планирую»")
    while True:
        try:
            plan_approved()
        except Exception as error:
            print(f"подтверждение не перенесено в Yamtrack: {error}")
        try:
            sync()
        except Exception as error:
            print(f"загрузка не выполнена: {error}")
        sleep_until_hour()


if __name__ == "__main__":
    main()
