# DND Session Scribe

A Discord bot for Dungeon Masters. It joins your D&D voice channel, records each
player on their own track, transcribes the session on your own PC, and has Claude
write a recap: a play-by-play, key moments, NPCs and places, open threads,
takeaways, DM notes and memorable quotes. Transcripts and recaps are saved on your
PC and (optionally) to Google Drive, one folder per campaign and session.

> **Status:** under active development. This README grows with each milestone.

## How it fits together

```
Discord voice ──► recorder (TypeScript)        ──► data/sessions/<id>/audio/<player>/*.ogg
                  /scribe start | stop | optin
                                                   │
                  scribe (Python)              ◄───┘
                  1. transcribe (Parakeet, local and free)
                  2. merge every player's lines by time, label by character
                  3. Claude writes the recap (hierarchical for long sessions)
                  4. update campaign memory (NPCs, places, quests, timeline)
                  5. save Markdown + JSON locally, copy to Google Drive
                  web UI at http://localhost:8000
```

**Why two languages?** Since March 2026 Discord encrypts all voice end to end
(the "DAVE" protocol). The official discord.js voice library can decrypt and record
it; the Python libraries can't yet in a released version. Everything else
(speech recognition, Claude, Drive, the UI) is Python. Docker runs both with one
command, so you never have to think about it.

## Repository layout

| Path | What's in it |
|---|---|
| `recorder/` | Discord bot: slash commands, opt-in, per-player recording |
| `scribe/` | Transcription, recap, campaign memory, Google Drive, web UI |
| `config/campaigns/` | One YAML file per campaign (players → characters) |
| `data/` | Recordings, transcripts and recaps (not committed) |
| `docs/` | Step-by-step guides (Discord bot, Google Drive) |
| `scripts/` | Setup and start scripts for Windows, macOS and Linux |

## Development

```bash
cd scribe
uv sync            # install Python deps into scribe/.venv
uv run pytest      # tests
uv run scribe doctor
```

## Credits

Speech recognition uses NVIDIA Parakeet TDT 0.6B v3 (CC-BY-4.0). See
[NOTICE.md](NOTICE.md).
