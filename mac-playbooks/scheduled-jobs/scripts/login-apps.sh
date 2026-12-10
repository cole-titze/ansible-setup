#!/bin/bash
# Runs once at login (launchd RunAtLoad). Starts Ollama, which the nhl-odds assistant calls over the
# network, and Sunshine (streaming host, set up by desktop-setup's macos/ steps). Claude Code Remote Control runs on the backup Pi now (claude-rc.service), not here: no
# automatic agents run on the Mac.
set -u

open -a Ollama
# Sunshine is optional: skip it on a Mac without the desktop-setup macos/ steps.
if [ -d /Applications/Sunshine.app ]; then
  open -a Sunshine
fi
