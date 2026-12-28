"""
Where new gift codes come from without anyone posting them: public community lists of active
Whiteout Survival codes. Several sources, so one site being down does not matter.
by FGSeRaser – https://github.com/FGSeRaser
"""
import json
import logging
import re

import aiohttp

log_ = logging.getLogger("codequellen")

UA = {"user-agent": "WOS-State-Bot (github.com/FGSeRaser) – alliance gift code helper",
      "accept": "application/json, text/html;q=0.9"}
CODE_RE = re.compile(r"^[A-Za-z0-9]{5,24}$")


def looks_like_code(text: str) -> bool:
    text = (text or "").strip()
    return bool(CODE_RE.match(text)) and not text.isdigit() and any(c.isalpha() for c in text)


async def _get(session: aiohttp.ClientSession, url: str) -> str:
    async with session.get(url, headers=UA, timeout=aiohttp.ClientTimeout(total=20)) as resp:
        if resp.status != 200:
            raise RuntimeError(f"HTTP {resp.status}")
        return await resp.text()


async def from_wos_dev(session) -> set:
    """whiteoutsurvival.dev – JSON: {"codes": [{"code": "...", "isActive": true}, …]}"""
    data = json.loads(await _get(session, "https://whiteoutsurvival.dev/api/gift-codes"))
    items = data.get("codes", data) if isinstance(data, dict) else data
    out = set()
    for item in items or []:
        if isinstance(item, str):
            code, active = item, True
        else:
            code = item.get("code") or item.get("cdk") or item.get("name") or ""
            active = item.get("isActive", item.get("active", True)) and not item.get("expired", False)
        if active and looks_like_code(code):
            out.add(code.strip())
    return out


async def from_wosc(session) -> set:
    """whiteoutsurvival-community.com – active codes are listed in the page's JSON-LD (ItemList "Active …")."""
    html = await _get(session, "https://www.whiteoutsurvival-community.com/gift-codes.html")
    out = set()
    for block in re.findall(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', html, re.S | re.I):
        try:
            data = json.loads(block)
        except ValueError:
            continue
        for obj in (data if isinstance(data, list) else [data]):
            if not isinstance(obj, dict) or "itemListElement" not in obj:
                continue
            if "active" not in str(obj.get("name", "")).lower():
                continue
            for el in obj["itemListElement"]:
                code = el.get("name", "") if isinstance(el, dict) else ""
                if looks_like_code(code):
                    out.add(code.strip())
    return out


SOURCES = (("whiteoutsurvival.dev", from_wos_dev), ("whiteoutsurvival-community.com", from_wosc))


async def fetch_active() -> tuple:
    """Returns (codes, report) – report: source -> number of codes or error text."""
    codes, report = set(), {}
    async with aiohttp.ClientSession() as session:
        for name, func in SOURCES:
            try:
                found = await func(session)
                codes |= found
                report[name] = len(found)
            except Exception as error:
                report[name] = f"Fehler: {str(error)[:60]}"
                log_.warning("Code-Quelle %s: %s", name, error)
    return codes, report
