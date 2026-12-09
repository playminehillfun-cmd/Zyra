import ast
import asyncio
import base64
import colorsys
import contextvars
import copy
import inspect
import io
import json
import math
import operator
import os
import random
import re
import shlex
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import traceback
import urllib.parse
import zipfile
from datetime import datetime, timedelta, timezone
from typing import Optional

import aiohttp  # installed together with discord.py
import discord
from discord import app_commands
from discord.ext import commands, tasks

try:
    import yt_dlp  # finds songs for the play command
except ImportError:
    yt_dlp = None

def load_env_file():
    """Read KEY=value lines from a .env file next to bot.py. Host settings take priority."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    if not os.path.isfile(path):
        return
    with open(path, encoding="utf-8-sig") as file:
        for line in file:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


load_env_file()
TOKEN = os.getenv("DISCORD_TOKEN")

# ---------------- Database ----------------
# Railway wipes the container on every deploy. Attach a Volume (any mount path) and the database is kept there.
_volume = os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or ("/data" if os.path.isdir("/data") else "")
DB_PATH = os.environ.get("DB_PATH") or (os.path.join(_volume, "bot.db") if _volume else "bot.db")
print(f"Database: {os.path.abspath(DB_PATH)}")
db = sqlite3.connect(DB_PATH)
db.execute("PRAGMA journal_mode=WAL")  # faster database writes
db.execute("PRAGMA synchronous=NORMAL")
db.execute("CREATE TABLE IF NOT EXISTS settings (guild_id INTEGER, key TEXT, data TEXT, PRIMARY KEY (guild_id, key))")
db.execute("CREATE TABLE IF NOT EXISTS tickets (channel_id INTEGER PRIMARY KEY, guild_id INTEGER, user_id INTEGER)")
db.execute("CREATE TABLE IF NOT EXISTS ticket_cards (channel_id INTEGER PRIMARY KEY, type_name TEXT, body TEXT)")
db.execute("CREATE TABLE IF NOT EXISTS recruits (guild_id INTEGER, user_id INTEGER, recruiter_id INTEGER, PRIMARY KEY (guild_id, user_id))")
try:
    db.execute("ALTER TABLE recruits ADD COLUMN recruited_at INTEGER DEFAULT 0")  # for the recruit board periods
except sqlite3.OperationalError:
    pass
db.commit()


setting_cache = {}  # (guild_id, key) -> saved JSON text, or None if not set


def get_setting(guild_id: int, key: str) -> Optional[dict]:
    cache_key = (guild_id, key)
    if cache_key not in setting_cache:
        row = db.execute("SELECT data FROM settings WHERE guild_id=? AND key=?", cache_key).fetchone()
        setting_cache[cache_key] = row[0] if row else None
    data = setting_cache[cache_key]
    return json.loads(data) if data else None  # a fresh copy each time


def set_setting(guild_id: int, key: str, data: dict):
    text = json.dumps(data)
    db.execute("REPLACE INTO settings VALUES (?, ?, ?)", (guild_id, key, text))
    db.commit()
    setting_cache[(guild_id, key)] = text


def delete_setting(guild_id: int, key: str):
    db.execute("DELETE FROM settings WHERE guild_id=? AND key=?", (guild_id, key))
    db.commit()
    setting_cache.pop((guild_id, key), None)


# ---------------- Theme ----------------
NO_LINE = 0x2B2D31  # Discord dark embed background: the side line of an embed becomes invisible

# Six themes: "ascend" (default, black and white like the Ascend logo), "frwr", "black", "white", "novamochi" and "zyra".
# To use another, put BOT_THEME=white (or zyra) in .env and restart.
# Emojis are uploaded as application emojis named <theme>_<key>, e.g. zyra_tick, novamochi_tick.
THEMES = {
    "ascend": {"prefix": "asg_", "title": "Ascend"},                # calm black tiles, soft glow, AS label (ascend_emojis.py); new prefix so the new look uploads
    "frwr": {"prefix": "frwr_", "title": "FRWR"},                  # animated smoke and halftone tiles (themes/frwr/)
    "black": {"prefix": "blk_", "title": "Black"},                 # animated black gradient tiles (themes/black/)
    "zyra": {"prefix": "zyra_", "title": "Zyra"},                  # animated chrome and purple (zyra_emojis.py)
    "novamochi": {"prefix": "novamochi_", "title": "Nova Mochi"},  # animated living characters (themes/novamochi/)
    "white": {"prefix": "wp_", "title": "White"},                  # simple white tiles for every bot feature (themes/white/)
}
THEME = os.getenv("BOT_THEME", "ascend").strip().lower().replace(" ", "").replace("_", "")
if THEME not in THEMES:
    THEME = "ascend"

# ---------------- Application emojis (Developer Portal > Emojis) ----------------
# standard emoji -> name of your application emoji. Change the names here to swap icons.
ICONS = {
    "\u2705": "Tick", "\u2716": "wccrossmar", "\u26D4": "wccrossmar", "\u26A0": "Warning",
    "\U0001F507": "mute", "\U0001F50A": "unmute", "\U0001F462": "kick", "\U0001F528": "banuser",
    "\U0001F6E1": "security", "\U0001F3AB": "ticket", "\U0001F389": "TADAA", "\U0001F451": "crown",
    "\U0001F465": "family", "\U0001F464": "white_people", "\U0001F3D3": "latency", "\u2699": "gears",
    "\U0001F4CB": "page", "\U0001F4CC": "page", "\U0001F4DD": "rename", "\u270F": "rename",
    "\U0001F514": "Enabled", "\U0001F515": "disabled", "\U0001F9F9": "white_trash", "\U0001F9FD": "white_trash",
    "\U0001F40C": "white_time", "\U0001F4C5": "white_time", "\u2795": "limit", "\U0001F194": "profile",
    "\U0001F916": "automod", "\U0001F6E0": "moderation", "\u2B50": "vip", "\U0001F4E2": "live",
    "\U0001F4EC": "greet", "\U0001F5BC": "page", "\U0001F512": "security", "\U0001F680": "sponsor",
    "\U0001F513": "Enabled", "\U0001F4AC": "page", "\U0001F3AD": "reactionrole", "\U0001F600": "rex_love",
    "\U0001F4E8": "white_next", "\u2796": "disabled", "\u274C": "wccrossmar", "\U0001F3B1": "bughunter",
    "\U0001FA99": "sponsor", "\U0001F3B2": "roleplay", "\U0001F914": "reactionrole", "\U0001FAA8": "zbat",
    "\U0001F4C4": "page", "\u2702": "white_trash", "\U0001F64B": "claim", "\U0001F4E5": "limit", "\U0001F4E4": "disabled", "\U0001F91D": "partners", "\U0001F3AE": "roleplay",
    "\U0001F310": "global",
    "\U0001F30D": "global",
    "\U0001F5D1": "white_trash",
    "\U0001F381": "giftbox",
    "\U0001F504": "loading",
    "\U000023F0": "white_time",
    "\U000023F3": "white_time",
    "\U0001F552": "white_time",
    "\U0001F48E": "vip",
    "\U0001F3C6": "crown",
    "\U000025B6": "resume",
    "\U000023F8": "pause",
    "\U0001F3B5": "music",
    "\U0001F3B6": "music",
    "\U0001F4CA": "page",
    "\U000026A1": "developer",
    "\U0001F4A1": "developer",
    "\U0001F44B": "greet",
    "\U0001F44D": "Tick",
    "\U0001F44E": "wccrossmar",
    "\U0001F4F7": "page",
    "\U0001F9F0": "developer",
    "\U0001F5A5": "developer",
    "\U00002764": "zheart",
    "\U0001F49C": "zheart",
    "\U0001F497": "zheart",
    "\u2B06": "arr_up", "\u2B07": "arr_down", "\u2B05": "arr_left", "\u27A1": "arr_right",
    "\u25C0": "arr_left", "\u2197": "arr_diag", "\u21AA": "arr_return",  # glowing arrows (ascend_emojis.py)
}
APP_EMOJIS = {}  # emojis of the ACTIVE theme: key -> <:name:id> (filled when the bot starts)
ALL_EMOJIS = {name: {} for name in THEMES}  # every theme: theme -> key -> <:name:id>


def apply_theme(name: str):
    """Load the emojis of a theme. Icons it does not have fall back to the Zyra ones."""
    global THEME, EMBED_COLOR
    THEME = name
    EMBED_COLOR = NO_LINE  # every embed is colorless, whatever the theme
    APP_EMOJIS.clear()
    APP_EMOJIS.update(ALL_EMOJIS["zyra"])
    APP_EMOJIS.update(ALL_EMOJIS[name])


PARTIAL_TAG = re.compile(r"<(?:a?(?::\w*(?::\d*)?)?|[@#&!]?\d*)$")


def fit(text, limit: int) -> str:
    """Cut text to `limit` characters without leaving half of an emoji or mention tag at the end.
    A cut-off tag like <a:name:12 shows as broken text, so it is removed."""
    text = str(text)
    if len(text) <= limit:
        return text
    cut = text[:limit]
    partial = PARTIAL_TAG.search(cut)
    return cut[:partial.start()] if partial else cut


# The only emojis the bot uses (put your own <:name:id> here to change them)
EMOJI_GIVEAWAY = "\U0001F389"  # replaced by the pixel pack (pix_giveaway) once it is loaded
EMOJI_TICK = "\u2705"          # pix_tick
EMOJI_CROSS = "\u274C"         # pix_cross
EMOJI_ARROW = "-"    # plain dash (was the arrow-forward emoji)
CORE_EMOJI_NAMES = {  # application emoji name (lower case) -> module variable
    "ms_tick": "EMOJI_TICK", "ms_cross": "EMOJI_CROSS", "giveaway": "EMOJI_GIVEAWAY",  # no arrow: it is a plain dash
}


def load_core_emojis(emojis):
    """Use the real ids of the tick, cross, arrow and giveaway emojis uploaded to the bot, so a wrong id above never shows."""
    for emoji in emojis:
        variable = CORE_EMOJI_NAMES.get(emoji.name.lower())
        if variable:
            globals()[variable] = str(emoji)
            print(f"Loaded {emoji.name} -> {emoji}")


GIVEAWAY_KEYS = {"tadaa"}
TICK_KEYS = {"tick", "enabled"}
CROSS_KEYS = {"wccrossmar", "disabled"}
TILES_ON = False  # kept for the interface code; no Ascend tiles are used any more


# which animated emoji belongs to which icon name (names are the keys used all over the bot, in lower case)
ANIME_MAP = {
    "page": "an_page", "gears": "an_gear", "white_trash": "an_trash", "friends": "an_friends", "family": "an_friends",
    "white_people": "an_friends", "rename": "an_pencil", "reactionrole": "an_ribbon", "limit": "an_plus", "crown": "an_crown",
    "white_time": "an_clock", "sponsor": "an_coin", "security": "an_shield", "transfer": "an_link", "bughunter": "an_bug",
    "zbat": "an_bug", "automod": "an_robot", "roleplay": "an_dice", "developer": "an_wrench", "vip": "an_gem",
    "unmute": "an_speaker", "mute": "an_mute", "profile": "an_id", "resume": "an_disc", "pause": "an_cloud",
    "moderation": "an_hammer", "banuser": "an_hammer", "claim": "an_trophy", "greet": "an_envelope", "warning": "an_warning",
    "zheart": "an_heart", "rex_love": "an_heart_p", "staff": "an_sparkle", "music": "an_note", "white_musicnote": "an_note",
    "kick": "an_boot", "bitrate": "an_ping", "white_next": "an_comet", "live": "an_mega", "latency": "an_ping",
    "global": "an_globe", "partners": "an_flag", "ticket": "an_ticket", "enabled": "an_bell", "disabled": "an_mute",
    "loading": "an_orbit",
}
HELP_EMOJI = {  # one emoji for every help category: key is "help:<category>"
    "all categories": "an_sparkle", "general": "an_cat", "moderation": "an_sword", "mod tools": "an_hammer",
    "tickets": "an_ticket", "fun": "an_confetti", "games": "an_gamepad", "greet": "an_sakura", "recruiting": "an_flag",
    "setup": "an_gear", "ai": "an_robot", "community": "an_friends", "utility": "an_wrench", "panels": "an_ribbon",
    "economy": "an_coin", "quests": "an_trophy", "triggers": "an_bolt", "tools": "an_key", "music": "an_note",
    "server setup": "an_planet", "auto roles": "an_butterfly", "antinuke": "an_shield", "dm": "an_envelope",
    "owner": "an_crown", "server tools": "an_globe",
}
ANIME_MAP.update({f"help:{name}": stem for name, stem in HELP_EMOJI.items()})


CUSTOM_ICONS = {}  # pixel emoji stem -> <:px_stem:id> (filled from the bot's application emojis)
AN_TO_PIXEL = {  # old animated icon -> pixel emoji
    "an_page": "page", "an_gear": "gear", "an_trash": "trash", "an_friends": "users", "an_pencil": "pencil", "an_ribbon": "flag",
    "an_plus": "plus", "an_crown": "crown", "an_clock": "clock", "an_coin": "coin", "an_shield": "shield", "an_link": "link",
    "an_bug": "bug", "an_robot": "robot", "an_dice": "dice", "an_wrench": "wrench", "an_gem": "gem", "an_speaker": "speaker",
    "an_mute": "mute", "an_id": "user", "an_disc": "music_disc", "an_cloud": "cloud", "an_hammer": "hammer", "an_trophy": "trophy",
    "an_envelope": "mail", "an_warning": "warning", "an_heart": "heart", "an_heart_p": "heart", "an_sparkle": "sparkle",
    "an_note": "note", "an_boot": "boot", "an_ping": "bolt", "an_comet": "star", "an_mega": "mic", "an_globe": "globe",
    "an_flag": "flag", "an_ticket": "ticket", "an_bell": "bell", "an_orbit": "planet", "an_cat": "paw", "an_sword": "sword",
    "an_confetti": "gift_red", "an_gamepad": "gamepad", "an_sakura": "butterfly", "an_bolt": "bolt", "an_key": "key",
    "an_planet": "planet", "an_butterfly": "butterfly", "an_orbit": "planet",
}
PIXEL_ALIASES = {"giftbox": "gift_gold", "tadaa": "gift_red", "security": "shield", "sponsor": "coin", "crown": "crown",
                 "star": "star", "cart": "cart", "target": "target", "ghost": "ghost", "chat": "chat", "discord": "discord"}
ORIGINAL_EMOJIS = {}  # the emojis you uploaded yourself: name -> <:name:id> (read when the bot starts)
ORIGINAL_FOR = {"tick": "ms_tick", "cross": "ms_cross", "arrow": "arrow_2", "giveaway": "giveaway"}
USED_PIXELS = {"tick", "cross", "arrow", "giveaway", "gift_gold"}
PIXEL_FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pixel_emojis")


def load_pixel_emojis(emojis):
    for emoji in emojis:
        if emoji.name.lower().startswith("pix_"):
            CUSTOM_ICONS[emoji.name.lower()[4:]] = str(emoji)
    set_core_emojis()


def set_core_emojis():
    """Tick, cross, arrow and giveaway come from the pixel pack by name (no ids written in this file)."""
    global EMOJI_TICK, EMOJI_CROSS, EMOJI_ARROW, EMOJI_GIVEAWAY
    # your own emojis (found by name) come first, the pixel pack is only the backup
    EMOJI_TICK = ORIGINAL_EMOJIS.get("ms_tick") or CUSTOM_ICONS.get("tick", EMOJI_TICK)
    EMOJI_CROSS = ORIGINAL_EMOJIS.get("ms_cross") or CUSTOM_ICONS.get("cross", EMOJI_CROSS)
    EMOJI_ARROW = "-"  # always a plain dash, never the arrow emoji
    EMOJI_GIVEAWAY = ORIGINAL_EMOJIS.get("giveaway") or CUSTOM_ICONS.get("giveaway", EMOJI_GIVEAWAY)


def read_pixel_images() -> dict:
    """The pixel images from emojis.py next to main.py (loaded by path, so no other 'emojis' package can get in the way)."""
    images = {}
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pixelpack.py")
    if os.path.isfile(path):
        import importlib.util
        spec = importlib.util.spec_from_file_location("pixel_emojis_data", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        images = module.load()
    elif os.path.isdir(PIXEL_FOLDER):  # old way: a pixel_emojis folder
        for file in sorted(os.listdir(PIXEL_FOLDER)):
            stem, ext = os.path.splitext(file)
            if ext.lower() == ".png":
                with open(os.path.join(PIXEL_FOLDER, file), "rb") as image:
                    images[stem] = image.read()
    return images


async def upload_pixel_emojis(client, have: Optional[set] = None) -> str:
    """Uploads every pixel image as an application emoji named px_<name>. Returns a short report."""
    try:
        if have is None:
            have = {x.name.lower() for x in await client.fetch_application_emojis()}
        images = read_pixel_images()
    except Exception as error:
        report = f"Could not start: {error!r}"
        startup_report["pixel"] = report
        print(f"Pixel emojis: {report}")
        return report
    if not images:
        report = "No images found: put pixelpack.py in the same folder as main.py"
        startup_report["pixel"] = report
        print(f"Pixel emojis: {report}")
        return report
    uploaded, failed, first_error = 0, 0, ""
    for stem, data in sorted(images.items()):
        if stem not in USED_PIXELS or ORIGINAL_FOR.get(stem) in have:  # only what is missing is uploaded
            continue
        name = f"pix_{stem}".lower()[:32]
        if name in have:
            continue
        try:
            emoji = await client.create_application_emoji(name=name, image=data)
        except Exception as error:  # a failed image must not stop the rest
            failed += 1
            first_error = first_error or f"{name}: {error!r}"
            print(f"Could not upload {name}: {error!r}")
            await asyncio.sleep(2)
            continue
        have.add(name)
        load_pixel_emojis([emoji])
        uploaded += 1
        startup_report["pixel"] = f"working, {uploaded} uploaded so far"
        await asyncio.sleep(1)
    report = f"{len(images)} images, {uploaded} uploaded now, {failed} failed, {len(CUSTOM_ICONS)} ready to use" + (f". First error: {first_error}" if first_error else "")
    startup_report["pixel"] = report
    print(f"Pixel emojis: {report}")
    return report


def arrow() -> str:
    return EMOJI_ARROW


def anime_for(key: str) -> Optional[str]:
    """The animated emoji for an icon name, or None until it is uploaded."""
    # icons come from emoji_pack.py; anything without one shows the arrow
    key = key.lower()
    if key == "giftbox":
        return PACK.get("giftbox") or CUSTOM_ICONS.get("gift_gold")
    return PACK.get(ANIME_MAP.get(key, "")[3:])


def pick_emoji(name: str, state: bool = True) -> str:
    key = name.lower()
    if state and key in TICK_KEYS:
        return EMOJI_TICK
    if state and key in CROSS_KEYS:
        return EMOJI_CROSS
    if key in GIVEAWAY_KEYS:
        return EMOJI_GIVEAWAY
    return anime_for(key) or EMOJI_ARROW


def pick_unique(preferred: Optional[str], used: set) -> str:
    """One emoji for one line: the wanted one if it is still free, otherwise the next free pixel emoji."""
    skip = {EMOJI_ARROW, EMOJI_TICK, EMOJI_CROSS, EMOJI_GIVEAWAY, None}
    if preferred not in skip and preferred not in used:
        used.add(preferred)
        return preferred
    for stem in sorted(PACK):
        mark = PACK[stem]
        if stem in ("tick", "cross", "arrow", "giveaway") or stem.startswith(("vc_", "mod_")) or mark in used:
            continue
        used.add(mark)
        return mark
    return EMOJI_ARROW


def help_emoji(name: str) -> str:
    """Emoji for a line in !help: the animated one, never a tick or a cross."""
    return anime_for(name) or EMOJI_ARROW


def ic(text: str, ui: bool = False) -> str:
    """Swap standard emojis for the bot emojis: giveaway, tick, cross, the animated ones, or the arrow."""
    for standard, name in ICONS.items():
        key = name.lower()
        custom = EMOJI_TICK if key == "tick" else EMOJI_CROSS if key == "wccrossmar" else pick_emoji(name, state=False)
        text = text.replace(standard + "\uFE0F", custom).replace(standard, custom)
    return text


def ie(name: str, fallback: str = "\u25AB\uFE0F") -> str:
    """Interface emoji: buttons and menus have none, so this is just the plain fallback."""
    return fallback


def e(name: str, fallback: str = "\u25AB\uFE0F") -> str:
    """The emoji for a name: tick, cross, giveaway or the arrow. Slot symbols and the loading mark stay as they are."""
    key = name.lower()
    if key.startswith("chara") or key == "loading":
        return APP_EMOJIS.get(key, fallback)
    return pick_emoji(name)


ERROR_STARTS = (
    "You cannot", "You need", "You do not", "You are not", "Only", "I need", "I cannot", "I could not", "Invalid",
    "Choose", "Could not", "Failed", "Discord", "Links", "That", "Move", "Select", "Press **", "Each", "Enter",
    "Use ", "No ", "Nobody", "The ", "This ", "A ", "An ", "Category", "Tickets are", "Give", "Run ",
    "Something", "Cancelled", "Nicknames", "My ", "Please wait", "Attach", "Nothing",
)


def st(text: str) -> str:
    """Give every bot reply an icon: cross for problems, tick otherwise."""
    text = ic(str(text))
    if text.startswith(("<:", "<a:")) or (text and ord(text[0]) > 0x2000):
        return text
    if text.startswith(ERROR_STARTS) or " is not below " in text:
        icon = EMOJI_CROSS
    else:
        icon = EMOJI_TICK
    return f"{icon} {text}"[:2000]


# keyword in a heading or label -> (application emoji, fallback). First match wins.
LABEL_ICONS = (
    ("color", "gears"), ("welcome", "greet"), ("recruit", "friends"), ("ticket categor", "page"), ("panel message", "rename"),
    ("ticket message", "rename"), ("panel channel", "page"), ("channel category", "page"), ("log channel", "page"),
    ("moderation", "moderation"), ("promoted", "claim"), ("demoted", "transfer"), ("member count", "family"),
    ("user info", "profile"), ("avatar", "profile"), ("icon", "global"), ("dm update", "Enabled"),
    ("ticket", "ticket"), ("commands", "gears"), ("role change", "reactionrole"), ("staff role", "staff"),
    ("account created", "white_time"), ("joined", "greet"), ("nickname", "rename"), ("roles", "reactionrole"),
    ("variables", "developer"), ("channel", "page"), ("member", "white_people"), ("user", "white_people"),
    ("id", "profile"), ("bot", "automod"), ("by", "staff"),
)


def label_icon(label: str, default: str = "gears") -> str:
    low = label.lower()
    for word, name in LABEL_ICONS:
        if re.search(rf"\b{word}", low):
            return e(name)
    return e(default)


class Card(discord.Embed):
    """An embed whose labelled fields get icons."""

    def add_field(self, *, name, value, inline=True):
        name = ic(str(name))
        if not (name.startswith(("<:", "<a:")) or ord(name[0]) > 0x2000):
            name = f"{label_icon(name)} {name}"
        return super().add_field(name=fit(name, 256), value=value, inline=inline)

    def set_footer(self, *, text=None, icon_url=None):
        return super().set_footer(text=ic(str(text)) if text else text, icon_url=icon_url)


def icon_art(mark: str) -> Optional[str]:
    """The picture link of an animated emoji, shown large on embeds."""
    found = re.match(r"<a:\w+:(\d+)>$", mark)
    if not found:
        return None
    return f"https://cdn.discordapp.com/emojis/{found.group(1)}.gif?size=128"


def card(*, title: str, description: Optional[str] = None, icon: Optional[str] = None, ui: bool = False, **kwargs) -> Card:
    """Custom emojis do not show in embed titles, so the heading goes in the description."""
    title = str(title)
    for standard in ICONS:
        if title.startswith(standard):
            title = title[len(standard):].lstrip("\uFE0F ")
    mark = (ie(icon) if ui else e(icon)) if icon else label_icon(title)
    lines = [f"## {mark} {title[:200]}"]
    for line in (description or "").split("\n"):
        label = re.match(r"\*\*([^*:]+):\*\*", line)
        decorate = label and title.endswith("Setup")
        lines.append(f"{label_icon(label.group(1))} {line}" if decorate else line)
    return Card(description=fit("\n".join(lines), 4096), **kwargs)  # never an emoji as thumbnail


class IconView(discord.ui.View):
    """A view whose button icons use application emojis."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)  # button and menu emojis are swapped for bot emojis by swap_emoji() below

    async def on_error(self, interaction: discord.Interaction, error: Exception, item):
        print(f"Menu error in {type(self).__name__}:")
        traceback.print_exception(type(error), error, error.__traceback__)
        try:
            await say(interaction, "Something went wrong. Check my permissions and the console.")
        except discord.HTTPException:
            pass


# ---------------- Welcome helpers ----------------
EMBED_COLOR = NO_LINE  # colorless embeds (no visible line)
# ---------------- Greeting messages (welcome / leave / boost) ----------------
# Layout "main" is a Components V2 card, the same look as a modern bot welcome:
#   card: [ title (+ thumbnail) ] --- [ description ] --- [ bottom ] [ footer ]
#   link buttons: one row BELOW the card (outside it), under the footer
# Every text can have as many lines as you like (Discord allows 4000 characters per message in total).
DEFAULT_LAYOUT = "main"
GREET_LAYOUTS = {"main": "Card", "embed": "Embed"}  # the two styles of a greeting
MAX_GREET_TEXT = 3000  # characters over all four texts of one message (Discord allows 4000 per message;
# the setup menu needs the rest for its own text)
PREVIEW_LIMIT = 3100
MAX_GREET_BUTTONS = 5
GREET_TEXT_KEYS = ("title", "description", "bottom", "footer")

# Default "main" welcome. Edit these lines to change what a fresh server gets.
CROWN = "<:wz_Purple_Crown:1564635720914698270>"
MAIN_TITLE = (f"# {CROWN}  Welcome {{user}}, to AscendAS | 1.9+! {CROWN}\n\n"
              "Hey there {username},\nWe're hyped to have you here \u2014 enjoy your stay!")
MAIN_DESCRIPTION = f"{CROWN} allies\n{CROWN} achivements\n{CROWN} annc"
MAIN_BOTTOM = ""
MAIN_FOOTER = "**#{count}**"

# The three greeting messages: setting key -> label and default texts
GREET_KINDS = {
    "welcome": {"label": "Welcome", "color": None, "title": MAIN_TITLE, "description": MAIN_DESCRIPTION,
                "bottom": MAIN_BOTTOM, "footer": MAIN_FOOTER},
    "leave": {"label": "Leave", "color": None, "title": "## Goodbye from {server}",
              "description": "**{username}** has left **{server}**.\nWe hope to see you again someday.",
              "bottom": "", "footer": "-# {count} members left | {server}"},
    "boost": {"label": "Boost", "color": None, "title": "## New Server Boost",
              "description": "Thank you {user} for boosting **{server}**!\nWe now have **{boosts}** boosts.",
              "bottom": "", "footer": "-# {boosts} boosts | {server}"},
}


def fill(text: str, member: discord.Member) -> str:
    values = {
        "{user}": member.mention,
        "{username}": member.display_name,
        "{server}": member.guild.name,
        "{count}": str(member.guild.member_count),
        "{boosts}": str(member.guild.premium_subscription_count or 0),
    }
    for key, value in values.items():
        text = text.replace(key, value)
    return text.replace("\\n", "\n")


def load_greet(guild_id: int, kind: str, saved: Optional[dict] = None) -> dict:
    """The full settings of one greeting: saved values on top of the defaults.
    Messages saved before the main layout existed are converted (message -> description)."""
    info = GREET_KINDS[kind]
    cfg = {"channel": None, "layout": DEFAULT_LAYOUT, "color": info["color"] or EMBED_COLOR,
           "title": info["title"], "description": info["description"], "bottom": info["bottom"],
           "footer": info["footer"], "buttons": [], "image": None, "thumbnail": None, "width": "large"}
    saved = dict(get_setting(guild_id, kind) or {}) if saved is None else dict(saved)
    if "msg" in saved and "description" not in saved:
        old_title, old_footer = (saved.get("title") or "").strip(), (saved.get("footer") or "").strip()
        saved.update(description=saved["msg"], bottom="",
                     title=f"## {old_title}" if old_title else "", footer=f"-# {old_footer}" if old_footer else "")
    for old in ("msg", "style"):
        saved.pop(old, None)
    if saved.get("width") not in CARD_WIDTHS:  # keep the saved Small / Medium / Large, drop anything old
        saved.pop("width", None)
    cfg.update(saved)
    if cfg.get("layout") not in GREET_LAYOUTS:
        cfg["layout"] = DEFAULT_LAYOUT
    cfg["buttons"] = [b for b in (cfg.get("buttons") or [])
                      if isinstance(b, dict) and b.get("label") and b.get("url")][:MAX_GREET_BUTTONS]
    return cfg


def greet_cfg(guild_id: int, kind: str) -> Optional[dict]:
    """Settings of a greeting that was saved in this server, or None when it is switched off."""
    saved = get_setting(guild_id, kind)
    return load_greet(guild_id, kind, saved) if saved else None


ADD_BUTTON_EMOJI = ""  # optional: paste one animated emoji here, e.g. "<a:name:123456789012345678>"


def add_button_emoji() -> str:
    """One animated emoji for the Add Button option: ADD_BUTTON_EMOJI if set, otherwise the first
    animated application emoji of the active theme, otherwise the plus icon."""
    if ADD_BUTTON_EMOJI.strip():
        return ADD_BUTTON_EMOJI.strip()
    return PACK.get("plus") or "\u2795"


def link_button(spec: dict) -> discord.ui.Button:
    return discord.ui.Button(style=discord.ButtonStyle.link, label=str(spec["label"])[:80],
                             url=spec["url"], emoji=spec.get("emoji") or None)


def image_gallery(url: str) -> discord.ui.MediaGallery:
    """A one-image gallery. Works with both constructor styles of discord.py 2.6+."""
    item = discord.MediaGalleryItem(url)
    params = inspect.signature(discord.ui.MediaGallery.__init__).parameters.values()
    if any(param.kind is param.VAR_POSITIONAL for param in params):
        return discord.ui.MediaGallery(item)
    return discord.ui.MediaGallery([item])


def greet_container(member: Optional[discord.Member], cfg: dict, limit: int = 4000,
                    plain: bool = False) -> discord.ui.Container:
    """The "main" layout. Used for the real message and for the live preview in the setup menu.
    plain=True (embed builder): no {variables}, and no avatar unless a thumbnail is set."""
    texts = {key: ((cfg.get(key) or "").strip() if plain else fill(cfg.get(key) or "", member).strip())
             for key in GREET_TEXT_KEYS}
    left = limit  # Discord counts every text of the message together
    for key in GREET_TEXT_KEYS:
        texts[key] = texts[key][:max(left, 0)]
        left -= len(texts[key])
    color = cfg.get("color")
    container = discord.ui.Container(accent_colour=None if color in (None, NO_LINE) else discord.Colour(color))
    added = False

    if texts["title"]:
        thumb = cfg.get("thumbnail") or (None if plain else member.display_avatar.url)
        if thumb:
            container.add_item(discord.ui.Section(texts["title"], accessory=discord.ui.Thumbnail(thumb)))
        else:
            container.add_item(discord.ui.TextDisplay(texts["title"]))
        added = True
    if texts["description"]:
        if added:
            container.add_item(discord.ui.Separator())
        container.add_item(discord.ui.TextDisplay(texts["description"]))
        added = True
    if cfg.get("image"):
        container.add_item(image_gallery(cfg["image"]))
        added = True
    inside = [link_button(b) for b in (cfg.get("buttons") or [])[:MAX_GREET_BUTTONS] if b.get("place", "outside") == "inside"]
    if texts["bottom"]:
        if added:
            container.add_item(discord.ui.Separator())
        if inside:  # first inside button sits beside the bottom text, like a website button in a card
            container.add_item(discord.ui.Section(texts["bottom"], accessory=inside.pop(0)))
        else:
            container.add_item(discord.ui.TextDisplay(texts["bottom"]))
        added = True
    if inside:  # no bottom text, or more than one inside button: a row inside the card
        if added:
            container.add_item(discord.ui.Separator())
        container.add_item(discord.ui.ActionRow(*inside[:5]))
        added = True
    if texts["footer"]:
        if added:
            container.add_item(discord.ui.Separator())  # the line before the footer
        container.add_item(discord.ui.TextDisplay(texts["footer"]))
        added = True
    pad = 0 if plain else CARD_WIDTHS.get(cfg.get("width"), 0)
    if added and pad:  # a card is only as wide as its longest line, so one invisible long line makes it full width
        container.add_item(discord.ui.TextDisplay("\u2800" * pad))
    if not added:
        container.add_item(discord.ui.TextDisplay("-# This message is empty. Add a title or description."))
    return container


EMBED_STYLE_COLOR = 0x8B5CF6   # side line of the embed style when no color was chosen (purple, like the crown)
CARD_WIDTHS = {"small": 0, "medium": 70, "large": 170}  # invisible characters that make the card fill the chat width
EMBED_WIDTHS = {"small": 0, "medium": 25, "large": 90}  # invisible characters that make the embed wider


def embed_color(cfg: dict) -> int:
    color = cfg.get("color")
    return EMBED_STYLE_COLOR if color in (None, NO_LINE) else color


def greet_embed(member: Optional[discord.Member], cfg: dict, plain: bool = False) -> discord.Embed:
    """The "embed" style: an ordinary Discord embed with the same four texts.
    All texts go into the big description (so a "# Title" is big); a "-#" footer becomes the small embed footer."""
    texts = {key: ((cfg.get(key) or "").strip() if plain else fill(cfg.get(key) or "", member).strip())
             for key in GREET_TEXT_KEYS}
    small_footer = texts["footer"].startswith("-#")  # "-#" text is the small embed footer, anything else stays in the text
    footer = texts["footer"].lstrip("-# ").strip() if small_footer else ""
    # the title goes INTO the text (not the small embed title), so "# Heading" shows big
    body = "\n\n".join(part for part in (texts["title"], texts["description"], texts["bottom"],
                                          "" if small_footer else texts["footer"]) if part)
    # an embed is only as wide as its text, so an invisible line makes it fill the width like a big announcement
    pad = EMBED_WIDTHS.get(cfg.get("width"), EMBED_WIDTHS["large"])
    if body and pad:
        body = fit(body, 4096 - pad - 2) + "\n" + "\u2800" * pad
    embed = discord.Embed(description=body or None, color=embed_color(cfg))
    thumb = cfg.get("thumbnail") or (None if plain or member is None else member.display_avatar.url)
    if thumb:
        embed.set_thumbnail(url=thumb)
    if cfg.get("image"):
        embed.set_image(url=cfg["image"])
    if footer:
        embed.set_footer(text=fit(footer, 2048))
    if not (embed.description or cfg.get("image")):
        embed.description = "This message is empty. Add a title or description."
    return embed


def greet_items(member: Optional[discord.Member], cfg: dict, limit: int = 4000, plain: bool = False) -> list:
    """The card plus, when there are link buttons, one button row below it (outside the card).
    In the embed style this is only a card-shaped preview of the embed (the real message is a real embed)."""
    if cfg.get("layout") == "embed":
        preview = embed_to_container(greet_embed(member, cfg, plain))
        preview.accent_colour = discord.Colour(embed_color(cfg))
        buttons = [link_button(b) for b in (cfg.get("buttons") or [])[:MAX_GREET_BUTTONS]]
        return [preview] + ([discord.ui.ActionRow(*buttons)] if buttons else [])
    items = [greet_container(member, cfg, limit, plain)]
    buttons = [link_button(b) for b in (cfg.get("buttons") or [])[:MAX_GREET_BUTTONS] if b.get("place", "outside") == "outside"]
    if buttons:
        items.append(discord.ui.ActionRow(*buttons))
    return items


async def send_welcome(channel: discord.TextChannel, member: discord.Member, cfg: dict, ping: bool = True):
    """Posts a greeting. The member is pinged by {user} in the texts, so a title without {user} pings nobody."""
    mentions = discord.AllowedMentions(everyone=False, roles=False, users=[member] if ping else False)
    if cfg.get("layout") == "embed":
        buttons = [link_button(b) for b in (cfg.get("buttons") or [])[:MAX_GREET_BUTTONS]]
        view = discord.ui.View(timeout=None)
        for button in buttons:
            view.add_item(button)
        content = member.mention if ping and "{user}" in (cfg.get("title", "") + cfg.get("description", "")) else None
        await channel.send(content=content, embed=greet_embed(member, cfg), view=view if buttons else discord.utils.MISSING,
                           allowed_mentions=mentions)
        return
    view = discord.ui.LayoutView(timeout=None)
    for item in greet_items(member, cfg):
        view.add_item(item)
    await channel.send(view=view, allowed_mentions=mentions)


# ---------------- Ticket views ----------------
ticket_lock = asyncio.Lock()

MAX_TYPES = 10
DEFAULT_PANEL_MSG = "Choose a category below to open a ticket."
DEFAULT_TICKET_MSG = "Hello {user}, describe your **{type}** issue. Staff will reply soon."


EMOJI_RE = re.compile(r"(<a?:\w+:\d+):?>|:(\w+):")  # also accepts the typo <a:name:id:>
LEADING_EMOJI_RE = re.compile(r"^(<a?:\w+:\d+):?>\s*(.*)$")


def use_server_emojis(text: str, guild: discord.Guild) -> str:
    """Turn :name: into this server's custom emoji. Full <:name:id> tags are left alone."""
    def swap(match):
        if match.group(1):
            return match.group(1) + ">"
        emoji = discord.utils.get(guild.emojis, name=match.group(2))
        return str(emoji) if emoji else APP_EMOJIS.get(match.group(2).lower(), match.group(0))
    return EMOJI_RE.sub(swap, text)


TYPE_DESC_RE = re.compile(r"^(.*?)\s*\(([^()]*)\)\s*$", re.S)


def split_desc(raw: str):
    """'Support(Get help from staff)' -> ('Support', 'Get help from staff'). No brackets -> (raw, '')."""
    found = TYPE_DESC_RE.match(raw)
    if found and found.group(1).strip():
        return found.group(1).strip(), found.group(2).strip()
    return raw, ""


def type_desc(raw: str) -> str:
    return split_desc(raw)[1]


def split_type(raw: str):
    """Return (custom emoji or None, plain category name). A (description) at the end is not part of the name."""
    raw = split_desc(raw)[0]
    match = LEADING_EMOJI_RE.match(raw)
    if match:
        return discord.PartialEmoji.from_str(match.group(1) + ">"), match.group(2).strip()
    return None, raw


def type_option(raw: str, index: int = 0) -> discord.SelectOption:
    emoji, name = split_type(raw)
    custom = APP_EMOJIS.get("ticket") if TILES_ON else None
    if not emoji and custom and ord(name[0]) <= 0x2000:
        emoji = discord.PartialEmoji.from_str(custom)
    return discord.SelectOption(label=name[:100], value=raw if len(raw) <= 100 else f"i:{index}", emoji=emoji,
                                description=type_desc(raw)[:100] or None)


class TicketPanelView(IconView):
    def __init__(self, types: Optional[list] = None):
        super().__init__(timeout=None)  # keeps working after restart
        self.pick_type.options = [type_option(t, i) for i, t in enumerate(types or ["Support"])]

    @discord.ui.select(placeholder="Select a ticket category", custom_id="ticket:select")
    async def pick_type(self, interaction: discord.Interaction, select: discord.ui.Select):
        value = select.values[0]
        if value.startswith("i:") and value[2:].isdigit():  # a long category is sent by its place in the list
            types = (get_setting(interaction.guild.id, "ticket") or {}).get("types") or []
            value = types[int(value[2:])] if int(value[2:]) < len(types) else value
        await open_ticket(interaction, value, reset_dropdown=True)  # old panels with a dropdown


async def open_ticket(interaction: discord.Interaction, ticket_type: str, reset_dropdown: bool = False, reset_menu: bool = False):
    await interaction.response.defer(ephemeral=True)
    guild, user = interaction.guild, interaction.user
    cfg = get_setting(guild.id, "ticket")
    if not cfg:
        return await interaction.followup.send(st("Tickets are not set up."), ephemeral=True)

    if db.execute("SELECT 1 FROM ticket_blacklist WHERE guild_id=? AND user_id=?", (guild.id, user.id)).fetchone():
        return await interaction.followup.send(st(ic("\u26D4 You are blacklisted from opening tickets.")), ephemeral=True)

    types = cfg.get("types") or ["Support"]
    if reset_menu:  # the new dropdown panel: repost it in place so the same category can be picked again
        try:
            await interaction.message.edit(view=ticket_panel_layout(guild, types, cfg.get("panel_msg") or DEFAULT_PANEL_MSG, cfg))
        except (discord.HTTPException, AttributeError):
            pass
    if reset_dropdown:  # old panels: reset the dropdown so the same option can be picked again
        try:
            await interaction.message.edit(view=TicketPanelView(types))
        except discord.HTTPException:
            pass
    if ticket_type not in types:
        return await interaction.followup.send(st("That category was removed. Please choose again."), ephemeral=True)

    category = guild.get_channel(cfg["category"])
    staff = guild.get_role(cfg["staff_role"])
    if not category or not staff:
        return await interaction.followup.send(st("Category or staff role is missing. Ask an admin to run /tickets ticketsetup again."), ephemeral=True)

    type_name = split_type(ticket_type)[1]  # name without the custom emoji tag

    async with ticket_lock:  # stops duplicate tickets from double clicks
        rows = db.execute("SELECT channel_id FROM tickets WHERE guild_id=? AND user_id=?", (guild.id, user.id)).fetchall()
        for (channel_id,) in rows:
            existing = guild.get_channel(channel_id)
            if existing:
                return await interaction.followup.send(st(f"You already have a ticket: {existing.mention}"), ephemeral=True)
            db.execute("DELETE FROM tickets WHERE channel_id=?", (channel_id,))
            db.commit()

        access = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True, attach_files=True)
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            user: access,
            staff: access,
            guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True, attach_files=True, embed_links=True, manage_channels=True),
        }
        try:
            channel = await guild.create_text_channel(f"{type_name}-{user.name}"[:100], category=category, overwrites=overwrites)
        except discord.HTTPException as e:
            return await interaction.followup.send(st(f"Could not create the ticket. Check my permissions. ({e})"), ephemeral=True)

        db.execute("INSERT INTO tickets VALUES (?, ?, ?)", (channel.id, guild.id, user.id))
        db.commit()

    text = (cfg.get("type_msgs") or {}).get(type_name.lower()) or cfg.get("ticket_msg") or DEFAULT_TICKET_MSG
    for key, value in {"{user}": user.mention, "{type}": type_name, "{server}": guild.name}.items():
        text = text.replace(key, value)
    db.execute("INSERT OR REPLACE INTO ticket_cards VALUES (?, ?, ?)", (channel.id, type_name, text[:4096]))
    db.commit()
    embed = ticket_card(type_name, text, cfg, user.display_avatar.url)  # opener's avatar until someone claims
    await channel.send(
        content=f"{user.mention} {staff.mention}",
        embed=embed,
        view=CloseTicketView(),
        allowed_mentions=discord.AllowedMentions(users=True, roles=True),
    )
    await interaction.followup.send(st(f"Ticket created: {channel.mention}"), ephemeral=True)
    await server_log(guild, "ticket", "Ticket Opened", f"{channel.mention} opened by {user.mention}\nCategory: {type_name}", "ticket")


def ticket_card(type_name: str, body: str, cfg: dict, avatar_url: Optional[str]) -> discord.Embed:
    """The card inside a ticket: avatar thumbnail (opener, or the claimer), optional big image and theme color."""
    embed = card(title=f"{type_name} Ticket"[:256], icon="ticket", description=body[:4096], color=EMBED_COLOR)
    if avatar_url:
        embed.set_thumbnail(url=avatar_url)
    if cfg.get("ticket_image"):
        embed.set_image(url=cfg["ticket_image"])
    embed.accent = cfg.get("color")
    return embed


async def ticket_avatar(guild: discord.Guild, user_id: int) -> Optional[str]:
    user = guild.get_member(user_id)
    if user is None:
        try:
            user = await bot.fetch_user(user_id)
        except discord.HTTPException:
            return None
    return user.display_avatar.url


async def ticket_card_edit(guild: discord.Guild, channel_id: int, opener_id: int,
                           claimer: Optional[discord.abc.User]) -> dict:
    """Edit arguments that redraw the ticket card so the thumbnail follows the claim.
    Claimed = claimer's avatar, not claimed = opener's avatar. Empty for tickets made before this feature."""
    row = db.execute("SELECT type_name, body FROM ticket_cards WHERE channel_id=?", (channel_id,)).fetchone()
    if not row:
        return {}
    cfg = get_setting(guild.id, "ticket") or {}
    url = claimer.display_avatar.url if claimer else await ticket_avatar(guild, opener_id)
    staff_id = cfg.get("staff_role")
    content = f"<@{opener_id}>" + (f" <@&{staff_id}>" if staff_id else "")
    return {"embed": ticket_card(row[0], row[1], cfg, url), "content": content, "allowed_mentions": NO_PINGS}


class TicketOpenButton(discord.ui.DynamicItem[discord.ui.Button], template=r"ticket:open:(?P<index>\d+)"):
    """One button per ticket category, shown under the panel card. Works after restarts."""

    def __init__(self, index: int = 0, label: str = "Support", emoji=None):
        super().__init__(discord.ui.Button(label=label[:80], emoji=emoji, style=discord.ButtonStyle.secondary,
                                           custom_id=f"ticket:open:{index}"))
        self.index = index

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(int(match["index"]))

    async def callback(self, interaction: discord.Interaction):
        types = (get_setting(interaction.guild.id, "ticket") or {}).get("types") or ["Support"]
        if self.index >= len(types):
            return await say(interaction, "That category was removed. Ask staff to repost the panel.")
        await open_ticket(interaction, types[self.index])


class TicketMenuSelect(discord.ui.DynamicItem[discord.ui.Select], template=r"ticket:menu"):
    """One dropdown with every ticket category, shown under the panel card. Works after restarts."""

    def __init__(self, options: Optional[list] = None):
        super().__init__(discord.ui.Select(custom_id="ticket:menu", placeholder="Select a ticket category",
                                           options=options or [discord.SelectOption(label="Support", value="0")]))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Select, match):
        return cls()

    async def callback(self, interaction: discord.Interaction):
        types = (get_setting(interaction.guild.id, "ticket") or {}).get("types") or ["Support"]
        try:
            index = int(interaction.data["values"][0])
        except (KeyError, IndexError, ValueError):
            return await say(interaction, "Please choose a category again.")
        if index >= len(types):
            return await say(interaction, "That category was removed. Ask staff to repost the panel.")
        await open_ticket(interaction, types[index], reset_menu=True)


def ticket_panel_layout(guild: discord.Guild, types: list, text: str, look: Optional[dict] = None) -> discord.ui.LayoutView:
    """The panel card (optional theme color, thumbnail and big image from ticket setup),
    with the category buttons in a row under it (outside the card)."""
    look = look or {}
    layout = discord.ui.LayoutView(timeout=None)
    embed = card(title="\U0001F3AB Support Tickets", icon="ticket", description=text.replace("{server}", guild.name)[:3500])
    if look.get("thumbnail"):
        embed.set_thumbnail(url=look["thumbnail"])
    if look.get("image"):
        embed.set_image(url=look["image"])
    embed.accent = look.get("color")
    layout.add_item(embed_to_container(embed))
    buttons, options = [], []
    for index, raw in enumerate(types[:MAX_TYPES]):
        emoji, name = split_type(raw)
        if not emoji and TILES_ON and APP_EMOJIS.get("ticket") and ord(name[0]) <= 0x2000:
            emoji = discord.PartialEmoji.from_str(APP_EMOJIS["ticket"])
        buttons.append(TicketOpenButton(index, name, emoji))
        options.append(discord.SelectOption(label=name[:100], value=str(index), emoji=emoji,
                                            description=type_desc(raw)[:100] or None))
    if (look.get("panel_style") or "menu") == "buttons":
        for start in range(0, len(buttons), 5):
            layout.add_item(discord.ui.ActionRow(*buttons[start:start + 5]))
    else:  # dropdown menu (default)
        layout.add_item(discord.ui.ActionRow(TicketMenuSelect(options)))
    return layout


def ticket_is_staff(user: discord.Member, cfg: Optional[dict]) -> bool:
    staff_id = (cfg or {}).get("staff_role")
    return any(r.id == staff_id for r in user.roles) or user.guild_permissions.manage_channels


def ticket_claimer(channel_id: int) -> Optional[int]:
    row = db.execute("SELECT staff_id FROM ticket_claims WHERE channel_id=?", (channel_id,)).fetchone()
    return row[0] if row else None


class TicketMemberView(discord.ui.View):
    """Private popup used by the Add Member and Remove Member ticket buttons."""

    def __init__(self, user_id: int, adding: bool, opener: int, staff_role: Optional[int]):
        super().__init__(timeout=120)
        self.user_id, self.adding, self.opener, self.staff_role = user_id, adding, opener, staff_role
        self.picker = discord.ui.UserSelect(
            placeholder="Choose members to add" if adding else "Choose members to remove", min_values=1, max_values=5)
        self.picker.callback = self.chosen
        self.add_item(self.picker)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.user_id:
            return True
        await interaction.response.send_message(st("Use the Add Member button yourself."), ephemeral=True)
        return False

    async def chosen(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        channel, done = interaction.channel, []
        for member in self.picker.values:
            if not isinstance(member, discord.Member) or member.bot:
                continue
            try:
                if self.adding:
                    await channel.set_permissions(member, view_channel=True, send_messages=True,
                                                  read_message_history=True, attach_files=True)
                    done.append(member.mention)
                elif (member.id != self.opener and member != interaction.guild.me
                      and not any(r.id == self.staff_role for r in member.roles) and member in channel.overwrites):
                    await channel.set_permissions(member, overwrite=None)
                    done.append(member.mention)
            except discord.HTTPException:
                continue
        if not done:
            return await interaction.followup.send(
                st("Nobody was changed. Bots, the opener, staff and members who were never added are skipped."), ephemeral=True)
        word = "Added" if self.adding else "Removed"
        await channel.send(st(f"{word} {', '.join(done)} {'to' if self.adding else 'from'} this ticket (by {interaction.user.mention})."),
                           allowed_mentions=NO_PINGS)
        await interaction.followup.send(st("Done."), ephemeral=True)
        self.stop()


# ---------------- Closing a ticket, ratings and TOS ----------------
STAR_FULL, STAR_EMPTY = "\u2605", "\u2606"


async def finish_ticket(guild: discord.Guild, channel: discord.TextChannel, closer, opener_id: int,
                        cfg: dict, note: str = "") -> bool:
    """Saves the transcript, writes the log, asks the opener for a rating by DM and deletes the channel."""
    claimed_by = ticket_claimer(channel.id)
    log_channel = guild.get_channel(cfg.get("log_channel") or 0)
    if log_channel:
        try:
            lines = []
            async for m in channel.history(limit=None, oldest_first=True):
                files = " ".join(a.url for a in m.attachments)
                lines.append(f"[{m.created_at:%Y-%m-%d %H:%M} UTC] {m.author}: {m.clean_content} {files}")
            transcript = discord.File(io.BytesIO("\n".join(lines).encode()), filename=f"{channel.name}.txt")
            claim_note = f", claimed by <@{claimed_by}>" if claimed_by else ""
            await log_channel.send(st(f"{channel.name} closed by {closer} (opened by <@{opener_id}>{claim_note}){note}"),
                                   file=transcript, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            await channel.send(st("Could not save the transcript, so the ticket was kept. Check my log channel permissions."))
            return False

    await server_log(guild, "ticket", "Ticket Closed",
                     f"{channel.name} closed by {getattr(closer, 'mention', closer)}{note}\nOpened by <@{opener_id}>"
                     + (f"\nClaimed by <@{claimed_by}>" if claimed_by else ""), "ticket")
    await send_rating_request(guild, opener_id, claimed_by or 0)
    await asyncio.sleep(5)
    try:
        await channel.delete(reason=f"Ticket closed by {closer}")
    except discord.NotFound:
        pass
    except discord.Forbidden:
        await channel.send(st("I need the Manage Channels permission to close this."))
        return False
    db.execute("DELETE FROM tickets WHERE channel_id=?", (channel.id,))
    db.execute("DELETE FROM ticket_claims WHERE channel_id=?", (channel.id,))
    db.execute("DELETE FROM ticket_cards WHERE channel_id=?", (channel.id,))
    db.commit()
    return True


async def send_rating_request(guild: discord.Guild, user_id: int, staff_id: int):
    """DMs the ticket opener five star buttons. Only when a review channel was set with !ratingset."""
    cfg = get_setting(guild.id, "rating") or {}
    if not guild.get_channel(cfg.get("channel") or 0):
        return
    user = guild.get_member(user_id)
    if user is None:
        try:
            user = await bot.fetch_user(user_id)
        except discord.HTTPException:
            return
    embed = card(title="Rate your support", icon="vip", color=EMBED_COLOR, description=(
        f"Your ticket in **{guild.name}** was closed.\nHow was the help you got? Press a star button below."))
    layout = discord.ui.LayoutView(timeout=None)
    layout.add_item(embed_to_container(embed))
    layout.add_item(discord.ui.ActionRow(*[RatingButton(guild.id, n, staff_id) for n in range(1, 6)]))
    try:
        await user.send(view=layout)
    except discord.HTTPException:
        pass  # DMs are closed: nothing to do


class RatingModal(discord.ui.Modal):
    def __init__(self, guild_id: int, stars: int, staff_id: int):
        super().__init__(title=f"Your rating: {stars}/5"[:45])
        self.guild_id, self.stars, self.staff_id = guild_id, stars, staff_id
        self.comment = discord.ui.TextInput(label="Review (optional)", style=discord.TextStyle.paragraph,
                                            required=False, max_length=900, placeholder="Tell us how the support was")
        self.add_item(self.comment)

    async def on_submit(self, interaction: discord.Interaction):
        guild = bot.get_guild(self.guild_id)
        cfg = get_setting(self.guild_id, "rating") or {}
        channel = guild.get_channel(cfg.get("channel") or 0) if guild else None
        if not channel:
            return await say(interaction, "Could not send your review because the review channel is gone.")
        bar = STAR_FULL * self.stars + STAR_EMPTY * (5 - self.stars)
        staff = f"<@{self.staff_id}>" if self.staff_id else "Nobody claimed it"
        review = self.comment.value.strip() or "No written review."
        text = (f"**User:** {interaction.user.mention} ({interaction.user})\n"
                f"**Rating:** {bar} ({self.stars}/5)\n"
                f"**Handled by:** {staff}\n"
                f"**Review:** {fit(review, 1500)}")
        try:
            await channel.send(embed=simple_card("New Ticket Review", text, "vip"), allowed_mentions=NO_PINGS)
        except discord.HTTPException:
            return await say(interaction, "Could not send your review. Please tell the staff.")
        thanks = discord.ui.LayoutView(timeout=None)
        thanks.add_item(embed_to_container(card(
            title="Thank you!", icon="Tick", color=EMBED_COLOR,
            description=f"Your **{self.stars}/5** review was sent to the staff of **{guild.name}**.")))
        try:
            await interaction.response.edit_message(view=thanks)
        except discord.HTTPException:
            await say(interaction, "Your review was sent. Thank you!")


class RatingButton(discord.ui.DynamicItem[discord.ui.Button], template=r"rate:(?P<guild>\d+):(?P<stars>[1-5]):(?P<staff>\d+)"):
    """One star button in the rating DM. Works after restarts."""

    def __init__(self, guild_id: int = 0, stars: int = 5, staff_id: int = 0):
        super().__init__(discord.ui.Button(label=str(stars), emoji="\u2B50", style=discord.ButtonStyle.secondary,
                                           custom_id=f"rate:{guild_id}:{stars}:{staff_id}"))
        self.guild_id, self.stars, self.staff_id = guild_id, stars, staff_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(int(match["guild"]), int(match["stars"]), int(match["staff"]))

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.send_modal(RatingModal(self.guild_id, self.stars, self.staff_id))


TOS_MAX = 3000


def tos_layout(rules: str, opener_id: int, status: Optional[str] = None) -> discord.ui.LayoutView:
    """The TOS card. Without a status it has Accept and Reject buttons; with one it is the final result."""
    embed = card(title="Terms of Service", icon="security", description=fit(rules, TOS_MAX), color=EMBED_COLOR)
    container = embed_to_container(embed)
    container.add_item(discord.ui.Separator())
    layout = discord.ui.LayoutView(timeout=None)
    if status:
        container.add_item(discord.ui.TextDisplay(fit(ic(status), 500)))
        layout.add_item(container)
    else:
        container.add_item(discord.ui.TextDisplay(f"<@{opener_id}> read the rules above, then choose an option."))
        layout.add_item(container)
        layout.add_item(discord.ui.ActionRow(TosButton("accept", opener_id), TosButton("reject", opener_id)))
    return layout


class TosButton(discord.ui.DynamicItem[discord.ui.Button], template=r"tos:(?P<action>accept|reject):(?P<user>\d+)"):
    """Accept TOS / Reject TOS. Only the person who opened the ticket can press them."""

    def __init__(self, action: str = "accept", user_id: int = 0):
        accept = action == "accept"
        super().__init__(discord.ui.Button(
            label="Accept TOS" if accept else "Reject TOS",
            style=discord.ButtonStyle.success if accept else discord.ButtonStyle.danger,
            custom_id=f"tos:{action}:{user_id}"))
        self.action, self.user_id = action, user_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(match["action"], int(match["user"]))

    async def callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.user_id:
            return await say(interaction, "Only the person who opened this ticket can accept or reject the rules.")
        guild, channel = interaction.guild, interaction.channel
        row = db.execute("SELECT user_id FROM tickets WHERE channel_id=?", (channel.id,)).fetchone()
        if not row:
            return await say(interaction, "This ticket is not in my records.")
        rules = (get_setting(guild.id, "tos") or {}).get("text") or "Rules were removed by an admin."
        cfg = get_setting(guild.id, "ticket") or {}
        if self.action == "accept":
            try:
                await channel.set_permissions(interaction.user, view_channel=True, send_messages=True,
                                              read_message_history=True, attach_files=True)
            except discord.HTTPException:
                return await say(interaction, "I could not unlock this ticket. Ask staff to check my Manage Channels permission.")
            await interaction.response.edit_message(view=tos_layout(
                rules, self.user_id, f"\u2705 {interaction.user.mention} accepted the rules. This ticket is now open."))
            staff = guild.get_role(cfg.get("staff_role") or 0)
            await channel.send(
                st(f"Rules accepted. The ticket is open and unlocked" + (f", {staff.mention} will help you soon." if staff else ".")),
                allowed_mentions=discord.AllowedMentions(roles=[staff] if staff else False))
        else:
            await interaction.response.edit_message(view=tos_layout(
                rules, self.user_id, f"\u274C {interaction.user.mention} rejected the rules. Closing this ticket..."))
            await finish_ticket(guild, channel, interaction.user, row[0], cfg, note=" (rejected the TOS)")


class CloseTicketView(IconView):
    def __init__(self, claimer: Optional[discord.abc.User] = None):
        super().__init__(timeout=None)
        if claimer:  # a fresh view per message, so the shared persistent view is never changed
            self.claim_ticket.label = f"Claimed by {claimer.display_name}"[:80]
            self.claim_ticket.style = discord.ButtonStyle.secondary

    @discord.ui.button(label="Close Ticket", emoji="🔒", style=discord.ButtonStyle.danger, custom_id="ticket:close")
    async def close_ticket(self, interaction: discord.Interaction, button: discord.ui.Button):
        row = db.execute("SELECT user_id FROM tickets WHERE channel_id=?", (interaction.channel_id,)).fetchone()
        if not row:
            return await interaction.response.send_message(st("This ticket is not in my records."), ephemeral=True)

        cfg = get_setting(interaction.guild_id, "ticket") or {}
        if not (interaction.user.id == row[0] or ticket_is_staff(interaction.user, cfg)):
            return await interaction.response.send_message(st("You cannot close this ticket."), ephemeral=True)

        await interaction.response.send_message(st("Saving transcript and closing..."))
        await finish_ticket(interaction.guild, interaction.channel, interaction.user, row[0], cfg)

    @discord.ui.button(label="Claim", emoji="\U0001F64B", style=discord.ButtonStyle.success, custom_id="ticket:claim")
    async def claim_ticket(self, interaction: discord.Interaction, button: discord.ui.Button):
        row = db.execute("SELECT user_id FROM tickets WHERE channel_id=?", (interaction.channel_id,)).fetchone()
        if not row:
            return await interaction.response.send_message(st("This ticket is not in my records."), ephemeral=True)
        cfg = get_setting(interaction.guild_id, "ticket") or {}
        if not ticket_is_staff(interaction.user, cfg):
            return await interaction.response.send_message(st("Only ticket staff can claim tickets."), ephemeral=True)
        claimed_by = ticket_claimer(interaction.channel_id)
        if claimed_by and claimed_by != interaction.user.id:
            return await interaction.response.send_message(st(f"This ticket is already claimed by <@{claimed_by}>."),
                                                           ephemeral=True, allowed_mentions=NO_PINGS)
        if claimed_by:  # the same staff member pressed again: release it
            db.execute("DELETE FROM ticket_claims WHERE channel_id=?", (interaction.channel_id,))
            db.commit()
            await interaction.response.edit_message(
                **await ticket_card_edit(interaction.guild, interaction.channel_id, row[0], None), view=CloseTicketView())
            return await interaction.channel.send(st(f"{interaction.user.mention} released this ticket. Another staff member can claim it."),
                                                  allowed_mentions=NO_PINGS)
        db.execute("INSERT OR REPLACE INTO ticket_claims VALUES (?, ?)", (interaction.channel_id, interaction.user.id))
        db.commit()
        await interaction.response.edit_message(
            **await ticket_card_edit(interaction.guild, interaction.channel_id, row[0], interaction.user),
            view=CloseTicketView(interaction.user))
        await interaction.channel.send(st(f"{interaction.user.mention} claimed this ticket and will help {f'<@{row[0]}>'}."),
                                       allowed_mentions=discord.AllowedMentions(users=[discord.Object(id=row[0])]))
        await server_log(interaction.guild, "ticket", "Ticket Claimed",
                         f"{interaction.channel.mention} claimed by {interaction.user.mention}", "claim")

    @discord.ui.button(label="Add Member", emoji="\u2795", style=discord.ButtonStyle.primary, custom_id="ticket:add")
    async def add_member(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.member_popup(interaction, adding=True)

    @discord.ui.button(label="Remove Member", emoji="\u2796", style=discord.ButtonStyle.secondary, custom_id="ticket:remove")
    async def remove_member(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.member_popup(interaction, adding=False)

    async def member_popup(self, interaction: discord.Interaction, adding: bool):
        row = db.execute("SELECT user_id FROM tickets WHERE channel_id=?", (interaction.channel_id,)).fetchone()
        if not row:
            return await interaction.response.send_message(st("This ticket is not in my records."), ephemeral=True)
        cfg = get_setting(interaction.guild_id, "ticket") or {}
        if not ticket_is_staff(interaction.user, cfg):
            return await interaction.response.send_message(st("Only ticket staff can change who is in this ticket."), ephemeral=True)
        view = TicketMemberView(interaction.user.id, adding, row[0], cfg.get("staff_role"))
        await interaction.response.send_message(
            st("Choose who to add to this ticket." if adding else "Choose who to remove from this ticket."), view=view, ephemeral=True)


# ---------------- Bot ----------------
NOPREFIX_NEVER = {"emojiclean", "dmallwhitelist", "antinuke", "noprefix", "noprefixbanned", "banwhitelist", "tos", "tosset", "ratingset", "ratinget"}  # these always need the prefix
# words like "play" or "stop" are common in chat, so without a prefix they need the author to be in voice
NOPREFIX_VOICE = {"play", "skip", "pause", "resume", "stop", "leave", "volume", "queue", "nowplaying", "np",
                  "panel", "music-panel"}


def noprefix_allowed(message: discord.Message) -> bool:
    """True when this server and channel accept commands without a prefix."""
    if not message.guild or message.author.bot:
        return False
    cfg = get_setting(message.guild.id, "noprefix") or {}
    if not cfg.get("on"):
        return False
    blocked = set(cfg.get("banned", []))
    ai = get_setting(message.guild.id, "ai") or {}
    if ai.get("enabled"):
        blocked.add(ai.get("channel"))  # normal talk there goes to the AI
    return message.channel.id not in blocked and getattr(message.channel, "parent_id", None) not in blocked


def noprefix_command(client: commands.Bot, content: str) -> bool:
    """Does this message look like a command, not just a sentence that starts with a command word?"""
    words = content.split()
    if not words or words[0].lower() in NOPREFIX_NEVER:
        return False
    command = client.all_commands.get(words[0].lower())
    if command is None:
        return False
    staff = getattr(getattr(command, "app_command", None), "default_permissions", None) is not None
    used = 1
    while used < len(words) and words[used] in getattr(command, "all_commands", {}):
        command = command.all_commands[words[used]]
        staff = staff or getattr(getattr(command, "app_command", None), "default_permissions", None) is not None
        used += 1
    if used == len(words):
        return True
    if not command.clean_params:
        return False  # "lock the door" must not run the lock command
    # staff commands need a mention, ID or number next, so ordinary chat cannot trigger them
    return not staff or re.match(r"<[@#]|\d", words[used]) is not None


def get_prefix(bot: commands.Bot, message: discord.Message) -> list:
    cfg = get_setting(message.guild.id, "prefix") if message.guild else None
    prefixes = commands.when_mentioned_or(cfg["value"] if cfg else "!")(bot, message)
    if (noprefix_allowed(message) and noprefix_command(bot, message.content)
            and (message.content.split()[0].lower() not in NOPREFIX_VOICE or getattr(message.author, "voice", None))):
        prefixes.append("")  # must stay last
    return prefixes


# Discord allows only 100 slash commands. These are grouped (/fun joke) and keep their short
# prefix form (!joke). When you add a new command, put it in a group if you are near the limit.
SLASH_GROUPS = {
    "fun": ("Fun commands", "8ball coinflip roll choose rate howgay ship hug slap pat highfive joke fact truth "
                            "dare riddle wouldyourather reverse mock"),
    "game": ("Games", "rps tictactoe trivia hangman guess blackjack slots gamble highlow dice mathrace"),
    "info": ("Server and member information", "si mc userinfo avatar servericon roleinfo invites invited"),
    "tool": ("Handy tools", "afk calc timestamp firstmessage channelinfo botinfo noprefix noprefixbanned "
                            "feedback report suggest recruit"),
    "music": ("Music controls (use /play to add songs)", "skip pause resume stop volume queue nowplaying panel"),
    "tickets": ("Ticket commands", "ticketsetup ticketadd ticketremove ticketblacklist ticketunblacklist "
                                   "ticketblacklisted ticketclaim ticketunclaim tosset tos ratingset"),
    "panels": ("Role, verify, rules, application and voice panels",
               "role-menu color-roles reaction-roles verify-panel rules-panel apply-panel vc-panel"),
    "voice": ("Voice moderation", "vckick vcmute vcunmute vcmove interface"),
}
SLASH_GROUP_OF = {name: group for group, (_, names) in SLASH_GROUPS.items() for name in names.split()}


BOT_NAME = "Bot"  # replaced by the real bot account name in on_ready
BOT_VERSION = "Bot"
OWNER_TAG = "@shivamnvrdie.exe"
BOT_STATUS = "Ascend"  # shows as: Watching Ascend
startup_report = {"sync": "not finished yet", "upload": "not started", "emoji_error": ""}
IMAGE_TYPES = (".png", ".gif", ".webp", ".jpg", ".jpeg")




def theme_images(theme_name: str) -> dict:
    """Emoji images of a theme: files in themes/<name>/, plus zyra_emojis.py for Zyra."""
    images = {}
    folder = os.path.join(os.path.dirname(os.path.abspath(__file__)), "themes", theme_name)
    if os.path.isdir(folder):
        for file in sorted(os.listdir(folder)):
            stem, ext = os.path.splitext(file)
            if ext.lower() in IMAGE_TYPES:
                with open(os.path.join(folder, file), "rb") as image:
                    images[stem.lower()] = image.read()
    if theme_name == "ascend":
        try:
            import ascend_emojis  # the Ascend icons in one file, so no themes folder is needed
            for stem, data in ascend_emojis.load().items():
                images.setdefault(stem.lower(), data)
        except Exception as error:  # missing or damaged file must not stop the bot
            startup_report["emoji_error"] = f"ascend_emojis.py could not be loaded: {error}"
            print(startup_report["emoji_error"])
    if theme_name == "frwr":
        try:
            import frwr_emojis  # FRWR icons in one file, so no themes folder is needed
            for stem, data in frwr_emojis.load().items():
                images.setdefault(stem, data)
        except Exception as error:
            if not images:
                startup_report["emoji_error"] = f"frwr_emojis.py could not be loaded: {error}"
                print(startup_report["emoji_error"])
    if theme_name == "zyra":
        try:
            import zyra_emojis  # the second file that comes with the bot
            for stem, data in zyra_emojis.load().items():
                images.setdefault(stem, data)
        except Exception as error:  # missing or damaged file must not stop the bot
            startup_report["emoji_error"] = f"zyra_emojis.py could not be loaded: {error}"
            print(startup_report["emoji_error"])
    return images


def remember_emoji(emoji):
    name = emoji.name.lower()
    for theme_name, info in THEMES.items():
        if name.startswith(info["prefix"]):
            ALL_EMOJIS[theme_name][name[len(info["prefix"]):]] = str(emoji)


async def upload_theme_emojis(client, have: set):
    """Uploads missing images, active theme first. Runs in the background."""
    uploaded, failed = 0, 0
    try:
        for theme_name in dict.fromkeys((THEME, "zyra")):  # active theme first, then the fallback icons
            for stem, data in sorted(theme_images(theme_name).items()):
                name = f"{THEMES[theme_name]['prefix']}{stem}"[:32]
                if name in have:
                    continue
                if len(data) > 256 * 1024:
                    print(f"Emoji {name} is over 256 KB, skipped")
                    continue
                startup_report["upload"] = f"working, {uploaded} uploaded so far"
                try:
                    emoji = await client.create_application_emoji(name=name, image=data)
                except (discord.HTTPException, ValueError) as error:
                    failed += 1
                    startup_report["emoji_error"] = f"Could not upload {name}: {error}"
                    print(startup_report["emoji_error"])
                    continue
                have.add(name)
                remember_emoji(emoji)
                apply_theme(THEME)
                uploaded += 1
                print(f"Uploaded emoji {name}")
                await asyncio.sleep(1)
        startup_report["upload"] = f"finished, {uploaded} uploaded, {failed} failed"
    except Exception as error:
        startup_report["upload"] = f"stopped: {error!r}"
        traceback.print_exc()
    apply_theme(THEME)
    print(f"Emoji upload {startup_report['upload']}. {len(APP_EMOJIS)} '{THEME}' theme emojis ready.")


# Slash commands that also work as an "external app": in group chats, DMs and servers without the bot.
# Only commands that need no server belong here. Everything else stays limited to servers that added the bot.
ANYWHERE_COMMANDS = {
    "ping", "help", "info avatar", "tool calc", "tool timestamp", "tool botinfo", "game rps",
    "fun 8ball", "fun coinflip", "fun roll", "fun choose", "fun rate", "fun wouldyourather", "fun truth",
    "fun howgay", "fun dare", "fun riddle", "fun joke", "fun fact", "fun reverse", "fun mock",
}


def set_command_places(tree):
    """Tells Discord where each slash command may appear. A command group counts as one entry."""
    for top in tree.get_commands():
        names = [top.qualified_name] + [c.qualified_name for c in getattr(top, "walk_commands", lambda: [])()]
        anywhere = any(name in ANYWHERE_COMMANDS for name in names)
        top.allowed_installs = app_commands.AppInstallationType(guild=True, user=anywhere)
        top.allowed_contexts = app_commands.AppCommandContext(guild=True, dm_channel=anywhere, private_channel=anywhere)


async def check_command_place(interaction: discord.Interaction) -> bool:
    """Stops server commands in a server that only has the user's external app (a group also lists them)."""
    command = interaction.command
    if (command is None or interaction.guild_id is None or interaction.is_guild_integration()
            or command.qualified_name in ANYWHERE_COMMANDS):
        return True
    if interaction.type is discord.InteractionType.application_command:
        await interaction.response.send_message("This command only works in servers that have added the bot.",
                                                ephemeral=True)
    return False


def status_activity():
    """The saved /bot status, or the default one."""
    cfg = get_setting(0, "bot_status") or {"type": "watching", "text": BOT_STATUS}
    if cfg["type"] == "custom":
        return discord.CustomActivity(name=cfg["text"])
    return discord.Activity(type=getattr(discord.ActivityType, cfg["type"]), name=cfg["text"])


class MyBot(commands.Bot):
    def add_command(self, command: commands.Command):
        group_name = SLASH_GROUP_OF.get(command.name)
        if not group_name or not isinstance(command, commands.HybridCommand) or not command.app_command:
            return super().add_command(command)
        group = self.slash_groups.get(group_name)
        if group is None:
            group = app_commands.Group(name=group_name, description=SLASH_GROUPS[group_name][0])
            self.tree.add_command(group)
            self.slash_groups[group_name] = group
        group.add_command(command.app_command)      # slash: /group name
        commands.GroupMixin.add_command(self, command)  # prefix: !name

    def __init__(self):
        self.slash_groups = {}
        intents = discord.Intents.default()
        intents.members = True          # needed for join events
        intents.message_content = True  # needed for prefix commands and transcripts
        super().__init__(command_prefix=get_prefix, intents=intents, help_command=None, case_insensitive=True,
                         activity=status_activity(),
                         status=discord.Status.online)

    async def setup_hook(self):
        print(f"Starting bot version {BOT_VERSION} (discord.py {discord.__version__})")
        have = None  # names of the emojis already uploaded; stays None if they cannot be read
        try:
            existing = await self.fetch_application_emojis()
            have = {x.name.lower() for x in existing}
            # old theme, original and pixel emojis are ignored on purpose: only the white ws_ pack is used
        except (AttributeError, discord.HTTPException) as error:
            startup_report["emoji_error"] = f"Could not load application emojis (needs discord.py 2.5+): {error}"
            print(startup_report["emoji_error"])
        apply_theme(THEME)
        self.add_view(TicketPanelView())
        self.add_dynamic_items(TicketOpenButton, TicketMenuSelect, TosButton, RatingButton)
        self.add_view(CloseTicketView())
        set_command_places(self.tree)
        self.tree.interaction_check = check_command_place
        try:  # commands are synced before the slow emoji upload
            synced = await self.tree.sync()
            startup_report["sync"] = f"OK, {len(synced)} slash commands"
        except (discord.HTTPException, app_commands.AppCommandError) as error:
            startup_report["sync"] = f"FAILED: {error}"
        print(f"Slash command sync: {startup_report['sync']}")

bot = MyBot()


@bot.event
async def on_command_error(ctx: commands.Context, error: commands.CommandError):
    if ctx.prefix == "" and isinstance(error, (commands.UserInputError, commands.CheckFailure)):
        return  # no-prefix chat that was not really a command: stay quiet
    if isinstance(error, commands.NoPrivateMessage) and ctx.interaction:
        return await ctx.send(st("Use this command in a server."), ephemeral=True)
    if isinstance(error, commands.CommandOnCooldown) and ctx.interaction:
        return await ctx.send(st(f"Please wait {error.retry_after:.0f} seconds."), ephemeral=True)
    if isinstance(error, (commands.CommandNotFound, commands.NoPrivateMessage, commands.CommandOnCooldown)):
        return
    if isinstance(error, commands.BotMissingPermissions):
        names = ", ".join(p.replace("_", " ").replace("guild", "server").title() for p in error.missing_permissions)
        return await ctx.send(st(f"I need this permission: {names}"), allowed_mentions=discord.AllowedMentions.none())
    if isinstance(error, commands.MissingPermissions):
        names = ", ".join(p.replace("_", " ").replace("guild", "server").title() for p in error.missing_permissions)
        text = f"You need this permission: {names}"
    elif isinstance(error, (commands.MissingRequiredArgument, commands.BadArgument)):
        text = f"Usage: `{ctx.clean_prefix}{ctx.command.qualified_name} {ctx.command.signature}`"
    else:
        print(f"Command error: {error!r}")
        text = "Something went wrong. Check my permissions and the console."
    try:
        await ctx.send(st(text), ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
    except discord.HTTPException:
        pass


@bot.event
async def on_ready():
    global BOT_NAME, BOT_VERSION
    BOT_NAME = BOT_VERSION = bot.user.name  # the name shown in help is the bot's own name
    print(f"Logged in as {bot.user}")
    await bot.change_presence(status=discord.Status.online,
                              activity=status_activity())


@bot.event
async def on_member_join(member: discord.Member):
    cfg = greet_cfg(member.guild.id, "welcome")
    if not cfg:
        return
    channel = member.guild.get_channel(cfg["channel"] or 0)
    if channel is None and cfg.get("channel"):
        try:
            channel = await member.guild.fetch_channel(cfg["channel"])
        except discord.HTTPException:
            channel = None
    if channel is None:
        print(f"Welcome skipped in {member.guild.name}: the saved channel no longer exists")
        return
    try:
        await send_welcome(channel, member, cfg)
    except Exception as error:  # show the real reason in the console instead of failing silently
        import traceback
        print(f"Welcome failed in {member.guild.name} (#{channel}): {error!r}")
        traceback.print_exc()


@bot.listen("on_member_remove")
async def greet_leave(member: discord.Member):
    cfg = greet_cfg(member.guild.id, "leave")
    channel = member.guild.get_channel(cfg["channel"] or 0) if cfg else None
    if channel:
        try:
            await send_welcome(channel, member, cfg, ping=False)  # the member is gone, so no ping
        except discord.HTTPException as e:
            print(f"Leave message failed in {member.guild.name}: {e}")


@bot.listen("on_member_update")
async def greet_boost(before: discord.Member, after: discord.Member):
    if before.premium_since is not None or after.premium_since is None:
        return
    cfg = greet_cfg(after.guild.id, "boost")
    channel = after.guild.get_channel(cfg["channel"] or 0) if cfg else None
    if channel:
        try:
            await send_welcome(channel, after, cfg)
        except discord.HTTPException as e:
            print(f"Boost message failed in {after.guild.name}: {e}")


# ---------------- Shared setup menu ----------------
class SetupView(IconView):
    """Visible to everyone, but only the admin who opened it can use it."""

    def __init__(self, owner_id: int):
        super().__init__(timeout=600)
        self.owner_id = owner_id
        self.message: Optional[discord.Message] = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.owner_id and interaction.user.guild_permissions.manage_guild:
            return True
        await interaction.response.send_message(st("Only the admin who opened this menu can use it."), ephemeral=True)
        return False

    async def on_timeout(self):
        if self.message:
            try:
                await self.message.edit(content=st("This setup menu has expired. Run the command again."), view=None)
            except discord.HTTPException:
                pass


# ---------------- Greeting GUI (welcome / leave / boost) ----------------
GREET_FIELDS = {  # key -> (name, hint shown in the edit window)
    "title": ("Title", "Top text, shown beside the thumbnail. Many lines are fine. Try: ## Big heading"),
    "description": ("Description", "The main text in the middle. Write as many lines as you want."),
    "bottom": ("Bottom", "Text under the second line. The first button is shown right beside it."),
    "footer": ("Footer", "Small text at the very end. Start a line with -# to make it small."),
}


def greet_length(cfg: dict) -> int:
    return sum(len(cfg.get(key) or "") for key in GREET_TEXT_KEYS)


def clean_button_emoji(text: str, guild: discord.Guild) -> Optional[str]:
    """An emoji that Discord accepts on a button, or None for no emoji. Raises ValueError for other text."""
    text = use_server_emojis(text.strip(), guild)
    if not text:
        return None
    if re.fullmatch(r"<a?:\w+:\d+>", text) or (len(text) <= 10 and not text.isascii()):
        return text
    raise ValueError


class GreetTextModal(discord.ui.Modal):
    """Edit window for the title, description, bottom or footer. Multi-line, up to 4000 characters."""

    def __init__(self, setup: "GreetSetupView", field: str):
        name, hint = GREET_FIELDS[field]
        super().__init__(title=f"Edit {name} ({GREET_KINDS[setup.kind]['label']})"[:45])
        self.setup, self.field = setup, field
        self.text = discord.ui.TextInput(
            label=f"{name} (empty = hide it)"[:45], style=discord.TextStyle.paragraph, required=False,
            default=(setup.cfg.get(field) or "")[:4000], max_length=4000, placeholder=hint[:100])
        self.add_item(self.text)

    async def on_submit(self, interaction: discord.Interaction):
        value = use_server_emojis(self.text.value.replace("\r\n", "\n").strip(), interaction.guild)
        before = copy.deepcopy(self.setup.cfg)
        self.setup.cfg[self.field] = value
        if greet_length(self.setup.cfg) > MAX_GREET_TEXT:
            self.setup.cfg = before
            return await say(interaction, f"That is too long. Title, description, bottom and footer together can have "
                                          f"{MAX_GREET_TEXT} characters at most. Shorten one of them.")
        await self.setup.refresh(interaction, before)


class GreetLookModal(discord.ui.Modal, title="Color and Images"):
    def __init__(self, setup: "GreetSetupView"):
        super().__init__()
        self.setup = setup
        cfg = setup.cfg
        self.color_input = discord.ui.TextInput(label="Color (hex)", default=f"#{(cfg['color'] or EMBED_COLOR):06x}", max_length=7)
        self.thumb_input = discord.ui.TextInput(label="Thumbnail URL (empty = member avatar)", required=False,
                                                default=cfg.get("thumbnail") or "", max_length=1000)
        self.image_input = discord.ui.TextInput(label="Big image URL (empty = none)", required=False,
                                                default=cfg.get("image") or "", max_length=1000)
        for item in (self.color_input, self.thumb_input, self.image_input):
            self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            digits = self.color_input.value.strip().removeprefix("#")
            if len(digits) != 6:
                raise ValueError
            color = int(digits, 16)
        except ValueError:
            return await say(interaction, "Invalid color. Use hex like `#ff0000`.")
        thumbnail = self.thumb_input.value.strip() or None
        image = self.image_input.value.strip() or None
        if any(u and not u.startswith(("http://", "https://")) for u in (thumbnail, image)):
            return await say(interaction, "Links must start with http:// or https://")
        before = copy.deepcopy(self.setup.cfg)
        self.setup.cfg.update(color=color, thumbnail=thumbnail, image=image)
        await self.setup.refresh(interaction, before)


class GreetButtonModal(discord.ui.Modal):
    """Add a link button, or edit one that is already there."""

    def __init__(self, setup: "GreetSetupView", index: Optional[int]):
        super().__init__(title="Add Button" if index is None else "Edit Button")
        self.setup, self.index = setup, index
        old = setup.cfg["buttons"][index] if index is not None else {}
        self.label_input = discord.ui.TextInput(label="Button text", default=old.get("label", ""), max_length=80,
                                                placeholder="Website")
        self.url_input = discord.ui.TextInput(label="Link (opens when pressed)", default=old.get("url", ""),
                                              max_length=512, placeholder="https://example.com")
        self.emoji_input = discord.ui.TextInput(label="Emoji (optional)", default=old.get("emoji") or "", required=False,
                                                max_length=100, placeholder="One emoji, e.g. 🌐 or :servername:")
        self.place_input = discord.ui.TextInput(label="Place: inside or outside the card", default=old.get("place", "inside"),
                                                max_length=7, placeholder="inside / outside")
        for item in (self.label_input, self.url_input, self.emoji_input, self.place_input):
            self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction):
        label, url = self.label_input.value.strip(), self.url_input.value.strip()
        if not label:
            return await say(interaction, "Give the button some text.")
        if not url.startswith(("http://", "https://")):
            return await say(interaction, "Links must start with http:// or https://")
        try:
            emoji = clean_button_emoji(self.emoji_input.value, interaction.guild)
        except ValueError:
            return await say(interaction, "That is not an emoji. Use one emoji, or leave it empty.")
        place = "outside" if self.place_input.value.strip().lower().startswith("out") else "inside"
        spec = {"label": label, "url": url, "emoji": emoji, "place": place}
        before = copy.deepcopy(self.setup.cfg)
        buttons = self.setup.cfg["buttons"]
        if self.index is None:
            if len(buttons) >= MAX_GREET_BUTTONS:
                return await say(interaction, f"You can have {MAX_GREET_BUTTONS} buttons at most.")
            buttons.append(spec)
            self.setup.selected = len(buttons) - 1
        else:
            buttons[self.index] = spec
        await self.setup.refresh(interaction, before)


class GreetSetupView(discord.ui.LayoutView):
    """One message for everything: a live preview of the real greeting on top, the editing controls below.
    Visible to everyone, but only the admin who opened it can use it."""

    def __init__(self, owner_id: int, guild_id: int, member: discord.Member, kind: str = "welcome"):
        super().__init__(timeout=900)
        self.owner_id, self.guild_id, self.member = owner_id, guild_id, member
        self.sent_message: Optional[discord.Message] = None
        self.screen = "main"  # "main" or "buttons"
        self.selected = 0  # button picked on the buttons screen
        self.load(kind)
        self.build()

    @property
    def message(self):
        return self.sent_message

    @message.setter
    def message(self, value):
        self.sent_message = value

    def load(self, kind: str):
        """Loads the saved settings of one message type, or its defaults."""
        self.kind = kind
        self.cfg = load_greet(self.guild_id, kind)
        self.selected = 0

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.owner_id and interaction.user.guild_permissions.manage_guild:
            return True
        await interaction.response.send_message(st("Only the admin who opened this menu can use it."), ephemeral=True)
        return False

    async def on_timeout(self):
        if not self.sent_message:
            return
        try:
            for item in self.walk_children():
                if hasattr(item, "disabled"):
                    item.disabled = True
            await self.sent_message.edit(view=self)
        except Exception:
            pass

    async def on_error(self, interaction: discord.Interaction, error: Exception, item):
        print(f"Menu error in {type(self).__name__}:")
        traceback.print_exception(type(error), error, error.__traceback__)
        try:
            await say(interaction, "Something went wrong. Check my permissions and the console.")
        except discord.HTTPException:
            pass

    async def refresh(self, interaction: discord.Interaction, before: Optional[dict] = None):
        """Redraws the menu. If Discord rejects the result, the change is undone."""
        self.build()
        try:
            await interaction.response.edit_message(view=self, allowed_mentions=NO_PINGS)
        except discord.HTTPException:
            if before is not None:
                self.cfg = before
                self.build()
            await say(interaction, "Discord rejected that. Check your links and emoji. Nothing was changed.")

    # ---- building the screens
    def button(self, label: str, emoji: str, callback, style=discord.ButtonStyle.secondary, disabled: bool = False):
        item = discord.ui.Button(label=label, emoji=None, style=style, disabled=disabled)
        item.callback = callback
        return item

    def build(self):
        self.clear_items()
        label = GREET_KINDS[self.kind]["label"]
        if self.screen == "buttons":
            return self.build_buttons_screen(label)
        channel = f"<#{self.cfg['channel']}>" if self.cfg["channel"] else "Not selected"
        color = self.cfg["color"] or EMBED_COLOR
        self.add_item(discord.ui.Container(discord.ui.TextDisplay(
            f"## {e('greet', chr(0x1F44B))} Greet Setup: {label}\n"
            f"**Style:** `{GREET_LAYOUTS.get(self.cfg['layout'], 'Card')}`\n**Channel:** {channel}\n**Color:** `#{color:06x}`\n"
            "**Variables:** `{user}` `{username}` `{server}` `{count}` `{boosts}`\n"
            "-# Live preview below. Press **Save** to apply your changes.")))
        for item in greet_items(self.member, self.cfg, PREVIEW_LIMIT):
            self.add_item(item)

        channel_select = discord.ui.ChannelSelect(channel_types=[discord.ChannelType.text],
                                                  placeholder="Select the channel for this message")

        async def pick_channel(interaction: discord.Interaction):
            self.cfg["channel"] = channel_select.values[0].id
            await self.refresh(interaction)
        channel_select.callback = pick_channel
        self.add_item(discord.ui.ActionRow(channel_select))

        kind_select = discord.ui.Select(placeholder="Choose the message type", options=[
            discord.SelectOption(label=f"{info['label']} message", value=key, default=key == self.kind)
            for key, info in GREET_KINDS.items()])

        async def pick_kind(interaction: discord.Interaction):
            self.load(kind_select.values[0])  # unsaved changes of the old type are dropped
            await self.refresh(interaction)
        kind_select.callback = pick_kind
        self.add_item(discord.ui.ActionRow(kind_select))

        def text_editor(field: str):
            async def open_modal(interaction: discord.Interaction):
                await interaction.response.send_modal(GreetTextModal(self, field))
            return open_modal

        row = discord.ui.ActionRow()
        for field, emoji in (("title", "\U0001F4CC"), ("description", "\U0001F4DD"), ("bottom", "\U0001F4CB"),
                             ("footer", "\U0001F4C4")):
            row.add_item(self.button(GREET_FIELDS[field][0], emoji, text_editor(field), discord.ButtonStyle.primary))

        async def open_buttons(interaction: discord.Interaction):
            self.screen, self.selected = "buttons", 0
            await self.refresh(interaction)
        row.add_item(self.button(f"Buttons ({len(self.cfg['buttons'])})", "\U0001F5B1\uFE0F", open_buttons))
        self.add_item(row)

        async def open_look(interaction: discord.Interaction):
            await interaction.response.send_modal(GreetLookModal(self))

        async def reset(interaction: discord.Interaction):
            channel_id = self.cfg.get("channel")
            self.cfg = load_greet(self.guild_id, self.kind, saved={})
            self.cfg["channel"] = channel_id
            await self.refresh(interaction)

        async def switch_style(interaction: discord.Interaction):
            self.cfg["layout"] = "embed" if self.cfg.get("layout") != "embed" else "main"
            await self.refresh(interaction)

        async def switch_width(interaction: discord.Interaction):
            sizes = list(EMBED_WIDTHS)
            self.cfg["width"] = sizes[(sizes.index(self.cfg.get("width", "large")) + 1) % len(sizes)]
            await self.refresh(interaction)

        style_row = [self.button(f"Style: {GREET_LAYOUTS.get(self.cfg['layout'], 'Card')}", "", switch_style, discord.ButtonStyle.primary)]
        style_row.append(self.button(f"Width: {self.cfg.get('width', 'large').title()}", "", switch_width, discord.ButtonStyle.primary))
        self.add_item(discord.ui.ActionRow(
            *style_row,
            self.button("Color & Images", "\U0001F5BC\uFE0F", open_look),
            self.button("Reset to default", "\U0001F9F9", reset, discord.ButtonStyle.danger),
            self.button("Save", "\u2705", self.save, discord.ButtonStyle.success)))

    def build_buttons_screen(self, label: str):
        buttons = self.cfg["buttons"]
        self.selected = min(self.selected, max(len(buttons) - 1, 0))
        lines = []
        for number, spec in enumerate(buttons, 1):
            lines.append(f"**{number}.** {(spec.get('emoji') or '') + ' '}**{spec['label']}**\n-# {spec['url'][:90]}")
        listing = "\n".join(lines) or "No buttons yet. Press **Add Button**."
        self.add_item(discord.ui.Container(discord.ui.TextDisplay(
            f"## {e('gears', chr(0x1F5B1))} Buttons: {label} message\n"
            f"These are link buttons (they open a website). You can have up to {MAX_GREET_BUTTONS}. "
            "Each button is placed inside the card (beside the bottom text) or outside it (row under the card).\n" + listing)))
        for item in greet_items(self.member, self.cfg, PREVIEW_LIMIT):
            self.add_item(item)

        if buttons:
            pick = discord.ui.Select(placeholder="Pick a button to edit, move or remove", options=[
                discord.SelectOption(label=f"{n}. {spec['label']}"[:100], value=str(n - 1), description=spec["url"][:100],
                                     default=n - 1 == self.selected) for n, spec in enumerate(buttons, 1)])

            async def pick_button(interaction: discord.Interaction):
                self.selected = int(pick.values[0])
                await self.refresh(interaction)
            pick.callback = pick_button
            self.add_item(discord.ui.ActionRow(pick))

        async def add(interaction: discord.Interaction):
            await interaction.response.send_modal(GreetButtonModal(self, None))

        async def edit(interaction: discord.Interaction):
            await interaction.response.send_modal(GreetButtonModal(self, self.selected))

        async def remove(interaction: discord.Interaction):
            before = copy.deepcopy(self.cfg)
            self.cfg["buttons"].pop(self.selected)
            await self.refresh(interaction, before)

        async def move_up(interaction: discord.Interaction):
            before = copy.deepcopy(self.cfg)
            items, i = self.cfg["buttons"], self.selected
            items[i - 1], items[i] = items[i], items[i - 1]
            self.selected = i - 1
            await self.refresh(interaction, before)

        async def back(interaction: discord.Interaction):
            self.screen = "main"
            await self.refresh(interaction)

        none = not buttons
        self.add_item(discord.ui.ActionRow(
            self.button("Add Button", add_button_emoji(), add, discord.ButtonStyle.success, disabled=len(buttons) >= MAX_GREET_BUTTONS),
            self.button("Edit", "\U0001F4DD", edit, discord.ButtonStyle.primary, disabled=none),
            self.button("Remove", "\U0001F9F9", remove, discord.ButtonStyle.danger, disabled=none),
            self.button("Move Up", "\u2B06\uFE0F", move_up, disabled=none or self.selected == 0),
            self.button("Back", "\u25C0\uFE0F", back)))

    async def save(self, interaction: discord.Interaction):
        guild = interaction.guild
        label = GREET_KINDS[self.kind]["label"].lower()
        channel = guild.get_channel(self.cfg["channel"] or 0)
        if not channel:
            return await say(interaction, f"Select a channel for the {label} message first.")
        perms = channel.permissions_for(guild.me)
        if not (perms.view_channel and perms.send_messages):
            return await say(interaction, "I need View Channel and Send Messages there.")
        if not (any(self.cfg.get(key) for key in GREET_TEXT_KEYS) or self.cfg.get("image")):
            return await say(interaction, "Nothing to send yet. Add a title or description first.")
        set_setting(guild.id, self.kind, self.cfg)
        await say(interaction, f"Saved the {label} message for {channel.mention}. You can set the other types too.")


# ---------------- Ticket GUI ----------------
class TicketTypeMsgModal(discord.ui.Modal, title="Category Ticket Message"):
    """The message that opens inside the tickets of ONE category (for example: Describe your support issue)."""

    def __init__(self, setup: "TicketSetupView", name: str):
        super().__init__()
        self.setup, self.name = setup, name
        self.text = discord.ui.TextInput(
            label=f"Message for {name}"[:45], style=discord.TextStyle.paragraph, required=False, max_length=2000,
            default=(setup.type_msgs.get(name.lower()) or setup.ticket_msg)[:2000],
            placeholder="Hello {user}, describe your support issue. (empty = use the default message)")
        self.add_item(self.text)

    async def on_submit(self, interaction: discord.Interaction):
        value = use_server_emojis(self.text.value.strip(), interaction.guild)
        if value:
            self.setup.type_msgs[self.name.lower()] = value
            note = f"Saved the ticket message for **{self.name}**."
        else:
            self.setup.type_msgs.pop(self.name.lower(), None)
            note = f"**{self.name}** now uses the default message."
        await interaction.response.edit_message(content=st(note + " Pick another category, or press **Save and Post Panel**."), view=TicketTypePickView(self.setup))


class TicketTypePickView(discord.ui.View):
    def __init__(self, setup: "TicketSetupView"):
        super().__init__(timeout=600)
        self.setup = setup
        options = []
        for index, raw in enumerate(setup.types[:MAX_TYPES]):
            name = split_type(raw)[1]
            own = bool(setup.type_msgs.get(name.lower()))
            options.append(discord.SelectOption(label=name[:100], value=str(index),
                                                description="Has its own message" if own else "Uses the default message"))
        pick = discord.ui.Select(placeholder="Choose a ticket category", options=options)
        pick.callback = self.on_pick
        self.add_item(pick)

    async def on_pick(self, interaction: discord.Interaction):
        index = int(interaction.data["values"][0])
        if index >= len(self.setup.types):
            return await say(interaction, "That category was removed.")
        await interaction.response.send_modal(TicketTypeMsgModal(self.setup, split_type(self.setup.types[index])[1]))


class TicketTextModal(discord.ui.Modal, title="Ticket Categories and Messages"):
    def __init__(self, setup: "TicketSetupView"):
        super().__init__()
        self.setup = setup
        self.types_input = discord.ui.TextInput(
            label="Categories: Name(description) per line", style=discord.TextStyle.paragraph,
            placeholder="Support(Get help from staff)\nReport(Report a user)\nPurchase(Buy something)",
            default="\n".join(setup.types), max_length=2000)
        self.panel_input = discord.ui.TextInput(
            label="Panel message", style=discord.TextStyle.paragraph,
            default=setup.panel_msg, max_length=2000)
        self.ticket_input = discord.ui.TextInput(
            label="Default message inside new ticket", style=discord.TextStyle.paragraph,
            default=setup.ticket_msg, max_length=2000)
        for item in (self.types_input, self.panel_input, self.ticket_input):
            self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction):
        guild = interaction.guild
        types = [use_server_emojis(line.strip(), guild) for line in self.types_input.value.splitlines() if line.strip()]
        error = None
        if not 1 <= len(types) <= MAX_TYPES:
            error = f"Enter 1 to {MAX_TYPES} categories. You entered {len(types)}."
        elif any(not split_type(t)[1] for t in types):
            error = "Each category needs a name after the emoji."
        elif any(len(split_type(t)[1]) > 80 for t in types):
            error = "A category name is too long. Use a shorter name."
        elif any(len(type_desc(t)) > 100 for t in types):
            error = "A description is too long. Keep it under 100 characters."
        elif any(re.search(r"<a?:\w+:\d+>|:\w+:", split_type(t)[1]) for t in types):
            error = "Use one custom emoji at the start of a category. Check the emoji name is spelled exactly."
        elif len({split_type(t)[1].lower() for t in types}) != len(types):
            error = "Category names must be different."
        if error:
            return await interaction.response.send_message(st(error + " Nothing was changed."), ephemeral=True)
        self.setup.types = types
        self.setup.panel_msg = use_server_emojis(self.panel_input.value, guild)
        self.setup.ticket_msg = use_server_emojis(self.ticket_input.value, guild)
        await interaction.response.edit_message(embed=self.setup.summary())


class TicketLookModal(discord.ui.Modal, title="Ticket Theme and Images"):
    def __init__(self, setup: "TicketSetupView"):
        super().__init__()
        self.setup = setup
        color = setup.look.get("color")
        self.color_input = discord.ui.TextInput(
            label="Theme color (hex, empty = no color line)", required=False, max_length=7,
            default=f"#{color:06x}" if color not in (None, NO_LINE) else "")
        self.thumb_input = discord.ui.TextInput(
            label="Panel thumbnail URL (empty = none)", required=False, max_length=1000,
            default=setup.look.get("thumbnail") or "")
        self.image_input = discord.ui.TextInput(
            label="Panel big image URL (empty = none)", required=False, max_length=1000,
            default=setup.look.get("image") or "")
        self.ticket_image_input = discord.ui.TextInput(
            label="Big image inside new tickets (empty = none)", required=False, max_length=1000,
            default=setup.look.get("ticket_image") or "")
        for item in (self.color_input, self.thumb_input, self.image_input, self.ticket_image_input):
            self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction):
        color = None
        digits = self.color_input.value.strip().removeprefix("#")
        if digits:
            try:
                if len(digits) != 6:
                    raise ValueError
                color = int(digits, 16)
            except ValueError:
                return await interaction.response.send_message(st("Invalid color. Use hex like `#ff0000`."), ephemeral=True)
        urls = {key: field.value.strip() or None for key, field in (
            ("thumbnail", self.thumb_input), ("image", self.image_input), ("ticket_image", self.ticket_image_input))}
        if any(u and not u.startswith(("http://", "https://")) for u in urls.values()):
            return await interaction.response.send_message(st("Links must start with http:// or https://"), ephemeral=True)
        self.setup.look = {"color": color, **urls}
        await interaction.response.edit_message(embed=self.setup.summary())


class TicketSetupView(SetupView):
    def __init__(self, owner_id: int, old: Optional[dict] = None):
        super().__init__(owner_id)
        old = old or {}
        self.panel_id = old.get("panel_channel")
        self.category_id = old.get("category")
        self.staff_id = old.get("staff_role")
        self.log_id = old.get("log_channel")
        self.types = old.get("types") or []
        self.panel_msg = old.get("panel_msg") or DEFAULT_PANEL_MSG
        self.ticket_msg = old.get("ticket_msg") or DEFAULT_TICKET_MSG
        self.type_msgs = dict(old.get("type_msgs") or {})  # category name (lower case) -> its own ticket message
        self.look = {key: old.get(key) for key in ("color", "thumbnail", "image", "ticket_image")}
        self.panel_style = old.get("panel_style") or "menu"
        self.toggle_style.label = "Panel: Dropdown" if self.panel_style == "menu" else "Panel: Buttons"

    def summary(self) -> discord.Embed:
        def show(value, form):
            return form.format(value) if value else "Not selected"

        embed = card(title="Ticket Setup",
            description=f"**Panel channel:** {show(self.panel_id, '<#{}>')}\n"
                        f"**Channel category:** {show(self.category_id, '<#{}>')}\n"
                        f"**Staff role:** {show(self.staff_id, '<@&{}>')}\n"
                        f"**Log channel:** {show(self.log_id, '<#{}>')}",
            color=EMBED_COLOR)
        embed.add_field(name="Ticket categories", value="\n".join(self.types)[:1024] or "None added", inline=False)
        embed.add_field(name="Panel style", value="Dropdown menu" if self.panel_style == "menu" else "Buttons", inline=False)
        embed.add_field(name="Panel message", value=self.panel_msg[:500], inline=False)
        embed.add_field(name="Default ticket message", value=self.ticket_msg[:500], inline=False)
        own = [split_type(t)[1] for t in self.types if self.type_msgs.get(split_type(t)[1].lower())]
        embed.add_field(name="Own ticket message", value=", ".join(own)[:500] or "None (press Category Messages)", inline=False)
        look = self.look
        shown = "#%06x" % look["color"] if look.get("color") not in (None, NO_LINE) else "None"
        embed.add_field(name="Theme and images", value=(
            f"Theme color: {shown}\n"
            f"Panel thumbnail: {'Set' if look.get('thumbnail') else 'None'}\n"
            f"Panel big image: {'Set' if look.get('image') else 'None'}\n"
            f"Ticket big image: {'Set' if look.get('ticket_image') else 'None'}\n"
            "Inside a ticket the thumbnail is the opener's avatar, or the claimer's avatar once claimed."), inline=False)
        return embed

    async def refresh(self, interaction: discord.Interaction):
        await interaction.response.edit_message(embed=self.summary())

    @discord.ui.select(cls=discord.ui.ChannelSelect, channel_types=[discord.ChannelType.text],
                       placeholder="1. Panel channel", row=0)
    async def pick_panel(self, interaction: discord.Interaction, select: discord.ui.ChannelSelect):
        self.panel_id = select.values[0].id
        await self.refresh(interaction)

    @discord.ui.select(cls=discord.ui.ChannelSelect, channel_types=[discord.ChannelType.category],
                       placeholder="2. Channel category (tickets are created here)", row=1)
    async def pick_category(self, interaction: discord.Interaction, select: discord.ui.ChannelSelect):
        self.category_id = select.values[0].id
        await self.refresh(interaction)

    @discord.ui.select(cls=discord.ui.RoleSelect, placeholder="3. Staff role", row=2)
    async def pick_staff(self, interaction: discord.Interaction, select: discord.ui.RoleSelect):
        self.staff_id = select.values[0].id
        await self.refresh(interaction)

    @discord.ui.select(cls=discord.ui.ChannelSelect, channel_types=[discord.ChannelType.text],
                       placeholder="4. Log channel (optional)", min_values=0, row=3)
    async def pick_log(self, interaction: discord.Interaction, select: discord.ui.ChannelSelect):
        self.log_id = select.values[0].id if select.values else None
        await self.refresh(interaction)

    @discord.ui.button(label="Categories and Messages", emoji="\U0001F4DD", style=discord.ButtonStyle.primary, row=4)
    async def edit_text(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(TicketTextModal(self))

    @discord.ui.button(label="Category Messages", emoji="\U0001F4CB", style=discord.ButtonStyle.primary, row=4)
    async def edit_type_msgs(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.types:
            return await interaction.response.send_message(st("Add your ticket categories first with **Categories and Messages**."), ephemeral=True)
        view = TicketTypePickView(self)
        await interaction.response.send_message(
            st("Pick a category to edit the message that opens inside its tickets. You can use `{user}`, `{type}` and `{server}`."),
            view=view, ephemeral=True)

    @discord.ui.button(label="Theme and Images", emoji="\U0001F5BC", style=discord.ButtonStyle.primary, row=4)
    async def edit_look(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(TicketLookModal(self))

    @discord.ui.button(label="Panel: Dropdown", style=discord.ButtonStyle.secondary, row=4)
    async def toggle_style(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.panel_style = "buttons" if self.panel_style == "menu" else "menu"
        button.label = "Panel: Dropdown" if self.panel_style == "menu" else "Panel: Buttons"
        await interaction.response.edit_message(embed=self.summary(), view=self)

    @discord.ui.button(label="Save and Post Panel", emoji="✅", style=discord.ButtonStyle.success, row=4)
    async def save(self, interaction: discord.Interaction, button: discord.ui.Button):
        guild = interaction.guild
        panel = guild.get_channel(self.panel_id or 0)
        if not (panel and guild.get_channel(self.category_id or 0) and guild.get_role(self.staff_id or 0)):
            return await interaction.response.send_message(st("Choose a panel channel, channel category and staff role first."), ephemeral=True)
        if not self.types:
            return await interaction.response.send_message(st("Press **Categories and Messages** and add your ticket categories first."), ephemeral=True)
        if self.staff_id == guild.id:
            return await interaction.response.send_message(st("The staff role cannot be @everyone."), ephemeral=True)

        await interaction.response.defer()
        try:
            await panel.send(view=ticket_panel_layout(guild, self.types, self.panel_msg, {**self.look, "panel_style": self.panel_style}),
                             allowed_mentions=NO_PINGS)
        except discord.HTTPException as e:
            return await interaction.followup.send(st(f"Could not post the panel: {e}"), ephemeral=True)
        set_setting(guild.id, "ticket", {
            "panel_channel": self.panel_id, "category": self.category_id, "staff_role": self.staff_id,
            "log_channel": self.log_id, "types": self.types, "panel_msg": self.panel_msg, "ticket_msg": self.ticket_msg,
            "type_msgs": {n: m for n, m in self.type_msgs.items() if n in {split_type(t)[1].lower() for t in self.types}},
            "panel_style": self.panel_style, **self.look})
        self.stop()
        await interaction.edit_original_response(content=st(ic(f"✅ Saved. Ticket panel posted in {panel.mention}.")), embed=None, view=None)


# ---------------- Commands (slash and prefix) ----------------
def admin_command(name: str, description: str, aliases: Optional[list] = None):
    """Hybrid command that needs Manage Server for both slash and prefix use."""
    def decorator(func):
        func = commands.has_guild_permissions(manage_guild=True)(func)
        func = commands.guild_only()(func)
        func = app_commands.default_permissions(manage_guild=True)(func)
        func = app_commands.guild_only()(func)
        return bot.hybrid_command(name=name, description=description, aliases=aliases or [])(func)
    return decorator


NO_PINGS = discord.AllowedMentions.none()


KIND_CHOICES = [app_commands.Choice(name=info["label"], value=key) for key, info in GREET_KINDS.items()]


@admin_command("greetset", "Open the greeting setup menu (welcome, leave and boost)",
               aliases=["greet", "greet-setup", "welcomeset", "welcome-setup"])
async def greetset(ctx: commands.Context):
    view = GreetSetupView(ctx.author.id, ctx.guild.id, ctx.author)
    view.message = await ctx.send(view=view, allowed_mentions=NO_PINGS)


@admin_command("greettest", "Send a test welcome, leave or boost message", aliases=["welcometest"])
@app_commands.describe(kind="Which message to test")
@app_commands.choices(kind=KIND_CHOICES)
async def greettest(ctx: commands.Context, kind: str = "welcome"):
    kind = kind.lower()
    if kind not in GREET_KINDS:
        return await ctx.send(st("Choose welcome, leave or boost."), ephemeral=True)
    cfg = greet_cfg(ctx.guild.id, kind)
    channel = ctx.guild.get_channel(cfg["channel"] or 0) if cfg else None
    if not channel:
        return await ctx.send(st("Run greetset first and save that message."), ephemeral=True)
    await ctx.defer(ephemeral=True)
    try:
        await send_welcome(channel, ctx.author, cfg, ping=False)
        await ctx.send(st(f"Test sent to {channel.mention}."), ephemeral=True)
    except discord.HTTPException as e:
        await ctx.send(st(f"Failed: {e}"), ephemeral=True)


@admin_command("greetoff", "Turn off the welcome, leave or boost message", aliases=["welcomeoff"])
@app_commands.describe(kind="Which message to turn off")
@app_commands.choices(kind=KIND_CHOICES)
async def greetoff(ctx: commands.Context, kind: str = "welcome"):
    kind = kind.lower()
    if kind not in GREET_KINDS:
        return await ctx.send(st("Choose welcome, leave or boost."), ephemeral=True)
    delete_setting(ctx.guild.id, kind)
    await ctx.send(st(f"The {GREET_KINDS[kind]['label'].lower()} message was turned off."), ephemeral=True)


@admin_command("ticketsetup", "Open the ticket setup menu")
async def ticketsetup(ctx: commands.Context):
    view = TicketSetupView(ctx.author.id, get_setting(ctx.guild.id, "ticket"))
    view.message = await ctx.send(embed=view.summary(), view=view, allowed_mentions=NO_PINGS)


@admin_command("prefix", "Change the command prefix")
@app_commands.rename(new_prefix="set")
@app_commands.describe(new_prefix="New prefix, 1 to 5 characters, no spaces")
async def prefix(ctx: commands.Context, new_prefix: str):
    if not 1 <= len(new_prefix) <= 5 or any(c.isspace() for c in new_prefix) or new_prefix.startswith(("/", "@", "#")):
        return await ctx.send(st("Use 1 to 5 characters, no spaces, not starting with / @ or #."), ephemeral=True)
    set_setting(ctx.guild.id, "prefix", {"value": new_prefix})
    await ctx.send(st(f"Prefix set to `{new_prefix}`"), allowed_mentions=NO_PINGS)


# ---------------- Recruit ----------------
@admin_command("recruiter", "Set the role that can recruit")
@app_commands.describe(role="Members with this role can use recruit")
async def recruiter(ctx: commands.Context, *, role: discord.Role):
    if role.is_default():
        return await ctx.send(st("The recruiter role cannot be @everyone."), ephemeral=True)
    set_setting(ctx.guild.id, "recruiter_role", {"value": role.id})
    await ctx.send(st(f"Recruiter role set to {role.mention}"), allowed_mentions=NO_PINGS)


recruit_lock = asyncio.Lock()


def has_tag(name: str, tag: str) -> bool:
    return tag.casefold() in name.casefold()


class RecruitFlags(commands.FlagConverter):
    member: Optional[discord.Member] = commands.flag(default=None, positional=True, description="Member to recruit")
    tag: Optional[str] = commands.flag(default=None, description="Admin: set the clan tag, e.g. [ABC]")
    role: Optional[discord.Role] = commands.flag(default=None, description="Admin: set the role given to recruited members")


@bot.hybrid_command(name="recruit", description="Recruit a member, or set the tag and recruit role")
@commands.guild_only()
@app_commands.guild_only()
async def recruit(ctx: commands.Context, *, flags: RecruitFlags):
    member = flags.member
    is_admin = ctx.author.guild_permissions.manage_guild

    # Setup: tag and/or role (admins only)
    if flags.tag is not None or flags.role is not None:
        if not is_admin:
            return await ctx.send(st("You need Manage Server to change the tag or role."), ephemeral=True)
        new_tag = flags.tag.strip() if flags.tag is not None else None
        if new_tag is not None and not 1 <= len(new_tag) <= 15:
            return await ctx.send(st("The tag must be 1 to 15 characters."), ephemeral=True)
        if flags.role is not None:
            if not is_normal_role(flags.role):
                return await ctx.send(st("Choose a normal role, not @everyone, a bot, staff or recruiter role."), ephemeral=True)
            if ctx.author != ctx.guild.owner and flags.role >= ctx.author.top_role:
                return await ctx.send(st("The recruit role must be below your highest role."), ephemeral=True)
        saved = []
        if new_tag is not None:
            set_setting(ctx.guild.id, "recruit_tag", {"value": new_tag})
            saved.append(f"Tag: {new_tag}")
        if flags.role is not None:
            set_setting(ctx.guild.id, "recruit_role", {"value": flags.role.id})
            saved.append(f"Recruit role: {flags.role.mention}")
        await ctx.send(st(ic("✅ Saved. ") + " | ".join(saved)), allowed_mentions=NO_PINGS)
        if member is None:
            return
    elif member is None:
        return await ctx.send(st("Choose a `member:` to recruit, or set `tag:` and `role:` (recruit role)."), ephemeral=True)

    tag = get_setting(ctx.guild.id, "recruit_tag")
    role = get_setting(ctx.guild.id, "recruiter_role")
    is_recruiter = bool(role) and any(r.id == role["value"] for r in ctx.author.roles)
    if not (is_admin or is_recruiter):
        return await ctx.send(st("Only recruiters can use this."), ephemeral=True)
    if not tag:
        return await ctx.send(st("No tag set. An admin must run `recruit tag:` first."), ephemeral=True)
    if member.bot:
        return await ctx.send(st("You cannot recruit a bot."), ephemeral=True)
    if (not is_admin and member != ctx.author and member.top_role >= ctx.author.top_role):
        return await ctx.send(st("You cannot recruit someone with an equal or higher role."), ephemeral=True)

    if not (ctx.interaction and ctx.interaction.response.is_done()):
        await ctx.defer()

    async with recruit_lock:  # stops two recruiters recruiting the same person at once
        saved_role = get_setting(ctx.guild.id, "recruit_role")
        recruit_role = ctx.guild.get_role(saved_role["value"]) if saved_role else None
        if not recruit_role:
            return await ctx.send(st("No recruit role set. An admin must run `recruit role:` first."), ephemeral=True)

        # Fetch fresh data so a just-added role is not missed
        try:
            member = await ctx.guild.fetch_member(member.id)
        except discord.HTTPException:
            return await ctx.send(st("I could not find that member."), ephemeral=True)
        if recruit_role in member.roles:
            return await ctx.send(st("That member is already recruited."), ephemeral=True)
        if not is_normal_role(recruit_role):
            return await ctx.send(st("The recruit role is no longer a normal role. Ask an admin to set another."), ephemeral=True)
        if not ctx.guild.me.guild_permissions.manage_roles or recruit_role >= ctx.guild.me.top_role:
            return await ctx.send(st("I need Manage Roles, and my role must be above the recruit role."), ephemeral=True)

        nickname = None  # None means the nickname stays as it is
        if not has_tag(member.display_name, tag["value"]):
            base = member.global_name or member.name
            if has_tag(base, tag["value"]):
                nickname = base[:32]
            else:
                nickname = f"{tag['value']} {base}"[:32]
            if member == ctx.guild.owner:
                return await ctx.send(st("Discord does not let bots change the server owner's nickname."), ephemeral=True)
            if not ctx.guild.me.guild_permissions.manage_nicknames:
                return await ctx.send(st("I need the Manage Nicknames permission."), ephemeral=True)
            if member.top_role >= ctx.guild.me.top_role:
                return await ctx.send(st("Move my role above that member's highest role."), ephemeral=True)

        reason = f"Recruited by {ctx.author}"
        try:
            if nickname is None:
                await member.add_roles(recruit_role, reason=reason)
            else:
                # One edit, so the nickname and role change together
                roles = [r for r in member.roles if not r.is_default()] + [recruit_role]
                await member.edit(nick=nickname, roles=roles, reason=reason)
        except discord.HTTPException as e:
            return await ctx.send(st(f"Could not recruit the member: {e}"), ephemeral=True)

    # Each member counts once, even if recruited again
    db.execute("INSERT OR IGNORE INTO recruits (guild_id, user_id, recruiter_id, recruited_at) VALUES (?, ?, ?, ?)",
               (ctx.guild.id, member.id, ctx.author.id, int(time.time())))
    db.commit()
    await announce_recruit(ctx, member)


# ---------------- Recruiting messages ----------------
RECRUIT_LINE = "𖤐 Welcome to the team {user} 𖤐"
DEFAULT_RECRUIT_MSG = "{user} was recruited by {recruiter}.\nTotal recruits: **{totalrecruits}**"


def total_recruits(guild_id: int) -> int:
    return db.execute("SELECT COUNT(*) FROM recruits WHERE guild_id=?", (guild_id,)).fetchone()[0]


def recruit_fill(text: str, member: discord.Member, recruiter: discord.Member, total: int) -> str:
    values = {
        "{user}": member.mention,
        "{username}": member.display_name,
        "{recruiter}": recruiter.mention,
        "{server}": member.guild.name,
        "{totalrecruits}": str(total),
    }
    for key, value in values.items():
        text = text.replace(key, value)
    return text.replace("\\n", "\n")


def recruit_embed(member: discord.Member, recruiter: discord.Member, cfg: dict, total: int) -> discord.Embed:
    embed = discord.Embed(description=recruit_fill(cfg["msg"], member, recruiter, total)[:4096], color=EMBED_COLOR)
    if cfg.get("gif"):
        embed.set_image(url=cfg["gif"])
    embed.set_thumbnail(url=member.display_avatar.with_size(256).url)  # always the recruited member's picture
    return embed


class RecruitingModal(discord.ui.Modal):
    """Edits one field of the recruit message: msg, gif (image) or thumbnail."""

    def __init__(self, setup: "RecruitingSetupView", key: str, title: str, label: str):
        super().__init__(title=title)
        self.setup = setup
        self.key = key
        is_msg = key == "msg"
        self.value_input = discord.ui.TextInput(
            label=label,
            style=discord.TextStyle.paragraph if is_msg else discord.TextStyle.short,
            default=setup.cfg.get(key) or "",
            required=is_msg,
            max_length=2000 if is_msg else 1000)
        self.add_item(self.value_input)

    async def on_submit(self, interaction: discord.Interaction):
        value = self.value_input.value.strip()
        if self.key == "msg":
            if not value:
                return await interaction.response.send_message(st("The message cannot be empty."), ephemeral=True)
            value = use_server_emojis(value, interaction.guild)
        else:
            value = value or None
            if value and not value.startswith(("http://", "https://")):
                return await interaction.response.send_message(st("Links must start with http:// or https://"), ephemeral=True)
        old = self.setup.cfg.get(self.key)
        self.setup.cfg[self.key] = value
        try:
            await interaction.response.edit_message(embeds=self.setup.embeds(interaction.user))
        except discord.HTTPException:
            self.setup.cfg[self.key] = old
            await interaction.response.send_message(st("Discord rejected that. Check the text or link."), ephemeral=True)


class RecruitingSetupView(SetupView):
    def __init__(self, owner_id: int, old: Optional[dict] = None):
        super().__init__(owner_id)
        self.cfg = {"channel": None, "msg": DEFAULT_RECRUIT_MSG, "gif": None, "thumbnail": None}
        self.cfg.update(old or {})

    def embeds(self, member: discord.Member) -> list:
        channel = f"<#{self.cfg['channel']}>" if self.cfg["channel"] else "Not selected"
        info = card(title="Recruiting Setup",
            description=f"**Channel:** {channel}\n"
                        "**Variables:** `{user}` `{username}` `{recruiter}` `{server}` `{totalrecruits}`\n"
                        "The thumbnail is always the recruited member's profile picture.\n"
                        "The preview is below. Press **Save** to apply changes.",
            color=EMBED_COLOR)
        return [info, recruit_embed(member, member, self.cfg, total_recruits(member.guild.id))]

    @discord.ui.select(cls=discord.ui.ChannelSelect, channel_types=[discord.ChannelType.text],
                       placeholder="Select recruiting channel", row=0)
    async def pick_channel(self, interaction: discord.Interaction, select: discord.ui.ChannelSelect):
        self.cfg["channel"] = select.values[0].id
        await interaction.response.edit_message(embeds=self.embeds(interaction.user))

    @discord.ui.button(label="Message", emoji="\U0001F4DD", style=discord.ButtonStyle.primary, row=1)
    async def edit_msg(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(RecruitingModal(self, "msg", "Recruit Message", "Message"))

    @discord.ui.button(label="Image / GIF", emoji="\U0001F5BC\uFE0F", style=discord.ButtonStyle.primary, row=1)
    async def edit_image(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(RecruitingModal(self, "gif", "Recruit Image", "Image or GIF URL (empty = none)"))

    @discord.ui.button(label="Save", emoji="✅", style=discord.ButtonStyle.success, row=2)
    async def save(self, interaction: discord.Interaction, button: discord.ui.Button):
        channel = interaction.guild.get_channel(self.cfg["channel"] or 0)
        if not channel:
            return await interaction.response.send_message(st("Select a channel first."), ephemeral=True)
        perms = channel.permissions_for(interaction.guild.me)
        if not (perms.view_channel and perms.send_messages and perms.embed_links):
            return await interaction.response.send_message(st("I need View Channel, Send Messages and Embed Links there."), ephemeral=True)
        set_setting(interaction.guild_id, "recruiting", self.cfg)
        self.stop()
        await interaction.response.edit_message(content=st(ic(f"✅ Recruiting message saved for {channel.mention}.")), view=None)


@admin_command("recruitset", "Open the recruit message setup menu", aliases=["recruiting"])
async def recruitset(ctx: commands.Context):
    view = RecruitingSetupView(ctx.author.id, get_setting(ctx.guild.id, "recruiting"))
    view.message = await ctx.send(embeds=view.embeds(ctx.author), view=view, allowed_mentions=NO_PINGS)


async def announce_recruit(ctx: commands.Context, member: discord.Member):
    """Welcome line where recruit was used, plus the custom message in the chosen channel."""
    total = total_recruits(ctx.guild.id)
    line = recruit_fill(RECRUIT_LINE, member, ctx.author, total)
    pings = discord.AllowedMentions(everyone=False, roles=False, users=[member])
    cfg = get_setting(ctx.guild.id, "recruiting")
    channel = ctx.guild.get_channel(cfg["channel"]) if cfg else None
    if channel and channel.id == ctx.channel.id:
        return await ctx.send(line, embed=recruit_embed(member, ctx.author, cfg, total), allowed_mentions=pings)
    await ctx.send(line, allowed_mentions=pings)
    if channel:
        try:
            await channel.send(member.mention, embed=recruit_embed(member, ctx.author, cfg, total), allowed_mentions=pings)
        except discord.HTTPException:
            await ctx.send(st("I could not post in the recruiting channel. Check my permissions and links."), ephemeral=True)


# ---------------- Unrecruit and recruit board ----------------
def strip_tag(nickname: str, tag: str) -> str:
    """The nickname without the clan tag that recruit added."""
    cleaned = re.sub(re.escape(tag), "", nickname, flags=re.IGNORECASE)
    return re.sub(r"\s{2,}", " ", cleaned).strip()


@bot.hybrid_command(name="unrecruit", description="Remove a member from the team: team role, tag and one recruit")
@commands.guild_only()
@app_commands.guild_only()
@app_commands.describe(member="Member to remove from the team")
async def unrecruit(ctx: commands.Context, member: discord.Member):
    guild = ctx.guild
    is_admin = ctx.author.guild_permissions.manage_guild
    recruiter_role = get_setting(guild.id, "recruiter_role")
    if not (is_admin or (recruiter_role and any(r.id == recruiter_role["value"] for r in ctx.author.roles))):
        return await ctx.send(st("Only recruiters can use this."), ephemeral=True)
    if member.bot:
        return await ctx.send(st("Bots cannot be recruited."), ephemeral=True)
    if not is_admin and member != ctx.author and member.top_role >= ctx.author.top_role:
        return await ctx.send(st("You cannot unrecruit someone with an equal or higher role."), ephemeral=True)
    if not (ctx.interaction and ctx.interaction.response.is_done()):
        await ctx.defer()

    async with recruit_lock:
        saved_role = get_setting(guild.id, "recruit_role")
        team_role = guild.get_role(saved_role["value"]) if saved_role else None
        if not team_role:
            return await ctx.send(st("No recruit role set. An admin must run `recruit role:` first."), ephemeral=True)
        try:
            member = await guild.fetch_member(member.id)
        except discord.HTTPException:
            return await ctx.send(st("I could not find that member."), ephemeral=True)
        if team_role not in member.roles:
            return await ctx.send(st(f"{member.mention} does not have the team role {team_role.mention}, so nothing was changed."),
                                  ephemeral=True, allowed_mentions=NO_PINGS)
        if not guild.me.guild_permissions.manage_roles or team_role >= guild.me.top_role:
            return await ctx.send(st("I need Manage Roles, and my role must be above the team role."), ephemeral=True)

        try:
            await member.remove_roles(team_role, reason=f"Unrecruited by {ctx.author}")
            member = await guild.fetch_member(member.id)
        except discord.HTTPException as e:
            return await ctx.send(st(f"Could not remove the team role: {e}"), ephemeral=True)
        if team_role in member.roles:  # the count only changes when the role is really gone
            return await ctx.send(st("The team role is still on that member, so the recruit count was not changed."), ephemeral=True)

        # Nickname: take away the tag that recruit added
        tag = (get_setting(guild.id, "recruit_tag") or {}).get("value")
        nick_text = ""
        if tag and member.nick and has_tag(member.nick, tag):
            cleaned = strip_tag(member.nick, tag)
            base = member.global_name or member.name
            new_nick = None if (not cleaned or cleaned == base) else cleaned[:32]
            if member == guild.owner:
                nick_text = "I cannot change the server owner's nickname, so the tag stays."
            elif not guild.me.guild_permissions.manage_nicknames or member.top_role >= guild.me.top_role:
                nick_text = "I could not fix the nickname (I need Manage Nicknames and a role above theirs)."
            else:
                try:
                    await member.edit(nick=new_nick, reason=f"Unrecruited by {ctx.author}")
                    nick_text = "Nickname fixed, tag removed."
                except discord.HTTPException:
                    nick_text = "I could not fix the nickname."
        cursor = db.execute("DELETE FROM recruits WHERE guild_id=? AND user_id=?", (guild.id, member.id))
        db.commit()
        counted = cursor.rowcount > 0

    total = total_recruits(guild.id)
    lines = [f"{member.mention} was removed from the team.", f"Team role {team_role.mention} removed."]
    if nick_text:
        lines.append(nick_text)
    lines.append(f"Total recruits: **{total}**" if counted else f"They were not in the recruit count, so the total stays **{total}**.")
    embed = discord.Embed(description="\n".join(lines), color=EMBED_COLOR)
    embed.set_thumbnail(url=member.display_avatar.with_size(256).url)
    await ctx.send(embed=embed, allowed_mentions=NO_PINGS)


BOARD_PERIODS = {"daily": ("Daily", 1), "three": ("3 Days", 3), "weekly": ("Weekly", 7), "monthly": ("Monthly", 30)}


def recruit_board_embed(guild: discord.Guild, period: str) -> discord.Embed:
    label, days = BOARD_PERIODS[period]
    since = int(time.time()) - days * 86400
    rows = db.execute("SELECT recruiter_id, COUNT(*) FROM recruits WHERE guild_id=? AND recruited_at>=? "
                      "GROUP BY recruiter_id ORDER BY COUNT(*) DESC, MIN(recruited_at) LIMIT 10", (guild.id, since)).fetchall()
    in_period = db.execute("SELECT COUNT(*) FROM recruits WHERE guild_id=? AND recruited_at>=?", (guild.id, since)).fetchone()[0]
    medals = ["\U0001F947", "\U0001F948", "\U0001F949"]
    if rows:
        lines = [f"{medals[i] if i < 3 else f'`{i + 1}.`'} <@{uid}> \u2014 **{count}** recruit{'s' if count != 1 else ''}"
                 for i, (uid, count) in enumerate(rows)]
    else:
        lines = ["Nobody was recruited in this time."]
    text = "\n".join(lines) + f"\n\nRecruited in the last {days} day{'s' if days != 1 else ''}: **{in_period}**" \
                              f"\nTotal recruits: **{total_recruits(guild.id)}**"
    return card(title=f"Recruit Board \u2022 {label}", description=text, icon="friends", color=EMBED_COLOR)


class RecruitBoardView(discord.ui.View):
    def __init__(self, owner_id: int, guild: discord.Guild, period: str = "daily"):
        super().__init__(timeout=300)
        self.owner_id, self.guild, self.period = owner_id, guild, period
        self.message: Optional[discord.Message] = None
        for key, (label, _) in BOARD_PERIODS.items():
            button = discord.ui.Button(label=label, custom_id=f"rb:{key}",
                                       style=discord.ButtonStyle.primary if key == period else discord.ButtonStyle.secondary)
            button.callback = self.make_callback(key)
            self.add_item(button)

    def make_callback(self, key: str):
        async def callback(interaction: discord.Interaction):
            if interaction.user.id != self.owner_id:
                return await interaction.response.send_message(st("Run `/recruitboard` yourself to use these buttons."), ephemeral=True)
            self.period = key
            for item in self.children:
                item.style = discord.ButtonStyle.primary if item.custom_id == f"rb:{key}" else discord.ButtonStyle.secondary
            await interaction.response.edit_message(embeds=[recruit_board_embed(self.guild, key)], view=self)
        return callback

    async def on_timeout(self):
        for item in self.children:
            item.disabled = True
        if self.message:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass


@bot.hybrid_command(name="recruitboard", description="Top recruiters: daily, 3 days, weekly or monthly")
@commands.guild_only()
@app_commands.guild_only()
async def recruitboard(ctx: commands.Context):
    view = RecruitBoardView(ctx.author.id, ctx.guild)
    view.message = await ctx.send(embeds=[recruit_board_embed(ctx.guild, "daily")], view=view, allowed_mentions=NO_PINGS)


# ---------------- Server info ----------------
@bot.hybrid_command(name="si", aliases=["serverinfo"], description="Show server information")
@commands.guild_only()
@app_commands.guild_only()
async def si(ctx: commands.Context):
    g = ctx.guild
    bots = sum(m.bot for m in g.members)
    total = g.member_count or len(g.members)

    embed = Card(description=f"## {g.name}" + (f"\n{g.description}" if g.description else ""), color=EMBED_COLOR)
    if g.icon:
        embed.set_thumbnail(url=g.icon.url)
    if g.banner:
        embed.set_image(url=g.banner.url)
    embed.add_field(name=ic("👑 Owner"), value=f"<@{g.owner_id}>")
    embed.add_field(name=ic("🆔 Server ID"), value=f"`{g.id}`")
    embed.add_field(name=ic("📅 Created"), value=f"{discord.utils.format_dt(g.created_at, 'D')}\n({discord.utils.format_dt(g.created_at, 'R')})")
    embed.add_field(name=ic("👥 Members"), value=f"Total: {total}\nHumans: {total - bots}\nBots: {bots}")
    embed.add_field(name="💬 Channels", value=f"Text: {len(g.text_channels)}\nVoice: {len(g.voice_channels)}\nCategories: {len(g.categories)}")
    total_msgs, today_msgs, week_msgs = message_stats(g.id)
    embed.add_field(name="Messages", value=f"Total: {total_msgs:,}\nToday: {today_msgs:,}\nLast 7 days: {week_msgs:,}")
    embed.add_field(name=ic("🚀 Boosts"), value=f"Level: {g.premium_tier}\nBoosts: {g.premium_subscription_count or 0}")
    embed.add_field(name="🎭 Roles", value=str(len(g.roles) - 1))
    embed.add_field(name="😀 Emojis / Stickers", value=f"{len(g.emojis)} / {len(g.stickers)}")
    embed.add_field(name=ic("🛡️ Verification"), value=g.verification_level.name.title())
    embed.set_footer(text=f"Requested by {ctx.author.display_name}", icon_url=ctx.author.display_avatar.url)
    await ctx.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())


# ---------------- Moderation ----------------
def mod_command(name: str, description: str, aliases: Optional[list] = None, **perms):
    """Hybrid command that needs the given permission for both slash and prefix use."""
    def decorator(func):
        func = commands.has_guild_permissions(**perms)(func)
        func = commands.guild_only()(func)
        func = app_commands.default_permissions(**perms)(func)
        func = app_commands.guild_only()(func)
        return bot.hybrid_command(name=name, description=description, aliases=aliases or [])(func)
    return decorator


def target_error(ctx: commands.Context, member: discord.Member) -> Optional[str]:
    return check_target(ctx.guild, ctx.author, member)


def check_target(guild: discord.Guild, actor: discord.Member, member: discord.Member) -> Optional[str]:
    if member == actor:
        return "You cannot use this on yourself."
    if member == guild.me:
        return "You cannot use this on me."
    if member == guild.owner:
        return "You cannot use this on the server owner."
    if actor != guild.owner and member.top_role >= actor.top_role:
        return "That member has an equal or higher role than you."
    if member.top_role >= guild.me.top_role:
        return "Move my role above that member's highest role."
    return None


def parse_duration(text: str) -> Optional[timedelta]:
    match = re.fullmatch(r"(\d{1,7})([smhd])", text.strip().lower())
    if not match:
        return None
    seconds = int(match.group(1)) * {"s": 1, "m": 60, "h": 3600, "d": 86400}[match.group(2)]
    return timedelta(seconds=seconds) if 0 < seconds <= 28 * 86400 else None


@mod_command("mute", "Timeout a member", moderate_members=True)
@app_commands.describe(member="Member to mute", duration="e.g. 30s, 10m, 2h, 7d (max 28d)", reason="Reason")
async def mute(ctx: commands.Context, member: discord.Member, duration: str = "10m", *, reason: str = "No reason given"):
    error = target_error(ctx, member)
    if not error and member.guild_permissions.administrator:
        error = "Discord does not allow administrators to be muted."
    length = parse_duration(duration)
    if not error and not length:
        error = "Invalid time. Use 30s, 10m, 2h or 7d (max 28d)."
    if error:
        return await ctx.send(st(error), ephemeral=True)
    await member.timeout(length, reason=f"{ctx.author}: {reason}"[:512])
    log_case(ctx.guild.id, member.id, ctx.author.id, "mute", reason)
    await ctx.send(st(ic(f"\U0001F507 Muted {member.mention} for {duration.lower()}. Reason: {reason[:1000]}")), allowed_mentions=NO_PINGS)


@mod_command("unmute", "Remove a member's timeout", moderate_members=True)
async def unmute(ctx: commands.Context, member: discord.Member):
    error = target_error(ctx, member)
    if not error and not member.is_timed_out():
        error = "That member is not muted."
    if error:
        return await ctx.send(st(error), ephemeral=True)
    await member.timeout(None, reason=f"Unmuted by {ctx.author}")
    log_case(ctx.guild.id, member.id, ctx.author.id, "unmute", "Unmuted")
    await ctx.send(st(ic(f"\U0001F50A Unmuted {member.mention}.")), allowed_mentions=NO_PINGS)


# ---------------- Promote / Demote ----------------
STAFF_PERMISSIONS = (
    "administrator", "manage_guild", "manage_roles", "manage_channels", "kick_members", "ban_members",
    "manage_messages", "manage_webhooks", "manage_nicknames", "manage_threads", "manage_expressions",
    "manage_events", "moderate_members", "mute_members", "deafen_members", "move_members",
    "view_audit_log", "mention_everyone",
)


# Used only when a server has not run maxpromote (an ID from another server is simply ignored).
TOP_RANK_ROLE_ID = 1572968552313520277


def rank_limit(guild: discord.Guild, key: str) -> Optional[discord.Role]:
    """This server's saved rank role: key is rank_top or rank_bottom."""
    saved = get_setting(guild.id, key) or {}
    role_id = saved.get("value") or (TOP_RANK_ROLE_ID if key == "rank_top" else 0)
    return guild.get_role(role_id)


def usable_rank(role: Optional[discord.Role]) -> bool:
    return bool(role) and not (role.is_default() or role.managed)  # any normal role, even staff or admin roles


def rank_ladder(guild: discord.Guild) -> Optional[list]:
    """Rank roles from the lowest up to the top rank. None if the saved limits cannot be used."""
    top = rank_limit(guild, "rank_top")
    if not usable_rank(top):
        return None
    bottom = rank_limit(guild, "rank_bottom")
    if bottom is not None and (not usable_rank(bottom) or bottom > top):
        return None
    if bottom is None:  # no start set: only ordinary roles
        between = [r for r in guild.roles if r < top and is_normal_role(r)]
    else:  # a start and an end were set: every real role between them is a step, staff roles included
        between = [r for r in guild.roles if bottom < r < top and not (r.is_default() or r.managed)]
    ends = [top] if bottom is None or bottom == top else [bottom, top]
    return sorted(between + ends)


def is_normal_role(role: discord.Role) -> bool:
    """Not @everyone, not bot/booster managed, and no staff powers beyond what @everyone has."""
    if role.is_default() or role.managed:
        return False
    if role.permissions.administrator:
        return False
    everyone = role.guild.default_role.permissions
    if any(getattr(role.permissions, p, False) and not getattr(everyone, p, False) for p in STAFF_PERMISSIONS):
        return False
    protected = [
        (get_setting(role.guild.id, "ticket") or {}).get("staff_role"),
        (get_setting(role.guild.id, "recruiter_role") or {}).get("value"),
    ]
    return role.id not in protected


def role_step(ladder: list, owned: list, up: bool):
    """ladder is lowest to highest. Returns (role to remove, role to add)."""
    mine = [i for i, role in enumerate(ladder) if role in owned]
    if not mine:
        return None, (ladder[0] if up and ladder else None)
    current = max(mine)
    if not up and len(mine) > 1:
        return ladder[current], None  # already has a lower role: just remove the higher one
    target = current + (1 if up else -1)
    new = ladder[target] if 0 <= target < len(ladder) else None
    if up and new is None:
        return None, None  # already at the top
    return ladder[current], new


def rank_stars(ladder: list, role: Optional[discord.Role]) -> str:
    """Rank shown as stars, for example ★★★☆☆. No role means zero stars."""
    total = min(len(ladder), 10)
    index = ladder.index(role) + 1 if role in ladder else 0
    filled = round(index * total / len(ladder)) if ladder else 0
    return "\u2605" * filled + "\u2606" * (total - filled)


async def send_role_log(ctx: commands.Context, member: discord.Member, word: str, change: str):
    cfg = get_setting(ctx.guild.id, "role_logs")
    channel = ctx.guild.get_channel(cfg["value"]) if cfg else None
    if not channel:
        return
    embed = card(title=f"Member {word.title()}d", color=EMBED_COLOR, timestamp=discord.utils.utcnow())
    embed.set_thumbnail(url=member.display_avatar.url)
    embed.add_field(name="Member", value=f"{member.mention} (`{member.id}`)", inline=False)
    embed.add_field(name="Role change", value=change, inline=False)
    embed.add_field(name="By", value=ctx.author.mention, inline=False)
    try:
        await channel.send(embed=embed, allowed_mentions=NO_PINGS)
    except discord.HTTPException:
        await ctx.send(st("Role changed, but I could not post the log. Check my permissions."), ephemeral=True)


@admin_command("rolelogs", "Set the promote and demote log channel")
@app_commands.describe(channel="Channel for role logs")
async def rolelogs(ctx: commands.Context, channel: discord.TextChannel):
    perms = channel.permissions_for(ctx.guild.me)
    if not (perms.view_channel and perms.send_messages and perms.embed_links):
        return await ctx.send(st("I need View Channel, Send Messages and Embed Links there."), ephemeral=True)
    set_setting(ctx.guild.id, "role_logs", {"value": channel.id})
    await ctx.send(st(f"Role logs will be sent to {channel.mention}."), ephemeral=True)


async def change_rank(ctx: commands.Context, member: discord.Member, up: bool):
    word = "promote" if up else "demote"
    error = target_error(ctx, member)
    if not error and member.bot:
        error = f"You cannot {word} a bot."
    if not error and not ctx.guild.me.guild_permissions.manage_roles:
        error = "I need the Manage Roles permission."
    if error:
        return await ctx.send(st(error), ephemeral=True)

    ladder = rank_ladder(ctx.guild)
    if ladder is None:
        return await ctx.send(st("The rank limits are not usable. An admin must set maxpromote @role, "
                                 "and maxdemote must not be above it."), ephemeral=True)
    top = ladder[-1]
    if up and top in member.roles:
        return await ctx.send(st("That member already has the highest rank."), ephemeral=True)
    if not any(r in member.roles for r in ladder):  # the member is outside the rank range
        if up and any(r > top and not (r.is_default() or r.managed) for r in member.roles):
            return await ctx.send(st("That member is already above the promote limit."), ephemeral=True)
        if not up:
            return await ctx.send(st("That member has no role inside the rank range to demote from."), ephemeral=True)
    old, new = role_step(ladder, member.roles, up)
    bottom = rank_limit(ctx.guild, "rank_bottom")
    if not up and bottom is not None and old == bottom and new is None and len([r for r in ladder if r in member.roles]) <= 1:
        return await ctx.send(st("That member already has the lowest rank allowed here."), ephemeral=True)
    if not old and not new:
        return await ctx.send(st(f"There is no role to {word} this member to."), ephemeral=True)
    for role in (old, new):
        if not role:
            continue
        if role >= ctx.guild.me.top_role:
            return await ctx.send(st(f"Move my role above **{role.name}** first."), ephemeral=True, allowed_mentions=NO_PINGS)
        if ctx.author != ctx.guild.owner and role >= ctx.author.top_role:
            return await ctx.send(st(f"**{role.name}** is not below your highest role."), ephemeral=True, allowed_mentions=NO_PINGS)

    # One edit, so the old and new roles change together
    roles = [r for r in member.roles if not r.is_default() and r != old]
    if new and new not in roles:
        roles.append(new)
    await member.edit(roles=roles, reason=f"{word.title()}d by {ctx.author}")
    change = (f"{old.mention if old else 'No role'} → {new.mention if new else 'No role'}\n"
              f"{rank_stars(ladder, old)} → {rank_stars(ladder, new)}")
    await ctx.send(st(ic(f"\u2705 {member.mention} {word}d: {change}")), allowed_mentions=NO_PINGS)
    await send_role_log(ctx, member, word, change)


async def set_rank_limit(ctx: commands.Context, role: Optional[discord.Role], key: str):
    top, bottom = rank_limit(ctx.guild, "rank_top"), rank_limit(ctx.guild, "rank_bottom")
    if role is None:  # show the current limits
        return await ctx.send(st(f"Highest rank (maxpromote): {top.mention if top else 'Not set'}\n"
                                 f"Lowest rank (maxdemote): {bottom.mention if bottom else 'No limit'}"),
                              ephemeral=True, allowed_mentions=NO_PINGS)
    if key == "rank_bottom" and role.is_default():
        set_setting(ctx.guild.id, key, {"value": 0})
        return await ctx.send(st("The demote limit was removed."), ephemeral=True)
    if not usable_rank(role):
        return await ctx.send(st("Choose any server role except @everyone and bot or booster roles."), ephemeral=True)
    if ctx.author != ctx.guild.owner and role >= ctx.author.top_role:
        return await ctx.send(st("Choose a role below your highest role."), ephemeral=True)
    if key == "rank_top" and bottom is not None and role < bottom:
        return await ctx.send(st("That role is below the maxdemote role. Change maxdemote first."), ephemeral=True)
    if key == "rank_bottom" and top is not None and role > top:
        return await ctx.send(st("That role is above the maxpromote role. Change maxpromote first."), ephemeral=True)
    set_setting(ctx.guild.id, key, {"value": role.id})
    text = (f"Members can now be promoted up to {role.mention} and no higher." if key == "rank_top"
            else f"Members can now be demoted down to {role.mention} and no lower.")
    if role >= ctx.guild.me.top_role:
        text += " Move my role above it so I can give it."
    await ctx.send(st(text), ephemeral=True, allowed_mentions=NO_PINGS)


@admin_command("maxpromote", "Set the highest role promote can give in this server")
@app_commands.describe(role="Highest rank role. Leave empty to see the current limits")
async def maxpromote(ctx: commands.Context, *, role: Optional[discord.Role] = None):
    await set_rank_limit(ctx, role, "rank_top")


@admin_command("maxdemote", "Set the lowest role demote can go to in this server")
@app_commands.describe(role="Lowest rank role. Pick @everyone to remove the limit")
async def maxdemote(ctx: commands.Context, *, role: Optional[discord.Role] = None):
    await set_rank_limit(ctx, role, "rank_bottom")


@mod_command("promote", "Move a member up one normal role", manage_roles=True)
async def promote(ctx: commands.Context, member: discord.Member):
    await change_rank(ctx, member, up=True)


@mod_command("demote", "Move a member down one normal role", manage_roles=True)
async def demote(ctx: commands.Context, member: discord.Member):
    await change_rank(ctx, member, up=False)


# ---------------- Antinuke (reads the audit log live, punishes anyone who attacks the server) ----------------
# Never punished: the main owner, bot owners, this bot, the server owner (Discord cannot punish them anyway) and
# whitelisted users for exactly the things the whitelist menu allowed them.
ANTINUKE_PERMS = (  # key, menu label, menu description, short name for the list
    ("bot_add", "Add bots", "Invite a bot to the server", "Bots"),
    ("channel", "Manage channels", "Create, edit or delete channels", "Channels"),
    ("role", "Create or delete roles", "Make a new role or delete a role", "Roles"),
    ("role_perms", "Change role permissions", "Edit the permissions of a role", "Role perms"),
    ("role_give", "Give roles", "Give a dangerous role to a member", "Give roles"),
    ("member", "Ban, kick or prune members", "Ban, unban, kick or prune members", "Ban/kick"),
    ("webhook", "Create webhooks", "Make a new webhook", "Webhooks"),
    ("server", "Edit the server", "Rename the server or delete emojis and stickers", "Server"),
)
ANTINUKE_PERM_KEYS = tuple(p[0] for p in ANTINUKE_PERMS)
# protection key: (menu label, menu description, whitelist permission that allows it)
ANTINUKE_PROTECTIONS = {
    "bot_add": ("Anti bot add", "The bot AND the person who added it are banned", "bot_add"),
    "channel_create": ("Anti channel create", "New channels made by others are deleted", "channel"),
    "channel_delete": ("Anti channel delete", "Deleted channels are restored", "channel"),
    "channel_update": ("Anti channel edit", "Name, topic and permission changes are undone", "channel"),
    "role_create": ("Anti role create", "New roles made by others are deleted", "role"),
    "role_delete": ("Anti role delete", "Deleted roles are restored", "role"),
    "role_perms": ("Anti role permission change", "Permission changes on a role are undone", "role_perms"),
    "role_give": ("Anti dangerous role give", "Admin-like roles given by others are taken back", "role_give"),
    "member_ban": ("Anti ban", "Bans made by others are undone", "member"),
    "member_unban": ("Anti unban", "Unbans made by others are undone", "member"),
    "member_kick": ("Anti kick", "Kicks made by others are punished", "member"),
    "prune": ("Anti member prune", "Mass removal of inactive members", "member"),
    "webhook": ("Anti webhook create", "New webhooks made by others are deleted", "webhook"),
    "server_edit": ("Anti server edit", "Server name changes are undone", "server"),
    "emoji_delete": ("Anti emoji and sticker delete", "Deleting emojis or stickers is punished", "server"),
}
ANTINUKE_PUNISHMENTS = {"ban": ("Ban", "Ban the attacker for good"), "kick": ("Kick", "Kick the attacker out"),
                        "softban": ("Soft ban", "Ban and unban at once, deleting their last day of messages")}
ANTINUKE_RISKY = ("administrator", "manage_guild", "manage_roles", "manage_channels", "ban_members", "kick_members", "manage_webhooks")
_antinuke_recent: dict = {}  # (guild, user) -> when they were last punished, so a burst of actions is punished once
_nuke = {"channel": {}, "role": {}, "channel_edit": {}}  # things remembered for a few seconds so they can be restored


def nuke_remember(store: dict, key: int, value):
    store[key] = (time.monotonic(), value)
    while len(store) > 200:
        store.pop(next(iter(store)))


async def antinuke_wait(store: dict, key: int, max_age: float = 20.0, tries: int = 12):
    """The remembered value for key (it may arrive a moment after the audit log entry)."""
    for _ in range(tries):
        found = store.get(key)
        if found and time.monotonic() - found[0] <= max_age:
            return found[1]
        await asyncio.sleep(0.5)
    return None


def antinuke_config(guild_id: int) -> dict:
    return get_setting(guild_id, "antinuke") or {}


def antinuke_on(guild: discord.Guild) -> bool:
    return bool(antinuke_config(guild.id).get("enabled"))


def antinuke_active(guild_id: int) -> set:
    """The protections that are switched on (all of them until the panel was used)."""
    chosen = antinuke_config(guild_id).get("protections")
    if chosen is None:
        return set(ANTINUKE_PROTECTIONS)
    return {k for k in chosen if k in ANTINUKE_PROTECTIONS}


def antinuke_mode(guild_id: int) -> str:
    mode = antinuke_config(guild_id).get("punishment", "ban")
    return mode if mode in ANTINUKE_PUNISHMENTS else "ban"


def antinuke_perms(guild_id: int, user_id: int) -> Optional[set]:
    """None if the user is not on the whitelist, else the set of things they may do."""
    rows = run_sql("SELECT perms FROM antinuke_whitelist WHERE guild_id=? AND user_id=?", guild_id, user_id)
    if not rows:
        return None
    if rows[0][0] is None:  # whitelisted before the permission menu existed: everything stays allowed
        return set(ANTINUKE_PERM_KEYS)
    return {p for p in rows[0][0].split(",") if p in ANTINUKE_PERM_KEYS}


def antinuke_listed(guild_id: int, user_id: int) -> bool:
    return antinuke_perms(guild_id, user_id) is not None


def antinuke_trusted(guild: discord.Guild, user_id: int, perm: str) -> bool:
    """Main owner, bot owners, this bot and the server owner may do anything. A whitelisted user may do what the menu allowed."""
    if user_id == guild.owner_id or (bot.user is not None and user_id == bot.user.id) or is_bot_owner(user_id):
        return True
    perms = antinuke_perms(guild.id, user_id)
    return perms is not None and perm in perms


async def antinuke_log(guild: discord.Guild, text: str):
    channel = guild.get_channel(antinuke_config(guild.id).get("log") or 0)
    if channel:
        try:
            await channel.send(embed=simple_card("Antinuke", text, "security"), allowed_mentions=NO_PINGS)
        except discord.HTTPException:
            pass


async def antinuke_punish(guild: discord.Guild, user_id: int, mode: str, reason: str) -> str:
    """Ban, kick or soft ban the user. If that is not possible, take away every role I can."""
    reason = f"Antinuke: {reason}"[:500]
    try:
        if mode == "kick":
            await guild.kick(discord.Object(id=user_id), reason=reason)
            return "Kicked"
        if not ban_protected(guild.id, user_id):  # users on the ban whitelist are never banned
            await guild.ban(discord.Object(id=user_id), reason=reason, delete_message_seconds=86400 if mode == "softban" else 0)
            if mode == "softban":
                await guild.unban(discord.Object(id=user_id), reason="Antinuke: soft ban finished")
                return "Soft banned"
            return "Banned"
    except discord.HTTPException as error:
        print(f"Antinuke {mode} failed for {user_id}: {error}")
    member = guild.get_member(user_id)
    if member:
        keep = [r for r in member.roles if r.is_default() or r.managed or r >= guild.me.top_role]
        try:
            await member.edit(roles=keep, reason=reason)
            return "Could not punish, so all their roles were removed"
        except discord.HTTPException as error:
            print(f"Antinuke role strip failed for {user_id}: {error}")
    return "Could not punish. Move my role to the very top and give me Ban Members"


async def antinuke_act(guild: discord.Guild, user_id: int, label: str, perm: str, undo=None, force_ban: bool = False):
    """Punishes the user unless they are trusted for this kind of action, then undoes the damage when possible."""
    if antinuke_trusted(guild, user_id, perm):
        return
    key, now = (guild.id, user_id), time.monotonic()
    last = _antinuke_recent.get(key)
    repeat = last is not None and now - last < 15  # already punished a moment ago: only undo this one
    _antinuke_recent[key] = now
    if len(_antinuke_recent) > 300:
        for old in [k for k, v in _antinuke_recent.items() if now - v > 60]:
            _antinuke_recent.pop(old, None)
    mode = "ban" if force_ban else antinuke_mode(guild.id)
    result = "Already punished a moment ago" if repeat else await antinuke_punish(guild, user_id, mode, label)
    arrow, fixed = e("arr_right", "•"), ""
    if undo is not None:
        try:
            await undo()
            fixed = f"\n{arrow} Undone: yes"
        except Exception as error:
            print(f"Antinuke undo failed ({label}): {error!r}")
            fixed = f"\n{arrow} Undone: no"
    if not repeat:
        await antinuke_log(guild, f"{label}\n{arrow} By: <@{user_id}> (`{user_id}`)\n{arrow} Result: {result}{fixed}")


@bot.listen("on_guild_channel_delete")
async def antinuke_remember_channel_delete(channel):
    nuke_remember(_nuke["channel"], channel.id, channel)


@bot.listen("on_guild_role_delete")
async def antinuke_remember_role_delete(role: discord.Role):
    nuke_remember(_nuke["role"], role.id, role)


@bot.listen("on_guild_channel_update")
async def antinuke_remember_channel_edit(before, after):
    """What a channel looked like before an edit (moving a channel up or down is ignored)."""
    back = {}
    if before.name != after.name:
        back["name"] = before.name
    if before.category != after.category:
        back["category"] = before.category
    if before.overwrites != after.overwrites:
        back["overwrites"] = before.overwrites
    for attr in ("topic", "nsfw", "slowmode_delay", "bitrate", "user_limit", "rtc_region"):
        if hasattr(before, attr) and getattr(before, attr) != getattr(after, attr):
            back[attr] = getattr(before, attr)
    if back:
        nuke_remember(_nuke["channel_edit"], after.id, back)


@bot.listen("on_audit_log_entry_create")
async def antinuke_entry_handler(entry: discord.AuditLogEntry):
    """Every audit log entry arrives here the moment it happens, with the real person who did it."""
    guild, uid = entry.guild, entry.user_id
    if guild is None or uid is None or not antinuke_on(guild):
        return
    A = discord.AuditLogAction
    action = entry.action
    target_id = getattr(entry.target, "id", None)  # AuditLogEntry has no target_id; target can be an Object or None
    active = antinuke_active(guild.id)
    try:
        if action is A.bot_add:
            if "bot_add" not in active or target_id == bot.user.id or antinuke_listed(guild.id, target_id) \
                    or antinuke_trusted(guild, uid, "bot_add"):
                return
            result = await antinuke_punish(guild, target_id, "ban", "Bot was not whitelisted")
            adder = await antinuke_punish(guild, uid, "ban", "Added a bot without permission")
            arrow = e("arr_right", "•")
            return await antinuke_log(guild, f"Bot added: <@{target_id}> (`{target_id}`)\n{arrow} Bot: {result}\n"
                                             f"{arrow} Added by: <@{uid}> (`{uid}`)\n{arrow} Adder: {adder}")

        if action is A.channel_create and "channel_create" in active:
            async def undo():
                channel = guild.get_channel(target_id)
                if channel:
                    await channel.delete(reason="Antinuke: undo create")
            await antinuke_act(guild, uid, "Channel created", "channel", undo)

        elif action is A.channel_delete and "channel_delete" in active:
            async def undo():
                channel = await antinuke_wait(_nuke["channel"], target_id)
                if channel is None:
                    raise ValueError("deleted channel was not remembered")
                await channel.clone(reason="Antinuke: restore deleted channel")
            await antinuke_act(guild, uid, "Channel deleted", "channel", undo)

        elif action in (A.channel_update, A.overwrite_create, A.overwrite_update, A.overwrite_delete) and "channel_update" in active:
            async def undo():
                back = await antinuke_wait(_nuke["channel_edit"], target_id, max_age=15)
                channel = guild.get_channel(target_id)
                if not back or channel is None:
                    raise ValueError("old channel settings were not remembered")
                _nuke["channel_edit"].pop(target_id, None)
                await channel.edit(reason="Antinuke: undo channel change", **back)
            await antinuke_act(guild, uid, "Channel edited", "channel", undo)

        elif action is A.role_create and "role_create" in active:
            role = guild.get_role(target_id)
            if role is not None and role.managed:  # a bot's own role is handled by the bot add check
                return
            async def undo():
                found = guild.get_role(target_id)
                if found:
                    await found.delete(reason="Antinuke: undo create")
            await antinuke_act(guild, uid, "Role created", "role", undo)

        elif action is A.role_delete and "role_delete" in active:
            async def undo():
                role = await antinuke_wait(_nuke["role"], target_id)
                if role is None:
                    raise ValueError("deleted role was not remembered")
                if role.managed:
                    return
                await guild.create_role(name=role.name, permissions=role.permissions, colour=role.colour, hoist=role.hoist,
                                        mentionable=role.mentionable, reason="Antinuke: restore deleted role")
            await antinuke_act(guild, uid, "Role deleted", "role", undo)

        elif action is A.role_update and "role_perms" in active and hasattr(entry.after, "permissions"):
            old = getattr(entry.before, "permissions", None)
            async def undo():
                role = guild.get_role(target_id)
                if role is None or old is None:
                    raise ValueError("role or old permissions missing")
                await role.edit(permissions=old, reason="Antinuke: undo permission change")
            await antinuke_act(guild, uid, "Role permissions changed", "role_perms", undo)

        elif action is A.member_role_update and "role_give" in active:
            added = [guild.get_role(r.id) for r in (getattr(entry.after, "roles", None) or [])]
            risky = [r for r in added if r and not r.managed and not r.is_default()
                     and any(getattr(r.permissions, p) for p in ANTINUKE_RISKY)]
            if not risky:
                return
            async def undo():
                member = guild.get_member(target_id)
                if member is None:
                    raise ValueError("member not found")
                await member.remove_roles(*risky, reason="Antinuke: dangerous role given without permission")
            await antinuke_act(guild, uid, "Dangerous role given: " + ", ".join(r.mention for r in risky), "role_give", undo)

        elif action is A.ban and "member_ban" in active:
            await antinuke_act(guild, uid, "Member banned", "member",
                               lambda: guild.unban(discord.Object(id=target_id), reason="Antinuke: undo ban"))

        elif action is A.unban and "member_unban" in active:
            await antinuke_act(guild, uid, "Member unbanned", "member",
                               lambda: guild.ban(discord.Object(id=target_id), reason="Antinuke: undo unban", delete_message_seconds=0))

        elif action is A.kick and "member_kick" in active:
            await antinuke_act(guild, uid, "Member kicked", "member")

        elif action is A.member_prune and "prune" in active:
            await antinuke_act(guild, uid, "Members pruned", "member")

        elif action is A.webhook_create and "webhook" in active:
            async def undo():
                webhook = await bot.fetch_webhook(target_id)
                await webhook.delete(reason="Antinuke: undo webhook")
            await antinuke_act(guild, uid, "Webhook created", "webhook", undo)

        elif action is A.guild_update and "server_edit" in active:
            old_name = getattr(entry.before, "name", None)
            undo = (lambda: guild.edit(name=old_name, reason="Antinuke: undo rename")) if old_name else None
            await antinuke_act(guild, uid, "Server edited", "server", undo)

        elif action in (A.emoji_delete, A.sticker_delete) and "emoji_delete" in active:
            await antinuke_act(guild, uid, "Emoji or sticker deleted", "server")
    except Exception:
        traceback.print_exc()


async def antinuke_denied(ctx: commands.Context) -> bool:
    """Only the server owner or a bot owner may change antinuke."""
    if ctx.guild and (ctx.author.id == ctx.guild.owner_id or is_bot_owner(ctx.author.id)):
        return False
    await ctx.send(st("Only the server owner or a bot owner can use antinuke."), ephemeral=True)
    return True


def antinuke_perm_text(perms: set) -> str:
    if set(ANTINUKE_PERM_KEYS) <= perms:
        return "Everything"
    return ", ".join(short for key, _, _, short in ANTINUKE_PERMS if key in perms) or "Nothing"


class AntinukeWhitelistView(IconView):
    """The menu for choosing what a whitelisted user or bot is allowed to do."""

    def __init__(self, owner_id: int, guild_id: int, user: discord.abc.User, selected: set):
        super().__init__(timeout=300)
        self.owner_id, self.guild_id, self.user = owner_id, guild_id, user
        self.selected = set(selected)
        self.build()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(st("This menu belongs to someone else."), ephemeral=True)
            return False
        return True

    def build(self):
        self.clear_items()
        select = discord.ui.Select(placeholder="Choose what this user may do", min_values=1, max_values=len(ANTINUKE_PERMS), row=0,
                                   options=[discord.SelectOption(label=label, value=key, description=desc, default=key in self.selected)
                                            for key, label, desc, _ in ANTINUKE_PERMS])

        async def pick(interaction: discord.Interaction):
            self.selected = set(select.values)
            self.build()
            await interaction.response.edit_message(embed=self.embed(), view=self)
        select.callback = pick
        self.add_item(select)
        for label, style, handler in (("Save", discord.ButtonStyle.success, self.save),
                                      ("Allow everything", discord.ButtonStyle.secondary, self.everything),
                                      ("Cancel", discord.ButtonStyle.danger, self.cancel)):
            button = discord.ui.Button(label=label, style=style, row=1)
            button.callback = handler
            self.add_item(button)

    def embed(self) -> discord.Embed:
        lines = [f"{e('Enabled' if key in self.selected else 'disabled')} **{label}** - {desc}" for key, label, desc, _ in ANTINUKE_PERMS]
        text = (f"{self.user.mention}\nPick what they are allowed to do, then press Save. "
                "Anything not picked is still punished like it would be for anyone else.\n\n" + "\n".join(lines))
        return simple_card("Antinuke Whitelist", text, "security")

    async def save(self, interaction: discord.Interaction):
        if not self.selected:
            return await say(interaction, "Pick at least one permission.")
        run_sql("INSERT OR REPLACE INTO antinuke_whitelist (guild_id, user_id, perms) VALUES (?, ?, ?)",
                self.guild_id, self.user.id, ",".join(k for k in ANTINUKE_PERM_KEYS if k in self.selected))
        self.stop()
        await interaction.response.edit_message(embed=simple_card(
            "Antinuke Whitelist", f"{self.user.mention} {e('arr_chev', '»')} **{antinuke_perm_text(self.selected)}**", "security"), view=None)

    async def everything(self, interaction: discord.Interaction):
        self.selected = set(ANTINUKE_PERM_KEYS)
        self.build()
        await interaction.response.edit_message(embed=self.embed(), view=self)

    async def cancel(self, interaction: discord.Interaction):
        self.stop()
        await interaction.response.edit_message(embed=simple_card("Antinuke Whitelist", "Nothing was changed.", "security"), view=None)


def antinuke_missing(guild: discord.Guild, mode: str) -> list:
    me = guild.me.guild_permissions
    needs = [("Ban Members", me.ban_members), ("View Audit Log", me.view_audit_log), ("Manage Channels", me.manage_channels),
             ("Manage Roles", me.manage_roles), ("Manage Server", me.manage_guild), ("Manage Webhooks", me.manage_webhooks)]
    if mode == "kick":
        needs.append(("Kick Members", me.kick_members))
    missing = [name for name, ok in needs if not ok]
    if any(r.position > guild.me.top_role.position and not r.managed for r in guild.roles):
        missing.append("My role must be the highest role in the server (drag it to the top)")
    return missing


class AntinukePanel(IconView):
    """The antinuke panel: pick the protections, pick the punishment, press Save."""

    def __init__(self, owner_id: int, guild: discord.Guild):
        super().__init__(timeout=900)
        self.owner_id, self.guild = owner_id, guild
        self.selected = antinuke_active(guild.id)
        self.mode = antinuke_mode(guild.id)
        self.build()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.owner_id and (interaction.user.id == self.guild.owner_id or is_bot_owner(interaction.user.id)):
            return True
        await interaction.response.send_message(st("Only the server owner or a bot owner can use this panel."), ephemeral=True)
        return False

    def build(self):
        self.clear_items()
        protections = discord.ui.Select(
            placeholder="1. Choose the protections that are on", row=0, min_values=1, max_values=len(ANTINUKE_PROTECTIONS),
            options=[discord.SelectOption(label=label, value=key, description=desc[:100], default=key in self.selected)
                     for key, (label, desc, _) in ANTINUKE_PROTECTIONS.items()])

        async def pick_protections(interaction: discord.Interaction):
            self.selected = set(protections.values)
            self.build()
            await interaction.response.edit_message(embed=self.embed(), view=self)
        protections.callback = pick_protections
        self.add_item(protections)

        punishment = discord.ui.Select(
            placeholder="2. What happens to the attacker?", row=1,
            options=[discord.SelectOption(label=label, value=key, description=desc, default=key == self.mode)
                     for key, (label, desc) in ANTINUKE_PUNISHMENTS.items()])

        async def pick_punishment(interaction: discord.Interaction):
            self.mode = punishment.values[0]
            self.build()
            await interaction.response.edit_message(embed=self.embed(), view=self)
        punishment.callback = pick_punishment
        self.add_item(punishment)

        for label, style, handler in (("Save", discord.ButtonStyle.success, self.save),
                                      ("Select All", discord.ButtonStyle.secondary, self.everything),
                                      ("Turn Off", discord.ButtonStyle.danger, self.turn_off)):
            button = discord.ui.Button(label=label, style=style, row=2)
            button.callback = handler
            self.add_item(button)

    def embed(self) -> discord.Embed:
        cfg = antinuke_config(self.guild.id)
        lines = [f"{e('Enabled' if key in self.selected else 'disabled')} **{label}**"
                 for key, (label, _, _) in ANTINUKE_PROTECTIONS.items()]
        missing = antinuke_missing(self.guild, self.mode)
        text = (f"**Status:** {'ON' if cfg.get('enabled') else 'OFF'}\n"
                f"**Punishment:** {ANTINUKE_PUNISHMENTS[self.mode][0]}\n"
                "**Bots:** a bot that is added is banned together with the person who added it.\n"
                "**Never punished:** the main owner and bot owners.\n\n" + "\n".join(lines)
                + "\n\nPick protections and a punishment, then press **Save**."
                + (f"\n\n**I am missing:** {', '.join(missing)}" if missing else ""))
        return simple_card("Antinuke Panel", text, "security")

    def store(self, enabled: bool):
        cfg = antinuke_config(self.guild.id)
        cfg.update(enabled=enabled, punishment=self.mode, protections=[k for k in ANTINUKE_PROTECTIONS if k in self.selected])
        set_setting(self.guild.id, "antinuke", cfg)

    async def save(self, interaction: discord.Interaction):
        self.store(True)
        await interaction.response.edit_message(embed=self.embed(), view=self)

    async def everything(self, interaction: discord.Interaction):
        self.selected = set(ANTINUKE_PROTECTIONS)
        self.build()
        await interaction.response.edit_message(embed=self.embed(), view=self)

    async def turn_off(self, interaction: discord.Interaction):
        self.store(False)
        await interaction.response.edit_message(embed=self.embed(), view=self)


async def open_antinuke_panel(ctx: commands.Context, turn_on: bool):
    view = AntinukePanel(ctx.author.id, ctx.guild)
    if turn_on:
        view.store(True)
    await ctx.send(embed=view.embed(), view=view, ephemeral=True, allowed_mentions=NO_PINGS)


@bot.hybrid_group(name="antinuke", fallback="status", description="Ban anyone who attacks the server",
                  invoke_without_command=True)
@app_commands.guild_only()
@commands.guild_only()
async def antinuke_group(ctx: commands.Context):
    if await antinuke_denied(ctx):
        return
    cfg = antinuke_config(ctx.guild.id)
    mode = antinuke_mode(ctx.guild.id)
    active = antinuke_active(ctx.guild.id)
    missing = antinuke_missing(ctx.guild, mode)
    count = run_sql("SELECT COUNT(*) FROM antinuke_whitelist WHERE guild_id=?", ctx.guild.id)[0][0]
    channel = ctx.guild.get_channel(cfg.get("log") or 0)
    text = (f"**Antinuke:** {'ON' if cfg.get('enabled') else 'OFF'}\n"
            f"**Punishment:** {ANTINUKE_PUNISHMENTS[mode][0]}\n"
            f"**Log channel:** {channel.mention if channel else 'Not set'}\n"
            f"**Whitelisted users and bots:** {count}\n"
            f"**Watching ({len(active)}):**\n" + "\n".join(f"{e('arr_right', '•')} {ANTINUKE_PROTECTIONS[k][0]}" for k in ANTINUKE_PROTECTIONS if k in active)
            + (f"\n**I am missing:** {', '.join(missing)}" if missing else "")
            + f"\n\nUse `{ctx.clean_prefix}antinuke enable` to open the panel.")
    await ctx.send(embed=simple_card("Antinuke", text, "security"), ephemeral=True, allowed_mentions=NO_PINGS)


@antinuke_group.command(name="enable", description="Turn antinuke on and open the protection panel")
@commands.guild_only()
async def antinuke_enable(ctx: commands.Context):
    if await antinuke_denied(ctx):
        return
    await open_antinuke_panel(ctx, True)


@antinuke_group.command(name="panel", description="Open the antinuke protection panel")
@commands.guild_only()
async def antinuke_panel_command(ctx: commands.Context):
    if await antinuke_denied(ctx):
        return
    await open_antinuke_panel(ctx, False)


@antinuke_group.command(name="disable", description="Turn antinuke off")
@commands.guild_only()
async def antinuke_disable(ctx: commands.Context):
    if await antinuke_denied(ctx):
        return
    cfg = antinuke_config(ctx.guild.id)
    cfg["enabled"] = False
    set_setting(ctx.guild.id, "antinuke", cfg)
    await ctx.send(st("Antinuke is OFF."), ephemeral=True)


@antinuke_group.command(name="logs", description="Set the antinuke log channel")
@app_commands.describe(channel="Channel for antinuke reports")
@commands.guild_only()
async def antinuke_logs(ctx: commands.Context, channel: discord.TextChannel):
    if await antinuke_denied(ctx):
        return
    cfg = antinuke_config(ctx.guild.id)
    cfg["log"] = channel.id
    set_setting(ctx.guild.id, "antinuke", cfg)
    await ctx.send(st(f"Antinuke reports will be sent to {channel.mention}."), ephemeral=True)


@antinuke_group.group(name="whitelist", fallback="list", description="Users and bots with their antinuke permissions",
                      invoke_without_command=True)
@commands.guild_only()
async def antinukewhitelist_group(ctx: commands.Context):
    if await antinuke_denied(ctx):
        return
    rows = run_sql("SELECT user_id, perms FROM antinuke_whitelist WHERE guild_id=? ORDER BY user_id", ctx.guild.id)
    lines, size = [], 0
    for user_id, raw in rows:
        perms = set(ANTINUKE_PERM_KEYS) if raw is None else set(raw.split(","))
        line = f"{e('arr_right', '•')} <@{user_id}> {e('arr_chev', '»')} {antinuke_perm_text(perms)}"
        if size + len(line) > 3800:
            lines.append("...")
            break
        lines.append(line)
        size += len(line) + 1
    await ctx.send(embed=simple_card("Antinuke Whitelist", "\n".join(lines) or "Nobody is on the whitelist.", "security"),
                   ephemeral=True, allowed_mentions=NO_PINGS)


@antinukewhitelist_group.command(name="add", description="Choose what a user or bot is allowed to do (menu)")
@app_commands.describe(user="User or bot to whitelist, or one already listed to change what they may do")
@commands.guild_only()
async def antinukewhitelist_add(ctx: commands.Context, user: discord.User):
    if await antinuke_denied(ctx):
        return
    current = antinuke_perms(ctx.guild.id, user.id)
    if current is None and run_sql("SELECT COUNT(*) FROM antinuke_whitelist WHERE guild_id=?", ctx.guild.id)[0][0] >= 50:
        return await ctx.send(st("The antinuke whitelist is full (50 users)."), ephemeral=True)
    view = AntinukeWhitelistView(ctx.author.id, ctx.guild.id, user, current or set())
    await ctx.send(embed=view.embed(), view=view, ephemeral=True, allowed_mentions=NO_PINGS)


@antinukewhitelist_group.command(name="remove", description="Punish this user again if they attack the server")
@app_commands.describe(user="User or bot to take off the whitelist")
@commands.guild_only()
async def antinukewhitelist_remove(ctx: commands.Context, user: discord.User):
    if await antinuke_denied(ctx):
        return
    if not antinuke_listed(ctx.guild.id, user.id):
        return await ctx.send(st("That user is not on the antinuke whitelist."), ephemeral=True)
    run_sql("DELETE FROM antinuke_whitelist WHERE guild_id=? AND user_id=?", ctx.guild.id, user.id)
    await ctx.send(st(f"{user.mention} was removed from the antinuke whitelist."), ephemeral=True, allowed_mentions=NO_PINGS)


# ---------------- Purge ----------------
@mod_command("purge", "Delete recent messages", manage_messages=True)
@commands.bot_has_permissions(manage_messages=True, read_message_history=True)
@app_commands.describe(amount="Number of messages, 1 to 100")
async def purge(ctx: commands.Context, amount: int):
    if not 1 <= amount <= 100:
        return await ctx.send(st("Choose a number from 1 to 100."), ephemeral=True)
    if not ctx.channel.permissions_for(ctx.author).manage_messages:
        return await ctx.send(st("You cannot manage messages in this channel."), ephemeral=True)
    if ctx.interaction:
        await ctx.defer(ephemeral=True)
        deleted = await ctx.channel.purge(limit=amount, reason=f"Purge by {ctx.author}")
        await ctx.send(st(ic(f"\U0001F9F9 Deleted {len(deleted)} messages.")), ephemeral=True)
    else:
        deleted = await ctx.channel.purge(limit=amount, before=ctx.message, reason=f"Purge by {ctx.author}")
        try:
            await ctx.message.delete()
        except discord.NotFound:
            pass
        await ctx.send(st(ic(f"\U0001F9F9 Deleted {len(deleted)} messages.")), delete_after=5)


# ---------------- Info ----------------
@bot.hybrid_command(name="mc", description="Show the member count")
@commands.guild_only()
@app_commands.guild_only()
async def mc(ctx: commands.Context):
    bots = sum(m.bot for m in ctx.guild.members)
    total = ctx.guild.member_count or len(ctx.guild.members)
    embed = card(title="Member Count",
        description=ic(f"\U0001F465 **Total:** {total}\n\U0001F464 **Members:** {total - bots}\n\U0001F916 **Bots:** {bots}"),
        color=EMBED_COLOR)
    await ctx.send(embed=embed)


@bot.hybrid_command(name="userinfo", aliases=["ui"], description="Show user information")
@commands.guild_only()
@app_commands.guild_only()
async def userinfo(ctx: commands.Context, member: Optional[discord.Member] = None):
    member = member or ctx.author

    def when(date):
        if not date:
            return "Unknown"
        return f"{discord.utils.format_dt(date, 'D')} ({discord.utils.format_dt(date, 'R')})"

    roles = [r.mention for r in reversed(member.roles) if not r.is_default()]
    role_text = " ".join(roles[:30]) or "None"
    if len(roles) > 30:
        role_text += f" +{len(roles) - 30} more"
    embed = card(title="User Info", color=EMBED_COLOR)
    embed.set_thumbnail(url=member.display_avatar.url)
    embed.add_field(name="User", value=f"{member.mention}\n{discord.utils.escape_markdown(str(member))}", inline=False)
    embed.add_field(name="ID", value=f"`{member.id}`", inline=False)
    embed.add_field(name="Nickname", value=discord.utils.escape_markdown(member.nick) if member.nick else "None", inline=False)
    embed.add_field(name="Account created", value=when(member.created_at), inline=False)
    embed.add_field(name="Joined server", value=when(member.joined_at), inline=False)
    embed.add_field(name=f"Roles ({len(roles)})", value=role_text[:1024], inline=False)
    embed.add_field(name="Bot", value="Yes" if member.bot else "No", inline=False)
    await ctx.send(embed=embed, allowed_mentions=NO_PINGS)


@bot.hybrid_command(name="avatar", aliases=["av"], description="Show a user's avatar")
async def avatar(ctx: commands.Context, user: Optional[discord.User] = None):
    user = user or ctx.author
    if ctx.guild:
        user = ctx.guild.get_member(user.id) or user
    url = user.display_avatar.with_size(1024).url
    embed = card(title=f"{user.display_name}'s avatar"[:256], icon="profile", description=f"[Open image]({url})", color=EMBED_COLOR)
    embed.set_image(url=url)
    await ctx.send(embed=embed)


@bot.hybrid_command(name="servericon", description="Show the server icon")
@commands.guild_only()
@app_commands.guild_only()
async def servericon(ctx: commands.Context):
    if not ctx.guild.icon:
        return await ctx.send(st("This server has no icon."), ephemeral=True)
    url = ctx.guild.icon.with_size(1024).url
    embed = card(title=f"{ctx.guild.name} icon"[:256], icon="global", description=f"[Open image]({url})", color=EMBED_COLOR)
    embed.set_image(url=url)
    await ctx.send(embed=embed)


# ---------------- Extra database tables ----------------
db.execute("CREATE TABLE IF NOT EXISTS warnings (id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER, user_id INTEGER, mod_id INTEGER, reason TEXT)")
db.execute("CREATE TABLE IF NOT EXISTS ticket_blacklist (guild_id INTEGER, user_id INTEGER, PRIMARY KEY (guild_id, user_id))")
db.execute("CREATE TABLE IF NOT EXISTS ticket_claims (channel_id INTEGER PRIMARY KEY, staff_id INTEGER)")
db.execute("CREATE TABLE IF NOT EXISTS mod_cases (id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER, user_id INTEGER, mod_id INTEGER, action TEXT, reason TEXT, ts INTEGER)")
db.execute("CREATE TABLE IF NOT EXISTS tempbans (guild_id INTEGER, user_id INTEGER, due INTEGER, PRIMARY KEY (guild_id, user_id))")
db.execute("CREATE TABLE IF NOT EXISTS bot_owners (user_id INTEGER PRIMARY KEY)")
db.execute("CREATE TABLE IF NOT EXISTS ban_whitelist (guild_id INTEGER, user_id INTEGER, PRIMARY KEY (guild_id, user_id))")
db.execute("CREATE TABLE IF NOT EXISTS dmall_whitelist (guild_id INTEGER, user_id INTEGER, PRIMARY KEY (guild_id, user_id))")
db.execute("CREATE TABLE IF NOT EXISTS antinuke_whitelist (guild_id INTEGER, user_id INTEGER, PRIMARY KEY (guild_id, user_id))")
try:  # what each whitelisted user may do (NULL = everything, for rows from before the menu)
    db.execute("ALTER TABLE antinuke_whitelist ADD COLUMN perms TEXT")
except sqlite3.OperationalError:
    pass
db.commit()

BOT_OWNER_ID = 1546547605742293118  # main bot owner
MAIN_OWNER_IDS = (1546547605742293118,)  # main owner: only this ID can add or remove other owners


def is_bot_owner(user_id: int) -> bool:
    """True for the main owner and for owners added with !botowner add."""
    return user_id in MAIN_OWNER_IDS or bool(run_sql("SELECT 1 FROM bot_owners WHERE user_id=?", user_id))


HOT_TABLES = ("afk", "stickies", "triggers")  # read on almost every message
read_cache = {}  # (query, args) -> rows


def run_sql(query: str, *args) -> list:
    key = (query, args)
    rows = read_cache.get(key)
    if rows is not None:
        return list(rows)
    rows = db.execute(query, args).fetchall()
    if db.in_transaction:  # only writes need saving; reads skip the extra work
        db.commit()
    if query.startswith("SELECT") and any(f"FROM {table} " in query for table in HOT_TABLES):
        if len(read_cache) >= 5000:
            read_cache.clear()
        read_cache[key] = tuple(rows)
    return rows


def watch_hot_tables():
    """Empties the cache whenever one of those tables changes, however it was changed."""
    db.create_function("forget_reads", 0, read_cache.clear)
    for table in HOT_TABLES:
        for action in ("INSERT", "UPDATE", "DELETE"):
            db.execute(f"CREATE TEMP TRIGGER IF NOT EXISTS watch_{table}_{action} AFTER {action} ON {table} "
                       "BEGIN SELECT forget_reads(); END")


# ---------------- Moderation actions (used by commands and the panel) ----------------
WHITELISTED_TEXT = "That user is on the ban whitelist, so I will not ban them."


def ban_protected(guild_id: int, user_id: int) -> bool:
    return bool(run_sql("SELECT 1 FROM ban_whitelist WHERE guild_id=? AND user_id=?", guild_id, user_id))


ACTION_PERMS = {
    "warn": "moderate_members", "warnings": "moderate_members", "clearwarns": "moderate_members",
    "mute": "moderate_members", "unmute": "moderate_members", "kick": "kick_members", "ban": "ban_members",
}


def log_case(guild_id: int, user_id: int, mod_id: int, action: str, reason: str) -> int:
    cursor = db.execute("INSERT INTO mod_cases (guild_id, user_id, mod_id, action, reason, ts) VALUES (?, ?, ?, ?, ?, ?)",
                        (guild_id, user_id, mod_id, action, reason[:500], int(time.time())))
    db.commit()
    return cursor.lastrowid


async def mod_action(guild: discord.Guild, actor: discord.Member, user, action: str,
                     reason: str = "No reason given", duration: str = "10m") -> tuple:
    """Runs the action, then records a case and posts it to the mod log channel."""
    ok, text = await _mod_action(guild, actor, user, action, reason, duration)
    if ok and action in ("warn", "mute", "unmute", "kick", "ban"):
        case = log_case(guild.id, user.id, actor.id, action, reason)
        await server_log(guild, "mod", f"Case #{case}: {action.title()}",
                         f"{actor.mention} to <@{user.id}>\nReason: {reason[:500]}", "moderation")
    return ok, text


async def _mod_action(guild: discord.Guild, actor: discord.Member, user, action: str,
                      reason: str = "No reason given", duration: str = "10m") -> tuple:
    """Returns (success, message). Checks the moderator's and the bot's permissions."""
    needed = ACTION_PERMS[action]
    if not getattr(actor.guild_permissions, needed):
        return False, f"You need the {needed.replace('_', ' ').title()} permission."
    if action == "ban" and ban_protected(guild.id, user.id):
        return False, WHITELISTED_TEXT
    member = guild.get_member(user.id)
    if not member and action in ("mute", "unmute", "kick", "warn"):
        return False, "That user is not in this server."

    if action == "warnings":
        rows = run_sql("SELECT id, mod_id, reason FROM warnings WHERE guild_id=? AND user_id=? ORDER BY id DESC", guild.id, user.id)
        lines = [f"• `#{i}` {r[:150]} (by <@{m}>)" for i, m, r in rows[:8]]
        return True, ic(f"\U0001F4CB <@{user.id}> has {len(rows)} warning(s).\n") + "\n".join(lines)

    if member:
        error = check_target(guild, actor, member)
        if error:
            return False, error
    elif user.id == guild.owner_id:
        return False, "You cannot use this on the server owner."

    if action == "clearwarns":
        run_sql("DELETE FROM warnings WHERE guild_id=? AND user_id=?", guild.id, user.id)
        return True, ic(f"\U0001F9FD Cleared warnings for <@{user.id}>.")
    if action == "warn":
        if member.bot:
            return False, "You cannot warn a bot."
        run_sql("INSERT INTO warnings (guild_id, user_id, mod_id, reason) VALUES (?, ?, ?, ?)", guild.id, user.id, actor.id, reason[:500])
        count = run_sql("SELECT COUNT(*) FROM warnings WHERE guild_id=? AND user_id=?", guild.id, user.id)[0][0]
        return True, ic(f"⚠️ Warned {member.mention} (total: {count}). Reason: {reason[:500]}")

    if needed != "moderate_members" or action in ("mute", "unmute"):
        if not getattr(guild.me.guild_permissions, needed):
            return False, f"I need the {needed.replace('_', ' ').title()} permission."
    audit = f"{actor}: {reason}"[:512]
    try:
        if action == "mute":
            length = parse_duration(duration)
            if not length:
                return False, "Invalid time. Use 30s, 10m, 2h or 7d (max 28d)."
            if member.guild_permissions.administrator:
                return False, "Discord does not allow administrators to be muted."
            await member.timeout(length, reason=audit)
            return True, ic(f"\U0001F507 Muted {member.mention} for {duration.lower()}. Reason: {reason[:500]}")
        if action == "unmute":
            if not member.is_timed_out():
                return False, "That member is not muted."
            await member.timeout(None, reason=audit)
            return True, ic(f"\U0001F50A Unmuted {member.mention}.")
        if action == "kick":
            await member.kick(reason=audit)
            return True, ic(f"\U0001F462 Kicked <@{user.id}>. Reason: {reason[:500]}")
        await guild.ban(user, reason=audit, delete_message_seconds=0)
        return True, ic(f"\U0001F528 Banned <@{user.id}>. Reason: {reason[:500]}")
    except discord.HTTPException as e:
        return False, f"Discord rejected that: {e}"


async def run_mod(ctx: commands.Context, user, action: str, reason: str = "No reason given"):
    await ctx.defer()
    ok, text = await mod_action(ctx.guild, ctx.author, user, action, reason)
    await ctx.send(st(text), ephemeral=not ok, allowed_mentions=NO_PINGS)


@mod_command("ban", "Ban a user", ban_members=True)
async def ban(ctx: commands.Context, user: discord.User, *, reason: str = "No reason given"):
    await run_mod(ctx, user, "ban", reason)


@mod_command("unban", "Unban a user by ID", ban_members=True)
@commands.bot_has_permissions(ban_members=True)
async def unban(ctx: commands.Context, user: discord.User):
    try:
        await ctx.guild.unban(user, reason=f"Unbanned by {ctx.author}")
    except discord.NotFound:
        return await ctx.send(st("That user is not banned."), ephemeral=True)
    await ctx.send(st(f"\U0001F513 Unbanned <@{user.id}>."), allowed_mentions=NO_PINGS)


@mod_command("kick", "Kick a member", kick_members=True)
async def kick(ctx: commands.Context, member: discord.Member, *, reason: str = "No reason given"):
    await run_mod(ctx, member, "kick", reason)


@mod_command("warn", "Warn a member", moderate_members=True)
async def warn(ctx: commands.Context, member: discord.Member, *, reason: str = "No reason given"):
    await run_mod(ctx, member, "warn", reason)


@mod_command("warnings", "Show a member's warnings", moderate_members=True)
async def warnings(ctx: commands.Context, member: discord.Member):
    await run_mod(ctx, member, "warnings")


@mod_command("clearwarns", "Clear a member's warnings", moderate_members=True)
async def clearwarns(ctx: commands.Context, member: discord.Member):
    await run_mod(ctx, member, "clearwarns")


@mod_command("slowmode", "Set channel slowmode (0 turns it off)", manage_channels=True)
@commands.bot_has_permissions(manage_channels=True)
async def slowmode(ctx: commands.Context, seconds: int):
    if not 0 <= seconds <= 21600:
        return await ctx.send(st("Choose 0 to 21600 seconds."), ephemeral=True)
    if not ctx.channel.permissions_for(ctx.author).manage_channels:
        return await ctx.send(st("You cannot manage this channel."), ephemeral=True)
    await ctx.channel.edit(slowmode_delay=seconds)
    await ctx.send(st(ic(f"\U0001F40C Slowmode set to {seconds} seconds.")))


async def set_lock(ctx: commands.Context, locked: bool):
    channel = ctx.channel
    if not isinstance(channel, discord.TextChannel):
        return await ctx.send(st("Use this in a normal text channel."), ephemeral=True)
    if not channel.permissions_for(ctx.author).manage_channels:
        return await ctx.send(st("You cannot manage this channel."), ephemeral=True)
    key = f"lock:{channel.id}"
    saved = get_setting(ctx.guild.id, key)
    if locked == bool(saved):
        return await ctx.send(st("This channel is already locked." if locked else "This channel was not locked by me."), ephemeral=True)
    overwrite = channel.overwrites_for(ctx.guild.default_role)
    previous = overwrite.send_messages
    overwrite.send_messages = False if locked else saved["previous"]
    await ctx.send(st(ic("\U0001F512 Channel locked.") if locked else "\U0001F513 Channel unlocked."))
    await channel.set_permissions(ctx.guild.default_role, overwrite=overwrite)
    if locked:
        set_setting(ctx.guild.id, key, {"previous": previous})
    else:
        delete_setting(ctx.guild.id, key)


@mod_command("lock", "Stop @everyone sending messages here", manage_channels=True)
@commands.bot_has_permissions(manage_roles=True, manage_channels=True)
async def lock(ctx: commands.Context):
    await set_lock(ctx, True)


@mod_command("unlock", "Undo a channel lock", manage_channels=True)
@commands.bot_has_permissions(manage_roles=True, manage_channels=True)
async def unlock(ctx: commands.Context):
    await set_lock(ctx, False)


@mod_command("nick", "Change or reset a nickname", manage_nicknames=True)
@commands.bot_has_permissions(manage_nicknames=True)
async def nick(ctx: commands.Context, member: discord.Member, *, nickname: Optional[str] = None):
    error = None if member == ctx.author else target_error(ctx, member)
    if not error and nickname and len(nickname) > 32:
        error = "Nicknames can be up to 32 characters."
    if error:
        return await ctx.send(st(error), ephemeral=True)
    await member.edit(nick=nickname, reason=f"Changed by {ctx.author}")
    await ctx.send(st(ic(f"✏️ Nickname updated for {member.mention}.")), allowed_mentions=NO_PINGS)


# ---------------- More moderation commands ----------------
def parse_long_duration(text: str) -> Optional[int]:
    """Seconds for 30m, 12h, 7d or 2w (up to 365 days)."""
    match = re.fullmatch(r"(\d{1,5})([mhdw])", text.strip().lower())
    if not match:
        return None
    seconds = int(match.group(1)) * {"m": 60, "h": 3600, "d": 86400, "w": 604800}[match.group(2)]
    return seconds if 60 <= seconds <= 365 * 86400 else None


async def mod_done(ctx: commands.Context, user_id: int, action: str, reason: str, text: str):
    """Records a case, posts it to the mod log channel and answers the moderator."""
    case = log_case(ctx.guild.id, user_id, ctx.author.id, action, reason)
    await server_log(ctx.guild, "mod", f"Case #{case}: {action.title()}",
                     f"{ctx.author.mention} to <@{user_id}>\nReason: {reason[:500]}", "moderation")
    await ctx.send(st(f"{text}\nCase #{case}"), allowed_mentions=NO_PINGS)


@mod_command("softban", "Ban and unban a member to delete their recent messages", ban_members=True)
@commands.bot_has_permissions(ban_members=True)
async def softban(ctx: commands.Context, member: discord.Member, *, reason: str = "No reason given"):
    error = WHITELISTED_TEXT if ban_protected(ctx.guild.id, member.id) else target_error(ctx, member)
    if error:
        return await ctx.send(st(error), ephemeral=True)
    await ctx.defer()
    await ctx.guild.ban(member, reason=f"Softban by {ctx.author}: {reason}"[:512], delete_message_seconds=86400)
    await ctx.guild.unban(member, reason="Softban finished")
    await mod_done(ctx, member.id, "softban", reason, ic(f"\U0001F528 Softbanned {member.mention}. Their last day of messages was deleted."))


@mod_command("tempban", "Ban a user for a set time", ban_members=True)
@commands.bot_has_permissions(ban_members=True)
@app_commands.describe(user="User to ban", duration="e.g. 12h, 7d, 2w (max 365d)", reason="Reason")
async def tempban(ctx: commands.Context, user: discord.User, duration: str, *, reason: str = "No reason given"):
    seconds = parse_long_duration(duration)
    if not seconds:
        return await ctx.send(st("Invalid time. Use 30m, 12h, 7d or 2w (1 minute to 365 days)."), ephemeral=True)
    member = ctx.guild.get_member(user.id)
    error = target_error(ctx, member) if member else ("You cannot use this on the server owner." if user.id == ctx.guild.owner_id else None)
    if ban_protected(ctx.guild.id, user.id):
        error = WHITELISTED_TEXT
    if error:
        return await ctx.send(st(error), ephemeral=True)
    await ctx.defer()
    await ctx.guild.ban(user, reason=f"Tempban by {ctx.author} ({duration}): {reason}"[:512], delete_message_seconds=0)
    run_sql("INSERT OR REPLACE INTO tempbans VALUES (?, ?, ?)", ctx.guild.id, user.id, int(time.time()) + seconds)
    await mod_done(ctx, user.id, "tempban", f"{duration}: {reason}", ic(f"\U0001F528 Banned <@{user.id}> for {duration.lower()}."))


async def whitelist_denied(ctx: commands.Context) -> bool:
    """Only bot owners may see or change the ban whitelist. Replies when someone else tries."""
    if is_bot_owner(ctx.author.id):
        return False
    await ctx.send(st("Only a bot owner can use the ban whitelist."), ephemeral=True)
    return True


@bot.hybrid_group(name="banwhitelist", fallback="list", description="Users I will never ban",
                  invoke_without_command=True)
@app_commands.guild_only()
@commands.guild_only()
async def banwhitelist_group(ctx: commands.Context):
    if await whitelist_denied(ctx):
        return
    rows = run_sql("SELECT user_id FROM ban_whitelist WHERE guild_id=? ORDER BY user_id", ctx.guild.id)
    lines = [f"<@{user_id}> `{user_id}`" for (user_id,) in rows]
    await ctx.send(embed=simple_card("Ban Whitelist", "\n".join(lines) or "Nobody is on the whitelist.", "security"),
                   ephemeral=True, allowed_mentions=NO_PINGS)


@banwhitelist_group.command(name="add", description="Protect a user from being banned")
@app_commands.describe(user="User I must never ban")
@commands.guild_only()
async def banwhitelist_add(ctx: commands.Context, user: discord.User):
    if await whitelist_denied(ctx):
        return
    if ban_protected(ctx.guild.id, user.id):
        return await ctx.send(st("That user is already on the ban whitelist."), ephemeral=True)
    if run_sql("SELECT COUNT(*) FROM ban_whitelist WHERE guild_id=?", ctx.guild.id)[0][0] >= 50:
        return await ctx.send(st("The ban whitelist is full (50 users)."), ephemeral=True)
    run_sql("INSERT OR IGNORE INTO ban_whitelist VALUES (?, ?)", ctx.guild.id, user.id)
    await ctx.send(st(f"{user.mention} is now on the ban whitelist."), ephemeral=True, allowed_mentions=NO_PINGS)


@banwhitelist_group.command(name="remove", description="Allow a user to be banned again")
@app_commands.describe(user="User to take off the whitelist")
@commands.guild_only()
async def banwhitelist_remove(ctx: commands.Context, user: discord.User):
    if await whitelist_denied(ctx):
        return
    if not ban_protected(ctx.guild.id, user.id):
        return await ctx.send(st("That user is not on the ban whitelist."), ephemeral=True)
    run_sql("DELETE FROM ban_whitelist WHERE guild_id=? AND user_id=?", ctx.guild.id, user.id)
    await ctx.send(st(f"{user.mention} was removed from the ban whitelist."), ephemeral=True, allowed_mentions=NO_PINGS)


@mod_command("banlist", "Show banned users", ban_members=True)
@commands.bot_has_permissions(ban_members=True)
async def banlist(ctx: commands.Context):
    await ctx.defer(ephemeral=True)
    lines = [f"`{entry.user.id}` {discord.utils.escape_markdown(str(entry.user))}: {(entry.reason or 'no reason')[:60]}"
             async for entry in ctx.guild.bans(limit=25)]
    await ctx.send(embed=simple_card("Ban List", "\n".join(lines) or "Nobody is banned.", "banuser"), ephemeral=True)


@mod_command("delwarn", "Delete one warning by its number", moderate_members=True)
@app_commands.describe(warning_id="The number shown in the warnings list")
async def delwarn(ctx: commands.Context, warning_id: int):
    rows = run_sql("SELECT user_id FROM warnings WHERE id=? AND guild_id=?", warning_id, ctx.guild.id)
    if not rows:
        return await ctx.send(st("No warning with that number in this server."), ephemeral=True)
    run_sql("DELETE FROM warnings WHERE id=? AND guild_id=?", warning_id, ctx.guild.id)
    await ctx.send(st(f"Deleted warning #{warning_id} for <@{rows[0][0]}>."), allowed_mentions=NO_PINGS)


def role_edit_error(ctx: commands.Context, member: discord.Member, role: discord.Role) -> Optional[str]:
    if role.managed or role.is_default():
        return "That role is managed by Discord or an integration."
    if ctx.author != ctx.guild.owner and role >= ctx.author.top_role:
        return "That role is not below your highest role."
    if role >= ctx.guild.me.top_role:
        return "That role is not below my highest role."
    if member != ctx.author:
        return check_target(ctx.guild, ctx.author, member)
    return None


@mod_command("addrole", "Give a role to a member", manage_roles=True)
@commands.bot_has_permissions(manage_roles=True)
async def addrole(ctx: commands.Context, member: discord.Member, role: discord.Role):
    error = role_edit_error(ctx, member, role)
    if not error and role in member.roles:
        error = "That member already has that role."
    if error:
        return await ctx.send(st(error), ephemeral=True)
    await member.add_roles(role, reason=f"Added by {ctx.author}")
    await ctx.send(st(f"Gave {role.mention} to {member.mention}."), allowed_mentions=NO_PINGS)


@mod_command("removerole", "Take a role from a member", manage_roles=True)
@commands.bot_has_permissions(manage_roles=True)
async def removerole(ctx: commands.Context, member: discord.Member, role: discord.Role):
    error = role_edit_error(ctx, member, role)
    if not error and role not in member.roles:
        error = "That member does not have that role."
    if error:
        return await ctx.send(st(error), ephemeral=True)
    await member.remove_roles(role, reason=f"Removed by {ctx.author}")
    await ctx.send(st(f"Took {role.mention} from {member.mention}."), allowed_mentions=NO_PINGS)


async def apply_lock(guild: discord.Guild, channel: discord.TextChannel, locked: bool) -> bool:
    """Locks or unlocks one channel. Returns False when nothing needed changing."""
    key = f"lock:{channel.id}"
    saved = get_setting(guild.id, key)
    if locked == bool(saved):
        return False
    overwrite = channel.overwrites_for(guild.default_role)
    previous = overwrite.send_messages
    overwrite.send_messages = False if locked else saved["previous"]
    await channel.set_permissions(guild.default_role, overwrite=overwrite, reason="Lockdown")
    if locked:
        set_setting(guild.id, key, {"previous": previous})
    else:
        delete_setting(guild.id, key)
    return True


@mod_command("lockdown", "Lock every text channel (asks to confirm)", manage_guild=True, manage_channels=True)
@commands.bot_has_permissions(manage_roles=True, manage_channels=True)
async def lockdown(ctx: commands.Context):
    async def run(interaction):
        count = 0
        for channel in ctx.guild.text_channels[:150]:
            try:
                count += await apply_lock(ctx.guild, channel, True)
            except discord.HTTPException:
                continue
            await asyncio.sleep(0.3)
        await interaction.followup.send(st(ic(f"\U0001F512 Locked {count} channels. Use unlockdown to undo.")))
    await ask_confirm(ctx, "Lock every text channel for @everyone?", run)


@mod_command("unlockdown", "Unlock the channels locked by lockdown", manage_guild=True, manage_channels=True)
@commands.bot_has_permissions(manage_roles=True, manage_channels=True)
async def unlockdown(ctx: commands.Context):
    async def run(interaction):
        count = 0
        for channel in ctx.guild.text_channels[:150]:
            try:
                count += await apply_lock(ctx.guild, channel, False)
            except discord.HTTPException:
                continue
            await asyncio.sleep(0.3)
        await interaction.followup.send(st(ic(f"\U0001F513 Unlocked {count} channels.")))
    await ask_confirm(ctx, "Unlock every channel that lockdown locked?", run)


async def set_hidden(ctx: commands.Context, hidden: bool):
    channel = ctx.channel
    if not isinstance(channel, discord.TextChannel):
        return await ctx.send(st("Use this in a normal text channel."), ephemeral=True)
    key = f"hide:{channel.id}"
    saved = get_setting(ctx.guild.id, key)
    if hidden == bool(saved):
        return await ctx.send(st("This channel is already hidden." if hidden else "This channel was not hidden by me."), ephemeral=True)
    overwrite = channel.overwrites_for(ctx.guild.default_role)
    previous = overwrite.view_channel
    overwrite.view_channel = False if hidden else saved["previous"]
    await ctx.send(st("Channel hidden from @everyone." if hidden else "Channel visible again."))
    await channel.set_permissions(ctx.guild.default_role, overwrite=overwrite)
    if hidden:
        set_setting(ctx.guild.id, key, {"previous": previous})
    else:
        delete_setting(ctx.guild.id, key)


@mod_command("hide", "Hide this channel from @everyone", manage_channels=True)
@commands.bot_has_permissions(manage_roles=True, manage_channels=True)
async def hide(ctx: commands.Context):
    await set_hidden(ctx, True)


@mod_command("unhide", "Show this channel to @everyone again", manage_channels=True)
@commands.bot_has_permissions(manage_roles=True, manage_channels=True)
async def unhide(ctx: commands.Context):
    await set_hidden(ctx, False)


@mod_command("nuke", "Delete and recreate this channel to clear it (asks to confirm)", manage_channels=True)
@commands.bot_has_permissions(manage_channels=True)
async def nuke(ctx: commands.Context):
    channel = ctx.channel
    if not isinstance(channel, discord.TextChannel):
        return await ctx.send(st("Use this in a normal text channel."), ephemeral=True)

    async def run(interaction):
        fresh = await channel.clone(reason=f"Nuked by {ctx.author}")
        await fresh.edit(position=channel.position)
        await channel.delete(reason=f"Nuked by {ctx.author}")
        await fresh.send(st(ic(f"\U0001F9F9 Channel cleared by {ctx.author.mention}.")), allowed_mentions=NO_PINGS)
    await ask_confirm(ctx, "Delete and recreate this channel? All messages will be lost.", run)


@mod_command("purgeuser", "Delete recent messages from one member", manage_messages=True)
@commands.bot_has_permissions(manage_messages=True, read_message_history=True)
@app_commands.describe(member="Member", amount="How many recent messages to scan, 1 to 100")
async def purgeuser(ctx: commands.Context, member: discord.User, amount: int = 50):
    if not 1 <= amount <= 100:
        return await ctx.send(st("Choose a number from 1 to 100."), ephemeral=True)
    await ctx.defer(ephemeral=True)
    deleted = await ctx.channel.purge(limit=amount, check=lambda m: m.author.id == member.id, reason=f"Purge by {ctx.author}")
    await ctx.send(st(ic(f"\U0001F9F9 Deleted {len(deleted)} messages from {member.display_name}.")), ephemeral=True)


@mod_command("purgebots", "Delete recent messages from bots", manage_messages=True)
@commands.bot_has_permissions(manage_messages=True, read_message_history=True)
async def purgebots(ctx: commands.Context, amount: int = 50):
    if not 1 <= amount <= 100:
        return await ctx.send(st("Choose a number from 1 to 100."), ephemeral=True)
    await ctx.defer(ephemeral=True)
    deleted = await ctx.channel.purge(limit=amount, check=lambda m: m.author.bot, reason=f"Purge by {ctx.author}")
    await ctx.send(st(ic(f"\U0001F9F9 Deleted {len(deleted)} bot messages.")), ephemeral=True)


@mod_command("note", "Save a private staff note about a member", moderate_members=True)
async def note(ctx: commands.Context, member: discord.User, *, text: str):
    case = log_case(ctx.guild.id, member.id, ctx.author.id, "note", text)
    await ctx.send(st(f"Saved note #{case} for <@{member.id}>."), ephemeral=True, allowed_mentions=NO_PINGS)


@mod_command("modlogs", "Show the moderation history of a member", aliases=["history", "notes"], moderate_members=True)
async def modlogs(ctx: commands.Context, member: discord.User):
    rows = run_sql("SELECT id, mod_id, action, reason, ts FROM mod_cases WHERE guild_id=? AND user_id=? ORDER BY id DESC LIMIT 15",
                   ctx.guild.id, member.id)
    lines = [f"`#{i}` **{a.title()}** <t:{t}:d> by <@{m}>: {r[:100]}" for i, m, a, r, t in rows]
    await ctx.send(embed=simple_card(f"History of {member.display_name}", "\n".join(lines) or "No records.", "moderation"),
                   ephemeral=True, allowed_mentions=NO_PINGS)


@mod_command("vckick", "Disconnect a member from voice", move_members=True)
@commands.bot_has_permissions(move_members=True)
async def vckick(ctx: commands.Context, member: discord.Member):
    error = target_error(ctx, member)
    if not error and not member.voice:
        error = "That member is not in a voice channel."
    if error:
        return await ctx.send(st(error), ephemeral=True)
    await member.move_to(None, reason=f"Voice kick by {ctx.author}")
    await mod_done(ctx, member.id, "vckick", "Voice kick", ic(f"\U0001F462 Disconnected {member.mention} from voice."))


@mod_command("vcmute", "Server mute a member in voice", mute_members=True)
@commands.bot_has_permissions(mute_members=True)
async def vcmute(ctx: commands.Context, member: discord.Member):
    error = target_error(ctx, member)
    if not error and not member.voice:
        error = "That member is not in a voice channel."
    if error:
        return await ctx.send(st(error), ephemeral=True)
    await member.edit(mute=True, reason=f"Voice mute by {ctx.author}")
    await ctx.send(st(ic(f"\U0001F507 Muted {member.mention} in voice.")), allowed_mentions=NO_PINGS)


@mod_command("vcunmute", "Remove a voice server mute", mute_members=True)
@commands.bot_has_permissions(mute_members=True)
async def vcunmute(ctx: commands.Context, member: discord.Member):
    if not member.voice:
        return await ctx.send(st("That member is not in a voice channel."), ephemeral=True)
    await member.edit(mute=False, reason=f"Voice unmute by {ctx.author}")
    await ctx.send(st(ic(f"\U0001F50A Unmuted {member.mention} in voice.")), allowed_mentions=NO_PINGS)


@mod_command("vcmove", "Move a member to another voice channel", move_members=True)
@commands.bot_has_permissions(move_members=True)
async def vcmove(ctx: commands.Context, member: discord.Member, channel: discord.VoiceChannel):
    error = target_error(ctx, member)
    if not error and not member.voice:
        error = "That member is not in a voice channel."
    if error:
        return await ctx.send(st(error), ephemeral=True)
    await member.move_to(channel, reason=f"Moved by {ctx.author}")
    await ctx.send(st(f"Moved {member.mention} to {channel.mention}."), allowed_mentions=NO_PINGS)


@mod_command("snipe", "Show the last deleted message in this channel", manage_messages=True)
async def snipe(ctx: commands.Context):
    found = snipes.get(ctx.channel.id)
    if not found or time.time() - found[2] > 3600:
        return await ctx.send(st("There is nothing to snipe here."), ephemeral=True)
    author, content, when = found
    embed = simple_card("Deleted Message", f"By {author.mention}, <t:{int(when)}:R>\n{content[:1500] or '(no text)'}", "white_trash")
    await ctx.send(embed=embed, ephemeral=True, allowed_mentions=NO_PINGS)


@bot.hybrid_command(name="roleinfo", description="Show information about a role")
@commands.guild_only()
@app_commands.guild_only()
async def roleinfo(ctx: commands.Context, role: discord.Role):
    perms = [n.replace("_", " ").title() for n, v in role.permissions if v and n in STAFF_PERMISSIONS][:8]
    text = (f"**Role:** {role.mention}\n**ID:** `{role.id}`\n**Members:** {len(role.members)}\n"
            f"**Color:** `{role.color}`\n**Created:** <t:{int(role.created_at.timestamp())}:R>\n"
            f"**Mentionable:** {'Yes' if role.mentionable else 'No'}\n**Shown separately:** {'Yes' if role.hoist else 'No'}\n"
            f"**Key permissions:** {', '.join(perms) or 'None'}")
    await ctx.send(embed=simple_card("Role Info", text, "reactionrole"), allowed_mentions=NO_PINGS)


# ---------------- Moderation panel GUI ----------------
class ModModal(discord.ui.Modal):
    def __init__(self, panel: "ModPanelView", user, action: str):
        super().__init__(title=f"Confirm {action.title()}")
        self.panel, self.user, self.action = panel, user, action  # target is fixed when the popup opens
        self.reason = discord.ui.TextInput(label="Reason", default="No reason given", max_length=500)
        self.add_item(self.reason)
        self.duration = None
        if action == "mute":
            self.duration = discord.ui.TextInput(label="Duration (30s, 10m, 2h, 7d)", default="10m", max_length=8)
            self.add_item(self.duration)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        ok, text = await mod_action(interaction.guild, interaction.user, self.user, self.action,
                                    self.reason.value, self.duration.value if self.duration else "10m")
        if ok:  # show successful actions to everyone
            await interaction.channel.send(st(f"{text}\nBy {interaction.user.mention}"), allowed_mentions=NO_PINGS)
        await interaction.followup.send(st("Done." if ok else text), ephemeral=True)


class ModPanelView(IconView):
    def __init__(self, owner_id: int):
        super().__init__(timeout=600)
        self.owner_id = owner_id
        self.target = None
        self.message: Optional[discord.Message] = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.owner_id:
            return True
        await interaction.response.send_message(st("Run modpanel yourself to use it."), ephemeral=True)
        return False

    async def on_timeout(self):
        if self.message:
            try:
                await self.message.edit(view=None)
            except discord.HTTPException:
                pass

    def embed(self) -> discord.Embed:
        target = self.target.mention if self.target else "None selected"
        return card(title="\U0001F6E1️ Moderation Panel",
                             description=f"**Selected:** {target}\nSelect a member, then press a button.", color=EMBED_COLOR)

    @discord.ui.select(cls=discord.ui.UserSelect, placeholder="Select a member", row=0)
    async def pick(self, interaction: discord.Interaction, select: discord.ui.UserSelect):
        self.target = select.values[0]
        await interaction.response.edit_message(embed=self.embed())

    async def start(self, interaction: discord.Interaction, action: str):
        if not self.target:
            return await interaction.response.send_message(st("Select a member first."), ephemeral=True)
        if not getattr(interaction.user.guild_permissions, ACTION_PERMS[action]):
            return await interaction.response.send_message(st("You do not have permission for that."), ephemeral=True)
        if action in ("warn", "mute", "kick", "ban"):
            return await interaction.response.send_modal(ModModal(self, self.target, action))
        await interaction.response.defer(ephemeral=True)
        _, text = await mod_action(interaction.guild, interaction.user, self.target, action)
        await interaction.followup.send(st(text), ephemeral=True, allowed_mentions=NO_PINGS)

    @discord.ui.button(label="Warn", emoji="⚠️", row=1)
    async def b_warn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.start(interaction, "warn")

    @discord.ui.button(label="Warnings", emoji="\U0001F4CB", row=1)
    async def b_warnings(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.start(interaction, "warnings")

    @discord.ui.button(label="Clear Warns", emoji="\U0001F9FD", row=1)
    async def b_clear(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.start(interaction, "clearwarns")

    @discord.ui.button(label="Mute", emoji="\U0001F507", style=discord.ButtonStyle.primary, row=2)
    async def b_mute(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.start(interaction, "mute")

    @discord.ui.button(label="Unmute", emoji="\U0001F50A", style=discord.ButtonStyle.success, row=2)
    async def b_unmute(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.start(interaction, "unmute")

    @discord.ui.button(label="Kick", emoji="\U0001F462", style=discord.ButtonStyle.danger, row=3)
    async def b_kick(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.start(interaction, "kick")

    @discord.ui.button(label="Ban", emoji="\U0001F528", style=discord.ButtonStyle.danger, row=3)
    async def b_ban(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.start(interaction, "ban")


@mod_command("modpanel", "Open the moderation panel", aliases=["mod-panel"], moderate_members=True)
async def modpanel(ctx: commands.Context):
    view = ModPanelView(ctx.author.id)
    view.message = await ctx.send(embed=view.embed(), view=view)


# ---------------- Ticket add, remove, blacklist ----------------
async def ticket_staff_check(ctx: commands.Context) -> Optional[int]:
    """Returns the ticket opener's ID, or None after sending an error."""
    rows = run_sql("SELECT user_id FROM tickets WHERE channel_id=?", ctx.channel.id)
    cfg = get_setting(ctx.guild.id, "ticket") or {}
    is_staff = any(r.id == cfg.get("staff_role") for r in ctx.author.roles)
    if not rows:
        await ctx.send(st("Use this inside a ticket channel."), ephemeral=True)
    elif not (is_staff or ctx.author.guild_permissions.manage_channels):
        await ctx.send(st("Only ticket staff can use this."), ephemeral=True)
    else:
        return rows[0][0]
    return None


@bot.hybrid_command(name="ticketadd", description="Add a member to this ticket")
@commands.guild_only()
@app_commands.guild_only()
async def ticketadd(ctx: commands.Context, member: discord.Member):
    if await ticket_staff_check(ctx) is None:
        return
    await ctx.defer()
    await ctx.channel.set_permissions(member, view_channel=True, send_messages=True,
                                      read_message_history=True, attach_files=True)
    await ctx.send(st(ic(f"➕ Added {member.mention} to this ticket.")), allowed_mentions=NO_PINGS)


@bot.hybrid_command(name="ticketremove", description="Remove an added member from this ticket")
@commands.guild_only()
@app_commands.guild_only()
async def ticketremove(ctx: commands.Context, member: discord.Member):
    opener = await ticket_staff_check(ctx)
    if opener is None:
        return
    cfg = get_setting(ctx.guild.id, "ticket") or {}
    if member.id == opener or member == ctx.guild.me or any(r.id == cfg.get("staff_role") for r in member.roles):
        return await ctx.send(st("You cannot remove the ticket opener, staff or me."), ephemeral=True)
    if member not in ctx.channel.overwrites:
        return await ctx.send(st("That member was not added individually."), ephemeral=True)
    await ctx.defer()
    await ctx.channel.set_permissions(member, overwrite=None)
    await ctx.send(st(f"➖ Removed {member.mention} from this ticket."), allowed_mentions=NO_PINGS)


def _has_claim_button(components) -> bool:
    for part in components:
        if getattr(part, "custom_id", "") == "ticket:claim":
            return True
        if _has_claim_button(getattr(part, "children", None) or []):
            return True
    return False


async def refresh_ticket_panel(channel: discord.TextChannel, claimer: Optional[discord.abc.User]):
    """Updates the Claim button and the thumbnail of the ticket's first bot message after a command changed the claim."""
    try:
        async for message in channel.history(limit=15, oldest_first=True):
            if message.author == bot.user and _has_claim_button(message.components):
                row = db.execute("SELECT user_id FROM tickets WHERE channel_id=?", (channel.id,)).fetchone()
                extra = await ticket_card_edit(channel.guild, channel.id, row[0], claimer) if row else {}
                await message.edit(view=CloseTicketView(claimer), **extra)
                return
    except discord.HTTPException:
        pass


@bot.hybrid_command(name="ticketclaim", description="Claim this ticket as the staff member helping")
@commands.guild_only()
@app_commands.guild_only()
async def ticketclaim(ctx: commands.Context):
    opener = await ticket_staff_check(ctx)
    if opener is None:
        return
    current = ticket_claimer(ctx.channel.id)
    if current:
        return await ctx.send(st(f"This ticket is already claimed by <@{current}>."), ephemeral=True, allowed_mentions=NO_PINGS)
    run_sql("INSERT OR REPLACE INTO ticket_claims VALUES (?, ?)", ctx.channel.id, ctx.author.id)
    await refresh_ticket_panel(ctx.channel, ctx.author)
    await ctx.send(st(f"{ctx.author.mention} claimed this ticket and will help <@{opener}>."),
                   allowed_mentions=discord.AllowedMentions(users=[discord.Object(id=opener)]))
    await server_log(ctx.guild, "ticket", "Ticket Claimed", f"{ctx.channel.mention} claimed by {ctx.author.mention}", "claim")


@bot.hybrid_command(name="ticketunclaim", description="Release this ticket so another staff member can claim it")
@commands.guild_only()
@app_commands.guild_only()
async def ticketunclaim(ctx: commands.Context):
    if await ticket_staff_check(ctx) is None:
        return
    current = ticket_claimer(ctx.channel.id)
    if not current:
        return await ctx.send(st("This ticket is not claimed."), ephemeral=True)
    if current != ctx.author.id and not ctx.author.guild_permissions.manage_channels:
        return await ctx.send(st(f"Only <@{current}> or a channel manager can release this ticket."), ephemeral=True, allowed_mentions=NO_PINGS)
    run_sql("DELETE FROM ticket_claims WHERE channel_id=?", ctx.channel.id)
    await refresh_ticket_panel(ctx.channel, None)
    await ctx.send(st(f"{ctx.author.mention} released this ticket."), allowed_mentions=NO_PINGS)


@admin_command("ticketblacklist", "Block a user from opening tickets")
async def ticketblacklist(ctx: commands.Context, user: discord.User):
    run_sql("INSERT OR IGNORE INTO ticket_blacklist VALUES (?, ?)", ctx.guild.id, user.id)
    await ctx.send(st(ic(f"⛔ <@{user.id}> cannot open new tickets.")), allowed_mentions=NO_PINGS)


@admin_command("ticketunblacklist", "Allow a user to open tickets again")
async def ticketunblacklist(ctx: commands.Context, user: discord.User):
    run_sql("DELETE FROM ticket_blacklist WHERE guild_id=? AND user_id=?", ctx.guild.id, user.id)
    await ctx.send(st(ic(f"✅ <@{user.id}> can open tickets.")), allowed_mentions=NO_PINGS)


@admin_command("ticketblacklisted", "List blacklisted users")
async def ticketblacklisted(ctx: commands.Context):
    rows = run_sql("SELECT user_id FROM ticket_blacklist WHERE guild_id=?", ctx.guild.id)
    text = " ".join(f"<@{r[0]}>" for r in rows[:80]) or "Nobody is blacklisted."
    await ctx.send(st(ic(f"⛔ Blacklist ({len(rows)}): {text}")), ephemeral=True, allowed_mentions=NO_PINGS)


# ---------------- Embed and announce ----------------
def parse_color(text: Optional[str]) -> Optional[int]:
    """No color gives the colorless default. Returns None if the color is invalid."""
    if not text:
        return EMBED_COLOR
    match = re.fullmatch(r"#?([0-9a-fA-F]{6})", text.strip())
    if not match:
        return None
    return int(match.group(1), 16) or EMBED_COLOR


def format_text(text: str, guild: discord.Guild) -> str:
    return use_server_emojis(text.replace("\\n", "\n"), guild).strip()


class EmbedFlags(commands.FlagConverter):
    msg: Optional[str] = commands.flag(default=None, positional=True, description="Message text, use \\n for a new line")
    color: Optional[str] = commands.flag(default=None, description="Hex color like #ff0000 (default: no color line)")


@mod_command("embed", "Send a message as an embed", manage_messages=True)
async def embed_command(ctx: commands.Context, *, flags: EmbedFlags):
    if not ctx.channel.permissions_for(ctx.author).manage_messages:
        return await ctx.send(st("You cannot manage messages in this channel."), ephemeral=True)
    color = parse_color(flags.color)
    if color is None:
        return await ctx.send(st("Invalid color. Use hex like `#ff0000`."), ephemeral=True)
    text = format_text(flags.msg or "", ctx.guild)
    if not 1 <= len(text) <= 4096:
        return await ctx.send(st("Enter a message of 1 to 4096 characters."), ephemeral=True)
    if not ctx.channel.permissions_for(ctx.guild.me).embed_links:
        return await ctx.send(st("I need the Embed Links permission here."), ephemeral=True)

    embed = discord.Embed(description=text, color=color)
    if ctx.interaction:
        await ctx.defer(ephemeral=True)
        await ctx.channel.send(embed=embed, allowed_mentions=NO_PINGS)
        await ctx.send(st("Embed sent."), ephemeral=True)
    else:
        await ctx.channel.send(embed=embed, allowed_mentions=NO_PINGS)
        try:  # tidy up the command message if allowed
            await ctx.message.delete()
        except discord.HTTPException:
            pass


@admin_command("announceset", "Set the announcement channel and ping role")
@app_commands.describe(channel="Announcement channel", role="Role to ping")
async def announceset(ctx: commands.Context, channel: discord.TextChannel, *, role: discord.Role):
    if role.is_default():
        return await ctx.send(st("Choose an updates role, not @everyone."), ephemeral=True)
    set_setting(ctx.guild.id, "announce", {"channel": channel.id, "role": role.id})
    await ctx.send(st(f"Announcements will go to {channel.mention} and ping {role.mention}."),
                   ephemeral=True, allowed_mentions=NO_PINGS)


@admin_command("announce", "Post an announcement and ping the updates role")
@app_commands.describe(message="Announcement text, use \\n for a new line")
async def announce(ctx: commands.Context, *, message: str):
    cfg = get_setting(ctx.guild.id, "announce") or {}
    channel = ctx.guild.get_channel(cfg.get("channel") or 0)
    role = ctx.guild.get_role(cfg.get("role") or 0)
    if not channel or not role:
        return await ctx.send(st("Run announceset first to choose a channel and role."), ephemeral=True)
    text = format_text(message, ctx.guild)
    if not 1 <= len(text) <= 3900:
        return await ctx.send(st("Enter a message of 1 to 3900 characters."), ephemeral=True)
    perms = channel.permissions_for(ctx.guild.me)
    if not (perms.view_channel and perms.send_messages and perms.embed_links):
        return await ctx.send(st("I need View Channel, Send Messages and Embed Links there."), ephemeral=True)
    if not (role.mentionable or perms.mention_everyone):
        return await ctx.send(st("I cannot ping that role. Make it mentionable or allow me to mention roles."), ephemeral=True)

    await ctx.defer(ephemeral=True)
    embed = card(title="Announcement", icon="live", description=text, color=EMBED_COLOR)
    embed.set_footer(text=f"By {ctx.author.display_name}")
    # only the chosen role can be pinged
    await channel.send(role.mention, embed=embed,
                       allowed_mentions=discord.AllowedMentions(everyone=False, users=False, roles=[role]))
    await ctx.send(st(f"Announcement sent to {channel.mention}."), ephemeral=True)


# ---------------- Fun ----------------
@bot.hybrid_command(name="ping", description="Show bot latency")
async def ping(ctx: commands.Context):
    started = time.perf_counter()
    message = await ctx.send(st(ic("\U0001F3D3 Pinging...")))
    reply = (time.perf_counter() - started) * 1000
    started = time.perf_counter()
    db.execute("SELECT 1").fetchone()
    database = (time.perf_counter() - started) * 1000
    gateway = f"{bot.latency * 1000:.0f} ms" if math.isfinite(bot.latency) else "measuring"
    await message.edit(content=st(ic(f"\U0001F3D3 Pong!\nGateway: **{gateway}**\nReply: **{reply:.0f} ms**\n"
                                     f"Database: **{database:.2f} ms**")))


@bot.hybrid_command(name="8ball", description="Ask the magic 8-ball")
async def eightball(ctx: commands.Context, *, question: str):
    answer = random.choice(["Yes.", "No.", "Definitely!", "Not likely.", "Ask again later.", "Looks good.", "Very doubtful.", "Without a doubt."])
    await ctx.send(st(f"\U0001F3B1 **{discord.utils.escape_markdown(question[:500])}**\n{answer}"), allowed_mentions=NO_PINGS)


@bot.hybrid_command(name="coinflip", description="Flip a coin")
async def coinflip(ctx: commands.Context):
    await ctx.send(st(f"\U0001FA99 {random.choice(['Heads', 'Tails'])}!"))


@bot.hybrid_command(name="roll", description="Roll a die")
async def roll(ctx: commands.Context, sides: int = 6):
    if not 2 <= sides <= 1000:
        return await ctx.send(st("Choose 2 to 1000 sides."), ephemeral=True)
    await ctx.send(st(f"\U0001F3B2 You rolled **{random.randint(1, sides)}** (1-{sides})"))


@bot.hybrid_command(name="choose", description="Pick one option (separate with commas)")
async def choose(ctx: commands.Context, *, options: str):
    items = [o.strip() for o in options.split(",") if o.strip()]
    if len(items) < 2:
        return await ctx.send(st("Give at least two options separated by commas."), ephemeral=True)
    await ctx.send(st(f"\U0001F914 I choose: **{random.choice(items)[:500]}**"), allowed_mentions=NO_PINGS)


@bot.hybrid_command(name="rate", description="Rate anything out of 10")
async def rate(ctx: commands.Context, *, thing: str):
    await ctx.send(st(ic(f"⭐ I rate **{thing[:500]}** {random.randint(0, 10)}/10")), allowed_mentions=NO_PINGS)


def meter(percent: int) -> str:
    filled = round(percent / 10)
    return "\u2588" * filled + "\u2591" * (10 - filled)


@bot.hybrid_command(name="howgay", description="Just for fun: a random gay meter")
async def howgay(ctx: commands.Context, member: Optional[discord.User] = None):
    member = member or ctx.author
    percent = random.randint(0, 100)
    embed = card(title="Gay Meter", icon="rex_love",
                 description=f"{e('zheart')} {member.mention}\n`{meter(percent)}` `{percent}%`", color=EMBED_COLOR)
    embed.set_thumbnail(url=member.display_avatar.url)
    embed.set_footer(text="Random result, just for fun")
    await ctx.send(embed=embed, allowed_mentions=NO_PINGS)


def dmall_allowed(guild_id: int, user_id: int) -> bool:
    """Main owners always, everyone else only when they are on this server's dmall whitelist."""
    return user_id in MAIN_OWNER_IDS or bool(run_sql("SELECT 1 FROM dmall_whitelist WHERE guild_id=? AND user_id=?", guild_id, user_id))


async def dmall_whitelist_denied(ctx: commands.Context) -> bool:
    if ctx.author.id in MAIN_OWNER_IDS:
        return False
    await ctx.send(st("Only the main bot owners can manage the dmall whitelist."), ephemeral=True)
    return True


@bot.hybrid_group(name="dmallwhitelist", fallback="list", description="Users who may use dmall",
                  invoke_without_command=True)
@app_commands.guild_only()
@commands.guild_only()
async def dmallwhitelist_group(ctx: commands.Context):
    if await dmall_whitelist_denied(ctx):
        return
    rows = run_sql("SELECT user_id FROM dmall_whitelist WHERE guild_id=? ORDER BY user_id", ctx.guild.id)
    lines = [f"<@{user_id}> `{user_id}`" for (user_id,) in rows]
    await ctx.send(embed=simple_card("DM All Whitelist", "\n".join(lines) or "Nobody is on the whitelist.", "security"),
                   ephemeral=True, allowed_mentions=NO_PINGS)


@dmallwhitelist_group.command(name="add", description="Allow a user to use dmall")
@app_commands.describe(user="User who may use dmall in this server")
@commands.guild_only()
async def dmallwhitelist_add(ctx: commands.Context, user: discord.User):
    if await dmall_whitelist_denied(ctx):
        return
    if dmall_allowed(ctx.guild.id, user.id):
        return await ctx.send(st("That user can already use dmall."), ephemeral=True)
    if run_sql("SELECT COUNT(*) FROM dmall_whitelist WHERE guild_id=?", ctx.guild.id)[0][0] >= 50:
        return await ctx.send(st("The dmall whitelist is full (50 users)."), ephemeral=True)
    run_sql("INSERT OR IGNORE INTO dmall_whitelist VALUES (?, ?)", ctx.guild.id, user.id)
    await ctx.send(st(f"{user.mention} can now use dmall."), ephemeral=True, allowed_mentions=NO_PINGS)


@dmallwhitelist_group.command(name="remove", description="Stop a user from using dmall")
@app_commands.describe(user="User to take off the dmall whitelist")
@commands.guild_only()
async def dmallwhitelist_remove(ctx: commands.Context, user: discord.User):
    if await dmall_whitelist_denied(ctx):
        return
    if not run_sql("SELECT 1 FROM dmall_whitelist WHERE guild_id=? AND user_id=?", ctx.guild.id, user.id):
        return await ctx.send(st("That user is not on the dmall whitelist."), ephemeral=True)
    run_sql("DELETE FROM dmall_whitelist WHERE guild_id=? AND user_id=?", ctx.guild.id, user.id)
    await ctx.send(st(f"{user.mention} was removed from the dmall whitelist."), ephemeral=True, allowed_mentions=NO_PINGS)


@bot.hybrid_command(name="dmall", aliases=["small"], description="Send a DM to every non-bot member in this server")
@app_commands.describe(msg="The message to send to server members")
async def dmall(ctx: commands.Context, *, msg: str):
    if not dmall_allowed(ctx.guild.id if ctx.guild else 0, ctx.author.id):
        return await ctx.send(st("Only the main bot owners and users on the dmall whitelist can use this command."), ephemeral=True)
    if ctx.guild is None:
        return await ctx.send(st("Use this command inside a server."), ephemeral=True)
    msg = msg.strip()
    if not msg:
        return await ctx.send(st("Please provide a message to send."), ephemeral=True)

    await ctx.send(st("Starting the DM send as an embed card. Members with closed DMs will be skipped. "
                      "You can use {user}, {username} and {server} in the message."), ephemeral=True)
    sent = failed = 0
    for member in ctx.guild.members:
        if member.bot:
            continue
        text = msg.replace("{user}", member.mention).replace("{username}", member.display_name).replace("{server}", ctx.guild.name)
        try:
            await member.send(embed=dm_embed(ctx.guild, f"Message from {ctx.guild.name}", text.replace("\\n", "\n"), "greet"))
            sent += 1
        except (discord.Forbidden, discord.HTTPException):
            failed += 1
        await asyncio.sleep(1)
    await ctx.send(st(f"DM send finished. Sent: {sent} | Could not send: {failed}."), ephemeral=True)


class RPSView(IconView):
    def __init__(self, player_id: int):
        super().__init__(timeout=60)
        self.player_id = player_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.player_id:
            return True
        await interaction.response.send_message(st("Run rps to start your own game."), ephemeral=True)
        return False

    async def play(self, interaction: discord.Interaction, mine: str):
        if self.is_finished():
            return
        theirs = random.choice(list(RPS_BEATS))
        self.stop()
        if interaction.guild_id:
            game_done(interaction.guild_id, self.player_id, RPS_BEATS[mine] == theirs)
        await interaction.response.edit_message(content=st(f"You: **{mine}** | Me: **{theirs}**\n{rps_result(mine, theirs)}"), view=None)

    @discord.ui.button(label="Rock", emoji="\U0001FAA8")
    async def rock(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.play(interaction, "Rock")

    @discord.ui.button(label="Paper", emoji="\U0001F4C4")
    async def paper(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.play(interaction, "Paper")

    @discord.ui.button(label="Scissors", emoji="✂️")
    async def scissors(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.play(interaction, "Scissors")


RPS_BEATS = {"Rock": "Scissors", "Paper": "Rock", "Scissors": "Paper"}


def rps_result(mine: str, theirs: str) -> str:
    if mine == theirs:
        return "\U0001F91D Draw!"
    return ic("\U0001F389 You win!") if RPS_BEATS[mine] == theirs else ic("\U0001F916 I win!")


@bot.hybrid_command(name="rps", description="Play rock paper scissors")
async def rps(ctx: commands.Context):
    await ctx.send(st("\U0001F3AE Choose your move:"), view=RPSView(ctx.author.id))


# ---------------- AI chat ----------------
# Uses the Groq API. Put the key in your host's settings or .env, never in this file.
AI_API_KEY = os.getenv("GROQ_API_KEY", "").strip()
AI_BASE_URL = "https://api.groq.com/openai/v1"
AI_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b").strip()  # chat
AI_VISION_MODEL = os.getenv("GROQ_VISION_MODEL", "qwen/qwen3.8-27b").strip()  # reads images
AI_MAX_HISTORY_CHARS = 9000  # keeps requests inside Groq's tokens-per-minute limit
AI_IMAGE_TYPES = ("image/png", "image/jpeg", "image/gif", "image/webp")
AI_MAX_IMAGE_BYTES = 8 * 1024 * 1024
AI_IMAGE_COOLDOWN = 20  # seconds per user
ai_image_last = {}
AI_MAX_WAITING = 20  # per channel, protects your API credits during spam
AI_SYSTEM_PROMPT = ("You are a friendly assistant in a Discord server. Keep answers clear and short. "
                    "People of different ages may read them, so keep everything appropriate. "
                    "Say so when you are not sure. Do not use tables.")
ai_history = {}   # channel_id -> recent messages (memory only, cleared on restart)
ai_locks = {}     # channel_id -> lock, so messages are answered one by one in order
ai_waiting = {}   # channel_id -> number of messages queued or being answered


def ai_error_text(status: int) -> str:
    """A clear reason for a failed Groq request."""
    if status == 401:
        return "Groq rejected the API key. Check GROQ_API_KEY."
    if status == 403:
        return "Groq blocked the request. Check your key's permissions and model access."
    if status == 413:
        return "That request is too large for Groq. Try a shorter message or a smaller image."
    if status == 429:
        return "Groq rate limit reached. Wait a little and try again."
    if status in (400, 404, 422):
        return f"Groq rejected the request (error {status}). Check the model name and the console."
    if status >= 500:
        return "Groq is busy or having a problem. Try again later."
    return f"Groq rejected the request (error {status}). Check the console."


def trim_history(messages: list) -> list:
    """Drops the oldest messages when the conversation gets long. The newest always stays."""
    kept, total = [], 0
    for message in reversed(messages):
        total += len(str(message["content"]))
        if kept and total > AI_MAX_HISTORY_CHARS:
            break
        kept.append(message)
    return kept[::-1]


def ai_payload(messages: list) -> dict:
    has_image = any(isinstance(m["content"], list) for m in messages)
    model = AI_VISION_MODEL if has_image else AI_MODEL
    payload = {
        "model": model,
        "messages": [{"role": "system", "content": AI_SYSTEM_PROMPT}] + trim_history(messages),
        "max_completion_tokens": 1500,
    }
    if model.startswith("openai/gpt-oss"):  # short thinking, and only the answer is returned
        payload.update(reasoning_effort="low", include_reasoning=False)
    elif model.startswith("qwen/"):
        payload["reasoning_effort"] = "none"
    return payload


async def ask_ai(messages: list) -> str:
    headers = {"Authorization": f"Bearer {AI_API_KEY}"}
    timeout = aiohttp.ClientTimeout(total=90)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.post(AI_BASE_URL + "/chat/completions", json=ai_payload(messages), headers=headers) as response:
            if response.status != 200:
                body = await response.text()
                print(f"AI error {response.status}: {body[:800]}")
                raise RuntimeError(ai_error_text(response.status))
            data = await response.json()
    answer = data["choices"][0]["message"].get("content")
    answer = re.sub(r"<think>.*?</think>", "", answer or "", flags=re.S).strip()
    if not answer:
        raise RuntimeError("The AI gave no answer. Try a shorter question.")
    return answer


async def answer_message(message: discord.Message):
    channel_id = message.channel.id
    try:
        history = ai_history.get(channel_id, [])
        question = {"role": "user", "content": f"{message.author.display_name}: {message.clean_content[:3000]}"}
        async with message.channel.typing():
            answer = await ask_ai(history + [question])
        ai_history[channel_id] = (history + [question, {"role": "assistant", "content": answer[:3000]}])[-10:]
        answer = answer[:5700]
        for start in range(0, len(answer), 1900):
            chunk = answer[start:start + 1900]
            if start == 0:
                # still sends the answer if the question was deleted meanwhile
                await message.channel.send(chunk, reference=message.to_reference(fail_if_not_exists=False),
                                           allowed_mentions=NO_PINGS, mention_author=False)
            else:
                await message.channel.send(chunk, allowed_mentions=NO_PINGS)
    except RuntimeError as error:
        await message.channel.send(st(f"Could not answer. {error}"), allowed_mentions=NO_PINGS)
    except (aiohttp.ClientError, asyncio.TimeoutError, KeyError, IndexError, ValueError) as error:
        print(f"AI request failed: {error!r}")
        await message.channel.send(st("Could not reach Groq. Check your host's connection and try again."))


@bot.listen("on_message")
async def ai_chat_listener(message: discord.Message):
    if message.author.bot or not message.guild or not message.content:
        return
    cfg = get_setting(message.guild.id, "ai") or {}
    if not cfg.get("enabled") or cfg.get("channel") != message.channel.id:
        return
    prefix_cfg = get_setting(message.guild.id, "prefix")
    if message.content.startswith(prefix_cfg["value"] if prefix_cfg else "!"):
        return  # that is a command
    if (await bot.get_context(message)).valid:
        return  # a command used by mentioning the bot

    if automod_check(message):
        return

    channel_id = message.channel.id
    if ai_waiting.get(channel_id, 0) >= AI_MAX_WAITING:
        try:
            await message.add_reaction(e("Loading", "\u23F3"))  # queue is full, send it again later
        except discord.HTTPException:
            pass
        return

    ai_waiting[channel_id] = ai_waiting.get(channel_id, 0) + 1
    try:
        async with ai_locks.setdefault(channel_id, asyncio.Lock()):
            current = get_setting(message.guild.id, "ai") or {}
            if current.get("enabled") and current.get("channel") == channel_id:
                await answer_message(message)
    except discord.HTTPException as error:
        print(f"AI reply failed: {error}")
    finally:
        ai_waiting[channel_id] -= 1


def ai_admin(func):
    """Manage Server check for each ai subcommand (slash and prefix)."""
    func = commands.has_guild_permissions(manage_guild=True)(func)
    return commands.guild_only()(func)


@bot.hybrid_group(name="ai", fallback="status", description="AI chat and image tools", invoke_without_command=True)
@app_commands.guild_only()
@ai_admin
async def ai_group(ctx: commands.Context):
    cfg = get_setting(ctx.guild.id, "ai") or {}
    channel = f"<#{cfg['channel']}>" if cfg.get("channel") else "Not selected"
    state = "On" if cfg.get("enabled") else "Off"
    await ctx.send(st(f"AI chat: **{state}** | Channel: {channel} | API key: {'set' if AI_API_KEY else 'missing'}"),
                   ephemeral=True)


@ai_group.command(name="chat", description="Choose the AI chat channel")
@ai_admin
async def ai_set_channel(ctx: commands.Context, channel: discord.TextChannel):
    perms = channel.permissions_for(ctx.guild.me)
    if not (perms.view_channel and perms.send_messages and perms.read_message_history):
        return await ctx.send(st("I need View Channel, Send Messages and Read Message History there."), ephemeral=True)
    cfg = get_setting(ctx.guild.id, "ai") or {"enabled": False}
    cfg["channel"] = channel.id
    set_setting(ctx.guild.id, "ai", cfg)
    note = "" if cfg["enabled"] else " Use `ai true` to turn it on."
    await ctx.send(st(f"AI chat channel set to {channel.mention}.{note}"), ephemeral=True)


def image_request(url: str, question: str) -> list:
    return [{"role": "user", "content": [
        {"type": "text", "text": question},
        {"type": "image_url", "image_url": {"url": url}}]}]


@ai_group.command(name="image", description="Let the AI describe an image")
@commands.guild_only()
@app_commands.describe(image="The image to read", describe="What to describe or ask about it (optional)")
async def ai_image(ctx: commands.Context, image: discord.Attachment, *, describe: str = "Describe this image."):
    cfg = get_setting(ctx.guild.id, "ai") or {}
    if not cfg.get("enabled") or cfg.get("channel") != ctx.channel.id:
        where = f" Use it in <#{cfg['channel']}>." if cfg.get("enabled") and cfg.get("channel") else " An admin must turn AI on."
        return await ctx.send(st("You cannot use AI here." + where), ephemeral=True)
    if not AI_API_KEY:
        return await ctx.send(st("The GROQ_API_KEY is missing. Tell an admin."), ephemeral=True)
    content_type = (image.content_type or "").split(";")[0].lower()
    if content_type not in AI_IMAGE_TYPES or image.size > AI_MAX_IMAGE_BYTES:
        return await ctx.send(st("Attach a PNG, JPG, GIF or WebP image up to 8 MB."), ephemeral=True)
    wait = AI_IMAGE_COOLDOWN - (time.monotonic() - ai_image_last.get(ctx.author.id, -AI_IMAGE_COOLDOWN))
    if wait > 0:
        return await ctx.send(st(f"Please wait {int(wait) + 1} seconds."), ephemeral=True)
    ai_image_last[ctx.author.id] = time.monotonic()

    question = describe.strip()
    if question.lower().startswith("describe:"):  # prefix users may type the option name
        question = question[9:].strip()
    question = question[:1500] or "Describe this image."
    await ctx.defer()
    try:
        answer = await ask_ai(image_request(image.url, question))
    except RuntimeError as error:
        return await ctx.send(st(f"Could not read the image. {error}"), allowed_mentions=NO_PINGS)
    except (aiohttp.ClientError, asyncio.TimeoutError, discord.HTTPException, KeyError, IndexError, ValueError) as error:
        print(f"AI image failed: {error!r}")
        return await ctx.send(st("Could not read the image. Try again later."))
    embed = card(title="AI Image Description", icon="automod", description=answer[:3900], color=EMBED_COLOR)
    embed.set_thumbnail(url=image.url)
    await ctx.send(embed=embed, allowed_mentions=NO_PINGS)


async def set_ai_enabled(ctx: commands.Context, enabled: bool):
    cfg = get_setting(ctx.guild.id, "ai") or {}
    if enabled and not ctx.guild.get_channel(cfg.get("channel") or 0):
        return await ctx.send(st("Choose a channel first with `ai chat`."), ephemeral=True)
    if enabled and not AI_API_KEY:
        return await ctx.send(st("The GROQ_API_KEY is missing. Add it and restart the bot."), ephemeral=True)
    cfg["enabled"] = enabled
    set_setting(ctx.guild.id, "ai", cfg)
    if not enabled:
        ai_history.pop(cfg.get("channel"), None)
    if enabled:
        await ctx.send(st(f"AI chat is on in <#{cfg['channel']}>. Messages there are sent to an AI service."))
    else:
        await ctx.send(st("AI chat is off."))


@ai_group.command(name="true", description="Turn AI chat on")
@ai_admin
async def ai_true(ctx: commands.Context):
    await set_ai_enabled(ctx, True)


@ai_group.command(name="false", description="Turn AI chat off")
@ai_admin
async def ai_false(ctx: commands.Context):
    await set_ai_enabled(ctx, False)


# ============================================================
#                    Panels and extra features
# ============================================================
for _table in (
    "panels (message_id INTEGER PRIMARY KEY, guild_id INTEGER, channel_id INTEGER, kind TEXT, data TEXT)",
    "tags (guild_id INTEGER, name TEXT, content TEXT, author_id INTEGER, PRIMARY KEY (guild_id, name))",
    "reminders (id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER, channel_id INTEGER, user_id INTEGER, due INTEGER, text TEXT)",
    "wallets (guild_id INTEGER, user_id INTEGER, coins INTEGER DEFAULT 0, last_daily INTEGER DEFAULT 0, PRIMARY KEY (guild_id, user_id))",
    "shop_items (id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER, name TEXT, price INTEGER, info TEXT, role_id INTEGER)",
    "inventory (guild_id INTEGER, user_id INTEGER, item TEXT, qty INTEGER, PRIMARY KEY (guild_id, user_id, item))",
):
    db.execute(f"CREATE TABLE IF NOT EXISTS {_table}")
db.commit()

DAILY_COINS = 100


# ---------------- Small GUI helpers ----------------
async def say(interaction: discord.Interaction, text: str):
    """Private reply that works before or after the interaction was answered."""
    if interaction.response.is_done():
        await interaction.followup.send(st(text), ephemeral=True, allowed_mentions=NO_PINGS)
    else:
        await interaction.response.send_message(st(text), ephemeral=True, allowed_mentions=NO_PINGS)


def icon_of(name: str, fallback: str):
    return discord.PartialEmoji.from_str(ie(name, fallback))  # a plain emoji (no tile) unless this is the vc-panel


def make_button(label: str, emoji_name: str, fallback: str, callback=None, *,
                style=discord.ButtonStyle.secondary, custom_id: Optional[str] = None, row: Optional[int] = None):
    options = {"label": label, "emoji": icon_of(emoji_name, fallback), "style": style, "row": row}
    if custom_id:
        options["custom_id"] = custom_id
    button = discord.ui.Button(**options)
    if callback:
        button.callback = callback
    return button


# ---------------- Bot emojis on every button and menu (no default emojis) ----------------
# Name of the emoji in the white pack (emoji_white.py, run !emojilist to see them) for each interface icon.
# The first name that exists wins. An icon you do not have shows no emoji (a clean text button), never a default one.
UI_ICONS = {
    "home": ("home",), "list": ("page", "info"), "invite": ("arrow_blue", "link"), "support": ("question", "info"),
    "search": ("search",), "first": ("first", "arrow_left"), "back": ("back", "arrow_left"), "close": ("trash", "cross"),
    "next": ("next", "arrow_right"), "last": ("last", "arrow_right"),
}
# plain emoji written in the code -> pack names (first one that exists wins)
UNICODE_UI = {
    "\U0001F3E0": ("home",), "\U0001F4DC": ("page", "info"), "\U0001F517": ("link", "arrow_blue"),
    "\U0001F6DF": ("question", "info"), "\U0001F50D": ("search",), "\U0001F512": ("lock",), "\U0001F513": ("unlock",),
    "\U0001F64B": ("trophy", "star"), "\u2795": ("plus",), "\u2796": ("minus", "cross"), "\U0001F4DD": ("pencil",),
    "\U0001F5BC": ("image",), "\u2705": ("tick",), "\u274C": ("cross",), "\U0001F507": ("mute",), "\U0001F50A": ("speaker",),
    "\U0001F462": ("boot",), "\U0001F528": ("hammer",), "\u2B50": ("star",), "\u23F0": ("clock",), "\U0001FA99": ("coin",),
    "\U0001F5D1": ("trash",), "\U0001F514": ("bell",), "\U0001F515": ("mute", "bell"), "\U0001F4E2": ("mic",),
    "\U0001F389": ("giveaway", "gift_red"), "\U0001F3B5": ("note",), "\u25B6": ("note",), "\U0001F3AB": ("ticket",),
    "\u2699": ("gear",), "\U0001F4CB": ("page",), "\U0001F6E1": ("shield",), "\U0001F451": ("crown",),
    "\U0001F916": ("robot",), "\U0001F381": ("gift_gold", "gift_red"), "\U0001F3AE": ("gamepad",),
    "\U0001F465": ("users", "friends"), "\U0001F464": ("user",), "\U0001F4AC": ("chat",), "\u26A0": ("warning",),
    "\U0001F310": ("globe",), "\U0001F511": ("key",), "\u2764": ("heart",), "\U0001F49C": ("heart",),
}


def pack_mark(*keys) -> Optional[str]:
    """The <:name:id> of the first emoji of the bot (pack or pixel icons) that exists, or None."""
    pack = globals().get("PACK", {})
    for key in keys:
        mark = pack.get(key) or CUSTOM_ICONS.get(key)
        if mark:
            return mark
    return None


def ui_icon(name: str) -> Optional[discord.PartialEmoji]:
    """Bot emoji for an interface icon of UI_ICONS (None until the emoji pack is uploaded)."""
    mark = pack_mark(*UI_ICONS.get(name, (name,)))
    return discord.PartialEmoji.from_str(mark) if mark else None


def swap_emoji(value):
    """A plain emoji becomes the matching bot emoji, or None when the bot has none. Bot emojis stay as they are."""
    if value is None:
        return None
    if isinstance(value, discord.PartialEmoji):
        if value.id:
            return value
        raw = value.name
    else:
        raw = str(value)
        if raw.startswith("<"):
            return value
    keys = UNICODE_UI.get(raw.replace("\uFE0F", ""))
    mark = pack_mark(*keys) if keys else None
    return discord.PartialEmoji.from_str(mark) if mark else None


_button_init_original = discord.ui.Button.__init__
_option_init_original = discord.SelectOption.__init__


def _button_init_bot_emoji(self, *args, **kwargs):
    emoji = kwargs.get("emoji")
    if emoji is not None:
        new = swap_emoji(emoji)
        kwargs["emoji"] = new if (new is not None or kwargs.get("label")) else emoji  # an icon-only button needs its icon
    _button_init_original(self, *args, **kwargs)


def _option_init_bot_emoji(self, *args, **kwargs):
    if kwargs.get("emoji") is not None:
        kwargs["emoji"] = swap_emoji(kwargs["emoji"])
    _option_init_original(self, *args, **kwargs)


discord.ui.Button.__init__ = _button_init_bot_emoji
discord.SelectOption.__init__ = _option_init_bot_emoji


class FormModal(discord.ui.Modal):
    """A popup form. fields: (key, label, options). Calls submit(interaction, values)."""

    def __init__(self, title: str, fields: list, submit):
        super().__init__(title=title[:45])
        self.submit_callback = submit
        self.inputs = {}
        for key, label, options in fields:
            options = dict(options)
            if options.pop("long", False):
                options["style"] = discord.TextStyle.paragraph
            options.setdefault("max_length", 1000)
            if options.get("default"):
                options["default"] = str(options["default"])[:options["max_length"]]
            item = discord.ui.TextInput(label=label[:45], **options)
            self.inputs[key] = item
            self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction):
        await self.submit_callback(interaction, {k: v.value.strip() for k, v in self.inputs.items()})

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        print(f"Form error: {error!r}")
        try:
            await say(interaction, "Something went wrong. Check my permissions and the console.")
        except discord.HTTPException:
            pass


class OwnerView(IconView):
    """Everyone can see it. Only the person who opened it can use it."""

    def __init__(self, owner_id: int, permission: Optional[str] = None):
        super().__init__(timeout=600)
        self.owner_id, self.permission = owner_id, permission
        self.message: Optional[discord.Message] = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        allowed = interaction.user.id == self.owner_id
        if allowed and self.permission:
            allowed = getattr(interaction.user.guild_permissions, self.permission)
        if not allowed:
            await say(interaction, "Only the person who opened this menu can use it.")
        return allowed

    async def on_timeout(self):
        if self.message:
            try:
                await self.message.edit(view=None)
            except discord.HTTPException:
                pass

    async def on_error(self, interaction: discord.Interaction, error: Exception, item):
        print(f"Menu error: {error!r}")
        try:
            await say(interaction, "Something went wrong. Check my permissions and the console.")
        except discord.HTTPException:
            pass

    def add_button(self, label, emoji_name, fallback, callback, **options):
        self.add_item(make_button(label, emoji_name, fallback, callback, **options))

    def add_channel_select(self, placeholder: str, callback, row: int, voice: bool = False):
        kinds = [discord.ChannelType.voice] if voice else [discord.ChannelType.text, discord.ChannelType.news]
        select = discord.ui.ChannelSelect(channel_types=kinds, placeholder=placeholder, row=row)

        async def chosen(interaction):
            await callback(interaction, select.values[0].id)
        select.callback = chosen
        self.add_item(select)

    def add_choice(self, placeholder: str, choices: list, callback, row: int, many: bool = False):
        """choices: (label, value, emoji name)"""
        select = discord.ui.Select(
            placeholder=placeholder, row=row, max_values=len(choices) if many else 1,
            options=[discord.SelectOption(label=l[:100], value=str(v), emoji=icon_of(icon, "▫️") if TILES_ON else None)
                     for l, v, icon in choices])

        async def chosen(interaction):
            await callback(interaction, select.values)
        select.callback = chosen
        self.add_item(select)


async def open_form(ctx: commands.Context, factory, label: str = "Open Form"):
    """Slash commands open the popup directly. Prefix commands need a button first."""
    if ctx.interaction:
        return await ctx.interaction.response.send_modal(factory())
    view = OwnerView(ctx.author.id)

    async def launch(interaction):
        await interaction.response.send_modal(factory())
    view.add_button(label, "rename", "\U0001F4DD", launch, style=discord.ButtonStyle.primary)
    view.message = await ctx.send(st("Press the button to open the form."), view=view)


async def send_menu(ctx: commands.Context, view: OwnerView, embed: discord.Embed):
    view.message = await ctx.send(embed=embed, view=view, allowed_mentions=NO_PINGS)


def simple_card(title: str, text: str, icon: str, ui: bool = False) -> discord.Embed:
    return card(title=title, icon=icon, description=text[:3900], color=EMBED_COLOR, ui=ui)


def dm_embed(guild: Optional[discord.Guild], title: str, text: str, icon: str = "greet") -> discord.Embed:
    """Every direct message from the bot is a card, with the server name in the footer."""
    embed = card(title=title, icon=icon, description=text[:3900], color=EMBED_COLOR)
    if guild is not None:
        embed.set_footer(text=guild.name, icon_url=guild.icon.url if guild.icon else None)
    return embed


# ---------------- TOS and ratings ----------------
class TosModal(discord.ui.Modal):
    def __init__(self, current: str):
        super().__init__(title="Ticket Rules (TOS)")
        self.text = discord.ui.TextInput(label="Rules shown by !tos in a ticket", style=discord.TextStyle.paragraph,
                                         default=current[:TOS_MAX], max_length=TOS_MAX, required=True,
                                         placeholder="1. Be respectful\n2. No spam\n3. ...")
        self.add_item(self.text)

    async def on_submit(self, interaction: discord.Interaction):
        text = use_server_emojis(self.text.value.replace("\r\n", "\n").strip(), interaction.guild)
        set_setting(interaction.guild_id, "tos", {"text": text})
        await say(interaction, "The rules were saved. Run `tos` inside a ticket to send them.")


class TosEditView(OwnerView):
    def __init__(self, owner_id: int, current: str):
        super().__init__(owner_id, "manage_guild")
        self.current = current
        self.add_button("Edit Rules", "rename", "\U0001F4DD", self.edit, style=discord.ButtonStyle.primary)

    async def edit(self, interaction: discord.Interaction):
        await interaction.response.send_modal(TosModal(self.current))


@admin_command("tosset", "Set the rules (TOS) that the tos command shows inside tickets", aliases=["tossetup"])
@app_commands.describe(rules="The rules text, use \\n for a new line. Leave it empty to open the editor")
async def tosset(ctx: commands.Context, *, rules: Optional[str] = None):
    current = (get_setting(ctx.guild.id, "tos") or {}).get("text", "")
    if rules:
        text = use_server_emojis(rules.replace("\\n", "\n").strip(), ctx.guild)
        if not 1 <= len(text) <= TOS_MAX:
            return await ctx.send(st(f"Enter rules of 1 to {TOS_MAX} characters."), ephemeral=True)
        set_setting(ctx.guild.id, "tos", {"text": text})
        return await ctx.send(embed=simple_card("TOS Saved", text, "security"), ephemeral=True, allowed_mentions=NO_PINGS)
    if ctx.interaction:
        return await ctx.interaction.response.send_modal(TosModal(current))
    view = TosEditView(ctx.author.id, current)
    shown = current or "No rules yet. Press **Edit Rules** to write them."
    view.message = await ctx.send(embed=simple_card("TOS Setup", shown, "security"), view=view, allowed_mentions=NO_PINGS)


@bot.hybrid_command(name="tos", description="Send the rules with Accept and Reject buttons in this ticket")
@commands.guild_only()
@app_commands.guild_only()
async def tos(ctx: commands.Context):
    opener = await ticket_staff_check(ctx)
    if opener is None:
        return
    rules = (get_setting(ctx.guild.id, "tos") or {}).get("text")
    if not rules:
        return await ctx.send(st("No rules are set yet. An admin can run tosset first."), ephemeral=True)
    member = ctx.guild.get_member(opener)
    if member is None:
        return await ctx.send(st("The person who opened this ticket is not in the server anymore."), ephemeral=True)
    if ctx.interaction:
        await ctx.defer(ephemeral=True)
    try:  # locked until they accept
        await ctx.channel.set_permissions(member, view_channel=True, send_messages=False,
                                          read_message_history=True, attach_files=False)
    except discord.HTTPException:
        return await ctx.send(st("I need the Manage Channels permission here to lock the ticket."), ephemeral=True)
    await ctx.channel.send(view=tos_layout(rules, opener),
                           allowed_mentions=discord.AllowedMentions(users=[discord.Object(id=opener)]))
    if ctx.interaction:
        await ctx.send(st("Rules sent. The ticket stays locked until the opener chooses."), ephemeral=True)
    else:
        try:
            await ctx.message.delete()
        except discord.HTTPException:
            pass


@admin_command("ratingset", "Choose the channel where ticket reviews are posted", aliases=["ratinget", "ratingchannel"])
@app_commands.describe(channel="Channel for ratings and reviews")
async def ratingset(ctx: commands.Context, channel: Optional[discord.TextChannel] = None):
    if channel is None:
        current = ctx.guild.get_channel((get_setting(ctx.guild.id, "rating") or {}).get("channel") or 0)
        text = (f"Reviews go to {current.mention}. Run `ratingset #channel` to change it." if current
                else "No review channel is set. Run `ratingset #channel`.")
        return await ctx.send(st(text), ephemeral=True, allowed_mentions=NO_PINGS)
    perms = channel.permissions_for(ctx.guild.me)
    if not (perms.view_channel and perms.send_messages and perms.embed_links):
        return await ctx.send(st("I need View Channel, Send Messages and Embed Links there."), ephemeral=True)
    set_setting(ctx.guild.id, "rating", {"channel": channel.id})
    await ctx.send(st(f"Ticket reviews will be posted in {channel.mention}. When a ticket closes, the opener gets a rating by DM."),
                   ephemeral=True, allowed_mentions=NO_PINGS)


class ConfirmView(OwnerView):
    """Confirm / Cancel buttons for risky commands."""

    def __init__(self, owner_id: int, action):
        super().__init__(owner_id)
        self.action = action
        self.add_button("Confirm", "Tick", "✅", self.yes, style=discord.ButtonStyle.danger)
        self.add_button("Cancel", "wccrossmar", "❌", self.no)

    async def yes(self, interaction):
        self.stop()
        await interaction.response.edit_message(content=st("Working..."), view=None)
        await self.action(interaction)

    async def no(self, interaction):
        self.stop()
        await interaction.response.edit_message(content=st("Cancelled."), view=None)


async def ask_confirm(ctx: commands.Context, question: str, action):
    view = ConfirmView(ctx.author.id, action)
    view.message = await ctx.send(st(question), view=view)


def can_post(channel) -> bool:
    perms = channel.permissions_for(channel.guild.me)
    return perms.view_channel and perms.send_messages and perms.embed_links


def role_problem(guild: discord.Guild, role: Optional[discord.Role], actor: Optional[discord.Member] = None) -> Optional[str]:
    """Panels may only give normal roles, so they can never hand out staff powers."""
    if not role:
        return "That role no longer exists."
    if not is_normal_role(role):
        return f"**{role.name}** is not a normal role. Staff, recruiter and bot roles are not allowed."
    if not guild.me.guild_permissions.manage_roles or role >= guild.me.top_role:
        return f"I need Manage Roles, and my role must be above **{role.name}**."
    if actor and actor != guild.owner and role >= actor.top_role:
        return f"**{role.name}** is not below your highest role."
    return None


# ---------------- Saved panels (keep working after a restart) ----------------
def save_panel(message: discord.Message, kind: str, data: dict):
    run_sql("REPLACE INTO panels VALUES (?, ?, ?, ?, ?)", message.id, message.guild.id, message.channel.id,
            kind, json.dumps(data))


def load_panel(message_id: int) -> Optional[tuple]:
    rows = run_sql("SELECT kind, data, channel_id, guild_id FROM panels WHERE message_id=?", message_id)
    return (rows[0][0], json.loads(rows[0][1]), rows[0][2], rows[0][3]) if rows else None


def update_panel(message_id: int, data: dict):
    run_sql("UPDATE panels SET data=? WHERE message_id=?", json.dumps(data), message_id)


def panel_view(*items) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    for item in items:
        view.add_item(item)
    return view


async def post_panel(channel, kind: str, data: dict, embed: discord.Embed, view: discord.ui.View,
                     content: Optional[str] = None) -> discord.Message:
    message = await channel.send(content, embed=embed, view=view, allowed_mentions=NO_PINGS)
    save_panel(message, kind, data)
    return message


PANEL_HANDLERS = {}  # kind -> function(interaction, action, data)


def panel_handler(kind: str):
    def decorator(func):
        PANEL_HANDLERS[kind] = func
        return func
    return decorator


@bot.listen("on_interaction")
async def panel_router(interaction: discord.Interaction):
    """All saved panel buttons use IDs like x:kind:action."""
    if interaction.type != discord.InteractionType.component or not interaction.guild:
        return
    custom_id = (interaction.data or {}).get("custom_id", "")
    if not custom_id.startswith("x:"):
        return
    _, kind, action = custom_id.split(":", 2)
    saved = load_panel(interaction.message.id)
    try:
        if not saved or saved[0] != kind or kind not in PANEL_HANDLERS:
            return await say(interaction, "This panel is no longer active.")
        await PANEL_HANDLERS[kind](interaction, action, saved[1])
    except Exception as error:  # one broken panel must not stay silent
        print(f"Panel error ({kind}): {error!r}")
        try:
            await say(interaction, "Something went wrong. Check my permissions and the console.")
        except discord.HTTPException:
            pass


# ---------------- Embed builder ----------------
class EmbedBuilderView(discord.ui.LayoutView):
    """The embed builder. The message is a card like the greeting messages: title, a divider line,
    the text, an optional image and footer, and the link buttons in a row below the card."""

    def __init__(self, owner_id: int, channel_id: int):
        super().__init__(timeout=600)
        self.owner_id, self.channel_id = owner_id, channel_id
        self.message: Optional[discord.Message] = None
        self.data = {"title": "", "text": "Your message here", "color": "", "image": "", "thumbnail": "", "footer": ""}
        self.links = []  # link buttons shown under the card: {"label", "url", "emoji"}
        self.build()

    def card_cfg(self) -> dict:
        d = self.data
        return {"title": f"## {d['title']}" if d["title"] else "", "description": d["text"], "bottom": "",
                "footer": f"-# {d['footer']}" if d["footer"] else "", "image": d["image"] or None,
                "thumbnail": d["thumbnail"] or None, "buttons": self.links,
                "color": parse_color(d["color"]) or EMBED_COLOR}

    def card_items(self, limit: int = 4000) -> list:
        """Fresh copies of the card and its button row (an item can only live in one message)."""
        return greet_items(None, self.card_cfg(), limit, plain=True)

    def build(self):
        self.clear_items()
        for item in self.card_items():
            self.add_item(item)
        channel_select = discord.ui.ChannelSelect(channel_types=[discord.ChannelType.text, discord.ChannelType.news],
                                                  placeholder="Channel to send to (default: this one)")

        async def chosen(interaction):
            await self.pick_channel(interaction, channel_select.values[0].id)
        channel_select.callback = chosen
        self.add_item(discord.ui.ActionRow(channel_select))

        add = discord.ui.Button(label="Add Button", emoji=None,
                                style=discord.ButtonStyle.success, disabled=len(self.links) >= MAX_GREET_BUTTONS)
        add.callback = self.add_link
        remove = make_button("Remove Button", "white_trash", "\U0001F9F9", self.remove_link,
                             style=discord.ButtonStyle.danger)
        remove.disabled = not self.links
        self.add_item(discord.ui.ActionRow(
            make_button("Text", "rename", "\U0001F4DD", self.edit_text, style=discord.ButtonStyle.primary),
            make_button("Images", "page", "\U0001F5BC", self.edit_images, style=discord.ButtonStyle.primary),
            make_button("Footer", "developer", "\U0001F4CC", self.edit_footer),
            add, remove))
        self.add_item(discord.ui.ActionRow(
            make_button("Send", "Tick", "✅", self.send_embed, style=discord.ButtonStyle.success)))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        allowed = (interaction.user.id == self.owner_id
                   and getattr(interaction.user, "guild_permissions", None) is not None
                   and interaction.user.guild_permissions.manage_messages)
        if not allowed:
            await say(interaction, "Only the person who opened this menu can use it.")
        return allowed

    async def on_timeout(self):
        if not self.message:
            return
        try:
            for item in self.walk_children():
                if hasattr(item, "disabled") and not getattr(item, "url", None):
                    item.disabled = True
            await self.message.edit(view=self)
        except Exception:
            pass

    async def on_error(self, interaction: discord.Interaction, error: Exception, item):
        print(f"Menu error: {error!r}")
        try:
            await say(interaction, "Something went wrong. Check my permissions and the console.")
        except discord.HTTPException:
            pass

    async def redraw(self, interaction, undo=None):
        """Rebuilds the menu. If Discord rejects the result, undo() puts the old state back."""
        self.build()
        try:
            await interaction.response.edit_message(view=self, allowed_mentions=NO_PINGS)
        except discord.HTTPException:
            if undo:
                undo()
            self.build()
            await say(interaction, "Discord rejected that. Check the links and text length. Nothing was changed.")

    async def apply(self, interaction, values: dict):
        old = dict(self.data)
        self.data.update(values)
        await self.redraw(interaction, lambda: self.data.update(old))

    async def pick_channel(self, interaction, channel_id):
        self.channel_id = channel_id
        await say(interaction, f"The message will be sent to <#{channel_id}>.")

    async def add_link(self, interaction):
        if len(self.links) >= MAX_GREET_BUTTONS:
            return await say(interaction, f"You can have {MAX_GREET_BUTTONS} buttons at most.")

        async def submit(i, values):
            if not values["label"]:
                return await say(i, "Give the button some text.")
            if not values["url"].startswith(("http://", "https://")):
                return await say(i, "Links must start with http:// or https://")
            try:
                emoji = clean_button_emoji(values["emoji"], i.guild)
            except ValueError:
                return await say(i, "That is not an emoji. Use one emoji, or leave it empty.")
            if len(self.links) >= MAX_GREET_BUTTONS:
                return await say(i, f"You can have {MAX_GREET_BUTTONS} buttons at most.")
            place = "outside" if values["place"].strip().lower().startswith("out") else "inside"
            self.links.append({"label": values["label"][:80], "url": values["url"], "emoji": emoji, "place": place})
            await self.redraw(i, self.links.pop)
        await interaction.response.send_modal(FormModal("Add Button", [
            ("label", "Button text", {"max_length": 80, "placeholder": "Website"}),
            ("url", "Link (opens when pressed)", {"max_length": 512, "placeholder": "https://example.com"}),
            ("emoji", "Emoji (optional)", {"required": False, "max_length": 100,
                                           "placeholder": "One emoji, e.g. 🌐 or :servername:"}),
            ("place", "Place: inside or outside the card", {"max_length": 7, "default": "inside", "placeholder": "inside / outside"})], submit))

    async def remove_link(self, interaction):
        if self.links:
            self.links.pop()
        await self.redraw(interaction)

    async def edit_text(self, interaction):
        async def submit(i, values):
            if parse_color(values["color"]) is None:
                return await say(i, "Invalid color. Use hex like #ff0000.")
            values["text"] = format_text(values["text"], i.guild)
            await self.apply(i, values)
        await interaction.response.send_modal(FormModal("Embed Text", [
            ("title", "Title (optional)", {"default": self.data["title"], "required": False, "max_length": 256}),
            ("text", "Message", {"default": self.data["text"], "long": True, "max_length": 4000}),
            ("color", "Color (empty = theme color)", {"default": self.data["color"], "required": False, "max_length": 7}),
        ], submit))

    async def edit_images(self, interaction):
        async def submit(i, values):
            if any(v and not v.startswith(("http://", "https://")) for v in values.values()):
                return await say(i, "Links must start with http:// or https://")
            await self.apply(i, values)
        await interaction.response.send_modal(FormModal("Embed Images", [
            ("image", "Large image URL", {"default": self.data["image"], "required": False}),
            ("thumbnail", "Thumbnail URL", {"default": self.data["thumbnail"], "required": False})], submit))

    async def edit_footer(self, interaction):
        await interaction.response.send_modal(FormModal("Embed Footer", [
            ("footer", "Footer text", {"default": self.data["footer"], "required": False, "max_length": 500})], self.apply))

    async def send_embed(self, interaction):
        channel = interaction.guild.get_channel_or_thread(self.channel_id)
        if not channel or not can_post(channel):
            return await say(interaction, "I cannot send messages in that channel.")
        perms = channel.permissions_for(interaction.user)
        if not (perms.send_messages and perms.manage_messages):
            return await say(interaction, "You need Send Messages and Manage Messages in that channel.")
        await interaction.response.defer(ephemeral=True)
        view = discord.ui.LayoutView(timeout=None)
        for item in self.card_items():
            view.add_item(item)
        await channel.send(view=view, allowed_mentions=NO_PINGS)
        await say(interaction, f"Sent to {channel.mention}.")


@mod_command("embed-builder", "Build and send a message card with a divider and buttons", manage_messages=True)
async def cmd_embed_builder(ctx: commands.Context):
    view = EmbedBuilderView(ctx.author.id, ctx.channel.id)
    view.message = await ctx.send(view=view, allowed_mentions=NO_PINGS)


# ---------------- Report, suggest, feedback ----------------
INBOX = {"report": ("Report", "Warning"), "suggest": ("Suggestion", "vip"), "feedback": ("Feedback", "zheart")}
inbox_cooldown = {}


def inbox_channel(guild: discord.Guild, kind: str):
    cfg = get_setting(guild.id, "inbox") or {}
    return guild.get_channel(cfg.get(kind) or 0)


def vote_view() -> discord.ui.View:
    return panel_view(
        make_button("Upvote", "Tick", "\U0001F44D", custom_id="x:suggest:up"),
        make_button("Downvote", "wccrossmar", "\U0001F44E", custom_id="x:suggest:down"),
        make_button("Approve", "claim", "✅", custom_id="x:suggest:approve", style=discord.ButtonStyle.success),
        make_button("Deny", "banuser", "❌", custom_id="x:suggest:deny", style=discord.ButtonStyle.danger))


def suggestion_embed(data: dict) -> discord.Embed:
    up = sum(1 for v in data["votes"].values() if v == "up")
    return simple_card("Suggestion", f"{data['text']}\n\n{e('Tick')} **{up}**   {e('wccrossmar')} **{len(data['votes']) - up}**\n"
                       f"By <@{data['author']}> | Status: **{data['status']}**", "vip")


@panel_handler("suggest")
async def suggestion_buttons(interaction, action, data):
    if action in ("approve", "deny"):
        if not interaction.user.guild_permissions.manage_guild:
            return await say(interaction, "Only staff with Manage Server can do that.")
        data["status"] = "Approved" if action == "approve" else "Denied"
    else:
        if data["status"] != "Open":
            return await say(interaction, "Voting is closed.")
        data["votes"][str(interaction.user.id)] = action
    update_panel(interaction.message.id, data)
    await interaction.response.edit_message(embed=suggestion_embed(data))


async def submit_inbox(interaction, kind: str, values: dict, target_id: Optional[int] = None):
    channel = inbox_channel(interaction.guild, kind)
    if not channel or not can_post(channel):
        return await say(interaction, "This is not set up. An admin must choose its channel in settings.")
    key = (interaction.guild_id, interaction.user.id, kind)
    if time.monotonic() - inbox_cooldown.get(key, -60) < 60:
        return await say(interaction, "Please wait a minute before sending another.")
    inbox_cooldown[key] = time.monotonic()
    await interaction.response.defer(ephemeral=True)
    if kind == "suggest":
        data = {"text": values["text"], "author": interaction.user.id, "votes": {}, "status": "Open"}
        await post_panel(channel, "suggest", data, suggestion_embed(data), vote_view())
    else:
        lines = [f"From: {interaction.user.mention} (`{interaction.user.id}`)"]
        if target_id:
            lines.append(f"Reported: <@{target_id}> (`{target_id}`)")
        if values.get("rating"):
            lines.append(f"Rating: **{values['rating']}/5**")
        lines.append(f"\n{values['text']}")
        label, icon = INBOX[kind]
        await channel.send(embed=simple_card(label, "\n".join(lines), icon), allowed_mentions=NO_PINGS)
    await say(interaction, f"Your {INBOX[kind][0].lower()} was sent.")


def inbox_form(kind: str, target_id: Optional[int] = None) -> FormModal:
    async def submit(interaction, values):
        if kind == "feedback" and values.get("rating") not in ("1", "2", "3", "4", "5"):
            return await say(interaction, "The rating must be a number from 1 to 5.")
        await submit_inbox(interaction, kind, values, target_id)
    fields = [("text", {"report": "What happened?", "suggest": "Your suggestion", "feedback": "Your feedback"}[kind],
               {"long": True, "max_length": 1500})]
    if kind == "feedback":
        fields.insert(0, ("rating", "Rating from 1 to 5", {"max_length": 1}))
    return FormModal(f"Send {INBOX[kind][0]}", fields, submit)


@bot.hybrid_command(name="report", description="Privately report a problem or member to staff")
@commands.guild_only()
@app_commands.guild_only()
async def cmd_report(ctx: commands.Context, member: Optional[discord.Member] = None):
    await open_form(ctx, lambda: inbox_form("report", member.id if member else None), "Write Report")


@bot.hybrid_command(name="suggest", description="Send a suggestion for voting")
@commands.guild_only()
@app_commands.guild_only()
async def cmd_suggest(ctx: commands.Context):
    await open_form(ctx, lambda: inbox_form("suggest"), "Write Suggestion")


@bot.hybrid_command(name="feedback", description="Send feedback with a rating")
@commands.guild_only()
@app_commands.guild_only()
async def cmd_feedback(ctx: commands.Context):
    await open_form(ctx, lambda: inbox_form("feedback"), "Give Feedback")


# ---------------- Events ----------------
def event_embed(data: dict) -> discord.Embed:
    people = data["going"]
    names = " ".join(f"<@{u}>" for u in people[:40]) or "Nobody yet"
    if len(people) > 40:
        names += f" +{len(people) - 40} more"
    return simple_card(data["name"], f"{data['info']}\n\n**When:** <t:{data['when']}:F> (<t:{data['when']}:R>)\n"
                       f"**Where:** {data['where']}\n**Going ({len(people)}):** {names}", "white_time")


@panel_handler("event")
async def event_buttons(interaction, action, data):
    if time.time() >= data["when"]:
        return await say(interaction, "This event has already started.")
    user_id = interaction.user.id
    if action == "join" and user_id not in data["going"]:
        data["going"].append(user_id)
    elif action == "leave" and user_id in data["going"]:
        data["going"].remove(user_id)
    update_panel(interaction.message.id, data)
    await interaction.response.edit_message(embed=event_embed(data))


@mod_command("event-create", "Create an event with join buttons", manage_events=True)
async def cmd_event_create(ctx: commands.Context):
    async def submit(interaction, values):
        length = parse_duration(values["when"])
        if not length:
            return await say(interaction, "For 'Starts in', use 30m, 2h or 3d (max 28d).")
        if not can_post(interaction.channel):
            return await say(interaction, "I cannot send embeds here.")
        await interaction.response.defer(ephemeral=True)
        data = {"name": values["name"], "info": values["info"], "where": values["where"],
                "when": int(time.time() + length.total_seconds()), "going": []}
        view = panel_view(make_button("Join", "Tick", "✅", custom_id="x:event:join", style=discord.ButtonStyle.success),
                          make_button("Leave", "wccrossmar", "❌", custom_id="x:event:leave"))
        await post_panel(interaction.channel, "event", data, event_embed(data), view)
        await say(interaction, "Event created.")
    await open_form(ctx, lambda: FormModal("Create Event", [
        ("name", "Event name", {"max_length": 100}), ("info", "Description", {"long": True}),
        ("when", "Starts in (30m, 2h, 3d)", {"max_length": 8}),
        ("where", "Where", {"max_length": 100})], submit), "Create Event")


# ---------------- Tags ----------------
def tag_names(guild_id: int) -> list:
    return [r[0] for r in run_sql("SELECT name FROM tags WHERE guild_id=? ORDER BY name", guild_id)]


class TagListView(OwnerView):
    """Pick a saved tag from a menu (shows the first 25)."""

    def __init__(self, owner_id: int, names: list):
        super().__init__(owner_id)
        self.add_choice("Choose a tag", [(n, n, "page") for n in names[:25]], self.show, row=0)

    async def show(self, interaction, values):
        rows = run_sql("SELECT content FROM tags WHERE guild_id=? AND name=?", interaction.guild_id, values[0])
        text = rows[0][0] if rows else "That tag was deleted."
        await interaction.response.edit_message(embed=simple_card(values[0], text, "page"))


@mod_command("tag-create", "Create or update a saved reply", manage_messages=True)
async def cmd_tag_create(ctx: commands.Context):
    async def submit(interaction, values):
        name = values["name"].lower()
        run_sql("REPLACE INTO tags VALUES (?, ?, ?, ?)", interaction.guild_id, name,
                format_text(values["content"], interaction.guild), interaction.user.id)
        await say(interaction, f"Tag **{name}** saved. Use the tag command to show it.")
    await open_form(ctx, lambda: FormModal("Create Tag", [
        ("name", "Tag name", {"max_length": 50}),
        ("content", "Tag message", {"long": True, "max_length": 1800})], submit), "Create Tag")


@bot.hybrid_group(name="tag", fallback="show", description="Show a saved tag, or change the nickname tag", invoke_without_command=True)
@commands.guild_only()
@app_commands.guild_only()
async def cmd_tag(ctx: commands.Context, *, name: Optional[str] = None):
    names = tag_names(ctx.guild.id)
    if name:
        rows = run_sql("SELECT content FROM tags WHERE guild_id=? AND name=?", ctx.guild.id, name.strip().lower())
        if not rows:
            return await ctx.send(st("No tag has that name."), ephemeral=True)
        return await ctx.send(embed=simple_card(name.strip().lower(), rows[0][0], "page"), allowed_mentions=NO_PINGS)
    if not names:
        return await ctx.send(st("No tags have been created yet."), ephemeral=True)
    await send_menu(ctx, TagListView(ctx.author.id, names),
                    simple_card("Tags", f"{len(names)} saved. Choose one below.", "page"))


@mod_command("tag-delete", "Delete a saved tag", manage_messages=True)
async def cmd_tag_delete(ctx: commands.Context, *, name: str):
    cursor = db.execute("DELETE FROM tags WHERE guild_id=? AND name=?", (ctx.guild.id, name.strip().lower()))
    db.commit()
    await ctx.send(st("Tag deleted." if cursor.rowcount else "No tag has that name."), ephemeral=True)


# ---------------- Tag change (rename everyone's nickname tag) ----------------
_tag_change_active: set = set()  # guilds that are renaming right now


def retag(name: str, old: str, new: str) -> str:
    """Swaps the first copy of the old tag in a name for the new tag."""
    swapped = re.sub(re.escape(old), lambda _m: new, name, count=1, flags=re.IGNORECASE)
    return re.sub(r"\s{2,}", " ", swapped).strip()[:32]


def plan_tag_change(guild: discord.Guild, old: str, new: str, role: Optional[discord.Role], add_missing: bool):
    """Returns ([(member, new nickname)], how many could not be changed)."""
    todo, skipped = [], 0
    for member in (role.members if role else guild.members):
        if member.bot:
            continue
        name = member.display_name
        if has_tag(name, old):
            target = retag(name, old, new)
        elif add_missing and not has_tag(name, new):
            target = f"{new} {name}"[:32]
        else:
            continue
        if not target or target == name:
            continue
        if member == guild.owner or member.top_role >= guild.me.top_role:
            skipped += 1
            continue
        todo.append((member, target))
    return todo, skipped


class TagChangeFlags(commands.FlagConverter):
    tag: str = commands.flag(positional=True, description="The new tag, like AS •")
    role: Optional[discord.Role] = commands.flag(default=None, description="Only members with this role (leave empty for everyone)")
    old: Optional[str] = commands.flag(default=None, description="The tag to replace (default: the saved recruit tag)")
    add_missing: bool = commands.flag(default=False, description="Also add the tag to members who do not have one yet")


class TagChangeView(IconView):
    """Shows what a tag change will do and waits for a yes."""

    def __init__(self, owner_id: int, old: str, new: str, role: Optional[discord.Role], todo: list, skipped: int, save: bool):
        super().__init__(timeout=300)
        self.owner_id, self.old, self.new, self.role = owner_id, old, new, role
        self.todo, self.skipped, self.save = todo, skipped, save
        for label, style, handler in (("Change names", discord.ButtonStyle.success, self.confirm),
                                      ("Cancel", discord.ButtonStyle.secondary, self.cancel)):
            button = discord.ui.Button(label=label, style=style)
            button.callback = handler
            self.add_item(button)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(st("This menu belongs to someone else."), ephemeral=True)
            return False
        return True

    def embed(self) -> discord.Embed:
        arrow = e("arr_right", "•")
        member, target = self.todo[0]
        lines = [f"{arrow} Tag: `{self.old}` {e('arr_chev', '»')} `{self.new}`",
                 f"{arrow} Members: {self.role.mention if self.role else 'Everyone'}",
                 f"{arrow} Names to change: **{len(self.todo)}**"]
        if self.skipped:
            lines.append(f"{arrow} Cannot change: **{self.skipped}** (server owner or a role above mine)")
        lines.append(f"{arrow} Example: `{member.display_name}` {e('arr_chev', '»')} `{target}`")
        if self.save:
            lines.append(f"{arrow} The saved recruit tag will become `{self.new}` too.")
        lines.append(f"\nThis takes about {max(1, len(self.todo) // 60)} minute(s). I will post here when it is done.")
        return simple_card("Tag Change", "\n".join(lines), "page")

    async def cancel(self, interaction: discord.Interaction):
        self.stop()
        await interaction.response.edit_message(embed=simple_card("Tag Change", "Nothing was changed.", "page"), view=None)

    async def confirm(self, interaction: discord.Interaction):
        guild = interaction.guild
        if guild.id in _tag_change_active:
            return await say(interaction, "A tag change is already running in this server.")
        self.stop()
        _tag_change_active.add(guild.id)
        await interaction.response.edit_message(embed=simple_card(
            "Tag Change", f"Changing {len(self.todo)} names to `{self.new}`...", "loading"), view=None)
        done = failed = 0
        try:
            if self.save:
                set_setting(guild.id, "recruit_tag", {"value": self.new})
            for member, target in self.todo:
                try:
                    await member.edit(nick=target, reason=f"Tag change by {interaction.user}")
                    done += 1
                except discord.HTTPException:
                    failed += 1
                await asyncio.sleep(0.5)
        finally:
            _tag_change_active.discard(guild.id)
        arrow = e("arr_right", "•")
        text = (f"{arrow} Changed: **{done}** names\n{arrow} Tag: `{self.old}` {e('arr_chev', '»')} `{self.new}`"
                + (f"\n{arrow} Failed: **{failed}**" if failed else "")
                + (f"\n{arrow} Skipped: **{self.skipped}**" if self.skipped else ""))
        try:
            await interaction.channel.send(embed=simple_card("Tag Changed", text, "Tick"), allowed_mentions=NO_PINGS)
        except discord.HTTPException:
            pass


@cmd_tag.command(name="change", description="Change the tag in everyone's nickname, like CM • to AS •")
@commands.guild_only()
@app_commands.guild_only()
async def cmd_tag_change(ctx: commands.Context, *, flags: TagChangeFlags):
    guild = ctx.guild
    if not ctx.author.guild_permissions.manage_guild:
        return await ctx.send(st("You need Manage Server to change the tag."), ephemeral=True)
    if not guild.me.guild_permissions.manage_nicknames:
        return await ctx.send(st("I need the Manage Nicknames permission."), ephemeral=True)
    new = flags.tag.strip()
    if not 1 <= len(new) <= 15:
        return await ctx.send(st("The tag must be 1 to 15 characters."), ephemeral=True)
    saved = (get_setting(guild.id, "recruit_tag") or {}).get("value")
    old = (flags.old or saved or "").strip()
    if not old:
        return await ctx.send(st("There is no saved tag to replace. Add `old:` with the tag that is in the names now."), ephemeral=True)
    if old.casefold() == new.casefold():
        return await ctx.send(st("The new tag is the same as the old one."), ephemeral=True)
    if guild.id in _tag_change_active:
        return await ctx.send(st("A tag change is already running in this server."), ephemeral=True)
    if not (ctx.interaction and ctx.interaction.response.is_done()):
        await ctx.defer(ephemeral=True)
    if not guild.chunked:
        await guild.chunk()
    todo, skipped = plan_tag_change(guild, old, new, flags.role, flags.add_missing)
    if not todo:
        return await ctx.send(st(f"Nobody {'with that role ' if flags.role else ''}has `{old}` in their name, so nothing needs changing."),
                              ephemeral=True)
    recruit_role = (get_setting(guild.id, "recruit_role") or {}).get("value")
    save = old.casefold() == (saved or "").casefold() and (flags.role is None or flags.role.id == recruit_role)
    view = TagChangeView(ctx.author.id, old, new, flags.role, todo, skipped, save)
    await ctx.send(embed=view.embed(), view=view, ephemeral=True, allowed_mentions=NO_PINGS)


# ---------------- Reminders ----------------
def add_reminder(guild_id: int, channel_id: int, user_id: int, when: str, text: str) -> str:
    length = parse_duration(when)
    if not length or length.total_seconds() < 10:
        return "Invalid time. Use 10s, 10m, 2h or 3d (max 28d)."
    if run_sql("SELECT COUNT(*) FROM reminders WHERE user_id=?", user_id)[0][0] >= 20:
        return "You already have 20 reminders. Cancel one first."
    due = int(time.time() + length.total_seconds())
    run_sql("INSERT INTO reminders (guild_id, channel_id, user_id, due, text) VALUES (?, ?, ?, ?, ?)",
            guild_id, channel_id, user_id, due, text[:1000])
    return f"Reminder set for <t:{due}:R>."


class ReminderView(OwnerView):
    def __init__(self, owner_id: int, guild_id: int):
        super().__init__(owner_id)
        rows = run_sql("SELECT id, text FROM reminders WHERE user_id=? AND guild_id=? ORDER BY due LIMIT 25", owner_id, guild_id)
        if rows:
            self.add_choice("Cancel a reminder", [(t[:80], i, "white_trash") for i, t in rows], self.cancel, row=0)
        self.add_button("New Reminder", "white_time", "⏰", self.new, style=discord.ButtonStyle.primary, row=1)

    async def cancel(self, interaction, values):
        run_sql("DELETE FROM reminders WHERE id=? AND user_id=?", int(values[0]), interaction.user.id)
        await say(interaction, "Reminder cancelled.")

    async def new(self, interaction):
        async def submit(i, v):
            await say(i, add_reminder(i.guild_id, i.channel_id, i.user.id, v["when"], v["text"]))
        await interaction.response.send_modal(FormModal("New Reminder", [
            ("when", "Remind me in (10m, 2h, 3d)", {"max_length": 8}),
            ("text", "Reminder", {"long": True})], submit))


@bot.hybrid_command(name="remind", description="Set or manage reminders")
@commands.guild_only()
@app_commands.guild_only()
async def cmd_remind(ctx: commands.Context, when: Optional[str] = None, *, text: str = "Reminder"):
    if when:
        return await ctx.send(st(add_reminder(ctx.guild.id, ctx.channel.id, ctx.author.id, when, text)),
                              ephemeral=True, allowed_mentions=NO_PINGS)
    await send_menu(ctx, ReminderView(ctx.author.id, ctx.guild.id),
                    simple_card("Reminders", "Create a reminder or choose one to cancel.", "white_time"))


# ---------------- Profile, inventory, shop ----------------
def wallet(guild_id: int, user_id: int) -> tuple:
    run_sql("INSERT OR IGNORE INTO wallets (guild_id, user_id) VALUES (?, ?)", guild_id, user_id)
    return run_sql("SELECT coins, last_daily FROM wallets WHERE guild_id=? AND user_id=?", guild_id, user_id)[0]


def claim_daily(guild_id: int, user_id: int) -> str:
    wallet(guild_id, user_id)
    now = int(time.time())
    cursor = db.execute("UPDATE wallets SET coins=coins+?, last_daily=? WHERE guild_id=? AND user_id=? AND last_daily<=?",
                        (DAILY_COINS, now, guild_id, user_id, now - 86400))
    db.commit()
    if cursor.rowcount:
        quest_event(guild_id, user_id, daily=1, earn=DAILY_COINS)
        return f"You claimed {DAILY_COINS} coins."
    return f"You already claimed today. Come back <t:{wallet(guild_id, user_id)[1] + 86400}:R>."


def take_coins(guild_id: int, user_id: int, amount: int) -> bool:
    cursor = db.execute("UPDATE wallets SET coins=coins-? WHERE guild_id=? AND user_id=? AND coins>=?",
                        (amount, guild_id, user_id, amount))
    db.commit()
    return cursor.rowcount == 1


def add_coins(guild_id: int, user_id: int, amount: int):
    wallet(guild_id, user_id)
    run_sql("UPDATE wallets SET coins=coins+? WHERE guild_id=? AND user_id=?", amount, guild_id, user_id)


def add_item(guild_id: int, user_id: int, item: str):
    run_sql("INSERT INTO inventory VALUES (?, ?, ?, 1) ON CONFLICT(guild_id, user_id, item) DO UPDATE SET qty=qty+1",
            guild_id, user_id, item)


def profile_embed(member: discord.Member) -> discord.Embed:
    coins = wallet(member.guild.id, member.id)[0]
    items = run_sql("SELECT COALESCE(SUM(qty), 0) FROM inventory WHERE guild_id=? AND user_id=?", member.guild.id, member.id)[0][0]
    warns = run_sql("SELECT COUNT(*) FROM warnings WHERE guild_id=? AND user_id=?", member.guild.id, member.id)[0][0]
    joined = discord.utils.format_dt(member.joined_at, "R") if member.joined_at else "Unknown"
    embed = simple_card("Profile", f"{member.mention}\n\n{e('sponsor')} **Coins:** {coins}\n{e('giftbox')} **Items:** {items}\n"
                        f"{e('Warning')} **Warnings:** {warns}\n{e('greet')} **Joined:** {joined}", "profile")
    embed.set_thumbnail(url=member.display_avatar.url)
    return embed


def inventory_embed(member: discord.Member) -> discord.Embed:
    rows = run_sql("SELECT item, qty FROM inventory WHERE guild_id=? AND user_id=? ORDER BY item LIMIT 40", member.guild.id, member.id)
    text = "\n".join(f"{e('giftbox')} **{item}** x{qty}" for item, qty in rows) or "Nothing here yet."
    return simple_card("Inventory", f"{member.mention}\n{text}", "giftbox")


def shop_rows(guild_id: int) -> list:
    return run_sql("SELECT id, name, price, info, role_id FROM shop_items WHERE guild_id=? ORDER BY price LIMIT 25", guild_id)


def shop_embed(guild_id: int) -> discord.Embed:
    lines = [f"{e('giftbox')} **{name}** | {price} coins" + (f" | gives <@&{role}>" if role else "") + f"\n{info}"
             for _, name, price, info, role in shop_rows(guild_id)]
    return simple_card("Shop", "\n".join(lines) or "The shop is empty. An admin can press Add Item.", "sponsor")


class ShopView(IconView):
    """Anyone can buy. Adding and removing items needs Manage Server."""

    def __init__(self, guild_id: int):
        super().__init__(timeout=600)
        rows = shop_rows(guild_id)
        if rows:
            self.select = discord.ui.Select(placeholder="Buy an item", row=0, options=[
                discord.SelectOption(label=name[:100], value=str(i), description=f"{price} coins", emoji=icon_of("giftbox", "\U0001F381"))
                for i, name, price, _, _ in rows])
            self.select.callback = self.buy
            self.add_item(self.select)
        self.add_item(make_button("Daily Coins", "sponsor", "\U0001FA99", self.daily, style=discord.ButtonStyle.success, row=1))
        self.add_item(make_button("My Inventory", "giftbox", "\U0001F381", self.mine, row=1))
        self.add_item(make_button("Add Item", "limit", "➕", self.add, style=discord.ButtonStyle.primary, row=2))
        self.add_item(make_button("Remove Item", "white_trash", "\U0001F5D1", self.remove, style=discord.ButtonStyle.danger, row=2))

    async def daily(self, interaction):
        await say(interaction, claim_daily(interaction.guild_id, interaction.user.id))

    async def mine(self, interaction):
        await interaction.response.send_message(embed=inventory_embed(interaction.user), ephemeral=True)

    async def buy(self, interaction):
        guild, user = interaction.guild, interaction.user
        rows = run_sql("SELECT name, price, role_id FROM shop_items WHERE id=? AND guild_id=?", int(self.select.values[0]), guild.id)
        if not rows:
            return await say(interaction, "That item was removed. Open the shop again.")
        name, price, role_id = rows[0]
        role = None
        if role_id:
            role = guild.get_role(role_id)
            problem = role_problem(guild, role)
            if problem:
                return await say(interaction, problem)
            if role in user.roles:
                return await say(interaction, "You already have that role.")
        await interaction.response.defer(ephemeral=True)
        wallet(guild.id, user.id)
        if not take_coins(guild.id, user.id, price):
            return await say(interaction, "You do not have enough coins.")
        if role:
            try:
                await user.add_roles(role, reason="Bought in the shop")
            except discord.HTTPException:
                add_coins(guild.id, user.id, price)  # refund
                return await say(interaction, "Could not give the role. Your coins were returned.")
        add_item(guild.id, user.id, name)
        await say(interaction, f"You bought **{name}** for {price} coins.")

    async def add(self, interaction):
        if not interaction.user.guild_permissions.manage_guild:
            return await say(interaction, "You need Manage Server to add items.")

        async def submit(i, v):
            if not v["price"].isdigit() or not 1 <= int(v["price"]) <= 1_000_000:
                return await say(i, "Enter a price from 1 to 1000000.")
            if len(shop_rows(i.guild_id)) >= 25:
                return await say(i, "The shop is full (25 items).")
            role_id = None
            if v["role"]:
                digits = re.sub(r"\D", "", v["role"])
                role = discord.utils.get(i.guild.roles, name=v["role"].lstrip("@")) or (i.guild.get_role(int(digits)) if digits else None)
                problem = role_problem(i.guild, role, i.user)
                if problem:
                    return await say(i, problem)
                role_id = role.id
            run_sql("INSERT INTO shop_items (guild_id, name, price, info, role_id) VALUES (?, ?, ?, ?, ?)",
                    i.guild_id, v["name"], int(v["price"]), v["info"], role_id)
            await say(i, "Item added. Run shop again to see it.")
        await interaction.response.send_modal(FormModal("Add Shop Item", [
            ("name", "Item name", {"max_length": 50}), ("price", "Price in coins", {"max_length": 7}),
            ("info", "Description", {"required": False, "max_length": 80}),
            ("role", "Role name or ID to give (optional)", {"required": False, "max_length": 100})], submit))

    async def remove(self, interaction):
        if not interaction.user.guild_permissions.manage_guild:
            return await say(interaction, "You need Manage Server to remove items.")
        rows = shop_rows(interaction.guild_id)
        if not rows:
            return await say(interaction, "The shop is empty.")
        view = OwnerView(interaction.user.id, "manage_guild")

        async def delete(i, values):
            run_sql("DELETE FROM shop_items WHERE id=? AND guild_id=?", int(values[0]), i.guild_id)
            await say(i, "Item removed.")
        view.add_choice("Item to remove", [(r[1], r[0], "white_trash") for r in rows], delete, row=0)
        await interaction.response.send_message(st("Choose an item to remove."), view=view, ephemeral=True)


class ProfileView(OwnerView):
    def __init__(self, owner_id: int, member: discord.Member):
        super().__init__(owner_id)
        self.member = member
        self.add_button("Profile", "profile", "\U0001F464", self.show_profile)
        self.add_button("Inventory", "giftbox", "\U0001F381", self.show_inventory)
        self.add_button("Daily Coins", "sponsor", "\U0001FA99", self.daily, style=discord.ButtonStyle.success)

    async def show_profile(self, interaction):
        await interaction.response.edit_message(embed=profile_embed(self.member))

    async def show_inventory(self, interaction):
        await interaction.response.edit_message(embed=inventory_embed(self.member))

    async def daily(self, interaction):
        await say(interaction, claim_daily(interaction.guild_id, interaction.user.id))


@bot.hybrid_command(name="profile", description="Show a member profile")
@commands.guild_only()
@app_commands.guild_only()
async def cmd_profile(ctx: commands.Context, member: Optional[discord.Member] = None):
    member = member or ctx.author
    await send_menu(ctx, ProfileView(ctx.author.id, member), profile_embed(member))


@bot.hybrid_command(name="inventory", description="Show a member's items")
@commands.guild_only()
@app_commands.guild_only()
async def cmd_inventory(ctx: commands.Context, member: Optional[discord.Member] = None):
    member = member or ctx.author
    await send_menu(ctx, ProfileView(ctx.author.id, member), inventory_embed(member))


@bot.hybrid_command(name="shop", description="Open the server shop")
@commands.guild_only()
@app_commands.guild_only()
async def cmd_shop(ctx: commands.Context):
    await ctx.send(embed=shop_embed(ctx.guild.id), view=ShopView(ctx.guild.id), allowed_mentions=NO_PINGS)


# ---------------- Music (songs by name or link, and uploaded files) ----------------
AUDIO_TYPES = (".mp3", ".wav", ".ogg", ".m4a", ".flac", ".opus")
# Only these sites are opened, so nobody can make the host visit other addresses.
MUSIC_SITES = ("youtube.com", "youtu.be", "soundcloud.com", "bandcamp.com", "vimeo.com", "twitch.tv")
MAX_QUEUE = 50
PLAYLIST_LIMIT = 25
music_state = {}  # guild_id -> queue and player details, see music_data


class MusicError(Exception):
    """A message that is safe to show to the user."""


def music_data(guild_id: int) -> dict:
    data = music_state.get(guild_id)
    if data is None:
        data = music_state[guild_id] = {
            "queue": [], "now": None, "volume": 0.5, "channel": None, "task": None,
            "loading": False, "ticket": 0, "failed": 0, "searching": 0, "lock": asyncio.Lock()}
    return data


def ffmpeg_path() -> Optional[str]:
    """The host's FFmpeg, or the one that comes with the imageio-ffmpeg package."""
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except (ImportError, RuntimeError, OSError):
        return None


def deno_path() -> Optional[str]:
    """YouTube needs the Deno program. The deno package may install it outside PATH."""
    found = shutil.which("deno")
    if found:
        return found
    here = os.path.dirname(os.path.abspath(__file__))
    for path in (os.path.join(here, ".local", "bin", "deno"), os.path.expanduser("~/.local/bin/deno")):
        if os.path.isfile(path):
            return path
    try:
        import deno
        return deno.find_deno_bin()
    except Exception:  # not installed
        return None


def voice_missing() -> list:
    """Python packages that voice needs and that are not installed."""
    missing = []
    for module, package in (("nacl", "PyNaCl"), ("davey", "davey")):
        try:
            __import__(module)
        except Exception:
            missing.append(package)
    if discord.version_info[:2] < (2, 7):
        missing.append("discord.py 2.7 or newer")
    return missing


def ytdl_info(target: str, flat: bool) -> dict:
    """Blocking yt-dlp lookup. Nothing is downloaded."""
    options = {"format": "bestaudio/best", "quiet": True, "no_warnings": True, "noplaylist": True,
               "socket_timeout": 15, "playlist_items": f"1-{PLAYLIST_LIMIT}",
               "extract_flat": "in_playlist" if flat else False,
               "allowed_extractors": ["default", "-generic"]}  # never open unknown web pages
    runtime = deno_path()
    if runtime:
        options["js_runtimes"] = {"deno": {"path": runtime}}
    with yt_dlp.YoutubeDL(options) as downloader:
        return downloader.extract_info(target, download=False) or {}


async def ytdl(target: str, flat: bool) -> dict:
    return await asyncio.wait_for(asyncio.to_thread(ytdl_info, target, flat), 60)


def read_link(text: str) -> Optional[str]:
    """The link if the text is one, or None if it is a song name."""
    text = text.strip().strip("<>")
    if len(text.split()) != 1:
        return None
    if "://" not in text:
        starts = ("www.", "youtube.com/", "m.youtube.com/", "music.youtube.com/", "youtu.be/", "soundcloud.com/",
                  "open.spotify.com/")
        if not text.lower().startswith(starts):
            return None
        text = "https://" + text
    try:
        parts = urllib.parse.urlsplit(text)
        host = parts.hostname or ""
    except ValueError:
        raise MusicError("That link is not valid.") from None
    if parts.scheme.lower() not in ("http", "https") or "\\" in text or "@" in parts.netloc:
        raise MusicError("That link is not valid.")
    if host == "spotify.com" or host.endswith(".spotify.com"):
        raise MusicError("This is a Spotify link, which I cannot play. Type the song name instead.")
    if not any(host == site or host.endswith("." + site) for site in MUSIC_SITES):
        raise MusicError("I cannot play links from that site. Use YouTube, SoundCloud, Bandcamp, Vimeo or Twitch, "
                         "or type the song name.")
    return text


def make_song(entry: dict, url: Optional[str] = None, query: Optional[str] = None) -> dict:
    return {"title": str(entry.get("title") or "Unknown song")[:100], "online": True, "query": query,
            "url": url or entry.get("webpage_url") or entry.get("url"), "length": entry.get("duration")}


async def find_songs(query: str) -> list:
    """Songs for a link (a playlist gives several) or the best match for a name."""
    link = read_link(query)
    if link:
        info = await ytdl(link, True)
        if "entries" not in info:
            return [make_song(info, url=info.get("webpage_url") or link)] if info else []
        songs = [make_song(x) for x in info["entries"]
                 if x and x.get("title") not in ("[Private video]", "[Deleted video]")]
        return [song for song in songs if song["url"]][:PLAYLIST_LIMIT]
    # SoundCloud first: YouTube often blocks hosting servers. YouTube is the backup.
    for search, flat in (("scsearch1", False), ("ytsearch1", True)):
        try:
            info = await ytdl(f"{search}:{query[:200]}", flat)
        except Exception as error:
            print(f"Music search failed ({search}): {error!r}")
            continue
        entries = [x for x in info.get("entries") or [] if x]
        if entries:
            song = make_song(entries[0], query=query[:200] if search == "ytsearch1" else None)
            if song["url"]:
                return [song]
    return []


async def stream_link(song: dict) -> tuple:
    """(audio address, user agent) for a song, looked up just before it plays."""
    if not song["online"]:
        return song["url"], None
    try:
        info = await ytdl(song["url"], False)
        if info.get("entries"):
            info = info["entries"][0]
        address = info["url"]
    except Exception as error:
        if not song.get("query"):
            raise
        print(f"YouTube could not play it, trying SoundCloud: {error!r}")
        found = await ytdl(f"scsearch1:{song['query']}", False)
        matches = [x for x in found.get("entries") or [] if x and x.get("url")]
        if not matches:
            raise
        info = matches[0]
        address = info["url"]
        song.update(make_song(info))
    return address, (info.get("http_headers") or {}).get("User-Agent")


def song_length(seconds) -> str:
    if not seconds:
        return ""
    minutes, seconds = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f" `{hours}:{minutes:02}:{seconds:02}`" if hours else f" `{minutes}:{seconds:02}`"


def song_line(song: dict) -> str:
    return discord.utils.escape_markdown(song["title"]) + song_length(song.get("length"))


def now_playing_embed(song: dict) -> discord.Embed:
    text = f"{e('white_musicnote')} **{song_line(song)}**\nAdded by <@{song['by']}>"
    if song["online"]:
        text += f"\n{song['url']}"
    return simple_card("Now Playing", text, "music")


def music_embed(guild: discord.Guild) -> discord.Embed:
    data = music_data(guild.id)
    queue = "\n".join(f"{n}. {song_line(song)}" for n, song in enumerate(data["queue"][:10], 1)) or "Empty"
    if len(data["queue"]) > 10:
        queue += f"\nand {len(data['queue']) - 10} more"
    now = song_line(data["now"]) if data["now"] else ("Loading..." if data["loading"] else "Nothing")
    return simple_card("Music Panel", f"{e('white_musicnote')} **Now:** {now}\n{e('vip')} **Volume:** {int(data['volume'] * 100)}%\n"
                       f"**Queue ({len(data['queue'])}):**\n{queue}\n\nAdd songs with play <name or link>.", "music")


async def music_tell(data: dict, **message):
    if data["channel"]:
        try:
            await data["channel"].send(allowed_mentions=NO_PINGS, **message)
        except discord.HTTPException:
            pass


def start_audio(guild: discord.Guild, voice, address: str, agent: Optional[str], volume: float):
    program = ffmpeg_path()
    if not program:
        raise MusicError("FFmpeg was not found.")
    before = "-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5"
    if agent:
        before += f" -user_agent {shlex.quote(agent)}"
    loop = asyncio.get_running_loop()

    log, started = tempfile.TemporaryFile(), time.monotonic()
    data = music_data(guild.id)
    ticket = data["ticket"]

    def finished(error):  # runs in another thread
        if error:
            print(f"Music error: {error}")
        try:
            log.seek(0)
            text = log.read().decode("utf-8", "replace").strip()[-500:]
            log.close()
        except (OSError, ValueError):
            text = ""
        quick = time.monotonic() - started < 5 and bool(error or text)
        if quick and ticket == data["ticket"]:
            print(f"FFmpeg stopped early: {text}")
            reason = str(error or text.splitlines()[-1])
            reason = re.sub(r"https?://\S+", "[link]", reason)[:300]
            asyncio.run_coroutine_threadsafe(
                music_tell(data, content=st(f"The song stopped right away. Reason: {reason}")), loop)
        loop.call_soon_threadsafe(play_next, guild)

    before = "-loglevel error " + before
    source = discord.FFmpegPCMAudio(address, executable=program, before_options=before, options="-vn", stderr=log)
    try:
        voice.play(discord.PCMVolumeTransformer(source, volume=volume), after=finished)
    except discord.opus.OpusNotLoaded:  # host without the Opus library: let FFmpeg encode instead
        source.cleanup()
        voice.play(discord.FFmpegOpusAudio(address, executable=program, before_options=before,
                                           options=f"-vn -filter:a volume={volume}"), after=finished)
    except discord.ClientException:
        source.cleanup()
        raise


def play_next(guild: discord.Guild):
    data = music_data(guild.id)
    voice = guild.voice_client
    if data["loading"] or not voice or not voice.is_connected() or voice.is_playing() or voice.is_paused():
        return
    if not data["queue"]:
        data["now"] = None
        return
    data.update(loading=True, now=None)
    data["task"] = asyncio.get_running_loop().create_task(start_song(guild, data["queue"].pop(0), data["ticket"]))


async def start_song(guild: discord.Guild, song: dict, ticket: int):
    data = music_data(guild.id)
    try:
        address, agent = await stream_link(song)
        if ticket != data["ticket"]:
            return  # skipped or stopped while loading
        voice = guild.voice_client
        if not voice or not voice.is_connected():
            data["loading"] = False
            return
        start_audio(guild, voice, address, agent, data["volume"])
    except Exception as error:
        if ticket != data["ticket"]:
            return
        print(f"Could not play {song['title']}: {error!r}")
        data["loading"] = False
        data["failed"] += 1
        text = f"Could not play **{discord.utils.escape_markdown(song['title'])}**. Check the console."
        if "not a bot" in str(error):
            text = ("YouTube is blocking this bot's host. Use the song name instead of a YouTube link, "
                    "or use a SoundCloud link.")
        if data["failed"] >= 3:
            data["queue"].clear()
            data["failed"] = 0
            text += " Three songs failed in a row, so I cleared the queue."
        play_next(guild)
        return await music_tell(data, content=st(text))
    data.update(loading=False, now=song, failed=0)
    await music_tell(data, embed=now_playing_embed(song))


def reset_music(guild_id: int):
    data = music_data(guild_id)
    data["queue"].clear()
    data.update(now=None, loading=False, failed=0, ticket=data["ticket"] + 1)


def voice_problem(guild: discord.Guild, member: discord.Member) -> Optional[str]:
    if not member.voice or not member.voice.channel:
        return "You need to join a voice channel first."
    voice = guild.voice_client
    if voice and voice.channel != member.voice.channel:
        return "You need to be in my voice channel to control the music."
    return None


def play_problem(guild: discord.Guild, member: discord.Member) -> Optional[str]:
    if not member.voice or not member.voice.channel:
        return "You need to join a voice channel first."
    channel, voice = member.voice.channel, guild.voice_client
    busy = voice and (voice.is_playing() or voice.is_paused() or music_data(guild.id)["loading"])
    if busy and voice.channel != channel:
        return "You need to be in my voice channel. I am already playing there."
    perms = channel.permissions_for(guild.me)
    if not (perms.connect and perms.speak):
        return "I need the Connect and Speak permissions in your voice channel."
    if not ffmpeg_path():
        return "I need FFmpeg. Add imageio-ffmpeg to requirements.txt and restart."
    missing = voice_missing()
    if missing:
        return f"I need {', '.join(missing)} for sound. Update requirements.txt and restart."
    return None


async def join_voice(guild: discord.Guild, channel):
    voice = guild.voice_client
    if voice and voice.is_connected():
        if voice.channel != channel:
            await voice.move_to(channel)
        return
    if voice:  # a dead connection would block a new one
        await voice.disconnect(force=True)
    await channel.connect(self_deaf=True)
    if isinstance(channel, discord.StageChannel):  # on a stage the bot is silent until it is a speaker
        try:
            await guild.me.edit(suppress=False)
        except discord.HTTPException as error:
            print(f"Could not become a stage speaker: {error}")


async def music_action(guild: discord.Guild, action: str) -> str:
    """pause, resume, skip or stop. Returns the reply text."""
    data, voice = music_data(guild.id), guild.voice_client
    if not voice:
        return "I cannot do that, I am not in a voice channel."
    if action == "pause" and voice.is_playing():
        voice.pause()
        return "Paused."
    if action == "resume" and voice.is_paused():
        voice.resume()
        return "Resumed."
    if action == "skip" and data["loading"]:
        data.update(loading=False, ticket=data["ticket"] + 1)
        play_next(guild)
        return "Skipped."
    if action == "skip" and (voice.is_playing() or voice.is_paused()):
        voice.stop()  # the finished callback starts the next song
        return "Skipped."
    if action == "stop":
        reset_music(guild.id)
        await voice.disconnect()
        return "Stopped the music and left the voice channel."
    return {"pause": "Nothing is playing.", "resume": "Nothing is paused.", "skip": "Nothing to skip."}[action]


def set_volume(guild: discord.Guild, level: float) -> str:
    data, voice = music_data(guild.id), guild.voice_client
    data["volume"] = min(1.0, max(0.01, round(level, 2)))
    text = f"Volume set to {int(data['volume'] * 100)}%."
    if voice and voice.source:
        if hasattr(voice.source, "volume"):
            voice.source.volume = data["volume"]
        else:
            text += " It starts with the next song."
    return text


@bot.listen("on_voice_state_update")
async def music_left(member: discord.Member, before: discord.VoiceState, after: discord.VoiceState):
    if bot.user and member.id == bot.user.id and after.channel is None:
        await asyncio.sleep(5)  # short network reconnects keep the queue
        voice = member.guild.voice_client
        if not voice or not voice.is_connected():
            reset_music(member.guild.id)


class MusicView(IconView):
    """People in the bot's voice channel can use these buttons."""

    def __init__(self):
        super().__init__(timeout=900)
        for label, icon, fallback, action, row in (
                ("Join and Play", "resume", "▶️", "join", 0), ("Pause", "pause", "⏸️", "pause", 0),
                ("Resume", "resume", "▶️", "resume", 0), ("Skip", "white_next", "⏭️", "skip", 0),
                ("Stop", "wccrossmar", "⏹️", "stop", 1), ("Volume -", "mute", "\U0001F509", "down", 1),
                ("Volume +", "unmute", "\U0001F50A", "up", 1), ("Refresh", "Loading", "\U0001F504", "refresh", 1)):
            self.add_item(make_button(label, icon, fallback, self.handler(action), row=row))

    def handler(self, action: str):
        async def run(interaction):
            await self.control(interaction, action)
        return run

    async def control(self, interaction, action: str):
        guild, user = interaction.guild, interaction.user
        data, voice = music_data(guild.id), guild.voice_client
        if action == "refresh":
            return await interaction.response.edit_message(embed=music_embed(guild))
        if not user.voice or not user.voice.channel:
            return await say(interaction, "Join a voice channel first.")
        if voice and voice.channel != user.voice.channel:
            return await say(interaction, "Join my voice channel to control the music.")
        await interaction.response.defer()
        if action == "join":
            if not data["queue"] and not voice:
                return await say(interaction, "The queue is empty. Use play with a song name or link first.")
            problem = play_problem(guild, user)
            if problem:
                return await say(interaction, problem)
            try:
                async with data["lock"]:
                    await join_voice(guild, user.voice.channel)
            except Exception as error:  # missing voice libraries, permissions or network
                print(f"Voice connect failed: {error!r}")
                return await say(interaction, VOICE_FAILED)
            data["channel"] = interaction.channel
            play_next(guild)
        elif action in ("up", "down"):
            set_volume(guild, max(0.1, data["volume"] + (0.1 if action == "up" else -0.1)))
        else:
            text = await music_action(guild, action)
            if not voice:
                return await say(interaction, text)
        await interaction.edit_original_response(embed=music_embed(guild))


VOICE_FAILED = ("I could not join your voice channel. Check my permissions, requirements.txt "
                "(discord.py[voice]) and the console.")


@bot.hybrid_command(name="play", description="Play a song by name or link")
@commands.guild_only()
@app_commands.guild_only()
@app_commands.describe(query="Song name, or a YouTube / SoundCloud link")
async def cmd_play(ctx: commands.Context, *, query: Optional[str] = None):
    if not query:
        return await ctx.send(st("Use play followed by a song name or link."), ephemeral=True)
    problem = "I need yt-dlp. Add it to requirements.txt and restart." if yt_dlp is None else play_problem(ctx.guild, ctx.author)
    if problem:
        return await ctx.send(st(problem), ephemeral=True)
    data = music_data(ctx.guild.id)
    if data["searching"] >= 3:
        return await ctx.send(st("Please wait, I am still searching for other songs."), ephemeral=True)
    data["searching"] += 1  # counted before any await, so spam cannot start many searches
    try:
        await ctx.defer()
        songs = await find_songs(query)
    except MusicError as error:
        return await ctx.send(st(str(error)), ephemeral=True)
    except Exception as error:
        print(f"Music lookup failed: {error!r}")
        return await ctx.send(st("Could not load that song. The site may be blocking the host. Check the console."),
                              ephemeral=True)
    finally:
        data["searching"] -= 1
    if not songs:
        return await ctx.send(st("I could not find that song."), ephemeral=True)
    async with data["lock"]:
        problem = play_problem(ctx.guild, ctx.author)  # things can change during the search
        if problem:
            return await ctx.send(st(problem), ephemeral=True)
        free = MAX_QUEUE - len(data["queue"])
        if free <= 0:
            return await ctx.send(st("The queue is full."), ephemeral=True)
        try:
            await join_voice(ctx.guild, ctx.author.voice.channel)
        except Exception as error:
            print(f"Voice connect failed: {error!r}")
            return await ctx.send(st(VOICE_FAILED), ephemeral=True)
        songs = [{**song, "by": ctx.author.id} for song in songs[:free]]
        data["queue"].extend(songs)
        data["channel"] = ctx.channel
    if len(songs) > 1:
        text = f"Added **{len(songs)} songs** to the queue."
    else:
        text = f"Added **{song_line(songs[0])}** to the queue (number {len(data['queue'])})."
    await ctx.send(st(text), allowed_mentions=NO_PINGS)
    play_next(ctx.guild)


async def music_command(ctx: commands.Context, action: str):
    problem = voice_problem(ctx.guild, ctx.author)
    if problem:
        return await ctx.send(st(problem), ephemeral=True)
    data = music_data(ctx.guild.id)
    data["channel"] = ctx.channel
    await ctx.defer()
    await ctx.send(st(await music_action(ctx.guild, action)))


@bot.hybrid_command(name="skip", description="Skip to the next song")
@commands.guild_only()
@app_commands.guild_only()
async def cmd_skip(ctx: commands.Context):
    await music_command(ctx, "skip")


@bot.hybrid_command(name="pause", description="Pause the music")
@commands.guild_only()
@app_commands.guild_only()
async def cmd_pause(ctx: commands.Context):
    await music_command(ctx, "pause")


@bot.hybrid_command(name="resume", description="Resume the music")
@commands.guild_only()
@app_commands.guild_only()
async def cmd_resume(ctx: commands.Context):
    await music_command(ctx, "resume")


@bot.hybrid_command(name="stop", description="Stop the music and leave the voice channel", aliases=["leave"])
@commands.guild_only()
@app_commands.guild_only()
async def cmd_stop(ctx: commands.Context):
    await music_command(ctx, "stop")


@bot.hybrid_command(name="volume", description="Set the music volume from 1 to 100")
@commands.guild_only()
@app_commands.guild_only()
async def cmd_volume(ctx: commands.Context, level: int):
    problem = voice_problem(ctx.guild, ctx.author)
    if not problem and not 1 <= level <= 100:
        problem = "Choose a volume from 1 to 100."
    if problem:
        return await ctx.send(st(problem), ephemeral=True)
    await ctx.send(st(set_volume(ctx.guild, level / 100)))


@bot.hybrid_command(name="queue", description="Show the song queue")
@commands.guild_only()
@app_commands.guild_only()
async def cmd_queue(ctx: commands.Context):
    await ctx.send(embed=music_embed(ctx.guild), allowed_mentions=NO_PINGS)


@bot.hybrid_command(name="nowplaying", description="Show the current song", aliases=["np"])
@commands.guild_only()
@app_commands.guild_only()
async def cmd_nowplaying(ctx: commands.Context):
    song = music_data(ctx.guild.id)["now"]
    if not song or not ctx.guild.voice_client:
        return await ctx.send(st("Nothing is playing."), ephemeral=True)
    await ctx.send(embed=now_playing_embed(song), allowed_mentions=NO_PINGS)


@bot.hybrid_command(name="panel", description="Music buttons. Attach an audio file to add it", aliases=["music-panel"])
@commands.guild_only()
@app_commands.guild_only()
async def cmd_music_panel(ctx: commands.Context, file: Optional[discord.Attachment] = None):
    if file:
        voice = ctx.guild.voice_client
        if not ctx.author.voice or (voice and voice.channel != ctx.author.voice.channel):
            return await ctx.send(st("Join my voice channel (or any voice channel if I am not in one) first."), ephemeral=True)
        if not file.filename.lower().endswith(AUDIO_TYPES) or file.size > 25 * 1024 * 1024:
            return await ctx.send(st("Attach an audio file (mp3, wav, ogg, m4a, flac, opus) up to 25 MB."), ephemeral=True)
        data = music_data(ctx.guild.id)
        if len(data["queue"]) >= MAX_QUEUE:
            return await ctx.send(st("The queue is full."), ephemeral=True)
        data["queue"].append({"title": file.filename[:80], "url": file.url, "online": False, "query": None,
                              "length": None, "by": ctx.author.id})
        data["channel"] = ctx.channel
        if voice:
            play_next(ctx.guild)
    await ctx.send(embed=music_embed(ctx.guild), view=MusicView(), allowed_mentions=NO_PINGS)


# ---------------- Settings, logs and dashboard ----------------
INBOX_LABELS = [("Report channel", "report", "Warning"), ("Suggestion channel", "suggest", "vip"),
                ("Feedback channel", "feedback", "zheart")]
LOG_TYPES = [("Deleted messages", "delete", "white_trash"), ("Edited messages", "edit", "rename"),
             ("Member joins", "join", "greet"), ("Member leaves", "leave", "disabled"),
             ("Bans and unbans", "ban", "banuser"), ("Voice activity", "voice", "music"),
             ("Role changes", "roles", "reactionrole"), ("Nickname changes", "nick", "rename"),
             ("Channel changes", "channels", "page"), ("Moderation actions", "mod", "moderation"),
             ("Automod actions", "automod", "automod"), ("Ticket activity", "ticket", "ticket")]


class ChannelConfigView(OwnerView):
    """Choose one or more items, then choose their channel. Used by settings and logs-config."""

    def __init__(self, owner_id: int, guild_id: int, key: str, title: str, items: list):
        super().__init__(owner_id, "manage_guild")
        self.guild_id, self.key, self.title, self.items = guild_id, key, title, items
        self.selected = []
        self.add_choice("1. Choose what to set (you can pick several)", items, self.pick_items, row=0, many=True)
        self.add_channel_select("2. Choose the channel for them", self.pick_channel, row=1)
        self.add_button("Turn Off Selected", "disabled", "\U0001F515", self.turn_off, style=discord.ButtonStyle.danger, row=2)
        self.add_button("Send Test", "live", "\U0001F4E2", self.send_test, style=discord.ButtonStyle.success, row=2)
        if key == "inbox":
            self.add_button("Change Prefix", "developer", "⌨️", self.change_prefix, row=2)

    def embed(self) -> discord.Embed:
        cfg = get_setting(self.guild_id, self.key) or {}
        lines = [f"{e(icon)} **{label}:** " + (f"<#{cfg[value]}>" if cfg.get(value) else "Off")
                 for label, value, icon in self.items]
        names = [l for l, v, _ in self.items if v in self.selected]
        chosen = ", ".join(names) if names else "Nothing yet"
        return simple_card(self.title, "\n".join(lines) + f"\n\nSelected: **{chosen}**\n"
                           "Pick items in step 1, then a channel in step 2. Changes save immediately. "
                           "Press Send Test to check that I can post there.", "gears")

    async def pick_items(self, interaction, values):
        self.selected = list(values)
        await interaction.response.edit_message(embed=self.embed())

    async def set_value(self, interaction, channel_id):
        if not self.selected:
            return await say(interaction, "Choose what to set in step 1 first.")
        cfg = get_setting(self.guild_id, self.key) or {}
        for value in self.selected:
            cfg[value] = channel_id
        set_setting(self.guild_id, self.key, cfg)
        await interaction.response.edit_message(embed=self.embed())

    async def pick_channel(self, interaction, channel_id):
        channel = interaction.guild.get_channel(channel_id)
        if not channel or not can_post(channel):
            return await say(interaction, "I need View Channel, Send Messages and Embed Links there.")
        await self.set_value(interaction, channel_id)

    async def turn_off(self, interaction):
        await self.set_value(interaction, None)

    async def send_test(self, interaction):
        cfg = get_setting(self.guild_id, self.key) or {}
        wanted = self.selected or [v for _, v, _ in self.items]
        results, done = [], set()
        for label, value, icon in self.items:
            channel = interaction.guild.get_channel(cfg.get(value) or 0)
            if value not in wanted or not channel or channel.id in done:
                continue
            done.add(channel.id)
            try:
                await channel.send(embed=simple_card("Test Message", f"This is a test for **{label}**. If you can read this, it works.", icon))
                results.append(f"{channel.mention}: sent")
            except discord.HTTPException:
                results.append(f"{channel.mention}: I cannot send there. Give me View Channel, Send Messages and Embed Links.")
        await say(interaction, "\n".join(results) if results else "Nothing to test. Set a channel first.")

    async def change_prefix(self, interaction):
        async def submit(i, v):
            value = v["prefix"]
            if not 1 <= len(value) <= 5 or any(c.isspace() for c in value) or value.startswith(("/", "@", "#")):
                return await say(i, "Use 1 to 5 characters, no spaces, not starting with / @ or #.")
            set_setting(i.guild_id, "prefix", {"value": value})
            await say(i, f"Prefix set to `{value}`")
        await interaction.response.send_modal(FormModal("Change Prefix", [("prefix", "New prefix", {"max_length": 5})], submit))


@admin_command("settings", "Open the bot settings menu")
async def cmd_settings(ctx: commands.Context):
    view = ChannelConfigView(ctx.author.id, ctx.guild.id, "inbox", "Bot Settings", INBOX_LABELS)
    await send_menu(ctx, view, view.embed())


@admin_command("logs-config", "Choose channels for server logs")
async def cmd_logs_config(ctx: commands.Context):
    view = ChannelConfigView(ctx.author.id, ctx.guild.id, "server_logs", "Log Settings", LOG_TYPES)
    await send_menu(ctx, view, view.embed())


async def server_log(guild: discord.Guild, kind: str, title: str, text: str, icon: str):
    cfg = get_setting(guild.id, "server_logs") or {}
    channel = guild.get_channel(cfg.get(kind) or 0)
    if channel:
        try:
            await channel.send(embed=simple_card(title, text, icon), allowed_mentions=NO_PINGS)
        except discord.HTTPException as error:
            print(f"Log failed: {error}")


snipes = {}  # channel_id -> (author, content, time) of the last deleted message


@bot.listen("on_message_delete")
async def log_delete(message: discord.Message):
    if message.guild and not message.author.bot:
        snipes[message.channel.id] = (message.author, message.content, time.time())
        await server_log(message.guild, "delete", "Message Deleted",
                         f"By {message.author.mention} in {message.channel.mention}\n{message.content[:1500] or '(no text)'}", "white_trash")


@bot.listen("on_raw_message_delete")
async def log_delete_uncached(payload: discord.RawMessageDeleteEvent):
    if payload.cached_message is None and payload.guild_id:  # old message the bot never saw
        guild = bot.get_guild(payload.guild_id)
        if guild:
            await server_log(guild, "delete", "Message Deleted",
                             f"In <#{payload.channel_id}>\nThe message was too old for me to show its text.", "white_trash")


@bot.listen("on_raw_bulk_message_delete")
async def log_bulk_delete(payload: discord.RawBulkMessageDeleteEvent):
    guild = bot.get_guild(payload.guild_id) if payload.guild_id else None
    if guild:
        await server_log(guild, "delete", "Messages Purged", f"{len(payload.message_ids)} messages deleted in <#{payload.channel_id}>", "white_trash")


@bot.listen("on_message_edit")
async def log_edit(before: discord.Message, after: discord.Message):
    if before.guild and not before.author.bot and before.content != after.content:
        await server_log(before.guild, "edit", "Message Edited",
                         f"By {before.author.mention} in {before.channel.mention}\n**Before:** {before.content[:900]}\n"
                         f"**After:** {after.content[:900]}", "rename")


@bot.listen("on_member_join")
async def log_join(member: discord.Member):
    await server_log(member.guild, "join", "Member Joined",
                     f"{member.mention} (`{member.id}`)\nAccount created <t:{int(member.created_at.timestamp())}:R>", "greet")


@bot.listen("on_member_remove")
async def log_leave(member: discord.Member):
    await server_log(member.guild, "leave", "Member Left", f"{member.mention} (`{member.id}`)", "disabled")


@bot.listen("on_member_ban")
async def log_ban(guild: discord.Guild, user: discord.User):
    await server_log(guild, "ban", "User Banned", f"<@{user.id}> (`{user.id}`)", "banuser")


@bot.listen("on_member_unban")
async def log_unban(guild: discord.Guild, user: discord.User):
    await server_log(guild, "ban", "User Unbanned", f"<@{user.id}> (`{user.id}`)", "Enabled")


@bot.listen("on_member_update")
async def log_member_update(before: discord.Member, after: discord.Member):
    if before.nick != after.nick:
        await server_log(after.guild, "nick", "Nickname Changed",
                         f"{after.mention}\n**Before:** {before.nick or before.name}\n**After:** {after.nick or after.name}", "rename")
    gained = [r.mention for r in after.roles if r not in before.roles]
    lost = [r.mention for r in before.roles if r not in after.roles]
    if gained or lost:
        text = f"{after.mention}\n" + (f"**Added:** {', '.join(gained)}\n" if gained else "") + (f"**Removed:** {', '.join(lost)}" if lost else "")
        await server_log(after.guild, "roles", "Roles Changed", text, "reactionrole")


@bot.listen("on_voice_state_update")
async def log_voice(member: discord.Member, before: discord.VoiceState, after: discord.VoiceState):
    if before.channel == after.channel:
        return
    if before.channel and after.channel:
        text = f"{member.mention} moved from {before.channel.mention} to {after.channel.mention}"
    elif after.channel:
        text = f"{member.mention} joined {after.channel.mention}"
    else:
        text = f"{member.mention} left {before.channel.mention}"
    await server_log(member.guild, "voice", "Voice Activity", text, "music")


@bot.listen("on_guild_channel_create")
async def log_channel_create(channel: discord.abc.GuildChannel):
    await server_log(channel.guild, "channels", "Channel Created", f"{channel.mention} (`{channel.name}`)", "page")


@bot.listen("on_guild_channel_delete")
async def log_channel_delete(channel: discord.abc.GuildChannel):
    await server_log(channel.guild, "channels", "Channel Deleted", f"`#{channel.name}`", "white_trash")


DASHBOARD_PAGES = [("Overview", "overview", "gears"), ("Setup status", "status", "page"), ("Statistics", "stats", "latency")]


def dashboard_embed(guild: discord.Guild, page: str) -> discord.Embed:
    if page == "status":
        checks = [("Welcome message", "welcome", "greetset"), ("Leave message", "leave", "greetset"),
                  ("Boost message", "boost", "greetset"), ("Tickets", "ticket", "ticketsetup"),
                  ("Recruit message", "recruiting", "recruitset"), ("Announcements", "announce", "announceset"),
                  ("Role logs", "role_logs", "rolelogs"), ("Report and suggestions", "inbox", "settings"),
                  ("Server logs", "server_logs", "logs-config"), ("Automod", "automod", "automod-setup"), ("AI chat", "ai", "ai chat")]
        text = "\n".join(f"{e('Tick' if get_setting(guild.id, key) else 'disabled')} **{label}** | `{command}`"
                         for label, key, command in checks) + "\n\nA tick means settings are saved."
    elif page == "stats":
        def count(table):
            return run_sql(f"SELECT COUNT(*) FROM {table} WHERE guild_id=?", guild.id)[0][0]
        text = (f"{e('ticket')} **Tickets:** {count('tickets')}\n{e('friends')} **Recruits:** {count('recruits')}\n"
                f"{e('page')} **Tags:** {count('tags')}\n{e('Warning')} **Warnings:** {count('warnings')}\n"
                f"{e('giftbox')} **Shop items:** {count('shop_items')}")
    else:
        text = (f"{e('family')} **Members:** {guild.member_count}\n{e('page')} **Channels:** {len(guild.channels)}\n"
                f"{e('reactionrole')} **Roles:** {len(guild.roles) - 1}\n{e('latency')} **Ping:** {round(bot.latency * 1000)} ms")
    return simple_card("Dashboard", text, "gears")


@admin_command("dashboard", "Open the server dashboard")
async def cmd_dashboard(ctx: commands.Context):
    view = OwnerView(ctx.author.id, "manage_guild")

    async def change(interaction, values):
        await interaction.response.edit_message(embed=dashboard_embed(interaction.guild, values[0]))

    async def open_config(interaction, key, title, items):
        menu = ChannelConfigView(interaction.user.id, interaction.guild_id, key, title, items)
        await interaction.response.send_message(embed=menu.embed(), view=menu, ephemeral=True)

    async def settings_button(interaction):
        await open_config(interaction, "inbox", "Bot Settings", INBOX_LABELS)

    async def logs_button(interaction):
        await open_config(interaction, "server_logs", "Log Settings", LOG_TYPES)

    view.add_choice("Choose a dashboard page", DASHBOARD_PAGES, change, row=0)
    view.add_button("Settings", "gears", "⚙️", settings_button, row=1)
    view.add_button("Logs", "page", "\U0001F4CB", logs_button, row=1)
    await send_menu(ctx, view, dashboard_embed(ctx.guild, "overview"))


# ---------------- Automod ----------------
AUTOMOD_RULES = [("Block invite links", "invites", "banuser"), ("Block all links", "links", "global"),
                 ("Anti spam (6 messages in 5s)", "spam", "mute"), ("Mass mentions (5 or more)", "mentions", "Warning"),
                 ("Blocked words", "words", "wccrossmar"), ("Too many capitals (70%+)", "caps", "vip"),
                 ("Emoji spam (10 or more)", "emojis", "TADAA"), ("@everyone and @here", "everyone", "live"),
                 ("Repeated characters (10+)", "repeat", "limit")]
AUTOMOD_ACTIONS = [("Delete the message only", "delete", "white_trash"), ("Delete and warn the member", "warn", "Warning"),
                   ("Delete and mute for 5 minutes", "timeout", "mute")]
INVITE_RE = re.compile(r"(discord\.gg/|discord(app)?\.com/invite/)\S+", re.IGNORECASE)
LINK_RE = re.compile(r"https?://\S+", re.IGNORECASE)
EMOJI_COUNT_RE = re.compile(r"<a?:\w+:\d+>|[\U0001F300-\U0001FAFF\u2600-\u27BF]")
REPEAT_RE = re.compile(r"(\S)\1{9,}")
spam_tracker = {}


def automod_default() -> dict:
    return {"enabled": False, "rules": [], "words": [], "action": "delete", "exempt_roles": [], "include_staff": False}


def automod_reason(text: str, mention_count: int, cfg: dict) -> Optional[str]:
    rules = cfg.get("rules", [])
    if "invites" in rules and INVITE_RE.search(text):
        return "invite links are not allowed"
    if "links" in rules and LINK_RE.search(text):
        return "links are not allowed"
    if "mentions" in rules and mention_count >= 5:
        return "too many mentions"
    if "everyone" in rules and re.search(r"@(everyone|here)\b", text):
        return "do not ping everyone"
    if "caps" in rules:
        letters = [c for c in text if c.isalpha()]
        if len(letters) >= 10 and sum(c.isupper() for c in letters) / len(letters) >= 0.7:
            return "too many capital letters"
    if "emojis" in rules and len(EMOJI_COUNT_RE.findall(text)) >= 10:
        return "too many emojis"
    if "repeat" in rules and REPEAT_RE.search(text):
        return "too many repeated characters"
    if "words" in rules:
        for word in cfg.get("words", []):
            if re.search(rf"(?<!\w){re.escape(word)}(?!\w)", text, re.IGNORECASE):
                return "that word is not allowed"
    return None


def is_spam(key: tuple, now: float) -> bool:
    recent = [t for t in spam_tracker.get(key, []) if now - t < 5] + [now]
    spam_tracker[key] = recent
    return len(recent) >= 6


def automod_exempt(message: discord.Message, cfg: dict) -> bool:
    if any(r.id in cfg.get("exempt_roles", []) for r in message.author.roles):
        return True
    # staff are skipped unless Test Mode is on (admins testing their own rules would see nothing otherwise)
    return not cfg.get("include_staff") and message.channel.permissions_for(message.author).manage_messages


def automod_check(message: discord.Message) -> Optional[str]:
    if not message.guild or message.author.bot or not isinstance(message.author, discord.Member):
        return None
    cfg = get_setting(message.guild.id, "automod")
    if not cfg or not cfg.get("enabled") or automod_exempt(message, cfg):
        return None
    mentions = len(set(message.raw_mentions)) + len(set(message.raw_role_mentions))
    return automod_reason(message.content, mentions, cfg)


async def punish(message: discord.Message, reason: str):
    cfg = get_setting(message.guild.id, "automod") or automod_default()
    action, member = cfg.get("action", "delete"), message.author
    extra = ""
    try:
        await message.delete()
    except discord.HTTPException as error:
        print(f"Automod could not delete: {error}")
        return
    if action == "warn":
        run_sql("INSERT INTO warnings (guild_id, user_id, mod_id, reason) VALUES (?, ?, ?, ?)",
                message.guild.id, member.id, bot.user.id, f"Automod: {reason}"[:500])
        log_case(message.guild.id, member.id, bot.user.id, "warn", f"Automod: {reason}")
        extra = " You were warned."
    elif action == "timeout":
        try:
            await member.timeout(timedelta(minutes=5), reason=f"Automod: {reason}")
            log_case(message.guild.id, member.id, bot.user.id, "mute", f"Automod: {reason}")
            extra = " You were muted for 5 minutes."
        except discord.HTTPException:
            extra = ""  # cannot mute admins or members above me
    try:
        await message.channel.send(st(f"That message was removed, {member.mention}: {reason}.{extra}"),
                                   delete_after=6, allowed_mentions=discord.AllowedMentions(users=[member], everyone=False, roles=False))
    except discord.HTTPException:
        pass
    await server_log(message.guild, "automod", "Automod Action",
                     f"{member.mention} in {message.channel.mention}: **{reason}**\nAction: {action}\n{message.content[:500] or '(no text)'}", "automod")


@bot.listen("on_message")
async def automod_message(message: discord.Message):
    reason = automod_check(message)
    if not reason and message.guild and not message.author.bot and isinstance(message.author, discord.Member):
        cfg = get_setting(message.guild.id, "automod") or {}
        if (cfg.get("enabled") and "spam" in cfg.get("rules", []) and not automod_exempt(message, cfg)
                and is_spam((message.guild.id, message.author.id), time.monotonic())):
            reason = "please stop spamming"
    if reason:
        await punish(message, reason)


@bot.listen("on_message_edit")
async def automod_edit(before: discord.Message, after: discord.Message):
    if before.content != after.content:
        reason = automod_check(after)
        if reason:
            await punish(after, reason)


class AutomodView(OwnerView):
    def __init__(self, owner_id: int, guild_id: int):
        super().__init__(owner_id, "manage_guild")
        self.guild_id = guild_id
        self.build()

    def cfg(self) -> dict:
        return {**automod_default(), **(get_setting(self.guild_id, "automod") or {})}

    def build(self):
        """Rebuilt after every change so the menus show what is currently saved."""
        cfg = self.cfg()
        self.clear_items()
        rules = discord.ui.Select(placeholder="1. Choose which rules are active", row=0, min_values=0, max_values=len(AUTOMOD_RULES), options=[
            discord.SelectOption(label=l, value=v, emoji=icon_of(i, "▫️"), default=v in cfg["rules"]) for l, v, i in AUTOMOD_RULES])
        rules.callback = lambda interaction: self.pick_rules(interaction, rules.values)
        self.add_item(rules)
        action = discord.ui.Select(placeholder="2. What should happen to rule breakers?", row=1, options=[
            discord.SelectOption(label=l, value=v, emoji=icon_of(i, "▫️"), default=v == cfg["action"]) for l, v, i in AUTOMOD_ACTIONS])
        action.callback = lambda interaction: self.update(interaction, action=action.values[0])
        self.add_item(action)
        roles = discord.ui.RoleSelect(placeholder="3. Roles that are never checked (optional)", row=2, min_values=0, max_values=10)
        roles.callback = lambda interaction: self.update(interaction, exempt_roles=[r.id for r in roles.values])
        self.add_item(roles)
        self.add_button("Enable", "Enabled", "\U0001F514", self.enable, style=discord.ButtonStyle.success, row=3)
        self.add_button("Disable", "disabled", "\U0001F515", self.disable, style=discord.ButtonStyle.danger, row=3)
        self.add_button("Blocked Words", "rename", "\U0001F4DD", self.edit_words, row=3)
        self.add_button("Staff Test Mode: " + ("On" if cfg["include_staff"] else "Off"), "security", "\U0001F6E1", self.toggle_staff,
                        style=discord.ButtonStyle.primary if cfg["include_staff"] else discord.ButtonStyle.secondary, row=3)

    def embed(self) -> discord.Embed:
        cfg = self.cfg()
        lines = [f"{e('Enabled' if value in cfg['rules'] else 'disabled')} {label}" for label, value, _ in AUTOMOD_RULES]
        action = next(l for l, v, _ in AUTOMOD_ACTIONS if v == cfg["action"])
        exempt = ", ".join(f"<@&{r}>" for r in cfg["exempt_roles"]) or "None"
        staff = ("**Staff Test Mode is ON.** Staff are checked too, so you can test the rules yourself. Turn it off when done."
                 if cfg["include_staff"] else "Staff with Manage Messages are not checked. Turn on Staff Test Mode to test the rules yourself.")
        return simple_card("Automod Setup", f"**Status:** {'On' if cfg['enabled'] else 'Off'}\n" + "\n".join(lines) +
                           f"\n\n**Action:** {action}\n**Exempt roles:** {exempt}\nBlocked words saved: {len(cfg['words'])}\n{staff}", "automod")

    async def update(self, interaction, **changes):
        cfg = self.cfg()
        cfg.update(changes)
        set_setting(self.guild_id, "automod", cfg)
        self.build()
        await interaction.response.edit_message(embed=self.embed(), view=self)

    async def pick_rules(self, interaction, values):
        await self.update(interaction, rules=list(values))

    async def toggle_staff(self, interaction):
        await self.update(interaction, include_staff=not self.cfg()["include_staff"])

    async def enable(self, interaction):
        cfg = self.cfg()
        if not cfg["rules"]:
            return await say(interaction, "Choose at least one rule first.")
        if not interaction.guild.me.guild_permissions.manage_messages:
            return await say(interaction, "I need the Manage Messages permission.")
        if cfg["action"] == "timeout" and not interaction.guild.me.guild_permissions.moderate_members:
            return await say(interaction, "I need the Moderate Members permission to mute.")
        await self.update(interaction, enabled=True)

    async def disable(self, interaction):
        await self.update(interaction, enabled=False)

    async def edit_words(self, interaction):
        async def submit(i, v):
            words = list(dict.fromkeys(w.strip().lower() for w in re.split(r"[,\n]", v["words"]) if w.strip()))
            await self.update(i, words=words[:100])
        await interaction.response.send_modal(FormModal("Blocked Words", [
            ("words", "Words, separated by commas", {"long": True, "required": False, "max_length": 2000,
                                                    "default": ", ".join(self.cfg()["words"])})], submit))


@admin_command("automod-setup", "Open the automod setup menu")
async def cmd_automod_setup(ctx: commands.Context):
    view = AutomodView(ctx.author.id, ctx.guild.id)
    await send_menu(ctx, view, view.embed())


# ---------------- Panel builder (verify, rules, roles, apply, reaction roles, VC) ----------------
PANEL_TYPES = {
    "verify": {"title": "Verification", "icon": "security", "text": "Press the button below to get verified.", "role": "one"},
    "rules": {"title": "Server Rules", "icon": "page", "text": "1. Be respectful.\n2. No spam.\n3. Follow staff instructions.", "role": "optional"},
    "roles": {"title": "Role Menu", "icon": "reactionrole", "text": "Choose your roles from the menu below.", "role": "many"},
    "colors": {"title": "Color Roles", "icon": "vip", "text": "Choose one color from the menu below.", "role": "many"},
    "apply": {"title": "Applications", "icon": "staff", "text": "Press Apply to fill in the form.", "role": "optional"},
    "reaction": {"title": "Reaction Roles", "icon": "reactionrole", "text": "React to get a role.", "role": None},
    "vc": {"title": "Voice Channel Panel", "icon": "bitrate", "text": "Create your own voice channel and control it with these buttons.", "role": None},
}
DEFAULT_QUESTIONS = "How old is your account on this server?\nWhy do you want to join?\nHow active are you?"


def parse_reaction_lines(text: str, guild: discord.Guild) -> tuple:
    """Lines look like: <emoji> <role name or mention>. Returns (pairs, error)."""
    pairs = []
    for line in filter(None, (x.strip() for x in text.splitlines())):
        parts = line.split(maxsplit=1)
        if len(parts) != 2:
            return None, f"Write an emoji, a space, then the role: `{line[:50]}`"
        emoji, wanted = use_server_emojis(parts[0], guild), parts[1].strip()
        found = re.fullmatch(r"<@&(\d+)>|(\d{15,25})", wanted)
        role = guild.get_role(int(found.group(1) or found.group(2))) if found else \
            discord.utils.get(guild.roles, name=wanted.lstrip("@"))
        if not role:
            return None, f"Role not found: `{wanted[:50]}`"
        if emoji.startswith(":") or (emoji.isascii() and not emoji.startswith("<")):
            return None, f"`{emoji[:30]}` is not an emoji I can use."
        if any(p[0] == emoji or p[1] == role.id for p in pairs):
            return None, "Use each emoji and role only once."
        pairs.append([emoji, role.id])
    if not 1 <= len(pairs) <= 10:
        return None, "Add 1 to 10 lines."
    return pairs, None


class PanelBuilderView(OwnerView):
    def __init__(self, owner_id: int, kind: str):
        super().__init__(owner_id, "manage_guild")
        self.kind, self.info = kind, PANEL_TYPES[kind]
        self.channel_id, self.review_id = None, None
        self.role_ids, self.pairs = [], []
        self.title_text, self.body = self.info["title"], self.info["text"]
        self.questions = DEFAULT_QUESTIONS
        self.add_channel_select("Channel for the panel", self.pick_channel, row=0)
        role_mode = self.info["role"]
        if role_mode:
            many = role_mode == "many"
            hint = "Roles members can choose" if many else ("Role to give" if role_mode == "one" else "Role to give (optional)")
            select = discord.ui.RoleSelect(placeholder=hint, row=1, min_values=0 if role_mode == "optional" else 1,
                                           max_values=25 if many else 1)

            async def roles_chosen(interaction):
                self.role_ids = [r.id for r in select.values]
                await interaction.response.edit_message(embed=self.preview())
            select.callback = roles_chosen
            self.add_item(select)
        if kind == "apply":
            self.add_channel_select("Private channel for applications", self.pick_review, row=2)
        self.add_button("Edit Text", "rename", "\U0001F4DD", self.edit_text, style=discord.ButtonStyle.primary, row=3)
        if kind == "apply":
            self.add_button("Questions", "page", "❓", self.edit_questions, row=3)
        if kind == "reaction":
            self.add_button("Emoji Roles", "reactionrole", "\U0001F3AD", self.edit_pairs, row=3)
        self.add_button("Post Panel", "Tick", "✅", self.post, style=discord.ButtonStyle.success, row=3)

    def preview(self) -> discord.Embed:
        lines = [f"**Panel channel:** {f'<#{self.channel_id}>' if self.channel_id else 'Not selected'}"]
        if self.info["role"]:
            lines.append("**Roles:** " + (" ".join(f"<@&{r}>" for r in self.role_ids) or "None selected"))
        if self.kind == "apply":
            lines.append(f"**Review channel:** {f'<#{self.review_id}>' if self.review_id else 'Not selected'}")
            lines.append(f"**Questions:**\n{self.questions}")
        if self.kind == "reaction":
            lines.append("**Emoji roles:**\n" + ("\n".join(f"{a} <@&{b}>" for a, b in self.pairs) or "None added"))
        lines.append(f"\n**Panel title:** {self.title_text}\n{self.body[:1500]}")
        return simple_card(f"{self.info['title']} Setup", "\n".join(lines), self.info["icon"])

    async def pick_channel(self, interaction, channel_id):
        self.channel_id = channel_id
        await interaction.response.edit_message(embed=self.preview())

    async def pick_review(self, interaction, channel_id):
        self.review_id = channel_id
        await interaction.response.edit_message(embed=self.preview())

    async def edit_text(self, interaction):
        async def submit(i, v):
            self.title_text = v["title"]
            self.body = format_text(v["body"], i.guild)
            await i.response.edit_message(embed=self.preview())
        await interaction.response.send_modal(FormModal("Panel Text", [
            ("title", "Title", {"default": self.title_text, "max_length": 100}),
            ("body", "Message", {"default": self.body, "long": True, "max_length": 3000})], submit))

    async def edit_questions(self, interaction):
        async def submit(i, v):
            questions = [q.strip() for q in v["questions"].splitlines() if q.strip()]
            if not 1 <= len(questions) <= 5:
                return await say(i, "Add 1 to 5 questions, one per line.")
            self.questions = "\n".join(q[:200] for q in questions)
            await i.response.edit_message(embed=self.preview())
        await interaction.response.send_modal(FormModal("Application Questions", [
            ("questions", "One question per line (max 5)", {"default": self.questions, "long": True})], submit))

    async def edit_pairs(self, interaction):
        async def submit(i, v):
            pairs, error = parse_reaction_lines(v["pairs"], i.guild)
            if error:
                return await say(i, error)
            self.pairs = pairs
            await i.response.edit_message(embed=self.preview())
        current = "\n".join(f"{a} {b}" for a, b in self.pairs)
        await interaction.response.send_modal(FormModal("Emoji Roles", [
            ("pairs", "Each line: emoji, space, role name", {"default": current, "long": True})], submit))

    async def post(self, interaction):
        guild = interaction.guild
        channel = guild.get_channel(self.channel_id or 0)
        if not channel or not can_post(channel):
            return await say(interaction, "Choose a channel where I can send embeds.")
        role_ids = [b for _, b in self.pairs] if self.kind == "reaction" else self.role_ids
        if (self.info["role"] in ("one", "many") or self.kind == "reaction") and not role_ids:
            return await say(interaction, "Choose the role or roles first.")
        for role_id in role_ids:
            problem = role_problem(guild, guild.get_role(role_id), interaction.user)
            if problem:
                return await say(interaction, problem)
        review = guild.get_channel(self.review_id or 0)
        if self.kind == "apply" and not (review and can_post(review)):
            return await say(interaction, "Choose a private review channel where I can send embeds.")
        if self.kind == "reaction":
            perms = channel.permissions_for(guild.me)
            if not (perms.add_reactions and perms.read_message_history):
                return await say(interaction, "I need Add Reactions and Read Message History there.")
        await interaction.response.defer(ephemeral=True)

        data = {"roles": role_ids}
        body = self.body
        items = []
        if self.kind == "verify":
            items = [make_button("Verify", "Tick", "✅", custom_id="x:verify:go", style=discord.ButtonStyle.success)]
        elif self.kind == "rules":
            if role_ids:
                items = [make_button("I Accept", "Tick", "✅", custom_id="x:rules:go", style=discord.ButtonStyle.success)]
        elif self.kind in ("roles", "colors"):
            roles = [guild.get_role(r) for r in role_ids]
            items = [discord.ui.Select(
                custom_id=f"x:{self.kind}:pick", placeholder="Choose a color" if self.kind == "colors" else "Choose your roles",
                min_values=1, max_values=1 if self.kind == "colors" else len(roles),
                options=[discord.SelectOption(label=r.name[:100], value=str(r.id), emoji=icon_of(self.info["icon"], "▫️"))
                         for r in roles])]
            items.append(make_button("Clear My Roles", "white_trash", "\U0001F5D1", custom_id=f"x:{self.kind}:clear"))
        elif self.kind == "apply":
            data.update(review=review.id, questions=self.questions.splitlines())
            items = [make_button("Apply", "rename", "\U0001F4DD", custom_id="x:apply:open", style=discord.ButtonStyle.primary)]
        elif self.kind == "reaction":
            data = {"pairs": self.pairs}
            body += "\n\n" + "\n".join(f"{a} <@&{b}>" for a, b in self.pairs)
        elif self.kind == "vc":
            data = {"category": channel.category_id, "owned": {}}
            items = [make_button("Create", "limit", "➕", custom_id="x:vc:create", style=discord.ButtonStyle.success),
                     make_button("Lock", "security", "\U0001F512", custom_id="x:vc:lock"),
                     make_button("Unlock", "Enabled", "\U0001F513", custom_id="x:vc:unlock"),
                     make_button("Rename", "rename", "\U0001F4DD", custom_id="x:vc:rename"),
                     make_button("User Limit", "family", "\U0001F465", custom_id="x:vc:limit")]
        embed = simple_card(self.title_text, body, self.info["icon"])
        try:
            if self.kind == "reaction":
                message = await channel.send(embed=embed, allowed_mentions=NO_PINGS)
                try:
                    for emoji, _ in self.pairs:
                        await message.add_reaction(emoji)
                except discord.HTTPException:
                    await message.delete()
                    return await say(interaction, "One emoji could not be added. Use standard or server emojis.")
                save_panel(message, "reaction", data)
            elif items:
                await post_panel(channel, self.kind, data, embed, panel_view(*items))
            else:  # rules without a role need no button
                await channel.send(embed=embed, allowed_mentions=NO_PINGS)
        except discord.HTTPException as error:
            return await say(interaction, f"Could not post the panel: {error}")
        await say(interaction, f"Panel posted in {channel.mention}.")


async def open_builder(ctx: commands.Context, kind: str):
    view = PanelBuilderView(ctx.author.id, kind)
    await send_menu(ctx, view, view.preview())


@admin_command("verify-panel", "Build a verification panel")
async def cmd_verify_panel(ctx: commands.Context):
    await open_builder(ctx, "verify")


@admin_command("rules-panel", "Build a rules panel")
async def cmd_rules_panel(ctx: commands.Context):
    await open_builder(ctx, "rules")


@admin_command("role-menu", "Build a dropdown role menu")
async def cmd_role_menu(ctx: commands.Context):
    await open_builder(ctx, "roles")


@admin_command("color-roles", "Build a color role menu")
async def cmd_color_roles(ctx: commands.Context):
    await open_builder(ctx, "colors")


@admin_command("apply-panel", "Build an application panel")
async def cmd_apply_panel(ctx: commands.Context):
    await open_builder(ctx, "apply")


@admin_command("reaction-roles", "Build a reaction role message")
async def cmd_reaction_roles(ctx: commands.Context):
    await open_builder(ctx, "reaction")


@admin_command("vc-panel", "Post the Ascend voice interface (join-to-create rooms with 25 controls)")
async def cmd_vc_panel(ctx: commands.Context):
    await post_vc_interface(ctx)


@admin_command("interface", "Post the voice interface with your own title")
@app_commands.describe(title="Title of the panel (the emoji is added before it)")
async def cmd_voice_interface(ctx: commands.Context, *, title: str = "Ascend Voice Interface"):
    await post_vc_interface(ctx, title[:200])


async def give_panel_role(interaction, data: dict, done: str):
    guild = interaction.guild
    role = guild.get_role(data["roles"][0]) if data["roles"] else None
    problem = role_problem(guild, role)
    if problem:
        return await say(interaction, problem)
    if role in interaction.user.roles:
        return await say(interaction, "You already have that role.")
    await interaction.response.defer(ephemeral=True)
    await interaction.user.add_roles(role, reason="Panel button")
    await say(interaction, done)


@panel_handler("verify")
async def verify_buttons(interaction, action, data):
    await give_panel_role(interaction, data, "You are verified.")


@panel_handler("rules")
async def rules_buttons(interaction, action, data):
    await give_panel_role(interaction, data, "Thanks for accepting the rules.")


async def role_menu_buttons(interaction, action, data, exclusive: bool):
    guild, member = interaction.guild, interaction.user
    allowed = [r for r in (guild.get_role(i) for i in data["roles"]) if r and not role_problem(guild, r)]
    picked = set() if action == "clear" else {int(v) for v in interaction.data.get("values", [])}
    await interaction.response.defer(ephemeral=True)
    if action == "clear":
        add, remove = [], [r for r in allowed if r in member.roles]
    elif exclusive:  # one color at a time
        add = [r for r in allowed if r.id in picked and r not in member.roles]
        remove = [r for r in allowed if r.id not in picked and r in member.roles] if any(r.id in picked for r in allowed) else []
    else:  # choosing a role again removes it
        add = [r for r in allowed if r.id in picked and r not in member.roles]
        remove = [r for r in allowed if r.id in picked and r in member.roles]
    if add:
        await member.add_roles(*add, reason="Role menu")
    if remove:
        await member.remove_roles(*remove, reason="Role menu")
    changes = [f"Added: {', '.join(r.name for r in add)}"] if add else []
    if remove:
        changes.append(f"Removed: {', '.join(r.name for r in remove)}")
    try:  # reset the dropdown so the same choice can be picked again
        await interaction.message.edit(view=discord.ui.View.from_message(interaction.message, timeout=None))
    except discord.HTTPException:
        pass
    await say(interaction, " | ".join(changes) or "No roles changed.")


@panel_handler("roles")
async def roles_buttons(interaction, action, data):
    await role_menu_buttons(interaction, action, data, exclusive=False)


@panel_handler("colors")
async def colors_buttons(interaction, action, data):
    await role_menu_buttons(interaction, action, data, exclusive=True)


# ---------------- Applications ----------------
@panel_handler("apply")
async def apply_buttons(interaction, action, data):
    panel_id = interaction.message.id
    if run_sql("SELECT 1 FROM panels WHERE kind='review' AND guild_id=? AND data LIKE ?", interaction.guild_id,
               f'%"applicant": {interaction.user.id}, "source": {panel_id}, "status": "Pending"%'):
        return await say(interaction, "You already have an application waiting.")

    async def submit(i, values):
        review = i.guild.get_channel(data["review"])
        if not review or not can_post(review):
            return await say(i, "The review channel is not available. Tell an admin.")
        if run_sql("SELECT 1 FROM panels WHERE kind='review' AND guild_id=? AND data LIKE ?", i.guild_id,
                   f'%"applicant": {i.user.id}, "source": {panel_id}, "status": "Pending"%'):
            return await say(i, "You already have an application waiting.")
        await i.response.defer(ephemeral=True)
        text = f"From {i.user.mention} (`{i.user.id}`)\n" + "\n".join(
            f"\n**{question}**\n{values[f'q{n}'][:600]}" for n, question in enumerate(data["questions"]))
        record = {"applicant": i.user.id, "source": panel_id, "status": "Pending", "roles": data["roles"], "text": text}
        view = panel_view(make_button("Accept", "Tick", "✅", custom_id="x:review:accept", style=discord.ButtonStyle.success),
                          make_button("Reject", "wccrossmar", "❌", custom_id="x:review:reject", style=discord.ButtonStyle.danger))
        await post_panel(review, "review", record, simple_card("Application", text, "staff"), view)
        await say(i, "Your application was sent.")

    fields = [(f"q{n}", q if len(q) <= 45 else f"Question {n + 1}",
               {"long": True, "max_length": 600, **({"placeholder": q[:100]} if len(q) > 45 else {})})
              for n, q in enumerate(data["questions"])]
    await interaction.response.send_modal(FormModal("Application", fields, submit))


@panel_handler("review")
async def review_buttons(interaction, action, data):
    if not interaction.user.guild_permissions.manage_guild:
        return await say(interaction, "You need Manage Server to review applications.")
    if data["status"] != "Pending":
        return await say(interaction, "This application was already reviewed.")
    guild = interaction.guild
    accepted = action == "accept"
    data["status"] = "Accepted" if accepted else "Rejected"
    update_panel(interaction.message.id, data)  # saved first, so it cannot be reviewed twice
    await interaction.response.defer()
    note = ""
    member = guild.get_member(data["applicant"])
    if accepted and data["roles"]:
        role = guild.get_role(data["roles"][0])
        problem = role_problem(guild, role, interaction.user) if member else "The applicant left the server."
        if not problem:
            try:
                await member.add_roles(role, reason=f"Application accepted by {interaction.user}")
            except discord.HTTPException:
                problem = "Could not give the role."
        if problem:
            note = f"\n{problem}"
    if member:
        try:
            await member.send(embed=dm_embed(guild, "Application", f"Your application in **{guild.name}** was **{data['status'].lower()}**.", "staff"))
        except discord.HTTPException:
            note += "\nCould not DM the applicant."
    embed = simple_card("Application", f"{data['text'][:3500]}\n\n**{data['status']}** by {interaction.user.mention}{note}", "staff")
    await interaction.edit_original_response(embed=embed, view=None)


# ---------------- Reaction roles ----------------
async def reaction_change(payload: discord.RawReactionActionEvent, adding: bool):
    if not payload.guild_id or payload.user_id == bot.user.id:
        return
    saved = load_panel(payload.message_id)
    if not saved or saved[0] != "reaction":
        return
    guild = bot.get_guild(payload.guild_id)
    member = guild.get_member(payload.user_id) if guild else None
    if not member or member.bot:
        return
    emoji = str(payload.emoji).replace("️", "")
    for saved_emoji, role_id in saved[1]["pairs"]:
        matches = saved_emoji.replace("️", "") == emoji or (payload.emoji.id and str(payload.emoji.id) in saved_emoji)
        role = guild.get_role(role_id)
        if matches and not role_problem(guild, role):
            try:
                if adding:
                    await member.add_roles(role, reason="Reaction role")
                else:
                    await member.remove_roles(role, reason="Reaction role")
            except discord.HTTPException as error:
                print(f"Reaction role failed: {error}")


@bot.listen("on_raw_reaction_add")
async def reaction_added(payload):
    await reaction_change(payload, True)


@bot.listen("on_raw_reaction_remove")
async def reaction_removed(payload):
    await reaction_change(payload, False)


# ---------------- Personal voice channels ----------------
vc_lock = asyncio.Lock()


def find_owned_vc(guild: discord.Guild, user_id: int):
    """Looks across all VC panels in this server. Returns the channel or None."""
    for (raw,) in run_sql("SELECT data FROM panels WHERE kind='vc' AND guild_id=?", guild.id):
        channel = guild.get_channel(json.loads(raw)["owned"].get(str(user_id), 0))
        if channel:
            return channel
    return None


@panel_handler("vc")
async def vc_buttons(interaction, action, data):
    guild, user = interaction.guild, interaction.user
    channel = find_owned_vc(guild, user.id)
    if action == "create":
        await interaction.response.defer(ephemeral=True)
        async with vc_lock:
            channel = find_owned_vc(guild, user.id)
            if channel:
                return await say(interaction, f"You already have {channel.mention}.")
            category = guild.get_channel(data["category"] or 0)
            try:
                channel = await guild.create_voice_channel(f"{user.display_name}'s room"[:100], category=category)
                await channel.set_permissions(user, view_channel=True, connect=True, speak=True)
            except discord.HTTPException:
                return await say(interaction, "I need Manage Channels and Manage Roles to create voice channels.")
            fresh = load_panel(interaction.message.id)[1]
            fresh["owned"][str(user.id)] = channel.id
            update_panel(interaction.message.id, fresh)
        await say(interaction, f"Created {channel.mention}. Join within 2 minutes or it will be removed.")
        await asyncio.sleep(120)
        current = guild.get_channel(channel.id)
        if current and not current.members:
            try:
                await current.delete(reason="Unused personal voice channel")
            except discord.HTTPException:
                pass
        return
    if not channel:
        return await say(interaction, "You do not have a voice channel. Press Create first.")
    if action in ("lock", "unlock"):
        await interaction.response.defer(ephemeral=True)
        overwrite = channel.overwrites_for(guild.default_role)
        overwrite.connect = False if action == "lock" else None
        await channel.set_permissions(guild.default_role, overwrite=overwrite)
        return await say(interaction, f"Your channel is {action}ed.")

    async def submit(i, v):
        if action == "limit" and not (v["value"].isdigit() and int(v["value"]) <= 99):
            return await say(i, "Enter a number from 0 to 99.")
        await i.response.defer(ephemeral=True)
        if action == "limit":
            await channel.edit(user_limit=int(v["value"]))
        else:
            await channel.edit(name=v["value"])
        await say(i, "Your channel was updated.")
    label = "User limit (0 = no limit)" if action == "limit" else "New channel name"
    await interaction.response.send_modal(FormModal("Voice Channel", [("value", label, {"max_length": 2 if action == "limit" else 90})], submit))


@bot.listen("on_voice_state_update")
async def vc_cleanup(member, before, after):
    channel = before.channel
    if not channel or channel == after.channel or channel.members:
        return
    for message_id, raw in run_sql("SELECT message_id, data FROM panels WHERE kind='vc' AND guild_id=?", member.guild.id):
        data = json.loads(raw)
        owners = [u for u, c in data["owned"].items() if c == channel.id]
        if owners:
            for owner in owners:
                del data["owned"][owner]
            update_panel(message_id, data)
            try:
                await channel.delete(reason="Personal voice channel is empty")
            except discord.HTTPException:
                pass


# ---------------- Ascend temporary voice interface (!vc-panel) ----------------
# Join the "Creator Channel" -> the bot makes your own room and moves you in. The panel image + 25 icon
# buttons control the room you are standing in. Keep vc_panel.png next to this file.
for _table in (
    "tempvoice (channel_id INTEGER PRIMARY KEY, guild_id INTEGER, owner_id INTEGER)",
    "tempvoice_saved (guild_id INTEGER, user_id INTEGER, data TEXT, PRIMARY KEY (guild_id, user_id))",
):
    db.execute(f"CREATE TABLE IF NOT EXISTS {_table}")
db.commit()

_HERE = os.path.dirname(os.path.abspath(__file__))
TV_IMAGE = next((x for x in (os.path.join(_HERE, "vc_panel.png"), os.path.join(_HERE, "themes", "vc_panel.png"),
                             os.path.join(os.getcwd(), "vc_panel.png")) if os.path.isfile(x)),
                os.path.join(_HERE, "vc_panel.png"))
TV_LOCK = asyncio.Lock()
tv_call_time = {}  # channel_id -> last CALL time
TV_NEED_ROOM = "You need to join your own temporary voice channel first."
# order = order of the picture: (action, application emoji name, fallback emoji, style)
TV_BUTTONS = [
    ("name", "rename", "\u270F\uFE0F"), ("limit", "family", "\U0001F465"), ("lock", "security", "\U0001F512"),
    ("hide", "disabled", "\U0001F441\uFE0F"), ("chat", "page", "\U0001F4AC"),
    ("trust", "friends", "\U0001F91D"), ("untrust", "white_people", "\U0001F464"), ("invite", "greet", "\U0001F4E8"),
    ("kick", "kick", "\U0001F462"), ("region", "global", "\U0001F310"),
    ("block", "banuser", "\U0001F528"), ("unblock", "Tick", "\u2705"), ("claim", "claim", "\U0001F64B"),
    ("transfer", "transfer", "\U0001F501"), ("delete", "white_trash", "\U0001F5D1\uFE0F"),
    ("bitrate", "bitrate", "\U0001F4F6"), ("mute", "mute", "\U0001F507"), ("unmute", "unmute", "\U0001F50A"),
    ("slowmode", "white_time", "\U0001F40C"), ("clear", "gears", "\U0001F9F9"),
    ("info", "profile", "\u2139\uFE0F"), ("save", "page", "\U0001F4BE"), ("reset", "Loading", "\U0001F504"),
    ("fit", "limit", "\U0001F4CF"), ("call", "live", "\U0001F514"),
]
TV_REGIONS = ["india", "singapore", "hongkong", "japan", "south-korea", "sydney", "rotterdam", "russia",
              "southafrica", "brazil", "us-east", "us-west", "us-central", "us-south"]


def tv_owner(channel_id: int) -> Optional[int]:
    rows = run_sql("SELECT owner_id FROM tempvoice WHERE channel_id=?", channel_id)
    return rows[0][0] if rows else None


def tv_owned_by(guild: discord.Guild, user_id: int):
    for (channel_id,) in run_sql("SELECT channel_id FROM tempvoice WHERE guild_id=? AND owner_id=?", guild.id, user_id):
        channel = guild.get_channel(channel_id)
        if channel:
            return channel
    return None


def tv_base_overwrites(guild: discord.Guild, owner: discord.Member, category=None) -> dict:
    overwrites = dict(category.overwrites) if category else {}
    overwrites[owner] = discord.PermissionOverwrite(view_channel=True, connect=True, speak=True, send_messages=True)
    overwrites[guild.me] = discord.PermissionOverwrite(view_channel=True, connect=True, send_messages=True)
    return overwrites


def tv_people(channel: discord.VoiceChannel, owner_id: int):
    """(trusted members, blocked members, muted members) from the channel permissions."""
    trusted, blocked, muted = [], [], []
    for target, ow in channel.overwrites.items():
        if not isinstance(target, discord.Member) or target.id in (owner_id, channel.guild.me.id):
            continue
        if ow.connect is False:
            blocked.append(target)
        elif ow.connect is True:
            trusted.append(target)
        if ow.speak is False:
            muted.append(target)
    return trusted, blocked, muted


def tv_saved(guild_id: int, user_id: int) -> Optional[dict]:
    rows = run_sql("SELECT data FROM tempvoice_saved WHERE guild_id=? AND user_id=?", guild_id, user_id)
    return json.loads(rows[0][0]) if rows else None


async def tv_create(member: discord.Member, creator: discord.VoiceChannel):
    guild = member.guild
    async with TV_LOCK:
        existing = tv_owned_by(guild, member.id)
        if existing:  # one room each: just take them there
            try:
                return await member.move_to(existing)
            except discord.HTTPException:
                return
        saved = tv_saved(guild.id, member.id) or {}
        overwrites = tv_base_overwrites(guild, member, creator.category)
        everyone = overwrites.get(guild.default_role, discord.PermissionOverwrite())
        if saved.get("locked"):
            everyone.connect = False
        if saved.get("hidden"):
            everyone.view_channel = False
        if saved.get("chat_off"):
            everyone.send_messages = False
        overwrites[guild.default_role] = everyone
        for uid in saved.get("trusted", []):
            other = guild.get_member(uid)
            if other and other != member:
                overwrites[other] = discord.PermissionOverwrite(view_channel=True, connect=True)
        for uid in saved.get("blocked", []):
            other = guild.get_member(uid)
            if other and other != member:
                overwrites[other] = discord.PermissionOverwrite(view_channel=False, connect=False)
        options = {"name": fit(saved.get("name") or f"{member.display_name}'s room", 100), "category": creator.category,
                   "overwrites": overwrites, "user_limit": int(saved.get("limit", 0)),
                   "bitrate": min(int(saved.get("bitrate", 64000)), guild.bitrate_limit)}
        if saved.get("region"):
            options["rtc_region"] = saved["region"]
        try:
            channel = await guild.create_voice_channel(reason=f"Temporary room for {member}", **options)
        except (discord.HTTPException, TypeError, ValueError):
            options.pop("rtc_region", None)
            try:
                channel = await guild.create_voice_channel(reason=f"Temporary room for {member}", **options)
            except discord.HTTPException:
                return
        run_sql("INSERT OR REPLACE INTO tempvoice VALUES (?, ?, ?)", channel.id, guild.id, member.id)
    try:
        await member.move_to(channel)
    except discord.HTTPException:  # they left before the move
        run_sql("DELETE FROM tempvoice WHERE channel_id=?", channel.id)
        try:
            await channel.delete(reason="Owner left before the move")
        except discord.HTTPException:
            pass


@bot.listen("on_voice_state_update")
async def tv_voice(member: discord.Member, before: discord.VoiceState, after: discord.VoiceState):
    guild = member.guild
    cfg = get_setting(guild.id, "tempvoice")
    if cfg and after.channel and after.channel.id == cfg.get("creator") and before.channel != after.channel:
        await tv_create(member, after.channel)
    channel = before.channel
    if channel and channel != after.channel and not channel.members and tv_owner(channel.id) is not None:
        run_sql("DELETE FROM tempvoice WHERE channel_id=?", channel.id)
        try:
            await channel.delete(reason="Temporary voice channel is empty")
        except discord.HTTPException:
            pass


@bot.listen("on_guild_channel_delete")
async def tv_forget(channel):
    run_sql("DELETE FROM tempvoice WHERE channel_id=?", channel.id)


@bot.listen("on_ready")
async def tv_startup_cleanup():
    """Rooms that emptied while the bot was offline."""
    for channel_id, guild_id in run_sql("SELECT channel_id, guild_id FROM tempvoice"):
        channel = bot.get_channel(channel_id)
        if channel is None:
            run_sql("DELETE FROM tempvoice WHERE channel_id=?", channel_id)
        elif not channel.members:
            run_sql("DELETE FROM tempvoice WHERE channel_id=?", channel_id)
            try:
                await channel.delete(reason="Temporary voice channel is empty")
            except discord.HTTPException:
                pass


# ----- helpers used by the buttons -----
async def tv_pick_users(interaction, text: str, apply, many: bool = True):
    view = discord.ui.View(timeout=120)
    select = discord.ui.UserSelect(placeholder=text, min_values=1, max_values=5 if many else 1)

    async def chosen(i: discord.Interaction):
        await i.response.defer(ephemeral=True)
        members = [m if isinstance(m, discord.Member) else i.guild.get_member(m.id) for m in select.values]
        result = await apply([m for m in members if m and not m.bot])
        await i.edit_original_response(content=st(result), view=None)
    select.callback = chosen
    view.add_item(select)
    await interaction.response.send_message("Choose a member:", view=view, ephemeral=True)


async def tv_pick_option(interaction, text: str, options: list, apply):
    view = discord.ui.View(timeout=120)
    select = discord.ui.Select(placeholder=text, options=options)

    async def chosen(i: discord.Interaction):
        await i.response.defer(ephemeral=True)
        result = await apply(select.values[0])
        await i.edit_original_response(content=st(result), view=None)
    select.callback = chosen
    view.add_item(select)
    await interaction.response.send_message("Choose an option:", view=view, ephemeral=True)


async def tv_clear_perm(channel, member, *fields):
    ow = channel.overwrites_for(member)
    for field in fields:
        setattr(ow, field, None)
    await channel.set_permissions(member, overwrite=None if ow.is_empty() else ow)


async def tv_toggle(interaction, channel, field: str, on_text: str, off_text: str):
    await interaction.response.defer(ephemeral=True)
    role = channel.guild.default_role
    ow = channel.overwrites_for(role)
    was_on = getattr(ow, field) is False
    setattr(ow, field, None if was_on else False)
    await channel.set_permissions(role, overwrite=None if ow.is_empty() else ow)
    await say(interaction, off_text if was_on else on_text)


async def tv_set_owner(channel, new: discord.Member):
    run_sql("UPDATE tempvoice SET owner_id=? WHERE channel_id=?", new.id, channel.id)
    await channel.set_permissions(new, view_channel=True, connect=True, speak=True, send_messages=True)


# ----- the 25 actions: each gets (interaction, channel, owner_id) -----
async def tv_name(interaction, channel, owner_id):
    async def submit(i, v):
        await i.response.defer(ephemeral=True)
        await channel.edit(name=v["value"].strip()[:100] or channel.name)
        await say(i, "Your channel was renamed.")
    await interaction.response.send_modal(FormModal("Channel Name", [("value", "New channel name", {"max_length": 90, "default": channel.name})], submit))


async def tv_limit(interaction, channel, owner_id):
    async def submit(i, v):
        if not (v["value"].isdigit() and int(v["value"]) <= 99):
            return await say(i, "Enter a number from 0 to 99.")
        await i.response.defer(ephemeral=True)
        await channel.edit(user_limit=int(v["value"]))
        await say(i, "User limit set to " + (v["value"] if int(v["value"]) else "no limit") + ".")
    await interaction.response.send_modal(FormModal("User Limit", [("value", "Limit (0 = no limit)", {"max_length": 2})], submit))


async def tv_lock(interaction, channel, owner_id):
    await tv_toggle(interaction, channel, "connect", "Your channel is private now. Only trusted members can join.", "Your channel is public again.")


async def tv_hide(interaction, channel, owner_id):
    await tv_toggle(interaction, channel, "view_channel", "Your channel is hidden from everyone except trusted members.", "Your channel is visible again.")


async def tv_chat(interaction, channel, owner_id):
    await tv_toggle(interaction, channel, "send_messages", "Text chat is locked for everyone except you.", "Text chat is open again.")


async def tv_trust(interaction, channel, owner_id):
    async def apply(members):
        for m in members:
            await channel.set_permissions(m, view_channel=True, connect=True)
        return "Trusted: " + (" ".join(m.mention for m in members) or "nobody")
    await tv_pick_users(interaction, "Who do you trust?", apply)


async def tv_untrust(interaction, channel, owner_id):
    async def apply(members):
        for m in members:
            await tv_clear_perm(channel, m, "view_channel", "connect")
        return "Removed trust from: " + (" ".join(m.mention for m in members) or "nobody")
    await tv_pick_users(interaction, "Remove trust from...", apply)


async def tv_invite(interaction, channel, owner_id):
    async def apply(members):
        sent, failed = [], []
        for m in members:
            await channel.set_permissions(m, view_channel=True, connect=True)
            try:
                await m.send(embed=dm_embed(channel.guild, "Voice Invite",
                                            f"{interaction.user.mention} invited you to join **{fit(channel.name, 80)}**: {channel.jump_url}", "music"))
                sent.append(m.mention)
            except discord.HTTPException:
                failed.append(m.mention)
        text = "Invited: " + (" ".join(sent) or "nobody")
        return text + (f"\nCould not DM: {' '.join(failed)} (they can still join the channel)" if failed else "")
    await tv_pick_users(interaction, "Who do you invite?", apply)


async def tv_kick(interaction, channel, owner_id):
    async def apply(members):
        done = []
        for m in members:
            if m.id != owner_id and m.voice and m.voice.channel == channel:
                await m.move_to(None, reason="Kicked from temporary room")
                done.append(m.mention)
        return "Kicked: " + (" ".join(done) or "nobody (they are not in your channel)")
    await tv_pick_users(interaction, "Who do you kick?", apply)


async def tv_region(interaction, channel, owner_id):
    options = [discord.SelectOption(label="Automatic", value="auto")] + [
        discord.SelectOption(label=r.replace("-", " ").title(), value=r) for r in TV_REGIONS]

    async def apply(value):
        await channel.edit(rtc_region=None if value == "auto" else value)
        return "Region set to " + ("automatic." if value == "auto" else value.replace("-", " ").title() + ".")
    await tv_pick_option(interaction, "Voice region", options, apply)


async def tv_block(interaction, channel, owner_id):
    async def apply(members):
        for m in members:
            if m.id == owner_id:
                continue
            await channel.set_permissions(m, view_channel=False, connect=False)
            if m.voice and m.voice.channel == channel:
                await m.move_to(None, reason="Blocked from temporary room")
        return "Blocked: " + (" ".join(m.mention for m in members if m.id != owner_id) or "nobody")
    await tv_pick_users(interaction, "Who do you block?", apply)


async def tv_unblock(interaction, channel, owner_id):
    async def apply(members):
        for m in members:
            await tv_clear_perm(channel, m, "view_channel", "connect")
        return "Unblocked: " + (" ".join(m.mention for m in members) or "nobody")
    await tv_pick_users(interaction, "Who do you unblock?", apply)


async def tv_transfer(interaction, channel, owner_id):
    async def apply(members):
        new = members[0] if members else None
        if not new or new.id == owner_id:
            return "Choose a different member."
        if tv_owned_by(channel.guild, new.id):
            return "That member already owns another temporary channel."
        await tv_set_owner(channel, new)
        return f"{new.mention} is the owner of this channel now."
    await tv_pick_users(interaction, "New owner", apply, many=False)


async def tv_delete(interaction, channel, owner_id):
    await interaction.response.defer(ephemeral=True)
    run_sql("DELETE FROM tempvoice WHERE channel_id=?", channel.id)
    await say(interaction, "Your channel was deleted.")
    await channel.delete(reason=f"Deleted by {interaction.user}")


async def tv_bitrate(interaction, channel, owner_id):
    limit = channel.guild.bitrate_limit // 1000
    steps = [k for k in (8, 16, 32, 64, 96, 128, 256, 384) if k <= limit]
    options = [discord.SelectOption(label=f"{k} kbps", value=str(k * 1000)) for k in steps]

    async def apply(value):
        await channel.edit(bitrate=int(value))
        return f"Bitrate set to {int(value) // 1000} kbps."
    await tv_pick_option(interaction, "Audio quality", options, apply)


async def tv_mute(interaction, channel, owner_id):
    async def apply(members):
        for m in members:
            if m.id != owner_id:
                await channel.set_permissions(m, speak=False)
        return "Muted in your channel: " + (" ".join(m.mention for m in members if m.id != owner_id) or "nobody")
    await tv_pick_users(interaction, "Who do you mute?", apply)


async def tv_unmute(interaction, channel, owner_id):
    async def apply(members):
        for m in members:
            await tv_clear_perm(channel, m, "speak")
        return "Unmuted: " + (" ".join(m.mention for m in members) or "nobody")
    await tv_pick_users(interaction, "Who do you unmute?", apply)


async def tv_slowmode(interaction, channel, owner_id):
    async def submit(i, v):
        if not (v["value"].isdigit() and int(v["value"]) <= 21600):
            return await say(i, "Enter seconds from 0 to 21600.")
        await i.response.defer(ephemeral=True)
        await channel.edit(slowmode_delay=int(v["value"]))
        await say(i, "Chat slowmode set to " + (f"{v['value']} seconds." if int(v["value"]) else "off."))
    await interaction.response.send_modal(FormModal("Chat Slowmode", [("value", "Seconds (0 = off)", {"max_length": 5})], submit))


async def tv_clear(interaction, channel, owner_id):
    await interaction.response.defer(ephemeral=True)
    try:
        removed = await channel.purge(limit=100)
    except discord.HTTPException:
        return await say(interaction, "I need Manage Messages in that channel to clear the chat.")
    await say(interaction, f"Cleared {len(removed)} messages from your channel chat.")


async def tv_info(interaction, channel, owner_id):
    trusted, blocked, muted = tv_people(channel, owner_id)
    ow = channel.overwrites_for(channel.guild.default_role)
    yes, no = e("Enabled", "\u2705"), e("disabled", "\u274C")

    def flag(value):
        return yes if value else no
    lines = [f"**Owner:** <@{owner_id}>", f"**Members:** {len(channel.members)}/{channel.user_limit or 'unlimited'}",
             f"**Bitrate:** {channel.bitrate // 1000} kbps", f"**Region:** {channel.rtc_region or 'Automatic'}",
             f"**Private:** {flag(ow.connect is False)}  **Hidden:** {flag(ow.view_channel is False)}  "
             f"**Chat locked:** {flag(ow.send_messages is False)}",
             f"**Trusted:** {' '.join(m.mention for m in trusted[:15]) or 'None'}",
             f"**Blocked:** {' '.join(m.mention for m in blocked[:15]) or 'None'}",
             f"**Muted:** {' '.join(m.mention for m in muted[:15]) or 'None'}"]
    await interaction.response.send_message(embed=simple_card("Channel Info", "\n".join(lines), "profile"),
                                            ephemeral=True, allowed_mentions=NO_PINGS)


async def tv_save(interaction, channel, owner_id):
    await interaction.response.defer(ephemeral=True)
    trusted, blocked, _ = tv_people(channel, owner_id)
    ow = channel.overwrites_for(channel.guild.default_role)
    data = {"name": channel.name, "limit": channel.user_limit, "bitrate": channel.bitrate, "region": channel.rtc_region,
            "locked": ow.connect is False, "hidden": ow.view_channel is False, "chat_off": ow.send_messages is False,
            "trusted": [m.id for m in trusted], "blocked": [m.id for m in blocked]}
    run_sql("REPLACE INTO tempvoice_saved VALUES (?, ?, ?)", channel.guild.id, interaction.user.id, json.dumps(data))
    await say(interaction, "Saved. Your next temporary channel starts with these settings.")


async def tv_reset(interaction, channel, owner_id):
    await interaction.response.defer(ephemeral=True)
    guild = channel.guild
    owner = guild.get_member(owner_id) or interaction.user
    options = {"name": fit(f"{owner.display_name}'s room", 100), "user_limit": 0, "rtc_region": None,
               "bitrate": min(64000, guild.bitrate_limit), "overwrites": tv_base_overwrites(guild, owner, channel.category)}
    try:
        await channel.edit(slowmode_delay=0, **options)
    except TypeError:
        await channel.edit(**options)
    await say(interaction, "Your channel was reset to the default settings.")


async def tv_fit(interaction, channel, owner_id):
    await interaction.response.defer(ephemeral=True)
    count = min(len(channel.members), 99)
    await channel.edit(user_limit=count)
    await say(interaction, f"User limit set to {count}, the people in your channel right now.")


async def tv_call(interaction, channel, owner_id):
    if time.time() - tv_call_time.get(channel.id, 0) < 60:
        return await say(interaction, "Please wait a minute before calling again.")
    trusted, _, _ = tv_people(channel, owner_id)
    people = [m for m in trusted if m not in channel.members][:20]
    if not people:
        return await say(interaction, "Nobody to call. Trust some members first.")
    await interaction.response.defer(ephemeral=True)
    tv_call_time[channel.id] = time.time()
    try:
        await channel.send(f"{interaction.user.mention} is calling you to join {channel.mention}\n" + " ".join(m.mention for m in people),
                           allowed_mentions=discord.AllowedMentions(users=people))
    except discord.HTTPException:
        return await say(interaction, "I could not post in the channel chat. Check my permissions there.")
    await say(interaction, f"Called {len(people)} trusted members.")


TV_ACTIONS = {"name": tv_name, "limit": tv_limit, "lock": tv_lock, "hide": tv_hide, "chat": tv_chat, "trust": tv_trust,
              "untrust": tv_untrust, "invite": tv_invite, "kick": tv_kick, "region": tv_region, "block": tv_block,
              "unblock": tv_unblock, "transfer": tv_transfer, "delete": tv_delete, "bitrate": tv_bitrate,
              "mute": tv_mute, "unmute": tv_unmute, "slowmode": tv_slowmode, "clear": tv_clear, "info": tv_info,
              "save": tv_save, "reset": tv_reset, "fit": tv_fit, "call": tv_call}


@panel_handler("tv")
async def tv_buttons(interaction, action, data):
    user = interaction.user
    channel = user.voice.channel if getattr(user, "voice", None) else None
    owner_id = tv_owner(channel.id) if channel else None
    if owner_id is None:
        creator = interaction.guild.get_channel((get_setting(interaction.guild_id, "tempvoice") or {}).get("creator", 0))
        return await say(interaction, TV_NEED_ROOM + (f" Join {creator.mention} to get one." if creator else ""))
    if action == "claim":
        if owner_id == user.id:
            return await say(interaction, "You already own this channel.")
        if any(m.id == owner_id for m in channel.members):
            return await say(interaction, "The owner is still in the channel, so you cannot claim it.")
        await interaction.response.defer(ephemeral=True)
        await tv_set_owner(channel, user)
        return await say(interaction, "You are the owner of this channel now.")
    if user.id != owner_id and not user.guild_permissions.manage_channels:
        return await say(interaction, f"Only the channel owner can do that. Owner: <@{owner_id}>")
    await TV_ACTIONS[action](interaction, channel, owner_id)


TV_ICONS = {}  # action -> <:as_vc_action:id>
PACK = {}      # emoji_pack name -> <:as_name:id>
pack_lock = asyncio.Lock()


@bot.listen("on_ready")
async def load_pack():
    """Finds the ws_ emojis of the bot and uploads the missing ones from emoji_white.py (the white pack)."""
    global EMOJI_TICK, EMOJI_CROSS, EMOJI_GIVEAWAY
    async with pack_lock:
        try:
            EMOJIS = {}
            try:  # the white pack is the only icon pack: old emoji.py / emoji_pack.py and the pixel emojis are never used
                EMOJIS.update(__import__("emoji_white").EMOJIS)
            except ImportError:
                pass
            if not EMOJIS:
                raise ImportError("emoji_white.py not found next to main.py")
            have = {x.name: x for x in await bot.fetch_application_emojis()}
        except (ImportError, AttributeError, discord.HTTPException) as error:
            return print(f"Emoji pack: {error}")
        for name, data in EMOJIS.items():
            try:
                emoji = have.get(f"ws_{name}") or await bot.create_application_emoji(
                    name=f"ws_{name}", image=base64.b64decode(data))
            except discord.HTTPException as error:
                print(f"Emoji pack {name}: {error}")
                continue
            PACK[name] = str(emoji)
            if name.startswith("vc_"):
                TV_ICONS[name[3:]] = str(emoji)
        EMOJI_TICK = PACK.get("tick", EMOJI_TICK)
        EMOJI_CROSS = PACK.get("cross", EMOJI_CROSS)
        EMOJI_GIVEAWAY = PACK.get("giveaway", EMOJI_GIVEAWAY)
        print(f"Emoji pack: {len(PACK)}/{len(EMOJIS)} ready")


def tv_panel_view() -> discord.ui.View:
    items = []
    for index, (action, emoji_name, fallback) in enumerate(TV_BUTTONS):
        style = discord.ButtonStyle.danger if action == "delete" else discord.ButtonStyle.secondary
        items.append(make_button(None, emoji_name, fallback, custom_id=f"x:tv:{action}", style=style, row=index // 5))
        if action in TV_ICONS:
            items[-1].emoji = discord.PartialEmoji.from_str(TV_ICONS[action])
    return panel_view(*items)


async def post_vc_interface(ctx: commands.Context, title: str = "Ascend Voice Interface"):
    guild, channel = ctx.guild, ctx.channel
    if ctx.interaction:
        await ctx.defer(ephemeral=True)
    if not can_post(channel):
        return await ctx.send(st("I cannot send embeds in this channel."))
    perms = guild.me.guild_permissions
    if not (perms.manage_channels and perms.move_members):
        return await ctx.send(st("I need the Manage Channels and Move Members permissions."))
    cfg = get_setting(guild.id, "tempvoice") or {}
    creator = guild.get_channel(cfg.get("creator", 0))
    if not creator:
        try:
            creator = await guild.create_voice_channel("\u2795 Creator Channel", category=getattr(channel, "category", None),
                                                       reason="Temporary voice creator channel")
        except discord.HTTPException:
            return await ctx.send(st("I could not create the creator channel. Check my Manage Channels permission."))
        set_setting(guild.id, "tempvoice", {"creator": creator.id})
    text = (f"Join {creator.mention} to get your own voice channel, then press the buttons below to control it.\n"
            f"Only the channel owner can use them. Press **Claim** if the owner left.")
    embed = simple_card(title, text, "live")  # the default emoji goes before any title
    files = []
    if os.path.isfile(TV_IMAGE):
        files.append(discord.File(TV_IMAGE, filename="vc_panel.png"))
        embed.set_image(url="attachment://vc_panel.png")
    thumb = next((x for x in (os.path.join(_HERE, "vc_thumb.png"), os.path.join(_HERE, "themes", "vc_thumb.png"),
                              os.path.join(os.getcwd(), "vc_thumb.png")) if os.path.isfile(x)), None)
    if thumb:  # the Ascend logo as the small picture at the top right (otherwise the bot adds your avatar)
        files.append(discord.File(thumb, filename="vc_thumb.png"))
        embed.set_thumbnail(url="attachment://vc_thumb.png")
    embed.set_footer(text="Press the buttons below to use the interface")
    message = await channel.send(embed=embed, view=tv_panel_view(), files=files, allowed_mentions=NO_PINGS)
    save_panel(message, "tv", {"creator": creator.id})
    note = "" if os.path.isfile(TV_IMAGE) else f" (vc_panel.png was not found in {_HERE}, so the panel has no image.)"
    note += "" if thumb else f" (vc_thumb.png was not found in {_HERE}, so there is no logo thumbnail.)"
    await ctx.send(st(f"Voice interface posted. Creator channel: {creator.mention}{note}"))


# ---------------- Polls ----------------
def poll_embed(data: dict) -> discord.Embed:
    total = len(data["votes"])
    lines = []
    for index, option in enumerate(data["options"]):
        count = sum(1 for v in data["votes"].values() if v == index)
        percent = round(count * 100 / total) if total else 0
        lines.append(f"**{option}**\n`{meter(percent)}` `{percent}%` ({count})")
    state = "Ended" if data["ended"] else "Open"
    return simple_card("Poll", f"**{data['question']}**\n\n" + "\n".join(lines) + f"\n\nVotes: {total} | {state}", "page")


@panel_handler("poll")
async def poll_buttons(interaction, action, data):
    if data["ended"]:
        return await say(interaction, "This poll has ended.")
    if action == "end":
        if interaction.user.id != data["author"] and not interaction.user.guild_permissions.manage_messages:
            return await say(interaction, "Only the poll creator or staff can end it.")
        data["ended"] = True
        update_panel(interaction.message.id, data)
        return await interaction.response.edit_message(embed=poll_embed(data), view=None)
    data["votes"][str(interaction.user.id)] = int(interaction.data["values"][0])
    update_panel(interaction.message.id, data)
    await interaction.response.edit_message(embed=poll_embed(data))


@mod_command("poll-create", "Create a poll with a voting menu", manage_messages=True)
async def cmd_poll_create(ctx: commands.Context):
    async def submit(interaction, values):
        options = list(dict.fromkeys(o.strip()[:80] for o in values["options"].splitlines() if o.strip()))
        if not 2 <= len(options) <= 10:
            return await say(interaction, "Add 2 to 10 different options, one per line.")
        if not can_post(interaction.channel):
            return await say(interaction, "I cannot send embeds here.")
        await interaction.response.defer(ephemeral=True)
        data = {"question": values["question"], "options": options, "votes": {}, "ended": False, "author": interaction.user.id}
        select = discord.ui.Select(custom_id="x:poll:vote", placeholder="Vote here", options=[
            discord.SelectOption(label=o, value=str(n), emoji=None) for n, o in enumerate(options)])
        end = make_button("End Poll", "wccrossmar", "⏹️", custom_id="x:poll:end", style=discord.ButtonStyle.danger)
        await post_panel(interaction.channel, "poll", data, poll_embed(data), panel_view(select, end))
        await say(interaction, "Poll created.")
    await open_form(ctx, lambda: FormModal("Create Poll", [
        ("question", "Question", {"max_length": 300}),
        ("options", "Options, one per line (2 to 10)", {"long": True})], submit), "Create Poll")


# ---------------- Giveaways ----------------
def pick_winners(entries: list, count: int) -> list:
    return random.sample(entries, min(count, len(entries)))


def giveaway_embed(data: dict) -> discord.Embed:
    if data["ended"]:
        winners = " ".join(f"<@{u}>" for u in data["winners"]) or "No valid entries"
        status = f"**Ended**\n{e('crown')} **Winners:** {winners}"
    else:
        status = f"**Ends:** <t:{data['ends']}:R>"
    return simple_card("Giveaway", f"\n**{data['prize']}**\n\n{status}\n**Winner count:** {data['count']}\n"
                       f"**Entries:** {len(data['entries'])}\nHosted by <@{data['host']}>", "TADAA")


def giveaway_view(ended: bool) -> discord.ui.View:
    if ended:
        return panel_view(make_button("Reroll", "Loading", "\U0001F504", custom_id="x:giveaway:reroll"))
    return panel_view(
        make_button("Join / Leave", "TADAA", "\U0001F389", custom_id="x:giveaway:join", style=discord.ButtonStyle.success),
        make_button("End Now", "wccrossmar", "⏹️", custom_id="x:giveaway:end", style=discord.ButtonStyle.danger))


async def draw_giveaway(message_id: int):
    """Ends or rerolls a giveaway and announces the winners."""
    saved = load_panel(message_id)
    if not saved:
        return
    _, data, channel_id, guild_id = saved
    guild = bot.get_guild(guild_id)
    if not guild:
        return
    present = [u for u in data["entries"] if guild.get_member(u)]
    data["ended"], data["winners"] = True, pick_winners(present, data["count"])
    update_panel(message_id, data)  # saved before any waiting, so it ends only once
    channel = guild.get_channel_or_thread(channel_id)
    if not channel:
        return
    try:
        await channel.get_partial_message(message_id).edit(embed=giveaway_embed(data), view=giveaway_view(True))
        winners = [guild.get_member(u) for u in data["winners"]]
        text = (f"\U0001F389 Congratulations {' '.join(w.mention for w in winners)}! You won **{data['prize']}**."
                if winners else f"No one entered the giveaway for **{data['prize']}**.")
        await channel.send(st(text), allowed_mentions=discord.AllowedMentions(users=winners, everyone=False, roles=False))
    except discord.HTTPException as error:
        print(f"Giveaway message failed: {error}")


@panel_handler("giveaway")
async def giveaway_buttons(interaction, action, data):
    if action in ("end", "reroll"):
        if not interaction.user.guild_permissions.manage_guild:
            return await say(interaction, "You need Manage Server to do that.")
        if (action == "end") == data["ended"]:
            return await say(interaction, "This giveaway has already changed.")
        await interaction.response.defer(ephemeral=True)
        await draw_giveaway(interaction.message.id)
        return await say(interaction, "Done.")
    if data["ended"] or time.time() >= data["ends"]:
        return await say(interaction, "This giveaway has ended.")
    user_id = interaction.user.id
    if user_id in data["entries"]:
        data["entries"].remove(user_id)
    else:
        data["entries"].append(user_id)
    update_panel(interaction.message.id, data)
    await interaction.response.edit_message(embed=giveaway_embed(data))


@admin_command("giveaway-panel", "Create a giveaway with buttons")
async def cmd_giveaway_panel(ctx: commands.Context):
    async def submit(interaction, values):
        length = parse_duration(values["duration"])
        if not length or not values["winners"].isdigit() or not 1 <= int(values["winners"]) <= 20:
            return await say(interaction, "Use a duration like 10m, 2h or 3d and 1 to 20 winners.")
        if not can_post(interaction.channel):
            return await say(interaction, "I cannot send embeds here.")
        await interaction.response.defer(ephemeral=True)
        data = {"prize": values["prize"], "count": int(values["winners"]), "entries": [], "winners": [], "ended": False,
                "ends": int(time.time() + length.total_seconds()), "host": interaction.user.id}
        await post_panel(interaction.channel, "giveaway", data, giveaway_embed(data), giveaway_view(False))
        await say(interaction, "Giveaway started.")
    await open_form(ctx, lambda: FormModal("Create Giveaway", [
        ("prize", "Prize", {"max_length": 200}), ("duration", "Duration (10m, 2h, 3d)", {"max_length": 8}),
        ("winners", "Number of winners", {"default": "1", "max_length": 2})], submit), "Create Giveaway")


# ---------------- Timer for reminders and giveaways ----------------
@tasks.loop(seconds=15)
async def scheduler():
    now = int(time.time())
    for reminder_id, channel_id, user_id, text in run_sql(
            "SELECT id, channel_id, user_id, text FROM reminders WHERE due<=? LIMIT 20", now):
        run_sql("DELETE FROM reminders WHERE id=?", reminder_id)
        try:
            channel = bot.get_channel(channel_id)
            message = st(f"\U0001F4C5 <@{user_id}> Reminder: {text}")
            pings = discord.AllowedMentions(users=[discord.Object(id=user_id)], everyone=False, roles=False)
            if channel:
                await channel.send(message, allowed_mentions=pings)
            else:
                user = await bot.fetch_user(user_id)
                await user.send(embed=dm_embed(None, "Reminder", text, "page"))
        except discord.HTTPException as error:
            print(f"Reminder failed: {error}")
    for guild_id, user_id in run_sql("SELECT guild_id, user_id FROM tempbans WHERE due<=? LIMIT 20", now):
        run_sql("DELETE FROM tempbans WHERE guild_id=? AND user_id=?", guild_id, user_id)
        guild = bot.get_guild(guild_id)
        if guild:
            try:
                await guild.unban(discord.Object(id=user_id), reason="Temporary ban finished")
                log_case(guild_id, user_id, bot.user.id, "unban", "Temporary ban finished")
            except discord.HTTPException as error:
                print(f"Tempban end failed: {error}")
    for message_id, raw in run_sql("SELECT message_id, data FROM panels WHERE kind='giveaway'"):
        data = json.loads(raw)
        if not data["ended"] and data["ends"] <= now:
            try:
                await draw_giveaway(message_id)
            except Exception as error:  # keep the timer running
                print(f"Giveaway failed: {error!r}")


@bot.listen("on_ready")
async def start_scheduler():
    if not scheduler.is_running():
        scheduler.start()


# ---------------- More fun and games ----------------
class GameView(IconView):
    """Base for games: only the listed players can press the buttons."""

    def __init__(self, players: list, timeout: float = 180):
        super().__init__(timeout=timeout)
        self.players, self.message = players, None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id in self.players:
            return True
        await interaction.response.send_message(st("This is not your game. Start your own with the same command."), ephemeral=True)
        return False

    async def on_timeout(self):
        for item in self.children:
            item.disabled = True
        if self.message:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass


def game_card(title: str, text: str, icon: str = "TADAA") -> discord.Embed:
    return simple_card(title, text, icon)


def no_coins_text(bet: int) -> str:
    return f"You need {bet} coins for that. Use the daily command to claim coins."


# ----- Tic-tac-toe -----
WIN_LINES = [(0, 1, 2), (3, 4, 5), (6, 7, 8), (0, 3, 6), (1, 4, 7), (2, 5, 8), (0, 4, 8), (2, 4, 6)]


def ttt_winner(board: list):
    for a, b, c in WIN_LINES:
        if board[a] and board[a] == board[b] == board[c]:
            return board[a], (a, b, c)
    return None, None


def ttt_bot_move(board: list, me: str, them: str) -> int:
    for mark in (me, them):  # win if possible, otherwise block
        for line in WIN_LINES:
            cells = [board[i] for i in line]
            if cells.count(mark) == 2 and cells.count(None) == 1:
                return line[cells.index(None)]
    if board[4] is None:
        return 4
    return random.choice([i for i in range(9) if board[i] is None])


class TicTacToeView(GameView):
    def __init__(self, x_id: int, o_id: int, bot_plays: bool):
        super().__init__([x_id, o_id], timeout=300)
        self.x_id, self.o_id, self.bot_plays = x_id, o_id, bot_plays
        self.board, self.turn, self.result = [None] * 9, "X", None
        for i in range(9):
            button = discord.ui.Button(label="​", style=discord.ButtonStyle.secondary, row=i // 3)
            button.callback = self.make_callback(i)
            self.add_item(button)

    def make_callback(self, index: int):
        async def callback(interaction: discord.Interaction):
            await self.move(interaction, index)
        return callback

    def text(self) -> str:
        head = f"**X** <@{self.x_id}>  vs  **O** <@{self.o_id}>\n"
        if self.result:
            return head + self.result
        return head + f"<@{self.x_id if self.turn == 'X' else self.o_id}>'s turn ({self.turn})"

    def place(self, index: int):
        self.board[index] = self.turn
        button = self.children[index]
        button.label, button.disabled = self.turn, True
        button.style = discord.ButtonStyle.danger if self.turn == "X" else discord.ButtonStyle.success
        winner, line = ttt_winner(self.board)
        if winner:
            for i in line:
                self.children[i].style = discord.ButtonStyle.primary
            who = self.x_id if winner == "X" else self.o_id
            self.result = ic(f"\U0001F389 <@{who}> wins!")
        elif all(self.board):
            self.result = "\U0001F91D It is a draw!"
        else:
            self.turn = "O" if self.turn == "X" else "X"
        if self.result:
            for item in self.children:
                item.disabled = True
            self.stop()

    async def move(self, interaction: discord.Interaction, index: int):
        if interaction.user.id != (self.x_id if self.turn == "X" else self.o_id):
            return await say(interaction, "It is not your turn.")
        if self.board[index]:
            return await say(interaction, "That square is taken.")
        self.place(index)
        if not self.result and self.bot_plays:
            self.place(ttt_bot_move(self.board, "O", "X"))
        if self.result:
            winner = ttt_winner(self.board)[0]
            for mark, user_id in (("X", self.x_id), ("O", self.o_id)):
                if not (self.bot_plays and mark == "O"):
                    game_done(interaction.guild_id, user_id, winner == mark)
        await interaction.response.edit_message(content=st(self.text()), view=self, allowed_mentions=NO_PINGS)


@bot.hybrid_command(name="tictactoe", aliases=["ttt"], description="Play tic-tac-toe against a member, or against me")
@commands.guild_only()
@app_commands.guild_only()
@app_commands.describe(opponent="Who to play. Leave empty to play me")
async def tictactoe(ctx: commands.Context, opponent: Optional[discord.Member] = None):
    opponent = opponent or ctx.guild.me
    if opponent == ctx.author or (opponent.bot and opponent != ctx.guild.me):
        return await ctx.send(st("Pick another person, or leave it empty to play me."), ephemeral=True)
    view = TicTacToeView(ctx.author.id, opponent.id, opponent == ctx.guild.me)
    view.message = await ctx.send(st(view.text()), view=view, allowed_mentions=NO_PINGS)


# ----- Trivia -----
TRIVIA = [
    ("What is the largest planet in our solar system?", "Jupiter", ["Saturn", "Neptune", "Mars"]),
    ("How many continents are there?", "7", ["5", "6", "8"]),
    ("What is the capital of Japan?", "Tokyo", ["Kyoto", "Osaka", "Seoul"]),
    ("Which gas do plants take in?", "Carbon dioxide", ["Oxygen", "Nitrogen", "Helium"]),
    ("How many sides does a hexagon have?", "6", ["5", "7", "8"]),
    ("Which ocean is the largest?", "Pacific", ["Atlantic", "Indian", "Arctic"]),
    ("What is H2O commonly called?", "Water", ["Salt", "Hydrogen", "Air"]),
    ("Who painted the Mona Lisa?", "Leonardo da Vinci", ["Picasso", "Van Gogh", "Michelangelo"]),
    ("What is the hardest natural substance?", "Diamond", ["Gold", "Iron", "Quartz"]),
    ("How many days are in a leap year?", "366", ["365", "364", "367"]),
    ("Which planet is known as the Red Planet?", "Mars", ["Venus", "Mercury", "Jupiter"]),
    ("What is the capital of France?", "Paris", ["Lyon", "Rome", "Madrid"]),
    ("How many players are on a football (soccer) team on the pitch?", "11", ["9", "10", "12"]),
    ("Which animal is the fastest on land?", "Cheetah", ["Lion", "Horse", "Leopard"]),
    ("What is the smallest prime number?", "2", ["1", "3", "5"]),
    ("Which language has the most native speakers?", "Mandarin Chinese", ["English", "Spanish", "Hindi"]),
    ("What do bees make?", "Honey", ["Silk", "Milk", "Wax paper"]),
    ("Which country gave us pizza?", "Italy", ["Greece", "France", "Spain"]),
    ("How many colors are in a rainbow?", "7", ["5", "6", "8"]),
    ("What is the tallest animal?", "Giraffe", ["Elephant", "Camel", "Ostrich"]),
    ("Which planet has rings and is the second largest?", "Saturn", ["Uranus", "Mars", "Earth"]),
    ("What is the boiling point of water in Celsius?", "100", ["90", "110", "120"]),
    ("Who wrote Romeo and Juliet?", "William Shakespeare", ["Charles Dickens", "Mark Twain", "Homer"]),
    ("Which is the longest river in Africa?", "Nile", ["Congo", "Niger", "Zambezi"]),
    ("How many bones does an adult human have?", "206", ["180", "250", "300"]),
]
TRIVIA_REWARD = 20


class TriviaView(GameView):
    def __init__(self, user_id: int, guild_id: int, question: str, correct: str, options: list):
        super().__init__([user_id], timeout=30)
        self.user_id, self.guild_id, self.question, self.correct = user_id, guild_id, question, correct
        for option in options:
            button = discord.ui.Button(label=option[:80], style=discord.ButtonStyle.secondary)
            button.callback = self.make_callback(option)
            self.add_item(button)

    def make_callback(self, choice: str):
        async def callback(interaction: discord.Interaction):
            await self.answer(interaction, choice)
        return callback

    async def answer(self, interaction: discord.Interaction, choice: str):
        self.stop()
        for item in self.children:
            item.disabled = True
            if item.label == self.correct:
                item.style = discord.ButtonStyle.success
            elif item.label == choice:
                item.style = discord.ButtonStyle.danger
        right = choice == self.correct
        game_done(self.guild_id, self.user_id, right, TRIVIA_REWARD if right else 0, trivia_win=int(right))
        if right:
            add_coins(self.guild_id, self.user_id, TRIVIA_REWARD)
            result = ic(f"\U0001F389 Correct! You earned {TRIVIA_REWARD} coins.")
        else:
            result = f"Wrong. The answer was **{self.correct}**."
        await interaction.response.edit_message(embed=game_card("Trivia", f"**{self.question}**\n\n{result}", "bughunter"), view=self)


@bot.hybrid_command(name="trivia", description="Answer a trivia question and win coins")
@commands.guild_only()
@app_commands.guild_only()
async def trivia(ctx: commands.Context):
    question, correct, wrong = random.choice(TRIVIA)
    options = [correct] + wrong
    random.shuffle(options)
    view = TriviaView(ctx.author.id, ctx.guild.id, question, correct, options)
    view.message = await ctx.send(embed=game_card("Trivia", f"**{question}**\nYou have 30 seconds. Right answer: {TRIVIA_REWARD} coins.", "bughunter"), view=view)


# ----- Slots and gambling -----
SLOT_SYMBOLS = ["\U0001F352", "\U0001F34B", "\U0001F347", "\U0001F514", "\U0001F48E", "7️⃣"]
SLOT_JACKPOTS = {"\U0001F48E": 10, "7️⃣": 15}


@bot.hybrid_command(name="slots", description="Spin the slot machine with your coins")
@commands.guild_only()
@app_commands.guild_only()
@app_commands.describe(bet="Coins to bet, 1 to 1000")
async def slots(ctx: commands.Context, bet: int = 10):
    if not 1 <= bet <= 1000:
        return await ctx.send(st("Choose a bet from 1 to 1000 coins."), ephemeral=True)
    if not take_coins(ctx.guild.id, ctx.author.id, bet):
        return await ctx.send(st(no_coins_text(bet)), ephemeral=True)
    reels = [random.choice(SLOT_SYMBOLS) for _ in range(3)]
    kinds = len(set(reels))
    won = bet * SLOT_JACKPOTS.get(reels[0], 5) if kinds == 1 else int(bet * 1.5) if kinds == 2 else 0
    if won:
        add_coins(ctx.guild.id, ctx.author.id, won)
    game_done(ctx.guild.id, ctx.author.id, won > bet, max(0, won - bet))
    reels = [e(f"chara{SLOT_SYMBOLS.index(symbol) + 1}", symbol) for symbol in reels]
    result = f"You won **{won}** coins!" if won else f"You lost {bet} coins."
    await ctx.send(embed=game_card("Slots", f"# {' '.join(reels)}\n{result}\nBalance: **{wallet(ctx.guild.id, ctx.author.id)[0]}** coins", "sponsor"))


@bot.hybrid_command(name="gamble", description="Bet coins on a coin flip")
@commands.guild_only()
@app_commands.guild_only()
@app_commands.describe(bet="Coins to bet", side="heads or tails")
@app_commands.choices(side=[app_commands.Choice(name="Heads", value="heads"), app_commands.Choice(name="Tails", value="tails")])
async def gamble(ctx: commands.Context, bet: int, side: str = "heads"):
    side = side.lower()
    if side not in ("heads", "tails") or not 1 <= bet <= 1000:
        return await ctx.send(st("Choose a bet from 1 to 1000 coins and heads or tails."), ephemeral=True)
    if not take_coins(ctx.guild.id, ctx.author.id, bet):
        return await ctx.send(st(no_coins_text(bet)), ephemeral=True)
    landed = random.choice(["heads", "tails"])
    if landed == side:
        add_coins(ctx.guild.id, ctx.author.id, bet * 2)
    game_done(ctx.guild.id, ctx.author.id, landed == side, bet if landed == side else 0)
    result = f"It landed on **{landed}**. " + (f"You won {bet} coins!" if landed == side else f"You lost {bet} coins.")
    await ctx.send(st(f"\U0001FA99 {result} Balance: {wallet(ctx.guild.id, ctx.author.id)[0]}"))


@bot.hybrid_command(name="daily", description="Claim your daily coins")
@commands.guild_only()
@app_commands.guild_only()
async def daily(ctx: commands.Context):
    await ctx.send(st(claim_daily(ctx.guild.id, ctx.author.id)))


@bot.hybrid_command(name="balance", aliases=["bal"], description="Show how many coins you have")
@commands.guild_only()
@app_commands.guild_only()
async def balance(ctx: commands.Context, member: Optional[discord.Member] = None):
    member = member or ctx.author
    await ctx.send(st(f"\U0001FA99 {member.mention} has **{wallet(ctx.guild.id, member.id)[0]}** coins."), allowed_mentions=NO_PINGS)


@bot.hybrid_command(name="leaderboard", aliases=["lb", "richest"], description="Show the richest members")
@commands.guild_only()
@app_commands.guild_only()
async def leaderboard(ctx: commands.Context):
    rows = run_sql("SELECT user_id, coins FROM wallets WHERE guild_id=? AND coins>0 ORDER BY coins DESC LIMIT 10", ctx.guild.id)
    lines = [f"**{n}.** <@{user}> {coins} coins" for n, (user, coins) in enumerate(rows, 1)]
    await ctx.send(embed=game_card("Leaderboard", "\n".join(lines) or "Nobody has coins yet. Use the daily command.", "crown"), allowed_mentions=NO_PINGS)


# ----- Blackjack -----
CARD_NAMES = {1: "A", 11: "J", 12: "Q", 13: "K"}


def hand_value(hand: list) -> int:
    total = sum(10 if rank >= 10 else 11 if rank == 1 else rank for rank in hand)
    aces = hand.count(1)
    while total > 21 and aces:
        total, aces = total - 10, aces - 1
    return total


def show_hand(hand: list) -> str:
    return " ".join(f"`{CARD_NAMES.get(rank, rank)}`" for rank in hand)


class BlackjackView(GameView):
    def __init__(self, user_id: int, guild_id: int, bet: int):
        super().__init__([user_id], timeout=120)
        self.user_id, self.guild_id, self.bet = user_id, guild_id, bet
        self.deck = [rank for rank in range(1, 14) for _ in range(4)]
        random.shuffle(self.deck)
        self.player, self.dealer = [self.deck.pop(), self.deck.pop()], [self.deck.pop(), self.deck.pop()]
        self.done = False
        self.add_button_row()

    def add_button_row(self):
        hit = discord.ui.Button(label="Hit", style=discord.ButtonStyle.primary)
        stand = discord.ui.Button(label="Stand", style=discord.ButtonStyle.success)
        hit.callback, stand.callback = self.hit, self.stand
        self.add_item(hit)
        self.add_item(stand)

    def embed(self, reveal: bool, result: str = "") -> discord.Embed:
        dealer = show_hand(self.dealer) + f" = {hand_value(self.dealer)}" if reveal else f"`{CARD_NAMES.get(self.dealer[0], self.dealer[0])}` `?`"
        text = (f"**Your hand:** {show_hand(self.player)} = {hand_value(self.player)}\n**Dealer:** {dealer}\n"
                f"**Bet:** {self.bet} coins\n\n{result}")
        return game_card("Blackjack", text, "sponsor")

    def settle(self) -> str:
        """Plays the dealer, pays the player and returns the result text."""
        self.done = True
        mine = hand_value(self.player)
        if mine <= 21:
            while hand_value(self.dealer) < 17:
                self.dealer.append(self.deck.pop())
        theirs = hand_value(self.dealer)
        natural = mine == 21 and len(self.player) == 2
        if mine > 21:
            payout, text = 0, f"Bust! You lost {self.bet} coins."
        elif natural and not (theirs == 21 and len(self.dealer) == 2):
            payout, text = int(self.bet * 2.5), "Blackjack!"
        elif theirs > 21 or mine > theirs:
            payout, text = self.bet * 2, "You win!"
        elif mine == theirs:
            payout, text = self.bet, "Push. Your bet was returned."
        else:
            payout, text = 0, f"Dealer wins. You lost {self.bet} coins."
        game_done(self.guild_id, self.user_id, payout > self.bet, max(0, payout - self.bet))
        if payout:
            add_coins(self.guild_id, self.user_id, payout)
            if payout > self.bet:
                text += f" You won {payout - self.bet} coins."
        return text + f"\nBalance: {wallet(self.guild_id, self.user_id)[0]}"

    async def finish(self, interaction: discord.Interaction):
        self.stop()
        for item in self.children:
            item.disabled = True
        await interaction.response.edit_message(embed=self.embed(True, self.settle()), view=self)

    async def hit(self, interaction: discord.Interaction):
        self.player.append(self.deck.pop())
        if hand_value(self.player) >= 21:
            return await self.finish(interaction)
        await interaction.response.edit_message(embed=self.embed(False))

    async def stand(self, interaction: discord.Interaction):
        await self.finish(interaction)


@bot.hybrid_command(name="blackjack", aliases=["bj"], description="Play blackjack with your coins")
@commands.guild_only()
@app_commands.guild_only()
@app_commands.describe(bet="Coins to bet, 1 to 1000")
async def blackjack(ctx: commands.Context, bet: int = 20):
    if not 1 <= bet <= 1000:
        return await ctx.send(st("Choose a bet from 1 to 1000 coins."), ephemeral=True)
    if not take_coins(ctx.guild.id, ctx.author.id, bet):
        return await ctx.send(st(no_coins_text(bet)), ephemeral=True)
    view = BlackjackView(ctx.author.id, ctx.guild.id, bet)
    if hand_value(view.player) == 21:  # a natural blackjack ends the game at once
        view.stop()
        return await ctx.send(embed=view.embed(True, view.settle()))
    view.message = await ctx.send(embed=view.embed(False), view=view)


# ----- Hangman and number guessing -----
HANGMAN_WORDS = ["python", "discord", "server", "keyboard", "rainbow", "pirate", "galaxy", "castle", "dragon", "planet",
                 "jungle", "guitar", "pizza", "robot", "island", "thunder", "wizard", "volcano", "diamond", "mystery",
                 "rocket", "garden", "bridge", "forest", "monster", "silver", "winter", "puzzle", "magnet", "lantern"]
HANGMAN_STAGES = ["", " O", " O\n |", " O\n/|", " O\n/|\\", " O\n/|\\\n/", " O\n/|\\\n/ \\"]


class GuessModal(discord.ui.Modal):
    def __init__(self, game, title: str, label: str, length: int):
        super().__init__(title=title)
        self.game = game
        self.value = discord.ui.TextInput(label=label, max_length=length)
        self.add_item(self.value)

    async def on_submit(self, interaction: discord.Interaction):
        await self.game.guess(interaction, self.value.value.strip().lower())

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        print(f"Guess form error: {error!r}")
        await say(interaction, "Something went wrong. Check my permissions and the console.")


class HangmanView(GameView):
    def __init__(self, user_id: int, guild_id: int):
        super().__init__([user_id], timeout=300)
        self.user_id, self.guild_id = user_id, guild_id
        self.word, self.guessed, self.lives, self.result = random.choice(HANGMAN_WORDS), set(), 6, ""
        button = discord.ui.Button(label="Guess", style=discord.ButtonStyle.primary)
        button.callback = self.open_form
        self.add_item(button)

    def embed(self) -> discord.Embed:
        shown = " ".join(c.upper() if c in self.guessed else "_" for c in self.word)
        art = HANGMAN_STAGES[6 - self.lives] or "(no mistakes yet)"
        wrong = ", ".join(sorted(c for c in self.guessed if c not in self.word)) or "none"
        return game_card("Hangman", f"```\n{art}\n```\n# `{shown}`\nWrong letters: {wrong}\nLives left: **{self.lives}**\n{self.result}", "roleplay")

    async def open_form(self, interaction: discord.Interaction):
        await interaction.response.send_modal(GuessModal(self, "Hangman", "A letter or the whole word", 20))

    async def guess(self, interaction: discord.Interaction, value: str):
        if self.is_finished():
            return await say(interaction, "This game is over.")
        if not value.isalpha():
            return await say(interaction, "Enter letters only.")
        if len(value) == 1:
            if value in self.guessed:
                return await say(interaction, "You already tried that letter.")
            self.guessed.add(value)
            if value not in self.word:
                self.lives -= 1
        elif value == self.word:
            self.guessed |= set(self.word)
        else:
            self.lives -= 1
        won = all(c in self.guessed for c in self.word)
        if won:
            add_coins(self.guild_id, self.user_id, 15)
            self.result = ic("\U0001F389 You got it! You earned 15 coins.")
        elif self.lives <= 0:
            self.result = f"You lost. The word was **{self.word}**."
        if won or self.lives <= 0:
            game_done(self.guild_id, self.user_id, won, 15 if won else 0)
            self.stop()
            for item in self.children:
                item.disabled = True
        await interaction.response.edit_message(embed=self.embed(), view=self)


@bot.hybrid_command(name="hangman", description="Guess the hidden word")
@commands.guild_only()
@app_commands.guild_only()
async def hangman(ctx: commands.Context):
    view = HangmanView(ctx.author.id, ctx.guild.id)
    view.message = await ctx.send(embed=view.embed(), view=view)


class NumberGuessView(GameView):
    def __init__(self, user_id: int, guild_id: int):
        super().__init__([user_id], timeout=300)
        self.user_id, self.guild_id = user_id, guild_id
        self.number, self.tries, self.hint = random.randint(1, 100), 7, "Guess a number from 1 to 100."
        button = discord.ui.Button(label="Guess", style=discord.ButtonStyle.primary)
        button.callback = self.open_form
        self.add_item(button)

    def embed(self) -> discord.Embed:
        return game_card("Number Guess", f"{self.hint}\nTries left: **{self.tries}**", "bughunter")

    async def open_form(self, interaction: discord.Interaction):
        await interaction.response.send_modal(GuessModal(self, "Number Guess", "Your guess (1 to 100)", 3))

    async def guess(self, interaction: discord.Interaction, value: str):
        if self.is_finished():
            return await say(interaction, "This game is over.")
        if not value.isdigit() or not 1 <= int(value) <= 100:
            return await say(interaction, "Enter a number from 1 to 100.")
        number = int(value)
        self.tries -= 1
        if number == self.number:
            add_coins(self.guild_id, self.user_id, 25)
            self.hint = ic(f"\U0001F389 Correct, it was **{self.number}**! You earned 25 coins.")
        elif self.tries <= 0:
            self.hint = f"Out of tries. The number was **{self.number}**."
        else:
            self.hint = f"{number} is too {'low' if number < self.number else 'high'}. Try again."
        if number == self.number or self.tries <= 0:
            won = number == self.number
            game_done(self.guild_id, self.user_id, won, 25 if won else 0)
            self.stop()
            for item in self.children:
                item.disabled = True
        await interaction.response.edit_message(embed=self.embed(), view=self)


@bot.hybrid_command(name="guess", description="Guess my number from 1 to 100")
@commands.guild_only()
@app_commands.guild_only()
async def guess_game(ctx: commands.Context):
    view = NumberGuessView(ctx.author.id, ctx.guild.id)
    view.message = await ctx.send(embed=view.embed(), view=view)


# ----- Would you rather, truth, dare, riddles -----
WOULD_YOU_RATHER = [
    ("Be able to fly", "Be invisible"), ("Never use social media again", "Never watch videos again"),
    ("Live in the past", "Live in the future"), ("Have unlimited money", "Have unlimited time"),
    ("Always be 10 minutes late", "Always be 20 minutes early"), ("Be a famous singer", "Be a famous gamer"),
    ("Read minds", "See the future"), ("Live in space", "Live under the sea"),
    ("Only eat pizza forever", "Only eat burgers forever"), ("Talk to animals", "Speak every language"),
    ("Have a pet dragon", "Have a pet robot"), ("Never sleep", "Never eat"),
]
TRUTHS = ["What is your most embarrassing moment?", "What is the last lie you told?", "What is a secret talent you have?",
          "Who in this server would you swap lives with for a day?", "What is the weirdest food you like?",
          "What is your biggest fear?", "What was your first online username?", "What is the worst gift you ever got?",
          "What app do you use the most?", "What is a rule you always break?"]
DARES = ["Change your nickname to something silly for an hour.", "Send the last emoji you used 10 times.",
         "Type with your eyes closed for one message.", "Say something nice about the last person who spoke.",
         "Post your most used emoji and explain why.", "Talk like a pirate for the next 5 messages.",
         "Share the song you listened to last.", "Write a two line poem about this channel.",
         "Describe your day using only emojis.", "Compliment three people in this server."]
RIDDLES = [("What has keys but cannot open locks?", "A keyboard"), ("What gets wetter the more it dries?", "A towel"),
           ("What has a neck but no head?", "A bottle"), ("What can you catch but not throw?", "A cold"),
           ("What has hands but cannot clap?", "A clock"), ("What goes up but never comes down?", "Your age"),
           ("What has many teeth but cannot bite?", "A comb"), ("The more you take, the more you leave behind. What am I?", "Footsteps")]


class WouldYouRatherView(IconView):
    def __init__(self, first: str, second: str):
        super().__init__(timeout=600)
        self.first, self.second, self.votes = first, second, {}
        for number, label in enumerate((first, second)):
            button = discord.ui.Button(label=label[:80], style=discord.ButtonStyle.primary if number == 0 else discord.ButtonStyle.success)
            button.callback = self.make_callback(number)
            self.add_item(button)

    def make_callback(self, number: int):
        async def callback(interaction: discord.Interaction):
            self.votes[interaction.user.id] = number
            await interaction.response.edit_message(embed=self.embed())
        return callback

    def embed(self) -> discord.Embed:
        total = len(self.votes)
        counts = [sum(1 for v in self.votes.values() if v == n) for n in (0, 1)]
        lines = []
        for label, count in zip((self.first, self.second), counts):
            percent = round(count * 100 / total) if total else 0
            lines.append(f"**{label}**\n`{meter(percent)}` {percent}% ({count})")
        return game_card("Would You Rather", "\n\n".join(lines) + f"\n\nVotes: {total}. You can change your vote.", "reactionrole")


@bot.hybrid_command(name="wouldyourather", aliases=["wyr"], description="Vote on a would you rather question")
async def wouldyourather(ctx: commands.Context):
    view = WouldYouRatherView(*random.choice(WOULD_YOU_RATHER))
    await ctx.send(embed=view.embed(), view=view)


@bot.hybrid_command(name="truth", description="Get a truth question")
async def truth(ctx: commands.Context):
    await ctx.send(embed=game_card("Truth", random.choice(TRUTHS), "bughunter"))


@bot.hybrid_command(name="dare", description="Get a dare")
async def dare(ctx: commands.Context):
    await ctx.send(embed=game_card("Dare", random.choice(DARES), "roleplay"))


class RiddleView(IconView):
    def __init__(self, question: str, answer: str):
        super().__init__(timeout=300)
        self.question, self.answer = question, answer
        button = discord.ui.Button(label="Reveal Answer", style=discord.ButtonStyle.primary)
        button.callback = self.reveal
        self.add_item(button)

    async def reveal(self, interaction: discord.Interaction):
        self.stop()
        for item in self.children:
            item.disabled = True
        await interaction.response.edit_message(embed=game_card("Riddle", f"**{self.question}**\n\nAnswer: **{self.answer}**", "bughunter"), view=self)


@bot.hybrid_command(name="riddle", description="Get a riddle to solve")
async def riddle(ctx: commands.Context):
    question, answer = random.choice(RIDDLES)
    await ctx.send(embed=game_card("Riddle", f"**{question}**\n\nThink, then press the button.", "bughunter"), view=RiddleView(question, answer))


# ----- Jokes, facts and text fun -----
JOKES = ["Why do programmers prefer dark mode? Because light attracts bugs.",
         "I told my computer I needed a break. It said no problem and went to sleep.",
         "Why did the scarecrow win an award? He was outstanding in his field.",
         "What do you call fake spaghetti? An impasta.",
         "Why did the bike fall over? It was two tired.",
         "How does a penguin build a house? Igloos it together.",
         "Why can't you trust stairs? They are always up to something.",
         "What did one wall say to the other? I'll meet you at the corner."]
FACTS = ["Honey never spoils. Archaeologists found edible honey in ancient tombs.",
         "Octopuses have three hearts.", "A day on Venus is longer than its year.",
         "Bananas are berries, but strawberries are not.", "Sharks are older than trees.",
         "There are more stars in the universe than grains of sand on Earth.",
         "Your brain uses about 20 percent of your body's energy.", "A group of flamingos is called a flamboyance."]


@bot.hybrid_command(name="joke", description="Hear a joke")
async def joke(ctx: commands.Context):
    await ctx.send(st(f"\U0001F600 {random.choice(JOKES)}"))


@bot.hybrid_command(name="fact", description="Learn a random fact")
async def fact(ctx: commands.Context):
    await ctx.send(st(f"\U0001F4A1 {random.choice(FACTS)}"))


@bot.hybrid_command(name="reverse", description="Reverse your text")
async def reverse(ctx: commands.Context, *, text: str):
    await ctx.send(st(discord.utils.escape_markdown(text[::-1][:1500])), allowed_mentions=NO_PINGS)


@bot.hybrid_command(name="mock", description="tUrN yOuR tExT iNtO mOcKiNg TeXt")
async def mock(ctx: commands.Context, *, text: str):
    out = "".join(c.upper() if i % 2 else c.lower() for i, c in enumerate(text[:1500]))
    await ctx.send(st(discord.utils.escape_markdown(out)), allowed_mentions=NO_PINGS)


@bot.hybrid_command(name="ship", description="Check how well two members match")
@commands.guild_only()
@app_commands.guild_only()
async def ship(ctx: commands.Context, first: discord.Member, second: Optional[discord.Member] = None):
    second = second or ctx.author
    percent = (first.id + second.id) % 101  # the same pair always gets the same result
    text = f"{first.mention} and {second.mention}\n`{meter(percent)}` `{percent}%`"
    await ctx.send(embed=game_card("Ship", text, "rex_love"), allowed_mentions=NO_PINGS)


async def social_action(ctx: commands.Context, member: discord.Member, verb: str, mark: str):
    text = (f"{ctx.author.mention} {verb} themselves. Awkward." if member == ctx.author
            else f"{ctx.author.mention} {verb} {member.mention}!")
    action = ctx.command.name
    if icon_art(e(action, "")):
        return await ctx.send(embed=simple_card(action.title(), text, action), allowed_mentions=NO_PINGS)
    await ctx.send(st(f"{mark} {text}"), allowed_mentions=NO_PINGS)


@bot.hybrid_command(name="hug", description="Give someone a hug")
@commands.guild_only()
@app_commands.guild_only()
async def hug(ctx: commands.Context, member: discord.Member):
    await social_action(ctx, member, "hugs", "\U0001F917")


@bot.hybrid_command(name="slap", description="Playfully slap someone")
@commands.guild_only()
@app_commands.guild_only()
async def slap(ctx: commands.Context, member: discord.Member):
    await social_action(ctx, member, "slaps", "\U0001F44B")


@bot.hybrid_command(name="pat", description="Pat someone on the head")
@commands.guild_only()
@app_commands.guild_only()
async def pat(ctx: commands.Context, member: discord.Member):
    await social_action(ctx, member, "pats", "\U0001F43E")


@bot.hybrid_command(name="highfive", description="Give someone a high five")
@commands.guild_only()
@app_commands.guild_only()
async def highfive(ctx: commands.Context, member: discord.Member):
    await social_action(ctx, member, "high-fives", "✋")


# ============================================================
#          Quests, triggers, economy, new games, tools
# ============================================================
for _table in (
    "quest_progress (guild_id INTEGER, user_id INTEGER, period TEXT, stat TEXT, amount INTEGER, PRIMARY KEY (guild_id, user_id, period, stat))",
    "quest_assigned (guild_id INTEGER, user_id INTEGER, period TEXT, slot INTEGER, quest TEXT, PRIMARY KEY (guild_id, user_id, period, slot))",
    "quest_claims (guild_id INTEGER, user_id INTEGER, period TEXT, quest TEXT, PRIMARY KEY (guild_id, user_id, period, quest))",
    "quest_rerolls (guild_id INTEGER, user_id INTEGER, period TEXT, PRIMARY KEY (guild_id, user_id, period))",
    "bank (guild_id INTEGER, user_id INTEGER, coins INTEGER DEFAULT 0, PRIMARY KEY (guild_id, user_id))",
    "cooldowns (guild_id INTEGER, user_id INTEGER, action TEXT, ready INTEGER, PRIMARY KEY (guild_id, user_id, action))",
    "loot (guild_id INTEGER, user_id INTEGER, item TEXT, qty INTEGER, PRIMARY KEY (guild_id, user_id, item))",
    "triggers (guild_id INTEGER, phrase TEXT, response TEXT, mode TEXT, enabled INTEGER, uses INTEGER, author_id INTEGER, PRIMARY KEY (guild_id, phrase))",
    "afk (guild_id INTEGER, user_id INTEGER, reason TEXT, since INTEGER, PRIMARY KEY (guild_id, user_id))",
):
    db.execute(f"CREATE TABLE IF NOT EXISTS {_table}")
db.commit()


def ni(new: str, old: str) -> str:
    """Use a new icon when the active theme has it, otherwise an older one."""
    return new if new in APP_EMOJIS else old


def server_command(name: str, description: str, aliases: Optional[list] = None):
    """Hybrid command that only works inside a server."""
    def decorator(func):
        func = commands.guild_only()(func)
        func = app_commands.guild_only()(func)
        return bot.hybrid_command(name=name, description=description, aliases=aliases or [])(func)
    return decorator


# ---------------- Quests ----------------
# id: (stat, goal, reward, text)
DAILY_QUESTS = {
    "d_play": ("play", 5, 60, "Play 5 games"),
    "d_win": ("win", 3, 80, "Win 3 games"),
    "d_trivia": ("trivia_win", 2, 60, "Answer 2 trivia questions correctly"),
    "d_work": ("work", 2, 70, "Work 2 times"),
    "d_fish": ("fish", 5, 60, "Go fishing 5 times"),
    "d_mine": ("mine", 4, 60, "Go mining 4 times"),
    "d_hunt": ("hunt", 3, 60, "Go hunting 3 times"),
    "d_earn": ("earn", 200, 75, "Earn 200 coins"),
    "d_daily": ("daily", 1, 40, "Claim your daily coins"),
    "d_sell": ("sell", 8, 50, "Sell 8 pieces of loot"),
    "d_math": ("math_win", 3, 60, "Win 3 math races"),
}
WEEKLY_QUESTS = {
    "w_play": ("play", 30, 300, "Play 30 games"),
    "w_win": ("win", 15, 400, "Win 15 games"),
    "w_work": ("work", 10, 300, "Work 10 times"),
    "w_fish": ("fish", 30, 300, "Go fishing 30 times"),
    "w_mine": ("mine", 25, 300, "Go mining 25 times"),
    "w_hunt": ("hunt", 20, 300, "Go hunting 20 times"),
    "w_earn": ("earn", 1500, 400, "Earn 1500 coins"),
    "w_daily": ("daily", 5, 250, "Claim daily coins on 5 days"),
}
ACHIEVEMENTS = {
    "a_play1": ("play", 10, 100, "Rookie: play 10 games"),
    "a_play2": ("play", 100, 500, "Veteran: play 100 games"),
    "a_win1": ("win", 25, 250, "Winner: win 25 games"),
    "a_win2": ("win", 250, 1500, "Champion: win 250 games"),
    "a_work": ("work", 50, 500, "Hard worker: work 50 times"),
    "a_fish": ("fish", 100, 500, "Angler: fish 100 times"),
    "a_mine": ("mine", 100, 500, "Miner: mine 100 times"),
    "a_hunt": ("hunt", 100, 500, "Hunter: hunt 100 times"),
    "a_earn": ("earn", 10000, 1000, "Tycoon: earn 10000 coins"),
}
QUEST_POOLS = {"day": (DAILY_QUESTS, 3), "week": (WEEKLY_QUESTS, 2)}
REROLL_COST = 50


def quest_period(kind: str) -> str:
    now = datetime.now(timezone.utc)
    if kind == "day":
        return f"d:{now:%Y-%m-%d}"
    if kind == "week":
        year, week, _ = now.isocalendar()
        return f"w:{year}-{week:02d}"
    return "all"


def quest_reset(kind: str) -> int:
    """Unix time when the current day or week of quests ends (UTC)."""
    now = datetime.now(timezone.utc)
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    if kind == "week":
        midnight += timedelta(days=6 - now.weekday())
    return int(midnight.timestamp())


def quest_event(guild_id: int, user_id: int, **stats):
    """Record progress, for example quest_event(g, u, play=1, win=1, earn=20)."""
    for stat, amount in stats.items():
        if amount <= 0:
            continue
        for kind in ("day", "week", "all"):
            run_sql("INSERT INTO quest_progress VALUES (?, ?, ?, ?, ?) ON CONFLICT(guild_id, user_id, period, stat) "
                    "DO UPDATE SET amount=amount+excluded.amount", guild_id, user_id, quest_period(kind), stat, int(amount))


def game_done(guild_id: int, user_id: int, won: bool, profit: int = 0, **extra):
    quest_event(guild_id, user_id, play=1, win=int(won), earn=profit, **extra)


def quest_amount(guild_id: int, user_id: int, period: str, stat: str) -> int:
    rows = run_sql("SELECT amount FROM quest_progress WHERE guild_id=? AND user_id=? AND period=? AND stat=?",
                   guild_id, user_id, period, stat)
    return rows[0][0] if rows else 0


def assigned_quests(guild_id: int, user_id: int, kind: str) -> list:
    """The quest ids this member has for the current day or week (picked on first use)."""
    pool, count = QUEST_POOLS[kind]
    period = quest_period(kind)
    query = "SELECT slot, quest FROM quest_assigned WHERE guild_id=? AND user_id=? AND period=? ORDER BY slot"
    rows = run_sql(query, guild_id, user_id, period)
    if not rows:
        for slot, quest in enumerate(random.sample(list(pool), count), 1):
            run_sql("INSERT OR IGNORE INTO quest_assigned VALUES (?, ?, ?, ?, ?)", guild_id, user_id, period, slot, quest)
        rows = run_sql(query, guild_id, user_id, period)
    return [quest for _, quest in rows if quest in pool]


def quest_claimed(guild_id: int, user_id: int, period: str, quest: str) -> bool:
    return bool(run_sql("SELECT 1 FROM quest_claims WHERE guild_id=? AND user_id=? AND period=? AND quest=?",
                        guild_id, user_id, period, quest))


def claim_quests(guild_id: int, user_id: int) -> str:
    """Pays every finished quest and achievement that was not paid yet."""
    groups = [("day", DAILY_QUESTS, assigned_quests(guild_id, user_id, "day")),
              ("week", WEEKLY_QUESTS, assigned_quests(guild_id, user_id, "week")),
              ("all", ACHIEVEMENTS, list(ACHIEVEMENTS))]
    done, total = 0, 0
    for kind, pool, ids in groups:
        period = quest_period(kind)
        for quest in ids:
            stat, goal, reward, _ = pool[quest]
            if quest_amount(guild_id, user_id, period, stat) < goal:
                continue
            cursor = db.execute("INSERT OR IGNORE INTO quest_claims VALUES (?, ?, ?, ?)", (guild_id, user_id, period, quest))
            db.commit()
            if cursor.rowcount:
                add_coins(guild_id, user_id, reward)
                done, total = done + 1, total + reward
    if not done:
        return "No finished quests to claim yet."
    return f"You claimed {done} quest reward(s) for **{total}** coins."


def quest_embed(member: discord.Member, kind: str) -> discord.Embed:
    guild_id, user_id = member.guild.id, member.id
    period = quest_period(kind)
    if kind == "all":
        title, pool, ids, reset = "Achievements", ACHIEVEMENTS, list(ACHIEVEMENTS), "These never reset."
    else:
        title = "Daily Quests" if kind == "day" else "Weekly Quests"
        pool, ids = QUEST_POOLS[kind][0], assigned_quests(guild_id, user_id, kind)
        reset = f"New quests <t:{quest_reset(kind)}:R>."
    lines = [member.mention]
    for number, quest in enumerate(ids, 1):
        stat, goal, reward, text = pool[quest]
        have = min(goal, quest_amount(guild_id, user_id, period, stat))
        if quest_claimed(guild_id, user_id, period, quest):
            mark, state = e("Tick", "✅"), "Claimed"
        elif have >= goal:
            mark, state = e("giftbox", "\U0001F381"), "**Ready to claim**"
        else:
            mark, state = e(ni("quest", "page"), "\U0001F4DC"), f"{have}/{goal}"
        lines.append(f"{mark} **{number}. {text}** ({reward} coins)\n`{meter(have * 100 // goal)}` {state}")
    lines.append(reset)
    return simple_card(title, "\n".join(lines), ni("quest", "TADAA"))


class QuestView(OwnerView):
    def __init__(self, member: discord.Member):
        super().__init__(member.id)
        self.member, self.kind = member, "day"
        self.add_button("Daily", "white_time", "\U0001F4C5", self.make_page("day"), style=discord.ButtonStyle.primary)
        self.add_button("Weekly", "page", "\U0001F5D3", self.make_page("week"))
        self.add_button("Achievements", "crown", "\U0001F3C6", self.make_page("all"))
        self.add_button("Claim Rewards", "giftbox", "\U0001F381", self.claim, style=discord.ButtonStyle.success)

    def make_page(self, kind: str):
        async def show(interaction):
            self.kind = kind
            await interaction.response.edit_message(embed=quest_embed(self.member, kind))
        return show

    async def claim(self, interaction):
        result = claim_quests(interaction.guild_id, interaction.user.id)
        await interaction.response.edit_message(embed=quest_embed(self.member, self.kind))
        await say(interaction, result)


async def show_quests(ctx: commands.Context, kind: str):
    view = QuestView(ctx.author)
    view.kind = kind
    await send_menu(ctx, view, quest_embed(ctx.author, kind))


@bot.hybrid_group(name="quest", fallback="daily", description="Quests that pay coins", invoke_without_command=True)
@app_commands.guild_only()
@commands.guild_only()
async def quest_group(ctx: commands.Context):
    await show_quests(ctx, "day")


@quest_group.command(name="weekly", description="Your weekly quests")
@commands.guild_only()
async def quest_weekly(ctx: commands.Context):
    await show_quests(ctx, "week")


@quest_group.command(name="achievements", description="Lifetime goals with big rewards")
@commands.guild_only()
async def quest_achievements(ctx: commands.Context):
    await show_quests(ctx, "all")


@quest_group.command(name="claim", description="Claim every finished quest")
@commands.guild_only()
async def quest_claim(ctx: commands.Context):
    await ctx.send(st(claim_quests(ctx.guild.id, ctx.author.id)))


@quest_group.command(name="reroll", description="Swap one daily quest (once a day, costs coins)")
@app_commands.describe(number="Which daily quest: 1, 2 or 3")
@commands.guild_only()
async def quest_reroll(ctx: commands.Context, number: int):
    guild_id, user_id, period = ctx.guild.id, ctx.author.id, quest_period("day")
    ids = assigned_quests(guild_id, user_id, "day")
    if not 1 <= number <= len(ids):
        return await ctx.send(st(f"Choose a quest number from 1 to {len(ids)}."), ephemeral=True)
    old = ids[number - 1]
    if quest_claimed(guild_id, user_id, period, old):
        return await ctx.send(st("That quest is already claimed."), ephemeral=True)
    if run_sql("SELECT 1 FROM quest_rerolls WHERE guild_id=? AND user_id=? AND period=?", guild_id, user_id, period):
        return await ctx.send(st("You already used your reroll today."), ephemeral=True)
    wallet(guild_id, user_id)
    if not take_coins(guild_id, user_id, REROLL_COST):
        return await ctx.send(st(no_coins_text(REROLL_COST)), ephemeral=True)
    choices = [q for q in DAILY_QUESTS if q not in ids and not quest_claimed(guild_id, user_id, period, q)]
    new = random.choice(choices)
    run_sql("INSERT INTO quest_rerolls VALUES (?, ?, ?)", guild_id, user_id, period)
    run_sql("UPDATE quest_assigned SET quest=? WHERE guild_id=? AND user_id=? AND period=? AND quest=?",
            new, guild_id, user_id, period, old)
    await ctx.send(st(f"New quest: **{DAILY_QUESTS[new][3]}** (cost {REROLL_COST} coins)."))


@quest_group.command(name="top", description="Members who finished the most quests")
@commands.guild_only()
async def quest_top(ctx: commands.Context):
    rows = run_sql("SELECT user_id, COUNT(*) AS total FROM quest_claims WHERE guild_id=? GROUP BY user_id "
                   "ORDER BY total DESC LIMIT 10", ctx.guild.id)
    lines = [f"**{n}.** <@{user}> {total} quests" for n, (user, total) in enumerate(rows, 1)]
    await ctx.send(embed=game_card("Quest Leaderboard", "\n".join(lines) or "Nobody has finished a quest yet.", "crown"),
                   allowed_mentions=NO_PINGS)


# ---------------- Economy ----------------
# name: (sell price, how often it appears)
LOOT_TABLES = {
    "fish": {"Old Boot": (1, 20), "Sardine": (8, 40), "Salmon": (18, 25), "Pufferfish": (35, 10), "Golden Koi": (120, 5)},
    "mine": {"Stone": (3, 35), "Coal": (8, 30), "Iron Ore": (20, 22), "Gold Ore": (45, 10), "Spirit Crystal": (150, 3)},
    "hunt": {"Slime Gel": (10, 45), "Wolf Fang": (25, 30), "Shadow Pelt": (45, 17), "Phoenix Feather": (110, 6),
             "Dragon Scale": (250, 2)},
}
LOOT_PRICES = {name: price for table in LOOT_TABLES.values() for name, (price, _) in table.items()}
COOLDOWNS = {"work": 1800, "fish": 60, "mine": 90, "hunt": 120, "beg": 60, "crime": 600, "rob": 1800, "mathrace": 30}
JOBS = ["ran a ramen stall", "guarded the village gate", "delivered scrolls", "trained new adventurers",
        "repaired an airship", "baked melon bread", "mapped a dungeon", "walked a spirit fox"]


def cooldown_left(guild_id: int, user_id: int, action: str) -> int:
    """Unix time when the action is ready again, or 0 if it is ready now."""
    rows = run_sql("SELECT ready FROM cooldowns WHERE guild_id=? AND user_id=? AND action=?", guild_id, user_id, action)
    return rows[0][0] if rows and rows[0][0] > time.time() else 0


def start_cooldown(guild_id: int, user_id: int, action: str):
    run_sql("REPLACE INTO cooldowns VALUES (?, ?, ?, ?)", guild_id, user_id, action, int(time.time()) + COOLDOWNS[action])


async def on_cooldown(ctx: commands.Context, action: str) -> bool:
    ready = cooldown_left(ctx.guild.id, ctx.author.id, action)
    if ready:
        await ctx.send(st(f"Please wait. You can use this again <t:{ready}:R>."), ephemeral=True)
    return bool(ready)


def add_loot(guild_id: int, user_id: int, item: str):
    run_sql("INSERT INTO loot VALUES (?, ?, ?, 1) ON CONFLICT(guild_id, user_id, item) DO UPDATE SET qty=qty+1",
            guild_id, user_id, item)


def bank_balance(guild_id: int, user_id: int) -> int:
    run_sql("INSERT OR IGNORE INTO bank (guild_id, user_id) VALUES (?, ?)", guild_id, user_id)
    return run_sql("SELECT coins FROM bank WHERE guild_id=? AND user_id=?", guild_id, user_id)[0][0]


def parse_amount(text: str, available: int) -> Optional[int]:
    """'all' or a positive number. Returns None if it is not valid."""
    text = text.strip().lower()
    if text == "all":
        return available or None
    return int(text) if re.fullmatch(r"[0-9]{1,12}", text) and int(text) > 0 else None


async def eco_card(ctx: commands.Context, title: str, text: str, icon: str):
    await ctx.send(embed=game_card(title, text, icon), allowed_mentions=NO_PINGS)


async def gather(ctx: commands.Context, action: str, verb: str, icon: str):
    if await on_cooldown(ctx, action):
        return
    start_cooldown(ctx.guild.id, ctx.author.id, action)
    table = LOOT_TABLES[action]
    item = random.choices(list(table), weights=[chance for _, chance in table.values()])[0]
    add_loot(ctx.guild.id, ctx.author.id, item)
    quest_event(ctx.guild.id, ctx.author.id, **{action: 1})
    await eco_card(ctx, action.title(), f"{ctx.author.mention} {verb} **{item}** (worth {table[item][0]} coins).\n"
                   "Use **eco sell** to turn loot into coins.", ni(action, icon))


def cooldown_embed(member: discord.Member) -> discord.Embed:
    lines = []
    for action in ("work", "fish", "mine", "hunt", "beg", "crime", "rob"):
        ready = cooldown_left(member.guild.id, member.id, action)
        lines.append(f"**{action.title()}**: " + (f"<t:{ready}:R>" if ready else "Ready"))
    return simple_card("Economy", f"{member.mention}\n" + "\n".join(lines), "sponsor")


@bot.hybrid_group(name="eco", fallback="cooldowns", description="Jobs, loot, bank and more", invoke_without_command=True)
@app_commands.guild_only()
@commands.guild_only()
async def eco_group(ctx: commands.Context):
    await ctx.send(embed=cooldown_embed(ctx.author), allowed_mentions=NO_PINGS)


@eco_group.command(name="work", description="Work a shift for coins")
@commands.guild_only()
async def eco_work(ctx: commands.Context):
    if await on_cooldown(ctx, "work"):
        return
    start_cooldown(ctx.guild.id, ctx.author.id, "work")
    pay = random.randint(40, 90)
    add_coins(ctx.guild.id, ctx.author.id, pay)
    quest_event(ctx.guild.id, ctx.author.id, work=1, earn=pay)
    await eco_card(ctx, "Work", f"{ctx.author.mention} {random.choice(JOBS)} and earned **{pay}** coins.", ni("work", "staff"))


@eco_group.command(name="fish", description="Catch fish to sell")
@commands.guild_only()
async def eco_fish(ctx: commands.Context):
    await gather(ctx, "fish", "caught a", "TADAA")


@eco_group.command(name="mine", description="Dig up ores to sell")
@commands.guild_only()
async def eco_mine(ctx: commands.Context):
    await gather(ctx, "mine", "dug up", "gears")


@eco_group.command(name="hunt", description="Hunt monsters for drops")
@commands.guild_only()
async def eco_hunt(ctx: commands.Context):
    await gather(ctx, "hunt", "came back with a", "bughunter")


@eco_group.command(name="beg", description="Ask strangers for spare coins")
@commands.guild_only()
async def eco_beg(ctx: commands.Context):
    if await on_cooldown(ctx, "beg"):
        return
    start_cooldown(ctx.guild.id, ctx.author.id, "beg")
    got = random.choice([0, 0, random.randint(1, 20), random.randint(1, 20), random.randint(1, 20)])
    if got:
        add_coins(ctx.guild.id, ctx.author.id, got)
        quest_event(ctx.guild.id, ctx.author.id, earn=got)
    text = f"A kind traveller gave you **{got}** coins." if got else "Everyone walked past. You got nothing."
    await eco_card(ctx, "Beg", text, "sponsor")


@eco_group.command(name="crime", description="Risky job: big reward or a fine")
@commands.guild_only()
async def eco_crime(ctx: commands.Context):
    if await on_cooldown(ctx, "crime"):
        return
    start_cooldown(ctx.guild.id, ctx.author.id, "crime")
    coins = wallet(ctx.guild.id, ctx.author.id)[0]
    if random.random() < 0.55:
        got = random.randint(80, 200)
        add_coins(ctx.guild.id, ctx.author.id, got)
        quest_event(ctx.guild.id, ctx.author.id, earn=got)
        text = f"The plan worked. You got **{got}** coins."
    else:
        fine = min(coins, random.randint(50, 120))
        if fine:
            take_coins(ctx.guild.id, ctx.author.id, fine)
        text = f"You were caught and paid a fine of **{fine}** coins."
    await eco_card(ctx, "Crime", text, "security")


@eco_group.command(name="rob", description="Try to take coins from a member's wallet")
@commands.guild_only()
async def eco_rob(ctx: commands.Context, member: discord.Member):
    guild_id, user_id = ctx.guild.id, ctx.author.id
    if (get_setting(guild_id, "robbing") or {}).get("off"):
        return await ctx.send(st("Robbing is turned off in this server."), ephemeral=True)
    if member.bot or member == ctx.author:
        return await ctx.send(st("Choose another member who is not a bot."), ephemeral=True)
    if await on_cooldown(ctx, "rob"):
        return
    theirs = wallet(guild_id, member.id)[0]
    if theirs < 100:
        return await ctx.send(st("That member has less than 100 coins in their wallet."), ephemeral=True)
    if wallet(guild_id, user_id)[0] < 100:
        return await ctx.send(st("You need at least 100 coins in your wallet to try."), ephemeral=True)
    start_cooldown(guild_id, user_id, "rob")
    if random.random() < 0.4:
        stolen = max(1, int(theirs * random.uniform(0.1, 0.3)))
        take_coins(guild_id, member.id, stolen)
        add_coins(guild_id, user_id, stolen)
        text = f"{ctx.author.mention} took **{stolen}** coins from {member.mention}!"
    else:
        take_coins(guild_id, user_id, 50)
        add_coins(guild_id, member.id, 50)
        text = f"{ctx.author.mention} was caught and paid {member.mention} **50** coins."
    await eco_card(ctx, "Robbery", text + "\nCoins in the bank are always safe.", "zbat")


@eco_group.command(name="robbing", description="Admin: turn robbing on or off")
@app_commands.choices(state=[app_commands.Choice(name="On", value="on"), app_commands.Choice(name="Off", value="off")])
@commands.has_guild_permissions(manage_guild=True)
@commands.guild_only()
async def eco_robbing(ctx: commands.Context, state: str):
    state = state.lower()
    if state not in ("on", "off"):
        return await ctx.send(st("Choose on or off."), ephemeral=True)
    set_setting(ctx.guild.id, "robbing", {"off": state == "off"})
    await ctx.send(st(f"Robbing is now **{state}**."))


@eco_group.command(name="pay", description="Give some of your coins to a member")
@commands.guild_only()
async def eco_pay(ctx: commands.Context, member: discord.Member, amount: int):
    if member.bot or member == ctx.author:
        return await ctx.send(st("Choose another member who is not a bot."), ephemeral=True)
    if amount < 1 or amount > 1_000_000_000:
        return await ctx.send(st("Enter an amount of at least 1 coin."), ephemeral=True)
    wallet(ctx.guild.id, ctx.author.id)
    if not take_coins(ctx.guild.id, ctx.author.id, amount):
        return await ctx.send(st("You do not have enough coins."), ephemeral=True)
    add_coins(ctx.guild.id, member.id, amount)
    await ctx.send(st(f"{ctx.author.mention} paid {member.mention} **{amount}** coins."), allowed_mentions=NO_PINGS)


@eco_group.command(name="deposit", description="Move coins into the bank")
@app_commands.describe(amount="A number, or all")
@commands.guild_only()
async def eco_deposit(ctx: commands.Context, amount: str):
    guild_id, user_id = ctx.guild.id, ctx.author.id
    value = parse_amount(amount, wallet(guild_id, user_id)[0])
    if value is None or not take_coins(guild_id, user_id, value):
        return await ctx.send(st("Enter a number you have in your wallet, or all."), ephemeral=True)
    bank_balance(guild_id, user_id)
    run_sql("UPDATE bank SET coins=coins+? WHERE guild_id=? AND user_id=?", value, guild_id, user_id)
    await ctx.send(st(f"Deposited **{value}** coins. Bank: **{bank_balance(guild_id, user_id)}**."))


@eco_group.command(name="withdraw", description="Take coins out of the bank")
@app_commands.describe(amount="A number, or all")
@commands.guild_only()
async def eco_withdraw(ctx: commands.Context, amount: str):
    guild_id, user_id = ctx.guild.id, ctx.author.id
    value = parse_amount(amount, bank_balance(guild_id, user_id))
    cursor = db.execute("UPDATE bank SET coins=coins-? WHERE guild_id=? AND user_id=? AND coins>=?",
                        (value or 0, guild_id, user_id, value or 0))
    db.commit()
    if value is None or not cursor.rowcount:
        return await ctx.send(st("Enter a number you have in the bank, or all."), ephemeral=True)
    add_coins(guild_id, user_id, value)
    await ctx.send(st(f"Withdrew **{value}** coins. Wallet: **{wallet(guild_id, user_id)[0]}**."))


@eco_group.command(name="bank", description="Show wallet and bank coins")
@commands.guild_only()
async def eco_bank(ctx: commands.Context, member: Optional[discord.Member] = None):
    member = member or ctx.author
    pocket, saved = wallet(ctx.guild.id, member.id)[0], bank_balance(ctx.guild.id, member.id)
    await eco_card(ctx, "Bank", f"{member.mention}\n**Wallet:** {pocket}\n**Bank:** {saved}\n**Total:** {pocket + saved}",
                   ni("bank", "sponsor"))


@eco_group.command(name="bag", description="Show loot you have not sold yet")
@commands.guild_only()
async def eco_bag(ctx: commands.Context, member: Optional[discord.Member] = None):
    member = member or ctx.author
    rows = run_sql("SELECT item, qty FROM loot WHERE guild_id=? AND user_id=? ORDER BY item", ctx.guild.id, member.id)
    lines = [f"**{item}** x{qty} ({LOOT_PRICES.get(item, 0) * qty} coins)" for item, qty in rows]
    total = sum(LOOT_PRICES.get(item, 0) * qty for item, qty in rows)
    text = "\n".join(lines) + f"\n\nTotal value: **{total}** coins" if lines else "The bag is empty."
    await eco_card(ctx, "Loot Bag", f"{member.mention}\n{text}", "giftbox")


@eco_group.command(name="sell", description="Sell your loot")
@app_commands.describe(item="Loot name. Leave empty to sell everything")
@commands.guild_only()
async def eco_sell(ctx: commands.Context, *, item: Optional[str] = None):
    guild_id, user_id = ctx.guild.id, ctx.author.id
    rows = run_sql("SELECT item, qty FROM loot WHERE guild_id=? AND user_id=?", guild_id, user_id)
    if item and item.strip().lower() != "all":
        rows = [r for r in rows if r[0].lower() == item.strip().lower()]
    if not rows:
        return await ctx.send(st("You have nothing like that to sell."), ephemeral=True)
    count, total = 0, 0
    for name, qty in rows:
        run_sql("DELETE FROM loot WHERE guild_id=? AND user_id=? AND item=?", guild_id, user_id, name)
        count, total = count + qty, total + LOOT_PRICES.get(name, 0) * qty
    add_coins(guild_id, user_id, total)
    quest_event(guild_id, user_id, sell=count, earn=total)
    await ctx.send(st(f"You sold {count} item(s) for **{total}** coins."))


async def change_coins(ctx: commands.Context, member: discord.Member, amount: int, giving: bool):
    if member.bot or not 1 <= amount <= 1_000_000:
        return await ctx.send(st("Choose a member and an amount from 1 to 1000000."), ephemeral=True)
    if giving:
        add_coins(ctx.guild.id, member.id, amount)
    else:
        amount = min(amount, wallet(ctx.guild.id, member.id)[0])
        take_coins(ctx.guild.id, member.id, amount)
    word = "Added" if giving else "Removed"
    await ctx.send(st(f"{word} **{amount}** coins. {member.mention} now has **{wallet(ctx.guild.id, member.id)[0]}**."),
                   allowed_mentions=NO_PINGS)


@eco_group.command(name="give", description="Admin: add coins to a member")
@commands.has_guild_permissions(manage_guild=True)
@commands.guild_only()
async def eco_give(ctx: commands.Context, member: discord.Member, amount: int):
    await change_coins(ctx, member, amount, True)


@eco_group.command(name="take", description="Admin: remove coins from a member")
@commands.has_guild_permissions(manage_guild=True)
@commands.guild_only()
async def eco_take(ctx: commands.Context, member: discord.Member, amount: int):
    await change_coins(ctx, member, amount, False)


# ---------------- New games ----------------
class HighLowView(GameView):
    def __init__(self, user_id: int, guild_id: int, bet: int):
        super().__init__([user_id], timeout=60)
        self.user_id, self.guild_id, self.bet = user_id, guild_id, bet
        self.number, self.pot, self.streak, self.done = random.randint(1, 13), float(bet), 0, False
        self.buttons = {}
        for key, label, style in (("high", "Higher", discord.ButtonStyle.primary), ("low", "Lower", discord.ButtonStyle.primary),
                                  ("cash", "Cash Out", discord.ButtonStyle.success)):
            button = discord.ui.Button(label=label, style=style)
            button.callback = self.make_callback(key)
            self.buttons[key] = button
            self.add_item(button)
        self.refresh_buttons()

    def make_callback(self, key: str):
        async def callback(interaction: discord.Interaction):
            if self.done:
                return await say(interaction, "This game is over.")
            result = self.cash_out() if key == "cash" else self.guess(key == "high")
            await interaction.response.edit_message(embed=self.embed(result), view=self)
        return callback

    def refresh_buttons(self):
        self.buttons["high"].disabled = self.done or self.number == 13
        self.buttons["low"].disabled = self.done or self.number == 1
        self.buttons["cash"].disabled = self.done or not self.streak

    def guess(self, higher: bool) -> str:
        """The next card is never the same as the current one. Payouts follow the real odds, minus 5%."""
        chance = (13 - self.number if higher else self.number - 1) / 12
        if not chance:
            return "Pick the other direction."
        new = random.choice([n for n in range(1, 14) if n != self.number])
        right = new > self.number if higher else new < self.number
        self.number = new
        if not right:
            self.done = True
            result = f"Wrong! You lost {self.bet} coins."
            game_done(self.guild_id, self.user_id, False)
        else:
            self.pot = min(self.bet * 20.0, self.pot * max(1.0, 0.95 / chance))
            self.streak += 1
            if self.pot >= self.bet * 20:
                return self.cash_out()
            result = "Correct! Keep going or cash out."
        if self.done:
            self.stop()
        self.refresh_buttons()
        return result

    def cash_out(self) -> str:
        if self.done:
            return "This game is over."
        self.done = True
        payout = int(self.pot)
        add_coins(self.guild_id, self.user_id, payout)
        game_done(self.guild_id, self.user_id, payout > self.bet, max(0, payout - self.bet))
        self.stop()
        self.refresh_buttons()
        return f"You cashed out **{payout}** coins."

    def embed(self, result: str = "") -> discord.Embed:
        text = (f"**Card:** `{CARD_NAMES.get(self.number, self.number)}`  (A is low, K is high)\n"
                f"**Bet:** {self.bet} | **Pot:** {int(self.pot)} | **Streak:** {self.streak}\n{result}")
        return game_card("Higher or Lower", text, "sponsor")

    async def on_timeout(self):
        if not self.done:
            if self.streak:
                self.cash_out()
            else:  # never played: return the bet
                self.done = True
                add_coins(self.guild_id, self.user_id, self.bet)
        for item in self.children:
            item.disabled = True
        if self.message:
            try:
                await self.message.edit(embed=self.embed("Time is up. Your coins were returned to your wallet."), view=self)
            except discord.HTTPException:
                pass


@server_command("highlow", "Guess if the next card is higher or lower", aliases=["hl"])
@app_commands.describe(bet="Coins to bet, 1 to 1000")
async def highlow(ctx: commands.Context, bet: int = 20):
    if not 1 <= bet <= 1000:
        return await ctx.send(st("Choose a bet from 1 to 1000 coins."), ephemeral=True)
    wallet(ctx.guild.id, ctx.author.id)
    if not take_coins(ctx.guild.id, ctx.author.id, bet):
        return await ctx.send(st(no_coins_text(bet)), ephemeral=True)
    view = HighLowView(ctx.author.id, ctx.guild.id, bet)
    view.message = await ctx.send(embed=view.embed("Is the next card higher or lower?"), view=view)


@server_command("dice", "Roll two dice against me for coins")
@app_commands.describe(bet="Coins to bet, 1 to 1000")
async def dice_duel(ctx: commands.Context, bet: int = 20):
    if not 1 <= bet <= 1000:
        return await ctx.send(st("Choose a bet from 1 to 1000 coins."), ephemeral=True)
    wallet(ctx.guild.id, ctx.author.id)
    if not take_coins(ctx.guild.id, ctx.author.id, bet):
        return await ctx.send(st(no_coins_text(bet)), ephemeral=True)
    mine = [random.randint(1, 6), random.randint(1, 6)]
    theirs = [random.randint(1, 6), random.randint(1, 6)]
    if sum(mine) > sum(theirs):
        payout, result = bet * 2, f"You win {bet} coins!"
    elif sum(mine) == sum(theirs):
        payout, result = bet, "Draw. Your bet was returned."
    else:
        payout, result = 0, f"I win. You lost {bet} coins."
    if payout:
        add_coins(ctx.guild.id, ctx.author.id, payout)
    game_done(ctx.guild.id, ctx.author.id, payout > bet, max(0, payout - bet))
    await ctx.send(embed=game_card("Dice Duel", f"**You:** {mine[0]} + {mine[1]} = {sum(mine)}\n"
                                   f"**Me:** {theirs[0]} + {theirs[1]} = {sum(theirs)}\n{result}\n"
                                   f"Balance: **{wallet(ctx.guild.id, ctx.author.id)[0]}**", "roleplay"))


MATH_REWARD = 15


def math_question() -> tuple:
    op = random.choice("+-x")
    if op == "x":
        a, b = random.randint(3, 12), random.randint(3, 12)
        answer = a * b
    else:
        a, b = random.randint(12, 99), random.randint(12, 99)
        answer = a + b if op == "+" else a - b
    options = {answer}
    while len(options) < 4:
        options.add(answer + random.choice([-12, -10, -2, -1, 1, 2, 10, 12]))
    return f"{a} {op} {b}", answer, random.sample(sorted(options), 4)


class MathView(GameView):
    def __init__(self, user_id: int, guild_id: int, question: str, answer: int, options: list):
        super().__init__([user_id], timeout=15)
        self.user_id, self.guild_id, self.question, self.answer, self.done = user_id, guild_id, question, answer, False
        for option in options:
            button = discord.ui.Button(label=str(option), style=discord.ButtonStyle.secondary)
            button.callback = self.make_callback(option)
            self.add_item(button)

    def make_callback(self, choice: int):
        async def callback(interaction: discord.Interaction):
            if self.done:
                return await say(interaction, "This game is over.")
            self.done = True
            self.stop()
            for item in self.children:
                item.disabled = True
            right = choice == self.answer
            if right:
                add_coins(self.guild_id, self.user_id, MATH_REWARD)
                result = f"Correct! You earned {MATH_REWARD} coins."
            else:
                result = f"Wrong. The answer was **{self.answer}**."
            game_done(self.guild_id, self.user_id, right, MATH_REWARD if right else 0, math_win=int(right))
            await interaction.response.edit_message(
                embed=game_card("Math Race", f"**{self.question}**\n{result}", "bughunter"), view=self)
        return callback


@server_command("mathrace", "Solve a sum in 15 seconds for coins", aliases=["math"])
async def mathrace(ctx: commands.Context):
    if await on_cooldown(ctx, "mathrace"):
        return
    start_cooldown(ctx.guild.id, ctx.author.id, "mathrace")
    question, answer, options = math_question()
    view = MathView(ctx.author.id, ctx.guild.id, question, answer, options)
    view.message = await ctx.send(embed=game_card("Math Race", f"# {question}\nYou have 15 seconds.", "bughunter"), view=view)


# ---------------- Triggers (automatic replies) ----------------
MAX_TRIGGERS = 50
TRIGGER_MODES = ("contains", "exact", "startswith")
TRIGGER_COOLDOWN = 3  # seconds per trigger in each channel
trigger_last = {}


def trigger_key(phrase: str) -> str:
    return " ".join(phrase.lower().split())


def trigger_matches(content: str, phrase: str, mode: str) -> bool:
    text = trigger_key(content)
    if mode == "exact":
        return text == phrase
    start = "^" if mode == "startswith" else r"(?<!\w)"
    return re.search(rf"{start}{re.escape(phrase)}(?!\w)", text) is not None


def find_trigger(guild_id: int, content: str) -> Optional[tuple]:
    """The longest matching phrase wins."""
    rows = run_sql("SELECT phrase, response, mode FROM triggers WHERE guild_id=? AND enabled=1 "
                   "ORDER BY LENGTH(phrase) DESC, phrase", guild_id)
    return next(((p, r) for p, r, m in rows if trigger_matches(content, p, m)), None)


@bot.listen("on_message")
async def trigger_listener(message: discord.Message):
    if message.author.bot or not message.guild or not message.content:
        return
    found = find_trigger(message.guild.id, message.content)
    if not found:
        return
    prefix_cfg = get_setting(message.guild.id, "prefix")
    if message.content.startswith(prefix_cfg["value"] if prefix_cfg else "!"):
        return  # that is a command
    if (await bot.get_context(message)).valid or automod_check(message):
        return
    ai_cfg = get_setting(message.guild.id, "ai") or {}
    if ai_cfg.get("enabled") and ai_cfg.get("channel") == message.channel.id:
        return  # the AI already answers here
    phrase, response = found
    key, now = (message.channel.id, phrase), time.monotonic()
    if now - trigger_last.get(key, -TRIGGER_COOLDOWN) < TRIGGER_COOLDOWN:
        return
    trigger_last[key] = now
    try:
        await message.channel.send(embed=discord.Embed(description=fill(response, message.author)[:3500]),
                                   allowed_mentions=discord.AllowedMentions(users=[message.author], everyone=False, roles=False))
    except discord.HTTPException as error:
        print(f"Trigger reply failed: {error}")
        return
    run_sql("UPDATE triggers SET uses=uses+1 WHERE guild_id=? AND phrase=?", message.guild.id, phrase)


def trigger_list_embed(guild_id: int) -> discord.Embed:
    rows = run_sql("SELECT phrase, mode, enabled, uses FROM triggers WHERE guild_id=? ORDER BY phrase", guild_id)
    on_icon, off_icon = e("Enabled", "\U0001F7E2"), e("disabled", "\U0001F534")  # kept outside the f-string for Python < 3.12
    lines = [f"{on_icon if on else off_icon} **{p[:40]}** | {m} | {u} uses"
             for p, m, on, u in rows]
    return simple_card("Triggers", "\n".join(lines) or "No triggers yet. Use **trigger add**.", ni("trigger", "automod"))


async def trigger_row(ctx: commands.Context, phrase: str) -> Optional[tuple]:
    rows = run_sql("SELECT phrase, response, mode, enabled, uses, author_id FROM triggers WHERE guild_id=? AND phrase=?",
                   ctx.guild.id, trigger_key(phrase.strip().strip('"')))
    if not rows:
        await ctx.send(st("No trigger has that phrase. Use trigger list to see them."), ephemeral=True)
        return None
    return rows[0]


@bot.hybrid_group(name="trigger", fallback="list", description="Automatic replies to words and phrases",
                  invoke_without_command=True)
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
@ai_admin
async def trigger_group(ctx: commands.Context):
    await ctx.send(embed=trigger_list_embed(ctx.guild.id), allowed_mentions=NO_PINGS)


@trigger_group.command(name="add", description="Add an automatic reply")
@app_commands.describe(setup="trigger | response   (variables: {user} {username} {server} {count})")
@ai_admin
async def trigger_add(ctx: commands.Context, *, setup: str):
    phrase, bar, response = setup.partition("|")
    if not bar or not phrase.strip() or not response.strip():
        return await ctx.send(st(f"Write it like this: {ctx.clean_prefix}trigger add hello | Hi {{user}}!"), ephemeral=True)
    phrase = trigger_key(phrase.strip().strip('"'))
    if not 2 <= len(phrase) <= 100 or not 1 <= len(response.strip()) <= 1500:
        return await ctx.send(st("Use a phrase of 2 to 100 characters and a reply of up to 1500."), ephemeral=True)
    if run_sql("SELECT 1 FROM triggers WHERE guild_id=? AND phrase=?", ctx.guild.id, phrase):
        return await ctx.send(st("That trigger already exists. Use trigger edit."), ephemeral=True)
    if run_sql("SELECT COUNT(*) FROM triggers WHERE guild_id=?", ctx.guild.id)[0][0] >= MAX_TRIGGERS:
        return await ctx.send(st(f"This server already has {MAX_TRIGGERS} triggers."), ephemeral=True)
    run_sql("INSERT INTO triggers VALUES (?, ?, ?, 'contains', 1, 0, ?)", ctx.guild.id, phrase,
            format_text(response.strip(), ctx.guild), ctx.author.id)
    await ctx.send(st(f"Trigger **{phrase}** added."), allowed_mentions=NO_PINGS)


@trigger_group.command(name="edit", description="Change the reply of a trigger")
@ai_admin
@app_commands.describe(setup="trigger | new response")
async def trigger_edit(ctx: commands.Context, *, setup: str):
    phrase, bar, response = setup.partition("|")
    if not bar or not response.strip():
        return await ctx.send(st(f"Write it like this: {ctx.clean_prefix}trigger edit hello | New reply"), ephemeral=True)
    row = await trigger_row(ctx, phrase)
    if not row:
        return
    if not 1 <= len(response.strip()) <= 1500:
        return await ctx.send(st("Use a reply of up to 1500 characters."), ephemeral=True)
    run_sql("UPDATE triggers SET response=? WHERE guild_id=? AND phrase=?",
            format_text(response.strip(), ctx.guild), ctx.guild.id, row[0])
    await ctx.send(st(f"Trigger **{row[0]}** updated."), allowed_mentions=NO_PINGS)


@trigger_group.command(name="remove", description="Delete a trigger")
@ai_admin
async def trigger_remove(ctx: commands.Context, *, phrase: str):
    row = await trigger_row(ctx, phrase)
    if row:
        run_sql("DELETE FROM triggers WHERE guild_id=? AND phrase=?", ctx.guild.id, row[0])
        await ctx.send(st(f"Trigger **{row[0]}** removed."), allowed_mentions=NO_PINGS)


@trigger_group.command(name="info", description="Show one trigger")
@ai_admin
async def trigger_info(ctx: commands.Context, *, phrase: str):
    row = await trigger_row(ctx, phrase)
    if row:
        name, response, mode, enabled, uses, author = row
        await ctx.send(embed=simple_card("Trigger", f"**Phrase:** {name}\n**Match:** {mode}\n"
                                         f"**Status:** {'On' if enabled else 'Off'}\n**Uses:** {uses}\n"
                                         f"**Added by:** <@{author}>\n**Reply:**\n{response}", ni("trigger", "automod")),
                       allowed_mentions=NO_PINGS)


@trigger_group.command(name="mode", description="Choose how a trigger matches messages")
@app_commands.describe(mode="contains, exact or startswith")
@app_commands.choices(mode=[app_commands.Choice(name=m, value=m) for m in TRIGGER_MODES])
@ai_admin
async def trigger_mode(ctx: commands.Context, mode: str, *, phrase: str):
    mode = mode.lower()
    if mode not in TRIGGER_MODES:
        return await ctx.send(st("Choose contains, exact or startswith."), ephemeral=True)
    row = await trigger_row(ctx, phrase)
    if row:
        run_sql("UPDATE triggers SET mode=? WHERE guild_id=? AND phrase=?", mode, ctx.guild.id, row[0])
        await ctx.send(st(f"Trigger **{row[0]}** now uses **{mode}** matching."), allowed_mentions=NO_PINGS)


@trigger_group.command(name="toggle", description="Turn a trigger on or off")
@ai_admin
async def trigger_toggle(ctx: commands.Context, *, phrase: str):
    row = await trigger_row(ctx, phrase)
    if row:
        run_sql("UPDATE triggers SET enabled=? WHERE guild_id=? AND phrase=?", 0 if row[3] else 1, ctx.guild.id, row[0])
        await ctx.send(st(f"Trigger **{row[0]}** is now **{'off' if row[3] else 'on'}**."), allowed_mentions=NO_PINGS)


@trigger_group.command(name="clear", description="Delete all triggers")
@ai_admin
async def trigger_clear(ctx: commands.Context):
    guild_id = ctx.guild.id

    async def clear(interaction):
        run_sql("DELETE FROM triggers WHERE guild_id=?", guild_id)
        await say(interaction, "All triggers were deleted.")
    await ask_confirm(ctx, "Delete every trigger in this server?", clear)


# ---------------- Tools ----------------
def set_afk(guild_id: int, user_id: int, reason: str):
    run_sql("REPLACE INTO afk VALUES (?, ?, ?, ?)", guild_id, user_id, reason[:200], int(time.time()))


@server_command("afk", "Tell people you are away")
async def afk(ctx: commands.Context, *, reason: str = "Away"):
    cfg = get_setting(ctx.guild.id, "automod") or {}
    if cfg.get("enabled") and automod_reason(reason, 0, cfg):
        return await ctx.send(st("That reason is not allowed here."), ephemeral=True)
    set_afk(ctx.guild.id, ctx.author.id, reason)
    await ctx.send(st(f"{ctx.author.mention} is now AFK: {reason[:200]}"), allowed_mentions=NO_PINGS)


@bot.listen("on_message")
async def afk_listener(message: discord.Message):
    if message.author.bot or not message.guild:
        return
    guild_id = message.guild.id
    away = run_sql("SELECT since FROM afk WHERE guild_id=? AND user_id=?", guild_id, message.author.id)
    mentioned = [u for u in message.mentions if u.id != message.author.id and not u.bot][:3]
    if not away and not mentioned:
        return
    lines = []
    if away:
        context = await bot.get_context(message)
        if context.valid and context.command.name == "afk":
            return
        run_sql("DELETE FROM afk WHERE guild_id=? AND user_id=?", guild_id, message.author.id)
        lines.append(f"Welcome back {message.author.mention}, your AFK was removed.")
    for user in mentioned:
        rows = run_sql("SELECT reason, since FROM afk WHERE guild_id=? AND user_id=?", guild_id, user.id)
        if rows:
            lines.append(f"{user.mention} is AFK: {rows[0][0]} (<t:{rows[0][1]}:R>)")
    if lines:
        try:
            await message.channel.send(st("\n".join(lines)), delete_after=15, allowed_mentions=NO_PINGS)
        except discord.HTTPException:
            pass


MATH_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
            ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow}


def safe_calc(text: str):
    """Plain arithmetic only. Raises ValueError for anything else or for huge numbers."""
    def walk(node):
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            value = node.value
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            value = walk(node.operand) * (-1 if isinstance(node.op, ast.USub) else 1)
        elif isinstance(node, ast.BinOp) and type(node.op) in MATH_OPS:
            left, right = walk(node.left), walk(node.right)
            if isinstance(node.op, ast.Pow) and (abs(right) > 100 or abs(left) > 1_000_000):
                raise ValueError("too big")
            value = MATH_OPS[type(node.op)](left, right)
        else:
            raise ValueError("not allowed")
        if isinstance(value, complex) or abs(value) > 1e18:
            raise ValueError("too big")
        return value

    if len(text) > 100:
        raise ValueError("too long")
    try:
        return walk(ast.parse(text.replace("^", "**").replace("×", "*").replace("÷", "/"), mode="eval").body)
    except (SyntaxError, ZeroDivisionError, OverflowError, RecursionError, TypeError) as error:
        raise ValueError(str(error))


@bot.hybrid_command(name="calc", description="Calculator")
@app_commands.describe(expression="For example (5 + 3) * 4")
async def calc(ctx: commands.Context, *, expression: str):
    try:
        result = safe_calc(expression)
    except ValueError:
        return await ctx.send(st("Invalid sum. Use numbers with + - * / % ^ and brackets."), ephemeral=True)
    if isinstance(result, float):
        result = int(result) if result.is_integer() else round(result, 8)
    await ctx.send(embed=game_card("Calculator", f"`{expression}`\n# {result}", "developer"))


@bot.hybrid_command(name="timestamp", description="Make a Discord time that shows in everyone's own time zone")
@app_commands.describe(when="Time from now, like 10m, 2h or 3d")
async def timestamp(ctx: commands.Context, when: str):
    length = parse_duration(when)
    if not length:
        return await ctx.send(st("Invalid time. Use 10s, 10m, 2h or 3d (max 28d)."), ephemeral=True)
    due = int(time.time() + length.total_seconds())
    text = "\n".join(f"<t:{due}:{style}>  `<t:{due}:{style}>`" for style in "tfFR")
    await ctx.send(embed=game_card("Timestamp", text, "white_time"))


@server_command("firstmessage", "Link to the first message in this channel")
async def firstmessage(ctx: commands.Context):
    await ctx.defer()
    async for message in ctx.channel.history(limit=1, oldest_first=True):
        return await ctx.send(st(f"First message here: {message.jump_url}"))
    await ctx.send(st("No messages found."))


@server_command("channelinfo", "Show information about a channel")
async def channelinfo(ctx: commands.Context, channel: Optional[discord.TextChannel] = None):
    channel = channel or ctx.channel
    if not channel.permissions_for(ctx.author).view_channel:
        return await ctx.send(st("You cannot view that channel."), ephemeral=True)
    text = (f"**Channel:** {channel.mention}\n**ID:** {channel.id}\n"
            f"**Created:** {discord.utils.format_dt(channel.created_at, 'R')}\n"
            f"**Category:** {getattr(channel, 'category', None) or 'None'}\n"
            f"**Slowmode:** {getattr(channel, 'slowmode_delay', 0)} seconds")
    await ctx.send(embed=game_card("Channel Info", text, "page"), allowed_mentions=NO_PINGS)


STARTED_AT = int(time.time())


@bot.hybrid_command(name="botinfo", description="Show information about this bot")
async def botinfo(ctx: commands.Context):
    text = (f"**Servers:** {len(bot.guilds)}\n**Latency:** {round(bot.latency * 1000)} ms\n"
            f"**Started:** <t:{STARTED_AT}:R>\n**Theme:** {THEMES[THEME]['title']}")
    await ctx.send(embed=game_card("Bot Info", text, "automod"))


# ---------------- Bot owners (prefix only) ----------------
def owners_embed() -> discord.Embed:
    rows = run_sql("SELECT user_id FROM bot_owners ORDER BY user_id")
    lines = [f"{e('crown', chr(0x1F451))} <@{uid}> (main owner)" for uid in MAIN_OWNER_IDS]
    lines += [f"{e('staff', chr(0x2B50))} <@{user_id}>" for (user_id,) in rows if user_id not in MAIN_OWNER_IDS]
    return simple_card("Bot Owners", "\n".join(lines), "crown")


@bot.group(name="botowner", invoke_without_command=True)
async def botowner_group(ctx: commands.Context):
    if not is_bot_owner(ctx.author.id):
        return await ctx.send(st("Only a bot owner can use this."))
    await ctx.send(embed=owners_embed(), allowed_mentions=NO_PINGS)


@botowner_group.command(name="list")
async def botowner_list(ctx: commands.Context):
    await botowner_group.callback(ctx)


@botowner_group.command(name="add")
async def botowner_add(ctx: commands.Context, user: discord.User):
    if ctx.author.id not in MAIN_OWNER_IDS:
        return await ctx.send(st("Only the main bot owner can add or remove bot owners."))
    if user.bot:
        return await ctx.send(st("A bot cannot be a bot owner."))
    if is_bot_owner(user.id):
        return await ctx.send(st("That user is already a bot owner."))
    run_sql("INSERT OR IGNORE INTO bot_owners VALUES (?)", user.id)
    await ctx.send(st(f"{user.mention} is now a bot owner."), allowed_mentions=NO_PINGS)


@botowner_group.command(name="remove")
async def botowner_remove(ctx: commands.Context, user: discord.User):
    if ctx.author.id not in MAIN_OWNER_IDS:
        return await ctx.send(st("Only the main bot owner can add or remove bot owners."))
    if user.id in MAIN_OWNER_IDS:
        return await ctx.send(st("The main bot owner cannot be removed."))
    if not is_bot_owner(user.id):
        return await ctx.send(st("That user is not a bot owner."))
    run_sql("DELETE FROM bot_owners WHERE user_id=?", user.id)
    await ctx.send(st(f"{user.mention} is no longer a bot owner."), allowed_mentions=NO_PINGS)


# ---------------- Sound test (prefix only) ----------------
@bot.command(name="soundtest", aliases=["sound-test", "sound_test", "sound"])
@commands.guild_only()
async def soundtest(ctx: commands.Context):
    """Plays a 5 second beep without YouTube and reports each step."""
    if not (is_bot_owner(ctx.author.id) or ctx.author.guild_permissions.manage_guild):
        return await ctx.send(st("Only a server admin or the bot owner can use this."))
    await ctx.send(st("Sound test started. The result comes within a minute."))
    report = [f"discord.py {discord.__version__}",
              f"Voice packages: {', '.join(voice_missing()) + ' MISSING' if voice_missing() else 'OK'}",
              f"FFmpeg: {ffmpeg_path() or 'MISSING'}"]

    async def finish(result: str):
        await ctx.send("\n".join(report + [result])[:1900], allowed_mentions=NO_PINGS)

    problem = play_problem(ctx.guild, ctx.author)
    if problem:
        return await finish(f"Stopped: {problem}")
    voice = ctx.guild.voice_client
    if voice and (voice.is_playing() or voice.is_paused()):
        return await finish("Stopped: music is playing. Use stop first.")
    try:
        await asyncio.wait_for(join_voice(ctx.guild, ctx.author.voice.channel), 35)
    except asyncio.TimeoutError:
        if ctx.guild.voice_client:
            await ctx.guild.voice_client.disconnect(force=True)
        return await finish("Join voice: FAILED, it took too long. The host may be blocking voice connections.")
    except Exception as error:
        traceback.print_exc()
        return await finish(f"Join voice: FAILED {error!r}")
    voice = ctx.guild.voice_client
    report.append("Join voice: OK")
    me = ctx.guild.me.voice
    if me and (me.mute or me.suppress):
        report.append("WARNING: the bot is server muted or suppressed in this channel")
    loop, done, log = asyncio.get_running_loop(), asyncio.Event(), tempfile.TemporaryFile()
    errors, source = [], None
    started = time.monotonic()
    try:
        source = discord.FFmpegPCMAudio("sine=frequency=440:duration=5", executable=ffmpeg_path(),
                                        before_options="-f lavfi", options="-vn", stderr=log)

        def after(error):
            if error:
                errors.append(repr(error))
            loop.call_soon_threadsafe(done.set)

        voice.play(source, after=after)
        report.append(f"Opus library: {'OK' if discord.opus.is_loaded() else 'not loaded'}")
        await ctx.send("Playing a 5 second beep now. Listen in the voice channel.")
        await asyncio.wait_for(done.wait(), 20)
    except Exception as error:
        traceback.print_exc()
        if source:
            source.cleanup()
        log.close()
        return await finish(f"Playing: FAILED {error!r}")
    seconds = time.monotonic() - started
    log.seek(0)
    ffmpeg_text = log.read().decode("utf-8", "replace").strip()[-600:]
    log.close()
    if errors or seconds < 4:
        return await finish(f"Beep: FAILED after {seconds:.1f}s {' '.join(errors)}\n{ffmpeg_text}")
    await finish("Beep: sent. If you heard it, voice works and the problem is loading songs. "
                 "If you did not, check the bot's user volume in Discord and send me this message.")


# ---------------- Startup check (prefix only, so it works even if slash sync fails) ----------------
@bot.command(name="botcheck")
async def botcheck(ctx: commands.Context):
    owner = await bot.is_owner(ctx.author)
    admin = bool(ctx.guild and ctx.author.guild_permissions.manage_guild)
    if not (owner or admin or is_bot_owner(ctx.author.id)):
        return await ctx.send(st("Only a server admin or the bot owner can use this."))
    images = theme_images(THEME)
    prefix = THEMES[THEME]["prefix"]
    ready = sum(1 for stem in images if f"{prefix}{stem}"[:32][len(prefix):] in ALL_EMOJIS[THEME])
    lines = [
        f"Version: {BOT_VERSION} | discord.py {discord.__version__}",
        f"Slash sync: {startup_report['sync']}",
        f"Emoji upload: {startup_report['upload']}",
        f"Active theme: {THEMES[THEME]['title']}",
        f"Theme images found: {len(images)} | uploaded: {ready}",
        f"Music: yt-dlp {'yes' if yt_dlp else 'MISSING'} | FFmpeg {'yes' if ffmpeg_path() else 'MISSING'} | "
        f"Deno {'yes' if deno_path() else 'MISSING'}",
        f"Voice packages: {'OK' if not voice_missing() else 'MISSING ' + ', '.join(voice_missing())}",
        f"Last emoji error: {startup_report['emoji_error'][:600] or 'none'}",
    ]
    await ctx.send("\n".join(lines)[:2000], allowed_mentions=NO_PINGS)


# ---------------- No-prefix commands ----------------
@admin_command("noprefix", "Turn commands without a prefix on or off")
@app_commands.choices(state=[app_commands.Choice(name="On", value="on"), app_commands.Choice(name="Off", value="off")])
async def noprefix(ctx: commands.Context, state: Optional[str] = None):
    cfg = get_setting(ctx.guild.id, "noprefix") or {"on": False, "banned": []}
    if state is None:
        cfg["on"] = not cfg.get("on")
    elif state.lower() in ("on", "off"):
        cfg["on"] = state.lower() == "on"
    else:
        return await ctx.send(st("Use noprefix on or noprefix off."), ephemeral=True)
    set_setting(ctx.guild.id, "noprefix", cfg)
    if cfg["on"]:
        text = "No-prefix commands are **on**. Members can type commands like `daily`. The prefix still works."
    else:
        text = "No-prefix commands are **off**."
    await ctx.send(st(text), ephemeral=True)


@admin_command("noprefixbanned", "Block or allow no-prefix commands in a channel")
@app_commands.describe(channel="Pick again to allow it. Leave empty to see the list")
async def noprefixbanned(ctx: commands.Context, channel: Optional[discord.TextChannel] = None):
    cfg = get_setting(ctx.guild.id, "noprefix") or {"on": False, "banned": []}
    banned = cfg.setdefault("banned", [])
    if channel is None:
        text = " ".join(f"<#{channel_id}>" for channel_id in banned[:80]) or "None"
        return await ctx.send(st(f"No-prefix is {'on' if cfg.get('on') else 'off'}. Banned channels: {text}"),
                              ephemeral=True)
    if channel.id in banned:
        banned.remove(channel.id)
        text = f"No-prefix commands are allowed in {channel.mention} again."
    else:
        banned.append(channel.id)
        text = f"No-prefix commands are now banned in {channel.mention}."
    set_setting(ctx.guild.id, "noprefix", cfg)
    await ctx.send(st(text), ephemeral=True)


# ============================================================
#      Server tool commands (prefix commands, listed in help)
# ============================================================
# These are normal prefix commands (!inrole, !banner ...). Discord allows only 100 top-level slash
# commands and this bot is already at that limit, so they are not slash commands.
EXTRA_PAGES = {"Server Tools": []}


def extra(page: str, name: str, usage: str, info: str, aliases: tuple = (), perm: Optional[str] = None,
          guild: bool = False, bot_perm: Optional[str] = None):
    """Registers one prefix command, adds it to its help page and keeps it out of no-prefix chat."""
    def decorator(func):
        if bot_perm:
            func = commands.bot_has_guild_permissions(**{bot_perm: True})(func)
        if perm:
            func = commands.has_guild_permissions(**{perm: True})(func)
        if perm or guild or bot_perm:
            func = commands.guild_only()(func)
        func = commands.cooldown(1, 2, commands.BucketType.user)(func)
        command = bot.command(name=name, aliases=list(aliases), help=info)(func)
        EXTRA_PAGES[page].append((name, usage, info))
        NOPREFIX_NEVER.update({name, *aliases})
        return command
    return decorator


async def reply(ctx: commands.Context, text: str):
    await ctx.send(st(text)[:2000], allowed_mentions=NO_PINGS)


# ---------------- Server Tools: information (30) ----------------
def list_text(items: list, limit: int = 30) -> str:
    shown = " ".join(items[:limit]) or "None"
    return shown + (f" +{len(items) - limit} more" if len(items) > limit else "")


async def info_card(ctx: commands.Context, title: str, text: str, icon: str = "gears"):
    await ctx.send(embed=simple_card(title, text[:3900], icon), allowed_mentions=NO_PINGS)


def info_command(name: str, info: str, build, icon: str = "gears", aliases: tuple = ()):
    """A server information command. build(guild) returns the text."""
    @extra("Server Tools", name, "", info, aliases=aliases, guild=True)
    async def command(ctx: commands.Context):
        await info_card(ctx, info, build(ctx.guild), icon)


info_command("boosters", "Members boosting this server",
             lambda g: list_text([m.mention for m in g.premium_subscribers]) or "None", "vip")
info_command("boostlevel", "Server boost level",
             lambda g: f"**Level:** {g.premium_tier}\n**Boosts:** {g.premium_subscription_count or 0}", "vip")
info_command("emojis", "Server emojis", lambda g: list_text([str(x) for x in g.emojis], 40), "rex_love")
info_command("stickers", "Server stickers", lambda g: list_text([f"`{x.name}`" for x in g.stickers], 40), "page")
info_command("roles", "Server roles", lambda g: list_text([r.mention for r in reversed(g.roles) if not r.is_default()], 40), "reactionrole")
info_command("channels", "Channel counts",
             lambda g: f"**Text:** {len(g.text_channels)}\n**Voice:** {len(g.voice_channels)}\n**Stage:** {len(g.stage_channels)}\n"
                       f"**Forum:** {len(g.forums)}\n**Categories:** {len(g.categories)}", "page")
info_command("textchannels", "List text channels", lambda g: list_text([c.mention for c in g.text_channels], 40), "page")
info_command("voicechannels", "List voice channels", lambda g: list_text([c.mention for c in g.voice_channels], 40), "music")
info_command("categories", "List categories", lambda g: list_text([f"`{c.name}`" for c in g.categories], 40), "page")
info_command("oldestmembers", "Members who joined first",
             lambda g: "\n".join(f"**{n}.** {m.mention} {discord.utils.format_dt(m.joined_at, 'R')}" for n, m in
                                 enumerate(sorted((x for x in g.members if x.joined_at), key=lambda x: x.joined_at)[:10], 1)) or "None", "crown")
info_command("newestmembers", "Members who joined last",
             lambda g: "\n".join(f"**{n}.** {m.mention} {discord.utils.format_dt(m.joined_at, 'R')}" for n, m in
                                 enumerate(sorted((x for x in g.members if x.joined_at), key=lambda x: x.joined_at, reverse=True)[:10], 1)) or "None", "greet")
info_command("bots", "Bots in this server", lambda g: list_text([m.mention for m in g.members if m.bot]), "automod")
info_command("humans", "Human member count", lambda g: f"**{sum(1 for m in g.members if not m.bot)}** humans", "family")
info_command("serverage", "How old the server is",
             lambda g: f"Created {discord.utils.format_dt(g.created_at, 'F')} ({discord.utils.format_dt(g.created_at, 'R')})", "white_time")
info_command("serverid", "The server ID", lambda g: f"`{g.id}`", "profile")
info_command("owner", "Who owns the server", lambda g: f"<@{g.owner_id}>", "crown")
info_command("verification", "Verification level", lambda g: g.verification_level.name.title(), "security")
info_command("rolecount", "How many roles exist", lambda g: f"**{len(g.roles) - 1}** roles", "reactionrole")
info_command("emojicount", "How many emojis exist", lambda g: f"**{len(g.emojis)}** of {g.emoji_limit} emoji slots used", "rex_love")


@extra("Server Tools", "inrole", "<@role>", "List members who have a role", guild=True)
async def inrole(ctx: commands.Context, *, role: discord.Role):
    await info_card(ctx, f"Members with {role.name}", f"**{len(role.members)}** members\n" + list_text([m.mention for m in role.members]), "reactionrole")


@extra("Server Tools", "banner", "", "Show the server banner", guild=True)
async def server_banner(ctx: commands.Context):
    if not ctx.guild.banner:
        return await reply(ctx, "This server has no banner.")
    embed = simple_card("Server Banner", f"[Open image]({ctx.guild.banner.url})", "page")
    embed.set_image(url=ctx.guild.banner.with_size(1024).url)
    await ctx.send(embed=embed)


@extra("Server Tools", "userbanner", "[@user]", "Show a user's profile banner")
async def userbanner(ctx: commands.Context, user: Optional[discord.User] = None):
    user = await bot.fetch_user((user or ctx.author).id)
    if not user.banner:
        return await reply(ctx, "That user has no profile banner.")
    embed = simple_card(f"{user.display_name}'s banner", f"[Open image]({user.banner.url})", "profile")
    embed.set_image(url=user.banner.with_size(1024).url)
    await ctx.send(embed=embed)


@extra("Server Tools", "uid", "[@user]", "Show a user ID", aliases=("getid",))
async def uid(ctx: commands.Context, user: Optional[discord.User] = None):
    user = user or ctx.author
    await reply(ctx, f"{user.mention}: `{user.id}`")


@extra("Server Tools", "snowflake", "<id>", "Date an ID was created")
async def snowflake(ctx: commands.Context, number: int):
    if not 0 < number < 2 ** 63:
        return await reply(ctx, "That is not a valid Discord ID.")
    made = discord.utils.snowflake_time(number)
    await reply(ctx, f"That ID was created {discord.utils.format_dt(made, 'F')} ({discord.utils.format_dt(made, 'R')}).")


@extra("Server Tools", "perms", "[@user]", "Show a member's key permissions", guild=True)
async def perms_command(ctx: commands.Context, member: Optional[discord.Member] = None):
    member = member or ctx.author
    names = [n.replace("_", " ").title() for n, value in member.guild_permissions if value]
    text = "Administrator (everything)" if member.guild_permissions.administrator else ", ".join(names) or "None"
    await info_card(ctx, f"Permissions of {member.display_name}", text, "security")


@extra("Server Tools", "joinpos", "[@user]", "Which number member joined", guild=True)
async def joinpos(ctx: commands.Context, member: Optional[discord.Member] = None):
    member = member or ctx.author
    order = sorted((m for m in ctx.guild.members if m.joined_at), key=lambda m: m.joined_at)
    if member not in order:
        return await reply(ctx, "I do not know when that member joined.")
    await reply(ctx, f"{member.mention} was member **#{order.index(member) + 1}** to join.")


@extra("Server Tools", "joined", "[@user]", "When a member joined", guild=True)
async def joined_command(ctx: commands.Context, member: Optional[discord.Member] = None):
    member = member or ctx.author
    when = member.joined_at
    await reply(ctx, f"{member.mention} joined " + (f"{discord.utils.format_dt(when, 'F')} ({discord.utils.format_dt(when, 'R')})" if when else "at an unknown time") + ".")


@extra("Server Tools", "created", "[@user]", "When an account was created")
async def created_command(ctx: commands.Context, user: Optional[discord.User] = None):
    user = user or ctx.author
    await reply(ctx, f"{user.mention} created their account {discord.utils.format_dt(user.created_at, 'F')} ({discord.utils.format_dt(user.created_at, 'R')}).")


@extra("Server Tools", "highestrole", "[@user]", "A member's highest role", guild=True)
async def highestrole(ctx: commands.Context, member: Optional[discord.Member] = None):
    member = member or ctx.author
    await reply(ctx, f"{member.mention}'s highest role is {member.top_role.mention}.")


@extra("Server Tools", "topic", "", "Show this channel's topic", guild=True)
async def topic_command(ctx: commands.Context):
    topic = getattr(ctx.channel, "topic", None)
    await reply(ctx, f"Topic: {topic}" if topic else "This channel has no topic.")


# ---------------- Server Tools: admin helpers (20) ----------------
def role_manage_error(ctx: commands.Context, role: discord.Role) -> Optional[str]:
    if role.is_default() or role.managed:
        return "That role is managed by Discord or an integration."
    if ctx.author != ctx.guild.owner and role >= ctx.author.top_role:
        return "That role is not below your highest role."
    if role >= ctx.guild.me.top_role:
        return "Move my role above that role first."
    return None


def channel_manage_error(ctx: commands.Context, channel) -> Optional[str]:
    if not channel.permissions_for(ctx.author).manage_channels:
        return "You cannot manage that channel."
    if not channel.permissions_for(ctx.guild.me).manage_channels:
        return "I cannot manage that channel."
    return None


@extra("Server Tools", "createchannel", "<name>", "Create a text channel", perm="manage_channels", bot_perm="manage_channels")
async def createchannel(ctx: commands.Context, *, name: str):
    channel = await ctx.guild.create_text_channel(name[:100], reason=f"Created by {ctx.author}")
    await reply(ctx, f"Created {channel.mention}.")


@extra("Server Tools", "createvoice", "<name>", "Create a voice channel", perm="manage_channels", bot_perm="manage_channels")
async def createvoice(ctx: commands.Context, *, name: str):
    channel = await ctx.guild.create_voice_channel(name[:100], reason=f"Created by {ctx.author}")
    await reply(ctx, f"Created {channel.mention}.")


@extra("Server Tools", "deletechannel", "<#channel>", "Delete a channel (asks to confirm)", perm="manage_channels", bot_perm="manage_channels")
async def deletechannel(ctx: commands.Context, channel: discord.abc.GuildChannel):
    error = channel_manage_error(ctx, channel)
    if error:
        return await reply(ctx, error)
    if run_sql("SELECT 1 FROM tickets WHERE channel_id=?", channel.id):
        return await reply(ctx, "That is an open ticket. Close it with its Close Ticket button.")
    name = channel.name

    async def run(interaction):
        try:
            await channel.delete(reason=f"Deleted by {ctx.author}")
        except discord.HTTPException as error:
            return await interaction.followup.send(st(f"Could not delete it: {error}"), ephemeral=True)
        if channel.id != ctx.channel.id:
            await interaction.followup.send(st(f"Deleted **#{name}**."))
    await ask_confirm(ctx, f"Delete #{name}? This cannot be undone.", run)


@extra("Server Tools", "renamechannel", "<#channel> <name>", "Rename a channel", perm="manage_channels", bot_perm="manage_channels")
async def renamechannel(ctx: commands.Context, channel: discord.abc.GuildChannel, *, name: str):
    error = channel_manage_error(ctx, channel)
    if error:
        return await reply(ctx, error)
    await channel.edit(name=name[:100], reason=f"Renamed by {ctx.author}")
    await reply(ctx, f"Renamed to {channel.mention}.")


@extra("Server Tools", "settopic", "<#channel> <text>", "Set a channel topic", perm="manage_channels", bot_perm="manage_channels")
async def settopic(ctx: commands.Context, channel: discord.TextChannel, *, text: str):
    error = channel_manage_error(ctx, channel)
    if error:
        return await reply(ctx, error)
    await channel.edit(topic=text[:1024], reason=f"Topic set by {ctx.author}")
    await reply(ctx, f"Topic updated in {channel.mention}.")


@extra("Server Tools", "clonechannel", "<#channel>", "Copy a channel and its permissions", perm="manage_channels", bot_perm="manage_channels")
async def clonechannel(ctx: commands.Context, channel: discord.abc.GuildChannel):
    error = channel_manage_error(ctx, channel)
    if error:
        return await reply(ctx, error)
    copy = await channel.clone(reason=f"Cloned by {ctx.author}")
    await reply(ctx, f"Cloned into {copy.mention}.")


@extra("Server Tools", "createrole", "<name>", "Create a role with no permissions", perm="manage_roles", bot_perm="manage_roles")
async def createrole(ctx: commands.Context, *, name: str):
    role = await ctx.guild.create_role(name=name[:100], reason=f"Created by {ctx.author}")
    await reply(ctx, f"Created {role.mention}.")


@extra("Server Tools", "deleterole", "<@role>", "Delete a role (asks to confirm)", perm="manage_roles", bot_perm="manage_roles")
async def deleterole(ctx: commands.Context, *, role: discord.Role):
    error = role_manage_error(ctx, role)
    if error:
        return await reply(ctx, error)
    name = role.name

    async def run(interaction):
        try:
            await role.delete(reason=f"Deleted by {ctx.author}")
        except discord.HTTPException as error:
            return await interaction.followup.send(st(f"Could not delete it: {error}"), ephemeral=True)
        await interaction.followup.send(st(f"Deleted the role **{name}**."))
    await ask_confirm(ctx, f"Delete the role {name}? This cannot be undone.", run)


@extra("Server Tools", "renamerole", "<@role> <name>", "Rename a role", perm="manage_roles", bot_perm="manage_roles")
async def renamerole(ctx: commands.Context, role: discord.Role, *, name: str):
    error = role_manage_error(ctx, role)
    if error:
        return await reply(ctx, error)
    await role.edit(name=name[:100], reason=f"Renamed by {ctx.author}")
    await reply(ctx, f"Role renamed to {role.mention}.")


@extra("Server Tools", "rolecolor", "<@role> <#hex>", "Change a role color", perm="manage_roles", bot_perm="manage_roles")
async def rolecolor(ctx: commands.Context, role: discord.Role, color: str):
    error = role_manage_error(ctx, role)
    found = re.fullmatch(r"#?([0-9a-fA-F]{6})", color.strip())
    if error or not found:
        return await reply(ctx, error or "Use a hex color like #ff66aa.")
    await role.edit(color=discord.Color(int(found.group(1), 16)), reason=f"Color changed by {ctx.author}")
    await reply(ctx, f"Changed the color of {role.mention} to `#{found.group(1).lower()}`.")


@extra("Server Tools", "hoistrole", "<@role>", "Show or hide a role in the member list", perm="manage_roles", bot_perm="manage_roles")
async def hoistrole(ctx: commands.Context, *, role: discord.Role):
    error = role_manage_error(ctx, role)
    if error:
        return await reply(ctx, error)
    await role.edit(hoist=not role.hoist, reason=f"Changed by {ctx.author}")
    await reply(ctx, f"{role.mention} is now {'shown separately' if not role.hoist else 'not shown separately'}.")


@extra("Server Tools", "mentionable", "<@role>", "Allow or block pings of a role", perm="manage_roles", bot_perm="manage_roles")
async def mentionable(ctx: commands.Context, *, role: discord.Role):
    error = role_manage_error(ctx, role)
    if error:
        return await reply(ctx, error)
    await role.edit(mentionable=not role.mentionable, reason=f"Changed by {ctx.author}")
    await reply(ctx, f"{role.mention} is now {'mentionable' if not role.mentionable else 'not mentionable'}.")


async def pin_target(ctx: commands.Context, message_id: Optional[int]) -> Optional[discord.Message]:
    """A replied-to message, or a message ID from this channel."""
    if ctx.message.reference and ctx.message.reference.message_id:
        message_id = ctx.message.reference.message_id
    if not message_id:
        await reply(ctx, "Reply to a message or give its ID.")
        return None
    try:
        return await ctx.channel.fetch_message(message_id)
    except discord.HTTPException:
        await reply(ctx, "I could not find that message in this channel.")
        return None


@extra("Server Tools", "pin", "[message ID]", "Pin a message (reply to it)", perm="manage_messages", bot_perm="manage_messages")
async def pin_command(ctx: commands.Context, message_id: Optional[int] = None):
    message = await pin_target(ctx, message_id)
    if message:
        try:
            await message.pin(reason=f"Pinned by {ctx.author}")
        except discord.HTTPException as error:
            return await reply(ctx, f"Could not pin it: {error}")
        await reply(ctx, "Message pinned.")


@extra("Server Tools", "unpin", "[message ID]", "Unpin a message (reply to it)", perm="manage_messages", bot_perm="manage_messages")
async def unpin_command(ctx: commands.Context, message_id: Optional[int] = None):
    message = await pin_target(ctx, message_id)
    if message:
        try:
            await message.unpin(reason=f"Unpinned by {ctx.author}")
        except discord.HTTPException as error:
            return await reply(ctx, f"Could not unpin it: {error}")
        await reply(ctx, "Message unpinned.")


async def deafen_member(ctx: commands.Context, member: discord.Member, deaf: bool):
    error = target_error(ctx, member)
    if not error and not member.voice:
        error = "That member is not in a voice channel."
    if error:
        return await reply(ctx, error)
    await member.edit(deafen=deaf, reason=f"Voice {'deafen' if deaf else 'undeafen'} by {ctx.author}")
    await reply(ctx, f"{member.mention} was {'deafened' if deaf else 'undeafened'} in voice.")


@extra("Server Tools", "vcdeafen", "<@user>", "Server deafen a member", perm="deafen_members", bot_perm="deafen_members")
async def vcdeafen(ctx: commands.Context, member: discord.Member):
    await deafen_member(ctx, member, True)


@extra("Server Tools", "vcundeafen", "<@user>", "Remove a server deafen", perm="deafen_members", bot_perm="deafen_members")
async def vcundeafen(ctx: commands.Context, member: discord.Member):
    await deafen_member(ctx, member, False)


@extra("Server Tools", "say", "<text>", "Make me say something (no pings)", perm="manage_messages")
async def say_command(ctx: commands.Context, *, text: str):
    text = format_text(text, ctx.guild)[:2000]
    if not text:
        return await reply(ctx, "Write something for me to say.")
    await ctx.channel.send(text, allowed_mentions=NO_PINGS)
    try:
        await ctx.message.delete()
    except discord.HTTPException:
        pass


@extra("Server Tools", "slowoff", "", "Turn off slowmode here", perm="manage_channels", bot_perm="manage_channels")
async def slowoff(ctx: commands.Context):
    if not isinstance(ctx.channel, discord.TextChannel) or channel_manage_error(ctx, ctx.channel):
        return await reply(ctx, "I cannot change slowmode here.")
    await ctx.channel.edit(slowmode_delay=0)
    await reply(ctx, "Slowmode is off.")


@extra("Server Tools", "nickreset", "<@user>", "Reset a member's nickname", perm="manage_nicknames", bot_perm="manage_nicknames")
async def nickreset(ctx: commands.Context, member: discord.Member):
    error = None if member == ctx.author else target_error(ctx, member)
    if error:
        return await reply(ctx, error)
    await member.edit(nick=None, reason=f"Nickname reset by {ctx.author}")
    await reply(ctx, f"Reset the nickname of {member.mention}.")


@extra("Server Tools", "renameserver", "<name>", "Rename the server", perm="manage_guild")
async def renameserver(ctx: commands.Context, *, name: str):
    if not 2 <= len(name) <= 100:
        return await reply(ctx, "Use a server name of 2 to 100 characters.")
    await ctx.guild.edit(name=name, reason=f"Renamed by {ctx.author}")
    await reply(ctx, f"Server renamed to **{discord.utils.escape_markdown(name)}**.")


# ============================================================
#     Server features: auto roles, levels, birthdays,
#     sticky messages, stat channels, channel modes, role tools
# ============================================================
for _table in (
    "levels (guild_id INTEGER, user_id INTEGER, xp INTEGER DEFAULT 0, messages INTEGER DEFAULT 0, last INTEGER DEFAULT 0, PRIMARY KEY (guild_id, user_id))",
    "birthdays (guild_id INTEGER, user_id INTEGER, month INTEGER, day INTEGER, PRIMARY KEY (guild_id, user_id))",
    "stickies (channel_id INTEGER PRIMARY KEY, guild_id INTEGER, text TEXT, message_id INTEGER)",
    "temproles (guild_id INTEGER, user_id INTEGER, role_id INTEGER, due INTEGER, PRIMARY KEY (guild_id, user_id, role_id))",
    "message_days (guild_id INTEGER, user_id INTEGER, day INTEGER, count INTEGER DEFAULT 0, PRIMARY KEY (guild_id, user_id, day))",
):
    db.execute(f"CREATE TABLE IF NOT EXISTS {_table}")
db.commit()

# these are common words in chat, so they always need the prefix
NOPREFIX_NEVER.update({"user", "autorole", "temprole", "massrole", "level", "rank",
                       "birthday", "sticky", "setup", "serverstats", "channelmode"})


def need_perms(**perms):
    """Server only, and the member needs these permissions (slash and prefix)."""
    def decorator(func):
        return commands.guild_only()(commands.has_guild_permissions(**perms)(func))
    return decorator


async def tell(ctx: commands.Context, text: str):
    await ctx.send(st(text)[:2000], ephemeral=True, allowed_mentions=NO_PINGS)


class PanelView(OwnerView):
    """A setup menu that redraws itself after every change."""

    def __init__(self, owner_id: int, guild: discord.Guild, permission: str = "manage_guild"):
        super().__init__(owner_id, permission)
        self.guild = guild
        self.build()

    def build(self):
        raise NotImplementedError

    def embed(self) -> discord.Embed:
        raise NotImplementedError

    async def redraw(self, interaction: discord.Interaction):
        self.clear_items()
        self.build()
        if interaction.response.is_done():
            await interaction.edit_original_response(embed=self.embed(), view=self)
        else:
            await interaction.response.edit_message(embed=self.embed(), view=self)

    def add_roles_menu(self, placeholder: str, callback, row: int, most: int = 1):
        select = discord.ui.RoleSelect(placeholder=placeholder, row=row, min_values=0, max_values=most)

        async def chosen(interaction):
            await callback(interaction, list(select.values))
        select.callback = chosen
        self.add_item(select)

    def add_channels_menu(self, placeholder: str, callback, row: int, most: int = 1):
        select = discord.ui.ChannelSelect(placeholder=placeholder, row=row, min_values=0, max_values=most,
                                          channel_types=[discord.ChannelType.text])

        async def chosen(interaction):
            await callback(interaction, [c.id for c in select.values])
        select.callback = chosen
        self.add_item(select)


async def open_panel(ctx: commands.Context, view: PanelView):
    await send_menu(ctx, view, view.embed())


def mentions(ids: list, form: str = "<@&{}>") -> str:
    return " ".join(form.format(i) for i in ids) or "None"


# ---------------- Auto roles ----------------
MAX_AUTOROLES = 10
AUTOROLE_TARGETS = {"human": "Humans", "bot": "Bots", "all": "Everyone"}
AUTOROLE_CHOICES = [app_commands.Choice(name=label, value=key) for key, label in AUTOROLE_TARGETS.items()]


def autorole_cfg(guild_id: int) -> dict:
    return {"enabled": True, "human": [], "bot": [], **(get_setting(guild_id, "autorole") or {})}


def read_target(text: str) -> Optional[str]:
    return {"human": "human", "humans": "human", "member": "human", "members": "human", "user": "human",
            "bot": "bot", "bots": "bot", "all": "all", "everyone": "all", "both": "all"}.get(text.lower())


def autorole_add(guild: discord.Guild, actor: discord.Member, target: str, role: discord.Role) -> str:
    problem = role_problem(guild, role, actor)
    if problem:
        return problem
    cfg = autorole_cfg(guild.id)
    keys = ("human", "bot") if target == "all" else (target,)
    if any(role.id not in cfg[k] and len(cfg[k]) >= MAX_AUTOROLES for k in keys):
        return f"You can set at most {MAX_AUTOROLES} auto roles for each group."
    for key in keys:
        if role.id not in cfg[key]:
            cfg[key].append(role.id)
    cfg["enabled"] = True
    set_setting(guild.id, "autorole", cfg)
    return f"{role.mention} will now be given to new **{AUTOROLE_TARGETS[target].lower()}**."


def autorole_remove(guild: discord.Guild, target: str, role: discord.Role) -> str:
    cfg = autorole_cfg(guild.id)
    keys = ("human", "bot") if target == "all" else (target,)
    found = False
    for key in keys:
        if role.id in cfg[key]:
            cfg[key].remove(role.id)
            found = True
    if not found:
        return "That role is not an auto role for that group."
    set_setting(guild.id, "autorole", cfg)
    return f"Removed {role.mention} from the auto roles."


def autorole_text(guild_id: int) -> str:
    cfg = autorole_cfg(guild_id)
    return (f"**Status:** {'On' if cfg['enabled'] else 'Off'}\n"
            f"{e('family')} **Humans:** {mentions(cfg['human'])}\n"
            f"{e('automod')} **Bots:** {mentions(cfg['bot'])}")


bulk_jobs = set()  # guild IDs with a bulk role change running


async def bulk_roles(channel, guild: discord.Guild, jobs: list, adding: bool, reason: str):
    """jobs: (member, [roles]). Runs slowly so Discord does not rate limit the bot."""
    done = failed = 0
    try:
        for member, roles in jobs:
            try:
                if adding:
                    await member.add_roles(*roles, reason=reason)
                else:
                    await member.remove_roles(*roles, reason=reason)
                done += 1
            except discord.HTTPException:
                failed += 1
            await asyncio.sleep(1)
    finally:
        bulk_jobs.discard(guild.id)
    try:
        await channel.send(st(f"Role update finished: {done} members updated, {failed} failed."))
    except discord.HTTPException as error:
        print(f"Bulk role report failed: {error}")


def start_bulk(channel, guild: discord.Guild, jobs: list, adding: bool, reason: str) -> str:
    if guild.id in bulk_jobs:
        return "Please wait, another bulk role change is still running."
    if not jobs:
        return "Nobody needs a change."
    bulk_jobs.add(guild.id)
    task = asyncio.create_task(bulk_roles(channel, guild, jobs, adding, reason))
    background_tasks.add(task)
    task.add_done_callback(background_tasks.discard)
    return f"Updating {len(jobs)} members (about {len(jobs)} seconds). I will post here when it is done."


background_tasks = set()  # keeps running tasks alive


def autorole_sync_jobs(guild: discord.Guild, actor: discord.Member) -> list:
    cfg = autorole_cfg(guild.id)
    jobs = []
    for member in guild.members:
        roles = [guild.get_role(i) for i in cfg["bot" if member.bot else "human"]]
        roles = [r for r in roles if r and r not in member.roles and not role_problem(guild, r, actor)]
        if roles:
            jobs.append((member, roles))
    return jobs


class AutoRoleView(PanelView):
    def __init__(self, owner_id: int, guild: discord.Guild):
        super().__init__(owner_id, guild, "manage_roles")

    def build(self):
        self.add_roles_menu("Roles for new humans (pick none to clear)",
                            lambda i, roles: self.set_roles(i, "human", roles), row=0, most=MAX_AUTOROLES)
        self.add_roles_menu("Roles for new bots (pick none to clear)",
                            lambda i, roles: self.set_roles(i, "bot", roles), row=1, most=MAX_AUTOROLES)
        on = autorole_cfg(self.guild.id)["enabled"]
        self.add_button("Turn Off" if on else "Turn On", "disabled" if on else "Enabled", "\U0001F514", self.toggle,
                        style=discord.ButtonStyle.danger if on else discord.ButtonStyle.success, row=2)
        self.add_button("Give To Existing Members", "friends", "\U0001F465", self.sync, row=2)

    def embed(self) -> discord.Embed:
        return simple_card("Auto Role Setup", autorole_text(self.guild.id) +
                           "\n\nPick roles in the menus. Changes save immediately.", "reactionrole")

    async def set_roles(self, interaction, key: str, roles: list):
        problems = [p for p in (role_problem(self.guild, r, interaction.user) for r in roles) if p]
        if problems:
            return await say(interaction, "\n".join(problems))
        cfg = autorole_cfg(self.guild.id)
        cfg[key] = [r.id for r in roles]
        set_setting(self.guild.id, "autorole", cfg)
        await self.redraw(interaction)

    async def toggle(self, interaction):
        cfg = autorole_cfg(self.guild.id)
        cfg["enabled"] = not cfg["enabled"]
        set_setting(self.guild.id, "autorole", cfg)
        await self.redraw(interaction)

    async def sync(self, interaction):
        await say(interaction, start_bulk(interaction.channel, self.guild,
                                          autorole_sync_jobs(self.guild, interaction.user), True, "Auto role sync"))


async def give_join_roles(member: discord.Member):
    guild = member.guild
    cfg = autorole_cfg(guild.id)
    wanted = list(cfg["bot" if member.bot else "human"]) if cfg["enabled"] else []
    roles = {guild.get_role(i or 0) for i in wanted}
    roles = [r for r in roles if r and r not in member.roles and not role_problem(guild, r)]
    if roles:
        try:
            await member.add_roles(*roles, reason="Auto role")
        except discord.HTTPException as error:
            print(f"Auto role failed in {guild.name}: {error}")


@bot.listen("on_member_join")
async def autorole_join(member: discord.Member):
    if not member.pending:  # with rules screening, wait until the member accepts
        await give_join_roles(member)


@bot.listen("on_member_update")
async def autorole_screened(before: discord.Member, after: discord.Member):
    if before.pending and not after.pending:
        await give_join_roles(after)


@bot.hybrid_group(name="autorole", fallback="panel", description="Roles given automatically to new members",
                  invoke_without_command=True)
@app_commands.guild_only()
@app_commands.default_permissions(manage_roles=True)
@need_perms(manage_roles=True)
async def autorole_group(ctx: commands.Context):
    await open_panel(ctx, AutoRoleView(ctx.author.id, ctx.guild))


@autorole_group.command(name="add", description="Add an auto role for humans, bots or everyone")
@app_commands.describe(target="Who gets the role", role="Role to give")
@app_commands.choices(target=AUTOROLE_CHOICES)
@need_perms(manage_roles=True)
async def autorole_add_command(ctx: commands.Context, target: str, *, role: discord.Role):
    key = read_target(target)
    if not key:
        return await tell(ctx, "Choose human, bot or all.")
    await tell(ctx, autorole_add(ctx.guild, ctx.author, key, role))


@autorole_group.command(name="remove", description="Remove an auto role")
@app_commands.describe(target="Which group", role="Role to remove")
@app_commands.choices(target=AUTOROLE_CHOICES)
@need_perms(manage_roles=True)
async def autorole_remove_command(ctx: commands.Context, target: str, *, role: discord.Role):
    key = read_target(target)
    if not key:
        return await tell(ctx, "Choose human, bot or all.")
    await tell(ctx, autorole_remove(ctx.guild, key, role))


@autorole_group.command(name="list", description="Show the auto roles")
@need_perms(manage_roles=True)
async def autorole_list(ctx: commands.Context):
    await info_card(ctx, "Auto Roles", autorole_text(ctx.guild.id), "reactionrole")


@autorole_group.command(name="clear", description="Remove all auto roles")
@need_perms(manage_roles=True)
async def autorole_clear(ctx: commands.Context):
    delete_setting(ctx.guild.id, "autorole")
    await tell(ctx, "All auto roles were removed.")


@autorole_group.command(name="sync", description="Give the auto roles to members who are already here")
@need_perms(manage_roles=True)
async def autorole_sync(ctx: commands.Context):
    async def run(interaction):
        text = start_bulk(ctx.channel, ctx.guild, autorole_sync_jobs(ctx.guild, ctx.author), True, f"Auto role sync by {ctx.author}")
        await interaction.followup.send(st(text))
    await ask_confirm(ctx, "Give the auto roles to all existing members?", run)


# ---------------- Mass role and temporary role ----------------
@bot.hybrid_command(name="massrole", description="Add or remove a role for many members at once")
@app_commands.guild_only()
@app_commands.default_permissions(manage_roles=True)
@app_commands.describe(action="add or remove", role="The role", target="Who to change")
@app_commands.choices(action=[app_commands.Choice(name="Add", value="add"), app_commands.Choice(name="Remove", value="remove")],
                      target=AUTOROLE_CHOICES)
@need_perms(manage_roles=True)
async def massrole(ctx: commands.Context, action: str, role: discord.Role, target: str = "human"):
    action, key = action.lower(), read_target(target)
    if action not in ("add", "remove") or not key:
        return await tell(ctx, "Use massrole add or remove, a role, then human, bot or all.")
    problem = role_problem(ctx.guild, role, ctx.author)
    if problem:
        return await tell(ctx, problem)
    adding = action == "add"

    async def run(interaction):
        problem = role_problem(ctx.guild, role, ctx.author)
        if problem:
            return await interaction.followup.send(st(problem))
        jobs = [(m, [role]) for m in ctx.guild.members
                if (key == "all" or m.bot == (key == "bot")) and (role in m.roles) != adding]
        await interaction.followup.send(st(start_bulk(ctx.channel, ctx.guild, jobs, adding, f"Mass role by {ctx.author}")))
    await ask_confirm(ctx, f"{action.title()} the role {role.name} for {AUTOROLE_TARGETS[key].lower()}?", run)


@bot.hybrid_group(name="temprole", fallback="list", description="Roles that are removed after some time",
                  invoke_without_command=True)
@app_commands.guild_only()
@app_commands.default_permissions(manage_roles=True)
@need_perms(manage_roles=True)
async def temprole_group(ctx: commands.Context):
    rows = run_sql("SELECT user_id, role_id, due FROM temproles WHERE guild_id=? ORDER BY due LIMIT 25", ctx.guild.id)
    text = "\n".join(f"<@{u}> has <@&{r}>, ends <t:{d}:R>" for u, r, d in rows) or "No temporary roles."
    await info_card(ctx, "Temporary Roles", text + "\n\nAdd one with temprole add.", "white_time")


@temprole_group.command(name="add", description="Give a role for a limited time")
@app_commands.describe(member="Member", role="Role", duration="e.g. 30m, 12h, 7d, 2w (max 365d)")
@need_perms(manage_roles=True)
async def temprole_add(ctx: commands.Context, member: discord.Member, role: discord.Role, duration: str):
    seconds = parse_long_duration(duration)
    if not seconds or seconds > 365 * 86400:
        return await tell(ctx, "Invalid time. Use 30m, 12h, 7d or 2w (max 365d).")
    problem = role_problem(ctx.guild, role, ctx.author)
    if problem:
        return await tell(ctx, problem)
    existing = run_sql("SELECT 1 FROM temproles WHERE guild_id=? AND user_id=? AND role_id=?", ctx.guild.id, member.id, role.id)
    if role in member.roles and not existing:
        return await tell(ctx, "That member already has this role permanently.")
    await member.add_roles(role, reason=f"Temporary role by {ctx.author}")
    due = int(time.time()) + seconds
    run_sql("REPLACE INTO temproles VALUES (?, ?, ?, ?)", ctx.guild.id, member.id, role.id, due)
    await ctx.send(st(f"{member.mention} has {role.mention} until <t:{due}:f>."), allowed_mentions=NO_PINGS)


@temprole_group.command(name="remove", description="End a temporary role now")
@need_perms(manage_roles=True)
async def temprole_remove(ctx: commands.Context, member: discord.Member, *, role: discord.Role):
    if not run_sql("SELECT 1 FROM temproles WHERE guild_id=? AND user_id=? AND role_id=?", ctx.guild.id, member.id, role.id):
        return await tell(ctx, "That member does not have this temporary role.")
    problem = role_problem(ctx.guild, role, ctx.author)
    if problem:
        return await tell(ctx, problem)
    await member.remove_roles(role, reason=f"Temporary role ended by {ctx.author}")
    run_sql("DELETE FROM temproles WHERE guild_id=? AND user_id=? AND role_id=?", ctx.guild.id, member.id, role.id)
    await tell(ctx, f"Removed {role.mention} from {member.mention}.")


async def end_temproles():
    for guild_id, user_id, role_id in run_sql(
            "SELECT guild_id, user_id, role_id FROM temproles WHERE due<=? LIMIT 20", int(time.time())):
        guild = bot.get_guild(guild_id)
        if not guild:
            continue
        member, role = guild.get_member(user_id), guild.get_role(role_id)
        if member and role and role in member.roles:
            try:
                await member.remove_roles(role, reason="Temporary role finished")
            except discord.HTTPException as error:
                print(f"Temporary role end failed: {error}")
                # try again in 10 minutes
                run_sql("UPDATE temproles SET due=? WHERE guild_id=? AND user_id=? AND role_id=?",
                        int(time.time()) + 600, guild_id, user_id, role_id)
                continue
        run_sql("DELETE FROM temproles WHERE guild_id=? AND user_id=? AND role_id=?", guild_id, user_id, role_id)


# ---------------- Levels ----------------
def level_cfg(guild_id: int) -> dict:
    return {"enabled": False, "announce": True, "channel": None, "rewards": {}, **(get_setting(guild_id, "levels") or {})}


def level_for(xp: int) -> int:
    """Level n starts at 50 * n * (n + 1) XP."""
    return (math.isqrt(2500 + 200 * xp) - 50) // 100


def level_start(level: int) -> int:
    return 50 * level * (level + 1)


MESSAGE_DAY_OFFSET = 19800  # seconds added to UTC to decide when a day starts (19800 = India time, 0 = UTC)
_message_prune = {"day": 0}


def message_day() -> int:
    return (int(time.time()) + MESSAGE_DAY_OFFSET) // 86400


def message_stats(guild_id: int, user_id: Optional[int] = None):
    """(total, today, last 7 days) of messages for a server, or for one member of it."""
    who, args = ("AND user_id=?", (user_id,)) if user_id else ("", ())
    total = run_sql(f"SELECT SUM(messages) FROM levels WHERE guild_id=? {who}", guild_id, *args)[0][0] or 0
    day = message_day()
    today = run_sql(f"SELECT SUM(count) FROM message_days WHERE guild_id=? AND day=? {who}", guild_id, day, *args)[0][0] or 0
    week = run_sql(f"SELECT SUM(count) FROM message_days WHERE guild_id=? AND day>? {who}", guild_id, day - 7, *args)[0][0] or 0
    return max(total, week), today, week


@bot.listen("on_message")
async def message_counter(message: discord.Message):
    """Counts every message per day (for today and the last 7 days), whether levels are on or not."""
    if not message.guild or message.author.bot:
        return
    day = message_day()
    run_sql("INSERT INTO message_days (guild_id, user_id, day, count) VALUES (?, ?, ?, 1) "
            "ON CONFLICT(guild_id, user_id, day) DO UPDATE SET count=count+1", message.guild.id, message.author.id, day)
    if not level_cfg(message.guild.id)["enabled"]:  # level_listener does not count while levels are off
        run_sql("INSERT OR IGNORE INTO levels (guild_id, user_id) VALUES (?, ?)", message.guild.id, message.author.id)
        run_sql("UPDATE levels SET messages=messages+1 WHERE guild_id=? AND user_id=?", message.guild.id, message.author.id)
    if _message_prune["day"] != day:  # once a day: forget days older than 30
        _message_prune["day"] = day
        run_sql("DELETE FROM message_days WHERE day<?", day - 30)


@bot.listen("on_message")
async def level_listener(message: discord.Message):
    if not message.guild or message.author.bot or not isinstance(message.author, discord.Member):
        return
    cfg = level_cfg(message.guild.id)
    if not cfg["enabled"]:
        return
    key = (message.guild.id, message.author.id)
    query = "SELECT xp, last FROM levels WHERE guild_id=? AND user_id=?"
    found = run_sql(query, *key)
    if not found:  # a new member: add the row once instead of trying on every message
        run_sql("INSERT OR IGNORE INTO levels (guild_id, user_id) VALUES (?, ?)", *key)
        found = run_sql(query, *key)
    xp, last = found[0]
    now = int(time.time())
    if now - last < 60:  # one XP gain a minute, so spam does not help
        return run_sql("UPDATE levels SET messages=messages+1 WHERE guild_id=? AND user_id=?", *key)
    new_xp = xp + random.randint(15, 25)
    run_sql("UPDATE levels SET xp=?, messages=messages+1, last=? WHERE guild_id=? AND user_id=?", new_xp, now, *key)
    level = level_for(new_xp)
    if level <= level_for(xp):
        return
    member, guild = message.author, message.guild
    roles = [guild.get_role(r) for need, r in cfg["rewards"].items() if int(need) <= level]
    roles = [r for r in roles if r and r not in member.roles and not role_problem(guild, r)]
    try:
        if roles:
            await member.add_roles(*roles, reason=f"Reached level {level}")
        if cfg["announce"]:
            channel = guild.get_channel(cfg["channel"] or 0) or message.channel
            reward = f" You earned {' '.join(r.mention for r in roles)}." if roles else ""
            await channel.send(st(f"{member.mention} reached **level {level}**!{reward}"),
                               allowed_mentions=discord.AllowedMentions(users=[member], roles=False, everyone=False))
    except discord.HTTPException as error:
        print(f"Level up failed: {error}")


def rank_embed(member: discord.Member) -> discord.Embed:
    guild_id = member.guild.id
    rows = run_sql("SELECT xp, messages FROM levels WHERE guild_id=? AND user_id=?", guild_id, member.id)
    xp, count = rows[0] if rows else (0, 0)
    level = level_for(xp)
    start, end = level_start(level), level_start(level + 1)
    percent = (xp - start) * 100 // (end - start)
    place = run_sql("SELECT COUNT(*) FROM levels WHERE guild_id=? AND xp>?", guild_id, xp)[0][0] + 1
    text = (f"{member.mention}\n**Level:** {level}\n**Rank:** #{place}\n**XP:** {xp} / {end}\n"
            f"`{meter(percent)}` `{percent}%`\n**Messages:** {count}")
    if not level_cfg(guild_id)["enabled"]:
        text += "\n\nLevels are off. An admin can turn them on with level panel."
    embed = simple_card("Rank", text, "crown")
    embed.set_thumbnail(url=member.display_avatar.url)
    return embed


LEVEL_ROLE_STEPS = tuple(range(10, 101, 10))  # level 10, 20, ... 100


async def create_level_roles(guild: discord.Guild) -> tuple:
    """Make (or reuse) a role called 'Level N' for N = 10..100 and register them as level rewards.
    Returns (created, reused)."""
    cfg = level_cfg(guild.id)
    rewards, created, reused = dict(cfg["rewards"]), 0, 0
    for n in LEVEL_ROLE_STEPS:
        role = discord.utils.get(guild.roles, name=f"Level {n}")
        if role is None:
            role = await guild.create_role(name=f"Level {n}", reason="Auto level roles")
            created += 1
        else:
            reused += 1
        rewards[str(n)] = role.id
    set_setting(guild.id, "levels", {**cfg, "rewards": rewards, "enabled": True})
    return created, reused


class LevelView(PanelView):
    def __init__(self, owner_id: int, guild: discord.Guild):
        self.reward_role = None
        super().__init__(owner_id, guild)

    def build(self):
        cfg = level_cfg(self.guild.id)
        self.add_channels_menu("Level up channel (pick none = same channel)", self.set_channel, row=0)
        self.add_roles_menu("Pick a reward role, then press Set Reward Level", self.pick_reward, row=1)
        on = cfg["enabled"]
        self.add_button("Turn Off" if on else "Turn On", "disabled" if on else "Enabled", "\U0001F514", self.toggle,
                        style=discord.ButtonStyle.danger if on else discord.ButtonStyle.success, row=2)
        self.add_button("Messages: " + ("On" if cfg["announce"] else "Off"), "live", "\U0001F4E2", self.toggle_announce, row=2)
        self.add_button("Set Reward Level", "limit", "➕", self.set_reward, style=discord.ButtonStyle.primary, row=3)
        self.add_button("Clear Rewards", "white_trash", "\U0001F5D1", self.clear_rewards, row=3)
        self.add_button("Auto Level Roles", "reactionrole", "\U0001F3C6", self.auto_roles, style=discord.ButtonStyle.success, row=3)

    def embed(self) -> discord.Embed:
        cfg = level_cfg(self.guild.id)
        rewards = "\n".join(f"Level {n}: <@&{r}>" for n, r in sorted(cfg["rewards"].items(), key=lambda x: int(x[0]))) or "None"
        channel = f"<#{cfg['channel']}>" if cfg["channel"] else "Same channel as the message"
        picked = f"<@&{self.reward_role}>" if self.reward_role else "None"
        return simple_card("Level Setup", f"**Status:** {'On' if cfg['enabled'] else 'Off'}\n"
                           f"**Level up messages:** {'On' if cfg['announce'] else 'Off'}\n**Channel:** {channel}\n"
                           f"**Rewards:**\n{rewards}\n\n**Picked role:** {picked}", "crown")

    def save(self, **changes):
        set_setting(self.guild.id, "levels", {**level_cfg(self.guild.id), **changes})

    async def toggle(self, interaction):
        self.save(enabled=not level_cfg(self.guild.id)["enabled"])
        await self.redraw(interaction)

    async def toggle_announce(self, interaction):
        self.save(announce=not level_cfg(self.guild.id)["announce"])
        await self.redraw(interaction)

    async def set_channel(self, interaction, ids):
        if ids:
            channel = self.guild.get_channel(ids[0])
            if not channel or not can_post(channel):
                return await say(interaction, "I need View Channel, Send Messages and Embed Links there.")
        self.save(channel=ids[0] if ids else None)
        await self.redraw(interaction)

    async def pick_reward(self, interaction, roles):
        self.reward_role = roles[0].id if roles else None
        await self.redraw(interaction)

    async def set_reward(self, interaction):
        if not self.reward_role:
            return await say(interaction, "Pick a reward role first.")

        async def submit(i, values):
            if not (values["level"].isdecimal() and 1 <= int(values["level"]) <= 500):
                return await say(i, "Enter a level from 1 to 500.")
            role = self.guild.get_role(self.reward_role or 0)
            if not i.user.guild_permissions.manage_roles:
                return await say(i, "You need Manage Roles to set rewards.")
            problem = role_problem(self.guild, role, i.user)
            if problem:
                return await say(i, problem)
            rewards = level_cfg(self.guild.id)["rewards"]
            rewards[str(int(values["level"]))] = role.id
            if len(rewards) > 25:
                return await say(i, "You can set at most 25 level rewards.")
            self.save(rewards=rewards)
            await self.redraw(i)
        await interaction.response.send_modal(FormModal("Reward Level", [("level", "Level that gets this role", {"max_length": 3})], submit))

    async def clear_rewards(self, interaction):
        self.save(rewards={})
        await self.redraw(interaction)

    async def auto_roles(self, interaction):
        if not interaction.user.guild_permissions.manage_roles:
            return await say(interaction, "You need Manage Roles to create level roles.")
        if not self.guild.me.guild_permissions.manage_roles:
            return await say(interaction, "I need the Manage Roles permission.")
        await interaction.response.defer()
        try:
            await create_level_roles(self.guild)
        except discord.HTTPException as error:
            return await interaction.followup.send(st(f"Could not create the roles: {error}"), ephemeral=True)
        await self.redraw(interaction)


@bot.hybrid_group(name="level", aliases=["rank"], fallback="rank", description="Chat levels and XP",
                  invoke_without_command=True)
@app_commands.guild_only()
@commands.guild_only()
async def level_group(ctx: commands.Context, member: Optional[discord.Member] = None):
    await ctx.send(embed=rank_embed(member or ctx.author), allowed_mentions=NO_PINGS)


@level_group.command(name="top", description="Members with the most XP")
@commands.guild_only()
async def level_top(ctx: commands.Context):
    rows = run_sql("SELECT user_id, xp FROM levels WHERE guild_id=? ORDER BY xp DESC LIMIT 10", ctx.guild.id)
    text = "\n".join(f"**{n}.** <@{u}> level {level_for(x)} ({x} XP)" for n, (u, x) in enumerate(rows, 1)) or "No XP yet."
    await info_card(ctx, "Level Leaders", text, "crown")


@level_group.command(name="panel", description="Staff: level setup menu")
@need_perms(manage_guild=True)
async def level_panel(ctx: commands.Context):
    await open_panel(ctx, LevelView(ctx.author.id, ctx.guild))


@level_group.command(name="autoroles", description="Staff: create Level 10, 20 ... 100 roles as rewards")
@need_perms(manage_roles=True)
async def level_autoroles(ctx: commands.Context):
    if not ctx.guild.me.guild_permissions.manage_roles:
        return await tell(ctx, "I need the Manage Roles permission.")
    created, reused = await create_level_roles(ctx.guild)
    await tell(ctx, f"Level roles ready for levels 10 to 100 ({created} created, {reused} already existed). Levels are now on.")


@level_group.command(name="reset", description="Staff: reset a member's XP")
@need_perms(manage_guild=True)
async def level_reset(ctx: commands.Context, member: discord.Member):
    run_sql("DELETE FROM levels WHERE guild_id=? AND user_id=?", ctx.guild.id, member.id)
    await tell(ctx, f"Reset the XP of {member.mention}.")


# ---------------- Birthdays ----------------
def birthday_cfg(guild_id: int) -> dict:
    return {"channel": None, "role": None, "offset": 0, "last": None, "given": [], **(get_setting(guild_id, "birthdays") or {})}


def parse_offset(text: str) -> Optional[int]:
    """'+05:30' -> 330 minutes."""
    found = re.fullmatch(r"([+-]?)(\d{1,2})(?::([0-5]\d))?", text.strip())
    if not found:
        return None
    minutes = int(found.group(2)) * 60 + int(found.group(3) or 0)
    minutes = -minutes if found.group(1) == "-" else minutes
    return minutes if -720 <= minutes <= 840 else None


def show_offset(minutes: int) -> str:
    hours, rest = divmod(abs(minutes), 60)
    return f"UTC{'-' if minutes < 0 else '+'}{hours:02d}:{rest:02d}"


def next_birthday(today, month: int, day: int):
    """The next date this birthday is celebrated. 29 February moves to 28 February in other years."""
    for year in (today.year, today.year + 1):
        try:
            date = today.replace(year=year, month=month, day=day)
        except ValueError:
            date = today.replace(year=year, month=2, day=28)
        if date >= today:
            return date


class BirthdayView(PanelView):
    def build(self):
        self.add_channels_menu("Birthday channel (pick none to turn off)", self.set_channel, row=0)
        self.add_roles_menu("Birthday role for one day (optional)", self.set_role, row=1)
        self.add_button("Time Zone", "white_time", "\U0001F552", self.edit_zone, row=2)

    def embed(self) -> discord.Embed:
        cfg = birthday_cfg(self.guild.id)
        channel = f"<#{cfg['channel']}>" if cfg["channel"] else "Off"
        return simple_card("Birthday Setup", f"**Channel:** {channel}\n**Role:** {mentions([cfg['role']] if cfg['role'] else [])}\n"
                           f"**Time zone:** {show_offset(cfg['offset'])}\n\nMembers use `/birthday set`.", "giftbox")

    def save(self, **changes):
        set_setting(self.guild.id, "birthdays", {**birthday_cfg(self.guild.id), **changes})

    async def set_channel(self, interaction, ids):
        if ids:
            channel = self.guild.get_channel(ids[0])
            if not channel or not can_post(channel):
                return await say(interaction, "I need View Channel, Send Messages and Embed Links there.")
        self.save(channel=ids[0] if ids else None)
        await self.redraw(interaction)

    async def set_role(self, interaction, roles):
        if roles:
            if not interaction.user.guild_permissions.manage_roles:
                return await say(interaction, "You need Manage Roles to set the birthday role.")
            problem = role_problem(self.guild, roles[0], interaction.user)
            if problem:
                return await say(interaction, problem)
        self.save(role=roles[0].id if roles else None)
        await self.redraw(interaction)

    async def edit_zone(self, interaction):
        async def submit(i, values):
            minutes = parse_offset(values["zone"])
            if minutes is None:
                return await say(i, "Use a time zone like +05:30, -4 or 0.")
            self.save(offset=minutes)
            await self.redraw(i)
        await interaction.response.send_modal(FormModal("Time Zone", [
            ("zone", "Difference from UTC, e.g. +05:30", {"max_length": 6})], submit))


@bot.hybrid_group(name="birthday", fallback="list", description="Birthdays and birthday wishes",
                  invoke_without_command=True)
@app_commands.guild_only()
@commands.guild_only()
async def birthday_group(ctx: commands.Context):
    offset = birthday_cfg(ctx.guild.id)["offset"]
    today = (datetime.now(timezone.utc) + timedelta(minutes=offset)).date()
    rows = run_sql("SELECT user_id, month, day FROM birthdays WHERE guild_id=?", ctx.guild.id)
    coming = sorted((next_birthday(today, m, d), u) for u, m, d in rows if ctx.guild.get_member(u))[:15]
    text = "\n".join(f"{e('giftbox')} <@{u}>: **{date.strftime('%d %B')}**" + (" (today!)" if date == today else "")
                     for date, u in coming) or "No birthdays saved yet. Use birthday set."
    await info_card(ctx, "Upcoming Birthdays", text, "giftbox")


@birthday_group.command(name="set", description="Save your birthday (day and month only)")
@app_commands.describe(day="Day, 1 to 31", month="Month, 1 to 12")
@commands.guild_only()
async def birthday_set(ctx: commands.Context, day: int, month: int):
    try:
        datetime(2024, month, day)  # a leap year, so 29 February is allowed
    except (ValueError, OverflowError):
        return await tell(ctx, "Invalid date. Give the day first, then the month, like 14 8.")
    run_sql("REPLACE INTO birthdays VALUES (?, ?, ?, ?)", ctx.guild.id, ctx.author.id, month, day)
    await tell(ctx, f"Your birthday is saved as **{datetime(2024, month, day).strftime('%d %B')}**.")


@birthday_group.command(name="remove", description="Delete your saved birthday")
@commands.guild_only()
async def birthday_remove(ctx: commands.Context):
    run_sql("DELETE FROM birthdays WHERE guild_id=? AND user_id=?", ctx.guild.id, ctx.author.id)
    await tell(ctx, "Your birthday was removed.")


@birthday_group.command(name="panel", description="Staff: birthday setup menu")
@need_perms(manage_guild=True)
async def birthday_panel(ctx: commands.Context):
    await open_panel(ctx, BirthdayView(ctx.author.id, ctx.guild))


async def run_birthdays():
    for guild in bot.guilds:
        cfg = birthday_cfg(guild.id)
        channel = guild.get_channel(cfg["channel"] or 0)
        today = (datetime.now(timezone.utc) + timedelta(minutes=cfg["offset"])).date()
        if cfg["last"] == today.isoformat() or not (channel or cfg["given"]):
            continue
        for user_id, role_id in cfg["given"]:  # take back yesterday's birthday roles
            member, role = guild.get_member(user_id), guild.get_role(role_id)
            if member and role and role in member.roles:
                try:
                    await member.remove_roles(role, reason="Birthday is over")
                except discord.HTTPException as error:
                    print(f"Birthday role removal failed: {error}")
        cfg["given"], cfg["last"] = [], today.isoformat()
        people = [guild.get_member(u) for u, m, d in
                  run_sql("SELECT user_id, month, day FROM birthdays WHERE guild_id=?", guild.id)
                  if next_birthday(today, m, d) == today]
        people = [m for m in people if m] if channel else []
        role = guild.get_role(cfg["role"] or 0)
        for member in people:
            if role and role not in member.roles and not role_problem(guild, role):
                try:
                    await member.add_roles(role, reason="Birthday")
                    cfg["given"].append([member.id, role.id])
                except discord.HTTPException as error:
                    print(f"Birthday role failed: {error}")
        set_setting(guild.id, "birthdays", cfg)  # saved first, so a wish is never sent twice
        if people:
            try:
                await channel.send(st(f"\U0001F382 Happy birthday {', '.join(m.mention for m in people[:50])}! Have a great day!"),
                                   allowed_mentions=discord.AllowedMentions(users=True, roles=False, everyone=False))
            except discord.HTTPException as error:
                print(f"Birthday message failed: {error}")


# ---------------- Sticky messages ----------------
sticky_waiting = set()  # channel IDs that are about to be re-posted
STICKY_DELAY = 5


async def post_sticky(channel):
    rows = run_sql("SELECT text, message_id FROM stickies WHERE channel_id=?", channel.id)
    if not rows:
        return
    text, old = rows[0]
    if old:
        try:
            await channel.get_partial_message(old).delete()
        except discord.HTTPException:
            pass
    try:
        message = await channel.send(embed=simple_card("Sticky Message", text, "page"), allowed_mentions=NO_PINGS)
    except discord.HTTPException as error:
        return print(f"Sticky failed: {error}")
    run_sql("UPDATE stickies SET message_id=? WHERE channel_id=?", message.id, channel.id)


async def save_sticky(guild: discord.Guild, actor: discord.Member, channel, text: str) -> str:
    perms = channel.permissions_for(actor)
    if not (perms.view_channel and perms.manage_messages):
        return "You cannot manage messages in that channel."
    if not can_post(channel):
        return "I need View Channel, Send Messages and Embed Links there."
    count = run_sql("SELECT COUNT(*) FROM stickies WHERE guild_id=? AND channel_id!=?", guild.id, channel.id)[0][0]
    if count >= 20:
        return "You can have at most 20 sticky messages."
    old = run_sql("SELECT message_id FROM stickies WHERE channel_id=?", channel.id)
    run_sql("REPLACE INTO stickies VALUES (?, ?, ?, ?)", channel.id, guild.id,
            format_text(text, guild)[:2000], old[0][0] if old else None)
    await post_sticky(channel)
    return f"Sticky message saved in {channel.mention}."


async def remove_sticky(actor: discord.Member, channel) -> str:
    if not channel.permissions_for(actor).manage_messages:
        return "You cannot manage messages in that channel."
    rows = run_sql("SELECT message_id FROM stickies WHERE channel_id=?", channel.id)
    if not rows:
        return "That channel has no sticky message."
    run_sql("DELETE FROM stickies WHERE channel_id=?", channel.id)
    if rows[0][0]:
        try:
            await channel.get_partial_message(rows[0][0]).delete()
        except discord.HTTPException:
            pass
    return f"Removed the sticky message from {channel.mention}."


@bot.listen("on_message")
async def sticky_listener(message: discord.Message):
    if not message.guild or message.author.id == bot.user.id:
        return
    channel = message.channel
    if channel.id in sticky_waiting or not run_sql("SELECT 1 FROM stickies WHERE channel_id=?", channel.id):
        return
    sticky_waiting.add(channel.id)
    try:
        await asyncio.sleep(STICKY_DELAY)  # one re-post for a burst of messages
        await post_sticky(channel)
    finally:
        sticky_waiting.discard(channel.id)


class StickyView(PanelView):
    def __init__(self, owner_id: int, guild: discord.Guild):
        self.channel_id = None
        super().__init__(owner_id, guild, "manage_messages")

    def build(self):
        self.add_channels_menu("1. Choose a channel", self.pick, row=0)
        self.add_button("Write Message", "rename", "\U0001F4DD", self.write, style=discord.ButtonStyle.primary, row=1)
        self.add_button("Remove", "white_trash", "\U0001F5D1", self.remove, style=discord.ButtonStyle.danger, row=1)

    def embed(self) -> discord.Embed:
        rows = run_sql("SELECT channel_id, text FROM stickies WHERE guild_id=?", self.guild.id)
        lines = "\n".join(f"<#{c}>: {discord.utils.escape_markdown(t[:60])}" for c, t in rows) or "None"
        picked = f"<#{self.channel_id}>" if self.channel_id else "None"
        return simple_card("Sticky Setup", f"{lines}\n\n**Selected channel:** {picked}", "page")

    async def pick(self, interaction, ids):
        self.channel_id = ids[0] if ids else None
        await self.redraw(interaction)

    async def write(self, interaction):
        channel = self.guild.get_channel(self.channel_id or 0)
        if not channel:
            return await say(interaction, "Choose a channel first.")
        old = run_sql("SELECT text FROM stickies WHERE channel_id=?", channel.id)

        async def submit(i, values):
            await i.response.defer(ephemeral=True, thinking=True)
            await say(i, await save_sticky(self.guild, i.user, channel, values["text"]))
        await interaction.response.send_modal(FormModal("Sticky Message", [
            ("text", "Message", {"long": True, "max_length": 2000, "default": old[0][0] if old else None})], submit))

    async def remove(self, interaction):
        channel = self.guild.get_channel(self.channel_id or 0)
        if not channel:
            return await say(interaction, "Choose a channel first.")
        await interaction.response.defer()
        text = await remove_sticky(interaction.user, channel)
        await self.redraw(interaction)
        await say(interaction, text)


@bot.hybrid_group(name="sticky", fallback="panel", description="Messages that stay at the bottom of a channel",
                  invoke_without_command=True)
@app_commands.guild_only()
@app_commands.default_permissions(manage_messages=True)
@need_perms(manage_messages=True)
async def sticky_group(ctx: commands.Context):
    await open_panel(ctx, StickyView(ctx.author.id, ctx.guild))


@sticky_group.command(name="set", description="Set the sticky message of a channel")
@need_perms(manage_messages=True)
async def sticky_set(ctx: commands.Context, channel: discord.TextChannel, *, text: str):
    await ctx.defer(ephemeral=True)
    await tell(ctx, await save_sticky(ctx.guild, ctx.author, channel, text))


@sticky_group.command(name="remove", description="Remove the sticky message of a channel")
@need_perms(manage_messages=True)
async def sticky_remove(ctx: commands.Context, channel: discord.TextChannel):
    await ctx.defer(ephemeral=True)
    await tell(ctx, await remove_sticky(ctx.author, channel))


# ---------------- Server stat channels ----------------
STAT_KINDS = {  # key: (label, icon, count(guild))
    "members": ("Members", "family", lambda g: g.member_count or len(g.members)),
    "humans": ("Humans", "white_people", lambda g: sum(not m.bot for m in g.members)),
    "bots": ("Bots", "automod", lambda g: sum(m.bot for m in g.members)),
    "boosts": ("Boosts", "vip", lambda g: g.premium_subscription_count or 0),
    "roles": ("Roles", "reactionrole", lambda g: len(g.roles) - 1),
}


def stat_name(guild: discord.Guild, key: str) -> str:
    label, _, count = STAT_KINDS[key]
    return f"{label}: {count(guild)}"


async def create_stat_channels(guild: discord.Guild, keys: list) -> str:
    cfg = {"category": None, "channels": {}, **(get_setting(guild.id, "serverstats") or {})}
    category = guild.get_channel(cfg["category"] or 0)
    locked = {guild.default_role: discord.PermissionOverwrite(view_channel=True, connect=False),
              guild.me: discord.PermissionOverwrite(view_channel=True, connect=True, manage_channels=True)}
    try:
        if not category:
            category = await guild.create_category("Server Stats", overwrites=locked, position=0)
            cfg["category"] = category.id
            set_setting(guild.id, "serverstats", cfg)
        for key in keys:
            if not guild.get_channel(cfg["channels"].get(key) or 0):
                channel = await guild.create_voice_channel(stat_name(guild, key), category=category, overwrites=locked)
                cfg["channels"][key] = channel.id
                set_setting(guild.id, "serverstats", cfg)  # saved one by one, so nothing is lost on errors
    except discord.HTTPException as error:
        return f"Could not create the channels: {error}"
    return "Stat channels are ready. Numbers update every 10 minutes."


async def delete_stat_channels(guild: discord.Guild) -> str:
    cfg = get_setting(guild.id, "serverstats") or {}
    failed = 0
    for channel_id in [*cfg.get("channels", {}).values(), cfg.get("category")]:
        channel = guild.get_channel(channel_id or 0)
        if channel:
            if isinstance(channel, discord.CategoryChannel) and channel.channels and failed:
                continue
            try:
                await channel.delete(reason="Stat channels removed")
            except discord.HTTPException:
                failed += 1
    if failed:
        return "Could not delete every channel. Check my permissions and try again."
    delete_setting(guild.id, "serverstats")
    return "The stat channels were removed."


class StatsView(PanelView):
    def build(self):
        self.add_choice("Create stat channels (pick several)",
                        [(label, key, icon) for key, (label, icon, _) in STAT_KINDS.items()], self.create, row=0, many=True)
        self.add_button("Remove All", "white_trash", "\U0001F5D1", self.remove, style=discord.ButtonStyle.danger, row=1)

    def embed(self) -> discord.Embed:
        channels = (get_setting(self.guild.id, "serverstats") or {}).get("channels", {})
        active = "\n".join(f"<#{c}>" for c in channels.values() if self.guild.get_channel(c)) or "None"
        return simple_card("Server Stats Setup", f"**Active counters:**\n{active}\n\nPick counters in the menu to create "
                           "locked voice channels that show live numbers.", "family")

    async def create(self, interaction, values):
        if not interaction.guild.me.guild_permissions.manage_channels:
            return await say(interaction, "I need Manage Channels.")
        if not interaction.user.guild_permissions.manage_channels:
            return await say(interaction, "You need Manage Channels.")
        await interaction.response.defer()
        text = await create_stat_channels(self.guild, values)
        await self.redraw(interaction)
        await say(interaction, text)

    async def remove(self, interaction):
        if not interaction.user.guild_permissions.manage_channels:
            return await say(interaction, "You need Manage Channels.")
        await interaction.response.defer()
        text = await delete_stat_channels(self.guild)
        await self.redraw(interaction)
        await say(interaction, text)


@admin_command("serverstats", "Voice channels that show member counts and other numbers")
async def serverstats(ctx: commands.Context):
    await open_panel(ctx, StatsView(ctx.author.id, ctx.guild))


async def update_stat_channels():
    for guild in bot.guilds:
        for key, channel_id in (get_setting(guild.id, "serverstats") or {}).get("channels", {}).items():
            channel = guild.get_channel(channel_id)
            if channel and key in STAT_KINDS and channel.name != stat_name(guild, key):
                try:
                    await channel.edit(name=stat_name(guild, key))
                except discord.HTTPException as error:
                    print(f"Stat channel update failed: {error}")


# ---------------- Channel modes: media only and auto threads ----------------
def mode_cfg(guild_id: int) -> dict:
    return {"media": [], "thread": [], **(get_setting(guild_id, "channelmode") or {})}


class ChannelModeView(PanelView):
    def build(self):
        self.add_channels_menu("Media only channels (pick none to clear)",
                               lambda i, ids: self.set_mode(i, "media", ids), row=0, most=10)
        self.add_channels_menu("Auto thread channels (pick none to clear)",
                               lambda i, ids: self.set_mode(i, "thread", ids), row=1, most=10)

    def embed(self) -> discord.Embed:
        cfg = mode_cfg(self.guild.id)
        return simple_card("Channel Mode Setup", f"**Media only:** {mentions(cfg['media'], '<#{}>')}\n"
                           f"**Auto thread:** {mentions(cfg['thread'], '<#{}>')}\n\n"
                           "Media only deletes messages without a file or link (staff are exempt).\n"
                           "Auto thread opens a thread under every message.", "page")

    async def set_mode(self, interaction, key: str, ids: list):
        needed = "manage_messages" if key == "media" else "create_public_threads"
        for channel_id in ids:
            channel = self.guild.get_channel(channel_id)
            if not channel or not getattr(channel.permissions_for(self.guild.me), needed):
                label = needed.replace("_", " ").title()
                return await say(interaction, f"I need {label} in <#{channel_id}>.")
        set_setting(self.guild.id, "channelmode", {**mode_cfg(self.guild.id), key: ids})
        await self.redraw(interaction)


@admin_command("channelmode", "Media only channels and automatic threads")
async def channelmode(ctx: commands.Context):
    await open_panel(ctx, ChannelModeView(ctx.author.id, ctx.guild))


@bot.listen("on_message")
async def channel_mode_listener(message: discord.Message):
    if not message.guild or message.author.bot or message.type not in (discord.MessageType.default, discord.MessageType.reply):
        return
    cfg = mode_cfg(message.guild.id)
    channel = message.channel
    try:
        if channel.id in cfg["media"] and not (message.attachments or re.search(r"https?://\S", message.content)):
            if not channel.permissions_for(message.author).manage_messages:
                await message.delete()
                return await channel.send(st(f"Only pictures, files and links are allowed here, {message.author.mention}."),
                                          delete_after=6)
        if channel.id in cfg["thread"]:
            name = " ".join(message.clean_content.split())[:60] or f"{message.author.display_name}'s post"
            await message.create_thread(name=name)
    except discord.HTTPException as error:
        print(f"Channel mode failed: {error}")


# ---------------- Timer for temporary roles, birthdays and stat channels ----------------
stats_due = 0.0


@tasks.loop(seconds=30)
async def server_timer():
    global stats_due
    jobs = [end_temproles, run_birthdays]
    if time.monotonic() >= stats_due:
        stats_due = time.monotonic() + 600  # Discord limits how often a channel can be renamed
        jobs.append(update_stat_channels)
    for job in jobs:
        try:
            await job()
        except Exception:  # one broken job must not stop the timer
            traceback.print_exc()


@bot.listen("on_ready")
async def start_server_timer():
    if not server_timer.is_running():
        server_timer.start()


# ---------------- Setup menu: one place that opens every setup panel ----------------
class SetupHubView(OwnerView):
    def __init__(self, owner_id: int):
        super().__init__(owner_id, "manage_guild")
        pages = [  # label, icon, fallback, permission, builder
            ("Auto Roles", "reactionrole", "\U0001F3AD", "manage_roles", AutoRoleView),
            ("Levels", "crown", "\U0001F451", None, LevelView),
            ("Birthdays", "giftbox", "\U0001F381", None, BirthdayView),
            ("Sticky", "page", "\U0001F4CC", "manage_messages", StickyView),
            ("Stats", "family", "\U0001F4CA", None, StatsView),
            ("Channel Modes", "gears", "\U0001F4F7", None, ChannelModeView),
            ("Welcome", "greet", "\U0001F44B", None, "welcome"),
            ("Tickets", "ticket", "\U0001F3AB", None, "ticket"),
            ("Logs", "rename", "\U0001F4DD", None, "logs"),
            ("Automod", "automod", "\U0001F6E1", None, "automod"),
        ]
        for number, (label, icon, fallback, permission, builder) in enumerate(pages):
            self.add_button(label, icon, fallback, self.opener(permission, builder), row=number // 4,
                            style=discord.ButtonStyle.primary if number < 7 else discord.ButtonStyle.secondary)

    def opener(self, permission, builder):
        async def open_page(interaction: discord.Interaction):
            guild, user = interaction.guild, interaction.user
            if permission and not getattr(user.guild_permissions, permission):
                return await say(interaction, f"You need {permission.replace('_', ' ').title()} for this.")
            if builder == "welcome":
                view = GreetSetupView(user.id, guild.id, user)
                message = {}
            elif builder == "ticket":
                view = TicketSetupView(user.id, get_setting(guild.id, "ticket"))
                message = {"embed": view.summary()}
            else:
                if builder == "logs":
                    view = ChannelConfigView(user.id, guild.id, "server_logs", "Log Settings", LOG_TYPES)
                elif builder == "automod":
                    view = AutomodView(user.id, guild.id)
                else:
                    view = builder(user.id, guild)
                message = {"embed": view.embed()}
            await interaction.response.send_message(view=view, ephemeral=True, allowed_mentions=NO_PINGS, **message)
            view.message = await interaction.original_response()
        return open_page


@admin_command("setup", "One menu for every server setup panel", aliases=["serversetup"])
async def setup_hub(ctx: commands.Context):
    text = ("Press a button to open its setup menu.\n\n"
            f"{autorole_text(ctx.guild.id)}\n"
            f"**Levels:** {'On' if level_cfg(ctx.guild.id)['enabled'] else 'Off'}")
    await send_menu(ctx, SetupHubView(ctx.author.id), simple_card("Server Setup", text, "gears"))


# ---------------- Help ----------------
HELP_PAGES = {
    "General": ("\U0001F4CC", [
        ("help", "", "Show help menu"), ("ping", "", "Bot latency"), ("si", "", "Server info"),
        ("mc", "", "Member and bot count"), ("userinfo", "[@user]", "User info (also !ui)"),
        ("avatar", "[@user]", "User avatar"), ("servericon", "", "Server icon")]),
    "Moderation": ("\U0001F6E1️", [
        ("modpanel", "", "Moderation menu"), ("ban", "<@user> [reason]", "Ban"), ("unban", "<user ID>", "Unban"),
        ("kick", "<@user> [reason]", "Kick"), ("mute", "<@user> [10m] [reason]", "Timeout"),
        ("unmute", "<@user>", "Remove timeout"), ("warn", "<@user> [reason]", "Warn"),
        ("warnings", "<@user>", "Show warnings"), ("delwarn", "<number>", "Delete one warning"), ("clearwarns", "<@user>", "Clear warnings"),
        ("purge", "<1-100>", "Delete messages"), ("slowmode", "<seconds>", "Slowmode"), ("lock", "", "Lock channel"),
        ("unlock", "", "Unlock channel"), ("nick", "<@user> [name]", "Nickname"),
        ("promote", "<@user>", "Up one rank (never above maxpromote)"), ("demote", "<@user>", "Down one rank (never below maxdemote)"),
        ("maxpromote", "[@role]", "End of the rank range (admin)"), ("maxdemote", "[@role]", "Start of the rank range, can be a middle role (admin)")]),
    "Mod Tools": ("\U0001F6E0\uFE0F", [
        ("softban", "<@user> [reason]", "Ban and unban to clear messages"), ("tempban", "<user> <7d> [reason]", "Timed ban"),
        ("banlist", "", "Show banned users"), ("modlogs", "<@user>", "Moderation history"),
        ("banwhitelist", "", "Never-ban list (bot owner)"), ("banwhitelist add", "<@user>", "Protect from ban (bot owner)"),
        ("banwhitelist remove", "<@user>", "Remove protection (bot owner)"),
        ("note", "<@user> <text>", "Private staff note"), ("addrole", "<@user> <@role>", "Give a role"),
        ("removerole", "<@user> <@role>", "Take a role"), ("lockdown", "", "Lock all channels"),
        ("unlockdown", "", "Unlock all channels"), ("hide", "", "Hide channel"), ("unhide", "", "Show channel"),
        ("nuke", "", "Clear channel by recreating it"), ("purgeuser", "<@user> [amount]", "Delete one member's messages"),
        ("purgebots", "[amount]", "Delete bot messages"), ("snipe", "", "Last deleted message"),
        ("vckick", "<@user>", "Disconnect from voice"), ("vcmute", "<@user>", "Voice mute"),
        ("vcunmute", "<@user>", "Voice unmute"), ("vcmove", "<@user> <#voice>", "Move in voice"),
        ("roleinfo", "<@role>", "Role details")]),
    "Tickets": ("\U0001F3AB", [
        ("ticketsetup", "", "Setup menu"), ("ticketadd", "<@user>", "Add to ticket"),
        ("ticketremove", "<@user>", "Remove from ticket"), ("ticketblacklist", "<@user>", "Block user"),
        ("ticketunblacklist", "<@user>", "Unblock user"), ("ticketblacklisted", "", "Show blocked users"),
        ("ticketclaim", "", "Claim this ticket"), ("ticketunclaim", "", "Release this ticket"),
        ("tosset", "[rules]", "Set the TOS rules shown in tickets"), ("tos", "", "Send the TOS with Accept / Reject"),
        ("ratingset", "<#channel>", "Set the channel for ticket reviews")]),
    "Fun": ("\U0001F389", [
        ("8ball", "<question>", "Magic 8-ball"), ("coinflip", "", "Flip a coin"), ("roll", "[sides]", "Roll a die"),
        ("choose", "<a, b>", "Pick one"), ("rate", "<thing>", "Rate it"), ("howgay", "[@user]", "Random fun meter"),
        ("ship", "<@user> [@user]", "Match percent"), ("hug", "<@user>", "Hug"), ("slap", "<@user>", "Slap"),
        ("pat", "<@user>", "Pat"), ("highfive", "<@user>", "High five"), ("joke", "", "Random joke"),
        ("fact", "", "Random fact"), ("truth", "", "Truth question"), ("dare", "", "Dare"), ("riddle", "", "Riddle"),
        ("wouldyourather", "", "Vote game"), ("reverse", "<text>", "Reverse text"), ("mock", "<text>", "Mocking text")]),
    "Games": ("\U0001F3AE", [
        ("rps", "", "Rock paper scissors"), ("tictactoe", "[@user]", "Tic-tac-toe, or play me"),
        ("trivia", "", "Trivia for coins"), ("hangman", "", "Guess the word"), ("guess", "", "Guess my number"),
        ("blackjack", "[bet]", "Blackjack with coins"), ("slots", "[bet]", "Slot machine"),
        ("gamble", "<bet> <heads|tails>", "Coin flip bet"), ("daily", "", "Claim daily coins"),
        ("balance", "[@user]", "Show coins"), ("leaderboard", "", "Richest members"),
        ("highlow", "[bet]", "Higher or lower"), ("dice", "[bet]", "Dice duel"), ("mathrace", "", "Quick sums for coins")]),
    "Greet": ("\U0001F44B", [
        ("greetset", "", "Welcome, leave and boost menu"), ("greettest", "[welcome|leave|boost]", "Send a test message"),
        ("greetoff", "[welcome|leave|boost]", "Turn a message off")]),
    "Recruiting": ("\U0001F91D", [
        ("recruitset", "", "Recruit message menu"), ("recruiter", "<@role>", "Recruiter role"),
        ("recruit", "<@user>", "Recruit member"), ("recruit", "tag: <tag> role: <@role>", "Tag and recruit role"),
        ("unrecruit", "<@user>", "Remove team role and tag, and one recruit"),
        ("recruitboard", "", "Top recruiters: daily, 3 days, weekly, monthly")]),
    "Setup": ("\u2699\uFE0F", [
        ("embed", "[color: #hex] msg: <text>", "Send embed"), ("announce", "<message>", "Announce"),
        ("announceset", "<#channel> <@role>", "Announce setup"),
        ("rolelogs", "<#channel>", "Promote and demote logs"), ("prefix", "<new>", "Change prefix"),
        ("noprefix", "[on|off]", "Commands without prefix (admin)"),
        ("noprefixbanned", "[#channel]", "Ban or allow a channel (admin)")]),
    "AI": ("\U0001F916", [
        ("ai chat", "<#channel>", "Set AI channel (admin)"), ("ai true", "", "Turn AI on (admin)"),
        ("ai false", "", "Turn AI off (admin)"), ("ai image", "<image> [describe: text]", "Describe an image"),
        ("ai", "", "AI status (admin)")]),
    "Community": ("\U0001F4AC", [
        ("report", "[@user]", "Report to staff"), ("suggest", "", "Suggest with voting"),
        ("feedback", "", "Send feedback"), ("event-create", "", "Create event"),
        ("poll-create", "", "Create poll"), ("giveaway-panel", "", "Start giveaway")]),
    "Utility": ("\U0001F6E0\uFE0F", [
        ("dashboard", "", "Server dashboard"), ("settings", "", "Bot settings"), ("logs-config", "", "Log channels"),
        ("automod-setup", "", "Automod menu"), ("embed-builder", "", "Build embed"),
        ("remind", "[10m] [text]", "Reminders"), ("tag-create", "", "Create tag"),
        ("tag", "[name]", "Show tag"), ("tag change", "<new tag> [role] [old] [add_missing]", "Change the tag in everyone's nickname"), ("tag-delete", "<name>", "Delete tag")]),
    "Panels": ("\U0001F4CB", [
        ("role-menu", "", "Role dropdown"), ("color-roles", "", "Color roles"), ("reaction-roles", "", "Reaction roles"),
        ("verify-panel", "", "Verification"), ("rules-panel", "", "Rules"), ("apply-panel", "", "Applications"),
        ("vc-panel", "", "Voice rooms")]),
    "Economy": ("\U0001FA99", [
        ("profile", "[@user]", "Profile"), ("inventory", "[@user]", "Items"), ("shop", "", "Server shop"),
        ("eco", "", "Your cooldowns"), ("eco work", "", "Work for coins"), ("eco fish", "", "Catch fish"),
        ("eco mine", "", "Mine ores"), ("eco hunt", "", "Hunt monsters"), ("eco beg", "", "Beg for coins"),
        ("eco crime", "", "Risk for reward"), ("eco rob", "<@user>", "Rob a wallet"), ("eco bag", "[@user]", "Your loot"),
        ("eco sell", "[item]", "Sell loot"), ("eco bank", "[@user]", "Bank balance"), ("eco deposit", "<amount|all>", "Save coins"),
        ("eco withdraw", "<amount|all>", "Take coins out"), ("eco pay", "<@user> <amount>", "Send coins"),
        ("eco give", "<@user> <amount>", "Admin: add coins"), ("eco take", "<@user> <amount>", "Admin: remove coins"),
        ("eco robbing", "<on|off>", "Admin: allow robbing")]),
    "Quests": ("\U0001F4DC", [
        ("quest", "", "Daily quests"), ("quest weekly", "", "Weekly quests"), ("quest achievements", "", "Lifetime goals"),
        ("quest claim", "", "Collect rewards"), ("quest reroll", "<1-3>", "Swap a daily quest"), ("quest top", "", "Quest leaders")]),
    "Triggers": ("\u26A1", [
        ("trigger", "", "List triggers"), ("trigger add", "<trigger> | <response>", "Add auto reply (sent as a card)"),
        ("trigger edit", "<trigger> | <response>", "Change reply"), ("trigger remove", "<phrase>", "Delete"),
        ("trigger info", "<phrase>", "Details"), ("trigger mode", "<contains|exact|startswith> <phrase>", "Matching"),
        ("trigger toggle", "<phrase>", "On or off"), ("trigger clear", "", "Delete all")]),
    "Tools": ("\U0001F9F0", [
        ("afk", "[reason]", "Set away status"), ("calc", "<sum>", "Calculator"), ("timestamp", "<10m|2h|3d>", "Discord time"),
        ("firstmessage", "", "First message here"), ("channelinfo", "[#channel]", "Channel details"), ("botinfo", "", "Bot details")]),
    "Music": ("\U0001F3AE", [
        ("play", "<name or link>", "Play a song"), ("skip", "", "Next song"), ("pause", "", "Pause"),
        ("resume", "", "Resume"), ("stop", "", "Stop and leave"), ("queue", "", "Show the queue"),
        ("nowplaying", "", "Current song"), ("volume", "<1-100>", "Set volume"),
        ("panel", "[audio file]", "Buttons and file upload"), ("soundtest", "", "Test voice (admin, {prefix} only)")]),
    "Server Setup": ("\u2699\uFE0F", [
        ("setup", "", "One menu for all setup panels"), ("level", "[@user]", "Your rank"), ("level top", "", "XP leaders"),
        ("level panel", "", "Level setup menu (admin)"), ("level reset", "<@user>", "Reset XP (admin)"),
        ("birthday", "", "Upcoming birthdays"), ("birthday set", "<day> <month>", "Save your birthday"),
        ("birthday remove", "", "Delete your birthday"), ("birthday panel", "", "Birthday setup (admin)"),
        ("sticky", "", "Sticky message menu"), ("sticky set", "<#channel> <text>", "Set sticky message"),
        ("sticky remove", "<#channel>", "Remove sticky message"), ("serverstats", "", "Live stat channels menu"),
        ("channelmode", "", "Media only and auto thread menu")]),
    "Auto Roles": ("\U0001F3AD", [
        ("autorole", "", "Auto role menu"), ("autorole add", "<human|bot|all> <@role>", "Add auto role"),
        ("autorole remove", "<human|bot|all> <@role>", "Remove auto role"), ("autorole list", "", "Show auto roles"),
        ("autorole clear", "", "Remove all auto roles"), ("autorole sync", "", "Give to existing members"),
        ("massrole", "<add|remove> <@role> [human|bot|all]", "Change many members"),
        ("temprole", "", "Active temporary roles"), ("temprole add", "<@user> <@role> <7d>", "Role for a limited time"),
        ("temprole remove", "<@user> <@role>", "End a temporary role")]),
    "Antinuke": ("\U0001F6E1\uFE0F", [
        ("antinuke", "", "Status (server owner or bot owner)"), ("antinuke enable", "", "Turn antinuke on and open the protection panel"),
        ("antinuke panel", "", "Choose protections and ban / kick / soft ban"),
        ("antinuke disable", "", "Turn antinuke off"), ("antinuke logs", "<#channel>", "Where reports go"),
        ("antinuke whitelist", "", "Users and bots that are never punished"),
        ("antinuke whitelist add", "<@user>", "Never punish this user, allow this bot"),
        ("antinuke whitelist remove", "<@user>", "Remove from the whitelist")]),
    "DM": ("\U0001F4EC", [
        ("dmall", "<message>", "DM every member (also !small). Main owners and the dmall whitelist"),
        ("dmallwhitelist", "", "Who may use dmall (main owners)"),
        ("dmallwhitelist add", "<@user>", "Let a user use dmall"),
        ("dmallwhitelist remove", "<@user>", "Remove a user from the dmall whitelist")]),
    "Owner": ("\U0001F451", [
        ("botowner", "", "List bot owners ({prefix} only)"), ("botowner add", "<@user>", "Main owner only ({prefix} only)"),
        ("botowner remove", "<@user>", "Main owner only ({prefix} only)")]),
}


HELP_ICONS = {
    "report": "Warning", "suggest": "vip", "feedback": "zheart", "event-create": "white_time", "poll-create": "page",
    "giveaway-panel": "giftbox", "dashboard": "gears", "settings": "gears", "logs-config": "page",
    "automod-setup": "automod", "embed-builder": "rename", "remind": "white_time", "tag-create": "rename",
    "tag": "page", "tag-delete": "white_trash", "role-menu": "reactionrole", "color-roles": "vip",
    "reaction-roles": "reactionrole", "verify-panel": "security", "rules-panel": "page", "apply-panel": "staff",
    "vc-panel": "bitrate", "profile": "profile", "inventory": "giftbox", "shop": "sponsor",
    "play": "resume", "skip": "white_next", "pause": "pause", "resume": "resume", "stop": "wccrossmar",
    "queue": "page", "nowplaying": "white_musicnote", "volume": "unmute", "panel": "music", "banwhitelist": "security",
    "soundtest": "unmute", "banwhitelist add": "limit", "banwhitelist remove": "disabled",
    "ai": "automod", "ai chat": "page", "ai true": "Enabled", "ai false": "disabled", "ai image": "page",
    "howgay": "rex_love",
    "embed": "page", "announce": "live", "announceset": "gears",
    "help": "gears", "ping": "latency", "si": "crown", "mc": "family", "userinfo": "profile", "avatar": "white_people",
    "servericon": "global", "modpanel": "moderation", "ban": "banuser", "unban": "Enabled", "kick": "kick",
    "mute": "mute", "unmute": "unmute", "warn": "Warning", "warnings": "page", "clearwarns": "white_trash",
    "purge": "white_trash", "slowmode": "white_time", "lock": "security", "unlock": "Enabled", "nick": "rename",
    "promote": "claim", "demote": "transfer", "maxpromote": "claim", "maxdemote": "transfer", "ticketsetup": "gears", "ticketadd": "limit",
    "ticketremove": "disabled", "ticketblacklist": "wccrossmar", "ticketunblacklist": "Tick",
    "ticketblacklisted": "page", "8ball": "bughunter", "coinflip": "sponsor", "roll": "roleplay",
    "choose": "reactionrole", "rate": "vip", "rps": "TADAA", "greetset": "greet", "greettest": "resume",
    "greetoff": "disabled", "recruitset": "rename", "recruiter": "staff", "recruit": "friends", "unrecruit": "friends", "recruitboard": "friends",
    "rolelogs": "page", "prefix": "developer", "noprefix": "developer", "noprefixbanned": "disabled", 
    "botowner": "crown", "botowner add": "limit", "botowner remove": "disabled", "softban": "banuser", "tempban": "banuser", "banlist": "page", "modlogs": "page",
    "note": "rename", "addrole": "limit", "removerole": "disabled", "lockdown": "security", "unlockdown": "Enabled",
    "hide": "security", "unhide": "Enabled", "nuke": "white_trash", "purgeuser": "white_trash", "purgebots": "white_trash",
    "snipe": "page", "vckick": "kick", "vcmute": "mute", "vcunmute": "unmute", "vcmove": "transfer", "roleinfo": "reactionrole",
    "delwarn": "white_trash", "ticketclaim": "claim", "ticketunclaim": "transfer", "ship": "rex_love", "hug": "zheart",
    "slap": "zbat", "pat": "friends", "highfive": "partners", "joke": "TADAA", "fact": "page", "truth": "bughunter",
    "dare": "roleplay", "riddle": "bughunter", "wouldyourather": "reactionrole", "reverse": "transfer", "mock": "rename",
    "tictactoe": "roleplay", "trivia": "bughunter", "hangman": "roleplay", "guess": "bughunter", "blackjack": "sponsor",
    "slots": "sponsor", "gamble": "sponsor", "daily": "giftbox", "balance": "sponsor", "leaderboard": "crown",
    "highlow": "sponsor", "dice": "roleplay", "mathrace": "bughunter",
    **{f"eco {n}": i for n, i in (
        ("work", "staff"), ("fish", "TADAA"), ("mine", "gears"), ("hunt", "bughunter"), ("beg", "sponsor"),
        ("crime", "security"), ("rob", "zbat"), ("bag", "giftbox"), ("sell", "sponsor"), ("bank", "sponsor"),
        ("deposit", "limit"), ("withdraw", "transfer"), ("pay", "partners"), ("give", "limit"), ("take", "disabled"),
        ("robbing", "security"))},
    "eco": "white_time", "quest": "page", "quest weekly": "page", "quest achievements": "crown", "quest claim": "giftbox",
    "quest reroll": "transfer", "quest top": "crown", "trigger": "page", "trigger add": "limit", "trigger edit": "rename",
    "trigger remove": "white_trash", "trigger info": "page", "trigger mode": "gears", "trigger toggle": "Enabled",
    "trigger clear": "white_trash", "afk": "white_time", "calc": "developer", "timestamp": "white_time",
    "firstmessage": "page", "channelinfo": "page", "botinfo": "automod",
    "user info": "profile", "setup": "gears", "level": "crown", "level top": "crown", "level panel": "gears",
    "level reset": "white_trash", "birthday": "giftbox", "birthday set": "limit", "birthday remove": "white_trash",
    "birthday panel": "gears", "sticky": "page", "sticky set": "rename", "sticky remove": "white_trash",
    "serverstats": "family", "channelmode": "gears", "autorole": "reactionrole", "autorole add": "limit",
    "autorole remove": "disabled", "autorole list": "page", "autorole clear": "white_trash", "autorole sync": "friends",
    "massrole": "friends", "temprole": "white_time", "temprole add": "limit", "temprole remove": "disabled",
}


HELP_PAGES.update({name: (icon, entries) for (name, entries), icon in zip(EXTRA_PAGES.items(), ("\U0001F5A5\uFE0F",))})
ALL_PAGE = "All Categories"
PAGE_ICONS = {
    ALL_PAGE: "gears", "General": "friends", "Moderation": "moderation", "Tickets": "ticket", "Fun": "TADAA",
    "Greet": "greet", "Recruiting": "friends", "Setup": "developer", "AI": "automod",
    "Mod Tools": "moderation", "Games": "TADAA",
    "Community": "friends", "Utility": "gears", "Panels": "reactionrole", "Economy": "vip", "Music": "music",
    "Quests": "TADAA", "Triggers": "automod", "Tools": "developer", "Owner": "crown", "Antinuke": "security", "DM": "greet",
    "Server Tools": "gears", "Server Setup": "gears", "Auto Roles": "reactionrole",
}
HELP_FOOTER = "All commands also work with /\nMade by @shivamnvrdie.exe"


def total_commands() -> int:
    return sum(len(data[1]) for data in HELP_PAGES.values())


CATEGORY_INFO = {
    "General": "Help, ping, info and invites", "Moderation": "Ban, kick, timeout, warn, purge",
    "Mod Tools": "Extra moderation and lockdown tools", "Tickets": "Support panel and ticket tools",
    "Fun": "Jokes, ratings and small fun commands", "Games": "Play games with friends", "Greet": "Welcome, leave and boost messages",
    "Recruiting": "Recruits, board and server tag", "Setup": "Server setup menus", "AI": "Chat and image AI",
    "Community": "Polls, suggestions and events", "Utility": "Handy tools", "Panels": "Roles, verify, rules and voice panels",
    "Economy": "Coins, shop and bank", "Quests": "Daily and weekly quests", "Triggers": "Type this, get that reply",
    "Tools": "Extra bot tools", "Music": "Play songs in voice", "Server Setup": "Levels, birthdays, stickies and stats",
    "Auto Roles": "Roles for new members", "Antinuke": "Raid and nuke protection", "DM": "Direct message tools",
    "Owner": "Bot owner commands", "Server Tools": "Server information and management",
}


def help_home_text(prefix: str) -> str:
    """Home page body: a quoted block, then the categories as `Name`  arrow  what it is."""
    mark = arrow()
    top = (f"> {mark} Prefix for this server: `{prefix}`\n> {mark} Type `{prefix}help` or `/help` any time\n"
           f"> {mark} Total commands: `{total_commands()}`")
    cats = "\n".join(f"> `{name}`" + (f" {mark} {CATEGORY_INFO[name]}" if name in CATEGORY_INFO else "")
                     for name in HELP_PAGES)
    return f"{top}\n\n{cats}\n\n-# Choose a category below to see its commands."


def help_home_embed(prefix: str) -> discord.Embed:
    """Main help page: intro, prefix, owner, total command count and the boxed category list."""
    description = f"## Hey, I'm {BOT_NAME}\n{help_home_text(prefix)}"
    embed = Card(description=description[:4096], color=EMBED_COLOR)
    if bot.user:
        embed.set_thumbnail(url=bot.user.display_avatar.url)
    return embed


CMD_HINTS = (  # word in a command name -> emoji_pack name (first free one wins)
    ("unlock", "unlock"), ("lock", "lock"), ("unmute", "speaker"), ("mute", "mute"), ("ban", "hammer"), ("kick", "boot"),
    ("warn", "warning"), ("purge", "trash"), ("clear", "trash"), ("delete", "trash"), ("ticket", "ticket"), ("help", "question"),
    ("ping", "ping"), ("info", "info"), ("invite", "arrow_blue"), ("role", "ribbon"), ("nick", "pencil"), ("rename", "pencil"),
    ("avatar", "image"), ("banner", "image"), ("user", "user"), ("member", "friends"), ("server", "home"), ("coin", "coin"),
    ("bal", "money"), ("bank", "bank"), ("shop", "cart"), ("buy", "cart"), ("daily", "sun"), ("play", "note"),
    ("music", "disc"), ("level", "chart"), ("rank", "trophy"), ("search", "search"), ("emoji", "sparkle"),
    ("time", "clock"), ("poll", "chart"), ("giveaway", "giveaway"), ("bot", "robot"), ("ai", "robot"),
)


def command_marks(names: list) -> list:
    """A different emoji for every command in the list."""
    pool = [k for k in PACK if not k.startswith(("vc_", "mod_")) and k not in ("confetti", "gift_red", "gift_gold", "giftbox", "dot")]
    used, marks = set(), []
    for name in names:
        words = re.split(r"[ \-_]", name.lower())
        wanted = [icon for word, icon in CMD_HINTS if any(w.startswith(word) for w in words)]
        key = next((k for k in wanted + pool if k in PACK and k not in used), None)
        used.add(key)
        marks.append(PACK.get(key) or arrow())  # the arrow only until the pack is uploaded
    return marks


def help_chunks(page: str, prefix: str) -> list:
    """The command lines of a category, split so that nothing is cut off by Discord's limit."""
    entries = HELP_PAGES[page][1]
    chunks, size = [[]], 0
    for mark, (name, usage, info) in zip(command_marks([x[0] for x in entries]), entries):
        line = (f"{mark} `` {f'{prefix}{name} {usage}'.strip()} `` {arrow()} "
                f"{info.replace('{prefix}', discord.utils.escape_markdown(prefix))}")
        if chunks[-1] and size + len(line) > 2800:
            chunks.append([])
            size = 0
        chunks[-1].append(line)
        size += len(line) + 1
    return ["\n".join(c) for c in chunks]


def help_embed(page: str, prefix: str, user, part: int = 0) -> discord.Embed:
    if page == ALL_PAGE:
        return help_home_embed(prefix)
    else:
        # double backticks keep a backtick prefix from breaking the formatting
        compact = page in EXTRA_PAGES  # long page of prefix-only commands
        chunks = help_chunks(page, prefix)
        description = chunks[part % len(chunks)]
        if len(chunks) > 1:
            description += f"\n-# Page {part % len(chunks) + 1} of {len(chunks)}"
        if compact:
            description += "\n\nThese are prefix commands (they do not work with /)."
        grouped = [name for name, _, _ in HELP_PAGES[page][1] if name in SLASH_GROUP_OF]
        if grouped:
            groups = ", ".join(sorted({f"`/{SLASH_GROUP_OF[name]}`" for name in grouped}))
            example = f"`/{SLASH_GROUP_OF[grouped[0]]} {grouped[0]}`"
            description += f"\n\nWith slash, some of these are inside {groups}, like {example}."
    if not description:
        description = "No commands in this category yet."
    title = page if page == ALL_PAGE else f"{page} Commands"
    embed = card(title=title, icon=f"help:{page}", description=description, color=EMBED_COLOR)
    if not embed.thumbnail.url:  # the theme may already show its animated icon
        embed.set_thumbnail(url=user.display_avatar.url)
    embed.set_footer(text=HELP_FOOTER)
    return embed


def current_prefix(guild) -> str:
    """This server's prefix as it is saved right now."""
    cfg = get_setting(guild.id, "prefix") if guild else None
    return cfg["value"] if cfg else "!"


def help_card_text(page: str, prefix: str, part: int = 0) -> str:
    """Plain text of one help page for the card."""
    if page == ALL_PAGE:
        return help_home_text(prefix)
    body = help_embed(page, prefix, _Anon, part).description or ""
    lines = body.split("\n")
    return "\n".join(lines[1:]).strip() if lines and lines[0].startswith("##") else body


class _Anon:  # stand-in user for help_embed (avatar is not needed in the card)
    class display_avatar:
        url = "https://cdn.discordapp.com/embed/avatars/0.png"


def help_search(query: str, prefix: str) -> str:
    q = query.lower().strip()
    hits, names = [], []
    for page, (_, entries) in HELP_PAGES.items():
        for name, usage, info in entries:
            if q in name.lower() or q in info.lower() or q in page.lower():
                names.append(name)
                hits.append(f"`{prefix}{name} {usage}`".replace(" `", "`") + f" {arrow()} {info.replace('{prefix}', prefix)} \u00B7 *{page}*")
    if not hits:
        return f"No command found for **{discord.utils.escape_markdown(query[:50])}**. Try another word."
    more = f"\n-# +{len(hits) - 20} more, try a longer word" if len(hits) > 20 else ""
    return "\n".join(f"{m} {h}" for m, h in zip(command_marks(names[:20]), hits)) + more


# ---------------- Help (Xyraa style: home page + numbered module pages) ----------------
SUPPORT_URL = os.getenv("SUPPORT_URL", "").strip()   # your support server invite, like https://discord.gg/xxxx
WEBSITE_URL = os.getenv("WEBSITE_URL", "").strip()   # your website / dashboard, optional
HELP_TAGLINE = "Your all-in-one bot for security, moderation, music, tickets and fun."

# (module name, emoji_pack key, fallback emoji, short line, [HELP_PAGES it shows])
HELP_MODULES = [
    ("Antinuke", "antinuke", "\U0001F6E1️", "Raid and nuke protection", ["Antinuke"]),
    ("Moderation", "moderation", "\U0001F528", "Ban, kick, mute, warn, purge and lockdown", ["Moderation", "Mod Tools"]),
    ("Automations", "automations", "⚡", "Triggers, quests and auto replies", ["Triggers", "Quests"]),
    ("Auto Roles", "autoroles", "\U0001F3AD", "Roles for new members and temp roles", ["Auto Roles"]),
    ("Fun", "fun", "\U0001F389", "Jokes, ratings and small fun commands", ["Fun"]),
    ("Games", "games", "\U0001F3AE", "Play games with friends", ["Games"]),
    ("General", "general", "\U0001F4CC", "Help, ping, info and handy tools", ["General", "Utility"]),
    ("Community", "community", "\U0001F381", "Polls, suggestions, events and giveaways", ["Community"]),
    ("Economy", "economy", "\U0001FA99", "Coins, shop, bank and work", ["Economy"]),
    ("Tickets", "tickets", "\U0001F3AB", "Support panel and ticket tools", ["Tickets"]),
    ("Music", "music", "\U0001F3B5", "Play songs in voice", ["Music"]),
    ("Panels & Voice", "panels", "\U0001F4CB", "Roles, verify, rules and voice panels", ["Panels"]),
    ("Greet", "welcomer", "\U0001F44B", "Welcome, leave, boost and DM messages", ["Greet", "DM"]),
    ("Recruiting", "recruiting", "\U0001F91D", "Recruits, board and server tag", ["Recruiting"]),
    ("Server Setup", "setup", "⚙️", "Setup menus, levels, birthdays and stats", ["Setup", "Server Setup", "Server Tools"]),
    ("AI & Tools", "ai", "\U0001F916", "Chat and image AI, extra tools", ["AI", "Tools"]),
    ("Owner", "owner", "\U0001F451", "Bot owner commands", ["Owner"]),
]
_SETUP_WORDS = ("setup", "set", "panel", "config", "add", "remove", "enable", "disable", "toggle", "create", "delete",
                "edit", "menu", "lock", "unlock", "hide", "unhide", "ban", "unban", "kick", "mute", "unmute", "warn",
                "purge", "clear", "reset", "off", "on", "mode", "role", "nick", "slowmode", "whitelist", "claim",
                "transfer", "blacklist", "unblacklist")
_INFO_WORDS = ("info", "list", "show", "check", "status", "stats", "top", "ping", "avatar", "icon", "logs", "log",
               "board", "balance", "profile", "snipe", "banner", "warnings", "queue", "nowplaying", "inventory", "help")


def help_modules() -> list:
    """The modules that really have commands right now (other files add commands later)."""
    out = []
    for name, key, fb, line, pages in HELP_MODULES:
        entries = [(p, x) for p in pages if p in HELP_PAGES for x in HELP_PAGES[p][1]]
        if entries:
            out.append({"name": name, "key": key, "fb": fb, "line": line, "entries": entries})
    known = {p for m in HELP_MODULES for p in m[4]}
    for page, (icon, items) in HELP_PAGES.items():  # a page nobody listed still shows up
        if page not in known and items:
            out.append({"name": page, "key": "general", "fb": icon, "line": CATEGORY_INFO.get(page, "More commands"),
                        "entries": [(page, x) for x in items]})
    return out


def mod_icon(mod: dict) -> str:
    return PACK.get("mod_" + mod["key"]) or ""  # never a default emoji: nothing until the bot emoji is uploaded


def mod_icon_url(mod: dict, fallback: str) -> str:
    found = re.search(r":(\d+)>", PACK.get("mod_" + mod["key"], ""))
    return f"https://cdn.discordapp.com/emojis/{found.group(1)}.png?size=128" if found else fallback


def mod_sections(mod: dict) -> list:
    """[(section title, [command names])]: Setup & controls, Info & checks, Commands."""
    groups = {"Setup & controls": [], "Info & checks": [], "Commands": []}
    for _, (name, _usage, _info) in mod["entries"]:
        words = re.split(r"[ \-_]", name.lower())
        if any(w in _INFO_WORDS for w in words):
            groups["Info & checks"].append(name)
        elif any(w in _SETUP_WORDS or w.endswith("set") or w.endswith("setup") or w.endswith("panel") for w in words):
            groups["Setup & controls"].append(name)
        else:
            groups["Commands"].append(name)
    seen, out = set(), []
    for title, names in groups.items():
        names = [n for n in names if not (n in seen or seen.add(n))]
        if names:
            out.append((title, names))
    return out


def mod_text(mod: dict, prefix: str, mods: list, bot_user) -> str:
    total = len({x[0] for _, x in mod["entries"]})
    lines = [f"{mod['line']}.", f"**{total}** commands · prefix `{prefix}`"]
    links = help_links(bot_user)
    if links:
        lines.append(links)
    for title, names in mod_sections(mod):
        lines.append(f"\n**{title}**\n" + " ".join(f"`{n}`" for n in names))
    lines.append(f"\n-# Use `{prefix}help <command>` to search · all commands also work with /")
    return "\n".join(lines)[:3600]


def help_invite_url() -> str:
    if not bot.user:
        return ""
    return discord.utils.oauth_url(bot.user.id, permissions=discord.Permissions(administrator=True),
                                   scopes=("bot", "applications.commands"))


def help_links(bot_user=None) -> str:
    parts = []
    if help_invite_url():
        parts.append(f"[Invite Me]({help_invite_url()})")
    if SUPPORT_URL:
        parts.append(f"[Support Server]({SUPPORT_URL})")
    if WEBSITE_URL:
        parts.append(f"[Website]({WEBSITE_URL})")
    return " | ".join(parts)


def help_home(prefix: str, mods: list, requester) -> str:
    lines = [HELP_TAGLINE, "", f"My Prefix is `{prefix}`", f"Total Commands: `{total_commands()}`", "",
             "**Choose a Specific Module of your Desire**"]
    lines += [f"{mod_icon(m)} **{m['name']}**".strip() for m in mods]
    links = help_links()
    if links:
        lines += ["", "**Links**", links]
    return "\n".join(lines).strip()[:3900]


def help_command_list(prefix: str, mods: list, requester) -> str:
    budget = max(60, 3300 // max(1, len(mods)) - 30)
    lines = []
    for m in mods:
        names, text = [], ""
        for _, x in m["entries"]:
            chip = f"`{x[0]}` "
            if len(text) + len(chip) > budget:
                break
            text += chip
            names.append(x[0])
        more = len(m["entries"]) - len(names)
        lines.append(f"{mod_icon(m)} **{m['name']}**\n{text.strip()}" + (f" *+{more} more*" if more else ""))
    return "\n\n".join(lines)[:3900]


HELP_COLORS = (0x5865F2, 0x8B5CF6, 0xEC4899, 0xF59E0B, 0x10B981, 0x06B6D4, 0xEF4444, 0x3B82F6, 0xA855F7, 0x14B8A6)


def help_page_embed(user, prefix: str, mods: list, mode: str, idx: int = 0, search: Optional[str] = None) -> discord.Embed:
    """One help page as an embed: home, a module, the commands list or a search."""
    name = f"{BOT_NAME}\u2122"
    bot_avatar = bot.user.display_avatar.url if bot.user else user.display_avatar.url
    author, color, thumb, footer = None, HELP_COLORS[0], bot_avatar, f"Requested by {user.display_name}"
    if mode == "module":
        m = mods[idx]
        author, color = f"{name} \u2022 {m['name']}", HELP_COLORS[idx % len(HELP_COLORS)]
        body = f"## {mod_icon(m)} {m['name']}".replace("##  ", "## ") + "\n" + mod_text(m, prefix, mods, bot.user)
        thumb = mod_icon_url(m, bot_avatar)
        footer += f"  |  Module {idx + 1} / {len(mods)}"
    elif mode == "list":
        author, body = f"{name} \u2022 Commands List", "## Commands List\n" + help_command_list(prefix, mods, user)
    elif mode == "search":
        author = f"{name} \u2022 Search"
        body = f"## Search: {discord.utils.escape_markdown((search or '')[:40])}\n" + help_search(search or "", prefix)
    else:
        body = f"## Hey, I'm {name}\n" + help_home(prefix, mods, user)
    em = discord.Embed(description=body[:4000], color=color)
    if author:
        em.set_author(name=author, icon_url=bot_avatar)
    em.set_thumbnail(url=thumb)
    em.set_footer(text=footer, icon_url=user.display_avatar.url)
    return em


class HelpPanelView(discord.ui.View):
    """The private panel that opens when someone picks a module. Only that person sees it."""

    def __init__(self, owner, prefix: str, mods: list, mode: str = "module", idx: int = 0, search: Optional[str] = None):
        super().__init__(timeout=600)
        self.owner, self.prefix, self.mods, self.mode, self.idx, self.search = owner, prefix, mods, mode, idx, search
        self.build()

    def embed(self) -> discord.Embed:
        return help_page_embed(self.owner, self.prefix, self.mods, self.mode, self.idx, self.search)

    def build(self):
        self.clear_items()
        n = len(self.mods)
        at_first, at_last = self.idx <= 0, self.idx >= n - 1

        def add(label, name, callback, disabled=False, style=discord.ButtonStyle.secondary):
            button = discord.ui.Button(label=label, emoji=ui_icon(name), style=style, disabled=disabled)
            button.callback = callback
            self.add_item(button)

        if self.mode == "module":
            add("First", "first", lambda i: self.go(i, 0), at_first)
            add("Back", "back", lambda i: self.go(i, self.idx - 1), at_first)
            add("Close", "close", self.on_close, style=discord.ButtonStyle.danger)
            add("Next", "next", lambda i: self.go(i, self.idx + 1), at_last)
            add("Last", "last", lambda i: self.go(i, n - 1), at_last)
        else:
            add("Close", "close", self.on_close, style=discord.ButtonStyle.danger)

    async def go(self, interaction: discord.Interaction, idx: int):
        self.idx = max(0, min(len(self.mods) - 1, idx))
        self.build()
        await interaction.response.edit_message(embed=self.embed(), view=self)

    async def on_close(self, interaction: discord.Interaction):
        await interaction.response.defer()
        try:
            await interaction.delete_original_response()
        except discord.HTTPException:
            await interaction.edit_original_response(content="Closed.", embed=None, view=None)
        self.stop()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.owner.id

    async def on_error(self, interaction: discord.Interaction, error: Exception, item):
        print(f"Help panel error: {error!r}")
        await say(interaction, "Something went wrong. Run help again.")


class HelpView(discord.ui.View):
    """The help message: a module menu and a row of buttons. Picking a module opens a private panel."""

    def __init__(self, user, prefix: str, page: str = ALL_PAGE, search: Optional[str] = None):
        super().__init__(timeout=900)
        self.user, self.prefix, self.mods = user, prefix, help_modules()
        self.mode, self.idx, self.search = "home", 0, search
        if search is not None:
            self.mode = "search"
        else:
            for i, m in enumerate(self.mods):
                if m["name"].lower() == page.lower() or any(p == page for p, _ in m["entries"]):
                    self.mode, self.idx = "module", i
                    break
        self.build()

    def embed(self) -> discord.Embed:
        return help_page_embed(self.user, self.prefix, self.mods, self.mode, self.idx, self.search)

    def select_options(self) -> list:
        options = []
        for i, m in enumerate(self.mods[:25]):
            mark = PACK.get("mod_" + m["key"])
            emoji = discord.PartialEmoji.from_str(mark) if mark else None
            options.append(discord.SelectOption(label=m["name"], value=str(i), description=m["line"][:100], emoji=emoji))
        return options

    def build(self):
        self.clear_items()
        pick = discord.ui.Select(placeholder="Choose a module", options=self.select_options(), row=0)
        pick.callback = self.on_pick
        self.add_item(pick)

        def add(label, name, callback, row=1):
            button = discord.ui.Button(label=label, emoji=ui_icon(name), style=discord.ButtonStyle.secondary, row=row)
            button.callback = callback
            self.add_item(button)

        add("Home", "home", self.on_home)
        add("Commands List", "list", self.on_list)
        invite = help_invite_url()
        link = discord.ui.Button(label="Invite", emoji=ui_icon("invite"), url=invite, row=1) if invite else None
        if link:
            self.add_item(link)
        if SUPPORT_URL:
            self.add_item(discord.ui.Button(label="Support", emoji=ui_icon("support"), url=SUPPORT_URL, row=1))
        add("Search", "search", self.on_search)

    async def private(self, interaction: discord.Interaction, panel: HelpPanelView):
        await interaction.response.send_message(embed=panel.embed(), view=panel, ephemeral=True, allowed_mentions=NO_PINGS)

    async def on_pick(self, interaction: discord.Interaction):
        idx = int(interaction.data["values"][0])
        await self.private(interaction, HelpPanelView(interaction.user, self.prefix, self.mods, "module", idx))
        try:  # draw the menu again so the same module can be picked twice
            self.build()
            await interaction.message.edit(view=self)
        except discord.HTTPException:
            pass

    async def on_home(self, interaction: discord.Interaction):
        self.mode = "home"
        if interaction.user.id == self.user.id:
            self.build()
            return await interaction.response.edit_message(embed=self.embed(), view=self)
        await self.private(interaction, HelpPanelView(interaction.user, self.prefix, self.mods, "home"))

    async def on_list(self, interaction: discord.Interaction):
        await self.private(interaction, HelpPanelView(interaction.user, self.prefix, self.mods, "list"))

    async def on_search(self, interaction: discord.Interaction):
        async def submit(i, values):
            await self.private(i, HelpPanelView(i.user, self.prefix, self.mods, "search", search=values["q"].strip()))
        await interaction.response.send_modal(FormModal("Search Commands", [("q", "Command or word", {"max_length": 40, "placeholder": "embed, ban, level..."})], submit))

    async def on_timeout(self) -> None:
        for item in self.children:
            if not getattr(item, "url", None):
                item.disabled = True

    async def on_error(self, interaction: discord.Interaction, error: Exception, item):
        print(f"Help error: {error!r}")
        await say(interaction, "Something went wrong. Run help again.")


@bot.hybrid_command(name="help", description="Show all commands and how to use them")
@app_commands.describe(query="A category or command, like embed or level")
async def help_command(ctx: commands.Context, *, query: Optional[str] = None):
    p = current_prefix(ctx.guild)
    page, search = ALL_PAGE, None
    if query:
        low = query.lower().strip().lstrip(p)
        page = next((n for n in [*HELP_PAGES, *(m[0] for m in HELP_MODULES)] if n.lower() == low), ALL_PAGE)
        search = None if page != ALL_PAGE else low
    view = HelpView(ctx.author, p, page, search)
    await ctx.send(embed=view.embed(), view=view, allowed_mentions=NO_PINGS)


@help_command.autocomplete("query")
async def help_autocomplete(interaction: discord.Interaction, current: str):
    names = [m[0] for m in HELP_MODULES]
    for _page, (_icon, entries) in HELP_PAGES.items():
        names += [x[0] for x in entries]
    seen, out = set(), []
    for n in names:
        if current.lower() in n.lower() and n.lower() not in seen:
            seen.add(n.lower())
            out.append(app_commands.Choice(name=n[:100], value=n[:100]))
    return out[:25]


# ============================================================
#      Every plain embed becomes a colorless card (like the welcome message)
# ============================================================
def embed_to_container(em: discord.Embed) -> discord.ui.Container:
    """Turns an embed into a card: title (with picture), divider, text, fields, footer. No color line."""
    accent = getattr(em, "accent", None)
    container = discord.ui.Container(accent_colour=discord.Colour(accent)) if accent not in (None, NO_LINE) \
        else discord.ui.Container()
    lines = ic(em.description or "").split("\n")
    head = None
    if lines and lines[0].startswith("## "):
        head, body = lines[0], "\n".join(lines[1:]).strip()
    else:
        head, body = (f"## {ic(em.title)}" if em.title else None), "\n".join(lines).strip()
    thumb = em.thumbnail.url if em.thumbnail else None
    if thumb and str(thumb).startswith("attachment://"):
        thumb = None
    if head:
        container.add_item(discord.ui.Section(fit(head, 300), accessory=discord.ui.Thumbnail(thumb)) if thumb
                           else discord.ui.TextDisplay(fit(head, 300)))
    fields = "\n".join(f"**{ic(f.name)}**\n{ic(f.value)}" for f in em.fields)
    text = fit("\n\n".join(part for part in (body, fields) if part), 3300)
    if text:
        if head:
            container.add_item(discord.ui.Separator())
        container.add_item(discord.ui.TextDisplay(text))
    image = em.image.url if em.image else None
    if image and not str(image).startswith("attachment://"):
        container.add_item(image_gallery(image))
    if em.footer and em.footer.text:
        container.add_item(discord.ui.Separator())
        container.add_item(discord.ui.TextDisplay(fit(f"-# {ic(em.footer.text)}", 300)))
    if not container.children:
        container.add_item(discord.ui.TextDisplay("\u200b"))
    return container


def _flat(embeds) -> list:
    return [x for x in (embeds or []) if isinstance(x, discord.Embed)]


CARD_INNER: dict = {}  # message id -> the ordinary view whose buttons live in that card message


def remember_card(message_id, inner) -> None:
    if message_id:
        CARD_INNER[message_id] = inner
        while len(CARD_INNER) > 2000:
            CARD_INNER.pop(next(iter(CARD_INNER)))


class CardLayout(discord.ui.LayoutView):
    """A card message that carries the buttons and menus of an ordinary view. Clicks go to that view."""

    def __init__(self, inner: discord.ui.View):
        super().__init__(timeout=inner.timeout)
        self.inner = inner

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.message:
            remember_card(interaction.message.id, self.inner)
        return await self.inner.interaction_check(interaction)

    async def on_timeout(self) -> None:
        await self.inner.on_timeout()

    async def on_error(self, interaction, error, item) -> None:
        await self.inner.on_error(interaction, error, item)


def _view_rows(view: discord.ui.View) -> list:
    rows = {}
    for number, item in enumerate(view.children):
        row = getattr(item, "_rendered_row", None)
        rows.setdefault(row if row is not None else (item.row if item.row is not None else 99 + number // 5), []).append(item)
    out = []
    for key in sorted(rows):
        group = []
        for item in rows[key]:
            wide = isinstance(item, discord.ui.Select)
            if wide or len(group) == 5:
                if group:
                    out.append(group)
                group = []
            group.append(item)
            if wide:
                out.append(group)
                group = []
        if group:
            out.append(group)
    return out


def containers_from_message(message) -> list:
    """Rebuilds the cards of a card message (text, pictures, dividers) without its buttons and menus."""
    T = discord.ComponentType

    def copy(child, into) -> None:
        kind = child.type
        if kind == T.text_display:
            into.add_item(discord.ui.TextDisplay(child.content))
        elif kind == T.separator:
            into.add_item(discord.ui.Separator(visible=child.visible, spacing=child.spacing))
        elif kind == T.media_gallery and child.items:
            into.add_item(image_gallery(child.items[0].media.url))
        elif kind == T.section:
            texts = [x.content for x in (getattr(child, "children", None) or getattr(child, "components", []))]
            accessory, new = child.accessory, None
            if accessory is not None and accessory.type == T.thumbnail:
                new = discord.ui.Thumbnail(accessory.media.url)
            elif accessory is not None and getattr(accessory, "url", None):
                new = discord.ui.Button(label=accessory.label, url=accessory.url, emoji=accessory.emoji)
            into.add_item(discord.ui.Section(*texts, accessory=new) if new is not None else discord.ui.TextDisplay("\n".join(texts)))

    out = []
    for part in message.components:
        if part.type == T.container:
            container = discord.ui.Container()
            for child in part.children:
                copy(child, container)
            out.append(container)
        elif part.type in (T.text_display, T.section, T.separator, T.media_gallery):
            holder = discord.ui.Container()
            copy(part, holder)
            out.extend(holder.children)
    return out


def build_card(content, embeds, view, base=None) -> discord.ui.LayoutView:
    """One message made of cards. Buttons and menus of a normal view go inside the last card."""
    inner = view if isinstance(view, discord.ui.View) else None
    if inner is not None and not embeds and not base:
        embeds = getattr(inner, "_card_embeds", [])
    containers = list(base) if (base and not embeds) else [embed_to_container(em) for em in embeds[:5]]
    if content:
        text = discord.ui.TextDisplay(str(content)[:3800])
        if not containers:
            holder = discord.ui.Container()
            holder.add_item(text)
            containers.append(holder)
        else:
            containers.insert(0, discord.ui.Container())
            containers[0].add_item(text)
    layout = CardLayout(inner) if inner is not None else discord.ui.LayoutView(timeout=None)
    if inner is not None:
        if not containers:
            containers.append(discord.ui.Container())
        last = next((c for c in reversed(containers) if isinstance(c, discord.ui.Container)), None)
        if last is None:
            last = discord.ui.Container()
            containers.append(last)
        if len(last.children):
            last.add_item(discord.ui.Separator())
        for group in _view_rows(inner):
            last.add_item(discord.ui.ActionRow(*group))
        inner._card_active, inner._card_embeds = True, list(embeds)
    for container in containers:
        layout.add_item(container)
    return layout


INVOKER = contextvars.ContextVar("invoker", default=None)  # (avatar url, channel id) of whoever ran the command
CARD_OWNER: dict = {}  # message id -> avatar url of whoever ran the command that made that card


@bot.before_invoke
async def remember_invoker(ctx: commands.Context):
    INVOKER.set((ctx.author.display_avatar.url, ctx.channel.id if ctx.channel else None))


def _invoker_art(target) -> Optional[str]:
    """Avatar of the command user, for replies to that command (and cards in the same channel)."""
    info = INVOKER.get()
    if not info:
        return None
    url, channel_id = info
    if isinstance(target, (commands.Context, discord.InteractionResponse, discord.Webhook)):
        return url
    return url if getattr(target, "id", None) == channel_id else None


def _give_thumbnail(kw: dict, url: Optional[str]) -> None:
    """Cards that have no thumbnail get the command user's avatar. Cards that set their own keep it."""
    if not url:
        return
    for em in _flat(kw.get("embeds") or [kw.get("embed")]):
        if not (em.thumbnail and em.thumbnail.url):
            em.set_thumbnail(url=url)


def style_mode() -> str:
    """The look of the whole bot, set by /style (main owner): "card" (default: cards, no color)
    or "embed" (ordinary embeds with a color line)."""
    return "embed"  # the whole bot uses colored embeds (the /style command was removed); the welcome message keeps its card / embed choice


def _color_embeds(kw: dict) -> None:
    """Embed style: an embed without a visible color gets the bot color."""
    for em in _flat(kw.get("embeds") or [kw.get("embed")]):
        if em.color is None or em.color.value == NO_LINE:
            em.color = EMBED_STYLE_COLOR


def _as_cards(content, kw: dict, force: bool = False, base=None):
    """kwargs for a card message, or None when the message must stay as it is."""
    if style_mode() == "embed" and not force:
        return None  # /style embed: everything stays an ordinary embed
    embeds = _flat(kw.get("embeds") or ([kw["embed"]] if kw.get("embed") else []))
    view = kw.get("view")
    if isinstance(view, discord.ui.LayoutView) or kw.get("file") or kw.get("files") or kw.get("poll") or kw.get("stickers") \
            or kw.get("attachments"):
        return None
    wants = bool(embeds) or (force and (content or isinstance(view, discord.ui.View)))
    if isinstance(view, discord.ui.View) and not embeds and not force and not getattr(view, "_card_active", False):
        wants = False  # plain text with buttons stays as it is
    if not wants:
        return None
    new = {k: v for k, v in kw.items() if k not in ("embed", "embeds", "content", "view")}
    try:
        new["view"] = build_card(content, embeds, view if isinstance(view, discord.ui.View) else None, base)
    except Exception as error:  # never break a reply because of the card look
        print(f"Card conversion skipped: {error!r}")
        return None
    return new


def _card_send(original):
    async def wrapped(self, *args, **kw):
        if len(args) <= 1:
            art = _invoker_art(self)
            _give_thumbnail(kw, art)
            if style_mode() == "embed":
                _color_embeds(kw)
            new = _as_cards(args[0] if args else kw.get("content"), kw)
            if new is not None:
                try:
                    sent = await original(self, **new)
                    if isinstance(kw.get("view"), discord.ui.View):
                        remember_card(getattr(sent, "id", None), kw["view"])
                    if art and getattr(sent, "id", None):
                        CARD_OWNER[sent.id] = art
                        while len(CARD_OWNER) > 2000:
                            CARD_OWNER.pop(next(iter(CARD_OWNER)))
                    return sent
                except Exception as error:
                    if isinstance(error, asyncio.CancelledError):
                        raise
                    print(f"Card send fell back to a normal embed: {error!r}")
                    view = kw.get("view")
                    if isinstance(view, discord.ui.View):  # give the buttons back to their own view
                        for item in view.children:
                            item._view = view
                        view._card_active = False
        return await original(self, *args, **kw)
    return wrapped


def _target_id(target):
    """The id of the message that an edit call will change."""
    if isinstance(target, discord.InteractionResponse):
        target = target._parent.message
    elif isinstance(target, discord.Interaction):
        target = target.message
    return getattr(target, "id", None)


def _card_edit(original, is_card):
    async def wrapped(self, *args, **kw):
        if not args:
            if style_mode() == "embed":
                _color_embeds(kw)
            view = kw.get("view")
            card_view = isinstance(view, discord.ui.View) and getattr(view, "_card_active", False)
            known = CARD_INNER.get(_target_id(self))
            _give_thumbnail(kw, CARD_OWNER.get(_target_id(self)))  # menus keep the command user's avatar
            if card_view or known is not None or is_card(self):
                if "view" not in kw and known is not None:
                    kw["view"] = known  # the edit did not mention the buttons: keep them
                base = None
                if isinstance(kw.get("view"), discord.ui.View) and not _flat(kw.get("embeds") or [kw.get("embed")]):
                    try:  # only the buttons change: keep the card text that is already on the message
                        target = self._parent.message if isinstance(self, discord.InteractionResponse) else (
                            self.message if isinstance(self, discord.Interaction) else self)
                        if _v2_message(target):
                            base = containers_from_message(target) or None
                    except Exception as error:
                        print(f"Could not keep the card text: {error!r}")
                new = _as_cards(kw.get("content"), kw, force=True, base=base)
                if new is not None:
                    try:
                        return await original(self, **new)
                    except Exception as error:
                        if isinstance(error, asyncio.CancelledError):
                            raise
                        print(f"Card edit fell back: {error!r}")
        return await original(self, *args, **kw)
    return wrapped


def _v2_message(message) -> bool:
    return bool(getattr(getattr(message, "flags", None), "components_v2", False))


for _owner, _name in ((discord.abc.Messageable, "send"), (commands.Context, "send"),
                      (discord.InteractionResponse, "send_message"), (discord.Webhook, "send")):
    setattr(_owner, _name, _card_send(getattr(_owner, _name)))
for _owner in (discord.Message, discord.WebhookMessage, discord.InteractionMessage):
    setattr(_owner, "edit", _card_edit(_owner.edit, _v2_message))
discord.InteractionResponse.edit_message = _card_edit(
    discord.InteractionResponse.edit_message, lambda response: _v2_message(response._parent.message))
discord.Interaction.edit_original_response = _card_edit(discord.Interaction.edit_original_response, lambda interaction: False)


# ============================================================
#      Steal emojis and stickers, and load server templates
# ============================================================
STEAL_EMOJI_RE = re.compile(r"<(a?):(\w{2,32}):(\d{15,25}):?>")
STEAL_LIMIT = 30


def collect_emojis(text: str) -> list:
    seen, found = set(), []
    for animated, name, emoji_id in STEAL_EMOJI_RE.findall(text or ""):
        if emoji_id not in seen:
            seen.add(emoji_id)
            fmt = "gif" if animated else "png"
            found.append({"name": name, "fmt": fmt,
                          "url": f"https://cdn.discordapp.com/emojis/{emoji_id}.{fmt}?size=128"})
    return found


def collect_stickers(message: discord.Message) -> list:
    return [{"name": x.name, "fmt": x.format.name,
             "url": f"https://media.discordapp.net/stickers/{x.id}.gif" if x.format.name == "gif" else x.url}
            for x in message.stickers]


async def fetch_bytes(url: str) -> bytes:
    async with aiohttp.ClientSession() as session:
        async with session.get(url) as response:
            if response.status != 200:
                raise discord.HTTPException(response, f"download failed ({response.status})")
            return await response.read()


def fit_image(data: bytes, side: int, limit: int) -> tuple:
    """Make a picture or animation fit Discord's size limits. Returns (bytes, "png" or "gif").
    Without Pillow the original file is returned."""
    try:
        from PIL import Image, ImageSequence
    except ImportError:
        return data, "gif" if data[:4] == b"GIF8" else "png"
    picture = Image.open(io.BytesIO(data))
    animated = getattr(picture, "is_animated", False)
    original = "gif" if picture.format == "GIF" else "png"
    # a file that already fits is uploaded untouched (emojis cannot be APNG, so those are converted)
    if len(data) <= limit and max(picture.size) <= side and not (animated and original == "png" and side == 128):
        return data, original

    def square(frame, size):
        frame = frame.convert("RGBA")
        scale = size / max(frame.size)
        frame = frame.resize((max(1, round(frame.width * scale)), max(1, round(frame.height * scale))), Image.LANCZOS)
        canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        canvas.paste(frame, ((size - frame.width) // 2, (size - frame.height) // 2))
        return canvas

    if not animated:
        for size in (side, side * 3 // 4, side // 2):
            out = io.BytesIO()
            square(picture, size).save(out, "PNG", optimize=True)
            if out.tell() <= limit:
                break
        return out.getvalue(), "png"

    frames, times = [], []
    for frame in ImageSequence.Iterator(picture):
        frames.append(frame.convert("RGBA"))
        times.append(frame.info.get("duration") or 100)
    for size, step in ((side, 1), (side, 2), (side * 3 // 4, 2), (side * 3 // 4, 3), (side // 2, 3), (side // 2, 4)):
        small = [square(f, size) for f in frames[::step]]
        lengths = [sum(times[i:i + step]) for i in range(0, len(times), step)]
        speed = min(1.0, 4900 / sum(lengths))  # animated stickers may last 5 seconds at most
        out = io.BytesIO()
        small[0].save(out, "GIF", save_all=True, append_images=small[1:], loop=0, disposal=2,
                      duration=[max(20, int(t * speed)) for t in lengths])
        if out.tell() <= limit:
            break
    return out.getvalue(), "gif"


async def steal_items(guild: discord.Guild, user, items: list, kind: str) -> str:
    """Adds the items to the server as emojis or stickers. Returns the report text."""
    done, failed = [], []
    for item in items[:STEAL_LIMIT]:
        name = re.sub(r"\W", "_", item["name"])[:30]
        name = name if len(name) >= 2 else name + "_x"
        try:
            if kind == "emoji":
                if item["fmt"] not in ("png", "apng", "gif"):
                    failed.append(f"`{name}`: {item['fmt']} cannot be an emoji")
                    continue
                data, _ = await asyncio.to_thread(fit_image, await fetch_bytes(item["url"]), 128, 256 * 1024)
                made = await guild.create_custom_emoji(name=name, image=data, reason=f"Stolen by {user}")
                done.append(str(made))
            else:
                if item["fmt"] not in ("png", "apng", "gif"):
                    failed.append(f"`{name}`: {item['fmt']} cannot be a sticker")
                    continue
                data, ext = await asyncio.to_thread(fit_image, await fetch_bytes(item["url"]), 320, 512 * 1024)
                made = await guild.create_sticker(name=name, description=name, emoji="\U0001F642",
                                                  file=discord.File(io.BytesIO(data), filename=f"sticker.{ext}"),
                                                  reason=f"Stolen by {user}")
                done.append(f"`{made.name}`")
        except (discord.HTTPException, aiohttp.ClientError, OSError, ValueError) as error:
            failed.append(f"`{name}`: {str(getattr(error, 'text', error))[:90]}")
        await asyncio.sleep(0.5)
    lines = []
    if done:
        lines.append(f"**Added {len(done)} {kind}{'s' if len(done) != 1 else ''}:** " + " ".join(done))
    if failed:
        lines.append("**Could not add:**\n" + "\n".join(failed[:10]))
    return "\n\n".join(lines) or "Nothing was added."


def steal_ready(guild: discord.Guild, member) -> Optional[str]:
    if not member.guild_permissions.manage_expressions:
        return "You need the Manage Expressions permission to do this."
    if not guild.me.guild_permissions.manage_expressions:
        return "I need the Manage Expressions permission."
    return None


class StealView(discord.ui.LayoutView):
    """Menu inside a colorless card: choose what to steal."""

    def __init__(self, user, items: list):
        super().__init__(timeout=300)
        self.user, self.items = user, items
        emojis = sum(1 for x in items if x["url"].startswith("https://cdn.discordapp.com/emojis"))
        text = (f"## {e('gears', chr(0x1F9E9))} Steal\n"
                f"Found **{emojis}** emoji(s) and **{len(items) - emojis}** sticker(s).\n"
                "Choose what to add to this server.")
        container = discord.ui.Container()
        preview = next((x["url"] for x in items if x["fmt"] != "lottie"), None)
        container.add_item(discord.ui.Section(text, accessory=discord.ui.Thumbnail(preview)) if preview
                           else discord.ui.TextDisplay(text))
        container.add_item(discord.ui.Separator())
        specs = (("Steal all as emojis", "emoji", None), ("Steal as emoji (first 1)", "emoji", 1),
                 ("Steal as sticker (first 1)", "sticker", 1), ("Steal all as stickers", "sticker", None))
        rows = [discord.ui.ActionRow(), discord.ui.ActionRow()]
        for index, (label, kind, limit) in enumerate(specs):
            button = discord.ui.Button(label=label, style=discord.ButtonStyle.secondary)
            button.callback = self.make_callback(kind, limit)
            rows[index // 2].add_item(button)
        for row in rows:
            container.add_item(row)
        self.add_item(container)

    def make_callback(self, kind: str, limit: Optional[int]):
        async def callback(interaction: discord.Interaction):
            problem = steal_ready(interaction.guild, interaction.user)
            if problem:
                return await say(interaction, problem)
            await interaction.response.defer()
            report = await steal_items(interaction.guild, interaction.user, self.items[:limit] if limit else self.items, kind)
            await interaction.followup.send(embed=simple_card("Steal", report[:3800], "Tick"), allowed_mentions=NO_PINGS)
        return callback

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.user.id:
            return True
        await interaction.response.send_message(st("Only the person who used steal can press these."), ephemeral=True)
        return False


@bot.command(name="steal")
@commands.guild_only()
async def steal_command(ctx: commands.Context, *, text: str = ""):
    """Reply to a message with an emoji or sticker and send !steal."""
    problem = steal_ready(ctx.guild, ctx.author)
    if problem:
        return await tell(ctx, problem)
    items = collect_emojis(text)
    ref = ctx.message.reference
    if ref:
        message = ref.resolved if isinstance(ref.resolved, discord.Message) else None
        if message is None:
            try:
                message = await ctx.channel.fetch_message(ref.message_id)
            except discord.HTTPException:
                message = None
        if message:
            items = collect_emojis(message.content) + collect_stickers(message) + items
    if not items:
        return await tell(ctx, f"Reply to a message that has an emoji or sticker, then send `{ctx.clean_prefix}steal`.")
    await ctx.send(view=StealView(ctx.author, items[:STEAL_LIMIT]), allowed_mentions=NO_PINGS)


@bot.hybrid_group(name="emoji", description="Emoji tools", invoke_without_command=True)
@commands.guild_only()
async def emoji_group(ctx: commands.Context):
    await tell(ctx, f"Use `/emoji steal` with the emojis you want to copy, or reply to a message with `{ctx.clean_prefix}steal`.")


@emoji_group.command(name="steal", description="Copy emojis from other servers into this one")
@app_commands.describe(emojis="Put in as many emojis as you like")
@commands.guild_only()
async def emoji_steal(ctx: commands.Context, *, emojis: str):
    problem = steal_ready(ctx.guild, ctx.author)
    if problem:
        return await tell(ctx, problem)
    items = collect_emojis(emojis)
    if not items:
        return await tell(ctx, "I did not find any custom emoji. Pick them from the emoji list so they look like :name:.")
    await ctx.defer()
    report = await steal_items(ctx.guild, ctx.author, items, "emoji")
    await ctx.send(embed=simple_card("Steal", report[:3800], "Tick"), allowed_mentions=NO_PINGS)


TEMPLATE_OPTIONS = (  # key, menu label, menu description
    ("create_roles", "Create roles", "Add every role from the template"),
    ("delete_roles", "Delete roles", "Delete the current roles first (not bot roles or roles above mine)"),
    ("create_channels", "Create channels", "Add the template's categories and channels"),
    ("delete_channels", "Delete channels", "Delete every current channel first (except this one)"),
    ("copy_rules", "Copy rules", "Rules channel plus the verification and content filter settings"),
)


def template_everyone(src):
    """The @everyone role of a template's source server, or None."""
    role = getattr(src, "default_role", None)
    if role is not None:
        return role
    roles = list(src.roles)
    for candidate in roles:
        if candidate.id == 0 or candidate.name == "@everyone":
            return candidate
    return min(roles, key=lambda r: r.position) if roles else None


async def apply_template(guild: discord.Guild, template: discord.Template, options=None, keep_channel_id: Optional[int] = None) -> dict:
    """Runs the chosen steps in this order: delete roles, delete channels, create roles, create channels, copy rules."""
    options = set(options or ("create_roles", "create_channels"))
    src = template.source_guild
    stats = {"roles": 0, "categories": 0, "channels": 0, "deleted_roles": 0, "deleted_channels": 0,
             "kept": 0, "errors": 0, "notes": []}

    if "delete_roles" in options:
        for role in sorted(guild.roles, key=lambda r: r.position, reverse=True):
            if role.is_default() or role.managed or role >= guild.me.top_role:
                continue
            try:
                await role.delete(reason="Template load")
                stats["deleted_roles"] += 1
            except discord.HTTPException:
                stats["errors"] += 1
            await asyncio.sleep(0.6)

    if "delete_channels" in options:
        protected = {keep_channel_id}
        if "COMMUNITY" in guild.features:  # Discord does not allow deleting these two in a Community server
            protected |= {c.id for c in (guild.rules_channel, guild.public_updates_channel) if c}
        for channel in sorted(guild.channels, key=lambda c: isinstance(c, discord.CategoryChannel)):  # categories last
            if channel.id in protected:
                stats["kept"] += 1
                continue
            try:
                await channel.delete(reason="Template load")
                stats["deleted_channels"] += 1
            except discord.HTTPException:
                stats["errors"] += 1
            await asyncio.sleep(0.6)

    everyone = template_everyone(src)  # a template's roles have placeholder ids, so src.default_role can be None
    role_map = {everyone.id: guild.default_role} if everyone is not None else {}
    source_roles = sorted((r for r in src.roles if everyone is None or r.id != everyone.id), key=lambda r: r.position)
    if "create_roles" in options:
        for role in source_roles:
            try:
                try:
                    new = await guild.create_role(name=role.name[:100], permissions=role.permissions, colour=role.colour,
                                                  hoist=role.hoist, mentionable=role.mentionable, reason="Template load")
                except discord.Forbidden:  # permissions I do not have: make the role without them
                    new = await guild.create_role(name=role.name[:100], colour=role.colour, hoist=role.hoist, reason="Template load")
                role_map[role.id] = new
                stats["roles"] += 1
            except discord.HTTPException:
                stats["errors"] += 1
            await asyncio.sleep(0.6)
    else:  # channel permissions still need roles: use the ones here that have the same name
        by_name = {r.name.lower(): r for r in guild.roles}
        for role in source_roles:
            if role.name.lower() in by_name:
                role_map[role.id] = by_name[role.name.lower()]

    def overwrites_of(channel) -> dict:
        found = {}
        try:
            for target, overwrite in channel.overwrites.items():
                new = role_map.get(getattr(target, "id", None))
                if new is not None:
                    found[new] = overwrite
        except Exception:
            pass
        return found

    categories, made = {}, {}
    if "create_channels" in options:
        for category in sorted(src.categories, key=lambda c: c.position):
            try:
                categories[category.id] = await guild.create_category(category.name[:100], overwrites=overwrites_of(category),
                                                                      reason="Template load")
                stats["categories"] += 1
            except discord.HTTPException:
                stats["errors"] += 1
            await asyncio.sleep(0.6)
        for channel in sorted(list(src.text_channels) + list(src.voice_channels), key=lambda c: c.position):
            parent = categories.get(getattr(channel, "category_id", None))
            try:
                if isinstance(channel, discord.TextChannel):
                    made[channel.id] = await guild.create_text_channel(channel.name[:100], category=parent, topic=channel.topic,
                                                                       nsfw=channel.nsfw, overwrites=overwrites_of(channel),
                                                                       reason="Template load")
                else:
                    made[channel.id] = await guild.create_voice_channel(channel.name[:100], category=parent, user_limit=channel.user_limit,
                                                                        overwrites=overwrites_of(channel), reason="Template load")
                stats["channels"] += 1
            except discord.HTTPException:
                stats["errors"] += 1
            await asyncio.sleep(0.6)

    if "copy_rules" in options:
        try:
            await guild.edit(verification_level=src.verification_level, explicit_content_filter=src.explicit_content_filter,
                             default_notifications=src.default_notifications, reason="Template load: copy rules")
            stats["settings"] = True
        except (discord.HTTPException, AttributeError, TypeError):
            stats["notes"].append("I could not copy the verification and content filter settings (I need Manage Server).")
        rules = getattr(src, "rules_channel", None)
        if rules is None:
            stats["notes"].append("The template has no rules channel.")
        else:
            try:
                target = made.get(rules.id) or discord.utils.get(guild.text_channels, name=rules.name)
                if target is None:
                    target = await guild.create_text_channel(rules.name[:100], topic=rules.topic, overwrites=overwrites_of(rules),
                                                             reason="Template load: copy rules")
                    stats["channels"] += 1
                elif rules.topic and target.topic != rules.topic:
                    await target.edit(topic=rules.topic, reason="Template load: copy rules")
                if "COMMUNITY" in guild.features:
                    await guild.edit(rules_channel=target, reason="Template load: copy rules")
                    stats["rules"] = target.mention
                else:
                    stats["notes"].append(f"{target.mention} has the rules, but this is not a Community server, "
                                          "so it cannot be marked as the official rules channel.")
            except discord.HTTPException:
                stats["errors"] += 1
                stats["notes"].append("I could not set up the rules channel.")
    return stats


def template_summary(template: discord.Template, options: set, stats: dict) -> str:
    arrow = e("arr_right", "•")
    lines = []
    if "delete_roles" in options:
        lines.append(f"Deleted **{stats['deleted_roles']}** roles")
    if "delete_channels" in options:
        lines.append(f"Deleted **{stats['deleted_channels']}** channels" + (f" (kept {stats['kept']} that cannot go)" if stats["kept"] else ""))
    if "create_roles" in options:
        lines.append(f"Created **{stats['roles']}** roles")
    if "create_channels" in options:
        lines.append(f"Created **{stats['categories']}** categories and **{stats['channels']}** channels")
    if "copy_rules" in options:
        lines.append("Copied the rules" + (f", official rules channel is {stats['rules']}" if stats.get("rules") else "")
                     + (" and the safety settings" if stats.get("settings") else ""))
    text = f"From **{template.name}**\n" + "\n".join(f"{arrow} {line}" for line in lines)
    if stats["notes"]:
        text += "\n\n" + "\n".join(stats["notes"])
    if stats["errors"]:
        text += f"\n\n{stats['errors']} item(s) failed (limits or permissions)."
    return text[:4000]


class TemplateLoadView(IconView):
    """The menu that appears after /template load: pick what the load should do."""

    def __init__(self, owner_id: int, template: discord.Template, channel_id: int):
        super().__init__(timeout=300)
        self.owner_id, self.template, self.channel_id = owner_id, template, channel_id
        self.selected = {"create_roles", "create_channels"}
        self.confirming = False
        self.build()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(st("This menu belongs to someone else."), ephemeral=True)
            return False
        return True

    def add_button(self, label: str, style, handler):
        button = discord.ui.Button(label=label, style=style, row=1)
        button.callback = handler
        self.add_item(button)

    def build(self):
        self.clear_items()
        if self.confirming:
            self.add_button("Yes, do it", discord.ButtonStyle.danger, self.run)
            self.add_button("Back", discord.ButtonStyle.secondary, self.back)
            return
        select = discord.ui.Select(placeholder="Choose what the template should do", min_values=1, max_values=len(TEMPLATE_OPTIONS), row=0,
                                   options=[discord.SelectOption(label=label, value=key, description=desc, default=key in self.selected)
                                            for key, label, desc in TEMPLATE_OPTIONS])

        async def pick(interaction: discord.Interaction):
            self.selected = set(select.values)
            self.build()
            await interaction.response.edit_message(embed=self.embed(), view=self)
        select.callback = pick
        self.add_item(select)
        self.add_button("Start", discord.ButtonStyle.success, self.start)
        self.add_button("Cancel", discord.ButtonStyle.secondary, self.cancel)

    def embed(self) -> discord.Embed:
        if self.confirming:
            gone = []
            if "delete_roles" in self.selected:
                gone.append("every role I am allowed to delete")
            if "delete_channels" in self.selected:
                gone.append("every channel and category except this one")
            return simple_card("Template Load", f"**This will delete {' and '.join(gone)}.** It cannot be undone.\n"
                                                f"Are you sure you want to load **{self.template.name}**?", "Warning")
        lines = [f"{e('Enabled' if key in self.selected else 'disabled')} **{label}** {e('arr_chev', '»')} {desc}"
                 for key, label, desc in TEMPLATE_OPTIONS]
        text = (f"Template: **{self.template.name}**\nPick what to do, then press Start. Deleting runs first, then creating. "
                "This can take a few minutes.\n\n" + "\n".join(lines))
        return simple_card("Template Load", text, "gears")

    async def start(self, interaction: discord.Interaction):
        if not self.selected:
            return await say(interaction, "Pick at least one option.")
        me = interaction.guild.me.guild_permissions
        if "copy_rules" in self.selected and not me.manage_guild:
            return await say(interaction, "Copy rules needs the Manage Server permission for me.")
        if self.selected & {"delete_roles", "delete_channels"}:
            self.confirming = True
            self.build()
            return await interaction.response.edit_message(embed=self.embed(), view=self)
        await self.run(interaction)

    async def back(self, interaction: discord.Interaction):
        self.confirming = False
        self.build()
        await interaction.response.edit_message(embed=self.embed(), view=self)

    async def cancel(self, interaction: discord.Interaction):
        self.stop()
        await interaction.response.edit_message(embed=simple_card("Template Load", "Nothing was changed.", "gears"), view=None)

    async def run(self, interaction: discord.Interaction):
        self.stop()
        options = set(self.selected)
        await interaction.response.edit_message(embed=simple_card(
            "Template Load", f"Working on **{self.template.name}**. This can take a few minutes.", "loading"), view=None)
        try:
            stats = await apply_template(interaction.guild, self.template, options, self.channel_id)
        except Exception as error:
            return await interaction.followup.send(st(f"Template load stopped: {error}"), ephemeral=True)
        await interaction.followup.send(embed=simple_card("Template Loaded", template_summary(self.template, options, stats), "Tick"),
                                        allowed_mentions=NO_PINGS)


@bot.hybrid_group(name="template", description="Server templates", invoke_without_command=True)
@commands.guild_only()
async def template_group(ctx: commands.Context):
    await tell(ctx, "Use `/template load` with a template code or link.")


@template_group.command(name="load", description="Load a server template with a menu: roles, channels, rules (owners only)")
@app_commands.describe(id="Template code or link, like discord.new/AbCdEf")
@commands.guild_only()
async def template_load(ctx: commands.Context, id: str):
    if ctx.author.id not in (*MAIN_OWNER_IDS, ctx.guild.owner_id):
        return await tell(ctx, "Only my main owner or this server's owner can load a template.")
    me = ctx.guild.me.guild_permissions
    if not (me.manage_roles and me.manage_channels):
        return await tell(ctx, "I need the Manage Roles and Manage Channels permissions.")
    try:
        template = await bot.fetch_template(id.strip().rstrip("/").split("/")[-1])
    except discord.HTTPException:
        return await tell(ctx, "I could not find that template. Check the code or link.")
    view = TemplateLoadView(ctx.author.id, template, ctx.channel.id)
    await ctx.send(embed=view.embed(), view=view, ephemeral=True, allowed_mentions=NO_PINGS)


for _page, _entries in (("Utility", [("emoji steal", "<emojis>", "Copy emojis into this server (/emoji steal)"),
                                     ("steal", "(reply to a message)", "Menu to steal emojis or stickers"),
                                     ("template load", "<code>", "Load a server template with a menu: create or delete roles and channels, copy rules (owners only)")]),):
    HELP_PAGES[_page][1].extend(_entries)
NOPREFIX_NEVER.update({"steal", "emoji", "template"})


# ============================================================
#     Invite tracker: !invites and !invited
#     (who invited whom, kept simple: one small card and one plain list)
# ============================================================
FAKE_ACCOUNT_DAYS = 7  # an account younger than this counts as "fake"
db.execute("CREATE TABLE IF NOT EXISTS invite_joins (guild_id INTEGER, user_id INTEGER, inviter_id INTEGER DEFAULT 0, "
           "code TEXT DEFAULT '', joined INTEGER, fake INTEGER DEFAULT 0, rejoins INTEGER DEFAULT 0, "
           "left INTEGER DEFAULT 0, PRIMARY KEY (guild_id, user_id))")
db.execute("CREATE INDEX IF NOT EXISTS invite_joins_inviter ON invite_joins (guild_id, inviter_id)")
db.commit()

invite_cache: dict = {}  # guild id -> {code: (uses, inviter id, max uses)}
invite_locks: dict = {}  # guild id -> lock, so two joins at the same time are not mixed up


async def snapshot_invites(guild: discord.Guild) -> Optional[dict]:
    """Every invite of the server with its use count. None when I may not look (needs Manage Server)."""
    try:
        found = await guild.invites()
    except (discord.Forbidden, discord.HTTPException):
        return None
    return {i.code: (i.uses or 0, i.inviter.id if i.inviter else 0, i.max_uses or 0) for i in found}


@bot.listen("on_ready")
async def invite_cache_ready():
    for guild in bot.guilds:
        data = await snapshot_invites(guild)
        if data is not None:
            invite_cache[guild.id] = data


@bot.listen("on_guild_join")
async def invite_cache_guild(guild: discord.Guild):
    data = await snapshot_invites(guild)
    if data is not None:
        invite_cache[guild.id] = data


@bot.listen("on_invite_create")
async def invite_cache_create(invite: discord.Invite):
    if invite.guild:
        invite_cache.setdefault(invite.guild.id, {})[invite.code] = (
            invite.uses or 0, invite.inviter.id if invite.inviter else 0, invite.max_uses or 0)


@bot.listen("on_invite_delete")
async def invite_cache_delete(invite: discord.Invite):
    if not invite.guild:
        return
    cache = invite_cache.get(invite.guild.id, {})
    old = cache.get(invite.code)
    # an invite that ran out of uses is deleted right after the join: keep it until that join is counted
    if old and not (old[2] and old[0] + 1 >= old[2]):
        cache.pop(invite.code, None)


@bot.listen("on_member_join")
async def invite_track_join(member: discord.Member):
    if member.bot:
        return
    guild = member.guild
    async with invite_locks.setdefault(guild.id, asyncio.Lock()):
        old, new = invite_cache.get(guild.id), await snapshot_invites(guild)
        inviter, code = 0, ""
        if new is not None:
            if old is not None:
                used = [c for c, (uses, _, _) in new.items() if uses > old.get(c, (0, 0, 0))[0]]
                if not used:  # the invite hit its limit and is already gone
                    used = [c for c in old if c not in new]
                if used:
                    code = used[0]
                    inviter = (new.get(code) or old[code])[1]
            invite_cache[guild.id] = new
    fake = int((discord.utils.utcnow() - member.created_at).days < FAKE_ACCOUNT_DAYS)
    now = int(time.time())
    if run_sql("SELECT 1 FROM invite_joins WHERE guild_id=? AND user_id=?", guild.id, member.id):
        run_sql("UPDATE invite_joins SET left=0, joined=?, rejoins=rejoins+1 WHERE guild_id=? AND user_id=?",
                now, guild.id, member.id)  # came back: it stays with the first inviter
    else:
        run_sql("INSERT INTO invite_joins (guild_id, user_id, inviter_id, code, joined, fake) VALUES (?, ?, ?, ?, ?, ?)",
                guild.id, member.id, inviter, code, now, fake)


@bot.listen("on_member_remove")
async def invite_track_leave(member: discord.Member):
    run_sql("UPDATE invite_joins SET left=1 WHERE guild_id=? AND user_id=?", member.guild.id, member.id)


def invite_numbers(guild_id: int, user_id: int) -> tuple:
    """(joins, left, fake, rejoins) of the people this user invited."""
    row = run_sql("SELECT COUNT(*), SUM(left), SUM(fake), SUM(rejoins) FROM invite_joins "
                  "WHERE guild_id=? AND inviter_id=?", guild_id, user_id)[0]
    return tuple(int(x or 0) for x in row)


def invite_embed(guild: discord.Guild, member: discord.Member) -> discord.Embed:
    joins, left, fake, rejoins = invite_numbers(guild.id, member.id)
    total = joins - left
    mark = PACK.get("arrow_blue") or arrow()  # blue arrow for invites
    text = (f"> {member.mention} has **{total}** invite{'' if total == 1 else 's'}.\n\n"
            f"{mark} Joins: `{joins}`\n{mark} Left: `{left}`\n{mark} Fake: `{fake}`\n{mark} Rejoins: `{rejoins}`")
    embed = discord.Embed(title="Invite log", description=text, color=EMBED_COLOR, timestamp=discord.utils.utcnow())
    embed.set_thumbnail(url=member.display_avatar.url)
    embed.set_footer(text=guild.name)
    return embed


def invited_pages(guild: discord.Guild, user_id: int, fake_only: bool = False) -> list:
    """The plain 'Invited users' message, cut into messages of at most 1900 characters."""
    rows = run_sql("SELECT user_id, joined, left FROM invite_joins WHERE guild_id=? AND inviter_id=?"
                   + (" AND fake=1" if fake_only else "") + " ORDER BY joined", guild.id, user_id)
    title = "Fake users" if fake_only else "Invited users"
    if not rows:
        return [f"{title}\n\nNobody yet."]
    lines = []
    for number, (uid, joined, left) in enumerate(rows, 1):
        who = guild.get_member(uid) or bot.get_user(uid)
        name = discord.utils.escape_markdown(discord.utils.escape_mentions(who.display_name if who else f"User {uid}"))
        lines.append(f"`{number}.` {name} (<@{uid}>) · <t:{joined}:d> · {'left server' if left else 'in server'}")
    pages, current = [], f"{title}\n"
    for line in lines:
        if len(current) + len(line) + 2 > 1900:
            pages.append(current)
            current = ""
        current += f"\n{line}"
    pages.append(current)
    return pages


async def send_invited(interaction: discord.Interaction, user_id: int, fake_only: bool):
    pages = invited_pages(interaction.guild, user_id, fake_only)
    await interaction.response.send_message(pages[0], allowed_mentions=NO_PINGS)
    for page in pages[1:5]:
        await interaction.followup.send(page, allowed_mentions=NO_PINGS)


class InviteView(discord.ui.View):
    """The two plain buttons under the invite card."""

    def __init__(self, user_id: int):
        super().__init__(timeout=900)
        self.user_id = user_id

    @discord.ui.button(label="Show Invited Users", style=discord.ButtonStyle.secondary)
    async def show_invited(self, interaction: discord.Interaction, button: discord.ui.Button):
        await send_invited(interaction, self.user_id, False)

    @discord.ui.button(label="Show Fake Users", style=discord.ButtonStyle.secondary)
    async def show_fake(self, interaction: discord.Interaction, button: discord.ui.Button):
        await send_invited(interaction, self.user_id, True)


@bot.hybrid_command(name="invites", description="Show how many people someone invited", aliases=["inv", "i"])
@app_commands.describe(member="Whose invites to show (you, if empty)")
@commands.guild_only()
async def invites_command(ctx: commands.Context, member: Optional[discord.Member] = None):
    member = member or ctx.author
    await ctx.send(embed=invite_embed(ctx.guild, member), view=InviteView(member.id), allowed_mentions=NO_PINGS)


@bot.hybrid_command(name="invited", description="List the people someone invited")
@app_commands.describe(member="Whose invited users to list (you, if empty)")
@commands.guild_only()
async def invited_command(ctx: commands.Context, member: Optional[discord.Member] = None):
    member = member or ctx.author
    pages = invited_pages(ctx.guild, member.id)
    for page in pages[:5]:
        await ctx.send(page, allowed_mentions=NO_PINGS)


HELP_PAGES["General"][1].extend([("invites", "[@user]", "Invite log (joins, left, fake, rejoins)"),
                                 ("invited", "[@user]", "List the people someone invited")])
NOPREFIX_NEVER.update({"invites", "invited", "inv"})


# ============================================================
#     Animated anime-style emojis (59 GIFs, drawn by code). They are uploaded as application emojis
#     named asg_<name> when the bot starts (about a minute the first time).
# ============================================================


@bot.command(name="emojilist", aliases=["appemojis"])
async def emojilist_command(ctx: commands.Context):
    """Owner only: lists every application emoji of the bot with its name and id."""
    if not is_bot_owner(ctx.author.id):
        return
    found = await bot.fetch_application_emojis()
    lines = [f"{x} `{x.name}` `{x.id}`" + (" (animated)" if x.animated else "") for x in found]
    for start in range(0, len(lines), 40):
        await ctx.send("\n".join(lines[start:start + 40]))
    if not lines:
        await ctx.send("The bot has no application emojis yet.")


@bot.command(name="emojiload")
async def emojiload_command(ctx: commands.Context):
    """Owner only: uploads the white emoji pack now (every missing ws_ emoji)."""
    if not is_bot_owner(ctx.author.id):
        return
    await ctx.send("Uploading the white emoji pack. This takes a few minutes the first time.")
    await load_pack()
    await ctx.send(f"White emoji pack: {len(PACK)} emojis ready.")


@bot.command(name="emojiclean")
async def emojiclean_command(ctx: commands.Context, confirm: str = ""):
    """Owner only: deletes every old application emoji (everything that is not a white ws_ emoji)."""
    if not is_bot_owner(ctx.author.id):
        return
    old = [x for x in await bot.fetch_application_emojis() if not x.name.lower().startswith("ws_")]
    if confirm.lower() != "confirm":
        return await ctx.send(f"{len(old)} old emojis would be deleted. Run `{ctx.clean_prefix}emojiclean confirm` to delete them.")
    done = 0
    for emoji in old:
        try:
            await emoji.delete()
            done += 1
        except discord.HTTPException as error:
            print(f"Could not delete {emoji.name}: {error!r}")
        await asyncio.sleep(0.5)
    await ctx.send(f"Deleted {done} of {len(old)} old emojis.")


@extra("Server Tools", "messages", "[@user]", "Show how many messages someone has sent (short: m)", aliases=("m", "msgs"), guild=True)
async def messages_command(ctx: commands.Context, member: Optional[discord.Member] = None):
    member = member or ctx.author
    count, today, week = message_stats(ctx.guild.id, member.id)
    await info_card(ctx, "Messages", f"{member.mention}\n**Total:** {count:,}\n**Today:** {today:,}\n**Last 7 days:** {week:,}", "page")


# ---------------- /bot status (main bot owner only) ----------------


@bot.hybrid_group(name="bot", description="Main owner bot settings", invoke_without_command=True)
async def bot_group(ctx: commands.Context):
    await ctx.send(st(f"Use `{ctx.clean_prefix}bot status <type> <message>`"), ephemeral=True)


@bot_group.command(name="status", description="Main owner: change the bot status and restart")
@app_commands.describe(title="Status type", message="Status text")
@app_commands.choices(title=[app_commands.Choice(name=x.title(), value=x)
                             for x in ("playing", "watching", "listening", "competing", "custom")])
async def bot_status(ctx: commands.Context, title: str, *, message: str):
    if ctx.author.id not in MAIN_OWNER_IDS:
        return await ctx.send(st("Only the main bot owner can use this."), ephemeral=True)
    title = title.lower()
    if title not in ("playing", "watching", "listening", "competing", "custom"):
        return await ctx.send(st("Choose playing, watching, listening, competing or custom."), ephemeral=True)
    set_setting(0, "bot_status", {"type": title, "text": message[:128]})
    await ctx.send(st("Status saved. Restarting the bot now."), ephemeral=True)
    db.commit()
    sys.stdout.flush()
    os.execv(sys.executable, [sys.executable, os.path.abspath(__file__), *sys.argv[1:]])


HELP_PAGES["Owner"][1].append(("bot status", "<type> <message>", "Change the bot status and restart (main owner)"))
NOPREFIX_NEVER.add("bot")


HELP_PAGES["Panels"][1].append(("interface", "[title]", "Voice panel with your own title (slash: /voice interface)"))


watch_hot_tables()  # after every table has been created

if not TOKEN:
    raise SystemExit("Set the DISCORD_TOKEN environment variable first.")
bot.run(TOKEN)
