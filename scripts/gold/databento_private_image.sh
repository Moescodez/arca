#!/bin/zsh
# Private encrypted backup of the Databento gold history (owner: "Yes, add a backup", 2026-11-10).
# The passphrase is asked for in two hidden macOS dialogs and piped to hdiutil; it is never echoed, stored or logged.
set -u
cd <repo root> || exit 1
DEST="$HOME/ThesisForge_Backups/gold_databento_hist_private"
IMG="$DEST/gold_databento_hist_v1_20261110.dmg"
if [ -e "$IMG" ]; then echo "REFUSED: $IMG already exists; nothing changed"; exit 1; fi
NEED_KB=$(du -sk data/futures/gold_gc_hist_v1 data/futures/gold_mgc_hist_v1 | awk '{s+=$1} END {print s}')
FREE_KB=$(df -k "$HOME" | awk 'NR==2 {print $4}')
if [ $(( FREE_KB - NEED_KB )) -lt $(( 5632 * 1024 )) ]; then echo "REFUSED: would leave under 5.5 GiB free; nothing created"; exit 1; fi
ERRF=$(mktemp /tmp/arca_dialog_err.XXXXXX)
ask() { osascript -e "display dialog \"$1\" default answer \"\" with hidden answer buttons {\"Cancel\", \"OK\"} default button \"OK\" with title \"Arca private backup\"" -e 'text returned of result' 2>"$ERRF"; }
why() { echo "dialog closed: $(grep -o '(-[0-9]*)' "$ERRF" | tail -1) (-128 means Cancel was pressed)"; }
P1=""
for i in 1 2 3; do
  A=$(ask "Attempt $i of 3. Passphrase for the encrypted Databento gold backup image") || { why; rm -f "$ERRF"; echo "Nothing created"; exit 1; }
  B=$(ask "Attempt $i of 3. Type the same passphrase again") || { why; rm -f "$ERRF"; echo "Nothing created"; exit 1; }
  if [ -n "$A" ] && [ "$A" = "$B" ]; then P1="$A"; break; fi
  echo "The two entries did not match (attempt $i of 3)"
done
unset A B
rm -f "$ERRF"
if [ -z "$P1" ]; then echo "No matching passphrase; nothing created"; exit 1; fi
mkdir -p "$DEST" && chmod 700 "$DEST"
echo "Creating the encrypted image (AES-256, compressed)..."
printf '%s' "$P1" | hdiutil create -quiet -encryption AES-256 -stdinpass -fs APFS -format UDZO -volname gold_databento_hist_v1 \
  -srcfolder data/futures/gold_gc_hist_v1 -srcfolder data/futures/gold_mgc_hist_v1 "$IMG" || { unset P1; echo "hdiutil create FAILED"; exit 1; }
chmod 600 "$IMG"
MNT=$(mktemp -d /tmp/arca_gold_verify.XXXXXX)
printf '%s' "$P1" | hdiutil attach -quiet -stdinpass -readonly -nobrowse -mountpoint "$MNT" "$IMG" || { unset P1; echo "hdiutil attach FAILED"; exit 1; }
unset P1
RC=0
OMP_NUM_THREADS=1 .venv/bin/python scripts/gold/databento_private_backup.py verify "$MNT" || RC=$?
hdiutil detach -quiet "$MNT"; rmdir "$MNT" 2>/dev/null
echo "IMAGE_SHA256 $(shasum -a 256 "$IMG" | cut -d' ' -f1)"
echo "IMAGE_BYTES $(stat -f %z "$IMG")"
echo "VERIFY_EXIT=$RC"
