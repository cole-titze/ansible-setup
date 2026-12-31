#!/bin/bash
# Nightly pull of the gaming PC's Skyrim save backups, started by homelab-skyrim-pull.timer at 4:10
# CT (backup-node-jobs.yml), before the Mac's 4:30 iCloud copy reads them from here.
# The PC's launch wrapper writes a dated skyrim-saves_<date>_v<version>.tar.gz (~36 MB) into
# ~/Backups/Skyrim on every game launch (desktop-setup step 31), so a night without a new file is
# normal: only a failed pull alerts. A missing or empty Skyrim folder is a failure.
# The pull itself (retry, gzip check, newest KEEP, SHA256SUMS) is in pc-pull.sh.
set -uo pipefail
. /usr/local/lib/homelab/common.sh
. /usr/local/lib/homelab/pc-pull.sh

NAME="Skyrim save"
LOG_NAME=skyrim-pull
PC_DIR=Skyrim
DEST=/home/pi/backups/skyrim
PATTERN='skyrim-saves_*.tar.gz'
KEEP=10

pc_pull_main
