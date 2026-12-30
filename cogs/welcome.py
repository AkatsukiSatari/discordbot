import logging

import discord
from discord.ext import commands

from config import WELCOME_CHANNEL_ID

log = logging.getLogger(__name__)


class Welcome(commands.Cog):
    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        if member.bot:
            return
        guild = member.guild
        channel = guild.get_channel(WELCOME_CHANNEL_ID) if WELCOME_CHANNEL_ID else None
        channel = channel or guild.system_channel
        if not isinstance(channel, discord.TextChannel) or not channel.permissions_for(guild.me).send_messages:
            log.warning("Chưa có kênh chào có quyền gửi tin ở server %s.", guild.id)
            return
        try:
            name = discord.utils.escape_markdown(guild.name)
            await channel.send(
                f"👋 Chào mừng {member.mention} đến với **{name}**! Chúc bạn chơi vui nhé!",
                allowed_mentions=discord.AllowedMentions(users=[member], roles=False, everyone=False),
            )
        except discord.HTTPException:
            log.exception("Không gửi được lời chào ở server %s.", guild.id)
