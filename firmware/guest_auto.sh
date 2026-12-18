#!/bin/sh
# One unattended test cycle on the M6. PROGRAMS AND ERASES NAND when given an image.
# usage: firmware/guest_auto.sh <tools dir> <sudo password file> <image folder or - to reuse the installed image> <name>
# Installs the unattended test image, leaves KIDLOG.BIN on the music volume, ejects it,
# and waits for the player to run the test, restart and remount. Prints the record.
set -eu
tools=$1; secret=$2; blocks=$3; name=$4
cd "$(dirname "$0")/.."
D=$PWD/backups/m6/private/2026-12-17/firmware
[ "$blocks" = - ] || firmware/guest_install.sh "$tools" "$secret" "$blocks" "$name-install" | tail -2
diskutil info /Volumes/M6 | grep -q "YOUR_M6_VOLUME_UUID"
dd if=/dev/zero of=/Volumes/M6/KIDLOG.BIN bs=4096 count=1 2>/dev/null
rm -f /Volumes/M6/._KIDLOG.BIN
sync
diskutil eject /Volumes/M6 >/dev/null
start=$(date +%s)
echo "ejected, waiting for the player to test and restart"
while :; do
  sleep 3
  now=$(( $(date +%s) - start ))
  if [ -f /Volumes/M6/KIDLOG.BIN ] && [ "$(head -c 4 /Volumes/M6/KIDLOG.BIN)" = RLOG ]; then break; fi
  if [ -z "${seen:-}" ] && [ $now -gt 8 ] && [ -f /Volumes/M6/KIDLOG.BIN ]; then seen=$now; echo "volume back after $now s without a record yet"; fi
  if [ -n "${seen:-}" ] && [ $now -gt $((seen + 20)) ]; then
    echo "the player restarted without writing a record"
    mkdir -p "$D/$name"; cp /Volumes/M6/KIDLOG.BIN "$D/$name/record.bin"; chmod -R go-rwx "$D/$name"
    rm -f /Volumes/M6/KIDLOG.BIN /Volumes/M6/._KIDLOG.BIN; sync
    exit 2
  fi
  if [ $now -gt 240 ]; then
    echo "no record after $now s; usb: $(python3 firmware/identify.py | grep usb_id || echo none); volume: $(ls /Volumes | grep -c M6)"
    exit 2
  fi
done
mkdir -p "$D/$name"
cp /Volumes/M6/KIDLOG.BIN "$D/$name/record.bin"
chmod -R go-rwx "$D/$name"
rm -f /Volumes/M6/KIDLOG.BIN /Volumes/M6/._KIDLOG.BIN
sync
echo "record after $now s:"
xxd -e -g4 -l 64 "$D/$name/record.bin"
