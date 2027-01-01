"""Render small in-game cards from the server owner's local WebP artwork."""
import math
import secrets
from functools import lru_cache
from io import BytesIO
from PIL import Image, ImageDraw

from fruit import ROOT, TIERS, CATALOG, rate, tier_rate
from market_chart import font

ASSETS = ROOT / "fruit_assets"
BG, ROW, TEXT, DIM, GOLD = "#0D1322", "#151F33", "#F5F7FD", "#A7B6D2", "#FFCB68"


def label(draw, x, y, value, size=22, color=TEXT, bold=False, align="l"):
    draw.text((x, y), str(value), color, font(size, bold), anchor=align+"m")


@lru_cache(maxsize=96)
def icon(name, size):
    try:
        with Image.open(ASSETS / (name + ".webp")) as src:
            im = src.convert("RGBA")
        im.thumbnail((size, size), Image.Resampling.LANCZOS)
        return im
    except OSError:
        im = Image.new("RGBA", (size, size))
        d = ImageDraw.Draw(im)
        d.ellipse((1, 1, size-2, size-2), fill="#33436B")
        label(d, size//2, size//2, name[0], size//2, GOLD, True, "m")
        return im


def place(canvas, name, x, y, size):
    im = icon(name, size)
    canvas.paste(im, (x-im.width//2, y-im.height//2), im)


def png(canvas):
    data = BytesIO()
    canvas.save(data, "PNG")
    return data.getvalue()


@lru_cache(maxsize=1)
def banner():
    im = Image.new("RGB", (880, 290), BG)
    d = ImageDraw.Draw(im)
    for radius in range(200, 0, -3):
        n = 200 - radius
        d.ellipse((678-radius,145-radius,678+radius,145+radius), fill=(13+n//4,19+n//5,34+n//2))
    place(im, "Common Chest", 678, 145, 268)
    label(d, 38, 42, "W I N G S B E A T    /    0 1", 20, GOLD, True)
    label(d, 35, 103, "Common Chest", 51, TEXT, True)
    label(d, 38, 161, "44 fruit   •   5 tier   •   Bộ sưu tập", 24, DIM)
    for i, name in enumerate(("Rocket", "Ice", "Ghost", "Portal", "Magma", "Spirit", "Kitsune")):
        place(im, name, 63+i*66, 232, 56)
    return png(im)


def table(title, names, stock=None):
    im = Image.new("RGB", (1050, 122+len(names)*78), BG)
    d = ImageDraw.Draw(im)
    label(d, 24, 32, title, 28, TEXT, True)
    columns = [(30,"FRUIT"), (355,"TIER"), (730,"TOKEN  /  TRÁI")]
    if stock is not None:
        columns += [(860,"TỔNG"), (1020,"CHỜ ĐỔI")]
    else:
        columns.append((1020, "COMMON CHEST"))
    for x, text in columns:
        label(d, x, 85, text, 17, DIM, True, "r" if x>400 else "l")
    for j, name in enumerate(names):
        fruit = CATALOG[name]
        y = 149 + 78*j
        ink = TIERS[fruit.tier]
        d.rounded_rectangle((15, y-35, 1035, y+35), 12, fill=ROW)
        d.rounded_rectangle((15, y-22, 20, y+22), 2, fill=ink)
        place(im, name, 58, y, 54)
        label(d, 100, y, name, 27, ink, True)
        label(d, 355, y, fruit.tier, 23, ink, True)
        label(d, 730, y, f"{fruit.score:,}".replace(",", "."), 22, GOLD, True, "r")
        if stock is not None:
            for x, qty in zip((860, 1020), stock[name]):
                label(d, x, y, qty, 20, TEXT if qty else DIM, True, "r")
        else:
            label(d, 1020, y, f"{rate(name):.5%}", 22, TEXT, True, "r")
    return png(im)


@lru_cache(maxsize=1)
def distribution():
    im = Image.new("RGB", (860, 452), BG)
    draw = ImageDraw.Draw(im)
    label(draw, 32, 40, "Common Chest", 30, TEXT, True)
    label(draw, 828, 40, f"{len(CATALOG)} mẫu", 25, GOLD, True, "r")
    for idx, (tier, ink) in enumerate(TIERS.items()):
        names = [n for n, f in CATALOG.items() if f.tier == tier]
        fraction = tier_rate(tier)
        mid = 112+idx*72
        place(im, names[0], 55, mid, 50)
        label(draw, 98, mid, tier, 26, ink, True)
        draw.rounded_rectangle((283, mid-7, 592, mid+7), 7, fill=ROW)
        draw.rounded_rectangle((283, mid-7, 283+round(309*fraction), mid+7), 7, fill=ink)
        label(draw, 685, mid, f"{len(names)} mẫu", 21, DIM, False, "r")
        label(draw, 828, mid, f"{fraction:.1%}", 27, TEXT, True, "r")
    return png(im)


@lru_cache(maxsize=1)
def backdrop():
    im = Image.new("RGB", (500, 310), BG)
    d = ImageDraw.Draw(im)
    for radius in range(154, 2, -2):
        v = 154 - radius
        d.ellipse((250-radius,135-radius,250+radius,135+radius),
                  fill=(13+v//4,19+v//4,34+v//2))
    return im


def frame(name, phase=0, progress=1.0):
    im = backdrop().copy()
    d = ImageDraw.Draw(im)
    tier = CATALOG[name].tier
    ink = TIERS[tier]
    for k in range(18):
        angle = 2 * math.pi * k / 18 + phase
        radius = 108 + (k % 3)*14
        x, y = 250+math.cos(angle)*radius, 126+math.sin(angle)*radius*.74
        size = 2+1.7*math.sin(3*angle)
        d.ellipse((x-size,y-size,x+size,y+size), fill=GOLD if k%2 else ink)
    place(im, name, 250, 125+round(9*math.sin(phase*4)), 174)
    label(d, 250, 236, name, 30, ink, True, "m")
    label(d, 250, 269, tier, 20, ink, True, "m")
    d.rounded_rectangle((35, 293, 465, 298), 2, fill=ROW)
    d.rounded_rectangle((35, 293, 35+round(430*progress), 298), 2, fill=GOLD)
    return im


@lru_cache(maxsize=44)
def showcase(name):
    return png(frame(name))


def animation():
    # Illustrations are independent of the item already saved in the inventory.
    sequence = secrets.SystemRandom().sample(tuple(CATALOG), 20)
    frames = [frame(sequence[t//2], math.pi*t/20, (t+1)/40).quantize(colors=128)
              for t in range(40)]
    data = BytesIO()
    frames[0].save(data, "GIF", save_all=True, append_images=frames[1:], duration=[120, 130]*20)
    return data.getvalue()
