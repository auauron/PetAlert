"""
Roblox Pet Alert
================
Watches Roblox for spawn messages like

    "A BIG SERAPH HYDRA appeared in The Elysium!"

(the big banner across the top of the screen, and the chat when it has a background)
and sends them to Discord, so you can leave the PC AFK and follow along on your phone:

  * PRIORITY pets  -> @everyone ping (your phone buzzes)
  * pets you want  -> normal Discord message
  * every other spawn -> a silent line, so the channel becomes a running list
  * each post shows the pet's picture once it's known: open the Index in the game and
    click through the places, and a picture of every pet there is saved to pet_pictures
    (pings also come with a screenshot of the game)
  * warnings if Roblox disconnects, gets closed, or the chat goes quiet

It only reads pixels from the Roblox window, the same as taking a screenshot.
It never clicks, types, injects or changes anything in Roblox.

    python pet_alert.py                      start watching
    python pet_alert.py --test-discord       send test messages to your Discord
    python pet_alert.py --image shot.png     read a saved screenshot instead
    python pet_alert.py --debug              also save what it sees to debug_*.png

Settings live in pet_alert_settings.txt next to this file. Edit it any time;
changes apply without restarting.
"""

import argparse
import asyncio
import csv
import ctypes
import dataclasses
import ctypes.wintypes as wt
import difflib
import io
import json
import zipfile
import os
import queue
import re
import sys
import threading
import subprocess
import time
import unicodedata
import base64
import urllib.error
import urllib.parse
import urllib.request
import winsound
from dataclasses import dataclass, field
from datetime import datetime
from xml.sax.saxutils import escape

import numpy as np
from PIL import Image, ImageFilter, ImageGrab

try:
    from winrt.windows.globalization import Language
    from winrt.windows.graphics.imaging import BitmapAlphaMode, BitmapPixelFormat, SoftwareBitmap
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.storage.streams import DataWriter
except ImportError:
    sys.exit(
        "Missing packages. Run this once, then try again:\n"
        "  python -m pip install winrt-runtime winrt-Windows.Media.Ocr winrt-Windows.Globalization "
        "winrt-Windows.Graphics.Imaging winrt-Windows.Storage.Streams winrt-Windows.Foundation "
        "winrt-Windows.Foundation.Collections winrt-Windows.UI.Notifications winrt-Windows.Data.Xml.Dom "
        "numpy pillow"
    )

HERE = os.path.dirname(os.path.abspath(__file__))
SETTINGS_FILE = os.path.join(HERE, "pet_alert_settings.txt")
LOG_FILE = os.path.join(HERE, "spawn_log.csv")
PICTURES_DIR = os.path.join(HERE, "pet_pictures")  # one picture per pet, learned from the in-game Index
PET_INFO_FILE = os.path.join(HERE, "pet_info.txt")  # what each pet's ability does
RUN_LOG_FILE = os.path.join(HERE, "pet_alert_log.txt")      # everything the watcher prints (the app shows it)
STATUS_FILE = os.path.join(HERE, "pet_alert_status.json")   # what the watcher is doing right now (for the app)
MUTEX_NAME = "Local\\RobloxPetAlert.Running"   # held while Pet Alert runs
STOP_EVENT = "Local\\RobloxPetAlert.Stop"      # a newer copy asks the running one to make way
QUIT_EVENT = "Local\\RobloxPetAlert.Quit"      # the Pet Alert app asks it to stop

# Pets seen in this game so far, without their size/variant word. Used to fix
# small OCR mistakes ("GOMET SWIFT" -> "COMET SWIFT"). New pets still work, they
# are just shown exactly as read.
KNOWN_BASES = [
    "SOLAR ROC", "PHOENIX", "SERAPH HYDRA", "STARFALL KITSUNE", "ANGEL BUNNY", "PARROT",
    "FEATHERED SERPENT", "COMET SWIFT", "OWL", "EAGLE", "TOUCAN", "VOID RAVEN", "DRAGON",
    "SINGULARITY SCORPION", "STAR RAY", "SKY LYNX", "MOON BAT", "METEOR BEETLE", "BOREALIS STAG",
    "COMET KIRIN", "THUNDERHAWK", "SOLAR GECKO", "ALBATROSS", "NOVA WOLF", "ORBIT TORTOISE", "HALO LION",
    "NEBULA LEVIATHAN", "GALAXY DRAGON", "MOON WYRM", "CELESTIAL LONG", "MOON MOTH", "PEGASUS", "THUNDER BAT",
    "SKY WHALE", "CLOUD SHEEP", "PAPER CRANE", "FLYING PIG",
]
# Size / variant words that can come before a pet's name.
NAME_PREFIXES = ["BIG", "COLOSSAL", "TITAN", "GOLDEN", "STORM", "HUGE", "GIANT", "MEGA", "TITANIC", "SHINY",
                 "RAINBOW", "DIAMOND"]
KNOWN_PLACES = [
    "The Thunderhead", "The High Blue", "The Tempest", "The Summit Crown", "The Elysium", "The Cloud Sea",
    "The Sunspire", "The Cosmos", "The Aurora Veil", "The Event Horizon", "The Moon Gate", "The Nebula Drift",
    "The Veil Clouds", "The Low Breeze", "The Meadow Air", "The Puff Layer",
]
COLOR_NAMES = ["dark", "white", "red", "orange", "yellow", "green", "blue", "purple", "pink", "rainbow"]
COLOR_EMOJI = {"dark": "⚫", "white": "⚪", "red": "\U0001f534", "orange": "\U0001f7e0",
               "yellow": "\U0001f7e1", "green": "\U0001f7e2", "blue": "\U0001f535", "purple": "\U0001f7e3",
               "pink": "\U0001fa77", "rainbow": "\U0001f308"}
# The colored bar beside a Discord post with a picture, matching the name's color in the game.
COLOR_BAR = {"dark": 0x16161A, "white": 0xF2F3F5, "red": 0xE74C3C, "orange": 0xE67E22, "yellow": 0xF1C40F,
             "green": 0x2ECC71, "blue": 0x3498DB, "purple": 0x9B59B6, "pink": 0xF47FB5, "rainbow": 0xE91E63}
WEBHOOK_PLACEHOLDER = "PASTE_YOUR_WEBHOOK_LINK_HERE"

DEFAULT_SETTINGS = f"""\
# ================= Roblox Pet Alert settings =================
# Edit this file in Notepad and save. Changes apply right away,
# no need to restart. Lines starting with # are ignored.

# ---- 1) Discord: where the alerts go ----
# Paste your Discord webhook link after "discord:" (see HOW TO SET UP DISCORD.txt)
discord: {WEBHOOK_PLACEHOLDER}
# The name the posts show in Discord. Handy when two people's Pet Alerts post to the
# same channel, e.g.  post_as: Pet Alert - Sam's server   (blank = the webhook's own name)
post_as:

# ---- 1b) Facebook Messenger (optional): priority pings in Messenger too ----
# Comes from your own Facebook Page - see HOW TO SET UP MESSENGER.txt (easiest in the
# Pet Alert app, on the Messenger page). messenger: on / off
messenger: on
messenger_token:

# ---- 2) PRIORITY pets: these ping your phone with @everyone ----
# Any size counts: SERAPH HYDRA also matches BIG / COLOSSAL / GOLDEN SERAPH HYDRA.
priority: SERAPH HYDRA
priority: SINGULARITY SCORPION

# If a pet's name can't be read but it spawned in one of these places, it is
# treated as priority anyway (the Singularity Scorpion only spawns in Event Horizon).
priority_place: Event Horizon

# ---- 2b) Pet roles: people pick the pets they want to be pinged for ----
# Needs the Pet Alert bot (see HOW TO SET UP PET ROLES.txt). Pet Alert makes a role
# for each pet below and a #pick-your-pets channel where people react to pick.
# When one of these spawns, only its role is pinged instead of @everyone.
# Sizes after "=" limit it to those sizes; without them every size counts.
bot_token: PASTE_YOUR_BOT_TOKEN_HERE
# role: SERAPH HYDRA
# role: HALO LION = GIANT, TITAN, COLOSSAL

# ---- 3) Other pets you'd like (normal Discord message, no @everyone) ----
# want: PHOENIX
# want: COLOSSAL            <- part of a name works: every colossal pet
# Or every pet whose NAME is shown in a color:
# dark, pink, purple, red, orange, yellow, green, blue, white, rainbow
# color: pink

# ---- 4) The running list ----
# Every other spawn is posted quietly (no phone buzz), so the Discord channel
# becomes a full list of everything that spawned.
post_all_spawns: on

# Pets to leave out of everything (even the list):
# ignore: ANGEL BUNNY

# ---- 5) AFK safety ----
# Warn on Discord if no new spawn shows up for this many minutes
# (Roblox may have disconnected or frozen).
warn_after_quiet_minutes: 20
# Stop the PC from going to sleep or turning off the screen while this runs.
keep_awake: on

# ---- 5b) Auto-rejoin ----
# If Roblox closes, crashes or gets disconnected, reopen it and join this game again.
# on / off. server_link: a private server link (Share -> Copy link), a game link, or a place ID.
rejoin: off
server_link:
# 0 = rejoin right away, even while you use the PC (to close Roblox for good, close Pet
# Alert first). Or wait until nobody has touched this PC's mouse/keyboard for this many minutes.
rejoin_when_away_minutes: 0

# ---- 6) Sound / pop-up on this PC (off, since you're away) ----
sound: off
popup: off

# ---- 7) Advanced ----
# How often to read the chat, in seconds (the big spawn banner is checked
# about twice a second no matter what):
check_every: 2
# Which part of the Roblox window holds the chat (percent of width, height,
# from the top-left corner). Make it bigger if you moved or resized the chat.
chat_area: 50 75
"""

DISCORD_HELP = """\
HOW TO SET UP DISCORD (about 2 minutes, phone or PC)
====================================================

1. Make a private server just for this:
   In Discord tap the + (Add a Server) > Create My Own > For me and my friends,
   give it any name (e.g. "Pet Alerts").

2. Make a webhook (a link the watcher can post to):
   Server name > Settings > Integrations > Webhooks > New Webhook.
   Pick the channel it posts in (e.g. #general), then tap "Copy Webhook URL".
   (On phone: Server Settings > Integrations > Webhooks works the same way.)

3. Open pet_alert_settings.txt in Notepad and paste the link after "discord:"
   so the line looks like:
       discord: https://discord.com/api/webhooks/1234.../AbCd...
   Save the file.

4. Test it: double-click "Test Discord.bat".
   You should get a test list line and a test @everyone ping on your phone.

5. Make sure your phone buzzes for pings:
   - Discord app notifications are allowed in your phone settings.
   - Long-press the server > Notifications: "All Messages" or "Only @mentions"
     both work. Normal spawns are sent silently, so they never buzz;
     priority pets use @everyone, so they always do.

Keep the webhook link private: anyone who has it can post in that channel.
"""


# --------------------------------------------------------------------------- settings

@dataclass
class PetRole:
    """'role: HALO LION = GIANT, TITAN, COLOSSAL' -> a Discord role people can pick."""
    pet: str
    sizes: tuple = ()

    @property
    def key(self):
        return squash(self.pet)

    @property
    def title(self):
        return self.pet.title()

    @property
    def size_text(self):
        if not self.sizes:
            return "any size"
        words = [z.lower() for z in self.sizes]
        return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " or " + words[-1]

    def matches(self, name):
        if self.sizes:
            return any(name_matches(f"{z} {self.pet}", name) for z in self.sizes)
        return name_matches(self.pet, name)


@dataclass
class Settings:
    discord: str = ""
    post_as: str = ""            # name the Discord posts show (blank = the webhook's own name)
    messenger: bool = True       # priority pings in Facebook Messenger too (needs messenger_token)
    messenger_token: str = ""    # your Facebook Page's access token
    messenger_off: tuple = ()    # people (Messenger ids) switched off in the Pet Alert app
    bot_token: str = ""
    roles: list = field(default_factory=list)
    roles_channel: str = "pick-your-pets"
    priority: list = field(default_factory=list)
    priority_places: list = field(default_factory=list)
    wanted: list = field(default_factory=list)
    colors: set = field(default_factory=set)
    ignore: list = field(default_factory=list)
    post_all: bool = True
    quiet_minutes: float = 20.0
    keep_awake: bool = True
    rejoin: str = ""             # roblox:// address to join, or "" for off
    server_link: str = ""        # the link as pasted (kept while auto-rejoin is off)
    rejoin_away: float = 0.0     # minutes without mouse/keyboard before rejoining (0 = right away)
    sound: bool = False
    sound_file: str = ""
    popup: bool = False
    check_every: float = 2.0
    chat_area: tuple = (50, 75)


def _on(val):
    return val.strip().lower() not in ("off", "no", "false", "0")


ON_WORDS = ("on", "yes", "true", "1")
OFF_WORDS = ("", "off", "no", "false", "0")


def parse_settings(text):
    s = Settings()
    rejoin_raw, server_link = "", ""
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = re.match(r"^([a-z_]+)\s*:\s*(.*)$", line, re.I)
        if not m:
            s.wanted.append(line)  # a bare pet name
            continue
        key, val = m.group(1).lower(), m.group(2).strip()
        if key == "discord":
            s.discord = val if re.match(r"https?://", val) else ""
        elif key == "bot_token":
            s.bot_token = "" if "PASTE" in val.upper() else val.strip().strip('"')
        elif key == "role":
            pet, _, sizes = val.partition("=")
            pet = clean_name(pet)
            sz = clean_name(sizes.replace(",", " ")).split()
            bad = [z for z in sz if z not in NAME_PREFIXES and z not in ("OR", "AND")]
            if bad:
                print(f"  ! settings: unknown size '{' '.join(bad)}' in 'role: {val}' "
                      f"(sizes: {', '.join(NAME_PREFIXES)})")
            if pet and squash(pet) not in [r.key for r in s.roles]:
                s.roles.append(PetRole(pet, tuple(z for z in sz if z in NAME_PREFIXES)))
        elif key == "post_as":
            # Discord won't take these words in a webhook's name.
            s.post_as = re.sub(r"(?i)discord|clyde", "", val).strip()[:80]
        elif key == "messenger":
            s.messenger = _on(val)
        elif key == "messenger_token":
            s.messenger_token = "" if "PASTE" in val.upper() else re.sub(r"\s+", "", val.strip('"'))
        elif key == "messenger_off":
            s.messenger_off = tuple(x for x in re.split(r"[\s,]+", val) if x.isdigit())
        elif key == "roles_channel":
            s.roles_channel = re.sub(r"[^a-z0-9_-]+", "-", val.strip().lstrip("#").lower()).strip("-") or "pick-your-pets"
        elif key == "priority":
            s.priority.append(val)
        elif key == "priority_place":
            s.priority_places.append(val)
        elif key == "want":
            s.wanted.append(val)
        elif key == "color":
            if val.lower() in COLOR_NAMES:
                s.colors.add(val.lower())
            else:
                print(f"  ! settings: unknown color '{val}' (use one of: {', '.join(COLOR_NAMES)})")
        elif key == "ignore":
            s.ignore.append(val)
        elif key == "post_all_spawns":
            s.post_all = _on(val)
        elif key == "warn_after_quiet_minutes":
            try:
                s.quiet_minutes = max(0.0, float(val))
            except ValueError:
                pass
        elif key == "keep_awake":
            s.keep_awake = _on(val)
        elif key == "rejoin":
            rejoin_raw = val.strip()
        elif key == "server_link":
            server_link = val.strip()
        elif key == "rejoin_when_away_minutes":
            try:
                s.rejoin_away = max(0.0, float(val))
            except ValueError:
                pass
        elif key == "sound":
            s.sound = _on(val)
        elif key == "sound_file":
            s.sound_file = val.strip('"')
        elif key == "popup":
            s.popup = _on(val)
        elif key == "check_every":
            try:
                s.check_every = max(0.5, float(val))
            except ValueError:
                pass
        elif key == "chat_area":
            nums = re.findall(r"\d+", val)
            if len(nums) >= 2:
                s.chat_area = (min(100, max(10, int(nums[0]))), min(100, max(10, int(nums[1]))))
        else:
            print(f"  ! settings: don't know '{key}:' - line ignored")
    # rejoin: on / off / a link.  server_link: the link 'on' uses.
    low = rejoin_raw.lower()
    if low in OFF_WORDS:
        s.rejoin = ""
    elif low in ON_WORDS:
        s.rejoin = rejoin_url(server_link) or ""
    else:
        s.rejoin = rejoin_url(rejoin_raw) or ""
    s.server_link = server_link or ("" if low in ON_WORDS + OFF_WORDS else rejoin_raw)
    s.priority = [p for p in s.priority if p]
    s.wanted = [w for w in s.wanted if w]
    return s


class SettingsFile:
    """Re-reads the settings file whenever it is saved."""

    def __init__(self, path):
        self.path = path
        self.mtime = None
        self.settings = Settings()
        if not os.path.exists(path):
            with open(path, "w", encoding="utf-8") as f:
                f.write(DEFAULT_SETTINGS)
            print(f"Created {os.path.basename(path)}.")

    def get(self):
        try:
            mtime = os.path.getmtime(self.path)
        except OSError:
            return self.settings
        if mtime != self.mtime:
            with open(self.path, encoding="utf-8-sig") as f:
                self.settings = parse_settings(f.read())
            if self.mtime is not None:
                print(f"{stamp()} Settings reloaded.")
            self.mtime = mtime
            describe_settings(self.settings)
        return self.settings


def describe_settings(s):
    def lst(items):
        return ", ".join(items) if items else "(none)"
    print(f"  Discord           : {'set up' if s.discord else 'NOT SET UP - see HOW TO SET UP DISCORD.txt'}")
    print(f"  PRIORITY (ping)   : {lst(s.priority)}")
    if s.roles:
        print(f"  Pet roles         : {lst([r.title + ('' if not r.sizes else ' (' + r.size_text + ')') for r in s.roles])}")
        if s.bot_token:
            bot = "token set"
        elif saved_role_ids():
            bot = "none here - pings the pet roles made on the other Pet Alert PC"
        else:
            bot = "no bot token yet - see HOW TO SET UP PET ROLES.txt"
        print(f"  Role bot          : {bot}")
    if s.post_as:
        print(f"  Posts show as     : {s.post_as}")
    if s.messenger_token:
        print(f"  Messenger         : {'priority pings sent there too' if s.messenger else 'off'}")
    if s.priority_places:
        print(f"  Unreadable pet in : {lst(s.priority_places)} -> treated as priority")
    print(f"  Also want         : {lst(s.wanted + [c + ' names' for c in sorted(s.colors)])}")
    if s.ignore:
        print(f"  Ignoring          : {lst(s.ignore)}")
    print(f"  Running list      : {'every spawn posted quietly' if s.post_all else 'off'}")
    print(f"  Quiet warning     : {'after ' + format(s.quiet_minutes, 'g') + ' min' if s.quiet_minutes else 'off'}"
          f"   Keep PC awake: {'on' if s.keep_awake else 'off'}")
    rejoin = "off"
    if s.rejoin:
        what = "your private server" if "share_links" in s.rejoin or "linkCode" in s.rejoin else "the game"
        away = f"after {format(s.rejoin_away, 'g')} min away from the PC" if s.rejoin_away else "right away"
        rejoin = f"on - reopens Roblox and joins {what} ({away})"
    print(f"  Auto-rejoin       : {rejoin}")


# --------------------------------------------------------------------------- text helpers

CONFUSIONS = str.maketrans({"0": "O", "1": "I", "|": "I", "5": "S", "8": "B", "$": "S", "€": "E", "@": "A"})


def fold(text):
    """'Lóng' -> 'Long', 'Döft' -> 'Doft'."""
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")


def clean_name(text):
    t = fold(text.upper().translate(CONFUSIONS)).upper()
    t = re.sub(r"[^A-Z' -]", " ", t)
    return re.sub(r"\s+", " ", t).strip(" -'")


def squash(text):
    return re.sub(r"[^A-Z]", "", fold(text.upper().translate(CONFUSIONS)).upper())


def ratio(a, b):
    return difflib.SequenceMatcher(None, a, b).ratio()


def snap(text, candidates, threshold):
    """Return the closest known name if it is close enough, else None."""
    s = squash(text)
    if len(s) < 3:
        return None
    best, score = None, 0.0
    for c in candidates:
        r = ratio(s, squash(c))
        if r > score:
            best, score = c, r
    return best if score >= threshold else None


def split_prefixes(tokens):
    """['BlG', 'SERAPH', 'HYDRA'] -> (['BIG'], ['SERAPH', 'HYDRA'])"""
    out, i = [], 0
    while i < len(tokens) - 1:
        t = squash(tokens[i])
        if len(t) < 3:
            break
        best = max(NAME_PREFIXES, key=lambda p: ratio(t, p))
        if ratio(t, best) >= (0.66 if len(best) <= 3 else 0.75):
            out.append(best)
            i += 1
        else:
            break
    return out, tokens[i:]


def unglue(tokens, bases):
    """['BIGSTARFALL', 'KITSUNE'] -> ['BIG', 'STARFALL', 'KITSUNE'] (OCR sometimes loses a space)."""
    heads = {b.split()[0] for b in bases if b.split()} | set(NAME_PREFIXES)
    out = []
    for t in tokens:
        s = squash(t)
        for p in NAME_PREFIXES:
            rest = s[len(p):]
            if (len(p) >= 3 and s.startswith(p) and len(rest) >= 3 and s not in NAME_PREFIXES
                    and max(ratio(rest, hd) for hd in heads) >= 0.8):
                out += [p, rest]
                break
        else:
            out.append(t)
    return out


def unstick_size(tokens):
    """'ACOLOSSAL FALCON' -> 'COLOSSAL FALCON': the 'A' of 'A Colossal Falcon appeared'
    (sometimes with a scrap after it, 'ASTITAN') stuck onto the size word."""
    if tokens and tokens[0] not in NAME_PREFIXES:
        s = squash(tokens[0])
        for p in NAME_PREFIXES:
            extra = s[:len(s) - len(p)]
            if s.endswith(p) and extra.startswith("A") and len(extra) <= 2:
                return [p] + tokens[1:]
    return tokens


def complete_fragment(name, bases, seen_here):
    """A cut-off name -> the known pet it's part of: 'BIG SOLAR' in The Summit Crown ->
    'BIG SOLAR ROC', 'BUNNY' -> 'ANGEL BUNNY'. If it could be more than one pet, the one
    that has spawned in this place most often wins; if that doesn't settle it, None.
    seen_here: {pet name: how often it has spawned in this place}."""
    words = clean_name(name).split()
    sizes = [w for w in words if w in NAME_PREFIXES]
    rest = [w for w in words if w not in NAME_PREFIXES]
    if not rest or len(squash(" ".join(rest))) < 3:
        return None
    n, cands = len(rest), set()
    for b in bases:
        bw = clean_name(b).split()
        if len(bw) > n and (bw[:n] == rest or bw[-n:] == rest):
            cands.add(" ".join(bw))
    if len(cands) > 1:
        ranked = sorted(cands, key=lambda c: seen_here.get(c, 0), reverse=True)
        if seen_here.get(ranked[0], 0) <= seen_here.get(ranked[1], 0):
            return None
        cands = {ranked[0]}
    return " ".join(sizes + [cands.pop()]) if cands else None


class PlaceHistory:
    """Which pets have spawned where (from spawn_log.csv, plus each pet's home place in
    pet_info.txt) - to finish names that were cut off."""

    def __init__(self, path=LOG_FILE):
        self.path = path
        self.mtime = None
        self.counts = {}

    def seen_in(self, place):
        try:
            mtime = os.path.getmtime(self.path)
        except OSError:
            mtime = None
        if mtime != self.mtime:
            self.mtime, counts = mtime, {}
            try:
                with open(self.path, encoding="utf-8", newline="") as f:
                    for row in csv.DictReader(f):
                        pet = base_of(clean_name(row.get("pet") or ""))
                        if pet:
                            key = (squash(row.get("place") or ""), pet)
                            counts[key] = counts.get(key, 0) + 1
            except (OSError, csv.Error):
                pass
            self.counts = counts
        here = squash(place)
        out = {pet: c for (p, pet), c in self.counts.items() if p == here}
        for facts in PET_INFO.get().values():
            if squash(facts.home) == here:
                pet = clean_name(facts.name)
                out[pet] = out.get(pet, 0) + 1
        return out


def normalize_name(text, bases, threshold=0.75):
    """Fix OCR slips using the known pets, keeping the size/variant words.

    Returns (name, quality): 2 = known pet read cleanly, 1 = known pet after
    dropping junk in front, 0 = unknown (returned as read). Unknown real words in
    front (a new size like "STORM") are kept; only 1-2 letter scraps are dropped.
    The big banner is read accurately, so it uses a stricter threshold: a new pet
    like "SOLAR GECKO" must not be "corrected" into a known one like "SOLAR ROC"."""
    tokens = unstick_size(unglue(clean_name(text).split(), bases))
    if not tokens:
        return "", 0
    for start in range(len(tokens)):
        prefixes, rest = split_prefixes(tokens[start:])
        base = snap(" ".join(rest), bases, threshold) if rest else None
        if base:
            # Keep real-looking words in front (a mutation like FROST), drop OCR garbage.
            kept = [t for t in tokens[:start] if 3 <= len(squash(t)) <= 9 and not looks_messy(t)]
            return " ".join(kept + prefixes + [base]), (2 if start == 0 else 1)
    return " ".join(tokens), 0


def base_names(entries):
    """User list entries -> pet names (without size words) to add to KNOWN_BASES."""
    out = set()
    for e in entries:
        _, rest = split_prefixes(clean_name(e).split())
        name = " ".join(rest)
        if len(squash(name)) >= 4 and squash(name) not in NAME_PREFIXES:
            out.add(name)
    return out


def name_matches(entry, name):
    """Does a settings entry like 'SERAPH HYDRA' (any size) or 'COLOSSAL HALO LION' (that size
    only) match a pet name? Pet names are matched loosely, to survive small misreads; a size
    written in the entry must be in the name exactly (TITAN and GIANT look alike)."""
    sizes = [t for t in clean_name(entry).split() if t in NAME_PREFIXES]
    if sizes:
        words = clean_name(name).split()
        if not all(sz in words for sz in sizes):
            return False
        entry = " ".join(t for t in clean_name(entry).split() if t not in NAME_PREFIXES)
        if not squash(entry):
            return True  # just a size, e.g. "want: COLOSSAL"
        name = " ".join(t for t in words if t not in NAME_PREFIXES)
    e, n = squash(entry), squash(name)
    if not e or not n:
        return False
    if e == n:
        return True
    if re.search(r"(?<![A-Z])" + re.escape(clean_name(entry)) + r"(?![A-Z])", clean_name(name)):
        return True
    if len(e) >= 5 and ratio(e, n) >= 0.8:
        return True
    if len(e) >= 6 and len(n) > len(e):
        best = max(ratio(e, n[i:i + len(e)]) for i in range(len(n) - len(e) + 1))
        if best >= 0.86:
            return True
    return False


def place_matches(entry, place):
    a = squash(re.sub(r"^the\s+", "", entry, flags=re.I))
    b = squash(re.sub(r"^the\s+", "", place, flags=re.I))
    return bool(a) and (a == b or ratio(a, b) >= 0.8)


def stamp():
    return datetime.now().strftime("[%H:%M:%S]")


# --------------------------------------------------------------------------- OCR

@dataclass
class Word:
    text: str
    x: float
    y: float
    w: float
    h: float

    @property
    def cy(self):
        return self.y + self.h / 2

    @property
    def right(self):
        return self.x + self.w


class Ocr:
    """Windows' built-in text recognition (the same engine the Snipping Tool uses)."""

    def __init__(self):
        engine = None
        try:
            engine = OcrEngine.try_create_from_language(Language("en-US"))
        except Exception:
            pass
        if engine is None:
            engine = OcrEngine.try_create_from_user_profile_languages()
        if engine is None:
            sys.exit("Windows text recognition (OCR) is not available. Add English in "
                     "Settings > Time & language > Language & region, then try again.")
        self.engine = engine
        self.loop = asyncio.new_event_loop()

    async def _recognize(self, bmp):
        return await self.engine.recognize_async(bmp)

    def read(self, img):
        img = img.convert("RGBA")
        writer = DataWriter()
        writer.write_bytes(img.tobytes())
        bmp = SoftwareBitmap.create_copy_from_buffer(
            writer.detach_buffer(), BitmapPixelFormat.RGBA8, img.width, img.height, BitmapAlphaMode.PREMULTIPLIED)
        result = self.loop.run_until_complete(self._recognize(bmp))
        words = []
        for line in result.lines:
            for w in line.words:
                r = w.bounding_rect
                words.append(Word(w.text, r.x, r.y, r.width, r.height))
        return words


def group_rows(words):
    """Windows OCR splits a chat line wherever the text color changes; put it back together."""
    rows = []
    for w in sorted(words, key=lambda w: w.cy):
        for row in rows:
            ref_cy = sum(x.cy for x in row) / len(row)
            ref_h = max(x.h for x in row)
            if abs(ref_cy - w.cy) < 0.5 * max(ref_h, w.h):
                row.append(w)
                break
        else:
            rows.append([w])
    for row in rows:
        row.sort(key=lambda w: w.x)
    rows.sort(key=lambda r: sum(x.cy for x in r) / len(r))
    return rows


# --------------------------------------------------------------------------- image analysis

@dataclass
class Spawn:
    name: str
    color: str
    place: str
    confident: bool = False
    readings: list = field(default_factory=list)
    y: float = 0.0
    quality: int = 0            # 2 = known pet read cleanly (see normalize_name)
    place_known: bool = False   # the place matched one of KNOWN_PLACES
    source: str = "chat"        # "chat" or "banner"
    h: float = 0.0              # letter height (banners)
    cut_front: bool = False     # the start of the banner was hidden (by the chat window): the size may be missing

    @property
    def place_key(self):
        return squash(re.sub(r"^the\s+", "", self.place, flags=re.I))

    def label(self):
        return f"{self.name or '(unreadable name)'} [{self.color}] in {self.place}"


class Frame(list):
    """The spawn lines from one read of the chat, plus what the background behind them looked like."""

    def __init__(self, *a):
        super().__init__(*a)
        self.boxes = []
        self.backdrop = None
        self.backdrop_share = 0.0


def dilate(mask, radius):
    out = mask.copy()
    for d in range(1, radius + 1):
        out[:, d:] |= mask[:, :-d]
        out[:, :-d] |= mask[:, d:]
    tmp = out.copy()
    for d in range(1, radius + 1):
        out[d:, :] |= tmp[:-d, :]
        out[:-d, :] |= tmp[d:, :]
    return out


def local_background(lum, scale):
    """Brightness of the chat backdrop around each pixel.

    Bold dark names cover about half of their area, so a plain average or median
    lands on the letters. The 70th percentile of a ~70px window skips the dark
    letters and stays below the thinner white text."""
    h, w = lum.shape
    f = max(2, int(round(4 * scale)))
    small = Image.fromarray((lum * 255).astype(np.uint8)).resize((max(1, w // f), max(1, h // f)), Image.NEAREST)
    k = 17
    small = small.filter(ImageFilter.RankFilter(k, int(k * k * 0.7)))
    return np.asarray(small.resize((w, h), Image.BILINEAR), dtype=np.float32) / 255.0


_name_cache = {}


def read_name_by_color(ocr, rgb, near_bright, bg, x0, x1, y0, y1, color, bases):
    """Read a pet name by keeping only pixels of the name's own color.

    Dark names are dark gray (about 46) with a black outline on a gray backdrop:
    too little contrast for OCR as they are, but that exact gray runs down the
    middle of every letter stroke. Colored names can sit on top of busy things
    behind the chat (like the SHOP button). In both cases keeping only the name's
    color draws a clean copy of the letters on white."""
    P = rgb[y0:y1, x0:x1]
    h = y1 - y0
    if P.size == 0 or h < 6:
        return ""
    NB = near_bright[y0:y1, x0:x1]
    if color == "dark":
        px = P * 255.0
        mean = px.mean(-1)
        spread = px.max(-1) - px.min(-1)
        grayish = (spread <= 12) & ~NB
        # The chat backdrop can itself be dark gray (a solid chat background is
        # about 58); the letters' gray is the most common gray that ISN'T it.
        backdrop = float(np.median(bg[y0:y1, x0:x1])) * 255.0
        cand = grayish & (mean >= 25) & (mean <= 80) & (np.abs(mean - backdrop) >= 6)
        if cand.sum() < 20:
            return ""
        hist, edges = np.histogram(mean[cand], bins=np.arange(24, 82, 2))
        i = int(hist.argmax())
        fill = (edges[i] + edges[i + 1]) / 2
        room = max(4.0, abs(backdrop - fill) * 0.8)
        maps = [np.clip(1 - np.abs(mean - fill) / min(tol, room), 0, 1) * grayish for tol in (6, 9, 12)]
        lum = mean / 255.0
        nb = ~NB
        ink = float(np.percentile(lum[nb], 10)) if nb.sum() else 0.1
        backdrop = float(np.percentile(lum[nb], 80)) if nb.sum() else 0.4
        stretched = 1 - np.clip((lum - ink) / max(backdrop - ink, 0.05), 0, 1)
        stretched[NB] = 0.0
        plan = [(0, 1.0), (0, 1.5), (1, 1.5), (2, 1.0), (3, 1.0), (1, 1.0), (2, 1.5)]
        maps.append(stretched)
    else:
        val = P.max(-1)
        sat = (val - P.min(-1)) / np.maximum(val, 1e-6)
        if color == "white":
            core = (val > 0.7) & (sat < 0.12)
        else:  # bright colors, pastels, and deep colors like dark purple (68, 4, 172)
            core = (sat >= 0.12) & (val > 0.55) & ((sat > 0.6) | (val > 0.7))
        if core.sum() < 20:
            return ""
        target = np.median(P[core], axis=0)
        dist = np.sqrt(((P - target) ** 2).sum(-1))
        maps = [np.clip(1 - dist / tol, 0, 1) for tol in (0.2, 0.3)]
        plan = [(0, 1.0), (1, 1.0), (0, 1.5), (1, 1.5)]

    cols = np.nonzero((maps[0] > 0.5).sum(0) > max(1, 0.05 * h))[0]
    if len(cols) == 0:
        return ""
    # The name is the last run of letters before "appeared"; anything further left
    # after a big gap (chat border, leftovers of the "A") is not part of it.
    end = start = int(cols[-1])
    for x in cols[-2::-1]:
        if start - x > 0.7 * h:
            break
        start = int(x)
    xs = slice(max(0, start - 3), end + 4)

    key = (color, h, np.packbits(maps[0][:, xs][::2, ::2] > 0.5).tobytes())
    if key in _name_cache:
        return _name_cache[key]

    readings, result = [], ""
    for mi, s in plan:
        img = Image.fromarray((255 - maps[mi][:, xs] * 255).astype(np.uint8))
        if s != 1.0:
            img = img.resize((max(1, int(img.width * s)), max(1, int(img.height * s))), Image.BICUBIC)
        pad = max(12, img.height)
        canvas = Image.new("L", (img.width + 2 * pad, img.height + 2 * pad), 255)
        canvas.paste(img, (pad, pad))
        text = clean_name(" ".join(w.text for w in sorted(ocr.read(canvas.convert("RGB")), key=lambda w: w.x)))
        text = re.sub(r"^(AN?|4) (?=\S)", "", text)
        if normalize_name(text, bases)[1] == 2:
            result = text
            break
        if len(squash(text)) >= 3:
            readings.append(text)
    if not result and readings:
        votes = {}
        for t in readings:
            votes[squash(t)] = votes.get(squash(t), 0) + 1
        result = max(readings, key=lambda t: (votes[squash(t)], len(squash(t))))
    if len(_name_cache) > 400:
        _name_cache.clear()
    _name_cache[key] = result
    return result


HUE_BANDS = [("red", 0, 15), ("orange", 15, 45), ("yellow", 45, 70), ("green", 70, 165),
             ("blue", 165, 255), ("purple", 255, 285), ("pink", 285, 345), ("red", 345, 361)]


def classify_color(rgb, lum, sat, val, dark, bg):
    """Name color. Dark names are told apart by their exact dark-gray fill (about 46),
    which things behind the chat (like the SHOP button's dark border) don't have."""
    px255 = rgb * 255.0
    mean255 = px255.mean(-1)
    # Exactly the dark names' gray, and not the (possibly dark gray) chat backdrop.
    # Kept tight: letter outlines fading into a dark backdrop pass through nearby grays.
    fill = ((np.abs(mean255 - 46) <= 3) & ((px255.max(-1) - px255.min(-1)) <= 6)
            & (np.abs(mean255 - bg * 255.0) >= 6))
    colored = (sat >= 0.12) & (val > 0.6) & ((lum > bg + 0.05) | (sat > 0.6))  # incl. pastels
    strong = (sat > 0.5) & (val > 0.4)  # incl. deep colors like dark purple (68, 4, 172)
    white = (sat < 0.12) & (lum > bg + 0.3)
    n_fill, n_col, n_strong = int(fill.sum()), int(colored.sum()), int(strong.sum())
    n_white, n_dark = int(white.sum()), int(dark.sum())
    top = max(n_col, n_strong, n_white)
    if n_fill >= 15 and n_fill > top:
        return "dark"
    if top < 15:
        return "dark" if n_dark >= 15 else "white"
    if n_white > max(n_col, n_strong):
        return "white"
    px = rgb[colored | strong]
    r, g, b = px[:, 0], px[:, 1], px[:, 2]
    mx, mn = px.max(1), px.min(1)
    d = np.maximum(mx - mn, 1e-6)
    h = np.where(mx == r, (g - b) / d, np.where(mx == g, 2.0 + (b - r) / d, 4.0 + (r - g) / d))
    deg = (h * 60.0) % 360.0
    counts = {}
    for name, lo, hi in HUE_BANDS:
        counts[name] = counts.get(name, 0) + int(((deg >= lo) & (deg < hi)).sum())
    total = sum(counts.values()) or 1
    shares = sorted((c / total for c in counts.values()), reverse=True)
    if shares[0] < 0.55 and sum(1 for s in shares if s >= 0.12) >= 3:
        return "rainbow"
    return max(counts, key=counts.get)


APPEARED = re.compile(r"^app[eo]a?r[eo]d?$", re.I)


def is_appeared(text):
    t = re.sub(r"[^a-z]", "", text.lower())
    return bool(APPEARED.match(t)) or ratio(t, "appeared") >= 0.75


IN_WORDS = ("in", "ln", "ir", "im", "jn", "ih", "n", "i")


def drop_in(place_words):
    """Drop the 'in' of 'appeared in <PLACE>'."""
    if place_words and len(place_words[0].text) <= 3 and re.sub(r"[^a-z]", "", place_words[0].text.lower()) in IN_WORDS:
        return place_words[1:]
    return place_words


def clean_place(place_raw, known_places):
    """Returns (place, known)."""
    place = place_raw.split("!")[0]  # "The Tempest! $151B/s" -> "The Tempest"
    place = re.sub(r"[!|.,:;]+$", "", place).strip()
    m_the = re.search(r"The", place)
    if m_the and m_the.start() > 0:  # "ih4The-Nebula Drift" -> "The-Nebula Drift"
        place = place[m_the.start():]
    snapped = snap(place, known_places, 0.8) or snap_place_core(place, known_places)
    return (snapped or place), snapped is not None


def snap_place_core(place, known_places, threshold=0.7):
    """A looser second try that ignores 'The' and junk in front: 'The Nebulaprjtt',
    'ih4The-Nebula Döft', 'Thelow Breeze', 'Tilne Veil Clouds'. The places' own names
    are all very different from each other, so the best one must also clearly win."""
    s = squash(place)
    scores = []
    for k in known_places:
        core = squash(k)
        core = core[3:] if core.startswith("THE") else core
        if len(core) < 5:
            continue
        best = max((ratio(s[-n:], core) for n in range(max(3, len(core) - 2), len(core) + 3) if n <= len(s)),
                   default=0)
        scores.append((best, k))
    scores.sort(reverse=True)
    if scores and scores[0][0] >= threshold and (len(scores) == 1 or scores[0][0] - scores[1][0] >= 0.2):
        return scores[0][1]
    return None


def chat_readable(frame):
    """Can this read of the chat be trusted? While you're AFK, Roblox shows the chat with
    NO background, right on top of the game, and names come out garbled. Trust it when
    the solid background shows, or when most lines came out as known pets and places."""
    if not frame:
        return True
    b = getattr(frame, "backdrop", None)
    if b is not None and max(b) - min(b) <= 10 and sum(b) / 3 < 110 and frame.backdrop_share >= 0.25:
        return True
    clean = sum(1 for sp in frame if sp.quality >= 2 and sp.place_known)
    return clean >= 0.6 * len(frame)


def analyze(img, ocr, bases, known_places, debug=False):
    """Find every 'A <PET> appeared in <PLACE>!' line in a chat image, top to bottom."""
    img = img.convert("RGB")
    scale = 2.0 if img.height < 900 else (1.5 if img.height < 1400 else 1.0)
    big = img.resize((int(img.width * scale), int(img.height * scale)), Image.BICUBIC) if scale != 1 else img
    rgb = np.asarray(big, dtype=np.float32) / 255.0
    lum = rgb[..., 0] * 0.299 + rgb[..., 1] * 0.587 + rgb[..., 2] * 0.114
    val = rgb.max(-1)
    sat = np.where(val > 1e-6, (val - rgb.min(-1)) / np.maximum(val, 1e-6), 0.0)
    bg = local_background(lum, scale)

    # Mask of text that is DARKER than the chat backdrop (the dark pet names).
    # Black outlines around white/colored text are removed so only dark letters remain.
    bright = (lum > bg + 0.20) | (lum > 0.8) | ((sat > 0.45) & (val > 0.45))
    near_bright = dilate(bright, max(2, int(round(2.5 * scale))))
    dark = (lum < bg - np.maximum(0.06, 0.18 * bg)) & ~near_bright

    words_a = ocr.read(big)
    if debug:
        big.save(os.path.join(HERE, "debug_capture.png"))
        Image.fromarray(np.where(dark, 0, 255).astype(np.uint8)).save(os.path.join(HERE, "debug_dark_text.png"))

    rows = group_rows(words_a)
    spawns = Frame()
    for idx, row in enumerate(rows):
        a_idx = next((i for i, w in enumerate(row) if is_appeared(w.text)), None)
        if a_idx is None:
            continue
        appeared = row[a_idx]
        name_words = row[:a_idx]
        name_left = 0.0
        if name_words and (clean_name(name_words[0].text) in ("A", "AN", "AM", "4") or len(name_words[0].text) == 1):
            name_left = name_words[0].right + appeared.h * 0.15
            name_words = name_words[1:]
        elif name_words:
            name_left = max(0.0, name_words[0].x - appeared.h * 0.3)
        name_right = appeared.x
        top = min(w.y for w in row)
        bottom = max(w.y + w.h for w in row)
        pad = (bottom - top) * 0.25
        band_top, band_bottom = top - pad, bottom + pad

        place_words = drop_in(row[a_idx + 1:])
        place_raw = " ".join(w.text for w in place_words)
        # Long lines can wrap: "...appeared in The" / "Thunderhead!"
        if place_raw and not place_raw.rstrip().endswith("!") and idx + 1 < len(rows):
            nxt = rows[idx + 1]
            if not any(is_appeared(w.text) for w in nxt) and " ".join(w.text for w in nxt).rstrip().endswith("!"):
                place_raw += " " + " ".join(w.text for w in nxt)
        place, place_known = clean_place(place_raw, known_places)
        if not place:
            continue

        name_a = clean_name(" ".join(w.text for w in name_words))

        x0, x1 = int(max(0, name_left)), int(max(name_left + 1, name_right))
        y0, y1 = int(max(0, band_top)), int(min(big.height, band_bottom))
        if x1 - x0 >= 4 and y1 - y0 >= 4:
            sl = (slice(y0, y1), slice(x0, x1))
            color = classify_color(rgb[sl], lum[sl], sat[sl], val[sl], dark[sl], bg[sl])
        else:
            color = "white"

        # Second reading, isolating the name's own color - for dark names always,
        # for the others only when the normal reading isn't a clean known pet.
        name_b = ""
        if color == "dark" or normalize_name(name_a, bases)[1] < 2:
            ty0 = int(max(0, top - (bottom - top) * 0.1))
            ty1 = int(min(big.height, bottom + (bottom - top) * 0.05))
            name_b = read_name_by_color(ocr, rgb, near_bright, bg, x0, x1, ty0, ty1, color, bases)

        order = [name_b, name_a] if color == "dark" else [name_a, name_b]
        name, quality = "", -1
        for cand in order:
            norm, q = normalize_name(cand, bases)
            if norm and q > quality:
                name, quality = norm, q
        spawns.append(Spawn(name=name, color=color, place=place, confident=quality >= 1,
                            readings=[r for r in (name_a, name_b) if r], y=top / scale,
                            quality=max(quality, 0), place_known=place_known))
        spawns.boxes.append((int(max(0, name_left - appeared.h)), int(top), int(max(w.right for w in row)), int(bottom)))

    # How solid is the chat background behind these lines? (see Watcher.usable)
    if spawns.boxes:
        px = np.concatenate([(rgb[y0:y1, x0:x1] * 255).reshape(-1, 3) for x0, y0, x1, y1 in spawns.boxes])
        q = (px // 4).astype(np.int32)
        keys, counts = np.unique(q[:, 0] * 4096 + q[:, 1] * 64 + q[:, 2], return_counts=True)
        k = int(keys[counts.argmax()])
        mode = np.array([(k // 4096) * 4 + 2, ((k // 64) % 64) * 4 + 2, (k % 64) * 4 + 2], dtype=np.float32)
        spawns.backdrop = tuple(int(v) for v in mode)
        spawns.backdrop_share = float((np.abs(px - mode).max(1) <= 6).mean())
    return spawns


# --------------------------------------------------------------------------- the big spawn banner

BANNER_BAND = (0.04, 0.50)  # the part of the window's height where spawn banners show
BANNER_SNAP = 0.8           # how close a banner read must be to a known pet to be corrected to it


class BannerRead(list):
    """The banners found in one frame, plus every word seen in the top half of the window."""
    words = ()
    top = 0


def plain_tokens(text):
    return [squash(t) for t in clean_name(text).split() if len(squash(t)) >= 3]


def looks_messy(text):
    """OCR junk rather than a real (maybe new) pet name: scraps, no vowels, stray apostrophes."""
    if not plain_tokens(text):
        return True
    for t in clean_name(text).split():
        s = squash(t)
        if len(s) < 3 or not re.search(r"[AEIOUY]", s) or "'" in t.strip("'") or t.startswith("'"):
            return True
    return False


def agrees_with(plain, other):
    """Every real word of the plain read shows up in the other read."""
    others = plain_tokens(other)
    return all(max((ratio(t, o) for o in others), default=0) >= 0.75 for t in plain_tokens(plain))


def hue_degrees(px):
    r, g, b = px[:, 0], px[:, 1], px[:, 2]
    mx, mn = px.max(1), px.min(1)
    d = np.maximum(mx - mn, 1e-6)
    h = np.where(mx == r, (g - b) / d, np.where(mx == g, 2.0 + (b - r) / d, 4.0 + (r - g) / d))
    return (h * 60.0) % 360.0


def classify_banner_color(rgb, x0, x1, y0, y1):
    """Color of a pet name in the banner. The letters sit right on top of the game, so
    compare the name's colors with the game just above and below it: whatever the
    name has a lot more of is the letters' own color."""
    H = rgb.shape[0]
    h = max(4, y1 - y0)
    name = rgb[y0:y1, x0:x1].reshape(-1, 3)
    ref = np.concatenate([rgb[max(0, y0 - h // 2):max(0, y0 - h // 8), x0:x1].reshape(-1, 3),
                          rgb[min(H, y1 + h // 8):min(H, y1 + h // 2), x0:x1].reshape(-1, 3)])

    def shares(px):
        out = {k: 0.0 for k in ["dark", "white"] + [n for n, _, _ in HUE_BANDS]}
        if len(px) == 0:
            return out
        mx, mn = px.max(1), px.min(1)
        mean, spread = px.mean(1), mx - mn
        out["dark"] = float(((mean >= 0.13) & (mean <= 0.26) & (spread <= 0.05)).mean())
        out["white"] = float(((mn > 0.80) & (spread < 0.12)).mean())
        colored = (spread / np.maximum(mx, 1e-6) >= 0.35) & (mx >= 0.35)
        deg = hue_degrees(px)
        for n, lo, hi in HUE_BANDS:
            out[n] += float((colored & (deg >= lo) & (deg < hi)).mean())
        return out

    a, b = shares(name), shares(ref)
    extra = {k: a[k] - b[k] for k in a}
    hues = {k: v for k, v in extra.items() if k not in ("dark", "white")}
    best = max(hues, key=hues.get)
    if extra["dark"] >= 0.08 and extra["dark"] >= hues[best]:
        return "dark"
    if sum(1 for v in hues.values() if v >= 0.05) >= 3:
        return "rainbow"
    if hues[best] >= 0.06:
        return best
    return "white"


def banner_rows(words, W, min_h):
    """[(appeared word, words of its line)] for each banner-looking line, top to bottom."""
    out, used = [], set()
    for a in sorted((w for w in words if w.h >= min_h and is_appeared(w.text)), key=lambda w: w.y):
        if id(a) in used:
            continue
        row = sorted((w for w in words if abs(w.cy - a.cy) < 0.45 * a.h and 0.55 * a.h <= w.h <= 1.5 * a.h),
                     key=lambda w: w.x)
        used.update(id(w) for w in row)
        # Bits of chat that OCR glued onto the line sit far to the left of it.
        while row[0] is not a and row[1].x - row[0].right > 1.2 * a.h:
            row = row[1:]
        heights = sorted(w.h for w in row)
        # Chat lines start at the window's left edge; banners are centered.
        center = (row[0].x + row[-1].right) / 2
        if row[0].x < W * 0.06 or not W * 0.3 <= center <= W * 0.7 or heights[len(heights) // 2] < min_h:
            continue
        if row[0] is a and a.x < W * 0.35:  # no name read: only trust it near the middle
            continue
        out.append((a, row))
    return out


def read_banner_name_by_color(ocr, rgb, x0, x1, y0, y1, ref_rows, bases):
    """Read a banner name by keeping only its letters' own color (for names whose fill is
    about as dark as their outline, like dark purple on black). Returns (name, quality)."""
    region = rgb[y0:y1, x0:x1]
    ref = rgb[ref_rows, x0:x1]
    if region.size == 0:
        return "", -1
    q_name = (region.reshape(-1, 3) * 7.99).astype(np.int32)
    q_ref = (ref.reshape(-1, 3) * 7.99).astype(np.int32) if ref.size else np.zeros((0, 3), np.int32)
    key = lambda q: q[:, 0] * 64 + q[:, 1] * 8 + q[:, 2]
    n_name = np.bincount(key(q_name), minlength=512) / max(1, len(q_name))
    n_ref = np.bincount(key(q_ref), minlength=512) / max(1, len(q_ref))
    extra = n_name - n_ref
    best_name, best_q = "", -1
    flat = region.reshape(-1, 3)
    for k in np.argsort(-extra)[:4]:
        if extra[k] < 0.03:
            break
        target = flat[key(q_name) == k].mean(0)
        dist = np.sqrt(((region - target) ** 2).sum(-1))
        mask = dist < 0.16
        if mask.mean() < 0.04:
            continue
        pad = max(4, (y1 - y0) // 3)
        img = np.full((y1 - y0 + 2 * pad, x1 - x0 + 2 * pad), 255, np.uint8)
        img[pad:pad + y1 - y0, pad:pad + x1 - x0] = np.where(mask, 0, 255)
        text = clean_name(" ".join(w.text for w in ocr.read(Image.fromarray(img).convert("RGB"))))
        if text.startswith("A ") and len(text) > 2:
            text = text[2:]
        name, q = normalize_name(text, bases, BANNER_SNAP)
        if name and q > best_q:
            best_name, best_q = name, q
            if q == 2:
                break
    return best_name, best_q


def read_banner(full, ocr, bases, known_places):
    """The big 'A <PET> appeared in <PLACE>!' banner the game flashes across the top of
    the screen. Its big outlined letters read far more reliably than the chat, which has
    no background while you're AFK. When several pets spawn together the banners stack;
    each one comes back as its own Spawn, top to bottom."""
    full = full.convert("RGB")
    W, H = full.size
    top = int(H * BANNER_BAND[0])
    band = full.crop((0, top, W, int(H * BANNER_BAND[1])))
    rgb = np.asarray(band, dtype=np.float32) / 255.0
    min_h = max(14.0, H * 0.02)  # banner letters are about twice the chat's size
    words = ocr.read(band)

    # 1) Where are the banner lines? Anything with a big "appeared", or 2+ big words in a
    #    row (in case "appeared" itself was missed when banners are stacked).
    def span(row):
        return [min(w.y for w in row), max(w.y + w.h for w in row), row[0].x, row[-1].right]

    spans = [span(row) for _, row in banner_rows(words, W, min_h)]
    for row in group_rows([w for w in words if w.h >= min_h]):
        if len(row) >= 2 and row[0].x >= W * 0.06 and W * 0.25 <= (row[0].x + row[-1].right) / 2 <= W * 0.75:
            spans.append(span(row))
    spans.sort()
    merged = []
    for sp_ in spans:
        if merged and sp_[0] < merged[-1][1] - 0.4 * (sp_[1] - sp_[0]):
            m = merged[-1]
            merged[-1] = [m[0], max(m[1], sp_[1]), min(m[2], sp_[2]), max(m[3], sp_[3])]
        else:
            merged.append(sp_)

    # 2) Read each line a few ways and keep the cleanest: as seen in the whole area, and
    #    on its own (stacked banners and the chat beside them can confuse a read of the
    #    whole area). Banners are centered, so a line's full width is the part we saw,
    #    mirrored around the middle of the window.
    stage1 = banner_rows(words, W, min_h)
    spawns = BannerRead()
    spawns.words, spawns.top = words, top
    for y0, y1, xl, xr in merged:
        h = y1 - y0
        mid = (y0 + y1) / 2
        s0, s1 = int(max(0, y0 - 0.3 * h)), int(min(band.height, y1 + 0.3 * h))
        candidates = [r for r in stage1 if y0 - 0.2 * h <= r[0].cy <= y1 + 0.2 * h]
        for c0, c1 in ((min(xl, W - xr) - 1.5 * h, max(xr, W - xl) + 1.5 * h), (xl - 2.5 * h, xr + 1.5 * h)):
            c0, c1 = int(max(0, c0)), int(min(W, c1))
            strip_words = ocr.read(band.crop((c0, s0, c1, s1)))
            for w in strip_words:  # back to the band's coordinates
                w.x += c0
                w.y += s0
            rows = banner_rows(strip_words, W, min_h)
            if rows:
                candidates.append(min(rows, key=lambda r: abs(r[0].cy - mid)))
        best = None
        for a, row in candidates:
            sp = parse_banner_row(a, row, W, rgb, bases, known_places)
            if sp and (best is None or (sp.quality, sp.place_known, len(squash(sp.name))) >
                       (best[0].quality, best[0].place_known, len(squash(best[0].name)))):
                best = (sp, a, row)
        if best is None:
            continue
        sp, a, row = best
        # The name's own color; if its text still isn't a clean known pet, read it again
        # keeping only that color.
        nx0, nx1, ny0, ny1 = banner_name_box(a, row, W, band.height)
        if nx1 - nx0 >= 4 and ny1 - ny0 >= 4:
            sp.color = classify_banner_color(rgb, nx0, nx1, ny0, ny1)
            plain = sp.readings[0] if sp.readings else ""
            messy = looks_messy(plain)
            if sp.quality < 2 and (messy or sp.quality < 1):
                ref_rows = np.r_[max(0, s0 - 4):max(0, ny0 - 2), min(band.height, ny1 + 2):min(band.height, s1 + 4)]
                name_c, q_c = read_banner_name_by_color(ocr, rgb, nx0, nx1, ny0, ny1, ref_rows, bases)
                if name_c:
                    sp.readings.append(name_c)
                # A clean plain read of a new pet beats a "known pet" the color read was
                # corrected to - unless the two agree.
                if name_c and (q_c > sp.quality or not sp.name) and (messy or agrees_with(plain, name_c)):
                    sp.name, sp.quality, sp.confident = name_c, max(q_c, 0), q_c >= 1
        sp.y, sp.h = top + a.y, a.h
        if not any(abs(sp.y - o.y) < 0.5 * a.h for o in spawns):
            spawns.append(sp)
    return spawns


ARTICLES = ("A", "AN", "AM", "4")


# When the chat window is open it covers the left end of long banners, and the size goes
# missing: 'A BIG FEATHERED SERPENT' reads as 'FEATHERED SERPENT'. Banners are centered, so
# a line starts where its end ('...!') is, mirrored. Measured on real banners, in letter
# heights: the name starts about 1.0 after the start ('A '), 1.7 after 'An '; with a size
# word hidden (sizes always take 'A') it's 3 or more.
CUT_GAP = 2.7
LETTER_W = 0.62   # a banner letter is about this wide, in letter heights


def size_from_tail(token, gap, bases):
    """'SAL' at the covered start of a banner is what's left of 'COLOSSAL'."""
    t = squash(token)
    if len(t) < 2 or t in NAME_PREFIXES or gap < 1.3 or any(t in b.split() for b in bases):
        return None
    fits = [p for p in NAME_PREFIXES if p.endswith(t)]
    if len(fits) != 1 or gap - LETTER_W * (len(fits[0]) - len(t)) < 0.5:
        return None  # more than one size ends like that, or there's no room for the rest of it
    return fits[0]


def parse_banner_row(a, row, W, rgb, bases, known_places):
    i = row.index(a)
    name_words, place_words = row[:i], drop_in(row[i + 1:])
    article = bool(name_words) and clean_name(name_words[0].text) in ARTICLES
    if article:
        name_words = name_words[1:]
    place, place_known = clean_place(" ".join(w.text for w in place_words), known_places)
    if not place:
        return None
    tokens = [clean_name(w.text) for w in name_words]
    cut, partial = False, False
    if not article and name_words and row[-1].text.rstrip().endswith("!"):
        gap = (name_words[0].x - (W - row[-1].right)) / a.h
        size = size_from_tail(tokens[0], gap, bases) if len(tokens) > 1 else None
        if size:
            gap -= LETTER_W * (len(size) - len(squash(tokens[0])))
            tokens[0] = size
        cut = gap > CUT_GAP
        partial = cut and not size and gap > CUT_GAP + LETTER_W  # it likely starts mid-word
    name_raw = clean_name(" ".join(tokens))
    name, quality = normalize_name(name_raw, bases, BANNER_SNAP)
    words = name.split()
    if partial and quality == 0 and len(words) > 1 and words[0] not in NAME_PREFIXES:
        name = " ".join(words[1:])  # what we saw of the first word is only its end ('N FALCON')
    return Spawn(name=name, color="white", place=place, confident=quality >= 1,
                 readings=[name_raw] if name_raw else [], quality=max(quality, 0),
                 place_known=place_known, source="banner", cut_front=cut)


def banner_name_box(a, row, W, band_h):
    """Where the pet name is: between the 'A'/'An' and 'appeared'. If OCR missed the start
    of the line, the banner's left end is its right end mirrored (banners are centered)."""
    i = row.index(a)
    article = next((w for w in row[:i] if clean_name(w.text) in ARTICLES), None)
    if article:
        nx0 = article.right + 2
    else:
        nx0 = row[0].x if i > 0 else a.x - 12 * a.h
        if row[-1].text.rstrip().endswith("!"):
            nx0 = min(nx0, W - row[-1].right)
    ny0 = min(w.y for w in row) - 0.05 * a.h
    ny1 = a.y + 0.8 * a.h
    return int(max(0, nx0)), int(max(0, a.x - 2)), int(max(0, ny0)), int(min(band_h, ny1))


# --------------------------------------------------------------------------- pet pictures

def index_is_open(words):
    """The in-game Index lists every place with an 'N/M found' under it."""
    return sum(1 for w in words if re.search(r"f[o0]un[dc]", w.text.lower())) >= 2


def merge_boxes(boxes, along):
    """Join pieces of one card that its picture split apart (a wide pet can cut the white
    in two). along=1: pieces above each other, along=0: side by side."""
    changed = True
    while changed:
        changed = False
        for i in range(len(boxes)):
            for j in range(i + 1, len(boxes)):
                a, b = boxes[i], boxes[j]
                ax0, ax1 = (a[0], a[2]) if along else (a[1], a[3])
                bx0, bx1 = (b[0], b[2]) if along else (b[1], b[3])
                overlap = min(ax1, bx1) - max(ax0, bx0)
                if overlap < 0.7 * min(ax1 - ax0, bx1 - bx0):
                    continue
                m = (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))
                w, h = m[2] - m[0], m[3] - m[1]
                gap = (max(a[1], b[1]) - min(a[3], b[3])) if along else (max(a[0], b[0]) - min(a[2], b[2]))
                if gap <= 0.5 * (w if along else h) and 0.7 <= h / w <= 1.15:
                    boxes[i] = m
                    del boxes[j]
                    changed = True
                    break
            if changed:
                break
    return boxes


def find_index_cards(full):
    """The white pet cards of the in-game Index: [(x0, y0, x1, y1)] of each card's white part."""
    W, H = full.size
    a = np.asarray(full.convert("RGB"))
    cell = 6
    gh, gw = H // cell, W // cell
    white = a[:gh * cell, :gw * cell].min(axis=2) >= 230
    g = white.reshape(gh, cell, gw, cell).mean(axis=(1, 3)) >= 0.85
    seen = np.zeros_like(g)
    boxes = []
    for cy, cx in zip(*np.nonzero(g)):
        if seen[cy, cx]:
            continue
        stack, n = [(cy, cx)], 0
        seen[cy, cx] = True
        y0 = y1 = cy
        x0 = x1 = cx
        while stack:
            y, x = stack.pop()
            n += 1
            y0, y1, x0, x1 = min(y0, y), max(y1, y), min(x0, x), max(x1, x)
            for ny, nx in ((y + 1, x), (y - 1, x), (y, x + 1), (y, x - 1)):
                if 0 <= ny < gh and 0 <= nx < gw and g[ny, nx] and not seen[ny, nx]:
                    seen[ny, nx] = True
                    stack.append((ny, nx))
        if n >= 6:
            boxes.append((x0 * cell, y0 * cell, (x1 + 1) * cell, (y1 + 1) * cell))
    boxes = merge_boxes(merge_boxes(boxes, 1), 0)
    # Cards are about square (the white part is a little shorter than wide), all one size.
    boxes = [b for b in boxes if 0.035 * W <= b[2] - b[0] <= 0.13 * W and 0.7 <= (b[3] - b[1]) / (b[2] - b[0]) <= 1.15]
    if len(boxes) >= 3:
        mw = float(np.median([b[2] - b[0] for b in boxes]))
        boxes = [b for b in boxes if 0.88 * mw <= b[2] - b[0] <= 1.12 * mw and b[3] - b[1] <= 1.1 * mw]
    return boxes


def read_card_name(full, box, ocr):
    """The name printed across the top of an Index card: (text, top y of the text) or ('', None)."""
    x0, y0, x1, y1 = box
    w = x1 - x0
    cx0, cx1 = int(max(0, x0 - 0.4 * w)), int(min(full.width, x1 + 0.4 * w))
    cy0, cy1 = int(max(0, y0 - 0.3 * w)), int(min(full.height, y0 + 0.3 * w))
    crop = full.crop((cx0, cy0, cx1, cy1))
    k = 3
    words = ocr.read(crop.resize((crop.width * k, crop.height * k), Image.LANCZOS))
    # Only this card's name: words centered over the card (the strip also catches the
    # names on the cards beside it), and not the "ONLY HERE" tag of the card above.
    words = [t for t in words if squash(t.text) not in ("ONLY", "HERE", "ONLYHERE")
             and x0 - 0.12 * w <= cx0 + (t.x + t.w / 2) / k <= x1 + 0.12 * w]
    rows = [r for r in group_rows(words) if squash(" ".join(t.text for t in r))]
    if not rows:
        return "", None
    row = max(rows, key=lambda r: len(squash(" ".join(t.text for t in r))))
    if row[0].x < 2 * k or row[-1].right > crop.width * k - 2 * k:
        return "", None  # runs off the strip: we'd only have part of the name
    return clean_name(" ".join(t.text for t in row)), cy0 + min(t.y for t in row) / k


class PetPictures:
    """One picture per pet in the pet_pictures folder, saved from the in-game Index (you can
    also drop your own in there, named like 'STAR RAY.png')."""

    def __init__(self, folder=PICTURES_DIR):
        self.folder = folder
        self.pending = {}
        self._names = []
        self._checked = 0.0

    def names(self):
        if time.time() - self._checked > 20:
            self._checked = time.time()
            try:
                self._names = sorted(os.path.splitext(f)[0].upper() for f in os.listdir(self.folder)
                                     if f.lower().endswith((".png", ".jpg", ".jpeg", ".webp")))
            except OSError:
                self._names = []
        return self._names

    def path(self, name):
        for ext in (".png", ".jpg", ".jpeg", ".webp"):
            p = os.path.join(self.folder, name + ext)
            if os.path.exists(p):
                return p
        return None

    def find(self, name):
        """The picture for a spawn like 'TITAN SOLAR GECKO' (any size), or None."""
        if not name:
            return None
        names = self.names()
        by_key = {squash(n): n for n in names if squash(n)}
        key = tail_match(name, by_key)
        pick = by_key[key] if key else snap(base_of(name), names, 0.8)
        return self.path(pick) if pick else None

    def learn(self, full, ocr, bases):
        """Save a picture of each pet card on screen that we don't have yet. Returns their names."""
        saved = []
        known = set(self.names())
        for box in find_index_cards(full):
            text, text_top = read_card_name(full, box, ocr)
            if not text:
                continue
            name, q = normalize_name(text, bases, BANNER_SNAP)
            if q < 1:
                # A pet we've never seen: only if it reads like a real name, the same way twice.
                if looks_messy(text) or "?" in text:
                    continue
                self.pending[text] = self.pending.get(text, 0) + 1
                if self.pending[text] < 2:
                    continue
            name = re.sub(r"[^A-Z ]", "", base_of(name)).strip()
            if len(name) < 3 or name in known:
                continue
            x0, y0, x1, y1 = box
            w = x1 - x0
            top = min(y0, text_top) - 0.06 * w
            pic = full.crop((int(max(0, x0 - 0.1 * w)), int(max(0, top)),
                             int(min(full.width, x1 + 0.1 * w)), int(min(full.height, y1 + 0.1 * w))))
            try:
                os.makedirs(self.folder, exist_ok=True)
                pic.save(os.path.join(self.folder, name + ".png"))
            except OSError as e:
                print(f"  ! could not save a picture of {name}: {e}")
                continue
            known.add(name)
            saved.append(name)
        if saved:
            self._checked = 0.0
        return saved


@dataclass
class PetFacts:
    name: str      # as written in pet_info.txt, e.g. "Celestial Lóng"
    ability: str
    home: str      # the place it's listed under, e.g. "The Summit Crown"


class PetInfo:
    """pet_info.txt: a place on its own line, then 'Pet name - what its ability does' lines."""

    def __init__(self, path=PET_INFO_FILE):
        self.path = path
        self.mtime = None
        self.pets = {}
        self.place_names = []

    def get(self):
        try:
            mtime = os.path.getmtime(self.path)
        except OSError:
            return self.pets
        if mtime != self.mtime:
            self.mtime = mtime
            pets, places, home = {}, [], ""
            try:
                with open(self.path, encoding="utf-8-sig") as f:
                    lines = f.read().splitlines()
            except OSError:
                return self.pets
            for raw in lines:
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                m = re.match(r"^([^-]+?)\s*-\s*(.+)$", line)
                if m and squash(m.group(1)):
                    pets[squash(m.group(1))] = PetFacts(m.group(1).strip(), m.group(2).strip(), home)
                else:
                    name = fold(line).strip().title()
                    home = name if name.startswith("The ") else "The " + name
                    places.append(home)
            self.pets, self.place_names = pets, places
        return self.pets

    def names(self):
        return [clean_name(p.name) for p in self.get().values()]

    def places(self):
        self.get()
        return self.place_names

    def find(self, name):
        """The facts for a spawn like 'FROST BIG MOON WYRM' (any size or mutation), or None."""
        pets = self.get()
        if not squash(name or "") or not pets:
            return None
        key = tail_match(name, pets) or snap(base_of(name), list(pets), 0.8)
        return pets[key] if key else None


def tail_match(name, keys):
    """The longest of keys (squashed pet names) that the name ends with, word for word:
    'FROST BIG MOON WYRM' -> 'MOONWYRM' (but 'SNOWL' isn't an 'OWL')."""
    words = clean_name(name).split()
    hits = [squash(" ".join(words[-k:])) for k in range(1, len(words) + 1)]
    hits = [h for h in hits if h in keys]
    return max(hits, key=len) if hits else None


PET_INFO = PetInfo()


def jpeg_bytes(img, width=1280):
    if img.width > width:
        img = img.resize((width, round(img.height * width / img.width)), Image.LANCZOS)
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "JPEG", quality=82)
    return buf.getvalue()


# --------------------------------------------------------------------------- new-message tracking

def same_spawn(a, b):
    if a.place_key != b.place_key and ratio(a.place_key, b.place_key) < 0.75:
        return False
    if a.confident and b.confident:
        return ratio(squash(a.name), squash(b.name)) >= 0.8
    if a.color == b.color:
        return True
    return not a.name or not b.name  # one name unreadable: can't tell them apart


def new_rows(history, frame):
    """Rows of `frame` that come after the part of the chat we have already seen.

    The chat only ever adds lines at the bottom, so line up what is on screen
    with what we saw before and return whatever hangs off the end.
    """
    n, m = len(frame), len(history)
    if m == 0:
        return list(frame)
    eq = [[same_spawn(frame[i], history[j]) for j in range(m)] for i in range(n)]
    dp = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            best = max(dp[i - 1][j], dp[i][j - 1])
            if eq[i - 1][j - 1]:
                best = max(best, dp[i - 1][j - 1] + 1)
            dp[i][j] = best
    i, j, last = n, m, -1
    while i > 0 and j > 0:
        if dp[i - 1][j] == dp[i][j]:
            i -= 1
        elif eq[i - 1][j - 1] and dp[i - 1][j - 1] + 1 == dp[i][j]:
            last = max(last, i - 1)
            i -= 1
            j -= 1
        else:
            j -= 1
    return list(frame[last + 1:])


class Tracker:
    """Decides which chat lines are new. A line must show up in two reads in a row,
    so a single bad read never causes an alert."""

    def __init__(self):
        self.history = None
        self.pending = []
        self.empty_reads = 0

    def update(self, frame):
        """Returns (new_spawns, baseline_spawns)."""
        if not frame:
            self.empty_reads += 1
            return [], []
        if self.history is None:
            # Everything in the chat the first time we can read it counts as old: new
            # spawns are caught by the banner, which can't be "old".
            self.history = list(frame)
            return [], list(frame)
        fresh = new_rows(self.history, frame)
        if not fresh:
            self.pending = []
            return [], []
        if len(fresh) == len(self.pending) and all(same_spawn(a, b) for a, b in zip(fresh, self.pending)):
            self.pending = []
            self.history = (self.history + fresh)[-80:]
            return fresh, []
        self.pending = fresh
        return [], []


# --------------------------------------------------------------------------- Roblox window capture

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
user32.EnumWindows.argtypes = [WNDENUMPROC, wt.LPARAM]
user32.IsWindowVisible.argtypes = [wt.HWND]
user32.IsIconic.argtypes = [wt.HWND]
user32.GetWindowTextLengthW.argtypes = [wt.HWND]
user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.GetClientRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.ClientToScreen.argtypes = [wt.HWND, ctypes.POINTER(wt.POINT)]
user32.GetDC.argtypes = [wt.HWND]
user32.GetDC.restype = wt.HDC
user32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
user32.PrintWindow.argtypes = [wt.HWND, wt.HDC, wt.UINT]
user32.PrintWindow.restype = wt.BOOL
gdi32.CreateCompatibleDC.argtypes = [wt.HDC]
gdi32.CreateCompatibleDC.restype = wt.HDC
gdi32.CreateCompatibleBitmap.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int]
gdi32.CreateCompatibleBitmap.restype = wt.HBITMAP
gdi32.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
gdi32.SelectObject.restype = wt.HGDIOBJ
gdi32.DeleteObject.argtypes = [wt.HGDIOBJ]
gdi32.DeleteDC.argtypes = [wt.HDC]
gdi32.GetDIBits.argtypes = [wt.HDC, wt.HBITMAP, wt.UINT, wt.UINT, ctypes.c_void_p, ctypes.c_void_p, wt.UINT]
kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
kernel32.OpenProcess.restype = wt.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
kernel32.CloseHandle.argtypes = [wt.HANDLE]
kernel32.SetThreadExecutionState.argtypes = [wt.DWORD]
kernel32.SetThreadExecutionState.restype = wt.DWORD
kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.LPCWSTR]
kernel32.CreateMutexW.restype = wt.HANDLE
kernel32.CreateEventW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.BOOL, wt.LPCWSTR]
kernel32.CreateEventW.restype = wt.HANDLE
kernel32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
kernel32.WaitForSingleObject.restype = wt.DWORD
kernel32.SetEvent.argtypes = [wt.HANDLE]
kernel32.ResetEvent.argtypes = [wt.HANDLE]
kernel32.GetConsoleWindow.restype = wt.HWND
kernel32.GetStdHandle.restype = wt.HANDLE
kernel32.GetConsoleMode.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
kernel32.SetConsoleMode.argtypes = [wt.HANDLE, wt.DWORD]

REPLACED_EXIT_CODE = 3  # 'Start Pet Alert.bat' closes the window quietly on this


class OneCopy:
    """Only one Pet Alert may run: two would post every spawn twice. A newly started copy
    asks the one already running to close, then takes over."""

    def __init__(self):
        self.stop = kernel32.CreateEventW(None, True, False, STOP_EVENT)
        self.quit = kernel32.CreateEventW(None, True, False, QUIT_EVENT)
        self.mutex = kernel32.CreateMutexW(None, False, MUTEX_NAME)
        if kernel32.WaitForSingleObject(self.mutex, 0) not in (0, 0x80):  # 0x80: the old one crashed
            print("Pet Alert is already running in another window - closing that one, "
                  "so spawns aren't posted twice...")
            kernel32.SetEvent(self.stop)
            if kernel32.WaitForSingleObject(self.mutex, 30000) not in (0, 0x80):
                sys.exit("The other Pet Alert window didn't close. Close it yourself, then start me again.")
            print("Done - this is the only Pet Alert running now.\n")
        kernel32.ResetEvent(self.stop)
        kernel32.ResetEvent(self.quit)

    def replaced(self):
        return kernel32.WaitForSingleObject(self.stop, 0) == 0

    def quit_requested(self):
        return kernel32.WaitForSingleObject(self.quit, 0) == 0


HAS_CONSOLE = bool(kernel32.GetConsoleWindow())
ANSI = re.compile(r"\x1b\[[0-9;]*m")


class RunLog:
    """Copies everything printed into pet_alert_log.txt (minus the console colors), so the
    Pet Alert app can show it - also when Pet Alert runs in the background with no window."""

    LIMIT = 2_000_000
    encoding = "utf-8"
    f = None  # one file for stdout and stderr together

    def __init__(self, stream):
        self.stream = stream
        if RunLog.f is None:
            RunLog.f = open(RUN_LOG_FILE, "a", encoding="utf-8")

    def write(self, text):
        if self.stream is not None:
            try:
                self.stream.write(text)
            except (OSError, ValueError, UnicodeError):
                pass
        try:
            RunLog.f.write(ANSI.sub("", text))
            RunLog.f.flush()
            if RunLog.f.tell() > self.LIMIT:  # start over, keeping the previous part as .old
                RunLog.f.close()
                try:
                    os.replace(RUN_LOG_FILE, RUN_LOG_FILE + ".old")
                except OSError:
                    pass
                RunLog.f = open(RUN_LOG_FILE, "w", encoding="utf-8")
        except (OSError, ValueError):
            pass
        return len(text)

    def flush(self):
        if self.stream is not None:
            try:
                self.stream.flush()
            except (OSError, ValueError):
                pass

    def isatty(self):
        return HAS_CONSOLE


def start_run_log():
    try:
        open(RUN_LOG_FILE, "w", encoding="utf-8").close()  # a fresh log for each start
    except OSError:
        return
    sys.stdout = RunLog(sys.stdout)
    sys.stderr = RunLog(sys.stderr)


def enable_console_colors():
    """Colored text in the console (no-op without one; never opens a window)."""
    if HAS_CONSOLE:
        h = kernel32.GetStdHandle(-11)
        mode = wt.DWORD()
        if kernel32.GetConsoleMode(h, ctypes.byref(mode)):
            kernel32.SetConsoleMode(h, mode.value | 0x0004)


def write_status(**fields):
    """pet_alert_status.json: what's going on, for the Pet Alert app."""
    fields.update(pid=os.getpid(), beat=time.time())
    tmp = STATUS_FILE + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(fields, f)
        os.replace(tmp, STATUS_FILE)
    except OSError:
        pass


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG), ("biPlanes", wt.WORD),
                ("biBitCount", wt.WORD), ("biCompression", wt.DWORD), ("biSizeImage", wt.DWORD),
                ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG), ("biClrUsed", wt.DWORD),
                ("biClrImportant", wt.DWORD)]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wt.DWORD * 3)]


def set_dpi_aware():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass


def set_keep_awake(on):
    """Keep the PC and screen awake while this program runs (undone when it exits)."""
    ES_CONTINUOUS, ES_SYSTEM_REQUIRED, ES_DISPLAY_REQUIRED = 0x80000000, 0x1, 0x2
    flags = ES_CONTINUOUS | (ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED if on else 0)
    kernel32.SetThreadExecutionState(flags)


def process_name(pid):
    h = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wt.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value).lower()
    finally:
        kernel32.CloseHandle(h)
    return ""


def find_roblox_window():
    found = []

    def callback(hwnd, _):
        if not user32.IsWindowVisible(hwnd):
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        if buf.value != "Roblox":
            return True
        pid = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        pname = process_name(pid.value)
        if "roblox" in pname or pname in ("applicationframehost.exe", "windows10universal.exe"):
            rect = wt.RECT()
            user32.GetClientRect(hwnd, ctypes.byref(rect))
            found.append((rect.right * rect.bottom, hwnd))
        return True

    user32.EnumWindows(WNDENUMPROC(callback), 0)
    if not found:
        return None
    return max(found)[1]


def client_rect(hwnd):
    rect = wt.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(rect))
    pt = wt.POINT(0, 0)
    user32.ClientToScreen(hwnd, ctypes.byref(pt))
    return pt.x, pt.y, rect.right, rect.bottom


def grab_window(hwnd, w, h):
    """Copy the window's picture even when other windows cover it (not when minimized)."""
    hdc = user32.GetDC(hwnd)
    if not hdc:
        return None
    mdc = gdi32.CreateCompatibleDC(hdc)
    bmp = gdi32.CreateCompatibleBitmap(hdc, w, h)
    old = gdi32.SelectObject(mdc, bmp)
    try:
        if not user32.PrintWindow(hwnd, mdc, 3):  # PW_CLIENTONLY | PW_RENDERFULLCONTENT
            return None
        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = w
        bmi.bmiHeader.biHeight = -h
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        buf = ctypes.create_string_buffer(w * h * 4)
        if not gdi32.GetDIBits(mdc, bmp, 0, h, buf, ctypes.byref(bmi), 0):
            return None
        return Image.frombuffer("RGB", (w, h), buf, "raw", "BGRX", 0, 1)
    finally:
        gdi32.SelectObject(mdc, old)
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mdc)
        user32.ReleaseDC(hwnd, hdc)


def capture_window(hwnd):
    """Returns (whole Roblox picture, how)."""
    x, y, w, h = client_rect(hwnd)
    if w < 50 or h < 50:
        return None, "none"
    img = grab_window(hwnd, w, h)
    if img is not None and np.asarray(img.resize((64, 64))).std() > 4:
        return img, "window"
    return ImageGrab.grab(bbox=(x, y, x + w, y + h), all_screens=True), "screen"


def chat_part(img, area):
    w, h = img.size
    return img.crop((0, 0, max(50, w * area[0] // 100), max(50, h * area[1] // 100)))


DISCONNECT_WORDS = ("disconnected", "reconnect", "error code", "lost connection", "kicked")


def disconnect_message(img, ocr):
    """Text of Roblox's 'Disconnected' box if it is on screen, else None."""
    w, h = img.size
    center = img.crop((int(w * 0.25), int(h * 0.2), int(w * 0.75), int(h * 0.8)))
    text = " ".join(x.text for x in ocr.read(center))
    low = text.lower()
    if any(k in low for k in DISCONNECT_WORDS):
        return text[:300]
    return None


# --------------------------------------------------------------------------- auto-rejoin

REJOIN_AFTER = 5       # seconds Roblox has to be closed / disconnected before we rejoin (not just a blink)
REJOIN_RETRY = 180     # seconds to give a rejoin before trying again
ROBLOX_GAME_EXE = "robloxplayerbeta.exe"


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.UINT), ("dwTime", wt.DWORD)]


user32.GetLastInputInfo.argtypes = [ctypes.POINTER(LASTINPUTINFO)]
kernel32.GetTickCount.restype = wt.DWORD
kernel32.TerminateProcess.argtypes = [wt.HANDLE, wt.UINT]
kernel32.GetExitCodeProcess.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]


def rejoin_url(link):
    """What to open to join the game again, from what the user pasted: a private server
    share link, a game link (with or without privateServerLinkCode) or a place ID."""
    link = (link or "").strip()
    if not link or link.lower() in ("off", "no", "false", "0"):
        return None
    code = re.search(r"[?&]code=([0-9A-Za-z]+)", link)
    if "/share" in link.lower() and code:
        kind = re.search(r"[?&]type=([A-Za-z]+)", link)
        return f"roblox://navigation/share_links?code={code.group(1)}&type={kind.group(1) if kind else 'Server'}"
    place = re.search(r"/games/(\d+)", link) or re.fullmatch(r"(\d{5,})", link)
    if place:
        url = f"roblox://experiences/start?placeId={place.group(1)}"
        private = re.search(r"privateServerLinkCode=([0-9A-Za-z_-]+)", link)
        return url + (f"&linkCode={private.group(1)}" if private else "")
    return None


def roblox_player_exe():
    """The Roblox Player that opens roblox:// links (RobloxPlayerBeta.exe), found the way
    Roblox registers it - not the Microsoft Store Roblox app, which Windows may prefer."""
    import winreg
    for root, key in ((winreg.HKEY_CURRENT_USER, r"Software\Classes\roblox\shell\open\command"),
                      (winreg.HKEY_LOCAL_MACHINE, r"Software\Classes\roblox\shell\open\command"),
                      (winreg.HKEY_CLASSES_ROOT, r"roblox\shell\open\command")):
        try:
            with winreg.OpenKey(root, key) as k:
                cmd = winreg.QueryValue(k, None)
        except OSError:
            continue
        m = re.match(r'\s*"([^"]+)"', cmd or "") or re.match(r"\s*(\S+)", cmd or "")
        if m and os.path.basename(m.group(1)).lower() == ROBLOX_GAME_EXE and os.path.isfile(m.group(1)):
            return m.group(1)
    versions = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Roblox", "Versions")
    found = [os.path.join(versions, d, "RobloxPlayerBeta.exe") for d in os.listdir(versions)] \
        if os.path.isdir(versions) else []
    found = [f for f in found if os.path.isfile(f)]
    return max(found, key=os.path.getmtime) if found else None


def launch_roblox(url):
    """Open the game in the Roblox Player directly, so Windows never asks which app to use."""
    exe = roblox_player_exe()
    if exe:
        subprocess.Popen([exe, url], close_fds=True, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        os.startfile(url)


def idle_seconds():
    """How long since anyone touched this PC's mouse or keyboard."""
    li = LASTINPUTINFO(ctypes.sizeof(LASTINPUTINFO), 0)
    if not user32.GetLastInputInfo(ctypes.byref(li)):
        return 0.0
    return ((kernel32.GetTickCount() - li.dwTime) & 0xFFFFFFFF) / 1000.0


def window_pid(hwnd):
    pid = wt.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def pid_running(pid):
    h = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    try:
        code = wt.DWORD()
        return bool(kernel32.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == 259  # STILL_ACTIVE
    finally:
        kernel32.CloseHandle(h)


def close_roblox(hwnd, wait=10):
    """Close a Roblox game that's stuck (disconnected): ask its window to close, then end
    that one process. Roblox's tray icon (a separate process) is left alone."""
    if not hwnd:
        return
    pid = window_pid(hwnd)
    user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
    end = time.time() + wait
    while pid and pid_running(pid) and time.time() < end:
        time.sleep(0.5)
    if pid and pid_running(pid) and process_name(pid) == ROBLOX_GAME_EXE:
        h = kernel32.OpenProcess(0x0001, False, pid)  # PROCESS_TERMINATE
        if h:
            kernel32.TerminateProcess(h, 1)
            kernel32.CloseHandle(h)


def is_disconnect_box(text):
    """Roblox's 'Disconnected ... (Error Code: 277) ... Leave / Reconnect' box - strict, because
    we close Roblox when we see it."""
    low = (text or "").lower()
    return "error code" in low or ("disconnected" in low and ("reconnect" in low or "leave" in low))


class Rejoiner:
    """Reopens Roblox and joins the game again a few seconds after it closes or gets
    disconnected (with rejoin_when_away_minutes set, only once nobody is using the PC)."""

    def __init__(self, watcher, launch=None, now=time.time, idle=idle_seconds, close=close_roblox):
        self.w, self.now, self.idle, self.close = watcher, now, idle, close
        self.launch = launch or launch_roblox
        self.down_since = None    # when Roblox stopped working
        self.last_try = 0.0
        self.tries = 0
        self.waiting_noted = False

    def tick(self, s, state, hwnd=None, disconnect=None):
        """state: 'ok', 'closed' or 'minimized'. disconnect: text of a disconnect box, if any."""
        now = self.now()
        stuck = state == "ok" and is_disconnect_box(disconnect)
        if not s.rejoin or (state == "ok" and not stuck) or state == "minimized":
            if state == "ok" and not stuck and self.tries:
                print(f"{stamp()} Rejoined the game.")  # (not posted to Discord - you asked for quiet)
            if state == "ok" and not stuck:
                self.down_since, self.tries, self.waiting_noted = None, 0, False
            return None
        if self.down_since is None:
            self.down_since = now
        if now - self.down_since < REJOIN_AFTER or (self.last_try and now - self.last_try < REJOIN_RETRY):
            return None
        away = self.idle()
        if s.rejoin_away and away < s.rejoin_away * 60:
            if not self.waiting_noted:
                self.waiting_noted = True
                print(f"{stamp()} Roblox is {'disconnected' if stuck else 'closed'} - I'll rejoin once "
                      f"nobody has used this PC for {format(s.rejoin_away, 'g')} min.")
            return None
        self.tries += 1
        self.last_try = now
        why = "got disconnected" if stuck else "closed"
        print(f"{stamp()} Roblox {why} - reopening it and joining the game again (try {self.tries}).")
        if stuck:
            self.close(hwnd)
        try:
            self.launch(s.rejoin)
        except OSError as e:
            print(f"{stamp()} Couldn't start Roblox: {e}")
        return "launched"


# --------------------------------------------------------------------------- Discord + local alerts

class Discord:
    """Posts to a Discord webhook from a background thread, in order, with retries."""

    def __init__(self):
        self.q = queue.Queue()
        self.ok_once = False
        self.username = ""   # post under this name instead of the webhook's (settings: post_as)
        threading.Thread(target=self._run, daemon=True).start()

    def post(self, url, content, silent=False, ping=False, embed=None, files=None, fallback=None, roles=(),
             keep=None):
        """ping: @everyone may ping. roles: role ids that may ping.
        files: [(filename, bytes)] shown in the embed as attachment://filename.
        fallback: plain text to send instead if Discord won't take the pictures.
        keep: a dict that gets the message's id once Discord takes it (to edit() it later)."""
        if not url:
            return
        payload = {"content": content[:1990], "allowed_mentions": {"parse": ["everyone"] if ping else []}}
        if self.username:
            payload["username"] = self.username
        if roles:
            payload["allowed_mentions"]["roles"] = [str(r) for r in roles]
        if embed:
            payload["embeds"] = [embed]
        if files:
            payload["attachments"] = [{"id": i, "filename": n} for i, (n, _) in enumerate(files)]
        if silent:
            payload["flags"] = 4096  # "@silent": shows in the channel, no phone notification
        self.q.put((self._send, (url, payload, list(files or []), fallback or content, keep)))

    def edit(self, url, keep, payload):
        """Change a message sent with post(keep=...). Queued after it, so its id is known by then."""
        if url and keep is not None:
            self.q.put((self._edit, (url, keep, dict(payload, allowed_mentions={"parse": []}))))

    def wait(self, timeout=30):
        end = time.time() + timeout
        while self.q.unfinished_tasks and time.time() < end:
            time.sleep(0.2)

    def _run(self):
        while True:
            job, args = self.q.get()
            try:
                job(*args)
            except Exception as e:  # never let one bad message stop the alerts
                print(f"{stamp()} ! Couldn't send to Discord ({e.__class__.__name__}: {e}).")
            finally:
                self.q.task_done()
            time.sleep(0.4)  # stay well under Discord's rate limit

    def _edit(self, url, keep, payload):
        if not keep.get("id"):
            return  # it never got posted
        if keep.get("attachments") and "embeds" in payload:
            payload = dict(payload, attachments=keep["attachments"])  # keep the pet's picture
        if keep.get("plain") and "embeds" in payload:
            payload = {"content": payload["embeds"][0].get("description", ""), "allowed_mentions": {"parse": []}}
        base, _, query = url.partition("?")
        target = f"{base.rstrip('/')}/messages/{keep['id']}" + (f"?{query}" if query else "")
        for _ in range(6):
            try:
                req = urllib.request.Request(target, data=json.dumps(payload).encode("utf-8"), method="PATCH",
                                             headers={"Content-Type": "application/json", "User-Agent": "PetAlert/2.0"})
                urllib.request.urlopen(req, timeout=30).close()
                return
            except urllib.error.HTTPError as e:
                if e.code != 429:
                    print(f"{stamp()} ! Discord didn't take the fix to an earlier post (error {e.code}).")
                    return
                try:
                    wait = float(json.loads(e.read().decode("utf-8") or "{}").get("retry_after", 2))
                except Exception:
                    wait = 2.0
                time.sleep(min(wait, 60) + 0.25)
            except Exception:
                time.sleep(5)

    @staticmethod
    def _body(payload, files):
        if not files:
            return json.dumps(payload).encode("utf-8"), "application/json"
        boundary = "petalert" + os.urandom(12).hex()
        out = io.BytesIO()

        def part(headers, data):
            out.write(f"--{boundary}\r\n{headers}\r\n\r\n".encode("utf-8"))
            out.write(data)
            out.write(b"\r\n")
        part('Content-Disposition: form-data; name="payload_json"\r\nContent-Type: application/json',
             json.dumps(payload).encode("utf-8"))
        for i, (name, data) in enumerate(files):
            kind = "image/png" if name.lower().endswith(".png") else "image/jpeg"
            part(f'Content-Disposition: form-data; name="files[{i}]"; filename="{name}"\r\nContent-Type: {kind}', data)
        out.write(f"--{boundary}--\r\n".encode("utf-8"))
        return out.getvalue(), f"multipart/form-data; boundary={boundary}"

    def _send(self, url, payload, files=(), fallback="", keep=None):
        deadline = time.time() + 600
        complained = False
        target = url if keep is None else url + ("&" if "?" in url else "?") + "wait=true"  # reply with the message
        while time.time() < deadline:
            try:
                body, kind = self._body(payload, files)
                req = urllib.request.Request(target, data=body, method="POST",
                                             headers={"Content-Type": kind, "User-Agent": "PetAlert/2.0"})
                with urllib.request.urlopen(req, timeout=30) as r:
                    reply = r.read() if keep is not None else b""
                self.ok_once = True
                if keep is not None:
                    try:
                        got = json.loads(reply.decode("utf-8") or "{}")
                        keep["id"] = got.get("id")
                        keep["attachments"] = [{"id": a["id"]} for a in got.get("attachments") or [] if a.get("id")]
                        keep["plain"] = "embeds" not in payload
                    except (ValueError, AttributeError):
                        pass
                return
            except urllib.error.HTTPError as e:
                if e.code == 429:
                    try:
                        wait = float(json.loads(e.read().decode("utf-8") or "{}").get("retry_after", 2))
                    except Exception:
                        wait = 2.0
                    time.sleep(min(wait, 60) + 0.25)
                    continue
                if e.code in (400, 413) and (files or "embeds" in payload):
                    # Never lose an alert over a picture: send the plain text instead.
                    print(f"{stamp()} ! Discord didn't take the picture (error {e.code}); sending the text alone.")
                    payload = {k: v for k, v in payload.items() if k not in ("embeds", "attachments")}
                    payload["content"] = fallback[:1990]
                    files = []
                    continue
                if e.code in (400, 401, 403, 404):
                    print(f"{stamp()} ! Discord refused the message (error {e.code}). "
                          "Check the webhook link in pet_alert_settings.txt.")
                    return
                time.sleep(5)
            except Exception as e:
                if not complained:
                    print(f"{stamp()} ! Can't reach Discord right now ({e.__class__.__name__}); retrying...")
                    complained = True
                time.sleep(10)
        print(f"{stamp()} ! Gave up sending a Discord message after 10 minutes.")


# --------------------------------------------------------------------------- updates from GitHub

UPDATE_REPO = "auauron/PetAlert"  # "owner/name" of the GitHub repository the app's Update button downloads from
UPDATE_FILES = ("README.md", "pet_alert.py", "pet_alert_app.py", "Pet Alert.bat", "Start Pet Alert.bat",
                "Test Discord.bat", "pet_info.txt", "HOW TO SET UP DISCORD.txt", "HOW TO SET UP PET ROLES.txt",
                "HOW TO SET UP MESSENGER.txt")


def update_source(folder=HERE):
    """True for the copy the updates are made in (it has the git history): never overwrite it."""
    return os.path.isdir(os.path.join(folder, ".git"))


def download(url, timeout=60):
    req = urllib.request.Request(url, headers={"User-Agent": "PetAlert/2.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def update_from_github(repo=None, folder=HERE, fetch=download):
    """Download the newest Pet Alert from GitHub and replace its program files, the guides and
    the pet pictures - never your settings or anything Pet Alert writes while it runs.
    -> the files that changed (empty: already up to date)."""
    repo = repo if repo is not None else UPDATE_REPO
    if update_source(folder):
        raise RuntimeError("This is the copy the updates come from - there's nothing to download here.")
    if not repo:
        raise RuntimeError("This copy doesn't know where to download updates from.")
    data = fetch(f"https://codeload.github.com/{repo}/zip/refs/heads/main")
    changed = []
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for info in z.infolist():
            if info.is_dir() or "/" not in info.filename:
                continue
            rel = info.filename.split("/", 1)[1]  # inside the "<repo>-main/" folder
            picture = (rel.startswith("pet_pictures/") and rel.count("/") == 1 and rel.lower().endswith(".png")
                       and ".." not in rel)
            if rel not in UPDATE_FILES and not picture:
                continue  # only Pet Alert's own files, never anything else
            new = z.read(info)
            path = os.path.join(folder, *rel.split("/"))
            try:
                with open(path, "rb") as f:
                    if f.read() == new:
                        continue
            except OSError:
                pass
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path + ".new", "wb") as f:
                f.write(new)
            os.replace(path + ".new", path)
            changed.append(rel)
    return changed


# --------------------------------------------------------------------------- two PCs, one channel

RELAY_EVERY = 45   # seconds: the main PC refreshes its "posting from here" card this often...
RELAY_LOOK = 20    # ...a backup PC reads it this often...
RELAY_STALE = 150  # ...and posts itself once the card is older than this
RELAY_ON = "\U0001f7e2"  # the card's title starts with this while the main PC is watching


def split_hook_name(name):
    """'Alerts [1234]' -> ('Alerts', '1234'): the webhook's name keeps the status card's id."""
    m = re.match(r"^(.*?)\s*\[(\d{5,25})\]$", name or "")
    return (m.group(1), m.group(2)) if m else ((name or "").strip(), None)


class Relay:
    """Two Pet Alerts posting to one Discord channel take turns, so a spawn every server
    gets isn't posted twice. The PC with the bot token is the main one: while it watches
    Roblox, it keeps a status card in the channel up to date (through the same webhook - a
    webhook can read its own messages). A PC without the bot token reads that card and stays
    quiet while it's fresh; when it isn't (main PC off, Roblox closed or disconnected), that
    PC posts instead."""

    def __init__(self, now=time.time, start=True):
        self.now = now
        self.hook = ""
        self.main = False
        self.watching = False
        self.standby = False      # the watcher asks: keep quiet?
        self.base = ""            # the webhook's own name, without the card id
        self.card = None          # the status card's message id
        self.next = 0.0
        self.pushed = None        # what the card last said (on / off)
        self.last_ok = now()
        self.complained = False
        if start:
            threading.Thread(target=self._loop, daemon=True).start()

    def tick(self, s, watching):
        if s.discord != self.hook:
            self.hook, self.card, self.pushed, self.next, self.standby = s.discord, None, None, 0.0, False
        self.main = bool(s.bot_token)
        if watching != self.watching:
            self.watching, self.next = watching, 0.0  # say so on the card now

    def _loop(self):
        while True:
            try:
                if self.hook and self.now() >= self.next:
                    self.step()
            except Exception as e:
                if not self.complained:
                    self.complained = True
                    print(f"{stamp()} ! Couldn't check which PC posts ({e.__class__.__name__}).")
            time.sleep(2)

    def api(self, method, path="", body=None, query=""):
        url = self.hook.split("?")[0].rstrip("/") + path + query
        req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8") if body is not None else None,
                                     method=method, headers={"Content-Type": "application/json",
                                                             "User-Agent": "PetAlert/2.0"})
        with urllib.request.urlopen(req, timeout=20) as r:
            raw = r.read()
        return json.loads(raw) if raw else None

    def step(self):
        if self.main:
            self.next = self.now() + RELAY_EVERY
            self.standby = False
            self.push()
        else:
            self.next = self.now() + RELAY_LOOK
            self.look()
        self.complained = False

    def card_body(self, on):
        if on:
            title = f"{RELAY_ON} Pet Alert is posting from the main PC"
            text = ("Any other Pet Alert stays quiet while this one watches, so spawns aren't posted twice. "
                    "If this PC stops watching, the other one takes over within a few minutes.")
            color = 0x23A55A
        else:
            title = "⚪ The main PC isn't watching right now"
            text = "Another Pet Alert that's running posts the spawns instead."
            color = 0x80848E
        return {"embeds": [{"title": title, "description": text, "color": color, "footer": {"text": "Pet Alert"},
                            "timestamp": datetime.fromtimestamp(self.now()).astimezone().isoformat(timespec="seconds")}],
                "allowed_mentions": {"parse": []}}

    def push(self, on=None):
        """Main PC: bring the card up to date (post it the first time)."""
        on = self.watching if on is None else on
        info = self.api("GET")
        self.base, self.card = split_hook_name(info.get("name"))
        if self.card:
            try:
                self.api("PATCH", f"/messages/{self.card}", self.card_body(on))
                self.note(on)
                return
            except urllib.error.HTTPError as e:
                if e.code != 404:
                    raise
                self.card = None  # someone deleted it
        if not on:
            return  # nothing to say: there's no card, so no PC is waiting on it
        body = dict(self.card_body(on), flags=4096)  # silent
        msg = self.api("POST", query="?wait=true", body=body)
        self.card = msg["id"]
        self.api("PATCH", body={"name": f"{self.base or 'Pet Alert'} [{self.card}]"[:80]})
        self.note(on)

    def note(self, on):
        if on != self.pushed:
            self.pushed = on
            print(f"{stamp()} " + ("This is the main PC: it posts to Discord, and another Pet Alert on the same "
                                   "channel stays quiet." if on else
                                   "Told Discord this PC isn't watching - another Pet Alert can post instead."))

    def look(self):
        """Backup PC: is the main PC watching? Then stay quiet."""
        try:
            info = self.api("GET")
            self.base, self.card = split_hook_name(info.get("name"))
            alive = False
            if self.card:
                try:
                    card = (self.api("GET", f"/messages/{self.card}").get("embeds") or [{}])[0]
                    t = datetime.fromisoformat(card.get("timestamp", "")).timestamp()
                    alive = card.get("title", "").startswith(RELAY_ON) and self.now() - t < RELAY_STALE
                except urllib.error.HTTPError as e:
                    if e.code != 404:
                        raise
                except ValueError:
                    pass
            self.last_ok = self.now()
        except Exception:
            if self.now() - self.last_ok > RELAY_STALE:
                alive = False  # can't tell for a while: better twice than never
            else:
                raise
        if alive != self.standby:
            print(f"{stamp()} " + ("The main PC is watching and posting - this one stands by (no Discord posts)."
                                   if alive else
                                   "The main PC isn't watching - this one posts to Discord now."))
        self.standby = alive

    def stop(self):
        """Main PC closing: tell the other PC to take over right away."""
        if self.main and self.hook and self.card:
            try:
                self.push(on=False)
            except Exception:
                pass

    @property
    def turn(self):
        return "main" if self.main else ("standby" if self.standby else "backup")


# --------------------------------------------------------------------------- Facebook Messenger

GRAPH_API = "https://graph.facebook.com"
MESSENGER_STATE_FILE = os.path.join(HERE, "pet_alert_messenger.json")  # your Page and your chat with it
MESSENGER_WINDOW = 24 * 3600  # a Page may message you for 24 hours after your last message to it...
MESSENGER_REMIND = 21 * 3600  # ...so 21 hours after that, Pet Alert asks you for a reply
MESSENGER_CHECK = 300         # seconds between looks at when you last wrote to the Page

MSG_TEST = ("\U0001f9ea Test from Pet Alert - it works! Priority pings will come here like the one below.\n"
            "Messenger only lets your Page message you for 24 hours after your last message here, "
            "so I'll ask you for a quick reply once a day.")
MSG_HELLO = ("\U0001f44b You're on the Pet Alert list: priority pet spawns will be sent here.\n"
             "Messenger only lets this Page message you for 24 hours after your last message here, "
             "so I'll ask you for a quick reply once a day. Send STOP any time to stop.")
MSG_REMIND = ("⏰ Reply anything to keep Pet Alert messages coming.\n"
              "Messenger only lets this Page message you for 24 hours after your last message - "
              "about {left} left.")
MSG_THANKS = "✅ Thanks! Pet Alert messages are on for the next 24 hours."
MSG_STOPPED = "\U0001f6d1 Stopped - no more Pet Alert messages. Send START to get them again."
MSG_STARTED = "✅ Started! Priority pet spawns will be sent here again."
STOP_WORDS = ("stop", "unsubscribe", "stop alerts")
START_WORDS = ("start", "subscribe", "start alerts")
NOT_TESTER_RETRY = 6 * 3600   # someone who isn't a tester of your Meta app: try them again this much later


class MessengerError(Exception):
    """An error Facebook sent back. Never contains the token."""

    def __init__(self, status, info):
        self.status = status
        self.code = info.get("code")
        self.subcode = info.get("error_subcode")
        self.text = str(info.get("message") or f"error {status}")
        super().__init__(self.text)

    @property
    def bad_token(self):
        return self.code in (102, 190) or self.status == 401

    @property
    def outside_window(self):
        return self.subcode == 2018278 or "outside of allowed window" in self.text.lower()

    @property
    def not_tester(self):
        """An unpublished Meta app may only message its admins, developers and testers."""
        return self.subcode == 2018028 or "testers" in self.text.lower()


def graph(method, path, token, params=None, body=None, file=None):
    """One Facebook Graph API call. body: the JSON fields. file: (field, filename, bytes) sends
    the fields and the file as a form instead."""
    url = f"{GRAPH_API}/{path}?" + urllib.parse.urlencode(dict(params or {}, access_token=token))
    headers, data = {"User-Agent": "PetAlert/2.0"}, None
    if file:
        boundary = "petalert" + os.urandom(12).hex()
        out = io.BytesIO()
        for key, value in (body or {}).items():
            out.write(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n'.encode("utf-8"))
            out.write((value if isinstance(value, str) else json.dumps(value)).encode("utf-8") + b"\r\n")
        field_name, filename, blob = file
        out.write(f'--{boundary}\r\nContent-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'
                  f'Content-Type: image/png\r\n\r\n'.encode("utf-8"))
        out.write(blob + f"\r\n--{boundary}--\r\n".encode("utf-8"))
        data, headers["Content-Type"] = out.getvalue(), f"multipart/form-data; boundary={boundary}"
    elif body is not None:
        data, headers["Content-Type"] = json.dumps(body).encode("utf-8"), "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        try:
            info = json.loads(e.read().decode("utf-8") or "{}").get("error") or {}
        except (ValueError, AttributeError):
            info = {}
        raise MessengerError(e.code, info) from None


def fb_time(text):
    try:
        return datetime.strptime(text, "%Y-%m-%dT%H:%M:%S%z").timestamp()
    except (TypeError, ValueError):
        return None


def hours_text(hours):
    mins = max(0, int(round(hours * 60)))
    return f"{mins // 60} h {mins % 60:02d} min" if mins >= 60 else f"{mins} min"


def page_identity(token, api):
    """(page id, page name). A token with only pages_messaging can't read the Page itself, but
    Facebook's token check says which Page it's for (the name then comes from the chat)."""
    try:
        d = api("GET", "debug_token", token, {"input_token": token}).get("data") or {}
    except MessengerError as e:
        if e.bad_token:
            raise
        d = {}
    if d.get("type") and d["type"] != "PAGE":
        raise MessengerError(400, {"message": "That's not a Page token - in your Meta app press Generate next to "
                                              "your Page and copy that one."})
    if d.get("profile_id"):
        return d["profile_id"], ""
    page = api("GET", "me", token, {"fields": "id,name"})
    return page.get("id"), page.get("name") or ""


def messenger_lookup(token, api=None):
    """Your Page and everyone who has messaged it. -> {page_id, page_name, chats}; each chat:
    psid, name, last_user (when they last wrote), theirs ([(time, text)] of their recent messages,
    oldest first), when (for sorting), page_hello (the Page already told them about Pet Alert),
    reminded_after (a reminder went out since their last message - maybe from another PC)."""
    api = api or graph
    page_id, page_name = page_identity(token, api)
    convs = api("GET", "me/conversations", token,
                {"platform": "messenger", "limit": 100,
                 "fields": "participants,updated_time,messages.limit(25){from,created_time,message}"})
    chats = []
    for c in convs.get("data") or []:
        everyone = (c.get("participants") or {}).get("data") or []
        page_name = page_name or next((p.get("name") for p in everyone if p.get("id") == page_id), "")
        people = [p for p in everyone if p.get("id") != page_id]
        if not people:
            continue
        who = people[0]
        msgs = []
        for m in (c.get("messages") or {}).get("data") or []:
            t = fb_time(m.get("created_time"))
            if t:
                msgs.append((t, (m.get("from") or {}).get("id"), m.get("message") or ""))
        theirs = sorted((t, text) for t, frm, text in msgs if frm == who.get("id"))
        pages = [(t, text) for t, frm, text in msgs if frm == page_id]
        last = theirs[-1][0] if theirs else None
        chats.append({"psid": who.get("id"), "name": (who.get("name") or "").strip(), "last_user": last,
                      "theirs": theirs, "when": last or fb_time(c.get("updated_time")) or 0,
                      "page_hello": any("Pet Alert" in text for _, text in pages),
                      "reminded_after": any(t > (last or 0) and text.startswith("⏰") for t, text in pages)})
    return {"page_id": page_id, "page_name": (page_name or "").strip(), "chats": chats}


def load_messenger_state(path=MESSENGER_STATE_FILE):
    try:
        with open(path, encoding="utf-8") as f:
            st = json.load(f)
        return st if isinstance(st, dict) else {}
    except (OSError, ValueError):
        return {}


def save_messenger_state(st, path=MESSENGER_STATE_FILE):
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(st, f, indent=1)
        os.replace(tmp, path)
    except OSError:
        pass


def messenger_chats(st):
    """The people part of the state: {psid: {name, last_user, reminded_for, paused, stopped, ...}}.
    st['psid'] is you (whoever pressed Connect & test). Older state files only kept you."""
    chats = st.setdefault("chats", {})
    if st.get("psid") and st["psid"] not in chats:
        chats[st["psid"]] = {k: st[k] for k in ("name", "last_user", "reminded_for", "paused") if k in st}
        chats[st["psid"]]["hello"] = True
    for k in ("last_user", "reminded_for", "paused"):
        st.pop(k, None)
    return chats


def messenger_hours_left(chat, now=None):
    """Hours until the Page may no longer message this person (negative: it's over), or None."""
    if not chat.get("last_user"):
        return None
    return (chat["last_user"] + MESSENGER_WINDOW - (now or time.time())) / 3600


def messenger_person_state(chat, skipped=False, me=False, now=None):
    """(short state, color word) of one person, for the app: on / paused / stopped / ..."""
    now = now or time.time()
    left = messenger_hours_left(chat, now)
    if skipped:
        return "Switched off here", "grey"
    if chat.get("stopped"):
        return ("You" if me else "They") + " sent STOP - send START to turn it back on", "grey"
    if chat.get("blocked_at") and now - chat["blocked_at"] < NOT_TESTER_RETRY:
        return "Not a tester yet - add them in your Meta app (App roles > Roles)", "amber"
    if chat.get("paused") or left is None or left <= 0:
        return ("Paused - message the Page to turn it back on" if me else
                "Paused - they need to message the Page again"), "amber"
    if chat.get("error"):
        return chat["error"], "amber"
    if not chat.get("hello"):
        return "New - Pet Alert will say hello in a few minutes", "grey"
    return f"On  ·  {hours_text(left)} left", "green"


def messenger_text(sp, reason, t=None):
    """A priority ping as a Messenger message (plain text: Messenger doesn't show **bold**)."""
    t = t or datetime.now().strftime("%H:%M")
    if not sp.confident and reason.startswith("unreadable"):
        return f"\U0001f6a8 Unidentified spawn in {sp.place} - may be a priority pet.  ({t})"
    text = f"\U0001f6a8 {sp.name} spawned in {sp.place}!  ({t})"
    if sp.cut_front:
        text += f"\nSize unknown - {reason}." if reason.startswith("possibly") else "\nSize unknown."
    facts = PET_INFO.find(sp.name)
    if facts:
        text += f"\n✨ {facts.ability}"
    return text


def png_bytes(path):
    """Messenger takes PNG for sure; the Index pictures may be other formats."""
    with Image.open(path) as img:
        out = io.BytesIO()
        img.convert("RGBA").save(out, "PNG")
        return out.getvalue()


def messenger_say(api, token, psid, text):
    api("POST", "me/messages", token,
        body={"recipient": {"id": psid}, "messaging_type": "RESPONSE", "message": {"text": text[:1990]}})


def messenger_picture(api, token, psid, path, attachment_id=None):
    """Send a picture. Returns its attachment id, so the next person gets the same upload."""
    to = {"recipient": {"id": psid}, "messaging_type": "RESPONSE"}
    if attachment_id:
        api("POST", "me/messages", token,
            body=dict(to, message={"attachment": {"type": "image", "payload": {"attachment_id": attachment_id}}}))
        return attachment_id
    r = api("POST", "me/messages", token,
            body=dict(to, message={"attachment": {"type": "image", "payload": {"is_reusable": True}}}),
            file=("filedata", "pet.png", png_bytes(path)))
    return (r or {}).get("attachment_id")


def messenger_owner(st, chats_found):
    """Which chat is yours: the one remembered, or else whoever messaged the Page last."""
    ids = {c["psid"]: c for c in chats_found}
    if st.get("psid") in ids:
        return ids[st["psid"]]
    return max(chats_found, key=lambda c: c["when"]) if chats_found else None


def messenger_test(token, state_file=MESSENGER_STATE_FILE, api=None, pictures=None, now=time.time):
    """The Pet Alert app's 'Connect & test' button: find your chat with the Page and send a test.
    -> (ok, what to tell you)."""
    api = api or graph
    st = load_messenger_state(state_file)
    try:
        info = messenger_lookup(token, api)
    except MessengerError as e:
        if e.bad_token:
            return False, ("Facebook didn't accept that token. Copy it again: your Meta app > Messenger API "
                           "settings > Generate (next to your Page).")
        return False, f"Facebook said: {e.text}"
    except Exception as e:
        return False, f"Couldn't reach Facebook ({e.__class__.__name__}). Check the internet and try again."
    if info["page_id"] != st.get("page_id"):
        st = {}  # another Page: start over
    chats = messenger_chats(st)
    st.update(page_id=info["page_id"], page_name=info["page_name"], error="", checked=now())
    named = f"“{info['page_name']}”" if info["page_name"] else ""
    page = named or "your Page"
    mine = messenger_owner(st, info["chats"])
    if not mine:
        save_messenger_state(st, state_file)
        return False, (f"The token works.\n\nNow open Messenger, search for {page}, send it any message "
                       "(like “hi”), then press Connect & test again.")
    psid = mine["psid"]
    st.update(psid=psid, name=mine["name"] or st.get("name", ""))
    me = chats.setdefault(psid, {})
    me["name"] = mine["name"] or me.get("name", "")
    if mine["last_user"]:
        me["last_user"] = max(mine["last_user"], me.get("last_user") or 0)
    try:
        messenger_say(api, token, psid, MSG_TEST)
        sample = Spawn("BIG SERAPH HYDRA", "purple", "The Elysium", True)
        messenger_say(api, token, psid, messenger_text(sample, "SERAPH HYDRA") + "  (test)")
        pic = (pictures or PetPictures()).find(sample.name)
        if pic:
            try:
                messenger_picture(api, token, psid, pic)
            except Exception:
                pass
    except MessengerError as e:
        save_messenger_state(st, state_file)
        if e.outside_window:
            return False, (f"It's been over 24 hours since you last messaged {page}. Send it any "
                           "message in Messenger, then press Connect & test again.")
        return False, f"Facebook said: {e.text}"
    except Exception as e:
        save_messenger_state(st, state_file)
        return False, f"Couldn't reach Facebook ({e.__class__.__name__}). Check the internet and try again."
    me.update(hello=True, paused=False, stopped=False)
    me.pop("blocked_at", None)
    me.pop("error", None)
    save_messenger_state(st, state_file)
    who = f" with {st['name']}" if st.get("name") else ""
    others = len(info["chats"]) - 1
    more = (f"\n\n{others} other {'person has' if others == 1 else 'people have'} messaged the Page too - "
            "see People on the Messenger page.") if others else ""
    return True, f"Sent - check Messenger.\n\nConnected to {page} and your chat{who}.{more}"


def messenger_word(text):
    return re.sub(r"[^a-z ]+", "", (text or "").lower()).strip()


class Messenger:
    """Priority pings in Facebook Messenger, sent by your own Facebook Page from a background
    thread to everyone who messages the Page (while your Meta app is unpublished, only its
    testers can be messaged). A Page may only message someone for 24 hours after they last
    messaged it, so Pet Alert asks each person for a reply before that runs out. STOP / START
    in the chat turns it off and on for that person."""

    def __init__(self, state_file=MESSENGER_STATE_FILE, now=time.time, api=None, start=True):
        self.q = queue.Queue()
        self.state_file = state_file
        self.now = now
        self.api = api or graph
        self.token = ""
        self.on = False
        self.off = set()          # people switched off in the app
        self.next_check = 0.0
        self.token_warned = False
        self.notify = lambda level, title, detail="": None  # a notice on Discord (set by watch())
        if start:
            threading.Thread(target=self._run, daemon=True).start()

    # -- from the main loop
    def tick(self, s):
        if s.messenger_token != self.token:
            self.token, self.next_check, self.token_warned = s.messenger_token, 0.0, False
        self.on = bool(s.messenger and self.token)
        self.off = set(s.messenger_off)
        if self.on and self.now() >= self.next_check:
            self.next_check = self.now() + MESSENGER_CHECK
            self.q.put((self.check, ()))

    def alert(self, text, picture=None):
        if self.on:
            self.q.put((self.send_alert, (text, picture)))

    def wait(self, timeout=30):
        end = time.time() + timeout
        while self.q.unfinished_tasks and time.time() < end:
            time.sleep(0.2)

    def _run(self):
        while True:
            job, args = self.q.get()
            try:
                job(*args)
            except Exception as e:  # never let Messenger trouble stop anything else
                print(f"{stamp()} ! Messenger: {e.__class__.__name__}: {e}")
            finally:
                self.q.task_done()

    # -- the work (on the background thread)
    @staticmethod
    def who(st, psid, p):
        return "you" if psid == st.get("psid") else (p.get("name") or "someone")

    def say(self, st, psid, p, text):
        """Send one message to one person. False if Facebook won't let it reach them right now
        (that's noted on them); a bad token or no internet raises."""
        try:
            messenger_say(self.api, self.token, psid, text)
        except MessengerError as e:
            if e.bad_token:
                raise
            if e.outside_window:
                self.pause(st, psid, p)
            elif e.not_tester:
                if not p.get("blocked_at"):
                    print(f"{stamp()} Messenger: can't message {self.who(st, psid, p)} yet - add them as a "
                          "tester of your Meta app (see HOW TO SET UP MESSENGER.txt).")
                p["blocked_at"] = self.now()
            else:
                p["error"] = f"Facebook said: {e.text[:200]}"
                print(f"{stamp()} ! Messenger: {self.who(st, psid, p)}: Facebook said: {e.text[:200]}")
            return False
        if p.pop("blocked_at", None):
            print(f"{stamp()} Messenger: {self.who(st, psid, p)} can get messages now.")
        p.pop("error", None)
        return True

    def trouble(self, st, e):
        """Note a failure that affects everyone, for the app and the log."""
        if isinstance(e, MessengerError) and e.bad_token:
            st["error"] = "Facebook refused the Page token - make a new one (see HOW TO SET UP MESSENGER.txt)."
            if not self.token_warned:
                self.token_warned = True
                print(f"{stamp()} ! Messenger: Facebook refused the Page token ({e.text[:160]}).")
                self.notify("warn", "Messenger alerts stopped",
                            "Facebook refused the Page token. Make a new one (see HOW TO SET UP MESSENGER.txt) "
                            "and paste it in the Pet Alert app.")
        elif isinstance(e, MessengerError):
            st["error"] = f"Facebook said: {e.text[:200]}"
            print(f"{stamp()} ! Messenger: Facebook said: {e.text[:200]}")
        else:
            st["error"] = "Can't reach Facebook right now."
            print(f"{stamp()} ! Messenger: can't reach Facebook right now ({e.__class__.__name__}).")

    def pause(self, st, psid, p):
        if p.get("paused"):
            return
        p["paused"] = True
        if psid == st.get("psid"):
            print(f"{stamp()} Messenger: your 24 hours are up - send your Page any message to get alerts there again.")
            self.notify("info", "Messenger alerts paused",
                        "Send your Pet Alert Page any message in Messenger to turn them back on. "
                        "Discord pings go on as usual.")
        else:
            print(f"{stamp()} Messenger: paused for {self.who(st, psid, p)} (they haven't messaged the Page in 24 hours).")

    def blocked(self, p):
        return bool(p.get("blocked_at")) and self.now() - p["blocked_at"] < NOT_TESTER_RETRY

    def check(self):
        """Who has messaged the Page, and when? Say hello, handle STOP/START, thank, remind, or pause."""
        st = load_messenger_state(self.state_file)
        try:
            info = messenger_lookup(self.token, self.api)
        except Exception as e:
            self.trouble(st, e)
            save_messenger_state(st, self.state_file)
            return
        if info["page_id"] != st.get("page_id"):
            st = {}  # another Page: start over
        chats = messenger_chats(st)
        st.update(page_id=info["page_id"], page_name=info["page_name"], error="", checked=self.now())
        mine = messenger_owner(st, info["chats"])
        if mine and not st.get("psid"):
            st["psid"] = mine["psid"]
        try:
            for c in sorted(info["chats"], key=lambda c: c["psid"] != st.get("psid")):  # you first
                p = chats.setdefault(c["psid"], {})
                p["name"] = c["name"] or p.get("name", "")
                if c["psid"] == st.get("psid"):
                    st["name"] = p["name"]
                self.check_person(st, c["psid"], p, c)
        except Exception as e:
            self.trouble(st, e)
        save_messenger_state(st, self.state_file)

    def check_person(self, st, psid, p, c):
        before = p.get("last_user")
        if c["last_user"] and c["last_user"] > (before or 0):
            p["last_user"] = c["last_user"]
        wrote = bool(before) and (p.get("last_user") or 0) > before
        seen = p.get("seen")
        was_stopped = bool(p.get("stopped"))
        for t, text in c["theirs"]:
            if seen is None or t > seen:
                word = messenger_word(text)
                if word in STOP_WORDS:
                    p["stopped"] = True
                elif word in START_WORDS:
                    p["stopped"] = False
        if c["theirs"]:
            p["seen"] = max(seen or 0, c["theirs"][-1][0])
        if c["page_hello"]:
            p["hello"] = True
        left = messenger_hours_left(p, self.now())
        open_now = left is not None and left > 0
        if wrote and open_now:
            p.pop("blocked_at", None)  # a new message: worth trying them again
        if self.blocked(p) or not open_now:
            if left is not None and left <= 0:
                self.pause(st, psid, p)
            return
        if bool(p.get("stopped")) != was_stopped:
            if self.say(st, psid, p, MSG_STOPPED if p["stopped"] else MSG_STARTED):
                p["hello"], p["paused"] = True, False
                print(f"{stamp()} Messenger: {self.who(st, psid, p)} sent {'STOP' if p['stopped'] else 'START'}.")
            return
        if p.get("stopped") or psid in self.off:
            return
        if not p.get("hello"):
            if self.say(st, psid, p, MSG_HELLO):
                p["hello"], p["paused"] = True, False
                print(f"{stamp()} Messenger: {self.who(st, psid, p)} joined - priority pings go to them too."
                      if psid != st.get("psid") else
                      f"{stamp()} Messenger: connected to your chat with the Page {st.get('page_name', '')!r}.")
            return
        if wrote and (p.get("paused") or p.get("reminded_for") == before):
            if self.say(st, psid, p, MSG_THANKS):
                p["paused"] = False
                print(f"{stamp()} Messenger: {self.who(st, psid, p)} replied - alerts on for 24 more hours.")
            return
        if left * 3600 <= MESSENGER_WINDOW - MESSENGER_REMIND and p.get("reminded_for") != p["last_user"]:
            p["reminded_for"] = p["last_user"]
            if not c["reminded_after"]:  # another PC using this Page may have asked already
                if self.say(st, psid, p, MSG_REMIND.format(left=hours_text(left))):
                    print(f"{stamp()} Messenger: asked {self.who(st, psid, p)} for a reply "
                          f"(the 24 hours end in {hours_text(left)}).")

    def reachable(self, st):
        """The people an alert can go to right now, you first."""
        out = []
        for psid, p in messenger_chats(st).items():
            left = messenger_hours_left(p, self.now())
            if (p.get("hello") and not p.get("stopped") and not p.get("paused") and psid not in self.off
                    and not self.blocked(p) and left is not None and left > 0):
                out.append(psid)
        return sorted(out, key=lambda x: x != st.get("psid"))

    def send_alert(self, text, picture=None):
        st = load_messenger_state(self.state_file)
        people = self.reachable(st)
        if not people:
            mine = messenger_chats(st).get(st.get("psid") or "")
            print(f"{stamp()} Messenger: not sent - " + (
                "nobody can get it right now (24 hours up, STOP, or switched off)." if mine else
                "message your Page once, then press Connect & test in the app."))
            left = messenger_hours_left(mine, self.now()) if mine else None
            if left is not None and left <= 0:
                self.pause(st, st["psid"], mine)
                save_messenger_state(st, self.state_file)
            return
        chats = st["chats"]
        sent, picture_id = 0, None
        for psid in people:
            p = chats[psid]
            for attempt in range(3):
                try:
                    ok = self.say(st, psid, p, text)
                    break
                except MessengerError as e:  # a bad token: nobody will get it
                    self.trouble(st, e)
                    save_messenger_state(st, self.state_file)
                    return
                except Exception as e:
                    if attempt == 2:
                        self.trouble(st, e)
                        save_messenger_state(st, self.state_file)
                        return
                    time.sleep(10)
            if not ok:
                continue
            sent += 1
            if picture:
                try:
                    picture_id = messenger_picture(self.api, self.token, psid, picture, picture_id)
                except Exception:
                    picture_id = None  # the words are what matter; upload afresh for the next person
        print(f"{stamp()} Messenger: sent to {sent} of {len(people)} {'person' if len(people) == 1 else 'people'}.")
        st["error"] = ""
        save_messenger_state(st, self.state_file)


# --------------------------------------------------------------------------- pet roles (the Discord bot)

DISCORD_API = "https://discord.com/api/v10"
ROLES_STATE_FILE = os.path.join(HERE, "pet_alert_roles.json")
ROLES_EVERY = 15  # seconds between looks at who reacted on the picker
# What the bot may do in your server: make roles, give/take them, make the pet emojis,
# make the #pick-your-pets channel and its webhook, see and react to the picker message.
BOT_PERMISSIONS = ((1 << 4) | (1 << 6) | (1 << 10) | (1 << 11) | (1 << 14) | (1 << 16)
                   | (1 << 28) | (1 << 29) | (1 << 30) | (1 << 43))
# Pets that only ever spawn in one place: an unreadable name there pings their role.
ONLY_IN = {"SINGULARITY SCORPION": "The Event Horizon", "NEBULA LEVIATHAN": "The Nebula Drift"}
# Emoji for a pet whose picture we don't have yet (picked by a word in its name).
PET_EMOJI = {"HYDRA": "\U0001f409", "DRAGON": "\U0001f409", "WYRM": "\U0001f409", "SERPENT": "\U0001f40d",
             "SCORPION": "\U0001f982", "LION": "\U0001f981", "WOLF": "\U0001f43a", "BUNNY": "\U0001f430",
             "LEVIATHAN": "\U0001f40b", "TORTOISE": "\U0001f422", "RAY": "\U0001f41f", "OWL": "\U0001f989",
             "PARROT": "\U0001f99c", "EAGLE": "\U0001f985", "BAT": "\U0001f987", "MOTH": "\U0001f98b",
             "KITSUNE": "\U0001f98a", "STAG": "\U0001f98c", "PHOENIX": "\U0001f525", "LYNX": "\U0001f431"}
SPARE_EMOJI = ["\U0001f534", "\U0001f7e0", "\U0001f7e1", "\U0001f7e2", "\U0001f535", "\U0001f7e3", "\U0001f7e4",
               "⚫", "⚪", "\U0001f536", "\U0001f537", "⭐", "\U0001f319", "☀️", "\U0001f30a", "⚡"]


class DiscordError(Exception):
    def __init__(self, status, text):
        super().__init__(f"{status} {text}")
        self.status, self.text = status, text

    @property
    def code(self):
        try:
            return json.loads(self.text).get("code")
        except Exception:
            return None


def emoji_name(pet):
    return (re.sub(r"[^a-z0-9]+", "_", pet.lower()).strip("_") or "pet")[:32].ljust(2, "_")


def emoji_image(path):
    """A pet picture as a 128x128 PNG data URI, the size Discord wants for emojis."""
    im = Image.open(path).convert("RGBA")
    im.thumbnail((128, 128), Image.LANCZOS)
    out = Image.new("RGBA", (128, 128), (0, 0, 0, 0))
    out.paste(im, ((128 - im.width) // 2, (128 - im.height) // 2))
    buf = io.BytesIO()
    out.save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def emoji_text(emoji):
    """'halo_lion:123' -> '<:halo_lion:123>' (how a server emoji is written in a message)."""
    return f"<:{emoji}>" if ":" in emoji else emoji


def saved_role_ids(state=None):
    """{pet key: Discord role id} from pet_alert_roles.json."""
    if state is None:
        try:
            with open(ROLES_STATE_FILE, encoding="utf-8") as f:
                state = json.load(f)
        except (OSError, ValueError):
            return {}
    return {k: e["role_id"] for k, e in (state.get("roles") or {}).items() if isinstance(e, dict) and e.get("role_id")}


class RoleBot:
    """Runs beside the watcher. Keeps a Discord role for every 'role:' pet in the settings,
    plus a #pick-your-pets channel with one message: react with a pet to get its role,
    take the reaction away to lose it. Spawns then ping just that pet's role."""

    def __init__(self, discord, pictures, state_file=ROLES_STATE_FILE, every=ROLES_EVERY):
        self.discord = discord
        self.pictures = pictures
        self.state_file = state_file
        self.every = every
        self.settings = None
        self.live = {}            # role key -> role id, for roles that are ready to ping
        self.token = None
        self.me = None
        self.last_problem = None
        self.invite_sent = False
        try:
            with open(state_file, encoding="utf-8") as f:
                self.state = json.load(f)
        except (OSError, ValueError):
            self.state = {}

    def start(self):
        threading.Thread(target=self._loop, daemon=True).start()

    # -- what the watcher asks
    def role_ids(self, sp, unreadable=False):
        s, live = self.settings, self.live
        if not s or not live:
            return []
        hits = []
        for pr in s.roles:
            rid = live.get(pr.key)
            if not rid:
                continue
            if unreadable:
                if place_matches(ONLY_IN.get(pr.pet, ""), sp.place):
                    hits.append((pr, rid))
            elif any(pr.matches(n) for n in [sp.name] + list(sp.readings) if n):
                hits.append((pr, rid))
        # The most exact pet wins: a GALAXY DRAGON pings @Galaxy Dragon, not @Dragon as well.
        return [rid for pr, rid in hits
                if not any(len(o.key) > len(pr.key) and pr.key in o.key for o, _ in hits)]

    # -- the loop
    def _loop(self):
        while True:
            try:
                self.tick()
                if self.last_problem and self.live:
                    print(f"{stamp()} Pet roles are working again.")
                    self.last_problem = None
            except DiscordError as e:
                self.problem(f"Discord said no ({e.status}): {e.text[:200]}")
            except Exception as e:
                self.problem(f"{e.__class__.__name__}: {e}")
            time.sleep(self.every)

    def problem(self, text):
        if text != self.last_problem:
            self.last_problem = text
            print(f"{stamp()} ! Pet roles: {text}")

    def gone(self, err):
        """Forget Discord things that were deleted, so the next look makes them again."""
        if err.code in (10003, 10015):  # unknown channel / webhook: the picker channel went away
            for k in ("picker_channel", "picker_hook", "picker_message"):
                self.state.pop(k, None)
        elif err.code == 10008:  # unknown message: the picker message was deleted
            self.state.pop("picker_message", None)
        else:
            return
        self.save()

    def save(self):
        try:
            tmp = self.state_file + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.state, f, indent=1)
            os.replace(tmp, self.state_file)
        except OSError as e:
            self.problem(f"couldn't save {os.path.basename(self.state_file)}: {e}")

    def api(self, method, path, body=None, url=None, bot=True):
        url = url or DISCORD_API + path
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"User-Agent": "DiscordBot (https://discord.com, 2.0) PetAlert"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        if bot:
            headers["Authorization"] = "Bot " + self.token
        for _ in range(6):
            req = urllib.request.Request(url, data=data, method=method, headers=headers)
            try:
                with urllib.request.urlopen(req, timeout=20) as r:
                    raw = r.read()
                time.sleep(0.3)  # gentle on Discord's rate limits
                return json.loads(raw) if raw else None
            except urllib.error.HTTPError as e:
                raw = e.read().decode("utf-8", "replace")
                if e.code == 429:
                    try:
                        wait = float(json.loads(raw).get("retry_after", 2))
                    except Exception:
                        wait = 2.0
                    time.sleep(min(wait, 60) + 0.3)
                    continue
                raise DiscordError(e.code, raw)
        raise DiscordError(429, "still rate limited")

    def tick(self):
        s = self.settings
        if s is not None and s.discord and s.roles and not s.bot_token:
            # A second Pet Alert (on someone else's PC) posting to the same Discord: no bot
            # here, so nothing is made or changed - just ping the roles the main PC made.
            saved = saved_role_ids(self.state)
            self.live = {pr.key: saved[pr.key] for pr in s.roles if pr.key in saved}
            return
        if s is None or not s.discord or not s.bot_token or not s.roles:
            self.live = {}
            return
        if s.bot_token != self.token:
            self.token, self.me, self.invite_sent = s.bot_token, None, False
        if self.me is None:
            try:
                self.me = self.api("GET", "/users/@me")
            except DiscordError as e:
                if e.status == 401:
                    self.live = {}
                    self.problem("the bot token in pet_alert_settings.txt is wrong. In the Discord developer page "
                                 "open your app > Bot > Reset Token, and paste the new one.")
                    return
                raise
        if self.state.get("webhook") != s.discord:
            hook = self.api("GET", "", url=s.discord, bot=False)
            if self.state.get("guild_id") != hook["guild_id"]:
                self.state = {}
            self.state.update(webhook=s.discord, guild_id=hook["guild_id"], alerts_channel=hook["channel_id"])
            self.save()
        gid = self.state["guild_id"]
        try:
            self.api("GET", f"/guilds/{gid}")
        except DiscordError as e:
            if e.status in (403, 404):
                self.live = {}
                self.ask_invite(s, gid)
                return
            raise
        self.sync(s, gid)

    def ask_invite(self, s, gid):
        if self.invite_sent:
            return
        self.invite_sent = True
        link = (f"https://discord.com/oauth2/authorize?client_id={self.me['id']}&scope=bot"
                f"&permissions={BOT_PERMISSIONS}&guild_id={gid}&disable_guild_select=true")
        print(f"{stamp()} Pet roles: the bot isn't in your server yet. Open this link and press Authorize:\n    {link}")
        self.discord.post(s.discord, "\U0001f916 **One more step for pet roles:** add the Pet Alert bot to this "
                                     f"server. Open this link and press **Authorize**:\n{link}")

    # -- keeping Discord in line with the settings
    def sync(self, s, gid):
        st = self.state.setdefault("roles", {})
        wanted = {r.key: r for r in s.roles}
        self.sync_roles(s, gid, st, wanted)
        self.sync_emojis(gid, st, wanted)
        try:
            cid, hook = self.picker_channel(s, gid)
            mid = self.picker_message(s, hook, st, wanted)
            self.sync_reactions(cid, mid, st, wanted)
            self.sync_members(gid, cid, mid, st, wanted)
        except DiscordError as err:
            self.gone(err)
            raise
        first = not self.live
        self.live = {k: st[k]["role_id"] for k in wanted}
        if first:
            print(f"{stamp()} Pet roles are ready: {', '.join('@' + r.title for r in s.roles)} "
                  f"(people pick them in #{s.roles_channel}).")
            if not self.state.get("announced"):
                self.state["announced"] = True
                self.save()
                self.discord.post(s.discord, f"\U0001f514 **Pet roles are ready!** Pick the pets you want to be "
                                             f"pinged for in <#{cid}>. Spawns of those pets now ping just their "
                                             "role instead of @everyone.")

    def sync_roles(self, s, gid, st, wanted):
        roles = {r["id"]: r for r in self.api("GET", f"/guilds/{gid}/roles")}
        for key, pr in wanted.items():
            e = st.setdefault(key, {})
            if e.get("role_id") in roles:
                continue
            found = next((r for r in roles.values() if r["name"].lower() == pr.title.lower()), None)
            if not found:
                found = self.api("POST", f"/guilds/{gid}/roles", {"name": pr.title, "mentionable": True})
                print(f"{stamp()} Made the Discord role @{pr.title}")
            e.update(role_id=found["id"], granted={})
            self.save()

    def sync_emojis(self, gid, st, wanted):
        """Each pet's reaction emoji: its own picture once we have one (a server emoji)."""
        used = {st[k].get("emoji") for k in wanted if st[k].get("emoji")}
        server = None
        for key, pr in wanted.items():
            e = st[key]
            cur = e.get("emoji")
            pic = self.pictures.find(pr.pet)
            if cur and (":" in cur or not pic or e.get("no_custom")):
                continue
            if pic:
                try:
                    if server is None:
                        server = {x["name"]: x for x in self.api("GET", f"/guilds/{gid}/emojis")}
                    name = emoji_name(pr.pet)
                    em = server.get(name) or self.api("POST", f"/guilds/{gid}/emojis",
                                                       {"name": name, "image": emoji_image(pic), "roles": []})
                    server[name] = em
                    if cur:
                        e.setdefault("old_emojis", []).append(cur)
                    e["emoji"] = f"{em['name']}:{em['id']}"
                    used.add(e["emoji"])
                    self.save()
                    continue
                except DiscordError as err:
                    e["no_custom"] = True  # e.g. the server's emoji slots are full
                    self.problem(f"couldn't make a {pr.title} emoji ({err.status}); using a plain one.")
            if not cur:
                pick = next((v for w, v in PET_EMOJI.items() if w in pr.pet.split() and v not in used), None)
                e["emoji"] = pick or next((v for v in SPARE_EMOJI if v not in used), "⭐")
                used.add(e["emoji"])
                self.save()

    def picker_channel(self, s, gid):
        cid, hook = self.state.get("picker_channel"), self.state.get("picker_hook")
        if cid and hook and self.state.get("picker_channel_name") == s.roles_channel:
            return cid, hook
        chans = self.api("GET", f"/guilds/{gid}/channels")
        ch = next((c for c in chans if c.get("type") == 0 and c.get("name") == s.roles_channel), None)
        if not ch:
            # Everyone can see it and react, nobody can chat in it.
            ch = self.api("POST", f"/guilds/{gid}/channels", {
                "name": s.roles_channel, "type": 0,
                "topic": "React to pick the pets you want to be pinged for.",
                "permission_overwrites": [{"id": gid, "type": 0, "deny": str(1 << 11),
                                           "allow": str((1 << 6) | (1 << 10) | (1 << 16))}]})
            print(f"{stamp()} Made the #{s.roles_channel} channel.")
        hooks = self.api("GET", f"/channels/{ch['id']}/webhooks")
        h = next((h for h in hooks if h.get("token") and h.get("name") == "Pet Alert"), None)
        if not h:
            h = self.api("POST", f"/channels/{ch['id']}/webhooks", {"name": "Pet Alert"})
        self.state.update(picker_channel=ch["id"], picker_channel_name=s.roles_channel,
                          picker_hook=f"{DISCORD_API}/webhooks/{h['id']}/{h['token']}")
        self.state.pop("picker_message", None)
        self.save()
        return ch["id"], self.state["picker_hook"]

    def picker_message(self, s, hook, st, wanted):
        lines = [f"{emoji_text(st[k]['emoji'])}  **{pr.title}** — {pr.size_text}" for k, pr in wanted.items()]
        alerts = self.state.get("alerts_channel")
        body = {"allowed_mentions": {"parse": []}, "embeds": [{
            "title": "\U0001f514 Pick your pet pings",
            "description": ("React with a pet to get pinged when it spawns. Take your reaction away to stop.\n\n"
                            + "\n".join(lines)
                            + (f"\n\nSpawns are posted in <#{alerts}>." if alerts else "")),
            "color": 0x5865F2,
            "footer": {"text": "Pet Alert · your role updates within a few seconds"}}]}
        sig = json.dumps(body, sort_keys=True)
        mid = self.state.get("picker_message")
        if not mid:
            mid = self.api("POST", "", url=hook + "?wait=true", body=body, bot=False)["id"]
            self.state.update(picker_message=mid, picker_sig=sig)
            if any(e.get("granted") for e in st.values()):
                print(f"{stamp()} Posted a new pick-your-pets message (the old one was deleted). "
                      "Everyone keeps the pet roles they had.")
            for e in st.values():
                # A new message has no reactions yet: don't take roles away for that.
                e["reacted"], e["granted"] = [], {}
            self.save()
        elif self.state.get("picker_sig") != sig:
            self.api("PATCH", "", url=f"{hook}/messages/{mid}", body=body, bot=False)
            self.state["picker_sig"] = sig
            self.save()
        return mid

    def react_path(self, cid, mid, emoji):
        return f"/channels/{cid}/messages/{mid}/reactions/{urllib.parse.quote(emoji)}"

    def sync_reactions(self, cid, mid, st, wanted):
        """The bot's own reactions show people what to click."""
        for key, e in st.items():
            reacted = e.setdefault("reacted", [])
            keep = [e["emoji"]] if key in wanted and e.get("emoji") else []
            for em in keep:
                if em not in reacted:
                    try:
                        self.api("PUT", self.react_path(cid, mid, em) + "/@me")
                    except DiscordError as err:
                        if err.code == 10014:  # that server emoji was deleted: make it again
                            e.pop("emoji", None)
                            e.pop("no_custom", None)
                            self.save()
                            continue
                        raise
                    reacted.append(em)
                    self.save()
            for em in [r for r in reacted if r not in keep]:
                try:
                    self.api("DELETE", self.react_path(cid, mid, em) + "/@me")
                except DiscordError:
                    pass
                reacted.remove(em)
                self.save()

    def reacters(self, cid, mid, emoji):
        users, after = {}, None
        while True:
            q = "?limit=100" + (f"&after={after}" if after else "")
            try:
                batch = self.api("GET", self.react_path(cid, mid, emoji) + q)
            except DiscordError as err:
                if err.code == 10014:
                    return users  # an old emoji that's gone
                raise
            for u in batch:
                if not u.get("bot"):
                    users[u["id"]] = u.get("global_name") or u.get("username") or u["id"]
            if len(batch) < 100:
                return users
            after = batch[-1]["id"]

    def sync_members(self, gid, cid, mid, st, wanted):
        """Reacted = has the role. People who got a role some other way are left alone."""
        for key, pr in wanted.items():
            e = st[key]
            users = {}
            for em in [e.get("emoji")] + e.get("old_emojis", []):
                if em:
                    users.update(self.reacters(cid, mid, em))
            granted = e.setdefault("granted", {})
            for uid, name in users.items():
                if uid not in granted:
                    self.api("PUT", f"/guilds/{gid}/members/{uid}/roles/{e['role_id']}")
                    granted[uid] = name
                    print(f"{stamp()} {name} picked @{pr.title}")
                    self.save()
            for uid in [u for u in granted if u not in users]:
                try:
                    self.api("DELETE", f"/guilds/{gid}/members/{uid}/roles/{e['role_id']}")
                except DiscordError as err:
                    if err.status != 404:  # 404: they left the server
                        raise
                print(f"{stamp()} {granted.pop(uid)} dropped @{pr.title}")
                self.save()


POPUP_APP_ID = r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"


def play_sound(settings):
    def run():
        try:
            if settings.sound_file and os.path.exists(settings.sound_file):
                winsound.PlaySound(settings.sound_file, winsound.SND_FILENAME)
            else:
                for _ in range(3):
                    winsound.Beep(880, 140)
                    winsound.Beep(1175, 140)
                    winsound.Beep(1568, 260)
                    time.sleep(0.25)
        except Exception as e:
            print(f"  ! sound failed: {e}")
    threading.Thread(target=run, daemon=True).start()


def show_popup(title, body):
    try:
        from winrt.windows.data.xml.dom import XmlDocument
        from winrt.windows.ui.notifications import ToastNotification, ToastNotificationManager
        doc = XmlDocument()
        doc.load_xml(
            '<toast scenario="reminder"><visual><binding template="ToastGeneric">'
            f"<text>{escape(title)}</text><text>{escape(body)}</text>"
            '</binding></visual><actions><action content="OK" arguments="dismiss" activationType="system"/></actions>'
            '<audio silent="true"/></toast>')
        ToastNotificationManager.create_toast_notifier(POPUP_APP_ID).show(ToastNotification(doc))
    except Exception as e:
        print(f"  ! pop-up failed: {e}")


def tier_for(s, sp):
    """('priority' | 'want' | 'list' | 'ignore', reason)"""
    names = [sp.name] + list(sp.readings)
    names = [n for n in names if n]
    if any(name_matches(i, n) for i in s.ignore for n in names):
        return "ignore", ""
    for e in s.priority:
        if any(name_matches(e, n) for n in names):
            return "priority", e
    if not sp.confident and any(place_matches(p, sp.place) for p in s.priority_places):
        return "priority", f"unreadable pet in {sp.place}"
    for e in s.wanted:
        if any(name_matches(e, n) for n in names):
            return "want", e
    if sp.color in s.colors:
        return "want", f"{sp.color} name"
    return "list", ""


def log_spawn(spawn, tier):
    new_file = not os.path.exists(LOG_FILE)
    try:
        with open(LOG_FILE, "a", newline="", encoding="utf-8") as f:
            wr = csv.writer(f)
            if new_file:
                wr.writerow(["time", "pet", "color", "place", "tier", "ocr_text"])
            wr.writerow([datetime.now().strftime("%Y-%m-%d %H:%M:%S"), spawn.name, spawn.color,
                         spawn.place, tier, " | ".join(spawn.readings)])
    except OSError as e:
        print(f"  ! could not write {os.path.basename(LOG_FILE)}: {e}")


# --------------------------------------------------------------------------- the watcher

RANK = {"ignore": 0, "list": 1, "want": 2, "priority": 3}
BANNER_EVERY = 0.6   # seconds between looks at the spawn banner (it stays up about 4 seconds)
BANNER_GONE = 3.0    # a banner not seen for this long has finished
REVIVE_WITHIN = 6.0  # ...unless it shows up again this soon after it first appeared
MATCH_WINDOW = 1800  # a chat line can be the same spawn as a banner from up to 30 minutes ago


def base_of(name):
    return " ".join(t for t in name.split() if t not in NAME_PREFIXES)


def spawns_match(a, b):
    """Could these two reads be the same spawn (e.g. its banner and, later, its chat line)?"""
    if a.place_key != b.place_key and ratio(a.place_key, b.place_key) < 0.75:
        return False
    if a.confident and b.confident:
        return base_of(a.name) == base_of(b.name) or ratio(squash(a.name), squash(b.name)) >= 0.8
    return True


def best_read(reads):
    """The best of several reads of one banner: the name most reads agree on (a clean
    known-pet read counts a bit extra), with the place and color most reads agree on."""
    named = [r for r in reads if r.name] or list(reads)
    # A read that saw the whole line beats reads with the start hidden (they lose the size).
    named = [r for r in named if not r.cut_front] or named
    votes = {}
    for r in named:
        # One clean read of a known pet beats several matching reads of garbage
        # ('MOON WYRM' once vs 'OAGOA' twice, as the banner faded in).
        votes[squash(r.name)] = votes.get(squash(r.name), 0) + 1 + 2 * r.quality
    name = max(votes, key=lambda n: (votes[n], len(n)))
    pool = [r for r in named if squash(r.name) == name]
    best = max(pool, key=lambda r: (r.quality, r.place_known))
    places = [r.place for r in reads if r.place_known] or [best.place]
    place = max(dict.fromkeys(places), key=places.count)
    colors = [r.color for r in pool]
    return dataclasses.replace(best, place=place, place_known=best.place_known or place in KNOWN_PLACES,
                               color=max(dict.fromkeys(colors), key=colors.count))


def related_names(a, b):
    """One read is the other cut short or with junk in front: 'BUNNY' / 'ANGEL BUNNY',
    'METEOR BEETLE' / 'SKYAT METEOR BEETLE'."""
    a, b = squash(a), squash(b)
    if len(a) < 4 or len(b) < 4:
        return False
    return a == b or a.endswith(b) or b.endswith(a) or a.startswith(b) or b.startswith(a)


def banner_score(b, sp):
    """How well a new read fits a banner we're following; None = it can't be that banner."""
    best, last = best_read(b["reads"]), b["reads"][-1]
    if best.place_known and sp.place_known and best.place_key != sp.place_key:
        return None
    h = max(sp.h, last.h, 10)
    same_spot = abs(last.y - sp.y) <= 0.6 * h
    names = [squash(r.name) for r in b["reads"][-4:] if r.name]
    sim = max((ratio(n, squash(sp.name)) for n in names), default=None) if sp.name else None
    if (sim is not None and sim >= 0.8) or (same_spot and best.confident and sp.confident
                                             and base_of(best.name) == base_of(sp.name)):
        return 2.0 + (sim or 0) + (0.5 if same_spot else 0)
    # Banners only ever move up the stack; a new one joins at the bottom.
    related = bool(sp.name) and any(related_names(n, sp.name) for n in names) and sp.y <= last.y + 0.6 * h
    if best.confident and sp.confident:
        # Two clearly different pets ('DRAGON' and 'GALAXY DRAGON' are both real pets),
        # unless one of the reads has junk in front of a known pet.
        return 0.8 if related and min(best.quality, sp.quality) < 2 else None
    if same_spot:
        return 1.0 + 0.5 * (sim or 0)  # a misread in the same spot
    if related:
        return 0.8  # part of the name cut off as the banner moved up
    if best.place_known and sp.place_known and not (sp.name and best.name):
        return 0.5  # same place, name unreadable in one of them: probably moved up
    return None


def align_banners(entries, reads):
    """{read index: entry index}, keeping top-to-bottom order, best total fit."""
    n, m = len(entries), len(reads)
    score = [[banner_score(entries[i], reads[j]) for j in range(m)] for i in range(n)]
    dp = [[0.0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            best = max(dp[i - 1][j], dp[i][j - 1])
            if score[i - 1][j - 1] is not None:
                best = max(best, dp[i - 1][j - 1] + score[i - 1][j - 1])
            dp[i][j] = best
    pairs, i, j = {}, n, m
    while i > 0 and j > 0:
        sc = score[i - 1][j - 1]
        if sc is not None and abs(dp[i][j] - (dp[i - 1][j - 1] + sc)) < 1e-9:
            pairs[j - 1] = i - 1
            i, j = i - 1, j - 1
        elif dp[i - 1][j] >= dp[i][j - 1]:
            i -= 1
        else:
            j -= 1
    return pairs


class Watcher:
    """Turns banner and chat reads into Discord messages, plus AFK-safety warnings."""

    def __init__(self, discord, now=time.time, pictures=None, rolebot=None, messenger=None):
        self.discord = discord
        self.now = now
        self.pictures = pictures or PetPictures()
        self.rolebot = rolebot       # pings picked pet roles instead of @everyone, once set up
        self.messenger = messenger   # priority pings in Facebook Messenger too, once set up
        self.relay = None            # two PCs on one channel: is the other one posting?
        self.last_full = None        # the latest picture of the game window
        self.tracker = Tracker()
        self.started = now()
        self.last_new = now()
        self.quiet_warned = False
        self.baseline_seen = False
        self.recent = {}
        self.posts = []              # what we posted lately, and from where
        self.banners = []            # banners on screen right now
        self.gone_banners = []       # banners that just disappeared (they may come back)
        self.history = PlaceHistory()
        self.posted_count = 0
        self.problem = None          # e.g. "Roblox is closed"
        self.problem_since = None
        self.problem_warned = False
        self.problem_detail = ""
        self.disconnect_text = None
        self.last_chat_note = 0.0

    # -- messages
    @property
    def standby(self):
        return bool(self.relay and self.relay.standby)

    def send(self, s, text, silent=False, ping=False):
        if not self.standby:
            self.discord.post(s.discord, text, silent=silent, ping=ping)

    def spawn_message(self, sp, tier, reason, t=None):
        t = t or datetime.now().strftime("%H:%M")
        name = sp.name or "(name unreadable)"
        note = " *(size unknown)*" if sp.cut_front and sp.name else ""
        if tier == "priority":
            if sp.confident or not reason.startswith("unreadable"):
                return f"@everyone \U0001f6a8 **{name}**{note} appeared in **{sp.place}**! \U0001f6a8  `{t}`"
            read = " / ".join(sp.readings) or "nothing"
            return (f"@everyone \U0001f6a8 Unidentified spawn in **{sp.place}** (read as \"{read}\") - "
                    f"may be a priority pet.  `{t}`")
        if tier == "want":
            return f"⭐ **{name}**{note} appeared in **{sp.place}**!  ({reason})  `{t}`"
        return f"`{t}` {COLOR_EMOJI.get(sp.color, '')} **{name}**{note} — {sp.place}"

    def alert_card(self, sp, tier, reason, roles, everyone=True):
        """(message text, card) for a ping or a wanted pet, laid out like the big notifier bots.
        everyone: with no role to ping, ping @everyone (off when pet roles are in use)."""
        unread = not sp.confident and reason.startswith("unreadable")
        if unread:
            read = " / ".join(sp.readings) or "nothing"
            text = f"Unidentified spawn in **{sp.place}** - may be a priority pet."
            title = f"❓ Unidentified spawn · {sp.place}"
            lines = [f"\U0001f50e **Read as:** \"{read}\"", "Check the screenshot below."]
        else:
            facts = PET_INFO.find(sp.name)
            pet = facts.name if facts else (base_of(sp.name).title() or sp.name.title())
            size = " ".join(w.title() for w in sp.name.split() if w in NAME_PREFIXES) or "Normal"
            text = f"**{sp.name}** spawned in **{sp.place}**!"
            if sp.cut_front:
                size = "Unknown (banner partly covered)"
                text += f" Size unknown - {reason}." if reason.startswith("possibly") else " Size unknown."
            title = ("\U0001f6a8" if tier == "priority" else "⭐") + f" {pet} Spawned!!"
            lines = [f"\U0001f43e **Pet:** {pet}", f"\U0001f4cf **Size:** {size}", f"\U0001f4cd **Location:** {sp.place}"]
            if facts:
                lines.append(f"✨ **Ability:** {facts.ability}")
            lines.append(f"\U0001f3a8 **Name color:** {COLOR_EMOJI.get(sp.color, '')} {sp.color}")
        lines.append(f"⏱️ **Spawned:** <t:{int(time.time())}:R>")
        if tier == "priority":
            who = " ".join(f"<@&{r}>" for r in roles) if roles else ("@everyone" if everyone else "")
            content = f"{who} \U0001f6a8 {text}".lstrip()
        else:
            content = f"⭐ {text}  ({reason})"
        card = {"title": title, "description": "\n".join(lines), "color": COLOR_BAR.get(sp.color, 0x5865F2),
                "footer": {"text": "Pet Alert"},
                "timestamp": datetime.now().astimezone().isoformat(timespec="seconds")}
        return content, card

    def post_spawn(self, s, sp, tier, reason, silent=False, screenshot=False, roles=()):
        """A spawn post. Pings and wanted pets get a full card (pet picture, details and a
        screenshot of the game); the running list gets a line, with the pet's picture beside
        it when we have one."""
        if self.standby:
            print(f"{stamp()} (not posted: the main PC is posting)")
            return None
        files = []
        pic = self.pictures.find(sp.name)
        if pic:
            try:
                with open(pic, "rb") as f:
                    files.append(("pet" + os.path.splitext(pic)[1].lower(), f.read()))
            except OSError:
                pic = None
        if tier in ("priority", "want"):
            # With pet roles on, only the people who picked a pet get pinged - never @everyone.
            everyone = not s.roles
            content, embed = self.alert_card(sp, tier, reason, roles, everyone=everyone)
            if pic:
                embed["thumbnail"] = {"url": "attachment://" + files[0][0]}
            if screenshot and self.last_full is not None:
                files.append(("game.jpg", jpeg_bytes(self.last_full)))
                embed["image"] = {"url": "attachment://game.jpg"}
            ping = tier == "priority" and not roles and everyone
            self.discord.post(s.discord, content, ping=ping, roles=roles if tier == "priority" else (),
                              embed=embed, files=files, fallback=content)
            return {"card": True}
        t = datetime.now().strftime("%H:%M")
        msg = self.list_text(sp, tier, reason, t)
        keep = {}  # Discord fills in the message's id, so it can be fixed later
        if not pic:
            self.discord.post(s.discord, msg, silent=silent, keep=keep)
            return {"keep": keep, "embed": None, "t": t, "tier": tier, "reason": reason}
        embed = {"color": COLOR_BAR.get(sp.color, 0x5865F2), "description": msg,
                 "thumbnail": {"url": "attachment://" + files[0][0]}}
        self.discord.post(s.discord, "", silent=silent, embed=embed, files=files, fallback=msg, keep=keep)
        return {"keep": keep, "embed": embed, "t": t, "tier": tier, "reason": reason}

    def list_text(self, sp, tier, reason, t):
        msg = self.spawn_message(sp, tier, reason, t=t)
        facts = PET_INFO.find(sp.name) if sp.name else None
        if facts:
            msg += f"\n✨ *{facts.ability}*"
        return msg

    def fix_post(self, s, p, sp):
        """The chat shows the whole name of a spawn whose banner had its start (the size)
        covered: correct what we posted. True when it did."""
        old = p["sp"]
        if not (old.cut_front and sp.confident and sp.name and old.name):
            return False
        have, full = old.name.split(), sp.name.split()
        extra = [w for w in full if w not in have]
        if not extra or any(w not in full for w in have) or any(w not in NAME_PREFIXES for w in extra):
            return False  # only ever add the size words the banner was missing
        new = dataclasses.replace(old, name=sp.name, cut_front=False)
        p["sp"] = new
        print(f"{stamp()} (the chat shows the whole name: {new.label()} - fixing the post)")
        msg = p.get("msg")
        if not msg:
            return True  # it wasn't posted (running list off)
        keep = msg.get("keep")
        if keep is not None and hasattr(self.discord, "edit"):
            text = self.list_text(new, msg["tier"], msg["reason"], msg["t"])
            if msg.get("embed"):
                payload = {"embeds": [dict(msg["embed"], description=text)]}
            else:
                payload = {"content": text}
            self.discord.edit(s.discord, keep, payload)
        else:
            self.status(s, "info", "Name corrected", f"{old.name} in {new.place} was a **{new.name}**.")
        return True

    def hidden_size_alert(self, s, sp):
        """The banner's start (the size) was covered. If some size would make it a pet you're
        waiting for, ping anyway: better a false alarm than a missed COLOSSAL.
        Returns (reason, roles) or None."""
        sizes, roles = [], []
        for size in NAME_PREFIXES:
            if size in sp.name.split():
                continue
            alt = dataclasses.replace(sp, name=f"{size} {sp.name}", cut_front=False)
            r = self.rolebot.role_ids(alt) if self.rolebot else []
            if r or tier_for(s, alt)[0] == "priority":
                sizes.append(size)
                roles += [x for x in r if x not in roles]
        if not sizes:
            return None
        names = [z.title() for z in sizes]
        either = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " or " + names[-1]
        return f"possibly {either}", roles

    STATUS_COLORS = {"warn": 0xF0B232, "ok": 0x23A55A, "info": 0x5865F2}

    def status(self, s, level, title, detail=""):
        """A short system notice (Roblox closed, disconnected, ...) as a slim card.
        level: 'warn' (notifies), 'ok' or 'info' (silent)."""
        if self.standby:
            return  # the main PC is the one talking in the channel
        embed = {"title": title, "color": self.STATUS_COLORS[level], "footer": {"text": "Pet Alert"},
                 "timestamp": datetime.now().astimezone().isoformat(timespec="seconds")}
        if detail:
            embed["description"] = detail
        self.discord.post(s.discord, "", silent=level != "warn", embed=embed,
                          fallback=f"**{title}**" + (f" - {detail}" if detail else ""))

    # -- the big spawn banner
    def on_banner(self, spawns, s):
        """Follow each banner from frame to frame. Banners stack: new ones join at the
        bottom, old ones leave from the top and the rest move up, so the order never
        changes - line up this frame's banners with the ones we're following, in order."""
        now = self.now()
        entries = sorted(self.banners, key=lambda b: b["reads"][-1].y)
        reads = sorted(spawns, key=lambda r: r.y)
        pairs = align_banners(entries, reads)
        seen = []
        for j, sp in enumerate(reads):
            if j in pairs:
                b = entries[pairs[j]]
            else:
                b = self.revive(sp, now) or {"reads": [], "first": now, "last": now, "done": False}
                if b not in self.banners:
                    self.banners.append(b)
            seen.append(b)
            b["reads"].append(sp)
            b["last"] = now
            if not b["done"] and self.banner_ready(b, s):
                self.finish_banner(b, s)
        for b in list(self.banners):
            if b not in seen and now - b["last"] > BANNER_GONE:
                if not b["done"]:
                    self.finish_banner(b, s, gone=True)
                self.banners.remove(b)
                self.gone_banners.append(b)
        self.gone_banners = [g for g in self.gone_banners if now - g["first"] <= REVIVE_WITHIN]

    def revive(self, sp, now):
        """A banner we stopped following because it couldn't be read for a few seconds
        (fading, or covered by the ones stacking around it) that is readable again. It's
        the same banner - not a new spawn - if it's in the same place, hasn't moved down
        the stack, and appeared only seconds ago."""
        pick, top = None, None
        for g in self.gone_banners:
            last = g["reads"][-1]
            if now - g["first"] > REVIVE_WITHIN or sp.y > last.y + 0.6 * max(sp.h, last.h, 10):
                continue
            sc = banner_score(g, sp)
            if sc is not None and (top is None or sc > top):
                pick, top = g, sc
        if pick:
            self.gone_banners.remove(pick)
            if not pick.get("posted"):
                pick["done"] = False  # it was never readable enough to post: it still can be
            print(f"{stamp()} (same banner again: {sp.label()})")
        return pick

    @staticmethod
    def banner_clear(b):
        """A known pet, or an unknown one read the same way twice in a known place."""
        best = best_read(b["reads"])
        if best.quality >= 1:
            return True
        names = [squash(r.name) for r in b["reads"]]
        return best.place_known and names.count(squash(best.name)) >= 2

    def banner_ready(self, b, s):
        best = best_read(b["reads"])
        if not best.place_known:
            return False  # wait: a later read may get the place right
        if best.quality >= 1 and tier_for(s, best)[0] in ("priority", "want"):
            return True  # big letters: one clean read of a wanted pet is enough - ping right away
        if best.cut_front:
            return False  # its start (the size) is covered: wait for a clear read, or post when it's gone
        # Others wait for 3 reads (about 1.5 s) so the color is the one most reads agree on;
        # a name we don't know waits for 5, so a clean read of a known pet gets its chance.
        return len(b["reads"]) >= (3 if best.quality >= 1 else 5) and self.banner_clear(b)

    def finish_banner(self, b, s, gone=False):
        b["done"] = True
        best = best_read(b["reads"])
        if gone and not self.banner_clear(b):
            # Can't tell what it was. Still worth a ping if it could be a priority pet.
            if not (best.place_known and len(b["reads"]) >= 2 and tier_for(s, best)[0] == "priority"):
                print(f"{stamp()} Couldn't read a banner: {' / '.join(r.label() for r in b['reads'])}")
                return
        if best.quality == 0 and best.name:
            bases = set(KNOWN_BASES) | set(self.pictures.names()) | set(PET_INFO.names())
            full = complete_fragment(best.name, bases, self.history.seen_in(best.place))
            if full:
                print(f"{stamp()} (read '{best.name}' - the rest was cut off: {full})")
                best = dataclasses.replace(best, name=full, quality=1, confident=True)
        b["posted"] = True
        self.report(best, s, "banner")

    # -- the chat
    def on_frame(self, frame, s):
        if frame and not chat_readable(frame):
            if self.now() - self.last_chat_note > 600:
                self.last_chat_note = self.now()
                print(f"{stamp()} (The chat has no background right now, so I'm not trusting it. "
                      "The banner still works.)")
            frame = Frame()
        fresh, baseline = self.tracker.update(frame)
        if baseline:
            self.note_baseline(s, baseline)
        # Spawns come a minute or more apart. More than 3 "new" chat lines at once means the
        # chat was re-read differently (or was hidden a long time); don't flood the list.
        burst = len(fresh) > 3
        for sp in fresh:
            self.report(sp, s, "chat", quiet_list=burst)

    def note_baseline(self, s, baseline):
        if self.baseline_seen:
            return
        self.baseline_seen = True
        print(f"{stamp()} Already in chat when I started ({len(baseline)} spawn messages):")
        for sp in baseline:
            tier, reason = tier_for(s, sp)
            print(f"           {sp.label()}" + (f"   <- {tier}: {reason} (old)" if tier in ("priority", "want") else ""))

    # -- posting
    def report(self, sp, s, source, quiet_list=False):
        now = self.now()
        self.last_new = now
        if self.quiet_warned:
            self.quiet_warned = False
            self.status(s, "ok", "Spawns detected again")
        tier, reason = tier_for(s, sp)
        # Pets people picked as a role ping that role (and only that role).
        roles = []
        if self.rolebot and tier != "ignore":
            roles = self.rolebot.role_ids(sp, unreadable=tier == "priority" and reason.startswith("unreadable"))
            if roles and tier != "priority":
                tier, reason = "priority", "a picked pet role"
        if sp.cut_front and sp.name and tier not in ("priority", "ignore"):
            hidden = self.hidden_size_alert(s, sp)
            if hidden:
                tier, (reason, roles) = "priority", hidden
        # Every banner is followed by its chat line: post each spawn once.
        other = "chat" if source == "banner" else "banner"
        for p in reversed(self.posts):
            if now - p["t"] > MATCH_WINDOW:
                break
            if p[source] or not p[other] or not spawns_match(p["sp"], sp):
                continue
            p[source] = True
            fixed = source == "chat" and self.fix_post(s, p, sp)
            if RANK[tier] <= RANK[p["tier"]]:
                if not fixed:
                    print(f"{stamp()} (also in the {source}: {sp.label()})")
                return
            break  # this read says more (say, a priority pet the other misread): post it
        if source == "chat" and not sp.place_known and tier != "priority":
            print(f"{stamp()} Chat line too unclear to post: {sp.label()}")
            return
        log_spawn(sp, f"{tier} ({source})")
        entry = {"t": now, "sp": sp, "tier": tier, "banner": source == "banner", "chat": source == "chat"}
        self.posts.append(entry)
        self.posts = [p for p in self.posts if now - p["t"] <= MATCH_WINDOW]
        if tier == "ignore":
            print(f"{stamp()} New (ignored): {sp.label()}")
            return
        key = (squash(sp.name), sp.place_key)
        if tier in ("priority", "want") and key in self.recent and now - self.recent[key] < 45:
            tier = "list"  # same pet, same place, seconds ago: don't ping twice
        self.recent[key] = now
        self.posted_count += 1
        where = "" if source == "banner" else " [from chat]"
        if tier == "priority":
            who = f" -> pinging {len(roles)} pet role(s)" if roles else " -> @everyone"
            print(f"\n\033[1;37;41m {stamp()} PRIORITY: {sp.label()} ({reason}){where}{who} \033[0m\n")
            entry["msg"] = self.post_spawn(s, sp, tier, reason, screenshot=True, roles=roles)
            if self.messenger and self.own_priority(s, sp):
                self.messenger.alert(messenger_text(sp, reason), self.pictures.find(sp.name))
        elif tier == "want":
            print(f"\033[1;30;43m {stamp()} WANTED: {sp.label()} ({reason}){where} \033[0m")
            entry["msg"] = self.post_spawn(s, sp, tier, reason, screenshot=True)
        elif quiet_list:
            print(f"{stamp()} Re-read (not posted): {sp.label()}{where}")
        else:
            print(f"{stamp()} New: {sp.label()}{where}")
            if s.post_all:
                entry["msg"] = self.post_spawn(s, sp, tier, reason, silent=True)
        if tier in ("priority", "want"):
            if s.sound:
                play_sound(s)
            if s.popup:
                show_popup(f"{sp.name or 'Pet'} spawned!", f"{sp.name} appeared in {sp.place} ({reason})")

    @staticmethod
    def own_priority(s, sp):
        """A priority pet by your own settings - not only one somebody picked as a role."""
        if tier_for(s, sp)[0] == "priority":
            return True
        if sp.cut_front and sp.name:  # the size was covered: would any size make it one?
            return any(tier_for(s, dataclasses.replace(sp, name=f"{z} {sp.name}", cut_front=False))[0] == "priority"
                       for z in NAME_PREFIXES if z not in sp.name.split())
        return False

    def check_quiet(self, s):
        if not s.quiet_minutes or self.quiet_warned:
            return
        quiet = self.now() - self.last_new
        if quiet >= s.quiet_minutes * 60:
            self.quiet_warned = True
            mins = int(quiet // 60)
            print(f"{stamp()} No new spawn for {mins} minutes - sending a warning.")
            self.status(s, "warn", f"No spawns for {mins} minutes", "Roblox may be frozen or disconnected.")

    # -- window / connection problems
    def set_problem(self, s, problem, detail=""):
        """problem: None when all is fine, else a short title ('Roblox is closed')."""
        now = self.now()
        if problem != self.problem:
            if problem is None and self.problem_warned and not s.rejoin:
                self.status(s, "ok", "Monitoring resumed", "Roblox is visible again.")
            self.problem, self.problem_since, self.problem_warned = problem, now, False
            self.problem_detail = detail
            if problem:
                print(f"{stamp()} {problem}. {detail}")
        elif problem and not self.problem_warned and now - self.problem_since >= 60:
            self.problem_warned = True
            if not s.rejoin:  # with auto-rejoin on, Roblox closing is part of rejoining: no post
                self.status(s, "warn", problem, self.problem_detail)

    def set_disconnect(self, s, text):
        if text and not self.disconnect_text:
            print(f"{stamp()} Roblox shows a disconnect message: {text}")  # log only, not Discord
        elif not text and self.disconnect_text:
            print(f"{stamp()} The disconnect message is gone.")
        self.disconnect_text = text


def watch(debug=False, one_copy=None):
    """one_copy: a OneCopy; when a newer Pet Alert starts (or the app stops it), returns True."""
    enable_console_colors()
    set_dpi_aware()
    print("=" * 66)
    print(" Roblox Pet Alert - reading spawn banners and chat, posting to Discord.")
    print(" Leave this window open. Press Ctrl+C to stop." if HAS_CONSOLE else
          " Running in the background - start and stop it in the Pet Alert app.")
    print("=" * 66)
    run_started = datetime.now().isoformat(timespec="seconds")
    roblox_state = "starting"
    last_status_write = 0.0
    cfg = SettingsFile(SETTINGS_FILE)
    s = cfg.get()
    ocr = Ocr()
    discord = Discord()
    pictures = PetPictures()
    rolebot = RoleBot(discord, pictures)
    rolebot.settings = s
    rolebot.start()
    messenger = Messenger()
    w = Watcher(discord, pictures=pictures, rolebot=rolebot, messenger=messenger)
    relay = Relay()
    w.relay = relay
    messenger.notify = lambda level, title, detail="": w.status(cfg.settings, level, title, detail)
    rejoiner = Rejoiner(w)
    awake = None
    capture_how = None
    last_disconnect_check = 0.0
    last_status = time.time()
    next_chat = 0.0
    chat_bad = 0
    last_learn = 0.0
    index_noted = False
    if not s.discord:
        print("\n  >>> Discord is not set up yet. Open 'HOW TO SET UP DISCORD.txt'. <<<\n")
    print(f"{stamp()} Pet pictures saved so far: {len(w.pictures.names())}. Open the Index in Roblox and "
          "click through the places - I save a picture of every pet I see there.")

    while True:
        started = time.time()
        if one_copy and (one_copy.replaced() or one_copy.quit_requested()):
            if one_copy.quit_requested():
                print(f"\n{stamp()} Stopped from the Pet Alert app.")
            else:
                print(f"\n{stamp()} A new Pet Alert window was started - this one is closing, "
                      "so spawns aren't posted twice.")
            write_status(running=False, started=run_started, posted=w.posted_count, roblox="", problem="")
            relay.stop()  # let the other PC take over right away
            messenger.wait(10)  # finish sending anything still queued
            discord.wait(10)
            return True
        if time.time() - last_status_write >= 2:
            last_status_write = time.time()
            write_status(running=True, started=run_started, posted=w.posted_count,
                         roblox="disconnected" if w.disconnect_text else roblox_state,
                         problem=w.problem or "", rejoin_tries=rejoiner.tries, turn=relay.turn)
        s = cfg.get()
        rolebot.settings = s
        relay.tick(s, roblox_state == "ok" and not w.disconnect_text)
        discord.username = s.post_as or relay.base  # (the webhook's name also holds the status card's id)
        messenger.tick(s)
        if s.keep_awake != awake:
            set_keep_awake(s.keep_awake)
            awake = s.keep_awake
        frame = None
        try:
            hwnd = find_roblox_window()
            if not hwnd:
                roblox_state = "closed"
                w.set_problem(s, "Roblox is closed", "Spawns can't be read until it's open again.")
                rejoiner.tick(s, "closed")
                time.sleep(3)
                continue
            if user32.IsIconic(hwnd):
                roblox_state = "minimized"
                w.set_problem(s, "Roblox is minimized", "Restore the window - it can stay behind other windows.")
                rejoiner.tick(s, "minimized")
                time.sleep(3)
                continue
            full, how = capture_window(hwnd)
            if full is None:
                time.sleep(3)
                continue
            roblox_state = "ok"
            w.set_problem(s, None)
            if how != capture_how:
                capture_how = how
                print(f"{stamp()} " + ("Reading the Roblox window directly - fine behind other windows, "
                                       "just don't minimize it." if how == "window" else
                                       "Reading the screen - keep Roblox visible."))
            if time.time() - last_disconnect_check > 10:
                last_disconnect_check = time.time()
                w.set_disconnect(s, disconnect_message(full, ocr))
            if rejoiner.tick(s, "ok", hwnd, w.disconnect_text) == "launched":
                continue
            bases = (set(KNOWN_BASES) | base_names(s.priority + s.wanted) | set(w.pictures.names())
                     | set(PET_INFO.names()))
            places = KNOWN_PLACES + [p for p in PET_INFO.places()
                                     if squash(p) not in {squash(k) for k in KNOWN_PLACES}]
            banner = read_banner(full, ocr, bases, places)
            w.last_full = full
            if index_is_open(banner.words) and time.time() - last_learn > 1.0:
                last_learn = time.time()
                if not index_noted:
                    index_noted = True
                    print(f"{stamp()} The Index is open - saving pet pictures.")
                    full.save(os.path.join(HERE, "debug_index.png"))
                new = w.pictures.learn(full, ocr, bases)
                if new:
                    print(f"{stamp()} Saved pictures of: {', '.join(new)} ({len(w.pictures.names())} pets so far)")
            if time.time() >= next_chat:
                frame = analyze(chat_part(full, s.chat_area), ocr, bases, places, debug=debug)
                # A see-through chat gets ignored anyway: look at it less often to save CPU.
                chat_bad = 0 if chat_readable(frame) else chat_bad + 1
                next_chat = time.time() + (s.check_every if chat_bad < 5 else max(s.check_every, 6.0))
        except Exception as e:
            print(f"{stamp()} Read failed ({e.__class__.__name__}: {e}); retrying...")
            time.sleep(2)
            continue

        w.on_banner(banner, s)
        if frame is not None:
            w.on_frame(frame, s)
        w.check_quiet(s)
        if time.time() - last_status > 300:
            last_status = time.time()
            print(f"{stamp()} Watching... {w.posted_count} spawns posted so far.")
        time.sleep(max(0.1, BANNER_EVERY - (time.time() - started)))


def read_image(path):
    set_dpi_aware()
    s = SettingsFile(SETTINGS_FILE).get()
    ocr = Ocr()
    t = time.time()
    bases = set(KNOWN_BASES) | base_names(s.priority + s.wanted)
    img = Image.open(path).convert("RGB")
    # A whole Roblox window? Then look for the big spawn banner too (a cropped picture of
    # just the chat has no banner, and its lines would look too big next to its small size).
    banner = read_banner(img, ocr, bases, KNOWN_PLACES) if img.width >= 1200 else []
    spawns = analyze(img, ocr, bases, KNOWN_PLACES, debug=True)
    print(f"\nRead in {time.time() - t:.2f}s.")
    for title, items in (("Spawn banner", banner), ("Chat", spawns)):
        if title == "Spawn banner" and img.width < 1200:
            continue
        ok = "" if title != "Chat" or chat_readable(spawns) else "   (the chat looks see-through here - not trusted)"
        print(f"{title}: {len(items)} spawn message(s){ok}")
        for sp in items:
            tier, reason = tier_for(s, sp)
            tag = {"priority": "<- PRIORITY PING", "want": "<- wanted", "list": "", "ignore": "(ignored)"}[tier]
            print(f"  {sp.label():55s} {tag} {('(' + reason + ')') if reason else ''}")
            print(f"      ocr read: {' | '.join(sp.readings)}")


def test_discord():
    enable_console_colors()
    s = SettingsFile(SETTINGS_FILE).get()
    if not s.discord:
        print("\nNo Discord link yet. Paste your webhook link after 'discord:' in pet_alert_settings.txt "
              "(see HOW TO SET UP DISCORD.txt), save, and run this again.")
        return
    d = Discord()
    w = Watcher(d)
    print("Sending 3 test messages to your Discord...")
    d.post(s.discord, "\U0001f9ea **Test from Pet Alert.** Below: a normal spawn (silent) and a priority ping.")
    d.post(s.discord, w.spawn_message(Spawn("COLOSSAL PARROT", "green", "The Cloud Sea"), "list", ""), silent=True)
    d.post(s.discord, w.spawn_message(Spawn("BIG SERAPH HYDRA", "purple", "The Elysium", True), "priority",
                                      "SERAPH HYDRA") + "  *(test)*", ping=True)
    d.wait(60)
    print("Done." if d.ok_once else "Nothing was delivered - check the messages above.")


def main():
    p = argparse.ArgumentParser(description="Posts Roblox pet spawns from the chat to Discord.")
    p.add_argument("--image", help="read a saved screenshot instead of the live Roblox window")
    p.add_argument("--test-discord", action="store_true", help="send test messages to your Discord and exit")
    p.add_argument("--debug", action="store_true", help="save what the watcher sees to debug_*.png")
    args = p.parse_args()
    if args.test_discord:
        test_discord()
    elif args.image:
        read_image(args.image)
    else:
        start_run_log()
        try:
            if watch(debug=args.debug, one_copy=OneCopy()):
                time.sleep(3)
                sys.exit(REPLACED_EXIT_CODE)
        except KeyboardInterrupt:
            print("\nStopped.")
            write_status(running=False)


if __name__ == "__main__":
    main()
