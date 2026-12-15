# Hypex-stalkbot

A Discord bot that monitors **[@HYPEX](https://x.com/HYPEX)** on X (Twitter) and automatically pings `@everyone` (or a role you choose) in your Discord server whenever HYPEX posts.

## Features

- **Instant `@everyone` Alerts**: Uses strict `AllowedMentions` so `@everyone` (or `@here` / `<@&ROLE_ID>`) actually notifies members instead of rendering as plain text.
- **No Historical Spam**: Seeds recent posts silently on first startup and only alerts on brand-new posts going forward.
- **Rich Embeds + Native Video Playback**: Displays post text, images, timestamps, and quoted post links cleanly; video posts automatically unfurl via `fxtwitter.com` so videos play directly inside Discord.
- **Crash-Safe Deduplication**: Tracks seen Snowflake post IDs atomically in `data/state.json` so restarts never double-post or lose your place.
- **Slash Commands (`/hypex`)**: Change alert channels, ping targets, reply/retweet filters, pause/resume, or trigger tests directly in Discord.
- **Pluggable X Providers**: Supports `twitterapi_io` (recommended, lowest cost), `x_api` (Official X API v2), or `rss` (self-hosted RSSHub/Nitter feed).

---

## Why You Need an X Data Provider (2026 Note)

X shut down its free API tier (the Official X API v2 is now pay-per-use at `$0.005`/post read and `$0.010`/user read) and public Nitter instances have been discontinued. Choose one of the three supported providers:

| Provider (`X_PROVIDER`) | What You Need | Notes |
| --- | --- | --- |
| `twitterapi_io` *(Recommended)* | API key from [TwitterAPI.io](https://twitterapi.io) | No X developer account needed; incremental `advanced_search` (`since_time:`) costs ~$0.15 per 1,000 tweets returned. |
| `x_api` | Bearer Token from [developer.x.com](https://developer.x.com) | Official X API v2 pay-per-use credits (`GET /2/users/:id/tweets` with `since_id`). |
| `rss` | Feed URL (`X_RSS_URL`) | Works with any RSS 2.0 or Atom feed (for example, a self-hosted RSSHub instance). |

---

## Step-by-Step: How to Add the Bot to Discord

### Step 1: Create the Discord Application & Bot

1. Open the **[Discord Developer Portal](https://discord.com/developers/applications)** and sign in.
2. Click **New Application** (top right), name it `Hypex Stalkbot` (or anything you like), accept the terms, and click **Create**.
3. In the left sidebar, click **Bot**.
4. *(Optional)* Upload a custom avatar and customize the bot's username.
5. Under **Token**, click **Reset Token** (or **View Token**), confirm, and **copy the Bot Token**.
   - Keep this token secret! You will paste it into `.env` as `DISCORD_TOKEN`.
   - You do **not** need any Privileged Gateway Intents (Presence, Server Members, or Message Content can all stay **OFF**).

### Step 2: Generate the Invite Link with Correct Permissions

1. In the left sidebar, click **OAuth2** -> **URL Generator** (or **OAuth2** directly).
2. Under **Scopes**, check both:
   - `bot`
   - `applications.commands` *(required for `/hypex` slash commands)*
3. Under **Bot Permissions** (which appears after checking `bot`), select:
   - **View Channels**
   - **Send Messages**
   - **Embed Links**
   - **Mention Everyone** *(critical! Without this, `@everyone` will appear as plain text and will NOT ping anyone)*
   - *(Permission integer: `150528`)*
4. Scroll to the bottom, copy the **Generated URL**, paste it into your browser, select your Discord server, and click **Authorize**.

### Step 3: Verify Channel Permissions in Your Discord Server

Even if the bot has **Mention Everyone** at the server level, a specific channel can block it:

1. Right-click your target alerts channel (e.g., `#hypex-alerts`) -> **Edit Channel** -> **Permissions**.
2. Add the **Hypex Stalkbot** role/member (or check its role) and make sure these are set to the green checkmark (**Allow**):
   - **View Channel**
   - **Send Messages**
   - **Embed Links**
   - **Mention `@everyone`, `@here`, and All Roles**

### Step 4: Get Your Channel ID (and Optional Server ID)

1. In Discord, open **User Settings** (gear icon) -> **Advanced** -> toggle **Developer Mode** **ON**.
2. Right-click the channel where alerts should go -> **Copy Channel ID** -> paste into `.env` as `DISCORD_CHANNEL_ID`.
   - *(Alternatively, leave `DISCORD_CHANNEL_ID` blank and run `/hypex channel #your-channel` in Discord after starting the bot.)*
3. *(Optional, recommended)* Right-click your server icon -> **Copy Server ID** -> paste into `.env` as `DISCORD_GUILD_ID` so slash commands register instantly instead of waiting up to an hour for global sync.

---

## Installation & Running

### Option A: Run Locally with Python (3.12+)

```bash
git clone https://github.com/DvTMs/Hypex-stalkbot.git
cd Hypex-stalkbot

python3 -m venv .venv
source .venv/bin/activate   # On Windows: .venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env
```

Edit `.env` with your `DISCORD_TOKEN`, `X_PROVIDER`, and provider key (`TWITTERAPI_IO_KEY`, `X_BEARER_TOKEN`, or `X_RSS_URL`), then start the bot:

```bash
python bot.py
```

### Option B: Run with Docker Compose

```bash
cp .env.example .env
# Edit .env with your tokens and settings
docker compose up -d --build
docker compose logs -f
```

### Option C: Host 24/7 in the Cloud

Because this bot runs an active Discord Gateway connection and polling loop, host it on an always-on worker platform rather than serverless functions:

- **VPS (Ubuntu / DigitalOcean / Hetzner)**: Clone the repo and run via `docker compose up -d` or a `systemd` service.
- **Railway / Render / Fly.io**: Deploy from your GitHub repo using the included `Dockerfile`, set your `.env` variables in the dashboard, and attach a persistent volume at `/app/data` so `state.json` survives redeploys.

---

## Verify Everything Works

Once the bot appears **Online** in your Discord server:

1. *(If you didn't set `DISCORD_CHANNEL_ID` in `.env`)* Run `/hypex channel #your-channel`.
2. Run `/hypex test` (sends a test alert without pinging everyone).
3. Run `/hypex test ping:True` when ready to confirm `@everyone` actually triggers a real ping notification.
4. Run `/hypex status` anytime to inspect the active channel, ping target, last seen post, and any API errors.

---

## Slash Commands Reference

All `/hypex` commands require the **Manage Server** permission by default.

| Command | Description |
| --- | --- |
| `/hypex status` | Show tracked account, provider, channel, ping target, filters, last seen post, and last error. |
| `/hypex channel <channel>` | Set the Discord channel for alerts and warn immediately if any required permission is missing. |
| `/hypex ping <target>` | Set ping target: `@everyone`, `@here`, `<@&ROLE_ID>`, a role ID, or `none`. |
| `/hypex filters <replies> <retweets>` | Enable or disable alerts for replies and retweets/reposts. |
| `/hypex pause` / `/hypex resume` | Pause or resume automatic polling without stopping the bot. |
| `/hypex check` | Force an immediate poll right now. |
| `/hypex test [ping]` | Send a sample alert (`ping` defaults to `False` so you don't accidentally ping everyone). |

---

## Environment Variables

See [`.env.example`](.env.example) for the complete list of configuration options (`POLL_INTERVAL_SECONDS`, `INCLUDE_REPLIES`, `INCLUDE_RETWEETS`, `USE_FXTWITTER_FOR_VIDEO`, `MAX_POSTS_PER_POLL`, `STATE_FILE`, `LOG_LEVEL`).

---

## Troubleshooting

- **`@everyone` shows up as plain text and doesn't ping anyone**:
  - Check **Server Settings -> Roles** and **Channel Settings -> Permissions** to confirm the bot has **Mention `@everyone`, `@here`, and All Roles** enabled.
- **Slash commands (`/hypex`) don't appear in Discord**:
  - Make sure you checked `applications.commands` in **OAuth2 -> URL Generator** when inviting the bot.
  - Set `DISCORD_GUILD_ID` in `.env` and restart the bot for instant server-level command sync.
- **No alert appeared for a reply or repost**:
  - By default `INCLUDE_REPLIES=false` and `INCLUDE_RETWEETS=false`. Enable them via `.env` or `/hypex filters replies:True retweets:True`.
- **Rate limit (`429`) or auth (`401`/`403`) errors**:
  - Check `/hypex status` for the exact `Last Error`. Verify your `TWITTERAPI_IO_KEY` or `X_BEARER_TOKEN` credits/quota, or increase `POLL_INTERVAL_SECONDS` (e.g., `120` or `300`).
