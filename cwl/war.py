"""Helper payload dan waktu CWL, tanpa akses database atau jaringan sendiri."""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

WIB = ZoneInfo("Asia/Jakarta")


def parse_api_time(s):
    """'20261202T105301.000Z' -> datetime WIB."""
    if not s:
        return None
    for fmt in ("%Y%m%dT%H%M%S.%fZ", "%Y%m%dT%H%M%SZ"):
        try:
            return datetime.strptime(s, fmt).replace(
                tzinfo=timezone.utc).astimezone(WIB)
        except ValueError:
            continue
    return None


def sides(war, clan_tag):
    """(klan kita, lawan) — posisi clan/opponent di payload bisa tertukar."""
    if war.get("clan", {}).get("tag") == clan_tag:
        return war["clan"], war["opponent"]
    return war["opponent"], war["clan"]


def valid_war_tags(tags):
    return [tag for tag in tags if tag and tag != "#0"]


def find_clan_war(get_war, tags, clan_tag, *, known_tag=None):
    """Kembalikan (tag yang dipakai untuk fetch, payload) atau (None, None)."""
    if known_tag in tags:
        tags = (known_tag, *(tag for tag in tags if tag != known_tag))
    for tag in tags:
        war = get_war(tag)
        if not war:
            continue
        tags_here = {war.get("clan", {}).get("tag"),
                     war.get("opponent", {}).get("tag")}
        if clan_tag in tags_here:
            return tag, war
    return None, None
