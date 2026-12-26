#!/bin/bash
# Nightly pull of the gaming PC's Skyrim save backups, started by homelab-skyrim-pull.timer at 4:10
# CT (backup-node-jobs.yml), before the Mac's 4:30 iCloud copy reads them from here.
# The PC's launch wrapper writes a dated skyrim-saves_<date>_v<version>.tar.gz on every game launch
# (desktop-setup step 31), so a night without a new file is normal: only a failed pull alerts.
# The PC lets this key read only ~/Backups/Skyrim (read-only rrsync; desktop-setup step 45).
# Keeps the newest KEEP tarballs plus a SHA256SUMS the Mac checks its copies against.
set -uo pipefail
. /usr/local/lib/homelab/common.sh

PC=cole@10.42.0.50
KEY=/root/.ssh/desktop_skyrim_pull
KNOWN_HOSTS=/etc/homelab/desktop_known_hosts
DEST=/home/pi/backups/skyrim
KEEP=10
LOG="$LOG_DIR/skyrim-pull-$(date +%Y-%m-%d).log"

SSH="ssh -i $KEY -o BatchMode=yes -o ConnectTimeout=15 -o UserKnownHostsFile=$KNOWN_HOSTS"

pull() {
  # Only the newest KEEP (the PC keeps 20), so ones the Pi already pruned aren't fetched again
  local listing names
  listing=$(rsync --list-only -e "$SSH" "$PC:") || return 1
  names=$(printf '%s\n' "$listing" | awk '{print $NF}' | grep -E '^skyrim-saves_.*\.tar\.gz$' |
    sort | tail -n $KEEP)
  if [ -z "$names" ]; then echo "No backups on the PC yet"; return 0; fi
  printf '%s\n' "$names" | rsync -t --partial-dir=.rsync-partial --files-from=- -e "$SSH" "$PC:" "$DEST/"
}

# A subshell, so its exit reaches the Discord post below
(
  echo "== Skyrim save pull $(date '+%F %T')"
  mkdir -p "$DEST"
  ok=0
  # One retry: the PC's QRL miner may reboot it overnight (desktop-setup qrl-miner-reboot)
  for attempt in 1 2; do
    if pull; then ok=1; break; fi
    echo "Attempt $attempt failed"
    [ $attempt -eq 1 ] && sleep 300
  done
  [ $ok -eq 1 ] || exit 1

  cd "$DEST" || exit 1
  # Every tarball must be a whole gzip (a damaged copy would otherwise be checksummed as good)
  for f in skyrim-saves_*.tar.gz; do
    [ -e "$f" ] || continue
    gzip -t "$f" || { echo "Corrupt: $f"; rm -f "$f"; exit 1; }
  done
  # Names are dated, so the oldest sort first
  ls -1 skyrim-saves_*.tar.gz 2>/dev/null | sort | head -n -$KEEP | xargs -r rm -f --
  # Always written (empty when there's nothing yet): the Mac only copies once it exists
  { ls -1 skyrim-saves_*.tar.gz 2>/dev/null || true; } | sort | xargs -r sha256sum >SHA256SUMS.tmp && mv SHA256SUMS.tmp SHA256SUMS
  chown -R pi:pi "$DEST"
  echo "Kept: $(ls -1 skyrim-saves_*.tar.gz 2>/dev/null | wc -l) tarballs, newest $(ls -1 skyrim-saves_*.tar.gz 2>/dev/null | sort | tail -1)"
) >>"$LOG" 2>&1
status=$?

if [ $status -ne 0 ]; then
  discord_post "❌ Skyrim save pull FAILED (backup Pi)" "$(tail -15 "$LOG")" "$LOG"
fi
find "$LOG_DIR" -name 'skyrim-pull-*.log' -mtime +30 -delete
exit $status
