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
DEFAULT_UPDATE_URL = ""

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

BG, BAR, CARD, HOVER, TEXT, MUTED = "#15181d", "#0f1115", "#1d2128", "#282d36", "#eef0f3", "#8b93a1"
ACCENT = "#e8590c"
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
        raise ValueError("Bitte gib eine gültige GitHub-URL an (https://...).")
    sep = "&" if "?" in raw_url else "?"
    no_cache_url = f"{raw_url}{sep}t={int(time.time())}"
    req = urllib.request.Request(
        no_cache_url,
        headers={
            "User-Agent": "Pitlane2021-Updater",
            "Cache-Control": "no-cache",
            "Pragma": "no-cache",
        },
    )
    with urllib.request.urlopen(req, timeout=8) as resp:
        data = resp.read()
    if not data or b"class Launcher" not in data:
        raise ValueError("Die geladene Datei ist keine gültige Pitlane-2021-Datei.")
    compile(data, "github_pitlane_2021.py", "exec")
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
    webview.create_window("Pitlane 2021 – Mod Browser", url, width=1100, height=750)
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


class Launcher(tk.Tk):
    def __init__(self):
        super().__init__()
        load_font(self)
        MODS.mkdir(parents=True, exist_ok=True)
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
        if not self.cfg.get("profiles"):
            self.cfg["profiles"] = {"Default": list(self.cfg["enabled"])}
            self.cfg["profile"] = "Default"
        self.cfg.setdefault("categories", [])
        self.cfg.setdefault("mod_categories", {})
        self.active_category = "ALL"
        self.status_filter = "ALL"   # ALL | ON | OFF | PROBLEMS
        self.collapsed_categories = set()

        self.option_add("*Font", (FONT, 10))
        self.title("Pitlane 2021")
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
        top = tk.Frame(self, bg=BAR)
        top.pack(side="top", fill="x")
        tk.Label(top, text="PITLANE 2021", bg=BAR, fg=TEXT,
                 font=(FONT, 15, "bold italic")).pack(side="left", padx=16)

        self.update_btn = tk.Button(
            top, text="⬆  UPDATE VERFÜGBAR", command=self.apply_update,
            bg="#2ecc71", fg="#0f1115", activebackground="#27ae60", activeforeground="#0f1115",
            relief="flat", bd=0, font=(FONT, 9, "bold"), padx=12, pady=6, cursor="hand2"
        )

        # Fußleiste
        bottom = tk.Frame(self, bg=BAR)
        bottom.pack(side="bottom", fill="x")
        play = self.button(bottom, "▶  F1 2021 starten", self.play, accent=True)
        play.config(font=(FONT, 13, "bold"), padx=32, pady=14)
        play.pack(side="right")
        vanilla = self.button(bottom, "Vanilla starten", self.play_vanilla)
        vanilla.config(pady=14)
        vanilla.pack(side="right", padx=(0, 8))
        self.button(bottom, "Spielordner", self.choose_game).pack(side="left", padx=(10, 4))
        self.button(bottom, "📂", self.open_game_folder).pack(side="left", padx=(0, 10))
        self.status = tk.Label(bottom, bg=BAR, fg=MUTED, font=(FONT, 9))
        self.status.pack(side="left")
        content = tk.Frame(self, bg=BG, padx=12, pady=12)
        content.pack(fill="both", expand=True)
        self.pages = {name: tk.Frame(content, bg=BG) for name in ("Mods", "Downloads", "Optionen")}
        nav = tk.Frame(top, bg=BAR)
        nav.pack(side="left", padx=20)
        self.nav_buttons = {}
        for name, icon, cmd in [("Mods", "▦", lambda: self.show("Mods")),
                                ("Mod Browser", "⌕", self.open_browser),
                                ("Downloads", "⤓", lambda: self.show("Downloads")),
                                ("Optionen", "⚙", lambda: self.show("Optionen"))]:
            item = self.button(nav, f"{icon}\n{name}", cmd)
            item.config(bg=BAR, width=11)
            item.pack(side="left", padx=2, pady=4)
            self.nav_buttons[name] = item
        # Mods-Seite
        head = self.header(self.pages["Mods"], "Mods")
        self.profile_label = tk.Label(head, bg=BG, fg=MUTED, font=(FONT, 10))
        self.profile_label.pack(side="left", padx=12)
        self.button(head, "⟳  Aktualisieren", self.reload_mods).pack(side="right")
        self.conflict_btn = self.button(head, "⚠  Check Conflicts", self.check_all_conflicts)
        self.conflict_btn.pack(side="right", padx=(0, 6))
        self.button(head, "+ Mod aus Datei", self.install).pack(side="right", padx=(0, 6))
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
        self.button(search_box, "Alle aus", self.disable_all).pack(side="right", padx=(4, 0))
        self.button(search_box, "Alle an", self.enable_all).pack(side="right")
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
        self.show("Mods")
        self.watch_for_updates()
        if self.cfg.get("auto_update_check") and self.cfg.get("update_url"):
            self.after(1200, lambda: self.check_remote_update(silent=True))
    # --- Live- & GitHub-Update-System ---
    def show_update_banner(self, code_bytes: bytes, source: str):
        self.pending_update_bytes = code_bytes
        self.update_source = source
        label = "⬆  GITHUB-UPDATE" if source == "github" else "⬆  UPDATE VERFÜGBAR"
        self.update_btn.config(text=label)
        if not self.update_btn.winfo_ismapped():
            self.update_btn.pack(side="right", padx=16, pady=8)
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
                    if self.update_btn.winfo_ismapped():
                        self.update_btn.pack_forget()
        except OSError:
            pass
        self.after(2000, self.watch_for_updates)
    def check_remote_update(self, silent=False):
        """Prüft im Hintergrund auf GitHub, ob eine neue Version online ist."""
        url = (self.url_var.get() if hasattr(self, "url_var") else self.cfg.get("update_url", "")).strip()
        if not url:
            if not silent:
                messagebox.showinfo(
                    "Keine GitHub-URL hinterlegt",
                    "Trage unter Optionen eine GitHub-URL zu deiner pitlane_2021.py ein,\n"
                    "um Online-Updates zu nutzen.\n\n"
                    "Lokale Änderungen an pitlane_2021.py im Launcher-Ordner werden\n"
                    "bereits vollautomatisch erkannt."
                )
            return
        if hasattr(self, "update_status_lbl"):
            self.update_status_lbl.config(text="Suche auf GitHub nach Updates...", fg=MUTED)
        def worker():
            try:
                remote_bytes = fetch_github_script(url)
                has_update = file_hash(remote_bytes) != self.running_hash
                self.after(0, lambda: self._on_remote_checked(remote_bytes, has_update, None, silent))
            except Exception as exc:
                self.after(0, lambda e=exc: self._on_remote_checked(None, False, e, silent))
        threading.Thread(target=worker, daemon=True).start()
    def _on_remote_checked(self, remote_bytes, has_update, error, silent):
        if error is not None:
            if hasattr(self, "update_status_lbl"):
                self.update_status_lbl.config(text=f"Fehler: {error}", fg="#e74c3c")
            if not silent:
                messagebox.showerror("GitHub-Update fehlgeschlagen", str(error))
            return
        if has_update:
            self.show_update_banner(remote_bytes, "github")
            if hasattr(self, "update_status_lbl"):
                self.update_status_lbl.config(text="Neue Version auf GitHub verfügbar!", fg="#2ecc71")
            if not silent and messagebox.askyesno(
                "GitHub-Update gefunden",
                "Eine neue Version von Pitlane 2021 ist auf GitHub verfügbar.\n"
                "Jetzt herunterladen und Launcher neu starten?"
            ):
                self.apply_update()
        else:
            if hasattr(self, "update_status_lbl"):
                self.update_status_lbl.config(text="Du nutzt bereits die aktuellste Version.", fg="#2ecc71")
            if not silent:
                messagebox.showinfo("Aktuell", "Dein Launcher ist bereits auf dem neuesten Stand.")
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
            messagebox.showerror("Update fehlgeschlagen", f"Neue Datei konnte nicht gespeichert werden:\n{e}")
            return
        if self.browser and self.browser.poll() is None:
            self.browser.terminate()
        self.destroy()
        os.execv(sys.executable, [sys.executable] + sys.argv)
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
        tk.Label(head, text=title, bg=BG, fg=TEXT, font=(FONT, 15, "bold")).pack(side="left")
        return head
    # --- Swofty-Status-Filterleiste & Konflikt-Check ---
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
                "Keine Konflikte",
                "Alle aktiven Mods sind konfliktfrei – keine Dateien werden doppelt überschrieben."
            )
            return
        lines = [f"{len(conflicts)} aktive(r) Mod(s) haben Datei-Überschneidungen:\n"]
        for mod, items in conflicts.items():
            details = ", ".join(f"{other} ({cnt}×)" for other, cnt, _ in items)
            lines.append(f"• {mod}  ↔  {details}")
        lines.append("\nTipp: Mods weiter unten in der Liste (# höher) überschreiben Mods weiter oben.")
        lines.append("\nMöchtest du direkt auf „Problems“ filtern?")
        if messagebox.askyesno("Konflikte gefunden", "\n".join(lines)):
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
        add_pill("ALL", "Alle Kategorien")
        for cat in self.cfg["categories"]:
            add_pill(cat, cat, lambda e, c=cat: self.category_menu(e, c))
        if self.cfg["categories"]:
            add_pill("NONE", "Ohne Kategorie")
        new_btn = tk.Button(
            self.cat_bar,
            text="+ Kategorie",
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
        name = (simpledialog.askstring("Neue Kategorie", "Name der Kategorie (z. B. Liveries, Performance, UI):",
            parent=self) or "").strip()
        if not name or name in ("ALL", "NONE"):
            return
        if name not in self.cfg["categories"]:
            self.cfg["categories"].append(name)
            save(CONFIG, self.cfg)
        self.active_category = name
        self.refresh()
    def category_menu(self, event, cat):
        menu = tk.Menu(self, tearoff=0, bg=CARD, fg=TEXT, activebackground=HOVER, activeforeground=TEXT)
        menu.add_command(label=f"Kategorie „{cat}“ umbenennen", command=lambda: self.rename_category(cat))
        menu.add_command(label=f"Kategorie „{cat}“ löschen", command=lambda: self.delete_category(cat))
        menu.tk_popup(event.x_root, event.y_root)
    def rename_category(self, old_cat):
        new_cat = (simpledialog.askstring("Kategorie umbenennen", "Neuer Name:",
            initialvalue=old_cat, parent=self) or "").strip()
        if not new_cat or new_cat == old_cat or new_cat in ("ALL", "NONE"):
            return
        if new_cat in self.cfg["categories"]:
            messagebox.showwarning("Kategorie", "Eine Kategorie mit diesem Namen existiert bereits.")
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
        if not messagebox.askyesno("Kategorie löschen",
            f"Kategorie „{cat}“ löschen?\nDie Mods darin bleiben installiert."):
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
        if not cat or cat == "Keine Kategorie":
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
        self.profile_label.config(text=f"Profil: {self.cfg['profile']}  ({active_count} aktiv)")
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
        menu.add_command(label=f"Profil „{name}“ umbenennen", command=lambda: self.rename_profile(name))
        menu.add_command(label=f"Profil „{name}“ löschen", command=lambda: self.delete_profile(name))
        menu.tk_popup(event.x_root, event.y_root)
    def rename_profile(self, old_name):
        new_name = (simpledialog.askstring("Profil umbenennen", "Neuer Name:",
                                           initialvalue=old_name, parent=self) or "").strip()
        if not new_name or new_name == old_name:
            return
        if new_name in self.cfg["profiles"]:
            messagebox.showwarning("Profil", "Ein Profil mit diesem Namen existiert bereits.")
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
        name = (simpledialog.askstring("Neues Profil", "Name des Profils:", parent=self) or "").strip()
        if not name:
            return
        self.cfg["profiles"].setdefault(name, [])
        self.switch_profile(name)
    def delete_profile(self, name):
        if len(self.cfg["profiles"]) == 1:
            messagebox.showinfo("Profil", "Das letzte Profil kann nicht gelöscht werden.")
            return
        if not messagebox.askyesno("Profil löschen", f"Profil „{name}“ löschen? Die Mods bleiben."):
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
        if name == "Mods" and game and any(Path(game).glob("F1_2021*.exe")):
            self.import_downloads(Path(game))
        for page in self.pages.values():
            page.pack_forget()
        self.pages[name].pack(fill="both", expand=True)
        for key, item in self.nav_buttons.items():
            item.config(bg=HOVER if key == name else BAR)
    def refresh(self):
        for child in self.rows.winfo_children():
            child.destroy()
        installed = {p.name for p in MODS.iterdir() if p.is_dir()}
        self.cfg["enabled"] = [m for m in self.cfg["enabled"] if m in installed]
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
        if not installed:
            tk.Label(self.rows, text="Noch keine Mods installiert.\nNutze den Mod Browser oder „+ Mod aus Datei“.",
                     bg=BG, fg=MUTED, justify="center").pack(pady=40)
        elif not filtered:
            tk.Label(self.rows, text="Keine passenden Mods in dieser Ansicht.", bg=BG, fg=MUTED).pack(pady=30)
        elif self.active_category == "ALL" and self.cfg["categories"] and not query and self.status_filter == "ALL":
            sections = [(cat, [item for item in filtered if mod_cats.get(item[0]) == cat])
                    for cat in self.cfg["categories"]]
            uncategorized = [item for item in filtered if item[0] not in mod_cats]
            if uncategorized:
                sections.append(("Ohne Kategorie", uncategorized))
            for sec_name, items in sections:
                if not items:
                    continue
                collapsed = sec_name in self.collapsed_categories
                sec_head = tk.Frame(self.rows, bg=BAR, padx=10, pady=5, cursor="hand2")
                sec_head.pack(fill="x", pady=(6, 4))
                arrow = "▸" if collapsed else "▾"
                lbl = tk.Label(sec_head, text=f"{arrow}  {sec_name} ({len(items)})",
                        bg=BAR, fg=MUTED, font=(FONT, 9, "bold"), anchor="w")
                lbl.pack(side="left", fill="x", expand=True)
                for w in (sec_head, lbl):
                    w.bind("<Button-1>", lambda e, s=sec_name: self.toggle_category_collapse(s))
                if not collapsed:
                    for name, on in items:
                        rank = enabled_list.index(name) + 1 if on else None
                        self.mod_row(name, on, rank, len(enabled_list), name in problem_mods)
        else:
            for name, on in filtered:
                rank = enabled_list.index(name) + 1 if on else None
                self.mod_row(name, on, rank, len(enabled_list), name in problem_mods)
        self.draw_profiles()
        self.draw_panel()
        self.status.config(text=f"F1 2021 · {self.cfg['game'] or 'kein Spielordner gewählt'}")
    def mod_row(self, name, on, rank, total_enabled, has_problem=False):
        is_selected = (self.selected == name)
        row_bg = HOVER if is_selected else CARD
        row = tk.Frame(self.rows, bg=row_bg, padx=12, pady=9)
        row.pack(fill="x", pady=(0, 4))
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
            warn_tag = tk.Label(row, text="⚠ Konflikt", bg="#3b3526", fg="#f0b429",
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
                messagebox.showwarning("Nicht installiert", "\n".join(errors))
        self.refresh()
    def uninstall(self, mod):
        if not messagebox.askyesno("Deinstallieren", f"„{mod}“ wirklich löschen?\n"
                                   "Auch das heruntergeladene Archiv im Ordner mods wird gelöscht."):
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
            messagebox.showerror("Deinstallieren fehlgeschlagen", str(e))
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
                winner = "überschreibt diesen Mod" if idx > my_idx else "wird von diesem Mod überschrieben"
                if my_idx == -1:
                    winner = "würde überschrieben werden"
                conflicts.append((other, len(overlap), winner))
        return conflicts
    def select(self, mod):
        self.selected = mod
        self.refresh()
    def draw_panel(self):
        for child in self.panel.winfo_children():
            child.destroy()
        mod = self.selected
        text = {"bg": CARD, "fg": TEXT, "anchor": "w", "justify": "left", "wraplength": 280}
        if not mod or not (MODS / mod).is_dir():
            tk.Label(self.panel, text="Klicke auf einen Mod, um Details, Kategorie, Konflikte und Optionen zu sehen.",
                     **{**text, "fg": MUTED}).pack(fill="x")
            return
        tk.Label(self.panel, text=mod, font=(FONT, 13, "bold"), **text).pack(fill="x", pady=(0, 6))
        files = self.mod_target_files(mod)
        tk.Label(self.panel, text=f"{len(files)} Zieldatei(en)", font=(FONT, 9),
                 **{**text, "fg": MUTED}).pack(fill="x", pady=(0, 8))
        # Kategorie-Auswahl für den ausgewählten Mod
        cat_box = tk.Frame(self.panel, bg=CARD)
        cat_box.pack(fill="x", pady=(0, 10))
        tk.Label(cat_box, text="Kategorie", bg=CARD, fg=MUTED, font=(FONT, 9)).pack(anchor="w")
        cat_row = tk.Frame(cat_box, bg=CARD)
        cat_row.pack(fill="x", pady=(2, 0))
        current_cat = self.cfg.get("mod_categories", {}).get(mod) or "Keine Kategorie"
        cat_var = tk.StringVar(value=current_cat)
        cat_choices = ["Keine Kategorie"] + list(self.cfg["categories"])
        cat_combo = ttk.Combobox(cat_row, textvariable=cat_var, state="readonly", values=cat_choices)
        cat_combo.pack(side="left", fill="x", expand=True)
        cat_combo.bind("<<ComboboxSelected>>", lambda e, m=mod, v=cat_var: self.set_mod_category(m, v.get()))
        def quick_add_cat(m=mod):
            name = (simpledialog.askstring("Neue Kategorie", "Name der Kategorie:", parent=self) or "").strip()
            if name and name not in ("ALL", "NONE"):
                self.set_mod_category(m, name)
        add_c = self.button(cat_row, "+", quick_add_cat)
        add_c.config(bg=HOVER, padx=8, pady=2)
        add_c.pack(side="right", padx=(6, 0))
        conflicts = self.find_conflicts(mod)
        if conflicts:
            warn_box = tk.Frame(self.panel, bg="#2c221e", padx=8, pady=6)
            warn_box.pack(fill="x", pady=(0, 10))
            tk.Label(warn_box, text="⚠ Datei-Überschneidungen:", bg="#2c221e", fg="#f39c12",
                     font=(FONT, 9, "bold"), anchor="w").pack(fill="x")
            for other, count, info in conflicts:
                tk.Label(warn_box, text=f"• {other} ({count}× – {info})", bg="#2c221e", fg=TEXT,
                         font=(FONT, 8), anchor="w", wraplength=260, justify="left").pack(fill="x")
        btn_bar = tk.Frame(self.panel, bg=CARD)
        btn_bar.pack(side="bottom", fill="x", pady=(8, 0))
        tk.Button(btn_bar, text="🗑  Deinstallieren", command=lambda: self.uninstall(mod),
                  bg="#c0392b", fg="white", activebackground="#a93226", activeforeground="white",
                  relief="flat", bd=0, font=(FONT, 10, "bold"), pady=6, cursor="hand2"
                  ).pack(side="left", fill="x", expand=True)
        self.button(btn_bar, "📂", lambda: open_folder(MODS / mod)).pack(side="right", padx=(6, 0))
        values = self.values_of(mod)
        if not values:
            tk.Label(self.panel, text="Dieser Mod hat keine eigenen Einstellungen.",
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
        tk.Label(self.panel, text="Änderungen gelten beim nächsten Start.", font=(FONT, 9),
                 **{**text, "fg": MUTED}).pack(side="bottom", fill="x")
    # --- Browser & Downloads ---
    def open_browser(self, url=MOD_URL):
        if importlib.util.find_spec("webview") is None:
            messagebox.showinfo("pywebview fehlt",
                                "Installiere es mit:\npython -m pip install pywebview\n\n"
                                "Die Seite öffnet sich jetzt im normalen Browser.")
            webbrowser.open(url)
        elif self.browser is None or self.browser.poll() is not None:
            cmd = [sys.executable, "--browser", url] if getattr(sys, "frozen", False) else [sys.executable, __file__, "--browser", url]
            self.browser = subprocess.Popen(cmd)
        elif url == LOGIN_URL:
            messagebox.showinfo("Mod Browser offen", "Schließe zuerst das Mod-Browser-Fenster.")
    def close(self):
        if any(d["state"] == "Lädt" for _, d in self.read_downloads()) and not messagebox.askyesno(
                "Download läuft", "Beim Schließen wird er abgebrochen. Trotzdem?"):
            return
        if self.browser and self.browser.poll() is None:
            self.browser.terminate()
        self.destroy()
    def build_downloads(self, frame):
        head = self.header(frame, "Downloads")
        self.button(head, "Fertige aus Liste entfernen", self.clear_downloads).pack(side="right")
        self.button(head, "📂 Download-Ordner", lambda: open_folder(TARGET)).pack(side="right", padx=(0, 6))
        columns = [("name", "Datei", 220), ("progress", "Fortschritt", 160),
                   ("speed", "Tempo", 100), ("state", "Status", 100)]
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
        for iid, d in rows.items():
            total = size_text(d["total"]) if d["total"] else "unbekannt"
            speed = f"{size_text(d['speed'])}/s" if d["state"] == "Lädt" else ""
            values = (d["name"], f"{size_text(d['done'])} von {total}", speed, d["state"])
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
    def build_options(self, frame):
        self.header(frame, "Optionen")
        card = tk.Frame(frame, bg=CARD, padx=20, pady=16)
        card.pack(fill="x", pady=(0, 12))
        label = {"bg": CARD, "fg": TEXT, "font": (FONT, 10)}
        tk.Label(card, text="Fenstergröße", **label).grid(row=0, column=0, sticky="w", pady=6)
        self.size_var = tk.StringVar(value=self.cfg["size"])
        ttk.Combobox(card, textvariable=self.size_var, state="readonly", values=SIZES
                     ).grid(row=0, column=1, sticky="w", padx=12)
        self.color_var = tk.StringVar(value=self.cfg["color"])
        tk.Label(card, text="Akzentfarbe", **label).grid(row=1, column=0, sticky="w", pady=6)
        pick = self.button(card, "Farbe wählen", self.pick_color)
        pick.config(bg=HOVER)
        pick.grid(row=1, column=1, sticky="w", padx=12)
        default = self.button(card, "Standard", lambda: self.color_var.set(""))
        default.config(bg=HOVER)
        default.grid(row=1, column=2, padx=4)
        self.preview = tk.Label(card, width=6)
        self.preview.grid(row=1, column=3, padx=8)
        self.color_var.trace_add("write", lambda *_: self.preview.config(bg=self.color_var.get() or ACCENT))
        self.preview.config(bg=self.color_var.get() or ACCENT)
        self.top_var = tk.BooleanVar(value=self.cfg["topmost"])
        tk.Checkbutton(card, text="Fenster immer im Vordergrund", variable=self.top_var,
                       selectcolor=BG, activebackground=CARD, activeforeground=TEXT, **label
                       ).grid(row=2, column=0, columnspan=3, sticky="w", pady=6)
        # GitHub-Updater Bereich
        up_card = tk.Frame(frame, bg=CARD, padx=20, pady=16)
        up_card.pack(fill="x")
        up_card.columnconfigure(1, weight=1)
        tk.Label(up_card, text="Online-Updater (GitHub)", bg=CARD, fg=TEXT,
                 font=(FONT, 12, "bold")).grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 8))
        tk.Label(up_card, text="GitHub-Datei-URL", **label).grid(row=1, column=0, sticky="w", pady=6)
        self.url_var = tk.StringVar(value=self.cfg.get("update_url", ""))
        url_entry = tk.Entry(up_card, textvariable=self.url_var, bg=BG, fg=TEXT,
                             insertbackground=TEXT, relief="flat", bd=6, font=(FONT, 9))
        url_entry.grid(row=1, column=1, columnspan=2, sticky="ew", padx=(12, 0), pady=6)
        self.auto_up_var = tk.BooleanVar(value=self.cfg.get("auto_update_check", True))
        tk.Checkbutton(up_card, text="Beim Start automatisch auf GitHub nach Updates suchen",
                       variable=self.auto_up_var, selectcolor=BG, activebackground=CARD,
                       activeforeground=TEXT, **label
                       ).grid(row=2, column=0, columnspan=3, sticky="w", pady=(2, 8))
        btn_row = tk.Frame(up_card, bg=CARD)
        btn_row.grid(row=3, column=0, columnspan=3, sticky="w", pady=(4, 0))
        self.button(btn_row, "Übernehmen & Speichern", self.save_options, accent=True).pack(side="left")
        check_btn = self.button(btn_row, "Jetzt auf GitHub prüfen", lambda: self.check_remote_update(silent=False))
        check_btn.config(bg=HOVER)
        check_btn.pack(side="left", padx=(10, 12))
        self.update_status_lbl = tk.Label(btn_row, text="", bg=CARD, fg=MUTED, font=(FONT, 9))
        self.update_status_lbl.pack(side="left")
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
        color = colorchooser.askcolor(self.color_var.get() or ACCENT, title="Akzentfarbe")
        if color[1]:
            self.color_var.set(color[1])
    def apply_options(self):
        self.geometry(self.cfg["size"])
        self.attributes("-topmost", self.cfg["topmost"])
        color = self.cfg["color"] or ACCENT
        red, green, blue = (v / 257 for v in self.winfo_rgb(color))
        fg = "black" if 0.299 * red + 0.587 * green + 0.114 * blue > 140 else "white"
        for widget in self.accent_widgets:
            widget.config(bg=color, fg=fg, activebackground=color, activeforeground=fg)
        self.refresh()
        self.style.configure("Treeview", background=CARD, fieldbackground=CARD, foreground=TEXT,
                             rowheight=32, borderwidth=0, font=(FONT, 10))
        self.style.configure("Treeview.Heading", background=HOVER, foreground=MUTED,
                             relief="flat", font=(FONT, 9, "bold"))
        self.style.map("Treeview", background=[("selected", color)], foreground=[("selected", fg)])
        self.style.map("Treeview.Heading", background=[("active", HOVER)])
        self.style.map("TCombobox", fieldbackground=[("readonly", "white")],
                       foreground=[("readonly", "black")])
    # --- Spielordner, Installation & Start ---
    def game_dir(self):
        game = Path(self.cfg["game"])
        if not self.cfg["game"] or not any(game.glob("F1_2021*.exe")):
            messagebox.showerror("Spielordner", "Wähle zuerst den Ordner, in dem die F1_2021-exe liegt.")
            return None
        return game
    def open_game_folder(self):
        game = self.game_dir()
        if game:
            open_folder(game)
    def choose_game(self):
        folder = filedialog.askdirectory(title="F1-2021-Spielordner")
        if not folder or not self.restore():
            return
        self.cfg["game"] = folder
        save(CONFIG, self.cfg)
        self.refresh()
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
                    raise ValueError("Für .7z/.rar muss 7-Zip installiert sein.")
                if subprocess.run([tool, "x", "-y", "-p-", f"-o{tmp}", str(archive)],
                                  capture_output=True).returncode != 0:
                    raise ValueError("Entpacken fehlgeschlagen (defekt oder mit Passwort).")
            folders = [Path(tmp)] + sorted((x for x in Path(tmp).rglob("*") if x.is_dir()),
                                           key=lambda x: len(x.parts))
            root = next((f for f in folders if (f / "mod.json").is_file()), None) or next((f for f in folders
                         if any((game / child.name).exists() for child in f.iterdir())), None)
            if root is None:
                raise ValueError("Aufbau passt nicht zum Spielordner. Lies die Anleitung des Mods.")
            shutil.copytree(root, dest)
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
            filetypes=[("Mod-Archiv", "*.zip *.7z *.rar")],
            initialdir=TARGET if TARGET.is_dir() else None)
        if not file:
            return
        try:
            if (MODS / Path(file).stem).exists():
                raise ValueError("Schon installiert. Erst entfernen.")
            self.unpack(Path(file), game)
        except (OSError, ValueError, zipfile.BadZipFile, RuntimeError, NotImplementedError) as e:
            messagebox.showerror("Installation fehlgeschlagen", str(e))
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
            messagebox.showerror("Wiederherstellen fehlgeschlagen", f"Läuft das Spiel noch?\n{e}")
            return False
        return True
    def apply(self, game):
        """Wendet aktive Mods in der eingestellten Ladereihenfolge (#1 -> #N) an."""
        changed = {}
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
        webbrowser.open(f"steam://rungameid/{STEAM_ID}")
    def play(self):
        game = self.game_dir()
        if not game:
            return
        errors = self.import_downloads(game)
        if errors and not messagebox.askyesno(
                "Nicht installiert", "\n".join(errors) + "\n\nTrotzdem starten?"):
            return
        if not self.restore():
            return
        try:
            self.apply(game)
        except OSError as e:
            messagebox.showerror("Mods nicht angewendet", str(e))
            self.restore()
            return
        webbrowser.open(f"steam://rungameid/{STEAM_ID}")
def run():
    if "--browser" in sys.argv:
        browser_window(sys.argv[-1] if sys.argv[-1].startswith("https://") else MOD_URL)
    else:
        Launcher().mainloop()
if __name__ == "__main__":
    run()
