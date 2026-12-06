"""Konfigurasi Classic War dari environment."""
import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    clan_tags: tuple[str, ...]
    poll_seconds: int

    @classmethod
    def from_env(cls, *, default_clan_tag=""):
        raw_tags = (os.environ.get("CLASSIC_CLAN_TAGS", "").strip()
                    or os.environ.get("CLAN_TAG", "").strip()
                    or default_clan_tag)
        tags = dict.fromkeys(
            "#" + tag.strip().lstrip("#").upper()
            for tag in raw_tags.split(",") if tag.strip()
        )
        if not tags or "#" in tags:
            raise ValueError("Isi CLASSIC_CLAN_TAGS atau CLAN_TAG dengan tag klan.")
        poll_seconds = int(os.environ.get("POLL_SECONDS", "600"))
        if poll_seconds <= 0:
            raise ValueError("POLL_SECONDS harus lebih besar dari 0.")
        return cls(tuple(tags), poll_seconds)
