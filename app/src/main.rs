//! Voice: what you said, what it learned, and how dictation behaves.

mod chart;
mod commands;
mod day;
mod engine;
mod history;
mod keys;
mod languages;
mod meeting;
mod meetings;
mod merge;
mod net;
mod player;
mod scratchpad;
mod settings;
mod sound;
mod speech;
mod store;
mod strip;
mod strings;
mod tour;
mod ui;
mod words;

use adw::prelude::*;
use gtk::{gio, glib};
use std::cell::{Cell, RefCell};
use std::rc::Rc;
use std::time::Duration;
use strings as s;

const APP_ID: &str = "dk.marcusbandit.Voice";
/// Below this the sidebar is a page of its own.
const NARROW: f64 = 760.0;

pub trait Page {
    /// Ask the daemon again and redraw what changed.
    fn refresh(self: Rc<Self>);

    /// What the page keeps in the title bar.
    fn tools(&self) -> Option<gtk::Widget> {
        None
    }
}

struct Tab {
    name: &'static str,
    title: &'static str,
    page: Rc<dyn Page>,
}

struct App {
    shell: Rc<ui::Shell>,
    sound: Rc<sound::Sound>,
    tabs: Vec<Tab>,
    at: Cell<usize>,
    list: gtk::ListBox,
    split: adw::NavigationSplitView,
    content: adw::NavigationPage,
    title: gtk::Label,
    stack: gtk::Stack,
    /// Every page's tools; only those of the open page show.
    tools: gtk::Stack,
    state: State,
    /// The app, or the tour over it.
    whole: gtk::Stack,
    tour: adw::Bin,
    /// The daemon's phase at the last look; None when it did not answer.
    phase: RefCell<Option<String>>,
    asking: Cell<bool>,
    /// The first look only learns where things stand.
    looked: Cell<bool>,
}

impl App {
    fn go(self: &Rc<Self>, i: usize) {
        self.at.set(i);
        let tab = &self.tabs[i];
        self.stack.set_visible_child_name(tab.name);
        self.tools.set_visible_child_name(tab.name);
        self.title.set_label(tab.title);
        self.content.set_title(tab.title);
        self.split.set_show_content(true);
        tab.page.clone().refresh();
        self.look();
    }

    fn go_to(self: &Rc<Self>, name: &str) {
        if let Some(i) = self.tabs.iter().position(|t| t.name == name) {
            self.list.select_row(self.list.row_at_index(i as i32).as_ref());
            self.go(i);
        }
    }

    fn open_tour(self: &Rc<Self>, kind: store::Tour) {
        let app = Rc::downgrade(self);
        let tour = tour::open(kind, &self.sound, move || {
            if let Some(app) = app.upgrade() {
                app.whole.set_visible_child_name("app");
                app.go(app.at.get());
            }
        });
        self.tour.set_child(Some(&tour));
        self.whole.set_visible_child_name("tour");
    }

    /// What the daemon is doing, and what is playing when that is on screen.
    fn look(self: &Rc<Self>) {
        let on_tour = self.whole.visible_child_name().is_some_and(|n| n == "tour");
        let app = self.clone();
        if on_tour || self.tabs[self.at.get()].name == "settings" {
            if !self.sound.is_asking() {
                self.sound.refresh(move |phase| app.heard(phase));
            }
        } else if !self.asking.replace(true) {
            net::ask("/status", move |got| {
                app.asking.set(false);
                app.heard(got.ok().map(|v| v["phase"].as_str().unwrap_or("idle").to_string()));
            });
        }
    }

    fn heard(self: &Rc<Self>, phase: Option<String>) {
        self.state.show(phase.as_deref());
        let before = self.phase.replace(phase.clone());
        // Came, went, or just finished a dictation: the page may be out of date.
        let changed = before.is_some() != phase.is_some() || (before != phase && phase.as_deref() == Some("idle"));
        if self.looked.replace(true) && changed {
            self.tabs[self.at.get()].page.clone().refresh();
        }
    }
}

/// What dictation is doing, at the foot of the sidebar on every page.
struct State {
    root: gtk::Box,
    lamp: gtk::Box,
    text: gtk::Label,
    /// The key to dictate with, while it would do something.
    key: adw::Bin,
    start: gtk::Button,
}

impl State {
    fn new() -> Self {
        let lamp = gtk::Box::builder().css_classes(["lamp"]).valign(gtk::Align::Center).build();
        let text = gtk::Label::builder().xalign(0.0).hexpand(true).build();
        let key = adw::Bin::new();
        let start = gtk::Button::builder().label(s::START_SHORT).valign(gtk::Align::Center).visible(false).build();
        start.connect_clicked(|_| ui::start_daemon());
        let root = gtk::Box::builder().spacing(10).css_classes(["state"]).build();
        root.append(&lamp);
        root.append(&text);
        root.append(&key);
        root.append(&start);
        let slot = key.clone();
        glib::spawn_future_local(async move {
            let binds = gio::spawn_blocking(keys::find).await.unwrap_or_default();
            if let Some(combo) = keys::of(&binds, &["voice key", "voice toggle"]) {
                slot.set_child(Some(&keys::caps(combo)));
            }
        });
        Self { root, lamp, text, key, start }
    }

    fn show(&self, phase: Option<&str>) {
        let (text, class) = match phase {
            None => (s::NOT_RUNNING, "off"),
            Some("listening") => (s::LISTENING, "busy"),
            Some("processing") => (s::TRANSCRIBING, "busy"),
            Some("typing") => (s::TYPING, "busy"),
            Some(_) => (s::READY, "ready"),
        };
        self.text.set_label(text);
        self.lamp.set_css_classes(&["lamp", class]);
        self.key.set_visible(class == "ready");
        self.start.set_visible(phase.is_none());
    }
}

/// The chart of the statistics page, as an icon. No icon theme has it.
fn bars() -> gtk::Box {
    let b = gtk::Box::builder().spacing(2).width_request(16).valign(gtk::Align::Center).halign(gtk::Align::Center).build();
    for h in [6, 14, 10, 4] {
        b.append(&gtk::Box::builder().css_classes(["bar"]).height_request(h).valign(gtk::Align::Center).build());
    }
    b
}

fn sidebar_row(title: &str, icon: &str) -> gtk::ListBoxRow {
    let b = gtk::Box::new(gtk::Orientation::Horizontal, 12);
    b.set_margin_top(10);
    b.set_margin_bottom(10);
    b.set_margin_start(6);
    if icon.is_empty() {
        b.append(&bars());
    } else {
        b.append(&gtk::Image::from_icon_name(icon));
    }
    b.append(&gtk::Label::builder().label(title).xalign(0.0).build());
    let row = gtk::ListBoxRow::builder().child(&b).build();
    row.update_property(&[gtk::accessible::Property::Label(title)]);
    row
}

/// A note could not be saved: the text only lives in this window.
fn ask_to_close(window: &adw::ApplicationWindow, let_go: Rc<Cell<bool>>) {
    let ask = adw::AlertDialog::new(Some(s::UNSAVED_TITLE), None);
    ask.add_responses(&[("keep", s::KEEP_OPEN), ("close", s::CLOSE_ANYWAY)]);
    ask.set_response_appearance("close", adw::ResponseAppearance::Destructive);
    ask.set_default_response(Some("keep"));
    ask.set_close_response("keep");
    let w = window.clone();
    ask.connect_response(Some("close"), move |_, _| {
        let_go.set(true);
        w.close();
    });
    ask.present(Some(window));
}

fn build(app: &adw::Application) {
    if let Some(w) = app.active_window() {
        w.present();
        return;
    }
    adw::StyleManager::default().set_color_scheme(adw::ColorScheme::ForceDark);
    store::bring_fonts();
    let css = gtk::CssProvider::new();
    css.load_from_string(ui::CSS);
    gtk::style_context_add_provider_for_display(
        &gtk::gdk::Display::default().unwrap(),
        &css,
        gtk::STYLE_PROVIDER_PRIORITY_APPLICATION,
    );

    let shell = ui::Shell::new();
    let sound = sound::Sound::new();
    let stack = gtk::Stack::builder().transition_type(gtk::StackTransitionType::Crossfade).transition_duration(120).build();
    let list = gtk::ListBox::builder().css_classes(["navigation-sidebar"]).build();

    let speech = speech::Speech::new();
    let history = history::History::new(&shell);
    let meetings = meetings::Meetings::new(&shell);
    let pad = scratchpad::Scratchpad::new(&shell);
    let words = words::Words::new(&shell);
    let commands = commands::Commands::new(&shell);
    let settings = settings::Settings::new(&sound);
    let mut tabs = Vec::new();
    let made: [(&str, &str, &str, &gtk::Box, Rc<dyn Page>); 7] = [
        ("history", s::HISTORY, "document-open-recent-symbolic", &history.root, history.clone()),
        ("scratchpad", s::SCRATCHPAD, "accessories-text-editor-symbolic", &pad.root, pad.clone()),
        ("meetings", s::MEETINGS, "system-users-symbolic", &meetings.root, meetings.clone()),
        ("speech", s::SPEECH, "", &speech.root, speech.clone()),
        ("words", s::WORDS, "accessories-dictionary-symbolic", &words.root, words.clone()),
        ("commands", s::COMMANDS, "utilities-terminal-symbolic", &commands.root, commands.clone()),
        ("settings", s::SETTINGS, "emblem-system-symbolic", &settings.root, settings.clone()),
    ];
    let tools = gtk::Stack::builder().hhomogeneous(false).vhomogeneous(false).valign(gtk::Align::Center).build();
    for (name, title, icon, root, page) in made {
        stack.add_named(root, Some(name));
        list.append(&sidebar_row(title, icon));
        // In a frame: a stack turns to another page when the one it shows hides itself.
        tools.add_named(&adw::Bin::builder().child(&page.tools().unwrap_or_else(|| gtk::Box::default().upcast())).build(), Some(name));
        tabs.push(Tab { name, title, page });
    }
    // What was said above, how it is done below.
    list.set_header_func(|row, _| {
        let gap = (row.index() == 4).then(|| gtk::Box::builder().height_request(20).build());
        row.set_header(gap.as_ref());
    });

    let help = gtk::Button::builder().icon_name("help-about-symbolic").tooltip_text(s::TOUR).build();
    let name = gtk::Label::builder().label(s::APP).css_classes(["page-title"]).margin_start(8).build();
    let header = adw::HeaderBar::builder().title_widget(&adw::Bin::new()).show_end_title_buttons(false).build();
    header.pack_start(&name);
    header.pack_end(&help);
    let state = State::new();
    let side = adw::ToolbarView::new();
    side.add_top_bar(&header);
    side.set_content(Some(&gtk::ScrolledWindow::builder().hscrollbar_policy(gtk::PolicyType::Never).child(&list).build()));
    side.add_bottom_bar(&state.root);
    let side = adw::NavigationPage::builder().title(s::APP).tag("sidebar").child(&side).build();

    let title = gtk::Label::builder().label(s::HISTORY).css_classes(["page-title"]).margin_start(14).build();
    let bar = adw::HeaderBar::builder().title_widget(&adw::Bin::new()).build();
    bar.pack_start(&title);
    // The tools sit beside the title, or on a line of their own in a narrow window.
    let beside = adw::Bin::new();
    beside.set_margin_end(8);
    bar.pack_end(&beside);
    let under = adw::Bin::new();
    under.add_css_class("tools-line");
    beside.set_child(Some(&tools));
    let view = adw::ToolbarView::new();
    view.add_top_bar(&bar);
    view.add_top_bar(&under);
    view.set_content(Some(&stack));
    let content = adw::NavigationPage::builder().title(s::HISTORY).tag("content").child(&view).build();

    let split = adw::NavigationSplitView::builder()
        .sidebar(&side)
        .content(&content)
        .min_sidebar_width(224.0)
        .max_sidebar_width(224.0)
        .show_content(true)
        .build();
    let whole = gtk::Stack::builder().transition_type(gtk::StackTransitionType::Crossfade).build();
    let tour = adw::Bin::new();
    whole.add_named(&split, Some("app"));
    whole.add_named(&tour, Some("tour"));
    shell.toasts.set_child(Some(&whole));

    let window = adw::ApplicationWindow::builder()
        .application(app)
        .title(s::APP)
        .default_width(1060)
        .default_height(820)
        .width_request(360)
        .height_request(400)
        .content(&shell.toasts)
        .build();
    let narrow = adw::Breakpoint::new(adw::BreakpointCondition::new_length(
        adw::BreakpointConditionLengthType::MaxWidth,
        NARROW,
        adw::LengthUnit::Px,
    ));
    narrow.add_setter(&split, "collapsed", Some(&true.to_value()));
    let (b, u, tl) = (beside.clone(), under.clone(), tools.clone());
    narrow.connect_apply(move |_| {
        b.set_child(None::<&gtk::Widget>);
        u.set_child(Some(&tl));
    });
    let tl = tools.clone();
    narrow.connect_unapply(move |_| {
        under.set_child(None::<&gtk::Widget>);
        beside.set_child(Some(&tl));
    });
    window.add_breakpoint(narrow);

    let me = Rc::new(App {
        shell,
        sound,
        tabs,
        at: Cell::new(0),
        list,
        split,
        content,
        title,
        stack,
        tools,
        state,
        whole,
        tour,
        phase: RefCell::default(),
        asking: Cell::new(false),
        looked: Cell::new(false),
    });

    let m = me.clone();
    me.list.connect_row_activated(move |_, row| m.go(row.index() as usize));
    // Tab walks the rows and takes the highlight along; give it back to the page that is open.
    let left = gtk::EventControllerFocus::new();
    let m = Rc::downgrade(&me);
    left.connect_leave(move |_| {
        if let Some(m) = m.upgrade() {
            m.list.select_row(m.list.row_at_index(m.at.get() as i32).as_ref());
        }
    });
    me.list.add_controller(left);
    let m = me.clone();
    help.connect_clicked(move |_| m.open_tour(store::Tour::Full));

    // Also reachable from outside: gapplication action dk.marcusbandit.Voice page "'words'"
    let open = gio::SimpleAction::new("page", Some(glib::VariantTy::STRING));
    let m = me.clone();
    open.connect_activate(move |_, name| m.go_to(name.and_then(|n| n.str()).unwrap_or_default()));
    app.add_action(&open);
    for (i, t) in me.tabs.iter().enumerate() {
        app.set_accels_for_action(&format!("app.page('{}')", t.name), &[&format!("<Control>{}", i + 1)]);
    }
    let find = gio::SimpleAction::new("find", None);
    let (m, h, mt, p, w) = (me.clone(), history.clone(), meetings.clone(), pad.clone(), words.clone());
    find.connect_activate(move |_, _| match m.tabs[m.at.get()].name {
        "meetings" => mt.focus_search(),
        "scratchpad" => p.focus_search(),
        "words" => w.focus_search(),
        _ => {
            m.go_to("history");
            h.search.grab_focus();
        }
    });
    app.add_action(&find);
    app.set_accels_for_action("app.find", &["<Control>f"]);
    let note = gio::SimpleAction::new("new-note", None);
    let (m, p) = (me.clone(), pad.clone());
    note.connect_activate(move |_, _| {
        m.go_to("scratchpad");
        p.new_note();
    });
    app.add_action(&note);
    app.set_accels_for_action("app.new-note", &["<Control>n"]);

    let (m, a, h) = (me.clone(), app.clone(), history);
    let (saving, let_go) = (Rc::new(Cell::new(false)), Rc::new(Cell::new(false)));
    window.connect_close_request(move |w| {
        if pad.has_unsaved() && !let_go.get() {
            if !saving.replace(true) {
                let (w, saving, let_go) = (w.clone(), saving.clone(), let_go.clone());
                pad.save_all(move |fine| {
                    saving.set(false);
                    if fine { w.close() } else { ask_to_close(&w, let_go) }
                });
            }
            return glib::Propagation::Stop;
        }
        h.stop();
        meetings.stop();
        if let Some(job) = m.shell.take_pending() {
            // The window goes now; the app waits for the last deletion.
            let hold = a.hold();
            glib::spawn_future_local(async move {
                let _ = job.run().await;
                drop(hold);
            });
        }
        glib::Propagation::Proceed
    });

    me.list.select_row(me.list.row_at_index(0).as_ref());
    match store::tour() {
        store::Tour::Seen => {}
        kind => {
            // The new screens are offered once, whether or not they are read.
            if kind != store::Tour::Full {
                store::tour_seen();
            }
            me.open_tour(kind);
        }
    }
    me.go(0);
    let m = me.clone();
    glib::timeout_add_local(Duration::from_millis(1500), move || {
        m.look();
        glib::ControlFlow::Continue
    });
    window.present();
}

fn main() -> glib::ExitCode {
    let app = adw::Application::builder().application_id(APP_ID).build();
    app.connect_activate(build);
    app.run()
}
