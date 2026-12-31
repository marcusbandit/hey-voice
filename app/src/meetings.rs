//! Meetings: record one, find one, ask all of them.

use crate::engine::{self, Call};
use crate::meeting::{Meeting, stage, turn_row};
use crate::net::Fault;
use crate::strings as s;
use crate::ui::{self, Shell, Slot, label};
use crate::{Page, day};
use adw::prelude::*;
use gtk::glib;
use serde_json::Value;
use std::cell::{Cell, RefCell};
use std::collections::HashMap;
use std::rc::Rc;
use std::time::{Duration, Instant};

/// From here on the list and the meeting stand side by side.
const WIDE: f64 = 780.0;
const TICK: Duration = Duration::from_millis(250);
/// Hits drawn at once. A common word is said thousands of times.
const HITS: usize = 60;

enum Answer {
    None,
    Waiting,
    Got(Value),
    Failed(String),
}

pub struct Meetings {
    pub root: gtk::Box,
    pub search: gtk::SearchEntry,
    shell: Rc<Shell>,
    slot: Slot,
    /// The list and the open one, or that there are none.
    views: gtk::Stack,
    left: gtk::Box,
    edge: gtk::Box,
    tools: gtk::Box,
    /// Room for both side by side.
    wide: Cell<bool>,
    opened: Cell<bool>,
    lines: RefCell<HashMap<String, adw::ActionRow>>,
    one: Rc<Meeting>,
    start: gtk::Button,
    live: gtk::Box,
    clock: gtk::Label,
    name: gtk::Label,
    finish: gtk::Button,
    body: gtk::Box,
    list: RefCell<Vec<Value>>,
    loaded: Cell<bool>,
    hits: RefCell<Option<Vec<Value>>>,
    room: Cell<usize>,
    answer: RefCell<Answer>,
    searching: RefCell<Option<glib::JoinHandle<()>>>,
    asking: RefCell<Option<glib::JoinHandle<()>>>,
    status: RefCell<Value>,
    /// When the recording on screen began, by this computer's clock.
    began: Cell<Option<Instant>>,
    /// The meetings being written down that are on screen.
    bars: RefCell<HashMap<String, (gtk::Label, gtk::ProgressBar)>>,
    polling: Cell<bool>,
    ticks: Cell<u32>,
    timer: RefCell<Option<glib::SourceId>>,
}

impl Meetings {
    pub fn new(shell: &Rc<Shell>) -> Rc<Self> {
        let inside = gtk::Box::new(gtk::Orientation::Horizontal, 10);
        inside.append(&gtk::Image::from_icon_name("media-record-symbolic"));
        inside.append(&gtk::Label::new(Some(s::START_MEETING)));
        let start = gtk::Button::builder()
            .child(&inside)
            .css_classes(["suggested-action"])
            .build();
        let dot = gtk::Image::from_icon_name("media-record-symbolic");
        dot.add_css_class("recording-dot");
        let clock = gtk::Label::builder().css_classes(["clock"]).build();
        let name = label("", &["quiet"]);
        name.set_hexpand(true);
        let finish = gtk::Button::builder().label(s::STOP_MEETING).css_classes(["pill", "finish"]).valign(gtk::Align::Center).build();
        let live = gtk::Box::new(gtk::Orientation::Horizontal, 14);
        live.add_css_class("card");
        live.add_css_class("recording");
        for w in [dot.upcast_ref::<gtk::Widget>(), clock.upcast_ref(), name.upcast_ref(), finish.upcast_ref()] {
            live.append(w);
        }
        live.set_visible(false);
        let top = gtk::Box::new(gtk::Orientation::Vertical, 0);
        top.append(&live);
        for set in [gtk::Widget::set_margin_start, gtk::Widget::set_margin_end] {
            set(live.upcast_ref(), 20);
        }
        live.set_margin_bottom(12);

        let search = gtk::SearchEntry::builder().placeholder_text(s::SEARCH_OR_ASK).hexpand(true).build();
        let ask = gtk::Button::builder().label(s::ASK).sensitive(false).build();
        let line = gtk::Box::new(gtk::Orientation::Horizontal, 8);
        line.append(&search);
        line.append(&ask);
        line.set_margin_start(20);
        line.set_margin_end(12);
        line.set_margin_bottom(6);
        let find = line;
        let body = gtk::Box::new(gtk::Orientation::Vertical, 6);
        let left = gtk::Box::new(gtk::Orientation::Vertical, 0);
        left.append(&find);
        left.append(&ui::scroller_with(&body, 760, 8));
        let edge = gtk::Box::builder().width_request(1).css_classes(["pane-edge"]).build();
        let one = Meeting::new(shell);
        one.root.set_hexpand(true);
        let panes = gtk::Box::new(gtk::Orientation::Horizontal, 0);
        panes.append(&left);
        panes.append(&edge);
        panes.append(&one.root);
        let begin = gtk::Button::builder()
            .label(s::START_MEETING)
            .css_classes(["pill", "suggested-action"])
            .halign(gtk::Align::Center)
            .build();
        let none = ui::empty("system-users-symbolic", s::MEETINGS_EMPTY, "");
        none.set_child(Some(&begin));
        let views = gtk::Stack::new();
        views.add_named(&panes, Some("some"));
        views.add_named(&none, Some("none"));
        let tools = gtk::Box::new(gtk::Orientation::Horizontal, 10);
        tools.append(&one.back_button);
        tools.append(&gtk::Box::builder().hexpand(true).build());
        tools.append(&one.tools);
        tools.append(&start);
        let width = Rc::new(RefCell::new(std::rc::Weak::<Self>::new()));
        let w = width.clone();
        let slot = Slot::new(&ui::when_wide(&views, WIDE, move |wide| {
            if let Some(page) = w.borrow().upgrade() {
                page.wide.set(wide);
                page.settle();
            }
        }));
        slot.hide_with(&top);
        slot.hide_with(&tools);
        let root = gtk::Box::new(gtk::Orientation::Vertical, 0);
        root.append(&top);
        root.append(&slot.stack);

        let page = Rc::new(Self {
            root,
            search,
            shell: shell.clone(),
            slot,
            views,
            left,
            edge,
            tools,
            wide: Cell::new(false),
            opened: Cell::new(false),
            lines: RefCell::default(),
            one,
            start,
            live,
            clock,
            name,
            finish,
            body,
            list: RefCell::default(),
            loaded: Cell::new(false),
            hits: RefCell::default(),
            room: Cell::new(HITS),
            answer: RefCell::new(Answer::None),
            searching: RefCell::default(),
            asking: RefCell::default(),
            status: RefCell::default(),
            began: Cell::new(None),
            bars: RefCell::default(),
            polling: Cell::new(false),
            ticks: Cell::new(0),
            timer: RefCell::default(),
        });

        *width.borrow_mut() = Rc::downgrade(&page);

        let on = |f: fn(&Rc<Self>)| {
            let page = Rc::downgrade(&page);
            move || {
                if let Some(page) = page.upgrade() {
                    f(&page)
                }
            }
        };
        let f = on(Self::begin);
        page.start.connect_clicked(move |_| f());
        let f = on(Self::begin);
        begin.connect_clicked(move |_| f());
        let f = on(Self::end);
        page.finish.connect_clicked(move |_| f());
        let f = on(Self::ask);
        ask.connect_clicked(move |_| f());
        let f = on(Self::ask);
        page.search.connect_activate(move |_| f());
        page.search.connect_changed(move |e| ask.set_sensitive(!e.text().trim().is_empty()));
        let f = on(Self::look_for);
        page.search.connect_search_changed(move |_| f());
        page.one.on_back(on(|p| {
            p.opened.set(false);
            p.arrange();
        }));
        page.one.on_changed(on(|p| {
            p.render();
            p.load();
            p.poll();
        }));
        // Nothing is asked for while the page is out of sight.
        let f = on(Self::wake);
        page.root.connect_map(move |_| f());
        let f = on(Self::sleep);
        page.root.connect_unmap(move |_| f());

        let back = gtk::ShortcutController::new();
        let f = on(|p| if p.is_open() && !p.wide.get() { p.one.leave() });
        back.add_shortcut(gtk::Shortcut::new(
            gtk::ShortcutTrigger::parse_string("<Alt>Left"),
            Some(gtk::CallbackAction::new(move |_, _| {
                f();
                glib::Propagation::Stop
            })),
        ));
        page.root.add_controller(back);
        page
    }

    pub fn stop(&self) {
        self.one.stop();
    }

    /// The list with its search field, wherever the page was.
    pub fn focus_search(self: &Rc<Self>) {
        if self.is_open() && !self.wide.get() {
            self.one.leave();
        }
        self.search.grab_focus();
    }

    fn is_open(&self) -> bool {
        self.opened.get()
    }

    // ---- the list and the meeting ----

    fn arrange(&self) {
        let (wide, open) = (self.wide.get(), self.opened.get());
        self.left.set_visible(wide || !open);
        self.left.set_hexpand(!wide);
        self.left.set_size_request(if wide { 340 } else { -1 }, -1);
        self.edge.set_visible(wide);
        self.one.root.set_visible(open);
        self.one.tools.set_visible(open);
        self.one.back_button.set_visible(open && !wide);
        self.face();
        self.mark();
    }

    /// The line of the meeting that is open beside the list.
    fn mark(&self) {
        for (id, row) in self.lines.borrow().iter() {
            if self.wide.get() && self.opened.get() && self.one.is(id) {
                row.add_css_class("here");
            } else {
                row.remove_css_class("here");
            }
        }
    }

    /// Side by side there is always one to read, the newest unless another was picked.
    fn settle(self: &Rc<Self>) {
        if self.wide.get() && !self.opened.get() && self.search.text().is_empty() {
            let hidden = self.shell.hidden.borrow().clone();
            let live = self.status.borrow()["id"].clone();
            let newest = self
                .list
                .borrow()
                .iter()
                .find(|m| !hidden.contains(m["id"].as_str().unwrap_or_default()) && (live.is_null() || m["id"] != live))
                .and_then(|m| m["id"].as_str().map(String::from));
            if let Some(id) = newest {
                return self.open(&id, None);
            }
        }
        self.arrange();
    }

    // ---- the recording ----

    fn wake(self: &Rc<Self>) {
        if self.timer.borrow().is_some() {
            return;
        }
        self.ticks.set(0);
        let page = Rc::downgrade(self);
        *self.timer.borrow_mut() = Some(glib::timeout_add_local(TICK, move || {
            let Some(page) = page.upgrade() else { return glib::ControlFlow::Break };
            // Behind another window or on another workspace nobody reads it.
            let asleep = page.root.root().and_downcast::<gtk::Window>().is_some_and(|w| w.is_suspended());
            if !asleep {
                page.ticks.set(page.ticks.get().wrapping_add(1));
                if page.ticks.get() % 4 == 0 {
                    page.poll();
                }
                page.show_clock();
                if page.is_open() {
                    page.one.tick();
                }
            }
            glib::ControlFlow::Continue
        }));
    }

    fn sleep(self: &Rc<Self>) {
        if let Some(id) = self.timer.borrow_mut().take() {
            id.remove();
        }
    }

    fn show_clock(&self) {
        if let Some(began) = self.began.get() {
            self.clock.set_label(&s::stamp(began.elapsed().as_secs_f64()));
        }
    }

    fn poll(self: &Rc<Self>) {
        if self.polling.replace(true) {
            return;
        }
        let page = self.clone();
        engine::ask(Call::meeting("status"), move |got| {
            page.polling.set(false);
            match got {
                Ok(v) => page.heard(v),
                Err(fault) => page.fault(&fault),
            }
        });
    }

    fn heard(self: &Rc<Self>, now: Value) {
        let key = |v: &Value| {
            let working = v["working"].as_array().cloned().unwrap_or_default();
            (v["id"].clone(), working.iter().map(|m| (m["id"].clone(), m["state"].clone())).collect::<Vec<_>>())
        };
        if now["recording"] == true {
            let seconds = now["seconds"].as_f64().unwrap_or_default();
            // It comes in whole seconds and a moment late: only a real difference moves the clock.
            let off = self.began.get().is_none_or(|b| (b.elapsed().as_secs_f64() - seconds).abs() > 1.6);
            if off {
                self.began.set(Instant::now().checked_sub(Duration::from_secs_f64(seconds)));
            }
        } else {
            self.began.set(None);
        }
        let before = self.status.replace(now.clone());
        let changed = key(&before) != key(&now);
        self.face();
        for m in now["working"].as_array().into_iter().flatten() {
            let id = m["id"].as_str().unwrap_or_default();
            let (text, share) = stage(m);
            if let Some((words, bar)) = self.bars.borrow().get(id) {
                words.set_label(&text);
                bar.set_fraction(share.unwrap_or_default());
            }
            if self.is_open() && self.one.is(id) {
                self.one.progress(m);
            }
        }
        if changed || !self.loaded.get() || !self.slot.is_shown() {
            self.load();
            if self.is_open() {
                self.one.load();
            }
        }
    }

    fn face(&self) {
        let recording = self.status.borrow()["recording"] == true;
        self.live.set_visible(recording);
        let none = self.views.visible_child_name().is_some_and(|n| n == "none");
        // With nothing recorded yet the button is in the middle of the page.
        self.start.set_visible(!recording && !none);
        self.name.set_label(self.status.borrow()["title"].as_str().unwrap_or_default());
        self.show_clock();
    }

    /// One that got away on a busy computer is no reason to take the page down.
    fn fault(self: &Rc<Self>, fault: &Fault) {
        if self.loaded.get() && *fault != Fault::NoClient {
            return;
        }
        if self.slot.stack.visible_child_name().is_some_and(|n| n == "fault") {
            return;
        }
        let page = Rc::downgrade(self);
        self.slot.fail(fault, move || {
            if let Some(page) = page.upgrade() {
                page.poll();
            }
        });
    }

    fn begin(self: &Rc<Self>) {
        self.start.set_sensitive(false);
        let page = self.clone();
        engine::ask(Call::meeting("start"), move |got| {
            page.start.set_sensitive(true);
            match got {
                Ok(v) => page.heard(v),
                // Somebody was faster, by voice.
                Err(Fault::Client(why)) if why.starts_with("Already recording") => page.poll(),
                Err(fault) => page.shell.fail(&fault),
            }
        });
    }

    fn end(self: &Rc<Self>) {
        self.finish.set_sensitive(false);
        let page = self.clone();
        engine::ask(Call::meeting("stop"), move |got| {
            page.finish.set_sensitive(true);
            match got {
                Err(Fault::Client(why)) if why.starts_with("Nothing is being recorded") => {}
                Err(fault) => page.shell.fail(&fault),
                Ok(_) => {}
            }
            page.poll();
        });
    }

    // ---- the list ----

    fn load(self: &Rc<Self>) {
        let page = self.clone();
        engine::ask(Call::meeting("list"), move |got| match got {
            Ok(v) => {
                let list = v.as_array().cloned().unwrap_or_default();
                let new = *page.list.borrow() != list;
                if new || !page.loaded.replace(true) {
                    *page.list.borrow_mut() = list;
                    page.render();
                }
                page.slot.show();
            }
            Err(fault) => page.fault(&fault),
        });
    }

    fn open(self: &Rc<Self>, id: &str, moment: Option<f64>) {
        self.one.open(id, moment);
        self.opened.set(true);
        self.arrange();
    }

    fn render(self: &Rc<Self>) {
        ui::clear(&self.body);
        self.bars.borrow_mut().clear();
        self.lines.borrow_mut().clear();
        let hidden = self.shell.hidden.borrow().clone();
        let live = self.status.borrow()["id"].clone();
        let list: Vec<Value> = self
            .list
            .borrow()
            .iter()
            .filter(|m| !hidden.contains(m["id"].as_str().unwrap_or_default()) && (live.is_null() || m["id"] != live))
            .cloned()
            .collect();
        self.views.set_visible_child_name(if list.is_empty() { "none" } else { "some" });
        self.face();
        if list.is_empty() {
            return;
        }
        let wanted = self.search.text().to_lowercase();
        let wanted: Vec<&str> = wanted.split_whitespace().collect();
        if wanted.is_empty() {
            self.by_day(&list);
            return self.settle();
        }
        let answered = self.show_answer();
        let named: Vec<Value> = list
            .iter()
            .filter(|m| {
                let title = m["title"].as_str().unwrap_or_default().to_lowercase();
                wanted.iter().all(|w| title.contains(w))
            })
            .cloned()
            .collect();
        self.by_day(&named);
        let hits = self.hits.borrow();
        let Some(hits) = hits.as_ref() else { return };
        let hits: Vec<&Value> = hits.iter().filter(|h| !hidden.contains(h["id"].as_str().unwrap_or_default())).collect();
        self.show_hits(&hits);
        if hits.is_empty() && named.is_empty() && !answered {
            self.body.append(&ui::empty("edit-find-symbolic", s::SEARCH_EMPTY, ""));
        }
    }

    fn heading(&self, text: &str) {
        let head = label(text, &["day"]);
        head.set_margin_top(if self.body.first_child().is_some() { 16 } else { 0 });
        head.set_margin_start(14);
        self.body.append(&head);
    }

    fn by_day(self: &Rc<Self>, list: &[Value]) {
        let today = day::today();
        let mut last = None;
        let mut group = rows();
        for m in list {
            let (date, time) = m["started"].as_f64().and_then(day::local).unwrap_or((today, String::new()));
            if last != Some(date) {
                self.heading(&match today - date {
                    0 => s::TODAY.to_string(),
                    1 => s::YESTERDAY.to_string(),
                    _ => day::long(date),
                });
                group = rows();
                self.body.append(&group);
                last = Some(date);
            }
            group.append(&self.row(m, &time));
        }
    }

    fn row(self: &Rc<Self>, m: &Value, time: &str) -> adw::ActionRow {
        let id = m["id"].as_str().unwrap_or_default().to_string();
        let title = m["title"].as_str().unwrap_or_default();
        let words = gtk::Box::new(gtk::Orientation::Vertical, 5);
        words.set_hexpand(true);
        words.append(&label(title, &[]));
        let under = adw::WrapBox::builder().child_spacing(16).line_spacing(3).build();
        under.append(&label(&s::joined(time, &s::length(m["seconds"].as_f64().unwrap_or_default())), &["quiet", "fine"]));
        let (state, share) = stage(m);
        let words_state = label(&state, &["fine", if share.is_some() { "fate-pause" } else { "fate-mute" }]);
        if !state.is_empty() {
            under.append(&words_state);
        }
        words.append(&under);
        if let Some(share) = share {
            let bar = gtk::ProgressBar::builder().fraction(share).margin_top(5).build();
            words.append(&bar);
            self.bars.borrow_mut().insert(id.clone(), (words_state, bar));
        }
        let page = Rc::downgrade(self);
        let at = id.clone();
        let row = link(title, &words, move || {
            if let Some(page) = page.upgrade() {
                page.open(&id, None);
            }
        });
        if self.wide.get() && self.opened.get() && self.one.is(&at) {
            row.add_css_class("here");
        }
        self.lines.borrow_mut().insert(at, row.clone());
        row
    }

    // ---- searching and asking ----

    fn look_for(self: &Rc<Self>) {
        if let Some(old) = self.searching.borrow_mut().take() {
            old.abort();
        }
        if let Some(old) = self.asking.borrow_mut().take() {
            old.abort();
        }
        *self.answer.borrow_mut() = Answer::None;
        *self.hits.borrow_mut() = None;
        self.room.set(HITS);
        let words = self.search.text().trim().to_string();
        self.render();
        if words.is_empty() {
            return;
        }
        let page = self.clone();
        *self.searching.borrow_mut() = Some(engine::ask(Call::meeting("search").word(&words), move |got| {
            match got {
                Ok(v) => *page.hits.borrow_mut() = Some(v.as_array().cloned().unwrap_or_default()),
                Err(fault) => page.shell.fail(&fault),
            }
            page.render();
        }));
    }

    fn ask(self: &Rc<Self>) {
        let question = self.search.text().trim().to_string();
        if question.is_empty() || matches!(*self.answer.borrow(), Answer::Waiting) {
            return;
        }
        *self.answer.borrow_mut() = Answer::Waiting;
        self.render();
        let page = self.clone();
        *self.asking.borrow_mut() = Some(engine::ask(Call::meeting("ask").word(&question), move |got| {
            *page.answer.borrow_mut() = match got {
                Ok(v) => Answer::Got(v),
                Err(Fault::Client(why)) if !why.is_empty() => Answer::Failed(why),
                Err(_) => Answer::Failed(s::CLIENT_TITLE.into()),
            };
            page.render();
        }));
    }

    /// True when there is an answer, or one on its way.
    fn show_answer(self: &Rc<Self>) -> bool {
        let card = |inside: &gtk::Widget| {
            let b = gtk::Box::new(gtk::Orientation::Vertical, 0);
            b.add_css_class("card");
            b.add_css_class("recording");
            b.append(inside);
            self.body.append(&b);
        };
        match &*self.answer.borrow() {
            Answer::None => return false,
            Answer::Waiting => {
                let spinner = adw::Spinner::builder().width_request(24).height_request(24).halign(gtk::Align::Center).build();
                card(spinner.upcast_ref());
            }
            Answer::Failed(why) => card(label(why, &[]).upcast_ref()),
            Answer::Got(v) => {
                let hidden = self.shell.hidden.borrow();
                let claims = v["claims"].as_array().cloned().unwrap_or_default();
                let claims: Vec<&Value> =
                    claims.iter().filter(|c| !hidden.contains(c["id"].as_str().unwrap_or_default())).collect();
                if claims.is_empty() {
                    card(label(s::NO_ANSWER_FOUND, &[]).upcast_ref());
                    return true;
                }
                let group = rows();
                for c in claims {
                    let text = c["text"].as_str().unwrap_or_default();
                    let quote = c["quote"].as_str().unwrap_or_default();
                    let words = gtk::Box::new(gtk::Orientation::Vertical, 5);
                    words.set_hexpand(true);
                    words.append(&label(text, &["said"]));
                    if quote != text && !quote.is_empty() {
                        words.append(&label(&format!("\"{quote}\""), &["quiet", "fine"]));
                    }
                    let place = s::joined(c["title"].as_str().unwrap_or_default(), c["time"].as_str().unwrap_or_default());
                    words.append(&label(&place, &["fine", "fate-pause"]));
                    let (page, id) = (Rc::downgrade(self), c["id"].as_str().unwrap_or_default().to_string());
                    let at = c["seconds"].as_f64();
                    group.append(&link(text, &words, move || {
                        if let Some(page) = page.upgrade() {
                            page.open(&id, at);
                        }
                    }));
                }
                self.body.append(&group);
            }
        }
        true
    }

    fn show_hits(self: &Rc<Self>, hits: &[&Value]) {
        let mut last = "";
        for h in hits.iter().take(self.room.get()) {
            let id = h["id"].as_str().unwrap_or_default();
            if id != last {
                let list = self.list.borrow();
                let date = list.iter().find(|m| m["id"] == id).and_then(|m| m["started"].as_f64()).and_then(day::local);
                let title = h["title"].as_str().unwrap_or_default();
                self.heading(&date.map_or(title.to_string(), |(d, _)| s::joined(title, &day::short(d))));
                last = id;
            }
            let at = h["seconds"].as_f64().unwrap_or_default();
            let (page, id) = (Rc::downgrade(self), id.to_string());
            let row = turn_row(at, h["speaker"].as_str(), h["text"].as_str().unwrap_or_default(), move || {
                if let Some(page) = page.upgrade() {
                    page.open(&id, Some(at));
                }
            });
            row.set_margin_top(0);
            self.body.append(&row);
        }
        if hits.len() > self.room.get() {
            let more = gtk::Button::builder().label(s::SHOW_MORE).css_classes(["pill"]).halign(gtk::Align::Center).margin_top(12).build();
            let page = Rc::downgrade(self);
            more.connect_clicked(move |_| {
                if let Some(page) = page.upgrade() {
                    page.room.set(page.room.get() + HITS);
                    page.render();
                }
            });
            self.body.append(&more);
        }
    }
}

fn rows() -> gtk::ListBox {
    gtk::ListBox::builder().selection_mode(gtk::SelectionMode::None).css_classes(["navigation-sidebar", "notes"]).build()
}

/// A row that leads somewhere.
fn link(name: &str, words: &gtk::Box, go: impl Fn() + 'static) -> adw::ActionRow {
    let row = adw::ActionRow::builder().title(glib::markup_escape_text(name)).activatable(true).build();
    row.set_child(Some(words));
    row.connect_activated(move |_| go());
    row
}

impl Page for Meetings {
    fn tools(&self) -> Option<gtk::Widget> {
        Some(self.tools.clone().upcast())
    }

    fn refresh(self: Rc<Self>) {
        self.poll();
        self.load();
    }
}
