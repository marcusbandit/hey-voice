//! The voice as bars moving left, drawn on the display's own frames.

use gtk::prelude::*;
use gtk::{cairo, glib};
use std::cell::{Cell, RefCell};
use std::collections::VecDeque;
use std::rc::Rc;

const BARS: usize = 36;
const BAR: f64 = 3.0;
const STEP: f64 = 5.0;
const HEIGHT: i32 = 28;
/// One bar holds this much sound.
const PERIOD: f64 = 0.045;

#[derive(Clone, Copy, PartialEq)]
pub enum Mood {
    Still,
    Hearing,
    Thinking,
}

struct State {
    bars: RefCell<VecDeque<f64>>,
    /// The loudest since the last bar was closed. None when nothing came.
    now: Cell<Option<f64>>,
    since: Cell<f64>,
    mood: Cell<Mood>,
}

pub struct Wave {
    pub area: gtk::DrawingArea,
    state: Rc<State>,
}

fn clock(area: &impl IsA<gtk::Widget>) -> f64 {
    area.frame_clock().map_or(0.0, |c| c.frame_time() as f64 / 1e6)
}

impl Wave {
    pub fn new() -> Self {
        let state = Rc::new(State {
            bars: RefCell::new(VecDeque::from(vec![0.0; BARS + 1])),
            now: Cell::new(None),
            since: Cell::new(0.0),
            mood: Cell::new(Mood::Still),
        });
        let area = gtk::DrawingArea::builder()
            .content_width((BARS as f64 * STEP) as i32)
            .content_height(HEIGHT)
            .valign(gtk::Align::Center)
            .build();
        let st = state.clone();
        area.set_draw_func(move |area, cr, w, h| st.draw(cr, w as f64, h as f64, clock(area)));
        let st = state.clone();
        area.add_tick_callback(move |area, _| {
            if st.mood.get() != Mood::Still {
                st.advance(clock(area));
                area.queue_draw();
            }
            glib::ControlFlow::Continue
        });
        Self { area, state }
    }

    pub fn clear(&self) {
        self.state.bars.borrow_mut().iter_mut().for_each(|b| *b = 0.0);
        self.state.now.set(None);
    }

    pub fn push(&self, level: f64) {
        let level = level.clamp(0.0, 1.0);
        self.state.now.set(Some(self.state.now.get().map_or(level, |n| n.max(level))));
    }

    pub fn set_mood(&self, mood: Mood) {
        self.state.mood.set(mood);
    }
}

impl State {
    fn advance(&self, t: f64) {
        if self.mood.get() != Mood::Hearing {
            return;
        }
        // Hidden for a while: start again rather than catching up.
        if t - self.since.get() > 1.0 {
            self.since.set(t);
        }
        while t - self.since.get() >= PERIOD {
            self.since.set(self.since.get() + PERIOD);
            let mut bars = self.bars.borrow_mut();
            bars.pop_front();
            // Sound comes in bursts on some systems: a gap between two is not silence.
            let last = bars.back().copied().unwrap_or(0.0);
            bars.push_back(self.now.take().unwrap_or(last * 0.8));
        }
    }

    fn draw(&self, cr: &cairo::Context, w: f64, h: f64, t: f64) {
        let thinking = self.mood.get() == Mood::Thinking;
        let shift = if thinking { 0.0 } else { ((t - self.since.get()) / PERIOD).clamp(0.0, 1.0) * STEP };
        cr.set_line_width(BAR);
        cr.set_line_cap(cairo::LineCap::Round);
        for (i, level) in self.bars.borrow().iter().enumerate() {
            let x = i as f64 * STEP + BAR / 2.0 - shift;
            let edge = (x.min(w - x) / 24.0).clamp(0.0, 1.0);
            let (size, (r, g, b)) = if thinking {
                // The words are being worked out: one swell runs along the line.
                let at = (t * 1.1).fract() * (w + 80.0) - 40.0;
                let near = (-((x - at) / 22.0).powi(2)).exp();
                (0.08 + 0.32 * near, (0.50 + 0.2 * near, 0.70 + 0.1 * near, 0.83))
            } else {
                (level.powf(0.8), (1.0, 0.478, 0.302))
            };
            let half = (size * (h - BAR) / 2.0).max(0.2);
            cr.set_source_rgba(r, g, b, edge);
            cr.move_to(x, h / 2.0 - half);
            cr.line_to(x, h / 2.0 + half);
            let _ = cr.stroke();
        }
    }
}
