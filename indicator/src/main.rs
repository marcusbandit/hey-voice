//! The pill at the bottom of the screen while dictation is on: your voice as it
//! is heard, the language, and a way out. It only follows the daemon's event
//! socket, so a desktop shell can draw its own instead.

mod strings;
mod wave;

use gtk::prelude::*;
use gtk::{cairo, gdk, gio, glib};
use gtk4_layer_shell::{Edge, KeyboardMode, Layer, LayerShell};
use serde_json::Value;
use std::cell::{Cell, RefCell};
use std::path::PathBuf;
use std::rc::Rc;
use std::time::Duration;
use strings as s;
use wave::{Mood, Wave};

const CSS: &str = r#"
window.voice { background: transparent; }
.pill {
  background: #0f1114; color: #f1f3f5; border-radius: 22px; min-height: 44px; padding: 0 8px 0 18px;
  box-shadow: inset 0 0 0 1px #262b31; font-size: 14px;
}
.lang { color: #8a95a1; font-size: 12px; font-weight: 600; }
.pill button { min-height: 28px; min-width: 28px; padding: 0; border-radius: 14px; border: none; box-shadow: none;
  background: transparent; color: #8a95a1; }
.pill button:hover { background: #262b31; color: #f1f3f5; }
.pill button.word { padding: 0 12px; background: #29465a; color: #d0e4f2; }
.pill button.word:hover { background: #355a73; }
"#;

/// How long a line of text stays, and a cancelled dictation that can come back.
const NOTE: Duration = Duration::from_secs(4);
const OFFER: Duration = Duration::from_secs(8);
const GONE: Duration = Duration::from_millis(2500);

fn socket() -> PathBuf {
    let home = PathBuf::from(std::env::var_os("HOME").unwrap_or_default());
    std::env::var_os("GVOICE_HOME").map(PathBuf::from).unwrap_or_else(|| home.join(".local/share/gvoice")).join("events.sock")
}

/// The client beside this program, or the one on PATH.
fn voice(arguments: &[&str]) {
    let beside = std::env::current_exe().ok().map(|p| p.with_file_name("voice")).filter(|p| p.is_file());
    let client = beside.unwrap_or_else(|| "voice".into());
    let argv: Vec<_> = std::iter::once(client.as_os_str()).chain(arguments.iter().map(std::ffi::OsStr::new)).collect();
    if let Err(e) = gio::Subprocess::newv(&argv, gio::SubprocessFlags::NONE) {
        eprintln!("voice did not start: {e}");
    }
}

struct Pill {
    window: gtk::Window,
    wave: Wave,
    lang: gtk::Label,
    words: gtk::Label,
    cancel: gtk::Button,
    restore: gtk::Button,
    phase: RefCell<String>,
    /// Ends the line of text on show. A newer one replaces it.
    timer: RefCell<Option<glib::SourceId>>,
    noting: Cell<bool>,
}

impl Pill {
    fn new() -> Rc<Self> {
        let window = gtk::Window::builder().css_classes(["voice"]).decorated(false).resizable(false).build();
        if gtk4_layer_shell::is_supported() {
            window.init_layer_shell();
            window.set_namespace(Some("voice"));
            window.set_layer(Layer::Overlay);
            window.set_anchor(Edge::Bottom, true);
            window.set_margin(Edge::Bottom, 40);
            window.set_keyboard_mode(KeyboardMode::None);
        }
        let row = gtk::Box::builder().spacing(12).css_classes(["pill"]).build();
        let wave = Wave::new();
        let lang = gtk::Label::builder().css_classes(["lang"]).build();
        let words = gtk::Label::builder().margin_end(10).build();
        let cancel = gtk::Button::builder().icon_name("window-close-symbolic").tooltip_text(s::CANCEL).valign(gtk::Align::Center).build();
        cancel.connect_clicked(|_| voice(&["cancel", "--from", "indicator"]));
        let restore = gtk::Button::builder().label(s::RESTORE).css_classes(["word"]).valign(gtk::Align::Center).build();
        restore.connect_clicked(|_| voice(&["restore"]));
        row.append(&wave.area);
        row.append(&lang);
        row.append(&words);
        row.append(&restore);
        row.append(&cancel);
        window.set_child(Some(&row));
        let pill = Rc::new(Self {
            window,
            wave,
            lang,
            words,
            cancel,
            restore,
            phase: RefCell::new("idle".into()),
            timer: RefCell::default(),
            noting: Cell::new(false),
        });
        let weak = Rc::downgrade(&pill);
        pill.wave.area.add_tick_callback(move |_, _| {
            if let Some(p) = weak.upgrade() {
                p.click_through();
            }
            glib::ControlFlow::Continue
        });
        pill
    }

    /// Clicks reach what is under the pill, except on its buttons.
    fn click_through(&self) {
        let Some(surface) = self.window.surface() else { return };
        let region = cairo::Region::create();
        for b in [&self.cancel, &self.restore] {
            if let Some(r) = b.is_mapped().then(|| b.compute_bounds(&self.window)).flatten() {
                let r = cairo::RectangleInt::new(r.x() as i32, r.y() as i32, r.width().ceil() as i32, r.height().ceil() as i32);
                let _ = region.union_rectangle(&r);
            }
        }
        surface.set_input_region(Some(&region));
    }

    fn hear(self: &Rc<Self>, msg: &Value) {
        let phase = msg["phase"].as_str().unwrap_or("idle").to_string();
        let live = phase != "idle";
        if *self.phase.borrow() != phase {
            if phase == "listening" {
                self.wave.clear();
            }
            if live {
                self.quiet();
            }
            self.wave.set_mood(match phase.as_str() {
                "listening" => Mood::Hearing,
                "idle" => Mood::Still,
                _ => Mood::Thinking,
            });
            self.phase.replace(phase.clone());
        }
        if phase == "listening" {
            self.wave.push(msg["level"].as_f64().unwrap_or(0.0));
        }
        self.lang.set_label(&tag(msg["lang"].as_str().unwrap_or_default()));
        let can_cancel = msg["cancel"] == true && msg["restoring"] != true;
        self.cancel.set_visible(can_cancel && matches!(phase.as_str(), "listening" | "processing"));
        if let Some(note) = msg["notice"].as_str().map(str::trim).filter(|n| !n.is_empty()) {
            self.say(note, false, NOTE);
        } else if msg["cancelled"] == true && !live {
            let kept = msg["kept"] == true && msg["restore"] == true;
            let text = if msg["typed"] == true { s::PARTLY_TYPED } else { s::CANCELLED };
            self.say(text, kept, if kept { OFFER } else { GONE });
        }
        self.arrange();
    }

    fn say(self: &Rc<Self>, text: &str, offer: bool, time: Duration) {
        self.quiet();
        self.words.set_label(text);
        self.restore.set_visible(offer);
        self.noting.set(true);
        let pill = self.clone();
        *self.timer.borrow_mut() = Some(glib::timeout_add_local_once(time, move || {
            pill.timer.borrow_mut().take();
            pill.quiet();
            pill.arrange();
        }));
    }

    fn quiet(&self) {
        if let Some(t) = self.timer.borrow_mut().take() {
            t.remove();
        }
        self.noting.set(false);
        self.restore.set_visible(false);
    }

    fn arrange(&self) {
        let live = *self.phase.borrow() != "idle";
        let noting = self.noting.get();
        self.wave.area.set_visible(live && !noting);
        self.lang.set_visible(live && !noting && !self.lang.label().is_empty());
        self.words.set_visible(noting);
        // Shown and hidden, never destroyed: mapping a new surface costs a frame or two.
        self.window.set_visible(live || noting);
    }

    fn gone(&self) {
        self.quiet();
        self.phase.replace("idle".into());
        self.wave.set_mood(Mood::Still);
        self.arrange();
    }
}

/// en-GB as EN. Nothing for auto, which is no language.
fn tag(lang: &str) -> String {
    if lang == "auto" { String::new() } else { lang.split('-').next().unwrap_or_default().to_uppercase() }
}

/// Follow the daemon for as long as this runs, across its restarts.
async fn follow(pill: Rc<Pill>) {
    loop {
        let address = gio::UnixSocketAddress::new(&socket());
        if let Ok(link) = gio::SocketClient::new().connect_future(&address).await {
            let lines = gio::DataInputStream::new(&link.input_stream());
            while let Ok(line) = lines.read_line_utf8_future(glib::Priority::DEFAULT).await {
                let Some(line) = line else { break };
                if let Ok(msg) = serde_json::from_str::<Value>(&line) {
                    pill.hear(&msg);
                }
            }
            pill.gone();
        }
        glib::timeout_future(Duration::from_secs(2)).await;
    }
}

fn main() -> glib::ExitCode {
    let app = gtk::Application::builder().application_id("dk.marcusbandit.Voice.Indicator").build();
    app.connect_activate(|app| {
        if !app.windows().is_empty() {
            return;
        }
        let css = gtk::CssProvider::new();
        css.load_from_string(CSS);
        gtk::style_context_add_provider_for_display(
            &gdk::Display::default().expect("a display"),
            &css,
            gtk::STYLE_PROVIDER_PRIORITY_APPLICATION,
        );
        let pill = Pill::new();
        pill.window.set_application(Some(app));
        glib::spawn_future_local(follow(pill));
    });
    app.run()
}

#[cfg(test)]
mod tests {
    use super::tag;

    #[test]
    fn languages_are_two_letters() {
        assert_eq!(tag("en-GB"), "EN");
        assert_eq!(tag("da"), "DA");
        assert_eq!(tag("auto"), "");
    }
}
