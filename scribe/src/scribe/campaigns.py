"""Per-campaign configuration: who is at the table and what their characters are called.

Each campaign is one YAML file in ``config/campaigns/<slug>.yaml``. The DM edits it
in the web UI (or by hand). The recorder reads the same file to know which Discord
server a campaign belongs to and who must never be recorded.

Example::

    name: Curse of Strahd
    discord:
      guild_id: "123456789012345678"
      voice_channel_id: "234567890123456789"   # optional
    dm:
      discord_id: "111111111111111111"
      name: Nick
    players:
      - discord_id: "222222222222222222"
        name: Sam
        character: Ireena Kolyana
    excluded: []            # Discord ids that are never recorded
    vocabulary: [Strahd, Barovia, Vallaki]
    language: en
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

import yaml
from pydantic import BaseModel, Field, ValidationError, field_validator

from scribe.errors import ConfigError

log = logging.getLogger(__name__)

_SLUG_RE = re.compile(r"[^a-z0-9]+")
# Discord snowflakes are 17-20 digit integers. We store them as strings because
# YAML/JSON numbers lose precision above 2^53 in many tools (including JavaScript).
_SNOWFLAKE_RE = re.compile(r"^\d{15,22}$")


def slugify(name: str) -> str:
    slug = _SLUG_RE.sub("-", name.lower()).strip("-")
    return slug or "campaign"


def _snowflake(value: object) -> str:
    text = str(value).strip()
    if not _SNOWFLAKE_RE.match(text):
        raise ValueError(
            f"'{text}' is not a Discord ID. In Discord, turn on Developer Mode "
            "(Settings > Advanced), then right-click the user or server and choose 'Copy ID'."
        )
    return text


class DiscordBinding(BaseModel):
    guild_id: str | None = None
    voice_channel_id: str | None = None
    text_channel_id: str | None = None

    @field_validator("guild_id", "voice_channel_id", "text_channel_id", mode="before")
    @classmethod
    def _ids(cls, value: object) -> str | None:
        return None if value in (None, "") else _snowflake(value)


class DungeonMaster(BaseModel):
    discord_id: str | None = None
    name: str = "DM"

    @field_validator("discord_id", mode="before")
    @classmethod
    def _id(cls, value: object) -> str | None:
        return None if value in (None, "") else _snowflake(value)


class Player(BaseModel):
    discord_id: str
    name: str
    character: str | None = None

    @field_validator("discord_id", mode="before")
    @classmethod
    def _id(cls, value: object) -> str:
        return _snowflake(value)


class Campaign(BaseModel):
    """One campaign. ``slug`` comes from the file name and is not stored in the file."""

    slug: str = Field(default="", exclude=True)
    name: str
    discord: DiscordBinding = Field(default_factory=DiscordBinding)
    dm: DungeonMaster = Field(default_factory=DungeonMaster)
    players: list[Player] = Field(default_factory=list)
    excluded: list[str] = Field(default_factory=list)
    vocabulary: list[str] = Field(default_factory=list)
    language: str | None = "en"

    @field_validator("excluded", mode="before")
    @classmethod
    def _excluded(cls, value: object) -> list[str]:
        return [_snowflake(v) for v in (value or [])]  # type: ignore[union-attr]

    # --- Speaker labels ------------------------------------------------------
    def speaker_label(self, discord_id: str, fallback_name: str | None = None) -> str:
        """The label used in transcripts: "DM", the character name, or the Discord name.

        The DM is always "DM" so recaps read naturally ("DM: The door creaks open").
        Players show as their character, because that's who is acting in the story.
        """
        if self.dm.discord_id and discord_id == self.dm.discord_id:
            return "DM"
        for player in self.players:
            if player.discord_id == discord_id:
                return player.character or player.name
        return fallback_name or f"Unknown ({discord_id[-4:]})"

    def player_name(self, discord_id: str, fallback_name: str | None = None) -> str:
        if self.dm.discord_id and discord_id == self.dm.discord_id:
            return self.dm.name
        for player in self.players:
            if player.discord_id == discord_id:
                return player.name
        return fallback_name or discord_id

    def is_excluded(self, discord_id: str) -> bool:
        return discord_id in self.excluded


class CampaignStore:
    """Load and save campaign YAML files."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory

    def _path(self, slug: str) -> Path:
        if slugify(slug) != slug:
            raise ConfigError(f"'{slug}' is not a valid campaign id.")
        return self.directory / f"{slug}.yaml"

    def list(self) -> list[Campaign]:
        if not self.directory.exists():
            return []
        campaigns = []
        for path in sorted(self.directory.glob("*.yaml")):
            if path.name.startswith("_"):  # _example.yaml etc. are templates
                continue
            try:
                campaigns.append(self._load_path(path))
            except ConfigError as exc:
                # One broken file must not hide every other campaign from the UI.
                log.error("Skipping campaign file %s: %s", path.name, exc.friendly())
        return campaigns

    def get(self, slug: str) -> Campaign:
        path = self._path(slug)
        if not path.exists():
            raise ConfigError(
                f"There is no campaign called '{slug}'.",
                f"Create it in the web UI under Campaigns, or add config/campaigns/{slug}.yaml.",
            )
        return self._load_path(path)

    def save(self, campaign: Campaign) -> Campaign:
        if not campaign.slug:
            campaign.slug = slugify(campaign.name)
        path = self._path(campaign.slug)
        self.directory.mkdir(parents=True, exist_ok=True)
        data = campaign.model_dump(mode="json", exclude_none=False)
        tmp = path.with_suffix(".yaml.tmp")
        tmp.write_text(
            "# Edited by DND Session Scribe. You can also edit this file by hand.\n"
            + yaml.safe_dump(data, sort_keys=False, allow_unicode=True),
            encoding="utf-8",
        )
        tmp.replace(path)
        return campaign

    def _load_path(self, path: Path) -> Campaign:
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as exc:
            raise ConfigError(
                f"The campaign file {path.name} has a formatting mistake: {exc}",
                "Check the indentation near the line mentioned, or recreate the campaign "
                "in the web UI.",
            ) from exc
        try:
            campaign = Campaign.model_validate(raw)
        except ValidationError as exc:
            first = exc.errors()[0]
            where = ".".join(str(p) for p in first["loc"])
            raise ConfigError(
                f"The campaign file {path.name} has a problem in '{where}': {first['msg']}",
                "Fix that field in the web UI or in the file.",
            ) from exc
        campaign.slug = path.stem
        return campaign
