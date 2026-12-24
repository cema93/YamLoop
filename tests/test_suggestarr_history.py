import json
import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

import suggestarr_history as history
from tests.conftest import add_movie, add_show, connect


def test_read_titles_marks_unfinished_as_excluded(yamtrack_db, monkeypatch):
    monkeypatch.setattr(history, "YAMTRACK_DB", str(yamtrack_db))
    with sqlite3.connect(yamtrack_db) as con:
        add_movie(con, "Dune", 438631, "Completed", end_date="2024-01-02")
        add_movie(con, "Heat", 949, "In progress")
        add_show(con, "Dark", 70523, "Completed")
        add_show(con, "Lost", 4607, "Dropped")
        add_show(con, "Severance", 95396, "In progress")
        add_movie(con, "Skip", "not-a-number", "Completed")

    titles, counts = history.read_titles()
    assert titles[("438631", "movie")] == ("Dune", "2024-01-02", 0)
    assert titles[("949", "movie")][2] == 1
    assert titles[("70523", "tv")][2] == 0
    assert titles[("4607", "tv")][2] == 1
    assert titles[("95396", "tv")][2] == 1
    assert counts[("movie", "completed")] == 1
    assert counts[("tv", "dropped")] == 1


def test_sync_imports_history_and_drops_pending(yamtrack_db, suggestarr_db, monkeypatch):
    monkeypatch.setattr(history, "YAMTRACK_DB", str(yamtrack_db))
    monkeypatch.setattr(history, "SUGGESTARR_DB", str(suggestarr_db))
    with sqlite3.connect(yamtrack_db) as con:
        add_movie(con, "Dune", 438631, "Completed")
        add_show(con, "Lost", 4607, "Dropped")
    with sqlite3.connect(suggestarr_db) as con:
        con.execute(
            """
            INSERT INTO pending_requests (id, tmdb_id, media_type, status)
            VALUES (1, '438631', 'movie', 'awaiting_approval')
            """
        )
        con.execute(
            """
            INSERT INTO watched_media
                (media_user_identity_id, tmdb_id, media_type, title, source, excluded)
            VALUES (1, '4607', 'tv', 'Lost', 'csv_import', 0)
            """
        )

    history.sync()

    with connect(suggestarr_db) as con:
        rows = {
            (row["tmdb_id"], row["media_type"]): row
            for row in con.execute("SELECT tmdb_id, media_type, title, excluded FROM watched_media")
        }
        pending = con.execute("SELECT COUNT(*) FROM pending_requests").fetchone()[0]
    assert rows[("438631", "movie")]["excluded"] == 0
    assert rows[("4607", "tv")]["excluded"] == 1
    assert pending == 0


def test_sync_skips_when_suggestarr_has_no_users(yamtrack_db, tmp_path, monkeypatch):
    empty = tmp_path / "empty.db"
    with sqlite3.connect(empty) as con:
        con.executescript(
            """
            CREATE TABLE media_user_identities (id INTEGER PRIMARY KEY, provider TEXT);
            CREATE TABLE watched_media (
                media_user_identity_id INTEGER, tmdb_id TEXT, media_type TEXT,
                title TEXT, rating REAL, source TEXT, excluded INTEGER, watched_at TEXT
            );
            CREATE TABLE pending_requests (tmdb_id TEXT, media_type TEXT, status TEXT);
            """
        )
    monkeypatch.setattr(history, "YAMTRACK_DB", str(yamtrack_db))
    monkeypatch.setattr(history, "SUGGESTARR_DB", str(empty))
    history.sync()
    with sqlite3.connect(empty) as con:
        assert con.execute("SELECT COUNT(*) FROM watched_media").fetchone()[0] == 0


def test_plan_approved_adds_planning_once(yamtrack_db, suggestarr_db, tmp_path, monkeypatch):
    state = tmp_path / "planned.json"
    monkeypatch.setattr(history, "YAMTRACK_DB", str(yamtrack_db))
    monkeypatch.setattr(history, "SUGGESTARR_DB", str(suggestarr_db))
    monkeypatch.setattr(history, "PLAN_STATE", state)
    with sqlite3.connect(suggestarr_db) as con:
        con.execute(
            """
            INSERT INTO pending_requests (id, tmdb_id, media_type, status)
            VALUES (10, '438631', 'movie', 'queued')
            """
        )
        con.execute(
            """
            INSERT INTO metadata (media_id, media_type, title, poster_path)
            VALUES ('438631', 'movie', 'Dune', '/dune.jpg')
            """
        )
        con.execute(
            """
            INSERT INTO metadata_translations (media_id, media_type, language, title)
            VALUES ('438631', 'movie', 'ru', 'Дюна')
            """
        )

    history.plan_approved()
    history.plan_approved()

    with connect(yamtrack_db) as con:
        movies = con.execute(
            """
            SELECT i.title, m.status
            FROM app_movie m
            JOIN app_item i ON m.item_id = i.id
            """
        ).fetchall()
    assert [(row["title"], row["status"]) for row in movies] == [("Дюна", "Planning")]
    assert json.loads(state.read_text(encoding="utf-8")) == [10]


def test_plan_approved_does_not_duplicate_existing_title(
    yamtrack_db, suggestarr_db, tmp_path, monkeypatch
):
    monkeypatch.setattr(history, "YAMTRACK_DB", str(yamtrack_db))
    monkeypatch.setattr(history, "SUGGESTARR_DB", str(suggestarr_db))
    monkeypatch.setattr(history, "PLAN_STATE", tmp_path / "planned.json")
    with sqlite3.connect(yamtrack_db) as con:
        add_movie(con, "Dune", 438631, "Completed")
    with sqlite3.connect(suggestarr_db) as con:
        con.execute(
            """
            INSERT INTO pending_requests (id, tmdb_id, media_type, status)
            VALUES (11, '438631', 'movie', 'submitted')
            """
        )

    history.plan_approved()

    with sqlite3.connect(yamtrack_db) as con:
        count = con.execute("SELECT COUNT(*) FROM app_movie").fetchone()[0]
        status = con.execute("SELECT status FROM app_movie").fetchone()[0]
    assert count == 1
    assert status == "Completed"


def test_yamtrack_user_uses_configured_username(yamtrack_db, monkeypatch):
    monkeypatch.setattr(history, "YAMTRACK_USER", "viewer")
    with sqlite3.connect(yamtrack_db) as con:
        con.execute("INSERT INTO users_user (id, username) VALUES (7, 'viewer')")
        assert history.yamtrack_user(con) == 7


def test_yamtrack_user_falls_back_to_first_id(yamtrack_db, monkeypatch):
    with sqlite3.connect(yamtrack_db) as con:
        monkeypatch.setattr(history, "YAMTRACK_USER", "missing")
        assert history.yamtrack_user(con) == 1
        monkeypatch.setattr(history, "YAMTRACK_USER", "")
        assert history.yamtrack_user(con) == 1


def test_sleep_until_hour_uses_next_day_after_target(monkeypatch):
    tz = ZoneInfo("Asia/Jerusalem")
    clock = {"now": datetime(2026, 12, 24, 22, 0, tzinfo=tz)}
    slept = []

    class FakeDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            current = clock["now"]
            return current if tz is None else current.astimezone(tz)

    def fake_sleep(seconds):
        slept.append(seconds)
        clock["now"] = clock["now"] + history.timedelta(seconds=seconds)

    monkeypatch.setattr(history, "datetime", FakeDateTime)
    monkeypatch.setattr(history, "TZ", tz)
    monkeypatch.setattr(history, "SYNC_HOUR", 22)
    monkeypatch.setattr(history.time, "sleep", fake_sleep)
    monkeypatch.setattr(history, "plan_approved", lambda: None)

    history.sleep_until_hour()
    assert slept
    assert sum(slept) == 24 * 3600
