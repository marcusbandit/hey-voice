//! Which key runs which `voice` command, read from the Hyprland, sway or niri config.

use crate::store::config_home;
use adw::prelude::*;
use std::path::Path;

/// (command, keys) such as ("voice key", "SUPER + R").
pub type Bind = (String, String);

/// The desktop in use, which decides whose config counts and which keys exist.
#[derive(Clone, Copy, PartialEq, Debug)]
pub enum Desktop {
    Hyprland,
    Sway,
    Niri,
    Other,
}

pub fn desktop() -> Desktop {
    let set = |name| std::env::var_os(name).is_some();
    if set("HYPRLAND_INSTANCE_SIGNATURE") {
        Desktop::Hyprland
    } else if set("SWAYSOCK") {
        Desktop::Sway
    } else if set("NIRI_SOCKET") {
        Desktop::Niri
    } else {
        Desktop::Other
    }
}

/// `voice key` can bind Escape and Alt + Space itself on these.
pub fn binds_while_talking() -> bool {
    matches!(desktop(), Desktop::Hyprland | Desktop::Sway)
}

pub fn find() -> Vec<Bind> {
    let mut out = Vec::new();
    for name in ["hypr", "sway", "niri"] {
        walk(&config_home().join(name), 0, &mut out);
    }
    out
}

fn walk(dir: &Path, depth: usize, out: &mut Vec<Bind>) {
    let Ok(entries) = std::fs::read_dir(dir) else { return };
    for e in entries.flatten() {
        let path = e.path();
        if path.is_dir() {
            if depth < 4 {
                walk(&path, depth + 1, out);
            }
        } else if path.file_name().is_some_and(|n| n == "config")
            || path.extension().is_some_and(|x| x == "lua" || x == "conf" || x == "kdl")
        {
            out.extend(std::fs::read_to_string(&path).unwrap_or_default().lines().filter_map(bind));
        }
    }
}

/// The `voice ...` in a command line, however the program is written.
fn ours(command: &str) -> Option<String> {
    let mut words = command.split_whitespace();
    let program = words.next()?;
    (program == "voice" || program.ends_with("/voice")).then_some(())?;
    Some(std::iter::once("voice").chain(words).collect::<Vec<_>>().join(" "))
}

/// Mod4+Shift+r as SUPER + SHIFT + R.
fn combo<'a>(keys: impl Iterator<Item = &'a str>) -> String {
    keys.map(|k| match k.trim().to_uppercase().as_str() {
        "$MOD" | "$MAINMOD" | "MOD4" | "MOD" => "SUPER".to_string(),
        "MOD1" => "ALT".to_string(),
        "CONTROL" => "CTRL".to_string(),
        k => k.to_string(),
    })
    .collect::<Vec<_>>()
    .join(" + ")
}

/// One line that binds a key, in any of:
///
///   hl.bind("SUPER + R", hl.dsp.exec_cmd("voice key"))
///   bind = SUPER, R, exec, voice key
///   bindsym $mod+r exec voice key
///   Mod+R { spawn "voice" "key"; }
fn bind(line: &str) -> Option<Bind> {
    let line = line.trim();
    if line.starts_with("hl.bind(") {
        let quoted: Vec<&str> = line.split('"').skip(1).step_by(2).collect();
        let command = quoted.iter().skip(1).find_map(|q| ours(q))?;
        return Some((command, quoted[0].to_string()));
    }
    if let Some(rest) = line.strip_prefix("bindsym ").or_else(|| line.strip_prefix("bindcode ")) {
        let mut words = rest.split_whitespace().skip_while(|w| w.starts_with("--"));
        let keys = combo(words.next()?.split('+'));
        let command: Vec<&str> = words.skip_while(|w| *w == "exec" || w.starts_with("--")).collect();
        return Some((ours(&command.join(" "))?, keys));
    }
    if let Some((keys, action)) = line.split_once('{').filter(|(_, a)| a.trim_start().starts_with("spawn")) {
        let command: Vec<&str> = action.split('"').skip(1).step_by(2).collect();
        return Some((ours(&command.join(" "))?, combo(keys.split_whitespace().next()?.split('+'))));
    }
    let (name, rest) = line.split_once('=')?;
    if !name.trim().starts_with("bind") {
        return None;
    }
    let parts: Vec<&str> = rest.splitn(4, ',').map(str::trim).collect();
    let [mods, key, "exec", command] = parts[..] else { return None };
    Some((ours(command)?, combo(mods.split_whitespace().chain([key]))))
}

pub fn of<'a>(binds: &'a [Bind], commands: &[&str]) -> Option<&'a str> {
    binds.iter().find(|(c, _)| commands.iter().any(|w| c.eq_ignore_ascii_case(w))).map(|(_, k)| k.as_str())
}

/// "SUPER + SHIFT + R" as three key caps.
pub fn caps(combo: &str) -> gtk::Box {
    let b = gtk::Box::new(gtk::Orientation::Horizontal, 5);
    b.set_valign(gtk::Align::Center);
    for key in combo.split('+').map(str::trim).filter(|k| !k.is_empty()) {
        let name = match key.to_uppercase().as_str() {
            "ESCAPE" => "Esc".to_string(),
            k if k.chars().count() > 1 => {
                let k = k.to_lowercase();
                k[..1].to_uppercase() + &k[1..]
            }
            k => k.to_string(),
        };
        b.append(&gtk::Label::builder().label(name).css_classes(["key"]).build());
    }
    b
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_every_kind_of_config() {
        let want = Some(("voice key".to_string(), "SUPER + R".to_string()));
        assert_eq!(bind(r#"hl.bind("SUPER + R", hl.dsp.exec_cmd("voice key"))"#), want);
        assert_eq!(bind("bind = SUPER, R, exec, voice key"), want);
        assert_eq!(bind(r#"-- hl.bind("SUPER + R", hl.dsp.exec_cmd("voice key"))"#), None);
        assert_eq!(bind("bind = $mainMod, R, exec, ~/.local/bin/voice key"), want);
        assert_eq!(bind("bindsym --no-repeat Mod4+r exec /opt/you/bin/voice key"), want);
        assert_eq!(bind("bindsym $mod+r exec --no-startup-id voice key"), want);
        assert_eq!(bind(r#"Mod+R repeat=false { spawn "voice" "key"; }"#), want);
        assert_eq!(bind("bind = SUPER, V, exec, invoice key"), None);
        assert_eq!(bind("bindsym $mod+Return exec foot"), None);
        assert_eq!(bind(r#"hl.bind("SUPER + T", hl.dsp.exec_cmd("kitty"))"#), None);
    }
}
