# Setting up the Discord bot (about 5 minutes)

You only do this once. You'll create a private bot for your own server, copy two
values into your `.env` file, and invite the bot.

## 1. Create the bot

1. Go to <https://discord.com/developers/applications> and sign in.
2. Click **New Application**, name it (for example *Session Scribe*), accept the terms, click **Create**.
3. On **General Information**, copy the **Application ID**. Paste it into `.env` as
   `DISCORD_CLIENT_ID=...`
4. Open the **Bot** page in the left menu.
   - Click **Reset Token**, confirm, and **copy the token**. Paste it into `.env` as
     `DISCORD_TOKEN=...`
     - ⚠️ The token is a password for your bot. Never post it anywhere. If it leaks,
       click Reset Token again.
   - Turn **off** "Public Bot" so only you can invite it.
   - You do **not** need any "Privileged Gateway Intents". The bot never reads chat.

## 2. Invite it to your server

Open this link, replacing `YOUR_APPLICATION_ID`:

```
https://discord.com/oauth2/authorize?client_id=YOUR_APPLICATION_ID&scope=bot%20applications.commands&permissions=1051648
```

Pick your D&D server and click **Authorize**. The permissions are only: View
Channels, Send Messages (for the "recording started/stopped" notices) and Connect
(to join voice). The recorder also prints this link in its log if it isn't in any
server yet.

## 3. Optional: make slash commands appear instantly

New bots' commands can take up to an hour to show up everywhere the first time.
To make them appear immediately on your server, copy your server's ID (turn on
**Developer Mode** in Discord under *Settings → Advanced*, then right-click the
server icon → **Copy Server ID**) and put it in `.env` as `DISCORD_DEV_GUILD_ID=...`.

## 4. Using it

| Command | What it does |
|---|---|
| `/scribe start` | Joins the voice channel you're in and starts recording. Add `campaign:` if your server has more than one campaign. |
| `/scribe stop` | Stops, saves, and starts the transcript + recap. |
| `/scribe status` | Shows who is and isn't being recorded. |
| `/scribe optin` | Lets the bot record you on this server (players do this once). |
| `/scribe optout` | Stops recording you and deletes your audio from a session in progress. |

### Privacy rules the bot follows
- It posts a message when recording starts and stops.
- **Nobody is recorded unless they opted in** (the DM opts in by starting the recording).
- Anyone in the campaign's `excluded` list is never recorded, even if they opt in.
- Bots (music bots etc.) are never recorded.
- Opting out mid-session deletes that person's audio from the session.

## Troubleshooting

| Problem | Fix |
|---|---|
| "Discord rejected the bot token" | Reset the token on the Bot page and paste the new one into `.env`. |
| `/scribe` doesn't show up | Wait a few minutes, or set `DISCORD_DEV_GUILD_ID` (step 3) and restart. |
| "couldn't connect to the voice channel" | Give the bot's role the **Connect** permission on that channel. |
| Someone isn't in the transcript | They probably didn't opt in. `/scribe status` shows who is recorded. |
