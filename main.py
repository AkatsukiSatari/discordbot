import logging
import asyncio
import sys

import aiohttp
import discord
from discord.ext import commands
from imageio_ffmpeg import get_ffmpeg_exe

import config
from cogs.music import Music
from cogs.market import MarketCog
from cogs.fruit import FruitCog
from cogs.polls import Polls
from cogs.access import Access, AccessTree
from storage import Store
from cogs.welcome import Welcome
from music.search import Search, USER_AGENT
from music.library import Library

log = logging.getLogger(__name__)


class MusicBot(commands.Bot):
    def __init__(self, *, save_on_login=False, welcome=True):
        self.save_on_login = save_on_login
        intents = discord.Intents.none()
        intents.guilds = intents.voice_states = True
        intents.members = welcome
        super().__init__(command_prefix=commands.when_mentioned, help_command=None, tree_cls=AccessTree,
                         intents=intents, allowed_mentions=discord.AllowedMentions.none())
        self.web = None
        self.store = None
        self._sync_lock = asyncio.Lock()
        self._synced_guilds = set()
        self._global_synced = False

    async def setup_hook(self):
        # discord.py only calls this hook after Discord authenticates the bot.
        if self.save_on_login:
            try:
                config.save_token(self.http.token)
            except OSError:
                log.warning("Đăng nhập thành công nhưng không lưu được .env. Lần sau cần nhập lại.")
            self.save_on_login = False
        self.web = aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=12),
            headers={"User-Agent": USER_AGENT},
        )
        if self.intents.members:
            await self.add_cog(Welcome())
        self.store = Store(config.ENV_FILE.with_name("wingsbeat.sqlite3"))
        library = Library(self.store.db, config.ENV_FILE.with_name("music_library"))
        await self.add_cog(Music(self, Search(self.web, library)))
        self.polls = Polls(self)
        self.access = Access()
        self.market = MarketCog(self.store)
        self.fruits = FruitCog(self.store)
        await self.add_cog(self.market)
        await self.add_cog(self.fruits)
        await self.add_cog(self.access)
        await self.add_cog(self.polls)
        self.guild_commands = [cmd for cog in (self.polls, self.access, self.market, self.fruits)
                               for cmd in cog.get_app_commands()]
        for command in self.guild_commands:
            self.tree.remove_command(command.name)

    async def sync_guild_commands(self, guild):
        if config.TEST_GUILD_ID and guild.id != config.TEST_GUILD_ID:
            return
        async with self._sync_lock:
            if guild.id in self._synced_guilds:
                return
            if config.TEST_GUILD_ID:
                self.tree.copy_global_to(guild=guild)
            commands_to_sync = self.guild_commands
            for command in commands_to_sync:
                self.tree.add_command(command, guild=guild, override=True)
            try:
                registered = await self.tree.sync(guild=guild)
            except discord.HTTPException:
                log.exception("Không đồng bộ được lệnh trong server %s.", guild.id)
                return
            missing = {cmd.name for cmd in commands_to_sync} - {cmd.name for cmd in registered}
            if missing:
                log.error("Discord chưa xác nhận %s trong server %s.", sorted(missing), guild.id)
                return
            self._synced_guilds.add(guild.id)
            log.info("Discord đã xác nhận %s trong server %s.",
                     ", ".join("/" + cmd.name for cmd in commands_to_sync), guild.id)

    async def sync_commands(self):
        for guild in self.guilds:
            await self.sync_guild_commands(guild)
        if config.TEST_GUILD_ID or self._global_synced:
            return
        # Keep the old global poll available until the per-guild rollout succeeds.
        if any(g.id not in self._synced_guilds for g in self.guilds):
            return
        synced = await self.tree.sync()
        self._global_synced = True
        log.info("Đã đăng ký %d lệnh toàn cục.", len(synced))

    async def on_ready(self):
        log.info("Bot %s đang hoạt động trong %d server.", self.user, len(self.guilds))
        await self.sync_commands()
        if not self.guilds:
            permissions = discord.Permissions(view_channel=True, send_messages=True,
                                              connect=True, speak=True, send_polls=True,
                                              read_message_history=True)
            log.info("Mời bot vào server bằng liên kết %s",
                     discord.utils.oauth_url(self.user.id, permissions=permissions))

    async def on_guild_join(self, guild):
        log.info("Bot đã tham gia server. Tổng số server hiện tại: %d.", len(self.guilds))
        await self.sync_guild_commands(guild)

    async def on_guild_remove(self, guild):
        self._synced_guilds.discard(guild.id)
        for command in self.guild_commands:
            self.tree.remove_command(command.name, guild=guild)

    async def close(self):
        await self.remove_cog("Polls")
        if self.store:
            self.store.close()
        await self.remove_cog("Music")
        if self.web:
            await self.web.close()
        await super().close()


def run_bot():
    token = config.TOKEN
    rejected = False
    welcome = True
    while True:
        needs_input = not token
        if needs_input:
            token = config.prompt_token(rejected=rejected)
        try:
            MusicBot(save_on_login=needs_input, welcome=welcome).run(token, log_handler=None)
            return
        except discord.LoginFailure:
            log.warning("Discord từ chối token. Vui lòng nhập lại trong cửa sổ đăng nhập.")
            token = None
            rejected = True
        except discord.PrivilegedIntentsRequired:
            if not welcome:
                raise SystemExit("Discord từ chối kết nối. Kiểm tra quyền bot trong Developer Portal.") from None
            log.warning("Đang khởi động lại với các lệnh trong server. Để chào thành viên, bật "
                        "Server Members Intent trong Developer Portal rồi khởi động lại bot.")
            welcome = False
        except discord.Forbidden:
            raise SystemExit("Kiểm tra quyền cài bot, applications.commands và TEST_GUILD_ID.") from None


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    get_ffmpeg_exe()
    run_bot()


if __name__ == "__main__":
    fmt = "%(asctime)s %(levelname)s %(name)s | %(message)s"
    logging.basicConfig(level=logging.INFO, format=fmt)
    status = logging.FileHandler(config.ENV_FILE.with_name("bot-status.log"), mode="w", encoding="utf-8")
    status.setFormatter(logging.Formatter(fmt))
    log.addHandler(status)
    main()
