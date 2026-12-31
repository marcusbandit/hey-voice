//! Meetings and the scratchpad, through the installed `voice` client. Every
//! call is a process of its own, so nothing here waits on the main thread.

use crate::net::{Fault, Reply, home};
use crate::strings as s;
use gtk::{gio, glib};
use serde_json::Value;
use std::cell::Cell;
use std::ffi::OsStr;
use std::path::PathBuf;
use std::time::Duration;

/// One run of the client: `voice meeting show --json -- 20260101-090000`.
#[derive(Clone, Debug)]
pub struct Call {
    part: &'static str,
    cmd: &'static str,
    flags: Vec<&'static str>,
    words: Vec<String>,
    text: Option<String>,
}

impl Call {
    fn new(part: &'static str, cmd: &'static str) -> Self {
        Self { part, cmd, flags: Vec::new(), words: Vec::new(), text: None }
    }

    pub fn meeting(cmd: &'static str) -> Self {
        Self::new("meeting", cmd)
    }

    pub fn pad(cmd: &'static str) -> Self {
        Self::new("pad", cmd)
    }

    pub fn flag(mut self, flag: &'static str) -> Self {
        self.flags.push(flag);
        self
    }

    pub fn word(mut self, word: &str) -> Self {
        self.words.push(word.to_string());
        self
    }

    /// Handed over on stdin: a note may be longer than an argument can be.
    pub fn text(mut self, text: &str) -> Self {
        self.text = Some(text.to_string());
        self
    }

    fn arguments(&self) -> Vec<&str> {
        let mut out = vec![self.part, self.cmd, "--json"];
        out.extend(&self.flags);
        if !self.words.is_empty() {
            // What follows may start with a dash and is still not an option.
            out.push("--");
            out.extend(self.words.iter().map(String::as_str));
        }
        out
    }

    fn patience(&self) -> Duration {
        Duration::from_secs(match self.cmd {
            // The language model reads whole meetings, and waits for dictation.
            "ask" | "summarise" => 1800,
            "start" | "stop" => 60,
            _ => 20,
        })
    }

    pub async fn run(self) -> Reply {
        let client = client().ok_or(Fault::NoClient)?;
        let mut argv = vec![client.as_os_str()];
        argv.extend(self.arguments().into_iter().map(OsStr::new));
        let mut flags = gio::SubprocessFlags::STDOUT_PIPE | gio::SubprocessFlags::STDERR_SILENCE;
        if self.text.is_some() {
            flags |= gio::SubprocessFlags::STDIN_PIPE;
        }
        let process = gio::Subprocess::newv(&argv, flags).map_err(|_| Fault::NoClient)?;
        let running = Running { process, over: Cell::new(false) };
        let talk = running.process.communicate_utf8_future(self.text.clone());
        let said = glib::future_with_timeout(self.patience(), talk).await;
        let Ok(said) = said else { return Err(Fault::Client(s::NO_ANSWER.into())) };
        running.over.set(true);
        let out = said.ok().and_then(|(out, _)| out).unwrap_or_default();
        let value = serde_json::from_str::<Value>(&out).ok();
        if let Some(why) = value.as_ref().and_then(|v| v["error"].as_str()).filter(|_| !running.process.is_successful()) {
            return Err(Fault::Client(sentence(why)));
        }
        value.filter(|_| running.process.is_successful()).ok_or(Fault::Client(String::new()))
    }
}

/// Ends the process when nobody waits for its answer any more.
struct Running {
    process: gio::Subprocess,
    over: Cell<bool>,
}

impl Drop for Running {
    fn drop(&mut self) {
        if !self.over.get() {
            self.process.force_exit();
        }
    }
}

fn client() -> Option<PathBuf> {
    if let Some(p) = std::env::var_os("GVOICE_CLIENT") {
        return Some(PathBuf::from(p)).filter(|p| p.is_file());
    }
    // Beside this program first: a launcher's PATH often lacks ~/.local/bin.
    let beside = std::env::current_exe().ok().map(|p| p.with_file_name("voice"));
    beside
        .into_iter()
        .chain([home().join(".local/bin/voice"), home().join("bin/voice")])
        .find(|p| p.is_file())
        .or_else(|| glib::find_program_in_path("voice"))
}

fn sentence(why: &str) -> String {
    let mut c = why.chars();
    c.next().map(|first| first.to_uppercase().chain(c).collect()).unwrap_or_default()
}

/// Ask, and get the answer on the main thread. Aborting the handle ends the process.
pub fn ask(call: Call, then: impl FnOnce(Reply) + 'static) -> glib::JoinHandle<()> {
    glib::spawn_future_local(async move { then(call.run().await) })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn words_come_after_the_options() {
        let call = Call::meeting("delete").word("20260101-090000").flag("--yes");
        assert_eq!(call.arguments(), ["meeting", "delete", "--json", "--yes", "--", "20260101-090000"]);
        assert_eq!(Call::pad("list").arguments(), ["pad", "list", "--json"]);
    }

    #[test]
    fn errors_start_like_a_sentence() {
        assert_eq!(sentence("no sound came from the microphone"), "No sound came from the microphone");
        assert_eq!(sentence(""), "");
    }
}
