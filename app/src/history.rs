//! Recent dictations: read, search, listen, copy, delete.

use crate::merge::{self, Fate};
use crate::net;
use crate::player::Player;
use crate::strings as s;
use crate::strip::{self, Shape, Strip};
use crate::ui::{self, Shell, Slot, label};
use crate::{Page, day};
use adw::prelude::*;
use gtk::glib;
use serde_json::Value;
use std::cell::{Cell, RefCell};
use std::collections::{HashMap, HashSet};
use std::rc::Rc;

pub struct History {
    pub root: gtk::Box,
    pub search: gtk::SearchEntry,
    shell: Rc<Shell>,
    slot: Slot,
    body: gtk::Box,
    entries: RefCell<Vec<Value>>,
    loaded: Cell<bool>,
    player: Rc<Player>,
    /// The dictation being played, or paused halfway.
    playing: RefCell<Option<Playing>>,
    /// The strip and the play button of every dictation on the page.
    strips: Rc<RefCell<HashMap<String, (Rc<Strip>, gtk::Button)>>>,
    /// Recordings that were read before.
    shapes: RefCell<HashMap<String, Shape>>,
    wide: Cell<bool>,
    /// Long ones shown whole, and those shown the way they were heard.
    open: RefCell<HashSet<String>>,
    heard: RefCell<HashSet<String>>,
}

struct Playing {
    id: String,
    strip: Rc<Strip>,
    button: gtk::Button,
}

/// From here on the time and the buttons stand beside the words.
const WIDE: f64 = 700.0;
/// Lines of a long dictation until it is opened.
const LINES: i32 = 3;
/// Letters that fit in those lines, and what the newest one may show at once.
const LETTERS: usize = 260;
const NEWEST: usize = 1200;

impl History {
    pub fn new(shell: &Rc<Shell>) -> Rc<Self> {
        let body = gtk::Box::new(gtk::Orientation::Vertical, 2);
        let search = gtk::SearchEntry::builder().placeholder_text(s::SEARCH).hexpand(true).width_request(260).build();
        let root = gtk::Box::new(gtk::Orientation::Vertical, 0);
        let page = Rc::new_cyclic(|me: &std::rc::Weak<Self>| {
            let me = me.clone();
            let bin = ui::when_wide(&ui::scroller_with(&body, ui::PAGE + 24, 8), WIDE, move |wide| {
                if let Some(p) = me.upgrade() {
                    p.wide.set(wide);
                    p.render();
                }
            });
            let slot = Slot::new(&bin);
            slot.hide_with(&search);
            root.append(&slot.stack);
            Self {
                root,
                search,
                shell: shell.clone(),
                slot,
                body,
                entries: RefCell::default(),
                loaded: Cell::new(false),
                player: Player::new(),
                playing: RefCell::default(),
                strips: Rc::default(),
                shapes: RefCell::default(),
                wide: Cell::new(false),
                open: RefCell::default(),
                heard: RefCell::default(),
            }
        });
        let p = Rc::downgrade(&page);
        page.player.on_change(move |fine| {
            let Some(p) = p.upgrade() else { return };
            if !fine {
                p.shell.say(s::CANNOT_PLAY);
            }
            p.show_playing();
        });
        let p = Rc::downgrade(&page);
        page.search.connect_search_changed(move |_| {
            if let Some(p) = p.upgrade() {
                p.render();
            }
        });
        page
    }

    fn render(self: &Rc<Self>) {
        ui::clear(&self.body);
        self.strips.borrow_mut().clear();
        let wanted = self.search.text().to_lowercase();
        let wanted: Vec<&str> = wanted.split_whitespace().collect();
        let today = day::today();
        let mut last = None;
        let mut any = false;
        let mut unread = Vec::new();
        let mut first = true;
        for e in self.entries.borrow().iter() {
            let id = e["id"].as_str().unwrap_or_default();
            if self.shell.hidden.borrow().contains(id) {
                continue;
            }
            any = true;
            let text = e["text"].as_str().unwrap_or_default();
            let raw = e["raw"].as_str().unwrap_or_default();
            let hay = format!("{text}\n{raw}").to_lowercase();
            if !wanted.iter().all(|w| hay.contains(w)) {
                continue;
            }
            let (date, time) = e["at"].as_f64().and_then(day::local).unwrap_or((today, String::new()));
            if last != Some(date) {
                let name = match today - date {
                    0 => s::TODAY.to_string(),
                    1 => s::YESTERDAY.to_string(),
                    _ => day::long(date),
                };
                let head = label(&name, &["section"]);
                head.set_margin_start(12);
                head.set_margin_bottom(4);
                head.set_margin_top(if last.is_some() { 28 } else { 0 });
                self.body.append(&head);
                last = Some(date);
            }
            let entry = self.entry(e, id, &time, wanted.is_empty(), first, &mut unread);
            if first {
                entry.add_css_class("newest");
            }
            first = false;
            self.body.append(&entry);
        }
        let page = Rc::downgrade(self);
        strip::load(unread, move |path, shape| {
            if let Some(page) = page.upgrade() {
                page.shapes.borrow_mut().insert(path.to_string(), shape);
            }
        });
        self.show_playing();
        if last.is_none() {
            self.body.append(&if any { ui::empty("edit-find-symbolic", s::SEARCH_EMPTY, "") } else { ui::nothing_said() });
        }
        self.search.set_visible(any);
    }

    /// The time, the words, and what can be done with them.
    fn entry(self: &Rc<Self>, e: &Value, id: &str, time: &str, short: bool, newest: bool, unread: &mut Vec<(String, Rc<Strip>)>) -> gtk::Grid {
        let text = e["text"].as_str().unwrap_or_default().to_string();
        let raw = e["raw"].as_str().filter(|r| !r.is_empty() && *r != text).map(String::from);
        let entry = gtk::Grid::builder().column_spacing(12).row_spacing(4).css_classes(["entry"]).build();
        let when = label(time, &["quiet", "fine"]);
        when.set_wrap(false);
        when.set_width_chars(6);
        let words = label("", &["said"]);
        words.set_hexpand(true);
        words.set_valign(gtk::Align::Start);
        // Reached by the pointer; the keyboard goes button to button.
        words.set_focusable(false);
        let acts = ui::acts();
        acts.set_halign(gtk::Align::End);
        let clip = e["clip"].as_str().filter(|c| std::path::Path::new(c).is_file()).map(String::from);
        let strip = clip.as_ref().map(|clip| {
            let (page, id, path) = (Rc::downgrade(self), id.to_string(), clip.clone());
            let strip = Strip::new(move |at| {
                if let Some(page) = page.upgrade() {
                    page.play(&id, &path, Some(at));
                }
            });
            match self.shapes.borrow().get(clip) {
                Some(shape) => strip.show(shape.clone()),
                None => unread.push((clip.clone(), strip.clone())),
            }
            strip
        });
        // The button stands where the sound starts.
        let play = ui::icon_button(PLAY_ICON, s::PLAY);
        let sound = gtk::Box::builder().spacing(8).css_classes(["sound"]).build();
        if let Some(strip) = &strip {
            sound.append(&play);
            sound.append(&strip.root);
        }
        when.set_valign(gtk::Align::Center);
        let at = i32::from(self.wide.get());
        entry.attach(&when, 0, 0, 1, 1);
        if strip.is_some() && self.wide.get() {
            entry.attach(&sound, 1, 0, 1, 1);
            entry.attach(&acts, 2, 0, 1, 1);
            entry.attach(&words, 1, 1, 1, 1);
        } else if self.wide.get() {
            entry.attach(&words, 1, 0, 1, 1);
            entry.attach(&acts, 2, 0, 1, 1);
        } else {
            when.set_hexpand(true);
            entry.attach(&acts, 1, 0, 1, 1);
            if strip.is_some() {
                entry.attach(&sound, 0, 1, 2, 1);
            }
            entry.attach(&words, 0, 2, 2, 1);
        }
        if at == 1 {
            // The words start and end at the same places whatever buttons a row has.
            acts.set_size_request(200, -1);
        }
        // Buttons gather at the end when there are fewer of them.
        acts.append(&gtk::Box::builder().hexpand(true).build());

        let copied = Rc::new(RefCell::new(text.clone()));
        let long = short && text.chars().count().max(text.lines().count() * 90) > if newest { NEWEST } else { LETTERS };
        let show = {
            let (page, words, copied) = (Rc::downgrade(self), words.clone(), copied.clone());
            let (id, text, raw) = (id.to_string(), text.clone(), raw.clone());
            move || {
                let Some(page) = page.upgrade() else { return };
                let heard = raw.as_ref().filter(|_| page.heard.borrow().contains(&id));
                match heard {
                    Some(raw) => words.set_markup(&struck(raw, &text)),
                    None => words.set_text(&text),
                }
                *copied.borrow_mut() = heard.unwrap_or(&text).clone();
                let whole = !long || heard.is_some() || page.open.borrow().contains(&id);
                words.set_lines(if whole { -1 } else { LINES });
                words.set_ellipsize(if whole { gtk::pango::EllipsizeMode::None } else { gtk::pango::EllipsizeMode::End });
                words.set_selectable(whole);
                words.set_focusable(false);
                words.set_cursor_from_name((!whole).then_some("pointer"));
            }
        };
        show();
        if raw.is_some() {
            let which = gtk::ToggleButton::builder()
                .label(s::AS_HEARD)
                .css_classes(["flat", "fine"])
                .valign(gtk::Align::Center)
                .active(self.heard.borrow().contains(id))
                .build();
            let (page, id, show) = (Rc::downgrade(self), id.to_string(), show.clone());
            which.connect_toggled(move |b| {
                let Some(page) = page.upgrade() else { return };
                if b.is_active() {
                    page.heard.borrow_mut().insert(id.clone());
                } else {
                    page.heard.borrow_mut().remove(&id);
                }
                show();
            });
            acts.append(&which);
        }
        // A long dictation shows its start until it is asked for the rest.
        if long {
            let open = self.open.borrow().contains(id);
            let more = ui::icon_button("pan-down-symbolic", s::SHOW_ALL);
            fold(&more, open);
            let (page, id, show) = (Rc::downgrade(self), id.to_string(), show.clone());
            more.connect_clicked(move |b| {
                let Some(page) = page.upgrade() else { return };
                let open = !page.open.borrow_mut().remove(&id);
                if open {
                    page.open.borrow_mut().insert(id.clone());
                }
                fold(b, open);
                show();
            });
            // The words themselves open it too; once open they are for selecting.
            let click = gtk::GestureClick::new();
            let (m, w) = (more.clone(), words.clone());
            click.connect_released(move |_, _, _, _| {
                if w.lines() > 0 {
                    m.emit_clicked();
                }
            });
            words.add_controller(click);
            acts.append(&more);
        }
        if let (Some(clip), Some(strip)) = (clip, strip) {
            if let Some(p) = self.playing.borrow_mut().as_mut().filter(|p| p.id == id) {
                (p.button, p.strip) = (play.clone(), strip.clone());
            }
            let (page, id, strips) = (Rc::downgrade(self), id.to_string(), self.strips.clone());
            strips.borrow_mut().insert(id.clone(), (strip, play.clone()));
            play.connect_clicked(move |_| {
                if let Some(page) = page.upgrade() {
                    page.play(&id, &clip, None);
                }
            });
        }
        let copy = ui::icon_button("edit-copy-symbolic", s::COPY);
        let shell = self.shell.clone();
        copy.connect_clicked(move |b| {
            b.clipboard().set_text(&copied.borrow());
            shell.say(s::COPIED);
        });
        acts.append(&copy);
        let delete = ui::icon_button("user-trash-symbolic", s::DELETE);
        let (page, id) = (Rc::downgrade(self), id.to_string());
        delete.connect_clicked(move |_| {
            let Some(page) = page.upgrade() else { return };
            if page.playing.borrow().as_ref().is_some_and(|p| p.id == id) {
                page.stop();
            }
            let weak = Rc::downgrade(&page);
            page.shell.delete(s::DICTATION_DELETED, &id, ui::Job::Daemon(format!("/history/drop/{}", net::encode(&id))), move || {
                if let Some(p) = weak.upgrade() {
                    p.render();
                }
            });
        });
        acts.append(&delete);
        entry
    }

    /// From a place in the recording, or on and off from where it stands.
    fn play(self: &Rc<Self>, id: &str, clip: &str, at: Option<f64>) {
        let same = self.playing.borrow().as_ref().is_some_and(|p| p.id == id);
        if !same {
            self.stop();
            let Some((strip, button)) = self.strips.borrow().get(id).cloned() else { return };
            // Unread so far: it plays all the same.
            let seconds = Some(strip.seconds()).filter(|s| *s > 0.0).unwrap_or(f64::MAX);
            self.player.load(vec![clip.to_string()], seconds);
            self.player.put(0.0);
            *self.playing.borrow_mut() = Some(Playing { id: id.to_string(), strip, button });
        }
        match at {
            Some(at) => self.player.play(at),
            None if self.player.is_playing() => self.player.pause(),
            None => self.player.play(self.player.position()),
        }
    }

    /// Put the player's state on the dictation it belongs to.
    fn show_playing(&self) {
        let playing = self.playing.borrow();
        let Some(p) = playing.as_ref() else { return };
        let on = self.player.is_playing();
        face(&p.button, on);
        let at = self.player.position();
        p.strip.set_at((on || at > 0.0).then_some(at));
        if on {
            p.strip.follow(&self.player);
        }
    }

    pub fn stop(&self) {
        self.player.stop();
        if let Some(p) = self.playing.borrow_mut().take() {
            p.strip.set_at(None);
            face(&p.button, false);
        }
    }
}

const PLAY_ICON: &str = "media-playback-start-symbolic";

/// What was heard, with the words that went struck out and the new ones marked.
fn struck(raw: &str, text: &str) -> String {
    let parts = merge::words(raw, text).into_iter().map(|(fate, words)| {
        let words = glib::markup_escape_text(&words);
        match fate {
            Fate::Kept => words.to_string(),
            Fate::Removed => format!("<s><span foreground=\"#8a95a1\">{words}</span></s>"),
            Fate::Added => format!("<span foreground=\"#7fb3d4\">{words}</span>"),
        }
    });
    parts.collect::<Vec<_>>().join(" ")
}

fn fold(b: &gtk::Button, open: bool) {
    let (icon, tip) = if open { ("pan-up-symbolic", s::SHOW_LESS) } else { ("pan-down-symbolic", s::SHOW_ALL) };
    b.set_icon_name(icon);
    b.set_tooltip_text(Some(tip));
    b.update_property(&[gtk::accessible::Property::Label(tip)]);
}

fn face(b: &gtk::Button, playing: bool) {
    let (icon, tip) = if playing { ("media-playback-pause-symbolic", s::PAUSE) } else { (PLAY_ICON, s::PLAY) };
    b.set_icon_name(icon);
    b.set_tooltip_text(Some(tip));
    b.update_property(&[gtk::accessible::Property::Label(tip)]);
    let entry = b.ancestor(gtk::Grid::static_type());
    if playing {
        b.add_css_class("accent");
        entry.inspect(|e| e.add_css_class("on"));
    } else {
        b.remove_css_class("accent");
        entry.inspect(|e| e.remove_css_class("on"));
    }
}

impl Page for History {
    fn tools(&self) -> Option<gtk::Widget> {
        Some(self.search.clone().upcast())
    }

    fn refresh(self: Rc<Self>) {
        net::history(move |got| match got {
            Ok(list) => {
                let list = list.as_array().cloned().unwrap_or_default();
                let new = *self.entries.borrow() != list;
                if new || !self.loaded.replace(true) {
                    *self.entries.borrow_mut() = list;
                    self.render();
                }
                self.slot.show();
            }
            Err(fault) => {
                let p = self.clone();
                self.slot.fail(&fault, move || p.clone().refresh());
            }
        });
    }
}
