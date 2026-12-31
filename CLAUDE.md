# Hey Voice

- Nothing personal goes in here: no names, addresses, machine names or one person's word fixes. Those belong in the user's `~/.config/gvoice`. A rule goes in `engine/rules/` only if everybody needs it.
- `engine/check` runs every engine test. `cargo test` in `app/` and `indicator/`.
- Never restart `gvoice` while `voice status` says it is listening: the recording is only in memory.
- The engine talks to compositors in one place, `engine/desktop.py`. Key binding while recording is in `engine/voice`.
- Text the app shows is in `app/src/strings.rs`, the indicator's in `indicator/src/strings.rs`.
- `app/dev/shots.py` takes screenshots of the app off screen with invented data.
