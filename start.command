#!/bin/bash
# Twiggy Genie: double-click to set up (first time only) and run on port 8080.
cd "$(dirname "$0")" || exit 1
PORT="${PORT:-8080}"
URL="http://127.0.0.1:$PORT"

fail() { echo; echo "STOPPED: $1"; read -r -p "Press Enter to close."; exit 1; }

if curl -s -o /dev/null --max-time 2 "$URL/"; then
  fail "Something is already running on port $PORT. Close it (or open $URL if it is Twiggy Genie) and try again."
fi

# 1. Python 3.13 environment
if ! .venv/bin/python -c 'import sys; sys.exit(sys.version_info[:2] != (3, 13))' 2>/dev/null; then
  echo "Setting up Python 3.13 (first time only)..."
  export PATH="$PATH:/opt/homebrew/bin:/usr/local/bin:/Library/Frameworks/Python.framework/Versions/3.13/bin:$HOME/.local/bin"
  if command -v python3.13 >/dev/null; then
    python3.13 -m venv --clear .venv || fail "Could not create the Python environment."
  else
    if ! command -v uv >/dev/null; then
      echo "Python 3.13 not found. Installing uv (astral.sh) to fetch it..."
      curl -LsSf https://astral.sh/uv/install.sh | sh || fail "Could not install uv. Check your internet connection."
    fi
    uv venv --clear --seed --python 3.13 .venv || fail "Could not install Python 3.13."
  fi
fi

# 2. Packages
if ! cmp -s requirements.txt .venv/installed-requirements.txt; then
  echo "Installing packages..."
  .venv/bin/python -m pip install -q --disable-pip-version-check -r requirements.txt || fail "Package install failed."
  cp requirements.txt .venv/installed-requirements.txt
fi

# 3. Gemini key, kept only in the local .env file
[ -f .env ] || cp .env.example .env
chmod 600 .env
if ! grep -q '^GEMINI_API_KEY=.' .env && [ -z "$GEMINI_API_KEY" ]; then
  echo
  echo "Paste your Gemini API key and press Enter (it stays hidden)."
  echo "Or press Enter (or wait 30 seconds) to run without Genie chat."
  read -r -s -t 30 KEY; echo
  if [ -n "$KEY" ]; then
    { grep -v '^GEMINI_API_KEY=' .env; printf 'GEMINI_API_KEY=%s\n' "$KEY"; } > .env.tmp && mv .env.tmp .env
    chmod 600 .env
  else
    echo "Running without a key: everything except Genie chat will work."
  fi
fi

# 4. Run
export PORT HOST=127.0.0.1
( for _ in $(seq 60); do
    curl -s -o /dev/null "$URL/" && { echo; echo "READY: $URL  (keep this window open; Ctrl+C stops it)"; open "$URL" 2>/dev/null; break; }
    sleep 0.5
  done ) &
.venv/bin/python -m scripts.serve || fail "The app stopped with an error (see above)."
