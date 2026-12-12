"""Client for the Clash of Clans API (via the royaleapi proxy)."""
import logging
import os
import time

import requests

log = logging.getLogger(__name__)


class ApiError(Exception):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


class AuthError(ApiError):
    pass


def _enc(tag):
    return tag.replace("#", "%23")


class CocClient:
    def __init__(self, token=None, base_url=None):
        self.token = token or os.environ.get("COC_API_TOKEN", "")
        self.base_url = (base_url or os.environ.get(
            "COC_BASE_URL", "https://cocproxy.royaleapi.dev/v1")).rstrip("/")
        if not self.token:
            raise ValueError("COC_API_TOKEN belum di-set di .env")
        self.session = requests.Session()
        self.session.headers.update({
            "Authorization": "Bearer " + self.token,
            "Accept": "application/json",
            "User-Agent": "coc-bot/2.0",
        })

    def _get(self, path):
        url = self.base_url + path
        last_exc = None
        for attempt in range(3):
            try:
                resp = self.session.get(url, timeout=30)
            except requests.RequestException as exc:
                last_exc = exc
                log.warning("API %s gagal (%s), retry %d/3", path, exc, attempt + 1)
                time.sleep(5 * (attempt + 1))
                continue
            if resp.status_code == 200:
                return resp.json()
            if resp.status_code == 404:
                return None
            if resp.status_code in (401, 403):
                raise AuthError(
                    f"CoC API menolak token (HTTP {resp.status_code})",
                    resp.status_code)
            if resp.status_code == 429:
                log.warning("API rate limit (429), tunggu 60 dtk")
                time.sleep(60)
                last_exc = ApiError("rate limited", 429)
                continue
            last_exc = ApiError(
                f"HTTP {resp.status_code}: {resp.text[:200]}",
                resp.status_code)
            log.warning("API %s -> HTTP %s, retry %d/3",
                        path, resp.status_code, attempt + 1)
            time.sleep(5 * (attempt + 1))
        raise last_exc if isinstance(last_exc, Exception) else ApiError(
            f"API gagal: {path}")

    def get_current_war(self, clan_tag):
        return self._get(f"/clans/{_enc(clan_tag)}/currentwar")

    def get_leaguegroup(self, clan_tag):
        return self._get(f"/clans/{_enc(clan_tag)}/currentwar/leaguegroup")

    def get_war(self, war_tag):
        return self._get(f"/clanwarleagues/wars/{_enc(war_tag)}")

    def get_raid_seasons(self, clan_tag):
        return self._get(f"/clans/{_enc(clan_tag)}/capitalraidseasons?limit=1")

    def get_clan(self, clan_tag):
        return self._get(f"/clans/{_enc(clan_tag)}")
