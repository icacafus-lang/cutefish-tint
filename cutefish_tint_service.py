#!/usr/bin/env python3
"""The worker behind the Icon Tint app. The app starts it; you don't.

It reads one JSON request per line and answers with one JSON line, using the
same engine and theme builder as the command line tools.
"""
import glob
import io
import json
import os
import shutil
import signal
import sys
import time

import cutefish_tint_engine as engine
import cutefish_tint_launchpad as launchpad
import cutefish_tint_theme as theme

CACHE = (os.environ.get("XDG_RUNTIME_DIR") or engine.HOME + "/.cache") + "/cutefish-tint-preview"
# The preview shows the first three of these that you have.
FIRST = ["firefox-esr", "firefox", "discord", "vesktop", "cutefish-settings",
         "cutefish-terminal", "chromium", "brave-origin", "vlc", "com.obsproject.Studio"]
SHOWN_APPS = 3
ICONS = []  # [{"path", "folder"}]
SAMPLE = []  # the app drawn on the three style tiles
PARTS = {}  # separated artwork, by file
COUNT = [0]


def scan():
    """Pick the icons to preview from your own theme."""
    chain = engine.theme_chain(theme.source_theme())
    apps = {}
    for ident, _, entry in theme.installed_apps():
        if ident != "cutefish-tint" and not entry["Icon"].endswith("-symbolic"):
            apps[ident] = entry["Icon"]
    order = [i for i in FIRST if i in apps] + sorted(i for i in apps if i not in FIRST)
    found, seen = [], set()
    for ident in order:
        icon = apps[ident]
        path = engine.find_icon(icon, chain) if icon not in seen else None
        seen.add(icon)
        if path and not icon.startswith(("folder", "user-trash")) and len(found) < SHOWN_APPS:
            found.append({"path": path, "folder": False})
    for name in ("folder", "user-trash"):
        path = engine.find_icon(name, chain)
        if path:
            found.append({"path": path, "folder": True, "trash": name == "user-trash"})
    ICONS[:] = found
    manager = next((icon for ident, icon in apps.items()
                    if "filemanager" in ident or "file-manager" in ident), None)
    path = engine.find_icon(manager, chain) if manager else None
    SAMPLE[:] = [{"path": path, "folder": False}] if path else found[:1]
    PARTS.clear()


def tint_of(settings):
    colour = (engine.wallpaper_tint()[0] if settings["color"] == "wallpaper"
              else engine.parse_colour(settings["color"]))
    return colour, engine.shades(colour, settings["strength"])


def render(item, mode, tint, settings, size):
    """One preview icon; mode None means untouched."""
    path = item["path"]
    if mode is None:
        return engine.to_picture(engine.load_icon(path)).resize((size, size), engine.Image.LANCZOS)
    if theme.dated_template(path) and not item["folder"]:
        drawing = theme.calendar_svgs(mode, tint, settings["padding"], settings["radius"],
                                      theme.edge_shine(settings), soft=True)[0]
        number = {"tinted-dark": tint["soft"], "tinted-light-colour": tint["spec"],
                  "tinted-light-pale": tint["deep"], "plain-dark": (0.95, 0.95, 0.95)}[mode]
        day = '<text x="32" y="47" font-size="27" text-anchor="middle" fill="%s">%d</text></svg>' % (
            theme.hex_colour(number), time.localtime().tm_mday)
        handle = engine.Rsvg.Handle.new_from_data(drawing.replace("</svg>", day).encode())
        surface = engine.cairo.ImageSurface(engine.cairo.FORMAT_ARGB32, size, size)
        area = engine.Rsvg.Rectangle()
        area.x, area.y, area.width, area.height = 0, 0, size, size
        handle.render_document(engine.cairo.Context(surface), area)
        data = io.BytesIO()
        surface.write_to_png(data)
        data.seek(0)
        return engine.Image.open(data)
    if item["folder"] and item.get("trash"):
        drawing = engine.render_trash(False, mode, tint)
        return engine.to_picture(drawing).resize((size, size), engine.Image.LANCZOS)
    if path not in PARTS:
        image = engine.load_icon(path)
        PARTS[path] = image if item["folder"] else engine.prepare(image)
    if item["folder"]:
        result = engine.render_folder(PARTS[path], mode, tint, settings["depth"] == "on")[0]
    else:
        result = engine.compose(PARTS[path], mode, tint, settings["padding"], settings["radius"],
                                theme.edge_shine(settings), layered=settings["depth"] == "on")
    return engine.to_picture(result).resize((size, size), engine.Image.LANCZOS)


def split(raw):
    """(style, clean settings); "default" means your icons, untouched."""
    style = raw.get("style")
    return style, theme.clean_settings(raw)


def sweep():
    """Remove previews left by helpers that are no longer running."""
    for old in glob.glob(CACHE + "/*-*"):
        owner = os.path.basename(old).split("-")[0]
        if owner.isdigit() and not os.path.exists("/proc/" + owner):
            shutil.rmtree(old, ignore_errors=True)


def new_folder():
    COUNT[0] += 1
    for old in glob.glob(CACHE + "/%d-*" % os.getpid()):
        shutil.rmtree(old, ignore_errors=True)
    folder = "%s/%d-%d" % (CACHE, os.getpid(), COUNT[0])
    os.makedirs(folder, mode=0o700, exist_ok=True)
    return folder


def preview(raw):
    style, settings = split(raw)
    colour, tint = tint_of(settings)
    dark_now = settings["mode"] == "dark" or (
        settings["mode"] == "auto" and bool(engine.appearance("isDarkMode", True)))
    folder = new_folder()
    reply = {"tint": theme.hex_colour(colour), "tiles": {}}
    # One row, drawn the way the desktop will show it.
    mode = None if style == "default" else theme.scheme_mode(settings, dark_now)
    reply["icons"] = []
    for number, item in enumerate(ICONS):
        path = "%s/icon-%d.png" % (folder, number)
        try:
            render(item, mode, tint, settings, 144).save(path)
        except Exception as error:  # one broken icon must not stop the rest
            print(item["path"], error, file=sys.stderr)
            continue
        reply["icons"].append(path)
    # The three style tiles all show the same app, so they compare fairly.
    if SAMPLE:
        tinted = theme.scheme_mode(dict(settings, style="tinted"), dark_now)
        for name, mode in (("default", None), ("plain", "plain-dark"), ("tinted", tinted)):
            path = "%s/tile-%s.png" % (folder, name)
            render(SAMPLE[0], mode, tint, settings, 112).save(path)
            reply["tiles"][name] = path
    return reply


def wallpaper_picture():
    """A small cover crop of the wallpaper for behind the preview."""
    path = CACHE + "/wallpaper.png"
    try:
        engine.Image.MAX_IMAGE_PIXELS = None
        if engine.appearance("backgroundType") == 1:
            colour = str(engine.appearance("backgroundColor", ""))[-6:]
            picture = engine.Image.new("RGB", (64, 32), "#" + colour)
        else:
            source = str(engine.appearance("wallpaper", ""))
            if source.startswith("file://"):
                source = engine.unquote(source[7:])
            picture = engine.Image.open(source)
            picture.draft("RGB", (1600, 900))
            picture = picture.convert("RGB")
        width, height = 1200, 460
        scale = max(width / picture.width, height / picture.height)
        picture = picture.resize((round(picture.width * scale), round(picture.height * scale)))
        left, top = (picture.width - width) // 2, (picture.height - height) // 2
        os.makedirs(CACHE, mode=0o700, exist_ok=True)
        picture.crop((left, top, left + width, top + height)).save(path)
        return path
    except (OSError, ValueError):
        return ""


def rainbow():
    """The swatch for "from wallpaper": all colours, as on macOS."""
    path = CACHE + "/rainbow.png"
    size = 96
    ys, xs = engine.np.mgrid[0:size, 0:size] - (size - 1) / 2
    hue = (engine.np.arctan2(ys, xs) / (2 * engine.np.pi)) % 1
    hsv = engine.np.dstack([hue * 255, engine.np.full((size, size), 200),
                            engine.np.full((size, size), 240)]).astype(engine.np.uint8)
    picture = engine.Image.fromarray(hsv, "HSV").convert("RGBA")
    circle = engine.np.clip(size / 2 - engine.np.hypot(xs, ys), 0, 1) * 255
    picture.putalpha(engine.Image.fromarray(circle.astype(engine.np.uint8)))
    os.makedirs(CACHE, mode=0o700, exist_ok=True)
    picture.save(path)
    return path


def state():
    scan()
    settings = theme.load_settings()
    colour, source = engine.wallpaper_tint()
    try:
        applied = theme.current_theme().startswith(theme.PREFIX)
        warning = ""
    except RuntimeError as error:
        applied, warning = False, str(error)
    try:
        available = bool(launchpad.target_file())
    except SystemExit:
        available = False
    source_name = theme.source_theme() if not warning else ""
    custom_pack = (bool(source_name) and source_name != "Cutefish"
                   and not source_name.startswith("Cutefish-")
                   and not os.path.exists(theme.STORE + "/hide-pack-warning"))
    return {"settings": settings, "applied": applied, "warning": warning, "custom_pack": custom_pack,
            "theme": source_name,
            "wallpaper_tint": theme.hex_colour(colour), "source": source,
            "wallpaper": wallpaper_picture(), "rainbow": rainbow(),
            "launchpad": {"available": available, "installed": launchpad.installed()}}


def apply(raw):
    style, settings = split(raw)
    if style == "default":
        current = theme.restore()
        theme.save_settings(dict(settings, style=theme.load_settings()["style"]))
        reply = {"restored": current}
    else:
        reply = theme.apply(settings)
    # Looked up now, not remembered: the app asks for the password if it is on.
    reply["launchpad_installed"] = launchpad.installed()
    return reply


def app_list():
    apps = {}
    for ident, _, entry in theme.installed_apps():
        if ident != "cutefish-tint":
            key = theme.app_key(ident, entry["Icon"])
            apps.setdefault(key, {"key": key, "name": entry.get("Name", ident), "icon": entry["Icon"]})
    for key in theme.load_apps():
        if key in apps:
            apps[key]["added"] = "yes"
    found = sorted(apps.values(), key=lambda a: a["name"].lower())
    chain = engine.theme_chain(theme.source_theme())
    folder = CACHE + "/apps"
    os.makedirs(folder, mode=0o700, exist_ok=True)

    def picture(icon, name):
        """A small copy of the app's own icon for the list; "" if it has none."""
        try:
            path = engine.find_icon(icon, chain)
            if not path:
                return ""
            target = "%s/%s.png" % (folder, name)
            small = engine.to_picture(engine.load_icon(path)).resize((48, 48), engine.Image.LANCZOS)
            small.save(target)
            return target
        except Exception as error:  # one broken icon must not stop the rest
            print(icon, error, file=sys.stderr)
            return ""
    for number, app in enumerate(found):
        app["picture"] = picture(app["icon"], number)
    own = engine.HOME + "/.local/share/icons/hicolor/scalable/apps/cutefish-tint.svg"
    return {"apps": found, "global": picture(own, "global")}


def app_show(request):
    """Save one app's own settings if given, and draw its icon."""
    key = request["key"]
    if request.get("remove"):
        theme.forget_app(key)
        return {"own": {}, "picture": ""}
    own = (theme.save_app(key, request["own"]) if "own" in request
           else theme.load_apps().get(key, {}))
    settings = theme.clean_settings(dict(request["settings"], **own))
    style = own.get("style") or request["settings"].get("style")
    mode = None if style == "default" else theme.current_mode(dict(settings, style=style))
    path = engine.find_icon(request["icon"], engine.theme_chain(theme.source_theme()))
    reply = {"own": own, "picture": ""}
    if path:
        COUNT[0] += 1
        for old in glob.glob(CACHE + "/app-*.png"):
            os.remove(old)
        os.makedirs(CACHE, mode=0o700, exist_ok=True)
        reply["picture"] = "%s/app-%d.png" % (CACHE, COUNT[0])
        render({"path": path, "folder": False}, mode, theme.tint_for(settings), settings, 112).save(reply["picture"])
    return reply


def handle(request):
    command = request.get("cmd")
    if command == "apps":
        return app_list()
    if command == "app":
        return app_show(request)
    if command == "state":
        return state()
    if command == "hide_pack_warning":
        os.makedirs(theme.STORE, exist_ok=True)
        open(theme.STORE + "/hide-pack-warning", "w").close()
        return {}
    if command == "preview":
        return preview(request["settings"])
    if command == "apply":
        return apply(request["settings"])
    if command == "restore":
        return {"restored": theme.restore(), "launchpad_installed": launchpad.installed()}
    if command == "launchpad":
        original = True
        if request["action"] == "install":
            style, settings = split(request["settings"])
            original = style == "default"
            launchpad.install(None if original else settings)
        else:
            launchpad.undo()
        return {"installed": launchpad.installed(), "original": original}
    raise ValueError("unknown request")


def main():
    # Answers go to the real standard output; anything else printed goes to the log.
    answers = os.fdopen(os.dup(1), "w")
    os.dup2(2, 1)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))  # still tidy up below
    sweep()
    try:
        for line in sys.stdin:
            number = None
            try:
                request = json.loads(line)
                number = request.get("id")
                reply = handle(request)
            except (Exception, SystemExit) as error:
                reply = {"error": str(error) or error.__class__.__name__}
            reply["id"] = number
            answers.write(json.dumps(reply) + "\n")
            answers.flush()
    finally:
        for old in glob.glob(CACHE + "/%d-*" % os.getpid()):
            shutil.rmtree(old, ignore_errors=True)


if __name__ == "__main__":
    main()
