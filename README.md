# Hypex-stalkbot

A Discord alert bot that monitors **[@HYPEX](https://x.com/HYPEX)** on X (Twitter) and automatically pings a Discord role you choose (or `@everyone`) whenever HYPEX posts.

Supports **two deployment modes**:
1. **Free 24/7 GitHub Actions + Discord Webhook** *(Recommended — zero PC/server required, checks every ~15 minutes)*
2. **Always-On Discord Bot** *(60-second polling + `/hypex` slash commands on your PC, Docker, or cloud host)*

---

## Features

- **Real Role & `@everyone` Pings**: Sends explicit `allowed_mentions` (`{"parse": [], "roles": ["ROLE_ID"]}` for single-role webhook pings / `AllowedMentions(roles=[...])` for the bot, plus `@everyone` support) so mentions trigger real notifications instead of rendering as plain text.
- **No Historical Spam**: Silently seeds recent posts on first run and only alerts on brand-new posts going forward.
- **Rich Embeds + Native Video Playback**: Displays post text, images, timestamps, and quoted post links; video posts automatically unfurl via `fxtwitter.com` so videos play directly in Discord.
- **Crash-Safe Deduplication**: Tracks seen Snowflake post IDs atomically in `data/state.json` (and persists across GitHub Actions runs via cache).
- **Pluggable X Providers**: Defaults to `free_rss` (100% free, zero API keys, multi-mirror failover + FxTwitter enrichment), and also supports `rss` (custom RSSHub/Nitter feed), `x_api` (Official X API v2), or legacy `twitterapi_io`.

---

## X Data Providers (Updated Dec 20, 2026)

X discontinued its free API tier (Official X API v2 is pay-per-use at `$0.005`/post read and `$0.010`/user read) and **TwitterAPI.io permanently shut down on December 19, 2026** (`HTTP 410 service_discontinued`). The bot now defaults to **`free_rss`**, which polls 11 verified public RSS mirrors with automatic failover, `status.d420.net` mirror discovery, and free FxTwitter enrichment for full text, multi-image galleries, video flags, and quoted posts.

| Provider (`X_PROVIDER`) | Secret Required | Notes |
| --- | --- | --- |
| `free_rss` *(Default, 100% free)* | **None** | Cycles through 11 public RSS mirrors with failover + dynamic discovery and enriches posts via `api.fxtwitter.com`. |
| `rss` | `X_RSS_URL` | Works with any single custom RSS 2.0 or Atom feed (for example, a self-hosted RSSHub instance). |
| `x_api` | `X_BEARER_TOKEN` from [developer.x.com](https://developer.x.com) | Official X API v2 pay-per-use credits (`GET /2/users/:id/tweets` with `since_id`). |
| `twitterapi_io` *(Discontinued)* | `TWITTERAPI_IO_KEY` | Service permanently shut down on Dec 19, 2026; ignored unless `X_PROVIDER=twitterapi_io` is explicitly set. |

*(In Webhook / GitHub Actions mode, `X_PROVIDER` defaults to `free_rss` automatically — any old `TWITTERAPI_IO_KEY` secret is ignored.)*

---

## Quickest Setup: Free 24/7 via GitHub Actions + Discord Webhook

This repository already includes [`.github/workflows/hypex-alerts.yml`](.github/workflows/hypex-alerts.yml) (`HYPEX X Alerts`), which runs [`webhook_runner.py`](webhook_runner.py) every ~15 minutes at zero hosting and zero API cost.

### Step 1: Create a Discord Webhook (1 minute)
1. Open your Discord server and right-click the channel where alerts should go (e.g., `#hypex-alerts`) -> **Edit Channel**.
2. Go to **Integrations** -> **Webhooks** -> **New Webhook** (or **Create Webhook**).
3. Name it `HYPEX Alerts` (optional) and click **Copy Webhook URL**.
   - Keep this URL secret! Never paste it publicly.

### Step 2: Add the Webhook Secret (and Ping Role) on GitHub
1. Open **[Repository Actions Secrets](https://github.com/DvTMs/Hypex-stalkbot/settings/secrets/actions)**.
2. Click **New repository secret** and add:
   - Name: `DISCORD_WEBHOOK_URL` -> Value: *(the Discord Webhook URL from Step 1)*
3. **No X API key is required!** *(Only add `X_BEARER_TOKEN` or `X_RSS_URL` if you want to override `free_rss`.)*
4. Open **[Repository Actions Variables](https://github.com/DvTMs/Hypex-stalkbot/settings/variables/actions)**, click **New repository variable**, and set:
   - Name: `PING_TARGET` -> Value: *(your Discord Role ID)*

> [!TIP]
> Name your Discord alert role something simple and easy to recognize, like **`Hypex-ping`**, so server members can easily opt in or mute it. To copy its ID, enable **Settings → Advanced → Developer Mode**, right-click the role in **Server Settings → Roles**, and click **Copy Role ID**. Renaming the role later will not change its Role ID.

### Step 3: Test Immediately
1. Open the **[Actions tab](https://github.com/DvTMs/Hypex-stalkbot/actions)** on GitHub.
2. Click **HYPEX X Alerts** in the left sidebar.
3. Click **Run workflow**, choose **`send_latest_post`** (or **`send_test_alert`**) in the **Action to run** dropdown, leave **`Enable ping for send_latest_post / send_test_alert`** checked (optionally fill **`ping_role_id`** to override `PING_TARGET` for this run), and click the green **Run workflow** button.
4. Your Discord channel will immediately receive the alert with the post content and a ping for your configured role (e.g., `@Hypex-ping`)! After that, GitHub Actions (or `cron-job.org` calling `workflow_dispatch`) checks `@HYPEX` every ~15 minutes and pings your configured role whenever HYPEX posts something new.

### Optional GitHub Repository Variables
Under **Settings -> Secrets and variables -> Actions -> Variables**, you can optionally customize:
- `PING_TARGET`: default `none` — set to a Discord **Role ID** (tip: name the role something easy like `Hypex-ping`). Also accepts `<@&ROLE_ID>`, `@everyone`, `@here`, or `none`.
- `X_USERNAME`: default `HYPEX`
- `X_PROVIDER`: default `free_rss`
- `X_RSS_MIRRORS`: optional comma-separated custom mirror origins/RSS URLs for `free_rss`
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
2. Copy `.env.example` to `.env` and set `DISCORD_TOKEN` (`X_PROVIDER` defaults to keyless `free_rss`; no X API key is required).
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
| `/hypex ping [role] [target]` | Pick a Discord role (`role:@YourRole`) or pass a target (`ROLE_ID`, `<@&ROLE_ID>`, `@everyone`, `@here`, or `none`). |
| `/hypex filters <replies> <retweets>` | Enable or disable alerts for replies and retweets/reposts. |
| `/hypex pause` / `/hypex resume` | Pause or resume automatic polling. |
| `/hypex check` | Force an immediate poll right now. |
| `/hypex test [ping]` | Send a sample alert (`ping` defaults to `False`). |

---

## Troubleshooting

- **Role mention or `@everyone` shows up in the message but doesn't trigger a ping/notification sound**:
  - **Discord Notification Settings**: Right-click your Discord server icon -> **Notification Settings** and make sure **"Suppress All Role `@mentions`"** (for role pings) and/or **"Suppress `@everyone` and `@here`"** (for `@everyone`) are turned **OFF**. Also verify you have the role assigned, the channel isn't muted, and your status isn't Do Not Disturb.
  - **In Webhook mode**: Make sure `PING_TARGET` is set to the numeric Role ID (or `<@&ROLE_ID>`, `@everyone`, or `@here`), and channel permissions allow mentions if using `@everyone`.
  - **In Full Bot mode**: Verify the bot has **Mention `@everyone`, `@here`, and All Roles** enabled in both Server Roles and Channel Permissions.
- **GitHub Actions workflow skipped with a missing secrets warning**:
  - Add `DISCORD_WEBHOOK_URL` at **Settings -> Secrets and variables -> Actions**. No X API key is needed when using the default `free_rss` provider.
- **No alert appeared for a reply or repost**:
  - By default `INCLUDE_REPLIES=false` and `INCLUDE_RETWEETS=false`.
