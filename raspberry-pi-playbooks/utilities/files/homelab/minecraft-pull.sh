#!/bin/bash
# Nightly pull of the gaming PC's Minecraft Bedrock server backups, started by
# homelab-minecraft-pull.timer at 4:12 CT (backup-node-jobs.yml), before the Mac's 4:30 iCloud
# copy reads them from here. The PC writes bedrock_<YYYY-MM-DD_HH-MM-SS>.tar.gz into
# ~/Backups/Minecraft (desktop-setup). Only a failed pull alerts; a missing or empty Minecraft
# folder is a failure.
# The pull itself (retry, gzip check, newest KEEP, SHA256SUMS) is in pc-pull.sh.
set -uo pipefail
. /usr/local/lib/homelab/common.sh
. /usr/local/lib/homelab/pc-pull.sh

NAME="Minecraft Bedrock backup"
LOG_NAME=minecraft-pull
PC_DIR=Minecraft
DEST=/home/pi/backups/minecraft-bedrock
PATTERN='bedrock_*.tar.gz'
KEEP=10

pc_pull_main
