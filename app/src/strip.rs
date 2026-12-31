//! A recording as you would recognise it: how long you talked, how loud, and
//! where you stopped to think. Press it to hear it from there.

use crate::chart::{SILENCE, SPEECH};
use crate::player::Player;
use crate::ui;
use adw::prelude::*;
use gtk::{cairo, gdk, gio, glib};
use std::cell::{Cell, RefCell};
use std::rc::Rc;

const RATE: f64 = 16000.0;
/// Loudness is kept for every slice of this long.
const SLICE: f64 = 0.05;
/// One bar and the gap after it.
const STEP: f64 = 5.0;
const BAR: f64 = 3.0;
const HEIGHT: i32 = 30;
/// A recording this long takes two thirds of the width. A longer one is always
/// longer, and none runs out of it.
const USUAL: f64 = 45.0;
/// Quieter than this share of the usual loudness is a pause.
const HUSH: f32 = 0.12;

#[derive(Clone, Debug, PartialEq)]
pub struct Shape {
    pub seconds: f64,
    /// 0 to 1 for every slice.
    loud: Vec<f32>,
}

/// The samples of a plain 16 bit mono WAV.
fn samples(file: &[u8]) -> Option<&[u8]> {
    if file.get(..4)? != b"RIFF" || file.get(8..12)? != b"WAVE" {
        return None;
    }
    let mut at = 12;
    while let Some(head) = file.get(at..at + 8) {
        let size = u32::from_le_bytes(head[4..].try_into().ok()?) as usize;
        let body = at + 8;
        if &head[..4] == b"data" {
            // A recording cut short says it is longer than it is.
            return Some(&file[body..file.len().min(body.saturating_add(size))]);
        }
        at = body.checked_add(size + size % 2)?;
    }
    None
}

fn shape(data: &[u8]) -> Shape {
    let slice = (RATE * SLICE) as usize * 2;
    let mut loud: Vec<f32> = data
        .chunks(slice)
        .map(|c| {
            let sum: f64 = c.chunks_exact(2).map(|b| (i16::from_le_bytes([b[0], b[1]]) as f64).powi(2)).sum();
            (sum / (c.len() / 2).max(1) as f64).sqrt() as f32
        })
        .collect();
    let mut order = loud.clone();
    order.sort_by(f32::total_cmp);
    // One knock on the desk must not flatten the rest.
    let top = order.get(order.len() * 97 / 100).copied().unwrap_or(1.0).max(1.0);
    loud.iter_mut().for_each(|l| *l = (*l / top).min(1.0));
    Shape { seconds: data.len() as f64 / 2.0 / RATE, loud }
}

pub fn read(path: &str) -> Option<Shape> {
    let file = std::fs::read(path).ok()?;
    let found = shape(samples(&file)?);
    (found.seconds > 0.1).then_some(found)
}

impl Shape {
    /// How loud each of n bars is; None where nobody spoke.
    fn bars(&self, n: usize) -> Vec<Option<f32>> {
        let per = self.loud.len() as f64 / n.max(1) as f64;
        (0..n)
            .map(|i| {
                let from = (i as f64 * per) as usize;
                let to = (((i + 1) as f64 * per) as usize).clamp(from + 1, self.loud.len().max(from + 1));
                let part = self.loud.get(from..to.min(self.loud.len()))?;
                let mean = part.iter().sum::<f32>() / part.len().max(1) as f32;
                (mean > HUSH).then_some(mean)
            })
            .collect()
    }
}

/// The part of a strip that is playing, 0 to 1.
type At = Rc<Cell<Option<f64>>>;

pub struct Strip {
    pub root: gtk::Box,
    area: gtk::DrawingArea,
    length: gtk::Label,
    shape: Rc<RefCell<Option<Shape>>>,
    at: At,
}

impl Strip {
    /// on_press gets the second that was pressed.
    pub fn new(on_press: impl Fn(f64) + 'static) -> Rc<Self> {
        let shape: Rc<RefCell<Option<Shape>>> = Rc::default();
        let at: At = Rc::default();
        let over: Rc<Cell<Option<f64>>> = Rc::default();
        let area = gtk::DrawingArea::builder().content_height(HEIGHT).hexpand(true).css_classes(["wave"]).build();
        area.set_cursor_from_name(Some("pointer"));
        let (s, a, o) = (shape.clone(), at.clone(), over.clone());
        area.set_draw_func(move |_, cr, w, h| {
            if let Some(shape) = &*s.borrow() {
                draw(cr, shape, w as f64, h as f64, a.get(), o.get());
            }
        });
        let press = gtk::GestureClick::new();
        let s = shape.clone();
        press.connect_pressed(move |g, _, x, _| {
            let Some(seconds) = s.borrow().as_ref().map(|s| s.seconds) else { return };
            let whole = g.widget().map_or(1.0, |w| wide(seconds, f64::from(w.width())));
            if x <= whole + STEP {
                on_press((x / whole).clamp(0.0, 1.0) * seconds);
            }
        });
        area.add_controller(press);
        let hover = gtk::EventControllerMotion::new();
        let (o, w) = (over.clone(), area.clone());
        hover.connect_motion(move |_, x, _| {
            o.set(Some(x));
            w.queue_draw();
        });
        let w = area.clone();
        hover.connect_leave(move |_| {
            over.set(None);
            w.queue_draw();
        });
        area.add_controller(hover);

        let length = ui::label("", &["quiet", "fine", "tnum"]);
        length.set_wrap(false);
        length.set_valign(gtk::Align::Center);
        let root = gtk::Box::builder().spacing(0).build();
        // The length follows the end of the recording, not the end of the line.
        let over = gtk::Overlay::builder().child(&area).hexpand(true).build();
        length.set_halign(gtk::Align::Start);
        length.set_can_target(false);
        over.add_overlay(&length);
        let s = shape.clone();
        over.connect_get_child_position(move |o, child| {
            let end = s.borrow().as_ref().map_or(0.0, |s| wide(s.seconds, f64::from(o.width()) - LABEL));
            let (_, w, _, _) = child.measure(gtk::Orientation::Horizontal, -1);
            Some(gdk::Rectangle::new(end as i32 + 8, 0, w, o.height()))
        });
        root.append(&over);
        Rc::new(Self { root, area, length, shape, at })
    }

    pub fn show(&self, shape: Shape) {
        self.length.set_label(&crate::strings::stamp(shape.seconds));
        *self.shape.borrow_mut() = Some(shape);
        self.area.queue_draw();
        self.root.queue_allocate();
    }

    pub fn seconds(&self) -> f64 {
        self.shape.borrow().as_ref().map_or(0.0, |s| s.seconds)
    }

    /// Follow the player for as long as it plays this recording.
    pub fn follow(self: &Rc<Self>, player: &Rc<Player>) {
        let (me, player) = (Rc::downgrade(self), player.clone());
        self.area.add_tick_callback(move |area, _| {
            let Some(me) = me.upgrade() else { return glib::ControlFlow::Break };
            if me.at.get().is_none() || !player.is_playing() {
                return glib::ControlFlow::Break;
            }
            me.at.set(Some(player.position()));
            area.queue_draw();
            glib::ControlFlow::Continue
        });
    }

    pub fn set_at(&self, at: Option<f64>) {
        self.at.set(at);
        self.area.queue_draw();
    }
}

/// Room kept for the length after the longest strip.
const LABEL: f64 = 52.0;

fn wide(seconds: f64, w: f64) -> f64 {
    let whole = (w.max(STEP) * (1.0 - (-seconds / USUAL).exp())).max(STEP * 3.0);
    (whole / STEP).round() * STEP
}

fn draw(cr: &cairo::Context, shape: &Shape, w: f64, h: f64, at: Option<f64>, over: Option<f64>) {
    let whole = wide(shape.seconds, w - LABEL);
    let bars = shape.bars((whole / STEP) as usize);
    let played = at.map(|a| a / shape.seconds * whole);
    let over = over.filter(|x| *x <= whole);
    cr.set_line_cap(cairo::LineCap::Round);
    cr.set_line_width(BAR);
    for (i, bar) in bars.iter().enumerate() {
        let x = i as f64 * STEP + BAR / 2.0;
        let c = if bar.is_some() { SPEECH } else { SILENCE };
        let lit = match (played, over) {
            (_, Some(o)) if x <= o => 1.0,
            (Some(p), _) if x <= p => 1.0,
            (Some(_), _) | (_, Some(_)) => 0.4,
            _ => 0.8,
        };
        cr.set_source_rgba(c.red().into(), c.green().into(), c.blue().into(), if bar.is_some() { lit } else { lit * 0.75 });
        let reach = bar.map_or(0.0, |b| f64::from(b.powf(0.8)) * (h - BAR) / 2.0);
        cr.move_to(x, h / 2.0 - reach);
        cr.line_to(x, h / 2.0 + reach + 0.01);
        let _ = cr.stroke();
    }
}

/// Somebody talking in a meeting, in seconds.
pub struct Part {
    pub from: f64,
    pub to: f64,
    pub you: bool,
}

/// A whole meeting: who talked when, and how much of the time.
pub fn talk(cr: &cairo::Context, parts: &[Part], seconds: f64, at: f64, w: f64, h: f64) {
    let n = (w / STEP) as usize;
    let per = seconds / n.max(1) as f64;
    // [others, you] for every bar.
    let mut said = vec![[0.0; 2]; n];
    for p in parts {
        for i in (p.from / per) as usize..n {
            let from = i as f64 * per;
            if from >= p.to {
                break;
            }
            said[i][usize::from(p.you)] += (p.to.min(from + per) - p.from.max(from)).max(0.0) / per;
        }
    }
    cr.set_line_cap(cairo::LineCap::Round);
    cr.set_line_width(BAR);
    for (i, [others, you]) in said.into_iter().enumerate() {
        let x = i as f64 * STEP + BAR / 2.0;
        let c = if you > 0.0 && you >= others { SPEECH } else { SILENCE };
        let quiet = you + others <= 0.0;
        let lit = if x / w * seconds <= at { 1.0 } else { 0.5 };
        cr.set_source_rgba(c.red().into(), c.green().into(), c.blue().into(), if quiet { lit * 0.4 } else { lit });
        let reach = if quiet { 0.0 } else { (0.25 + 0.75 * (you + others).min(1.0)) * (h - BAR - 6.0) / 2.0 };
        cr.move_to(x, h / 2.0 - reach);
        cr.line_to(x, h / 2.0 + reach + 0.01);
        let _ = cr.stroke();
    }
}

/// Reads recordings one after the other, away from the window.
pub fn load(jobs: Vec<(String, Rc<Strip>)>, on_shape: impl Fn(&str, Shape) + 'static) {
    glib::spawn_future_local(async move {
        for (path, strip) in jobs {
            // Drawn again since: the newer list reads what it needs.
            if Rc::strong_count(&strip) == 1 {
                continue;
            }
            let file = path.clone();
            if let Ok(Some(found)) = gio::spawn_blocking(move || read(&file)).await {
                strip.show(found.clone());
                on_shape(&path, found);
            }
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    fn wav(data: &[i16]) -> Vec<u8> {
        let mut out = b"RIFF\0\0\0\0WAVEfmt \x10\0\0\0".to_vec();
        out.extend([0u8; 16]);
        out.extend(b"data");
        out.extend(((data.len() * 2) as u32).to_le_bytes());
        data.iter().for_each(|s| out.extend(s.to_le_bytes()));
        out
    }

    #[test]
    fn talking_and_silence_are_told_apart() {
        let mut data = vec![8000i16; 16000];
        data.extend(vec![10i16; 16000]);
        let file = wav(&data);
        let s = shape(samples(&file).unwrap());
        assert_eq!(s.seconds, 2.0);
        let bars = s.bars(4);
        assert!(bars[0].unwrap() > 0.9 && bars[1].is_some());
        assert_eq!(bars[2..], [None, None]);
    }

    #[test]
    fn what_is_no_recording_draws_nothing() {
        assert!(samples(b"hello").is_none());
        assert!(samples(&wav(&[])).is_some_and(<[u8]>::is_empty));
        assert_eq!(shape(&[]).bars(3), [None, None, None]);
    }

    #[test]
    fn longer_talk_is_a_longer_strip() {
        assert!(wide(10.0, 700.0) < wide(30.0, 700.0));
        assert!(wide(73.0, 700.0) < wide(99.0, 700.0));
        assert!(wide(3600.0, 700.0) <= 700.0);
    }
}
