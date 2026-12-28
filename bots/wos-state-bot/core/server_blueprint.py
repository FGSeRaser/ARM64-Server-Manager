"""
Builds the whole Discord server in one go: roles, categories, channels, permissions, bot settings, panels.
Running it again only adds what is missing (nothing is deleted, existing channels keep their messages).
"""
import discord

from . import db
from .i18n import pick

ROLE_COLORS = {"leader": discord.Colour.from_rgb(238, 182, 64), "member": discord.Colour.from_rgb(102, 192, 244),
               "friend": discord.Colour.from_rgb(92, 184, 96)}

# key -> (German name, English name)
ROLES = {"leader": ("Leitung", "Leaders"), "member": ("Mitglied", "Member"), "friend": ("Freunde", "Friends")}

# Channels and categories always get English names (state server, many nations); the old German names are
# still recognised, so a server set up with an older version is simply renamed.
# category key -> (name, old German name, who may see it)
CATEGORIES = {
    "start": ("📋 Start", "📋 Start", "everyone"),
    "community": ("💬 Community", "💬 Community", "community"),
    "guides": ("📚 Guides", "📚 Guides", "guides"),
    "alliance": ("❄️ Alliance", "❄️ Allianz", "members"),
    "diplomacy": ("🤝 Diplomacy", "🤝 Diplomatie", "leaders"),
    "leaders": ("🛠️ Leadership", "🛠️ Leitung", "leaders"),
}

# channel key -> (category, name, old German name, topic de, topic en, members may write)
CHANNELS = {
    "registration": ("start", "👋-registration", "👋-registrierung",
                     "Hier registrieren: Knopf drücken, ID + Name eingeben, Ofen anklicken.",
                     "Register here: press the button, enter ID + name, click your furnace.", False),
    "calendar": ("community", "📅-event-calendar", "📅-event-kalender",
                 "Was wann startet – aktualisiert sich von selbst.", "What starts when – updates by itself.", False),
    "minister": ("community", "🏛️-svs-minister", "🏛️-svs-minister",
                 "SvS-Minister: per Knopf bewerben, Plan ist immer aktuell. Erinnerung 5 Min. vor deinem Slot.",
                 "SvS ministers: apply with a button, the plan is always up to date. Reminder 5 min before your slot.", False),
    "next_svs": ("community", "📣-next-svs", "📣-next-svs",
                 "Nächstes SvS: jeden Vorbereitungstag um 00:00 UTC, was heute Punkte bringt.",
                 "Next SvS: every preparation day at 00:00 UTC, what gives points today.", False),
    "svs_results": ("community", "🏆-svs-results", "🏆-svs-results",
                    "SvS-Ergebnisse mit Screenshot: Sieg oder Niederlage, Punktestand, Gegner.",
                    "SvS results with screenshot: win or loss, score, opponent.", False),
    "general": ("community", "💬-general", "💬-allgemein", "Für Mitglieder, Freunde und andere Allianzen.",
                "For members, friends and other alliances.", True),
    "english": ("community", "🌍-english", "🌍-english", "English chat for everyone.", "English chat for everyone.", True),
    "offtopic": ("community", "🎮-offtopic", "🎮-offtopic", "Alles außer Whiteout.", "Everything but Whiteout.", True),
    "events": ("alliance", "⏰-events", "⏰-events",
               "Erinnerungen, Umfragen und Bärenfalle – nach dem Bären Screenshot hier posten (Leitung).",
               "Reminders, polls and bear trap – leaders post the bear screenshot here.", False),
    "daily": ("alliance", "📋-daily-tasks", "📋-daily-tasks",
              "Jeden Tag um 00:00 UTC: was heute ansteht, mit Uhrzeiten. Erinnerung 10 Min. vorher.",
              "Every day at 00:00 UTC: what's on today, with times. Reminder 10 min before.", False),
    "codes": ("alliance", "🎁-codes", "🎁-codes",
              "Geschenkcode posten = wird automatisch für alle eingelöst.",
              "Post a gift code = it is redeemed for everyone automatically.", True),
    "chat": ("alliance", "💬-alliance-chat", "💬-allianz-chat", "Nur Allianz-Mitglieder.", "Alliance members only.", True),
    "screenshots": ("alliance", "📸-screenshots", "📸-screenshots",
                    "Ranglisten-Screenshots für Macht und Staats-Ranking.",
                    "Ranking screenshots for power and state ranking.", True),
    "control": ("leaders", "🛠️-controls", "🛠️-steuerung", "Leiter-Panel: alles per Knopf.", "Leader panel: everything with buttons.", True),
    "minister_review": ("leaders", "🗳️-minister-review", "🗳️-minister-review",
                        "Minister-Bewerbungen prüfen und Zeiten zuteilen.", "Review minister applications and assign times.", False),
    "log": ("leaders", "📜-bot-log", "📜-bot-log", "Was der Bot macht.", "What the bot does.", False),
}


def _layout_table():
    db.run("CREATE TABLE IF NOT EXISTS server_layout (guild_id INTEGER, key TEXT, object_id INTEGER, PRIMARY KEY (guild_id, key))")


def layout_get(guild_id: int, key: str):
    _layout_table()
    row = db.one("SELECT object_id FROM server_layout WHERE guild_id = ? AND key = ?", guild_id, key)
    return row["object_id"] if row else None


def layout_set(guild_id: int, key: str, object_id: int) -> None:
    _layout_table()
    db.run("INSERT OR REPLACE INTO server_layout (guild_id, key, object_id) VALUES (?, ?, ?)", guild_id, key, object_id)


BOT_PERMS = dict(view_channel=True, send_messages=True, embed_links=True, attach_files=True, read_message_history=True,
                 add_reactions=True, use_external_emojis=True, mention_everyone=True)


def missing_permissions(me: discord.Member) -> list:
    p = me.guild_permissions
    if p.administrator:
        return []
    need = {"manage_roles": "Rollen verwalten / Manage Roles", "manage_channels": "Kanäle verwalten / Manage Channels"}
    return [label for attr, label in need.items() if not getattr(p, attr)]


async def build(guild: discord.Guild, invoker: discord.Member, lang: str) -> dict:
    """Creates what is missing, renames old German channel names. Returns roles, channels, created, renamed."""
    role_lang = "en" if lang == "en" else "de"          # roles follow the server language, channels are English
    created, renamed, reason = [], [], "WOS State Bot: Server einrichten / server setup"
    me, gid = guild.me, guild.id

    roles = {}
    for key, (de, en) in ROLES.items():
        name = pick(role_lang, de, en)
        role = guild.get_role(layout_get(gid, f"role:{key}") or 0) or discord.utils.get(guild.roles, name=name) \
            or discord.utils.get(guild.roles, name=de) or discord.utils.get(guild.roles, name=en)
        if role is None:
            role = await guild.create_role(name=name, colour=ROLE_COLORS[key], hoist=True, mentionable=True, reason=reason)
            created.append(f"@{name}")
        layout_set(gid, f"role:{key}", role.id)
        roles[key] = role
    if roles["leader"] not in invoker.roles:
        try:
            await invoker.add_roles(roles["leader"], roles["member"], reason=reason)
        except discord.HTTPException:
            pass

    everyone, member, leader, friend = guild.default_role, roles["member"], roles["leader"], roles["friend"]
    bot_rights = discord.PermissionOverwrite(**BOT_PERMS)

    def category_rights(audience: str) -> dict:
        rights = {me: bot_rights, leader: discord.PermissionOverwrite(view_channel=True, send_messages=True, attach_files=True,
                                                                        manage_messages=True, mention_everyone=True)}
        if audience == "everyone":
            rights[everyone] = discord.PermissionOverwrite(view_channel=True, send_messages=False, add_reactions=False)
        elif audience == "members":
            rights[everyone] = discord.PermissionOverwrite(view_channel=False)
            rights[member] = discord.PermissionOverwrite(view_channel=True, read_message_history=True)
        elif audience in ("community", "guides"):
            write = audience == "community"
            rights[everyone] = discord.PermissionOverwrite(view_channel=False)
            for role in (member, friend):
                rights[role] = discord.PermissionOverwrite(view_channel=True, read_message_history=True, send_messages=write,
                                                           attach_files=write, add_reactions=True)
        else:
            rights[everyone] = discord.PermissionOverwrite(view_channel=False)
        return rights

    def find(key: str, names, pool):
        obj = guild.get_channel(layout_get(gid, key) or 0)
        if obj is None:
            for n in names:
                obj = discord.utils.get(pool, name=n)
                if obj is not None:
                    break
        return obj

    async def rename(obj, name):
        if obj.name != name:
            try:
                old = obj.name
                await obj.edit(name=name, reason=reason)
                renamed.append(f"{old} → {name}")
            except discord.HTTPException:
                pass

    categories = {}
    for key, (name, old, audience) in CATEGORIES.items():
        cat = find(f"cat:{key}", (name, old), guild.categories)
        if cat is None:
            cat = await guild.create_category(name, overwrites=category_rights(audience), reason=reason)
            created.append(name)
        else:
            await rename(cat, name)
        layout_set(gid, f"cat:{key}", cat.id)
        categories[key] = (cat, audience)

    from .guides import GUIDES, set_channel
    guide_channels = {f"guide:{k}": ("guides", v[4], v[3], f"{v[0]} {v[1]}", f"{v[0]} {v[2]}", False) for k, v in GUIDES.items()}
    channels = {}
    for key, (cat_key, name, old, topic_de, topic_en, members_write) in list(CHANNELS.items()) + list(guide_channels.items()):
        cat, audience = categories[cat_key]
        all_text = [c for c in guild.text_channels] if hasattr(guild, "text_channels") else \
            [c for k in guild.categories for c in k.text_channels]
        channel = find(f"ch:{key}", (name, old), all_text)
        if channel is None:
            rights = category_rights(audience)
            if audience == "members":
                rights[member] = discord.PermissionOverwrite(view_channel=True, read_message_history=True, send_messages=members_write,
                                                             attach_files=members_write, add_reactions=True)
            elif audience == "community" and not members_write:
                for role in (member, friend):
                    rights[role] = discord.PermissionOverwrite(view_channel=True, read_message_history=True, send_messages=False,
                                                               add_reactions=True)
            channel = await guild.create_text_channel(name, category=cat, overwrites=rights,
                                                      topic=pick(lang, topic_de, topic_en)[:1024], reason=reason)
            created.append(f"#{name}")
            channels[key] = (channel, True)
        else:
            await rename(channel, name)
            channels[key] = (channel, False)
        layout_set(gid, f"ch:{key}", channel.id)

    db.set_setting(gid, "admin_role_id", leader.id)
    db.set_setting(gid, "member_role_id", member.id)
    db.set_setting(gid, "event_role_id", member.id)
    db.set_setting(gid, "code_channel_id", channels["codes"][0].id)
    db.set_setting(gid, "reminder_channel_id", channels["events"][0].id)
    db.set_setting(gid, "log_channel_id", channels["log"][0].id)
    db.set_setting(gid, "ocr_channel_id", channels["screenshots"][0].id)
    db.set_setting(gid, "friend_role_id", friend.id)
    db.set_setting(gid, "calendar_channel_id", channels["calendar"][0].id)
    for key, (channel, _) in channels.items():
        if key.startswith("guide:"):
            set_channel(gid, key[6:], channel.id)
    return {"roles": roles, "channels": channels, "created": created, "renamed": renamed,
            "diplomacy": categories["diplomacy"][0]}
