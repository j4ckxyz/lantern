// SPDX-License-Identifier: GPL-3.0-only
//! The connection to `lantern run`: its WebSocket for events and operations, and plain HTTP on
//! the same port for bytes (pictures, avatars). Only ever 127.0.0.1 (rule 2): remote pictures
//! come through the service's `/proxy/image`, which refuses private and tailnet addresses.

use serde_json::{json, Value};
use std::io::{ErrorKind, Read, Write};
use std::net::TcpStream;
use std::sync::mpsc::{Receiver, Sender};
use std::time::{Duration, Instant};

/// Where the service is, and this boot's token.
#[derive(Debug, Clone)]
pub struct Endpoint {
    /// host:port, always on 127.0.0.1
    pub host: String,
    pub token: String,
}

impl Endpoint {
    /// From `ws://127.0.0.1:8765/ws?t=...` or the kiosk's start URL `http://127.0.0.1:8765/?t=...`.
    pub fn parse(url: &str) -> Option<Endpoint> {
        let rest = url.trim().split_once("://")?.1;
        let (host, path) = rest.split_once('/').unwrap_or((rest, ""));
        let token = path.split_once("t=").map(|(_, t)| t.split('&').next().unwrap_or("")).unwrap_or("");
        if host.is_empty() || token.is_empty() {
            return None;
        }
        Some(Endpoint { host: host.to_string(), token: token.to_string() })
    }

    /// The start URL file the service writes at every start (`/run/lantern/start-url`).
    pub fn from_file(path: &str) -> Option<Endpoint> {
        let text = std::fs::read_to_string(path).ok()?;
        Endpoint::parse(text.lines().next()?)
    }

    pub fn ws_url(&self) -> String {
        format!("ws://{}/ws?t={}", self.host, self.token)
    }

    /// A path on the service (`/media/...`), with the token.
    pub fn http_path(&self, path: &str) -> String {
        let sep = if path.contains('?') { '&' } else { '?' };
        format!("{path}{sep}t={}", self.token)
    }
}

/// What the link tells the UI thread.
pub enum Incoming {
    Event(Value),
    /// Spoken audio, between `speech.start` and `speech.end`.
    Audio(Vec<u8>),
    Closed,
}

/// Runs the WebSocket forever on its own thread: connects, reads events, writes operations from
/// `ops`, reconnects after a second when the service goes away.
pub fn run(endpoint: impl Fn() -> Option<Endpoint>, ops: Receiver<Value>, deliver: impl Fn(Incoming)) {
    loop {
        if let Some(ep) = endpoint() {
            match tungstenite::connect(ep.ws_url()) {
                Ok((mut socket, _)) => {
                    if let tungstenite::stream::MaybeTlsStream::Plain(s) = socket.get_mut() {
                        let _ = s.set_read_timeout(Some(Duration::from_millis(20)));
                        let _ = s.set_nodelay(true);
                    }
                    let mut alive = Instant::now();
                    'open: loop {
                        match socket.read() {
                            Ok(tungstenite::Message::Text(text)) => {
                                if let Ok(v) = serde_json::from_str::<Value>(&text) {
                                    deliver(Incoming::Event(v));
                                }
                            }
                            Ok(tungstenite::Message::Close(_)) => break 'open,
                            Ok(tungstenite::Message::Binary(pcm)) => deliver(Incoming::Audio(pcm.to_vec())),
                            Ok(_) => {}
                            Err(tungstenite::Error::Io(e))
                                if matches!(e.kind(), ErrorKind::WouldBlock | ErrorKind::TimedOut) => {}
                            Err(_) => break 'open,
                        }
                        // The kiosk watchdog's heartbeat, every 10 s.
                        if alive.elapsed() > Duration::from_secs(10) {
                            alive = Instant::now();
                            if socket.send(tungstenite::Message::text(json!({"op": "alive"}).to_string())).is_err() {
                                break 'open;
                            }
                        }
                        loop {
                            match ops.try_recv() {
                                Ok(op) => {
                                    if socket.send(tungstenite::Message::text(op.to_string())).is_err() {
                                        break 'open;
                                    }
                                }
                                Err(std::sync::mpsc::TryRecvError::Empty) => break,
                                Err(std::sync::mpsc::TryRecvError::Disconnected) => return,
                            }
                        }
                    }
                    deliver(Incoming::Closed);
                }
                Err(e) => log::debug(&format!("no service yet: {e}")),
            }
        }
        // Operations sent while there is no connection are dropped: the next hello is the truth.
        while ops.try_recv().is_ok() {}
        std::thread::sleep(Duration::from_secs(1));
    }
}

/// GET a path from the service: its body, or why not. At most `limit` bytes.
pub fn get(ep: &Endpoint, path: &str, limit: usize) -> Result<Vec<u8>, String> {
    let mut stream = TcpStream::connect(&ep.host).map_err(|e| e.to_string())?;
    stream.set_read_timeout(Some(Duration::from_secs(15))).ok();
    let request = format!(
        "GET {} HTTP/1.1\r\nHost: {}\r\nConnection: close\r\nUser-Agent: lantern-screen\r\n\r\n",
        ep.http_path(path),
        ep.host
    );
    stream.write_all(request.as_bytes()).map_err(|e| e.to_string())?;
    let mut raw = Vec::new();
    stream.take(limit as u64 + 64 * 1024).read_to_end(&mut raw).map_err(|e| e.to_string())?;
    let split = raw.windows(4).position(|w| w == b"\r\n\r\n").ok_or("no headers")?;
    let head = String::from_utf8_lossy(&raw[..split]).to_string();
    let status = head.split_whitespace().nth(1).unwrap_or("");
    if status != "200" {
        return Err(format!("{status} for {path}"));
    }
    let mut body = raw[split + 4..].to_vec();
    let length = head
        .lines()
        .find_map(|l| {
            l.split_once(':')
                .filter(|(k, _)| k.eq_ignore_ascii_case("content-length"))
                .map(|(_, v)| v.trim().to_string())
        })
        .and_then(|v| v.parse::<usize>().ok());
    if let Some(n) = length {
        body.truncate(n);
    }
    if body.len() > limit {
        return Err("too large".into());
    }
    Ok(body)
}

/// Writes go to Sender<Value>; `req` numbers come from here.
pub struct Ops {
    tx: Sender<Value>,
    next: u64,
}

impl Ops {
    pub fn new(tx: Sender<Value>) -> Self {
        Ops { tx, next: 1 }
    }

    /// Sends an operation; its `req`, to match the result with.
    pub fn fire(&mut self, op: &str, mut fields: Value) -> String {
        let req = format!("s{}", self.next);
        self.next += 1;
        if let Some(map) = fields.as_object_mut() {
            map.insert("op".into(), op.into());
            map.insert("req".into(), req.clone().into());
        }
        let _ = self.tx.send(fields);
        req
    }

    /// The way to the link, for the voice thread's audio.
    pub fn sender(&self) -> Sender<Value> {
        self.tx.clone()
    }
}

pub mod log {
    pub fn debug(text: &str) {
        if std::env::var_os("LANTERN_SCREEN_DEBUG").is_some() {
            eprintln!("lantern-screen: {text}");
        }
    }

    pub fn info(text: &str) {
        eprintln!("lantern-screen: {text}");
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn endpoints_from_the_start_url_and_the_dev_address() {
        let a = Endpoint::parse("http://127.0.0.1:8765/?t=abc_DEF-1").unwrap();
        assert_eq!(a.host, "127.0.0.1:8765");
        assert_eq!(a.token, "abc_DEF-1");
        assert_eq!(a.ws_url(), "ws://127.0.0.1:8765/ws?t=abc_DEF-1");
        assert_eq!(a.http_path("/media/x1"), "/media/x1?t=abc_DEF-1");
        assert_eq!(a.http_path("/proxy/image?url=u"), "/proxy/image?url=u&t=abc_DEF-1");
        let b = Endpoint::parse("ws://127.0.0.1:8765/ws?t=dev").unwrap();
        assert_eq!(b.token, "dev");
        assert!(Endpoint::parse("http://127.0.0.1:8765/").is_none());
    }
}
