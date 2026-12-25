#!/usr/bin/env python3
"""Optional: restyle the Dock's Launchpad button to match your icons.

  python3 cutefish_tint_launchpad.py install
  python3 cutefish_tint_launchpad.py undo

The rocket is grey with Dark icons and tinted with Tinted icons.
Once installed, Apply and Restore in the app keep it in step with your icons.

This one is not an icon theme change. Cutefish loads that picture from a fixed
system file, so it asks for sudo. The original is kept, not overwritten:
dpkg-divert moves it aside, and package updates go to the moved copy.
Log out and back in afterwards, because Cutefish keeps the picture in memory.

Keep this file in the same folder as the other cutefish_tint files.
"""
import argparse
import os
import subprocess
import sys
import xml.etree.ElementTree as ET

import cutefish_tint_engine as engine
import cutefish_tint_theme as theme

NAME = "cutefish-compositor/shell/launchpad.svg"
SVG = "{http://www.w3.org/2000/svg}"


def target_file():
    for data in ("/usr/local/share/", "/usr/share/"):
        if os.path.isfile(data + NAME) or os.path.isfile(data + NAME + ".original"):
            return data + NAME
    sys.exit("Cannot find " + NAME)


def diverted(target):
    done = subprocess.run(["dpkg-divert", "--listpackage", target], capture_output=True, text=True)
    return done.stdout.strip() == "LOCAL"


# The only two things done as root. The drawing arrives on standard input,
# so root never opens a file from your home folder.
INSTALL = """set -e
if [ "$(dpkg-divert --listpackage "$1")" != LOCAL ]; then
    dpkg-divert --local --rename --divert "$1.original" --add "$1"
fi
cat > "$1.new"
chmod 644 "$1.new"
mv "$1.new" "$1"
"""
UNDO = """set -e
if [ "$(dpkg-divert --listpackage "$1")" = LOCAL ]; then
    rm -f "$1"
    dpkg-divert --local --rename --divert "$1.original" --remove "$1"
fi
"""


def root(script, target, data=None):
    """Run a script as root: sudo in a terminal, the password popup otherwise."""
    elevate = "sudo" if sys.stdin.isatty() else "pkexec"
    done = subprocess.run([elevate, "/bin/sh", "-c", script, "sh", target],
                          input=data or "", text=True, stdout=sys.stderr)
    if done.returncode != 0:
        raise RuntimeError("The password was not accepted, or the command failed.")


def highlight(padding, radius, shine):
    """The bright edge of the large app icons (engine.rim_light), as vectors."""
    if shine <= 0:
        return ""
    stops = []
    for step in range(9):  # 0 top left, 1 bottom right
        at = step / 8
        weight = 0.12 + max(1 - at / 0.5, 0) ** 1.3 + 0.7 * max((at - 0.5) / 0.5, 0) ** 1.3
        stops.append('<stop offset="%.3f" stop-color="#ffffff" stop-opacity="%.3f"/>'
                     % (at, min(min(weight, 1) * shine * 1.35, 1)))
    low, high = 64 * padding, 64 * (1 - padding)
    edge = ('<defs><linearGradient id="highlight" gradientUnits="userSpaceOnUse" x1="%.3f" y1="%.3f" '
            'x2="%.3f" y2="%.3f">%s</linearGradient></defs>' % (low, low, high, high, "".join(stops)))
    # A crisp line on the edge, then two wider, fainter ones for the glow.
    for width, opacity in ((1.0, 1), (2.2, 0.2), (3.6, 0.08)):
        edge += ('<path d="%s" fill="none" stroke="url(#highlight)" stroke-width="%s" stroke-opacity="%s"/>'
                 % (theme.tile_path(padding + width / 128, radius), width, opacity))
    return edge


def drawing(source, settings):
    """A dark (or tinted) tile with the rocket from Cutefish's own drawing."""
    rocket = [p.get("d") for p in ET.parse(source).getroot().iter(SVG + "path")
              if p.get("fill") == "black" and p.get("opacity") == "0.5" and not p.get("clip-path")]
    if len(rocket) != 2:
        raise RuntimeError("Cutefish's Launchpad drawing has changed; not touching it.")
    mode = theme.current_mode(settings)
    tint = engine.shades(engine.wallpaper_tint()[0] if settings["color"] == "wallpaper"
                         else engine.parse_colour(settings["color"]), settings["strength"])
    padding = settings["padding"]
    scale = (64 - 128 * padding) / 56  # the original tile spans 4..60 of 64
    move = 64 * padding - 4 * scale
    defs, fill = "", "#a6a6ab"
    if mode != "plain-dark":
        # Coloured as engine.compose colours an app symbol: the same colour at
        # the same level (0.82), a little darker towards the bottom.
        level = engine.np.full((1, 1), 0.82, engine.np.float32)
        colour = engine.np.asarray(engine.symbol_colour(mode, tint, level)).reshape(-1, 3)[0]
        defs = ('<defs><linearGradient id="rocket" gradientUnits="userSpaceOnUse" x1="0" y1="%.3f" '
                'x2="0" y2="%.3f"><stop offset="0" stop-color="%s"/><stop offset="1" stop-color="%s"/>'
                '</linearGradient></defs>'
                % (-move / scale, (64 - move) / scale, theme.hex_colour(colour),
                   theme.hex_colour(colour * 0.93)))
        fill = "url(#rocket)"
    under, edge = "", ""
    if mode == "tinted-dark" and settings["depth"] == "on":
        # The same layers as the app icons: light to deep, a shadow, lit edges.
        stops = "".join('<stop offset="%s" stop-color="%s"/>' % (at, theme.hex_colour(
            engine.depth_ramp(mode, tint, engine.np.full((1, 1), level)).reshape(-1, 3)[0]))
            for at, level in ((0, 0.95), (0.5, 0.6), (1, 0.22)))
        defs = ('<defs><linearGradient id="rocket" gradientUnits="userSpaceOnUse" x1="18" y1="14" '
                'x2="46" y2="50">%s</linearGradient><linearGradient id="lip" gradientUnits="userSpaceOnUse" '
                'x1="0" y1="16" x2="0" y2="48"><stop offset="0" stop-color="%s" stop-opacity="0.7"/>'
                '<stop offset="0.55" stop-color="%s" stop-opacity="0"/><stop offset="1" '
                'stop-color="%s" stop-opacity="0.7"/></linearGradient></defs>'
                % (stops, theme.hex_colour(tint["spec"]), theme.hex_colour(tint["spec"]),
                   theme.hex_colour(tint["deep"] * 0.7)))
        shadow = theme.hex_colour(tint["deep"] * 0.2)
        for drop, opacity in ((0.8, 0.3), (1.6, 0.18), (2.4, 0.1)):
            under += "".join('<path d="%s" fill="%s" fill-opacity="%.2f" transform="translate(0 %s)"/>'
                             % (d, shadow, opacity, drop) for d in rocket)
        edge = "".join('<path d="%s" fill="none" stroke="url(#lip)" stroke-width="0.7"/>' % d
                       for d in rocket)
    radius = settings["radius"]
    tile = theme.calendar_svgs(mode, tint, padding, radius, 0)[0]
    paths = "".join('<path d="%s" fill="%s"/>' % (d, fill) for d in rocket)
    return tile.replace("</svg>", '%s<g transform="translate(%.3f %.3f) scale(%.4f)">%s</g></svg>'
                        % (defs, move, move, scale, under + paths + edge)
                        ).replace("</svg>", highlight(padding, radius, theme.edge_shine(settings)) + "</svg>")


def installed():
    try:
        return diverted(target_file())
    except (SystemExit, OSError):
        return False


def install(settings):
    """Draw the button to match `settings`, or as Cutefish ships it if None.

    Asks for the password every time.
    """
    target = target_file()
    source = target + ".original" if diverted(target) else target
    if settings is None:  # the Default style: Cutefish's own drawing
        with open(source, encoding="utf-8") as handle:
            picture = handle.read()
    else:
        picture = drawing(source, settings)
    root(INSTALL, target, picture)


def undo():
    target = target_file()
    if not diverted(target):
        return False
    root(UNDO, target)
    return True


def main():
    parser = argparse.ArgumentParser(description="Restyle the Launchpad button.")
    parser.add_argument("action", choices=("install", "undo"))
    args = parser.parse_args()
    if os.geteuid() == 0:
        sys.exit("Run this without sudo; it asks for it only where needed.")
    try:
        if args.action == "install":
            install(theme.load_settings())
        elif not undo():
            print("Nothing to undo.")
            return
    except (RuntimeError, ValueError) as error:
        sys.exit(str(error))
    print("Done. Log out and back in to see it.")


if __name__ == "__main__":
    main()
