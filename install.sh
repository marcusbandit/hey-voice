#!/bin/sh
# Install dictation for this user, or update it. Safe to run again: your
# settings, words and history are never touched.
set -eu
cd "$(dirname "$(readlink -f "$0")")"

LANGS=""; MODEL=""; KEY=""; CLEANUP=ask; APP=1; INDICATOR=1; START=1; YES=0; LINK=0
usage() {
    cat <<'TXT'
./install.sh [options]

  --languages "en da"  the languages you speak, the one to start in first
  --key "SUPER + R"    the key that starts and stops dictation, or none
  --model NAME         a Whisper model: large-v3-turbo, medium, small, base, ...
  --cleanup            also fetch the language model that tidies text (6 GB, needs ollama)
  --no-cleanup         do not ask about it
  --no-app             leave the settings app out
  --no-indicator       leave the on-screen indicator out
  --no-start           install without starting anything
  --link               run the engine from this folder instead of a copy
  --yes                say yes to every question
TXT
}
while [ $# -gt 0 ]; do
    case "$1" in
        --languages) LANGS=$2; shift ;;
        --key) KEY=$2; shift ;;
        --model) MODEL=$2; shift ;;
        --cleanup) CLEANUP=yes ;;
        --no-cleanup) CLEANUP=no ;;
        --no-app) APP=0 ;;
        --no-indicator) INDICATOR=0 ;;
        --no-start) START=0 ;;
        --link) LINK=1 ;;
        --yes|-y) YES=1 ;;
        -h|--help) usage; exit 0 ;;
        *) usage >&2; exit 2 ;;
    esac
    shift
done

CONFIG="${XDG_CONFIG_HOME:-$HOME/.config}"
BIN="$HOME/.local/bin"
HOMEDIR="$HOME/.local/share/hey-voice"
UNITS="$CONFIG/systemd/user"
MARK="# Installed by hey-voice."
APPS="$HOME/.local/share/applications/dk.marcusbandit.Voice.desktop"
BASHCOMP="$HOME/.local/share/bash-completion/completions/voice"
ZSHCOMP="$HOME/.local/share/zsh/site-functions/_voice"
# Every file put outside $HOMEDIR, one per line. uninstall.sh removes these and no others.
LIST="$HOMEDIR/files"

step() { printf '\n\033[1m%s\033[0m\n' "$*"; }
die() { printf '%s\n' "install: $*" >&2; exit 1; }
have() { command -v "$1" >/dev/null 2>&1; }
# ask <question>: yes unless told otherwise. Without a terminal the answer is no.
ask() {
    [ "$YES" = 1 ] && return 0
    [ -t 0 ] || return 1
    printf '%s [Y/n] ' "$1"
    read -r answer
    case "$answer" in [nN]*) return 1 ;; esac
}

[ "$(id -u)" != 0 ] || die "run this as yourself, not as root"
have systemctl || die "systemd is needed"
# Something else with the same name is not ours to replace.
units=gvoice
[ "$INDICATOR" = 0 ] || units="$units voice-indicator"
[ "$CLEANUP" != yes ] || units="$units voice-llm"
for unit in $units; do
    f="$UNITS/$unit.service"
    if [ -e "$f" ] && [ "$(head -n 1 "$f")" != "$MARK" ]; then die "$f is not from this installer, move it away first"; fi
done
for f in voice voice-daemon; do
    if [ -e "$BIN/$f" ] || [ -L "$BIN/$f" ]; then
        case "$(readlink "$BIN/$f" || true)" in "$HOMEDIR"/*|"$PWD"/*) ;; *) die "$BIN/$f is not from this installer, move it away first" ;; esac
    fi
done
files="$BASHCOMP
$ZSHCOMP"
[ "$APP" = 0 ] || files="$files
$BIN/voice-settings
$APPS"
[ "$INDICATOR" = 0 ] || files="$files
$BIN/voice-indicator"
printf '%s\n' "$files" | while IFS= read -r f; do
    if [ -e "$f" ] && ! grep -qxF "$f" "$LIST" 2>/dev/null; then die "$f is not from this installer, move it away first"; fi
done

# ---- packages ----
need=""
for pair in jq:jq curl:curl pw-record:PIPEWIRE pactl:PACTL wl-copy:wl-clipboard wtype:wtype notify-send:NOTIFY; do
    have "${pair%%:*}" || need="$need ${pair#*:}"
done
# lacks_libs: whether a program is about to be put here that could not start.
lacks_libs() {
    [ "$APP$INDICATOR" != 00 ] || return 1
    if [ -d prebuilt ]; then
        ldd prebuilt/* 2>/dev/null | grep -q "not found"
    else
        have pacman && ! pacman -Q libadwaita gtk4-layer-shell >/dev/null 2>&1
    fi
}
if lacks_libs; then need="$need LIBADWAITA LAYERSHELL"; fi
# Building them takes the headers, which the others package apart.
if [ "$APP$INDICATOR" != 00 ] && [ ! -d prebuilt ] && have cargo && ! have pacman &&
    ! { have pkg-config && pkg-config --exists gtk4 libadwaita-1 gtk4-layer-shell-0; }; then
    need="$need HEADERS"
fi
if [ -n "$need" ]; then
    if have pacman; then
        with="sudo pacman -S --needed"; names="s/PIPEWIRE/pipewire-audio/;s/PACTL/libpulse/;s/NOTIFY/libnotify/;s/LIBADWAITA/libadwaita/;s/LAYERSHELL/gtk4-layer-shell/"
    elif have dnf; then
        with="sudo dnf install"; names="s/PIPEWIRE/pipewire-utils/;s/PACTL/pulseaudio-utils/;s/NOTIFY/libnotify/;s/LIBADWAITA/libadwaita/;s/LAYERSHELL/gtk4-layer-shell/;s/HEADERS/gcc pkgconf gtk4-devel libadwaita-devel gtk4-layer-shell-devel/"
    elif have apt-get; then
        with="sudo apt-get install"; names="s/PIPEWIRE/pipewire-bin/;s/PACTL/pulseaudio-utils/;s/NOTIFY/libnotify-bin/;s/LIBADWAITA/libadwaita-1-0/;s/LAYERSHELL/libgtk4-layer-shell0/;s/HEADERS/gcc pkg-config libgtk-4-dev libadwaita-1-dev libgtk4-layer-shell-dev/"
    else
        die "install these first:$need"
    fi
    need=$(printf '%s' "$need" | sed "$names")
    step "Missing packages:$need"
    ask "Install them with '$with'?" || die "install them, then run this again"
    [ "$YES" = 1 ] && with="$with $(have pacman && echo --noconfirm || echo -y)"
    # shellcheck disable=SC2086 # words on purpose
    $with $need
    # Distributions move programs between packages. Dictation needs these.
    missing=""
    for tool in jq curl pw-record pactl wl-copy; do
        have "$tool" || missing="$missing $tool"
    done
    [ -z "$missing" ] || die "still missing:$missing. Install the packages that have them and run this again"
    if lacks_libs; then die "GTK 4.16, libadwaita 1.7 or gtk4-layer-shell is still missing. --no-app --no-indicator goes without"; fi
fi
if ! have uv && [ ! -x "$BIN/uv" ]; then
    step "uv runs the Python parts, and is missing"
    ask "Install it from astral.sh?" || die "install uv, then run this again"
    curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR="$BIN" UV_NO_MODIFY_PATH=1 sh
fi
PATH="$BIN:$PATH"

# ---- files ----
step "Installing"
mkdir -p "$BIN" "$UNITS" "$CONFIG/gvoice/rules" "$HOMEDIR"
touch "$LIST"
# put <mode> <file> <where>: install it and remember that it is ours.
put() {
    grep -qxF "$3" "$LIST" || printf '%s\n' "$3" >> "$LIST"
    install -Dm"$1" "$2" "$3"
}
if [ "$LINK" = 1 ]; then
    ENGINE="$PWD/engine"
else
    ENGINE="$HOMEDIR/engine"
    rm -rf "$ENGINE.new"
    cp -R engine "$ENGINE.new"
    rm -rf "$ENGINE.new/__pycache__" "$ENGINE"
    mv "$ENGINE.new" "$ENGINE"
fi
ln -sf "$ENGINE/voice" "$BIN/voice"
ln -sf "$ENGINE/voice-daemon" "$BIN/voice-daemon"
[ -e "$CONFIG/gvoice/vocabulary" ] || cp share/vocabulary.example "$CONFIG/gvoice/vocabulary"
cp engine/rules/_template.py "$CONFIG/gvoice/rules/_template.py"
put 644 share/completions/voice.bash "$BASHCOMP"
put 644 share/completions/_voice "$ZSHCOMP"

# ---- languages ----
if [ -z "$LANGS" ] && ! jq -e .languages "$CONFIG/gvoice/settings.json" >/dev/null 2>&1; then
    LANGS=$(printf '%s' "${LANG:-en}" | sed -n 's/^\([a-z][a-z]\)_.*/\1/p')
    LANGS="${LANGS:-en}"
    [ "$LANGS" = en ] || LANGS="$LANGS en"
    if [ "$YES" = 0 ] && [ -t 0 ]; then
        printf 'Languages you speak, the one to start in first [%s]: ' "$LANGS"
        read -r answer
        LANGS="${answer:-$LANGS}"
    fi
fi
# shellcheck disable=SC2086 # one word per language
[ -z "$LANGS" ] || "$BIN/voice" languages $LANGS >/dev/null

# ---- the speech model ----
ENVFILE="$CONFIG/gvoice/env"
if [ ! -e "$ENVFILE" ] || [ -n "$MODEL" ]; then
    device=cpu; compute=int8
    vram=$(nvidia-smi --query-gpu=memory.total --format=csv,noheader,nounits 2>/dev/null | sort -n | tail -n 1 || true)
    case "$vram" in ''|*[!0-9]*) vram=0 ;; esac
    if [ "$vram" -ge 4000 ]; then
        device=cuda; compute=int8_float32
        # Half precision needs compute capability 7 (Volta). On an older card the model does not load with it.
        cap=$(nvidia-smi --query-gpu=compute_cap --format=csv,noheader 2>/dev/null | sort -n | head -n 1 || true)
        case "${cap%%.*}" in ''|*[!0-9]*) ;; *) [ "${cap%%.*}" -lt 7 ] || compute=int8_float16 ;; esac
    fi
    if [ -z "$MODEL" ]; then
        memory=$(awk '/MemTotal/ {print int($2 / 1048576)}' /proc/meminfo)
        if [ "$device" = cuda ] || { [ "$(nproc)" -ge 8 ] && [ "$memory" -ge 12 ]; }; then MODEL=large-v3-turbo; else MODEL=small; fi
    fi
    {
        echo "# Read by gvoice.service. voice restart after a change."
        echo "GVOICE_MODEL=$MODEL"
        echo "GVOICE_DEVICE=$device"
        echo "GVOICE_COMPUTE=$compute"
        # Two copies of the model make the text ready sooner, where they fit.
        if [ "$device" = cuda ] && [ "$vram" -lt 8000 ]; then echo "GVOICE_EXTRA_MODELS=0"; fi
        if [ "$device" = cuda ]; then
            libs="$HOMEDIR/cuda/nvidia"
            echo "LD_LIBRARY_PATH=$libs/cublas/lib:$libs/cudnn/lib"
        fi
    } > "$ENVFILE"
fi
device=$(sed -n 's/^GVOICE_DEVICE=//p' "$ENVFILE")
MODEL=$(sed -n 's/^GVOICE_MODEL=//p' "$ENVFILE")
if [ "$device" = cuda ] && [ ! -d "$HOMEDIR/cuda/nvidia/cublas" ] && grep -q "$HOMEDIR/cuda" "$ENVFILE"; then
    step "Fetching the NVIDIA libraries (1.5 GB)"
    uv pip install --python "$(uv python find 2>/dev/null || echo 3.12)" --target "$HOMEDIR/cuda" 'nvidia-cublas-cu12' 'nvidia-cudnn-cu12==9.*'
fi
step "Fetching the speech model $MODEL"
"$ENGINE/fetch_model.py" "$MODEL" >/dev/null

# ---- the app and the indicator ----
# program <crate> <binary>: a release's own binary, or one built here.
program() {
    if [ -x "prebuilt/$2" ]; then
        put 755 "prebuilt/$2" "$BIN/$2"
    elif have cargo; then
        step "Building $2"
        if ! (cd "$1" && cargo build --release --locked); then
            echo "$2 did not build. It needs GTK 4.16, libadwaita 1.7 and gtk4-layer-shell with their headers."
            return 1
        fi
        put 755 "$1/target/release/$2" "$BIN/$2"
    else
        echo "$2 left out: there is no cargo to build it with."
        return 1
    fi
}
if [ "$APP" = 1 ] && program app voice-settings; then
    # The whole path, because a launcher's PATH often lacks ~/.local/bin.
    put 644 app/voice-settings.desktop "$APPS"
    sed -i "s|^Exec=.*|Exec=$BIN/voice-settings|" "$APPS"
fi
if [ "$INDICATOR" = 1 ] && program indicator voice-indicator; then
    cp share/voice-indicator.service "$UNITS/"
else
    INDICATOR=0
fi

# ---- the services ----
sed "s|@ENGINE@|$ENGINE|" share/gvoice.service > "$UNITS/gvoice.service"
systemctl --user daemon-reload
if [ "$START" = 1 ]; then
    # A dictation in hand is finished first; see shutdown() in voice-daemon.
    systemctl --user enable gvoice.service
    systemctl --user restart gvoice.service
    if [ "$INDICATOR" = 1 ]; then
        systemctl --user enable voice-indicator.service
        systemctl --user restart voice-indicator.service
    fi
fi

# ---- the cleanup model ----
if [ "$CLEANUP" = ask ] && [ ! -e "$UNITS/voice-llm.service" ] && have ollama && [ "$YES" = 0 ]; then
    step "A local language model can fix sentences, lists and self-corrections"
    if ask "Fetch it? It is 6 GB, and wants a graphics card with 6 GB free"; then CLEANUP=yes; fi
fi
if [ "$CLEANUP" = yes ]; then
    have ollama || die "--cleanup needs ollama: https://ollama.com/download"
    sed "s|@OLLAMA@|$(command -v ollama)|" share/voice-llm.service > "$UNITS/voice-llm.service"
    systemctl --user daemon-reload
    systemctl --user enable --now voice-llm.service
    model=$(sed -n 's/.*GVOICE_POLISH_MODEL", "\([^"]*\)".*/\1/p' "$ENGINE/polish.py")
    for _ in 1 2 3 4 5 6 7 8 9 10; do
        OLLAMA_HOST=127.0.0.1:11435 ollama list >/dev/null 2>&1 && break
        sleep 1
    done
    step "Fetching the cleanup model $model"
    OLLAMA_HOST=127.0.0.1:11435 ollama pull "$model"
fi

# ---- the key ----
python3 share/keybind.py "$BIN/voice" "${KEY:-auto}" "$YES"

if [ "$START" = 1 ]; then
    # The first start fetches packages and loads the model.
    step "Starting"
    tries=0
    until "$BIN/voice" status 2>/dev/null | grep -q "(loaded)" || [ "$tries" -ge 120 ]; do
        tries=$((tries + 1)); sleep 1
    done
    "$BIN/voice" check || true
fi
step "Done"
