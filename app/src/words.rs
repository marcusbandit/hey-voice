//! Every word the app knows: learned spellings, snippets, and the word list.

use crate::Page;
use crate::net;
use crate::strings as s;
use crate::ui::{self, Shell, Slot};
use adw::prelude::*;
use gtk::{gio, glib};
use serde_json::{Value, json};
use std::cell::RefCell;
use std::path::PathBuf;
use std::rc::Rc;

pub struct Words {
    pub root: gtk::Box,
    shell: Rc<Shell>,
    slot: Slot,
    search: gtk::SearchEntry,
    page: ui::Columns,
    /// The word list: what is written, and what it is written instead of.
    known: RefCell<Vec<(String, Vec<String>)>>,
    file: RefCell<Option<PathBuf>>,
    learned: RefCell<Vec<Value>>,
    snippets: RefCell<Vec<Value>>,
    drawn: RefCell<Option<Drawn>>,
}

/// A line of the dictionary; learned ones can be taken out here.
struct Word<'a> {
    word: &'a str,
    from: String,
    learned: Option<&'a Value>,
}

type Drawn = (Vec<Value>, Vec<Value>, Vec<(String, Vec<String>)>);

impl Words {
    pub fn new(shell: &Rc<Shell>) -> Rc<Self> {
        let page = ui::Columns::new();
        let slot = Slot::new(&page.root);
        let search = gtk::SearchEntry::builder().placeholder_text(s::SEARCH).hexpand(true).width_request(260).build();
        slot.hide_with(&search);
        let root = gtk::Box::new(gtk::Orientation::Vertical, 0);
        root.append(&slot.stack);
        let me = Rc::new(Self {
            root,
            shell: shell.clone(),
            slot,
            search,
            page,
            known: RefCell::default(),
            file: RefCell::default(),
            learned: RefCell::default(),
            snippets: RefCell::default(),
            drawn: RefCell::default(),
        });
        let weak = Rc::downgrade(&me);
        me.search.connect_search_changed(move |_| {
            if let Some(me) = weak.upgrade() {
                me.render();
            }
        });
        me
    }

    pub fn focus_search(&self) {
        self.search.grab_focus();
    }

    fn render(self: &Rc<Self>) {
        self.page.clear();
        let wanted = self.search.text().trim().to_lowercase();
        let looking = !wanted.is_empty();
        let fits = |texts: &[&str]| texts.iter().any(|t| t.to_lowercase().contains(&wanted));
        let hidden = self.shell.hidden.borrow().clone();
        let learned: Vec<Value> = self
            .learned
            .borrow()
            .iter()
            .filter(|e| !hidden.contains(e["id"].as_str().unwrap_or_default()))
            .filter(|e| fits(&[e["heard"].as_str().unwrap_or_default(), e["meant"].as_str().unwrap_or_default()]))
            .cloned()
            .collect();
        let of = |state: &str| learned.iter().filter(|e| e["state"] == state).cloned().collect::<Vec<_>>();
        let mut found = !learned.is_empty();

        let suggested = of("suggested");
        if !suggested.is_empty() {
            let group = adw::PreferencesGroup::builder().title(s::SUGGESTED).build();
            for e in &suggested {
                group.add(&self.spelling(e));
            }
            self.page.left.append(&group);
        }

        let snippets = self.snippets.borrow().clone();
        let shown: Vec<(usize, &Value)> = snippets
            .iter()
            .enumerate()
            .filter(|(_, e)| fits(&[e["trigger"].as_str().unwrap_or_default(), e["text"].as_str().unwrap_or_default()]))
            .collect();
        found |= !shown.is_empty();
        if !looking || !shown.is_empty() {
            let group = adw::PreferencesGroup::builder().title(s::SNIPPETS).build();
            for (i, e) in shown {
                group.add(&self.snippet(i, e));
            }
            if !looking {
                let page = Rc::downgrade(self);
                group.set_header_suffix(Some(&ui::add_button(s::ADD_SNIPPET, move |b| {
                    let page = page.clone();
                    ui::form(b, s::ADD_SNIPPET, s::ADD, &[(s::TRIGGER, ""), (s::WRITTEN, "")], true, move |t| {
                        if let Some(page) = page.upgrade() {
                            let mut all = page.snippets.borrow().clone();
                            all.push(json!({"trigger": t[0].trim(), "text": t[1]}));
                            page.save(all);
                        }
                    });
                })));
            }
            // Beside the suggestions while there are any.
            let place = if suggested.is_empty() { &self.page.top } else { &self.page.right };
            place.append(&group);
        }

        let known = self.known.borrow().clone();
        let mut words: Vec<Word> = known
            .iter()
            .filter(|(word, from)| fits(&[word]) || (looking && from.iter().any(|f| fits(&[f]))))
            .map(|(word, from)| Word { word, from: from.join(", "), learned: None })
            .collect();
        let (active, rejected) = (of("active"), of("rejected"));
        for e in &active {
            let (word, heard) = (e["meant"].as_str().unwrap_or_default(), e["heard"].as_str().unwrap_or_default());
            // One line for a word that is both on the list and learned.
            if let Some(w) = words.iter_mut().find(|w| w.word == word && w.learned.is_none()) {
                if !w.from.split(", ").any(|f| f.eq_ignore_ascii_case(heard)) {
                    w.from = if w.from.is_empty() { heard.to_string() } else { format!("{}, {heard}", w.from) };
                }
                w.learned = Some(e);
            } else {
                words.push(Word { word, from: heard.to_string(), learned: Some(e) });
            }
        }
        words.sort_by_key(|w| w.word.to_lowercase());
        found |= !words.is_empty();
        if !looking || !words.is_empty() {
            self.page.below.append(&self.dictionary(&words, looking));
        }
        if !rejected.is_empty() {
            let group = adw::PreferencesGroup::new();
            let more = adw::ExpanderRow::builder().title(s::REJECTED).build();
            more.add_suffix(&ui::label(&s::number(rejected.len() as i64), &["quiet"]));
            for e in &rejected {
                more.add_row(&self.spelling(e));
            }
            group.add(&more);
            self.page.below.append(&group);
        }
        if looking && !found {
            self.page.top.append(&ui::empty("edit-find-symbolic", s::SEARCH_EMPTY, ""));
        }
        *self.drawn.borrow_mut() = Some((self.learned.borrow().clone(), snippets, known));
    }

    fn dictionary(self: &Rc<Self>, words: &[Word], looking: bool) -> gtk::Box {
        let head = gtk::Box::new(gtk::Orientation::Horizontal, 10);
        head.append(&ui::label(s::DICTIONARY, &["section"]));
        let count = ui::label(&s::number(words.len() as i64), &["quiet"]);
        count.set_hexpand(true);
        head.append(&count);
        if !looking {
            let page = Rc::downgrade(self);
            head.append(&ui::add_button(s::ADD_SPELLING, move |b| {
                let page = page.clone();
                ui::form(b, s::ADD_SPELLING, s::ADD, &[(s::HEARD, ""), (s::WRITTEN, "")], false, move |t| {
                    if let Some(page) = page.upgrade() {
                        page.learn(format!("add?heard={}&meant={}", net::encode(t[0].trim()), net::encode(t[1].trim())));
                    }
                });
            }));
        }
        if let Some(file) = self.file.borrow().clone() {
            let edit = gtk::Button::builder().label(s::EDIT).build();
            let shell = self.shell.clone();
            edit.connect_clicked(move |b| {
                let window = b.root().and_downcast::<gtk::Window>();
                let shell = shell.clone();
                gtk::FileLauncher::new(Some(&gio::File::for_path(&file))).launch(window.as_ref(), gio::Cancellable::NONE, move |got| {
                    if got.is_err() {
                        shell.say(s::CANNOT_OPEN);
                    }
                });
            });
            head.append(&edit);
        }
        let flow = gtk::FlowBox::builder()
            .selection_mode(gtk::SelectionMode::None)
            .homogeneous(true)
            .min_children_per_line(1)
            .max_children_per_line(2)
            .column_spacing(32)
            .build();
        for Word { word, from, learned } in words {
            let line = gtk::Box::builder().spacing(16).css_classes(["known"]).width_request(340).build();
            let name = ui::label(word, &["said"]);
            name.set_wrap(false);
            name.set_hexpand(true);
            line.append(&name);
            if let Some(e) = learned {
                line.append(&self.acts(e));
            }
            let from = ui::label(from, &["quiet", "fine"]);
            from.set_wrap(false);
            from.set_max_width_chars(30);
            from.set_ellipsize(gtk::pango::EllipsizeMode::End);
            from.set_tooltip_text(Some(&from.label()).filter(|t| !t.is_empty()).map(|t| t.as_str()));
            line.append(&from);
            flow.append(&gtk::FlowBoxChild::builder().child(&line).focusable(false).build());
        }
        let b = gtk::Box::new(gtk::Orientation::Vertical, 8);
        b.append(&head);
        b.append(&flow);
        b
    }

    /// What was heard, what is written, how often, and what can be done about it.
    fn spelling(self: &Rc<Self>, e: &Value) -> adw::PreferencesRow {
        let (heard, meant) = (e["heard"].as_str().unwrap_or_default(), e["meant"].as_str().unwrap_or_default());
        let row = adw::PreferencesRow::builder().activatable(false).title(glib::markup_escape_text(meant)).build();
        let line = gtk::Box::new(gtk::Orientation::Horizontal, 4);
        line.set_margin_top(10);
        line.set_margin_bottom(10);
        line.set_margin_start(12);
        line.set_margin_end(6);
        let words = adw::WrapBox::builder().child_spacing(10).line_spacing(2).hexpand(true).valign(gtk::Align::Center).build();
        words.append(&ui::label(heard, &["quiet", "said"]));
        let arrow = gtk::Image::from_icon_name("go-next-symbolic");
        arrow.set_pixel_size(12);
        arrow.add_css_class("quiet");
        words.append(&arrow);
        words.append(&ui::label(meant, &["said"]));
        line.append(&words);
        if let Some(n) = e["count"].as_i64().filter(|n| *n > 1) {
            let count = ui::label(&s::times(n), &["quiet", "fine"]);
            count.set_wrap(false);
            count.set_margin_start(8);
            count.set_margin_end(6);
            line.append(&count);
        }
        line.append(&self.acts(e));
        row.set_child(Some(&line));
        row
    }

    /// Take it, turn it down, or forget it.
    fn acts(self: &Rc<Self>, e: &Value) -> gtk::Box {
        let id = e["id"].as_str().unwrap_or_default().to_string();
        let state = e["state"].as_str().unwrap_or("active");
        // A suggestion waits for an answer; the rest is there when it is wanted.
        let acts = if state == "suggested" { gtk::Box::new(gtk::Orientation::Horizontal, 2) } else { ui::acts() };
        let act = |icon: &str, tip: &str, action: &'static str| {
            let b = ui::icon_button(icon, tip);
            let (page, id) = (Rc::downgrade(self), id.clone());
            b.connect_clicked(move |_| {
                if let Some(page) = page.upgrade() {
                    page.learn(format!("{action}?id={}", net::encode(&id)));
                }
            });
            acts.append(&b);
        };
        if state != "active" {
            act("object-select-symbolic", s::USE_SPELLING, "activate");
        }
        if state != "rejected" {
            act("action-unavailable-symbolic", s::REJECT_SPELLING, "reject");
        }
        if state != "suggested" {
            let b = ui::icon_button("user-trash-symbolic", s::DELETE);
            let page = Rc::downgrade(self);
            b.connect_clicked(move |_| {
                let Some(page) = page.upgrade() else { return };
                let weak = Rc::downgrade(&page);
                let job = ui::Job::Daemon(format!("/api/learned/remove?id={}", net::encode(&id)));
                page.shell.delete(s::SPELLING_DELETED, &id, job, move || {
                    if let Some(p) = weak.upgrade() {
                        p.render();
                    }
                });
            });
            acts.append(&b);
        }
        acts
    }

    fn snippet(self: &Rc<Self>, i: usize, e: &Value) -> adw::ActionRow {
        let (trigger, text) =
            (e["trigger"].as_str().unwrap_or_default().to_string(), e["text"].as_str().unwrap_or_default().to_string());
        let row = adw::ActionRow::builder()
            .title(glib::markup_escape_text(&trigger))
            .subtitle(glib::markup_escape_text(&text.split_whitespace().collect::<Vec<_>>().join(" ")))
            .subtitle_lines(2)
            .activatable(true)
            .build();
        let delete = ui::icon_button("user-trash-symbolic", s::DELETE);
        let page = Rc::downgrade(self);
        delete.connect_clicked(move |_| {
            let Some(page) = page.upgrade() else { return };
            let before = page.snippets.borrow().clone();
            let mut all = before.clone();
            all.remove(i);
            page.save(all);
            let weak = Rc::downgrade(&page);
            page.shell.undoable(s::SNIPPET_DELETED, move || {
                if let Some(p) = weak.upgrade() {
                    p.save(before.clone());
                }
            });
        });
        row.add_css_class("spoken-title");
        let acts = ui::acts();
        acts.append(&delete);
        row.add_suffix(&acts);
        let page = Rc::downgrade(self);
        row.connect_activated(move |r| {
            let page = page.clone();
            ui::form(r, s::EDIT_SNIPPET, s::SAVE, &[(s::TRIGGER, &trigger), (s::WRITTEN, &text)], true, move |t| {
                if let Some(page) = page.upgrade() {
                    let mut all = page.snippets.borrow().clone();
                    if let Some(e) = all.get_mut(i) {
                        *e = json!({"trigger": t[0].trim(), "text": t[1]});
                    }
                    page.save(all);
                }
            });
        });
        row
    }

    fn learn(self: &Rc<Self>, action: String) {
        let page = self.clone();
        net::ask(format!("/api/learned/{action}"), move |got| match got {
            Ok(v) => {
                *page.learned.borrow_mut() = v.as_array().cloned().unwrap_or_default();
                page.render();
            }
            Err(fault) => page.shell.fail(&fault),
        });
    }

    fn save(self: &Rc<Self>, all: Vec<Value>) {
        let page = self.clone();
        net::ask(format!("/api/snippets/save?d={}", net::encode(&Value::from(all).to_string())), move |got| match got {
            Ok(v) => {
                *page.snippets.borrow_mut() = v.as_array().cloned().unwrap_or_default();
                page.render();
            }
            Err(fault) => page.shell.fail(&fault),
        });
    }
}

/// The word list as the daemon reads it, one entry for every word, A to Z.
fn read_words(file: &str) -> Vec<(String, Vec<String>)> {
    let mut out: Vec<(String, Vec<String>)> = Vec::new();
    for line in file.lines().map(str::trim).filter(|l| !l.is_empty() && !l.starts_with('#')) {
        let (word, rest) = line.split_once('=').unwrap_or((line, ""));
        let word = word.trim();
        if word.is_empty() {
            continue;
        }
        // A pattern says nothing to a reader.
        let from = rest.split(',').map(str::trim).filter(|f| !f.is_empty() && !rest.starts_with('~')).map(String::from);
        match out.iter_mut().find(|(w, _)| w == word) {
            Some((_, all)) => all.extend(from),
            None => out.push((word.to_string(), from.collect())),
        }
    }
    out.sort_by_key(|(w, _)| w.to_lowercase());
    out
}

#[cfg(test)]
mod tests {
    use super::read_words;

    #[test]
    fn the_word_list_reads_like_the_daemon_reads_it() {
        let got = read_words("# note\nWayland\nkite = kyte, kight\nx@example.com =~ x (at|et) .*\n\nkite = kait\n");
        let want: [(&str, &[&str]); 3] = [("kite", &["kyte", "kight", "kait"]), ("Wayland", &[]), ("x@example.com", &[])];
        let want: Vec<_> = want.iter().map(|(w, f)| (w.to_string(), f.iter().map(|f| f.to_string()).collect::<Vec<_>>())).collect();
        assert_eq!(got, want);
    }
}

impl Page for Words {
    fn tools(&self) -> Option<gtk::Widget> {
        Some(self.search.clone().upcast())
    }

    fn refresh(self: Rc<Self>) {
        glib::spawn_future_local(async move {
            let learned = net::wait_for("/api/learned".into()).await;
            let snippets = net::wait_for("/api/snippets".into()).await;
            // Where the daemon keeps the list; without it the page is only shorter.
            let file = net::wait_for("/status".into()).await.ok().and_then(|v| v["vocabulary"].as_str().map(PathBuf::from));
            let path = file.clone();
            let known = gio::spawn_blocking(move || path.and_then(|p| std::fs::read_to_string(p).ok()).map(|t| read_words(&t)))
                .await
                .ok()
                .flatten()
                .unwrap_or_default();
            *self.file.borrow_mut() = file;
            match (learned, snippets) {
                (Ok(l), Ok(n)) => {
                    let now = (l.as_array().cloned().unwrap_or_default(), n.as_array().cloned().unwrap_or_default(), known);
                    let same = self.drawn.borrow().as_ref() == Some(&now);
                    if !same {
                        *self.learned.borrow_mut() = now.0;
                        *self.snippets.borrow_mut() = now.1;
                        *self.known.borrow_mut() = now.2;
                        self.render();
                    }
                    self.slot.show();
                }
                (Err(fault), _) | (_, Err(fault)) => {
                    let p = self.clone();
                    self.slot.fail(&fault, move || p.clone().refresh());
                }
            }
        });
    }
}
