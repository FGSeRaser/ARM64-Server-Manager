"""Small charts as PNG with Pillow only (no matplotlib, runs fast on a phone)."""
import io

from PIL import Image, ImageDraw, ImageFont

from .i18n import T
from .util import fmt_short

BG = (20, 21, 24)
PANEL = (29, 30, 34)
GRID = (50, 52, 58)
TEXT = (235, 236, 240)
MUTED = (140, 143, 152)
PALETTE = [(102, 192, 244), (92, 184, 96), (238, 182, 64), (229, 83, 75), (178, 132, 230),
           (80, 210, 200), (240, 130, 180), (190, 190, 120)]


def _font(size: int, bold: bool = False):
    for path in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                 "/system/fonts/Roboto-Bold.ttf" if bold else "/system/fonts/Roboto-Regular.ttf",
                 "/data/data/com.termux/files/usr/share/fonts/TTF/DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _canvas(title: str, subtitle: str, width: int, height: int):
    img = Image.new("RGB", (width, height), BG)
    d = ImageDraw.Draw(img)
    d.text((28, 20), title, font=_font(30, True), fill=TEXT)
    if subtitle:
        d.text((30, 60), subtitle, font=_font(18), fill=MUTED)
    return img, d


def _png(img) -> io.BytesIO:
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    buf.seek(0)
    return buf


def bar_chart(title: str, labels, values, subtitle: str = "", highlight=None) -> io.BytesIO:
    """Horizontal bars, e.g. bear damage per player. highlight = index list in another color."""
    labels = list(labels)[:25]
    values = list(values)[:25]
    if isinstance(highlight, int):
        highlight = {highlight}
    highlight = set(highlight or ())
    row_h = 38
    width, height = 1100, 110 + row_h * max(1, len(values)) + 30
    img, d = _canvas(title, subtitle, width, height)
    top, left, right = 100, 300, width - 170
    maximum = max(values) if values and max(values) > 0 else 1
    font, small = _font(19), _font(18, True)
    for i, (label, value) in enumerate(zip(labels, values)):
        y = top + i * row_h
        d.text((28, y + 6), f"{i + 1:>2}.", font=font, fill=MUTED)
        name = label if len(label) <= 20 else label[:19] + "…"
        d.text((70, y + 6), name, font=font, fill=TEXT)
        bar = int((right - left) * value / maximum)
        color = PALETTE[2] if i in highlight else PALETTE[0]
        d.rounded_rectangle([left, y + 6, left + max(4, bar), y + row_h - 8], radius=5, fill=color)
        d.text((left + max(4, bar) + 10, y + 6), fmt_short(value), font=small, fill=TEXT)
    return _png(img)


def line_chart(title: str, series: dict, subtitle: str = "") -> io.BytesIO:
    """series = {name: [(label, value), ...]} – all series share the x labels of the first one."""
    width, height = 1100, 560
    img, d = _canvas(title, subtitle, width, height)
    left, top, right, bottom = 120, 110, width - 40, height - 110
    names = list(series)[:8]
    all_values = [v for n in names for _, v in series[n]]
    if not all_values:
        d.text((left, top + 40), T("Noch keine Daten", "No data yet"), font=_font(22), fill=MUTED)
        return _png(img)
    low, high = min(all_values), max(all_values)
    if high == low:
        high, low = high * 1.05 + 1, low * 0.95
    span = high - low
    small = _font(16)
    for i in range(5):
        y = bottom - (bottom - top) * i / 4
        d.line([left, y, right, y], fill=GRID, width=1)
        d.text((10, y - 10), fmt_short(low + span * i / 4), font=small, fill=MUTED)
    labels = [label for label, _ in series[names[0]]]
    count = max(len(series[n]) for n in names)
    step = (right - left) / max(1, count - 1)
    for i, label in enumerate(labels):
        if count <= 12 or i % max(1, count // 10) == 0:
            x = left + step * i
            d.text((x - 24, bottom + 10), str(label), font=small, fill=MUTED)
    for index, name in enumerate(names):
        color = PALETTE[index % len(PALETTE)]
        points = [(left + step * i, bottom - (bottom - top) * (v - low) / span) for i, (_, v) in enumerate(series[name])]
        if len(points) > 1:
            d.line(points, fill=color, width=4, joint="curve")
        for x, y in points:
            d.ellipse([x - 5, y - 5, x + 5, y + 5], fill=color)
        # Legend
        lx = left + (index % 4) * 240
        ly = height - 62 + (index // 4) * 26
        d.rounded_rectangle([lx, ly + 4, lx + 18, ly + 18], radius=4, fill=color)
        d.text((lx + 26, ly), name[:22], font=_font(17), fill=TEXT)
    return _png(img)
