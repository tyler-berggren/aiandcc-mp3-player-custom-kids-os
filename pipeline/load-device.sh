#!/usr/bin/env bash
# load-device.sh — copy the library onto a connected MP3 player.
# Usage: ./load-device.sh [--dry-run] [device-mount]     (default: /Volumes/M6)
#
# Mirrors library/ onto the device root (Artist/Album/NN Title.mp3): copies
# missing/changed files, removes tracks that left the playlist, protects the
# player's own files. The actual sync is load_device.py — rsync fought this
# job on FAT32 (AppleDouble churn + NFC/NFD name mismatches), see LEARNINGS.md.
set -euo pipefail
cd "$(dirname "$0")"

if [[ -x .venv/bin/python ]]; then exec .venv/bin/python load_device.py "$@"; fi
exec python3 load_device.py "$@"
