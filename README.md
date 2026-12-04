<div align="center">
  <img src="assets/banner.png" alt="AnimeDekho — Telegram anime automation engine" width="100%">

  <br>

  # ANIMEDEKHO BOT

  **Automated anime publishing for Telegram.**
  <br>
  Discover releases, resolve multiple sources, deliver every quality, and keep channel libraries beautifully organized.

  <p>
    <a href="https://python.org"><img src="https://img.shields.io/badge/Python-3.10%E2%80%933.12%20%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python"></a>
    <a href="https://github.com/TgbotWorld/animedekho-bot"><img src="https://img.shields.io/badge/WZGram-MTProto-26A5E4?style=flat-square&logo=telegram&logoColor=white" alt="WZGram"></a>
    <a href="https://mongodb.com"><img src="https://img.shields.io/badge/MongoDB-Motor-47A248?style=flat-square&logo=mongodb&logoColor=white" alt="MongoDB"></a>
    <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-82b966?style=flat-square" alt="MIT License"></a>
    <a href="https://github.com/TgbotWorld/animedekho-bot/stargazers"><img src="https://img.shields.io/github/stars/TgbotWorld/animedekho-bot?style=flat-square&color=b48be8" alt="GitHub stars"></a>
  </p>

  <p>
    <a href="#quick-start"><b>Quick start</b></a> ·
    <a href="#thumbnail-studio"><b>Thumbnail studio</b></a> ·
    <a href="#configuration"><b>Configuration</b></a> ·
    <a href="#commands"><b>Commands</b></a> ·
    <a href="#architecture"><b>Architecture</b></a> ·
    <a href="#verification"><b>Verification</b></a>
  </p>
</div>

---

## A complete anime channel engine

AnimeDekho turns a Telegram channel into an automated **streaming and archival platform**. It monitors releases, finds healthy sources, downloads and delivers media, enriches posts with metadata, and maintains a single up-to-date album for each title.

| Capability | Included |
|---|---|
| **Release automation** | Anime monitoring, search, airing schedules, notifications and channel albums |
| **Multi-source resolution** | Ten providers, runtime source selection, failover, health probes and retry budgets |
| **Media pipeline** | HLS/DASH and direct downloads, multi-audio preservation, remuxing and ZIP/MKV extraction |
| **Presentation** | AniList/TMDB metadata, branded 1280×720 cards and Telegram-safe video previews |
| **Delivery at scale** | WZGram/Pyrogram MTProto, large uploads, worker bots and quality-based routing |
| **Operations** | Docker Compose, MongoDB indexes, diagnostics, logs, AI administration and HTTP proxying |

### Native rich-message interface

WZGram 3.1.7+ presents welcome, browsing, title details and quality selection with native headings, lists, collapsible details, checkbox summaries, footers and embedded posters. Standard HTML messages and photo captions are used automatically when rich messages are unavailable, preserving compatibility with legacy Pyrogram deployments.

The existing inline buttons, callback data, navigation and download workflows remain unchanged, and no additional configuration is required.

### Why it works well in production

- **Healthy links first** — bounded probes, host cooldowns, alternate mirrors and fresh-link retries avoid dead downloads.
- **Exact quality selection** — request 480p, 720p, 1080p or 4K without silently substituting an arbitrary resolution.
- **Library without clutter** — one master post per anime updates in place instead of creating duplicate albums.
- **Your identity everywhere** — set a channel handle and PNG logo once; generated cards reuse them automatically.
- **Recoverable failures** — stage-specific errors and bounded retries make operational problems visible and actionable.

---

## Thumbnail studio

### Aurora editorial design

The new card uses an ambient full-canvas backdrop, a **floating rounded poster**, solid high-contrast typography, inline episode metadata, a three-line synopsis and one restrained mint-accented action. It removes the old stacked glass panels and visual clutter while keeping artwork and titles readable on mobile.

<div align="center">
  <img src="assets/thumb_showcase_redesign.jpg" alt="Aurora anime thumbnail with floating rounded cover artwork and mint accents" width="90%">
  <p><sub>1280×720 album card · source-proportional portrait artwork · custom handle and logo</sub></p>
</div>

| Element | Design behavior |
|---|---|
| **Artwork** | Portraits are contained without cropping away the top or bottom; landscape art fills the card |
| **Background** | Softly blurred source art, dark editorial scrim, subtle grain and a quiet mint glow |
| **Typography** | Bold Montserrat title, responsive wrapping, clear hierarchy and mobile-safe contrast |
| **Metadata** | Season, episode count and audio appear as clean inline information—not boxed panels |
| **Brand lockup** | Uploaded logo or generated monogram, channel name and matching watermark |
| **Exports** | Detailed 1280×720 JPEG album card plus a separate 320×180 Telegram video preview |

Legacy template names (`modern`, `cinematic`, `movie_gold`, `neon_cyber`, `minimal`) still resolve to `streaming`, so existing configurations continue to work.

#### Make it yours

```text
/thumbuser @YourChannel     Set the handle used in the lockup and watermark
/thumbuser clear            Return to the bot username
/thumblogo                  Reply to a PNG/JPG to install your logo
/thumblogo clear            Return to the generated monogram
```

`/setthumb` and `/delthumb` manage user-supplied upload thumbnails separately. Portrait uploads receive a clean ambient backdrop and rounded borders; they are not replaced by generated title cards. Automatically generated cards can be disabled with `AUTO_THUMB=off`.

---

## Quick start

### Docker Compose — recommended

**Prerequisites:** Docker with the Compose plugin, Telegram API credentials, a bot token and either MongoDB Atlas or the optional local MongoDB profile.

```bash
git clone https://github.com/TgbotWorld/animedekho-bot.git
cd animedekho-bot
cp .env.example .env
# Edit .env and fill in the required values below.
docker compose up -d --build
```

The Compose stack includes the bot and VidStream API sidecar. Prebuilt images are published to GitHub Container Registry (`ghcr.io/tgbotnet/anidekho-bot:latest` and `ghcr.io/tgbotnet/anidekho-bot-vidstream-api:latest`) with `restart: always` so containers start automatically on server reboot. FFmpeg and N_m3u8DL-RE are installed in the bot image. Host networking keeps Telegram, the sidecar and local MongoDB reachable.

To use the prebuilt GHCR images instead of building locally:

```bash
docker compose pull
docker compose up -d
```

For a local Docker MongoDB instance:

```bash
docker compose --profile mongo up -d --build
```

Follow startup and credential-free proxy status:

```bash
docker compose logs -f bot
```

<details>
<summary><b>One-shot Ubuntu / EC2 installer</b></summary>
<br>

```bash
git clone https://github.com/TgbotWorld/animedekho-bot.git
cd animedekho-bot
bash setup.sh
```

The installer configures Docker, asks for credentials and proxy settings interactively, writes `.env`, builds the images and starts the services.

</details>

<details>
<summary><b>Bare-metal Linux, macOS or Windows</b></summary>
<br>

Install Python 3.10–3.12, FFmpeg, MongoDB and optionally N_m3u8DL-RE. Then:

```bash
git clone https://github.com/TgbotWorld/animedekho-bot.git
cd animedekho-bot
python3 -m venv venv
source venv/bin/activate          # Windows: venv\Scripts\activate
python -m pip install --upgrade pip
pip install -r requirements.txt
cp .env.example .env               # Edit it with your credentials
python main.py
```

Playwright-based gate unlocking also requires its Chromium browser and a display/Xvfb on headless Linux hosts.

</details>

<details>
<summary><b>Railway</b></summary>
<br>

`railway.json` uses the Dockerfile builder and automatic restart policy. Import the repository, set values from `.env.example`, attach MongoDB if needed and deploy. A `Procfile` is also supplied for worker-style hosting.

</details>

---

## Configuration

Copy `.env.example` to `.env`. Environment variables are preferred; direct values in `config.py` remain supported for existing deployments.

### Required

| Variable | Purpose |
|---|---|
| `API_ID` / `API_HASH` | Telegram application credentials from [my.telegram.org](https://my.telegram.org) |
| `BOT_TOKEN` | Main bot token from [@BotFather](https://t.me/BotFather) |
| `OWNER_ID` | Telegram user ID with owner access |
| `MAIN_CHANNEL` | Main library channel ID, normally beginning with `-100` |
| `MONGO_URI` | MongoDB Atlas or local connection string |

### Frequently used options

| Variable | Default | Purpose |
|---|---:|---|
| `DATABASE_NAME` | `animedekho_bot` | MongoDB database name |
| `ADMINS` | — | Additional administrator IDs, space-separated |
| `LOG_CHANNEL` / `DUMP_CHANNEL` | `0` | Log destination and media dump channel |
| `ONGOING_CHANNEL` | `0` | New-release notification channel |
| `FSUB_CHANNEL` | main channel | Force-subscribe destination |
| `DEFAULT_SOURCE` | `4KHDHub` | Initial source before the database setting is changed |
| `TMDB_API_KEY` | — | High-resolution TMDB poster lookup |
| `AUTO_THUMB` | `on` | Generate branded album cards |
| `THUMB_TEMPLATE` | `streaming` | Current template; legacy names remain compatible |
| `THUMB_BRAND_USERNAME` | bot username | Default brand handle |
| `THUMB_BRAND_LOGO` | — | Optional local logo path |
| `AUTO_SEARCH` | `on` | Search when users type an anime title |
| `AUTO_SCHEDULE_POST` | `off` | Post the daily schedule at midnight IST |
| `START_PIC` / `START_MSG` | — | Custom `/start` artwork and HTML welcome text |
| `FSUB_PIC` / `FSUB_MSG` | — | Custom ForceSub artwork and HTML text |
| `AI_API_KEY` / `AI_BASE_URL` | — / OpenAI | OpenAI-compatible admin assistant |
| `AI_MODEL` / `AI_ENABLED` | `gpt-4o` / `true` | AI model and feature switch |
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING` or `ERROR` |

See `.env.example` for the complete annotated template, including channel links, default posters, Premium emoji IDs and gate-browser tuning.

### Optional authenticated HTTP proxy

Add an authenticated or unauthenticated HTTP(S) proxy to `.env` without quotes:

```dotenv
PROXY_URL=http://username:password@proxy.example.com:8080
NO_PROXY=localhost,127.0.0.1,::1,mongo,vidstream-api
```

Recreate the containers after changing environment values:

```bash
docker compose up -d --build --force-recreate bot vidstream-api
```

The proxy covers scrapers, aiohttp/requests, metadata and AI APIs, Playwright, native Node fetches, direct downloads, aria2c, FFmpeg and N_m3u8DL-RE. `NO_PROXY` accepts comma-separated hosts, domain suffixes and optional ports; local bot-to-sidecar traffic always remains direct.

- Percent-encode reserved credential characters (`@` → `%40`). Never commit `.env`.
- Startup logs show only a credential-free proxy endpoint.
- Telegram MTProto and MongoDB’s native protocol are **not** HTTP(S) traffic and do not use this forward proxy.

> **Live settings:** source selection, album mode and worker-quality routing are stored in MongoDB and can be changed without rebuilding containers.

---

## Commands

Users see a focused interface; owners get the complete operational toolkit. `/commands` opens the interactive categorized guide inside Telegram.

| Everyday command | Action |
|---|---|
| `/start` | Open the main menu |
| `/search` | Search anime and movies |
| `/browser_source` | Browse recent releases by provider |
| `/schedule` | View airing and upcoming episodes |
| `/commands` | Open the interactive command catalog |
| `/help` or `/tutorial` | Usage and network guidance |

<details>
<summary><b>Administration, library and moderation</b></summary>
<br>

| Command | Purpose |
|---|---|
| `/settings` | Interactive settings and live toggles |
| `/stats` / `/health` | VPS, runtime and service health |
| `/logs` / `/errors` | Logs and recent download diagnostics |
| `/users` / `/adduser` / `/removeuser` | User analytics and access management |
| `/source` | List or change the default provider *(owner)* |
| `/bypass` | Resolve a source URL manually *(owner)* |
| `/broadcast` / `/pbroadcast` / `/dbroadcast` | Text, photo and document broadcasts |
| `/ban` / `/unban` | User moderation |
| `/fsub` / `/fsub_mod` | ForceSub channel and expiring-link mode |
| `/setdump` / `/setchannellink` | Storage and public channel links |
| `/autochannel` / `/createchannel` / `/channels` | Automatic and mapped anime channels |
| `/mapchannel` | Map a dedicated series channel *(owner)* |
| `/albummode` / `/refreshalbums` | Album behavior and re-rendering |
| `/delete` | Remove a series or file |
| `/poststyle` / `/startstyle` / `/schedstyle` / `/epstyle` | Modern UI style status |
| `/startpic` | Custom `/start` banner |

</details>

<details>
<summary><b>Thumbnails, AI and worker bots</b></summary>
<br>

| Command | Purpose |
|---|---|
| `/setthumb` / `/delthumb` | Set or remove a custom upload thumbnail |
| `/thumbuser` / `/thumblogo` | Set card handle and logo *(owner)* |
| `/ai` / `/setai` | Use and configure the admin AI assistant |
| `/addbot` / `/delbot` / `/bots` | Manage child worker bots |
| `/setbotquality` | Assign worker quality tiers |
| `/login` / `/logout` / `/userbot` | Manage the optional userbot session |
| `/automonitor` | Automatic episode monitoring |

</details>

### Optional gated downloads and season stickers

`/linkgate` replaces public quality rows with a single **DOWNLOAD** action until a viewer passes a second-channel gate:

```text
/linkgate -100123456789 request   Join-request workflow
/linkgate @secondchannel timer    Expiring invite link
/linkgate @secondchannel link     Public channel link
/linkgate off                     Restore normal quality rows
/refreshalbums                    Re-render existing albums
```

Request mode falls back to a timer link when invite permissions are unavailable; owners bypass the gate. Reply to a sticker with `/endsticker` to celebrate completed seasons, or use `/endsticker clear` to disable it.

---

## Architecture

```mermaid
flowchart LR
    A[Release monitor and user requests] --> B{Multi-source resolver}
    B --> C[Health probes and exact-quality selection]
    C --> D[N_m3u8DL-RE / aria2c / FFmpeg]
    D --> E[Metadata and Aurora thumbnail studio]
    E --> F[WZGram MTProto delivery]
    F --> G[(MongoDB library index)]
    F --> H[Master channel album]
    H --> I[Notification thread]
    J[Worker bot swarm] -. quality routing .-> H
    K[VidStream sidecar] -. source resolution .-> B
```

### Multi-source behavior

`4KHDHub` is the factory default for high-bitrate anime releases. `/source AnimeDekho` restores the official catalog API as the preferred provider. Available providers include AnimeDekho, AnimeDubHindi, ToonWorld4All, RareAnimes, DeadToons, TOONo, ToonAnime, AnimeDrive, ToonFlix and 4KHDHub.

### Reliability and operations

- Bounded download attempts and resolver rounds prevent infinite retry loops.
- Host and source cooldowns isolate persistent failures without disabling every provider.
- Alternate links are tried before paying for another extraction round.
- Separate audio streams are preserved; FFmpeg handles remuxing and targeted recovery.
- Proxy credentials are never included in the bot’s startup log message.

---

## Troubleshooting

| Symptom | What to check |
|---|---|
| `ModuleNotFoundError` | Activate the virtual environment and run `pip install -r requirements.txt` again |
| `FFmpeg not found in PATH` | Install FFmpeg and verify `ffmpeg -version` in the runtime/container |
| `ServerSelectionTimeoutError` | Check `MONGO_URI`, Atlas network access and container networking |
| Telegram `FLOOD_WAIT` | Let the built-in backoff finish; avoid repeated bulk requests |
| Missing audio | Use the Docker image or install current FFmpeg and N_m3u8DL-RE |
| Proxy appears inactive | Recreate both services and verify that the target is not excluded by `NO_PROXY` |
| Browser gate cannot clear | Ensure Playwright Chromium and Xvfb/display support are available |

---

## Verification

The automated suite runs without real Telegram or MongoDB credentials:

```bash
python -m pytest tests/ -q
PYTHONPATH=. python tests/test_v3_offline.py
```

VidStream sidecar checks:

```bash
cd vidstream-api/src-code
npm install
npm test
```

---

## License

Released under the **MIT License**. See [LICENSE](LICENSE).

<div align="center">
  <br>
  <b>Made for the anime community.</b>
  <br>
  If AnimeDekho powers your channel, consider starring the repository.
  <br><br>
  <img src="assets/footer.png" width="100%" alt="">
</div>
