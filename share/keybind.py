#!/usr/bin/env python3
"""Give dictation a key: keybind.py <voice> <"SUPER + R" | auto | none> <1 to not ask>

Adds one line to the Hyprland or sway configuration, after asking. Anywhere else
it says what to bind.
"""

import os
import re
import sys
from pathlib import Path

CANDIDATES = ("SUPER + R", "SUPER + Z", "SUPER + GRAVE", "SUPER + ALT + R")
MODS = {"SUPER": "Mod4", "ALT": "Mod1", "CTRL": "Control", "SHIFT": "Shift"}
SIGN = "Dictation, added by hey-voice"


def config_home():
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")


def texts(folder, suffixes):
    """Every configuration file, without its comments."""
    out = []
    for p in sorted(folder.rglob("*")) if folder.is_dir() else []:
        if p.is_file() and (p.suffix in suffixes or p.name == "config"):
            lines = p.read_text(errors="replace").splitlines()
            out += [ln for ln in lines if not re.match(r"\s*(#|--)", ln)]
    return out


def parts(combo):
    return [p.strip().upper() for p in combo.split("+") if p.strip()]


def taken(combo, lines):
    """Is this combination on any line that binds something? Order and variables aside."""
    *mods, key = parts(combo)
    want = sorted(mods)
    for ln in lines:
        text = ln.upper().replace("$MAINMOD", "SUPER").replace("$MOD", "SUPER").replace("MOD4", "SUPER").replace("MOD1", "ALT")
        if not re.search(r"\bBIND", text):
            continue
        quoted = re.search(r'BIND\w*\(\s*(?:MAINMOD\s*\.\.\s*)?"([^"]+)"', text)
        hypr = re.match(r"\s*BIND\w*\s*=\s*([^,]*),\s*([^,]+)", text)
        sway = re.match(r"\s*BIND(?:SYM|CODE)\s+(?:--\S+\s+)*(\S+)", text)
        if quoted:
            have = [p.strip() for p in quoted[1].split("+") if p.strip()]
            if "MAINMOD" in text:
                have.insert(0, "SUPER")
        elif hypr:
            have = [*re.findall(r"[A-Z]+", hypr[1]), hypr[2].strip()]
        elif sway:
            have = sway[1].split("+")
        else:
            continue
        if have and have[-1] == key and sorted(have[:-1]) == want:
            return True
    return False


def main():
    voice, combo, yes = sys.argv[1], sys.argv[2], sys.argv[3] == "1"
    if combo == "none":
        return
    hypr, sway = config_home() / "hypr", config_home() / "sway"
    on_sway = bool(os.environ.get("SWAYSOCK")) or not hypr.is_dir()
    lua, conf = hypr / "hyprland.lua", hypr / "hyprland.conf"
    if not on_sway and (lua.is_file() or conf.is_file()):
        target, lines = (lua if lua.is_file() else conf), texts(hypr, (".lua", ".conf"))
    elif (sway / "config").is_file():
        target, lines = sway / "config", texts(sway, (".conf",))
    else:
        target, lines = None, []
    if any(re.search(r"\bvoice\W+(key|toggle)\b", ln) for ln in lines):
        return
    free = [c for c in CANDIDATES if not taken(c, lines)] or [CANDIDATES[-1]]
    if combo == "auto":
        combo = free[0]
    elif taken(combo, lines):
        print(f"\n{combo} already does something in {target.parent}. {free[0]} is free.")
        return
    *mods, key = parts(combo)
    if target is None:
        print(f"\nLast step: in your desktop's keyboard settings, give this a key, such as {combo}:\n\n    {voice} key\n")
        return
    if target == lua:
        line = f'-- {SIGN}\nhl.bind("{" + ".join([*mods, key])}", hl.dsp.exec_cmd("{voice} key"))'
    elif target == conf:
        line = f"# {SIGN}\nbind = {' '.join(mods)}, {key}, exec, {voice} key"
    else:
        name = key.lower()
        line = f"# {SIGN}\nbindsym --no-repeat {'+'.join([*(MODS.get(m, m) for m in mods), name])} exec {voice} key"
    print(f"\nThe key for dictation, in {target}:\n\n    {line.splitlines()[1]}\n")
    if not yes:
        if not sys.stdin.isatty() or input("Add it? [Y/n] ").strip().lower().startswith("n"):
            return
    with target.open("a") as f:
        f.write(f"\n{line}\n")
    print(f"{combo} starts and stops dictation, once {'sway' if target.parent == sway else 'Hyprland'} has reloaded its configuration.")


if __name__ == "__main__":
    main()
