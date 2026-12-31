//! The statistics page. Anything the daemon has no number for is left out.

use crate::chart::{self, Bucket, Chart, DayMark, Heat, Histogram, Point, Rank, Ranks, Trend, View, Wave};
use crate::net;
use crate::strings as s;
use crate::ui::{self, Slot, label};
use crate::{Page, day};
use adw::prelude::*;
use serde_json::Value;
use std::cell::{Cell, RefCell};
use std::rc::Rc;

/// Above this the page is two columns.
const WIDE: f64 = 780.0;

pub struct Speech {
    pub root: gtk::Box,
    ranges: adw::ToggleGroup,
    slot: Slot,
    body: gtk::Box,
    pairs: RefCell<Vec<gtk::Box>>,
    figures: RefCell<Option<(gtk::Grid, Vec<gtk::Box>)>>,
    wide: Cell<bool>,
    days: Cell<Option<u32>>,
    shown: RefCell<String>,
    asked: Cell<u32>,
}

impl Speech {
    pub fn new() -> Rc<Self> {
        let body = gtk::Box::new(gtk::Orientation::Vertical, 44);
        let ranges = ui::toggles(&[("all", s::RANGE_ALL), ("30", s::RANGE_30), ("7", s::RANGE_7)], "all");
        let root = gtk::Box::new(gtk::Orientation::Vertical, 0);
        let page = Rc::new_cyclic(|me: &std::rc::Weak<Self>| {
            let me = me.clone();
            let bin = ui::when_wide(&ui::scroller(&body, ui::PAGE), WIDE, move |wide| {
                if let Some(p) = me.upgrade() {
                    p.arrange(wide);
                }
            });
            let slot = Slot::new(&bin);
            slot.hide_with(&ranges);
            root.append(&slot.stack);
            Self {
                root,
                ranges: ranges.clone(),
                slot,
                body,
                pairs: RefCell::default(),
                figures: RefCell::default(),
                wide: Cell::new(false),
                days: Cell::new(None),
                shown: RefCell::default(),
                asked: Cell::new(0),
            }
        });

        let p = Rc::downgrade(&page);
        ranges.connect_active_name_notify(move |g| {
            let (Some(p), Some(name)) = (p.upgrade(), g.active_name()) else { return };
            p.days.set(name.parse().ok());
            p.body.add_css_class("stale");
            p.refresh();
        });
        page
    }

    fn arrange(&self, wide: bool) {
        self.wide.set(wide);
        for pair in self.pairs.borrow().iter() {
            orient(pair, wide);
        }
        if let Some((grid, cells)) = &*self.figures.borrow() {
            lay_out(grid, cells, wide);
        }
    }

    fn render(&self, d: &Value) {
        ui::clear(&self.body);
        self.pairs.borrow_mut().clear();
        self.figures.borrow_mut().take();
        if d["totals"]["dictations"].as_i64().unwrap_or(0) == 0 {
            let page = if self.days.get().is_some() {
                ui::empty("audio-input-microphone-symbolic", s::SPEECH_EMPTY_RANGE, "")
            } else {
                self.ranges.set_visible(false);
                ui::nothing_said()
            };
            self.body.append(&page);
            return;
        }
        self.ranges.set_visible(true);
        let (hero, grid, cells) = hero(d, self.wide.get());
        self.body.append(&hero);
        *self.figures.borrow_mut() = Some((grid, cells));
        let heat: Vec<Vec<i64>> = list(&d["heatmap"]["counts"])
            .iter()
            .map(|r| list(r).iter().map(|n| n.as_i64().unwrap_or(0)).collect())
            .collect();
        if heat.len() == 7 && heat.iter().all(|r| r.len() == 24) {
            self.body.append(&section(s::HEATMAP, None, Heat { counts: heat }));
        }

        let words = d["totals"]["words"].as_i64().unwrap_or(0);
        self.pair(
            ranks(s::TOP_WORDS, &d["top_words"], "word", chart::SPEECH, words),
            ranks(s::TOP_PHRASES, &d["top_phrases"], "phrase", chart::SPEECH, 0),
        );
        if let Some(w) = distinctive(&d["distinctive_last_30_days"]) {
            self.body.append(&w);
        }
        let (p, n) = (&d["pauses"], &d["sentences"]);
        self.pair(
            ranks(s::PAUSE_WORDS, &p["words_before_long_pauses"], "word", chart::SILENCE, 0),
            ranks(s::OPENINGS, &d["openings"], "word", chart::SPEECH, 0),
        );
        self.pair(
            histogram(s::PAUSES, &p["distribution"], chart::SILENCE, p["median_seconds"].as_f64().map(|n| s::half_under_seconds(&plain(n))), s::pauses_tip, false),
            histogram(s::SENTENCES, &n["distribution"], chart::SPEECH, n["median_words"].as_f64().map(|n| s::half_under_words(&plain(n))), s::sentences_tip, true),
        );
        self.pair(pace(&d["pace_wpm"]), fillers(&d["fillers"]));
        let l = &d["dictation_length"];
        self.pair(
            filler_words(&d["fillers"]["counts"]),
            histogram(s::LENGTHS, &l["seconds"], chart::SPEECH, l["median_seconds"].as_f64().map(|n| s::half_under_seconds(&plain(n))), s::lengths_tip, false),
        );
        self.pair(apps(&d["apps"]), None);
    }

    /// Two charts side by side, or whichever of them there is data for.
    fn pair(&self, a: Option<gtk::Box>, b: Option<gtk::Box>) {
        match (a, b) {
            (Some(a), Some(b)) => {
                let pair = gtk::Box::new(gtk::Orientation::Vertical, 44);
                pair.append(&a);
                pair.append(&b);
                orient(&pair, self.wide.get());
                self.body.append(&pair);
                self.pairs.borrow_mut().push(pair);
            }
            (Some(one), None) | (None, Some(one)) => self.body.append(&one),
            (None, None) => {}
        }
    }
}

impl Page for Speech {
    fn tools(&self) -> Option<gtk::Widget> {
        Some(self.ranges.clone().upcast())
    }

    fn refresh(self: Rc<Self>) {
        let mine = self.asked.get() + 1;
        self.asked.set(mine);
        let path = match self.days.get() {
            Some(n) => format!("/api/stats?days={n}"),
            None => "/api/stats".into(),
        };
        net::ask(path, move |got| {
            // A slow answer for a range nobody looks at any more.
            if self.asked.get() != mine {
                return;
            }
            self.body.remove_css_class("stale");
            match got {
                Ok(d) => {
                    // Everything but the time it was made.
                    let mut d = d;
                    if let Some(o) = d.as_object_mut() {
                        o.remove("generated_at");
                    }
                    let key = d.to_string();
                    if *self.shown.borrow() != key || !self.slot.is_shown() {
                        self.render(&d);
                        *self.shown.borrow_mut() = key;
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

fn orient(pair: &gtk::Box, wide: bool) {
    pair.set_orientation(if wide { gtk::Orientation::Horizontal } else { gtk::Orientation::Vertical });
    // Equal shares are for columns; stacked, each keeps its own height.
    pair.set_homogeneous(wide);
    pair.set_spacing(if wide { 56 } else { 44 });
}

fn list(v: &Value) -> &[Value] {
    v.as_array().map(Vec::as_slice).unwrap_or_default()
}

/// 9 for 9.0, 0.62 for 0.62.
fn plain(n: f64) -> String {
    if n.fract() == 0.0 { format!("{n:.0}") } else { n.to_string() }
}

fn heading(title: &str, aside: Option<&str>) -> gtk::Widget {
    let h = label(title, &["section"]);
    h.set_accessible_role(gtk::AccessibleRole::Heading);
    let Some(aside) = aside else { return h.upcast() };
    let line = adw::WrapBox::builder()
        .child_spacing(16)
        .line_spacing(2)
        .justify(adw::JustifyMode::Spread)
        .justify_last_line(true)
        .build();
    line.append(&h);
    line.append(&label(aside, &["quiet", "fine"]));
    line.upcast()
}

fn section(title: &str, aside: Option<&str>, view: impl View + 'static) -> gtk::Box {
    let b = gtk::Box::new(gtk::Orientation::Vertical, 14);
    b.append(&heading(title, aside));
    b.append(&Chart::new(title, view));
    b
}

pub fn day_marks(d: &Value) -> Vec<DayMark> {
    list(&d["per_day"])
        .iter()
        .filter_map(|r| {
            Some(DayMark {
                day: day::parse(r["date"].as_str()?)?,
                words: r["words"].as_i64(),
                dictations: r["dictations"].as_i64().unwrap_or(0),
            })
        })
        .collect()
}

fn hero(d: &Value, wide: bool) -> (gtk::Box, gtk::Grid, Vec<gtk::Box>) {
    let t = &d["totals"];
    let b = gtk::Box::new(gtk::Orientation::Vertical, 4);
    let words = t["words"].as_i64().unwrap_or(0);
    let (n, unit) =
        if words > 0 { (words, s::WORDS_SPOKEN) } else { (t["dictations"].as_i64().unwrap_or(0), s::DICTATIONS_SPOKEN) };
    let line = gtk::Box::new(gtk::Orientation::Horizontal, 14);
    let number = label(&s::number(n), &["hero"]);
    number.set_wrap(false);
    let unit = label(unit, &["hero-unit"]);
    unit.set_wrap(false);
    number.set_valign(gtk::Align::Baseline);
    unit.set_valign(gtk::Align::Baseline);
    line.append(&number);
    line.append(&unit);
    b.append(&line);
    let mut days = day_marks(d);
    if d["days"].is_null() {
        // Everything starts with the first day that has words.
        days.drain(..days.iter().position(|d| d.words.is_some_and(|n| n > 0)).unwrap_or(0));
    }
    if words > 0 && !days.is_empty() {
        b.append(&Chart::new(s::PER_DAY, Wave { days, height: 210.0 }));
    }

    let mut figures: Vec<(String, &str, Option<String>)> = Vec::new();
    if let Some(h) = t["time_saved_hours_vs_typing_40wpm"].as_f64().filter(|h| *h > 0.0) {
        figures.push((s::hours(h), s::FIG_SAVED, None));
    }
    if let Some(h) = t["hours_spoken"].as_f64().filter(|h| *h > 0.0) {
        figures.push((s::hours(h), s::FIG_HOURS, None));
    }
    if words > 0 {
        figures.push((s::number(t["dictations"].as_i64().unwrap_or(0)), s::FIG_DICTATIONS, None));
    }
    let streak = &d["streak_days"];
    if let Some(n) = streak["current"].as_i64() {
        figures.push((s::number(n), s::FIG_STREAK, streak["longest"].as_i64().map(s::longest_streak)));
    }
    if let Some(n) = d["vocabulary_size"].as_i64().filter(|n| *n > 0) {
        figures.push((s::number(n), s::FIG_VOCABULARY, None));
    }
    if d["corrections"]["n"].as_i64().unwrap_or(0) > 0 {
        if let Some(n) = d["corrections"]["total"].as_i64() {
            figures.push((s::times(n), s::FIG_CORRECTIONS, None));
        }
    }
    let cells = figures
        .into_iter()
        .map(|(value, name, more)| {
            let cell = gtk::Box::new(gtk::Orientation::Vertical, 2);
            let v = label(&value, &["figure"]);
            v.set_wrap(false);
            cell.append(&v);
            cell.append(&label(name, &["figure-name"]));
            if let Some(more) = more {
                cell.append(&label(&more, &["figure-name"]));
            }
            cell
        })
        .collect::<Vec<_>>();
    let grid = gtk::Grid::builder().column_homogeneous(true).column_spacing(16).row_spacing(24).margin_top(28).build();
    lay_out(&grid, &cells, wide);
    b.append(&grid);
    (b, grid, cells)
}

/// The figures in one line, or three to a line.
fn lay_out(grid: &gtk::Grid, cells: &[gtk::Box], wide: bool) {
    let across = if wide { cells.len().max(1) } else { 3 };
    for (i, c) in cells.iter().enumerate() {
        if c.parent().is_some() {
            grid.remove(c);
        }
        grid.attach(c, (i % across) as i32, (i / across) as i32, 1, 1);
    }
}

/// The rows of a counted list. total turns a count into "1 in n words".
fn ranks(title: &str, rows: &Value, key: &str, color: gtk::gdk::RGBA, total: i64) -> Option<gtk::Box> {
    let rows: Vec<Rank> = list(rows)
        .iter()
        .take(10)
        .filter_map(|r| {
            let n = r["count"].as_i64().filter(|n| *n > 0)?;
            Some(Rank {
                name: r[key].as_str()?.to_string(),
                value: n as f64,
                shown: s::number(n),
                tip: (total > 0).then(|| s::every_tip(total / n)),
            })
        })
        .collect();
    (!rows.is_empty()).then(|| section(title, None, Ranks { rows, color }))
}

fn filler_words(counts: &Value) -> Option<gtk::Box> {
    let mut rows: Vec<(String, i64)> = counts
        .as_object()?
        .iter()
        .filter_map(|(k, v)| Some((k.clone(), v.as_i64().filter(|n| *n > 0)?)))
        .collect();
    rows.sort_by_key(|(_, n)| -n);
    let all: i64 = rows.iter().map(|(_, n)| n).sum();
    let rows: Vec<Rank> = rows
        .into_iter()
        .take(6)
        .map(|(name, n)| Rank {
            name,
            value: n as f64,
            shown: s::number(n),
            tip: Some(s::share_tip(n as f64 / all as f64 * 100.0)),
        })
        .collect();
    (!rows.is_empty()).then(|| section(s::FILLER_WORDS, None, Ranks { rows, color: chart::FILLER }))
}

fn apps(v: &Value) -> Option<gtk::Box> {
    let rows: Vec<Rank> = list(&v["share"])
        .iter()
        .take(8)
        .filter_map(|r| {
            Some(Rank {
                name: r["app"].as_str().filter(|a| !a.is_empty())?.to_string(),
                value: r["count"].as_f64()?,
                shown: s::number(r["count"].as_i64()?),
                tip: r["share"].as_f64().map(|p| s::share_tip(p * 100.0)),
            })
        })
        .collect();
    // All of it in one app is not worth a chart.
    (rows.len() > 1).then(|| section(s::APPS, None, Ranks { rows, color: chart::SPEECH }))
}

fn histogram(
    title: &str,
    rows: &Value,
    color: gtk::gdk::RGBA,
    aside: Option<String>,
    tip: fn(&str, i64, f64) -> String,
    whole: bool,
) -> Option<gtk::Box> {
    let rows = list(rows);
    let all: i64 = rows.iter().filter_map(|r| r["count"].as_i64()).sum();
    if all == 0 {
        return None;
    }
    let buckets = rows
        .iter()
        .filter_map(|r| {
            let (from, n) = (r["from"].as_f64()?, r["count"].as_i64()?);
            let range = match r["to"].as_f64() {
                // Whole numbers stop one short of the next bar.
                Some(to) if whole => s::span(&plain(from), &plain(to - 1.0)),
                Some(to) => s::span(&plain(from), &plain(to)),
                None => s::or_more(&plain(from)),
            };
            Some(Bucket { edge: plain(from), count: n, tip: tip(&range, n, n as f64 / all as f64 * 100.0) })
        })
        .collect();
    Some(section(title, aside.as_deref(), Histogram { buckets, color }))
}

/// Pace is drawn against the speaker's own median: the count of words per
/// minute reads high, its movement does not.
fn pace(v: &Value) -> Option<gtk::Box> {
    let usual = v["median"].as_f64().filter(|m| *m > 0.0)?;
    let points: Vec<Point> = list(&v["weekly"])
        .iter()
        .filter_map(|r| {
            let day = day::week_start(r["week"].as_str()?)?;
            let value = (r["wpm"].as_f64()? / usual - 1.0) * 100.0;
            Some(Point { day, value, tip: s::pace_tip(&day::short(day), value) })
        })
        .collect();
    (points.len() > 1).then(|| {
        section(
            s::PACE,
            None,
            Trend { points, color: chart::SPEECH, around: Some(s::USUAL.into()), label: |v| format!("{v:+.0}%") },
        )
    })
}

fn fillers(v: &Value) -> Option<gtk::Box> {
    let points: Vec<Point> = list(&v["weekly"])
        .iter()
        .filter_map(|r| {
            let day = day::week_start(r["week"].as_str()?)?;
            let value = r["per_100_words"].as_f64()?;
            Some(Point { day, value, tip: s::fillers_tip(&day::short(day), value) })
        })
        .collect();
    (points.len() > 1)
        .then(|| section(s::FILLERS, None, Trend { points, color: chart::FILLER, around: None, label: |v| plain((v * 100.0).round() / 100.0) }))
}

/// Words that are new lately, the more telling the larger.
fn distinctive(v: &Value) -> Option<gtk::Box> {
    let rows: Vec<(&str, f64, i64, i64)> = list(v)
        .iter()
        .filter_map(|r| Some((r["word"].as_str()?, r["z"].as_f64()?, r["recent"].as_i64()?, r["before"].as_i64()?)))
        .collect();
    let (first, last) = (rows.first()?, rows.last()?);
    let (hi, lo) = (first.1, last.1);
    let flow = adw::WrapBox::builder().child_spacing(20).line_spacing(8).build();
    for (word, z, recent, before) in &rows {
        let t = if hi > lo { (z - lo) / (hi - lo) } else { 1.0 };
        let w = gtk::Label::builder()
            .label(*word)
            .css_classes(["said"])
            .tooltip_text(s::distinctive_tip(*recent, *before))
            .valign(gtk::Align::Baseline)
            .build();
        let attrs = gtk::pango::AttrList::new();
        attrs.insert(gtk::pango::AttrSize::new_size_absolute(((14.0 + 16.0 * t) * gtk::pango::SCALE as f64) as i32));
        let c = |a: f64, b: f64| ((a + (b - a) * t) * 257.0) as u16;
        attrs.insert(gtk::pango::AttrColor::new_foreground(c(158.0, 127.0), c(170.0, 179.0), c(182.0, 212.0)));
        w.set_attributes(Some(&attrs));
        flow.append(&w);
    }
    let b = gtk::Box::new(gtk::Orientation::Vertical, 14);
    b.append(&heading(s::DISTINCTIVE, None));
    b.append(&flow);
    Some(b)
}
