"""Pitlane 2021: Mod-Launcher für F1 2021 mit GitHub- & Live-Update.
Start:  Pitlane2021.exe   (lädt automatisch pitlane_2021.py aus demselben Ordner)
Ein Mod ist eine ZIP/7Z/RAR, deren Ordnerstruktur der des Spielordners entspricht.
"""
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import webbrowser
import zipfile
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, colorchooser, simpledialog, font as tkfont

# Ordner neben der .exe (bzw. neben der .py-Datei)
APP_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
LOCAL_SCRIPT = APP_DIR / "pitlane_2021.py"

# --- GitHub Online-Updater Konfiguration ---
DEFAULT_UPDATE_URL = "https://raw.githubusercontent.com/ultraxxtiegerpvpxx-design/Pitlane-2021/main/pitlane_2021.py"
UPDATE_SECONDS = 15  # so oft wird GitHub gefragt
ETAGS = {}  # URL -> (ETag, Datei): Unverändertes wird nicht erneut heruntergeladen

BASE = Path.home() / "Pitlane2021"
MODS = BASE / "mods"
BACKUP = BASE / "backup"
CONFIG = BASE / "config.json"
MANIFEST = BASE / "manifest.json"  # welche Spieldateien gerade verändert sind
STEAM_ID = "1134570"  # F1 2021 auf Steam
MOD_URL = "https://overtake.gg"
LOGIN_URL = "https://overtake.gg"

DOWNLOADS = BASE / "downloads"  # je Download eine Statusdatei
TARGET = APP_DIR / "mods"       # Ordner "mods" neben dem Launcher
FONT_DIR = APP_DIR / "fonts"    # hier die F1-Schrift ablegen

BG, BAR, CARD, HOVER, TEXT, MUTED = "#0b1220", "#060b14", "#121b2c", "#1e2c47", "#eef4ff", "#7f8fab"
ACCENT = "#14c8b8"
SIZES = ["900x560", "1024x640", "1280x720", "1600x900"]
FONT = "Segoe UI"
COLORS = ["#4fb3c8", "#e07a6b", "#8ac36b", "#d9a441", "#9b83d6", "#5c8fe0"]


def file_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def current_code_bytes() -> bytes:
    """Liest den aktuell laufenden Python-Quelltext als Bytes."""
    try:
        return Path(__file__).read_bytes()
    except OSError:
        return b""


def normalize_github_url(url: str) -> str:
    """Wandelt normale https://github.com-Links automatisch in Raw-Links um."""
    url = (url or "").strip()
    if not url:
        return ""
    match = re.match(r"^https?://github\.com/([^/]+)/([^/]+)/blob/(.+)$", url)
    if match:
        user, repo, rest = match.groups()
        return f"https://raw.githubusercontent.com/{user}/{repo}/{rest}"
    return url


def fetch_github_script(url: str) -> bytes:
    """Lädt die Python-Datei von GitHub (ohne Cache) und prüft sie per compile()."""
    raw_url = normalize_github_url(url)
    if not raw_url.startswith(("https://", "http://")):
        raise ValueError(T('Bitte gib eine gültige GitHub-URL an (https://...).'))
    req = urllib.request.Request(
        raw_url,
        headers={
            "User-Agent": "Pitlane2021-Updater",
            "Cache-Control": "no-cache",
            "Pragma": "no-cache",
        },
    )
    cached = ETAGS.get(raw_url)
    if cached:
        req.add_header("If-None-Match", cached[0])
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            data, etag = resp.read(), resp.headers.get("ETag")
    except urllib.error.HTTPError as e:
        if e.code == 304 and cached:
            return cached[1]
        raise
    if not data or b"class Launcher" not in data:
        raise ValueError(T('Die geladene Datei ist keine gültige Pitlane-2021-Datei.'))
    compile(data, "github_pitlane_2021.py", "exec")
    if etag:
        ETAGS[raw_url] = (etag, data)
    return data


def free_path(name):
    """Vorhandene Dateien nicht überschreiben: mod.zip, mod (2).zip, ..."""
    path, number = TARGET / name, 2
    while path.exists():
        path = TARGET / f"{Path(name).stem} ({number}){Path(name).suffix}"
        number += 1
    return path


def track_downloads():
    """Hängt sich an die Downloads des Edge-Fensters (nur Windows/WebView2)."""
    from webview.platforms import edgechromium
    running = []

    def on_start(chrome, sender, args):
        TARGET.mkdir(exist_ok=True)
        args.ResultFilePath = str(free_path(Path(str(args.ResultFilePath)).name))
        args.Handled = True
        op = args.DownloadOperation
        file = DOWNLOADS / f"{time.time_ns()}.json"
        info = {"name": Path(str(args.ResultFilePath)).name, "done": 0,
                "total": 0, "speed": 0, "state": "Lädt"}
        last = [time.monotonic(), 0]

        def update(*_):
            now, done = time.monotonic(), int(op.BytesReceived)
            state = ("Lädt", "Abgebrochen", "Fertig")[int(op.State)]
            if state == "Lädt" and now - last[0] < 0.5:
                return
            info.update(done=done, total=int(op.TotalBytesToReceive or 0), state=state,
                        speed=(done - last[1]) / max(now - last[0], 0.001))
            last[:] = [now, done]
            try:
                save(file, info)
            except OSError:
                pass

        DOWNLOADS.mkdir(parents=True, exist_ok=True)
        save(file, info)
        op.BytesReceivedChanged += update
        op.StateChanged += update
        running.append((op, update))

    edgechromium.EdgeChrome.on_download_starting = on_start


def size_text(n):
    for unit, factor in (("GB", 1024 ** 3), ("MB", 1024 ** 2), ("KB", 1024)):
        if n >= factor:
            return f"{n / factor:.1f} {unit}".replace(".", ",")
    return f"{int(n)} B"


def browser_window(url=MOD_URL):
    """Läuft als eigener Prozess: Fenster mit der Mod-Seite."""
    import webview
    webview.settings["ALLOW_DOWNLOADS"] = True
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = False
    if os.name == "nt":
        track_downloads()
    webview.create_window("F1 Pitlane – Mod Browser", url, width=1100, height=750)
    webview.start(private_mode=False, storage_path=str(BASE / "browser"))


def load(path, default):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def safe_copy(src, dst):
    """Erst temporär kopieren, damit nie halbe Dateien entstehen."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".pltmp")
    shutil.copy2(src, tmp)
    os.replace(tmp, dst)


def open_folder(path):
    """Öffnet einen Ordner im System-Dateimanager."""
    path = Path(path)
    if not path.exists():
        return
    if os.name == "nt":
        os.startfile(path)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


def load_font(root):
    """Lädt Schriften aus dem Ordner fonts (nur für dieses Programm, Windows)."""
    global FONT
    if os.name != "nt" or not FONT_DIR.is_dir():
        return
    import ctypes
    before = set(tkfont.families(root))
    for file in FONT_DIR.iterdir():
        if file.suffix.lower() in (".ttf", ".otf"):
            ctypes.windll.gdi32.AddFontResourceExW(str(file), 0x10, 0)
    new = sorted((f for f in set(tkfont.families(root)) - before if not f.startswith("@")), key=len)
    if new:
        FONT = new[0]


def round_rect(canvas, x1, y1, x2, y2, r, **kwargs):
    """Zeichnet ein abgerundetes Rechteck (Pill) auf ein Tkinter-Canvas."""
    points = [
        x1 + r, y1,
        x2 - r, y1,
        x2, y1,
        x2, y1 + r,
        x2, y2 - r,
        x2, y2,
        x2 - r, y2,
        x1 + r, y2,
        x1, y2,
        x1, y2 - r,
        x1, y1 + r,
        x1, y1,
    ]
    return canvas.create_polygon(points, smooth=True, **kwargs)


LANG_DIR = APP_DIR / "languages"  # deutsch.txt, english.txt, news_*.txt
DISCORD_URL = "https://discord.gg/vjMEaYwHgj"
TEXTS = {}
ENGLISH = {
    'Update verfügbar': 'Update available',
    'Automatisch auf GitHub nach Updates suchen': 'Check GitHub for updates automatically',
    'Unterstützte Spiele': 'Supported games',
    'SPIELE': 'GAMES',
    'Discord beitreten': 'Join Discord',
    'Meldungen': 'Alerts',
    '▶  {} starten': '▶  Start {}',
    'Wähle zuerst den Ordner, in dem die {}-exe liegt.': 'First choose the folder that contains the {} exe.',
    '{}-Spielordner': '{} game folder',
    'Start fehlgeschlagen': 'Start failed',
    'Nicht gefunden': 'Not found',
    'Gefunden': 'Found',
    'Diese Kopie spielen': 'Play this copy',
    '📁  Anderen Ordner hinzufügen…': '📁  Add another folder…',
    '⬆  Update installieren': '⬆  Install update',
    'Noch keine Mods in dieser Kategorie.': 'No mods in this category yet.',
    'Diese Kategorie ist fest und kann nicht gelöscht werden.': 'This category is fixed and cannot be deleted.',
    '🗑  Kategorie löschen': '🗑  Delete category',
    'Umbenennen': 'Rename',
    '⚠  Installiere zuerst die Base Files (Modular Mods). Lade sie im Mod Browser herunter.': '⚠  Install the Base Files (Modular Mods) first. Download them in the Mod Browser.',
    'Launcher aktualisiert': 'Launcher updated',
    'Version {} ist installiert.': 'Version {} is installed.',
    'Benachrichtigungen': 'Notifications',
    'Alle': 'All',
    'Keine Benachrichtigungen.': 'No notifications.',
    'ALLGEMEIN': 'GENERAL',
    'Darstellung': 'Appearance',
    'Sprache': 'Language',
    'Spiel': 'Game',
    'Spielordner ändern': 'Change game folder',
    'Ordner öffnen': 'Open folder',
    'Mod installiert': 'Mod installed',
    'Mod deinstalliert': 'Mod uninstalled',
    'Download fertig': 'Download finished',
    'Launcher neu starten': 'Restart launcher',
    'Bitte gib eine gültige GitHub-URL an (https://...).': 'Please enter a valid GitHub URL (https://...).',
    'Die geladene Datei ist keine gültige Pitlane-2021-Datei.': 'The downloaded file is not a valid Pitlane 2021 file.',
    '⬆  UPDATE VERFÜGBAR': '⬆  UPDATE AVAILABLE',
    '▶  F1 2021 starten': '▶  Start F1 2021',
    'Vanilla starten': 'Start vanilla',
    'Spielordner': 'Game folder',
    '⟳  Aktualisieren': '⟳  Refresh',
    '+ Mod aus Datei': '+ Mod from file',
    'Alle aus': 'All off',
    'Alle an': 'All on',
    '⬆  GITHUB-UPDATE': '⬆  GITHUB UPDATE',
    'Keine GitHub-URL hinterlegt': 'No GitHub URL set',
    'Trage unter Optionen eine GitHub-URL zu deiner pitlane_2021.py ein,\num Online-Updates zu nutzen.\n\nLokale Änderungen an pitlane_2021.py im Launcher-Ordner werden\nbereits vollautomatisch erkannt.': 'Enter a GitHub URL to your pitlane_2021.py in Options\nto use online updates.\n\nLocal changes to pitlane_2021.py in the launcher folder\nare already detected automatically.',
    'Suche auf GitHub nach Updates...': 'Checking GitHub for updates...',
    'Fehler: {}': 'Error: {}',
    'GitHub-Update fehlgeschlagen': 'GitHub update failed',
    'Neue Version auf GitHub verfügbar!': 'New version available on GitHub!',
    'GitHub-Update gefunden': 'GitHub update found',
    'Eine neue Version von Pitlane 2021 ist auf GitHub verfügbar.\nJetzt herunterladen und Launcher neu starten?': 'A new version of Pitlane 2021 is available on GitHub.\nDownload it now and restart the launcher?',
    'Du nutzt bereits die aktuellste Version.': 'You already have the latest version.',
    'Aktuell': 'Up to date',
    'Dein Launcher ist bereits auf dem neuesten Stand.': 'Your launcher is up to date.',
    'Update fehlgeschlagen': 'Update failed',
    'Neue Datei konnte nicht gespeichert werden:\n{}': 'The new file could not be saved:\n{}',
    'Keine Konflikte': 'No conflicts',
    'Alle aktiven Mods sind konfliktfrei – keine Dateien werden doppelt überschrieben.': 'All active mods are free of conflicts – no file is overwritten twice.',
    '{} aktive(r) Mod(s) haben Datei-Überschneidungen:\n': '{} active mod(s) have overlapping files:\n',
    '\nTipp: Mods weiter unten in der Liste (# höher) überschreiben Mods weiter oben.': '\nTip: mods further down the list (higher #) overwrite mods above them.',
    '\nMöchtest du direkt auf „Problems“ filtern?': '\nDo you want to filter by “Problems” now?',
    'Konflikte gefunden': 'Conflicts found',
    'Alle Kategorien': 'All categories',
    'Ohne Kategorie': 'Uncategorised',
    '+ Kategorie': '+ Category',
    'Neue Kategorie': 'New category',
    'Name der Kategorie (z. B. Liveries, Performance, UI):': 'Category name (e.g. Liveries, Performance, UI):',
    'Kategorie „{}“ umbenennen': 'Rename category “{}”',
    'Kategorie „{}“ löschen': 'Delete category “{}”',
    'Kategorie umbenennen': 'Rename category',
    'Neuer Name:': 'New name:',
    'Kategorie': 'Category',
    'Eine Kategorie mit diesem Namen existiert bereits.': 'A category with this name already exists.',
    'Kategorie löschen': 'Delete category',
    'Kategorie „{}“ löschen?\nDie Mods darin bleiben installiert.': 'Delete category “{}”?\nThe mods in it stay installed.',
    'Keine Kategorie': 'No category',
    'Profil: {}  ({} aktiv)': 'Profile: {}  ({} active)',
    'Profil „{}“ umbenennen': 'Rename profile “{}”',
    'Profil „{}“ löschen': 'Delete profile “{}”',
    'Profil umbenennen': 'Rename profile',
    'Profil': 'Profile',
    'Ein Profil mit diesem Namen existiert bereits.': 'A profile with this name already exists.',
    'Neues Profil': 'New profile',
    'Name des Profils:': 'Profile name:',
    'Das letzte Profil kann nicht gelöscht werden.': 'The last profile cannot be deleted.',
    'Profil löschen': 'Delete profile',
    'Profil „{}“ löschen? Die Mods bleiben.': 'Delete profile “{}”? The mods are kept.',
    'Noch keine Mods installiert.\nNutze den Mod Browser oder „+ Mod aus Datei“.': 'No mods installed yet.\nUse the Mod Browser or “+ Mod from file”.',
    'Keine passenden Mods in dieser Ansicht.': 'No matching mods in this view.',
    '⚠ Konflikt': '⚠ Conflict',
    '{} Mods · {} an': '{} mods · {} on',
    'Nicht installiert': 'Not installed',
    'Deinstallieren': 'Uninstall',
    '„{}“ wirklich löschen?\nAuch das heruntergeladene Archiv im Ordner mods wird gelöscht.': 'Really delete “{}”?\nThe downloaded archive in the mods folder is deleted too.',
    'Deinstallieren fehlgeschlagen': 'Uninstall failed',
    'überschreibt diesen Mod': 'overwrites this mod',
    'wird von diesem Mod überschrieben': 'is overwritten by this mod',
    'würde überschrieben werden': 'would be overwritten',
    'Klicke auf einen Mod, um Details, Kategorie, Konflikte und Optionen zu sehen.': 'Click a mod to see details, category, conflicts and options.',
    '{} Zieldatei(en)': '{} target file(s)',
    'Name der Kategorie:': 'Category name:',
    '⚠ Datei-Überschneidungen:': '⚠ Overlapping files:',
    '🗑  Deinstallieren': '🗑  Uninstall',
    'Dieser Mod hat keine eigenen Einstellungen.': 'This mod has no settings of its own.',
    'Änderungen gelten beim nächsten Start.': 'Changes apply at the next start.',
    'pywebview fehlt': 'pywebview is missing',
    'Installiere es mit:\npython -m pip install pywebview\n\nDie Seite öffnet sich jetzt im normalen Browser.': 'Install it with:\npython -m pip install pywebview\n\nThe page now opens in your normal browser.',
    'Mod Browser offen': 'Mod Browser is open',
    'Schließe zuerst das Mod-Browser-Fenster.': 'Close the Mod Browser window first.',
    'Download läuft': 'Download running',
    'Beim Schließen wird er abgebrochen. Trotzdem?': 'Closing will cancel it. Close anyway?',
    'Fertige aus Liste entfernen': 'Remove finished from list',
    '📂 Download-Ordner': '📂 Download folder',
    'Datei': 'File',
    'Fortschritt': 'Progress',
    'Tempo': 'Speed',
    '{} von {}': '{} of {}',
    'Fenstergröße': 'Window size',
    'Akzentfarbe': 'Accent colour',
    'Farbe wählen': 'Choose colour',
    'Fenster immer im Vordergrund': 'Keep window on top',
    'Online-Updater (GitHub)': 'Online updater (GitHub)',
    'GitHub-Datei-URL': 'GitHub file URL',
    'Beim Start automatisch auf GitHub nach Updates suchen': 'Check GitHub for updates at start',
    'Übernehmen & Speichern': 'Apply & save',
    'Jetzt auf GitHub prüfen': 'Check GitHub now',
    'Wähle zuerst den Ordner, in dem die F1_2021-exe liegt.': 'First choose the folder that contains the F1_2021 exe.',
    'F1-2021-Spielordner': 'F1 2021 game folder',
    'Für .7z/.rar muss 7-Zip installiert sein.': '7-Zip must be installed for .7z/.rar.',
    'Entpacken fehlgeschlagen (defekt oder mit Passwort).': 'Extraction failed (broken or password protected).',
    'Aufbau passt nicht zum Spielordner. Lies die Anleitung des Mods.': "The layout does not match the game folder. Read the mod's instructions.",
    'Mod-Archiv': 'Mod archive',
    'Schon installiert. Erst entfernen.': 'Already installed. Remove it first.',
    'Installation fehlgeschlagen': 'Installation failed',
    'Wiederherstellen fehlgeschlagen': 'Restore failed',
    'Läuft das Spiel noch?\n{}': 'Is the game still running?\n{}',
    '\n\nTrotzdem starten?': '\n\nStart anyway?',
    'Mods nicht angewendet': 'Mods not applied',
    'kein Spielordner gewählt': 'no game folder chosen',
    'Status': 'Status',
    'Standard': 'Default',
    'Lädt': 'Downloading',
    'Abgebrochen': 'Cancelled',
    'Fertig': 'Done',
    'Optionen': 'Options',
    'Sprache (nach Neustart)': 'Language (after restart)',
    'Neuigkeiten': 'News',
    'Änderungen': 'Changelog',
    'Mod-Launcher für ältere F1-Spiele': 'Mod launcher for older F1 games',
    'GitHub öffnen': 'Open GitHub',
}
NEWS = {"deutsch": "Willkommen bei F1 Pitlane!\n\nNeu: Home-Seite, Sprachen und Kategorien mit Ziehen und Ablegen.",
        "english": "Welcome to F1 Pitlane!\n\nNew: home page, languages and drag and drop categories."}
CHANGELOG = [  # (Version, Datum, Deutsch, English) - bei jeder Änderung oben ergänzen
    ("1.15", "13.12.2026", "Der Launcher sucht alle 15 Sekunden automatisch auf GitHub nach Updates.",
     "The launcher now checks GitHub for updates automatically every 15 seconds."),
    ("1.14", "13.12.2026", "Spielebilder kommen automatisch von deinen installierten Spielen.",
     "Game images are now taken automatically from your installed games."),
    ("1.13", "13.12.2026", "Unterstützte Spiele auf der Home-Seite: F1 2017 bis F1 24, mit eigenen Bildern.",
     "Supported games on the home page: F1 2017 to F1 24, with your own images."),
    ("1.12", "13.12.2026", "Komplett neues Design mit linker Leiste, neuen Symbolen und Farben. Discord statt GitHub auf der Home-Seite.",
     "Completely new design with side rail, new icons and colours. Discord replaces GitHub on the home page."),
    ("1.11", "13.12.2026", "F1 2019 dazu: Spielauswahl unten links, eigene Mods je Spiel, Wechsel zwischen Steam und EA App.",
     "Added F1 2019: game selector at the bottom left, separate mods per game, switch between Steam and EA app."),
    ("1.10", "13.12.2026", "Neue Update-Fläche unten rechts mit Pfeil-Symbol und Versionsnummer.",
     "New update button at the bottom right with arrow icon and version number."),
    ("1.9", "13.12.2026", "Updates erscheinen auf dem Start-Knopf, daneben steht die Version. Ältere GitHub-Stände werden ignoriert.",
     "Updates appear on the start button, with the version next to it. Older GitHub files are ignored."),
    ("1.8", "13.12.2026", "Weniger weißes Aufblitzen beim Verschieben, dunkle Auswahlfelder.",
     "Less white flashing when moving things, dark dropdowns."),
    ("1.7", "13.12.2026", "Kategorien anklicken: Seitenleiste mit Umbenennen und Löschen.",
     "Click a category: side panel with rename and delete."),
    ("1.6", "13.12.2026", "Feste Kategorie „Base Files“ ganz oben, Hinweis auf der Home-Seite, keine Konfliktwarnung mehr gegen Base Files.",
     "Fixed “Base Files” category at the top, hint on the home page, no more conflict warnings against base files."),
    ("1.5", "13.12.2026", "Neuer Name F1 Pitlane und neue Haupt-Tabs mit Liniensymbolen.",
     "New name F1 Pitlane and new main tabs with line icons."),
    ("1.4", "13.12.2026", "Zahnrad und Glocke oben rechts, Benachrichtigungen mit Popup, Einstellungen in Kategorien.",
     "Gear and bell at the top right, notifications with popup, settings grouped by category."),
    ('1.3', "13.12.2026", 'Knopf „Launcher neu starten“ in den Optionen.', '“Restart launcher” button in Options.'),
    ('1.2', "13.12.2026", 'Home-Seite und Sprachwahl (Deutsch/English).', 'Home page and language selection (German/English).'),
    ('1.1', "13.12.2026", 'Kategorien: Mods und Kategorien mit der Maus verschieben.', 'Categories: move mods and categories with the mouse.'),
    ('1.0', "13.12.2026", 'Mod-Verwaltung mit Profilen, Filtern, Konfliktprüfung und Mod-Einstellungen. Mod Browser mit Downloads, automatisches Entpacken, Backups, GitHub-Updater und Akzentfarbe.', 'Mod management with profiles, filters, conflict check and mod settings. Mod Browser with downloads, automatic extraction, backups, GitHub updater and accent colour.'),
]


def T(text):
    return TEXTS.get(text, text)


def load_language(name):
    """Eingebaute Texte, überschrieben durch languages/<name>.txt (Format: Deutsch = Übersetzung)."""
    TEXTS.clear()
    try:
        LANG_DIR.mkdir(exist_ok=True)
        for lang in ("deutsch", "english"):
            file = LANG_DIR / f"{lang}.txt"
            if not file.exists():
                lines = [(k, k if lang == "deutsch" else v) for k, v in ENGLISH.items()]
                file.write_text("\n".join("%s = %s" % (k.replace("\n", "\\n"), v.replace("\n", "\\n"))
                                          for k, v in lines), encoding="utf-8")
            news = LANG_DIR / f"news_{lang}.txt"
            if not news.exists():
                news.write_text(NEWS[lang], encoding="utf-8")
        if name == "english":
            TEXTS.update(ENGLISH)
        for line in (LANG_DIR / f"{name}.txt").read_text(encoding="utf-8-sig").splitlines():
            key, sep, value = line.partition(" = ")
            if sep:
                TEXTS[key.replace("\\n", "\n")] = value.replace("\\n", "\n")
    except (OSError, UnicodeError):
        if name == "english":
            TEXTS.update(ENGLISH)


BASE_CAT = "Base Files"  # feste Kategorie ganz oben (Modular Mods)


def version_of(code):
    """Höchste Versionsnummer aus dem CHANGELOG einer Launcher-Datei, z. B. (1, 9)."""
    found = re.findall(rb'\("(\d+(?:\.\d+)+)",', code)
    return max((tuple(map(int, v.split(b"."))) for v in found), default=())


GAMES = {  # neue Spiele hier ergänzen
    "f1_2017": {"name": "F1 2017", "exe": "F1_2017*.exe", "steam": "515220", "url": "https://overtake.gg/tags/f1-2017/"},
    "f1_2018": {"name": "F1 2018", "exe": "F1_2018*.exe", "steam": "737800", "url": "https://overtake.gg/tags/f1-2018/"},
    "f1_2019": {"name": "F1 2019", "exe": "F1_2019*.exe", "steam": "928600", "url": "https://overtake.gg/tags/f1-2019/"},
    "f1_2020": {"name": "F1 2020", "exe": "F1_2020*.exe", "steam": "1080110", "url": "https://overtake.gg/tags/f1-2020/"},
    "f1_2021": {"name": "F1 2021", "exe": "F1_2021*.exe", "steam": "1134570", "url": MOD_URL},
    "f1_22": {"name": "F1 22", "exe": "F1_22*.exe", "steam": "1692250", "url": "https://overtake.gg/tags/f1-22/"},
    "f1_23": {"name": "F1 23", "exe": "F1_23*.exe", "steam": "2108330", "url": "https://overtake.gg/tags/f1-23/"},
    "f1_24": {"name": "F1 24", "exe": "F1_24*.exe", "steam": "2488620", "url": "https://overtake.gg/tags/f1-24/"},
}
STATE_KEYS = ("game", "copies", "enabled", "profiles", "profile", "categories",
              "mod_categories", "values", "imported")


def set_game_paths(gid):
    """Jedes Spiel hat eigene Mods, Backups und Downloads. F1 2021 behält die alten Ordner."""
    global MODS, BACKUP, MANIFEST, TARGET
    root = BASE if gid == "f1_2021" else BASE / gid
    MODS, BACKUP, MANIFEST = root / "mods", root / "backup", root / "manifest.json"
    TARGET = APP_DIR / ("mods" if gid == "f1_2021" else f"mods_{gid}")


def empty_state():
    return {"game": "", "copies": [], "enabled": [], "profiles": {"Default": []}, "profile": "Default",
            "categories": [], "mod_categories": {}, "values": {}, "imported": []}


def platform_of(path):
    low = str(path).lower().replace("\\", "/")
    if "steamapps" in low:
        return "STEAM"
    return "EA APP" if "ea games" in low or "origin games" in low else "ORDNER"


def has_game(folder, gid):
    return bool(folder) and any(Path(folder).glob(GAMES[gid]["exe"]))


def detect_copies(gid):
    """Sucht Installationen in den Steam-Bibliotheken und den üblichen EA-Ordnern."""
    name, found, libraries = GAMES[gid]["name"], [], []
    if os.name == "nt":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
                steam = Path(winreg.QueryValueEx(key, "SteamPath")[0])
            libraries.append(steam)
            vdf = (steam / "steamapps" / "libraryfolders.vdf").read_text(encoding="utf-8", errors="ignore")
            libraries += [Path(x.replace("\\\\", "\\")) for x in re.findall(r'"path"\s+"([^"]+)"', vdf)]
        except OSError:
            pass
    folders = [lib / "steamapps" / "common" / name for lib in libraries]
    if os.name == "nt":
        for drive in "CDEFG":
            for parent in ("Program Files/EA Games", "Program Files (x86)/Origin Games", "EA Games"):
                folders.append(Path(f"{drive}:/") / parent / name)
    for folder in folders:
        try:
            if has_game(folder, gid) and str(folder) not in found:
                found.append(str(folder))
        except OSError:
            pass
    return found


COVER_SCRIPT = """
Add-Type -AssemblyName System.Drawing
if ($env:SRC -like '*.exe') { $img = [System.Drawing.Icon]::ExtractAssociatedIcon($env:SRC).ToBitmap() }
else { $img = [System.Drawing.Image]::FromFile($env:SRC) }
$f = [Math]::Min(1, 200 / [Math]::Max($img.Width, $img.Height))
$out = New-Object System.Drawing.Bitmap $img, ([int]($img.Width * $f)), ([int]($img.Height * $f))
$out.Save($env:DST, [System.Drawing.Imaging.ImageFormat]::Png)
"""


def steam_art(gid):
    """Titelbild, das Steam für die Bibliothek gespeichert hat."""
    if os.name != "nt":
        return None
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
            cache = Path(winreg.QueryValueEx(key, "SteamPath")[0]) / "appcache" / "librarycache"
        appid = GAMES[gid]["steam"]
        for name in ("header.jpg", "library_header.jpg", "library_600x900.jpg"):
            old = cache / f"{appid}_{name}"
            if old.is_file():
                return old
            found = next((cache / appid).rglob(name), None)
            if found:
                return found
    except OSError:
        pass
    return None


def extract_covers(installed):
    """Bilder der installierten Spiele als PNG nach covers/ legen (Steam-Bild, sonst Exe-Symbol)."""
    folder = APP_DIR / "covers"
    for gid, game in installed.items():
        target = folder / f"{gid}.png"
        if target.is_file() or os.name != "nt":
            continue
        source = steam_art(gid) or next(Path(game).glob(GAMES[gid]["exe"]), None)
        if not source:
            continue
        try:
            folder.mkdir(exist_ok=True)
            subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", COVER_SCRIPT],
                           env={**os.environ, "SRC": str(source), "DST": str(target)},
                           capture_output=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
        except (OSError, subprocess.TimeoutExpired):
            pass  # ohne Bild weitermachen


class Launcher(tk.Tk):
    def __init__(self):
        super().__init__()
        load_font(self)
        self.cfg = {
            "game": "",
            "enabled": [],
            "size": "1280x720",
            "color": "",
            "topmost": False,
            "update_url": DEFAULT_UPDATE_URL,
            "auto_update_check": True,
            "categories": [],
            "mod_categories": {},
            **load(CONFIG, {}),
        }
        if not self.cfg.get("update_url") and DEFAULT_UPDATE_URL:
            self.cfg["update_url"] = DEFAULT_UPDATE_URL
        if self.cfg["size"] not in SIZES:
            self.cfg["size"] = "1280x720"
        if not self.cfg.get("look2"):  # neues Design mit eigener Standardfarbe
            self.cfg.update(look2=True, color="")
        if self.cfg.get("current") not in GAMES:
            self.cfg["current"] = "f1_2021"
        set_game_paths(self.cfg["current"])
        MODS.mkdir(parents=True, exist_ok=True)
        self.popup = None
        self.installed = {}
        if not self.cfg.get("profiles"):
            self.cfg["profiles"] = {"Default": list(self.cfg["enabled"])}
            self.cfg["profile"] = "Default"
        self.cfg.setdefault("categories", [])
        self.cfg.setdefault("mod_categories", {})
        self.active_category = "ALL"
        self.status_filter = "ALL"   # ALL | ON | OFF | PROBLEMS
        self.collapsed_categories = set()

        self.cfg.setdefault("language", "deutsch")
        load_language(self.cfg["language"])
        self.option_add("*Font", (FONT, 10))
        self.title("F1 Pitlane")
        self.configure(bg=BG)
        self.browser = None
        self.pending_update_bytes = None
        self.update_source = ""
        self.running_hash = file_hash(current_code_bytes())
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.style = ttk.Style(self)
        self.style.theme_use("clam")
        self.accent_widgets = []
        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *_: self.refresh())

        # Kopfleiste
        rail = tk.Frame(self, bg=BAR)
        rail.pack(side="left", fill="y")
        logo = tk.Canvas(rail, width=96, height=64, bg=BAR, highlightthickness=0)
        logo.pack()
        logo.create_text(48, 26, text="F1", fill=TEXT, font=(FONT, 20, "bold italic"))
        logo.create_text(48, 50, text="PITLANE", fill=MUTED, font=(FONT, 8, "bold"))
        for x in range(6):  # kleine Zielflagge unter dem Logo
            for y in range(2):
                if (x + y) % 2 == 0:
                    logo.create_rectangle(33 + x * 5, 57 + y * 3, 38 + x * 5, 60 + y * 3, fill=TEXT, width=0)

        # Fußleiste
        bottom = tk.Frame(self, bg=BAR)
        bottom.pack(side="bottom", fill="x")
        play = self.button(bottom, T('▶  {} starten').format(GAMES[self.cfg['current']]['name']), self.play, accent=True)
        play.config(font=(FONT, 13, "bold"), padx=32, pady=14)
        play.pack(side="right")
        self.play_btn = play
        self.version_lbl = tk.Label(bottom, text=f"v{CHANGELOG[0][0]}", bg=BAR, fg=MUTED, font=(FONT, 9))
        self.version_lbl.pack(side="right", padx=12)
        self.update_box = tk.Canvas(bottom, width=240, height=58, bg=BAR, highlightthickness=0, cursor="hand2")
        self.update_box.bind("<Button-1>", lambda e: self.apply_update())
        vanilla = self.button(bottom, T('Vanilla starten'), self.play_vanilla)
        vanilla.config(pady=14)
        vanilla.pack(side="right", padx=(0, 8))
        selector = tk.Frame(bottom, bg=BAR, cursor="hand2")
        selector.pack(side="left", padx=8, pady=4)
        self.icon = tk.Canvas(selector, width=48, height=48, bg=BAR, highlightthickness=0)
        self.icon.pack(side="left")
        info = tk.Frame(selector, bg=BAR)
        info.pack(side="left", padx=10)
        self.game_name = tk.Label(info, bg=BAR, fg=TEXT, font=(FONT, 11, "bold"), anchor="w")
        self.game_name.pack(fill="x")
        row = tk.Frame(info, bg=BAR)
        row.pack(fill="x")
        self.badge_lbl = tk.Label(row, bg="#4a3a12", fg="#f0b429", font=(FONT, 8, "bold"), padx=4)
        self.badge_lbl.pack(side="left")
        os_lbl = tk.Label(row, text="Windows   ⇕", bg=BAR, fg=MUTED, font=(FONT, 9))
        os_lbl.pack(side="left", padx=6)
        self.icon.bind("<Button-1>", lambda e: self.toggle_popup("games"))
        for widget in (info, self.game_name, row, self.badge_lbl, os_lbl):
            widget.bind("<Button-1>", lambda e: self.toggle_popup("copies"))

        content = tk.Frame(self, bg=BG, padx=12, pady=12)
        content.pack(fill="both", expand=True)
        self.pages = {name: tk.Frame(content, bg=BG) for name in ("Home", "Mods", "Downloads", "Optionen")}
        self.note_panel = self.toast_box = None
        self.note_filter = "all"
        self.nav_buttons = {}
        for name, cmd in [("Home", lambda: self.show("Home")), ("Mods", lambda: self.show("Mods")),
                          ("Mod Browser", self.open_browser), ("Downloads", lambda: self.show("Downloads"))]:
            item = self.nav_buttons[name] = self.nav_tab(rail, name, cmd)
            item.pack(pady=1)
        gear = self.nav_buttons["Optionen"] = self.nav_tab(rail, "Optionen", lambda: self.show("Optionen"))
        gear.pack(side="bottom", pady=(1, 6))
        bell = self.nav_tab(rail, "Meldungen", self.toggle_notifications)
        bell.pack(side="bottom", pady=1)
        self.badge = tk.Label(bell, font=(FONT, 7, "bold"), padx=3)
        # Mods-Seite
        head = self.header(self.pages["Mods"], "Mods")
        self.build_home(self.pages["Home"])
        self.profile_label = tk.Label(head, bg=BG, fg=MUTED, font=(FONT, 10))
        self.profile_label.pack(side="left", padx=12)
        self.button(head, T('⟳  Aktualisieren'), self.reload_mods).pack(side="right")
        self.conflict_btn = self.button(head, "⚠  Check Conflicts", self.check_all_conflicts)
        self.conflict_btn.pack(side="right", padx=(0, 6))
        self.button(head, T('+ Mod aus Datei'), self.install).pack(side="right", padx=(0, 6))
        self.rail = tk.Frame(self.pages["Mods"], bg=CARD, padx=6, pady=6)
        self.rail.pack(side="left", fill="y", padx=(0, 10))
        self.selected = None
        self.panel = tk.Frame(self.pages["Mods"], bg=CARD, width=320, padx=14, pady=12)
        self.panel.pack(side="right", fill="y", padx=(10, 0))
        self.panel.pack_propagate(False)
        center = tk.Frame(self.pages["Mods"], bg=BG)
        center.pack(fill="both", expand=True)
        # Swofty-Status-Filterleiste (All | On | Off | Problems)
        self.filter_bar = tk.Frame(center, bg=BG)
        self.filter_bar.pack(fill="x", pady=(0, 6))
        # Kategorie-Leiste
        self.cat_bar = tk.Frame(center, bg=BG)
        self.cat_bar.pack(fill="x", pady=(0, 6))
        # Such- & Aktionsleiste
        search_box = tk.Frame(center, bg=CARD, padx=8, pady=4)
        search_box.pack(fill="x", pady=(0, 8))
        tk.Label(search_box, text="🔍", bg=CARD, fg=MUTED).pack(side="left")
        search_entry = tk.Entry(search_box, textvariable=self.search_var, bg=CARD, fg=TEXT,
                                insertbackground=TEXT, relief="flat", bd=0, font=(FONT, 10))
        search_entry.pack(side="left", fill="x", expand=True, padx=6)
        self.button(search_box, "✕", lambda: self.search_var.set("")).pack(side="left")
        self.button(search_box, T('Alle aus'), self.disable_all).pack(side="right", padx=(4, 0))
        self.button(search_box, T('Alle an'), self.enable_all).pack(side="right")
        self.list = tk.Canvas(center, bg=BG, highlightthickness=0)
        scroll = ttk.Scrollbar(center, command=self.list.yview)
        self.list.config(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.list.pack(fill="both", expand=True)
        self.rows = tk.Frame(self.list, bg=BG)
        window = self.list.create_window(0, 0, window=self.rows, anchor="nw")
        self.rows.bind("<Configure>", lambda e: self.list.config(scrollregion=self.list.bbox("all")))
        self.list.bind("<Configure>", lambda e: self.list.itemconfig(window, width=e.width))
        self.bind_all("<MouseWheel>", self.scroll_mods)
        self.build_downloads(self.pages["Downloads"])
        self.build_options(self.pages["Optionen"])
        self.draw_profiles()
        self.refresh()
        self.apply_options()
        self.show("Home")
        self.update_badge()
        self.load_covers()
        version = CHANGELOG[0][0]
        if self.cfg.get("version") != version:
            self.cfg["version"] = version
            self.after(600, lambda: self.notify("launcher", T("Launcher aktualisiert"),
                                                T("Version {} ist installiert.").format(version)))
        self.watch_for_updates()
        self.after(1500, self.poll_github)
    # --- Live- & GitHub-Update-System ---
    def show_update_banner(self, code_bytes: bytes, source: str):
        self.pending_update_bytes = code_bytes
        self.update_source = source
        self.set_play_button()

    def set_play_button(self):
        """Liegt ein Update bereit, ersetzt die Update-Fläche den Start-Knopf."""
        if not self.pending_update_bytes:
            self.update_box.pack_forget()
            self.play_btn.config(text=T("▶  {} starten").format(GAMES[self.cfg["current"]]["name"]))
            self.play_btn.pack(side="right", before=self.version_lbl)
            return
        color = self.cfg["color"] or ACCENT
        red, green, blue = (v / 257 for v in self.winfo_rgb(color))
        ink = "black" if 0.299 * red + 0.587 * green + 0.114 * blue > 140 else "white"
        box = self.update_box
        box.delete("all")
        # abgerundete Fläche: dicke, runde Umrandung um ein Rechteck
        box.create_polygon(8, 8, 232, 8, 232, 50, 8, 50, fill=color, outline=color, width=14, joinstyle="round")
        box.create_oval(18, 18, 40, 40, outline=ink, width=2)
        box.create_line(29, 35, 29, 24, fill=ink, width=2, capstyle="round")
        box.create_line(24, 28, 29, 23, 34, 28, fill=ink, width=2, capstyle="round", joinstyle="round")
        new = version_of(self.pending_update_bytes)
        box.create_text(54, 20, text="Update", anchor="w", fill=ink, font=(FONT, 13, "bold"))
        box.create_text(54, 40, text="Launcher " + ".".join(map(str, new)), anchor="w", fill=ink, font=(FONT, 9))
        self.play_btn.pack_forget()
        box.pack(side="right", padx=6, pady=4, before=self.version_lbl)

    def poll_github(self):
        """Regelmäßig im Hintergrund nachsehen (abschaltbar unter Optionen → Updates)."""
        if self.cfg.get("auto_update_check", True) and self.cfg.get("update_url"):
            self.check_remote_update(silent=True)
        self.after(UPDATE_SECONDS * 1000, self.poll_github)

    def watch_for_updates(self):
        """Prüft alle 2 Sekunden, ob eine neue pitlane_2021.py im Ordner liegt."""
        try:
            if LOCAL_SCRIPT.is_file():
                disk_bytes = LOCAL_SCRIPT.read_bytes()
                if disk_bytes and file_hash(disk_bytes) != self.running_hash:
                    try:
                        compile(disk_bytes, str(LOCAL_SCRIPT), "exec")
                        self.show_update_banner(disk_bytes, "local")
                    except SyntaxError:
                        pass
                elif self.update_source == "local":
                    self.pending_update_bytes = None
                    self.set_play_button()
        except OSError:
            pass
        self.after(2000, self.watch_for_updates)
    def check_remote_update(self, silent=False):
        """Prüft im Hintergrund auf GitHub, ob eine neue Version online ist."""
        url = (self.url_var.get() if hasattr(self, "url_var") else self.cfg.get("update_url", "")).strip()
        if not url:
            if not silent:
                messagebox.showinfo(
                    T('Keine GitHub-URL hinterlegt'),
                    T('Trage unter Optionen eine GitHub-URL zu deiner pitlane_2021.py ein,\num Online-Updates zu nutzen.\n\nLokale Änderungen an pitlane_2021.py im Launcher-Ordner werden\nbereits vollautomatisch erkannt.')
                )
            return
        if hasattr(self, "update_status_lbl") and not silent:
            self.update_status_lbl.config(text=T('Suche auf GitHub nach Updates...'), fg=MUTED)
        def worker():
            try:
                remote_bytes = fetch_github_script(url)
                has_update = (file_hash(remote_bytes) != self.running_hash
                              and version_of(remote_bytes) > version_of(f'("{CHANGELOG[0][0]}",'.encode()))
                self.after(0, lambda: self._on_remote_checked(remote_bytes, has_update, None, silent))
            except Exception as exc:
                self.after(0, lambda e=exc: self._on_remote_checked(None, False, e, silent))
        threading.Thread(target=worker, daemon=True).start()
    def _on_remote_checked(self, remote_bytes, has_update, error, silent):
        if error is not None:
            if hasattr(self, "update_status_lbl"):
                self.update_status_lbl.config(text=T('Fehler: {}').format(error), fg="#e74c3c")
            if not silent:
                messagebox.showerror(T('GitHub-Update fehlgeschlagen'), str(error))
            return
        if has_update:
            if version_of(remote_bytes) != getattr(self, "announced", None):  # nur einmal melden
                self.announced = version_of(remote_bytes)
                self.notify("launcher", T("Update verfügbar"),
                            "Launcher " + ".".join(map(str, self.announced)))
            self.show_update_banner(remote_bytes, "github")
            if hasattr(self, "update_status_lbl"):
                self.update_status_lbl.config(text=T('Neue Version auf GitHub verfügbar!'), fg="#2ecc71")
            if not silent and messagebox.askyesno(
                T('GitHub-Update gefunden'),
                T('Eine neue Version von Pitlane 2021 ist auf GitHub verfügbar.\nJetzt herunterladen und Launcher neu starten?')
            ):
                self.apply_update()
        else:
            if hasattr(self, "update_status_lbl"):
                self.update_status_lbl.config(text=T('Du nutzt bereits die aktuellste Version.'), fg="#2ecc71")
            if not silent:
                messagebox.showinfo(T('Aktuell'), T('Dein Launcher ist bereits auf dem neuesten Stand.'))
    def apply_update(self):
        """Speichert die neue Version sicher, schließt den Browser und startet sofort neu."""
        if not self.pending_update_bytes:
            return
        try:
            compile(self.pending_update_bytes, str(LOCAL_SCRIPT), "exec")
            tmp = LOCAL_SCRIPT.with_suffix(".py.tmp")
            tmp.write_bytes(self.pending_update_bytes)
            os.replace(tmp, LOCAL_SCRIPT)
        except Exception as e:
            messagebox.showerror(T('Update fehlgeschlagen'), T('Neue Datei konnte nicht gespeichert werden:\n{}').format(e))
            return
        if self.browser and self.browser.poll() is None:
            self.browser.terminate()
        self.restart()
    def button(self, parent, text, command, accent=False):
        widget = tk.Button(parent, text=text, command=command, bg=CARD, fg=TEXT, relief="flat",
                           bd=0, highlightthickness=0, activebackground=HOVER,
                           activeforeground=TEXT, font=(FONT, 10), padx=10, pady=5, cursor="hand2")
        if accent:
            self.accent_widgets.append(widget)
        return widget
    def header(self, page, title):
        head = tk.Frame(page, bg=BG)
        head.pack(fill="x", pady=(0, 8))
        tk.Label(head, text=T(title), bg=BG, fg=TEXT, font=(FONT, 15, "bold")).pack(side="left")
        return head
    # --- Swofty-Status-Filterleiste & Konflikt-Check ---
    def is_base(self, mod):
        return self.cfg.get("mod_categories", {}).get(mod) == BASE_CAT

    def sort_base(self, installed):
        """Base Files: Kategorie zuerst, Mods werden vor allen anderen geladen."""
        cats = self.cfg.setdefault("categories", [])
        if BASE_CAT in cats:
            cats.remove(BASE_CAT)
        cats.insert(0, BASE_CAT)
        assigned = self.cfg.setdefault("mod_categories", {})
        for mod in installed:
            if "modular mods" in mod.lower() and "base" in mod.lower():
                assigned[mod] = BASE_CAT
        self.cfg["enabled"].sort(key=lambda m: not self.is_base(m))  # stabil: Rest bleibt

    def get_all_conflicts(self):
        """Liefert {mod_name: [(other, count, winner), ...]} für alle aktiven Mods mit Konflikten."""
        result = {}
        for mod in self.cfg["enabled"]:
            if not (MODS / mod).is_dir():
                continue
            c = self.find_conflicts(mod)
            if c:
                result[mod] = c
        return result
    def check_all_conflicts(self):
        """Prüft alle aktiven Mods auf Überschneidungen und zeigt das Ergebnis an."""
        conflicts = self.get_all_conflicts()
        self.refresh()
        if not conflicts:
            messagebox.showinfo(
                T('Keine Konflikte'),
                T('Alle aktiven Mods sind konfliktfrei – keine Dateien werden doppelt überschrieben.')
            )
            return
        lines = [T('{} aktive(r) Mod(s) haben Datei-Überschneidungen:\n').format(len(conflicts))]
        for mod, items in conflicts.items():
            details = ", ".join(f"{other} ({cnt}×)" for other, cnt, _ in items)
            lines.append(f"• {mod}  ↔  {details}")
        lines.append(T('\nTipp: Mods weiter unten in der Liste (# höher) überschreiben Mods weiter oben.'))
        lines.append(T('\nMöchtest du direkt auf „Problems“ filtern?'))
        if messagebox.askyesno(T('Konflikte gefunden'), "\n".join(lines)):
            self.status_filter = "PROBLEMS"
            self.selected = next(iter(conflicts))
            self.refresh()
    def draw_filter_bar(self, problem_count):
        """Zeichnet die abgerundete Swofty-Pill-Leiste: All | On | Off | Problems."""
        for child in self.filter_bar.winfo_children():
            child.destroy()
        pill_bg = "#1c1f29"
        pill_active = "#8f94d8"
        pill_fg_active = "#11131a"
        pill_fg = "#b8beca"
        tabs = [
            ("ALL", "All", None, None, None),
            ("ON", "On", None, None, None),
            ("OFF", "Off", None, None, None),
            ("PROBLEMS", "Problems", problem_count, "#3b3526", "#f0b429"),
        ]
        measure_font = tkfont.Font(family=FONT, size=10, weight="bold")
        badge_font = tkfont.Font(family=FONT, size=8, weight="bold")
        items_layout = []
        x = 6
        h = 38
        for key, label, count, b_bg, b_fg in tabs:
            txt_w = measure_font.measure(label)
            badge_w = 22 if (count is not None and count > 0) else 0
            gap = 7 if badge_w else 0
            pad_x = 18
            w = pad_x + txt_w + gap + badge_w + pad_x
            items_layout.append((key, label, count, b_bg, b_fg, x, w))
            x += w + 4
        total_w = x + 2
        canvas = tk.Canvas(self.filter_bar, width=total_w, height=h, bg=BG,
                highlightthickness=0, cursor="hand2")
        canvas.pack(side="left")
        round_rect(canvas, 0, 0, total_w, h, r=19, fill=pill_bg, outline="#262a36", width=1)
        for key, label, count, b_bg, b_fg, ix, iw in items_layout:
            active = (self.status_filter == key)
            tag = f"tab_{key}"
            if active:
                round_rect(canvas, ix, 4, ix + iw, h - 4, r=15, fill=pill_active, outline="", tags=(tag,))
            else:
                canvas.create_rectangle(ix, 4, ix + iw, h - 4, fill="", outline="", tags=(tag,))
            has_badge = (count is not None and count > 0)
            txt_w = measure_font.measure(label)
            if has_badge:
                content_w = txt_w + 7 + 22
                tx = ix + (iw - content_w) / 2
                canvas.create_text(tx, h / 2, text=label, anchor="w",
                        fill=pill_fg_active if active else pill_fg,
                        font=(FONT, 10, "bold"), tags=(tag,))
                bx = tx + txt_w + 7
                by = h / 2
                canvas.create_oval(bx, by - 10, bx + 20, by + 10,
                        fill="#232738" if active else b_bg, outline="", tags=(tag,))
                canvas.create_text(bx + 10, by, text=str(count),
                        fill="#ffffff" if active else b_fg,
                        font=badge_font, tags=(tag,))
            else:
                canvas.create_text(ix + iw / 2, h / 2, text=label,
                        fill=pill_fg_active if active else pill_fg,
                        font=(FONT, 10, "bold"), tags=(tag,))
            canvas.tag_bind(tag, "<Button-1>", lambda e, k=key: self.set_status_filter(k))
    def set_status_filter(self, key):
        self.status_filter = key
        self.refresh()
    # --- Kategorien ---
    def draw_category_bar(self):
        for child in self.cat_bar.winfo_children():
            child.destroy()
        accent_color = self.cfg["color"] or ACCENT
        red, green, blue = (v / 257 for v in self.winfo_rgb(accent_color))
        accent_fg = "black" if 0.299 * red + 0.587 * green + 0.114 * blue > 140 else "white"
        def add_pill(key, label, right_click=None):
            active = (self.active_category == key)
            btn = tk.Button(
                self.cat_bar,
                text=label,
                command=lambda k=key: self.select_category(k),
                bg=accent_color if active else CARD,
                fg=accent_fg if active else TEXT,
                activebackground=accent_color if active else HOVER,
                activeforeground=accent_fg if active else TEXT,
                relief="flat",
                bd=0,
                font=(FONT, 9, "bold" if active else "normal"),
                padx=10,
                pady=4,
                cursor="hand2",
                )
            btn.pack(side="left", padx=(0, 4), pady=2)
            if right_click:
                btn.bind("<Button-3>", right_click)
        add_pill("ALL", T('Alle Kategorien'))
        for cat in self.cfg["categories"]:
            add_pill(cat, cat, lambda e, c=cat: self.category_menu(e, c))
        if self.cfg["categories"]:
            add_pill("NONE", T('Ohne Kategorie'))
        new_btn = tk.Button(
            self.cat_bar,
            text=T('+ Kategorie'),
            command=self.add_category,
            bg=BAR,
            fg=MUTED,
            activebackground=HOVER,
            activeforeground=TEXT,
            relief="flat",
            bd=0,
            font=(FONT, 9),
            padx=8,
            pady=4,
            cursor="hand2",
        )
        new_btn.pack(side="left", padx=(2, 0), pady=2)
    def select_category(self, key):
        self.active_category = key
        self.refresh()
    def add_category(self):
        name = (simpledialog.askstring(T('Neue Kategorie'), T('Name der Kategorie (z. B. Liveries, Performance, UI):'),
            parent=self) or "").strip()
        if not name or name in ("ALL", "NONE"):
            return
        if name not in self.cfg["categories"]:
            self.cfg["categories"].append(name)
            save(CONFIG, self.cfg)
        self.active_category = "ALL"  # Gesamtansicht, damit man Mods hineinziehen kann
        self.refresh()
    def category_menu(self, event, cat):
        if cat == BASE_CAT:
            return
        menu = tk.Menu(self, tearoff=0, bg=CARD, fg=TEXT, activebackground=HOVER, activeforeground=TEXT)
        menu.add_command(label=T('Kategorie „{}“ umbenennen').format(cat), command=lambda: self.rename_category(cat))
        menu.add_command(label=T('Kategorie „{}“ löschen').format(cat), command=lambda: self.delete_category(cat))
        menu.tk_popup(event.x_root, event.y_root)
    def rename_category(self, old_cat):
        new_cat = (simpledialog.askstring(T('Kategorie umbenennen'), T('Neuer Name:'),
            initialvalue=old_cat, parent=self) or "").strip()
        if not new_cat or new_cat == old_cat or new_cat in ("ALL", "NONE"):
            return
        if new_cat in self.cfg["categories"]:
            messagebox.showwarning(T('Kategorie'), T('Eine Kategorie mit diesem Namen existiert bereits.'))
            return
        idx = self.cfg["categories"].index(old_cat)
        self.cfg["categories"][idx] = new_cat
        for mod, c in list(self.cfg["mod_categories"].items()):
            if c == old_cat:
                self.cfg["mod_categories"][mod] = new_cat
        if self.active_category == old_cat:
            self.active_category = new_cat
        save(CONFIG, self.cfg)
        self.refresh()
    def delete_category(self, cat):
        if not messagebox.askyesno(T('Kategorie löschen'),
            T('Kategorie „{}“ löschen?\nDie Mods darin bleiben installiert.').format(cat)):
            return
        if cat in self.cfg["categories"]:
            self.cfg["categories"].remove(cat)
        for mod, c in list(self.cfg["mod_categories"].items()):
            if c == cat:
                del self.cfg["mod_categories"][mod]
        if self.active_category == cat:
            self.active_category = "ALL"
        save(CONFIG, self.cfg)
        self.refresh()
    def set_mod_category(self, mod, cat):
        if not cat or cat == T('Keine Kategorie'):
            self.cfg["mod_categories"].pop(mod, None)
        else:
            if cat not in self.cfg["categories"]:
                self.cfg["categories"].append(cat)
            self.cfg["mod_categories"][mod] = cat
        save(CONFIG, self.cfg)
        self.refresh()
    def toggle_category_collapse(self, cat):
        if cat in self.collapsed_categories:
            self.collapsed_categories.remove(cat)
        else:
            self.collapsed_categories.add(cat)
        self.refresh()
    # --- Profile ---
    def draw_profiles(self):
        for child in self.rail.winfo_children():
            child.destroy()
        for number, name in enumerate(self.cfg["profiles"]):
            self.circle(name[:2].upper(), COLORS[number % len(COLORS)], name == self.cfg["profile"],
                        lambda n=name: self.switch_profile(n),
                        lambda e, n=name: self.profile_menu(e, n))
        self.circle("+", HOVER, False, self.add_profile)
        active_count = len([m for m in self.cfg["enabled"] if (MODS / m).is_dir()])
        self.profile_label.config(text=T('Profil: {}  ({} aktiv)').format(self.cfg['profile'], active_count))
    def circle(self, text, color, active, click, right_click=None):
        canvas = tk.Canvas(self.rail, width=40, height=40, bg=CARD, highlightthickness=0, cursor="hand2")
        canvas.pack(pady=4)
        canvas.create_oval(4, 4, 36, 36, fill=color, outline=TEXT if active else color, width=2)
        canvas.create_text(20, 20, text=text, fill="white", font=(FONT, 11, "bold"))
        canvas.bind("<Button-1>", lambda e: click())
        if right_click:
            canvas.bind("<Button-3>", right_click)
    def profile_menu(self, event, name):
        menu = tk.Menu(self, tearoff=0, bg=CARD, fg=TEXT, activebackground=HOVER, activeforeground=TEXT)
        menu.add_command(label=T('Profil „{}“ umbenennen').format(name), command=lambda: self.rename_profile(name))
        menu.add_command(label=T('Profil „{}“ löschen').format(name), command=lambda: self.delete_profile(name))
        menu.tk_popup(event.x_root, event.y_root)
    def rename_profile(self, old_name):
        new_name = (simpledialog.askstring(T('Profil umbenennen'), T('Neuer Name:'),
                                           initialvalue=old_name, parent=self) or "").strip()
        if not new_name or new_name == old_name:
            return
        if new_name in self.cfg["profiles"]:
            messagebox.showwarning(T('Profil'), T('Ein Profil mit diesem Namen existiert bereits.'))
            return
        profiles = self.cfg["profiles"]
        profiles[self.cfg["profile"]] = list(self.cfg["enabled"])
        profiles[new_name] = profiles.pop(old_name)
        if self.cfg["profile"] == old_name:
            self.cfg["profile"] = new_name
        values = self.cfg.get("values", {})
        if old_name in values:
            values[new_name] = values.pop(old_name)
        save(CONFIG, self.cfg)
        self.draw_profiles()
    def switch_profile(self, name):
        profiles = self.cfg["profiles"]
        profiles[self.cfg["profile"]] = list(self.cfg["enabled"])
        self.cfg["profile"], self.cfg["enabled"] = name, list(profiles[name])
        save(CONFIG, self.cfg)
        self.draw_profiles()
        self.refresh()
    def add_profile(self):
        name = (simpledialog.askstring(T('Neues Profil'), T('Name des Profils:'), parent=self) or "").strip()
        if not name:
            return
        self.cfg["profiles"].setdefault(name, [])
        self.switch_profile(name)
    def delete_profile(self, name):
        if len(self.cfg["profiles"]) == 1:
            messagebox.showinfo(T('Profil'), T('Das letzte Profil kann nicht gelöscht werden.'))
            return
        if not messagebox.askyesno(T('Profil löschen'), T('Profil „{}“ löschen? Die Mods bleiben.').format(name)):
            return
        if name == self.cfg["profile"]:
            self.switch_profile(next(n for n in self.cfg["profiles"] if n != name))
        del self.cfg["profiles"][name]
        self.cfg.get("values", {}).pop(name, None)
        save(CONFIG, self.cfg)
        self.draw_profiles()
    # --- Navigation & Ansicht ---
    def scroll_mods(self, event):
        if self.list.winfo_ismapped() and self.rows.winfo_height() > self.list.winfo_height():
            self.list.yview_scroll(-1 if event.delta > 0 else 1, "units")
    def show(self, name):
        game = self.cfg["game"]
        if name == "Mods" and game and has_game(game, self.cfg["current"]):
            self.import_downloads(Path(game))
        for page in self.pages.values():
            page.pack_forget()
        self.pages[name].pack(fill="both", expand=True)
        for key, item in self.nav_buttons.items():
            item.config(bg=HOVER if key == name else BAR)
            item.delete("mark")
            if key == name:  # Markierungsstreifen am linken Rand
                item.create_rectangle(0, 6, 4, 54, fill=self.cfg["color"] or ACCENT, width=0, tags="mark")
    def refresh(self):
        """Neu aufbauen; unter Windows wird so lange nicht gezeichnet (kein weißes Aufblitzen)."""
        page = self.pages["Mods"]
        if os.name != "nt" or not page.winfo_ismapped() or getattr(self, "frozen_paint", False):
            self.rebuild()
            return
        import ctypes
        user32, hwnd = ctypes.windll.user32, page.winfo_id()
        self.frozen_paint = True
        user32.SendMessageW(hwnd, 0x000B, 0, 0)  # WM_SETREDRAW aus
        try:
            self.rebuild()
            self.update_idletasks()
        finally:
            user32.SendMessageW(hwnd, 0x000B, 1, 0)
            user32.RedrawWindow(hwnd, None, None, 0x0001 | 0x0080 | 0x0100)
            self.frozen_paint = False

    def rebuild(self):
        for gid, label in getattr(self, "game_labels", {}).items():
            state = self.cfg if gid == self.cfg["current"] else self.cfg.get("states", {}).get(gid, {})
            label.config(text=state.get("game") or T("kein Spielordner gewählt"))
        for child in self.rows.winfo_children():
            child.destroy()
        installed = {p.name for p in MODS.iterdir() if p.is_dir()}
        self.cfg["enabled"] = [m for m in self.cfg["enabled"] if m in installed]
        self.sort_base(installed)
        if self.cfg["current"] != "f1_2021" or any(self.is_base(m) for m in installed):
            self.base_hint.pack_forget()
        else:
            self.base_hint.pack(fill="x", pady=(0, 12), after=self.home_banner)
        enabled_list = self.cfg["enabled"]
        inactive_list = sorted(installed - set(enabled_list), key=str.lower)
        # Konflikte ermitteln
        conflicts_map = self.get_all_conflicts()
        problem_mods = set(conflicts_map.keys())
        self.conflict_btn.config(
            text=f"⚠  Check Conflicts ({len(problem_mods)})" if problem_mods else "⚠  Check Conflicts",
            fg="#f0b429" if problem_mods else TEXT,
        )
        # Ungültige Kategorie-Einträge bereinigen
        valid_cats = set(self.cfg["categories"])
        mod_cats = {m: c for m, c in self.cfg.get("mod_categories", {}).items()
            if m in installed and c in valid_cats}
        self.cfg["mod_categories"] = mod_cats
        if self.active_category not in ("ALL", "NONE") and self.active_category not in valid_cats:
            self.active_category = "ALL"
        self.draw_filter_bar(len(problem_mods))
        self.draw_category_bar()
        query = self.search_var.get().strip().lower()
        ordered_mods = [(m, True) for m in enabled_list] + [(m, False) for m in inactive_list]
        def matches(mod_name, is_on):
            if query and query not in mod_name.lower():
                return False
            if self.status_filter == "ON" and not is_on:
                return False
            if self.status_filter == "OFF" and is_on:
                return False
            if self.status_filter == "PROBLEMS" and mod_name not in problem_mods:
                return False
            cat = mod_cats.get(mod_name)
            if self.active_category == "ALL":
                return True
            if self.active_category == "NONE":
                return cat is None
            return cat == self.active_category
        filtered = [(m, on) for m, on in ordered_mods if matches(m, on)]
        self.drop_targets = []  # (Widget, "head"/"mod", Name, Kategorie)
        if not installed:
            tk.Label(self.rows, text=T('Noch keine Mods installiert.\nNutze den Mod Browser oder „+ Mod aus Datei“.'),
                     bg=BG, fg=MUTED, justify="center").pack(pady=40)
        elif not filtered:
            tk.Label(self.rows, text=T('Keine passenden Mods in dieser Ansicht.'), bg=BG, fg=MUTED).pack(pady=30)
        elif self.active_category == "ALL" and self.cfg["categories"] and not query and self.status_filter == "ALL":
            sections = [(cat, [item for item in filtered if mod_cats.get(item[0]) == cat])
                    for cat in self.cfg["categories"]]
            uncategorized = [item for item in filtered if item[0] not in mod_cats]
            sections.append((T('Ohne Kategorie'), uncategorized))
            for sec_name, items in sections:
                cat = None if sec_name == T('Ohne Kategorie') else sec_name
                self.category_header(sec_name, cat, items)
                if sec_name not in self.collapsed_categories:
                    for name, on in items:
                        rank = enabled_list.index(name) + 1 if on else None
                        row = self.mod_row(name, on, rank, len(enabled_list), name in problem_mods)
                        self.drop_targets.append((row, "mod", name, cat))
        else:
            for name, on in filtered:
                rank = enabled_list.index(name) + 1 if on else None
                self.mod_row(name, on, rank, len(enabled_list), name in problem_mods)
        self.draw_profiles()
        self.draw_panel()
        self.draw_game_button()
    def mod_row(self, name, on, rank, total_enabled, has_problem=False):
        is_selected = (self.selected == name)
        row_bg = HOVER if is_selected else CARD
        row = tk.Frame(self.rows, bg=row_bg, padx=12, pady=9)
        row.pack(fill="x", pady=(0, 4))
        if self.cfg["categories"] and self.active_category == "ALL" and self.status_filter == "ALL" \
                and not self.search_var.get().strip():
            self.drag_handle(row, row_bg, "mod", name).pack(side="left", padx=(0, 8))
        self.make_switch(row, on, lambda: self.toggle(name), bg=row_bg).pack(side="right", padx=(8, 0))
        if on:
            order_box = tk.Frame(row, bg=row_bg)
            order_box.pack(side="right", padx=4)
            up_btn = tk.Button(order_box, text="▲", command=lambda: self.move_mod(name, -1),
                               bg=row_bg, fg=TEXT if rank > 1 else "#454c59", relief="flat", bd=0,
                               font=(FONT, 8), cursor="hand2", padx=4, pady=0,
                               state="normal" if rank > 1 else "disabled")
            up_btn.pack(side="left")
            dn_btn = tk.Button(order_box, text="▼", command=lambda: self.move_mod(name, 1),
                               bg=row_bg, fg=TEXT if rank < total_enabled else "#454c59", relief="flat", bd=0,
                               font=(FONT, 8), cursor="hand2", padx=4, pady=0,
                               state="normal" if rank < total_enabled else "disabled")
            dn_btn.pack(side="left")
            badge = tk.Label(row, text=f"#{rank}", bg=BG, fg=self.cfg["color"] or ACCENT,
                             font=(FONT, 9, "bold"), padx=6, pady=1)
            badge.pack(side="left", padx=(0, 8))
        title = tk.Label(row, text=name, bg=row_bg, fg="white" if on else "#7b8290", anchor="w",
                         font=(FONT, 11, "bold"))
        title.pack(side="left", fill="x", expand=True)
        extra_widgets = []
        if has_problem:
            warn_tag = tk.Label(row, text=T('⚠ Konflikt'), bg="#3b3526", fg="#f0b429",
                    font=(FONT, 8, "bold"), padx=6, pady=1)
            warn_tag.pack(side="right", padx=(0, 6))
            extra_widgets.append(warn_tag)
        cat = self.cfg.get("mod_categories", {}).get(name)
        if cat and self.active_category == "ALL" and (self.search_var.get().strip() or self.status_filter != "ALL"):
            cat_tag = tk.Label(row, text=cat, bg=BAR, fg=MUTED, font=(FONT, 8), padx=6, pady=1)
            cat_tag.pack(side="right", padx=(0, 6))
            extra_widgets.append(cat_tag)
        for widget in [row, title, *extra_widgets]:
            widget.bind("<Button-1>", lambda e: self.select(name))
        return row
    # --- Kategorien-Überschriften & Ziehen mit der Maus ---
    def category_header(self, title, cat, items):
        head = tk.Frame(self.rows, bg=BAR, padx=12, pady=7, cursor="hand2")
        head.pack(fill="x", pady=(8, 4))
        parts = [head]
        if cat and cat != BASE_CAT:
            self.drag_handle(head, BAR, "cat", cat).pack(side="left", padx=(0, 8))
        arrow = "▸" if title in self.collapsed_categories else "▾"
        dot = COLORS[self.cfg["categories"].index(cat) % len(COLORS)] if cat else MUTED
        active = sum(1 for _, on in items if on)
        for text, color, size in ((arrow, MUTED, 10), ("●", dot, 11), (title, TEXT, 11),
                                  (T('{} Mods · {} an').format(len(items), active), MUTED, 9)):
            label = tk.Label(head, text=text, bg=BAR, fg=color,
                             font=(FONT, size, "bold" if text == title else "normal"))
            label.pack(side="left", padx=(0, 8))
            parts.append(label)
        for widget in parts:
            widget.bind("<Button-1>", lambda e: self.select_header(title, cat))
            if cat:
                widget.bind("<Button-3>", lambda e: self.category_menu(e, cat))
        parts[1].bind("<Button-1>", lambda e: self.toggle_category_collapse(title))  # Pfeil klappt ein
        self.drop_targets.append((head, "head", title, cat))

    def select_header(self, title, cat):
        if not cat:  # "Ohne Kategorie" hat keine Seitenleiste
            self.toggle_category_collapse(title)
            return
        self.selected_cat = cat
        self.draw_panel()
    def drag_handle(self, parent, bg, kind, name):
        handle = tk.Label(parent, text="⠿", bg=bg, fg=MUTED, cursor="fleur", font=(FONT, 12))
        handle.bind("<ButtonPress-1>", lambda e: self.drag_start(kind, name))
        handle.bind("<B1-Motion>", self.drag_motion)
        handle.bind("<ButtonRelease-1>", self.drag_drop)
        return handle
    def drag_start(self, kind, name):
        self.drag, self.drag_target, self.ghost = (kind, name), None, None
    def target_at(self, y_root):
        for target in self.drop_targets:
            top = target[0].winfo_rooty()
            if top <= y_root < top + target[0].winfo_height() + 4:
                return target
        return None
    def drag_motion(self, event):
        if self.ghost is None:  # kleines Schild, das an der Maus hängt
            self.ghost = tk.Toplevel(self)
            self.ghost.overrideredirect(True)
            self.ghost.attributes("-topmost", True)
            tk.Label(self.ghost, text=f"⠿  {self.drag[1]}", bg=HOVER, fg=TEXT, padx=10, pady=4).pack()
        self.ghost.geometry(f"+{event.x_root + 16}+{event.y_root + 8}")
        top = self.list.winfo_rooty()  # am Rand automatisch scrollen
        if self.rows.winfo_height() > self.list.winfo_height():
            if event.y_root < top + 30:
                self.list.yview_scroll(-1, "units")
            elif event.y_root > top + self.list.winfo_height() - 30:
                self.list.yview_scroll(1, "units")
        target = self.target_at(event.y_root)
        if self.drag_target and self.drag_target != target:
            self.drag_target[0].config(highlightthickness=0)
        if target:
            color = self.cfg["color"] or ACCENT
            target[0].config(highlightthickness=2, highlightbackground=color, highlightcolor=color)
        self.drag_target = target
    def drag_drop(self, event):
        if self.ghost is None:  # nur geklickt, nicht gezogen
            return
        self.ghost.destroy()
        self.ghost = None
        target = self.target_at(event.y_root)
        if target:
            self.move_item(*self.drag, *target[1:])
        self.refresh()
    def move_item(self, kind, name, target_kind, target_name, target_cat):
        if kind == "cat":
            cats = self.cfg["categories"]
            if target_cat and target_cat != name:
                position = cats.index(target_cat)
                cats.remove(name)
                cats.insert(position, name)
        elif name != target_name or target_kind == "head":
            if target_cat:
                self.cfg["mod_categories"][name] = target_cat
            else:
                self.cfg["mod_categories"].pop(name, None)
            enabled = self.cfg["enabled"]  # Ladereihenfolge: vor den Ziel-Mod setzen
            if target_kind == "mod" and name in enabled and target_name in enabled:
                down = enabled.index(name) < enabled.index(target_name)
                enabled.remove(name)
                enabled.insert(enabled.index(target_name) + down, name)
                self.cfg["profiles"][self.cfg["profile"]] = list(enabled)
        save(CONFIG, self.cfg)
    def move_mod(self, name, delta):
        enabled = self.cfg["enabled"]
        if name not in enabled:
            return
        idx = enabled.index(name)
        new_idx = idx + delta
        if 0 <= new_idx < len(enabled):
            enabled[idx], enabled[new_idx] = enabled[new_idx], enabled[idx]
            self.cfg["profiles"][self.cfg["profile"]] = list(enabled)
            save(CONFIG, self.cfg)
            self.refresh()
    def enable_all(self):
        installed = sorted(p.name for p in MODS.iterdir() if p.is_dir())
        mod_cats = self.cfg.get("mod_categories", {})
        for m in installed:
            if self.active_category == "NONE" and m in mod_cats:
                continue
            if self.active_category not in ("ALL", "NONE") and mod_cats.get(m) != self.active_category:
                continue
            if m not in self.cfg["enabled"]:
                self.cfg["enabled"].append(m)
        self.cfg["profiles"][self.cfg["profile"]] = list(self.cfg["enabled"])
        save(CONFIG, self.cfg)
        self.refresh()
    def disable_all(self):
        if self.active_category == "ALL":
            self.cfg["enabled"] = []
        else:
            mod_cats = self.cfg.get("mod_categories", {})
            self.cfg["enabled"] = [
                m for m in self.cfg["enabled"]
                if not ((self.active_category == "NONE" and m not in mod_cats)
                or mod_cats.get(m) == self.active_category)
            ]
        self.cfg["profiles"][self.cfg["profile"]] = list(self.cfg["enabled"])
        save(CONFIG, self.cfg)
        self.refresh()
    def make_switch(self, parent, on, command, bg=CARD):
        switch = tk.Canvas(parent, width=40, height=22, bg=bg, highlightthickness=0, cursor="hand2")
        color = (self.cfg["color"] or ACCENT) if on else "#3a3f49"
        switch.create_line(11, 11, 29, 11, width=20, capstyle="round", fill=color)
        x = 29 if on else 11
        switch.create_oval(x - 8, 3, x + 8, 19, width=0, fill="white" if on else MUTED)
        switch.bind("<Button-1>", lambda e: command())
        return switch
    def reload_mods(self):
        game = self.game_dir()
        if game:
            errors = self.import_downloads(game)
            if errors:
                messagebox.showwarning(T('Nicht installiert'), "\n".join(errors))
        self.refresh()
    def uninstall(self, mod):
        if not messagebox.askyesno(T('Deinstallieren'), T('„{}“ wirklich löschen?\nAuch das heruntergeladene Archiv im Ordner mods wird gelöscht.').format(mod)):
            return
        if not self.restore():
            return
        try:
            shutil.rmtree(MODS / mod)
            if TARGET.is_dir():
                for archive in TARGET.iterdir():
                    if archive.stem == mod and archive.suffix.lower() in (".zip", ".7z", ".rar"):
                        archive.unlink()
        except OSError as e:
            messagebox.showerror(T('Deinstallieren fehlgeschlagen'), str(e))
            return
        for enabled in [self.cfg["enabled"], *self.cfg["profiles"].values()]:
            if mod in enabled:
                enabled.remove(mod)
        for profile in self.cfg.get("values", {}).values():
            profile.pop(mod, None)
        self.cfg.get("mod_categories", {}).pop(mod, None)
        self.cfg["imported"] = [k for k in self.cfg.get("imported", [])
                                if Path(k.split("|")[0]).stem != mod]
        save(CONFIG, self.cfg)
        self.selected = None
        self.refresh()
    # --- Mod-Konfiguration & Konflikt-Check ---
        self.notify("mods", T("Mod deinstalliert"), mod)
    def settings_of(self, mod):
        try:
            entries = load(MODS / mod / "mod.json", {}).get("settings", [])
            return [e for e in entries if e.get("type") in ("switch", "slider")
                    and "id" in e and "default" in e]
        except (OSError, ValueError, AttributeError, TypeError):
            return []
    def values_of(self, mod):
        saved = self.cfg.get("values", {}).get(self.cfg["profile"], {}).get(mod, {})
        return {e["id"]: saved.get(e["id"], e["default"]) for e in self.settings_of(mod)}
    def set_value(self, mod, key, value):
        profile = self.cfg.setdefault("values", {}).setdefault(self.cfg["profile"], {})
        profile.setdefault(mod, {})[key] = value
        save(CONFIG, self.cfg)
    def mod_target_files(self, mod):
        """Gibt alle relativen Zieldateien zurück, die dieser Mod aktuell schreiben würde."""
        values = self.values_of(mod)
        targets = set()
        mod_dir = MODS / mod
        if not mod_dir.is_dir():
            return targets
        for src in mod_dir.rglob("*"):
            parts = src.relative_to(mod_dir).parts
            if not src.is_file() or parts == ("mod.json",):
                continue
            if parts[0] == "_options":
                if len(parts) < 3 or not values.get(parts[1]):
                    continue
                parts = parts[2:]
            rel = "/".join(parts)
            if rel.endswith(".tpl"):
                rel = rel[:-4]
            targets.add(rel)
        return targets
    def find_conflicts(self, mod):
        """Dass Mods die Base Files überschreiben, ist gewollt und zählt nicht als Konflikt."""
        if self.is_base(mod):
            return []
        return [c for c in self.overlaps(mod) if not self.is_base(c[0])]

    def overlaps(self, mod):
        """Prüft Überschneidungen mit anderen aktiven Mods."""
        my_files = self.mod_target_files(mod)
        if not my_files:
            return []
        enabled = self.cfg["enabled"]
        my_idx = enabled.index(mod) if mod in enabled else -1
        conflicts = []
        for idx, other in enumerate(enabled):
            if other == mod:
                continue
            overlap = my_files & self.mod_target_files(other)
            if overlap:
                winner = T('überschreibt diesen Mod') if idx > my_idx else T('wird von diesem Mod überschrieben')
                if my_idx == -1:
                    winner = T('würde überschrieben werden')
                conflicts.append((other, len(overlap), winner))
        return conflicts
    def select(self, mod):
        self.selected, self.selected_cat = mod, None
        self.refresh()
    def draw_category_panel(self, cat, text):
        mods = [m for m, c in self.cfg.get("mod_categories", {}).items() if c == cat]
        tk.Label(self.panel, text=cat, font=(FONT, 13, "bold"), **text).pack(fill="x", pady=(0, 6))
        tk.Label(self.panel, text="\n".join(mods) or T("Noch keine Mods in dieser Kategorie."),
                 **{**text, "fg": MUTED}).pack(fill="x")
        if cat == BASE_CAT:
            tk.Label(self.panel, text=T("Diese Kategorie ist fest und kann nicht gelöscht werden."),
                     **{**text, "fg": MUTED}).pack(side="bottom", fill="x")
            return
        tk.Button(self.panel, text=T("🗑  Kategorie löschen"), command=lambda: self.delete_category(cat),
                  bg="#c0392b", fg="white", activebackground="#a93226", activeforeground="white",
                  relief="flat", bd=0, font=(FONT, 10, "bold"), pady=6, cursor="hand2"
                  ).pack(side="bottom", fill="x", pady=(8, 0))
        rename = self.button(self.panel, T("Umbenennen"), lambda: self.rename_category(cat))
        rename.config(bg=HOVER)
        rename.pack(side="bottom", fill="x")

    def draw_panel(self):
        for child in self.panel.winfo_children():
            child.destroy()
        mod = self.selected
        text = {"bg": CARD, "fg": TEXT, "anchor": "w", "justify": "left", "wraplength": 280}
        cat = getattr(self, "selected_cat", None)
        if cat in self.cfg["categories"]:
            self.draw_category_panel(cat, text)
            return
        if not mod or not (MODS / mod).is_dir():
            tk.Label(self.panel, text=T('Klicke auf einen Mod, um Details, Kategorie, Konflikte und Optionen zu sehen.'),
                     **{**text, "fg": MUTED}).pack(fill="x")
            return
        tk.Label(self.panel, text=mod, font=(FONT, 13, "bold"), **text).pack(fill="x", pady=(0, 6))
        files = self.mod_target_files(mod)
        tk.Label(self.panel, text=T('{} Zieldatei(en)').format(len(files)), font=(FONT, 9),
                 **{**text, "fg": MUTED}).pack(fill="x", pady=(0, 8))
        # Kategorie-Auswahl für den ausgewählten Mod
        cat_box = tk.Frame(self.panel, bg=CARD)
        cat_box.pack(fill="x", pady=(0, 10))
        tk.Label(cat_box, text=T('Kategorie'), bg=CARD, fg=MUTED, font=(FONT, 9)).pack(anchor="w")
        cat_row = tk.Frame(cat_box, bg=CARD)
        cat_row.pack(fill="x", pady=(2, 0))
        current_cat = self.cfg.get("mod_categories", {}).get(mod) or T('Keine Kategorie')
        cat_var = tk.StringVar(value=current_cat)
        cat_choices = [T('Keine Kategorie')] + list(self.cfg["categories"])
        cat_combo = ttk.Combobox(cat_row, textvariable=cat_var, state="readonly", values=cat_choices)
        cat_combo.pack(side="left", fill="x", expand=True)
        cat_combo.bind("<<ComboboxSelected>>", lambda e, m=mod, v=cat_var: self.set_mod_category(m, v.get()))
        def quick_add_cat(m=mod):
            name = (simpledialog.askstring(T('Neue Kategorie'), T('Name der Kategorie:'), parent=self) or "").strip()
            if name and name not in ("ALL", "NONE"):
                self.set_mod_category(m, name)
        add_c = self.button(cat_row, "+", quick_add_cat)
        add_c.config(bg=HOVER, padx=8, pady=2)
        add_c.pack(side="right", padx=(6, 0))
        conflicts = self.find_conflicts(mod)
        if conflicts:
            warn_box = tk.Frame(self.panel, bg="#2c221e", padx=8, pady=6)
            warn_box.pack(fill="x", pady=(0, 10))
            tk.Label(warn_box, text=T('⚠ Datei-Überschneidungen:'), bg="#2c221e", fg="#f39c12",
                     font=(FONT, 9, "bold"), anchor="w").pack(fill="x")
            for other, count, info in conflicts:
                tk.Label(warn_box, text=f"• {other} ({count}× – {info})", bg="#2c221e", fg=TEXT,
                         font=(FONT, 8), anchor="w", wraplength=260, justify="left").pack(fill="x")
        btn_bar = tk.Frame(self.panel, bg=CARD)
        btn_bar.pack(side="bottom", fill="x", pady=(8, 0))
        tk.Button(btn_bar, text=T('🗑  Deinstallieren'), command=lambda: self.uninstall(mod),
                  bg="#c0392b", fg="white", activebackground="#a93226", activeforeground="white",
                  relief="flat", bd=0, font=(FONT, 10, "bold"), pady=6, cursor="hand2"
                  ).pack(side="left", fill="x", expand=True)
        self.button(btn_bar, "📂", lambda: open_folder(MODS / mod)).pack(side="right", padx=(6, 0))
        values = self.values_of(mod)
        if not values:
            tk.Label(self.panel, text=T('Dieser Mod hat keine eigenen Einstellungen.'),
                     **{**text, "fg": MUTED}).pack(fill="x", pady=(4, 0))
        for entry in self.settings_of(mod):
            key, value = entry["id"], values[entry["id"]]
            box = tk.Frame(self.panel, bg=CARD)
            box.pack(fill="x", pady=6)
            head = tk.Frame(box, bg=CARD)
            head.pack(fill="x")
            tk.Label(head, text=entry.get("label", key), bg=CARD, fg=TEXT,
                     font=(FONT, 10, "bold")).pack(side="left")
            if entry["type"] == "switch":
                def flip(k=key, v=value):
                    self.set_value(mod, k, not v)
                    self.draw_panel()
                self.make_switch(head, value, flip).pack(side="right")
            if entry.get("help"):
                tk.Label(box, text=entry["help"], font=(FONT, 9), **{**text, "fg": MUTED}).pack(fill="x")
            if entry["type"] == "slider":
                scale = tk.Scale(box, from_=entry.get("min", 0), to=entry.get("max", 100),
                                 resolution=entry.get("step", 1), orient="horizontal", bg=CARD,
                                 fg=TEXT, troughcolor=BG, highlightthickness=0)
                scale.set(value)
                scale.pack(fill="x")
                scale.config(command=lambda new, k=key, sc=scale: self.set_value(mod, k, sc.get()))
        tk.Label(self.panel, text=T('Änderungen gelten beim nächsten Start.'), font=(FONT, 9),
                 **{**text, "fg": MUTED}).pack(side="bottom", fill="x")
    # --- Browser & Downloads ---
    def open_browser(self, url=None):
        url = url or GAMES[self.cfg["current"]]["url"]
        if importlib.util.find_spec("webview") is None:
            messagebox.showinfo(T('pywebview fehlt'),
                                T('Installiere es mit:\npython -m pip install pywebview\n\nDie Seite öffnet sich jetzt im normalen Browser.'))
            webbrowser.open(url)
        elif self.browser is None or self.browser.poll() is not None:
            start = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, __file__]
            cmd = [*start, "--game=" + self.cfg["current"], "--browser", url]
            self.browser = subprocess.Popen(cmd)
        elif url == LOGIN_URL:
            messagebox.showinfo(T('Mod Browser offen'), T('Schließe zuerst das Mod-Browser-Fenster.'))
    def close(self):
        if any(d["state"] == "Lädt" for _, d in self.read_downloads()) and not messagebox.askyesno(
                T('Download läuft'), T('Beim Schließen wird er abgebrochen. Trotzdem?')):
            return
        if self.browser and self.browser.poll() is None:
            self.browser.terminate()
        self.destroy()
    def restart(self):
        self.close()
        try:
            if self.winfo_exists():
                return  # Schließen wurde abgebrochen
        except tk.TclError:
            pass  # Fenster ist zu, jetzt neu starten
        command = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, __file__]
        # Variable sorgt dafür, dass die EXE sich sauber neu entpackt
        subprocess.Popen(command, env={**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"})

    def build_downloads(self, frame):
        head = self.header(frame, "Downloads")
        self.button(head, T('Fertige aus Liste entfernen'), self.clear_downloads).pack(side="right")
        self.button(head, T('📂 Download-Ordner'), lambda: open_folder(TARGET)).pack(side="right", padx=(0, 6))
        columns = [("name", T('Datei'), 220), ("progress", T('Fortschritt'), 160),
                   ("speed", T('Tempo'), 100), ("state", T('Status'), 100)]
        self.dl_tree = ttk.Treeview(frame, columns=[c[0] for c in columns], show="headings")
        for col, title, width in columns:
            self.dl_tree.heading(col, text=title)
            self.dl_tree.column(col, width=width)
        self.dl_tree.pack(fill="both", expand=True)
        self.poll_downloads()
    def read_downloads(self):
        alive = self.browser is not None and self.browser.poll() is None
        for file in sorted(DOWNLOADS.glob("*.json")):
            try:
                info = load(file, None)
                age = time.time() - file.stat().st_mtime
            except (OSError, ValueError):
                continue
            if info["state"] == "Lädt":
                if not alive:
                    info.update(state="Abgebrochen", speed=0)
                elif age > 3:
                    info["speed"] = 0
            yield file, info
    def poll_downloads(self):
        rows = {file.stem: info for file, info in self.read_downloads()}
        for iid in self.dl_tree.get_children():
            if iid not in rows:
                self.dl_tree.delete(iid)
        finished = {iid for iid, d in rows.items() if d["state"] == "Fertig"}
        if hasattr(self, "finished"):
            for iid in finished - self.finished:
                self.notify("mods", T("Download fertig"), rows[iid]["name"])
        self.finished = finished
        for iid, d in rows.items():
            total = size_text(d["total"]) if d["total"] else "unbekannt"
            speed = f"{size_text(d['speed'])}/s" if d["state"] == "Lädt" else ""
            values = (d["name"], T('{} von {}').format(size_text(d['done']), total), speed, T(d["state"]))
            if self.dl_tree.exists(iid):
                self.dl_tree.item(iid, values=values)
            else:
                self.dl_tree.insert("", "end", iid=iid, values=values)
        self.after(500, self.poll_downloads)
    def clear_downloads(self):
        for file, info in list(self.read_downloads()):
            if info["state"] != "Lädt":
                file.unlink(missing_ok=True)
    # --- Optionen & GitHub-Updater ---
    def build_home(self, page):
        banner = tk.Canvas(page, height=128, bg=CARD, highlightthickness=0)
        banner.pack(fill="x", pady=(0, 12))
        self.home_banner = banner
        self.base_hint = tk.Label(page, text=T("⚠  Installiere zuerst die Base Files (Modular Mods). Lade sie im Mod Browser herunter."),
                                  bg="#4a3a12", fg="#f0b429", font=(FONT, 10, "bold"), anchor="w", padx=16, pady=10)
        discord = tk.Button(banner, text=T("Discord beitreten"), command=lambda: webbrowser.open(DISCORD_URL),
                            bg="#5865f2", fg="white", activebackground="#4752c4", activeforeground="white",
                            relief="flat", bd=0, padx=18, pady=6, cursor="hand2", font=(FONT, 10, "bold"))
        banner.create_window(26, 100, window=discord, anchor="w")
        banner.bind("<Configure>", lambda e: self.draw_banner())
        self.draw_banner()
        lang = self.cfg["language"]
        try:
            news = (LANG_DIR / f"news_{lang}.txt").read_text(encoding="utf-8-sig").replace("Pitlane 2021!", "F1 Pitlane!")
        except (OSError, UnicodeError):
            news = NEWS[lang]
        log = "\n\n".join(f"{v}   ·   {date}\n{en if lang == 'english' else de}" for v, date, de, en in CHANGELOG)
        for title, content, side, width in ((T("Änderungen"), log, "right", 34),):
            card = tk.Frame(page, bg=CARD, padx=14, pady=12)
            card.pack(side=side, fill="both", expand=side == "left", padx=(12, 0) if side == "right" else 0)
            tk.Label(card, text=title, bg=CARD, fg=TEXT, font=(FONT, 13, "bold")).pack(anchor="w", pady=(0, 8))
            box = tk.Text(card, width=width, bg=CARD, fg=TEXT, relief="flat", bd=0, highlightthickness=0,
                          wrap="word", font=(FONT, 10))
            box.insert("1.0", content)
            box.config(state="disabled")
            box.pack(fill="both", expand=True)
        self.build_home_tabs(page, news)

    # --- Benachrichtigungen ---
    def notify(self, category, title, text):
        notes = self.cfg.setdefault("notifications", [])
        notes.insert(0, {"cat": category, "title": title, "text": text,
                         "time": time.strftime("%d.%m. %H:%M")})
        del notes[30:]
        self.cfg["unread"] = self.cfg.get("unread", 0) + 1
        save(CONFIG, self.cfg)
        self.update_badge()
        self.show_toast(title, text)
        if self.note_panel:
            self.draw_notifications()

    def update_badge(self):
        count = self.cfg.get("unread", 0)
        if count:
            self.badge.config(text=str(min(count, 99)), bg=self.cfg["color"] or ACCENT, fg="white")
            self.badge.place(relx=1, y=2, anchor="ne")
        else:
            self.badge.place_forget()

    def nav_tab(self, parent, name, command):
        """Eintrag der linken Leiste: eigenes Liniensymbol mit Beschriftung."""
        tab = tk.Canvas(parent, width=96, height=60, bg=BAR, highlightthickness=0, cursor="hand2")
        ink = "#b7c6e3"

        def line(*points):
            tab.create_line(*[v + (36 if i % 2 == 0 else 8) for i, v in enumerate(points)],
                            fill=ink, width=2, capstyle="round", joinstyle="round")

        def oval(x1, y1, x2, y2):
            tab.create_oval(x1 + 36, y1 + 8, x2 + 36, y2 + 8, outline=ink, width=2)
        if name == "Home":  # Rennflagge
            line(4, 2, 4, 23)
            line(4, 3, 10, 1, 15, 5, 21, 3, 21, 14, 15, 16, 10, 12, 4, 14)
            line(12, 4, 12, 13)
        elif name == "Mods":  # Rennhelm
            line(3, 19, 3, 12, 5, 6, 10, 3, 16, 4, 21, 9, 22, 19, 3, 19)
            line(10, 10, 22, 10)
            line(10, 10, 10, 14, 22, 14)
        elif name == "Mod Browser":  # Weltkugel
            oval(2, 2, 22, 22)
            oval(8, 2, 16, 22)
            line(3, 12, 21, 12)
        elif name == "Downloads":  # doppelter Pfeil nach unten
            line(5, 2, 12, 9, 19, 2)
            line(5, 10, 12, 17, 19, 10)
            line(4, 22, 20, 22)
        elif name == "Meldungen":  # Boxenfunk
            oval(9, 9, 15, 15)
            line(12, 15, 12, 23)
            line(5, 5, 3, 12, 5, 19)
            line(19, 5, 21, 12, 19, 19)
        else:  # Schieberegler für Einstellungen
            for y, knob in ((5, 14), (12, 5), (19, 11)):
                line(2, y, 22, y)
                tab.create_oval(knob + 33, y + 5, knob + 39, y + 11, outline=ink, width=2, fill=BAR)
        tab.create_text(48, 46, text=T(name), fill=ink, font=(FONT, 8, "bold"))
        tab.bind("<Button-1>", lambda e: command())
        return tab

    def draw_banner(self):
        """Kopfbild der Home-Seite: schräge Streifen und Zielflagge."""
        banner, color = self.home_banner, self.cfg["color"] or ACCENT
        width = max(banner.winfo_width(), 600)
        banner.delete("art")
        for row in range(8):
            for col in range(8):
                if (row + col) % 2 == 0:
                    x = width - 128 + col * 16
                    banner.create_rectangle(x, row * 16, x + 16, row * 16 + 16, fill=HOVER, width=0, tags="art")
        for offset, stripe in ((330, color), (290, HOVER), (264, color)):
            x = width - offset
            banner.create_polygon(x, 128, x + 56, 0, x + 72, 0, x + 16, 128, fill=stripe, tags="art")
        banner.create_text(24, 34, text="F1 PITLANE", anchor="w", fill=TEXT, font=(FONT, 24, "bold italic"), tags="art")
        banner.create_text(26, 66, text=T("Mod-Launcher für ältere F1-Spiele"), anchor="w", fill=MUTED,
                           font=(FONT, 11), tags="art")

    def show_toast(self, title, text):
        if self.toast_box:
            self.toast_box.destroy()
        box = self.toast_box = tk.Frame(self, bg=HOVER, padx=12, pady=10)
        box.place(relx=1, x=-12, y=12, anchor="ne", width=320)
        tk.Label(box, text="✔", bg=HOVER, fg="#2ecc71", font=(FONT, 14)).pack(side="left", anchor="n", padx=(0, 10))
        for line, style in ((title, "bold"), (text, "normal")):
            tk.Label(box, text=line, bg=HOVER, fg=TEXT, font=(FONT, 10, style), anchor="w",
                     justify="left", wraplength=250).pack(fill="x")
        box.lift()
        self.after(4000, box.destroy)

    def toggle_notifications(self):
        if self.note_panel:
            self.note_panel.destroy()
            self.note_panel = None
            return
        self.cfg["unread"] = 0
        save(CONFIG, self.cfg)
        self.update_badge()
        self.note_panel = tk.Frame(self, bg=CARD, padx=12, pady=10, highlightthickness=1,
                                   highlightbackground=HOVER)
        self.note_panel.place(x=104, rely=1, y=-12, anchor="sw", width=340, height=380)
        self.draw_notifications()
        self.note_panel.lift()

    def draw_notifications(self):
        for child in self.note_panel.winfo_children():
            child.destroy()
        tk.Label(self.note_panel, text=T("Benachrichtigungen"), bg=CARD, fg=TEXT,
                 font=(FONT, 12, "bold")).pack(anchor="w")
        tabs = tk.Frame(self.note_panel, bg=BG)
        tabs.pack(fill="x", pady=8)

        def choose(key):
            self.note_filter = key
            self.draw_notifications()
        for key, label in (("all", T("Alle")), ("mods", "Mods"), ("launcher", "Launcher")):
            tab = self.button(tabs, label, lambda k=key: choose(k))
            tab.config(bg=HOVER if key == self.note_filter else BG, pady=3)
            tab.pack(side="left", padx=2, pady=2)
        notes = [n for n in self.cfg.get("notifications", []) if self.note_filter in ("all", n["cat"])]
        if not notes:
            tk.Label(self.note_panel, text=T("Keine Benachrichtigungen."), bg=CARD, fg=MUTED).pack(pady=20)
        for note in notes[:5]:
            tk.Label(self.note_panel, text=f"{note['title']}  ·  {note['time']}", bg=CARD, fg=TEXT,
                     font=(FONT, 9, "bold"), anchor="w").pack(fill="x", pady=(6, 0))
            tk.Label(self.note_panel, text=note["text"], bg=CARD, fg=MUTED, font=(FONT, 9), anchor="w",
                     justify="left", wraplength=300).pack(fill="x")

    def settings_section(self, key):
        for name, (frame, button) in self.sections.items():
            frame.pack_forget()
            button.config(bg=HOVER if name == key else BAR)
        self.sections[key][0].pack(fill="both", expand=True)

    def build_home_tabs(self, page, news):
        """Linke Karte mit den Reitern Neuigkeiten und Unterstützte Spiele."""
        try:
            (APP_DIR / "covers").mkdir(exist_ok=True)
        except OSError:
            pass
        card = tk.Frame(page, bg=CARD, padx=14, pady=12)
        card.pack(side="left", fill="both", expand=True)
        head = tk.Frame(card, bg=CARD)
        head.pack(fill="x", pady=(0, 10))
        text = tk.Text(card, width=40, bg=CARD, fg=TEXT, relief="flat", bd=0, highlightthickness=0,
                       wrap="word", font=(FONT, 10))
        text.insert("1.0", news)
        text.config(state="disabled")
        games = tk.Frame(card, bg=CARD)
        for column in range(4):
            games.columnconfigure(column, weight=1, uniform="games")
        self.tiles = games
        self.draw_tiles()

        tabs = {}

        def choose(key):
            for name, (label, body) in tabs.items():
                label.config(fg="white" if name == key else MUTED)
                body.pack_forget()
            tabs[key][1].pack(fill="both", expand=True)
        for key, title, body in (("news", T("Neuigkeiten"), text), ("games", T("Unterstützte Spiele"), games)):
            label = tk.Label(head, text=title, bg=CARD, font=(FONT, 13, "bold"), cursor="hand2")
            label.pack(side="left", padx=(0, 20))
            label.bind("<Button-1>", lambda e, k=key: choose(k))
            tabs[key] = (label, body)
        choose("news")
        self.home_tabs = choose

    def draw_tiles(self):
        for child in self.tiles.winfo_children():
            child.destroy()
        for number, (gid, info) in enumerate(GAMES.items()):
            tile = tk.Frame(self.tiles, bg=HOVER, padx=4, pady=8, cursor="hand2")
            tile.grid(row=number // 4, column=number % 4, sticky="nsew", padx=4, pady=4)
            image = self.cover(gid, 100)
            if image:
                picture = tk.Label(tile, image=image, bg=HOVER)
                picture.image = image  # Referenz halten
            else:  # nicht installiert: kein Bild
                installed = gid in self.installed
                picture = tk.Label(tile, text=info["name"].split()[-1] if installed else T("Nicht gefunden"),
                                   bg=HOVER, fg=MUTED, height=3, font=(FONT, 10))
            picture.pack()
            name = tk.Label(tile, text=info["name"], bg=HOVER, fg=TEXT if gid in self.installed else MUTED,
                            font=(FONT, 10, "bold"))
            name.pack(pady=(6, 0))
            for widget in (tile, picture, name):
                widget.bind("<Button-1>", lambda e, g=gid: self.switch_game(g))

    def load_covers(self):
        """Installierte Spiele suchen und deren Bilder im Hintergrund holen."""
        for gid in GAMES:
            state = self.cfg if gid == self.cfg["current"] else self.cfg.get("states", {}).get(gid, {})
            paths = [state.get("game"), *detect_copies(gid)]
            found = next((p for p in paths if has_game(p, gid)), None)
            if found:
                self.installed[gid] = found
        worker = threading.Thread(target=extract_covers, args=(dict(self.installed),), daemon=True)
        worker.start()

        def wait():
            if worker.is_alive():
                self.after(300, wait)
                return
            self.draw_tiles()
            self.draw_game_button()
        wait()

    def build_options(self, frame):
        side = tk.Frame(frame, bg=BAR, width=200, padx=10, pady=10)
        side.pack(side="left", fill="y", padx=(0, 14))
        side.pack_propagate(False)
        body = tk.Frame(frame, bg=BG)
        body.pack(side="left", fill="both", expand=True)
        self.sections = {}
        for group, entries in ((T("ALLGEMEIN"), (("look", "🎨", T("Darstellung")), ("lang", "🌐", T("Sprache")),
                                               ("update", "⟳", "Updates"))),
                               (T("SPIELE"), tuple((gid, "🎮", info["name"]) for gid, info in GAMES.items()))):
            tk.Label(side, text=group, bg=BAR, fg=MUTED, font=(FONT, 8, "bold"), anchor="w"
                     ).pack(fill="x", pady=(8, 4))
            for key, icon, label in entries:
                nav = self.button(side, f"{icon}   {label}", lambda k=key: self.settings_section(k))
                nav.config(bg=BAR, anchor="w")
                nav.pack(fill="x", pady=1)
                page = tk.Frame(body, bg=BG)
                self.header(page, label)
                self.sections[key] = (page, nav)
        self.game_labels = {}
        for gid in GAMES:
            game = tk.Frame(self.sections[gid][0], bg=CARD, padx=20, pady=16)
            game.pack(fill="x")
            label = self.game_labels[gid] = tk.Label(game, bg=CARD, fg=TEXT, wraplength=500, justify="left",
                                                     text=T("kein Spielordner gewählt"))
            label.pack(anchor="w", pady=(0, 8))
            for text, command in ((T("Spielordner ändern"), self.choose_game),
                                  (T("Ordner öffnen"), self.open_game_folder)):
                button = self.button(game, text, lambda g=gid, c=command: (self.switch_game(g), c()))
                button.config(bg=HOVER)
                button.pack(side="left", padx=(0, 8))
        card = tk.Frame(self.sections["look"][0], bg=CARD, padx=20, pady=16)
        card.pack(fill="x", pady=(0, 12))
        lang_row = tk.Frame(self.sections["lang"][0], bg=CARD, padx=20, pady=12)
        lang_row.pack(fill="x")
        tk.Label(lang_row, text=T("Sprache (nach Neustart)"), bg=CARD, fg=TEXT).pack(side="left")
        names = {"Deutsch": "deutsch", "English": "english"}
        choice = ttk.Combobox(lang_row, state="readonly", values=list(names), width=12)
        choice.set("English" if self.cfg["language"] == "english" else "Deutsch")
        choice.pack(side="left", padx=12)
        self.button(lang_row, T("Launcher neu starten"), self.restart, accent=True).pack(side="right")

        def change(_):
            self.cfg["language"] = names[choice.get()]
            save(CONFIG, self.cfg)
        choice.bind("<<ComboboxSelected>>", change)
        label = {"bg": CARD, "fg": TEXT, "font": (FONT, 10)}
        tk.Label(card, text=T('Fenstergröße'), **label).grid(row=0, column=0, sticky="w", pady=6)
        self.size_var = tk.StringVar(value=self.cfg["size"])
        ttk.Combobox(card, textvariable=self.size_var, state="readonly", values=SIZES
                     ).grid(row=0, column=1, sticky="w", padx=12)
        self.color_var = tk.StringVar(value=self.cfg["color"])
        tk.Label(card, text=T('Akzentfarbe'), **label).grid(row=1, column=0, sticky="w", pady=6)
        pick = self.button(card, T('Farbe wählen'), self.pick_color)
        pick.config(bg=HOVER)
        pick.grid(row=1, column=1, sticky="w", padx=12)
        default = self.button(card, T('Standard'), lambda: self.color_var.set(""))
        default.config(bg=HOVER)
        default.grid(row=1, column=2, padx=4)
        self.preview = tk.Label(card, width=6)
        self.preview.grid(row=1, column=3, padx=8)
        self.color_var.trace_add("write", lambda *_: self.preview.config(bg=self.color_var.get() or ACCENT))
        self.preview.config(bg=self.color_var.get() or ACCENT)
        self.top_var = tk.BooleanVar(value=self.cfg["topmost"])
        tk.Checkbutton(card, text=T('Fenster immer im Vordergrund'), variable=self.top_var,
                       selectcolor=BG, activebackground=CARD, activeforeground=TEXT, **label
                       ).grid(row=2, column=0, columnspan=3, sticky="w", pady=6)
        self.button(card, T('Übernehmen & Speichern'), self.save_options, accent=True
                    ).grid(row=3, column=0, sticky="w", pady=(10, 0))
        # GitHub-Updater Bereich
        up_card = tk.Frame(self.sections["update"][0], bg=CARD, padx=20, pady=16)
        up_card.pack(fill="x")
        up_card.columnconfigure(1, weight=1)
        tk.Label(up_card, text=T('Online-Updater (GitHub)'), bg=CARD, fg=TEXT,
                 font=(FONT, 12, "bold")).grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 8))
        tk.Label(up_card, text=T('GitHub-Datei-URL'), **label).grid(row=1, column=0, sticky="w", pady=6)
        self.url_var = tk.StringVar(value=self.cfg.get("update_url", ""))
        url_entry = tk.Entry(up_card, textvariable=self.url_var, bg=BG, fg=TEXT,
                             insertbackground=TEXT, relief="flat", bd=6, font=(FONT, 9))
        url_entry.grid(row=1, column=1, columnspan=2, sticky="ew", padx=(12, 0), pady=6)
        self.auto_up_var = tk.BooleanVar(value=self.cfg.get("auto_update_check", True))
        tk.Checkbutton(up_card, text=T('Automatisch auf GitHub nach Updates suchen'),
                       variable=self.auto_up_var, selectcolor=BG, activebackground=CARD,
                       activeforeground=TEXT, **label
                       ).grid(row=2, column=0, columnspan=3, sticky="w", pady=(2, 8))
        btn_row = tk.Frame(up_card, bg=CARD)
        btn_row.grid(row=3, column=0, columnspan=3, sticky="w", pady=(4, 0))
        self.button(btn_row, T('Übernehmen & Speichern'), self.save_options, accent=True).pack(side="left")
        check_btn = self.button(btn_row, T('Jetzt auf GitHub prüfen'), lambda: self.check_remote_update(silent=False))
        check_btn.config(bg=HOVER)
        check_btn.pack(side="left", padx=(10, 12))
        self.update_status_lbl = tk.Label(btn_row, text="", bg=CARD, fg=MUTED, font=(FONT, 9))
        self.update_status_lbl.pack(side="left")
        self.settings_section("look")
    def save_options(self):
        clean_url = normalize_github_url(self.url_var.get())
        self.url_var.set(clean_url)
        self.cfg.update(
            size=self.size_var.get(),
            color=self.color_var.get(),
            topmost=self.top_var.get(),
            update_url=clean_url,
            auto_update_check=self.auto_up_var.get(),
        )
        save(CONFIG, self.cfg)
        self.apply_options()
    def pick_color(self):
        color = colorchooser.askcolor(self.color_var.get() or ACCENT, title=T('Akzentfarbe'))
        if color[1]:
            self.color_var.set(color[1])
    def apply_options(self):
        self.geometry(self.cfg["size"])
        self.attributes("-topmost", self.cfg["topmost"])
        color = self.cfg["color"] or ACCENT
        red, green, blue = (v / 257 for v in self.winfo_rgb(color))
        fg = "black" if 0.299 * red + 0.587 * green + 0.114 * blue > 140 else "white"
        self.update_badge()
        self.draw_banner()
        for widget in self.accent_widgets:
            widget.config(bg=color, fg=fg, activebackground=color, activeforeground=fg)
        self.set_play_button()
        self.refresh()
        self.style.configure("Treeview", background=CARD, fieldbackground=CARD, foreground=TEXT,
                             rowheight=32, borderwidth=0, font=(FONT, 10))
        self.style.configure("Treeview.Heading", background=HOVER, foreground=MUTED,
                             relief="flat", font=(FONT, 9, "bold"))
        self.style.map("Treeview", background=[("selected", color)], foreground=[("selected", fg)])
        self.style.map("Treeview.Heading", background=[("active", HOVER)])
        self.style.configure("TCombobox", background=HOVER, arrowcolor=TEXT, bordercolor=HOVER,
                             lightcolor=HOVER, darkcolor=HOVER)
        self.style.map("TCombobox", fieldbackground=[("readonly", BG)], foreground=[("readonly", TEXT)],
                       selectbackground=[("readonly", BG)], selectforeground=[("readonly", TEXT)])
        for option, value in (("background", CARD), ("foreground", TEXT), ("selectBackground", HOVER)):
            self.option_add(f"*TCombobox*Listbox.{option}", value)
    # --- Spielordner, Installation & Start ---
    def game_dir(self):
        info = GAMES[self.cfg["current"]]
        if not has_game(self.cfg["game"], self.cfg["current"]):
            messagebox.showerror(T('Spielordner'),
                                 T('Wähle zuerst den Ordner, in dem die {}-exe liegt.').format(info["name"]))
            return None
        return Path(self.cfg["game"])

    def open_game_folder(self):
        game = self.game_dir()
        if game:
            open_folder(game)

    def choose_game(self):
        info = GAMES[self.cfg["current"]]
        folder = filedialog.askdirectory(title=T('{}-Spielordner').format(info["name"]))
        if not folder:
            return
        if not has_game(folder, self.cfg["current"]):
            messagebox.showerror(T('Spielordner'),
                                 T('Wähle zuerst den Ordner, in dem die {}-exe liegt.').format(info["name"]))
            return
        self.use_copy(folder)

    def use_copy(self, folder):
        if folder != self.cfg["game"] and not self.restore():  # alte Kopie zuerst zurücksetzen
            return
        copies = self.cfg.setdefault("copies", [])
        for path in (self.cfg["game"], folder):
            if path and path not in copies:
                copies.append(path)
        self.cfg["game"] = folder
        save(CONFIG, self.cfg)
        self.refresh()
        self.load_covers()

    def known_copies(self):
        paths = [*self.cfg.get("copies", []), self.cfg["game"], *detect_copies(self.cfg["current"])]
        return [p for p in dict.fromkeys(paths) if has_game(p, self.cfg["current"])]

    def launch(self, game):
        if platform_of(game) == "STEAM":
            webbrowser.open(f"steam://rungameid/{GAMES[self.cfg['current']]['steam']}")
            return
        exes = sorted(game.glob(GAMES[self.cfg["current"]]["exe"]), key=lambda x: len(x.name))
        try:
            subprocess.Popen([str(exes[0])], cwd=str(game))
        except OSError as e:  # z. B. Start nur mit Administratorrechten
            messagebox.showerror(T('Start fehlgeschlagen'), str(e))

    def switch_game(self, gid):
        if gid == self.cfg["current"]:
            return
        states = self.cfg.setdefault("states", {})
        states[self.cfg["current"]] = {k: self.cfg.pop(k) for k in STATE_KEYS if k in self.cfg}
        self.cfg.update(empty_state())
        self.cfg.update(states.get(gid, {}))
        self.cfg["current"] = gid
        set_game_paths(gid)
        MODS.mkdir(parents=True, exist_ok=True)
        self.selected, self.selected_cat, self.active_category = None, None, "ALL"
        if self.browser and self.browser.poll() is None and \
                not any(d["state"] == "Lädt" for _, d in self.read_downloads()):
            self.browser.terminate()  # Mod Browser gehört zum alten Spiel
        if not self.cfg["game"]:
            found = self.known_copies()
            self.cfg["game"] = found[0] if found else ""
        save(CONFIG, self.cfg)
        self.draw_profiles()
        self.refresh()
        self.set_play_button()

    def cover(self, gid, size=44):
        """Eigenes Bild aus covers/<spiel>.png, sonst None."""
        file = APP_DIR / "covers" / f"{gid}.png"
        if not file.is_file() or gid not in self.installed:
            return None
        try:
            image = tk.PhotoImage(file=str(file))
        except tk.TclError:
            return None
        factor = max(1, -(-max(image.width(), image.height()) // size))
        return image.subsample(factor)

    def draw_icon(self, canvas, gid):
        canvas.delete("all")
        image = self.cover(gid)
        if image:
            canvas.image = image  # Referenz halten
            canvas.create_image(24, 24, image=image)
        else:
            canvas.create_polygon(8, 8, 40, 8, 40, 40, 8, 40, fill=HOVER, outline=HOVER,
                                  width=10, joinstyle="round")
            canvas.create_text(24, 18, text="F1", fill=TEXT, font=(FONT, 11, "bold italic"))
            canvas.create_text(24, 33, text=GAMES[gid]["name"].split()[-1], fill=MUTED, font=(FONT, 8, "bold"))

    def draw_game_button(self):
        gid = self.cfg["current"]
        self.draw_icon(self.icon, gid)
        self.game_name.config(text=GAMES[gid]["name"])
        self.badge_lbl.config(text=platform_of(self.cfg["game"]) if self.cfg["game"] else T("Nicht gefunden"))

    def toggle_popup(self, kind):
        previous = self.popup
        if previous:
            previous.destroy()
            self.popup = None
            if previous.kind == kind:
                return
        box = self.popup = tk.Frame(self, bg=CARD, padx=8, pady=8, highlightthickness=1,
                                    highlightbackground=HOVER)
        box.kind = kind
        box.place(x=104, rely=1, y=-70, anchor="sw")

        def close_and(action):
            box.destroy()
            self.popup = None
            action()

        def clickable(widget, action):
            widget.config(cursor="hand2")
            widget.bind("<Button-1>", lambda e: close_and(action))
            for child in widget.winfo_children():
                clickable(child, action)

        title = T("Spiel") if kind == "games" else T("Diese Kopie spielen")
        tk.Label(box, text=title, bg=CARD, fg=MUTED, font=(FONT, 9), anchor="w").pack(fill="x", pady=(0, 4))
        if kind == "games":
            grid = tk.Frame(box, bg=CARD)
            grid.pack()
            for number, (gid, info) in enumerate(GAMES.items()):
                state = self.cfg if gid == self.cfg["current"] else self.cfg.get("states", {}).get(gid, {})
                found = has_game(state.get("game"), gid) or bool(detect_copies(gid))
                row = tk.Frame(grid, bg=HOVER if gid == self.cfg["current"] else CARD, padx=6, pady=3)
                row.grid(row=number % 4, column=number // 4, sticky="ew", padx=2, pady=1)
                icon = tk.Canvas(row, width=48, height=48, bg=row["bg"], highlightthickness=0)
                icon.pack(side="left")
                self.draw_icon(icon, gid)
                text = tk.Frame(row, bg=row["bg"])
                text.pack(side="left", padx=10)
                tk.Label(text, text=info["name"], bg=row["bg"], fg=TEXT, font=(FONT, 11, "bold"),
                         anchor="w").pack(fill="x")
                tk.Label(text, text="●  " + (T("Gefunden") if found else T("Nicht gefunden")), bg=row["bg"],
                         fg="#2ecc71" if found else MUTED, font=(FONT, 9), anchor="w").pack(fill="x")
                tk.Label(row, text="✓" if gid == self.cfg["current"] else "  ", bg=row["bg"], fg=TEXT,
                         width=3).pack(side="right")
                clickable(row, lambda g=gid: self.switch_game(g))
        else:
            for path in self.known_copies():
                active = path == self.cfg["game"]
                row = tk.Frame(box, bg=HOVER if active else CARD, padx=8, pady=5)
                row.pack(fill="x", pady=1)
                tk.Label(row, text=platform_of(path) + ("   ✓" if active else ""), bg=row["bg"], fg="#f0b429",
                         font=(FONT, 9, "bold"), anchor="w").pack(fill="x")
                tk.Label(row, text=path, bg=row["bg"], fg=MUTED, font=(FONT, 9), anchor="w").pack(fill="x")
                clickable(row, lambda f=path: self.use_copy(f))
            for text, action in ((T("📁  Anderen Ordner hinzufügen…"), self.choose_game),
                                 (T("Ordner öffnen"), self.open_game_folder)):
                row = tk.Label(box, text=text, bg=CARD, fg=TEXT, anchor="w", padx=8, pady=5)
                row.pack(fill="x")
                clickable(row, action)
        box.lift()

    def unpack(self, archive, game):
        """Entpackt ein Archiv nach MODS und findet darin die Spielordner-Struktur."""
        dest = MODS / archive.stem
        with tempfile.TemporaryDirectory() as tmp:
            if archive.suffix.lower() == ".zip":
                with zipfile.ZipFile(archive) as z:
                    z.extractall(tmp)
            else:
                tool = shutil.which("7z") or next(
                    (str(x) for x in (Path(os.environ.get(v, "")) / "7-Zip" / "7z.exe"
                                      for v in ("ProgramFiles", "ProgramFiles(x86)")) if x.is_file()), None)
                if not tool:
                    raise ValueError(T('Für .7z/.rar muss 7-Zip installiert sein.'))
                if subprocess.run([tool, "x", "-y", "-p-", f"-o{tmp}", str(archive)],
                                  capture_output=True).returncode != 0:
                    raise ValueError(T('Entpacken fehlgeschlagen (defekt oder mit Passwort).'))
            folders = [Path(tmp)] + sorted((x for x in Path(tmp).rglob("*") if x.is_dir()),
                                           key=lambda x: len(x.parts))
            root = next((f for f in folders if (f / "mod.json").is_file()), None) or next((f for f in folders
                         if any((game / child.name).exists() for child in f.iterdir())), None)
            if root is None:
                raise ValueError(T('Aufbau passt nicht zum Spielordner. Lies die Anleitung des Mods.'))
            shutil.copytree(root, dest)
        self.notify("mods", T("Mod installiert"), dest.name)
    def import_downloads(self, game):
        if not TARGET.is_dir():
            return []
        busy = {d["name"] for _, d in self.read_downloads() if d["state"] == "Lädt"}
        done = self.cfg.setdefault("imported", [])
        errors = []
        for archive in sorted(TARGET.iterdir()):
            if archive.suffix.lower() not in (".zip", ".7z", ".rar") or archive.name in busy:
                continue
            key = f"{archive.name}|{archive.stat().st_size}|{int(archive.stat().st_mtime)}"
            if key in done:
                continue
            try:
                if not (MODS / archive.stem).exists():
                    self.unpack(archive, game)
                done.append(key)
            except (OSError, ValueError, zipfile.BadZipFile, RuntimeError, NotImplementedError) as e:
                errors.append(f"{archive.name}: {e}")
        save(CONFIG, self.cfg)
        self.refresh()
        return errors
    def install(self):
        game = self.game_dir()
        file = game and filedialog.askopenfilename(
            filetypes=[(T('Mod-Archiv'), "*.zip *.7z *.rar")],
            initialdir=TARGET if TARGET.is_dir() else None)
        if not file:
            return
        try:
            if (MODS / Path(file).stem).exists():
                raise ValueError(T('Schon installiert. Erst entfernen.'))
            self.unpack(Path(file), game)
        except (OSError, ValueError, zipfile.BadZipFile, RuntimeError, NotImplementedError) as e:
            messagebox.showerror(T('Installation fehlgeschlagen'), str(e))
        self.refresh()
    def toggle(self, name):
        enabled = self.cfg["enabled"]
        if name in enabled:
            enabled.remove(name)
        else:
            enabled.append(name)
        self.cfg["profiles"][self.cfg["profile"]] = list(enabled)
        save(CONFIG, self.cfg)
        self.refresh()
    def restore(self):
        """Alle Änderungen zurücknehmen. True, wenn das Spiel wieder original ist."""
        changed = load(MANIFEST, {})
        if not changed:
            return True
        game = Path(self.cfg["game"])
        try:
            for rel, had_original in list(changed.items()):
                if had_original:
                    safe_copy(BACKUP / rel, game / rel)
                    (BACKUP / rel).unlink()
                else:
                    (game / rel).unlink(missing_ok=True)
                del changed[rel]
                save(MANIFEST, changed)
        except OSError as e:
            messagebox.showerror(T('Wiederherstellen fehlgeschlagen'), T('Läuft das Spiel noch?\n{}').format(e))
            return False
        return True
    def apply(self, game):
        """Wendet aktive Mods in der eingestellten Ladereihenfolge (#1 -> #N) an."""
        changed = {}
        self.sort_base([p.name for p in MODS.iterdir() if p.is_dir()])
        for name in self.cfg["enabled"]:
            if not (MODS / name).is_dir():
                continue
            values = self.values_of(name)
            files = []
            for src in (MODS / name).rglob("*"):
                parts = src.relative_to(MODS / name).parts
                if not src.is_file() or parts == ("mod.json",):
                    continue
                optional = parts[0] == "_options"
                if optional:
                    if len(parts) < 3 or not values.get(parts[1]):
                        continue
                    parts = parts[2:]
                files.append((optional, "/".join(parts), src))
            for _, rel, src in sorted(files, key=lambda f: f[:2]):
                template = rel.endswith(".tpl")
                if template:
                    rel = rel[:-4]
                if rel not in changed:
                    had_original = (game / rel).exists()
                    if had_original:
                        safe_copy(game / rel, BACKUP / rel)
                    changed[rel] = had_original
                    save(MANIFEST, changed)
                if template:
                    data = src.read_bytes()
                    for key, value in values.items():
                        text = str(int(value)) if isinstance(value, bool) else str(value)
                        data = data.replace(("{{%s}}" % key).encode(), text.encode())
                    with tempfile.TemporaryDirectory() as tmp:
                        rendered = Path(tmp) / "file"
                        rendered.write_bytes(data)
                        safe_copy(rendered, game / rel)
                else:
                    safe_copy(src, game / rel)
    def play_vanilla(self):
        game = self.game_dir()
        if not game:
            return
        if not self.restore():
            return
        self.launch(game)
    def play(self):
        game = self.game_dir()
        if not game:
            return
        errors = self.import_downloads(game)
        if errors and not messagebox.askyesno(
                T('Nicht installiert'), "\n".join(errors) + T('\n\nTrotzdem starten?')):
            return
        if not self.restore():
            return
        try:
            self.apply(game)
        except OSError as e:
            messagebox.showerror(T('Mods nicht angewendet'), str(e))
            self.restore()
            return
        self.launch(game)
def run():
    for arg in sys.argv:
        if arg.startswith("--game=") and arg[7:] in GAMES:
            set_game_paths(arg[7:])
    if "--browser" in sys.argv:
        browser_window(sys.argv[-1] if sys.argv[-1].startswith("https://") else MOD_URL)
    else:
        Launcher().mainloop()
if __name__ == "__main__":
    run()
