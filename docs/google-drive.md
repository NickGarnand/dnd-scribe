# Saving recaps to Google Drive

Scribe always keeps a copy of every transcript and recap on your PC, in
`data/library/DND Session Scribe/<Campaign>/<Session>/`. Google Drive is optional.
You can turn it on in two ways. Pick **one**.

| Mode | Best for | Setup time |
|---|---|---|
| `folder` (recommended) | Running Scribe on your own PC | 2 minutes |
| `api` | Running Scribe on a server or in the cloud | 10 minutes |

Each finished session ends up in Drive like this:

```
My Drive/
└── DND Session Scribe/
    └── Curse of Strahd/
        ├── Campaign memory.md      ← NPCs, places, quests and timeline so far
        └── Session 12 - 2026-12-14 - The Vallaki Festival/
            ├── Recap.md            ← the recap
            ├── Transcript.md       ← every line, tagged by character
            ├── recap.json          ← the same recap as data
            └── transcript.json
```

---

## Option 1: `folder` mode (Google Drive for Desktop)

Scribe writes the files into a folder that the Google Drive app keeps in sync.
Scribe never sees your Google password or any Google keys.

1. Install **Google Drive for Desktop** from <https://www.google.com/drive/download/>
   and sign in.
2. Find your Drive folder:
   - **Windows:** usually `G:\My Drive`. Open File Explorer and look for "Google Drive".
   - **Mac:** `~/Library/CloudStorage/GoogleDrive-<your email>/My Drive`.
     Finder shows it under **Locations → Google Drive**.
3. Open `.env` in a text editor and set:

   ```ini
   DRIVE_MODE=folder
   # Windows example (forward slashes are fine)
   DRIVE_FOLDER_PATH=G:/My Drive
   # Mac example
   # DRIVE_FOLDER_PATH=/Users/you/Library/CloudStorage/GoogleDrive-you@gmail.com/My Drive
   ```

   The setup script fills this in for you on a Mac when it finds Drive.
4. Restart Scribe. The **Setup** page in the web UI shows a green check when the
   folder is found.

**Docker users:** `docker-compose.yml` mounts `DRIVE_FOLDER_PATH` into the container
as `/drive`, so the same `.env` line works. On Windows, Docker Desktop must be allowed
to share that drive (Settings → Resources → File sharing).

---

## Option 2: `api` mode (upload with the Google Drive API)

Use this when Scribe runs somewhere without the Drive app. Scribe asks only for the
`drive.file` permission, which means **it can see only the files it created**, never
the rest of your Drive.

### 1. Create a Google Cloud project and OAuth client (one time)

1. Go to <https://console.cloud.google.com/> and create a project, e.g. "DND Scribe".
2. **APIs & Services → Library**, search for **Google Drive API**, and click **Enable**.
3. **APIs & Services → OAuth consent screen** (Google may call it "Google Auth Platform"):
   - User type: **External**. App name: "DND Session Scribe". Add your email.
   - Under **Audience / Test users**, add your own Google account.
   - You can leave the app in **Testing**. (Note: in Testing, Google expires the
     sign-in after 7 days, so you'd repeat step 3 below weekly. Click **Publish app**
     to avoid that. For an app only you use, Google doesn't require a review for
     the `drive.file` scope.)
4. **APIs & Services → Credentials → Create credentials → OAuth client ID**.
   Application type: **Desktop app**. Click **Download JSON**.
5. Rename the file to `client_secret.json` and put it in `config/google/`.
   It's a secret: Git ignores it, so it never gets committed.

### 2. Turn on api mode

In `.env`:

```ini
DRIVE_MODE=api
DRIVE_ROOT_FOLDER_NAME=DND Session Scribe
```

### 3. Sign in (one time)

```bash
# Running natively
cd scribe && uv run scribe drive-login

# Running in Docker (port 8090 is already published for this)
docker compose run --rm --service-ports scribe scribe drive-login --no-browser
```

A browser opens (or, with `--no-browser`, a link is printed: open it). Pick your
account and allow access. Scribe saves `config/google/token.json` and uses it from
then on. That file is also secret and ignored by Git.

---

## Troubleshooting

| What you see | What to do |
|---|---|
| "Google Drive folder not found" | Check `DRIVE_FOLDER_PATH` points at a folder that exists. Make sure Google Drive for Desktop is running and signed in. |
| "Google client file not found" | Put `client_secret.json` in `config/google/` (see step 1.5). |
| "Google sign-in expired" | Run `drive-login` again. If it keeps happening every week, publish the consent screen (step 1.3). |
| `redirect_uri_mismatch` | The OAuth client must be type **Desktop app**, not "Web application". |
| "Access blocked: app has not completed verification" | Add your account under **Test users** on the consent screen. |
| A session stops at "Publishing" with an error | The transcript and recap are already safe in `data/sessions` and `data/library`. Fix the cause above and click **↻ Process again**: it skips the finished steps and only publishes. |
