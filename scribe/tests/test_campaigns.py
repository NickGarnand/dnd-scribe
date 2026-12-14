from __future__ import annotations

import pytest

from scribe.campaigns import Campaign, CampaignStore, Player, slugify
from scribe.errors import ConfigError

DM = "111111111111111111"
SAM = "222222222222222222"


def make_campaign() -> Campaign:
    return Campaign(
        name="Curse of Strahd!",
        dm={"discord_id": DM, "name": "Nick"},
        players=[Player(discord_id=SAM, name="Sam", character="Ireena")],
        vocabulary=["Strahd"],
    )


def test_slugify():
    assert slugify("Curse of Strahd!") == "curse-of-strahd"
    assert slugify("!!!") == "campaign"


def test_speaker_labels():
    c = make_campaign()
    assert c.speaker_label(DM) == "DM"
    assert c.speaker_label(SAM) == "Ireena"
    assert c.player_name(SAM) == "Sam"
    assert c.speaker_label("999999999999999999", "Guest") == "Guest"


def test_save_and_load_roundtrip(tmp_path):
    store = CampaignStore(tmp_path)
    saved = store.save(make_campaign())
    assert saved.slug == "curse-of-strahd"
    loaded = store.get("curse-of-strahd")
    assert loaded.players[0].character == "Ireena"
    assert loaded.dm.discord_id == DM
    assert [c.slug for c in store.list()] == ["curse-of-strahd"]


def test_numeric_ids_are_accepted_as_strings():
    c = Campaign.model_validate(
        {"name": "x", "players": [{"discord_id": 222222222222222222, "name": "a"}]}
    )
    assert c.players[0].discord_id == "222222222222222222"


def test_bad_discord_id_has_friendly_message(tmp_path):
    (tmp_path / "bad.yaml").write_text("name: Bad\nplayers:\n  - discord_id: sam\n    name: Sam\n")
    with pytest.raises(ConfigError) as err:
        CampaignStore(tmp_path).get("bad")
    assert "players.0.discord_id" in err.value.problem


def test_broken_file_does_not_hide_others(tmp_path):
    store = CampaignStore(tmp_path)
    store.save(make_campaign())
    (tmp_path / "broken.yaml").write_text("name: [unclosed")
    assert [c.slug for c in store.list()] == ["curse-of-strahd"]


def test_example_campaign_is_valid():
    from pathlib import Path

    import yaml

    example = Path(__file__).resolve().parents[2] / "config" / "campaigns" / "_example.yaml"
    Campaign.model_validate(yaml.safe_load(example.read_text()))


def test_path_traversal_rejected(tmp_path):
    with pytest.raises(ConfigError):
        CampaignStore(tmp_path).get("../secrets")


def test_blank_drive_folder_is_none(monkeypatch):
    from scribe.config import Settings

    monkeypatch.setenv("DRIVE_FOLDER_PATH", "")
    assert Settings(_env_file=None).drive_folder_path is None
