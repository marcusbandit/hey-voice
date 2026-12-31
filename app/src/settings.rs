//! Cleanup, output, microphones, and the sound groups.

use crate::languages::Languages;
use crate::net::{self, Fault};
use crate::sound::Sound;
use crate::store;
use crate::strings as s;
use crate::ui::{self, label, stacked_row, toggles};
use crate::Page;
use adw::prelude::*;
use gtk::{gdk, glib};
use serde_json::json;
use std::cell::RefCell;
use std::rc::Rc;

/// The longest wait the slider offers. A longer one from elsewhere is kept.
const WAIT_MAX: f64 = 5.0;

pub struct Settings {
    pub root: gtk::Box,
    banner: adw::Banner,
    ranked: adw::PreferencesGroup,
    ranked_rows: RefCell<Vec<gtk::Widget>>,
    /// (name, title) of every microphone plugged in; None until the daemon said.
    plugged: RefCell<Option<Vec<(String, String)>>>,
}

/// The invented sentence as said and as typed, and a way to change the strength.
pub fn cleanup_example(level: &str) -> (gtk::Box, impl Fn(&str) + Clone + 'static) {
    let b = gtk::Box::new(gtk::Orientation::Vertical, 6);
    let said = label("", &["example-text", "before"]);
    let typed = label("", &["example-text"]);
    b.append(&label(s::SAID, &["example-name"]));
    b.append(&said);
    let second = label(s::TYPED, &["example-name"]);
    second.set_margin_top(12);
    b.append(&second);
    b.append(&typed);
    let set = move |level: &str| {
        said.set_markup(&struck(level));
        typed.set_label(s::example_typed(level));
    };
    set(level);
    (b, set)
}

/// The said sentence with what this strength takes out struck through.
fn struck(level: &str) -> String {
    let mut out = String::new();
    for (i, part) in s::EXAMPLE_SAID.split("[[").enumerate() {
        let (cut, rest) = part.split_once("]]").unwrap_or(("", part));
        // The second mark is a correction, which light leaves alone.
        let gone = match level {
            "none" => false,
            "light" => i != 2,
            _ => true,
        };
        let cut = glib::markup_escape_text(cut);
        out += &if gone && !cut.is_empty() { format!("<s>{cut}</s>") } else { cut.to_string() };
        out += &glib::markup_escape_text(rest);
    }
    out
}

pub fn level() -> String {
    store::load()["cleanup"]["level"].as_str().unwrap_or("medium").to_string()
}

pub fn set_level(level: &str) {
    store::edit(|all| all["cleanup"]["level"] = json!(level));
}

pub fn learn_switch() -> adw::SwitchRow {
    let learn = adw::SwitchRow::builder()
        .title(s::LEARN)
        .active(store::load()["learn"].as_bool().unwrap_or(true))
        .build();
    learn.connect_active_notify(|r| {
        let on = r.is_active();
        store::edit(|all| {
            all.insert("learn".into(), json!(on));
        });
    });
    learn
}

impl Settings {
    pub fn new(sound: &Rc<Sound>) -> Rc<Self> {
        let now = store::load();
        let page = ui::Columns::new();

        let cleanup = adw::PreferencesGroup::builder().title(s::CLEANUP).build();
        let (row, controls) = stacked_row(s::STRENGTH, None);
        let level = level();
        let strength = toggles(&s::LEVELS, &level);
        controls.append(&strength);
        cleanup.add(&row);
        let (example, show) = cleanup_example(&level);
        for set in [gtk::Widget::set_margin_top, gtk::Widget::set_margin_bottom] {
            set(example.upcast_ref(), 14);
        }
        example.set_margin_start(12);
        example.set_margin_end(12);
        let holder = adw::PreferencesRow::builder().activatable(false).child(&example).build();
        cleanup.add(&holder);
        let (wait_row, controls) = stacked_row(s::LONGEST_WAIT, None);
        let wait = now["cleanup"]["wait"].as_f64().unwrap_or(1.2);
        let slider = ui::slider(wait, (0.0, WAIT_MAX.max(wait), 0.1), "", s::seconds, |v| {
            store::edit(|all| all["cleanup"]["wait"] = json!((v * 10.0).round() / 10.0));
        });
        slider.set_hexpand(true);
        controls.append(&slider);
        wait_row.set_sensitive(level != "none");
        cleanup.add(&wait_row);
        strength.connect_active_name_notify(move |g| {
            if let Some(pick) = g.active_name() {
                set_level(&pick);
                show(&pick);
                wait_row.set_sensitive(pick != "none");
            }
        });
        cleanup.add(&learn_switch());
        page.left.append(&cleanup);

        let output = adw::PreferencesGroup::new();
        let (row, controls) = stacked_row(s::OUTPUT, None);
        let pick = toggles(&s::OUTPUTS, now["output"].as_str().unwrap_or("auto"));
        pick.connect_active_name_notify(|g| {
            if let Some(n) = g.active_name() {
                store::edit(|all| {
                    all.insert("output".into(), json!(n.as_str()));
                });
            }
        });
        controls.append(&pick);
        output.add(&row);

        let ranked = adw::PreferencesGroup::builder().title(s::MICROPHONES).build();
        page.left.append(&Languages::new(s::LANGUAGES_SPOKEN).group);
        page.left.append(&ranked);
        page.left.append(&output);
        for g in &sound.groups {
            page.right.append(g);
        }

        let banner = adw::Banner::new("");
        banner.connect_button_clicked(|_| ui::start_daemon());
        let root = gtk::Box::new(gtk::Orientation::Vertical, 0);
        root.append(&banner);
        root.append(&page.root);
        let settings = Rc::new(Self {
            root,
            banner,
            ranked,
            ranked_rows: RefCell::default(),
            plugged: RefCell::default(),
        });
        settings.render_microphones();
        settings
    }

    fn order() -> Vec<String> {
        store::load()["microphones"]
            .as_array()
            .map(|a| a.iter().filter_map(|m| m.as_str().map(String::from)).collect())
            .unwrap_or_default()
    }

    fn reorder(self: &Rc<Self>, f: impl FnOnce(&mut Vec<String>)) {
        let mut order = Self::order();
        f(&mut order);
        store::edit(|all| {
            all.insert("microphones".into(), json!(order));
        });
        // The row that asked is still handling its click.
        let page = self.clone();
        glib::idle_add_local_once(move || page.render_microphones());
    }

    fn render_microphones(self: &Rc<Self>) {
        for w in self.ranked_rows.borrow_mut().drain(..) {
            self.ranked.remove(&w);
        }
        let order = Self::order();
        let plugged = self.plugged.borrow().clone();
        let known = store::microphone_titles();
        let title = |name: &str| known.get(name).and_then(|t| t.as_str()).unwrap_or(name).to_string();
        for (i, name) in order.iter().enumerate() {
            let here = plugged.as_ref().is_none_or(|p| p.iter().any(|(n, _)| n == name));
            let row = self.ranked_row(i, &title(name));
            if !here {
                row.set_subtitle(s::UNPLUGGED);
                row.add_css_class("quiet");
            }
            let grip = gtk::Image::from_icon_name("list-drag-handle-symbolic");
            grip.add_css_class("quiet");
            row.add_prefix(&grip);
            for (icon, tip, to) in [("go-up-symbolic", s::MOVE_UP, i.checked_sub(1)), ("go-down-symbolic", s::MOVE_DOWN, Some(i + 1))] {
                let b = ui::icon_button(icon, tip);
                let to = to.filter(|t| *t < order.len());
                b.set_sensitive(to.is_some());
                let page = Rc::downgrade(self);
                b.connect_clicked(move |_| {
                    if let (Some(page), Some(to)) = (page.upgrade(), to) {
                        page.reorder(|o| o.swap(i, to));
                    }
                });
                row.add_suffix(&b);
            }
            let off = ui::icon_button("list-remove-symbolic", s::UNRANK_IT);
            let page = Rc::downgrade(self);
            off.connect_clicked(move |_| {
                if let Some(page) = page.upgrade() {
                    page.reorder(|o| {
                        o.remove(i);
                    });
                }
            });
            row.add_suffix(&off);
            self.draggable(&row, i);
            self.ranked.add(&row);
            self.ranked_rows.borrow_mut().push(row.upcast());
        }
        let last = store::load()["microphone"].as_str().unwrap_or("default").to_string();
        let last = if last == "default" { s::SYSTEM_MICROPHONE.to_string() } else { title(&last) };
        let row = if order.is_empty() {
            // One of one needs no number, only to be seen as the one in use.
            let row = adw::ActionRow::builder().title(glib::markup_escape_text(&last)).build();
            let used = gtk::Image::builder().icon_name("object-select-symbolic").pixel_size(14).css_classes(["used"]).build();
            row.add_prefix(&used);
            row
        } else {
            self.ranked_row(order.len(), &last)
        };
        if !order.is_empty() {
            // Lines up with the rows that can move.
            let gap = gtk::Image::from_icon_name("list-drag-handle-symbolic");
            gap.set_opacity(0.0);
            row.add_prefix(&gap);
        }
        self.ranked.add(&row);
        self.ranked_rows.borrow_mut().push(row.upcast());

        let rest: Vec<(String, String)> =
            plugged.unwrap_or_default().into_iter().filter(|(n, _)| !order.contains(n)).collect();
        for (name, title) in rest {
            let row = adw::ActionRow::builder().title(glib::markup_escape_text(&title)).build();
            let on = ui::icon_button("list-add-symbolic", s::RANK_IT);
            let page = Rc::downgrade(self);
            on.connect_clicked(move |_| {
                if let Some(page) = page.upgrade() {
                    page.reorder(|o| o.push(name.clone()));
                }
            });
            row.add_suffix(&on);
            // Not in the order, so without a number. The titles still line up.
            row.add_prefix(&gtk::Label::builder().css_classes(["rank"]).build());
            if !order.is_empty() {
                let gap = gtk::Image::from_icon_name("list-drag-handle-symbolic");
                gap.set_opacity(0.0);
                row.add_prefix(&gap);
            }
            self.ranked.add(&row);
            self.ranked_rows.borrow_mut().push(row.upcast());
        }
    }

    fn ranked_row(&self, i: usize, title: &str) -> adw::ActionRow {
        let row = adw::ActionRow::builder().title(glib::markup_escape_text(title)).build();
        row.add_prefix(&gtk::Label::builder().label((i + 1).to_string()).css_classes(["rank"]).build());
        row
    }

    fn draggable(self: &Rc<Self>, row: &adw::ActionRow, i: usize) {
        let drag = gtk::DragSource::builder().actions(gdk::DragAction::MOVE).build();
        drag.connect_prepare(move |_, _, _| Some(gdk::ContentProvider::for_value(&(i as u32).to_value())));
        let r = row.clone();
        drag.connect_drag_begin(move |d, _| {
            d.set_icon(Some(&gtk::WidgetPaintable::new(Some(&r))), 0, 0);
        });
        row.add_controller(drag);
        let drop = gtk::DropTarget::new(u32::static_type(), gdk::DragAction::MOVE);
        let r = row.clone();
        drop.connect_enter(move |_, _, _| {
            r.add_css_class("drop-here");
            gdk::DragAction::MOVE
        });
        let r = row.clone();
        drop.connect_leave(move |_| r.remove_css_class("drop-here"));
        let page = Rc::downgrade(self);
        drop.connect_drop(move |_, value, _, _| {
            let (Some(page), Ok(from)) = (page.upgrade(), value.get::<u32>()) else { return false };
            let from = from as usize;
            page.reorder(|o| {
                if from < o.len() && i < o.len() {
                    let moved = o.remove(from);
                    o.insert(i, moved);
                }
            });
            true
        });
        row.add_controller(drop);
    }
}

impl Page for Settings {
    fn refresh(self: Rc<Self>) {
        net::ask("/api/microphones", move |got| {
            self.banner.set_title(match got {
                Err(Fault::Old) => s::OLD_TITLE,
                _ => s::DOWN_TITLE,
            });
            self.banner.set_button_label(matches!(got, Err(Fault::Down)).then_some(s::START));
            self.banner.set_revealed(matches!(got, Err(Fault::Old | Fault::Down)));
            if let Ok(v) = got {
                let found: Vec<(String, String)> = v
                    .as_array()
                    .map(|a| {
                        a.iter()
                            .filter_map(|m| {
                                let name = m["name"].as_str()?;
                                Some((name.into(), m["title"].as_str().unwrap_or(name).into()))
                            })
                            .collect()
                    })
                    .unwrap_or_default();
                store::remember_microphones(&found);
                let changed = self.plugged.borrow().as_ref() != Some(&found);
                if changed {
                    *self.plugged.borrow_mut() = Some(found);
                    self.render_microphones();
                }
            }
        });
    }
}
