//! The scratchpad: notes to dictate into. Every note keeps its own buffer for
//! as long as the window lives, so going to another one never touches its text.

use crate::engine::{self, Call};
use crate::merge::{difference, merge};
use crate::net::Fault;
use crate::strings as s;
use crate::ui::{self, Job, Shell, Slot, label};
use crate::{Page, day};
use adw::prelude::*;
use gtk::glib;
use serde_json::Value;
use std::cell::{Cell, RefCell};
use std::rc::Rc;
use std::time::{Duration, Instant};

/// From here on the list and the note stand side by side.
const WIDE: f64 = 700.0;
const LOOK: Duration = Duration::from_secs(2);
/// Saved this long after the last key, and never later than LATEST.
const REST: Duration = Duration::from_millis(700);
const LATEST: Duration = Duration::from_secs(3);
/// A line of text gets no longer than this.
const COLUMN: f64 = 720.0;

struct Note {
    /// None until it has something in it worth a file.
    id: RefCell<Option<String>>,
    buffer: gtk::TextBuffer,
    /// What the file says, as far as this window knows.
    saved: RefCell<String>,
    updated: Cell<f64>,
    busy: Cell<bool>,
    failed: Cell<bool>,
    timer: RefCell<Option<glib::SourceId>>,
    since: Cell<Option<Instant>>,
}

impl Note {
    fn text(&self) -> String {
        plain(&self.buffer.text(&self.buffer.start_iter(), &self.buffer.end_iter(), true))
    }

    fn is(&self, id: &str) -> bool {
        self.id.borrow().as_deref() == Some(id)
    }

    fn is_unsaved(&self) -> bool {
        let text = self.text();
        text != *self.saved.borrow() && !(self.id.borrow().is_none() && text.trim().is_empty())
    }

    /// Change only what differs, so the cursor, the scroll position and what is
    /// being typed stay where they are.
    fn put(&self, text: &str) {
        let (old, new): (Vec<char>, Vec<char>) = (self.text().chars().collect(), text.chars().collect());
        let (start, end, until) = difference(&old, &new);
        if start == end && start == until {
            return;
        }
        let b = &self.buffer;
        let cursor = b.cursor_position() as usize;
        b.begin_user_action();
        b.delete(&mut b.iter_at_offset(start as i32), &mut b.iter_at_offset(end as i32));
        b.insert(&mut b.iter_at_offset(start as i32), &new[start..until].iter().collect::<String>());
        b.end_user_action();
        if cursor <= start {
            b.place_cursor(&b.iter_at_offset(cursor as i32));
        }
    }

    fn learned(&self, v: &Value, text: String) {
        *self.saved.borrow_mut() = text;
        self.updated.set(v["updated"].as_f64().unwrap_or_default());
        if let Some(id) = v["id"].as_str() {
            *self.id.borrow_mut() = Some(id.to_string());
        }
    }
}

pub struct Scratchpad {
    pub root: gtk::Box,
    pub search: gtk::SearchEntry,
    shell: Rc<Shell>,
    slot: Slot,
    tools: gtk::Box,
    top: gtk::Box,
    blank: gtk::Label,
    left: gtk::Box,
    edge: gtk::Box,
    right: gtk::Box,
    list_view: gtk::ListBox,
    list_scroll: gtk::ScrolledWindow,
    nothing: adw::Bin,
    back: gtk::Button,
    warning: gtk::Label,
    versions: gtk::Button,
    delete: gtk::Button,
    view: gtk::TextView,
    wide: Cell<bool>,
    list: RefCell<Vec<Value>>,
    shown: RefCell<Vec<String>>,
    found: RefCell<Option<Vec<Value>>>,
    loaded: Cell<bool>,
    notes: RefCell<Vec<Rc<Note>>>,
    open: RefCell<Option<Rc<Note>>>,
    looking: Cell<bool>,
    searching: RefCell<Option<glib::JoinHandle<()>>>,
    timer: RefCell<Option<glib::SourceId>>,
}

impl Scratchpad {
    pub fn new(shell: &Rc<Shell>) -> Rc<Self> {
        let search = gtk::SearchEntry::builder().placeholder_text(s::SEARCH).hexpand(true).build();
        let add = gtk::Button::builder().label(s::NEW_NOTE).css_classes(["suggested-action"]).margin_start(8).build();
        let top = gtk::Box::new(gtk::Orientation::Horizontal, 6);
        top.set_margin_start(20);
        top.set_margin_end(12);
        top.set_margin_bottom(6);
        top.append(&search);
        let list_view = gtk::ListBox::builder().css_classes(["navigation-sidebar", "notes"]).build();
        let list_scroll =
            gtk::ScrolledWindow::builder().hscrollbar_policy(gtk::PolicyType::Never).vexpand(true).child(&list_view).build();
        let nothing = adw::Bin::builder().vexpand(true).build();
        let left = gtk::Box::new(gtk::Orientation::Vertical, 0);
        left.append(&top);
        left.append(&list_scroll);
        left.append(&nothing);

        let back = ui::back_button(s::ALL_NOTES);
        let warning = label(s::NOT_SAVED, &["fine", "fate-mute"]);
        warning.set_wrap(false);
        warning.set_margin_end(8);
        let versions = ui::icon_button("document-open-recent-symbolic", s::VERSIONS);
        let delete = ui::icon_button("user-trash-symbolic", s::DELETE);
        let tools = gtk::Box::new(gtk::Orientation::Horizontal, 2);
        tools.append(&back);
        tools.append(&gtk::Box::builder().hexpand(true).build());
        tools.append(&warning);
        tools.append(&versions);
        tools.append(&delete);
        tools.append(&add);
        let view = gtk::TextView::builder()
            .wrap_mode(gtk::WrapMode::WordChar)
            .top_margin(10)
            .bottom_margin(60)
            .left_margin(24)
            .right_margin(24)
            .pixels_inside_wrap(2)
            .pixels_below_lines(2)
            .accepts_tab(false)
            .css_classes(["note"])
            .build();
        view.update_property(&[gtk::accessible::Property::Label(s::NOTE)]);
        let paper = gtk::ScrolledWindow::builder().hscrollbar_policy(gtk::PolicyType::Never).vexpand(true).child(&view).build();
        let right = gtk::Box::new(gtk::Orientation::Vertical, 0);
        right.set_hexpand(true);
        // A blank sheet says that it is one.
        let blank = label(s::BLANK_NOTE, &["said", "quiet", "blank"]);
        blank.set_can_target(false);
        blank.set_valign(gtk::Align::Start);
        let sheet = gtk::Overlay::builder().child(&paper).build();
        sheet.add_overlay(&blank);
        right.append(&sheet);

        let edge = gtk::Box::builder().width_request(1).css_classes(["pane-edge"]).build();
        let panes = gtk::Box::new(gtk::Orientation::Horizontal, 0);
        panes.append(&left);
        panes.append(&edge);
        panes.append(&right);
        let bin = adw::BreakpointBin::builder().width_request(300).height_request(200).vexpand(true).child(&panes).build();
        let slot = Slot::new(&bin);
        slot.hide_with(&tools);
        let root = gtk::Box::new(gtk::Orientation::Vertical, 0);
        root.append(&slot.stack);

        let page = Rc::new(Self {
            root,
            search,
            shell: shell.clone(),
            slot,
            tools,
            top,
            blank,
            left,
            edge,
            right,
            list_view,
            list_scroll,
            nothing,
            back,
            warning,
            versions,
            delete,
            view,
            wide: Cell::new(false),
            list: RefCell::default(),
            shown: RefCell::default(),
            found: RefCell::default(),
            loaded: Cell::new(false),
            notes: RefCell::default(),
            open: RefCell::default(),
            looking: Cell::new(false),
            searching: RefCell::default(),
            timer: RefCell::default(),
        });

        let on = |f: fn(&Rc<Self>)| {
            let page = Rc::downgrade(&page);
            move || {
                if let Some(page) = page.upgrade() {
                    f(&page)
                }
            }
        };
        let wide = adw::Breakpoint::new(adw::BreakpointCondition::new_length(
            adw::BreakpointConditionLengthType::MinWidth,
            WIDE,
            adw::LengthUnit::Px,
        ));
        let f = on(|p| p.set_wide(true));
        wide.connect_apply(move |_| f());
        let f = on(|p| p.set_wide(false));
        wide.connect_unapply(move |_| f());
        bin.add_breakpoint(wide);

        let f = on(Self::new_note);
        add.connect_clicked(move |_| f());
        let f = on(Self::close_note);
        page.back.connect_clicked(move |_| f());
        let f = on(Self::delete_open);
        page.delete.connect_clicked(move |_| f());
        let f = on(Self::show_versions);
        page.versions.connect_clicked(move |_| f());
        let f = on(Self::look_for);
        page.search.connect_search_changed(move |_| f());
        let weak = Rc::downgrade(&page);
        page.list_view.connect_row_activated(move |_, row| {
            let Some(page) = weak.upgrade() else { return };
            let id = page.shown.borrow().get(row.index() as usize).cloned();
            if let Some(id) = id {
                page.open_id(&id, true);
            }
        });
        // The text stays a column, however wide the window is.
        let (v, b) = (page.view.clone(), page.blank.clone());
        paper.hadjustment().connect_page_size_notify(move |a| {
            let side = 20;
            let rest = (a.page_size() - COLUMN - 20.0).max(24.0) as i32;
            let (v, b) = (v.clone(), b.clone());
            glib::idle_add_local_once(move || {
                v.set_left_margin(side);
                v.set_right_margin(rest);
                b.set_margin_start(side);
                b.set_margin_top(v.top_margin());
            });
        });
        let f = on(Self::wake);
        page.root.connect_map(move |_| f());
        let f = on(Self::sleep);
        page.root.connect_unmap(move |_| f());
        let keys = gtk::ShortcutController::new();
        let f = on(|p| if !p.wide.get() { p.close_note() });
        keys.add_shortcut(gtk::Shortcut::new(
            gtk::ShortcutTrigger::parse_string("<Alt>Left"),
            Some(gtk::CallbackAction::new(move |_, _| {
                f();
                glib::Propagation::Stop
            })),
        ));
        page.root.add_controller(keys);
        page.arrange();
        page
    }

    // ---- the two panes ----

    fn set_wide(self: &Rc<Self>, wide: bool) {
        if self.wide.replace(wide) != wide {
            if wide {
                // The first layout comes after the first list, so this is also how the page opens.
                self.open_something(self.root.is_mapped() && self.search.text().is_empty());
            }
            self.render();
            self.arrange();
        }
    }

    fn arrange(self: &Rc<Self>) {
        let (wide, open) = (self.wide.get(), self.open.borrow().is_some());
        // With no notes yet there is only the sheet to write on.
        let none = self.shown.borrow().is_empty() && self.found.borrow().is_none();
        self.top.set_visible(!none);
        self.left.set_visible(if wide { !none } else { !open });
        self.left.set_hexpand(!wide);
        self.left.set_size_request(if wide { 340 } else { -1 }, -1);
        self.edge.set_visible(wide && !none);
        self.right.set_visible(open);
        self.back.set_visible(!wide && open);
        self.mark();
    }

    /// The row of the open note, and what can be done with it.
    fn mark(&self) {
        let open = self.open.borrow().clone();
        let id = open.as_ref().and_then(|n| n.id.borrow().clone());
        let at = id.as_ref().filter(|_| self.wide.get()).and_then(|id| self.shown.borrow().iter().position(|x| x == id));
        self.list_view.select_row(at.and_then(|i| self.list_view.row_at_index(i as i32)).as_ref());
        let empty = open.as_ref().is_none_or(|n| n.text().is_empty());
        self.blank.set_visible(empty);
        self.versions.set_visible(id.is_some());
        self.delete.set_visible(open.is_some() && (id.is_some() || !empty));
        self.warning.set_visible(open.is_some_and(|n| n.failed.get()));
    }

    /// Side by side there is always a note to write in.
    fn open_something(self: &Rc<Self>, focus: bool) {
        if self.open.borrow().is_some() || !self.loaded.get() {
            return;
        }
        let hidden = self.shell.hidden.borrow().clone();
        let newest = self.list.borrow().iter().filter_map(|n| n["id"].as_str()).find(|id| !hidden.contains(*id)).map(String::from);
        match newest {
            Some(id) => self.open_id(&id, focus),
            None => self.new_note(),
        }
    }

    pub fn focus_search(self: &Rc<Self>) {
        if !self.wide.get() {
            self.close_note();
        }
        self.search.grab_focus();
    }

    // ---- opening and closing ----

    fn add_note(self: &Rc<Self>, id: Option<&str>) -> Rc<Note> {
        let note = Rc::new(Note {
            id: RefCell::new(id.map(String::from)),
            buffer: gtk::TextBuffer::new(None),
            saved: RefCell::default(),
            updated: Cell::new(0.0),
            busy: Cell::new(false),
            failed: Cell::new(false),
            timer: RefCell::default(),
            since: Cell::new(None),
        });
        self.notes.borrow_mut().push(note.clone());
        note
    }

    fn watch(self: &Rc<Self>, note: &Rc<Note>) {
        let (page, n) = (Rc::downgrade(self), Rc::downgrade(note));
        note.buffer.connect_changed(move |_| {
            if let (Some(page), Some(n)) = (page.upgrade(), n.upgrade()) {
                page.save_soon(&n);
                page.mark();
            }
        });
    }

    fn show_note(self: &Rc<Self>, note: &Rc<Note>, focus: bool) {
        let before = self.open.replace(Some(note.clone()));
        if let Some(before) = before.filter(|b| !Rc::ptr_eq(b, note)) {
            self.save_now(&before);
        }
        self.view.set_buffer(Some(&note.buffer));
        self.arrange();
        if focus {
            self.view.grab_focus();
        }
        let (view, buffer) = (self.view.clone(), note.buffer.clone());
        glib::idle_add_local_once(move || {
            if view.buffer() == buffer {
                view.scroll_mark_onscreen(&buffer.get_insert());
            }
        });
    }

    pub fn new_note(self: &Rc<Self>) {
        let blank = self.notes.borrow().iter().find(|n| n.id.borrow().is_none() && n.text().trim().is_empty() && !n.busy.get()).cloned();
        let note = blank.unwrap_or_else(|| {
            let n = self.add_note(None);
            self.watch(&n);
            n
        });
        self.show_note(&note, true);
    }

    fn open_id(self: &Rc<Self>, id: &str, focus: bool) {
        if let Some(note) = self.notes.borrow().iter().find(|n| n.is(id)).cloned() {
            return self.show_note(&note, focus);
        }
        let (page, id) = (self.clone(), id.to_string());
        engine::ask(Call::pad("get").word(&id), move |got| match got {
            Ok(v) => {
                let known = page.notes.borrow().iter().find(|n| n.is(&id)).cloned();
                let note = known.unwrap_or_else(|| {
                    let note = page.add_note(Some(&id));
                    let text = plain(v["text"].as_str().unwrap_or_default());
                    note.buffer.begin_irreversible_action();
                    note.buffer.set_text(&text);
                    note.buffer.end_irreversible_action();
                    note.buffer.place_cursor(&note.buffer.end_iter());
                    note.learned(&v, text);
                    page.watch(&note);
                    note
                });
                page.show_note(&note, focus);
            }
            Err(fault) => {
                page.shell.fail(&fault);
                page.look();
            }
        });
    }

    fn close_note(self: &Rc<Self>) {
        if let Some(note) = self.open.take() {
            self.save_now(&note);
        }
        self.arrange();
    }

    // ---- saving ----

    fn save_soon(self: &Rc<Self>, note: &Rc<Note>) {
        if !note.is_unsaved() {
            return;
        }
        if let Some(id) = note.timer.borrow_mut().take() {
            id.remove();
        }
        let since = note.since.get().unwrap_or_else(Instant::now);
        note.since.set(Some(since));
        let wait = REST.min(LATEST.saturating_sub(since.elapsed()));
        self.save_in(note, wait);
    }

    fn save_in(self: &Rc<Self>, note: &Rc<Note>, wait: Duration) {
        let (page, n) = (self.clone(), note.clone());
        *note.timer.borrow_mut() = Some(glib::timeout_add_local_once(wait, move || {
            n.timer.borrow_mut().take();
            page.save_now(&n);
        }));
    }

    fn save_now(self: &Rc<Self>, note: &Rc<Note>) {
        let (page, note) = (self.clone(), note.clone());
        glib::spawn_future_local(async move {
            page.save(&note).await;
        });
    }

    /// True once the file says what the window says.
    async fn save(self: &Rc<Self>, note: &Rc<Note>) -> bool {
        while note.busy.get() {
            glib::timeout_future(Duration::from_millis(30)).await;
        }
        if let Some(id) = note.timer.borrow_mut().take() {
            id.remove();
        }
        note.since.set(None);
        if !self.is_waiting(note) {
            note.failed.set(false);
            return true;
        }
        note.busy.set(true);
        let got = self.write(note).await;
        note.busy.set(false);
        note.failed.set(got.is_err());
        if got.is_err() && note.timer.borrow().is_none() {
            self.save_in(note, LATEST);
        }
        self.mark();
        self.look();
        got.is_ok()
    }

    fn is_waiting(&self, note: &Note) -> bool {
        note.is_unsaved() && !note.id.borrow().as_ref().is_some_and(|id| self.shell.hidden.borrow().contains(id))
    }

    async fn write(self: &Rc<Self>, note: &Rc<Note>) -> Result<(), Fault> {
        while self.is_waiting(note) {
            let id = note.id.borrow().clone();
            let Some(id) = id else {
                let text = note.text();
                let v = Call::pad("create").text(&text).run().await?;
                note.learned(&v, text);
                continue;
            };
            // Somebody else may have written in it since: their words come first.
            match Call::pad("get").word(&id).run().await {
                Ok(v) => self.take_in(note, &v).await?,
                Err(Fault::Client(why)) if why.starts_with("No note ") => {
                    // Deleted elsewhere while it was being written in.
                    *note.id.borrow_mut() = None;
                    note.saved.borrow_mut().clear();
                    continue;
                }
                Err(fault) => return Err(fault),
            }
            let text = note.text();
            if text != *note.saved.borrow() {
                let v = Call::pad("update").word(&id).text(&text).run().await?;
                note.learned(&v, text);
            }
        }
        Ok(())
    }

    /// The file as it is now, into a note that may have words of its own.
    async fn take_in(self: &Rc<Self>, note: &Rc<Note>, v: &Value) -> Result<(), Fault> {
        let theirs = plain(v["text"].as_str().unwrap_or_default());
        if theirs != *note.saved.borrow() {
            let got = merge(&note.saved.borrow(), &note.text(), &theirs);
            if let Some(other) = got.left_over {
                // The same words changed twice. Theirs become a note of their own.
                Call::pad("create").text(&other).run().await?;
            }
            let mine = got.text;
            note.learned(v, theirs);
            note.put(&mine);
        }
        let now = note.saved.borrow().clone();
        note.learned(v, now);
        Ok(())
    }

    pub fn has_unsaved(&self) -> bool {
        self.notes.borrow().iter().any(|n| self.is_waiting(n) || n.busy.get())
    }

    /// Save everything there is, then say whether that worked.
    pub fn save_all(self: &Rc<Self>, then: impl FnOnce(bool) + 'static) {
        let page = self.clone();
        glib::spawn_future_local(async move {
            let mut fine = true;
            let notes = page.notes.borrow().clone();
            for note in &notes {
                fine &= page.save(note).await;
            }
            then(fine);
        });
    }

    // ---- the list ----

    fn wake(self: &Rc<Self>) {
        if self.timer.borrow().is_none() {
            let page = Rc::downgrade(self);
            *self.timer.borrow_mut() = Some(glib::timeout_add_local(LOOK, move || {
                let Some(page) = page.upgrade() else { return glib::ControlFlow::Break };
                if !page.root.root().and_downcast::<gtk::Window>().is_some_and(|w| w.is_suspended()) {
                    page.look();
                }
                glib::ControlFlow::Continue
            }));
        }
        if self.open.borrow().is_some() {
            let view = self.view.clone();
            glib::idle_add_local_once(move || {
                view.grab_focus();
            });
        }
    }

    fn sleep(self: &Rc<Self>) {
        if let Some(id) = self.timer.borrow_mut().take() {
            id.remove();
        }
        if let Some(note) = self.open.borrow().clone() {
            self.save_now(&note);
        }
    }

    fn look(self: &Rc<Self>) {
        if self.looking.replace(true) {
            return;
        }
        let page = self.clone();
        engine::ask(Call::pad("list"), move |got| {
            page.looking.set(false);
            match got {
                Ok(v) => page.heard(v.as_array().cloned().unwrap_or_default()),
                // Never over a note somebody writes in.
                Err(fault) if !page.loaded.get() => {
                    let p = Rc::downgrade(&page);
                    page.slot.fail(&fault, move || {
                        if let Some(p) = p.upgrade() {
                            p.look();
                        }
                    });
                }
                Err(_) => {}
            }
        });
    }

    fn heard(self: &Rc<Self>, list: Vec<Value>) {
        let first = !self.loaded.replace(true);
        let new = *self.list.borrow() != list;
        *self.list.borrow_mut() = list;
        if new || first {
            if self.found.borrow().is_some() {
                self.look_for();
            } else {
                self.render();
            }
            self.catch_up();
        }
        self.slot.show();
        if first && self.wide.get() {
            self.open_something(self.root.is_mapped() && self.search.text().is_empty());
        }
    }

    /// Notes opened here that changed, or went, somewhere else.
    fn catch_up(self: &Rc<Self>) {
        let list = self.list.borrow().clone();
        let notes = self.notes.borrow().clone();
        for note in notes {
            let Some(id) = note.id.borrow().clone() else { continue };
            if note.busy.get() {
                continue;
            }
            match list.iter().find(|n| n["id"] == id.as_str()) {
                Some(n) if n["updated"].as_f64() != Some(note.updated.get()) => {
                    let page = self.clone();
                    glib::spawn_future_local(async move {
                        if note.busy.replace(true) {
                            return;
                        }
                        if let Ok(v) = Call::pad("get").word(&id).run().await {
                            let _ = page.take_in(&note, &v).await;
                        }
                        note.busy.set(false);
                        page.save_soon(&note);
                    });
                }
                Some(_) => {}
                // Words that are not saved yet are written to a new file instead.
                None if note.is_unsaved() => {}
                None => self.forget(&note),
            }
        }
    }

    fn forget(self: &Rc<Self>, note: &Rc<Note>) {
        self.notes.borrow_mut().retain(|n| !Rc::ptr_eq(n, note));
        if self.open.borrow().as_ref().is_some_and(|n| Rc::ptr_eq(n, note)) {
            self.open.take();
            if self.wide.get() {
                self.open_something(false);
            }
            self.arrange();
        }
    }

    fn render(self: &Rc<Self>) {
        let at = self.list_scroll.vadjustment().value();
        let hidden = self.shell.hidden.borrow().clone();
        let found = self.found.borrow();
        let list = self.list.borrow();
        let notes: Vec<&Value> = found
            .as_ref()
            .unwrap_or(&list)
            .iter()
            .filter(|n| !hidden.contains(n["id"].as_str().unwrap_or_default()))
            .collect();
        self.list_view.remove_all();
        for n in &notes {
            self.list_view.append(&row(n));
        }
        *self.shown.borrow_mut() = notes.iter().map(|n| n["id"].as_str().unwrap_or_default().to_string()).collect();
        self.list_scroll.set_visible(!notes.is_empty());
        self.nothing.set_visible(notes.is_empty());
        if notes.is_empty() {
            let page = if found.is_some() {
                ui::empty("edit-find-symbolic", s::SEARCH_EMPTY, "")
            } else {
                let page = ui::empty("accessories-text-editor-symbolic", s::NOTES_EMPTY, "");
                let new = gtk::Button::builder()
                    .label(s::NEW_NOTE)
                    .css_classes(["pill", "suggested-action"])
                    .halign(gtk::Align::Center)
                    // Side by side the empty note is already open.
                    .visible(!self.wide.get())
                    .build();
                let me = Rc::downgrade(self);
                new.connect_clicked(move |_| {
                    if let Some(me) = me.upgrade() {
                        me.new_note();
                    }
                });
                page.set_child(Some(&new));
                page
            };
            self.nothing.set_child(Some(&page));
        }
        drop((found, list));
        self.arrange();
        let v = self.list_scroll.vadjustment();
        glib::idle_add_local_once(move || v.set_value(at));
    }

    fn look_for(self: &Rc<Self>) {
        if let Some(old) = self.searching.borrow_mut().take() {
            old.abort();
        }
        let words = self.search.text().trim().to_string();
        if words.is_empty() {
            self.found.borrow_mut().take();
            return self.render();
        }
        let page = self.clone();
        *self.searching.borrow_mut() = Some(engine::ask(Call::pad("search").word(&words), move |got| match got {
            Ok(v) => {
                *page.found.borrow_mut() = Some(v.as_array().cloned().unwrap_or_default());
                page.render();
            }
            Err(fault) => page.shell.fail(&fault),
        }));
    }

    // ---- deleting and going back ----

    fn delete_open(self: &Rc<Self>) {
        let Some(note) = self.open.borrow().clone() else { return };
        let page = self.clone();
        glib::spawn_future_local(async move {
            // The last words too, so that undo gives all of it back.
            if !page.save(&note).await {
                return page.shell.say(s::NOT_SAVED);
            }
            let Some(id) = note.id.borrow().clone() else { return };
            let (weak, told) = (Rc::downgrade(&page), Cell::new(false));
            let gone = id.clone();
            page.shell.delete(s::NOTE_DELETED, &id, Job::Client(Call::pad("delete").word(&id)), move || {
                let Some(page) = weak.upgrade() else { return };
                if !told.replace(true) {
                    if page.open.borrow().as_ref().is_some_and(|n| n.is(&gone)) {
                        page.open.take();
                        if page.wide.get() {
                            page.open_something(false);
                        }
                    }
                } else if page.wide.get() {
                    page.open_id(&gone, false);
                }
                page.render();
                page.arrange();
            });
        });
    }

    fn show_versions(self: &Rc<Self>) {
        let Some(note) = self.open.borrow().clone() else { return };
        let page = self.clone();
        glib::spawn_future_local(async move {
            page.save(&note).await;
            let Some(id) = note.id.borrow().clone() else { return };
            match Call::pad("history").word(&id).run().await {
                Ok(v) => page.versions_of(&note, &id, v.as_array().map(Vec::as_slice).unwrap_or_default()),
                Err(fault) => page.shell.fail(&fault),
            }
        });
    }

    fn versions_of(self: &Rc<Self>, note: &Rc<Note>, id: &str, versions: &[Value]) {
        let dialog = adw::Dialog::builder().title(s::VERSIONS).content_width(520).content_height(560).build();
        let nav = adw::NavigationView::new();
        let body = gtk::Box::new(gtk::Orientation::Vertical, 0);
        let list = gtk::ListBox::builder().selection_mode(gtk::SelectionMode::None).css_classes(["boxed-list"]).build();
        for v in versions {
            let text = v["text"].as_str().unwrap_or_default().to_string();
            let when = v["saved"].as_f64().map(moment).unwrap_or_default();
            let row = adw::ActionRow::builder()
                .title(&when)
                .subtitle(glib::markup_escape_text(&text.split_whitespace().take(40).collect::<Vec<_>>().join(" ")))
                .subtitle_lines(2)
                .activatable(true)
                .build();
            row.add_suffix(&gtk::Image::from_icon_name("go-next-symbolic"));
            let (page, note, nav, dialog) = (Rc::downgrade(self), note.clone(), nav.clone(), dialog.clone());
            let (id, version) = (id.to_string(), v["version"].as_str().unwrap_or_default().to_string());
            row.connect_activated(move |_| {
                let words = label(&text, &["said"]);
                words.set_valign(gtk::Align::Start);
                words.set_selectable(true);
                words.set_focusable(false);
                let restore = gtk::Button::builder().label(s::RESTORE).css_classes(["suggested-action"]).build();
                let (page, note, dialog, id, version) = (page.clone(), note.clone(), dialog.clone(), id.clone(), version.clone());
                restore.connect_clicked(move |b| {
                    let Some(page) = page.upgrade() else { return };
                    b.set_sensitive(false);
                    page.restore(&note, &id, &version);
                    dialog.close();
                });
                let head = adw::HeaderBar::new();
                head.pack_end(&restore);
                nav.push(&dialog_page(&when, &head, &ui::scroller(&words, 480)));
            });
            list.append(&row);
        }
        if versions.is_empty() {
            body.append(&ui::empty("document-open-recent-symbolic", s::VERSIONS_EMPTY, ""));
        } else {
            body.append(&list);
        }
        nav.add(&dialog_page(s::VERSIONS, &adw::HeaderBar::new(), &ui::scroller(&body, 480)));
        dialog.set_child(Some(&nav));
        dialog.present(Some(&self.root));
    }

    fn restore(self: &Rc<Self>, note: &Rc<Note>, id: &str, version: &str) {
        let (page, note, call) = (self.clone(), note.clone(), Call::pad("restore").word(id).word(version));
        glib::spawn_future_local(async move {
            if !page.save(&note).await {
                return page.shell.say(s::NOT_SAVED);
            }
            note.busy.set(true);
            let got = call.run().await;
            if let Ok(v) = &got {
                let _ = page.take_in(&note, v).await;
            }
            note.busy.set(false);
            if let Err(fault) = got {
                page.shell.fail(&fault);
            }
            page.look();
        });
    }
}

fn dialog_page(title: &str, head: &adw::HeaderBar, body: &gtk::ScrolledWindow) -> adw::NavigationPage {
    let view = adw::ToolbarView::new();
    view.add_top_bar(head);
    view.set_content(Some(body));
    adw::NavigationPage::builder().title(title).child(&view).build()
}

/// Line ends the way the files have them.
fn plain(text: &str) -> String {
    text.replace("\r\n", "\n").replace('\r', "\n")
}

/// "Today, 14:05"
fn moment(at: f64) -> String {
    let Some((date, time)) = day::local(at) else { return String::new() };
    s::joined(&day_name(date), &time)
}

fn day_name(date: day::Day) -> String {
    match day::today() - date {
        0 => s::TODAY.into(),
        1 => s::YESTERDAY.into(),
        _ => day::short(date),
    }
}

fn row(n: &Value) -> gtk::ListBoxRow {
    let title = n["title"].as_str().filter(|t| !t.is_empty()).unwrap_or(s::BLANK_NOTE);
    let under = n["match"].as_str().or(n["preview"].as_str()).unwrap_or_default();
    let line = |text: &str, classes: &[&str]| {
        let l = label(text, classes);
        l.set_wrap(false);
        l.set_ellipsize(gtk::pango::EllipsizeMode::End);
        l
    };
    let when = n["updated"].as_f64().and_then(day::local).map(|(date, time)| {
        if date == day::today() { time } else { day_name(date) }
    });
    let when = label(&when.unwrap_or_default(), &["quiet", "fine"]);
    when.set_wrap(false);
    let head = gtk::Box::new(gtk::Orientation::Horizontal, 10);
    let name = line(title, &[]);
    name.set_hexpand(true);
    head.append(&name);
    head.append(&when);
    let b = gtk::Box::new(gtk::Orientation::Vertical, 4);
    b.set_valign(gtk::Align::Center);
    b.append(&head);
    if !under.is_empty() && under != title {
        b.append(&line(under, &["quiet", "fine"]));
    }
    let row = gtk::ListBoxRow::builder().child(&b).build();
    row.update_property(&[gtk::accessible::Property::Label(title)]);
    row
}

impl Page for Scratchpad {
    fn tools(&self) -> Option<gtk::Widget> {
        Some(self.tools.clone().upcast())
    }

    fn refresh(self: Rc<Self>) {
        self.look();
    }
}
