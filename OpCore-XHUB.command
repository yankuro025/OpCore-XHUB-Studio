#!/bin/bash
set -u
cd "$(dirname "$0")" || exit 1

# Ensure Finder-launched Terminal inherits standard Python/Homebrew paths
export PATH="/opt/homebrew/bin:/usr/local/bin:/Library/Frameworks/Python.framework/Versions/Current/bin:/Library/Frameworks/Python.framework/Versions/3.13/bin:/Library/Frameworks/Python.framework/Versions/3.12/bin:/Library/Frameworks/Python.framework/Versions/3.11/bin:$PATH"

PY_BIN="$(command -v python3 || true)"
if [ -z "$PY_BIN" ]; then
  echo "[X] python3 tidak ditemukan di macOS."
  echo "    Install Python 3.9+ dari https://www.python.org/downloads/macos/ atau Homebrew: brew install python"
  read -r -p "Tekan Enter untuk keluar..."
  exit 1
fi

"$PY_BIN" OpCore-XHUB.py "$@"
STATUS=$?
if [ "$STATUS" -ne 0 ]; then
  echo ""
  echo "[!] OpCore-XHUB keluar dengan kode error: $STATUS"
  read -r -p "Tekan Enter untuk menutup..."
fi
exit "$STATUS"
