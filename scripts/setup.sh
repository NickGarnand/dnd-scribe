#!/usr/bin/env bash
# DND Session Scribe: guided setup for macOS and Linux.
#   ./scripts/setup.sh
# Safe to run again at any time: it keeps what's already configured.
set -euo pipefail

cd "$(dirname "$0")/.."
ROOT="$(pwd)"
ENV_FILE="$ROOT/.env"

bold() { printf "\033[1m%s\033[0m\n" "$*"; }
info() { printf "  %s\n" "$*"; }
warn() { printf "\033[33m  ! %s\033[0m\n" "$*"; }
fail() { printf "\033[31m  ✗ %s\033[0m\n" "$*"; exit 1; }
ok()   { printf "\033[32m  ✓ %s\033[0m\n" "$*"; }

get_env() { grep -E "^$1=" "$ENV_FILE" 2>/dev/null | head -1 | cut -d= -f2- || true; }
set_env() {
  # Replace KEY=... in .env (or append it). awk + ENVIRON avoids any quoting issues
  # with special characters in tokens.
  local key="$1" value="$2" tmp
  tmp="$(mktemp)"
  KEY="$key" VALUE="$value" awk 'BEGIN{done=0} $0 ~ "^"ENVIRON["KEY"]"=" {print ENVIRON["KEY"]"="ENVIRON["VALUE"]; done=1; next} {print} END{if(!done) print ENVIRON["KEY"]"="ENVIRON["VALUE"]}' "$ENV_FILE" > "$tmp"
  mv "$tmp" "$ENV_FILE"
  chmod 600 "$ENV_FILE"
}
ask() { # ask KEY "Question" [secret]
  local key="$1" question="$2" secret="${3:-}" current value
  current="$(get_env "$key")"
  if [ -n "$current" ]; then ok "$key is already set"; return; fi
  if [ -n "$secret" ]; then read -r -s -p "  $question: " value; echo; else read -r -p "  $question: " value; fi
  value="$(printf "%s" "$value" | tr -d '[:space:]')"
  if [ -n "$value" ]; then set_env "$key" "$value"; fi
}

bold "📜 DND Session Scribe setup"
echo

# --- 1. Settings file ---------------------------------------------------------
if [ ! -f "$ENV_FILE" ]; then cp .env.example "$ENV_FILE"; chmod 600 "$ENV_FILE"; ok "Created .env"; fi

bold "1. Discord bot  (guide: docs/discord-setup.md, about 5 minutes)"
ask DISCORD_CLIENT_ID "Application ID"
ask DISCORD_TOKEN "Bot token (hidden while you type)" secret
ask DISCORD_DEV_GUILD_ID "Your server ID (optional, makes /scribe appear instantly; Enter to skip)"
echo
bold "2. Claude  (create a key at https://console.anthropic.com/settings/keys)"
ask ANTHROPIC_API_KEY "Anthropic API key (hidden)" secret
echo

# --- Google Drive (optional) ------------------------------------------------------
bold "3. Google Drive (optional)"
if [ "$(get_env DRIVE_MODE)" = "off" ] || [ -z "$(get_env DRIVE_MODE)" ]; then
  DRIVE_GUESS="$(ls -d "$HOME"/Library/CloudStorage/GoogleDrive-*/"My Drive" 2>/dev/null | head -1 || true)"
  if [ -n "$DRIVE_GUESS" ]; then
    read -r -p "  Found Google Drive at '$DRIVE_GUESS'. Save recaps there? [Y/n] " yn
    if [ "${yn:-Y}" != "n" ] && [ "${yn:-Y}" != "N" ]; then
      set_env DRIVE_MODE folder; set_env DRIVE_FOLDER_PATH "$DRIVE_GUESS"; ok "Recaps will sync to Google Drive"
    fi
  else
    info "Google Drive for Desktop not found. Recaps are saved in data/library (see docs/google-drive.md to add Drive later)."
  fi
else
  ok "Google Drive is already configured ($(get_env DRIVE_MODE))"
fi
echo

# A shared secret so only Scribe can control the recorder.
if [ -z "$(get_env INTERNAL_API_TOKEN)" ]; then
  set_env INTERNAL_API_TOKEN "$(LC_ALL=C tr -dc 'A-Za-z0-9' </dev/urandom | head -c 40)"
fi

# --- 4. Install ---------------------------------------------------------------------
bold "4. Installing"
MODE="$(get_env RUN_MODE)"
if [ -z "$MODE" ]; then
  if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then MODE=docker; else MODE=native; fi
  set_env RUN_MODE "$MODE"
fi

if [ "$MODE" = "docker" ]; then
  info "Docker found: building and starting both services (the first build takes a few minutes)…"
  docker compose up -d --build || fail "Docker couldn't start Scribe. Make sure Docker Desktop is running, then run this script again."
else
  if ! command -v uv >/dev/null 2>&1; then
    info "Installing uv (Python manager, from astral.sh)…"
    curl -LsSf https://astral.sh/uv/install.sh | sh || fail "Couldn't install uv. Check your internet connection."
    export PATH="$HOME/.local/bin:$PATH"
  fi
  ok "uv $(uv --version | cut -d' ' -f2)"
  NODE_MAJOR="$(node -v 2>/dev/null | sed 's/v\([0-9]*\).*/\1/' || echo 0)"
  if [ "${NODE_MAJOR:-0}" -lt 22 ]; then
    if command -v brew >/dev/null 2>&1; then info "Installing Node.js with Homebrew…"; brew install node
    else fail "Node.js 22 or newer is needed. Install the LTS version from https://nodejs.org, then run this script again."; fi
  fi
  ok "Node.js $(node -v)"

  read -r -p "  Also install the optional Whisper engine (more languages; ~1 GB more)? [y/N] " yn
  EXTRAS=""
  if [ "${yn:-N}" = "y" ] || [ "${yn:-N}" = "Y" ]; then EXTRAS="--extra whisper"; fi
  (cd scribe && uv sync --no-dev $EXTRAS) || fail "Installing the Python part failed. See the error above."
  (cd recorder && npm ci --no-audit --no-fund && npm run build) || fail "Installing the Discord bot failed. See the error above."
  ok "Installed"
fi
echo

bold "5. Checking the setup"
if [ "$MODE" = "docker" ]; then docker compose exec -T scribe scribe doctor || true
else (cd scribe && uv run --no-dev scribe doctor) || true; fi
echo

CLIENT_ID="$(get_env DISCORD_CLIENT_ID)"
bold "All set! 🎲"
info "Invite the bot to your server (once):"
info "  https://discord.com/oauth2/authorize?client_id=${CLIENT_ID}&scope=bot%20applications.commands&permissions=1051648"
if [ "$MODE" = "docker" ]; then
  PORT="$(get_env WEB_PORT)"
  info "Scribe is running. Open http://localhost:${PORT:-8000}"
else
  info "Start Scribe any time with:  ./scripts/start.sh"
fi
