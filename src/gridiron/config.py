"""Runtime configuration: pydantic-settings, one env prefix (GRIDIRON_).

Credentials live ONLY in the environment or the gitignored .env at the repo
root (see .env.example). Never write a credential into a tracked file.
"""
from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict

from gridiron.paths import REPO_ROOT


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="GRIDIRON_",
        env_file=str(REPO_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ESPN league auth (cookies). Kept for an ESPN league; NO code reads
    # them today — the league is on Sleeper and gridiron/espn.py was removed
    # as dead on 2026-10-01.
    espn_league_id: int | None = None
    espn_s2: str | None = None
    espn_swid: str | None = None

    # Sleeper needs no auth; just the league id if the league lives there.
    sleeper_league_id: str | None = None

    # The Odds API (free plan): read only by the prop collector,
    # scripts/ingest/pull_props.py, which never prints it.
    odds_api_key: str | None = None
    # OddsPapi (gridiron.oddspapi): historical player props. GitHub secret
    # GRIDIRON_ODDSPAPI_KEY; read only by scripts/ingest/backfill_oddspapi_props.py.
    oddspapi_key: str | None = None
    # ntfy.sh topic for the alert push (gridiron.alerts). Actions secret
    # GRIDIRON_NTFY_TOPIC; anyone who knows the topic can read the pushes, so
    # it is treated as a secret and never printed.
    ntfy_topic: str | None = None


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
