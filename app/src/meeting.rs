//! One meeting: its notes, who said what, and the sound of it.

use crate::day;
use crate::engine::{self, Call};
use crate::net::Fault;
use crate::player::Player;
use crate::strings as s;
use crate::strip::{self, Part};
use crate::ui::{self, Job, Shell, Slot, label};
use adw::prelude::*;
use gtk::glib;
use serde_json::Value;
use std::cell::{Cell, RefCell};
use std::rc::Rc;
use std::time::Duration;

type Hook = RefCell<Rc<dyn Fn()>>;

pub struct Meeting {
    pub root: gtk::Box,
    /// What can be done with it, for the title bar.
    pub tools: gtk::Box,
    pub back_button: gtk::Button,
    shell: Rc<Shell>,
    slot: Slot,
    id: RefCell<String>,
    data: RefCell<Value>,
    title: gtk::Label,
    entry: gtk::Entry,
    naming: gtk::Stack,
    about: gtk::Label,
    /// How far the writing down is, or why it stopped.
    news: gtk::Box,
    stage: gtk::Label,
    bar: gtk::ProgressBar,
    notes: gtk::Box,
    script: gtk::Box,
    scroll: gtk::ScrolledWindow,
    turns: RefCell<Vec<(f64, gtk::Box)>>,
    here: Cell<Option<usize>>,
    /// Where to go in the transcript once it is there.
    goal: Cell<Option<f64>>,
    player: Rc<Player>,
    deck: gtk::Box,
    play: gtk::Button,
    at: gtk::Label,
    scale: gtk::Scale,
    /// Who talked when, along the slider.
    talk: gtk::DrawingArea,
    parts: Rc<RefCell<Vec<Part>>>,
    end: gtk::Label,
    seek: RefCell<Option<glib::SourceId>>,
    /// Asking for the notes again.
    retrying: Cell<bool>,
    back: Hook,
    changed: Hook,
}

impl Meeting {
    pub fn new(shell: &Rc<Shell>) -> Rc<Self> {
        let title = label("", &["tour-title"]);
        title.set_hexpand(true);
        let entry = gtk::Entry::builder().hexpand(true).valign(gtk::Align::Center).build();
        entry.update_property(&[gtk::accessible::Property::Label(s::NAME)]);
        let naming = gtk::Stack::builder().vhomogeneous(false).hhomogeneous(false).hexpand(true).build();
        naming.add_named(&title, Some("read"));
        naming.add_named(&entry, Some("write"));
        let about = label("", &["quiet", "fine"]);
        about.set_margin_top(6);
        let stage = label("", &[]);
        let bar = gtk::ProgressBar::new();
        let news = gtk::Box::new(gtk::Orientation::Vertical, 10);
        news.set_margin_top(20);
        let notes = gtk::Box::new(gtk::Orientation::Vertical, 28);
        notes.set_margin_top(24);
        let script = gtk::Box::new(gtk::Orientation::Vertical, 2);
        script.set_margin_top(28);
        let body = gtk::Box::new(gtk::Orientation::Vertical, 0);
        for w in [naming.upcast_ref::<gtk::Widget>(), about.upcast_ref(), news.upcast_ref(), notes.upcast_ref(), script.upcast_ref()] {
            body.append(w);
        }
        let scroll = ui::scroller(&body, 720);

        let play = ui::icon_button(PLAY_ICON, s::PLAY);
        let at = gtk::Label::builder().css_classes(["fine", "tnum"]).build();
        let end = gtk::Label::builder().css_classes(["fine", "quiet"]).build();
        let scale = gtk::Scale::with_range(gtk::Orientation::Horizontal, 0.0, 1.0, 5.0);
        scale.set_hexpand(true);
        scale.set_draw_value(false);
        scale.update_property(&[gtk::accessible::Property::Label(s::POSITION)]);
        scale.add_css_class("talk");
        let parts: Rc<RefCell<Vec<Part>>> = Rc::default();
        let talk = gtk::DrawingArea::builder().content_height(34).can_target(false).build();
        let (p, sc) = (parts.clone(), scale.clone());
        talk.set_draw_func(move |_, cr, w, h| {
            strip::talk(cr, &p.borrow(), sc.adjustment().upper(), sc.value(), f64::from(w), f64::from(h));
        });
        let sound = gtk::Overlay::builder().child(&talk).hexpand(true).build();
        sound.add_overlay(&scale);
        let line = gtk::Box::new(gtk::Orientation::Horizontal, 8);
        for w in [play.upcast_ref::<gtk::Widget>(), at.upcast_ref(), sound.upcast_ref(), end.upcast_ref()] {
            line.append(w);
        }
        let deck = gtk::Box::new(gtk::Orientation::Vertical, 0);
        deck.add_css_class("deck");
        deck.append(&clamped(&line, 6));

        let whole = gtk::Box::new(gtk::Orientation::Vertical, 0);
        whole.append(&scroll);
        whole.append(&deck);
        let slot = Slot::new(&whole);

        let back = ui::back_button(s::BACK_TO_MEETINGS);
        let rename = ui::icon_button("document-edit-symbolic", s::RENAME);
        let delete = ui::icon_button("user-trash-symbolic", s::DELETE);
        let tools = gtk::Box::new(gtk::Orientation::Horizontal, 2);
        tools.append(&rename);
        tools.append(&delete);
        let root = gtk::Box::new(gtk::Orientation::Vertical, 0);
        root.append(&slot.stack);

        let me = Rc::new(Self {
            root,
            tools,
            back_button: back.clone(),
            shell: shell.clone(),
            slot,
            id: RefCell::default(),
            data: RefCell::default(),
            title,
            entry,
            naming,
            about,
            news,
            stage,
            bar,
            notes,
            script,
            scroll,
            turns: RefCell::default(),
            here: Cell::new(None),
            goal: Cell::new(None),
            player: Player::new(),
            deck,
            play,
            at,
            scale,
            talk,
            parts,
            end,
            seek: RefCell::default(),
            retrying: Cell::new(false),
            back: RefCell::new(Rc::new(|| {})),
            changed: RefCell::new(Rc::new(|| {})),
        });

        let on = |f: fn(&Rc<Self>)| {
            let me = Rc::downgrade(&me);
            move || {
                if let Some(me) = me.upgrade() {
                    f(&me)
                }
            }
        };
        let f = on(Self::leave);
        back.connect_clicked(move |_| f());
        let f = on(|me| if me.is_naming() { me.stop_naming() } else { me.start_naming() });
        rename.connect_clicked(move |_| f());
        let f = on(Self::delete);
        delete.connect_clicked(move |_| f());
        let f = on(Self::save_name);
        me.entry.connect_activate(move |_| f());
        let keys = gtk::EventControllerKey::new();
        let f = on(Self::stop_naming);
        keys.connect_key_pressed(move |_, key, _, _| {
            if key != gtk::gdk::Key::Escape {
                return glib::Propagation::Proceed;
            }
            f();
            glib::Propagation::Stop
        });
        me.entry.add_controller(keys);
        let f = on(|me| if me.player.is_playing() { me.player.pause() } else { me.player.play(me.player.position()) });
        me.play.connect_clicked(move |_| f());
        let weak = Rc::downgrade(&me);
        me.scale.connect_change_value(move |_, _, to| {
            if let Some(me) = weak.upgrade() {
                me.seek_to(to);
            }
            glib::Propagation::Proceed
        });
        let weak = Rc::downgrade(&me);
        me.player.on_change(move |fine| {
            let Some(me) = weak.upgrade() else { return };
            if !fine {
                me.shell.say(s::CANNOT_PLAY);
            }
            let (icon, tip) = if me.player.is_playing() { ("media-playback-pause-symbolic", s::PAUSE) } else { (PLAY_ICON, s::PLAY) };
            me.play.set_icon_name(icon);
            me.play.set_tooltip_text(Some(tip));
            me.play.update_property(&[gtk::accessible::Property::Label(tip)]);
            me.tick();
        });
        me
    }

    pub fn on_back(&self, f: impl Fn() + 'static) {
        *self.back.borrow_mut() = Rc::new(f);
    }

    /// Runs when the list may be out of date.
    pub fn on_changed(&self, f: impl Fn() + 'static) {
        *self.changed.borrow_mut() = Rc::new(f);
    }

    pub fn is(&self, id: &str) -> bool {
        *self.id.borrow() == id
    }

    pub fn leave(self: &Rc<Self>) {
        self.stop();
        self.id.borrow_mut().clear();
        let f = self.back.borrow().clone();
        f();
    }

    pub fn stop(&self) {
        if let Some(id) = self.seek.borrow_mut().take() {
            id.remove();
        }
        self.player.pause();
    }

    /// Show a meeting, at a moment of it when one is given.
    pub fn open(self: &Rc<Self>, id: &str, moment: Option<f64>) {
        self.stop();
        self.naming.set_visible_child_name("read");
        *self.id.borrow_mut() = id.to_string();
        *self.data.borrow_mut() = Value::Null;
        self.goal.set(moment);
        self.here.set(None);
        self.slot.stack.set_visible_child_name("wait");
        self.scroll.vadjustment().set_value(0.0);
        self.load();
    }

    /// Ask for the meeting again and redraw what changed.
    pub fn load(self: &Rc<Self>) {
        let id = self.id.borrow().clone();
        if id.is_empty() {
            return;
        }
        let me = self.clone();
        engine::ask(Call::meeting("show").word(&id), move |got| {
            if !me.is(&id) {
                return;
            }
            match got {
                Ok(v) => me.show(v),
                Err(fault) if me.data.borrow().is_null() => {
                    let weak = Rc::downgrade(&me);
                    me.slot.fail(&fault, move || {
                        if let Some(me) = weak.upgrade() {
                            me.load();
                        }
                    });
                }
                Err(_) => {}
            }
        });
    }

    fn show(self: &Rc<Self>, v: Value) {
        let old = self.data.replace(v.clone());
        let first = old.is_null();
        if first || old["title"] != v["title"] {
            self.title.set_label(v["title"].as_str().unwrap_or_default());
        }
        let seconds = v["seconds"].as_f64().unwrap_or_default();
        let mut about = s::length(seconds);
        if let Some((date, time)) = v["started"].as_f64().and_then(day::local) {
            about = s::joined(&s::joined(&day::long(date), &time), &about);
        }
        if v["interrupted"] == true {
            about = format!("{about}\n{}", s::CUT_SHORT);
        }
        // While it is written down again this is still about the last time.
        if let Some(why) = v["error"].as_str().filter(|_| v["state"] == "done") {
            about = format!("{about}\n{}", capital(why));
        }
        self.about.set_label(&about);

        self.player.load(["mic", "others"].iter().filter_map(|t| v["audio"][t].as_str()).map(String::from).collect(), seconds);
        self.deck.set_visible(self.player.has_sound() && seconds > 0.0);
        self.scale.set_range(0.0, seconds.max(1.0));
        self.end.set_label(&s::stamp(seconds));
        self.at.set_width_chars(s::stamp(seconds).len() as i32);

        let segments = v["segments"].as_array().map(Vec::as_slice).unwrap_or_default();
        *self.parts.borrow_mut() = segments
            .iter()
            .map(|g| Part {
                from: g["start"].as_f64().unwrap_or_default(),
                to: g["end"].as_f64().unwrap_or_default(),
                you: g["speaker"] == s::YOU,
            })
            .collect();
        self.show_news(&v);
        let before = self.script.compute_point(&self.notes, &gtk::graphene::Point::zero()).map(|p| p.y());
        if first || old["notes"] != v["notes"] {
            self.show_notes(&v["notes"]);
        }
        if first || old["segments"] != v["segments"] || old["state"] != v["state"] {
            self.show_script(&v);
        } else if self.scroll.vadjustment().value() > 0.0 {
            self.keep_place(before);
        }
        self.slot.show();
        if let Some(goal) = self.goal.take() {
            self.player.put(goal);
            self.scroll_to(goal);
        }
        self.tick();
    }

    /// Notes arriving above the transcript must not push it away from a reader.
    fn keep_place(self: &Rc<Self>, before: Option<f32>) {
        let (me, frames) = (Rc::downgrade(self), Cell::new(0));
        self.script.add_tick_callback(move |script, _| {
            let Some(me) = me.upgrade() else { return glib::ControlFlow::Break };
            let now = script.compute_point(&me.notes, &gtk::graphene::Point::zero()).map(|p| p.y());
            if let (Some(a), Some(b)) = (before, now) {
                if (a - b).abs() > 1.0 {
                    let v = me.scroll.vadjustment();
                    v.set_value(v.value() + f64::from(b - a));
                    return glib::ControlFlow::Break;
                }
            }
            frames.set(frames.get() + 1);
            if frames.get() < 10 { glib::ControlFlow::Continue } else { glib::ControlFlow::Break }
        });
    }

    fn show_news(self: &Rc<Self>, v: &Value) {
        ui::clear(&self.news);
        let state = v["state"].as_str().unwrap_or_default();
        let has_notes = !v["notes"].is_null();
        let (title, why) = match state {
            "failed" => (s::NOT_WRITTEN, v["error"].as_str()),
            "done" if v["notes_error"].is_string() && !has_notes => (s::NOT_SUMMED, v["notes_error"].as_str()),
            "done" => ("", None),
            _ => {
                self.news.append(&self.stage);
                self.news.append(&self.bar);
                self.progress(v);
                self.news.set_visible(true);
                return;
            }
        };
        self.news.set_visible(!title.is_empty());
        if title.is_empty() {
            return;
        }
        let card = gtk::Box::new(gtk::Orientation::Vertical, 6);
        card.add_css_class("card");
        card.add_css_class("recording");
        card.append(&label(title, &[]));
        if let Some(why) = why {
            card.append(&label(&capital(why), &["quiet", "fine"]));
        }
        let again = gtk::Button::builder().label(s::TRY_AGAIN).halign(gtk::Align::Start).margin_top(6).build();
        again.set_sensitive(!self.retrying.get());
        let me = Rc::downgrade(self);
        again.connect_clicked(move |b| {
            let Some(me) = me.upgrade() else { return };
            b.set_sensitive(false);
            me.retrying.set(true);
            let id = me.id.borrow().clone();
            engine::ask(Call::meeting("summarise").word(&id), move |got| {
                me.retrying.set(false);
                match got {
                    // Not an error to the reader: it goes on by itself from here.
                    Err(Fault::Client(why)) if why.starts_with("It is being written down now") => {}
                    Err(fault) => me.shell.fail(&fault),
                    Ok(_) => {}
                }
                if me.is(&id) {
                    *me.data.borrow_mut() = Value::Null;
                    me.load();
                }
                let f = me.changed.borrow().clone();
                f();
            });
        });
        card.append(&again);
        self.news.append(&card);
    }

    /// What status says about this meeting while it is worked on.
    pub fn progress(&self, m: &Value) {
        let (text, done) = stage(m);
        self.stage.set_label(&text);
        self.bar.set_visible(done.is_some());
        self.bar.set_fraction(done.unwrap_or_default());
    }

    fn show_notes(self: &Rc<Self>, notes: &Value) {
        ui::clear(&self.notes);
        if let Some(text) = notes["summary"].as_str().filter(|t| !t.is_empty()) {
            let words = label(text, &["said"]);
            words.set_selectable(true);
            words.set_focusable(false);
            self.notes.append(&words);
        }
        for (key, name) in [("decisions", s::DECISIONS), ("next_steps", s::NEXT_STEPS)] {
            let items = notes[key].as_array().cloned().unwrap_or_default();
            if items.is_empty() {
                continue;
            }
            let group = gtk::Box::new(gtk::Orientation::Vertical, 2);
            let head = label(name, &["section"]);
            head.set_margin_bottom(4);
            group.append(&head);
            for item in &items {
                group.append(&self.item(item));
            }
            self.notes.append(&group);
        }
        self.notes.set_visible(self.notes.first_child().is_some());
    }

    /// Set the way the transcript is: when, who, what.
    fn item(self: &Rc<Self>, item: &Value) -> gtk::Box {
        let (me, from) = (Rc::downgrade(self), item["seconds"].as_f64().unwrap_or_default());
        let who = item["who"].as_str().filter(|w| !w.is_empty());
        turn_row(from, who, item["text"].as_str().unwrap_or_default(), move || {
            if let Some(me) = me.upgrade() {
                me.player.play(from);
            }
        })
    }

    fn show_script(self: &Rc<Self>, v: &Value) {
        ui::clear(&self.script);
        self.here.set(None);
        let mut rows = Vec::new();
        let said = turns(v["segments"].as_array().map(Vec::as_slice).unwrap_or_default());
        if !said.is_empty() {
            let head = label(s::TRANSCRIPT, &["section"]);
            head.set_margin_bottom(8);
            self.script.append(&head);
        } else if v["state"] == "done" {
            self.script.append(&label(s::NOTHING_HEARD, &["quiet"]));
        }
        let mut last = "";
        for t in &said {
            let me = Rc::downgrade(self);
            let start = t.start;
            let row = turn_row(start, Some(t.speaker.as_str()).filter(|s| *s != last), &t.text, move || {
                if let Some(me) = me.upgrade() {
                    me.player.play(start);
                }
            });
            last = &t.speaker;
            self.script.append(&row);
            rows.push((t.start, row));
        }
        *self.turns.borrow_mut() = rows;
    }

    fn turn_at(&self, at: f64) -> Option<usize> {
        let turns = self.turns.borrow();
        turns.iter().rposition(|(start, _)| *start <= at + 0.05)
    }

    fn scroll_to(self: &Rc<Self>, at: f64) {
        let Some(row) = self.turn_at(at).map(|i| self.turns.borrow()[i].1.clone()) else { return };
        let (me, frames) = (Rc::downgrade(self), Cell::new(0));
        row.add_tick_callback(move |row, _| {
            let Some(me) = me.upgrade() else { return glib::ControlFlow::Break };
            frames.set(frames.get() + 1);
            // The first frame lays the new rows out, the ones after know where they are.
            if frames.get() < 3 || row.height() == 0 {
                return if frames.get() < 60 { glib::ControlFlow::Continue } else { glib::ControlFlow::Break };
            }
            if let Some(p) = row.compute_point(&me.scroll, &gtk::graphene::Point::zero()) {
                let v = me.scroll.vadjustment();
                v.set_value(v.value() + f64::from(p.y()) - v.page_size() * 0.3);
            }
            glib::ControlFlow::Break
        });
    }

    fn seek_to(self: &Rc<Self>, to: f64) {
        let pending = self.seek.borrow_mut().take();
        let waiting = pending.is_some();
        if let Some(id) = pending {
            id.remove();
        }
        let playing = self.player.is_playing() || waiting;
        self.player.put(to);
        if playing {
            // Once the hand rests.
            let me = Rc::downgrade(self);
            *self.seek.borrow_mut() = Some(glib::timeout_add_local_once(Duration::from_millis(200), move || {
                if let Some(me) = me.upgrade() {
                    me.seek.borrow_mut().take();
                    me.player.play(me.player.position());
                }
            }));
        }
    }

    /// Bring the clock, the slider and the marked turn up to where the sound is.
    pub fn tick(&self) {
        let at = self.player.position();
        self.at.set_label(&s::stamp(at));
        self.scale.set_value(at);
        self.talk.queue_draw();
        let here = if self.player.is_playing() || at > 0.0 { self.turn_at(at) } else { None };
        let before = self.here.replace(here);
        if before != here {
            let turns = self.turns.borrow();
            if let Some((_, row)) = before.and_then(|i| turns.get(i)) {
                row.remove_css_class("here");
            }
            if let Some((_, row)) = here.and_then(|i| turns.get(i)) {
                row.add_css_class("here");
            }
        }
    }

    fn is_naming(&self) -> bool {
        self.naming.visible_child_name().is_some_and(|n| n == "write")
    }

    fn start_naming(self: &Rc<Self>) {
        if self.data.borrow().is_null() {
            return;
        }
        self.entry.set_text(&self.title.label());
        self.naming.set_visible_child_name("write");
        self.scroll.vadjustment().set_value(0.0);
        self.entry.grab_focus();
        self.entry.select_region(0, -1);
    }

    fn stop_naming(self: &Rc<Self>) {
        self.naming.set_visible_child_name("read");
    }

    fn save_name(self: &Rc<Self>) {
        let name = self.entry.text().trim().to_string();
        let before = self.title.label();
        self.stop_naming();
        if name.is_empty() || name == before {
            return;
        }
        self.title.set_label(&name);
        let (me, id) = (self.clone(), self.id.borrow().clone());
        engine::ask(Call::meeting("rename").word(&id).word(&name), move |got| {
            match got {
                Ok(_) => {
                    if me.is(&id) {
                        me.data.borrow_mut()["title"] = name.into();
                    }
                }
                Err(fault) => {
                    me.shell.fail(&fault);
                    if me.is(&id) {
                        me.title.set_label(&before);
                    }
                }
            }
            let f = me.changed.borrow().clone();
            f();
        });
    }

    fn delete(self: &Rc<Self>) {
        let id = self.id.borrow().clone();
        if id.is_empty() {
            return;
        }
        self.leave();
        let me = Rc::downgrade(self);
        let job = Job::Client(Call::meeting("delete").flag("--yes").word(&id));
        self.shell.delete(s::MEETING_DELETED, &id, job, move || {
            if let Some(me) = me.upgrade() {
                let f = me.changed.borrow().clone();
                f();
            }
        });
    }
}

const PLAY_ICON: &str = "media-playback-start-symbolic";

pub fn clamped(child: &impl IsA<gtk::Widget>, margin: i32) -> adw::Clamp {
    let c = adw::Clamp::builder().maximum_size(760).tightening_threshold(760).child(child).build();
    c.set_margin_start(20);
    c.set_margin_end(20);
    c.set_margin_top(margin);
    c.set_margin_bottom(margin);
    c
}

fn capital(text: &str) -> String {
    let mut c = text.chars();
    c.next().map(|f| f.to_uppercase().chain(c).collect()).unwrap_or_default()
}

/// How far a meeting is on its way to being readable, and the share when known.
pub fn stage(m: &Value) -> (String, Option<f64>) {
    match m["state"].as_str().unwrap_or_default() {
        "transcribing" => {
            let (done, total) = (m["progress"]["done"].as_f64(), m["progress"]["total"].as_f64());
            let share = match (done, total) {
                (Some(d), Some(t)) if t > 0.0 => (d / t).clamp(0.0, 1.0),
                _ => 0.0,
            };
            (s::joined(s::WRITING_DOWN, &s::percent((share * 100.0) as i64)), Some(share))
        }
        "summarising" => (s::SUMMING_UP.into(), Some(1.0)),
        "failed" => (s::NOT_WRITTEN.into(), None),
        "recording" => (s::CUT_SHORT.into(), None),
        "recorded" => (s::WAITING_TURN.into(), Some(0.0)),
        _ => (String::new(), None),
    }
}

pub fn speaker(who: &str) -> gtk::Label {
    label(who, &[if who == s::YOU { "you" } else { "others" }])
}

/// A moment: when, who when that is news, and what was said.
pub fn turn_row(start: f64, who: Option<&str>, text: &str, on_time: impl Fn() + 'static) -> gtk::Box {
    let time = s::stamp(start);
    let row = gtk::Box::new(gtk::Orientation::Horizontal, 8);
    row.add_css_class("turn");
    if who.is_some() {
        row.set_margin_top(10);
    }
    let face = gtk::Box::new(gtk::Orientation::Horizontal, 6);
    face.append(&gtk::Image::builder().icon_name(PLAY_ICON).pixel_size(12).build());
    face.append(&gtk::Label::new(Some(&time)));
    let when = gtk::Button::builder()
        .child(&face)
        .css_classes(["flat", "fine", "when"])
        .valign(gtk::Align::Start)
        .halign(gtk::Align::Start)
        .build();
    // The words line up whatever the time is.
    let slot = gtk::Box::builder().width_request(92).build();
    slot.append(&when);
    slot.set_margin_top(if who.is_some() { 0 } else { 1 });
    when.update_property(&[gtk::accessible::Property::Label(&s::play_from(&time))]);
    when.connect_clicked(move |_| on_time());
    row.append(&slot);
    let words = gtk::Box::new(gtk::Orientation::Vertical, 3);
    words.set_hexpand(true);
    words.set_margin_top(if who.is_some() { 3 } else { 0 });
    if let Some(who) = who {
        words.append(&speaker(who));
    }
    let said = label(text, &["said"]);
    said.set_selectable(true);
    said.set_focusable(false);
    words.append(&said);
    row.append(&words);
    row
}

#[derive(Debug, PartialEq)]
struct Turn {
    start: f64,
    end: f64,
    speaker: String,
    text: String,
}

/// Segments joined into what one speaker said in a row, the way meetings.py does.
fn turns(segments: &[Value]) -> Vec<Turn> {
    let mut out: Vec<Turn> = Vec::new();
    for g in segments {
        let (start, end) = (g["start"].as_f64().unwrap_or_default(), g["end"].as_f64().unwrap_or_default());
        let (who, text) = (g["speaker"].as_str().unwrap_or_default(), g["text"].as_str().unwrap_or_default());
        match out.last_mut() {
            Some(t) if t.speaker == who && start - t.end < 3.0 && t.text.chars().count() < 350 => {
                t.text = format!("{} {text}", t.text);
                t.end = t.end.max(end);
            }
            _ => out.push(Turn { start, end, speaker: who.into(), text: text.into() }),
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn a_speaker_goes_on_until_a_pause_or_the_other_one() {
        let g = |a: f64, b: f64, who: &str, text: &str| json!({"start": a, "end": b, "speaker": who, "text": text});
        let got = turns(&[g(0.0, 1.0, "You", "Hi."), g(1.5, 2.0, "You", "Ready?"), g(2.0, 3.0, "Others", "Yes."), g(9.0, 10.0, "Others", "So.")]);
        let texts: Vec<_> = got.iter().map(|t| (t.speaker.as_str(), t.text.as_str())).collect();
        assert_eq!(texts, [("You", "Hi. Ready?"), ("Others", "Yes."), ("Others", "So.")]);
        assert_eq!(got[0].end, 2.0);
    }

    #[test]
    fn progress_is_a_share_of_the_meeting() {
        let m = json!({"state": "transcribing", "progress": {"done": 30, "total": 120, "device": "cuda"}});
        assert_eq!(stage(&m).1, Some(0.25));
        assert_eq!(stage(&json!({"state": "transcribing"})).1, Some(0.0));
        assert_eq!(stage(&json!({"state": "done"})), (String::new(), None));
    }
}
