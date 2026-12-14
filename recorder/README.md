# recorder (TypeScript)

The Discord side of DND Session Scribe. It joins the voice channel, records every
opted-in participant to their own track (one Ogg/Opus file per speaking burst),
handles `/scribe` commands and opt-in buttons, and tells the Python side when a
session is ready to process.

Why TypeScript: Discord's voice is end-to-end encrypted (DAVE) since March 2026,
and `@discordjs/voice` is the maintained library with released DAVE *receive*
support.

```bash
npm install
npm run dev        # run from source with auto-reload
npm test           # unit tests (Ogg muxer, tracks, campaigns, consent, config)
npm run build && npm start
```

See [docs/discord-setup.md](../docs/discord-setup.md) to create the bot.
