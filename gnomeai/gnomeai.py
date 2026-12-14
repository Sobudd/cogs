import asyncio
import logging
import re
from urllib.parse import urlsplit

import aiohttp
import discord

from redbot.core import commands, Config


log = logging.getLogger("red.gnomeai")

MODEL_NAME = "qwen3:8b"

MAX_HISTORY = 20
COOLDOWN_SECONDS = 5
MAX_DISCORD_MESSAGE_LENGTH = 1900
DEFAULT_OLLAMA_URL = "http://localhost:11434/api/chat"


DEFAULT_PROMPT = """
You are Gnomie, a friendly and knowledgeable Discord assistant.

Be conversational and natural.
Be concise unless detail is requested.
Avoid mentioning that you are an AI unless directly asked.
Remember previous conversation context when relevant.
Do not fabricate facts.
"""


class Gnomie(commands.Cog):
    """Ollama-powered assistant."""

    def __init__(self, bot):
        self.bot = bot

        self.config = Config.get_conf(
            self,
            identifier=82746192837461,
            force_registration=True
        )

        self.config.register_guild(
            enabled=False,
            system_prompt=DEFAULT_PROMPT
        )

        self.config.register_global(
            ollama_url=DEFAULT_OLLAMA_URL
        )

        self.config.register_member(history=[])

        # Retained so clearmemory can remove histories saved by older versions.
        self.config.register_user(
            history=[]
        )

        self.cooldowns = {}
        self.history_locks = {}

    # ------------------------------------------------
    # Commands
    # ------------------------------------------------

    @commands.group()
    @commands.is_owner()
    @commands.guild_only()
    async def gnomie(self, ctx):
        """Gnomie configuration."""
        pass

    @gnomie.command()
    async def enable(self, ctx):
        await self.config.guild(ctx.guild).enabled.set(True)
        await ctx.send("✅ Gnomie enabled in this server.")

    @gnomie.command()
    async def disable(self, ctx):
        await self.config.guild(ctx.guild).enabled.set(False)
        await ctx.send("✅ Gnomie disabled in this server.")

    @gnomie.command()
    async def status(self, ctx):
        enabled = await self.config.guild(ctx.guild).enabled()

        await ctx.send(
            f"Gnomie is currently {'enabled' if enabled else 'disabled'}."
        )

    @gnomie.command()
    async def clearmemory(self, ctx):
        await self.config.clear_all_members()
        await self.config.clear_all_users()
        await ctx.send(
            "✅ All stored conversation memory cleared.",
            allowed_mentions=discord.AllowedMentions.none()
        )

    @gnomie.command()
    async def prompt(self, ctx, *, prompt: str):
        await self.config.guild(ctx.guild).system_prompt.set(prompt)
        await ctx.send("✅ System prompt updated.")

    @gnomie.command()
    async def seturl(self, ctx, *, url: str):
        try:
            parsed_url = urlsplit(url)
            parsed_url.port
        except ValueError:
            parsed_url = None

        if (
            parsed_url is None
            or parsed_url.scheme not in ("http", "https")
            or not parsed_url.hostname
            or parsed_url.username is not None
            or parsed_url.password is not None
            or parsed_url.query
            or parsed_url.fragment
            or any(character.isspace() for character in url)
        ):
            await ctx.send(
                "Provide a valid HTTP(S) Ollama API URL without credentials, "
                "query parameters, or fragments."
            )
            return

        await self.config.ollama_url.set(url)
        await ctx.send("✅ Ollama endpoint updated.")

    # ------------------------------------------------
    # Message Listener
    # ------------------------------------------------

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):

        if not message.guild:
            return

        if message.author.bot:
            return

        bot_user = self.bot.user
        if bot_user is None or bot_user not in message.mentions:
            return

        enabled = await self.config.guild(message.guild).enabled()

        if not enabled:
            return

        prompt_text = re.sub(
            rf"<@!?{bot_user.id}>",
            "",
            message.content
        ).strip()

        if not prompt_text:
            return

        cooldown_key = (message.guild.id, message.author.id)
        now = asyncio.get_running_loop().time()
        last_use = self.cooldowns.get(cooldown_key, 0)

        if now - last_use < COOLDOWN_SECONDS:
            return

        self.cooldowns[cooldown_key] = now

        async with message.channel.typing():
            try:
                reply = await self.ask_ollama(
                    message.guild,
                    message.author,
                    prompt_text
                )
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
                log.exception("Failed to get a response from Ollama")
                await message.channel.send(
                    "⚠️ I couldn't get a response from Ollama.",
                    allowed_mentions=discord.AllowedMentions.none()
                )
                return

            mentioned_users = [
                user for user in message.mentions
                if user.id != bot_user.id
            ]
            await self.send_long_message(
                message.channel,
                reply,
                mentioned_users
            )

    # ------------------------------------------------
    # Ollama
    # ------------------------------------------------

    async def ask_ollama(
        self,
        guild,
        user,
        prompt
    ):
        lock_key = (guild.id, user.id)
        lock = self.history_locks.setdefault(lock_key, asyncio.Lock())

        async with lock:
            guild_config = self.config.guild(guild)
            member_config = self.config.member(user)
            system_prompt = await guild_config.system_prompt()
            history = await member_config.history()

            messages = [
                {
                    "role": "system",
                    "content": system_prompt
                },
                *history,
                {
                    "role": "user",
                    "content": prompt
                }
            ]

            payload = {
                "model": MODEL_NAME,
                "messages": messages,
                "stream": False
            }

            timeout = aiohttp.ClientTimeout(total=120)

            async with aiohttp.ClientSession(timeout=timeout) as session:
                ollama_url = await self.config.ollama_url()
                async with session.post(ollama_url, json=payload) as response:
                    response.raise_for_status()
                    data = await response.json()

            response_message = (
                data.get("message") if isinstance(data, dict) else None
            )
            assistant_reply = (
                response_message.get("content")
                if isinstance(response_message, dict)
                else None
            )
            if (
                not isinstance(assistant_reply, str)
                or not assistant_reply.strip()
            ):
                raise ValueError("Ollama returned an empty or invalid response.")

            history.extend(
                [
                    {
                        "role": "user",
                        "content": prompt
                    },
                    {
                        "role": "assistant",
                        "content": assistant_reply
                    }
                ]
            )
            history = history[-MAX_HISTORY:]

            await member_config.history.set(history)

            return assistant_reply

    # ------------------------------------------------
    # Utilities
    # ------------------------------------------------

    async def send_long_message(
        self,
        channel,
        text,
        mentioned_users
    ):
        mentioned_user_ids = {str(user.id) for user in mentioned_users}
        text = re.sub(
            r"(?<![\w<])@(\d{15,20})(?!\d)",
            lambda match: (
                f"<@{match.group(1)}>"
                if match.group(1) in mentioned_user_ids
                else match.group(0)
            ),
            text
        )
        allowed_mentions = discord.AllowedMentions(
            users=mentioned_users,
            roles=False,
            everyone=False,
            replied_user=False
        )

        while text:
            chunk = text[:MAX_DISCORD_MESSAGE_LENGTH]
            if len(text) > MAX_DISCORD_MESSAGE_LENGTH:
                split_at = max(chunk.rfind("\n"), chunk.rfind(" "))
                if split_at > 0:
                    chunk = chunk[:split_at]

            await channel.send(
                chunk,
                allowed_mentions=allowed_mentions
            )
            text = text[len(chunk):].lstrip()
