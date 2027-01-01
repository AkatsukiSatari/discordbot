"""Render small in-game cards from the server owner's local WebP artwork."""
import math
from functools import lru_cache
from io import BytesIO
from PIL import Image, ImageDraw

from fruit import ROOT, TIERS, CATALOG, money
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
    for i, name in enumerate(n for n, f in CATALOG.items() if f.tier == "Common"):
        place(im, name, 63+i*66, 232, 56)
    return png(im)


def table(title, names, stock=None):
    im = Image.new("RGB", (1050, 122+len(names)*78), BG)
    d = ImageDraw.Draw(im)
    label(d, 24, 32, title, 28, TEXT, True)
    columns = [(30,"FRUIT"), (355,"TIER"), (730,"GIÁ TRỊ  /  TRÁI")]
    if stock is not None:
        columns += [(813,"TỔNG"), (915,"RAO BÁN"), (1020,"ĐỔI")]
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
        label(d, 730, y, money(fruit.price), 22, GOLD, True, "r")
        if stock is not None:
            for x, qty in zip((813, 915, 1020), stock[name]):
                label(d, x, y, qty, 20, TEXT if qty else DIM, True, "r")
    return png(im)


@lru_cache(maxsize=1)
def distribution():
    im = Image.new("RGB", (860, 452), BG)
    draw = ImageDraw.Draw(im)
    label(draw, 32, 40, "Bộ sưu tập", 30, TEXT, True)
    label(draw, 828, 40, f"{len(CATALOG)} mẫu", 25, GOLD, True, "r")
    for idx, (tier, ink) in enumerate(TIERS.items()):
        names = [n for n, f in CATALOG.items() if f.tier == tier]
        fraction = len(names)/len(CATALOG)
        mid = 112+idx*72
        place(im, names[0], 55, mid, 50)
        label(draw, 98, mid, tier, 26, ink, True)
        draw.rounded_rectangle((283, mid-7, 592, mid+7), 7, fill=ROW)
        draw.rounded_rectangle((283, mid-7, 283+round(309*fraction), mid+7), 7, fill=ink)
        label(draw, 685, mid, f"{len(names)} mẫu", 21, DIM, False, "r")
        label(draw, 828, mid, f"{fraction:.1%}", 27, TEXT, True, "r")
    return png(im)


@lru_cache(maxsize=7)
def showcase(name):
    """Animated illustration only. No inventory, purchases or rewards."""
    frames = []
    for t in range(24):
        a = 2 * math.pi * t / 24
        im = Image.new("RGB", (500, 292), BG)
        d = ImageDraw.Draw(im)
        for radius in range(133, 2, -4):
            v = 133 - radius
            d.ellipse((250-radius,132-radius,250+radius,132+radius),
                      fill=(13+v//3,19+v//3,34+v//2))
        for k in range(16):
            angle = 2 * math.pi * k / 16 + a
            r = 92 + (k%3)*13
            x, y = 250+math.cos(angle)*r, 127+math.sin(angle)*r*.83
            size = 2+2*math.sin(3*angle)
            d.ellipse((x-size,y-size,x+size,y+size), fill=GOLD if k%2 else DIM)
        place(im, name, 250, 126+round(7*math.sin(a)), 140)
        ink = TIERS[CATALOG[name].tier]
        label(d, 250, 234, name, 29, ink, True, "m")
        label(d, 250, 268, CATALOG[name].tier, 19, ink, True, "m")
        frames.append(im)
    data = BytesIO()
    frames[0].save(data, "GIF", save_all=True, append_images=frames[1:], duration=70, loop=0)
    return data.getvalue()
