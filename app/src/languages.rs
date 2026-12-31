//! The languages somebody speaks: rows in the settings, and in the tour.

use crate::store;
use crate::strings as s;
use crate::ui;
use adw::prelude::*;
use gtk::glib;
use serde_json::json;
use std::cell::RefCell;
use std::rc::Rc;

fn spoken() -> Vec<String> {
    store::load()["languages"].as_array().map(|a| a.iter().filter_map(|c| c.as_str().map(String::from)).collect()).unwrap_or_default()
}

fn name(code: &str) -> &str {
    s::LANGUAGES.iter().find(|(c, _)| *c == code).map_or(code, |(_, n)| n)
}

pub struct Languages {
    pub group: adw::PreferencesGroup,
    rows: RefCell<Vec<gtk::Widget>>,
}

impl Languages {
    pub fn new(title: &str) -> Rc<Self> {
        let group = adw::PreferencesGroup::builder().title(title).build();
        let page = Rc::new(Self { group, rows: RefCell::default() });
        page.render();
        // The tour and the settings show the same list: catch up when seen again.
        let weak = Rc::downgrade(&page);
        page.group.connect_map(move |_| {
            if let Some(p) = weak.upgrade() {
                p.render();
            }
        });
        // The rows only hold it weakly, so it lives as long as its group.
        let keep = page.clone();
        page.group.connect_destroy(move |_| {
            keep.rows.borrow_mut().clear();
        });
        page
    }

    fn change(self: &Rc<Self>, f: impl FnOnce(&mut Vec<String>)) {
        let mut all = spoken();
        f(&mut all);
        store::edit(|o| {
            o.insert("languages".into(), json!(all));
        });
        // The row that asked is still handling its click.
        let page = self.clone();
        glib::idle_add_local_once(move || page.render());
    }

    fn render(self: &Rc<Self>) {
        for w in self.rows.borrow_mut().drain(..) {
            self.group.remove(&w);
        }
        let all = spoken();
        for (i, code) in all.iter().enumerate() {
            let row = adw::ActionRow::builder().title(name(code)).build();
            if all.len() > 1 {
                row.add_prefix(&gtk::Label::builder().label((i + 1).to_string()).css_classes(["rank"]).build());
                let up = ui::icon_button("go-up-symbolic", s::MOVE_UP);
                up.set_sensitive(i > 0);
                let page = Rc::downgrade(self);
                up.connect_clicked(move |_| {
                    if let Some(p) = page.upgrade() {
                        p.change(|all| all.swap(i, i - 1));
                    }
                });
                row.add_suffix(&up);
                let off = ui::icon_button("list-remove-symbolic", s::UNRANK_IT);
                let page = Rc::downgrade(self);
                off.connect_clicked(move |_| {
                    if let Some(p) = page.upgrade() {
                        p.change(|all| {
                            all.remove(i);
                        });
                    }
                });
                row.add_suffix(&off);
            }
            self.group.add(&row);
            self.rows.borrow_mut().push(row.upcast());
        }
        let rest: Vec<(&str, &str)> = s::LANGUAGES.iter().filter(|(c, _)| !all.iter().any(|a| a == c)).copied().collect();
        let mut names = vec![s::ADD_LANGUAGE];
        names.extend(rest.iter().map(|(_, n)| *n));
        let find = gtk::PropertyExpression::new(gtk::StringObject::static_type(), None::<gtk::Expression>, "string");
        let add = gtk::DropDown::builder()
            .model(&gtk::StringList::new(&names))
            .expression(&find)
            .enable_search(true)
            .search_match_mode(gtk::StringFilterMatchMode::Prefix)
            .valign(gtk::Align::Center)
            .build();
        let codes: Vec<String> = rest.iter().map(|(c, _)| c.to_string()).collect();
        let page = Rc::downgrade(self);
        add.connect_selected_notify(move |d| {
            let picked = (d.selected() as usize).checked_sub(1).and_then(|i| codes.get(i)).cloned();
            if let (Some(p), Some(code)) = (page.upgrade(), picked) {
                p.change(|all| all.push(code));
            }
        });
        let row = adw::PreferencesRow::builder().activatable(false).build();
        add.set_halign(gtk::Align::Start);
        for set in [gtk::Widget::set_margin_top, gtk::Widget::set_margin_bottom, gtk::Widget::set_margin_start] {
            set(add.upcast_ref(), 10);
        }
        row.set_child(Some(&add));
        self.group.add(&row);
        self.rows.borrow_mut().push(row.upcast());
    }
}
