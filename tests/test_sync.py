import sqlite3
from unittest.mock import Mock, patch

import pytest

import sync
from tests.conftest import add_movie, add_season, add_show, connect


def test_torrent_hash_prefers_download_id():
    assert sync.torrent_hash({"downloadId": "ABC", "torrentInfoHash": "zzz"}) == "abc"
    assert sync.torrent_hash({"torrentInfoHash": "DEF"}) == "def"
    assert sync.torrent_hash({}) is None
    assert sync.torrent_hash(None) is None


def test_norm_title_strips_punctuation_and_yo():
    assert sync.norm_title("Ёлки 2!") == "елки 2"
    assert sync.norm_title("  The   Matrix  ") == "the matrix"
    assert sync.norm_title(None) == ""


def test_local_series_by_title_requires_single_match():
    library = [{"title": "Dark", "tmdbId": 0}]
    assert sync.local_series_by_title(library, "Dark", 70523)["tmdbId"] == 0
    library.append({"title": "DARK", "tmdbId": 70523})
    assert sync.local_series_by_title(library, "Dark", 70523) is None
    assert sync.local_series_by_title(library, "Other", 1) is None


def test_show_tmdb_id_falls_back_to_unique_title():
    by_tmdb = {1399: "completed"}
    by_title = {"игра престолов": [1399], "dark": [70523, 1]}
    assert sync.show_tmdb_id({"tmdbId": 1399, "title": "GoT"}, by_tmdb, by_title) == 1399
    assert sync.show_tmdb_id({"tmdbId": 0, "title": "Игра престолов"}, by_tmdb, by_title) == 1399
    assert sync.show_tmdb_id({"tmdbId": 0, "title": "Dark"}, by_tmdb, by_title) is None
    assert sync.show_tmdb_id({"tmdbId": 42, "title": "Other"}, by_tmdb, by_title) is None
    assert sync.show_tmdb_id(
        {"tmdbId": 0, "tvdbId": 472506, "title": "Secret City"},
        {318009: "in progress"},
        {"тайный город": [318009]},
        {472506: 318009},
    ) == 318009


def test_unmonitor_completed_seasons_only_touches_watched():
    series = {
        "seasons": [
            {"seasonNumber": 1, "monitored": True},
            {"seasonNumber": 2, "monitored": True},
            {"seasonNumber": 3, "monitored": False},
        ]
    }
    assert sync.unmonitor_completed_seasons(series, {1, 3}) == [1]
    assert series["seasons"][0]["monitored"] is False
    assert series["seasons"][1]["monitored"] is True


def test_history_records_paginates_until_total():
    pages = {
        1: {"records": [{"id": 1}, {"id": 2}], "totalRecords": 3},
        2: {"records": [{"id": 3}], "totalRecords": 3},
    }

    def fake_get(url, headers, params, timeout):
        response = Mock()
        response.json.return_value = pages[params["page"]]
        return response

    with patch("sync.requests.get", side_effect=fake_get):
        records = sync.history_records("http://radarr/api/v3/history", {}, {"movieIds": 1})
    assert [item["id"] for item in records] == [1, 2, 3]


def test_history_file_ids_keeps_imported_files():
    payload = {
        "records": [
            {"eventType": "grabbed", "data": {"fileId": "9"}},
            {"eventType": "downloadFolderImported", "data": {"movieFileId": "12"}},
            {"eventType": "downloadFolderImported", "data": {"episodeFileId": "12"}},
            {"eventType": "downloadFolderImported", "data": {"fileId": "x"}},
        ],
        "totalRecords": 4,
    }
    response = Mock()
    response.json.return_value = payload
    with patch("sync.requests.get", return_value=response):
        assert sync.history_file_ids("http://radarr", "key", "ABC") == [12]


def test_planned_and_completed_queries(yamtrack_db, monkeypatch):
    monkeypatch.setattr(sync, "DB_PATH", str(yamtrack_db))
    with sqlite3.connect(yamtrack_db) as con:
        add_movie(con, "Dune", 438631, "Planning")
        add_movie(con, "Arrival", 329865, "Completed")
        add_movie(con, "Heat", 949, "In progress")
        tv_id = add_show(con, "Dark", 70523, "In progress")
        add_season(con, tv_id, 70523, 1, "Completed")
        add_season(con, tv_id, 70523, 2, "In progress")
        add_show(con, "Lost", 4607, "Completed")

    movies = sync.get_planned_items("app_movie")
    shows = sync.get_planned_items("app_tv")
    assert {(item[1], item[2]) for item in movies} == {("438631", "Dune"), ("949", "Heat")}
    assert shows == [("tmdb", "70523", "Dark")]
    assert sync.completed_movie_ids() == {329865}
    by_tmdb, by_title = sync.yamtrack_shows()
    assert by_tmdb[70523] == "in progress"
    assert by_tmdb[4607] == "completed"
    assert by_title["dark"] == [70523]
    assert sync.completed_season_numbers() == {"70523": {1}}


def test_torrent_tagger_adds_missing_delete_tag():
    torrent = {"hash": "abc", "tags": "keep"}
    session = Mock()
    info = Mock()
    info.json.return_value = [torrent]
    session.get.return_value = info
    post = Mock()
    post.status_code = 200
    session.post.return_value = post

    with patch("sync.requests.Session", return_value=session):
        tagger = sync.TorrentTagger()
        tagger.tag(["ABC", "missing"], "Dune")

    session.post.assert_any_call(
        f"{sync.QBIT_URL}/api/v2/torrents/addTags",
        data={"hashes": "abc", "tags": sync.DELETE_TAG},
        timeout=20,
    )
    assert sync.DELETE_TAG in torrent["tags"]


def test_delete_seeded_torrents_waits_for_ratio():
    torrents = [
        {"hash": "aaa", "name": "low", "tags": sync.DELETE_TAG, "ratio": 1.5},
        {"hash": "bbb", "name": "ready", "tags": sync.DELETE_TAG, "ratio": 2.0},
        {"hash": "ccc", "name": "untagged", "tags": "", "ratio": 3.0},
    ]
    info = Mock()
    info.json.return_value = torrents
    info.raise_for_status.return_value = None
    deleted = Mock()
    deleted.status_code = 200

    with (
        patch("sync.requests.get", return_value=info),
        patch("sync.requests.post", return_value=deleted) as post,
        patch("sync.history_file_ids", return_value=[]),
        patch("sync.delete_library_files"),
    ):
        sync.delete_seeded_torrents()

    post.assert_called_once()
    assert post.call_args.kwargs["data"]["hashes"] == "bbb"
    assert post.call_args.kwargs["data"]["deleteFiles"] == "true"


def test_find_sonarr_series_uses_tmdb_then_title():
    headers = {"X-Api-Key": "k"}
    with patch("sync.sonarr_lookup", return_value=[{"tmdbId": 70523, "tvdbId": 1, "title": "Dark"}]):
        found = sync.find_sonarr_series(headers, 70523, "Dark")
    assert found["tvdbId"] == 1

    lookups = [
        [],
        [{"tmdbId": 0, "tvdbId": 99, "title": "Dark"}],
    ]
    with patch("sync.sonarr_lookup", side_effect=lookups):
        found = sync.find_sonarr_series(headers, 70523, "Dark")
    assert found["tvdbId"] == 99


def test_find_sonarr_series_uses_tvdb_when_tmdb_lookup_misses():
    headers = {"X-Api-Key": "k"}
    lookups = [
        [{"tmdbId": 68126, "tvdbId": 318009, "title": "Norsemen"}],
        [{"tmdbId": 0, "tvdbId": 472506, "title": "Secret City"}],
    ]
    with (
        patch("sync.TMDB_API", "key"),
        patch("sync.tmdb_tvdb_id", return_value=472506),
        patch("sync.sonarr_lookup", side_effect=lookups),
    ):
        found = sync.find_sonarr_series(headers, 318009, "Тайный город")
    assert found["tvdbId"] == 472506
    assert found["title"] == "Secret City"


def test_movie_download_hashes_from_history_and_queue():
    records = [
        {"eventType": "grabbed", "data": {"downloadId": "AAA"}},
        {"eventType": "movieFileDeleted", "data": {"downloadId": "BBB"}},
    ]
    queue = [{"movieId": 7, "downloadId": "CCC"}, {"movieId": 8, "downloadId": "DDD"}]
    with patch("sync.history_records", return_value=records):
        hashes = sync.movie_download_hashes({}, 7, queue)
    assert hashes == {"aaa", "ccc"}


def test_compose_and_env_example(project_root):
    compose = (project_root / "compose.yml").read_text(encoding="utf-8")
    for service in (
        "jellyfin",
        "yamtrack",
        "radarr",
        "sonarr",
        "qbittorrent",
        "yamtrack-sync",
        "suggestarr-history",
    ):
        assert f"  {service}:" in compose
    example = (project_root / ".env.example").read_text(encoding="utf-8")
    for key in ("SECRET=", "YAMTRACK_USER=", "RADARR_API_KEY=", "SONARR_API_KEY=", "TMDB_API=", "DATA_PATH="):
        assert key in example
    gitignore = (project_root / ".gitignore").read_text(encoding="utf-8")
    assert ".env" in gitignore
    assert "config/" in gitignore
