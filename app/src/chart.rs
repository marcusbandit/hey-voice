//! The charts, drawn with GSK. A Chart is the widget: it owns the pointer, the
//! keyboard and the tooltip. A View knows one kind of picture and its marks.

use gtk::prelude::*;
use gtk::subclass::prelude::*;
use gtk::{gdk, glib, graphene, gsk, pango};
use std::cell::{Cell, RefCell};
use std::rc::Rc;

const fn rgb(hex: u32) -> gdk::RGBA {
    gdk::RGBA::new(
        ((hex >> 16) & 255) as f32 / 255.0,
        ((hex >> 8) & 255) as f32 / 255.0,
        (hex & 255) as f32 / 255.0,
        1.0,
    )
}

const INK: gdk::RGBA = rgb(0xd0d7dd);
const FAINT: gdk::RGBA = rgb(0x8a95a1);
const LINE: gdk::RGBA = rgb(0x262b31);
const GROUND: gdk::RGBA = rgb(0x0f1114);
const EMPTY: gdk::RGBA = rgb(0x181b1f);
const TIP: gdk::RGBA = rgb(0x2b3138);
/// What is said, what is silence, what is filler: one colour each, everywhere.
pub const SPEECH: gdk::RGBA = rgb(0x7fb3d4);
pub const SILENCE: gdk::RGBA = rgb(0xd8c48c);
pub const FILLER: gdk::RGBA = rgb(0xff7a4d);

fn fade(c: gdk::RGBA, alpha: f32) -> gdk::RGBA {
    gdk::RGBA::new(c.red(), c.green(), c.blue(), alpha)
}

fn mix(a: gdk::RGBA, b: gdk::RGBA, t: f32) -> gdk::RGBA {
    let f = |x: f32, y: f32| x + (y - x) * t;
    gdk::RGBA::new(f(a.red(), b.red()), f(a.green(), b.green()), f(a.blue(), b.blue()), 1.0)
}

fn lit(c: gdk::RGBA) -> gdk::RGBA {
    mix(c, rgb(0xffffff), 0.45)
}

// ---------- drawing ----------

pub struct Pen<'a> {
    snap: &'a gtk::Snapshot,
    widget: &'a gtk::Widget,
}

impl Pen<'_> {
    fn layout(&self, text: &str, size: f32, bold: bool) -> pango::Layout {
        let layout = self.widget.create_pango_layout(Some(text));
        let mut font = pango::FontDescription::new();
        font.set_family("Noto Sans Mono");
        font.set_absolute_size((size * pango::SCALE as f32) as f64);
        if bold {
            font.set_weight(pango::Weight::Semibold);
        }
        layout.set_font_description(Some(&font));
        layout
    }

    fn width(&self, text: &str, size: f32) -> f32 {
        self.layout(text, size, false).pixel_size().0 as f32
    }

    /// Text around x: align 0 starts there, 0.5 is centred, 1 ends there. y is the top.
    fn text(&self, text: &str, x: f32, y: f32, align: f32, size: f32, color: &gdk::RGBA) {
        self.put(&self.layout(text, size, false), x, y, align, color);
    }

    fn put(&self, layout: &pango::Layout, x: f32, y: f32, align: f32, color: &gdk::RGBA) {
        let w = layout.pixel_size().0 as f32;
        self.snap.save();
        self.snap.translate(&graphene::Point::new((x - w * align).round(), y.round()));
        self.snap.append_layout(layout, color);
        self.snap.restore();
    }

    fn rect(&self, x: f32, y: f32, w: f32, h: f32, top: f32, bottom: f32, color: &gdk::RGBA) {
        let bounds = graphene::Rect::new(x, y, w, h);
        let limit = (w / 2.0).min(h / 2.0).max(0.0);
        let (t, b) = (top.min(limit), bottom.min(limit));
        let (t, b) = (graphene::Size::new(t, t), graphene::Size::new(b, b));
        self.snap.push_rounded_clip(&gsk::RoundedRect::new(bounds, t, t, b, b));
        self.snap.append_color(color, &bounds);
        self.snap.pop();
    }

    fn line(&self, points: &[(f32, f32)], width: f32, dash: &[f32], color: &gdk::RGBA) {
        let path = gsk::PathBuilder::new();
        for (i, (x, y)) in points.iter().enumerate() {
            if i == 0 { path.move_to(*x, *y) } else { path.line_to(*x, *y) }
        }
        let stroke = gsk::Stroke::builder(width)
            .line_cap(gsk::LineCap::Round)
            .line_join(gsk::LineJoin::Round)
            .dash(dash)
            .build();
        self.snap.append_stroke(&path.to_path(), &stroke, color);
    }

    fn dot(&self, x: f32, y: f32, r: f32, color: &gdk::RGBA) {
        for (r, c) in [(r + 2.0, &GROUND), (r, color)] {
            let path = gsk::PathBuilder::new();
            path.add_circle(&graphene::Point::new(x, y), r);
            self.snap.append_fill(&path.to_path(), gsk::FillRule::Winding, c);
        }
    }

    /// The tooltip, above its mark when there is room and below it when not.
    fn tip(&self, text: &str, w: f32, h: f32, (x, top, bottom): (f32, f32, f32)) {
        let layout = self.layout(text, 12.0, false);
        let widest = (w - 20.0).max(60.0);
        if layout.pixel_size().0 as f32 > widest {
            layout.set_width((widest * pango::SCALE as f32) as i32);
        }
        let (tw, th) = layout.pixel_size();
        let (bw, bh) = (tw as f32 + 20.0, th as f32 + 12.0);
        let bx = (x - bw / 2.0).clamp(0.0, (w - bw).max(0.0));
        let by = if top - bh - 6.0 >= 0.0 { top - bh - 6.0 } else { (bottom + 6.0).min(h - bh).max(0.0) };
        self.rect(bx, by, bw, bh, 6.0, 6.0, &TIP);
        self.put(&layout, bx + 10.0, by + 6.0, 0.0, &INK);
    }
}

pub trait View {
    fn height(&self) -> f32;
    /// Marks at this width; a wide range is drawn in weeks on a narrow window.
    fn count(&self, w: f32) -> usize;
    fn hit(&self, w: f32, x: f32, y: f32) -> Option<usize>;
    /// Where a mark is: its centre, top and bottom.
    fn spot(&self, w: f32, i: usize) -> (f32, f32, f32);
    fn tip(&self, w: f32, i: usize) -> Option<String>;
    fn draw(&self, pen: &Pen, w: f32, hover: Option<usize>);
    /// How many marks up or down moves.
    fn row(&self) -> usize {
        1
    }
}

// ---------- the widget ----------

mod imp {
    use super::*;

    #[derive(Default)]
    pub struct Chart {
        pub view: RefCell<Option<Rc<dyn View>>>,
        pub hover: Cell<Option<usize>>,
    }

    #[glib::object_subclass]
    impl ObjectSubclass for Chart {
        const NAME: &'static str = "VoiceChart";
        type Type = super::Chart;
        type ParentType = gtk::Widget;

        fn class_init(klass: &mut Self::Class) {
            klass.set_css_name("chart");
            klass.set_accessible_role(gtk::AccessibleRole::Img);
        }
    }

    impl ObjectImpl for Chart {
        fn constructed(&self) {
            self.parent_constructed();
            let chart = self.obj();
            chart.set_focusable(true);
            chart.set_hexpand(true);
            let motion = gtk::EventControllerMotion::new();
            let weak = chart.downgrade();
            motion.connect_motion(move |_, x, y| {
                if let Some(c) = weak.upgrade() {
                    let view = c.imp().view.borrow().clone();
                    c.point(view.and_then(|v| v.hit(c.width() as f32, x as f32, y as f32)));
                }
            });
            let weak = chart.downgrade();
            motion.connect_leave(move |_| {
                if let Some(c) = weak.upgrade() {
                    c.point(None);
                }
            });
            chart.add_controller(motion);
            let keys = gtk::EventControllerKey::new();
            let weak = chart.downgrade();
            keys.connect_key_pressed(move |_, key, _, _| {
                let Some(c) = weak.upgrade() else { return glib::Propagation::Proceed };
                let Some(view) = c.imp().view.borrow().clone() else { return glib::Propagation::Proceed };
                let step = match key {
                    gdk::Key::Left => -1,
                    gdk::Key::Right => 1,
                    gdk::Key::Up if view.row() > 1 => -(view.row() as i64),
                    gdk::Key::Down if view.row() > 1 => view.row() as i64,
                    _ => return glib::Propagation::Proceed,
                };
                let last = view.count(c.width() as f32) as i64 - 1;
                let next = match c.imp().hover.get() {
                    Some(i) => i as i64 + step,
                    None if step < 0 => last,
                    None => 0,
                };
                if (0..=last).contains(&next) {
                    c.point(Some(next as usize));
                }
                glib::Propagation::Stop
            });
            chart.add_controller(keys);
            let focus = gtk::EventControllerFocus::new();
            let weak = chart.downgrade();
            focus.connect_leave(move |_| {
                if let Some(c) = weak.upgrade() {
                    c.point(None);
                }
            });
            chart.add_controller(focus);
        }
    }

    impl WidgetImpl for Chart {
        fn measure(&self, orientation: gtk::Orientation, _: i32) -> (i32, i32, i32, i32) {
            if orientation == gtk::Orientation::Horizontal {
                return (120, 400, -1, -1);
            }
            let h = self.view.borrow().as_ref().map_or(0.0, |v| v.height()) as i32;
            (h, h, -1, -1)
        }

        fn snapshot(&self, snapshot: &gtk::Snapshot) {
            let Some(view) = self.view.borrow().clone() else { return };
            let chart = self.obj();
            let (w, h) = (chart.width() as f32, chart.height() as f32);
            let pen = Pen { snap: snapshot, widget: chart.upcast_ref() };
            let hover = self.hover.get().filter(|i| *i < view.count(w));
            view.draw(&pen, w, hover);
            if let Some(i) = hover {
                if let Some(text) = view.tip(w, i) {
                    pen.tip(&text, w, h, view.spot(w, i));
                }
            }
        }
    }
}

glib::wrapper! {
    pub struct Chart(ObjectSubclass<imp::Chart>)
        @extends gtk::Widget,
        @implements gtk::Accessible, gtk::Buildable, gtk::ConstraintTarget;
}

impl Chart {
    pub fn new(title: &str, view: impl View + 'static) -> Self {
        let chart: Self = glib::Object::new();
        chart.update_property(&[gtk::accessible::Property::Label(title)]);
        chart.imp().view.replace(Some(Rc::new(view)));
        chart
    }

    fn point(&self, i: Option<usize>) {
        if self.imp().hover.replace(i) != i {
            self.queue_draw();
        }
    }
}

// ---------- days, as a recording ----------

pub struct DayMark {
    pub day: crate::day::Day,
    /// None when words were not kept that day.
    pub words: Option<i64>,
    pub dictations: i64,
}

/// Words per day as a waveform: one bar a day, mirrored around the middle.
pub struct Wave {
    pub days: Vec<DayMark>,
    pub height: f32,
}

struct Bin {
    from: usize,
    to: usize,
    words: Option<i64>,
}

impl Wave {
    /// Days in one bar.
    fn step(&self, w: f32) -> usize {
        let n = self.days.len().max(1) as f32;
        if w / n >= 2.5 {
            1
        } else if w * 7.0 / n >= 4.0 {
            7
        } else {
            30
        }
    }

    fn bins(&self, w: f32) -> Vec<Bin> {
        let n = self.days.len();
        let step = self.step(w);
        let mut from = 0;
        // The short bar, if any, is the oldest.
        let mut to = if n % step == 0 { step } else { n % step };
        let mut out = Vec::new();
        while from < n {
            let words: Vec<i64> = self.days[from..to].iter().filter_map(|d| d.words).collect();
            out.push(Bin { from, to, words: (!words.is_empty()).then(|| words.iter().sum()) });
            from = to;
            to += step;
        }
        out
    }

    fn middle(&self) -> (f32, f32) {
        let (top, bottom) = (20.0, self.height - 26.0);
        ((top + bottom) / 2.0, (bottom - top) / 2.0)
    }

    fn reach(&self, bins: &[Bin], i: usize) -> f32 {
        let most = bins.iter().filter_map(|b| b.words).max().unwrap_or(1).max(1) as f32;
        bins[i].words.map_or(0.0, |v| (v as f32 / most * self.middle().1).max(1.0))
    }
}

impl View for Wave {
    fn height(&self) -> f32 {
        self.height
    }

    fn count(&self, w: f32) -> usize {
        self.days.len().div_ceil(self.step(w))
    }

    fn hit(&self, w: f32, x: f32, _: f32) -> Option<usize> {
        let n = self.count(w);
        (n > 0).then(|| ((x / w * n as f32).max(0.0) as usize).min(n - 1))
    }

    fn spot(&self, w: f32, i: usize) -> (f32, f32, f32) {
        let bins = self.bins(w);
        let (mid, _) = self.middle();
        let reach = self.reach(&bins, i);
        ((i as f32 + 0.5) * w / bins.len() as f32, mid - reach, mid + reach)
    }

    fn tip(&self, w: f32, i: usize) -> Option<String> {
        let bins = self.bins(w);
        let b = &bins[i];
        let (a, z) = (&self.days[b.from], &self.days[b.to - 1]);
        let when = if b.to - b.from == 1 {
            crate::day::long(a.day)
        } else {
            crate::strings::span(&crate::day::short(a.day), &crate::day::short(z.day))
        };
        Some(match b.words {
            Some(n) => crate::strings::words_tip(&when, n),
            None => crate::strings::wordless_tip(&when, self.days[b.from..b.to].iter().map(|d| d.dictations).sum()),
        })
    }

    fn draw(&self, pen: &Pen, w: f32, hover: Option<usize>) {
        let bins = self.bins(w);
        if bins.is_empty() {
            return;
        }
        let slot = w / bins.len() as f32;
        let thick = (slot * 0.62).clamp(1.5, 18.0);
        let (mid, _) = self.middle();
        let peak = (0..bins.len()).max_by_key(|i| bins[*i].words.unwrap_or(-1));
        for (i, b) in bins.iter().enumerate() {
            let x = (i as f32 + 0.5) * slot;
            match b.words {
                // Nothing said, and words not kept, both leave the thread bare;
                // the tooltip tells them apart.
                None | Some(0) => {
                    let c = if hover == Some(i) { INK } else { LINE };
                    pen.rect(x - thick / 2.0, mid - 1.0, thick, 2.0, 1.0, 1.0, &c);
                }
                Some(_) => {
                    let r = self.reach(&bins, i);
                    let c = if hover == Some(i) { lit(SPEECH) } else { SPEECH };
                    pen.rect(x - thick / 2.0, mid - r, thick, 2.0 * r, thick / 2.0, thick / 2.0, &c);
                }
            }
        }
        if let (Some(i), None) = (peak, hover) {
            if let Some(n) = bins[i].words.filter(|n| *n > 0) {
                let text = crate::strings::number(n);
                let half = pen.width(&text, 12.0) / 2.0;
                let x = ((i as f32 + 0.5) * slot).clamp(half, (w - half).max(half));
                pen.text(&text, x, 0.0, 0.5, 12.0, &INK);
            }
        }
        // Dates: every day of a week, every Monday of two months, else the months.
        let y = self.height - 18.0;
        let n = self.days.len();
        let mut free = 0.0;
        for (i, b) in bins.iter().enumerate() {
            let day = self.days[b.from].day;
            let label = if n <= 7 {
                crate::strings::WEEKDAYS_SHORT[crate::day::weekday(day)].to_string()
            } else if n <= 75 {
                match (b.from..b.to).find(|k| crate::day::weekday(self.days[*k].day) == 0) {
                    Some(k) => crate::day::short(self.days[k].day),
                    None => continue,
                }
            } else {
                match (b.from..b.to).find(|k| crate::day::civil(self.days[*k].day).2 == 1) {
                    Some(k) => crate::strings::MONTHS_SHORT[crate::day::civil(self.days[k].day).1 - 1].to_string(),
                    None => continue,
                }
            };
            let lw = pen.width(&label, 11.0);
            let x = (i as f32 + 0.5) * slot - lw / 2.0;
            if x < free || x + lw > w {
                continue;
            }
            free = x + lw + 14.0;
            pen.text(&label, x, y, 0.0, 11.0, &FAINT);
        }
    }
}

// ---------- weekday by hour ----------

pub struct Heat {
    /// Seven days from Monday, 24 hours each.
    pub counts: Vec<Vec<i64>>,
}

const HEAT_LEFT: f32 = 38.0;
const HEAT_ROW: f32 = 22.0;

impl Heat {
    fn cell(w: f32) -> f32 {
        (w - HEAT_LEFT) / 24.0
    }
}

impl View for Heat {
    fn height(&self) -> f32 {
        HEAT_ROW * 7.0 + 22.0
    }

    fn count(&self, _: f32) -> usize {
        168
    }

    fn row(&self) -> usize {
        24
    }

    fn hit(&self, w: f32, x: f32, y: f32) -> Option<usize> {
        let (col, row) = ((x - HEAT_LEFT) / Self::cell(w), y / HEAT_ROW);
        ((0.0..24.0).contains(&col) && (0.0..7.0).contains(&row)).then_some(row as usize * 24 + col as usize)
    }

    fn spot(&self, w: f32, i: usize) -> (f32, f32, f32) {
        let y = (i / 24) as f32 * HEAT_ROW;
        (HEAT_LEFT + ((i % 24) as f32 + 0.5) * Self::cell(w), y, y + HEAT_ROW - 2.0)
    }

    fn tip(&self, _: f32, i: usize) -> Option<String> {
        Some(crate::strings::hour_tip(i / 24, i % 24, self.counts[i / 24][i % 24]))
    }

    fn draw(&self, pen: &Pen, w: f32, hover: Option<usize>) {
        let most = self.counts.iter().flatten().copied().max().unwrap_or(0).max(1) as f32;
        let cell = Self::cell(w);
        for (row, hours) in self.counts.iter().enumerate() {
            let y = row as f32 * HEAT_ROW;
            pen.text(crate::strings::WEEKDAYS_SHORT[row], 0.0, y + 2.0, 0.0, 11.0, &FAINT);
            for (col, n) in hours.iter().enumerate() {
                let c = if *n == 0 {
                    EMPTY
                } else {
                    mix(rgb(0x1f2f3c), rgb(0xa9d6f2), (*n as f32 / most).powf(0.8))
                };
                let c = if hover == Some(row * 24 + col) { INK } else { c };
                pen.rect(HEAT_LEFT + col as f32 * cell, y, cell - 2.0, HEAT_ROW - 2.0, 3.0, 3.0, &c);
            }
        }
        for hour in (0..24).step_by(if cell < 18.0 { 6 } else { 3 }) {
            pen.text(&format!("{hour:02}"), HEAT_LEFT + hour as f32 * cell, HEAT_ROW * 7.0 + 4.0, 0.0, 11.0, &FAINT);
        }
    }
}

// ---------- a distribution ----------

pub struct Bucket {
    /// The lower edge, as printed under the bar.
    pub edge: String,
    pub count: i64,
    pub tip: String,
}

pub struct Histogram {
    pub buckets: Vec<Bucket>,
    pub color: gdk::RGBA,
}

const HIST_PLOT: f32 = 130.0;
const HIST_TOP: f32 = 20.0;

impl Histogram {
    fn bar(&self, i: usize) -> f32 {
        let most = self.buckets.iter().map(|b| b.count).max().unwrap_or(1).max(1) as f32;
        let n = self.buckets[i].count as f32;
        if n == 0.0 { 0.0 } else { (n / most * HIST_PLOT).max(2.0) }
    }
}

impl View for Histogram {
    fn height(&self) -> f32 {
        HIST_TOP + HIST_PLOT + 24.0
    }

    fn count(&self, _: f32) -> usize {
        self.buckets.len()
    }

    fn hit(&self, w: f32, x: f32, _: f32) -> Option<usize> {
        let n = self.buckets.len();
        Some(((x / w * n as f32).max(0.0) as usize).min(n - 1))
    }

    fn spot(&self, w: f32, i: usize) -> (f32, f32, f32) {
        let bottom = HIST_TOP + HIST_PLOT;
        ((i as f32 + 0.5) * w / self.buckets.len() as f32, bottom - self.bar(i), bottom)
    }

    fn tip(&self, _: f32, i: usize) -> Option<String> {
        Some(self.buckets[i].tip.clone())
    }

    fn draw(&self, pen: &Pen, w: f32, hover: Option<usize>) {
        let slot = w / self.buckets.len() as f32;
        let bottom = HIST_TOP + HIST_PLOT;
        let peak = (0..self.buckets.len()).max_by_key(|i| self.buckets[*i].count);
        for (i, b) in self.buckets.iter().enumerate() {
            let x = i as f32 * slot;
            let h = self.bar(i);
            let c = if hover == Some(i) { lit(self.color) } else { self.color };
            pen.rect(x, bottom - h, slot - 2.0, h, 4.0, 0.0, &c);
            pen.text(&b.edge, x, bottom + 7.0, 0.0, 11.0, &FAINT);
            if peak == Some(i) && hover.is_none() {
                pen.text(&crate::strings::number(b.count), x + slot / 2.0 - 1.0, bottom - h - 19.0, 0.5, 12.0, &INK);
            }
        }
        pen.rect(0.0, bottom, w - 2.0, 1.0, 0.0, 0.0, &LINE);
    }
}

// ---------- weeks ----------

pub struct Point {
    pub day: crate::day::Day,
    pub value: f64,
    pub tip: String,
}

pub struct Trend {
    pub points: Vec<Point>,
    pub color: gdk::RGBA,
    /// Grow from zero with a wash below the line, or hang around a named zero.
    pub around: Option<String>,
    pub label: fn(f64) -> String,
}

const TREND_TOP: f32 = 12.0;
const TREND_PLOT: f32 = 138.0;
const TREND_LEFT: f32 = 44.0;
const TREND_RIGHT: f32 = 8.0;

impl Trend {
    /// The value range and the step between the lines, on round numbers.
    fn scale(&self) -> (f64, f64, f64) {
        let hi = self.points.iter().map(|p| p.value).fold(0.0, f64::max);
        let lo = self.points.iter().map(|p| p.value).fold(0.0, f64::min);
        let raw = (hi - lo).max(1e-6) / 3.0;
        let mag = 10f64.powf(raw.log10().floor());
        let step = [1.0, 2.0, 2.5, 5.0, 10.0].iter().map(|m| m * mag).find(|s| *s >= raw).unwrap_or(10.0 * mag);
        ((lo / step).floor() * step, (hi / step).ceil() * step, step)
    }

    fn at(&self, w: f32, i: usize) -> (f32, f32) {
        let (first, last) = (self.points[0].day, self.points[self.points.len() - 1].day);
        let t = (self.points[i].day - first) as f32 / (last - first).max(1) as f32;
        (TREND_LEFT + 6.0 + t * (w - TREND_LEFT - TREND_RIGHT - 6.0), self.y(self.points[i].value))
    }

    fn y(&self, v: f64) -> f32 {
        let (lo, hi, _) = self.scale();
        TREND_TOP + ((hi - v) / (hi - lo).max(1e-9)) as f32 * TREND_PLOT
    }
}

impl View for Trend {
    fn height(&self) -> f32 {
        TREND_TOP + TREND_PLOT + 24.0
    }

    fn count(&self, _: f32) -> usize {
        self.points.len()
    }

    fn hit(&self, w: f32, x: f32, _: f32) -> Option<usize> {
        (0..self.points.len())
            .min_by(|a, b| (self.at(w, *a).0 - x).abs().total_cmp(&(self.at(w, *b).0 - x).abs()))
    }

    fn spot(&self, w: f32, i: usize) -> (f32, f32, f32) {
        let (x, y) = self.at(w, i);
        (x, y - 6.0, y + 6.0)
    }

    fn tip(&self, _: f32, i: usize) -> Option<String> {
        Some(self.points[i].tip.clone())
    }

    fn draw(&self, pen: &Pen, w: f32, hover: Option<usize>) {
        let (lo, hi, step) = self.scale();
        let mut v = lo;
        while v <= hi + step / 2.0 {
            let y = self.y(v);
            let zero = v.abs() < step / 1000.0;
            match &self.around {
                Some(name) if zero => {
                    pen.line(&[(TREND_LEFT, y), (w, y)], 1.5, &[5.0, 5.0], &fade(FAINT, 0.7));
                    pen.text(name, TREND_LEFT - 6.0, y - 7.0, 1.0, 11.0, &FAINT);
                }
                _ => {
                    pen.rect(TREND_LEFT, y, w - TREND_LEFT, 1.0, 0.0, 0.0, &LINE);
                    pen.text(&(self.label)(v), TREND_LEFT - 6.0, y - 7.0, 1.0, 11.0, &FAINT);
                }
            }
            v += step;
        }
        let line: Vec<(f32, f32)> = (0..self.points.len()).map(|i| self.at(w, i)).collect();
        if self.around.is_none() {
            let base = self.y(0.0);
            let path = gsk::PathBuilder::new();
            path.move_to(line[0].0, base);
            for (x, y) in &line {
                path.line_to(*x, *y);
            }
            path.line_to(line[line.len() - 1].0, base);
            path.close();
            pen.snap.append_fill(&path.to_path(), gsk::FillRule::Winding, &fade(self.color, 0.1));
        }
        pen.line(&line, 2.0, &[], &self.color);
        let shown = hover.unwrap_or(line.len() - 1);
        if hover.is_some() {
            pen.rect(line[shown].0 - 0.5, TREND_TOP, 1.0, TREND_PLOT, 0.0, 0.0, &fade(FAINT, 0.5));
        }
        pen.dot(line[shown].0, line[shown].1, 4.0, &if hover.is_some() { lit(self.color) } else { self.color });
        let mut free = 0.0;
        let each = self.points.len().div_ceil(((w - TREND_LEFT) / 90.0).max(1.0) as usize).max(1);
        for (i, p) in self.points.iter().enumerate().step_by(each) {
            let label = crate::day::short(p.day);
            let lw = pen.width(&label, 11.0);
            let x = (line[i].0 - lw / 2.0).max(TREND_LEFT);
            if x >= free && x + lw <= w {
                pen.text(&label, x, TREND_TOP + TREND_PLOT + 8.0, 0.0, 11.0, &FAINT);
                free = x + lw + 14.0;
            }
        }
    }
}

// ---------- a ranked list ----------

pub struct Rank {
    pub name: String,
    pub value: f64,
    pub shown: String,
    pub tip: Option<String>,
}

pub struct Ranks {
    pub rows: Vec<Rank>,
    pub color: gdk::RGBA,
}

const RANK_ROW: f32 = 30.0;

impl View for Ranks {
    fn height(&self) -> f32 {
        self.rows.len() as f32 * RANK_ROW - 4.0
    }

    fn count(&self, _: f32) -> usize {
        self.rows.len()
    }

    fn hit(&self, _: f32, _: f32, y: f32) -> Option<usize> {
        let i = (y / RANK_ROW).max(0.0) as usize;
        (i < self.rows.len()).then_some(i)
    }

    /// The tooltip sits in the row, left of the number.
    fn spot(&self, w: f32, i: usize) -> (f32, f32, f32) {
        let y = i as f32 * RANK_ROW;
        (w * 0.62, y, y + RANK_ROW - 4.0)
    }

    fn tip(&self, _: f32, i: usize) -> Option<String> {
        self.rows[i].tip.clone()
    }

    fn draw(&self, pen: &Pen, w: f32, hover: Option<usize>) {
        let most = self.rows.iter().map(|r| r.value).fold(0.0, f64::max).max(1e-9);
        for (i, r) in self.rows.iter().enumerate() {
            let y = i as f32 * RANK_ROW;
            let on = hover == Some(i);
            let bar = ((r.value / most) as f32 * w).max(4.0);
            pen.rect(0.0, y, bar, RANK_ROW - 4.0, 4.0, 4.0, &mix(GROUND, self.color, if on { 0.38 } else { 0.24 }));
            let number = pen.layout(&r.shown, 12.0, false);
            let nw = number.pixel_size().0 as f32;
            pen.put(&number, w - 8.0, y + 5.0, 1.0, if on { &INK } else { &FAINT });
            let name = pen.layout(&r.name, 14.5, false);
            // Ranked words are the speaker's own.
            if let Some(mut font) = name.font_description() {
                font.set_family("Literata");
                name.set_font_description(Some(&font));
            }
            name.set_ellipsize(pango::EllipsizeMode::End);
            name.set_width(((w - nw - 32.0).max(20.0) * pango::SCALE as f32) as i32);
            pen.put_left(&name, 10.0, y + 2.0, &INK);
        }
    }
}

impl Pen<'_> {
    /// A layout with a width of its own, which its ink may not fill.
    fn put_left(&self, layout: &pango::Layout, x: f32, y: f32, color: &gdk::RGBA) {
        self.snap.save();
        self.snap.translate(&graphene::Point::new(x, y.round()));
        self.snap.append_layout(layout, color);
        self.snap.restore();
    }
}
