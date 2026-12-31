//! Pieces every page is made of.

use crate::engine::Call;
use crate::keys;
use crate::net::{self, Fault, Reply};
use crate::strings as s;
use adw::prelude::*;
use gtk::{gio, glib};
use std::cell::{Cell, RefCell};
use std::collections::HashSet;
use std::rc::Rc;

pub const CSS: &str = r#"
:root {
  --window-bg-color: #0f1114; --window-fg-color: #d0d7dd;
  --view-bg-color: #0f1114; --view-fg-color: #d0d7dd;
  --headerbar-bg-color: #0f1114; --headerbar-fg-color: #d0d7dd; --headerbar-shade-color: transparent;
  --sidebar-bg-color: #0f1114; --sidebar-fg-color: #d0d7dd; --sidebar-border-color: #1d2126;
  --card-bg-color: #181b1f; --card-fg-color: #d0d7dd;
  --popover-bg-color: #1d2126; --dialog-bg-color: #181b1f;
  --accent-bg-color: #7fb3d4; --accent-fg-color: #0f1114; --accent-color: #7fb3d4;
  --border-color: #262b31;
}
window, label, entry, button, text, textview { font-family: "Noto Sans Mono", monospace; }
.fate-pause { color: #7fb3d4; }
.fate-dim { color: #d8c48c; }
.fate-mute { color: #ff7a4d; }
.fate-nothing, .quiet { color: #8a95a1; }
.hold { padding: 6px 18px; }
.hold.down { background: #ff7a4d; color: #0f1114; }
scale.dim trough highlight { background: #d8c48c; }
scale.dim slider { background: #d8c48c; }

/* Text: page 20, section 15, body 14, detail 13. */
.page-title { font-size: 20px; font-weight: 700; }
.section, preferencesgroup > box > box.header label.title { font-size: 15px; font-weight: 600; }
row .subtitle { font-size: 13px; }
.hero { font-size: 52px; font-weight: 300; letter-spacing: -2px; }
.hero-unit { font-size: 18px; color: #8a95a1; }
.figure { font-size: 20px; }
.figure-name { font-size: 13px; color: #8a95a1; }
.stale { opacity: 0.45; }
chart { border-radius: 4px; }
chart:focus-visible { outline: 2px solid #7fb3d4; outline-offset: 6px; }

.day { font-size: 13px; font-weight: 600; color: #8a95a1; }
/* What was said is set apart from everything the app says itself. */
.said, .example-text, .spoken, .selected-text, textview.note, textview.note text { font-family: "Literata", serif; }
.said { font-size: 16px; line-height: 1.2; }
.entry { padding: 12px; border-radius: 12px; }
.acts button { min-height: 28px; min-width: 28px; padding: 2px; }
.acts button.fine { padding: 2px 8px; }
.bar { min-width: 2px; border-radius: 1px; background: currentColor; }
.tnum { font-feature-settings: "tnum"; }
.entry:hover, .entry:focus-within { background: #181b1f; }
.entry .acts { opacity: 0; }
.entry:hover .acts, .entry:focus-within .acts, .entry.newest .acts, .entry.on .acts { opacity: 1; }
row .acts { opacity: 0; }
row:hover .acts, row:focus-within .acts { opacity: 1; }
.state { padding: 8px 10px 8px 14px; border-top: 1px solid #1d2126; min-height: 34px; }
.lamp { min-width: 8px; min-height: 8px; border-radius: 4px; background: #8a95a1; }
.lamp.ready { background: #7fb3d4; }
.lamp.busy { background: #ff7a4d; }
.lamp.off { background: #ff7a4d; }
.tools-line > stack { margin: 0 12px 6px 12px; }
.known { padding: 6px 0; min-height: 30px; }
.known .acts { opacity: 0; }
.known:hover .acts, .known:focus-within .acts { opacity: 1; }
.sound button { min-height: 28px; min-width: 20px; padding: 0; }
.sound .wave, .sound button { opacity: 0.55; }
.entry.newest .sound *, .entry:hover .sound *, .entry:focus-within .sound *, .entry.on .sound * { opacity: 1; }
scale.talk { padding: 0; min-height: 34px; }
scale.talk trough { background: none; box-shadow: none; outline-offset: 4px; margin: 0; }
scale.talk highlight { background: none; box-shadow: none; }
scale.talk slider { min-width: 2px; min-height: 28px; margin: 0; border-radius: 1px; background: #f1f3f5; box-shadow: none; }
flowboxchild { padding: 0; }
.turn.here { background: #1d2a35; box-shadow: -8px 0 0 #1d2a35; }
.turn { border-radius: 8px; padding: 4px 8px 4px 0; }
.when:hover { background: none; color: #7fb3d4; }
.when { padding: 0; min-height: 24px; font-weight: 400; color: #8a95a1; font-feature-settings: "tnum"; }
.you { color: #7fb3d4; font-size: 13px; }
.others { color: #d8c48c; font-size: 13px; }
.recording { padding: 14px 18px; }
.recording-dot { color: #ff7a4d; }
.clock { font-size: 24px; font-feature-settings: "tnum"; }
button.finish { background: #ff7a4d; color: #0f1114; }
progressbar trough, progressbar progress { min-height: 4px; }
.deck { border-top: 1px solid #1d2126; }
.notes row { border-radius: 10px; margin: 0 6px 2px 6px; padding: 10px 12px; }
.notes row.here { background: #1d2126; }
.pane-edge { background: #1d2126; }
textview.note, textview.note text { background: transparent; font-size: 17px; }
/* not "small": every clamp has that class */
.fine { font-size: 13px; }
.key {
  font-size: 12px; padding: 2px 8px; border-radius: 5px;
  background: #262b31; color: #d0d7dd; box-shadow: 0 2px 0 #1d2126;
}
.used { color: #7fb3d4; }
row.adds .edit-icon { opacity: 0; }
.spoken-title label.title { font-family: "Literata", serif; font-size: 16px; }
.rank { font-size: 13px; color: #8a95a1; min-width: 14px; }
.drop-here { box-shadow: inset 0 2px 0 #7fb3d4; }

textview.field, textview.field text { background: transparent; }

.tour-title { font-size: 24px; font-weight: 700; }
.tour-body { font-size: 14px; line-height: 1.45; color: #a5aeb8; }
.example { background: #181b1f; border-radius: 12px; padding: 18px 20px; }
.example-name { font-size: 13px; color: #8a95a1; }
.example-text { font-size: 16px; line-height: 1.2; }
.example-text.before { color: #8a95a1; }
.selected-text { background: #29465a; color: #d0d7dd; padding: 2px 6px; border-radius: 4px; }
.spoken { background: #7fb3d4; color: #0f1114; border-radius: 16px 16px 4px 16px; padding: 10px 16px; font-size: 16px; }
.pip { min-width: 7px; min-height: 7px; border-radius: 4px; background: #333a42; }
.pip.on { background: #7fb3d4; }
"#;

/// What the pages share: where toasts go, and deletions waiting for theirs to pass.
pub struct Shell {
    pub toasts: adw::ToastOverlay,
    pending: RefCell<Option<Pending>>,
    /// Items gone from the screen that the daemon may still list.
    pub hidden: RefCell<HashSet<String>>,
}

struct Pending {
    toast: adw::Toast,
    job: Job,
}

/// What is left to do once the chance to undo has passed.
#[derive(Clone)]
pub enum Job {
    Daemon(String),
    Client(Call),
}

impl Job {
    pub async fn run(self) -> Reply {
        match self {
            Job::Daemon(path) => net::wait_for(path).await,
            Job::Client(call) => call.run().await,
        }
    }
}

impl Shell {
    pub fn new() -> Rc<Self> {
        Rc::new(Self {
            toasts: adw::ToastOverlay::new(),
            pending: RefCell::default(),
            hidden: RefCell::default(),
        })
    }

    pub fn say(&self, text: &str) {
        self.toasts.add_toast(adw::Toast::builder().title(text).timeout(3).build());
    }

    pub fn fail(&self, fault: &Fault) {
        self.say(&match fault {
            Fault::Down => s::DOWN_TITLE.to_string(),
            Fault::Old => s::OLD_TITLE.to_string(),
            Fault::TooLong => s::TOO_LONG.to_string(),
            Fault::NoClient => s::NO_CLIENT.to_string(),
            Fault::Refused(why) | Fault::Client(why) if why.is_empty() => s::NOT_SAVED.to_string(),
            Fault::Refused(why) | Fault::Client(why) => why.clone(),
        });
    }

    /// Something was removed and can be put back.
    pub fn undoable(&self, text: &str, undo: impl Fn() + 'static) {
        let toast = adw::Toast::builder().title(text).button_label(s::UNDO).timeout(6).build();
        toast.connect_button_clicked(move |_| undo());
        self.toasts.add_toast(toast);
    }

    /// Hide id now and do the job once the chance to undo has passed. redraw
    /// runs on every change to hidden.
    pub fn delete(self: &Rc<Self>, text: &str, id: &str, job: Job, redraw: impl Fn() + 'static) {
        let earlier = self.pending.borrow().as_ref().map(|p| p.toast.clone());
        if let Some(earlier) = earlier {
            earlier.dismiss();
        }
        self.hidden.borrow_mut().insert(id.to_string());
        let toast = adw::Toast::builder().title(text).button_label(s::UNDO).timeout(6).build();
        *self.pending.borrow_mut() = Some(Pending { toast: toast.clone(), job: job.clone() });
        let redraw = Rc::new(redraw);
        let undone = Rc::new(Cell::new(false));
        let (shell, u, r, i) = (Rc::downgrade(self), undone.clone(), redraw.clone(), id.to_string());
        toast.connect_button_clicked(move |_| {
            u.set(true);
            if let Some(shell) = shell.upgrade() {
                shell.pending.borrow_mut().take();
                shell.hidden.borrow_mut().remove(&i);
            }
            r();
        });
        let (shell, r, i) = (Rc::downgrade(self), redraw.clone(), id.to_string());
        toast.connect_dismissed(move |t| {
            let Some(shell) = shell.upgrade() else { return };
            if undone.get() {
                return;
            }
            let mine = shell.pending.borrow().as_ref().is_some_and(|p| p.toast == *t);
            if mine {
                shell.pending.borrow_mut().take();
            }
            let (r, i, job) = (r.clone(), i.clone(), job.clone());
            glib::spawn_future_local(async move {
                match job.run().await {
                    // Somebody else deleted it first, which is just as well.
                    Ok(_) | Err(Fault::Old) => {}
                    Err(Fault::Client(why)) if why.starts_with("No meeting ") || why.starts_with("No note ") => {}
                    Err(fault) => {
                        shell.hidden.borrow_mut().remove(&i);
                        shell.fail(&fault);
                        r();
                    }
                }
            });
        });
        self.toasts.add_toast(toast);
        redraw();
    }

    /// The deletion still waiting when the window closes.
    pub fn take_pending(&self) -> Option<Job> {
        self.pending.borrow_mut().take().map(|p| p.job)
    }
}

/// A page's content, or why there is none.
pub struct Slot {
    pub stack: gtk::Stack,
    fault: adw::Bin,
}

impl Slot {
    pub fn new(content: &impl IsA<gtk::Widget>) -> Self {
        let stack = gtk::Stack::builder().vexpand(true).build();
        let spinner = adw::Spinner::builder()
            .width_request(28)
            .height_request(28)
            .halign(gtk::Align::Center)
            .valign(gtk::Align::Center)
            .build();
        let fault = adw::Bin::new();
        stack.add_named(&spinner, Some("wait"));
        stack.add_named(content, Some("content"));
        stack.add_named(&fault, Some("fault"));
        Self { stack, fault }
    }

    /// Controls that mean nothing while there is no content.
    pub fn hide_with(&self, top: &impl IsA<gtk::Widget>) {
        let top = top.clone().upcast::<gtk::Widget>();
        self.stack.connect_visible_child_name_notify(move |s| {
            top.set_visible(s.visible_child_name().is_some_and(|n| n != "fault"));
        });
    }

    pub fn show(&self) {
        self.stack.set_visible_child_name("content");
    }

    pub fn is_shown(&self) -> bool {
        self.stack.visible_child_name().is_some_and(|n| n == "content")
    }

    pub fn fail(&self, fault: &Fault, retry: impl Fn() + 'static) {
        let retry = Rc::new(retry);
        let again = gtk::Button::builder().label(s::TRY_AGAIN).css_classes(["pill"]).halign(gtk::Align::Center).build();
        let r = retry.clone();
        again.connect_clicked(move |_| r());
        let buttons = gtk::Box::new(gtk::Orientation::Vertical, 12);
        let (icon, title, body) = match fault {
            Fault::Down => {
                let start = gtk::Button::builder()
                    .label(s::START)
                    .css_classes(["pill", "suggested-action"])
                    .halign(gtk::Align::Center)
                    .build();
                start.connect_clicked(move |b| {
                    b.set_sensitive(false);
                    start_daemon();
                    let (r, b) = (retry.clone(), b.clone());
                    glib::timeout_add_local_once(std::time::Duration::from_secs(2), move || {
                        b.set_sensitive(true);
                        r();
                    });
                });
                buttons.append(&start);
                ("microphone-disabled-symbolic", s::DOWN_TITLE, String::new())
            }
            Fault::Old => ("view-refresh-symbolic", s::OLD_TITLE, s::OLD_BODY.to_string()),
            Fault::TooLong => ("dialog-warning-symbolic", s::TOO_LONG, String::new()),
            Fault::Refused(why) => ("dialog-warning-symbolic", s::REFUSED_TITLE, why.clone()),
            Fault::NoClient => ("dialog-warning-symbolic", s::NO_CLIENT, String::new()),
            Fault::Client(why) => ("dialog-warning-symbolic", s::CLIENT_TITLE, why.clone()),
        };
        buttons.append(&again);
        let page = empty(icon, title, &body);
        page.set_child(Some(&buttons));
        self.fault.set_child(Some(&page));
        self.stack.set_visible_child_name("fault");
    }
}

/// Starting a service that runs already changes nothing.
pub fn start_daemon() {
    let _ = gio::Subprocess::newv(
        &["systemctl", "--user", "start", "gvoice.service"].map(std::ffi::OsStr::new),
        gio::SubprocessFlags::STDERR_SILENCE,
    );
}

/// From this width a page has two columns.
const TWO: f64 = 780.0;
/// The widest a page gets.
pub const PAGE: i32 = 1040;

/// Runs set(true) when the inside is at least this wide, and set(false) when it is not.
pub fn when_wide(inside: &impl IsA<gtk::Widget>, at: f64, set: impl Fn(bool) + 'static) -> adw::BreakpointBin {
    let bin = adw::BreakpointBin::builder().width_request(300).height_request(200).vexpand(true).child(inside).build();
    let wide = adw::Breakpoint::new(adw::BreakpointCondition::new_length(
        adw::BreakpointConditionLengthType::MinWidth,
        at,
        adw::LengthUnit::Px,
    ));
    let set = Rc::new(set);
    let s = set.clone();
    wide.connect_apply(move |_| s(true));
    wide.connect_unapply(move |_| set(false));
    bin.add_breakpoint(wide);
    bin
}

/// A page of groups: two columns side by side with a part under both, or all of it in one.
pub struct Columns {
    pub root: adw::BreakpointBin,
    pub top: gtk::Box,
    pub left: gtk::Box,
    pub right: gtk::Box,
    pub below: gtk::Box,
    /// Only tell of changes while somebody holds them.
    _parts: Vec<gio::ListModel>,
}

impl Columns {
    pub fn new() -> Self {
        let column = || gtk::Box::new(gtk::Orientation::Vertical, 32);
        let (top, left, right, below) = (column(), column(), column(), column());
        let pair = gtk::Box::new(gtk::Orientation::Vertical, 32);
        pair.append(&left);
        pair.append(&right);
        let all = column();
        all.append(&top);
        all.append(&pair);
        all.append(&below);
        let watch = |part: &gtk::Box| {
            // An empty part must not leave its gap behind.
            part.set_visible(false);
            let p = part.clone();
            let inside = part.observe_children();
            inside.connect_items_changed(move |list, _, _, _| p.set_visible(list.n_items() > 0));
            inside
        };
        let parts = [&top, &left, &right, &below].map(watch).to_vec();
        let root = when_wide(&scroller(&all, PAGE), TWO, move |wide| {
            pair.set_orientation(if wide { gtk::Orientation::Horizontal } else { gtk::Orientation::Vertical });
            pair.set_homogeneous(wide);
        });
        Self { root, top, left, right, below, _parts: parts }
    }

    pub fn clear(&self) {
        for part in [&self.top, &self.left, &self.right, &self.below] {
            clear(part);
        }
    }
}

/// The last row of a list that can grow.
pub fn add_row(title: &str, on_add: impl Fn(&adw::ButtonRow) + 'static) -> adw::ButtonRow {
    let row = adw::ButtonRow::builder().title(title).start_icon_name("list-add-symbolic").build();
    row.connect_activated(on_add);
    row
}

/// Adds to the list it stands above.
pub fn add_button(title: &str, on_add: impl Fn(&gtk::Button) + 'static) -> gtk::Button {
    let face = adw::ButtonContent::builder().icon_name("list-add-symbolic").label(title).build();
    let b = gtk::Button::builder().child(&face).valign(gtk::Align::Center).build();
    b.connect_clicked(on_add);
    b
}

/// Buttons that show up with the pointer or the keyboard.
pub fn acts() -> gtk::Box {
    gtk::Box::builder().spacing(2).valign(gtk::Align::Center).css_classes(["acts"]).build()
}

/// Nothing was said yet, and the key that changes it.
pub fn nothing_said() -> adw::StatusPage {
    let page = empty("audio-input-microphone-symbolic", s::HISTORY_EMPTY, "");
    let slot = page.clone();
    glib::spawn_future_local(async move {
        let binds = gio::spawn_blocking(keys::find).await.unwrap_or_default();
        if let Some(combo) = keys::of(&binds, &["voice key", "voice toggle"]) {
            let caps = keys::caps(combo);
            caps.set_halign(gtk::Align::Center);
            slot.set_child(Some(&caps));
        }
    });
    page
}

pub fn empty(icon: &str, title: &str, body: &str) -> adw::StatusPage {
    adw::StatusPage::builder()
        .icon_name(icon)
        .title(glib::markup_escape_text(title))
        .description(glib::markup_escape_text(body))
        .css_classes(["compact"])
        .vexpand(true)
        .build()
}

pub fn scroller(child: &impl IsA<gtk::Widget>, width: i32) -> gtk::ScrolledWindow {
    scroller_with(child, width, 20)
}

/// Rows with a padding of their own ask for that much less at the sides.
pub fn scroller_with(child: &impl IsA<gtk::Widget>, width: i32, side: i32) -> gtk::ScrolledWindow {
    let clamp = adw::Clamp::builder().maximum_size(width).tightening_threshold(width).child(child).build();
    clamp.set_margin_start(side);
    clamp.set_margin_end(side);
    clamp.set_margin_top(12);
    clamp.set_margin_bottom(48);
    gtk::ScrolledWindow::builder().hscrollbar_policy(gtk::PolicyType::Never).vexpand(true).child(&clamp).build()
}

pub fn label(text: &str, classes: &[&str]) -> gtk::Label {
    gtk::Label::builder()
        .label(text)
        .xalign(0.0)
        .wrap(true)
        .wrap_mode(gtk::pango::WrapMode::WordChar)
        .css_classes(classes.to_vec())
        .build()
}

/// Empty a page before it is drawn again. Focus is let go first: it would jump
/// to the first button and take the scroll position with it.
pub fn clear(b: &gtk::Box) {
    if let Some(root) = b.root() {
        if root.focus().is_some_and(|f| f.is_ancestor(b)) {
            root.set_focus(None::<&gtk::Widget>);
        }
    }
    while let Some(c) = b.first_child() {
        b.remove(&c);
    }
}

pub fn icon_button(icon: &str, tip: &str) -> gtk::Button {
    let b = gtk::Button::builder()
        .icon_name(icon)
        .tooltip_text(tip)
        .valign(gtk::Align::Center)
        .css_classes(["flat"])
        .build();
    b.update_property(&[gtk::accessible::Property::Label(tip)]);
    b
}

/// Out of one thing and back to all of them. Named, as the title bar may have an arrow too.
pub fn back_button(to: &str) -> gtk::Button {
    let inside = adw::ButtonContent::builder().icon_name("go-previous-symbolic").label(to).build();
    gtk::Button::builder().child(&inside).valign(gtk::Align::Center).css_classes(["flat"]).build()
}

pub fn toggles(choices: &[(&str, &str)], active: &str) -> adw::ToggleGroup {
    let group = adw::ToggleGroup::builder().valign(gtk::Align::Center).halign(gtk::Align::Start).build();
    group.add_css_class("round");
    for (name, label) in choices {
        group.add(adw::Toggle::builder().name(*name).label(*label).build());
    }
    group.set_active_name(Some(active));
    group
}

/// A title with its controls beside it, or under it when they do not fit, so a
/// choice never gets squeezed into "Pa...".
pub fn stacked_row(title: &str, subtitle: Option<&str>) -> (adw::PreferencesRow, adw::WrapBox) {
    let row = adw::PreferencesRow::builder().activatable(false).title(glib::markup_escape_text(title)).build();
    let controls = adw::WrapBox::builder()
        .child_spacing(16)
        .line_spacing(10)
        .justify(adw::JustifyMode::Spread)
        .justify_last_line(true)
        .margin_top(9)
        .margin_bottom(9)
        .margin_start(12)
        .margin_end(12)
        .build();
    let labels = gtk::Box::new(gtk::Orientation::Vertical, 2);
    labels.set_valign(gtk::Align::Center);
    let name = label(title, &["title"]);
    name.set_wrap(false);
    labels.append(&name);
    if let Some(sub) = subtitle {
        labels.append(&label(sub, &["quiet", "fine"]));
    }
    controls.append(&labels);
    row.set_child(Some(&controls));
    (row, controls)
}

/// A slider that reports once the hand rests.
pub fn slider(
    value: f64,
    (from, to, step): (f64, f64, f64),
    class: &str,
    show: fn(f64) -> String,
    on_change: impl Fn(f64) + 'static,
) -> gtk::Box {
    let scale = gtk::Scale::with_range(gtk::Orientation::Horizontal, from, to, step);
    scale.set_value(value);
    scale.set_width_request(150);
    scale.set_hexpand(true);
    scale.set_draw_value(false);
    let shown = gtk::Label::new(Some(&show(value)));
    shown.set_width_chars(6);
    shown.set_xalign(1.0);
    if !class.is_empty() {
        scale.add_css_class(class);
        shown.add_css_class(&format!("fate-{class}"));
    }
    let text = shown.clone();
    let pending: Rc<RefCell<Option<glib::SourceId>>> = Rc::default();
    let on_change = Rc::new(on_change);
    scale.connect_value_changed(move |sc| {
        let v = (sc.value() / step).round() * step;
        text.set_text(&show(v));
        if let Some(id) = pending.borrow_mut().take() {
            id.remove();
        }
        let (on_change, p) = (on_change.clone(), pending.clone());
        *pending.borrow_mut() = Some(glib::timeout_add_local_once(std::time::Duration::from_millis(250), move || {
            p.borrow_mut().take();
            on_change(v);
        }));
    });
    let b = gtk::Box::new(gtk::Orientation::Horizontal, 8);
    b.set_valign(gtk::Align::Center);
    b.append(&scale);
    b.append(&shown);
    b
}

/// A small form over the window. Save hands the texts to on_save, in order.
/// The last field takes several lines when long is set.
pub fn form(
    over: &impl IsA<gtk::Widget>,
    title: &str,
    action: &str,
    fields: &[(&str, &str)],
    long: bool,
    on_save: impl Fn(Vec<String>) + 'static,
) {
    let dialog = adw::Dialog::builder().title(title).content_width(460).build();
    let body = gtk::Box::new(gtk::Orientation::Vertical, 14);
    body.set_margin_top(6);
    body.set_margin_bottom(20);
    body.set_margin_start(18);
    body.set_margin_end(18);
    let save = gtk::Button::builder().label(action).css_classes(["suggested-action", "pill"]).build();
    save.set_halign(gtk::Align::Center);
    let mut reads: Vec<Rc<dyn Fn() -> String>> = Vec::new();
    let check: Rc<RefCell<Option<Rc<dyn Fn()>>>> = Rc::default();
    let poke = {
        let check = check.clone();
        move || {
            let f = check.borrow().clone();
            if let Some(f) = f {
                f()
            }
        }
    };
    let list = gtk::ListBox::builder().selection_mode(gtk::SelectionMode::None).css_classes(["boxed-list"]).build();
    body.append(&list);
    for (i, (name, text)) in fields.iter().enumerate() {
        if long && i == fields.len() - 1 {
            let view = gtk::TextView::builder()
                .wrap_mode(gtk::WrapMode::WordChar)
                .top_margin(12)
                .bottom_margin(12)
                .left_margin(12)
                .right_margin(12)
                .accepts_tab(false)
                .css_classes(["field"])
                .build();
            view.buffer().set_text(text);
            view.update_property(&[gtk::accessible::Property::Label(name)]);
            let p = poke.clone();
            view.buffer().connect_changed(move |_| p());
            let frame = gtk::ScrolledWindow::builder()
                .child(&view)
                .min_content_height(130)
                .max_content_height(260)
                .propagate_natural_height(true)
                .css_classes(["card"])
                .overflow(gtk::Overflow::Hidden)
                .build();
            let part = gtk::Box::new(gtk::Orientation::Vertical, 8);
            part.append(&label(name, &["quiet", "fine"]));
            part.append(&frame);
            body.append(&part);
            let b = view.buffer();
            reads.push(Rc::new(move || b.text(&b.start_iter(), &b.end_iter(), false).to_string()));
        } else {
            let row = adw::EntryRow::builder().title(*name).text(*text).build();
            let p = poke.clone();
            row.connect_changed(move |_| p());
            let press = save.clone();
            row.connect_entry_activated(move |_| {
                if press.is_sensitive() {
                    press.emit_clicked();
                }
            });
            list.append(&row);
            reads.push(Rc::new(move || row.text().to_string()));
        }
    }
    body.append(&save);
    let reads = Rc::new(reads);
    let (r, b) = (reads.clone(), save.clone());
    *check.borrow_mut() = Some(Rc::new(move || b.set_sensitive(r.iter().all(|f| !f().trim().is_empty()))));
    poke();
    let d = dialog.clone();
    save.connect_clicked(move |_| {
        on_save(reads.iter().map(|f| f()).collect());
        d.close();
    });
    let view = adw::ToolbarView::new();
    view.add_top_bar(&adw::HeaderBar::new());
    view.set_content(Some(&body));
    dialog.set_child(Some(&view));
    dialog.present(Some(over));
}
