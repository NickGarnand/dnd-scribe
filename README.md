# 📜 DND Session Scribe

**Your table talks. Scribe takes the notes.**

Scribe is a Discord bot for Dungeon Masters. It joins your D&D voice channel, records
each player on their own track, turns the audio into a transcript on your own PC, and
has Claude write a recap of the session:

1. **Session header**: campaign, session number, date, and who played whom
2. **Play-by-play**, in order and tagged by character
3. **Key moments**: fights, big decisions, loot and XP
4. **NPCs met and places visited**
5. **Open threads**, hooks and follow-ups
6. **Takeaways**
7. **DM notes**: pacing, who was engaged, rulings to look up, prep ideas
8. **Memorable quotes**

Scribe also keeps a **campaign memory** (NPCs, places, quests and a timeline) that
grows every session and helps the next recap. Everything is saved on your PC as
Markdown and JSON, and can be copied to **Google Drive** with a folder per campaign
and session. You drive it all from a simple web page with big buttons, or from
`/scribe` commands in Discord.

---

## Contents

- [What you need](#what-you-need)
- [Install](#install) (Windows, Mac/Linux, Docker)
- [Using Scribe](#using-scribe)
- [Privacy](#privacy)
- [Costs](#costs)
- [Troubleshooting](#troubleshooting)
- [How it works](#how-it-works) (for the curious)
- [For developers](#for-developers)
- [Credits](#credits)

---

## What you need

| | Why | Where to get it |
|---|---|---|
| A Discord bot | To join voice and record | Free, 5 minutes: [docs/discord-setup.md](docs/discord-setup.md) |
| An Anthropic API key | Claude writes the recaps | <https://console.anthropic.com/settings/keys> |
| A PC with 8 GB+ RAM | Speech recognition runs locally | Windows 10/11, macOS 13+ or Linux. No graphics card needed. |
| Google Drive (optional) | Recaps in the cloud | [docs/google-drive.md](docs/google-drive.md) |

About **3 GB of disk** for the program and speech model, plus about **250 MB per hour**
of recorded session.

---

## Install

First, download Scribe: on the GitHub page click **Code → Download ZIP** and unzip
it somewhere easy, like your Documents folder. (Or `git clone` it if you know Git.)

Have your **Discord bot token**, **Application ID** and **Anthropic API key** ready.
The setup asks for them, stores them in a private `.env` file on your PC, and never
uploads them anywhere else.

### 🪟 Windows

1. Double-click **`Setup.bat`**.
   If Windows says "Windows protected your PC", click **More info → Run anyway**.
2. Answer the questions. Setup installs what it needs (Python via `uv`, and Node.js
   via `winget` if missing) and checks everything.
3. At the end it prints an **invite link**. Open it to add the bot to your server.
4. From then on, double-click **`Start.bat`**. Your browser opens Scribe at
   <http://localhost:8000>.

### 🍎 Mac and 🐧 Linux

Open **Terminal** in the Scribe folder and run:

```bash
./scripts/setup.sh     # once
./scripts/start.sh     # every game night
```

On a Mac, setup finds **Google Drive for Desktop** by itself and offers to save
recaps there.

### 🐳 Docker (any OS, or a server)

If Docker is installed and running, the setup scripts use it automatically. To do it
by hand:

```bash
cp .env.example .env        # then fill in the values (comments explain each one)
docker compose up -d --build
docker compose exec scribe scribe doctor   # checks your setup
```

Open <http://localhost:8000>. Recordings and recaps live in `./data`, campaign
settings in `./config`, so you can move the folder to another machine as is.

> **The first transcription downloads the speech model (about 650 MB).** It takes a
> few minutes once, then it's cached.

---

## Using Scribe

### 1. Create a campaign

In the web UI, open **Campaigns → New campaign**. Pick your Discord server and voice
channel, then add the DM and each player with their **character name**. Transcripts
then read `Ireena: I don't trust him.` instead of a Discord username, and the DM shows
up as **DM**.

Add tricky names (Strahd, Barovia, Vallaki…) under **Vocabulary** so recaps spell them
right. Prefer files? See [config/campaigns/_example.yaml](config/campaigns/_example.yaml).

### 2. Players opt in (once)

Nobody is recorded until they agree. The first time you start a session, the bot posts
a message with **✅ Record me** and **🚫 Don't record me** buttons. Players can also type
`/scribe optin` or `/scribe optout` at any time. The choice is remembered per server.

### 3. Record

| In the web UI | In Discord | What happens |
|---|---|---|
| **⏺ Start recording** | `/scribe start` | Bot joins your voice channel and announces it's recording |
| (live view) | `/scribe status` | Who's being recorded, for how long |
| **⏹ Stop** | `/scribe stop` | Bot announces the stop, leaves, and processing starts |

If the bot or your PC crashes mid-session, the audio recorded so far is kept and
Scribe processes it the next time it starts.

### 4. Read the recap

Processing runs on its own: transcription first (roughly 5 to 15 minutes for a
4-hour session on a modern CPU), then Claude writes the recap (a minute or two).
The session page shows each step. When it's done you get the recap, the full
transcript, and buttons to download or open the Drive folder.

- **↻ Process again** picks up where a failed run stopped (nothing is redone twice).
- **✎ Rewrite recap** asks Claude again, for example after you fix character names.
- **🗑 Delete** removes the session's audio, transcript and recap from your PC after
  you confirm. The Google Drive copy is kept unless you tick "Also delete it from
  Google Drive" (it then goes to Drive's Trash for 30 days). Its timeline entry, and
  anything only that session added, is removed from the campaign memory. Deleting
  the latest session frees its number, so the next recording reuses it.

### Where files go

```
data/
├── sessions/<session>/            raw audio, transcript and recap for each session
└── library/DND Session Scribe/    the tidy copy, the same as what goes to Drive
    └── Curse of Strahd/
        ├── Campaign memory.md
        └── Session 12 - 2026-12-14 - The Vallaki Festival/
            ├── Recap.md
            ├── Transcript.md
            ├── recap.json
            └── transcript.json
```

---

## Privacy

Recording people is a big deal, so Scribe is built to be upfront about it:

- **Announcements.** The bot posts in chat when recording starts and stops.
- **Opt-in only.** Anyone who hasn't opted in is never recorded, not even briefly.
- **Opt out any time.** `/scribe optout` stops recording that person immediately and
  deletes their audio from the session in progress.
- **Exclusions.** List Discord IDs under **Excluded** in a campaign (a spectator, a
  music bot) and they are never recorded, even if they opt in.
- **Audio stays on your PC.** Speech recognition runs locally. Audio is never uploaded.
- **What leaves your PC:** the **transcript text** goes to Anthropic so Claude can
  write the recap ([Anthropic's privacy policy](https://www.anthropic.com/legal/privacy)).
  If you turn on Google Drive, the transcript and recap are copied there.

Tell your players before the first session, and check the recording laws where you
and they live.

---

## Costs

- **Scribe, speech recognition, Discord:** free.
- **Claude:** you pay Anthropic per use. A 4-hour session is roughly 60,000 to 80,000
  words of transcript, which typically costs **well under a dollar** to recap with
  Claude Sonnet. Check current prices at <https://www.anthropic.com/pricing>.
- **Google Drive:** your normal Drive storage. A session's text files are tiny.

---

## Troubleshooting

Start with the **Setup** page in the web UI, or run `scribe doctor`
(`docker compose exec scribe scribe doctor` in Docker). It checks every setting and
tells you how to fix anything red. Every error Scribe shows says what went wrong and
what to do next.

| Problem | Fix |
|---|---|
| `/scribe` commands don't show up | Set `DISCORD_DEV_GUILD_ID` to your server's ID for instant commands; global ones can take up to an hour. Re-run the invite link if the bot isn't in the server. |
| "The Discord token was rejected" | Reset the token in the Developer Portal (Bot → Reset Token) and paste the new one into `.env` as `DISCORD_TOKEN`. |
| The bot joins but nobody is recorded | Players need to opt in (step 2). Check `/scribe status`. |
| The bot can't join the voice channel | Give it **Connect** and **View Channel** permission on that channel. |
| Transcription is slow | Normal on older CPUs. With an NVIDIA card, install the GPU extra (see [scribe/README.md](scribe/README.md)). |
| Names are spelled wrong | Add them to the campaign's **Vocabulary**, then **✎ Rewrite recap**. |
| "Anthropic API key is missing or invalid" | Paste a key from <https://console.anthropic.com/settings/keys> into `.env` as `ANTHROPIC_API_KEY`, then restart. |
| Port 8000 is already in use | Set `WEB_PORT=8001` (or any free port) in `.env`. |
| Google Drive problems | See [docs/google-drive.md](docs/google-drive.md#troubleshooting). |

Logs are in `data/logs/`. If you open an issue, include the relevant lines, **but
remove any tokens or keys first**.

---

## How it works

```
Discord voice ──► recorder (TypeScript)    ──► data/sessions/<id>/audio/<player>/*.ogg
                  /scribe start|stop|optin        one file per thing someone says
                                                    │
                  scribe (Python)          ◄────────┘
                  1. transcribe each file locally (Parakeet; Whisper optional)
                  2. merge every player's lines by time, label by character
                  3. Claude summarizes long sessions in chunks, then writes the recap
                  4. update the campaign memory (NPCs, places, quests, timeline)
                  5. save Markdown + JSON locally and to Google Drive
                  web UI at http://localhost:8000
```

**Why two languages?** Since March 2026 Discord encrypts all voice end to end (the
"DAVE" protocol). The discord.js voice library can decrypt and record it; the Python
Discord libraries can't yet. Everything else (speech recognition, Claude, Drive, the
UI) is Python, which has the best tools for it. The setup scripts and Docker run both
for you.

**Why per-player files?** Discord sends each person's audio separately, so Scribe
always knows who said what. No guessing speakers from a mixed recording, and a
transcription that fails halfway resumes from the last finished file.

---

## For developers

| Path | What's in it |
|---|---|
| `recorder/` | Discord bot: slash commands, opt-in, per-player Ogg/Opus recording, local control API |
| `scribe/` | Transcription engines, transcript merge, Claude recap, campaign memory, Drive, web UI |
| `config/campaigns/` | One YAML file per campaign |
| `config/google/` | Drive OAuth files (secret, ignored by Git) |
| `data/` | Recordings, transcripts, recaps, logs (ignored by Git) |
| `docs/` | Setup guides |
| `scripts/`, `Setup.bat`, `Start.bat` | Guided setup and launchers |

```bash
# Python side
cd scribe
uv sync --all-extras          # deps + dev tools
uv run pytest                 # tests (RUN_ENGINE_TESTS=1 to run real ASR models)
uv run ruff check && uv run ruff format --check
uv run scribe serve           # web UI + worker on :8000
uv run scribe process <session-id>   # re-run the pipeline for one session

# Discord side
cd recorder
npm ci
npm test && npm run typecheck
npm run dev
```

All configuration is environment variables, documented in [.env.example](.env.example).
The transcription engine sits behind a small interface
(`scribe/src/scribe/transcription/base.py`), so adding another engine means one new
class. CI runs both test suites on every pull request.

**Never commit secrets.** `.env`, `config/google/*.json` and `data/` are in
`.gitignore`. Keep it that way.

---

## Credits

- Speech recognition: NVIDIA **Parakeet TDT 0.6B v3** (CC-BY-4.0) via
  [onnx-asr](https://github.com/istupakov/onnx-asr). Optional:
  [faster-whisper](https://github.com/SYSTRAN/faster-whisper). See [NOTICE.md](NOTICE.md).
- Recaps: [Claude](https://www.anthropic.com/claude) by Anthropic.
- Discord: [discord.js](https://discord.js.org) and `@discordjs/voice`.

MIT licensed. See [LICENSE](LICENSE).
