//! Talking to voice-daemon. Every call runs on a worker thread and ends within
//! a few seconds, whatever the daemon does.

use gtk::{gio, glib};
use serde_json::Value;
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::path::PathBuf;
use std::time::Duration;

#[derive(Clone, Debug, PartialEq)]
pub enum Fault {
    /// Nobody listens on the port.
    Down,
    /// A daemon from before this endpoint.
    Old,
    /// The request does not fit in the one line the daemon reads.
    TooLong,
    /// It answered, but not with what was asked for.
    Refused(String),
    /// The `voice` command is not installed.
    NoClient,
    /// The `voice` command said no, and why when it knows.
    Client(String),
}

pub type Reply = Result<Value, Fault>;

/// The daemon's web server gives up on a longer request line.
const LINE_MAX: usize = 250_000;

pub fn home() -> PathBuf {
    PathBuf::from(std::env::var_os("HOME").unwrap_or_default())
}

fn port() -> u16 {
    std::env::var("GVOICE_PORT").ok().and_then(|p| p.parse().ok()).unwrap_or(8756)
}

fn call(path: &str) -> Reply {
    let share =
        std::env::var_os("GVOICE_HOME").map(PathBuf::from).unwrap_or_else(|| home().join(".local/share/gvoice"));
    let token = std::fs::read_to_string(share.join("token")).map_err(|_| Fault::Down)?;
    if path.len() > LINE_MAX {
        return Err(Fault::TooLong);
    }
    let port = port();
    let mut s = TcpStream::connect_timeout(&SocketAddr::from(([127, 0, 0, 1], port)), Duration::from_millis(400))
        .map_err(|_| Fault::Down)?;
    let lost = |e: std::io::Error| Fault::Refused(e.to_string());
    s.set_read_timeout(Some(Duration::from_secs(8))).map_err(lost)?;
    s.set_write_timeout(Some(Duration::from_secs(2))).map_err(lost)?;
    write!(
        s,
        "GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nX-Gvoice-Token: {}\r\nConnection: close\r\n\r\n",
        token.trim()
    )
    .map_err(lost)?;
    let mut buf = Vec::new();
    let mut chunk = [0u8; 16384];
    let mut want: Option<usize> = None;
    loop {
        let n = s.read(&mut chunk).map_err(lost)?;
        if n == 0 {
            break;
        }
        buf.extend_from_slice(&chunk[..n]);
        if want.is_none() {
            if let Some(end) = head_end(&buf) {
                let len = String::from_utf8_lossy(&buf[..end])
                    .to_lowercase()
                    .lines()
                    .find_map(|l| l.strip_prefix("content-length:").and_then(|l| l.trim().parse::<usize>().ok()));
                want = len.map(|l| end + 4 + l).or(Some(usize::MAX));
            }
        }
        if want.is_some_and(|w| buf.len() >= w) {
            break;
        }
    }
    let end = head_end(&buf).ok_or_else(|| Fault::Refused(String::new()))?;
    let status = String::from_utf8_lossy(&buf[..end]).split_whitespace().nth(1).unwrap_or_default().to_string();
    let body = &buf[end + 4..];
    match status.as_str() {
        // Some answers are a plain word, such as "dropped".
        "200" => Ok(serde_json::from_slice(body)
            .unwrap_or_else(|_| Value::String(String::from_utf8_lossy(body).trim().to_string()))),
        "404" => Err(Fault::Old),
        _ => Err(Fault::Refused(String::from_utf8_lossy(body).trim().chars().take(200).collect())),
    }
}

fn head_end(buf: &[u8]) -> Option<usize> {
    buf.windows(4).position(|w| w == b"\r\n\r\n")
}

/// Ask, and get the answer on the main thread.
pub fn ask(path: impl Into<String>, then: impl FnOnce(Reply) + 'static) {
    let path = path.into();
    glib::spawn_future_local(async move {
        then(wait_for(path).await);
    });
}

pub async fn wait_for(path: String) -> Reply {
    gio::spawn_blocking(move || call(&path)).await.unwrap_or_else(|_| Err(Fault::Refused(String::new())))
}

/// Recent dictations. A daemon from before /api/history has them at /history.
pub fn history(then: impl FnOnce(Reply) + 'static) {
    glib::spawn_future_local(async move {
        let mut got = wait_for("/api/history".into()).await;
        if got == Err(Fault::Old) {
            got = wait_for("/history".into()).await;
        }
        then(got);
    });
}

pub fn encode(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    for b in text.bytes() {
        if b.is_ascii_alphanumeric() || b"-_.~".contains(&b) {
            out.push(b as char);
        } else {
            out.push_str(&format!("%{b:02X}"));
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::encode;

    #[test]
    fn encodes_everything_a_query_would_change() {
        assert_eq!(encode("a b+c&d=é\n"), "a%20b%2Bc%26d%3D%C3%A9%0A");
    }
}
