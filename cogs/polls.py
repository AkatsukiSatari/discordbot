import asyncio
from datetime import timedelta, timezone
import logging
import re
import time

import discord
from discord import app_commands
from discord.ext import commands, tasks

from cogs.poll_helpers import build_poll, open_poll

log = logging.getLogger(__name__)
CHAT = (discord.TextChannel, discord.Thread, discord.VoiceChannel)


def resolve_channel(interaction, channel_id):
    if channel_id == interaction.channel_id:
        return interaction.channel
    channel = interaction.guild.get_channel_or_thread(channel_id)
    if not isinstance(channel, CHAT) or (isinstance(channel, discord.Thread) and channel.is_private()):
        raise ValueError("Không tìm thấy kênh. Với luồng riêng tư, hãy chạy lệnh trong luồng đó.")
    return channel


def read_access(interaction, channel):
    if channel.id == interaction.channel_id:
        user, bot = interaction.permissions, interaction.app_permissions
    else:
        user = channel.permissions_for(interaction.user)
        bot = channel.permissions_for(interaction.guild.me)
    for who, p in (("Bạn", user), ("Wingsbeat", bot)):
        if not (p.view_channel and p.read_message_history):
            raise ValueError(f"{who} cần quyền xem kênh và đọc lịch sử tại kênh bình chọn.")
    return user


def check_send(channel, user, bot, *, creating=False):
    for who, perms in (("Bạn", user), ("Wingsbeat", bot)):
        send = perms.send_messages_in_threads if isinstance(channel, discord.Thread) else perms.send_messages
        if not (perms.view_channel and send):
            raise ValueError(f"{who} cần quyền xem và gửi tin nhắn ở kênh đích.")
        if creating and not perms.send_polls:
            raise ValueError(f"{who} cần quyền tạo bình chọn ở kênh đích.")


def check_destination(interaction, channel, *, creating=False):
    if not isinstance(channel, CHAT) or channel.guild.id != interaction.guild_id:
        raise ValueError("Hãy chọn kênh chat thuộc server này.")
    if channel.id == interaction.channel_id:
        user, bot = interaction.permissions, interaction.app_permissions
    else:
        user, bot = channel.permissions_for(interaction.user), channel.permissions_for(interaction.guild.me)
    check_send(channel, user, bot, creating=creating)
    if creating and not bot.read_message_history:
        raise ValueError("Wingsbeat cần quyền đọc lịch sử tại kênh bình chọn để chốt phiếu.")


def parse_reference(value, guild_id):
    raw = value.strip().removeprefix("<").removesuffix(">")
    link = re.fullmatch(
        r"https://(?:(?:canary|ptb|www)\.)?discord(?:app)?\.com/channels/"
        r"([0-9]{1,20})/([0-9]{1,20})/([0-9]{15,20})/?(?:\?[^\s]*)?", raw,
    )
    if link:
        if link[1] != str(guild_id):
            raise ValueError("Bình chọn phải thuộc server này.")
        raw = link[3]
    if not re.fullmatch(r"[0-9]{15,20}", raw) or not 0 < int(raw) < 2**63:
        raise ValueError("Chọn câu hỏi từ gợi ý hoặc dán liên kết tin nhắn bình chọn.")
    return int(raw), int(link[2]) if link else None


def summary(message):
    poll = message.poll
    def label_text(value, limit):
        text = discord.utils.escape_markdown(" ".join(value.split()))
        return text if len(text) <= limit else text[:limit - 1] + "…"

    rows = [f"📊 **Kết quả bình chọn** · [Xem bản gốc]({message.jump_url})",
            label_text(poll.question, 300)]
    best = max((a.vote_count for a in poll.answers), default=0)
    leaders = 0
    for index, answer in enumerate(poll.answers, 1):
        top = best and answer.vote_count == best
        leaders += bool(top)
        label = label_text(answer.text, 90)
        rows.append(f"{index}. {label} — **{answer.vote_count}**" + (" 🏆" if top else ""))
    if not best:
        rows.append("Không có phiếu bầu.")
    elif leaders > 1:
        rows.append(f"Có {leaders} lựa chọn đồng hạng nhất.")
    if poll.multiple:
        rows.append("Bình chọn cho phép chọn nhiều đáp án.")
    return "\n".join(rows)


class Polls(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.store = bot.store
        self.busy = set()

    async def cog_load(self):
        self.publish_due.start()

    async def cog_unload(self):
        self.publish_due.cancel()

    @tasks.loop(seconds=30)
    async def publish_due(self):
        for row in self.store.due():
            mid = row["message"]
            if mid in self.busy:
                continue
            if not row["destination"]:
                self.store.forget(row["guild"], mid)
                continue
            guild = self.bot.get_guild(row["guild"])
            if not guild or guild.unavailable or not guild.me:
                continue
            self.busy.add(mid)
            try:
                channel = guild.get_channel_or_thread(row["channel"])
                if not channel:
                    channel = await guild.fetch_channel(row["channel"])
                message = await channel.fetch_message(mid)
                if message.author.id != self.bot.user.id or not message.poll:
                    self.store.forget(guild.id, mid)
                    continue
                if not message.poll.is_finalised():
                    continue
                dest = guild.get_channel(row["destination"])
                if not isinstance(dest, discord.TextChannel):
                    raise ValueError("Kênh nhận kết quả không còn tồn tại.")
                member = await guild.fetch_member(row["publisher"])
                if isinstance(channel, discord.Thread) and channel.is_private():
                    if not channel.permissions_for(member).manage_threads:
                        await channel.fetch_member(member.id)
                check_send(dest, dest.permissions_for(member), dest.permissions_for(guild.me))
                src_perms = channel.permissions_for(member)
                if not (src_perms.view_channel and src_perms.read_message_history):
                    raise ValueError("Người đặt lịch không còn quyền xem bình chọn.")
                await self.publish(message, dest)
            except (discord.NotFound, discord.Forbidden, ValueError) as exc:
                log.warning("Không thể gửi kết quả %s: %s", mid, exc)
                self.store.forget(guild.id, mid)
            except Exception:
                log.exception("Sẽ thử lại khi tổng kết bình chọn %s.", mid)
            finally:
                self.busy.discard(mid)

    @publish_due.before_loop
    async def wait_for_bot(self):
        await self.bot.wait_until_ready()

    async def publish(self, message, destination):
        await destination.send(summary(message), allowed_mentions=discord.AllowedMentions.none())
        self.store.forget(message.guild.id, message.id)

    def can_read(self, interaction, channel):
        user = read_access(interaction, channel)
        if self.store.rule(interaction.guild_id, "endpoll") is None and not user.manage_messages:
            raise ValueError("Bạn cần quyền Quản lý tin nhắn tại kênh bình chọn hoặc được cấp /endpoll.")

    @app_commands.command(name="endpoll", description="Kết thúc bình chọn Wingsbeat và chọn kênh nhận kết quả")
    @app_commands.guild_only()
    @app_commands.describe(binh_chon="Chọn câu hỏi trong server hoặc dán link hay ID tin nhắn bình chọn",
                           kenh="Kênh chứa bình chọn, nếu muốn lọc hoặc tìm bình chọn cũ",
                           kenh_ket_qua="Kênh gửi tổng kết, ưu tiên hơn kênh đã chọn khi tạo")
    async def endpoll(self, interaction: discord.Interaction, binh_chon: str,
                      kenh: discord.TextChannel | None = None,
                      kenh_ket_qua: discord.TextChannel | None = None):
        await interaction.response.defer(ephemeral=True, thinking=True)
        gid = interaction.guild_id
        locked = None
        closed = False
        result = None
        try:
            mid, linked = parse_reference(binh_chon, gid)
            row = self.store.poll(gid, mid)
            source = linked or (row["channel"] if row else None)
            if kenh and source and source != kenh.id:
                raise ValueError("Kênh đã chọn không khớp với bình chọn.")
            channel = resolve_channel(interaction, source or (kenh.id if kenh else interaction.channel_id))
            self.can_read(interaction, channel)
            dest = kenh_ket_qua
            if not dest and row and row["destination"]:
                dest = resolve_channel(interaction, row["destination"])
            if dest:
                check_destination(interaction, dest)
            if mid in self.busy:
                raise ValueError("Bình chọn này đang được xử lý.")
            self.busy.add(mid)
            locked = mid
            message = await channel.fetch_message(mid)
            if message.author.id != interaction.client.user.id or not message.poll:
                raise ValueError("Chỉ có thể kết thúc bình chọn do Wingsbeat đăng.")
            if not open_poll(message.poll):
                raise ValueError(f"[Bình chọn này]({message.jump_url}) đã kết thúc.")
            updated = await message.end_poll()
            closed = True
            result = f"Đã kết thúc bình chọn. [Xem kết quả]({message.jump_url})"
            if dest:
                self.store.remember(gid, mid, channel.id, message.poll.question, time.time(),
                                    dest.id, interaction.user.id)
                if updated.poll and updated.poll.is_finalised():
                    await self.publish(updated, dest)
                    result += f" Đã gửi tổng kết tới {dest.mention}."
                else:
                    result += f" Bot sẽ gửi tới {dest.mention} khi Discord chốt số phiếu."
            else:
                self.store.forget(gid, mid)
        except ValueError as exc:
            result = str(exc)
        except (discord.HTTPException, TimeoutError) as exc:
            if closed:
                result = f"[Bình chọn]({message.jump_url}) đã đóng. Chưa gửi được tổng kết, bot sẽ thử lại."
            elif isinstance(exc, discord.NotFound):
                result = "Không tìm thấy tin nhắn hoặc kênh. Kiểm tra liên kết và ID."
            elif isinstance(exc, discord.Forbidden):
                result = "Discord từ chối thao tác. Hãy kiểm tra quyền của Wingsbeat tại kênh đích."
            else:
                log.exception("Lỗi chốt bình chọn")
                result = "Chưa xác nhận được kết quả. Hãy kiểm tra bình chọn trước khi thử lại."
        finally:
            if locked is not None:
                self.busy.discard(locked)
        await interaction.edit_original_response(content=result)

    @endpoll.autocomplete("binh_chon")
    async def suggest_polls(self, interaction: discord.Interaction, current: str):
        query = current.strip().casefold()
        results = {}
        selected = interaction.namespace.kenh
        filter_id = int(selected.id) if selected else None

        def add(mid, question, channel, created):
            if query not in question.casefold() and query not in str(mid):
                return
            when = created.astimezone(timezone(timedelta(hours=7)))
            title = " ".join(question.split())[:52]
            label = f"{title} · #{channel.name[:16]} · {when:%d/%m %H:%M} · #{str(mid)[-6:]}"
            results[mid] = app_commands.Choice(name=label[:100], value=str(mid))

        for row in self.store.active(interaction.guild_id):
            if filter_id and row["channel"] != filter_id:
                continue
            try:
                channel = resolve_channel(interaction, row["channel"])
                self.can_read(interaction, channel)
            except ValueError:
                continue
            add(row["message"], row["question"], channel, discord.utils.snowflake_time(row["message"]))
            if len(results) == 25:
                break
        if results:
            return list(results.values())
        # Older polls have no SQLite entry. Search the chosen channel or use a link.
        try:
            channel = resolve_channel(interaction, filter_id or interaction.channel_id)
            self.can_read(interaction, channel)
            async with asyncio.timeout(2):
                async for msg in channel.history(limit=100):
                    if msg.author.id == interaction.client.user.id and msg.poll and open_poll(msg.poll):
                        add(msg.id, msg.poll.question, channel, msg.created_at)
                        if len(results) == 25:
                            break
        except (ValueError, discord.HTTPException, TimeoutError):
            pass
        return list(results.values())

    @app_commands.command(name="poll", description="Tạo bình chọn Wingsbeat và chọn kênh đăng")
    @app_commands.guild_only()
    @app_commands.describe(
        cau_hoi="Câu hỏi bình chọn",
        lua_chon="Từ 2 đến 10 đáp án, cách nhau bằng |. Ví dụ: Thứ bảy | Chủ nhật",
        so_gio="Thời hạn từ 1 đến 768 giờ, mặc định 24 giờ",
        chon_nhieu="Cho phép chọn nhiều đáp án, mặc định tắt",
        kenh="Kênh đăng bình chọn, mặc định là kênh hiện tại",
        kenh_ket_qua="Gửi thêm bảng tổng kết vào kênh này khi hết hạn hoặc được chốt sớm",
    )
    async def poll(self, interaction: discord.Interaction,
                   cau_hoi: app_commands.Range[str, 1, 300],
                   lua_chon: app_commands.Range[str, 3, 600],
                   so_gio: app_commands.Range[int, 1, 768] = 24,
                   chon_nhieu: bool = False,
                   kenh: discord.TextChannel | None = None,
                   kenh_ket_qua: discord.TextChannel | None = None):
        channel = kenh or interaction.channel
        try:
            check_destination(interaction, channel, creating=True)
            if kenh_ket_qua:
                check_destination(interaction, kenh_ket_qua)
                read_access(interaction, channel)
            poll = build_poll(cau_hoi, lua_chon, so_gio, chon_nhieu)
        except ValueError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            message = await channel.send(
                f"Bình chọn của {interaction.user.mention}", poll=poll,
                allowed_mentions=discord.AllowedMentions.none(),
            )
            expiry = message.poll.expires_at if message.poll else None
            self.store.remember(interaction.guild_id, message.id, channel.id, poll.question,
                                expiry.timestamp() if expiry else time.time() + so_gio * 3600,
                                kenh_ket_qua.id if kenh_ket_qua else None, interaction.user.id)
            result = f"Đã tạo [bình chọn]({message.jump_url}) tại {channel.mention} trong {so_gio} giờ."
            if kenh_ket_qua:
                result += f" Tổng kết sẽ được gửi tới {kenh_ket_qua.mention}."
        except discord.Forbidden:
            result = "Bot không thể đăng bình chọn. Kiểm tra quyền gửi tin nhắn và tạo bình chọn."
        except discord.HTTPException:
            log.exception("Discord từ chối đăng bình chọn")
            result = "Discord không đăng được bình chọn. Hãy kiểm tra kênh và thử lại."
        await interaction.edit_original_response(content=result)
