#!/usr/bin/env python3
"""Cutefish tinted icon engine. Run directly, it only draws a preview sheet.

  python3 cutefish_tint_engine.py                    # tint from your wallpaper
  python3 cutefish_tint_engine.py --tint "#ff6a3d" --strength 0.8 --shine 0.7
  python3 cutefish_tint_engine.py vlc discord        # choose apps by desktop id

Writes one preview sheet: ~/Downloads/cutefish-tint-preview.png
Needs: python3-gi python3-gi-cairo gir1.2-rsvg-2.0 python3-pil python3-numpy
"""
import argparse
import colorsys
import json
import os
import subprocess
import sys
from functools import lru_cache
from urllib.parse import unquote

try:
    import cairo
    import gi
    import numpy as np
    from PIL import Image, ImageDraw, ImageFilter
    gi.require_version("Rsvg", "2.0")
    from gi.repository import Rsvg
except (ImportError, ValueError) as error:
    sys.exit("Missing library (%s). Run:\n  sudo apt install python3-gi-cairo "
             "gir1.2-rsvg-2.0 python3-pil python3-numpy" % error)

HOME = os.path.expanduser("~")
DATA = [HOME + "/.local/share", HOME + "/.local/share/flatpak/exports/share",
        "/var/lib/flatpak/exports/share", "/usr/local/share", "/usr/share",
        "/var/lib/snapd/desktop"]
ICON_BASES = [HOME + "/.icons"] + [d + "/icons" for d in DATA]
MODES = ("tinted-dark", "tinted-light-colour", "tinted-light-pale", "plain-dark")
# Matches Cutefish's own icon tile: 56 of 64 units, continuous corners.
DEFAULT_PADDING = 0.0625
DEFAULT_RADIUS = 0.355
DEFAULT_SHINE = 0.5
LUMA = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)


# ------------------------------------------------------------ system lookups

def read_ini(path):
    groups, group = {}, None
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            for line in handle:
                line = line.strip()
                if line.startswith("[") and line.endswith("]"):
                    group = groups.setdefault(line[1:-1], {})
                elif group is not None and "=" in line and not line.startswith("#"):
                    key, value = line.split("=", 1)
                    group[key.strip()] = value.strip()
    except OSError:
        pass
    return groups


def appearance(prop, default=None):
    command = ["busctl", "--user", "--auto-start=no", "--json=short", "get-property",
               "org.cutefish.Services", "/org/cutefish/Services/Appearance",
               "org.cutefish.Services.Appearance", prop]
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=10)
        return json.loads(done.stdout)["data"]
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired):
        return default


def theme_chain(name):
    """The theme, its parents depth first, and hicolor: Cutefish's order."""
    order = []

    def visit(theme):
        if not theme or theme in order:
            return
        order.append(theme)
        for base in ICON_BASES:
            index = "%s/%s/index.theme" % (base, theme)
            if os.path.isfile(index):
                main = read_ini(index).get("Icon Theme", {})
                for parent in main.get("Inherits", "").split(","):
                    visit(parent.strip())
                break
    visit(name)
    visit("hicolor")
    return order


def find_icon(name, chain):
    """The largest drawing of an icon, from the first theme that has it."""
    if name.startswith("/"):
        return name if os.path.isfile(name) else None
    for theme in chain:
        best, best_size = None, -1
        roots = [base + "/" + theme for base in ICON_BASES if os.path.isdir(base + "/" + theme)]
        index = next((r + "/index.theme" for r in roots if os.path.isfile(r + "/index.theme")), None)
        groups = read_ini(index) if index else {}
        main = groups.get("Icon Theme", {})
        listed = main.get("Directories", "") + "," + main.get("ScaledDirectories", "")
        for root in roots:
            for directory in filter(None, (d.strip() for d in listed.split(","))):
                entry = groups.get(directory, {})
                for extension in (".svg", ".png"):
                    path = "%s/%s/%s%s" % (root, directory, name, extension)
                    if not os.path.isfile(path):
                        continue
                    size = int(entry.get("Size") or 0) * int(entry.get("Scale") or 1)
                    if directory.startswith("scalable") or "/scalable" in directory:
                        size += 10000
                    if size > best_size:
                        best, best_size = path, size
        if best:
            return best
    for directory in ICON_BASES + ["/usr/share/pixmaps"]:
        for extension in (".png", ".svg"):
            if os.path.isfile(directory + "/" + name + extension):
                return directory + "/" + name + extension
    if "-" in name:
        return find_icon(name.rsplit("-", 1)[0], chain)
    return None


def desktop_icon(ident):
    for data in DATA:
        entry = read_ini("%s/applications/%s.desktop" % (data, ident)).get("Desktop Entry")
        if entry:
            return entry.get("Icon")
    return None


def load_icon(path, size=256):
    """An SVG or raster icon as float RGBA, size x size, straight alpha."""
    if path.endswith((".svg", ".svgz")):
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
        area = Rsvg.Rectangle()
        area.x, area.y, area.width, area.height = 0, 0, size, size
        Rsvg.Handle.new_from_file(path).render_document(cairo.Context(surface), area)
        surface.flush()
        raw = np.frombuffer(bytes(surface.get_data()), np.uint8).reshape(size, size, 4)
        image = raw[..., [2, 1, 0, 3]].astype(np.float32) / 255
        image[..., :3] = np.clip(image[..., :3] / np.maximum(image[..., 3:], 1e-4), 0, 1)
        return image
    picture = Image.open(path).convert("RGBA")
    picture.thumbnail((size, size), Image.LANCZOS)
    square = Image.new("RGBA", (size, size))
    square.paste(picture, ((size - picture.width) // 2, (size - picture.height) // 2))
    if max(picture.size) < size:
        square = picture.resize((size, size), Image.LANCZOS)
    return np.asarray(square, np.float32) / 255


# ------------------------------------------------------------ colour

FALLBACK_TINT = (0.33, 0.55, 0.95)


def wallpaper_tint():
    """(colour, where it came from): a vivid form of the wallpaper's main hue."""
    kind = appearance("backgroundType")
    if kind is None:
        return FALLBACK_TINT, "default blue: cannot reach the appearance service"
    if kind == 1:
        text = str(appearance("backgroundColor", "")).lstrip("#")[-6:]
        try:
            pixels = [tuple(int(text[i:i + 2], 16) / 255 for i in (0, 2, 4))]
        except ValueError:
            return FALLBACK_TINT, "default blue: unreadable background colour " + text
        source = "background colour #" + text
    else:
        path = str(appearance("wallpaper", ""))
        if path.startswith("file://"):
            path = unquote(path[7:])
        try:
            Image.MAX_IMAGE_PIXELS = None  # upscaled wallpapers are huge
            picture = Image.open(path)
            picture.thumbnail((128, 128))
            pixels = [tuple(c / 255 for c in p) for p in picture.convert("RGB").getdata()]
        except (OSError, ValueError) as error:
            return FALLBACK_TINT, "default blue: cannot read the wallpaper (%s)" % error
        source = "wallpaper " + os.path.basename(path)
    hsv = [colorsys.rgb_to_hsv(*p) for p in pixels]
    colourful = [(h, s, v) for h, s, v in hsv if s > 0.15 and v > 0.12]
    if len(colourful) < 0.04 * len(hsv):
        return FALLBACK_TINT, "default blue: %s is nearly grey" % source
    bins = np.zeros(36)
    for h, s, v in colourful:
        bins[int(h * 36) % 36] += s * v
    peak = int(np.argmax(bins + 0.6 * (np.roll(bins, 1) + np.roll(bins, -1))))
    # Hues near the peak, measured as signed steps so red wraps correctly.
    near = [(((h * 36 - peak - 0.5 + 18) % 36) - 18, s) for h, s, _ in colourful]
    near = [(step, s) for step, s in near if abs(step) <= 1.5]
    weight = sum(s for _, s in near)
    hue = ((peak + 0.5 + sum(step * s for step, s in near) / weight) / 36) % 1
    saturation = sum(s * s for _, s in near) / weight
    return colorsys.hsv_to_rgb(hue, min(max(saturation, 0.55), 0.8), 0.92), source


def parse_colour(text):
    text = str(text).lstrip("#")
    if len(text) != 6 or any(c not in "0123456789abcdefABCDEF" for c in text):
        raise ValueError("a colour must look like #3a7bd5")
    return tuple(int(text[i:i + 2], 16) / 255 for i in (0, 2, 4))


def oklch_hue(rgb):
    """(hue in radians, chroma) of an sRGB colour in OKLCH."""
    r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in (float(v) for v in rgb))
    l = (0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b) ** (1 / 3)
    m = (0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b) ** (1 / 3)
    n = (0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b) ** (1 / 3)
    a = 1.9779984951 * l - 2.4285922050 * m + 0.4505937099 * n
    bb = 0.0259040371 * l + 0.7827717662 * m - 0.8086757660 * n
    return float(np.arctan2(bb, a)), float(np.hypot(a, bb))


def oklch(lightness, chroma, hue):
    """sRGB for OKLCH values (numbers or arrays). Where sRGB cannot show a
    colour, its chroma is lowered; lightness and hue stay."""
    lightness, chroma = np.broadcast_arrays(np.float64(lightness), np.float64(chroma))

    def linear(c):
        a, b = c * np.cos(hue), c * np.sin(hue)
        l = (lightness + 0.3963377774 * a + 0.2158037573 * b) ** 3
        m = (lightness - 0.1055613458 * a - 0.0638541728 * b) ** 3
        n = (lightness - 0.0894841775 * a - 1.2914855480 * b) ** 3
        return np.stack([4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * n,
                         -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * n,
                         -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * n], axis=-1)
    low, high = np.zeros_like(chroma), chroma.copy()
    for _ in range(12):  # the largest chroma that fits
        middle = (low + high) / 2
        rgb = linear(middle)
        fits = ((rgb >= -0.0005) & (rgb <= 1.0005)).all(axis=-1)
        low, high = np.where(fits, middle, low), np.where(fits, high, middle)
    full = linear(chroma)
    fits = ((full >= -0.0005) & (full <= 1.0005)).all(axis=-1)
    rgb = np.clip(linear(np.where(fits, chroma, low)), 0, 1)
    rgb = np.where(rgb <= 0.0031308, rgb * 12.92, 1.055 * rgb ** (1 / 2.4) - 0.055)
    return rgb.astype(np.float32)


# (lightness, chroma): the same for every hue, so no colour glows or fades.
TONES = {"bright": (0.74, 0.128), "mid": (0.66, 0.135), "deep": (0.47, 0.11),
         "shade": (0.83, 0.08), "soft": (0.89, 0.055), "pale": (0.95, 0.025),
         "spec": (0.89, 0.06)}  # spec: the brightest highlight, still tinted


def shades(tint, strength):
    """The tint's ramp. Only the hue of the chosen colour is kept."""
    hue, chroma = oklch_hue(tint)
    amount = strength * min(chroma / 0.05, 1)  # a grey stays grey
    result = {name: oklch(light, colour * amount, hue) for name, (light, colour) in TONES.items()}
    result["hue"], result["amount"] = hue, amount
    return result


def mix(a, b, amount):
    amount = np.asarray(amount, np.float32)
    if amount.ndim == 2:
        amount = amount[..., None]
    return a * (1 - amount) + b * amount


# ------------------------------------------------------------ shapes

@lru_cache(maxsize=32)
def squircle(size, padding, radius):
    """Anti-aliased mask of a continuous-corner tile."""
    big = size * 3
    tile = big * (1 - 2 * padding)
    corner = max(tile * radius, 1e-3)
    axis = np.abs(np.arange(big, dtype=np.float32) + 0.5 - big / 2)
    over = np.clip((axis - (tile / 2 - corner)) / corner, 0, None)
    inside = (over[None, :] ** 3 + over[:, None] ** 3 <= 1) \
        & (axis[None, :] <= tile / 2) & (axis[:, None] <= tile / 2)
    picture = Image.fromarray(inside.astype(np.uint8) * 255).resize((size, size), Image.BOX)
    return np.asarray(picture, np.float32) / 255


def over(base, rgb, alpha):
    """Paint rgb with alpha over a straight-alpha RGBA image."""
    alpha = alpha[..., None]
    out_alpha = alpha + base[..., 3:] * (1 - alpha)
    colour = (rgb * alpha + base[..., :3] * base[..., 3:] * (1 - alpha)) / np.maximum(out_alpha, 1e-4)
    return np.concatenate([colour, out_alpha], axis=2)


def bounding_box(mask):
    rows, columns = np.where(mask.any(axis=1))[0], np.where(mask.any(axis=0))[0]
    if not len(rows):
        return 0, 0, mask.shape[1], mask.shape[0]
    return columns[0], rows[0], columns[-1] + 1, rows[-1] + 1


def has_tile(image):
    """True when the artwork already sits on a square-ish background plate."""
    solid = image[..., 3] > 0.5
    left, top, right, bottom = bounding_box(solid)
    width, height = right - left, bottom - top
    if max(width, height) > min(width, height) * 1.06 or width < image.shape[1] * 0.5:
        return False
    crop = solid[top:bottom, left:right].copy()
    corner = int(min(width, height) * 0.25)
    for rows in (slice(0, corner), slice(height - corner, height)):
        for columns in (slice(0, corner), slice(width - corner, width)):
            crop[rows, columns] = True
    return crop.mean() >= 0.98


# ------------------------------------------------------------ separation

def depth_map(solid, limit):
    """Steps from the outline inwards, following its real shape, up to `limit`."""
    depth = np.zeros(solid.shape, np.float32)
    inner = solid.copy()
    for _ in range(limit):
        shrunk = inner.copy()
        shrunk[1:] &= inner[:-1]
        shrunk[:-1] &= inner[1:]
        shrunk[:, 1:] &= inner[:, :-1]
        shrunk[:, :-1] &= inner[:, 1:]
        # Artwork that fills the whole picture has its outline at the border.
        shrunk[0] = shrunk[-1] = False
        shrunk[:, 0] = shrunk[:, -1] = False
        inner = shrunk
        depth += inner
    return depth


def connected_to(seed, allowed, limit):
    """The parts of `allowed` that are joined to `seed`."""
    reached = seed & allowed
    for _ in range(limit):
        grown = reached.copy()
        grown[1:] |= reached[:-1]
        grown[:-1] |= reached[1:]
        grown[:, 1:] |= reached[:, :-1]
        grown[:, :-1] |= reached[:, 1:]
        grown &= allowed
        if np.array_equal(grown, reached):
            break
        reached = grown
    return reached


def is_disc(image):
    """True for a filled circle, such as a round badge icon."""
    solid = image[..., 3] > 0.5
    left, top, right, bottom = bounding_box(solid)
    width, height = right - left, bottom - top
    if max(width, height) > min(width, height) * 1.03 or width < image.shape[1] * 0.6:
        return False
    ys, xs = np.mgrid[0:height, 0:width].astype(np.float32)
    circle = ((xs + 0.5) / width - 0.5) ** 2 + ((ys + 0.5) / height - 0.5) ** 2 <= 0.25
    return (solid[top:bottom, left:right] != circle).mean() < 0.02


def label(mask):
    """(labels, count): number the 8-connected regions of a boolean mask."""
    parent = [0]

    def find(item):
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    labels = np.zeros(mask.shape, np.int32)
    previous = []
    for row in range(mask.shape[0]):
        edges = np.flatnonzero(np.diff(np.concatenate(([0], mask[row].view(np.int8), [0]))))
        current = []
        for left, right in zip(edges[::2], edges[1::2]):
            joined = {find(n) for a, b, n in previous if a <= right and b >= left}
            if joined:
                number = min(joined)
                for other in joined:
                    parent[other] = number
            else:
                number = len(parent)
                parent.append(number)
            labels[row, left:right] = number
            current.append((left, right, number))
        previous = current
    roots = np.array([find(n) for n in range(len(parent))], np.int32)
    names, compact = np.unique(roots, return_inverse=True)
    return compact.astype(np.int32)[labels], len(names) - 1


def find_frame(image, edge, side):
    """(width, colour) of a border in its own colour, such as a white photo edge."""
    rgb = image[..., :3]
    solid = image[..., 3] > 0.95
    outline = solid & (edge * side >= 1.5) & (edge < 0.022)
    if outline.sum() < 100:
        return 0.0, None
    colour = np.median(rgb[outline], axis=0)
    near = np.linalg.norm(rgb - colour, axis=2) < 0.13
    if near[outline].mean() < 0.6:
        return 0.0, None
    steps = np.round(edge * side).astype(int)
    width = 0
    for step in range(2, int(side * 0.12)):
        band = solid & (steps == step)
        if not band.any() or near[band].mean() < 0.75:
            break
        width = step
    else:
        return 0.0, None  # it never ends: that's the background, not a frame
    inside = solid & (steps > width + 2) & (steps <= width + 8)
    if not inside.any() or np.linalg.norm(np.median(rgb[inside], axis=0) - colour) < 0.15:
        return 0.0, None
    return (width + 1) / side, colour


def fit_background(image, edge, u, v, frame, needed):
    """(background rgb, sampled ring) from a band just inside the outline."""
    rgb = image[..., :3]
    corners = (np.minimum(u, 1 - u) < 0.24) & (np.minimum(v, 1 - v) < 0.24)
    linear = np.stack([np.ones_like(u), u, v], axis=2)
    bands = [(frame + 0.015, frame + 0.08)] if frame else [(0.05, 0.13), (0.035, 0.07)]
    for low, high in bands:
        ring = (edge > low) & (edge < high) & ~corners & (image[..., 3] > 0.95)
        if ring.sum() < 100:
            continue
        a, b = linear[ring], rgb[ring]
        keep = np.linalg.norm(b - np.median(b, axis=0), axis=1) < 0.35
        for _ in range(5):
            if keep.sum() < 50:
                break
            fit = np.linalg.lstsq(a[keep], b[keep], rcond=None)[0]
            keep = np.linalg.norm(a @ fit - b, axis=1) < 0.09
        # A frame already shows where the tile ends, so shapes in the band are fine.
        if keep.sum() < 50 or keep.mean() < (min(needed, 0.55) if frame else needed):
            continue
        background = np.clip(linear @ fit, 0, 1).astype(np.float32)
        # Round gradients: follow them inwards from the ring.
        radius = np.hypot(u - 0.5, v - 0.5)
        curved = np.stack([np.ones_like(u), u, v, radius, radius ** 2], axis=2)
        inside = (edge > low) & (image[..., 3] > 0.95)
        model, first = background, None
        for _ in range(8):
            close = inside & (np.linalg.norm(rgb - model, axis=2) < 0.07)
            first = close.sum() if first is None else first
            if close.sum() < 200:
                break
            fit = np.linalg.lstsq(curved[close], rgb[close], rcond=None)[0]
            model = np.clip(curved @ fit, 0, 1).astype(np.float32)
        if first and close.sum() > first * 1.15:
            background = model
        return background, ring
    return None, None


def clipped_at(alpha, edge, u, v, side):
    """How far inside the old tile shapes are cut off along its outline (the
    mountains of a picture icon), or 0."""
    labels, count = label(alpha > 0.5)
    for number in range(1, count + 1):
        region = labels == number
        inset = float(edge[region].min())
        if inset > 0.11:
            continue
        along = region & (edge <= inset + 0.012)
        corner = along & (np.minimum(u, 1 - u) < 0.24) & (np.minimum(v, 1 - v) < 0.24)
        # It must turn a corner with the outline, but a ring all the way round
        # is a drawing of its own.
        sides = [(along & (abs(a - 0.5) < 0.15) & near).sum() > 0.1 * side
                 for a, near in ((u, v < 0.5), (u, v > 0.5), (v, u < 0.5), (v, u > 0.5))]
        if corner.sum() < 0.04 * side or along.sum() < 0.35 * side or all(sides):
            continue
        return inset + 0.006
    return 0.0


def split_tile(image, needed=0.72):
    """Symbol and background of a tile, or None if unreliable."""
    size = image.shape[0]
    solid = image[..., 3] > 0.5
    left, top, right, bottom = bounding_box(solid)
    ys, xs = np.mgrid[0:size, 0:size].astype(np.float32)
    u, v = (xs + 0.5 - left) / (right - left), (ys + 0.5 - top) / (bottom - top)
    side = max(right - left, bottom - top)
    deepest = int(side * 0.22)
    edge = depth_map(solid, deepest) / side
    frame, frame_colour = find_frame(image, edge, side)
    background, ring = fit_background(image, edge, u, v, frame, needed)
    if background is None and frame:
        frame, frame_colour = 0.0, None
        background, ring = fit_background(image, edge, u, v, frame, needed)
    if background is None:
        return None
    distance = np.linalg.norm(image[..., :3] - background, axis=2)
    alpha = np.clip((distance - 0.09) / 0.17, 0, 1)
    alpha = alpha * alpha * (3 - 2 * alpha)
    inner = np.clip((edge - max(0.035, frame)) / 0.02, 0, 1)
    continues = np.zeros(solid.shape, bool)
    if frame:
        # Where a shape inside the frame has the frame's own colour (a corner
        # key, say), the two are one shape, so it runs on to the outline.
        step = (frame + 0.035) * side
        inward_x = np.clip(xs - (u - 0.5) * 2 * step, 0, size - 1).astype(int)
        inward_y = np.clip(ys - (v - 0.5) * 2 * step, 0, size - 1).astype(int)
        probe = image[inward_y, inward_x, :3]
        continues = (edge < frame + 0.03) & solid & (distance > 0.2) \
            & (np.linalg.norm(probe - frame_colour, axis=2) < 0.1) \
            & (np.linalg.norm(image[..., :3] - frame_colour, axis=2) < 0.13)
        inner = np.where(continues, 1.0, inner)
    alpha = (alpha * inner * image[..., 3]).astype(np.float32)
    # Rims and bevels run round the whole tile without reaching its middle.
    # Small separate details (status lights, dots) are part of the drawing.
    core = (alpha > 0.5) & (edge >= 0.14 - 0.5 / side)
    labels, count = label(alpha > 0.05)
    wanted = np.zeros(count + 1, bool)
    wanted[np.unique(labels[core])] = True
    corners = (np.minimum(u, 1 - u) < 0.24) & (np.minimum(v, 1 - v) < 0.24)
    for number in range(1, count + 1):
        if not wanted[number]:
            region = labels == number
            x0, y0, x1, y1 = bounding_box(region)
            wanted[number] = (max(x1 - x0, y1 - y0) < side * 0.6 and (region & ~corners).any()
                              and edge[region].max() > max(0.075, frame + 0.055))
    wanted[0] = False
    alpha = alpha * wanted[labels]
    coverage = alpha.sum() / max(solid.sum(), 1)
    if not core.any() or not 0.008 <= coverage <= 0.65:  # ">_" is only about 1.5%
        return None
    # Remove the old background colour from soft symbol edges.
    colour = background + (image[..., :3] - background) / np.maximum(alpha[..., None], 0.5)
    colour = np.where(continues[..., None], image[..., :3], np.clip(colour, 0, 1))
    inset = clipped_at(alpha, edge, u, v, side)
    column = int((left + right) / 2)
    return {"inset": inset, "rgb": colour.astype(np.float32), "alpha": alpha.astype(np.float32),
            "luma": float(np.median(background[ring] @ LUMA)),
            "background": (np.median(background[ring], axis=0),
                           background[top + 1, column], background[bottom - 2, column])}


def saturation_of(rgb):
    high = rgb.max(axis=-1)
    return (high - rgb.min(axis=-1)) / np.maximum(high, 1e-4)


def brand_background(parts):
    """(top, bottom) colours when the icon is a white logo on a strong colour."""
    middle = parts["background"][0]
    solid = parts["alpha"] > 0.5
    if not solid.any() or saturation_of(middle) < 0.4 or middle @ LUMA > 0.85:
        return None
    pixels = parts["rgb"][solid]
    light = (pixels @ LUMA > 0.7).mean()
    return parts["background"][1:] if light > 0.85 and np.median(saturation_of(pixels)) < 0.22 else None


def accent_face(rgb, parts):
    """A white logo redrawn in its old background colour, for a dark tile."""
    top, bottom = (np.asarray(c, np.float32) for c in parts["brand"])
    # Very dark brand colours are lifted so the logo stays visible.
    top, bottom = (mix(c, np.ones(3, np.float32), max(0.4 - c @ LUMA, 0) / (1 - c @ LUMA))
                   for c in (top, bottom))
    # Softer parts of the logo (a second figure, say) stay a little dimmer.
    old = parts["background"][0] @ LUMA
    light = np.clip((rgb @ LUMA - old) / (1 - old), 0, 1)[..., None]
    return vertical(rgb.shape[0], top, bottom) * (0.45 + 0.55 * light)


def original_colours(image, parts):
    """The symbol for plain dark: the same colours, still readable on a dark tile."""
    rgb, alpha = parts["rgb"].copy(), parts["alpha"].copy()
    luma, saturation = rgb @ LUMA, saturation_of(rgb)
    labels, count = label(alpha > 0.3)
    for number in range(1, count + 1):
        region = labels == number
        core = region & (alpha > 0.7)
        core = core if core.any() else region
        middle = float(np.median(luma[core]))
        # A black or dark grey drawing is mirrored in brightness, which keeps
        # its own contrast. Coloured pixels stay as they are.
        if (middle < 0.45 and np.median(saturation[core]) < 0.3) or middle < 0.2:
            grey = region & (saturation < 0.35) & (luma < 0.85)
            rgb[grey] = np.clip(rgb[grey] + (1 - 1.55 * luma[grey])[:, None], 0, 1)
        else:
            # A colourful drawing with black parts, such as clock hands. A mostly
            # white logo already shows up, so its black outline stays black.
            black = (luma < 0.25) & (saturation < 0.35)
            if black[core].mean() > 0.25 and (luma[core] > 0.75).mean() < 0.3:
                rgb[region & black] = np.clip(rgb[region & black]
                                              + (1 - 1.55 * luma[region & black])[:, None], 0, 1)
    if parts["luma"] > 0.6:
        # White details enclosed by the drawing (a play triangle) stay white.
        solid = image[..., 3] > 0.5
        holes, count = label((alpha < 0.5) & solid)
        inside = depth_map(solid, 3) >= 3
        for number in range(1, count + 1):
            region = holes == number
            if (region & ~inside).any() or region.sum() > 0.15 * solid.sum():
                continue
            grown = region
            for _ in range(3):
                wider = grown.copy()
                wider[1:] |= grown[:-1]
                wider[:-1] |= grown[1:]
                wider[:, 1:] |= grown[:, :-1]
                wider[:, :-1] |= grown[:, 1:]
                grown = wider
            border = grown & ~region & (parts["alpha"] > 0.5)
            if border.any() and np.median(luma[border]) > 0.25:
                fill = grown & (alpha < 1)
                rgb[fill] = image[..., :3][fill]
                alpha[fill] = 1.0
    return rgb, alpha


def place(rgb, alpha, box, target):
    """Scale the box of a layer so its longer side is `target`, centred."""
    size = alpha.shape[0]
    left, top, right, bottom = box
    scale = target / max(right - left, bottom - top)
    layer = Image.fromarray((np.dstack([rgb, alpha]) * 255 + 0.5).astype(np.uint8), "RGBA")
    cx, cy = (left + right) / 2, (top + bottom) / 2
    moved = layer.convert("RGBa").transform(
        (size, size), Image.AFFINE,
        (1 / scale, 0, cx - size / 2 / scale, 0, 1 / scale, cy - size / 2 / scale),
        resample=Image.BICUBIC).convert("RGBA")
    out = np.asarray(moved, np.float32) / 255
    return out[..., :3], out[..., 3]


def tones(rgb, alpha, background_luma):
    """Symbol shading as 0.3..1, centred on 0.82 so it reads on any tile."""
    luma = rgb @ LUMA
    weights = alpha > 0.5
    middle = float(np.median(luma[weights])) if weights.any() else 0.7
    reverse = middle < (background_luma if background_luma is not None else 0.25)
    if reverse:
        luma, middle = 1 - luma, 1 - middle
    return np.clip(0.82 + (luma - middle) * 0.75, 0.3, 1.0).astype(np.float32)


# ------------------------------------------------------------ depth

# Icons drawn in several colours keep them apart as several shades of the tint.
APART = 0.11  # colours closer than this (in OKLab) share one shade
MOST_SHADES = 5


def oklab(rgb):
    """Colour in a space where equal distances look about equally different."""
    linear = np.where(rgb > 0.04045, ((rgb + 0.055) / 1.055) ** 2.4, rgb / 12.92)
    cone = np.cbrt(linear @ np.array([[0.4122, 0.2119, 0.0883], [0.5363, 0.6807, 0.2817],
                                      [0.0514, 0.1074, 0.6300]], np.float32))
    return cone @ np.array([[0.2105, 1.9780, 0.0259], [0.7936, -2.4286, 0.7828],
                            [-0.0041, 0.4506, -0.8087]], np.float32)


def main_colours(pixels):
    """(centres, shares): the distinct colours of an (n, 3) array of OKLab pixels."""
    centres = [pixels.mean(axis=0)]
    for _ in range(MOST_SHADES + 1):  # one spare, for soft edges
        distance = np.min([np.linalg.norm(pixels - c, axis=1) for c in centres], axis=0)
        # A high percentile, not the maximum: a few stray pixels are not a colour.
        far = np.argsort(distance)[int(len(distance) * 0.98)]
        if distance[far] < APART:
            break
        centres.append(pixels[far])
    centres = np.array(centres)
    while True:
        for _ in range(8):
            nearest = np.argmin(np.linalg.norm(pixels[:, None] - centres[None], axis=2), axis=1)
            centres = np.array([pixels[nearest == i].mean(axis=0) for i in range(len(centres))
                                if (nearest == i).any()])
        nearest = np.argmin(np.linalg.norm(pixels[:, None] - centres[None], axis=2), axis=1)
        shares = np.bincount(nearest, minlength=len(centres)) / len(pixels)
        if len(centres) == 1:
            return centres, shares
        gaps = np.linalg.norm(centres[:, None] - centres[None], axis=2) + np.eye(len(centres)) * 9
        smallest = int(np.argmin(shares))
        # Too little of it to deserve a shade, unless it stands far apart.
        needed = 0.012 if gaps[smallest].min() > 0.25 else 0.04
        if shares[smallest] < needed:
            centres = np.delete(centres, smallest, axis=0)
        elif gaps.min() < APART or len(centres) > MOST_SHADES:
            a, b = np.unravel_index(np.argmin(gaps), gaps.shape)
            centres[a] = (centres[a] * shares[a] + centres[b] * shares[b]) / (shares[a] + shares[b])
            centres = np.delete(centres, b, axis=0)
        else:
            return centres, shares


def several_hues(centres):
    """True for two different hues, or a colour next to white, grey or black.
    Lighter and darker forms of one hue are only a gradient."""
    chroma = np.hypot(centres[:, 1], centres[:, 2])
    hue = np.arctan2(centres[:, 2], centres[:, 1])
    turn = np.abs(np.angle(np.exp(1j * (hue[:, None] - hue[None]))))
    coloured, plain = chroma > 0.09, chroma < 0.05
    pairs = coloured[:, None] & (plain[None] | (~plain[None] & (turn > 0.6)))
    return bool(pairs.any())


def depth_levels(rgb, alpha):
    """A 0 (darkest) to 1 (lightest) shade for every pixel of a drawing in
    several colours, or None when one colour of shading says it all."""
    solid = alpha > 0.85
    if solid.sum() < 200:
        return None
    lab = oklab(rgb).astype(np.float32)
    pixels = lab[solid]
    centres, shares = main_colours(pixels[::max(len(pixels) // 6000, 1)])
    chroma = np.hypot(centres[:, 1], centres[:, 2])
    # Black, white and grey drawings (and one small coloured detail) stay as before.
    if len(centres) < 2 or shares[chroma > 0.09].sum() < 0.15 or not several_hues(centres):
        return None
    light = centres[:, 0]
    rank = np.argsort(np.argsort(light + 0.02 * centres[:, 2])) / (len(centres) - 1)
    spread = (light - light.min()) / max(light.max() - light.min(), 1e-4)
    # Mostly by order, so colours of similar brightness still come apart.
    shade = 0.65 * rank + 0.35 * spread
    # Two or three colours don't need the deepest shade to stay apart.
    deepest = max(0.3 - 0.1 * (len(centres) - 1), 0)
    shade = deepest + (1 - deepest) * shade
    gaps = np.linalg.norm(centres[:, None] - centres[None], axis=2) + np.eye(len(centres)) * 9
    softness = np.clip(0.4 * gaps.min(), 0.045, 0.08)
    distance = ((lab[..., None, :] - centres) ** 2).sum(axis=-1)
    weight = np.exp(-(distance - distance.min(axis=-1, keepdims=True)) / (2 * softness ** 2))
    # The lightness left over keeps gradients and folds inside each colour.
    value = shade + 0.6 * (lab[..., :1] - light)
    level = np.clip((value * weight).sum(axis=-1) / weight.sum(axis=-1), 0, 1).astype(np.float32)
    # Pixels along the outline still carry some of the old background, which
    # would show as a fringe: they take the shade of the pixels further in.
    known = depth_map(solid, 2) >= 2
    drawn = alpha > 0.02  # never spread across a gap to another part
    for _ in range(6):
        total = np.zeros(level.shape, np.float32)
        count = np.zeros(level.shape, np.float32)
        for axis in (0, 1):
            for step in (1, -1):
                beside = np.roll(known, step, axis=axis)
                total += np.where(beside, np.roll(level, step, axis=axis), 0)
                count += beside
        fresh = drawn & ~known & (count > 0)
        level[fresh] = total[fresh] / count[fresh]
        known |= fresh
    return level


def depth_ramp(mode, tint, level):
    """Shades of the tint for depth_levels(), at fixed lightness and chroma."""
    if mode == "tinted-dark":
        stops = [(0, 0.45, 0.105), (0.25, 0.57, 0.13), (0.55, 0.73, 0.13), (0.78, 0.81, 0.095),
                 (1, 0.89, 0.06)]
    elif mode == "tinted-light-colour":  # the tile is the tint: step around it
        stops = [(0, 0.34, 0.08), (0.3, 0.47, 0.11), (0.52, 0.88, 0.06), (1, 0.90, 0.05)]
    else:
        stops = [(0, 0.36, 0.09), (0.35, 0.50, 0.12), (0.68, 0.64, 0.135), (1, 0.78, 0.11)]
    at, light, chroma = zip(*stops)
    return oklch(np.interp(level, at, light), np.interp(level, at, chroma) * tint["amount"], tint["hue"])


def depth_of(dark_rgb, light_rgb, alpha, dark_background=False):
    """Shade levels for dark tiles and for the pale one, or None."""
    level = depth_levels(dark_rgb, alpha)
    if level is None:
        return None
    if dark_background:  # a light drawing: keep its order, but all of it deep
        pale = level * 0.6
    elif np.array_equal(dark_rgb, light_rgb):
        pale = level
    else:  # black parts were turned light for dark tiles; not wanted here
        pale = depth_levels(light_rgb, alpha)
        pale = level if pale is None else pale
    return {"level": level, "pale": pale, "alpha": alpha}


# ------------------------------------------------------------ rendering

def vertical(size, top, bottom):
    ramp = np.linspace(0, 1, size, dtype=np.float32)[:, None, None]
    return np.broadcast_to(top * (1 - ramp) + bottom * ramp, (size, size, 3))


def tile_colours(mode, tint):
    white, black = np.ones(3, np.float32), np.zeros(3, np.float32)
    grey = lambda value: np.full(3, value, np.float32)
    if mode == "tinted-dark":
        return mix(grey(0.17), tint["mid"], 0.10), mix(grey(0.075), tint["mid"], 0.04)
    if mode == "tinted-light-colour":
        return tint["mid"], mix(tint["mid"], black, 0.18)
    if mode == "tinted-light-pale":
        return tint["pale"], tint["soft"]
    return grey(0.18), grey(0.09)


def symbol_colour(mode, tint, t):
    white = np.ones(3, np.float32)
    level = np.clip(t / 0.82, 0, 1)[..., None]
    glow = np.clip((t - 0.82) / 0.18, 0, 1)
    if mode == "tinted-dark":
        dimmed = mix(tint["deep"] * 0.6, tint["bright"], np.clip((level - 0.3) / 0.7, 0, 1))
        return mix(dimmed, tint["spec"], glow)
    if mode == "tinted-light-colour":
        return mix(tint["shade"], tint["spec"], np.clip((t - 0.5) / 0.42, 0, 1))
    return mix(tint["deep"], tint["mid"], np.clip((t - 0.6) / 0.4, 0, 1))


def prepare(image):
    """Separate an app icon once; the result works for every mode and colour."""
    box = bounding_box(image[..., 3] > 0.5)
    tile, disc = has_tile(image), False
    parts = split_tile(image) if tile else None
    if not tile and is_disc(image):
        parts = split_tile(image, needed=0.9)  # only a plain circle is a background
        disc = parts is not None
    if parts:
        brand = brand_background(parts)
        plain = (parts["rgb"], parts["alpha"]) if brand else original_colours(image, parts)
        # The original colours, plus the white details plain[1] fills back in.
        light = np.where((parts["alpha"] >= plain[1])[..., None], parts["rgb"], plain[0])
        depth = depth_of(plain[0], light, plain[1], not brand and parts["luma"] < 0.4)
        return {"method": "tile", "rgb": parts["rgb"], "alpha": parts["alpha"],
                "luma": parts["luma"], "box": box, "fill": 1 / (1 - 2 * parts["inset"]),
                "plain": plain, "brand": brand, "background": parts["background"],
                "depth": depth}
    method = "whole" if tile and not disc else "shape"
    plain_rgb = image[..., :3]
    solid = image[..., 3] > 0.5
    if method == "shape" and solid.any() and np.median((plain_rgb @ LUMA)[solid]) < 0.22:
        plain_rgb = np.clip(plain_rgb + (1 - 2 * (plain_rgb @ LUMA))[..., None], 0, 1)
    depth = depth_of(plain_rgb, image[..., :3], image[..., 3])
    return {"method": method, "rgb": image[..., :3], "alpha": image[..., 3], "luma": None,
            "box": box, "fill": 1.0 if method == "whole" else 0.70,
            "plain": (plain_rgb, image[..., 3]), "brand": None,
            "depth": depth}


def rim_light(mask, padding, radius, shine):
    """Alpha of the glassy edge: bright top left and bottom right, as on iOS."""
    size = mask.shape[0]
    width = max(size / 72, 1.0)
    inner = squircle(size, padding + width / size, radius)
    rim = np.clip(mask - inner, 0, 1)
    low, high = size * padding, size * (1 - padding)
    axis = np.clip((np.arange(size, dtype=np.float32) + 0.5 - low) / (high - low), 0, 1)
    across = (axis[None, :] + axis[:, None]) / 2  # 0 top left, 1 bottom right
    weight = 0.12 + np.clip(1 - across / 0.5, 0, 1) ** 1.3 \
        + 0.7 * np.clip((across - 0.5) / 0.5, 0, 1) ** 1.3
    soft = Image.fromarray((rim * 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(size / 80))
    glow = np.asarray(soft, np.float32) / 255 * mask * 0.6
    return np.clip((rim + glow) * np.clip(weight, 0, 1) * shine * 1.1, 0, 1)


def fine_light(mask, padding, radius, shine):
    """Alpha of a thin edge line, the same as the one on the Launchpad button."""
    size = mask.shape[0]
    rim = np.clip(mask - squircle(size, padding + 0.9 / 64, radius), 0, 1)
    low, high = size * padding, size * (1 - padding)
    axis = np.clip((np.arange(size, dtype=np.float32) + 0.5 - low) / (high - low), 0, 1)
    across = (axis[None, :] + axis[:, None]) / 2  # 0 top left, 1 bottom right
    weight = np.interp(across, (0, 0.5, 1), (1.0, 0.12, 0.82)).astype(np.float32)
    return rim * weight * min(shine * 1.1, 1.0)


def sculpt(level, alpha, flat):
    """Spread shades over a symbol: light top left to deep bottom right, and,
    for a drawing in one colour, a different shade for each separate part."""
    size = alpha.shape[0]
    solid = alpha > 0.5
    if not solid.any():
        return level
    left, top, right, bottom = bounding_box(solid)
    ys, xs = np.mgrid[0:size, 0:size].astype(np.float32)
    across = np.clip((xs - left) / max(right - left, 1) * 0.35
                     + (ys - top) / max(bottom - top, 1) * 0.65, 0, 1)
    level = level + (0.5 - across) * (0.60 if flat else 0.22)
    if flat:
        labels, count = label(alpha > 0.15)
        parts = [n for n in range(1, count + 1) if (solid & (labels == n)).sum() > size * size * 0.001]
        if 2 <= len(parts) <= 12:
            for index, number in enumerate(parts):  # alternate, so neighbours differ
                level = level + np.where(labels == number, (0.14, -0.20, 0.02)[index % 3], 0)
    return np.clip(level, 0, 1).astype(np.float32)


def relief(out, face, alpha, mask, mode, tint):
    """Paint a symbol as a raised layer: a shadow under it, a lit upper edge
    and a deeper lower edge."""
    size = alpha.shape[0]
    step = max(size // 100, 1)
    blurred = Image.fromarray((alpha * 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(size / 50))
    shadow = np.roll(np.asarray(blurred, np.float32) / 255, size // 45, axis=0)
    strength = 0.55 if mode == "tinted-dark" else 0.28
    shade = np.broadcast_to(tint["deep"] * 0.2, (size, size, 3))
    out = over(out, shade, shadow * mask * strength)
    out = over(out, face, alpha * mask)
    upper = np.clip(alpha - np.roll(alpha, step, axis=0), 0, 1)
    lower = np.clip(alpha - np.roll(alpha, -step, axis=0), 0, 1)
    out = over(out, np.broadcast_to(tint["spec"], (size, size, 3)), upper * mask * 0.6)
    return over(out, np.broadcast_to(tint["deep"] * 0.7, (size, size, 3)), lower * mask * 0.45)


def compose(parts, mode, tint, padding=DEFAULT_PADDING, radius=DEFAULT_RADIUS,
            shine=DEFAULT_SHINE, fine=False, layered=True):
    """An app icon on a new tile, as float RGBA."""
    layered = layered and mode == "tinted-dark"  # depth is for dark tiles only
    method, background_luma = parts["method"], parts["luma"]
    size = parts["alpha"].shape[0]
    mask = squircle(size, padding, radius)
    layer = parts["plain"] if mode == "plain-dark" else (parts["rgb"], parts["alpha"])
    depth = parts["depth"] if layered else None  # off: one tint, shaded
    if depth:
        level = depth["pale" if mode == "tinted-light-pale" else "level"]
        layer = (np.repeat(level[..., None], 3, axis=2), depth["alpha"])
    rgb, alpha = place(layer[0], layer[1], parts["box"], size * (1 - 2 * padding) * parts["fill"])
    out = np.zeros((size, size, 4), np.float32)
    shadow = Image.fromarray((mask * 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(size / 64))
    shadow = np.roll(np.asarray(shadow, np.float32) / 255, size // 90, axis=0)
    out = over(out, np.zeros((size, size, 3), np.float32), shadow * 0.22)
    top, bottom = tile_colours(mode, tint)
    out = over(out, vertical(size, top, bottom), mask)

    if depth:  # rgb holds the shade levels here
        level = sculpt(rgb[..., 0], alpha, False)
        out = relief(out, depth_ramp(mode, tint, level), alpha, mask, mode, tint)
    elif method == "whole":
        luma = (rgb @ LUMA)[..., None]
        if mode == "plain-dark":
            face = rgb * 0.78
        elif mode == "tinted-dark":
            face = tint["bright"] * (0.08 + 0.92 * luma)
        else:
            face = mix(tint["deep"], tint["spec"], luma[..., 0])
        out = over(out, face, mask * alpha)
    else:
        if mode == "plain-dark":
            face = accent_face(rgb, parts) if parts["brand"] else rgb
            out = over(out, face, alpha * mask)
        elif not layered:
            face = symbol_colour(mode, tint, tones(rgb, alpha, background_luma))
            face = face * vertical(size, np.float32(1.0), np.float32(0.93))[..., :1]
            out = over(out, face, alpha * mask)
        else:
            # Details lighter or darker than the rest keep their difference.
            level = 0.58 + (tones(rgb, alpha, background_luma) - 0.82) * 1.6
            level = sculpt(level, alpha, True)
            out = relief(out, depth_ramp(mode, tint, level), alpha, mask, mode, tint)

    # A thin highlight along the top edge of the tile.
    lowered = np.roll(mask, max(1, size // 170), axis=0)
    white = np.ones((size, size, 3), np.float32)
    if shine > 0 and fine:
        out = over(out, white, fine_light(mask, padding, radius, shine))
    elif shine > 0:  # no glint at all when it is switched off
        out = over(out, white, np.clip(mask - lowered, 0, 1) * 0.16)
        out = over(out, white, rim_light(mask, padding, radius, shine))
    return np.clip(out, 0, 1)


def render_app(image, mode, tint, padding=DEFAULT_PADDING, radius=DEFAULT_RADIUS,
               shine=DEFAULT_SHINE):
    """Returns (RGBA image, method): 'tile', 'shape' or 'whole'."""
    parts = prepare(image)
    return compose(parts, mode, tint, padding, radius, shine), parts["method"]


def render_folder(image, mode, tint, layered=True):
    """Folders and trash keep their shape, as on macOS; only the colour changes."""
    if mode == "plain-dark":
        return image, "original"
    luma = image[..., :3] @ LUMA
    solid = image[..., 3] > 0.5
    middle = float(np.median(luma[solid])) if solid.any() else 0.6
    shift = np.clip(luma - middle, -0.5, 0.5)
    base = {"tinted-dark": tint["mid"] * 0.85, "tinted-light-colour": tint["mid"],
            "tinted-light-pale": mix(tint["soft"], tint["mid"], 0.45)}[mode]
    face = np.where(shift[..., None] > 0, mix(base, tint["spec"], shift * 1.6),
                    base * (1 + shift[..., None] * 1.1))
    if not layered or mode != "tinted-dark":
        return np.dstack([np.clip(face, 0, 1), image[..., 3]]).astype(np.float32), "shape"
    sweep = np.linspace(0.28, -0.28, image.shape[0], dtype=np.float32)[:, None, None]
    face = np.where(sweep > 0, mix(face, tint["spec"], np.clip(sweep * 2, 0, 1)),
                    mix(face, tint["deep"] * 0.8, np.clip(-sweep * 1.6, 0, 1)))
    return np.dstack([np.clip(face, 0, 1), image[..., 3]]).astype(np.float32), "shape"


def render_trash(full, mode, tint, size=256):
    """Our own squared trash can, empty or full, as float RGBA."""
    white = np.ones(3, np.float32)
    grey = lambda value: np.array((value, value, value * 1.03), np.float32)
    base = {"plain-dark": grey(0.17),
            "tinted-dark": mix(grey(0.15), tint["mid"], 0.16),
            "tinted-light-colour": tint["mid"],
            "tinted-light-pale": mix(tint["soft"], tint["mid"], 0.45)}[mode]
    base = np.clip(base, 0, 1)
    if mode != "plain-dark":
        white = tint["spec"]
    light = lambda amount: tuple(float(c) for c in mix(base, white, amount))
    dark = lambda amount: tuple(float(c) for c in base * (1 - amount))
    inside = (dark(0.38), dark(0.12))
    body = (light(0.12), light(0.32), light(0.68))
    rim, gloss = light(0.82), 0.34
    if mode in ("plain-dark", "tinted-dark"):  # as dark as the app tiles
        top, bottom = tile_colours(mode, tint)
        floats = lambda colour: tuple(float(v) for v in np.clip(colour, 0, 1))
        inside = (floats(bottom * 0.6), floats(top * 0.8))
        tinted = mode == "tinted-dark"  # then the tint is on the rim
        # The same rising glow as the light bins, in dark colours.
        glow = tint["mid"] if tinted else np.full(3, 0.66, np.float32)
        body = tuple(floats(mix(bottom, glow, amount)) for amount in (0.08, 0.20, 0.45))
        rim, gloss = floats(tint["bright"]) if tinted else (0.52, 0.52, 0.55), 0.14
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
    c = cairo.Context(surface)
    c.scale(size / 256, size / 256)

    def mouth():  # a rounded square seen from a little above
        c.move_to(68, 52)
        c.line_to(188, 52)
        c.curve_to(208, 52, 218, 58, 216, 68)
        c.curve_to(214, 82, 204, 88, 184, 88)
        c.line_to(72, 88)
        c.curve_to(52, 88, 42, 82, 40, 68)
        c.curve_to(38, 58, 48, 52, 68, 52)
        c.close_path()

    def front():  # the near lip and the tapered body under it
        c.move_to(40, 68)
        c.curve_to(42, 82, 52, 88, 72, 88)
        c.line_to(184, 88)
        c.curve_to(204, 88, 214, 82, 216, 68)
        c.line_to(196, 214)
        c.curve_to(194, 230, 184, 238, 166, 238)
        c.line_to(90, 238)
        c.curve_to(72, 238, 62, 230, 60, 214)
        c.close_path()

    def fill(x0, y0, x1, y1, stops):
        ramp = cairo.LinearGradient(x0, y0, x1, y1)
        for at, colour, alpha in stops:
            ramp.add_color_stop_rgba(at, *colour, alpha)
        c.set_source(ramp)
        c.fill()

    mouth()  # the inside
    fill(0, 52, 0, 88, [(0, inside[0], 1), (1, inside[1], 1)])
    if full:  # crumpled paper, standing behind the near wall
        if mode == "plain-dark":
            papers = [(0.78, 0.78, 0.80), (0.80, 0.63, 0.24), (0.29, 0.53, 0.76), (0.58, 0.59, 0.62)]
        elif mode == "tinted-dark":  # the colours of the symbols on your tiles
            papers = [floats(mix(tint["bright"], tint["spec"], amount) * level)
                      for amount, level in ((0.45, 1.0), (0.0, 0.85), (0.0, 0.6), (0.15, 1.0))]
        else:
            papers = [light(0.93), light(0.45), dark(0.18), light(0.72)]
        for colour, points in zip(papers, (
                ((54, 90), (58, 62), (46, 50), (62, 40), (66, 27), (84, 34), (98, 28), (101, 44),
                 (114, 52), (104, 66), (108, 90)),
                ((90, 90), (96, 64), (86, 52), (100, 47), (108, 34), (122, 45), (139, 40), (135, 57),
                 (146, 66), (134, 90)),
                ((154, 90), (160, 64), (150, 47), (168, 43), (178, 27), (188, 38), (206, 38), (199, 53),
                 (209, 66), (198, 90)),
                ((116, 90), (122, 60), (114, 41), (133, 36), (141, 19), (156, 29), (174, 26), (172, 45),
                 (184, 55), (170, 68), (174, 90)))):
            c.move_to(*points[0])
            for point in points[1:]:
                c.line_to(*point)
            c.close_path()
            c.set_source_rgb(*colour)
            c.fill()
            # Creases: shaded facets around a middle point, so it looks crumpled.
            middle = [sum(p[i] for p in points) / len(points) for i in (0, 1)]
            for index in range(1, len(points) - 2, 2):
                c.move_to(*middle)
                c.line_to(*points[index])
                c.line_to(*points[index + 1])
                c.close_path()
                c.set_source_rgba(0, 0, 0, 0.07 + 0.04 * (index % 4))
                c.fill()
    alpha = 0.93 if full else 1.0  # the full one lets the paper show faintly
    front()
    fill(0, 72, 0, 238, [(0, body[0], alpha), (0.55, body[1], alpha), (1, body[2], 1)])
    front()  # round the sides off
    fill(40, 0, 216, 0, [(0, (1, 1, 1), gloss), (0.16, (1, 1, 1), 0.02),
                         (0.78, (0, 0, 0), 0.02), (1, (0, 0, 0), 0.20)])
    c.set_line_width(7)
    mouth()  # the whole rim when empty
    if full:  # the far side of the rim is behind the paper
        c.new_path()
        c.move_to(40, 68)
        c.curve_to(42, 82, 52, 88, 72, 88)
        c.line_to(184, 88)
        c.curve_to(204, 88, 214, 82, 216, 68)
    c.set_source_rgb(*rim)
    c.stroke()
    surface.flush()
    raw = np.frombuffer(bytes(surface.get_data()), np.uint8).reshape(size, size, 4)
    image = raw[..., [2, 1, 0, 3]].astype(np.float32) / 255
    image[..., :3] = np.clip(image[..., :3] / np.maximum(image[..., 3:], 1e-4), 0, 1)
    return image


def to_picture(image):
    return Image.fromarray((image * 255 + 0.5).astype(np.uint8), "RGBA")


# ------------------------------------------------------------ preview

SAMPLES = ["cutefish-terminal", "cutefish-filemanager", "cutefish-settings", "firefox-esr",
           "vesktop", "discord", "chromium", "brave-origin", "vlc",
           "onlyoffice-desktopeditors", "com.obsproject.Studio", "ente"]
SAMPLE_FOLDERS = ["folder-download", "user-trash"]


def preview(apps, folders, chain, tint, strength, padding, radius, shine, output):
    colours = shades(tint, strength)
    rows = []
    for ident in apps:
        name = desktop_icon(ident)
        path = find_icon(name, chain) if name else None
        if path:
            rows.append((ident, path, False))
    rows = rows[:10] + [(n, find_icon(n, chain), True) for n in folders]
    rows = [row for row in rows if row[1]]
    cell, label = 132, 230
    sheet = Image.new("RGB", (label + cell * 5, 30 + cell * len(rows)), (128, 128, 128))
    draw = ImageDraw.Draw(sheet)
    backgrounds = [(222, 224, 229), (30, 31, 36), (222, 224, 229), (222, 224, 229), (30, 31, 36)]
    for column, (title, shade) in enumerate(zip(("original",) + MODES, backgrounds)):
        x = label + column * cell
        draw.rectangle([x, 30, x + cell - 1, sheet.height], fill=shade)
        draw.text((x + 6, 10), title, fill="white")
    whole = []
    for index, (ident, path, is_folder) in enumerate(rows):
        image = load_icon(path)
        y = 30 + index * cell
        versions, method = [image], "?"
        for mode in MODES:
            if is_folder:
                result, method = render_folder(image, mode, colours)
                method = "shape"
            else:
                result, method = render_app(image, mode, colours, padding, radius, shine)
            versions.append(result)
        if method == "whole":
            whole.append(ident)
        draw.text((8, y + 52), ident[:34], fill="black")
        draw.text((8, y + 68), "method: " + method, fill="black")
        for column, version in enumerate(versions):
            small = to_picture(version).resize((112, 112), Image.LANCZOS)
            sheet.paste(small, (label + column * cell + 10, y + 10), small)
        print("%-28s %-6s %s" % (ident, method, path.replace(HOME, "~")))
    os.makedirs(os.path.dirname(output), exist_ok=True)
    sheet.save(output)
    return whole


def main():
    parser = argparse.ArgumentParser(description="Preview tinted icons; changes nothing.")
    parser.add_argument("apps", nargs="*", help="desktop ids to preview")
    parser.add_argument("--tint", help="#rrggbb; default comes from your wallpaper")
    parser.add_argument("--strength", type=float, default=1.0, help="0 to 1")
    parser.add_argument("--padding", type=float, default=DEFAULT_PADDING)
    parser.add_argument("--radius", type=float, default=DEFAULT_RADIUS)
    parser.add_argument("--shine", type=float, default=DEFAULT_SHINE, help="edge shine, 0 to 1")
    parser.add_argument("--theme", help="source icon theme; default is the active one")
    parser.add_argument("--output", default=HOME + "/Downloads/cutefish-tint-preview.png")
    args = parser.parse_args()
    theme = args.theme or appearance("iconTheme", "Cutefish")
    if theme.startswith("CutefishTint-"):
        main_group = read_ini(HOME + "/.local/share/icons/%s/index.theme" % theme)
        theme = main_group.get("Icon Theme", {}).get("Inherits", "Cutefish")
    if args.tint:
        try:
            tint, source = parse_colour(args.tint), "your --tint"
        except ValueError as error:
            parser.error(str(error))
    else:
        tint, source = wallpaper_tint()
    print("theme: %s   tint: #%02x%02x%02x from %s"
          % ((theme,) + tuple(round(c * 255) for c in tint) + (source,)))
    whole = preview(args.apps or SAMPLES, SAMPLE_FOLDERS, theme_chain(theme), tint,
                    min(max(args.strength, 0), 1), min(max(args.padding, 0), 0.2),
                    min(max(args.radius, 0), 0.5), min(max(args.shine, 0), 1), args.output)
    print("whole-icon fallback: " + (", ".join(whole) or "none"))
    print("preview: " + args.output.replace(HOME, "~"))


if __name__ == "__main__":
    main()
