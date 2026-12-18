#!/bin/sh
# One unattended service-mode session with the BREC job, then back to stock.
# usage: firmware/brec_session.sh <tools dir> <sudo password file> <output name> [trial arguments]
# The volume cannot be unmounted while the Mac's screen is locked. Do not force it.
# Expects actions_dump and brec_trial in the tools dir and the M6 mounted in
# transfer mode. Stops on any identity mismatch.
set -eu
tools=$1; secret=$2; name=$3; shift 3
cd "$(dirname "$0")/.."
D=backups/m6/private/2026-12-17/firmware
diskutil info /Volumes/M6 | grep -q "YOUR_M6_VOLUME_UUID"
diskutil info /Volumes/M6 | grep -q "66823651328 Bytes"
python3 firmware/catalog.py --compare /Volumes/M6/MUSIC.LIB | head -1
sync; diskutil unmount /Volumes/M6
sudo -S -p "" "$tools/actions_dump" --id 10d6:1101 adfu_reboot < "$secret" || echo "service request returned an error, checking mode"
sleep 4
python3 firmware/identify.py | grep -q '"usb_id": "10d6:10d6"'
status=0
"$tools/brec_trial" "${BREC_JOB:-$D/brec-job}" "$D/$name" "$@" > "$tools/$name.log" 2>&1 || status=$?
grep -v "regs-\|dump_mem\|^pass\|^scan\|^copy\|^block [0-9]*$\|^scan chip\|^bisect\|^wrote page" "$tools/$name.log" | tail -6
chmod -R go-rwx "$D/$name" 2>/dev/null || true
"$tools/actions_dump" chip 2157 reset >/dev/null 2>&1 || true
i=0
until python3 firmware/identify.py | grep -q '"usb_id": "10d6:1101"'; do
  i=$((i+1)); [ $i -lt 30 ] || { echo "Player did not return to transfer mode"; exit 2; }
  sleep 4
done
sleep 8
diskutil info /Volumes/M6 | grep -q "YOUR_M6_VOLUME_UUID"
python3 firmware/catalog.py --compare /Volumes/M6/MUSIC.LIB | head -1
echo "session $name: trial exit $status, stock transfer mode restored"
exit $status
