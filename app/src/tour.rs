//! The tour: shown whole on the first launch, only its new screens to someone
//! who saw an earlier one, and again from the help button.

use crate::chart::{Chart, DayMark, Wave};
use crate::languages::Languages;
use crate::settings::{cleanup_example, learn_switch, level, set_level};
use crate::sound::{Sound, hold_button};
use crate::strings as s;
use crate::ui::{label, toggles};
use crate::{day, keys, net, speech, store};
use adw::prelude::*;
use gtk::{gio, glib};
use std::cell::Cell;
use std::rc::Rc;

pub fn open(kind: store::Tour, sound: &Rc<Sound>, on_end: impl Fn() + 'static) -> gtk::Widget {
    let seen = if let store::Tour::Since(version) = kind { version } else { 0 };
    let mut slides = Vec::new();
    if seen < 1 {
        slides.push(slide(s::TOUR_START, s::TOUR_START_BODY, &start_stage()));
        slides.push(slide(s::TOUR_LANGUAGES, s::TOUR_LANGUAGES_BODY, &Languages::new("").group));
        slides.push(slide(s::TOUR_SOUND, s::TOUR_SOUND_BODY, &sound_stage(sound)));
    }
    if seen < 2 {
        slides.push(slide(s::TOUR_CLEANUP, s::TOUR_CLEANUP_BODY, &cleanup_stage()));
        slides.push(slide(s::TOUR_COMMANDS, s::TOUR_COMMANDS_BODY, &commands_stage()));
        slides.push(slide(s::TOUR_WORDS, s::TOUR_WORDS_BODY, &words_stage()));
        slides.push(slide(s::TOUR_STATS, s::TOUR_STATS_BODY, &stats_stage()));
    }
    if seen < 3 {
        slides.push(slide(s::TOUR_MEETINGS, s::TOUR_MEETINGS_BODY, &meetings_stage()));
    }
    // Somebody whose tour has nothing new still gets a whole one from the help button.
    if slides.is_empty() {
        slides.push(slide(s::TOUR_LANGUAGES, s::TOUR_LANGUAGES_BODY, &Languages::new("").group));
    }

    let stack = gtk::Stack::builder()
        .transition_type(gtk::StackTransitionType::SlideLeftRight)
        .vexpand(true)
        .hhomogeneous(true)
        .build();
    let pips = gtk::Box::new(gtk::Orientation::Horizontal, 8);
    pips.set_halign(gtk::Align::Center);
    pips.set_valign(gtk::Align::Center);
    for (i, w) in slides.iter().enumerate() {
        stack.add_named(w, Some(&i.to_string()));
        pips.append(&gtk::Box::builder().css_classes(["pip"]).valign(gtk::Align::Center).build());
    }
    let last = slides.len() - 1;
    pips.set_visible(last > 0);

    let on_end = Rc::new(on_end);
    let end = move || {
        store::onboarded();
        store::tour_seen();
        on_end();
    };
    let skip = gtk::Button::builder().label(s::SKIP).css_classes(["flat"]).build();
    let e = end.clone();
    skip.connect_clicked(move |_| e());
    let back = gtk::Button::builder().label(s::BACK).css_classes(["pill", "flat"]).build();
    let next = gtk::Button::builder().css_classes(["pill", "suggested-action"]).build();

    let at = Rc::new(Cell::new(0));
    let go = {
        let (at, back, next, pips, stack, skip) =
            (at.clone(), back.clone(), next.clone(), pips.clone(), stack.clone(), skip.clone());
        move |i: usize| {
            at.set(i);
            stack.set_visible_child_name(&i.to_string());
            back.set_opacity(if i == 0 { 0.0 } else { 1.0 });
            back.set_sensitive(i > 0);
            next.set_label(if i == last { s::DONE } else { s::NEXT });
            skip.set_visible(i < last);
            let mut pip = pips.first_child();
            let mut k = 0;
            while let Some(p) = pip {
                if k == i { p.add_css_class("on") } else { p.remove_css_class("on") }
                pip = p.next_sibling();
                k += 1;
            }
        }
    };
    go(0);
    let (g, a) = (go.clone(), at.clone());
    back.connect_clicked(move |_| {
        if a.get() > 0 {
            g(a.get() - 1);
        }
    });
    next.connect_clicked(move |_| if at.get() == last { end() } else { go(at.get() + 1) });

    let foot = gtk::CenterBox::new();
    foot.set_start_widget(Some(&back));
    foot.set_center_widget(Some(&pips));
    foot.set_end_widget(Some(&next));
    let foot = adw::Clamp::builder().maximum_size(560).child(&foot).build();
    foot.set_margin_top(12);
    foot.set_margin_bottom(20);
    foot.set_margin_start(20);
    foot.set_margin_end(20);

    let header = adw::HeaderBar::builder().title_widget(&adw::Bin::new()).build();
    header.pack_end(&skip);
    let view = adw::ToolbarView::new();
    view.add_top_bar(&header);
    let all = gtk::Box::new(gtk::Orientation::Vertical, 0);
    all.append(&stack);
    all.append(&foot);
    let all = adw::Clamp::builder().orientation(gtk::Orientation::Vertical).maximum_size(760).tightening_threshold(760).child(&all).build();
    view.set_content(Some(&all));
    view.upcast()
}

fn slide(title: &str, body: &str, stage: &impl IsA<gtk::Widget>) -> gtk::Widget {
    let b = gtk::Box::new(gtk::Orientation::Vertical, 0);
    b.set_valign(gtk::Align::Center);
    let t = label(title, &["tour-title"]);
    b.append(&t);
    let body = label(body, &["tour-body"]);
    body.set_margin_top(10);
    body.set_margin_bottom(28);
    b.append(&body);
    b.append(stage);
    let clamp = adw::Clamp::builder().maximum_size(560).child(&b).build();
    clamp.set_margin_start(24);
    clamp.set_margin_end(24);
    clamp.set_margin_top(12);
    clamp.set_margin_bottom(24);
    gtk::ScrolledWindow::builder().hscrollbar_policy(gtk::PolicyType::Never).child(&clamp).build().upcast()
}

fn stage(spacing: i32) -> gtk::Box {
    gtk::Box::new(gtk::Orientation::Vertical, spacing)
}

/// The key, and a box to try it in. Without a key, the line that gives it one.
fn start_stage() -> gtk::Box {
    let b = stage(18);
    let keys_line = gtk::Box::new(gtk::Orientation::Horizontal, 14);
    b.append(&keys_line);
    let frame = gtk::ScrolledWindow::builder().min_content_height(120).css_classes(["example"]).build();
    let text = gtk::TextView::builder().wrap_mode(gtk::WrapMode::WordChar).css_classes(["field", "example-text"]).build();
    text.update_property(&[gtk::accessible::Property::Label(s::TOUR_TRY)]);
    frame.set_child(Some(&text));
    b.append(&frame);
    let look = {
        let line = keys_line.clone();
        move |binds: Vec<keys::Bind>| {
            while let Some(w) = line.first_child() {
                line.remove(&w);
            }
            if let Some(combo) = keys::of(&binds, &["voice key", "voice toggle"]) {
                line.append(&keys::caps(combo));
                return true;
            }
            let how = match keys::desktop() {
                keys::Desktop::Hyprland if store::config_home().join("hypr/hyprland.lua").is_file() => {
                    r#"hl.bind("SUPER + Z", hl.dsp.exec_cmd("~/.local/bin/voice key"))"#
                }
                keys::Desktop::Hyprland => "bind = SUPER, Z, exec, ~/.local/bin/voice key",
                keys::Desktop::Sway => "bindsym --no-repeat $mod+z exec ~/.local/bin/voice key",
                keys::Desktop::Niri => r#"Mod+Z { spawn-sh "~/.local/bin/voice key"; }"#,
                keys::Desktop::Other => "~/.local/bin/voice key",
            };
            let part = gtk::Box::new(gtk::Orientation::Vertical, 8);
            part.append(&label(if keys::desktop() == keys::Desktop::Other { s::TOUR_KEY_SETTINGS } else { s::TOUR_KEY_CONFIG }, &["quiet"]));
            let code = label(how, &["monospace"]);
            code.set_selectable(true);
            code.set_wrap_mode(gtk::pango::WrapMode::WordChar);
            part.append(&code);
            line.append(&part);
            false
        }
    };
    // Looked for again until it is there, so a key added now shows at once.
    let weak = keys_line.downgrade();
    glib::spawn_future_local(async move {
        while weak.upgrade().is_some() {
            if look(gio::spawn_blocking(keys::find).await.unwrap_or_default()) {
                break;
            }
            glib::timeout_future_seconds(2).await;
        }
    });
    b
}

fn sound_stage(sound: &Rc<Sound>) -> gtk::Box {
    // The list outlives the tour it was last shown in.
    if let Some(old) = sound.preview.parent().and_downcast::<gtk::Box>() {
        old.remove(&sound.preview);
    }
    let b = stage(24);
    b.append(&sound.preview);
    b.append(&hold_button());
    b
}

fn cleanup_stage() -> gtk::Box {
    let b = stage(20);
    let level = level();
    let (example, show) = cleanup_example(&level);
    example.add_css_class("example");
    let pick = toggles(&s::LEVELS, &level);
    pick.connect_active_name_notify(move |g| {
        if let Some(n) = g.active_name() {
            set_level(&n);
            show(&n);
        }
    });
    b.append(&example);
    b.append(&pick);
    b
}

fn commands_stage() -> gtk::Box {
    let b = stage(18);
    let before = gtk::Label::builder()
        .label(s::TOUR_COMMAND_BEFORE)
        .xalign(0.0)
        .wrap(true)
        .css_classes(["example-text"])
        .build();
    let attrs = gtk::pango::AttrList::new();
    attrs.insert(gtk::pango::AttrColor::new_background(0x2929, 0x4646, 0x5a5a));
    before.set_attributes(Some(&attrs));
    let said = gtk::Label::builder()
        .label(s::TOUR_COMMAND_SAID)
        .wrap(true)
        .css_classes(["spoken"])
        .halign(gtk::Align::End)
        .build();
    let after = label(s::TOUR_COMMAND_AFTER, &["example-text"]);
    for (name, text) in [(s::TOUR_SELECTED, &before), (s::TYPED, &after)] {
        let part = gtk::Box::new(gtk::Orientation::Vertical, 6);
        part.add_css_class("example");
        part.append(&label(name, &["example-name"]));
        part.append(text);
        b.append(&part);
        if name == s::TOUR_SELECTED {
            b.append(&said);
        }
    }
    let line = gtk::Box::new(gtk::Orientation::Horizontal, 14);
    line.set_visible(false);
    line.append(&label(s::KEY_COMMAND, &["quiet"]));
    b.append(&line);
    glib::spawn_future_local(async move {
        let binds = gio::spawn_blocking(keys::find).await.unwrap_or_default();
        if let Some(combo) = keys::of(&binds, &["voice key command", "voice command"]) {
            line.append(&keys::caps(combo));
            line.set_visible(true);
        }
    });
    b
}

fn meetings_stage() -> gtk::Box {
    let b = stage(18);
    b.append(
        &gtk::Label::builder()
            .label(s::TOUR_MEETING_SAID)
            .wrap(true)
            .css_classes(["spoken"])
            .halign(gtk::Align::End)
            .build(),
    );
    let example = gtk::Box::new(gtk::Orientation::Vertical, 6);
    example.add_css_class("example");
    for (i, (name, who, text, time)) in s::TOUR_MEETING_NOTES.into_iter().enumerate() {
        let head = label(name, &["example-name"]);
        if i > 0 {
            head.set_margin_top(12);
        }
        example.append(&head);
        let line = gtk::Box::new(gtk::Orientation::Horizontal, 12);
        let words = gtk::Box::new(gtk::Orientation::Vertical, 2);
        words.set_hexpand(true);
        if !who.is_empty() {
            words.append(&label(who, &["you"]));
        }
        words.append(&label(text, &["example-text"]));
        line.append(&words);
        let time = label(time, &["quiet", "fine"]);
        time.set_wrap(false);
        time.set_valign(gtk::Align::End);
        time.set_margin_bottom(3);
        line.append(&time);
        example.append(&line);
    }
    b.append(&example);
    b
}

fn words_stage() -> gtk::Box {
    let b = stage(18);
    let example = gtk::Box::new(gtk::Orientation::Vertical, 6);
    example.add_css_class("example");
    let [before, after] = s::TOUR_WORD_LINE;
    for (name, markup) in [
        (
            s::TOUR_FIRST,
            format!(
                "{before}<s>{}</s> <span foreground=\"#7fb3d4\">{}</span>{after}",
                s::TOUR_WORD_HEARD,
                s::TOUR_WORD_WRITTEN
            ),
        ),
        (s::TOUR_AFTER, format!("{before}{}{after}", s::TOUR_WORD_WRITTEN)),
    ] {
        let n = label(name, &["example-name"]);
        if name == s::TOUR_AFTER {
            n.set_margin_top(12);
        }
        example.append(&n);
        let line = label("", &["example-text"]);
        line.set_markup(&markup);
        example.append(&line);
    }
    b.append(&example);
    let list = gtk::ListBox::builder().selection_mode(gtk::SelectionMode::None).css_classes(["boxed-list"]).build();
    list.append(&learn_switch());
    b.append(&list);
    b
}

/// The reader's own last month, or an example when there is none to show.
fn stats_stage() -> gtk::Box {
    const HEIGHT: f32 = 200.0;
    let b = stage(8);
    b.set_size_request(-1, HEIGHT as i32 + 24);
    let out = b.clone();
    net::ask("/api/stats?days=30", move |got| {
        let mut days = got.map(|d| speech::day_marks(&d)).unwrap_or_default();
        if days.iter().filter_map(|d| d.words).filter(|n| *n > 0).count() < 3 {
            out.append(&label(s::TOUR_EXAMPLE, &["example-name"]));
            days = [9, 14, 11, 20, 6, 3, 12, 17, 22, 15, 19, 8, 4, 16, 13, 24, 18, 21, 7, 5, 14, 20, 17, 23, 26, 9, 6, 18, 22, 25]
                .iter()
                .enumerate()
                .map(|(i, n)| DayMark { day: day::today() - 29 + i as i64, words: Some(n * 90), dictations: *n })
                .collect();
        }
        out.append(&Chart::new(s::PER_DAY, Wave { days, height: HEIGHT }));
    });
    b
}
