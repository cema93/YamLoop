#!/usr/bin/env python3
"""Keep Russian Yamtrack titles searchable in Sonarr and Radarr.

Sonarr searches the TVDB title, which is often English. Radarr searches the
movie title and translations for the profile language. Yamtrack already stores
the Russian title, so this job copies that title into Sonarr scene mappings and
Radarr Russian translations.
"""

import json
import os
import re
import sqlite3
import time
import unicodedata
import urllib.error
import urllib.request

YAMTRACK_DB = os.getenv("YAMTRACK_DB", "/yamtrack/db/db.sqlite3")
SONARR_DB = os.getenv("SONARR_DB", "/sonarr/sonarr.db")
RADARR_DB = os.getenv("RADARR_DB", "/radarr/radarr.db")
SONARR_URL = os.getenv("SONARR_URL", "http://sonarr:8989")
SONARR_API_KEY = os.getenv("SONARR_API_KEY", "")
TMDB_API = os.getenv("TMDB_API") or os.getenv("TMDB_API_KEY") or ""
INTERVAL = int(os.getenv("SYNC_INTERVAL", "300"))
_TMDB_BY_TVDB = {}
ALIAS_TYPE = "LocalAlias"
RUSSIAN = 11
# Same cleanup Sonarr uses for SceneMappings.ParseTerm: drop punctuation,
# lowercase, then strip accents. Cyrillic й becomes и, ё becomes е.
_SCENE_NOISE = re.compile(
    r"((?:\b|_)(?<!^)([aà](?!$)|an|the|and|or|of)(?!$)(?:\b|_))|\W|_",
    re.IGNORECASE,
)
_PERCENT = re.compile(r"(?<=\d)%")


def connect(path, readonly=False):
    if readonly:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30)
    else:
        con = sqlite3.connect(path, timeout=30)
    con.execute("PRAGMA busy_timeout = 30000")
    return con


def clean_title(title):
    text = title or ""
    if not text.strip():
        return ""
    if re.fullmatch(r"[+-]?\d+", text):
        return text
    text = _PERCENT.sub("percent", text)
    text = _SCENE_NOISE.sub("", text).lower()
    decomposed = unicodedata.normalize("NFD", text)
    stripped = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    return unicodedata.normalize("NFC", stripped)


def tmdb_id_for_tvdb(tvdb_id):
    """У части карточек Sonarr нет TMDB id, а Yamtrack хранит название по TMDB."""
    if not TMDB_API or not tvdb_id:
        return None
    if tvdb_id in _TMDB_BY_TVDB:
        return _TMDB_BY_TVDB[tvdb_id]
    url = (
        f"https://api.themoviedb.org/3/find/{int(tvdb_id)}"
        f"?external_source=tvdb_id&api_key={TMDB_API}"
    )
    try:
        with urllib.request.urlopen(url, timeout=20) as response:
            payload = json.load(response)
    except Exception:
        print(f"[TMDB] не удалось найти TMDB для TVDB {tvdb_id}")
        return None
    results = payload.get("tv_results") or []
    tmdb_id = results[0].get("id") if results else None
    _TMDB_BY_TVDB[tvdb_id] = tmdb_id
    return tmdb_id


def yamtrack_titles():
    titles = {"tv": {}, "movie": {}}
    with connect(YAMTRACK_DB, readonly=True) as con:
        rows = con.execute(
            """
            SELECT media_id, title, media_type
            FROM app_item
            WHERE lower(source) = 'tmdb'
              AND media_type IN ('tv', 'movie')
              AND season_number IS NULL
              AND episode_number IS NULL
            """
        )
        for media_id, title, media_type in rows:
            title = (title or "").strip()
            if media_id and title:
                titles[media_type][str(media_id)] = title
    return titles


def sync_sonarr(titles):
    added = 0
    with connect(SONARR_DB) as con:
        series_rows = con.execute("SELECT TvdbId, TmdbId, Title FROM Series").fetchall()
        mappings = con.execute("SELECT TvdbId, ParseTerm, Title, Type FROM SceneMappings").fetchall()
        by_parse = {}
        for tvdb_id, parse_term, title, mapping_type in mappings:
            by_parse.setdefault(parse_term, []).append((tvdb_id, title, mapping_type))
        for tvdb_id, tmdb_id, series_title in series_rows:
            lookup_id = tmdb_id or tmdb_id_for_tvdb(tvdb_id)
            russian = titles.get(str(lookup_id or ""))
            if not russian or clean_title(russian) == clean_title(series_title):
                continue
            parse_term = clean_title(russian)
            if not parse_term or not tvdb_id:
                continue
            owners = by_parse.get(parse_term) or []
            if any(owner_id != tvdb_id for owner_id, _, _ in owners):
                print(f"[Sonarr] '{russian}' уже указывает на другой сериал")
                continue
            existing = con.execute(
                "SELECT Id, Title, ParseTerm FROM SceneMappings WHERE TvdbId = ? AND Type = ?",
                (tvdb_id, ALIAS_TYPE),
            ).fetchone()
            if existing and existing[1] == russian and existing[2] == parse_term:
                continue
            if existing:
                con.execute(
                    """
                    UPDATE SceneMappings
                    SET SearchTerm = ?, Title = ?, ParseTerm = ?
                    WHERE Id = ?
                    """,
                    (russian, russian, parse_term, existing[0]),
                )
            else:
                con.execute(
                    """
                    INSERT INTO SceneMappings
                        (TvdbId, SeasonNumber, SearchTerm, ParseTerm, Title, Type,
                         SceneSeasonNumber, FilterRegex, SceneOrigin, SearchMode, Comment)
                    VALUES (?, NULL, ?, ?, ?, ?, -1, NULL, NULL, NULL, ?)
                    """,
                    (tvdb_id, russian, parse_term, russian, ALIAS_TYPE, "Yamtrack Russian title"),
                )
            by_parse.setdefault(parse_term, []).append((tvdb_id, russian, ALIAS_TYPE))
            added += 1
            print(f"[Sonarr] {series_title}: поиск также по «{russian}»")
        con.commit()
    return added


def sync_radarr(titles):
    added = 0
    with connect(RADARR_DB) as con:
        movies = con.execute(
            """
            SELECT MovieMetadata.Id, MovieMetadata.TmdbId, MovieMetadata.Title
            FROM Movies
            JOIN MovieMetadata ON MovieMetadata.Id = Movies.MovieMetadataId
            """
        ).fetchall()
        for metadata_id, tmdb_id, movie_title in movies:
            russian = titles.get(str(tmdb_id or ""))
            if not russian or clean_title(russian) == clean_title(movie_title):
                continue
            row = con.execute(
                """
                SELECT Id, Title, CleanTitle FROM MovieTranslations
                WHERE MovieMetadataId = ? AND Language = ?
                """,
                (metadata_id, RUSSIAN),
            ).fetchone()
            clean = clean_title(russian)
            if row and row[1] == russian and row[2] == clean:
                continue
            if row:
                con.execute(
                    "UPDATE MovieTranslations SET Title = ?, CleanTitle = ? WHERE Id = ?",
                    (russian, clean, row[0]),
                )
            else:
                con.execute(
                    """
                    INSERT INTO MovieTranslations (Title, CleanTitle, Overview, Language, MovieMetadataId)
                    VALUES (?, ?, '', ?, ?)
                    """,
                    (russian, clean, RUSSIAN, metadata_id),
                )
            added += 1
            print(f"[Radarr] {movie_title}: поиск также по «{russian}»")
        con.commit()
    return added


def refresh_sonarr_mappings():
    if not SONARR_API_KEY:
        print("[Sonarr] нет ключа API, кэш названий обновится после перезапуска")
        return
    body = json.dumps({"name": "UpdateSceneMapping"}).encode()
    request = urllib.request.Request(
        SONARR_URL.rstrip("/") + "/api/v3/command",
        data=body,
        headers={"X-Api-Key": SONARR_API_KEY, "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = json.load(response)
        print(f"[Sonarr] обновление названий: {payload.get('status')}")
    except urllib.error.HTTPError as error:
        print(f"[Sonarr] не удалось обновить кэш названий: {error.code}")
    except Exception as error:
        print(f"[Sonarr] не удалось обновить кэш названий: {error}")


def sync_once():
    titles = yamtrack_titles()
    sonarr_added = sync_sonarr(titles["tv"])
    radarr_added = sync_radarr(titles["movie"])
    if sonarr_added:
        refresh_sonarr_mappings()
    print(f"добавлено названий: Sonarr {sonarr_added}, Radarr {radarr_added}")
    return sonarr_added, radarr_added


def main():
    print(f"русские названия из Yamtrack, интервал {INTERVAL} с")
    while True:
        try:
            sync_once()
        except Exception as error:
            print(f"названия не обновлены: {error}")
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
