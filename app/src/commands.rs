//! Saved rewrites, what can be said, and the keys.

use crate::net;
use crate::strings as s;
use crate::ui::{self, Shell, Slot};
use crate::{Page, keys};
use adw::prelude::*;
use gtk::{gio, glib};
use serde_json::{Value, json};
use std::cell::RefCell;
use std::rc::Rc;

pub struct Commands {
    pub root: gtk::Box,
    shell: Rc<Shell>,
    slot: Slot,
    page: ui::Columns,
    rewrites: RefCell<Vec<Value>>,
    binds: RefCell<Vec<keys::Bind>>,
    drawn: RefCell<Option<(Vec<Value>, Vec<keys::Bind>)>>,
}

impl Commands {
    pub fn new(shell: &Rc<Shell>) -> Rc<Self> {
        let page = ui::Columns::new();
        let slot = Slot::new(&page.root);
        let root = gtk::Box::new(gtk::Orientation::Vertical, 0);
        root.append(&slot.stack);
        Rc::new(Self {
            root,
            shell: shell.clone(),
            slot,
            page,
            rewrites: RefCell::default(),
            binds: RefCell::default(),
            drawn: RefCell::default(),
        })
    }

    fn render(self: &Rc<Self>) {
        self.page.clear();
        let rewrites = self.rewrites.borrow().clone();
        let binds = self.binds.borrow().clone();

        let group = adw::PreferencesGroup::builder().title(s::REWRITES).build();
        if !rewrites.is_empty() {
            let mut names = vec![s::NO_REWRITE];
            names.extend(rewrites.iter().map(|r| r["name"].as_str().unwrap_or_default()));
            let auto = adw::ComboRow::builder().title(s::AFTER_EVERY).model(&gtk::StringList::new(&names)).build();
            let on = rewrites.iter().position(|r| r["auto"] == true).map_or(0, |i| i + 1);
            auto.set_selected(on as u32);
            let page = Rc::downgrade(self);
            auto.connect_selected_notify(move |row| {
                let Some(page) = page.upgrade() else { return };
                let pick = row.selected() as usize;
                let mut all = page.rewrites.borrow().clone();
                for (i, r) in all.iter_mut().enumerate() {
                    r["auto"] = json!(i + 1 == pick);
                }
                page.save(all);
            });
            group.add(&auto);
        }
        for (i, r) in rewrites.iter().enumerate() {
            group.add(&self.rewrite(i, r, &binds));
        }
        let page = Rc::downgrade(self);
        group.add(&ui::add_row(s::ADD_REWRITE, move |b| {
            let page = page.clone();
            ui::form(b, s::ADD_REWRITE, s::ADD, &[(s::NAME, ""), (s::PROMPT, "")], true, move |t| {
                if let Some(page) = page.upgrade() {
                    let mut all = page.rewrites.borrow().clone();
                    all.push(json!({"name": t[0].trim(), "prompt": t[1], "auto": false}));
                    page.save(all);
                }
            });
        }));
        self.page.below.append(&group);

        let group = adw::PreferencesGroup::builder().title(s::SAY_IT).build();
        for (say, does) in s::SPOKEN {
            let row = adw::PreferencesRow::builder().title(say).activatable(false).build();
            let line = adw::WrapBox::builder()
                .child_spacing(20)
                .line_spacing(3)
                .justify(adw::JustifyMode::Spread)
                .justify_last_line(true)
                .build();
            line.set_margin_top(12);
            line.set_margin_bottom(12);
            line.set_margin_start(12);
            line.set_margin_end(12);
            line.append(&ui::label(say, &["said"]));
            if !does.is_empty() {
                line.append(&ui::label(does, &["quiet", "fine"]));
            }
            row.set_child(Some(&line));
            group.add(&row);
        }
        self.page.left.append(&group);

        let group = adw::PreferencesGroup::builder().title(s::KEYS).build();
        let own = keys::binds_while_talking();
        for (name, key) in [
            (s::KEY_DICTATE, keys::of(&binds, &["voice key", "voice toggle"])),
            (s::KEY_STREAM, keys::of(&binds, &["voice key stream", "voice stream"])),
            (s::KEY_COMMAND, keys::of(&binds, &["voice key command", "voice command"])),
            (s::KEY_UNDO, keys::of(&binds, &["voice undo"])),
            (s::KEY_RETYPE, keys::of(&binds, &["voice retype"])),
            // `voice key` binds these two itself, for as long as it records.
            (s::KEY_LANGUAGE, keys::of(&binds, &["voice cycle"]).or(own.then_some("ALT + SPACE"))),
            (s::KEY_CANCEL, keys::of(&binds, &["voice cancel"]).or(own.then_some("ESCAPE"))),
        ] {
            let row = adw::ActionRow::builder().title(name).build();
            match key {
                Some(combo) => row.add_suffix(&keys::caps(combo)),
                None => {
                    let none = ui::label(s::NO_KEY, &["quiet", "fine"]);
                    none.set_wrap(false);
                    row.add_suffix(&none);
                }
            }
            group.add(&row);
        }
        self.page.right.append(&group);
        *self.drawn.borrow_mut() = Some((rewrites, binds));
    }

    fn rewrite(self: &Rc<Self>, i: usize, r: &Value, binds: &[keys::Bind]) -> adw::ActionRow {
        let (name, prompt) =
            (r["name"].as_str().unwrap_or_default().to_string(), r["prompt"].as_str().unwrap_or_default().to_string());
        let row = adw::ActionRow::builder()
            .title(glib::markup_escape_text(&name))
            .subtitle(glib::markup_escape_text(&prompt))
            .subtitle_lines(2)
            .activatable(true)
            .build();
        if let Some(combo) = keys::of(binds, &[&format!("voice rewrite {name}"), &format!("voice rewrite '{name}'")]) {
            row.add_suffix(&keys::caps(combo));
        }
        let delete = ui::icon_button("user-trash-symbolic", s::DELETE);
        let page = Rc::downgrade(self);
        delete.connect_clicked(move |_| {
            let Some(page) = page.upgrade() else { return };
            let before = page.rewrites.borrow().clone();
            let mut all = before.clone();
            all.remove(i);
            page.save(all);
            let weak = Rc::downgrade(&page);
            page.shell.undoable(s::REWRITE_DELETED, move || {
                if let Some(p) = weak.upgrade() {
                    p.save(before.clone());
                }
            });
        });
        let acts = ui::acts();
        acts.append(&delete);
        row.add_suffix(&acts);
        let page = Rc::downgrade(self);
        row.connect_activated(move |row| {
            let page = page.clone();
            ui::form(row, s::EDIT_REWRITE, s::SAVE, &[(s::NAME, &name), (s::PROMPT, &prompt)], true, move |t| {
                if let Some(page) = page.upgrade() {
                    let mut all = page.rewrites.borrow().clone();
                    if let Some(r) = all.get_mut(i) {
                        r["name"] = json!(t[0].trim());
                        r["prompt"] = json!(t[1]);
                    }
                    page.save(all);
                }
            });
        });
        row
    }

    fn save(self: &Rc<Self>, all: Vec<Value>) {
        let page = self.clone();
        net::ask(format!("/api/rewrites/save?d={}", net::encode(&Value::from(all).to_string())), move |got| {
            match got {
                Ok(v) => *page.rewrites.borrow_mut() = v.as_array().cloned().unwrap_or_default(),
                Err(fault) => page.shell.fail(&fault),
            }
            // Also after a refusal, so the page shows what is really saved.
            page.render();
        });
    }
}

impl Page for Commands {
    fn refresh(self: Rc<Self>) {
        glib::spawn_future_local(async move {
            let binds = gio::spawn_blocking(keys::find).await.unwrap_or_default();
            match net::wait_for("/api/rewrites".into()).await {
                Ok(v) => {
                    let now = (v.as_array().cloned().unwrap_or_default(), binds);
                    let same = self.drawn.borrow().as_ref() == Some(&now);
                    if !same {
                        *self.rewrites.borrow_mut() = now.0;
                        *self.binds.borrow_mut() = now.1;
                        self.render();
                    }
                    self.slot.show();
                }
                Err(fault) => {
                    let p = self.clone();
                    self.slot.fail(&fault, move || p.clone().refresh());
                }
            }
        });
    }
}
