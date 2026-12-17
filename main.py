import json
import random
from datetime import datetime, timezone, timedelta

import os
from dotenv import load_dotenv

import disnake
from disnake.ext import commands, tasks

from Database import (
    get_user, add_user, update_voice_time, update_coins, update_bonus_time,
    get_last_bonus_time, update_stream_time, get_all_users, update_xp,
    add_isolation, get_isolation, get_all_isolations, remove_isolation,
    add_bot, get_bot, update_bot_voice_time, get_all_bots
)

# Настройки системы уровней
LEVEL_UP_CHANNEL_ID = 0  # ID канала для поздравлений с уровнем из войса (0 = не слать)
MESSAGE_XP_COOLDOWN = 30  # Кулдаун в секундах между начислениями за сообщения
MESSAGE_MIN_LENGTH = 5  # Минимум символов в сообщении
MESSAGE_XP_MIN = 10
MESSAGE_XP_MAX = 15
VOICE_XP_PER_MINUTE = 10

message_xp_cooldowns = {}

load_dotenv()
token = os.getenv("BOT_TOKEN")
ISOLATION_ROLE_ID = 1245425080025223188
LOG_CHANNEL_ID = 1245330407977783369
# Color = "0xc540f1"

bot = commands.Bot(command_prefix="!", help_command=None, intents=(disnake.Intents.all()))
voice_session_start_times = {}
stream_session_start_times = {}
bot_voice_session_start_times = {}


def xp_for_next_level(level: int) -> int:
    return 5 * (level ** 2) + 50 * level + 100


def get_level_progress(total_xp: int):
    """Возвращает (уровень, текущий_опыт_на_уровне, нужно_до_следующего)."""
    level = 0
    remaining_xp = max(0, int(total_xp))
    while True:
        needed = xp_for_next_level(level)
        if remaining_xp < needed:
            return level, remaining_xp, needed
        remaining_xp -= needed
        level += 1


def make_progress_bar(current: int, needed: int, length: int = 12) -> str:
    if needed <= 0:
        return "▓" * length
    ratio = max(0.0, min(1.0, current / needed))
    filled = int(round(ratio * length))
    return "▓" * filled + "░" * (length - filled)


async def grant_xp(user_id: int, amount: int, display_name: str = None, channel=None):
    if amount <= 0:
        return

    user = get_user(user_id)
    if not user:
        add_user(user_id)
        user = get_user(user_id)

    old_xp = (user[6] or 0) if len(user) > 6 else 0
    old_level = get_level_progress(old_xp)[0]

    new_xp = old_xp + amount
    new_level = get_level_progress(new_xp)[0]

    update_xp(user_id, amount, new_level)

    if new_level > old_level:
        target_channel = channel or (bot.get_channel(LEVEL_UP_CHANNEL_ID) if LEVEL_UP_CHANNEL_ID else None)
        if target_channel:
            name = display_name
            if name is None and hasattr(target_channel, "guild"):
                m = target_channel.guild.get_member(user_id)
                name = m.display_name if m else f"Участник {user_id}"
            name = name or f"Участник {user_id}"

            embed = disnake.Embed(
                title="🎉 Новый уровень!",
                description=f"**{name}** достиг **{new_level}** уровня!",
                color=0xc540f1
            )
            try:
                await target_channel.send(
                    embed=embed,
                    allowed_mentions=disnake.AllowedMentions.none()
                )
            except disnake.HTTPException:
                pass


@bot.event
async def on_message(message: disnake.Message):
    if not message.author.bot and message.guild and not message.content.startswith("!"):
        clean_text = message.content.strip()
        unique_chars = set(clean_text.lower().replace(" ", ""))
        if len(clean_text) >= MESSAGE_MIN_LENGTH and len(unique_chars) >= 3:
            now = datetime.now(timezone.utc)
            last_time = message_xp_cooldowns.get(message.author.id)
            if last_time is None or (now - last_time).total_seconds() >= MESSAGE_XP_COOLDOWN:
                message_xp_cooldowns[message.author.id] = now
                xp_gain = random.randint(MESSAGE_XP_MIN, MESSAGE_XP_MAX)
                await grant_xp(
                    message.author.id,
                    xp_gain,
                    display_name=message.author.display_name,
                    channel=message.channel
                )

    await bot.process_commands(message)


@bot.event
async def on_ready():
    print(f"Bot {bot.user} is ready to work")
    await bot.change_presence(
        status=disnake.Status.do_not_disturb,
        activity=disnake.Activity(type=disnake.ActivityType.watching, name="Смотрит за порядком")
    )

    now = datetime.now(timezone.utc)
    for guild in bot.guilds:
        for channel in guild.voice_channels:
            for member in channel.members:
                if member.bot:
                    add_bot(member.id, member.display_name)
                    if member.id not in bot_voice_session_start_times:
                        bot_voice_session_start_times[member.id] = now
                    continue
                if not get_user(member.id):
                    add_user(member.id)
                if member.id not in voice_session_start_times:
                    voice_session_start_times[member.id] = now
            recalculate_channel_streams(channel, now)

    if not live_checkpoint_loop.is_running():
        live_checkpoint_loop.start()

    if not check_isolations_loop.is_running():
        check_isolations_loop.start()


@tasks.loop(minutes=1)
async def check_isolations_loop():
    now = datetime.now(timezone.utc)
    for user_id, guild_id, channel_id, role_ids_json, release_time_iso in get_all_isolations():
        if now < datetime.fromisoformat(release_time_iso):
            continue

        guild = bot.get_guild(guild_id)
        if guild:
            member = guild.get_member(user_id)
            if member:
                saved_ids = json.loads(role_ids_json)
                restored_roles = [
                    guild.get_role(rid) for rid in saved_ids
                    if guild.get_role(rid) is not None and not guild.get_role(rid).managed
                ]
                try:
                    await member.edit(roles=restored_roles, reason="Срок изоляции истёк")
                except disnake.HTTPException:
                    pass

                channel = bot.get_channel(channel_id)
                if channel:
                    try:
                        await channel.send(
                            embed=disnake.Embed(
                                title="Изоляция завершена",
                                description=f"{member.display_name} снова свободен!",
                                color=0xc540f1
                            )
                        )
                    except disnake.HTTPException:
                        pass

        remove_isolation(user_id)


@bot.event
async def on_member_join(member):
    iso = get_isolation(member.id)
    if iso and datetime.now(timezone.utc) < datetime.fromisoformat(iso[4]):
        isolation_role = member.guild.get_role(ISOLATION_ROLE_ID)
        if isolation_role:
            await member.add_roles(isolation_role, reason="Возврат в изоляцию после перезахода")
        return

    role = disnake.utils.get(member.guild.roles, id=1150404115327889558)
    channel = bot.get_channel(937774179963523172)

    embed = disnake.Embed(
        title="Новый участник!",
        description=f"{member.name}, добро пожаловать на сервер!",
        color=0xc540f1
    )

    await member.add_roles(role)
    await channel.send(embed=embed)


@bot.command()
async def profile(ctx, member: disnake.Member = None):
    await show_profile(ctx, member)


@bot.slash_command(description="Просмотреть профиль пользователя.")
async def profile(inter: disnake.ApplicationCommandInteraction, member: disnake.Member = None):
    await show_profile(inter, member)


async def show_profile(ctx_or_inter, member: disnake.Member = None):
    member = member or ctx_or_inter.author
    now = datetime.now(timezone.utc)

    if member.bot:
        add_bot(member.id, member.display_name)
        bot_row = get_bot(member.id)
        saved_bot_min = (bot_row[2] or 0) if bot_row else 0
        active_bot_sec = (
            (now - bot_voice_session_start_times[member.id]).total_seconds()
            if member.id in bot_voice_session_start_times else 0
        )
        total_bot_hours = (saved_bot_min + active_bot_sec / 60) / 60

        embed = disnake.Embed(title=f"🤖 {member.display_name} (Bot)", color=0xc540f1)
        if member.id in bot_voice_session_start_times:
            embed.description = "🎙️ В войсе"
        embed.add_field(name="Voice Time", value=f"{total_bot_hours:.2f} hours", inline=False)
        embed.set_thumbnail(url=member.display_avatar.url)
    else:
        user = get_user(member.id)
        if not user:
            add_user(member.id)
            user = get_user(member.id)

        saved_voice_min = user[2] or 0
        active_voice_sec = (
            (now - voice_session_start_times[member.id]).total_seconds()
            if member.id in voice_session_start_times else 0
        )
        total_voice_hours = (saved_voice_min + active_voice_sec / 60) / 60

        saved_stream_min = (user[5] or 0) if len(user) > 5 else 0
        active_stream_sec = (
            (now - stream_session_start_times[member.id]).total_seconds()
            if member.id in stream_session_start_times else 0
        )
        total_stream_hours = (saved_stream_min + active_stream_sec / 60) / 60

        saved_coins = user[3] or 0
        live_coins = saved_coins + int(active_voice_sec // 60)

        status_badges = []
        if member.id in voice_session_start_times:
            status_badges.append("🎙️ В войсе")
        if member.id in stream_session_start_times:
            status_badges.append("🔴 Стримит")

        embed = disnake.Embed(title=f"{member.display_name}'s Profile", color=0xc540f1)
        if status_badges:
            embed.description = " • ".join(status_badges)

        embed.add_field(name="Voice Time", value=f"{total_voice_hours:.2f} hours", inline=False)
        embed.add_field(name="Stream Time", value=f"{total_stream_hours:.2f} hours", inline=False)
        saved_xp = (user[6] or 0) if len(user) > 6 else 0
        total_xp = saved_xp + int(active_voice_sec // 60) * VOICE_XP_PER_MINUTE
        level, cur_xp, need_xp = get_level_progress(total_xp)
        embed.add_field(name="Level", value=f"{level} ({cur_xp} / {need_xp} XP)", inline=False)
        embed.add_field(name="Coins", value=f"{live_coins} coins", inline=False)
        embed.set_thumbnail(url=member.display_avatar.url)

    if isinstance(ctx_or_inter, disnake.ApplicationCommandInteraction):
        await ctx_or_inter.response.send_message(embed=embed, ephemeral=True)
    else:
        await ctx_or_inter.send(embed=embed)
        await ctx_or_inter.message.delete()


def recalculate_channel_streams(channel, now: datetime):
    if channel is None:
        return

    human_members = [m for m in channel.members if not m.bot]
    has_viewers = len(human_members) >= 2

    for m in human_members:
        is_streaming_to_someone = bool(m.voice and m.voice.self_stream and has_viewers)

        if is_streaming_to_someone and m.id not in stream_session_start_times:
            stream_session_start_times[m.id] = now

        elif not is_streaming_to_someone and m.id in stream_session_start_times:
            start_time = stream_session_start_times.pop(m.id)
            duration = int((now - start_time).total_seconds() // 60)
            if duration > 0:
                update_stream_time(m.id, duration)


@tasks.loop(minutes=1)
async def live_checkpoint_loop():
    now = datetime.now(timezone.utc)

    for user_id, start_time in list(voice_session_start_times.items()):
        full_minutes = int((now - start_time).total_seconds() // 60)
        if full_minutes > 0:
            voice_session_start_times[user_id] = start_time + timedelta(minutes=full_minutes)
            update_voice_time(user_id, full_minutes)
            update_coins(user_id, full_minutes)
            await grant_xp(user_id, full_minutes * VOICE_XP_PER_MINUTE)

    for user_id, start_time in list(stream_session_start_times.items()):
        full_minutes = int((now - start_time).total_seconds() // 60)
        if full_minutes > 0:
            update_stream_time(user_id, full_minutes)
            stream_session_start_times[user_id] = start_time + timedelta(minutes=full_minutes)

    for bot_id, start_time in list(bot_voice_session_start_times.items()):
        full_minutes = int((now - start_time).total_seconds() // 60)
        if full_minutes > 0:
            update_bot_voice_time(bot_id, full_minutes)
            bot_voice_session_start_times[bot_id] = start_time + timedelta(minutes=full_minutes)


@bot.event
async def on_voice_state_update(member, before, after):
    now = datetime.now(timezone.utc)

    if member.bot:
        if after.channel is not None and member.id not in bot_voice_session_start_times:
            add_bot(member.id, member.display_name)
            bot_voice_session_start_times[member.id] = now
        elif before.channel is not None and after.channel is None:
            start_time = bot_voice_session_start_times.pop(member.id, None)
            if start_time:
                duration = int((now - start_time).total_seconds() // 60)
                if duration > 0:
                    update_bot_voice_time(member.id, duration, member.display_name)
        return

    if not get_user(member.id):
        add_user(member.id)

    now = datetime.now(timezone.utc)

    if before.channel is None and after.channel is not None:
        voice_session_start_times[member.id] = now

    elif before.channel is not None and after.channel is None:
        start_time = voice_session_start_times.pop(member.id, None)
        if start_time:
            duration = int((now - start_time).total_seconds() // 60)
            if duration > 0:
                update_voice_time(member.id, duration)
                update_coins(member.id, duration)
                await grant_xp(member.id, duration * VOICE_XP_PER_MINUTE, display_name=member.display_name)

        stream_start = stream_session_start_times.pop(member.id, None)
        if stream_start:
            stream_duration = int((now - stream_start).total_seconds() // 60)
            if stream_duration > 0:
                update_stream_time(member.id, stream_duration)

    if before.channel is not None:
        recalculate_channel_streams(before.channel, now)
    if after.channel is not None and after.channel != before.channel:
        recalculate_channel_streams(after.channel, now)


@bot.command()
async def top(ctx, category: str = "all"):
    await show_top(ctx, category.lower())


@bot.slash_command(description="Посмотреть таблицу лидеров сервера.")
async def top(
        inter: disnake.ApplicationCommandInteraction,
        category: str = commands.Param(
            default="all",
            description="Категория рейтинга",
            choices={
                "Общий топ (топ-5 по всем категориям)": "all",
                "Часы в войсе (топ-10)": "voice",
                "Часы стримов (топ-10)": "stream",
                "Уровень и опыт (топ-10)": "xp",
                "Коины (топ-10)": "coins",
                "Боты в войсе (топ-10)": "bots"

            }
        )
):
    await show_top(inter, category)


async def show_top(ctx_or_inter, category: str = "all"):
    guild = ctx_or_inter.guild
    if guild is None:
        return

    now = datetime.now(timezone.utc)
    medals = ["🥇", "🥈", "🥉"]
    embed = disnake.Embed(title=f"🏆 Лидерборд сервера {guild.name}", color=0xc540f1)

    if category in ("bots", "боты", "бот"):
        bot_stats = []
        seen_ids = set()

        for bot_id, bot_name, voice_min in get_all_bots():
            seen_ids.add(bot_id)
            member = guild.get_member(bot_id)
            if member is None:
                continue
            active_sec = (
                (now - bot_voice_session_start_times[bot_id]).total_seconds()
                if bot_id in bot_voice_session_start_times else 0
            )
            total_hours = ((voice_min or 0) + active_sec / 60) / 60
            live_mark = " 🎙️" if bot_id in bot_voice_session_start_times else ""
            if total_hours > 0:
                bot_stats.append((member.display_name, live_mark, total_hours))

        for bot_id, start_time in bot_voice_session_start_times.items():
            if bot_id in seen_ids:
                continue
            member = guild.get_member(bot_id)
            if member is None:
                continue
            total_hours = (now - start_time).total_seconds() / 3600
            if total_hours > 0:
                bot_stats.append((member.display_name, " 🎙️", total_hours))

        bot_stats.sort(key=lambda x: x[2], reverse=True)
        bot_lines = []
        for bot_idx, (name, live_mark, hours) in enumerate(bot_stats[:10]):
            bot_prefix = medals[bot_idx] if bot_idx < 3 else f"**{bot_idx + 1}.**"
            bot_lines.append(f"{bot_prefix} **{name}**{live_mark} — **{hours:.2f}** ч.")

        embed.add_field(
            name="🤖 Топ-10 ботов в войсе",
            value="\n".join(bot_lines) if bot_lines else "Пока нет данных",
            inline=False
        )
    else:
        rows = get_all_users()
        stats = []

        for user_id, voice_min, coins, stream_min, saved_xp, _saved_level in rows:
            member = guild.get_member(user_id)
            if member is None or member.bot:
                continue

            active_voice_sec = (
                (now - voice_session_start_times[user_id]).total_seconds()
                if user_id in voice_session_start_times else 0
            )
            active_stream_sec = (
                (now - stream_session_start_times[user_id]).total_seconds()
                if user_id in stream_session_start_times else 0
            )

            total_voice_hours = ((voice_min or 0) + active_voice_sec / 60) / 60
            total_stream_hours = ((stream_min or 0) + active_stream_sec / 60) / 60
            total_xp = (saved_xp or 0) + int(active_voice_sec // 60) * VOICE_XP_PER_MINUTE
            total_coins = (coins or 0) + int(active_voice_sec // 60)

            live_mark = ""
            if user_id in stream_session_start_times:
                live_mark = " 🔴"
            elif user_id in voice_session_start_times:
                live_mark = " 🎙️"

            stats.append({
                "member": member,
                "live": live_mark,
                "voice": total_voice_hours,
                "stream": total_stream_hours,
                "coins": total_coins,
                "xp": total_xp,
            })

        def format_lines(key: str, suffix: str, limit: int) -> str:
            filtered = [item for item in stats if item[key] > 0]
            sorted_list = sorted(filtered, key=lambda x: x[key], reverse=True)
            lines = []
            for idx, item in enumerate(sorted_list[:limit]):
                prefix = medals[idx] if idx < 3 else f"**{idx + 1}.**"
                if key == "xp":
                    lvl = get_level_progress(item["xp"])[0]
                    lines.append(
                        f"{prefix} **{item['member'].display_name}**{item['live']} — ур. **{lvl}** ({item['xp']} XP)")
                else:
                    val = f"{item[key]:.2f}" if isinstance(item[key], float) else f"{item[key]}"
                    lines.append(f"{prefix} **{item['member'].display_name}**{item['live']} — **{val}** {suffix}")
            return "\n".join(lines) if lines else "Пока нет данных"

        if category in ("voice", "войс"):
            embed.add_field(name="🎙️ Топ-10 по времени в войсе", value=format_lines("voice", "ч.", 10), inline=False)
        elif category in ("stream", "стрим", "стримы"):
            embed.add_field(name="🔴 Топ-10 по времени стримов", value=format_lines("stream", "ч.", 10), inline=False)
        elif category in ("xp", "level", "уровень", "опыт"):
            embed.add_field(name="⭐ Топ-10 по уровню и опыту", value=format_lines("xp", "XP", 10), inline=False)
        elif category in ("coins", "коины"):
            embed.add_field(name="🪙 Топ-10 по коинам", value=format_lines("coins", "коинов", 10), inline=False)
        else:
            embed.add_field(name="🎙️ Топ-5 по времени в войсе", value=format_lines("voice", "ч.", 5), inline=False)
            embed.add_field(name="🔴 Топ-5 по времени стримов", value=format_lines("stream", "ч.", 5), inline=False)
            embed.add_field(name="⭐ Топ-5 по уровню и опыту", value=format_lines("xp", "XP", 5), inline=False)
            embed.add_field(name="🪙 Топ-5 по коинам", value=format_lines("coins", "коинов", 5), inline=False)

    embed.set_footer(text="Учитываются текущие активные сессии в реальном времени")

    if isinstance(ctx_or_inter, disnake.ApplicationCommandInteraction):
        await ctx_or_inter.response.send_message(
            embed=embed,
            ephemeral=True,
            allowed_mentions=disnake.AllowedMentions.none()
        )
    else:
        await ctx_or_inter.send(
            embed=embed,
            allowed_mentions=disnake.AllowedMentions.none()
        )
        await ctx_or_inter.message.delete()


@bot.command()
async def rank(ctx, member: disnake.Member = None):
    await show_rank(ctx, member)


@bot.slash_command(description="Посмотреть уровень и опыт пользователя.")
async def rank(
        inter: disnake.ApplicationCommandInteraction,
        user: str = commands.Param(default=None, description="Выберите участника из списка или введите ник")
):
    target_member = None
    if user and inter.guild:
        if user.isdigit():
            target_member = inter.guild.get_member(int(user))
        if target_member is None:
            query = user.lower()
            target_member = disnake.utils.find(
                lambda m: m.display_name.lower() == query or m.name.lower() == query,
                inter.guild.members
            )
        if target_member is None:
            await inter.response.send_message(
                embed=disnake.Embed(
                    title="Ошибка",
                    description="Пользователь не найден на сервере.",
                    color=0xc540f1
                ),
                ephemeral=True
            )
            return

    await show_rank(inter, target_member)


@rank.autocomplete("user")
async def rank_user_autocomplete(inter: disnake.ApplicationCommandInteraction, current: str):
    if not inter.guild:
        return {}
    query = current.lower()
    matches = {}
    for m in inter.guild.members:
        if m.bot:
            continue
        if query in m.display_name.lower() or query in m.name.lower():
            label = f"{m.display_name} ({m.name})" if m.display_name != m.name else m.display_name
            matches[label[:100]] = str(m.id)
            if len(matches) >= 25:
                break
    return matches


async def show_rank(ctx_or_inter, member: disnake.Member = None):
    guild = ctx_or_inter.guild
    if guild is None:
        return

    member = member or ctx_or_inter.author
    if member.bot:
        msg = "У ботов нет уровней и опыта — для них считается только время в войсе."
        if isinstance(ctx_or_inter, disnake.ApplicationCommandInteraction):
            await ctx_or_inter.response.send_message(msg, ephemeral=True)
        else:
            await ctx_or_inter.send(msg)
            await ctx_or_inter.message.delete()
        return

    user = get_user(member.id)
    if not user:
        add_user(member.id)
        user = get_user(member.id)

    now = datetime.now(timezone.utc)
    saved_xp = (user[6] or 0) if len(user) > 6 else 0
    active_voice_sec = (
        (now - voice_session_start_times[member.id]).total_seconds()
        if member.id in voice_session_start_times else 0
    )
    total_xp = saved_xp + int(active_voice_sec // 60) * VOICE_XP_PER_MINUTE
    level, cur_xp, need_xp = get_level_progress(total_xp)
    percent = int((cur_xp / need_xp) * 100) if need_xp > 0 else 100
    bar = make_progress_bar(cur_xp, need_xp, length=12)

    xp_ranking = []
    for uid, _v_min, _coins, _s_min, u_xp, _u_lvl in get_all_users():
        m = guild.get_member(uid)
        if m is None or m.bot:
            continue
        act_sec = (now - voice_session_start_times[uid]).total_seconds() if uid in voice_session_start_times else 0
        xp_ranking.append((uid, (u_xp or 0) + int(act_sec // 60) * VOICE_XP_PER_MINUTE))

    xp_ranking.sort(key=lambda x: x[1], reverse=True)
    place = next((i + 1 for i, (uid, _) in enumerate(xp_ranking) if uid == member.id), len(xp_ranking))

    embed = disnake.Embed(title=f"📊 Уровень — {member.display_name}", color=0xc540f1)
    if member.id in voice_session_start_times:
        embed.description = "🎙️ В войсе"
    embed.add_field(name="Уровень", value=f"**{level}**", inline=True)
    embed.add_field(name="Место в топе", value=f"**#{place}**", inline=True)
    embed.add_field(name="Всего опыта", value=f"**{total_xp}** XP", inline=True)
    embed.add_field(
        name=f"Прогресс до {level + 1} ур.",
        value=f"`{bar}` **{percent}%** (`{cur_xp} / {need_xp} XP`)",
        inline=False
    )
    embed.set_thumbnail(url=member.display_avatar.url)

    if isinstance(ctx_or_inter, disnake.ApplicationCommandInteraction):
        await ctx_or_inter.response.send_message(embed=embed, ephemeral=True)
    else:
        await ctx_or_inter.send(embed=embed)
        await ctx_or_inter.message.delete()


@bot.command()
async def bonus(ctx):
    await give_bonus(ctx)


@bot.slash_command(description="Получить бонусные коины")
async def bonus(inter: disnake.ApplicationCommandInteraction):
    await give_bonus(inter)


async def give_bonus(ctx_or_inter):
    user = get_user(ctx_or_inter.author.id)
    if not user:
        add_user(ctx_or_inter.author.id)

    last_bonus_time = get_last_bonus_time(ctx_or_inter.author.id)
    now = datetime.now(timezone.utc)

    if last_bonus_time is None or now - datetime.fromisoformat(last_bonus_time) >= timedelta(hours=1):
        update_coins(ctx_or_inter.author.id, 5)
        update_bonus_time(ctx_or_inter.author.id, now.isoformat())

        embed = disnake.Embed(title="Bonus", description=f"{ctx_or_inter.author.mention}, вам начислено 5 коинов!",
                              color=0xc540f1)
    else:
        next_available_time = datetime.fromisoformat(last_bonus_time) + timedelta(hours=1)
        wait_time = (next_available_time - now).total_seconds() // 60

        embed = disnake.Embed(title="Bonus",
                              description=f"{ctx_or_inter.author.mention}, команда `bonus` будет доступна через {int(wait_time)} минут.",
                              color=0xc540f1)

    if isinstance(ctx_or_inter, disnake.ApplicationCommandInteraction):
        await ctx_or_inter.response.send_message(embed=embed, ephemeral=True)
    else:
        await ctx_or_inter.send(embed=embed)
        await ctx_or_inter.message.delete()


@bot.command()
@commands.has_role(1150396345249693768)
async def addcoins(ctx, member: disnake.Member, amount: int):
    update_coins(member.id, amount)

    embed = disnake.Embed(title="Добавление коинов",
                          description=f"Коины успешно добавлены пользователю {member.display_name}.",
                          color=0xc540f1)
    await ctx.send(embed=embed)
    await ctx.message.delete()


@bot.command()
@commands.has_role(1150396345249693768)
async def removecoins(ctx, member: disnake.Member, amount: int):
    user = get_user(member.id)
    if user[3] >= amount:
        update_coins(member.id, -amount)
        embed = disnake.Embed(title="Списание коинов",
                              description=f"Списано {amount} коинов с пользователя {member.display_name}.",
                              color=0xc540f1)
        await ctx.send(embed=embed)
    else:
        embed = disnake.Embed(title="Ошибка",
                              description=f"У пользователя {member.display_name} недостаточно коинов для списания.",
                              color=0xc540f1)
        await ctx.send(embed=embed)

    await ctx.message.delete()


# Команда Say
@bot.slash_command(description="Сказать что угодно! Доступно для Элиты.",
                   default_member_permissions=disnake.Permissions(send_tts_messages=True))
async def say(inter: disnake.ApplicationCommandInteraction, *, message: str):
    embed = disnake.Embed(description=message, color=0xc540f1)
    await inter.response.send_message(embed=embed, ephemeral=False)


# Команда Help
@bot.command()
async def help(ctx):
    await send_help_message(ctx)


@bot.slash_command(description="Помощь по доступным командам.")
async def help(inter: disnake.ApplicationCommandInteraction):
    await send_help_message(inter)


async def send_help_message(interaction_or_context):
    embed = disnake.Embed(title="Список доступных команд", color=0xc540f1)
    embed.add_field(name="!profile [@user]", value="Позволяет просмотреть профиль пользователя.", inline=False)
    embed.add_field(name="!bonus", value="Ежечасный бонус в размере 5 коинов!", inline=False)
    embed.add_field(name="!rank [@user]", value="Позволяет просмотреть текущий уровень и опыт пользователя.",
                    inline=False)
    embed.add_field(name="!help", value="Помощь по доступным командам.", inline=False)
    embed.add_field(name="!top [voice/stream/coins]", value="Таблица лидеров сервера.", inline=False)

    if isinstance(interaction_or_context, disnake.ApplicationCommandInteraction):
        await interaction_or_context.response.send_message(embed=embed, ephemeral=True)
    else:
        await interaction_or_context.send(embed=embed)


@bot.slash_command(
    name="isolate",
    description="Временно изолировать участника сервера. Доступно только Администрации.",
    default_member_permissions=disnake.Permissions(ban_members=True)
)
async def isolate(
        inter: disnake.ApplicationCommandInteraction,
        member: disnake.Member,
        days: int,
        reason: str
):
    isolation_role = inter.guild.get_role(ISOLATION_ROLE_ID)
    if isolation_role is None:
        await inter.response.send_message("Роль изоляции не найдена на сервере.", ephemeral=True)
        return

    existing_iso = get_isolation(member.id)
    if existing_iso:
        role_ids_json = existing_iso[3]
    else:
        saved_role_ids = [
            role.id for role in member.roles
            if role != inter.guild.default_role and not role.managed and role.id != ISOLATION_ROLE_ID
        ]
        role_ids_json = json.dumps(saved_role_ids)

    release_time = datetime.now(timezone.utc) + timedelta(days=days)
    add_isolation(member.id, inter.guild.id, inter.channel.id, role_ids_json, release_time.isoformat())

    managed_roles = [r for r in member.roles if r.managed]
    await member.edit(roles=managed_roles + [isolation_role], reason=f"Изоляция: {reason}")

    await inter.response.send_message(
        embed=disnake.Embed(
            title="Пополнение в карцере!",
            description=f"{member.display_name} был отправлен в изолятор на {days} дн.\nПричина: {reason}",
            color=0xc540f1
        )
    )


@bot.slash_command(
    name="release",
    description="Досрочное освобождение пользователя из изоляции. Доступно только Администрации.",
    default_member_permissions=disnake.Permissions(ban_members=True)
)
async def release(inter: disnake.ApplicationCommandInteraction, member: disnake.Member):
    iso = get_isolation(member.id)
    if not iso:
        await inter.response.send_message(
            embed=disnake.Embed(
                title="Ошибка",
                description="Пользователь не находится в изоляции.",
                color=0xc540f1
            ),
            ephemeral=True
        )
        return

    saved_ids = json.loads(iso[3])
    restored_roles = [
        inter.guild.get_role(rid) for rid in saved_ids
        if inter.guild.get_role(rid) is not None and not inter.guild.get_role(rid).managed
    ]
    managed_roles = [r for r in member.roles if r.managed]

    await member.edit(roles=managed_roles + restored_roles, reason="Досрочное освобождение")
    remove_isolation(member.id)

    await inter.response.send_message(
        embed=disnake.Embed(
            title="Оправдан!",
            description=f"{member.display_name} был досрочно освобожден из изоляции.",
            color=0xc540f1
        )
    )


@bot.command()
async def avatar(ctx, member: disnake.Member = None):
    if member is None:
        member = ctx.author

    embed = disnake.Embed(title=f"{member.display_name}'s Avatar", color=0xc540f1)
    embed.set_image(url=member.display_avatar.url)
    await ctx.send(embed=embed)

    await ctx.message.delete()


@bot.slash_command(description="Получи Аватарку любого пользователя!")
async def avatar(inter, member: disnake.Member = None):
    if member is None:
        member = inter.author

    embed = disnake.Embed(title=f"{member.display_name}'s Avatar", color=0xc540f1)
    embed.set_image(url=member.display_avatar.url)
    await inter.response.send_message(embed=embed)


# Аудит-логи (удаление, редактирование сообщений и выход с сервера)
def get_audit_channel(guild: disnake.Guild):
    if not guild or not LOG_CHANNEL_ID:
        return None
    return guild.get_channel(LOG_CHANNEL_ID)


@bot.event
async def on_message_delete(message: disnake.Message):
    if message.author.bot or not message.guild:
        return
    log_channel = get_audit_channel(message.guild)
    if not log_channel or message.channel.id == LOG_CHANNEL_ID:
        return

    content = message.content if message.content else "*[Без текста]*"
    if len(content) > 1000:
        content = content[:1000] + "..."

    embed = disnake.Embed(
        title="🗑️ Сообщение удалено",
        description=f"**Автор:** {message.author.mention} (`{message.author.id}`)\n**Канал:** {message.channel.mention}",
        color=0xe74c3c,
        timestamp=datetime.now(timezone.utc)
    )
    embed.add_field(name="Содержимое", value=content, inline=False)

    if message.attachments:
        files_info = "\n".join(f"• `{att.filename}`" for att in message.attachments)
        embed.add_field(name="Вложения", value=files_info[:1000], inline=False)

    embed.set_thumbnail(url=message.author.display_avatar.url)
    await log_channel.send(embed=embed, allowed_mentions=disnake.AllowedMentions.none())


@bot.event
async def on_message_edit(before: disnake.Message, after: disnake.Message):
    if before.author.bot or not before.guild:
        return
    # Игнорируем срабатывания при подгрузке превью ссылок
    if before.content == after.content:
        return

    log_channel = get_audit_channel(before.guild)
    if not log_channel or before.channel.id == LOG_CHANNEL_ID:
        return

    old_text = before.content if before.content else "*[Пусто]*"
    new_text = after.content if after.content else "*[Пусто]*"
    if len(old_text) > 1000:
        old_text = old_text[:1000] + "..."
    if len(new_text) > 1000:
        new_text = new_text[:1000] + "..."

    embed = disnake.Embed(
        title="✏️ Сообщение изменено",
        description=(
            f"**Автор:** {before.author.mention} (`{before.author.id}`)\n"
            f"**Канал:** {before.channel.mention} • [Перейти к сообщению]({after.jump_url})"
        ),
        color=0xf1c40f,
        timestamp=datetime.now(timezone.utc)
    )
    embed.add_field(name="Было", value=old_text, inline=False)
    embed.add_field(name="Стало", value=new_text, inline=False)
    embed.set_thumbnail(url=before.author.display_avatar.url)
    await log_channel.send(embed=embed, allowed_mentions=disnake.AllowedMentions.none())


@bot.event
async def on_member_remove(member: disnake.Member):
    if member.bot:
        return
    log_channel = get_audit_channel(member.guild)
    if not log_channel:
        return

    roles = [r.name for r in member.roles if r != member.guild.default_role]
    roles_text = ", ".join(roles) if roles else "Нет ролей"
    joined_str = disnake.utils.format_dt(member.joined_at, style="R") if member.joined_at else "Неизвестно"

    embed = disnake.Embed(
        title="🚪 Участник покинул сервер",
        description=f"**Пользователь:** **{member.display_name}** (`{member.name}` / `{member.id}`)",
        color=0x95a5a6,
        timestamp=datetime.now(timezone.utc)
    )
    embed.add_field(name="Был на сервере с", value=joined_str, inline=True)
    embed.add_field(name="Роли на момент выхода", value=roles_text[:1000], inline=False)
    embed.set_thumbnail(url=member.display_avatar.url)
    await log_channel.send(embed=embed, allowed_mentions=disnake.AllowedMentions.none())


bot.run(token)
