import sqlite3
from pathlib import Path

import pytest


YAMTRACK_SCHEMA = """
CREATE TABLE users_user (
    id INTEGER PRIMARY KEY,
    username TEXT NOT NULL
);
CREATE TABLE app_item (
    id INTEGER PRIMARY KEY,
    media_type TEXT NOT NULL,
    title TEXT NOT NULL,
    image TEXT NOT NULL DEFAULT '',
    season_number INTEGER,
    episode_number INTEGER,
    source TEXT NOT NULL,
    media_id TEXT NOT NULL
);
CREATE TABLE app_movie (
    id INTEGER PRIMARY KEY,
    score REAL,
    status TEXT NOT NULL,
    end_date TEXT,
    notes TEXT NOT NULL DEFAULT '',
    user_id INTEGER NOT NULL,
    start_date TEXT,
    progress INTEGER NOT NULL DEFAULT 0,
    item_id INTEGER NOT NULL,
    progressed_at TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT ''
);
CREATE TABLE app_tv (
    id INTEGER PRIMARY KEY,
    score REAL,
    notes TEXT NOT NULL DEFAULT '',
    user_id INTEGER NOT NULL,
    status TEXT NOT NULL,
    item_id INTEGER NOT NULL,
    created_at TEXT NOT NULL DEFAULT ''
);
CREATE TABLE app_season (
    id INTEGER PRIMARY KEY,
    status TEXT NOT NULL,
    related_tv_id INTEGER NOT NULL,
    item_id INTEGER NOT NULL
);
"""

SUGGESTARR_SCHEMA = """
CREATE TABLE media_user_identities (
    id INTEGER PRIMARY KEY,
    provider TEXT NOT NULL
);
CREATE TABLE watched_media (
    id INTEGER PRIMARY KEY,
    media_user_identity_id INTEGER NOT NULL,
    tmdb_id TEXT NOT NULL,
    media_type TEXT NOT NULL,
    title TEXT,
    rating REAL,
    source TEXT,
    excluded INTEGER NOT NULL DEFAULT 0,
    watched_at TEXT,
    updated_at TEXT,
    UNIQUE (media_user_identity_id, tmdb_id, media_type)
);
CREATE TABLE pending_requests (
    id INTEGER PRIMARY KEY,
    tmdb_id TEXT,
    media_type TEXT,
    status TEXT
);
CREATE TABLE metadata (
    media_id TEXT,
    media_type TEXT,
    title TEXT,
    poster_path TEXT
);
CREATE TABLE metadata_translations (
    media_id TEXT,
    media_type TEXT,
    language TEXT,
    title TEXT
);
"""


def connect(path):
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    return con


@pytest.fixture
def yamtrack_db(tmp_path):
    path = tmp_path / "yamtrack.sqlite3"
    with sqlite3.connect(path) as con:
        con.executescript(YAMTRACK_SCHEMA)
        con.execute("INSERT INTO users_user (id, username) VALUES (1, 'cema93')")
    return path


@pytest.fixture
def suggestarr_db(tmp_path):
    path = tmp_path / "requests.db"
    with sqlite3.connect(path) as con:
        con.executescript(SUGGESTARR_SCHEMA)
        con.execute(
            "INSERT INTO media_user_identities (id, provider) VALUES (1, 'jellyfin')"
        )
    return path


def add_item(con, media_type, title, media_id, source="tmdb", season_number=None):
    cursor = con.execute(
        """
        INSERT INTO app_item
            (media_type, title, image, season_number, episode_number, source, media_id)
        VALUES (?, ?, '', ?, NULL, ?, ?)
        """,
        (media_type, title, season_number, source, str(media_id)),
    )
    return cursor.lastrowid


def add_movie(con, title, media_id, status, user_id=1, end_date=None):
    item_id = add_item(con, "movie", title, media_id)
    con.execute(
        """
        INSERT INTO app_movie (status, end_date, user_id, item_id)
        VALUES (?, ?, ?, ?)
        """,
        (status, end_date, user_id, item_id),
    )


def add_show(con, title, media_id, status, user_id=1):
    item_id = add_item(con, "tv", title, media_id)
    cursor = con.execute(
        """
        INSERT INTO app_tv (user_id, status, item_id)
        VALUES (?, ?, ?)
        """,
        (user_id, status, item_id),
    )
    return cursor.lastrowid


def add_season(con, tv_id, media_id, season_number, status):
    item_id = add_item(
        con, "season", f"Season {season_number}", media_id, season_number=season_number
    )
    con.execute(
        """
        INSERT INTO app_season (status, related_tv_id, item_id)
        VALUES (?, ?, ?)
        """,
        (status, tv_id, item_id),
    )


@pytest.fixture
def project_root():
    return Path(__file__).resolve().parents[1]
