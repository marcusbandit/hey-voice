//! The settings file, shared with the daemon and the launcher. Edits start from
//! what is on disk, so a key this app does not know survives, and so does a
//! change somebody else made while the window was open.

use crate::net::home;
use gtk::prelude::WidgetExt;
use pango::prelude::FontMapExt;
use serde_json::{Map, Value, json};
use std::path::{Path, PathBuf};

/// Raised when the tour gets new screens, to offer them once more.
const TOUR: i64 = 4;

pub fn config_home() -> PathBuf {
    std::env::var_os("XDG_CONFIG_HOME").map(PathBuf::from).unwrap_or_else(|| home().join(".config"))
}

fn settings_path() -> PathBuf {
    std::env::var_os("GVOICE_SETTINGS")
        .map(PathBuf::from)
        .unwrap_or_else(|| config_home().join("gvoice/settings.json"))
}

fn read(path: &Path) -> Value {
    std::fs::read_to_string(path)
        .ok()
        .and_then(|s| serde_json::from_str::<Value>(&s).ok())
        .filter(Value::is_object)
        .unwrap_or_else(|| json!({}))
}

fn write(path: &Path, v: &Value) {
    if let Some(dir) = path.parent() {
        let _ = std::fs::create_dir_all(dir);
    }
    let tmp = path.with_extension("tmp");
    if std::fs::write(&tmp, format!("{v:#}\n")).is_ok() {
        let _ = std::fs::rename(&tmp, path);
    }
}

/// The settings with what the app needs filled in.
pub fn load() -> Value {
    let mut v = read(&settings_path());
    let o = v.as_object_mut().unwrap();
    for part in ["media", "cleanup"] {
        if !o.get(part).is_some_and(Value::is_object) {
            o.insert(part.into(), json!({}));
        }
    }
    let m = o["media"].as_object_mut().unwrap();
    m.entry("players").or_insert(json!("pause"));
    m.entry("others").or_insert(json!("nothing"));
    m.entry("dim_to").or_insert(json!(20));
    if !m.get("apps").is_some_and(Value::is_array) {
        m.insert("apps".into(), json!([]));
    }
    let c = o["cleanup"].as_object_mut().unwrap();
    c.entry("level").or_insert(json!("medium"));
    c.entry("wait").or_insert(json!(1.2));
    if !o.get("microphones").is_some_and(Value::is_array) {
        o.insert("microphones".into(), json!([]));
    }
    if !o.get("languages").and_then(Value::as_array).is_some_and(|a| !a.is_empty()) {
        o.insert("languages".into(), json!(["en"]));
    }
    o.entry("microphone").or_insert(json!("default"));
    o.entry("learn").or_insert(json!(true));
    o.entry("output").or_insert(json!("auto"));
    v
}

pub fn edit(f: impl FnOnce(&mut Map<String, Value>)) {
    let mut v = load();
    f(v.as_object_mut().unwrap());
    write(&settings_path(), &v);
}

/// The typeface of what was said. It comes with the app and is only seen by it.
pub fn bring_fonts() {
    const LITERATA: &[u8] = include_bytes!("../data/Literata.ttf");
    let dir = std::env::var_os("XDG_CACHE_HOME").map(PathBuf::from).unwrap_or_else(|| home().join(".cache")).join("gvoice");
    let file = dir.join("Literata.ttf");
    if std::fs::metadata(&file).map(|m| m.len()).ok() != Some(LITERATA.len() as u64) {
        let _ = std::fs::create_dir_all(&dir);
        let _ = std::fs::write(&file, LITERATA);
    }
    let map = gtk::Label::new(None).pango_context().font_map();
    if let Some(Err(e)) = map.map(|m| m.add_font_file(&file)) {
        eprintln!("the typeface did not load: {e}");
    }
}

fn app_state() -> PathBuf {
    settings_path().with_file_name("app.json")
}

#[derive(Clone, Copy, PartialEq, Debug)]
pub enum Tour {
    Full,
    /// Only the screens added after this version, the last one this person saw.
    Since(i64),
    Seen,
}

pub fn tour() -> Tour {
    if !load()["onboarded"].as_bool().unwrap_or(false) {
        Tour::Full
    } else {
        match read(&app_state())["tour"].as_i64().unwrap_or(1) {
            seen if seen < TOUR => Tour::Since(seen),
            _ => Tour::Seen,
        }
    }
}

/// Kept in a file of the app's own: the daemon drops keys it does not know
/// when it saves the settings.
pub fn tour_seen() {
    let mut v = read(&app_state());
    v["tour"] = json!(TOUR);
    write(&app_state(), &v);
}

pub fn onboarded() {
    if !load()["onboarded"].as_bool().unwrap_or(false) {
        edit(|s| {
            s.insert("onboarded".into(), json!(true));
        });
    }
}

/// Microphones seen before, so one that is unplugged still has its name.
pub fn microphone_titles() -> Map<String, Value> {
    read(&app_state())["microphones"].as_object().cloned().unwrap_or_default()
}

pub fn remember_microphones(found: &[(String, String)]) {
    let mut titles = microphone_titles();
    let before = titles.clone();
    for (name, title) in found {
        titles.insert(name.clone(), json!(title));
    }
    if titles != before {
        let mut v = read(&app_state());
        v["microphones"] = Value::Object(titles);
        write(&app_state(), &v);
    }
}
