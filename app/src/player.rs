//! Plays a meeting from any point: ffmpeg finds the place and puts the two
//! tracks together, pw-play plays them.

use gtk::{gio, glib};
use std::cell::{Cell, RefCell};
use std::ffi::OsStr;
use std::rc::Rc;
use std::time::Instant;

pub struct Player {
    files: RefCell<Vec<String>>,
    length: Cell<f64>,
    /// Where it stands while nothing plays.
    rest: Cell<f64>,
    running: RefCell<Option<Running>>,
    changed: RefCell<Rc<dyn Fn(bool)>>,
}

struct Running {
    decoder: gio::Subprocess,
    speaker: gio::Subprocess,
    from: f64,
    since: Instant,
}

impl Player {
    pub fn new() -> Rc<Self> {
        Rc::new(Self {
            files: RefCell::default(),
            length: Cell::new(0.0),
            rest: Cell::new(0.0),
            running: RefCell::default(),
            changed: RefCell::new(Rc::new(|_| {})),
        })
    }

    /// Runs when playing starts or ends. False: it could not be played.
    pub fn on_change(&self, f: impl Fn(bool) + 'static) {
        *self.changed.borrow_mut() = Rc::new(f);
    }

    fn tell(&self, fine: bool) {
        let f = self.changed.borrow().clone();
        f(fine);
    }

    /// The same recording may move: the audio is compressed after the meeting.
    pub fn load(&self, files: Vec<String>, length: f64) {
        *self.files.borrow_mut() = files;
        self.length.set(length);
    }

    pub fn has_sound(&self) -> bool {
        !self.files.borrow().is_empty()
    }

    pub fn is_playing(&self) -> bool {
        self.running.borrow().is_some()
    }

    pub fn position(&self) -> f64 {
        match self.running.borrow().as_ref() {
            Some(r) => (r.from + r.since.elapsed().as_secs_f64()).min(self.length.get()),
            None => self.rest.get(),
        }
    }

    pub fn stop(&self) {
        let at = self.position();
        if let Some(r) = self.running.borrow_mut().take() {
            r.speaker.force_exit();
            r.decoder.force_exit();
        }
        self.rest.set(at);
    }

    pub fn pause(&self) {
        self.stop();
        self.tell(true);
    }

    /// Stand somewhere without a sound.
    pub fn put(&self, at: f64) {
        self.stop();
        self.rest.set(at.clamp(0.0, self.length.get()));
        self.tell(true);
    }

    pub fn play(self: &Rc<Self>, at: f64) {
        self.stop();
        let at = if at >= self.length.get() - 0.2 { 0.0 } else { at.max(0.0) };
        self.rest.set(at);
        let Some((decoder, speaker)) = self.pipe(at) else { return self.tell(false) };
        *self.running.borrow_mut() = Some(Running { decoder, speaker: speaker.clone(), from: at, since: Instant::now() });
        self.tell(true);
        let me = self.clone();
        glib::spawn_future_local(async move {
            let fine = speaker.wait_check_future().await.is_ok();
            // Stopped by hand, or playing from somewhere else since.
            if me.running.borrow().as_ref().is_some_and(|r| r.speaker == speaker) {
                me.stop();
                if fine {
                    me.rest.set(0.0);
                }
                me.tell(fine);
            }
        });
    }

    fn pipe(&self, at: f64) -> Option<(gio::Subprocess, gio::Subprocess)> {
        let args = decode(&self.files.borrow(), at)?;
        let (read, write) = std::io::pipe().ok()?;
        let quiet = gio::SubprocessFlags::STDERR_SILENCE;
        let ffmpeg = gio::SubprocessLauncher::new(quiet);
        ffmpeg.take_stdout_fd(Some(write.into()));
        let play = gio::SubprocessLauncher::new(quiet | gio::SubprocessFlags::STDOUT_SILENCE);
        play.take_stdin_fd(Some(read.into()));
        let decoder = ffmpeg.spawn(&args.iter().map(OsStr::new).collect::<Vec<_>>()).ok()?;
        let speaker = play
            .spawn(&["pw-play", "--raw", "--rate", "16000", "--channels", "1", "--format", "s16", "-"].map(OsStr::new));
        if speaker.is_err() {
            decoder.force_exit();
        }
        Some((decoder, speaker.ok()?))
    }
}

fn decode(files: &[String], at: f64) -> Option<Vec<String>> {
    if files.is_empty() {
        return None;
    }
    let mut args: Vec<String> = ["ffmpeg", "-nostdin", "-v", "error"].map(String::from).to_vec();
    for f in files {
        if f.ends_with(".s16") {
            args.extend(["-f", "s16le", "-ar", "16000", "-ac", "1"].map(String::from));
        }
        args.extend(["-ss".into(), format!("{at:.2}"), "-i".into(), f.clone()]);
    }
    if files.len() > 1 {
        args.extend(["-filter_complex".into(), format!("amix=inputs={}:normalize=0", files.len())]);
    }
    args.extend(["-f", "s16le", "-ar", "16000", "-ac", "1", "-"].map(String::from));
    Some(args)
}

#[cfg(test)]
mod tests {
    use super::decode;

    #[test]
    fn both_tracks_start_at_the_same_place() {
        let args = decode(&["mic.opus".into(), "others.s16".into()], 61.5).unwrap().join(" ");
        assert_eq!(args.matches("-ss 61.50").count(), 2);
        assert!(args.contains("-f s16le -ar 16000 -ac 1 -ss 61.50 -i others.s16"));
        assert!(args.contains("amix=inputs=2"));
        assert!(!decode(&["mic.opus".into()], 0.0).unwrap().join(" ").contains("amix"));
        assert!(decode(&[], 0.0).is_none());
    }
}
