"""Schöne Bild-Karten (Willkommen, Rang) mit Pillow. von FGSeRaser – https://github.com/FGSeRaser"""
import io

import aiohttp
from PIL import Image, ImageDraw, ImageFont, ImageFilter

W, H = 934, 282


def font(size: int, bold: bool = False):
    for name in ("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf", "arial.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


async def avatar_image(url: str, size: int) -> Image.Image:
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(url, timeout=aiohttp.ClientTimeout(total=10)) as r:
                data = await r.read()
        img = Image.open(io.BytesIO(data)).convert("RGBA").resize((size, size))
    except Exception:
        img = Image.new("RGBA", (size, size), (88, 101, 242, 255))
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size, size), fill=255)
    img.putalpha(mask)
    return img


def background(c1=(30, 30, 46), c2=(59, 130, 246)) -> Image.Image:
    img = Image.new("RGB", (W, H), c1)
    d = ImageDraw.Draw(img)
    for x in range(W):
        t = x / W
        d.line([(x, 0), (x, H)], fill=tuple(int(c1[i] * (1 - t) + c2[i] * t * 0.55 + c1[i] * t * 0.45) for i in range(3)))
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse((W - 330, -120, W + 120, 330), fill=(*c2, 90))
    img.paste(glow.filter(ImageFilter.GaussianBlur(60)), (0, 0), glow.filter(ImageFilter.GaussianBlur(60)))
    return img.convert("RGBA")


async def welcome_card(name: str, avatar_url: str, server: str, count: int, de: bool) -> io.BytesIO:
    img = background((24, 24, 37), (34, 197, 94))
    d = ImageDraw.Draw(img)
    av = await avatar_image(avatar_url, 180)
    d.ellipse((46, 46, 234, 234), fill=(34, 197, 94))
    img.paste(av, (50, 50), av)
    d.text((270, 60), "WILLKOMMEN" if de else "WELCOME", font=font(34, True), fill=(134, 239, 172))
    d.text((270, 105), name[:22], font=font(56, True), fill=(255, 255, 255))
    d.text((270, 185), (f"auf {server}" if de else f"to {server}")[:40], font=font(28), fill=(203, 213, 225))
    d.text((270, 222), (f"Du bist Mitglied Nr. {count}" if de else f"You are member #{count}"), font=font(24), fill=(148, 163, 184))
    out = io.BytesIO()
    img.save(out, "PNG")
    out.seek(0)
    return out


async def rank_card(name: str, avatar_url: str, level: int, xp: int, need: int, total: int, rank: int, de: bool) -> io.BytesIO:
    img = background((24, 24, 37), (139, 92, 246))
    d = ImageDraw.Draw(img)
    av = await avatar_image(avatar_url, 180)
    d.ellipse((46, 46, 234, 234), fill=(139, 92, 246))
    img.paste(av, (50, 50), av)
    d.text((270, 50), name[:20], font=font(48, True), fill=(255, 255, 255))
    d.text((W - 300, 58), f"#{rank}", font=font(40, True), fill=(196, 181, 253))
    d.text((W - 190, 58), f"LVL {level}", font=font(40, True), fill=(255, 255, 255))
    x0, y0, x1, y1 = 270, 150, W - 50, 196
    d.rounded_rectangle((x0, y0, x1, y1), radius=23, fill=(55, 65, 81))
    frac = max(0.0, min(1.0, xp / need if need else 0))
    if frac > 0:
        d.rounded_rectangle((x0, y0, x0 + max(46, int((x1 - x0) * frac)), y1), radius=23, fill=(167, 139, 250))
    d.text((270, 212), f"{xp:,} / {need:,} XP".replace(",", "."), font=font(26), fill=(226, 232, 240))
    d.text((W - 320, 212), (f"Gesamt {total:,} XP" if de else f"Total {total:,} XP").replace(",", "."), font=font(24), fill=(148, 163, 184))
    out = io.BytesIO()
    img.save(out, "PNG")
    out.seek(0)
    return out
