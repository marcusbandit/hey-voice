# Hey Voice

Dictation for Linux. Press a key, talk, press it again, and the text lands in the window you were using. Speech is recognised on your own computer.

```bash
curl -L https://github.com/marcusbandit/hey-voice/releases/latest/download/hey-voice-linux-x86_64.tar.gz | tar xz
cd hey-voice
./install.sh
```

The installer asks before it installs packages or edits a config file. `./install.sh --help` lists the options, `voice check` says what is missing, and `./uninstall.sh` takes it away again.

## What you need

| | |
|---|---|
| Desktop | Wayland. Tested on sway. Hyprland and niri are supported but less tested. KDE Plasma is untested and needs `ydotool`, and `kdotool` to recognise terminals. GNOME is not supported yet. |
| Sound | PipeWire |
| Speech model | An NVIDIA card with 4 GB, or a processor with 8 threads and 12 GB of memory, runs `large-v3-turbo`. Anything smaller gets `small`. |
| Cleanup model | Optional: `ollama` and a graphics card with 6 GB free |
| App and indicator | GTK 4.16, libadwaita 1.7, gtk4-layer-shell, and `cargo` if you install from a clone |

## What it does

- Transcribes while you talk, so the text is there when you stop.
- Removes fillers and stutters. With the cleanup model it also applies "no wait, Tuesday" and writes lists as lists.
- Pauses your music while you talk.
- "Hey Voice, make this shorter" changes the selected text.
- Learns a spelling when you fix it right after dictating.
- Records meetings and writes them down.

| Command | |
|---|---|
| `voice key` | start, or stop and type. Give this one a key |
| `voice key stream` | the same, typed while you talk |
| `voice key command` | the same, but what you say is an instruction |
| `voice undo` | swap the last dictation for the words as heard |
| `voice retype` | type the last dictation again |
| `voice languages en da` | the languages you speak, the one to start in first |

While you talk, Escape cancels and Alt+Space changes language on Hyprland and sway. Elsewhere, give `voice cancel` and `voice cycle` keys of their own.

## Your own words

`~/.config/gvoice/vocabulary` holds spellings, one per line:

```
Wayland
Kubernetes = Cooper Netties
you@example.com =~ you at example
```

Rules that depend on the window or the sentence are small Python files in `~/.config/gvoice/rules`. Copy `_template.py` there to start one. Test cases go in `~/.config/gvoice/tests.txt`, and `engine/check` runs them. `GVOICE_RULES_HOME` moves all three somewhere else, such as a repository of your own.

## What leaves your computer

"Look up ..." and "Ask Perplexity ..." open a browser with what you asked. Installing downloads the models. Nothing else is sent anywhere.

Recordings, history and statistics are kept in `~/.local/share/gvoice`. Recordings are deleted oldest first past 1 GB, which `GVOICE_CLIP_BUDGET` changes, in bytes.

## Building on it

| | |
|---|---|
| `engine/` | the daemon, the `voice` command, and what they share |
| `app/` | the settings app |
| `indicator/` | the pill on the screen |
| `integrations/banditshell/` | a launcher plugin for banditshell |

`engine/check` runs the engine's tests. The daemon writes a line of JSON to `~/.local/share/gvoice/events.sock` for every change (`phase`, `level`, `lang`), so a shell can draw its own indicator: install with `--no-indicator`.

MIT. The app includes the [Literata](https://github.com/googlefonts/literata) typeface under the SIL Open Font License.
