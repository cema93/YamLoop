import sqlite3

import alias_sync
from tests.conftest import add_item, connect


def test_clean_title_matches_sonarr_parse_term():
    assert alias_sync.clean_title("Полярный!") == "полярныи"
    assert alias_sync.clean_title("Ёлки 2") == "елки2"
    assert alias_sync.clean_title("Убойный отпуск") == "убоиныиотпуск"
    assert alias_sync.clean_title("Чёрный Адам") == "черныиадам"


def test_sync_adds_russian_series_and_movie_titles(yamtrack_db, tmp_path, monkeypatch):
    with connect(yamtrack_db) as con:
        add_item(con, "tv", "Полярный", 94947)
        add_item(con, "movie", "Я - легенда", 6479)
        con.commit()

    sonarr_db = tmp_path / "sonarr.db"
    radarr_db = tmp_path / "radarr.db"
    with sqlite3.connect(sonarr_db) as con:
        con.executescript(
            """
            CREATE TABLE Series (TvdbId INTEGER, TmdbId INTEGER, Title TEXT);
            CREATE TABLE SceneMappings (
                Id INTEGER PRIMARY KEY,
                TvdbId INTEGER NOT NULL,
                SeasonNumber INTEGER,
                SearchTerm TEXT NOT NULL,
                ParseTerm TEXT NOT NULL,
                Title TEXT,
                Type TEXT,
                SceneSeasonNumber INTEGER,
                FilterRegex TEXT,
                SceneOrigin TEXT,
                SearchMode INTEGER,
                Comment TEXT
            );
            INSERT INTO Series (TvdbId, TmdbId, Title) VALUES (371490, 94947, 'Polyarnyy');
            """
        )
    with sqlite3.connect(radarr_db) as con:
        con.executescript(
            """
            CREATE TABLE MovieMetadata (Id INTEGER PRIMARY KEY, TmdbId INTEGER, Title TEXT);
            CREATE TABLE Movies (Id INTEGER PRIMARY KEY, MovieMetadataId INTEGER);
            CREATE TABLE MovieTranslations (
                Id INTEGER PRIMARY KEY,
                Title TEXT,
                CleanTitle TEXT,
                Overview TEXT,
                Language INTEGER NOT NULL,
                MovieMetadataId INTEGER NOT NULL
            );
            INSERT INTO MovieMetadata (Id, TmdbId, Title) VALUES (1, 6479, 'I Am Legend');
            INSERT INTO Movies (Id, MovieMetadataId) VALUES (1, 1);
            """
        )

    monkeypatch.setattr(alias_sync, "YAMTRACK_DB", str(yamtrack_db))
    monkeypatch.setattr(alias_sync, "SONARR_DB", str(sonarr_db))
    monkeypatch.setattr(alias_sync, "RADARR_DB", str(radarr_db))

    titles = alias_sync.yamtrack_titles()
    assert alias_sync.sync_sonarr(titles["tv"]) == 1
    assert alias_sync.sync_radarr(titles["movie"]) == 1
    assert alias_sync.sync_sonarr(titles["tv"]) == 0
    assert alias_sync.sync_radarr(titles["movie"]) == 0

    with sqlite3.connect(sonarr_db) as con:
        row = con.execute("SELECT Title, ParseTerm, Type FROM SceneMappings").fetchone()
    assert row == ("Полярный", "полярныи", "LocalAlias")

    with sqlite3.connect(radarr_db) as con:
        row = con.execute(
            "SELECT Title, CleanTitle, Language FROM MovieTranslations"
        ).fetchone()
    assert row == ("Я - легенда", "ялегенда", 11)


def test_sync_adds_alias_when_sonarr_has_no_tmdb_id(yamtrack_db, tmp_path, monkeypatch):
    with connect(yamtrack_db) as con:
        add_item(con, "tv", "Тайный город", 318009)
        con.commit()

    sonarr_db = tmp_path / "sonarr.db"
    with sqlite3.connect(sonarr_db) as con:
        con.executescript(
            """
            CREATE TABLE Series (TvdbId INTEGER, TmdbId INTEGER, Title TEXT);
            CREATE TABLE SceneMappings (
                Id INTEGER PRIMARY KEY,
                TvdbId INTEGER NOT NULL,
                SeasonNumber INTEGER,
                SearchTerm TEXT NOT NULL,
                ParseTerm TEXT NOT NULL,
                Title TEXT,
                Type TEXT,
                SceneSeasonNumber INTEGER,
                FilterRegex TEXT,
                SceneOrigin TEXT,
                SearchMode INTEGER,
                Comment TEXT
            );
            INSERT INTO Series (TvdbId, TmdbId, Title) VALUES (472506, 0, 'Secret City');
            """
        )

    monkeypatch.setattr(alias_sync, "YAMTRACK_DB", str(yamtrack_db))
    monkeypatch.setattr(alias_sync, "SONARR_DB", str(sonarr_db))
    monkeypatch.setattr(alias_sync, "tmdb_id_for_tvdb", lambda tvdb_id: 318009)

    titles = alias_sync.yamtrack_titles()
    assert alias_sync.sync_sonarr(titles["tv"]) == 1
    with sqlite3.connect(sonarr_db) as con:
        row = con.execute("SELECT Title, ParseTerm, Type FROM SceneMappings").fetchone()
    assert row == ("Тайный город", "таиныигород", "LocalAlias")


def test_sync_rewrites_stale_parse_term(yamtrack_db, tmp_path, monkeypatch):
    with connect(yamtrack_db) as con:
        add_item(con, "tv", "Полярный", 94947)
        con.commit()

    sonarr_db = tmp_path / "sonarr.db"
    with sqlite3.connect(sonarr_db) as con:
        con.executescript(
            """
            CREATE TABLE Series (TvdbId INTEGER, TmdbId INTEGER, Title TEXT);
            CREATE TABLE SceneMappings (
                Id INTEGER PRIMARY KEY,
                TvdbId INTEGER NOT NULL,
                SeasonNumber INTEGER,
                SearchTerm TEXT NOT NULL,
                ParseTerm TEXT NOT NULL,
                Title TEXT,
                Type TEXT,
                SceneSeasonNumber INTEGER,
                FilterRegex TEXT,
                SceneOrigin TEXT,
                SearchMode INTEGER,
                Comment TEXT
            );
            INSERT INTO Series (TvdbId, TmdbId, Title) VALUES (371490, 94947, 'Polyarnyy');
            INSERT INTO SceneMappings
                (TvdbId, SearchTerm, ParseTerm, Title, Type, SceneSeasonNumber, Comment)
            VALUES (371490, 'Полярный', 'полярный', 'Полярный', 'LocalAlias', -1, 'Yamtrack Russian title');
            """
        )

    monkeypatch.setattr(alias_sync, "YAMTRACK_DB", str(yamtrack_db))
    monkeypatch.setattr(alias_sync, "SONARR_DB", str(sonarr_db))

    titles = alias_sync.yamtrack_titles()
    assert alias_sync.sync_sonarr(titles["tv"]) == 1
    assert alias_sync.sync_sonarr(titles["tv"]) == 0

    with sqlite3.connect(sonarr_db) as con:
        row = con.execute("SELECT Title, ParseTerm FROM SceneMappings").fetchone()
    assert row == ("Полярный", "полярныи")
