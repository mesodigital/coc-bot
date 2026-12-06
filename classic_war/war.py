"""Normalisasi payload Classic War."""
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from cwl.war import parse_api_time


@dataclass(frozen=True)
class War:
    state: str
    clan: dict
    opponent: dict
    team_size: int
    attacks_per_member: int
    preparation_start: Optional[datetime]
    starts_at: datetime
    ends_at: datetime

    @property
    def key(self):
        # Endpoint Classic War tidak memberikan war tag seperti CWL.
        return self.clan["tag"], self.opponent["tag"], self.starts_at

    @classmethod
    def from_payload(cls, payload, clan_tag):
        clan, opponent = payload["clan"], payload["opponent"]
        if opponent["tag"] == clan_tag:
            clan, opponent = opponent, clan
        if clan["tag"] != clan_tag:
            raise ValueError(f"Klan {clan_tag} tidak ditemukan di payload currentwar.")

        start = parse_api_time(payload.get("startTime"))
        end = parse_api_time(payload.get("endTime"))
        if start is None or end is None or end <= start:
            raise ValueError(f"Waktu Classic War {clan_tag} tidak valid.")
        return cls(payload["state"], clan, opponent, payload["teamSize"],
                   payload.get("attacksPerMember") or 2,
                   parse_api_time(payload.get("preparationStartTime")), start, end)
