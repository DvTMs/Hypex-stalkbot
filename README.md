# Hypex-stalkbot

A Discord alert bot that monitors **[@HYPEX](https://x.com/HYPEX)** on X (Twitter) and automatically pings `@everyone` (or a role you choose) whenever HYPEX posts.

Supports **two deployment modes**:
1. **Free 24/7 GitHub Actions + Discord Webhook** *(Recommended — zero PC/server required, checks every ~15 minutes)*
2. **Always-On Discord Bot** *(60-second polling + `/hypex` slash commands on your PC, Docker, or cloud host)*

---

## Features

- **Real `@everyone` Pings**: Sends explicit `allowed_mentions` (`{"parse": ["everyone"]}` for webhooks / `AllowedMentions(everyone=True)` for the bot) so `@everyone` triggers notifications instead of rendering as plain text.
- **No Historical Spam**: Silently seeds recent posts on first run and only alerts on brand-new posts going forward.
- **Rich Embeds + Native Video Playback**: Displays post text, images, timestamps, and quoted post links; video posts automatically unfurl via `fxtwitter.com` so videos play directly in Discord.
- **Crash-Safe Deduplication**: Tracks seen Snowflake post IDs atomically in `data/state.json` (and persists across GitHub Actions runs via cache).
- **Pluggable X Providers**: Supports `twitterapi_io` (recommended, lowest cost), `x_api` (Official X API v2), or `rss` (self-hosted RSSHub/Nitter feed).

---

## Why You Need an X Data Provider (2026 Note)

X shut down its free API tier (the Official X API v2 is now pay-per-use at `$0.005`/post read and `$0.010`/user read) and public Nitter instances have been discontinued. Choose one of the three supported providers:

| Provider (`X_PROVIDER`) | Secret Required | Notes |
| --- | --- | --- |
| `twitterapi_io` *(Recommended)* | `TWITTERAPI_IO_KEY` from [TwitterAPI.io](https://twitterapi.io) | No X developer account needed; incremental `advanced_search` (`since_time:`) costs ~$0.15 per 1,000 tweets returned. |
| `x_api` | `X_BEARER_TOKEN` from [developer.x.com](https://developer.x.com) | Official X API v2 pay-per-use credits (`GET /2/users/:id/tweets` with `since_id`). |
| `rss` | `X_RSS_URL` | Works with any RSS 2.0 or Atom feed (for example, a self-hosted RSSHub instance). |

*(In Webhook / GitHub Actions mode, `X_PROVIDER` is auto-detected from whichever secret you add.)*

---

## Quickest Setup: Free 24/7 via GitHub Actions + Discord Webhook

This repository already includes [`.github/workflows/hypex-alerts.yml`](.github/workflows/hypex-alerts.yml) (`HYPEX X Alerts`), which runs [`webhook_runner.py`](webhook_runner.py) every ~15 minutes on GitHub's servers at zero hosting cost.

### Step 1: Create a Discord Webhook (1 minute)
1. Open your Discord server and right-click the channel where alerts should go (e.g., `#hypex-alerts`) -> **Edit Channel**.
2. Go to **Integrations** -> **Webhooks** -> **New Webhook** (or **Create Webhook**).
3. Name it `HYPEX Alerts` (optional) and click **Copy Webhook URL**.
   - Keep this URL secret! Never paste it publicly.

### Step 2: Get Your X Data Key
- **Easiest (`TWITTERAPI_IO_KEY`)**: Create an account at [TwitterAPI.io](https://twitterapi.io) and copy your API key.
- **Or Official X API (`X_BEARER_TOKEN`)**: Create a pay-per-use app at [developer.x.com](https://developer.x.com) and copy the Bearer Token.
- **Or RSS (`X_RSS_URL`)**: Use your self-hosted RSSHub/Nitter feed URL for `HYPEX`.

### Step 3: Add the 2 Secrets on GitHub
1. Open **[Repository Actions Secrets](https://github.com/DvTMs/Hypex-stalkbot/settings/secrets/actions)**.
2. Click **New repository secret** and add:
   - Name: `DISCORD_WEBHOOK_URL` -> Value: *(the Discord Webhook URL from Step 1)*
3. Click **New repository secret** again and add **one** of:
   - `TWITTERAPI_IO_KEY` *(recommended)*
   - `X_BEARER_TOKEN`
   - `X_RSS_URL`

### Step 4: Test Immediately
1. Open the **[Actions tab](https://github.com/DvTMs/Hypex-stalkbot/actions)** on GitHub.
2. Click **HYPEX X Alerts** in the left sidebar.
3. Click **Run workflow**, choose **`send_latest_post`** (or **`send_test_alert`**) in the **Action to run** dropdown, leave **`Ping @everyone`** checked, and click the green **Run workflow** button.
4. Your Discord channel will immediately receive the alert with the post content and an `@everyone` ping! After that, GitHub Actions will automatically check `@HYPEX` every ~15 minutes and ping `@everyone` whenever HYPEX posts something new.

### Optional GitHub Repository Variables
Under **Settings -> Secrets and variables -> Actions -> Variables**, you can optionally customize:
- `PING_TARGET`: default `@everyone` (supports `@here`, `<@&ROLE_ID>`, `ROLE_ID`, or `none`)
- `X_USERNAME`: default `HYPEX`
- `INCLUDE_REPLIES`: `false` (default) or `true`
- `INCLUDE_RETWEETS`: `false` (default) or `true`
- `USE_FXTWITTER_FOR_VIDEO`: `true` (default) or `false`
- `MAX_POSTS_PER_POLL`: `5` (default)
- `WEBHOOK_USERNAME`: `HYPEX Alerts` (default)
- `WEBHOOK_AVATAR_URL`: defaults to [`assets/avatar.jpg`](assets/avatar.jpg) via raw GitHub URL (set to `none` to fall back to HYPEX's X profile picture, or set any custom image URL)

> [!NOTE]
> GitHub automatically pauses scheduled workflows in public repositories after **60 days without commits**. If alerts stop after 2 months, open the **Actions -> HYPEX X Alerts** tab and click **Enable workflow**. (Also note GitHub's `4,19,34,49 * * * *` off-peak 15-minute cron scheduler can vary slightly depending on runner load.)

---

## Alternative Setup: Full Always-On Discord Bot (`bot.py`)

If you want 60-second polling and `/hypex` slash commands inside Discord, run [`bot.py`](bot.py) on your PC, Docker, or a cloud worker (Railway/Render/VPS).

### Step 1: Create the Discord Application & Bot
1. Open the **[Discord Developer Portal](https://discord.com/developers/applications)** -> **New Application** -> name it `Hypex Stalkbot`.
2. Go to **Bot** -> **Reset Token** (or **View Token**) -> copy the `DISCORD_TOKEN`.
3. Leave all Privileged Gateway Intents **OFF**.

### Step 2: Invite the Bot with Required Permissions
1. Go to **OAuth2 -> URL Generator**.
2. Under **Scopes**, check `bot` and `applications.commands`.
3. Under **Bot Permissions**, check:
   - **View Channels**
   - **Send Messages**
   - **Embed Links**
   - **Mention Everyone** *(Permission integer: `150528`)*
4. Open the generated URL, select your server, and authorize.

### Step 3: Verify Channel Permissions & Run
1. Ensure the bot role has **View Channel**, **Send Messages**, **Embed Links**, and **Mention `@everyone`, `@here`, and All Roles** in your alert channel.
2. Copy `.env.example` to `.env`, set `DISCORD_TOKEN`, `X_PROVIDER`, and your X key (`TWITTERAPI_IO_KEY`, `X_BEARER_TOKEN`, or `X_RSS_URL`).
3. Run locally or with Docker:

```bash
# Python 3.12+
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python bot.py

# Or Docker Compose
docker compose up -d --build
```

4. In Discord, run `/hypex channel #your-channel`, `/hypex test`, and `/hypex status`.

### Slash Commands Reference (Full Bot Mode)

| Command | Description |
| --- | --- |
| `/hypex status` | Show tracked account, provider, channel, ping target, filters, last seen post, and last error. |
| `/hypex channel <channel>` | Set the Discord channel for alerts and check missing permissions. |
| `/hypex ping <target>` | Set ping target: `@everyone`, `@here`, `<@&ROLE_ID>`, a role ID, or `none`. |
| `/hypex filters <replies> <retweets>` | Enable or disable alerts for replies and retweets/reposts. |
| `/hypex pause` / `/hypex resume` | Pause or resume automatic polling. |
| `/hypex check` | Force an immediate poll right now. |
| `/hypex test [ping]` | Send a sample alert (`ping` defaults to `False`). |

---

## Troubleshooting

- **`@everyone` shows up in the message but doesn't trigger a ping/notification sound**:
  - **Discord Notification Settings**: Right-click your Discord server icon -> **Notification Settings** and make sure **"Suppress `@everyone` and `@here`"** is turned **OFF** (also check that the channel isn't muted and your status isn't Do Not Disturb).
  - **In Webhook mode**: Make sure `PING_TARGET` is `@everyone` and channel permissions allow `@everyone` mentions.
  - **In Full Bot mode**: Verify the bot has **Mention `@everyone`, `@here`, and All Roles** enabled in both Server Roles and Channel Permissions.
- **GitHub Actions workflow skipped with a missing secrets warning**:
  - Add `DISCORD_WEBHOOK_URL` and your X key (`TWITTERAPI_IO_KEY`, `X_BEARER_TOKEN`, or `X_RSS_URL`) at **Settings -> Secrets and variables -> Actions**.
- **No alert appeared for a reply or repost**:
  - By default `INCLUDE_REPLIES=false` and `INCLUDE_RETWEETS=false`.
