//! What happens to other sound while dictating: the rows of the settings page
//! and the live list of what is playing.

use crate::net;
use crate::store;
use crate::strings as s;
use crate::ui::{self, stacked_row, toggles};
use adw::prelude::*;
use gtk::glib;
use serde_json::{Map, Value, json};
use std::cell::{Cell, RefCell};
use std::rc::Rc;

pub struct Sound {
    pub groups: Vec<adw::PreferencesGroup>,
    /// The same list for the tour, without buttons.
    pub preview: gtk::ListBox,
    sources: RefCell<Vec<Value>>,
    holding: RefCell<Vec<String>>,
    last: RefCell<String>,
    asking: Cell<bool>,
    /// Every app that makes sound or has a rule, then the row to add one.
    apps: gtk::ListBox,
    app_rows: RefCell<Vec<Rc<AppRow>>>,
    dim_row: adw::PreferencesRow,
}

/// What a row of the list shows. Rows stay and only change what they say, so
/// nothing moves under the pointer and no open menu closes.
#[derive(Clone, PartialEq, Debug)]
struct Fact {
    /// What its rule looks for, or would look for.
    key: String,
    name: String,
    under: String,
    icon: &'static str,
    /// Place in the menu: 0 is no rule of its own.
    pick: u32,
    usual: String,
    /// Shown while its own rule dims it.
    dim: Option<i64>,
}

struct AppRow {
    key: String,
    row: adw::PreferencesRow,
    icon: gtk::Image,
    name: gtk::Label,
    under: gtk::Label,
    menu: gtk::DropDown,
    dim: adw::Bin,
    fact: RefCell<Option<Fact>>,
    /// The menu is being set, not chosen from.
    quiet: Cell<bool>,
}

fn media() -> Map<String, Value> {
    store::load()["media"].as_object().cloned().unwrap_or_default()
}

fn dim_to(media: &Map<String, Value>) -> i64 {
    media.get("dim_to").and_then(Value::as_i64).unwrap_or(20)
}

fn rule_mut<'a>(media: &'a mut Map<String, Value>, m: &str) -> Option<&'a mut Value> {
    media.get_mut("apps")?.as_array_mut()?.iter_mut().find(|r| r["match"] == m)
}

fn capitalise(t: &str) -> String {
    let mut c = t.chars();
    c.next().map(|f| f.to_uppercase().collect::<String>() + c.as_str()).unwrap_or_default()
}

fn dim_slider(value: i64, on_change: impl Fn(i64) + 'static) -> gtk::Box {
    let b = ui::slider(value as f64, (0.0, 90.0, 5.0), "dim", |v| s::percent(v as i64), move |v| on_change(v as i64));
    b.set_hexpand(true);
    b
}

impl Sound {
    pub fn new() -> Rc<Self> {
        let apps_group = adw::PreferencesGroup::builder().title(s::SOUND_APPS).build();
        let hold = hold_button();
        hold.remove_css_class("pill");
        hold.remove_css_class("suggested-action");
        apps_group.set_header_suffix(Some(&hold));
        let apps = gtk::ListBox::builder().selection_mode(gtk::SelectionMode::None).css_classes(["boxed-list"]).build();
        apps_group.add(&apps);
        let everywhere = adw::PreferencesGroup::builder().title(s::EVERYWHERE).build();
        let (players, players_controls) = stacked_row(s::MUSIC, None);
        let (others, others_controls) = stacked_row(s::OTHER_SOUND, None);
        let (dim_row, dim_controls) = stacked_row(s::DIM_TO, None);
        everywhere.add(&players);
        everywhere.add(&others);
        everywhere.add(&dim_row);
        let entry = adw::EntryRow::builder().title(s::ADD_APP).show_apply_button(true).css_classes(["adds"]).build();
        entry.add_prefix(&gtk::Image::from_icon_name("list-add-symbolic"));
        apps.append(&entry);

        let sound = Rc::new(Self {
            groups: vec![everywhere, apps_group],
            preview: gtk::ListBox::builder()
                .selection_mode(gtk::SelectionMode::None)
                .css_classes(["boxed-list"])
                .build(),
            sources: RefCell::default(),
            holding: RefCell::default(),
            last: RefCell::default(),
            asking: Cell::new(false),
            apps,
            app_rows: RefCell::default(),
            dim_row,
        });

        let u = sound.clone();
        entry.connect_apply(move |e| {
            let text = e.text().to_string();
            e.set_text("");
            u.add_rule(&text, "");
        });
        let now = media();
        for (key, choices, otherwise, controls) in [
            ("players", &s::PLAYER_CHOICES, "pause", &players_controls),
            ("others", &s::OTHER_CHOICES, "nothing", &others_controls),
        ] {
            let g = toggles(choices, now[key].as_str().unwrap_or(otherwise));
            let u = sound.clone();
            g.connect_active_name_notify(move |g| {
                if let Some(n) = g.active_name() {
                    u.edit(|m| {
                        m.insert(key.into(), json!(n.as_str()));
                    });
                    u.render_apps();
                }
            });
            controls.append(&g);
        }
        let u = sound.clone();
        dim_controls.append(&dim_slider(dim_to(&now), move |v| {
            u.edit(|m| {
                m.insert("dim_to".into(), json!(v));
            });
        }));
        sound.render_apps();
        sound.render_preview();
        sound
    }

    fn edit(self: &Rc<Self>, f: impl FnOnce(&mut Map<String, Value>)) {
        store::edit(|all| f(all["media"].as_object_mut().unwrap()));
        self.refresh(|_| {});
    }

    /// Ask what is playing. then gets the daemon's phase, or None when it is gone.
    pub fn refresh(self: &Rc<Self>, then: impl FnOnce(Option<String>) + 'static) {
        self.asking.set(true);
        let sound = self.clone();
        net::ask("/api/media", move |got| {
            sound.asking.set(false);
            let snap = got.ok();
            let phase = snap.as_ref().map(|v| v["phase"].as_str().unwrap_or("idle").to_string());
            sound.show(snap);
            then(phase);
        });
    }

    pub fn is_asking(&self) -> bool {
        self.asking.get()
    }

    fn show(self: &Rc<Self>, snap: Option<Value>) {
        let key = snap.as_ref().map(Value::to_string).unwrap_or_default();
        if *self.last.borrow() == key {
            return;
        }
        self.last.replace(key);
        let snap = snap.unwrap_or_default();
        *self.sources.borrow_mut() = snap["sources"].as_array().cloned().unwrap_or_default();
        *self.holding.borrow_mut() = snap["holding"]
            .as_array()
            .map(|a| a.iter().filter_map(|v| v.as_str().map(String::from)).collect())
            .unwrap_or_default();
        self.render_preview();
        self.render_apps();
    }

    fn preview_rows(&self) -> Vec<adw::ActionRow> {
        let holding = self.holding.borrow();
        self.sources
            .borrow()
            .iter()
            .map(|src| {
                let held = is_held(src, &holding);
                let playing = src["playing"].as_bool().unwrap_or(false);
                let subtitle = doing(src, held);
                let row = adw::ActionRow::builder()
                    .title(glib::markup_escape_text(src["name"].as_str().unwrap_or("?")))
                    .subtitle(glib::markup_escape_text(&subtitle))
                    .subtitle_lines(1)
                    .build();
                let icon = gtk::Image::from_icon_name(sign(held, playing));
                if !playing && !held {
                    icon.add_css_class("quiet");
                }
                row.add_prefix(&icon);
                let action = src["action"].as_str().unwrap_or("nothing");
                let label = gtk::Label::new(Some(src["effect"].as_str().unwrap_or_default()));
                label.add_css_class(&format!("fate-{action}"));
                if !playing && !held {
                    label.add_css_class("dim-label");
                }
                row.add_suffix(&label);
                row
            })
            .collect()
    }

    fn render_preview(&self) {
        self.preview.remove_all();
        let mut rows = self.preview_rows();
        if rows.is_empty() {
            rows.push(adw::ActionRow::builder().title(s::NOTHING_PLAYING).css_classes(["quiet"]).build());
        }
        for row in rows {
            self.preview.append(&row);
        }
    }

    fn add_rule(self: &Rc<Self>, m: &str, name: &str) {
        let m = m.trim().to_lowercase();
        if m.is_empty() {
            return;
        }
        self.edit(|media| {
            let dim = dim_to(media);
            let apps = media.get_mut("apps").unwrap().as_array_mut().unwrap();
            if apps.iter().any(|r| r["match"] == m.as_str()) {
                return;
            }
            let mut rule = json!({"match": m, "action": "dim", "dim_to": dim});
            if !name.is_empty() {
                rule["name"] = json!(name);
            }
            apps.push(rule);
        });
        self.render_apps();
    }

    /// The apps to list: those that make sound first, then rules that wait for theirs.
    fn facts(&self) -> Vec<Fact> {
        let media = media();
        let rules = media["apps"].as_array().cloned().unwrap_or_default();
        let holding = self.holding.borrow();
        let mut out: Vec<Fact> = Vec::new();
        let about = |rule: Option<&Value>| {
            let action = rule.map(|r| r["action"].as_str().unwrap_or("dim"));
            let pick = action.and_then(|a| s::APP_CHOICES.iter().position(|(n, _)| *n == a)).map_or(0, |i| i as u32 + 1);
            let dim = rule.filter(|_| action == Some("dim")).map(|r| r["dim_to"].as_i64().unwrap_or(dim_to(&media)));
            (pick, dim)
        };
        for src in self.sources.borrow().iter() {
            let key = src["rule"].as_str().or(src["match"].as_str()).unwrap_or_default().to_string();
            // Two streams of one app are one row, and the one that plays speaks for it.
            if key.is_empty() || out.iter().any(|f| f.key == key) {
                continue;
            }
            let rule = rules.iter().find(|r| r["match"] == key.as_str());
            let (pick, dim) = about(rule);
            let held = is_held(src, &holding);
            let playing = src["playing"].as_bool().unwrap_or(false);
            let named = rule.and_then(|r| r["name"].as_str()).filter(|n| !n.is_empty());
            let usual = if src["kind"] == "player" {
                choice(&s::PLAYER_CHOICES, media["players"].as_str().unwrap_or("pause"))
            } else {
                choice(&s::OTHER_CHOICES, media["others"].as_str().unwrap_or("nothing"))
            };
            out.push(Fact {
                name: named.or(src["name"].as_str()).unwrap_or("?").into(),
                under: doing(src, held),
                icon: sign(held, playing),
                pick,
                usual: s::usual_sound(usual),
                dim,
                key,
            });
        }
        for rule in &rules {
            let key = rule["match"].as_str().unwrap_or_default().to_string();
            if out.iter().any(|f| f.key == key) {
                continue;
            }
            let (pick, dim) = about(Some(rule));
            let name = rule["name"].as_str().filter(|n| !n.is_empty()).map_or_else(|| capitalise(&key), String::from);
            let under = if name.to_lowercase() == key { s::NOT_PLAYING.into() } else { s::rule_matches(&key) };
            out.push(Fact { name, under, icon: sign(false, false), pick, usual: s::USUAL_SOUND.into(), dim, key });
        }
        out
    }

    fn render_apps(self: &Rc<Self>) {
        let now = media();
        self.dim_row.set_visible(now["players"] == "dim" || now["others"] == "dim");
        let facts = self.facts();
        self.app_rows.borrow_mut().retain(|r| {
            let stays = facts.iter().any(|f| f.key == r.key);
            if !stays {
                self.apps.remove(&r.row);
            }
            stays
        });
        for fact in facts {
            let known = self.app_rows.borrow().iter().find(|r| r.key == fact.key).cloned();
            let row = known.unwrap_or_else(|| {
                let row = AppRow::new(self, &fact.key);
                let mut rows = self.app_rows.borrow_mut();
                self.apps.insert(&row.row, rows.len() as i32);
                rows.push(row.clone());
                row
            });
            row.show(self, fact);
        }
    }

    /// Menu places as in Fact: 0 takes the rule away.
    fn choose(self: &Rc<Self>, key: &str, name: &str, pick: u32) {
        let action = pick.checked_sub(1).and_then(|i| s::APP_CHOICES.get(i as usize)).map(|(n, _)| *n);
        self.edit(|media| {
            let dim = dim_to(media);
            let Some(action) = action else {
                if let Some(a) = media.get_mut("apps").and_then(Value::as_array_mut) {
                    a.retain(|r| r["match"] != key);
                }
                return;
            };
            if rule_mut(media, key).is_none() {
                if let Some(a) = media.get_mut("apps").and_then(Value::as_array_mut) {
                    a.push(json!({"match": key, "name": name}));
                }
            }
            if let Some(r) = rule_mut(media, key) {
                r["action"] = json!(action);
                if action == "dim" && r.get("dim_to").is_none() {
                    r["dim_to"] = json!(dim);
                }
            }
        });
        // The menu that asked is still closing.
        let sound = self.clone();
        glib::idle_add_local_once(move || sound.render_apps());
    }
}

fn choice(all: &[(&str, &'static str)], name: &str) -> &'static str {
    all.iter().find(|(n, _)| *n == name).map_or("", |(_, label)| label)
}

fn is_held(src: &Value, holding: &[String]) -> bool {
    holding.iter().any(|h| src["id"] == h.as_str())
}

fn doing(src: &Value, held: bool) -> String {
    let playing = src["playing"].as_bool().unwrap_or(false);
    let text = if held {
        s::WAITING
    } else if playing {
        src["title"].as_str().filter(|t| !t.is_empty()).unwrap_or(s::PLAYING)
    } else {
        s::NOT_PLAYING
    };
    text.to_string()
}

fn sign(held: bool, playing: bool) -> &'static str {
    if held {
        "media-playback-pause-symbolic"
    } else if playing {
        "audio-volume-high-symbolic"
    } else {
        "audio-volume-muted-symbolic"
    }
}

impl AppRow {
    fn new(sound: &Rc<Sound>, key: &str) -> Rc<Self> {
        let icon = gtk::Image::new();
        let line = |classes: &[&str]| {
            let l = ui::label("", classes);
            l.set_wrap(false);
            l.set_ellipsize(gtk::pango::EllipsizeMode::End);
            l
        };
        let (name, under) = (line(&[]), line(&["quiet", "fine"]));
        let words = gtk::Box::builder().orientation(gtk::Orientation::Vertical).spacing(2).hexpand(true).build();
        words.set_valign(gtk::Align::Center);
        words.append(&name);
        words.append(&under);
        let mut choices = vec![s::USUAL_SOUND];
        choices.extend(s::APP_CHOICES.iter().map(|(_, label)| *label));
        let menu = gtk::DropDown::from_strings(&choices);
        menu.set_valign(gtk::Align::Center);
        let top = gtk::Box::new(gtk::Orientation::Horizontal, 12);
        top.append(&icon);
        top.append(&words);
        top.append(&menu);
        let dim = adw::Bin::new();
        let all = gtk::Box::new(gtk::Orientation::Vertical, 0);
        all.append(&top);
        all.append(&dim);
        for set in [gtk::Widget::set_margin_top, gtk::Widget::set_margin_bottom] {
            set(all.upcast_ref(), 9);
        }
        all.set_margin_start(12);
        all.set_margin_end(12);
        let row = adw::PreferencesRow::builder().activatable(false).child(&all).build();
        let me = Rc::new(Self {
            key: key.to_string(),
            row,
            icon,
            name,
            under,
            menu,
            dim,
            fact: RefCell::default(),
            quiet: Cell::new(false),
        });
        let (weak, sound) = (Rc::downgrade(&me), Rc::downgrade(sound));
        me.menu.connect_selected_notify(move |m| {
            let (Some(me), Some(sound)) = (weak.upgrade(), sound.upgrade()) else { return };
            if !me.quiet.get() {
                sound.choose(&me.key, &me.name.label(), m.selected());
            }
        });
        me
    }

    fn show(self: &Rc<Self>, sound: &Rc<Sound>, fact: Fact) {
        let before = self.fact.replace(Some(fact.clone()));
        if before.as_ref() == Some(&fact) {
            return;
        }
        self.quiet.set(true);
        self.icon.set_icon_name(Some(fact.icon));
        self.icon.set_css_classes(if fact.icon == sign(false, false) { &["quiet"] } else { &[] });
        self.name.set_label(&fact.name);
        self.row.set_title(&glib::markup_escape_text(&fact.name));
        self.under.set_label(&fact.under);
        self.menu.update_property(&[gtk::accessible::Property::Label(&fact.name)]);
        if before.as_ref().is_none_or(|b| b.usual != fact.usual) {
            if let Some(list) = self.menu.model().and_downcast::<gtk::StringList>() {
                list.splice(0, 1, &[&fact.usual]);
            }
        }
        if self.menu.selected() != fact.pick {
            self.menu.set_selected(fact.pick);
        }
        // The slider stays while it is dragged; it only comes and goes with the rule.
        if before.as_ref().is_none_or(|b| b.dim.is_some() != fact.dim.is_some()) {
            let slider = fact.dim.map(|value| {
                let (sound, key) = (sound.clone(), self.key.clone());
                let slider = dim_slider(value, move |v| {
                    sound.edit(|media| {
                        if let Some(r) = rule_mut(media, &key) {
                            r["dim_to"] = json!(v);
                        }
                    });
                });
                slider.set_margin_top(8);
                slider.set_margin_start(28);
                slider
            });
            self.dim.set_child(slider.as_ref());
        }
        self.quiet.set(false);
    }
}

pub fn hold_button() -> gtk::Button {
    let button = gtk::Button::builder()
        .label(s::HOLD)
        .valign(gtk::Align::Center)
        .halign(gtk::Align::Center)
        .css_classes(["pill", "suggested-action", "hold"])
        .build();
    let gesture = gtk::GestureClick::new();
    gesture.set_propagation_phase(gtk::PropagationPhase::Capture);
    let b = button.clone();
    gesture.connect_pressed(move |_, _, _, _| {
        b.add_css_class("down");
        b.set_label(s::LET_GO);
        net::ask("/api/media/try?s=10", |_| {});
    });
    let b = button.clone();
    let lift = move || {
        if b.has_css_class("down") {
            b.remove_css_class("down");
            b.set_label(s::HOLD);
            net::ask("/api/media/release", |_| {});
        }
    };
    let l = lift.clone();
    gesture.connect_released(move |_, _, _, _| l());
    gesture.connect_stopped(move |_| lift());
    button.add_controller(gesture);
    button
}
