#!/bin/sh
# Install an image's blocks 6 and 0 on the M6 and return to stock transfer mode.
# PROGRAMS AND ERASES NAND. Run only with the owner's approval for this image.
# usage: firmware/guest_install.sh <tools dir> <sudo password file> <folder with block6.bin and block0.bin> <output name>
# Use the write artifact folder's stock6.bin and stock0.bin, copied as block files, to roll back.
set -eu
tools=$1; secret=$2; blocks=$3; name=$4
cd "$(dirname "$0")/.."
D=$PWD/backups/m6/private/2026-12-17/firmware
case "$blocks" in /*) ;; *) blocks=$PWD/$blocks;; esac
[ -f "$blocks/block6.bin" ] || { echo "missing block6.bin"; exit 1; }
[ -f "$blocks/block0.bin" ] || { echo "missing block0.bin"; exit 1; }
python3 firmware/identify.py | grep -q '"usb_id": "10d6:1101"'
diskutil info /Volumes/M6 | grep -q "YOUR_M6_VOLUME_UUID"
diskutil info /Volumes/M6 | grep -q "66823651328 Bytes"
before_sig=$(python3 -c "import sys; sys.path.insert(0,'firmware'); from pathlib import Path; from catalog import catalog_signature; c,h=catalog_signature(Path('/Volumes/M6/MUSIC.LIB').read_bytes()); print(f'{c}/{h:#010x}')")
echo "catalog before install: $before_sig"
sync; diskutil unmount /Volumes/M6
sudo -S -p "" "$tools/actions_dump" --id 10d6:1101 adfu_reboot < "$secret" || echo "service request returned an error, checking mode"
j=0
until python3 firmware/identify.py | grep -q '"usb_id": "10d6:10d6"'; do
  j=$((j+1)); [ $j -lt 8 ] || { echo "Player did not enter service mode"; exit 2; }
  sleep 2
done
art_dir="$D/brec-job-write"
if [ -f "$blocks/block3.bin" ]; then
  art_dir="$tools/brec-job-write-b3"
  rm -rf "$art_dir"
  cp -R "$D/brec-job-write" "$art_dir"
  python3 -c "from pathlib import Path; p=next(Path('$D').rglob('stock.lfi')); b=p.read_bytes(); Path('$art_dir/stock3.bin').write_bytes(b[3*(8<<20):4*(8<<20)])"
  set -- rewrite 6 "$blocks/block6.bin" 3 "$blocks/block3.bin" 0 "$blocks/block0.bin"
else
  set -- rewrite 6 "$blocks/block6.bin" 0 "$blocks/block0.bin"
fi
"$tools/brec_trial" "$art_dir" "$D/$name" "$@" > "$tools/$name.log" 2>&1 || {
  grep -v "regs-\|dump_mem\|^wrote page" "$tools/$name.log" | tail -8
  echo "WRITE DID NOT COMPLETE OR VERIFY. The player is still in service mode. Decide before resetting."
  exit 3
}
grep -v "regs-\|dump_mem\|^wrote page" "$tools/$name.log" | grep "physical\|verified"
chmod -R go-rwx "$D/$name"
"$tools/actions_dump" chip 2157 reset >/dev/null 2>&1 || true
i=0
until python3 firmware/identify.py | grep -q '"usb_id": "10d6:1101"'; do
  i=$((i+1)); [ $i -lt 60 ] || { echo "Player did not return to transfer mode"; exit 2; }
  sleep 4
done
sleep 8
diskutil info /Volumes/M6 | grep -q "YOUR_M6_VOLUME_UUID"
after_sig=$(python3 -c "import sys; sys.path.insert(0,'firmware'); from pathlib import Path; from catalog import catalog_signature; c,h=catalog_signature(Path('/Volumes/M6/MUSIC.LIB').read_bytes()); print(f'{c}/{h:#010x}')")
[ "$before_sig" = "$after_sig" ] || { echo "catalog changed across install: $before_sig -> $after_sig"; exit 2; }
echo "catalog after install: $after_sig"
echo "installed $name, stock transfer mode restored after about $((i*4)) s"
