#!/usr/bin/env python3
"""Builds, applies and removes the tinted icon theme.

  python3 cutefish_tint_theme.py apply      # use the saved settings
  python3 cutefish_tint_theme.py restore    # put everything back

No root. It writes only inside ~/.local/share, and changes the theme over D-Bus.
"""
import base64
import fcntl
import io
import json
import math
import os
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager
from glob import glob

import cutefish_tint_engine as engine

HOME = engine.HOME
ICONS = HOME + "/.local/share/icons"
APPS = HOME + "/.local/share/applications"
STORE = HOME + "/.local/share/cutefish-tint"
PREFIX = "CutefishTint-"
MARKER = ".cutefish-tint"
TAG = "X-CutefishTint=true"
SIZES = (32, 64, 128, 256)
DOCK_LARGEST = 71  # the Dock draws icons up to here, the launcher larger ones
SMALL = 24  # the file manager recolours small drawings: keep the originals
DEFAULTS = {"style": "tinted", "mode": "auto", "light_style": "colour", "color": "wallpaper",
            "strength": 1.0, "padding": engine.DEFAULT_PADDING, "radius": engine.DEFAULT_RADIUS,
            "shine": engine.DEFAULT_SHINE, "glint": "on", "depth": "on"}
CHOICES = {"style": ("tinted", "plain"), "mode": ("auto", "light", "dark"),
           "light_style": ("colour", "pale"), "glint": ("on", "off"),
           "depth": ("on", "off")}
RANGES = {"strength": (0, 1), "padding": (0, 0.2), "radius": (0, 0.5), "shine": (0, 1)}
FOLDERS = ["folder", "folder-documents", "folder-download", "folder-music", "folder-picture",
           "folder-pictures", "folder-images", "folder-video", "folder-videos", "folder-home",
           "user-home", "folder-desktop", "user-desktop", "folder-templates", "folder-public",
           "folder-publicshare", "folder-open", "inode-directory", "user-trash",
           "user-trash-empty", "user-trash-full"]


# ------------------------------------------------------------ settings

def clean_settings(raw):
    settings = dict(DEFAULTS)
    for key, value in (raw or {}).items():
        if key in CHOICES and value in CHOICES[key]:
            settings[key] = value
        elif key in RANGES:
            try:
                low, high = RANGES[key]
                number = float(value)
                if math.isfinite(number):
                    settings[key] = min(max(number, low), high)
            except (TypeError, ValueError):
                pass
        elif key == "color" and value != "wallpaper":
            try:
                engine.parse_colour(value)
                settings[key] = "#" + str(value).lstrip("#")
            except ValueError:
                pass
    return settings


def read_json(path):
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return {}


def write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".new", "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=1)
    os.replace(path + ".new", path)


def load_settings():
    return clean_settings(read_json(STORE + "/settings.json"))


def save_settings(settings):
    write_json(STORE + "/settings.json", clean_settings(settings))


def edge_shine(settings):
    return settings["shine"] if settings["glint"] == "on" else 0


def scheme_mode(settings, dark):
    """The engine mode for a dark or a light desktop."""
    if settings["style"] == "plain":
        return "plain-dark"
    return "tinted-dark" if dark else "tinted-light-" + settings["light_style"]


def current_mode(settings):
    dark = settings["mode"] == "dark" or (settings["mode"] == "auto"
                                          and bool(engine.appearance("isDarkMode", True)))
    return scheme_mode(settings, dark)


# ------------------------------------------------------------ per app

APP_CHOICES = {"style": ("default", "plain", "tinted"), "depth": ("on", "off")}


def load_apps():
    """{icon name: its own settings}; anything missing follows the rest."""
    return read_json(STORE + "/apps.json")


def save_app(key, raw):
    own = {k: raw[k] for k, allowed in APP_CHOICES.items() if raw.get(k) in allowed}
    if raw.get("color"):
        colour = clean_settings({"color": raw["color"]})["color"]
        if colour != "wallpaper" or raw["color"] == "wallpaper":
            own["color"] = colour
    apps = load_apps()
    apps[key] = own  # listed in the app, even while it follows everything
    write_json(STORE + "/apps.json", apps)
    return own


def forget_app(key):
    apps = load_apps()
    apps.pop(key, None)
    write_json(STORE + "/apps.json", apps)


def app_key(ident, icon):
    return "cutefish-tint-abs-" + ident if icon.startswith("/") else icon


def tint_for(settings):
    colour = (engine.wallpaper_tint()[0] if settings["color"] == "wallpaper"
              else engine.parse_colour(settings["color"]))
    return engine.shades(colour, settings["strength"])


# ------------------------------------------------------------ the system

def current_theme():
    name = engine.appearance("iconTheme")
    if not name:
        raise RuntimeError("Cannot reach Cutefish's appearance service. Run this inside Cutefish.")
    return name


def set_theme(name):
    command = ["busctl", "--user", "--auto-start=no", "call", "org.cutefish.Services",
               "/org/cutefish/Services/Appearance", "org.cutefish.Services.Appearance",
               "setIconTheme", "s", name]
    done = subprocess.run(command, capture_output=True, text=True, timeout=10)
    if done.returncode != 0:
        raise RuntimeError("Could not set the icon theme: " + done.stderr.strip())


def source_theme():
    """The theme the icons are made from: yours, never one of ours."""
    current = current_theme()
    if not current.startswith(PREFIX):
        return current
    original = read_json(STORE + "/state.json").get("original")
    if not original:
        index = engine.read_ini("%s/%s/index.theme" % (ICONS, current))
        original = index.get("Icon Theme", {}).get("Inherits")
    return original or "Cutefish"


def backup_of(path):
    """Where the untouched copy of one of your own launchers is kept."""
    return STORE + "/originals/" + os.path.relpath(path, APPS)


def restore_launchers(keep_these=()):
    """Put your own launchers back, except the paths in keep_these."""
    for directory, _, names in os.walk(STORE + "/originals"):
        for name in names:
            if name.endswith(".link"):
                continue  # handled with the backup it belongs to
            backup = os.path.join(directory, name)
            target = APPS + "/" + os.path.relpath(backup, STORE + "/originals")
            if target in keep_these:
                continue
            link = backup + ".link"
            if not ours(target):  # rewritten or removed since: leave that alone
                os.remove(backup)
            elif os.path.isfile(link):  # it was a symlink: make it one again
                with open(link, encoding="utf-8") as handle:
                    pointed = handle.read()
                os.remove(target)
                os.symlink(pointed, target)
                os.remove(backup)
            else:
                shutil.move(backup, target)
            if os.path.isfile(link):
                os.remove(link)


def installed_apps():
    """(desktop id, path, entry) for every app a launcher would show."""
    seen = set()
    for data in engine.DATA:
        root = data + "/applications"
        files = []
        for directory, _, names in os.walk(root):
            files += [os.path.join(directory, n) for n in names if n.endswith(".desktop")]
        for path in sorted(files):
            ident = os.path.relpath(path, root)[:-8].replace("/", "-")
            if ident in seen:
                continue
            entry = engine.read_ini(path).get("Desktop Entry")
            if entry and entry.get("X-CutefishTint"):
                # One of your launchers that we edited: read its untouched copy.
                # A plain override has none: use the entry underneath.
                entry = (engine.read_ini(backup_of(path)).get("Desktop Entry")
                         if path.startswith(APPS + "/") else None)
            if not entry:
                continue
            seen.add(ident)
            if (entry.get("Type") == "Application" and entry.get("Icon")
                    and entry.get("NoDisplay") != "true" and entry.get("Hidden") != "true"):
                yield ident, path, entry


class Theme:
    """An installed theme's folders and the files in them."""

    def __init__(self, name):
        self.name = name
        self.roots = [b + "/" + name for b in engine.ICON_BASES if os.path.isdir(b + "/" + name)]
        index = next((r + "/index.theme" for r in self.roots
                      if os.path.isfile(r + "/index.theme")), None)
        groups = engine.read_ini(index) if index else {}
        main = groups.get("Icon Theme", {})
        listed = main.get("Directories", "") + "," + main.get("ScaledDirectories", "")
        self.sections = {d.strip(): groups.get(d.strip(), {}) for d in listed.split(",") if d.strip()}
        self.files = {}  # icon name -> {folder: path}
        for root in self.roots:
            for directory in self.sections:
                try:
                    names = os.listdir(root + "/" + directory)
                except OSError:
                    continue
                for file in names:
                    stem, extension = os.path.splitext(file)
                    if extension in (".png", ".svg"):
                        self.files.setdefault(stem, {}).setdefault(
                            directory, "%s/%s/%s" % (root, directory, file))

    def context(self, directory):
        return self.sections.get(directory, {}).get("Context", "")

    def is_small(self, directory):
        size = int(self.sections[directory].get("Size") or 0)
        return "scalable" not in directory and size <= SMALL


def dated_template(path):
    """Cutefish's date slots for a calendar drawing, if it has them."""
    real = os.path.realpath(path)
    folder = os.path.dirname(real)
    template = "%s@dated/%s" % (folder, os.path.basename(real))
    return template if os.path.isfile(template) else None


# ------------------------------------------------------------ calendar

def tile_path(padding, radius):
    """The tile's outline in a 64-unit drawing."""
    low, high = 64 * padding, 64 * (1 - padding)
    corner = max((high - low) * radius, 0.01)
    points = []
    for quarter, (cx, cy) in enumerate([(high - corner, high - corner), (low + corner, high - corner),
                                        (low + corner, low + corner), (high - corner, low + corner)]):
        for step in range(25):
            angle = math.pi / 2 * (quarter + step / 24)
            x, y = math.cos(angle), math.sin(angle)
            points.append((cx + corner * math.copysign(abs(x) ** (2 / 3), x),
                           cy + corner * math.copysign(abs(y) ** (2 / 3), y)))
    return "M" + "L".join("%.3f %.3f" % p for p in points) + "Z"


def hex_colour(rgb):
    return "#%02x%02x%02x" % tuple(int(round(float(c) * 255)) for c in rgb)


def edge_light(padding, radius, shine, soft=False):
    """The tile's glint as vector SVG in a 64-unit drawing, sharp at any size."""
    if shine <= 0:
        return ""
    width, light = 0.9, min(shine * 1.1, 1.0)
    stops = "".join('<stop offset="%s" stop-color="#ffffff" stop-opacity="%.3f"/>' % (at, light * part)
                    for at, part in ((0, 1.0), (0.5, 0.12), (1, 0.82)))
    rim = ('<defs><linearGradient id="rim" x1="0" y1="0" x2="1" y2="1">%s</linearGradient></defs>'
           '<path d="%s" fill="none" stroke="url(#rim)" stroke-width="%s"/>'
           % (stops, tile_path(padding + width / 128, radius), width))
    if soft:  # the glow the large app icons have, fading inwards without a step
        outline = tile_path(padding, radius)
        rim += '<clipPath id="inside"><path d="%s"/></clipPath><g clip-path="url(#inside)">' % outline
        for step in range(12):  # faint strokes, each a little wider than the last
            rim += ('<path d="%s" fill="none" stroke="url(#rim)" stroke-width="%.2f" stroke-opacity="0.028"/>'
                    % (outline, 1.6 + step * 0.3))
        rim += "</g>"
    return rim


def calendar_svgs(mode, tint, padding, radius, shine=engine.DEFAULT_SHINE, soft=False):
    """(plain drawing, drawing with date slots) as vector SVG."""
    top, bottom = engine.tile_colours(mode, tint)
    weekday, day = {"tinted-dark": (tint["bright"], tint["soft"]),
                    "tinted-light-colour": (tint["soft"], tint["spec"]),
                    "tinted-light-pale": (tint["mid"], tint["deep"]),
                    "plain-dark": ((0.95, 0.26, 0.21), (0.95, 0.95, 0.95))}[mode]
    tile = ('<defs><linearGradient id="g" x1="0" y1="0" x2="0" y2="1">'
            '<stop offset="0" stop-color="%s"/><stop offset="1" stop-color="%s"/>'
            '</linearGradient></defs><path d="%s" fill="url(#g)"/>'
            % (hex_colour(top), hex_colour(bottom), tile_path(padding, radius)))
    tile += edge_light(padding, radius, shine, soft)
    scale = (64 - 128 * padding) / 56
    slots = ""
    for ident, x, y, width, height, colour in (("weekday", 12, 14, 40, 8, weekday),
                                               ("day", 10, 31, 44, 19, day),
                                               ("day-alone", 8, 19, 48, 26, day)):
        slots += '<rect id="%s" x="%.3f" y="%.3f" width="%.3f" height="%.3f" fill="%s"/>' % (
            ident, 64 * padding + (x - 4) * scale, 64 * padding + (y - 4) * scale,
            width * scale, height * scale, hex_colour(colour))
    frame = '<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64" viewBox="0 0 64 64">%s</svg>'
    return frame % tile, frame % (tile + slots)


# ------------------------------------------------------------ building

class Builder:
    def __init__(self, directory):
        self.directory = directory
        self.sections = {}

    def folder(self, name, section):
        self.sections.setdefault(name, section)
        os.makedirs(self.directory + "/" + name, exist_ok=True)
        return self.directory + "/" + name

    def link(self, name, section, source):
        target = self.folder(name, section) + "/" + os.path.basename(source)
        if not os.path.lexists(target):
            os.symlink(source, target)

    def pictures(self, name, context, image):
        picture = engine.to_picture(image)
        low = SMALL + 1
        for size in SIZES:
            self.save("r/%s-%d" % (context.lower(), size), name, picture, context,
                      size, low, 1024 if size == SIZES[-1] else size)
            low = size + 1

    def app(self, name, dock, launcher, rim):
        """An app icon in two finishes, picked by the size Cutefish asks for.

        `dock` comes without a glint: `rim` is drawn over it as vector SVG.
        """
        dock, launcher = engine.to_picture(dock), engine.to_picture(launcher)
        big = DOCK_LARGEST + 1
        for folder, picture, size, low, high, scale in (
                ("r/dock-32", dock, 32, 1, 32, 1),  # list sizes too
                ("r/dock-64", dock, 64, 33, DOCK_LARGEST, 1),
                ("r/launcher-128", launcher, 128, big, 128, 1),
                ("r/launcher-256", launcher, 256, 129, 1024, 1),
                ("r/dock-64@2", dock, 64, SMALL + 1, DOCK_LARGEST, 2),
                ("r/launcher-128@2", launcher, 128, big, 512, 2)):
            vector = rim if picture is dock else None
            self.save(folder, name, picture, "Applications", size, low, high, scale, vector)

    def save(self, folder, name, picture, context, size, low, high, scale=1, rim=None):
        section = {"Size": size, "Type": "Scalable", "MinSize": low, "MaxSize": high,
                   "Context": context}
        if scale > 1:
            section["Scale"] = scale
        pixels = size * scale
        picture = picture.resize((pixels, pixels), engine.Image.LANCZOS)
        path = "%s/%s" % (self.folder(folder, section), name)
        if rim is None:
            picture.save(path + ".png")
            return
        data = io.BytesIO()
        picture.save(data, "PNG")
        with open(path + ".svg", "w", encoding="utf-8") as handle:
            handle.write('<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
                         'width="%d" height="%d" viewBox="0 0 64 64"><image width="64" height="64" '
                         'xlink:href="data:image/png;base64,%s"/>%s</svg>'
                         % (size, size, base64.b64encode(data.getvalue()).decode(), rim))

    def calendar(self, name, dock, launcher):
        for folder, drawings, low, high, scale in (
                ("r/dated", dock, SMALL + 1, DOCK_LARGEST, 1),
                ("r/dated-large", launcher, DOCK_LARGEST + 1, 1024, 1),
                ("r/dated@2", dock, SMALL + 1, DOCK_LARGEST, 2),
                ("r/dated-large@2", launcher, DOCK_LARGEST + 1, 512, 2)):
            section = {"Size": high, "Type": "Scalable", "MinSize": low, "MaxSize": high,
                       "Context": "Applications"}
            if scale > 1:
                section["Scale"] = scale
            made = self.folder(folder, section)
            os.makedirs(made + "@dated", exist_ok=True)
            for path, text in zip((made, made + "@dated"), drawings):
                with open("%s/%s.svg" % (path, name), "w", encoding="utf-8") as handle:
                    handle.write(text)

    def finish(self, inherits):
        with open(self.directory + "/index.theme", "w", encoding="utf-8") as handle:
            handle.write("[Icon Theme]\nName=%s\nComment=Tinted icons\nInherits=%s\nDirectories=%s\n"
                         % (os.path.basename(self.directory), inherits, ",".join(self.sections)))
            for name, section in self.sections.items():
                handle.write("\n[%s]\n" % name)
                handle.writelines("%s=%s\n" % item for item in section.items())


# Programs that run many apps: their name says nothing about which one.
GENERIC = {"sh", "bash", "env", "flatpak", "snap", "python", "python3", "java", "electron",
           "wine", "node", "gjs", "perl", "sudo", "pkexec"}


def alias_names(ident, entry):
    """Other names the Dock or System Monitor may ask an app's icon by."""
    names = [ident, entry.get("StartupWMClass", "")]
    command = entry.get("Exec", "").split()
    if command:
        program = os.path.basename(command[0].strip('"'))
        if program not in GENERIC and not program.lower().endswith(".appimage"):
            names.append(program)
    if "TerminalEmulator" in entry.get("Categories", "").split(";"):
        names.append("utilities-terminal")
    return {n.lower() for n in names if n and "/" not in n}


def add_aliases(builder, overrides):
    """Link each tinted app icon under its other names too."""
    made = {}  # icon name -> the files drawn for it
    for folder in builder.sections:
        directory = builder.directory + "/" + folder
        for file in os.listdir(directory):
            made.setdefault(os.path.splitext(file)[0], []).append((directory, file))
    for ident, _, entry in installed_apps():
        icon = overrides[ident][1] if ident in overrides else entry["Icon"]
        for alias in alias_names(ident, entry):
            if alias in made or icon not in made:
                continue
            for directory, file in made[icon]:
                link = directory + "/" + alias + os.path.splitext(file)[1]
                os.symlink(file, link)
                dated = directory + "@dated/"
                if os.path.isfile(dated + file):
                    os.symlink(file, dated + os.path.basename(link))
            made[alias] = made[icon]


def override_text(path, icon):
    """A copy of a desktop entry with another icon."""
    lines, inside = [], False
    with open(path, encoding="utf-8", errors="replace") as handle:
        for line in handle.read().splitlines():
            if line.startswith("["):
                inside = line.strip() == "[Desktop Entry]"
                lines.append(line)
                if inside:
                    lines += ["Icon=" + icon, TAG]
                continue
            if not (inside and line.split("=")[0].split("[")[0].strip() == "Icon"):
                lines.append(line)
    return "\n".join(lines) + "\n"


def build(directory, settings, original):
    """Fill `directory` with the theme. Returns (report, desktop overrides)."""
    mode = current_mode(settings)
    colour = (engine.wallpaper_tint()[0] if settings["color"] == "wallpaper"
              else engine.parse_colour(settings["color"]))
    tint = engine.shades(colour, settings["strength"])
    padding, radius, shine = settings["padding"], settings["radius"], edge_shine(settings)
    layered = settings["depth"] == "on"
    chain = engine.theme_chain(original)
    source = Theme(original)
    builder = Builder(directory)
    report = {"mode": mode, "apps": 0, "folders": 0, "whole": [], "skipped": []}
    overrides, wanted, folders = {}, {}, set(FOLDERS)

    for ident, path, entry in installed_apps():
        icon = entry["Icon"]
        if icon.startswith("/"):
            name = "cutefish-tint-abs-" + ident
            overrides[ident] = (path, name)
            wanted[name] = (icon, ident)
        elif icon.endswith("-symbolic"):
            continue
        elif icon.startswith(("folder", "user-trash")) or icon in FOLDERS:
            folders.add(icon)
        else:
            contexts = {source.context(d) for d in source.files.get(icon, {})}
            if contexts and "Applications" not in contexts:
                report["skipped"].append(ident + " (uses a file-type or device icon)")
                continue
            wanted.setdefault(icon, (engine.find_icon(icon, chain), ident))
    folders.update(n for n, found in source.files.items()
                   if n.startswith(("folder-", "user-trash")) and not n.endswith("-symbolic")
                   and any(source.context(d) == "Places" for d in found))

    own, plain_tint = load_apps(), (mode, tint, layered)
    for name, (path, ident) in sorted(wanted.items()):
        mode, tint, layered = plain_tint
        try:
            conf = own.get(name, {})
            if conf.get("style") == "default":  # untouched, but inside this theme: no white plate
                if not path:
                    raise ValueError("no icon file")
                if dated_template(path):
                    drawings = []
                    for file in (path, dated_template(path)):
                        with open(file, encoding="utf-8") as handle:
                            drawings.append(handle.read())
                    builder.calendar(name, drawings, drawings)
                else:
                    builder.pictures(name, "Applications", engine.load_icon(path))
                    keep(builder, source, name)
                report["apps"] += 1
                continue
            if conf:
                mine = dict(settings, **conf)
                mode, tint, layered = current_mode(mine), tint_for(mine), mine["depth"] == "on"
            if not path:
                raise ValueError("no icon file")
            if dated_template(path):
                builder.calendar(name, calendar_svgs(mode, tint, padding, radius, shine),
                                 calendar_svgs(mode, tint, padding, radius, shine, soft=True))
            else:
                parts = engine.prepare(engine.load_icon(path))
                builder.app(name, engine.compose(parts, mode, tint, padding, radius, 0, layered=layered),
                            engine.compose(parts, mode, tint, padding, radius, shine, layered=layered),
                            edge_light(padding, radius, shine))
                if parts["method"] == "whole":
                    report["whole"].append(ident)
        except Exception as error:  # one broken icon must not stop the rest
            report["skipped"].append("%s (%s)" % (ident, error))
            overrides.pop(ident, None)
            continue
        report["apps"] += 1
        # No keep() here: a tinted app is tinted at list sizes too. Only the
        # untouched ("default") branch above keeps the small originals.

    mode, tint, layered = plain_tint
    for name in sorted(folders):
        trash = name.startswith("user-trash")  # drawn here, not taken from your theme
        path = engine.find_icon(name, chain)
        if (not path and not trash) or name.endswith("-symbolic"):
            continue
        try:
            if trash:
                image = engine.render_trash(name.endswith("-full"), mode, tint)
            else:
                image = engine.render_folder(engine.load_icon(path), mode, tint, layered)[0]
        except Exception as error:
            report["skipped"].append("%s (%s)" % (name, error))
            continue
        builder.pictures(name, "Places", image)
        keep(builder, source, name)
        report["folders"] += 1

    # Cutefish puts a white plate behind app icons from outside the active theme,
    # so link every other app icon of yours into the new theme, unchanged.
    for name, found in source.files.items():
        if name in wanted or name in folders or name.endswith("-symbolic"):
            continue
        for directory, path in found.items():
            if source.context(directory) == "Applications":
                builder.link("k/" + directory, source.sections[directory], path)
    add_aliases(builder, overrides)
    builder.finish(original)
    return report, overrides


def keep(builder, source, name):
    """Link the small drawings of an icon we replaced."""
    for directory, path in source.files.get(name, {}).items():
        if not source.is_small(directory):
            continue
        builder.link("k/" + directory, source.sections[directory], path)
        # Drawings fitted to one pixel size live in "<folder>@<n>px" beside it.
        folder, file = os.path.split(path)
        for fitted in glob(folder + "@*px/" + file):
            suffix = os.path.basename(os.path.dirname(fitted))[len(os.path.basename(folder)):]
            target = builder.directory + "/k/" + directory + suffix
            os.makedirs(target, exist_ok=True)
            if not os.path.lexists(target + "/" + file):
                os.symlink(fitted, target + "/" + file)


# ------------------------------------------------------------ apply, restore

@contextmanager
def lock():
    os.makedirs(STORE, exist_ok=True)
    with open(STORE + "/lock", "w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def ours(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            return TAG in handle.read()
    except OSError:
        return False


def remove_overrides(idents, keep_these=()):
    for ident in idents:
        path = "%s/%s.desktop" % (APPS, ident)
        backed_up = os.path.exists(backup_of(path))  # your launcher, not our copy
        if ident not in keep_these and ours(path) and not backed_up:
            os.remove(path)


def remove_themes(keep_name=None):
    for path in glob(ICONS + "/" + PREFIX + "*"):
        if os.path.basename(path) != keep_name and os.path.isfile(path + "/" + MARKER):
            shutil.rmtree(path)


def apply(settings=None):
    with lock():
        settings = clean_settings(settings) if settings is not None else load_settings()
        original = source_theme()
        previous = read_json(STORE + "/state.json").get("overrides", [])
        name = PREFIX + str(time.time_ns())  # a new name makes every program reload
        directory = ICONS + "/" + name
        os.makedirs(directory)
        open(directory + "/" + MARKER, "w").close()
        try:
            report, overrides = build(directory, settings, original)
            save_settings(settings)
            write_json(STORE + "/state.json", {"original": original,
                                               "overrides": sorted(set(previous) | set(overrides))})
            set_theme(name)
        except BaseException:
            shutil.rmtree(directory, ignore_errors=True)
            raise
        edited = set()
        for ident, (path, icon) in overrides.items():
            target = "%s/%s.desktop" % (APPS, ident)
            if path.startswith(APPS + "/"):  # your own launcher: back it up, edit it
                target, backup = path, backup_of(path)
                link = backup + ".link"
                if not ours(target):
                    os.makedirs(os.path.dirname(backup), exist_ok=True)
                    shutil.copy2(target, backup)
                    if os.path.islink(target):  # never write through your symlink
                        with open(link, "w", encoding="utf-8") as handle:
                            handle.write(os.readlink(target))
                        os.remove(target)
                        shutil.copy2(backup, target)
                    elif os.path.isfile(link):
                        os.remove(link)
                elif os.path.isfile(link):  # pick up changes to the linked file
                    with open(link, encoding="utf-8") as handle:
                        pointed = os.path.join(os.path.dirname(target), handle.read())
                    if os.path.isfile(pointed):
                        shutil.copy2(pointed, backup)
                edited.add(target)
                with open(target, "w", encoding="utf-8") as handle:
                    handle.write(override_text(backup, icon))
            elif not os.path.exists(target) or ours(target):
                os.makedirs(APPS, exist_ok=True)
                with open(target, "w", encoding="utf-8") as handle:
                    handle.write(override_text(path, icon))
        restore_launchers(keep_these=edited)
        remove_overrides(previous, keep_these=overrides)
        remove_themes(keep_name=name)
        return report


def restore():
    with lock():
        state = read_json(STORE + "/state.json")
        current = current_theme()
        if current.startswith(PREFIX) and os.path.isfile("%s/%s/%s" % (ICONS, current, MARKER)):
            set_theme(source_theme())
        restore_launchers()
        remove_overrides(state.get("overrides", []))
        remove_themes()
        if os.path.exists(STORE + "/state.json"):
            os.remove(STORE + "/state.json")
        return current_theme()


def main():
    try:
        if sys.argv[1:] == ["apply"]:
            print(json.dumps(apply(), indent=1))
        elif sys.argv[1:] == ["restore"]:
            print("Restored. Icon theme is " + restore())
        else:
            sys.exit(__doc__)
    except RuntimeError as error:
        sys.exit(str(error))


if __name__ == "__main__":
    main()
