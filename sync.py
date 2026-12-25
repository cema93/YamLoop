#!/usr/bin/env python3
"""Sync Yamtrack into Radarr and Sonarr.

Planning and In progress items are added. Completed movies and completed
seasons are removed from monitoring, and their qBittorrent downloads are tagged
«можно удалять». Once its ratio reaches 2, the torrent and both hardlinked
copies of its files are deleted. A series marked Completed is unmonitored
as a whole.
"""

import os
import sqlite3
import time
import urllib.parse
import requests

DB_PATH = os.getenv("YAMTRACK_DB", "/yamtrack/db/db.sqlite3")
RADARR_URL = os.getenv("RADARR_URL", "http://radarr:7878")
RADARR_API_KEY = os.getenv("RADARR_API_KEY")
SONARR_URL = os.getenv("SONARR_URL", "http://sonarr:8989")
SONARR_API_KEY = os.getenv("SONARR_API_KEY")
TMDB_API = os.getenv("TMDB_API") or os.getenv("TMDB_API_KEY") or ""
INTERVAL = int(os.getenv("SYNC_INTERVAL", 300))
_TVDB_CACHE = {}
QBIT_URL = os.getenv("QBITTORRENT_URL", "http://qbittorrent:8080")
DELETE_TAG = "можно удалять"
MIN_SHARE_RATIO = 2.0

SYNC_STATUSES = ("planning", "plan to watch", "plan_to_watch", "planned", "in progress")

def torrent_hash(data):
    value = (data or {}).get("downloadId") or (data or {}).get("torrentInfoHash")
    return str(value).lower() if value else None

def history_records(url, headers, params):
    records = []
    page = 1
    while page <= 15:
        query = dict(params)
        query.update({"page": page, "pageSize": 200, "sortKey": "date", "sortDirection": "descending"})
        data = requests.get(url, headers=headers, params=query, timeout=30).json()
        batch = data.get("records") or []
        records.extend(batch)
        total = data.get("totalRecords") or 0
        if not batch or len(records) >= total:
            break
        page += 1
    return records

def load_queue(url, headers):
    records = []
    page = 1
    while page <= 10:
        try:
            data = requests.get(
                f"{url}/api/v3/queue",
                headers=headers,
                params={"page": page, "pageSize": 200},
                timeout=30,
            ).json()
        except Exception as error:
            print(f"[sync] очередь {url} недоступна: {error}")
            return records
        batch = data.get("records") or []
        records.extend(batch)
        total = data.get("totalRecords") or 0
        if not batch or len(records) >= total:
            break
        page += 1
    return records

class TorrentTagger:
    def __init__(self):
        self.session = requests.Session()
        self.by_hash = {}
        self.ready = False
        try:
            response = self.session.get(f"{QBIT_URL}/api/v2/torrents/info", timeout=20)
            response.raise_for_status()
            self.by_hash = {item["hash"].lower(): item for item in response.json()}
            self.ready = True
        except Exception as error:
            print(f"[qBittorrent] недоступен: {error}")

    def tag(self, hashes, label):
        if not self.ready:
            return
        pending = []
        for download_hash in {str(item).lower() for item in hashes if item}:
            torrent = self.by_hash.get(download_hash)
            if not torrent:
                continue
            tags = [part.strip() for part in (torrent.get("tags") or "").split(",") if part.strip()]
            if DELETE_TAG not in tags:
                pending.append(download_hash)
        if not pending:
            return
        try:
            self.session.post(f"{QBIT_URL}/api/v2/torrents/createTags", data={"tags": DELETE_TAG}, timeout=20)
            response = self.session.post(
                f"{QBIT_URL}/api/v2/torrents/addTags",
                data={"hashes": "|".join(pending), "tags": DELETE_TAG},
                timeout=20,
            )
        except Exception as error:
            print(f"[qBittorrent] не удалось пометить '{label}': {error}")
            return
        if response.status_code != 200:
            print(f"[qBittorrent] '{label}' метка не поставлена: {response.status_code}")
            return
        for download_hash in pending:
            torrent = self.by_hash[download_hash]
            current = torrent.get("tags") or ""
            torrent["tags"] = f"{current}, {DELETE_TAG}" if current else DELETE_TAG
        print(f"[qBittorrent] '{label}': метка «{DELETE_TAG}» на {len(pending)} торрентах")

def history_file_ids(url, api_key, download_id):
    """Файлы библиотеки, импортированные из этого торрента."""
    if not api_key:
        return []
    headers = {"X-Api-Key": api_key}
    records = []
    page = 1
    while page <= 10:
        data = requests.get(
            f"{url}/api/v3/history",
            headers=headers,
            params={"downloadId": download_id, "page": page, "pageSize": 100},
            timeout=30,
        ).json()
        batch = data.get("records") or []
        records.extend(batch)
        total = data.get("totalRecords") or 0
        if not batch or len(records) >= total:
            break
        page += 1
    file_ids = []
    for record in records:
        if record.get("eventType") != "downloadFolderImported":
            continue
        data = record.get("data") or {}
        file_id = data.get("fileId") or data.get("movieFileId") or data.get("episodeFileId")
        if str(file_id).isdigit():
            file_ids.append(int(file_id))
    return sorted(set(file_ids))

def delete_library_files(url, api_key, endpoint, file_ids):
    if not api_key or not file_ids:
        return
    headers = {"X-Api-Key": api_key}
    for file_id in file_ids:
        try:
            response = requests.delete(
                f"{url}/api/v3/{endpoint}/{file_id}",
                headers=headers,
                timeout=30,
            )
        except Exception as error:
            print(f"[sync] не удалось удалить {endpoint} {file_id}: {error}")
            continue
        if response.status_code not in (200, 202, 204, 404):
            print(f"[sync] {endpoint} {file_id}: {response.status_code} {response.text[:200]}")

def delete_seeded_torrents():
    """Метка «можно удалять» и рейтинг не ниже 2: убрать из раздачи и удалить файлы."""
    try:
        response = requests.get(f"{QBIT_URL}/api/v2/torrents/info", timeout=20)
        response.raise_for_status()
        torrents = response.json()
    except Exception as error:
        print(f"[qBittorrent] недоступен: {error}")
        return
    doomed = []
    for torrent in torrents:
        tags = [part.strip() for part in (torrent.get("tags") or "").split(",") if part.strip()]
        if DELETE_TAG not in tags:
            continue
        try:
            ratio = float(torrent.get("ratio"))
        except (TypeError, ValueError):
            continue
        if ratio >= MIN_SHARE_RATIO:
            doomed.append(torrent)
    if not doomed:
        return
    library_files = []
    for torrent in doomed:
        download_id = torrent["hash"].upper()
        try:
            series_files = history_file_ids(SONARR_URL, SONARR_API_KEY, download_id)
            movie_files = history_file_ids(RADARR_URL, RADARR_API_KEY, download_id)
        except Exception as error:
            print(f"[sync] история '{torrent.get('name')}' недоступна: {error}")
            series_files, movie_files = [], []
        library_files.append((series_files, movie_files))
    try:
        response = requests.post(
            f"{QBIT_URL}/api/v2/torrents/delete",
            data={"hashes": "|".join(torrent["hash"] for torrent in doomed), "deleteFiles": "true"},
            timeout=60,
        )
    except Exception as error:
        print(f"[qBittorrent] не удалось удалить торренты: {error}")
        return
    if response.status_code != 200:
        print(f"[qBittorrent] удаление не выполнено: {response.status_code} {response.text[:200]}")
        return
    for torrent, (series_files, movie_files) in zip(doomed, library_files):
        delete_library_files(SONARR_URL, SONARR_API_KEY, "episodefile", series_files)
        delete_library_files(RADARR_URL, RADARR_API_KEY, "moviefile", movie_files)
        print(
            f"[qBittorrent] удалён вместе с файлами '{torrent.get('name')}' "
            f"рейтинг={float(torrent.get('ratio')):.2f}"
        )

def api_json(url, headers, params=None):
    response = requests.get(url, headers=headers, params=params, timeout=20)
    response.raise_for_status()
    return response.json()

def api_list(url, headers, params=None):
    data = api_json(url, headers, params)
    if isinstance(data, list):
        return data
    print(f"[sync] ожидался список от {url}: {str(data)[:200]}")
    return []

def norm_title(title):
    text = (title or "").casefold().replace("ё", "е")
    text = "".join(ch if ch.isalnum() or ch.isspace() else " " for ch in text)
    return " ".join(text.split())

def sonarr_lookup(headers, term):
    return api_list(f"{SONARR_URL}/api/v3/series/lookup", headers, {"term": term})

def tmdb_tvdb_id(tmdb_id):
    """TVDB id сериала. У этой версии Sonarr поиск tmdb: часто пустой или попадает в чужой TVDB id."""
    if not TMDB_API or not tmdb_id:
        return None
    if tmdb_id in _TVDB_CACHE:
        return _TVDB_CACHE[tmdb_id]
    try:
        response = requests.get(
            f"https://api.themoviedb.org/3/tv/{int(tmdb_id)}/external_ids",
            params={"api_key": TMDB_API},
            timeout=20,
        )
        response.raise_for_status()
        tvdb_id = response.json().get("tvdb_id")
    except Exception:
        print(f"[TMDB] не удалось получить TVDB для {tmdb_id}")
        return None
    tvdb_id = int(tvdb_id) if tvdb_id else None
    _TVDB_CACHE[tmdb_id] = tvdb_id
    return tvdb_id

def library_series_by_tvdb(library, tmdb_id):
    tvdb_id = tmdb_tvdb_id(tmdb_id)
    if not tvdb_id:
        return None
    matches = [series for series in library if series.get("tvdbId") == tvdb_id]
    if len(matches) == 1:
        return matches[0]
    return None

def local_series_by_title(library, title, tmdb_id):
    """Сериал уже в Sonarr, но у карточки Skyhook нет TMDB id."""
    want = norm_title(title)
    if not want:
        return None
    candidates = [
        series for series in library
        if norm_title(series.get("title")) == want
        and series.get("tmdbId") in (0, None, tmdb_id)
    ]
    if len(candidates) == 1:
        return candidates[0]
    return None

def find_sonarr_series(headers, tmdb_id, title):
    """Карточка с тем же TMDB id. Иначе TVDB id из TMDB, затем точное название без TMDB."""
    by_id = sonarr_lookup(headers, f"tmdb:{tmdb_id}")
    match = next((series for series in by_id if series.get("tmdbId") == tmdb_id), None)
    if match:
        return match

    tvdb_id = tmdb_tvdb_id(tmdb_id)
    if tvdb_id:
        by_tvdb = sonarr_lookup(headers, f"tvdb:{tvdb_id}")
        match = next((series for series in by_tvdb if series.get("tvdbId") == tvdb_id), None)
        if match:
            print(f"[Sonarr] '{title}' (TMDB:{tmdb_id}) найден по TVDB:{tvdb_id}")
            return match

    by_title = sonarr_lookup(headers, title) if title else []
    match = next((series for series in by_title if series.get("tmdbId") == tmdb_id), None)
    if match:
        return match

    want = norm_title(title)
    exact = [
        series for series in by_title
        if norm_title(series.get("title")) == want
        and series.get("tmdbId") in (0, None)
        and series.get("tvdbId") not in (None, 0, tmdb_id)
    ]
    if len(exact) == 1:
        chosen = exact[0]
        print(
            f"[Sonarr] '{title}' (TMDB:{tmdb_id}) без ссылки TMDB в TVDB, "
            f"по названию tvdb:{chosen.get('tvdbId')}"
        )
        return chosen

    print(f"[Sonarr] Не найден '{title}' (TMDB:{tmdb_id})")
    return None

def read_rows(query):
    uri = f"file:{urllib.parse.quote(DB_PATH)}?mode=ro"
    with sqlite3.connect(uri, uri=True, timeout=30) as con:
        con.execute("PRAGMA busy_timeout = 30000")
        return con.execute(query).fetchall()

def completed_movie_ids():
    rows = read_rows(
        """
        SELECT i.media_id
        FROM app_movie m
        JOIN app_item i ON m.item_id = i.id
        WHERE lower(i.source) = 'tmdb'
          AND lower(trim(m.status)) = 'completed'
        """
    )
    return {int(media_id) for (media_id,) in rows if str(media_id).isdigit()}

def yamtrack_shows():
    """TMDB id -> статус сериала. Отдельно точное название для карточек Sonarr без TMDB."""
    rows = read_rows(
        """
        SELECT i.media_id, i.title, tv.status
        FROM app_tv tv
        JOIN app_item i ON tv.item_id = i.id
        WHERE lower(i.source) = 'tmdb'
        """
    )
    by_tmdb = {}
    by_title = {}
    for media_id, title, status in rows:
        if not str(media_id).isdigit():
            continue
        tmdb_id = int(media_id)
        by_tmdb[tmdb_id] = (status or "").strip().lower()
        key = norm_title(title)
        if key:
            by_title.setdefault(key, []).append(tmdb_id)
    return by_tmdb, by_title

def show_tmdb_id(series, by_tmdb, by_title, by_tvdb=None):
    tmdb_id = series.get("tmdbId") or 0
    if tmdb_id in by_tmdb:
        return tmdb_id
    if tmdb_id:
        return None
    mapped = (by_tvdb or {}).get(series.get("tvdbId"))
    if mapped in by_tmdb:
        return mapped
    matches = by_title.get(norm_title(series.get("title")), [])
    if len(matches) == 1:
        return matches[0]
    return None

def yamtrack_tvdb_map(by_tmdb):
    mapping = {}
    for tmdb_id in by_tmdb:
        tvdb_id = tmdb_tvdb_id(tmdb_id)
        if tvdb_id:
            mapping[tvdb_id] = tmdb_id
    return mapping

def completed_season_numbers():
    """Номера сезонов со статусом Completed, в том числе у уже досмотренного сериала."""
    rows = read_rows(
        """
        SELECT i.media_id, s_item.season_number, s.status
        FROM app_tv tv
        JOIN app_item i ON tv.item_id = i.id
        JOIN app_season s ON s.related_tv_id = tv.id
        JOIN app_item s_item ON s.item_id = s_item.id
        WHERE lower(i.source) = 'tmdb'
        """
    )
    result = {}
    for media_id, season_number, season_status in rows:
        if not season_status or season_status.strip().lower() != "completed":
            continue
        try:
            number = int(season_number)
        except (TypeError, ValueError):
            continue
        result.setdefault(str(media_id), set()).add(number)
    return result

def unmonitor_completed_seasons(series, completed):
    changed = []
    for season in series.get("seasons") or []:
        number = season.get("seasonNumber")
        if number in completed and season.get("monitored"):
            season["monitored"] = False
            changed.append(number)
    return sorted(changed)

def get_planned_items(table_name):
    uri = f"file:{urllib.parse.quote(DB_PATH)}?mode=ro"
    with sqlite3.connect(uri, uri=True, timeout=30) as con:
        con.execute("PRAGMA busy_timeout = 30000")
        query = f"""
            SELECT i.source, i.media_id, i.title, t.status
            FROM {table_name} t
            JOIN app_item i ON t.item_id = i.id
        """
        rows = con.execute(query).fetchall()
    result = []
    for source, media_id, title, status in rows:
        if status and status.strip().lower() in SYNC_STATUSES:
            result.append((source, str(media_id), title))
    return result

def movie_download_hashes(headers, movie_id, queue):
    try:
        records = history_records(f"{RADARR_URL}/api/v3/history", headers, {"movieIds": movie_id})
    except Exception as error:
        print(f"[Radarr] история фильма {movie_id} недоступна: {error}")
        records = []
    hashes = set()
    for record in records:
        if record.get("eventType") not in ("grabbed", "downloadFolderImported"):
            continue
        download_id = torrent_hash(record.get("data"))
        if download_id:
            hashes.add(download_id)
    for item in queue:
        if item.get("movieId") == movie_id and item.get("downloadId"):
            hashes.add(str(item["downloadId"]).lower())
    return hashes

def unmonitor_watched_movies(headers, library):
    completed = completed_movie_ids()
    tagger = TorrentTagger()
    queue = load_queue(RADARR_URL, headers)
    for movie in library:
        if movie.get("tmdbId") not in completed:
            continue
        if movie.get("monitored"):
            movie["monitored"] = False
            try:
                response = requests.put(
                    f"{RADARR_URL}/api/v3/movie/{movie['id']}",
                    json=movie,
                    headers=headers,
                    timeout=20,
                )
                print(f"[Radarr] '{movie.get('title')}' снят с мониторинга -> {response.status_code}")
                if response.status_code not in (200, 202):
                    print(f"[Radarr] ответ: {response.text[:300]}")
            except Exception as error:
                print(f"[Radarr] Ошибка снятия '{movie.get('title')}': {error}")
        tagger.tag(movie_download_hashes(headers, movie["id"], queue), movie.get("title"))

def sync_radarr(movies):
    if not RADARR_API_KEY:
        return
    headers = {"X-Api-Key": RADARR_API_KEY}
    library = api_list(f"{RADARR_URL}/api/v3/movie", headers)
    unmonitor_watched_movies(headers, library)
    if not movies:
        return
    existing = {m["tmdbId"] for m in library}
    root_folders = api_list(f"{RADARR_URL}/api/v3/rootfolder", headers)
    profiles = api_list(f"{RADARR_URL}/api/v3/qualityprofile", headers)
    if not root_folders or not profiles:
        print("[Radarr] нет root folder или профиля качества")
        return
    root_folder = root_folders[0]["path"]
    quality_profile = profiles[0]["id"]

    for source, media_id, title in movies:
        if source.lower() != "tmdb" or not media_id.isdigit():
            continue
        tmdb_id = int(media_id)
        if tmdb_id in existing:
            continue
        try:
            lookup = api_json(f"{RADARR_URL}/api/v3/movie/lookup/tmdb", headers, {"tmdbId": tmdb_id})
            if not isinstance(lookup, dict) or lookup.get("tmdbId") != tmdb_id:
                print(f"[Radarr] Не найден фильм '{title}' (TMDB:{tmdb_id})")
                continue
            lookup["rootFolderPath"] = root_folder
            lookup["qualityProfileId"] = quality_profile
            lookup["monitored"] = True
            lookup["addOptions"] = {"searchForMovie": True}
            response = requests.post(f"{RADARR_URL}/api/v3/movie", json=lookup, headers=headers, timeout=20)
            print(f"[Radarr] Добавлен фильм '{title}' (TMDB:{tmdb_id}) -> {response.status_code}")
            if response.status_code in (200, 201):
                existing.add(tmdb_id)
        except Exception as error:
            print(f"[Radarr] Ошибка '{title}' (TMDB:{tmdb_id}): {error}")

def series_download_seasons(headers, series_id, queue):
    """Хеш торрента -> номера сезонов, которые этим торрентом скачивались."""
    try:
        episodes = api_list(f"{SONARR_URL}/api/v3/episode", headers, {"seriesId": series_id})
        records = history_records(f"{SONARR_URL}/api/v3/history", headers, {"seriesIds": series_id})
    except Exception as error:
        print(f"[Sonarr] история сериала {series_id} недоступна: {error}")
        return {}
    season_of = {episode.get("id"): episode.get("seasonNumber") for episode in episodes}
    seasons_by_hash = {}
    for record in records:
        if record.get("eventType") not in ("grabbed", "downloadFolderImported"):
            continue
        download_id = torrent_hash(record.get("data"))
        season = season_of.get(record.get("episodeId"))
        if download_id and season is not None:
            seasons_by_hash.setdefault(str(download_id).lower(), set()).add(season)
    for item in queue:
        if item.get("seriesId") != series_id or not item.get("downloadId"):
            continue
        season = item.get("seasonNumber")
        if season is None:
            season = season_of.get(item.get("episodeId"))
        if season is not None:
            seasons_by_hash.setdefault(str(item["downloadId"]).lower(), set()).add(season)
    return seasons_by_hash

def unmonitor_watched_series(headers, library):
    by_tmdb, by_title = yamtrack_shows()
    by_tvdb_ids = yamtrack_tvdb_map(by_tmdb)
    completed_seasons = completed_season_numbers()
    tagger = TorrentTagger()
    queue = load_queue(SONARR_URL, headers)
    for series in library:
        tmdb_id = show_tmdb_id(series, by_tmdb, by_title, by_tvdb_ids)
        if tmdb_id is None:
            continue
        done_seasons = completed_seasons.get(str(tmdb_id), set())
        show_completed = by_tmdb.get(tmdb_id) == "completed"
        if not done_seasons and not show_completed:
            continue
        turned_off = unmonitor_completed_seasons(series, done_seasons)
        series_done = show_completed and series.get("monitored")
        if series_done:
            series["monitored"] = False
            for season in series.get("seasons") or []:
                if season.get("monitored"):
                    season["monitored"] = False
                    number = season.get("seasonNumber")
                    if number not in turned_off:
                        turned_off.append(number)
            turned_off = sorted(turned_off)
        if turned_off or series_done:
            try:
                response = requests.put(
                    f"{SONARR_URL}/api/v3/series/{series['id']}",
                    json=series,
                    headers=headers,
                    timeout=20,
                )
                parts = []
                if turned_off:
                    parts.append("сезоны " + ", ".join(f"S{number}" for number in turned_off))
                if series_done:
                    parts.append("сериал")
                print(f"[Sonarr] '{series.get('title')}' снято с мониторинга: {', '.join(parts)} -> {response.status_code}")
                if response.status_code not in (200, 202):
                    print(f"[Sonarr] ответ: {response.text[:300]}")
            except Exception as error:
                print(f"[Sonarr] Ошибка снятия '{series.get('title')}': {error}")
        to_tag = []
        for download_hash, seasons in series_download_seasons(headers, series["id"], queue).items():
            if show_completed or (seasons and seasons <= done_seasons):
                to_tag.append(download_hash)
        tagger.tag(to_tag, series.get("title"))

def sync_sonarr(shows):
    if not SONARR_API_KEY:
        return
    headers = {"X-Api-Key": SONARR_API_KEY}
    library = api_list(f"{SONARR_URL}/api/v3/series", headers)
    unmonitor_watched_series(headers, library)
    if not shows:
        return
    by_tmdb = {series.get("tmdbId"): series for series in library if series.get("tmdbId")}
    by_tvdb = {series.get("tvdbId"): series for series in library}
    completed_by_tmdb = completed_season_numbers()
    root_folders = api_list(f"{SONARR_URL}/api/v3/rootfolder", headers)
    profiles = api_list(f"{SONARR_URL}/api/v3/qualityprofile", headers)
    if not root_folders or not profiles:
        print("[Sonarr] нет root folder или профиля качества")
        return
    root_folder = root_folders[0]["path"]
    quality_profile = profiles[0]["id"]

    for source, media_id, title in shows:
        if source.lower() != "tmdb" or not media_id.isdigit():
            continue
        tmdb_id = int(media_id)
        completed = completed_by_tmdb.get(str(tmdb_id), set())
        try:
            found = None
            current = by_tmdb.get(tmdb_id)
            if current is None:
                current = library_series_by_tvdb(library, tmdb_id)
            if current is None:
                current = local_series_by_title(library, title, tmdb_id)
            if current is None:
                found = find_sonarr_series(headers, tmdb_id, title)
                if found:
                    current = by_tvdb.get(found.get("tvdbId"))
            if current:
                turned_off = unmonitor_completed_seasons(current, completed)
                if not turned_off:
                    continue
                response = requests.put(
                    f"{SONARR_URL}/api/v3/series/{current['id']}",
                    json=current,
                    headers=headers,
                    timeout=20,
                )
                seasons = ", ".join(f"S{number}" for number in turned_off)
                print(f"[Sonarr] '{title}' сняты с мониторинга: {seasons} -> {response.status_code}")
                if response.status_code not in (200, 202):
                    print(f"[Sonarr] ответ: {response.text[:300]}")
                continue

            series = found
            if not series:
                continue
            unmonitor_completed_seasons(series, completed)
            series["rootFolderPath"] = root_folder
            series["qualityProfileId"] = quality_profile
            series["monitored"] = True
            series["addOptions"] = {"searchForMissingEpisodes": True}
            response = requests.post(f"{SONARR_URL}/api/v3/series", json=series, headers=headers, timeout=20)
            print(
                f"[Sonarr] Добавлен сериал '{title}' (TMDB:{tmdb_id}, "
                f"TVDB:{series.get('tvdbId')}) -> {response.status_code}"
            )
            if response.status_code in (200, 201):
                by_tvdb[series.get("tvdbId")] = series
                if series.get("tmdbId"):
                    by_tmdb[series["tmdbId"]] = series
            else:
                print(f"[Sonarr] ответ: {response.text[:300]}")
        except Exception as error:
            print(f"[Sonarr] Ошибка '{title}' (TMDB:{tmdb_id}): {error}")

if __name__ == "__main__":
    print(f"Starting yamtrack-sync (SQLite mode), interval={INTERVAL}s")
    while True:
        try:
            movies = get_planned_items("app_movie")
            shows = get_planned_items("app_tv")
            print(f"Найдено Planning и In progress: фильмов={len(movies)}, сериалов={len(shows)}")
            delete_seeded_torrents()
            sync_radarr(movies)
            sync_sonarr(shows)
        except Exception as e:
            print(f"Ошибка цикла синхронизации: {e}")
        time.sleep(INTERVAL)
