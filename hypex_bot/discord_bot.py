from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime

import discord
import httpx
from discord import app_commands
from discord.ext import commands, tasks

from hypex_bot.config import Settings
from hypex_bot.formatter import build_notification, normalize_ping_target
from hypex_bot.models import Post, ProviderAuthError, ProviderError, RateLimitError
from hypex_bot.providers import create_provider
from hypex_bot.state import StateStore
from hypex_bot.watcher import PollResult, PostWatcher

logger = logging.getLogger(__name__)


class HypexGroup(app_commands.Group):
    """Slash command group for managing @HYPEX X alerts."""

    def __init__(self, bot: HypexStalkBot) -> None:
        super().__init__(
            name="hypex",
            description="Configure and monitor @HYPEX X notifications",
            default_permissions=discord.Permissions(manage_guild=True),
        )
        self.bot = bot

    @app_commands.command(name="status", description="Show current tracker status and settings")
    async def status(self, interaction: discord.Interaction) -> None:
        state = self.bot.state
        settings = self.bot.settings
        channel_id = state.effective_channel_id(settings.discord_channel_id)
        ping_target = normalize_ping_target(state.effective_ping_target(settings.ping_target))
        include_replies = state.effective_include_replies(settings.include_replies)
        include_retweets = state.effective_include_retweets(settings.include_retweets)

        channel_display = f"<#{channel_id}> (`{channel_id}`)" if channel_id else "Not configured"
        ping_display = f"`{ping_target}`" if ping_target else "Disabled (`none`)"
        if state.last_seen_id and state.last_seen_id.isdigit():
            last_seen_display = (
                f"[{state.last_seen_id}]"
                f"(https://x.com/{settings.x_username}/status/{state.last_seen_id})"
            )
        elif state.last_seen_id:
            last_seen_display = f"`{state.last_seen_id}`"
        else:
            last_seen_display = "None yet"

        embed = discord.Embed(
            title=f"Hypex Stalkbot Status — @{settings.x_username}",
            color=0x1DA1F2,
        )
        embed.add_field(
            name="X Account",
            value=f"[@{settings.x_username}](https://x.com/{settings.x_username})",
            inline=True,
        )
        embed.add_field(name="Provider", value=f"`{settings.x_provider}`", inline=True)
        state_label = (
            "Paused"
            if state.paused
            else ("Active" if state.initialized else "Waiting to seed")
        )
        embed.add_field(
            name="State",
            value=state_label,
            inline=True,
        )
        embed.add_field(name="Alert Channel", value=channel_display, inline=True)
        embed.add_field(name="Ping Target", value=ping_display, inline=True)
        embed.add_field(
            name="Poll Interval", value=f"{settings.poll_interval_seconds}s", inline=True
        )
        replies_flag = "on" if include_replies else "off"
        retweets_flag = "on" if include_retweets else "off"
        embed.add_field(
            name="Filters",
            value=f"Replies: `{replies_flag}` | Retweets: `{retweets_flag}`",
            inline=False,
        )
        embed.add_field(name="Last Seen Post", value=last_seen_display, inline=False)
        if state.last_error:
            embed.add_field(
                name="Last Error",
                value=f"```{state.last_error[:900]}```",
                inline=False,
            )

        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="channel", description="Set the channel where X alerts are posted")
    @app_commands.describe(channel="Target text channel for @HYPEX notifications")
    async def set_channel(
        self, interaction: discord.Interaction, channel: discord.TextChannel
    ) -> None:
        self.bot.state.channel_id = channel.id
        self.bot.state.save()
        self.bot.reset_channel_warning()

        missing = self.bot.missing_channel_permissions(channel)
        msg = f"Alert channel updated to {channel.mention}."
        if missing:
            msg += (
                "\n\n⚠️ **Warning:** The bot is missing these permissions in "
                f"{channel.mention}: **{', '.join(missing)}**. "
                "Grant them in Server/Channel Settings so alerts and `@everyone` pings work."
            )
        await interaction.response.send_message(msg, ephemeral=True)

    @app_commands.command(
        name="ping",
        description="Set a Discord role or target to ping for alerts",
    )
    @app_commands.describe(
        role="Pick a Discord role from your server to ping",
        target="Or enter @everyone, @here, <@&ROLE_ID>, ROLE_ID, or none",
    )
    async def set_ping(
        self,
        interaction: discord.Interaction,
        role: discord.Role | None = None,
        target: str | None = None,
    ) -> None:
        if role is not None:
            normalized = f"<@&{role.id}>"
        elif target is not None:
            normalized = normalize_ping_target(target)
        else:
            await interaction.response.send_message(
                "Choose a `role` from the dropdown or pass `target` "
                "(`ROLE_ID`, `<@&ROLE_ID>`, `@everyone`, `@here`, or `none`).",
                ephemeral=True,
            )
            return

        self.bot.state.ping_target = normalized
        self.bot.state.save()

        if not normalized:
            await interaction.response.send_message(
                "Ping notifications disabled (`none`). Alerts will still be sent without pings.",
                ephemeral=True,
            )
            return

        note = ""
        if normalized in {"@everyone", "@here"}:
            note = (
                " Make sure the bot has the **Mention Everyone** permission in the alert channel."
            )
        label = f"{role.mention} (`{role.id}`)" if role is not None else f"`{normalized}`"
        await interaction.response.send_message(
            f"Ping target updated to {label}.{note}",
            ephemeral=True,
        )

    @app_commands.command(
        name="filters", description="Configure whether replies and retweets trigger alerts"
    )
    @app_commands.describe(
        replies="Include @HYPEX replies in alerts",
        retweets="Include @HYPEX reposts/retweets in alerts",
    )
    async def set_filters(
        self, interaction: discord.Interaction, replies: bool, retweets: bool
    ) -> None:
        self.bot.state.include_replies = replies
        self.bot.state.include_retweets = retweets
        self.bot.state.save()
        await interaction.response.send_message(
            f"Updated filters — Replies: `{'on' if replies else 'off'}`, "
            f"Retweets: `{'on' if retweets else 'off'}`.",
            ephemeral=True,
        )

    @app_commands.command(name="pause", description="Pause automatic X polling")
    async def pause(self, interaction: discord.Interaction) -> None:
        self.bot.state.paused = True
        self.bot.state.save()
        await interaction.response.send_message("Paused `@HYPEX` alert polling.", ephemeral=True)

    @app_commands.command(name="resume", description="Resume automatic X polling")
    async def resume(self, interaction: discord.Interaction) -> None:
        self.bot.state.paused = False
        self.bot.state.save()
        await interaction.response.send_message("Resumed `@HYPEX` alert polling.", ephemeral=True)

    @app_commands.command(name="check", description="Check X for new @HYPEX posts right now")
    async def check(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        channel_id = self.bot.state.effective_channel_id(self.bot.settings.discord_channel_id)
        if channel_id is None:
            await interaction.followup.send(
                "No alert channel is configured yet. Run `/hypex channel #your-channel` first.",
                ephemeral=True,
            )
            return

        try:
            result, sent_count = await self.bot.run_poll_cycle(force=True)
        except ProviderError as exc:
            await interaction.followup.send(f"Check failed: {exc}", ephemeral=True)
            return
        except discord.Forbidden:
            await interaction.followup.send(
                "Found posts, but failed to send to the Discord channel due to missing "
                "permissions (`View Channels`, `Send Messages`, `Embed Links`, "
                "`Mention Everyone`).",
                ephemeral=True,
            )
            return
        except Exception as exc:
            logger.exception("Manual check failed")
            await interaction.followup.send(f"Unexpected error: {exc}", ephemeral=True)
            return

        if result.seeded:
            await interaction.followup.send(
                f"Initial baseline seeded with {result.seeded_count} recent post(s). "
                "New posts from now on will trigger alerts.",
                ephemeral=True,
            )
            return

        if sent_count > 0:
            msg = f"Posted {sent_count} new alert(s) to <#{channel_id}>."
            if result.skipped_posts:
                msg += f" ({len(result.skipped_posts)} older backlog post(s) skipped by burst cap.)"
            await interaction.followup.send(msg, ephemeral=True)
        else:
            await interaction.followup.send("No new posts found.", ephemeral=True)

    @app_commands.command(
        name="test", description="Send a sample alert to verify channel and ping setup"
    )
    @app_commands.describe(
        ping="Set to true to test the live ping (@everyone/role). Defaults to false."
    )
    async def test_alert(
        self, interaction: discord.Interaction, ping: bool = False
    ) -> None:
        await interaction.response.defer(ephemeral=True)
        channel_id = self.bot.state.effective_channel_id(self.bot.settings.discord_channel_id)
        if channel_id is None:
            await interaction.followup.send(
                "No alert channel is configured yet. Run `/hypex channel #your-channel` first.",
                ephemeral=True,
            )
            return

        channel = await self.bot.resolve_channel(channel_id)
        if channel is None:
            await interaction.followup.send(
                f"Could not find or access channel `{channel_id}`. "
                "Check bot permissions or re-set it with `/hypex channel`.",
                ephemeral=True,
            )
            return

        username = self.bot.settings.x_username
        sample_post = Post(
            id="1800000000000000000",
            url=f"https://x.com/{username}",
            author_handle=username,
            author_name=username,
            author_avatar=None,
            text=(
                f"Test notification from Hypex Stalkbot! Alerts for @{username} "
                "will appear in this channel."
            ),
            created_at=datetime.now(UTC),
        )
        ping_target = (
            self.bot.state.effective_ping_target(self.bot.settings.ping_target) if ping else ""
        )
        payload = build_notification(
            sample_post,
            ping_target,
            use_fxtwitter_for_video=self.bot.settings.use_fxtwitter_for_video,
        )

        try:
            if payload.embeds:
                await channel.send(
                    content=payload.content,
                    embeds=list(payload.embeds),
                    allowed_mentions=payload.allowed_mentions,
                )
            elif payload.embed is not None:
                await channel.send(
                    content=payload.content,
                    embed=payload.embed,
                    allowed_mentions=payload.allowed_mentions,
                )
            else:
                await channel.send(
                    content=payload.content,
                    allowed_mentions=payload.allowed_mentions,
                )
        except discord.Forbidden:
            await interaction.followup.send(
                f"Missing permissions in <#{channel_id}>. Ensure the bot has: "
                "**View Channels**, **Send Messages**, **Embed Links**, and **Mention Everyone**.",
                ephemeral=True,
            )
            return
        except discord.HTTPException as exc:
            await interaction.followup.send(
                f"Failed to send test alert: {exc}",
                ephemeral=True,
            )
            return

        await interaction.followup.send(
            f"Sent test alert to <#{channel_id}> (live ping={'enabled' if ping else 'disabled'}).",
            ephemeral=True,
        )


class HypexStalkBot(commands.Bot):
    """Discord bot that monitors an X account and sends alerts on new posts."""

    def __init__(self, settings: Settings) -> None:
        intents = discord.Intents.default()
        super().__init__(command_prefix="!", intents=intents)
        self.settings = settings
        self.state = StateStore(settings.state_file)
        self.http_client: httpx.AsyncClient | None = None
        self.watcher: PostWatcher | None = None
        self._missing_channel_warned = False
        self._poll_lock = asyncio.Lock()

    def reset_channel_warning(self) -> None:
        self._missing_channel_warned = False

    def missing_channel_permissions(
        self, channel: discord.abc.GuildChannel | discord.Thread
    ) -> list[str]:
        me = channel.guild.me
        if me is None:
            return []
        perms = channel.permissions_for(me)
        missing: list[str] = []
        if not perms.view_channel:
            missing.append("View Channels")
        if isinstance(channel, discord.Thread):
            if not perms.send_messages_in_threads:
                missing.append("Send Messages in Threads")
        elif not perms.send_messages:
            missing.append("Send Messages")
        if not perms.embed_links:
            missing.append("Embed Links")
        if not perms.mention_everyone:
            missing.append("Mention Everyone")
        return missing

    async def resolve_channel(
        self, channel_id: int
    ) -> discord.abc.Messageable | None:
        channel = self.get_channel(channel_id)
        if channel is None:
            try:
                channel = await self.fetch_channel(channel_id)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException) as exc:
                logger.error("Failed to fetch Discord channel %s: %s", channel_id, exc)
                return None

        if not isinstance(channel, discord.abc.Messageable):
            logger.error("Channel %s is not messageable", channel_id)
            return None
        return channel

    async def setup_hook(self) -> None:
        self.http_client = httpx.AsyncClient(timeout=30.0)
        provider = create_provider(self.settings, self.state, self.http_client)
        self.watcher = PostWatcher(self.settings, self.state, provider)

        self.tree.add_command(HypexGroup(self))
        if self.settings.discord_guild_id:
            guild = discord.Object(id=self.settings.discord_guild_id)
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
            logger.info("Synced slash commands to guild %s", self.settings.discord_guild_id)
        else:
            await self.tree.sync()
            logger.info("Synced global slash commands")

        self.poll_loop.change_interval(seconds=self.settings.poll_interval_seconds)
        self.poll_loop.start()

    async def on_ready(self) -> None:
        channel_id = self.state.effective_channel_id(self.settings.discord_channel_id)
        logger.info(
            "Logged in as %s (id=%s) | guilds=%d | watching=@%s via %s | channel=%s",
            self.user,
            self.user.id if self.user else "?",
            len(self.guilds),
            self.settings.x_username,
            self.settings.x_provider,
            channel_id or "unset",
        )

    async def close(self) -> None:
        if self.poll_loop.is_running():
            self.poll_loop.cancel()
        if self.http_client is not None:
            await self.http_client.aclose()
            self.http_client = None
        await super().close()

    async def run_poll_cycle(self, *, force: bool = False) -> tuple[PollResult, int]:
        assert self.watcher is not None
        async with self._poll_lock:
            channel_id = self.state.effective_channel_id(self.settings.discord_channel_id)
            if channel_id is None:
                if not self._missing_channel_warned:
                    logger.warning(
                        "No target Discord channel configured. Set DISCORD_CHANNEL_ID or run "
                        "/hypex channel #your-channel in Discord."
                    )
                    self._missing_channel_warned = True
                return PollResult(posts_to_send=[], skipped_posts=[], poll_start=0), 0

            channel = await self.resolve_channel(channel_id)
            if channel is None:
                raise RuntimeError(f"Discord channel {channel_id} is unavailable")

            result = await self.watcher.poll(force=force)
            if result.seeded:
                logger.info(
                    "Seeded @%s baseline with %d recent post(s) (last_seen_id=%s)",
                    self.settings.x_username,
                    result.seeded_count,
                    self.state.last_seen_id,
                )
                return result, 0

            if result.backoff_seconds is not None:
                logger.debug(
                    "Skipping poll during backoff (%.1fs remaining)", result.backoff_seconds
                )
                return result, 0

            ping_target = self.state.effective_ping_target(self.settings.ping_target)
            sent_count = 0

            for idx, post in enumerate(result.posts_to_send):
                payload = build_notification(
                    post,
                    ping_target,
                    use_fxtwitter_for_video=self.settings.use_fxtwitter_for_video,
                )
                try:
                    if payload.embeds:
                        await channel.send(
                            content=payload.content,
                            embeds=list(payload.embeds),
                            allowed_mentions=payload.allowed_mentions,
                        )
                    elif payload.embed is not None:
                        await channel.send(
                            content=payload.content,
                            embed=payload.embed,
                            allowed_mentions=payload.allowed_mentions,
                        )
                    else:
                        await channel.send(
                            content=payload.content,
                            allowed_mentions=payload.allowed_mentions,
                        )
                except discord.Forbidden:
                    logger.error(
                        "Missing permissions in channel %s. Required: View Channels, "
                        "Send Messages, Embed Links, Mention Everyone.",
                        channel_id,
                    )
                    raise
                except discord.HTTPException as exc:
                    logger.error("Failed to deliver post %s to Discord: %s", post.id, exc)
                    raise

                self.watcher.mark_delivered(post)
                sent_count += 1
                logger.info("Sent Discord alert for @%s post %s", post.author_handle, post.id)

                if idx < len(result.posts_to_send) - 1:
                    await asyncio.sleep(1.5)

            self.watcher.finish_poll(result)
            if result.skipped_posts:
                logger.warning(
                    "Skipped %d backlog post(s) due to MAX_POSTS_PER_POLL=%d",
                    len(result.skipped_posts),
                    self.settings.max_posts_per_poll,
                )
            return result, sent_count

    @tasks.loop(seconds=60)
    async def poll_loop(self) -> None:
        if self.state.paused:
            return
        try:
            await self.run_poll_cycle(force=False)
        except ProviderAuthError as exc:
            logger.error("Provider authentication error (check your API credentials): %s", exc)
        except RateLimitError as exc:
            logger.warning("Rate limited by provider: %s", exc)
        except ProviderError as exc:
            logger.warning("Provider error during poll: %s", exc)
        except discord.DiscordException as exc:
            logger.error("Discord delivery error during poll: %s", exc)
        except Exception:
            logger.exception("Unexpected error during poll loop")

    @poll_loop.before_loop
    async def before_poll_loop(self) -> None:
        await self.wait_until_ready()
