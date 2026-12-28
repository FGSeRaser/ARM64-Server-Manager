"""Bot configuration from config.json (token and a few global options)."""
import json
import os

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# ARM64 Server Manager passes DATA_DIR (the bot's data/ folder – backed up and kept on updates)
DATA_DIR = os.environ.get("DATA_DIR") or os.path.join(BASE_DIR, "data")
CONFIG_PATH = os.path.join(DATA_DIR, "config.json")

AUTHOR = "FGSeRaser"
GITHUB = "https://github.com/FGSeRaser"
VERSION = "1.2.0"
BOT_NAME = "WOS State Bot (English Edition)"

DEFAULTS = {
    "token": "",
    "tesseract_cmd": "tesseract",
    "ocr_languages": "eng",
    "gift_delay_seconds": 2.0,
    "backup_keep_days": 14,
    "deepl_key": "",
}


def load() -> dict:
    """Reads config.json and creates it with defaults on the first start."""
    os.makedirs(DATA_DIR, exist_ok=True)
    if not os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(DEFAULTS, f, indent=2, ensure_ascii=False)
    with open(CONFIG_PATH, encoding="utf-8") as f:
        data = json.load(f)
    merged = {**DEFAULTS, **data}
    # The token can also come from the environment (e.g. for start scripts)
    # config.env (ARM64 Server Manager): TOKEN=…, DEEPL_KEY=…
    merged["token"] = (os.environ.get("TOKEN") or os.environ.get("WOS_BOT_TOKEN") or merged["token"]).strip()
    if os.environ.get("DEEPL_KEY"):
        merged["deepl_key"] = os.environ["DEEPL_KEY"].strip()
    return merged


CONFIG = load()
