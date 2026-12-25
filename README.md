# YamLoop

[Русский](#русский) · [English](#english)

```mermaid
flowchart LR
  yamtrack[Yamtrack]
  sync[yamtrack-sync]
  arr[Radarr / Sonarr]
  qbit[qBittorrent]
  jellyfin[Jellyfin]
  cleanup[Auto-cleanup]
  history[suggestarr-history]
  suggest[SuggestArr]

  yamtrack -->|Planning / Watching| sync
  sync --> arr
  arr --> qbit
  qbit -->|library| jellyfin
  yamtrack -->|Completed| sync
  sync -->|ratio 2+| cleanup
  yamtrack --> history
  history --> suggest
  suggest -->|approved| yamtrack
```

---

## Русский

YamLoop — готовый Docker-стек для домашней библиотеки фильмов и сериалов: поиск и загрузка, учёт просмотров, рекомендации и просмотр в браузере или в приложении Jellyfin.

Стек рассчитан на личную библиотеку. Храните и раздавайте только то, на что у вас есть право.

### Что входит

| Сервис | Роль | Порт |
| --- | --- | --- |
| Jellyfin | Просмотр фильмов и сериалов | 8097, HTTPS 8921 |
| Yamtrack | Учёт: планирую, смотрю, просмотрено, брошено | 8001 |
| Radarr | Фильмы: поиск, загрузка, импорт в библиотеку | 7878 |
| Sonarr | Сериалы: поиск, загрузка, импорт в библиотеку | 8989 |
| Prowlarr | Индексаторы для Radarr и Sonarr | 9696 |
| qBittorrent | Загрузка раздач | 8080, торрент 6881 |
| FlareSolverr | Помогает индексаторам, которым нужна браузерная проверка | 8191 |
| SuggestArr | Рекомендации с подтверждением перед загрузкой | 5000 |
| yamtrack-sync | Переносит списки Yamtrack в Radarr и Sonarr | нет |
| title-aliases | Добавляет русские названия из Yamtrack в поиск Sonarr и Radarr | нет |
| suggestarr-history | Копирует историю Yamtrack в SuggestArr | нет |
| Redis | Очередь Yamtrack | нет |

### Как это связано

1. В Yamtrack фильм либо сериал получает статус «планирую» или «смотрю».
2. `yamtrack-sync` раз в 5 минут добавляет такие записи в Radarr и Sonarr и запускает поиск.
3. Prowlarr отдаёт раздачи, qBittorrent их скачивает, Radarr и Sonarr переносят файлы в библиотеку.
4. Jellyfin показывает библиотеку.
5. Когда в Yamtrack фильм отмечен просмотренным, синхронизация снимает его с мониторинга. У сериала снимаются просмотренные сезоны, а при статусе «просмотрено» — весь сериал.
6. Раздача просмотренного получает метку «можно удалять». Когда рейтинг раздачи достигает 2, удаляются торрент и обе жёсткие ссылки: файл в загрузках и файл в библиотеке.
7. SuggestArr не отправляет рекомендацию в загрузку, пока её не подтвердят. Каждый день в 22:00 `suggestarr-history` переносит историю Yamtrack в SuggestArr. Просмотренное больше не предлагается, но может быть источником похожих рекомендаций. Брошенное и недосмотренное запоминается как уже известное и не используется как основа новых рекомендаций. Подтверждённая рекомендация записывается в Yamtrack как «планирую», если такой записи ещё нет.

Перенос подтверждений SuggestArr ищет пользователя Yamtrack из `YAMTRACK_USER`. Если переменная пустая или такого имени нет, используется id `1`.

### Что нужно

- Docker и Docker Compose
- Каталог данных на одном разделе с загрузками и библиотекой, чтобы импорт мог делать жёсткие ссылки
- Ключ TMDB для Yamtrack и SuggestArr
- Для аппаратного транскодирования Jellyfin — устройство `/dev/dri`

Папки на диске задаются в `.env`, сам `compose.yml` от конкретной машины не зависит:

- `CONFIG_PATH` — конфигурация сервисов, по умолчанию `./config`
- `DATA_PATH` — корень библиотеки
- `DOWNLOADS_PATH` — каталог загрузок

Часовой пояс, `PUID`/`PGID` и порт Jellyfin `8097` пока записаны в `compose.yml`. На другой машине их при необходимости меняют там же. Если нет `/dev/dri`, уберите у Jellyfin `devices` и `group_add`.

Пример для домашнего компьютера:

```env
CONFIG_PATH=./config
DATA_PATH=D:/Media
DOWNLOADS_PATH=D:/Media/downloads
```

Внутри `DATA_PATH` нужны такие папки:

```text
downloads/     загрузки qBittorrent, если DOWNLOADS_PATH указывает сюда
movies/        библиотека фильмов
tv/            библиотека сериалов
```

Внутри контейнеров это выглядит так:

- Jellyfin: `/media/movies`, `/media/tv`
- Radarr и Sonarr: `/data/movies`, `/data/tv`, загрузки `/data/downloads`
- qBittorrent: `/data/downloads`

Radarr и Sonarr должны видеть один и тот же корень `/data`, что и загрузки. Иначе импорт будет копировать файлы, а не создавать жёсткие ссылки.

### Локальный запуск

Так проект поднимается на домашнем компьютере с Windows, Linux или macOS. Нужны Docker Desktop или Docker Engine и Docker Compose.

1. Скопируйте папку проекта и откройте её в терминале.

2. Создайте `.env`:

```bash
cp .env.example .env
```

В PowerShell:

```powershell
Copy-Item .env.example .env
```

3. Создайте папки библиотеки. Пути можно выбрать свои, главное чтобы загрузки и библиотека лежали на одном диске:

```text
D:/Media/downloads
D:/Media/movies
D:/Media/tv
```

На Linux то же самое, например `/home/user/media/downloads`, `/home/user/media/movies` и `/home/user/media/tv`.

4. Заполните `.env`. Пути пишите через `/`, даже в Windows:

```env
SECRET=длинная-случайная-строка
URLS=http://localhost:8001
CONFIG_PATH=./config
DATA_PATH=D:/Media
DOWNLOADS_PATH=D:/Media/downloads
YAMTRACK_USER=
RADARR_API_KEY=
SONARR_API_KEY=
```

`SECRET` нужен Yamtrack. В `YAMTRACK_USER` укажите имя пользователя Yamtrack, которому SuggestArr будет записывать подтверждённые рекомендации. Ключи Radarr и Sonarr на этом шаге можно оставить пустыми.

5. Если на компьютере нет `/dev/dri`, Jellyfin не стартует. В `compose.yml` у сервиса `jellyfin` удалите блоки `devices` и `group_add`. На Linux при необходимости замените `PUID` и `PGID` на вывод команд `id -u` и `id -g`, а `TZ` на свой часовой пояс.

6. Запустите стек:

```bash
docker compose -f compose.yml --env-file .env up -d
```

7. Проверьте, что контейнеры работают:

```bash
docker compose -f compose.yml --env-file .env ps
```

Откройте в браузере:

- Jellyfin: http://localhost:8097
- Yamtrack: http://localhost:8001
- SuggestArr: http://localhost:5000
- Radarr: http://localhost:7878
- Sonarr: http://localhost:8989
- Prowlarr: http://localhost:9696
- qBittorrent: http://localhost:8080

Пароль qBittorrent при первом старте смотрите так:

```bash
docker logs qbittorrent
```

Если порт уже занят, поменяйте только левое число в `ports` нужного сервиса, например `"18080:8080"`.

8. Дальше выполните первую настройку ниже. Без неё контейнеры запущены, но фильмы и сериалы сами в библиотеку не попадут.

Остановить стек:

```bash
docker compose -f compose.yml --env-file .env down
```

### Запуск

```bash
cp .env.example .env
```

Заполните `.env`:

| Переменная | Зачем |
| --- | --- |
| `SECRET` | Секретный ключ Yamtrack |
| `URLS` | Публичный адрес Yamtrack, например `http://ХОСТ:8001` |
| `YAMTRACK_USER` | Имя пользователя Yamtrack для подтверждённых рекомендаций SuggestArr |
| `RADARR_API_KEY` | Ключ API Radarr, его берёт `yamtrack-sync` |
| `SONARR_API_KEY` | Ключ API Sonarr, его берёт `yamtrack-sync` |
| `TMDB_API` | Ключ TMDB. Нужен `yamtrack-sync` и `title-aliases`, если у карточки Sonarr нет TMDB id |
| `CONFIG_PATH` | Папка конфигурации на хосте |
| `DATA_PATH` | Корень библиотеки на хосте |
| `DOWNLOADS_PATH` | Папка загрузок на хосте |

Ключи Radarr и Sonarr появляются только после первого входа в эти сервисы. Сначала можно поднять стек без них, затем вписать ключи и пересоздать `yamtrack-sync`.

```bash
docker compose -f compose.yml --env-file .env up -d
```

Конфигурация сервисов сохраняется в `CONFIG_PATH`. Этот каталог создаётся при первом запуске.

### Первая настройка

1. Откройте qBittorrent на порту `8080`. При первом старте пароль WebUI смотрите в журнале контейнера. Создайте категории `radarr` и `tv-sonarr`, каталог загрузок `/data/downloads`.
2. В Radarr укажите корневую папку `/data/movies`, клиент загрузки qBittorrent с адресом `qbittorrent` и портом `8080`, категорию `radarr`.
3. В Sonarr то же самое для `/data/tv` и категории `tv-sonarr`.
4. В Prowlarr добавьте индексаторы и приложения Radarr и Sonarr. Адреса внутри Docker: `http://radarr:7878`, `http://sonarr:8989`, `http://qbittorrent:8080`, `http://flaresolverr:8191`.
5. В Jellyfin создайте библиотеки «Фильмы» → `/media/movies` и «Сериалы» → `/media/tv`.
6. В Yamtrack создайте пользователя и включите русские названия TMDB, если нужен русский интерфейс метаданных.
7. В SuggestArr подключите Jellyfin, TMDB, Radarr и Sonarr. Корни библиотек: `/data/movies` и `/data/tv`. Подтверждение заявок в этом проекте включено.
8. Впишите ключи API Radarr и Sonarr в `.env` и выполните:

```bash
docker compose -f compose.yml --env-file .env up -d yamtrack-sync
```

`yamtrack-sync` берёт первую корневую папку и первый профиль качества Radarr и Sonarr. Если папок или профилей несколько, нужные должны стоять первыми.

Синхронизация обращается к API qBittorrent по адресу `http://qbittorrent:8080` без отдельного логина в скрипте. WebUI должен принимать эти запросы из сети Docker.

### Что не публиковать

В репозиторий нельзя класть рабочие данные сервера:

- `.env`
- `config/` — базы, пароли, ключи API, история загрузок
- `cache/`
- `__pycache__/`

Для GitHub достаточно файлов запуска и скриптов: `compose.yml`, `.env.example`, `sync.py`, `suggestarr_history.py`, тесты, `.github/workflows/test.yml`, `.github/dependabot.yml`, `LICENSE` и этот README. Живой `config/suggestarr/config.yaml` на сервере содержит ключи и адреса, его тоже не публикуйте.

### Тесты

При каждом push и pull request GitHub Actions запускает unit-тесты скриптов и проверяет Compose. Локально:

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q
docker compose -f compose.yml --env-file .env.example config --quiet
```

### Dependabot

Раз в неделю Dependabot проверяет GitHub Actions, Python-пакеты из `requirements-dev.txt` и образы в `compose.yml` и открывает pull request с обновлениями.

### Обновление

```bash
docker compose -f compose.yml --env-file .env pull
docker compose -f compose.yml --env-file .env up -d
```

Не запускайте `Radarr --version` или `Sonarr --version` внутри уже работающего контейнера: так стартует второй экземпляр приложения.

### Лицензия

Проект распространяется по лицензии MIT. Текст — в файле [LICENSE](LICENSE).

---

## English

YamLoop is a Docker stack for a home movie and TV library: search and download, watch tracking, recommendations, and playback in Jellyfin.

The stack is meant for a personal library. Store and share only media you have the right to keep.

### Services

| Service | Role | Port |
| --- | --- | --- |
| Jellyfin | Watch movies and shows | 8097, HTTPS 8921 |
| Yamtrack | Track planned, watching, completed, and dropped titles | 8001 |
| Radarr | Movies: search, download, import into the library | 7878 |
| Sonarr | TV: search, download, import into the library | 8989 |
| Prowlarr | Indexers for Radarr and Sonarr | 9696 |
| qBittorrent | Download client | 8080, torrent 6881 |
| FlareSolverr | Helps indexers that require a browser check | 8191 |
| SuggestArr | Recommendations that wait for approval before download | 5000 |
| yamtrack-sync | Copies Yamtrack lists into Radarr and Sonarr | none |
| title-aliases | Adds Russian Yamtrack titles to Sonarr and Radarr search | none |
| suggestarr-history | Copies Yamtrack history into SuggestArr | none |
| Redis | Yamtrack queue | none |

### How it fits together

1. A movie or show is marked as planning or in progress in Yamtrack.
2. Every 5 minutes `yamtrack-sync` adds those titles to Radarr and Sonarr and starts a search.
3. Prowlarr supplies releases, qBittorrent downloads them, and Radarr or Sonarr imports the files into the library.
4. Jellyfin plays the library.
5. When Yamtrack marks a movie completed, sync stops monitoring it. For a show, completed seasons are unmonitored. A show marked completed is unmonitored as a whole.
6. The matching download is tagged `можно удалять`. When its ratio reaches 2, the torrent and both hardlinked copies are deleted: the download file and the library file.
7. SuggestArr does not send a recommendation to download until it is approved. Every day at 22:00, `suggestarr-history` copies Yamtrack history into SuggestArr. Completed titles are not recommended again, but they can still seed similar titles. Dropped and unfinished titles are remembered as already known and are not used as the source of new suggestions. An approved recommendation is written to Yamtrack as Planning when that title is not already tracked.

SuggestArr approval import looks up the Yamtrack user named in `YAMTRACK_USER`. If that variable is empty or the user is missing, it uses id `1`.

### Requirements

- Docker and Docker Compose
- A data directory on the same filesystem as downloads and the library, so imports can use hardlinks
- A TMDB API key for Yamtrack and SuggestArr
- `/dev/dri` if Jellyfin should transcode on the GPU

Host folders are set in `.env`. `compose.yml` itself is not tied to one machine:

- `CONFIG_PATH` — service configuration, default `./config`
- `DATA_PATH` — library root
- `DOWNLOADS_PATH` — download directory

Timezone, `PUID`/`PGID`, and Jellyfin port `8097` are still written in `compose.yml`. Change them there if another machine needs different values. If there is no `/dev/dri`, remove the Jellyfin `devices` and `group_add` entries.

Example for a home PC:

```env
CONFIG_PATH=./config
DATA_PATH=D:/Media
DOWNLOADS_PATH=D:/Media/downloads
```

`DATA_PATH` should contain:

```text
downloads/     qBittorrent downloads, when DOWNLOADS_PATH points here
movies/        movie library
tv/            TV library
```

Inside the containers:

- Jellyfin: `/media/movies`, `/media/tv`
- Radarr and Sonarr: `/data/movies`, `/data/tv`, downloads at `/data/downloads`
- qBittorrent: `/data/downloads`

Radarr and Sonarr must see the same `/data` root as the download folder. Otherwise imports copy files instead of creating hardlinks.

### Run locally

This is how to start the project on a home PC with Windows, Linux, or macOS. You need Docker Desktop or Docker Engine, plus Docker Compose.

1. Copy the project folder and open it in a terminal.

2. Create `.env`:

```bash
cp .env.example .env
```

In PowerShell:

```powershell
Copy-Item .env.example .env
```

3. Create the library folders. You can choose other paths, but downloads and the library must stay on the same disk:

```text
D:/Media/downloads
D:/Media/movies
D:/Media/tv
```

On Linux the same layout can be `/home/user/media/downloads`, `/home/user/media/movies`, and `/home/user/media/tv`.

4. Fill in `.env`. Use `/` in paths, including on Windows:

```env
SECRET=long-random-string
URLS=http://localhost:8001
CONFIG_PATH=./config
DATA_PATH=D:/Media
DOWNLOADS_PATH=D:/Media/downloads
YAMTRACK_USER=
RADARR_API_KEY=
SONARR_API_KEY=
```

Yamtrack needs `SECRET`. Set `YAMTRACK_USER` to the Yamtrack username that should receive approved SuggestArr recommendations. Radarr and Sonarr keys can stay empty at this step.

5. If the computer has no `/dev/dri`, Jellyfin will not start. In `compose.yml`, remove the `devices` and `group_add` blocks from the `jellyfin` service. On Linux, set `PUID` and `PGID` to the output of `id -u` and `id -g` if needed, and set `TZ` to your timezone.

6. Start the stack:

```bash
docker compose -f compose.yml --env-file .env up -d
```

7. Check that the containers are running:

```bash
docker compose -f compose.yml --env-file .env ps
```

Open these addresses:

- Jellyfin: http://localhost:8097
- Yamtrack: http://localhost:8001
- SuggestArr: http://localhost:5000
- Radarr: http://localhost:7878
- Sonarr: http://localhost:8989
- Prowlarr: http://localhost:9696
- qBittorrent: http://localhost:8080

On first start, read the qBittorrent password with:

```bash
docker logs qbittorrent
```

If a port is already taken, change only the left number in that service `ports` entry, for example `"18080:8080"`.

8. Then complete the first-time setup below. Without it the containers are running, but movies and shows will not enter the library on their own.

Stop the stack:

```bash
docker compose -f compose.yml --env-file .env down
```

### Start

```bash
cp .env.example .env
```

Fill in `.env`:

| Variable | Purpose |
| --- | --- |
| `SECRET` | Yamtrack secret key |
| `URLS` | Public Yamtrack URL, for example `http://HOST:8001` |
| `YAMTRACK_USER` | Yamtrack username that receives approved SuggestArr recommendations |
| `RADARR_API_KEY` | Radarr API key used by `yamtrack-sync` |
| `SONARR_API_KEY` | Sonarr API key used by `yamtrack-sync` |
| `TMDB_API` | TMDB API key. `yamtrack-sync` and `title-aliases` use it when a Sonarr series has no TMDB id |
| `CONFIG_PATH` | Host configuration folder |
| `DATA_PATH` | Host library root |
| `DOWNLOADS_PATH` | Host download folder |

Radarr and Sonarr API keys exist only after the first login to those apps. You can start the stack without them, then add the keys and recreate `yamtrack-sync`.

```bash
docker compose -f compose.yml --env-file .env up -d
```

Service configuration is stored in `CONFIG_PATH`. That directory is created on first start.

### First-time setup

1. Open qBittorrent on port `8080`. On first start, read the WebUI password from the container log. Create the categories `radarr` and `tv-sonarr`, and use `/data/downloads` as the download directory.
2. In Radarr, set the root folder to `/data/movies` and add qBittorrent at host `qbittorrent`, port `8080`, category `radarr`.
3. In Sonarr, do the same for `/data/tv` and category `tv-sonarr`.
4. In Prowlarr, add indexers and the Radarr and Sonarr apps. Docker addresses: `http://radarr:7878`, `http://sonarr:8989`, `http://qbittorrent:8080`, `http://flaresolverr:8191`.
5. In Jellyfin, add the libraries Movies → `/media/movies` and Shows → `/media/tv`.
6. In Yamtrack, create a user. Metadata language can stay Russian if that is what you want.
7. In SuggestArr, connect Jellyfin, TMDB, Radarr, and Sonarr. Library roots are `/data/movies` and `/data/tv`. This project keeps request approval enabled.
8. Put the Radarr and Sonarr API keys in `.env` and run:

```bash
docker compose -f compose.yml --env-file .env up -d yamtrack-sync
```

`yamtrack-sync` uses the first root folder and the first quality profile in Radarr and Sonarr. If you have more than one, the ones you want must be first.

Sync calls the qBittorrent API at `http://qbittorrent:8080` and does not log in from the script. The WebUI must accept those requests from the Docker network.

### What not to publish

Do not put live server data in the repository:

- `.env`
- `config/` — databases, passwords, API keys, download history
- `cache/`
- `__pycache__/`

A GitHub copy only needs the start files and scripts: `compose.yml`, `.env.example`, `sync.py`, `suggestarr_history.py`, the tests, `.github/workflows/test.yml`, `.github/dependabot.yml`, `LICENSE`, and this README. The live `config/suggestarr/config.yaml` on the server contains keys and addresses. Do not publish it.

### Tests

On every push and pull request, GitHub Actions runs the script unit tests and checks Compose. Locally:

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q
docker compose -f compose.yml --env-file .env.example config --quiet
```

### Dependabot

Once a week Dependabot checks GitHub Actions, Python packages from `requirements-dev.txt`, and images in `compose.yml`, then opens a pull request with updates.

### Update

```bash
docker compose -f compose.yml --env-file .env pull
docker compose -f compose.yml --env-file .env up -d
```

Do not run `Radarr --version` or `Sonarr --version` inside a container that is already running. That starts a second copy of the application.

### License

This project is released under the MIT License. See [LICENSE](LICENSE).
