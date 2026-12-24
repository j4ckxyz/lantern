// SPDX-License-Identifier: GPL-3.0-only
//! Voice messages, from the screen's side: the microphone is found in ALSA and recorded with
//! `arecord` from the moment the button (or Space) goes down, so the first word is never clipped.
//! A tap never leaves the screen: its audio is thrown away. A hold becomes a voice message: the
//! audio goes to the service as it comes (`voice.audio`, docs/local-api.md), and letting go ends
//! it (`voice.end`); the service turns it into text and sends it. Nothing else is recorded, and
//! nothing here logs the audio or the words.
//!
//! The same as the small display's mic.py: signed 16-bit little-endian mono at 16 kHz, about
//! 100 ms at a time, at most a minute.

use serde_json::{json, Value};
use std::io::Read;
use std::path::Path;
use std::process::{Child, Command, Stdio};
use std::sync::mpsc::Sender;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

pub const RATE: usize = 16_000;
pub const BYTES_PER_SECOND: usize = RATE * 2;
const CHUNK: usize = BYTES_PER_SECOND / 10;
/// At most a second of audio in one message: 42.7 KB of base64, under the service's 64 KB.
const PART: usize = BYTES_PER_SECOND;
const MAX_BYTES: usize = 60 * BYTES_PER_SECOND - BYTES_PER_SECOND / 2;

/// Sound cards that can record: `(card number, id, driver, device)`.
pub fn cards(root: &Path) -> Vec<(u32, String, String, u32)> {
    let (Ok(listing), Ok(pcm)) =
        (std::fs::read_to_string(root.join("cards")), std::fs::read_to_string(root.join("pcm")))
    else {
        return Vec::new();
    };
    // "01-00: USB Audio : USB Audio : capture 1"
    let mut capture: Vec<(u32, u32)> = Vec::new();
    for line in pcm.lines() {
        if !line.contains("capture") {
            continue;
        }
        let Some((ids, _)) = line.split_once(':') else { continue };
        let Some((c, d)) = ids.split_once('-') else { continue };
        if let (Ok(c), Ok(d)) = (c.trim().parse::<u32>(), d.trim().parse::<u32>()) {
            if !capture.iter().any(|(card, _)| *card == c) {
                capture.push((c, d));
            }
        }
    }
    // " 1 [Device         ]: USB-Audio - USB PnP Sound Device"
    let mut found = Vec::new();
    for line in listing.lines() {
        let line = line.trim_start();
        let Some((number, rest)) = line.split_once(' ') else { continue };
        let Ok(number) = number.parse::<u32>() else { continue };
        let Some(device) = capture.iter().find(|(c, _)| *c == number).map(|(_, d)| *d) else { continue };
        let (Some(open), Some(close)) = (rest.find('['), rest.find(']')) else { continue };
        let id = rest[open + 1..close].trim().to_string();
        let driver = rest[close + 1..].trim_start_matches(':').split_whitespace().next().unwrap_or("").to_string();
        found.push((number, id, driver, device));
    }
    found
}

/// The ALSA device to record from: the `mic` setting when there is one, else the first USB
/// microphone, by its card's name (which stays put when cards are numbered differently).
pub fn find(setting: &str, root: &Path) -> Option<String> {
    if !setting.is_empty() {
        return Some(setting.to_string());
    }
    let mut found = cards(root);
    found.sort_by_key(|(_, _, driver, _)| driver != "USB-Audio");
    let (_, id, _, device) = found.first()?;
    Some(format!("plughw:CARD={id},DEV={device}"))
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Phase {
    /// Recording, not yet a hold: a tap throws it away.
    Waiting,
    Holding,
    /// Let go: the rest of the audio and `voice.end` follow.
    Released,
    Dropped,
    Cancelled,
    /// `voice.end` went.
    Sent,
}

struct Shared {
    id: Option<String>,
    phase: Phase,
    buffer: Vec<u8>,
    recorded: usize,
    eof: bool,
    failed: Option<String>,
    level: f32,
    pid: Option<u32>,
    started: Instant,
    first_audio: Option<Duration>,
    ops: Sender<Value>,
}

impl Shared {
    fn new(pid: Option<u32>, started: Instant, ops: Sender<Value>) -> Arc<Mutex<Shared>> {
        Arc::new(Mutex::new(Shared {
            id: None,
            phase: Phase::Waiting,
            buffer: Vec::new(),
            recorded: 0,
            eof: false,
            failed: None,
            level: 0.0,
            pid,
            started,
            first_audio: None,
            ops,
        }))
    }
}

/// Starts `arecord` on `device`, writing raw audio to its standard output. `command` is the
/// program (and any arguments before arecord's own): a stand-in in tests.
pub fn arecord(command: &[&str], device: &str, errors: Stdio) -> Result<Child, String> {
    Command::new(command[0])
        .args(&command[1..])
        .args(["-q", "-D", device, "-f", "S16_LE", "-r", &RATE.to_string(), "-c", "1", "-t", "raw"])
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(errors)
        .spawn()
        .map_err(|e| {
            if e.kind() == std::io::ErrorKind::NotFound {
                "Recording needs arecord: sudo apt install alsa-utils".to_string()
            } else {
                format!("Can't start the microphone: {e}")
            }
        })
}

/// The other end of a [`Recording::fed`]: whoever has the microphone open puts its audio here.
pub struct Feed {
    shared: Arc<Mutex<Shared>>,
    changed: Box<dyn Fn() + Send>,
}

impl Feed {
    /// Adds audio. False once the recording wants no more: `finish` it then.
    pub fn push(&self, pcm: &[u8]) -> bool {
        let mut sh = self.shared.lock().unwrap();
        if !matches!(sh.phase, Phase::Waiting | Phase::Holding) {
            return false;
        }
        if sh.first_audio.is_none() {
            sh.first_audio = Some(sh.started.elapsed());
        }
        let pcm = if crate::speech::hushed() { &[] } else { pcm }; // the desk's own voice
        sh.buffer.extend_from_slice(pcm);
        sh.recorded += pcm.len();
        sh.level = level(pcm);
        if sh.recorded >= MAX_BYTES {
            sh.phase = Phase::Released; // a minute is the most: send what there is
        }
        pump(&mut sh);
        sh.phase != Phase::Released
    }

    pub fn finish(&self) {
        let mut sh = self.shared.lock().unwrap();
        sh.eof = true;
        pump(&mut sh);
        drop(sh);
        (self.changed)();
    }
}

/// One recording.
pub struct Recording {
    shared: Arc<Mutex<Shared>>,
}

impl Recording {
    /// Starts `arecord` on `device`. `changed` is called (on the reading thread) when the recording
    /// fails or finishes, so the screen can look.
    pub fn start(device: &str, ops: Sender<Value>, changed: impl Fn() + Send + 'static) -> Result<Recording, String> {
        Recording::start_with(&["arecord"], device, ops, changed)
    }

    /// `command` is the program (and any arguments before arecord's own): a stand-in in tests.
    pub fn start_with(
        command: &[&str],
        device: &str,
        ops: Sender<Value>,
        changed: impl Fn() + Send + 'static,
    ) -> Result<Recording, String> {
        let started = Instant::now();
        let mut child = arecord(command, device, Stdio::piped())?;
        let shared = Shared::new(Some(child.id()), started, ops);
        let mut stdout = child.stdout.take().expect("a pipe");
        let mut stderr = child.stderr.take().expect("a pipe");
        let s = shared.clone();
        std::thread::Builder::new()
            .name("voice".into())
            .spawn(move || {
                let mut chunk = vec![0u8; CHUNK];
                loop {
                    let n = match stdout.read(&mut chunk) {
                        Ok(0) | Err(_) => break,
                        Ok(n) => n,
                    };
                    let mut sh = s.lock().unwrap();
                    if sh.first_audio.is_none() {
                        sh.first_audio = Some(sh.started.elapsed());
                    }
                    let own_voice = crate::speech::hushed();
                    if !own_voice && matches!(sh.phase, Phase::Waiting | Phase::Holding | Phase::Released) {
                        sh.buffer.extend_from_slice(&chunk[..n]);
                        sh.recorded += n;
                        sh.level = level(&chunk[..n]);
                        if sh.recorded >= MAX_BYTES && sh.phase != Phase::Released {
                            // A minute is the most: send what there is.
                            sh.phase = Phase::Released;
                            stop(&mut sh);
                        }
                    }
                    pump(&mut sh);
                }
                let status = child.wait().ok();
                let mut sh = s.lock().unwrap();
                sh.pid = None;
                sh.eof = true;
                let killed = status.and_then(|st| std::os::unix::process::ExitStatusExt::signal(&st)).is_some();
                let ok = status.is_some_and(|st| st.success()) || killed;
                if sh.first_audio.is_none() && !ok {
                    let mut why = String::new();
                    let _ = stderr.read_to_string(&mut why);
                    crate::link::log::info(&format!("voice: arecord failed: {}", why.trim()));
                    sh.failed = Some("Can't open the microphone. Is it plugged in?".into());
                }
                pump(&mut sh);
                drop(sh);
                changed();
            })
            .map_err(|e| e.to_string())?;
        Ok(Recording { shared })
    }

    /// A recording of audio someone else reads from the microphone (the wake word's listener).
    pub fn fed(ops: Sender<Value>, changed: impl Fn() + Send + 'static) -> (Recording, Feed) {
        let shared = Shared::new(None, Instant::now(), ops);
        (Recording { shared: shared.clone() }, Feed { shared, changed: Box::new(changed) })
    }

    /// Held long enough: this is a voice message.
    pub fn hold(&self) {
        let mut sh = self.shared.lock().unwrap();
        if sh.phase == Phase::Waiting {
            sh.phase = Phase::Holding;
        }
    }

    /// The service's id for it (`voice.start`'s answer): what has been recorded goes now.
    pub fn set_id(&self, id: &str) {
        let mut sh = self.shared.lock().unwrap();
        sh.id = Some(id.to_string());
        if matches!(sh.phase, Phase::Cancelled | Phase::Dropped) {
            // Given up on before the service answered: it should forget it too.
            let _ = sh.ops.send(json!({"op": "voice.cancel", "id": id}));
            return;
        }
        pump(&mut sh);
    }

    /// Let go after a hold: the rest of the audio, then `voice.end`.
    pub fn release(&self) {
        let mut sh = self.shared.lock().unwrap();
        if matches!(sh.phase, Phase::Waiting | Phase::Holding) {
            sh.phase = Phase::Released;
            stop(&mut sh);
            pump(&mut sh); // its audio may have ended already
        }
    }

    /// A tap: nothing leaves the screen.
    pub fn drop_it(&self) {
        let mut sh = self.shared.lock().unwrap();
        if sh.phase == Phase::Waiting {
            sh.phase = Phase::Dropped;
            sh.buffer.clear();
            stop(&mut sh);
        }
    }

    /// Esc, or the service refused: throw it away, and tell the service if it knows of it.
    pub fn cancel(&self) {
        let mut sh = self.shared.lock().unwrap();
        if matches!(sh.phase, Phase::Sent | Phase::Cancelled | Phase::Dropped) {
            return;
        }
        sh.phase = Phase::Cancelled;
        sh.buffer.clear();
        stop(&mut sh);
        if let Some(id) = sh.id.clone() {
            let _ = sh.ops.send(json!({"op": "voice.cancel", "id": id}));
        }
    }

    pub fn phase(&self) -> Phase {
        self.shared.lock().unwrap().phase
    }

    /// How loud the latest audio was, 0 to 1.
    pub fn level(&self) -> f32 {
        self.shared.lock().unwrap().level
    }

    pub fn seconds(&self) -> f32 {
        self.shared.lock().unwrap().recorded as f32 / BYTES_PER_SECOND as f32
    }

    /// Why it failed, once.
    pub fn take_failure(&self) -> Option<String> {
        self.shared.lock().unwrap().failed.take()
    }

    /// How long `arecord` took to deliver its first audio.
    pub fn first_audio(&self) -> Option<Duration> {
        self.shared.lock().unwrap().first_audio
    }

    /// Whether `arecord` has finished.
    pub fn finished(&self) -> bool {
        self.shared.lock().unwrap().eof
    }
}

impl Drop for Recording {
    /// Forgotten part way: a tap's audio is thrown away and a hold is cancelled. Once let go, the
    /// rest still goes.
    fn drop(&mut self) {
        match self.phase() {
            Phase::Waiting => self.drop_it(),
            Phase::Holding => self.cancel(),
            _ => {}
        }
    }
}

fn stop(sh: &mut Shared) {
    if let Some(pid) = sh.pid {
        // SAFETY: a signal to our own child, which has not been waited for yet.
        unsafe {
            libc::kill(pid as libc::pid_t, libc::SIGTERM);
        }
    }
}

/// Sends what can go: the audio once the service has an id, and `voice.end` once it is all sent.
fn pump(sh: &mut Shared) {
    let Some(id) = sh.id.clone() else { return };
    if !matches!(sh.phase, Phase::Holding | Phase::Released) {
        return;
    }
    if sh.failed.is_some() {
        return;
    }
    while !sh.buffer.is_empty() {
        let n = sh.buffer.len().min(PART);
        let part: Vec<u8> = sh.buffer.drain(..n).collect();
        let _ = sh.ops.send(json!({"op": "voice.audio", "id": id, "pcm": base64(&part)}));
    }
    if sh.phase == Phase::Released && sh.eof {
        sh.phase = Phase::Sent;
        let _ = sh.ops.send(json!({"op": "voice.end", "id": id}));
    }
}

/// How loud some audio is, 0 to 1, on a scale that suits speech.
pub fn level(pcm: &[u8]) -> f32 {
    let samples = pcm.len() / 2;
    if samples == 0 {
        return 0.0;
    }
    let sum: f64 = pcm.as_chunks::<2>().0.iter().map(|s| i16::from_le_bytes(*s) as f64).map(|v| v * v).sum();
    let rms = (sum / samples as f64).sqrt();
    // -60 dBFS is silence, -10 dBFS is loud speech close up.
    let db = 20.0 * (rms.max(1.0) / 32768.0).log10();
    ((db + 60.0) / 50.0).clamp(0.0, 1.0) as f32
}

pub fn base64(data: &[u8]) -> String {
    const T: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::with_capacity(data.len().div_ceil(3) * 4);
    for c in data.chunks(3) {
        let n = (c[0] as u32) << 16 | (*c.get(1).unwrap_or(&0) as u32) << 8 | *c.get(2).unwrap_or(&0) as u32;
        out.push(T[(n >> 18) as usize & 63] as char);
        out.push(T[(n >> 12) as usize & 63] as char);
        out.push(if c.len() > 1 { T[(n >> 6) as usize & 63] as char } else { '=' });
        out.push(if c.len() > 2 { T[n as usize & 63] as char } else { '=' });
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::mpsc;

    fn asound(dir: &Path, cards: &str, pcm: &str) {
        std::fs::create_dir_all(dir).unwrap();
        std::fs::write(dir.join("cards"), cards).unwrap();
        std::fs::write(dir.join("pcm"), pcm).unwrap();
    }

    #[test]
    fn the_usb_microphone_by_its_card_name() {
        let dir = std::env::temp_dir().join(format!("lantern-asound-{}", std::process::id()));
        // A Pi 4 with HDMI audio and a USB microphone (as /proc/asound has it).
        asound(
            &dir,
            " 0 [vc4hdmi0       ]: vc4-hdmi - vc4-hdmi-0\n                      vc4-hdmi-0\n 1 [Device         ]: USB-Audio - USB PnP Sound Device\n                      C-Media Electronics Inc. USB PnP Sound Device at usb-0000:01:00.0-1.3\n",
            "00-00: MAI PCM i2s-hifi-0 : MAI PCM i2s-hifi-0 : playback 1\n01-00: USB Audio : USB Audio : playback 1 : capture 1\n",
        );
        assert_eq!(cards(&dir), vec![(1, "Device".into(), "USB-Audio".into(), 0)]);
        assert_eq!(find("", &dir).as_deref(), Some("plughw:CARD=Device,DEV=0"));
        assert_eq!(find("hw:2,0", &dir).as_deref(), Some("hw:2,0"), "the setting wins");
        assert_eq!(find("", &dir.join("none")), None);
        std::fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn base64_as_python_has_it() {
        assert_eq!(base64(b""), "");
        assert_eq!(base64(b"f"), "Zg==");
        assert_eq!(base64(b"fo"), "Zm8=");
        assert_eq!(base64(b"foo"), "Zm9v");
        assert_eq!(base64(&[0xff, 0xfe, 0x00, 0x01]), "//4AAQ==");
    }

    #[test]
    fn levels() {
        assert_eq!(level(&[]), 0.0);
        assert_eq!(level(&[0; 3200]), 0.0);
        let loud: Vec<u8> =
            (0..1600).flat_map(|i| (if i % 2 == 0 { 12000i16 } else { -12000 }).to_le_bytes()).collect();
        assert!(level(&loud) > 0.8);
    }

    /// A stand-in arecord: writes `seconds` of sound, then waits to be stopped. Run through sh, so
    /// no test executes a file another test's fork may still hold open for writing.
    fn fake_arecord(dir: &Path, seconds: f32) -> String {
        std::fs::create_dir_all(dir).unwrap();
        let path = dir.join("arecord");
        let bytes = (seconds * BYTES_PER_SECOND as f32) as usize;
        std::fs::write(&path, format!("#!/bin/sh\nhead -c {bytes} /dev/zero | tr '\\0' 'A'\nexec sleep 30\n")).unwrap();
        path.to_string_lossy().to_string()
    }

    fn wait(until: impl Fn() -> bool) {
        let start = Instant::now();
        while !until() && start.elapsed() < Duration::from_secs(5) {
            std::thread::sleep(Duration::from_millis(10));
        }
    }

    #[test]
    fn a_hold_sends_the_audio_and_ends_it() {
        let _one = crate::speech::ONE.lock().unwrap_or_else(|e| e.into_inner());
        let dir = std::env::temp_dir().join(format!("lantern-voice-a-{}", std::process::id()));
        let program = fake_arecord(&dir, 1.5);
        let (tx, rx) = mpsc::channel();
        let r = Recording::start_with(&["sh", &program], "plughw:CARD=Device,DEV=0", tx, || {}).unwrap();
        wait(|| r.seconds() >= 1.5);
        // Nothing goes before the hold and the service's id.
        assert!(rx.try_recv().is_err());
        r.hold();
        assert!(rx.try_recv().is_err());
        r.set_id("v1");
        r.release();
        wait(|| r.phase() == Phase::Sent);
        let sent: Vec<Value> = rx.try_iter().collect();
        let audio: usize = sent
            .iter()
            .filter(|m| m["op"] == "voice.audio")
            .map(|m| {
                assert_eq!(m["id"], "v1");
                let pcm = m["pcm"].as_str().unwrap();
                pcm.len() / 4 * 3 - pcm.matches('=').count()
            })
            .sum();
        assert_eq!(audio, (1.5 * BYTES_PER_SECOND as f32) as usize);
        assert!(sent.iter().all(|m| m["pcm"].as_str().map(|p| p.len() <= 64 * 1024).unwrap_or(true)));
        assert_eq!(sent.last().unwrap(), &json!({"op": "voice.end", "id": "v1"}));
        std::fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn a_tap_and_a_cancel_send_nothing_but_the_cancel() {
        let _one = crate::speech::ONE.lock().unwrap_or_else(|e| e.into_inner());
        let dir = std::env::temp_dir().join(format!("lantern-voice-b-{}", std::process::id()));
        let program = fake_arecord(&dir, 0.3);
        let (tx, rx) = mpsc::channel();
        let r = Recording::start_with(&["sh", &program], "x", tx.clone(), || {}).unwrap();
        wait(|| r.seconds() >= 0.3);
        r.drop_it();
        wait(|| r.finished());
        assert_eq!(r.phase(), Phase::Dropped);
        assert!(rx.try_recv().is_err());
        let r = Recording::start_with(&["sh", &program], "x", tx, || {}).unwrap();
        r.hold();
        r.set_id("v2");
        r.cancel();
        wait(|| r.finished());
        let sent: Vec<Value> = rx.try_iter().collect();
        assert_eq!(sent.last().unwrap(), &json!({"op": "voice.cancel", "id": "v2"}));
        assert!(!sent.iter().any(|m| m["op"] == "voice.end"));
        std::fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn a_missing_microphone_says_so() {
        let dir = std::env::temp_dir().join(format!("lantern-voice-c-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let path = dir.join("arecord");
        std::fs::write(&path, "echo 'arecord: main:850: audio open error: No such file or directory' >&2\nexit 1\n")
            .unwrap();
        let (tx, _rx) = mpsc::channel();
        let r = Recording::start_with(&["sh", path.to_str().unwrap()], "x", tx, || {}).unwrap();
        wait(|| r.finished());
        assert_eq!(r.take_failure().as_deref(), Some("Can't open the microphone. Is it plugged in?"));
        let (tx, _rx) = mpsc::channel();
        let missing = Recording::start_with(&["/nonexistent/arecord"], "x", tx, || {});
        assert!(missing.err().unwrap().contains("alsa-utils"));
        std::fs::remove_dir_all(&dir).ok();
    }
}
