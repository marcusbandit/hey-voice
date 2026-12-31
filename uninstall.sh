#!/bin/sh
# Take the programs away. Your words, settings and history stay, and are named at the end.
set -eu
CONFIG="${XDG_CONFIG_HOME:-$HOME/.config}"
for unit in voice-indicator gvoice voice-llm; do
    f="$CONFIG/systemd/user/$unit.service"
    [ -e "$f" ] && [ "$(head -n 1 "$f")" = "# Installed by hey-voice." ] || continue
    systemctl --user disable --now "$unit.service" || true
    rm -f "$f"
done
systemctl --user daemon-reload
for f in voice voice-daemon; do
    case "$(readlink "$HOME/.local/bin/$f" || true)" in */engine/"$f") rm -f "$HOME/.local/bin/$f" ;; esac
done
rm -f "$HOME/.local/bin/voice-settings" "$HOME/.local/bin/voice-indicator" \
    "$HOME/.local/share/applications/dk.marcusbandit.Voice.desktop" \
    "$HOME/.local/share/bash-completion/completions/voice" "$HOME/.local/share/zsh/site-functions/_voice"
rm -rf "$HOME/.local/share/hey-voice"
cat <<TXT

Left where they are:
  $CONFIG/gvoice             your words, rules and settings
  ~/.local/share/gvoice      your history, recordings, notes and meetings
  ~/.local/share/voice-llm   the cleanup model, if you fetched it
  ~/.cache/huggingface       the speech models
TXT
