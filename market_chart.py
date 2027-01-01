"""Render the fictional market's quarterly candlesticks as Discord attachments."""
from functools import lru_cache
from io import BytesIO
from math import ceil, floor, log10

from PIL import Image, ImageDraw, ImageFont

from market import COMPANIES, PERIOD, candles, change, label, period_start

WIDTH = 1200
BASE, BAND, GRID = "#0D131F", "#151E2E", "#293648"
WHITE, MUTED, ACCENT = "#F0F5FF", "#A8B8CE", "#84B4FF"
UP, DOWN, FLAT = "#32DB9C", "#FF6375", "#FFD05D"


def color(bar):
    return UP if bar.close > bar.open else DOWN if bar.close < bar.open else FLAT


@lru_cache(maxsize=40)
def font(size, bold):
    # Windows first. DejaVu Sans is a portable fallback with Vietnamese glyphs.
    for name in (("segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf") if bold else
                 ("segoeui.ttf", "arial.ttf", "DejaVuSans.ttf")):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    raise OSError("Install Segoe UI or DejaVu Sans to render market charts")


def text(draw, x, y, value, size, fill=WHITE, *, bold=False, align="l"):
    draw.text((x, y), str(value), font=font(size, bold), fill=fill, anchor=align + "m")


def scale(bottom, top, low, high):
    def pixel(price):
        return round(bottom - (price - low) * (bottom - top) / max(1, high - low))
    return pixel


def draw_bar(draw, bar, x, y, width, wick):
    ink = color(bar)
    draw.line((x, y(bar.high), x, y(bar.low)), fill=ink, width=wick)
    first, last = sorted((y(bar.open), y(bar.close)))
    if last - first < wick:
        first = (last + first - wick) // 2
        last = first + wick
    draw.rectangle((x - width // 2, first, x + width // 2, last), fill=ink)


def percent(q, code):
    return f"{change(q, code):+.2f}%".replace(".", ",")


def legend(draw, y):
    for x, name, ink in [(44, "Tăng", UP), (222, "Giảm", DOWN), (407, "Đi ngang", FLAT)]:
        draw.rounded_rectangle((x, y-12, x+23, y+12), 5, ink)
        text(draw, x+37, y, name, 30, MUTED)
    text(draw, WIDTH-44, y, f"Giờ Việt Nam  •  Cập nhật mỗi {PERIOD // 60} phút", 30, MUTED, align="r")


def overview(q, selected):
    row_height = 194
    image = Image.new("RGB", (WIDTH, 94 + len(COMPANIES) * row_height + 92), BASE)
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, WIDTH, 93), fill=BAND)
    text(draw, 44, 46, "MÃ", 30, MUTED, bold=True)
    text(draw, 365, 46, "GIÁ", 30, MUTED, bold=True, align="r")
    text(draw, 579, 46, "Δ QUÝ", 30, MUTED, bold=True, align="r")
    text(draw, 886, 46, "12 QUÝ GẦN NHẤT", 30, MUTED, bold=True, align="m")
    for index, (code, company) in enumerate(COMPANIES.items()):
        top = 94 + index * row_height
        mid = top + row_height // 2
        bars = candles(q, code)
        if code == selected:
            draw.rectangle((0, top, WIDTH, top+row_height-1), fill="#16253C")
            draw.rectangle((0, top, 8, top+row_height-1), fill=ACCENT)
        text(draw, 44, mid-21, code, 39, ACCENT if code == selected else WHITE, bold=True)
        text(draw, 44, mid+32, company.industry, 30, MUTED)
        text(draw, 365, mid-2, bars[-1].close, 51, bold=True, align="r")
        text(draw, 579, mid-2, percent(q, code), 40, color(bars[-1]), bold=True, align="r")
        y = scale(top+row_height-21, top+22, min(b.low for b in bars), max(b.high for b in bars))
        for k in (0, 4, 8, 12):
            x = 616 + k * 45
            draw.line((x, top+16, x, top+row_height-16), fill=GRID, width=2)
        for k, bar in enumerate(bars):
            draw_bar(draw, bar, 638 + k * 45, y, 23, 4)
        draw.line((0, top+row_height-1, WIDTH, top+row_height-1), fill=GRID, width=2)
    legend(draw, image.height - 46)
    return image


def ticks(low, high):
    raw = max(1, (high - low) / 5)
    power = 10 ** floor(log10(raw))
    step = next(round(n * power) for n in (1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10) if n * power >= raw)
    return range(ceil(low / step) * step, high + 1, step)


def detail(q, code, focus):
    bars = candles(q, code)
    chosen = bars[focus]
    image = Image.new("RGB", (WIDTH, 934), BASE)
    draw = ImageDraw.Draw(image)
    text(draw, 42, 55, code, 53, WHITE, bold=True)
    text(draw, 375, 57, COMPANIES[code].industry, 36, MUTED)
    text(draw, 905, 55, bars[-1].close, 52, WHITE, align="r", bold=True)
    text(draw, 1156, 55, percent(q, code), 45, color(bars[-1]), align="r", bold=True)
    draw.rectangle((0, 112, WIDTH, 195), fill=BAND)
    text(draw, 40, 151, label(chosen.period), 29, ACCENT, bold=True)
    for x, field, price in [(273, "Mở", chosen.open), (485, "Cao", chosen.high),
                            (699, "Thấp", chosen.low), (936, "Đóng", chosen.close)]:
        text(draw, x, 152, field, 31, MUTED)
        offset = draw.textlength(field, font=font(31, False))
        text(draw, x+offset+16, 152, price, 38, color(chosen), bold=True)
    left, top, bottom, gap = 38, 220, 719, 85
    right = left + gap * len(bars)
    low, high = min(b.low for b in bars), max(b.high for b in bars)
    y = scale(bottom-33, top+33, low, high)
    last_y = y(bars[-1].close)
    center = left + gap * focus + gap // 2
    draw.rounded_rectangle((center-37, top, center+37, bottom), 8, fill="#1B2B43")
    for tick in ticks(low, high):
        pos = y(tick)
        if abs(pos - last_y) > 49:
            draw.line((left, pos, right, pos), fill=GRID, width=2)
            text(draw, 1126, pos, tick, 32, MUTED, align="m")
    # Group candle opening times by local calendar day.
    dates = {}
    for index, bar in enumerate(bars):
        day = period_start(bar.period)
        x = left + gap * index
        dates.setdefault(day.strftime("%d/%m"), []).append(x + gap//2)
        if day.hour == day.minute == 0 and index:
            draw.line((x, top, x, 818), fill=GRID, width=2)
        text(draw, x+gap//2, 752, day.strftime("%H:%M"), 25,
             ACCENT if index == focus else MUTED, align="m", bold=index == focus)
    for date, xs in dates.items():
        text(draw, (xs[0]+xs[-1])//2, 797, date, 29, WHITE, bold=True, align="m")
    ink = color(bars[-1])
    for x in range(left, right, 18):
        draw.line((x, last_y, x+8, last_y), fill=ink, width=2)
    for index, bar in enumerate(bars):
        draw_bar(draw, bar, left+index*gap+gap//2, y, 41, 5)
    draw.rounded_rectangle((right+10, last_y-26, WIDTH-16, last_y+26), 8, fill=ink)
    text(draw, 1126, last_y-1, bars[-1].close, 34, BASE, bold=True, align="m")
    draw.line((0, 841, WIDTH, 841), fill=GRID, width=2)
    legend(draw, 886)
    return image


@lru_cache(maxsize=64)
def chart_png(q, code, page, focus=11):
    """Cache only public PNG bytes, never Discord streams or portfolio data."""
    image = overview(q, code) if page == "board" else detail(q, code, focus)
    output = BytesIO()
    image.save(output, "PNG", compress_level=3)
    return output.getvalue()
