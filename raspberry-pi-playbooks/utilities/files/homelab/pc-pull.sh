# Shared by skyrim-pull.sh and minecraft-pull.sh (source it after common.sh; not run on its own).
# Installed to /usr/local/lib/homelab/pc-pull.sh by backup-node-jobs.yml.
# Pulls the newest KEEP backups matching PATTERN from the gaming PC's ~/Backups/<PC_DIR>/ into DEST,
# checks every tarball with gzip -t, prunes DEST to KEEP and writes a SHA256SUMS the Mac checks its
# iCloud copies against. Posts to Discord only when the pull fails.
# The PC lets the key read only ~/Backups (read-only rrsync; desktop-setup bazzite step 45).
# Callers set NAME (for the log and alert), LOG_NAME, PC_DIR, DEST, PATTERN (a glob) and KEEP,
# then run pc_pull_main.
# shellcheck shell=bash

PC=cole@10.42.0.50
PC_KEY=/root/.ssh/desktop_skyrim_pull
PC_KNOWN_HOSTS=/etc/homelab/desktop_known_hosts
PC_SSH="ssh -i $PC_KEY -o BatchMode=yes -o ConnectTimeout=15 -o UserKnownHostsFile=$PC_KNOWN_HOSTS"

# 0 pulled; 1 failed (worth a retry: rrsync gives rc 12 for a missing folder, ssh 255 when the
# PC is down); 2 the folder has no backups (no retry: the folder exists, so it should have some)
pc_pull_once() {
  local listing names
  # Only the newest KEEP (the PC keeps more), so ones the Pi already pruned aren't fetched again
  listing=$(rsync --list-only -e "$PC_SSH" "$PC:$PC_DIR/") || return 1
  names=$(printf '%s\n' "$listing" | awk '{print $NF}' |
    while read -r n; do [[ $n == $PATTERN ]] && echo "$n"; done | sort | tail -n "$KEEP")
  if [ -z "$names" ]; then echo "No $PATTERN in the PC's ~/Backups/$PC_DIR"; return 2; fi
  printf '%s\n' "$names" |
    rsync -t --partial-dir=.rsync-partial --files-from=- -e "$PC_SSH" "$PC:$PC_DIR/" "$DEST/"
}

pc_pull_main() {
  local log status
  log="$LOG_DIR/$LOG_NAME-$(date +%Y-%m-%d).log"
  # A subshell, so its exit reaches the Discord post below
  (
    echo "== $NAME pull $(date '+%F %T')"
    mkdir -p "$DEST"
    ok=0
    # One retry: the PC's QRL miner may reboot it overnight (desktop-setup qrl-miner-reboot)
    for attempt in 1 2; do
      pc_pull_once
      rc=$?
      [ $rc -eq 0 ] && { ok=1; break; }
      [ $rc -eq 2 ] && break
      echo "Attempt $attempt failed"
      [ "$attempt" -eq 1 ] && sleep 300
    done
    [ $ok -eq 1 ] || exit 1

    cd "$DEST" || exit 1
    # Every tarball must be a whole gzip (a damaged copy would otherwise be checksummed as good)
    for f in $PATTERN; do
      [ -e "$f" ] || continue
      gzip -t "$f" || { echo "Corrupt: $f"; rm -f "$f"; exit 1; }
    done
    # Names are dated, so the oldest sort first
    ls -1 $PATTERN 2>/dev/null | sort | head -n -"$KEEP" | xargs -r rm -f --
    ls -1 $PATTERN 2>/dev/null | sort | xargs -r sha256sum >SHA256SUMS.tmp && mv SHA256SUMS.tmp SHA256SUMS
    chown -R pi:pi "$DEST"
    echo "Kept: $(ls -1 $PATTERN 2>/dev/null | wc -l) tarballs, newest $(ls -1 $PATTERN 2>/dev/null | sort | tail -1)"
  ) >>"$log" 2>&1
  status=$?

  if [ $status -ne 0 ]; then
    discord_post "❌ $NAME pull FAILED (backup Pi)" "$(tail -15 "$log")" "$log"
  fi
  find "$LOG_DIR" -name "$LOG_NAME-*.log" -mtime +30 -delete
  return $status
}
