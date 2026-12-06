"""Konfigurasi monitor dari environment dan .env lokal."""
import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_dotenv(path=ROOT / ".env"):
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))


@dataclass(frozen=True)
class Settings:
    clan_tag: str
    poll_seconds: int
    reminder_hours: float
    summary_enabled: bool = False

    @classmethod
    def from_env(cls):
        summary = os.environ.get("CWL_SUMMARY_ENABLED", "").strip().lower()
        return cls(
            clan_tag=os.environ.get("CLAN_TAG", "#2RVG8U0J0"),
            poll_seconds=int(os.environ.get("POLL_SECONDS", "600")),
            reminder_hours=float(os.environ.get("REMINDER_HOURS_BEFORE_END", "2")),
            summary_enabled=summary in {"1", "true", "yes", "on"},
        )
