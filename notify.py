"""Send WhatsApp messages via the Evolution API (server user sendiri)."""
import logging
import os

import requests

log = logging.getLogger(__name__)

# User-Agent browser wajib: server Evo di balik Cloudflare memblokir
# request dengan user-agent non-browser (error 1010).
BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")


def default_target():
    """Tujuan default: grup (GROUP_TARGET) bila diisi, kalau tidak DM (WA_TARGET)."""
    return os.environ.get("GROUP_TARGET", "") or os.environ.get("WA_TARGET", "")


def send_whatsapp(text, number=None):
    base = os.environ.get("EVO_BASE_URL", "").rstrip("/")
    key = os.environ.get("EVO_API_KEY", "")
    instance = os.environ.get("EVO_INSTANCE", "")
    number = number or default_target()
    if not (base and key and instance and number):
        raise ValueError("Konfigurasi Evolution API belum lengkap di .env")
    url = f"{base}/message/sendText/{instance}"
    resp = requests.post(url, headers={
        "apikey": key,
        "Content-Type": "application/json",
        "User-Agent": BROWSER_UA,
    }, json={"number": number, "text": text}, timeout=30)
    if resp.status_code not in (200, 201):
        raise RuntimeError(f"Evolution API HTTP {resp.status_code}: {resp.text[:300]}")
    return resp.json()
