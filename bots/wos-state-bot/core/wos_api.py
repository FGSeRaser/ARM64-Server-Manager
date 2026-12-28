"""
Gift code redemption over the official Whiteout Survival gift code site
(wos-giftcode.centurygame.com). Since 2026 the site needs the player ID plus the
state (kid); a lookup of player data by ID is no longer possible.
"""
import asyncio
import hashlib
import random
import time

import aiohttp

API_URL = "https://wos-giftcode-api.centurygame.com/api/gift_code"
SITE = "https://wos-giftcode.centurygame.com"
SECRET = "tB87#kPtkxqOS2"  # public value from the gift code website

# Result code -> (German, English, counts as done for this player)
RESULTS = {
    "SUCCESS": ("eingelöst", "redeemed", True),
    "RECEIVED": ("schon eingelöst", "already redeemed", True),
    "SAME_TYPE": ("gleicher Typ schon eingelöst", "same type already redeemed", True),
    "CDK_NOT_FOUND": ("Code unbekannt", "code not found", False),
    "TIME_ERROR": ("Code abgelaufen", "code expired", False),
    "USAGE_LIMIT": ("Code aufgebraucht", "code used up", False),
    "STOVE_LV": ("Ofenstufe zu niedrig", "furnace level too low", True),
    "VIP_LV": ("VIP/Aufladung zu niedrig", "VIP / purchase level too low", True),
    "STATE_MISMATCH": ("ID passt nicht zum Staat", "ID does not match the state", False),
    "NO_PLAYER": ("Spieler existiert nicht", "player does not exist", False),
    "RETRY": ("später erneut", "try again later", False),
    "SIGN_ERROR": ("Signatur-Fehler", "signature error", False),
    "UNKNOWN": ("unbekannte Antwort", "unknown answer", False),
    "NO_STATE": ("kein Staat hinterlegt", "no state set", False),
}


def result_text(status) -> str:
    from .i18n import T
    if status is None:
        return T("offen", "open")
    de, en, _ = RESULTS.get(status, (status, status, False))
    return T(de, en)


# These mean the code itself is unusable – stop the whole run
CODE_DEAD = {"CDK_NOT_FOUND", "TIME_ERROR", "USAGE_LIMIT"}


def _headers() -> dict:
    version = random.choice(range(128, 141))
    return {
        "accept": "application/json, text/plain, */*",
        "accept-encoding": "gzip, deflate",
        "accept-language": "de-DE,de;q=0.9,en;q=0.8",
        "content-type": "application/x-www-form-urlencoded",
        "origin": SITE,
        "referer": SITE + "/",
        "user-agent": f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                      f"Chrome/{version}.0.0.0 Safari/537.36",
    }


def sign(data: dict) -> dict:
    encoded = "&".join(f"{k}={data[k]}" for k in sorted(data))
    return {"sign": hashlib.md5(f"{encoded}{SECRET}".encode()).hexdigest(), **data}


def classify(http_status: int, body: dict) -> str:
    if http_status in (429, 500, 502, 503, 504):
        return "RETRY"
    msg = str(body.get("msg", "")).strip().strip(".").upper()
    err = body.get("err_code")
    if msg == "SUCCESS":
        return "SUCCESS"
    if err == 40008 or msg == "RECEIVED":
        return "RECEIVED"
    if err == 40011 or msg == "SAME TYPE EXCHANGE":
        return "SAME_TYPE"
    if err == 40014 or msg == "CDK NOT FOUND":
        return "CDK_NOT_FOUND"
    if err == 40007 or msg == "TIME ERROR":
        return "TIME_ERROR"
    if err == 40005 or msg == "USED":
        return "USAGE_LIMIT"
    if err == 40006:
        return "STOVE_LV"
    if err in (40017, 40018):
        return "VIP_LV"
    if err == 40020:
        return "STATE_MISMATCH"
    if err == 40001 and "NOT EXIST" in msg:
        return "NO_PLAYER"
    if err in (40004, 40019) or "TOO FREQUENT" in msg or "TIMEOUT" in msg:
        return "RETRY"
    if "SIGN" in msg:
        return "SIGN_ERROR"
    return "UNKNOWN"


class GiftClient:
    """One shared client: all redemptions run one after another to respect the rate limit."""

    def __init__(self, delay: float = 2.0):
        self.delay = delay
        self.lock = asyncio.Lock()
        self.pause_until = 0.0
        self.session = None

    async def _session(self) -> aiohttp.ClientSession:
        if self.session is None or self.session.closed:
            self.session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30))
        return self.session

    async def close(self) -> None:
        if self.session is not None:
            await self.session.close()

    async def redeem(self, fid: str, state: int, code: str) -> str:
        """Redeems one code for one player. Retries short throttles itself (max. 3 times)."""
        async with self.lock:
            for attempt in range(3):
                wait = self.pause_until - time.monotonic()
                if wait > 0:
                    await asyncio.sleep(wait)
                data = sign({"fid": str(fid), "cdk": code.strip(), "kid": str(state), "time": str(int(time.time()))})
                try:
                    session = await self._session()
                    async with session.post(API_URL, data=data, headers=_headers()) as resp:
                        status = resp.status
                        retry_after = resp.headers.get("Retry-After")
                        try:
                            body = await resp.json(content_type=None)
                        except Exception:
                            body = {}
                except (aiohttp.ClientError, asyncio.TimeoutError):
                    status, body, retry_after = 503, {}, None
                result = classify(status, body if isinstance(body, dict) else {})
                if result != "RETRY":
                    self.pause_until = time.monotonic() + self.delay
                    return result
                # Throttled: wait (server hint or 60 s, the usual per-ID cooldown)
                pause = 60.0
                try:
                    pause = max(5.0, float(retry_after)) if retry_after else pause
                except ValueError:
                    pass
                self.pause_until = time.monotonic() + pause
            return "RETRY"
