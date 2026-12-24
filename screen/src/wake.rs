// SPDX-License-Identifier: GPL-3.0-only
//! The wake word ("Hey Jarvis"): hands-free voice messages, for a desk without a button. Off until
//! its owner sets `wake_word` in settings.toml.
//!
//! While it is on, one thread keeps the microphone open and looks for the phrase on the desk
//! itself, with openWakeWord's models run by tract. Until the phrase is heard, no audio leaves
//! this process or is kept beyond the few seconds the models look back over. Once it is heard,
//! what follows is an ordinary voice message (voice.rs), which ends by itself when the talking
//! stops. A message is all it can start: it never answers a question or an approval.
//!
//! The microphone opens once at a time, so while this thread has it, a held key or button records
//! from here too (`Listener::lend`).

use crate::voice::{self, Feed, Recording};
use serde_json::Value;
use std::io::Read;
use std::path::{Path, PathBuf};
use std::process::{Child, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::Sender;
use std::sync::{Arc, Mutex};
use tract_onnx::prelude::*;

/// The models take 80 ms at a time.
const FRAME: usize = 1280;
const FRAME_BYTES: usize = FRAME * 2;
/// The spectrogram looks this far back into the frame before.
const OVERLAP: usize = 480;
const MEL_ROWS: usize = 76;
const MEL_BANDS: usize = 32;
const FEATURES: usize = 96;
const HISTORY: usize = 16;
/// Frames before a score counts: the history is not all sound yet.
const WARM_UP: usize = HISTORY + 9;

const FRAMES_PER_S: f32 = 16_000.0 / FRAME as f32;

type Net = TypedRunnableModel<TypedModel>;

fn net(path: &Path, shape: &[usize]) -> Result<Net, String> {
    let load = || -> TractResult<Net> {
        tract_onnx::onnx()
            .model_for_path(path)?
            .with_input_fact(0, f32::fact(shape).into())?
            .into_optimized()?
            .into_runnable()
    };
    load().map_err(|e| format!("{}: {e:#}", path.display()))
}

fn run(net: &Net, shape: &[usize], data: &[f32]) -> Result<Vec<f32>, String> {
    let go = || -> TractResult<Vec<f32>> {
        let out = net.run(tvec!(Tensor::from_shape(shape, data)?.into()))?;
        Ok(out[0].to_array_view::<f32>()?.iter().copied().collect())
    };
    go().map_err(|e| format!("{e:#}"))
}

/// Keeps the last `keep` values.
fn keep_last(v: &mut Vec<f32>, keep: usize) {
    let extra = v.len().saturating_sub(keep);
    v.drain(..extra);
}

/// openWakeWord's three models, fed a frame at a time: a spectrogram, Google's speech embedding,
/// and the phrase's own small classifier.
pub struct Detector {
    mel: Net,
    embedding: Net,
    phrase: Net,
    tail: Vec<f32>,
    rows: Vec<f32>,
    features: Vec<f32>,
    frames: usize,
}

impl Detector {
    /// `word` is a model's file name in `dir`, without `.onnx`.
    pub fn load(dir: &Path, word: &str) -> Result<Detector, String> {
        Ok(Detector {
            mel: net(&dir.join("melspectrogram.onnx"), &[1, OVERLAP + FRAME])?,
            embedding: net(&dir.join("embedding_model.onnx"), &[1, MEL_ROWS, MEL_BANDS, 1])?,
            phrase: net(&dir.join(format!("{word}.onnx")), &[1, HISTORY, FEATURES])?,
            tail: Vec::new(),
            rows: Vec::new(),
            features: Vec::new(),
            frames: 0,
        }
        .fresh())
    }

    fn fresh(mut self) -> Detector {
        self.reset();
        self
    }

    /// Forgets what it has heard.
    pub fn reset(&mut self) {
        self.tail = vec![0.0; OVERLAP];
        self.rows = vec![1.0; MEL_ROWS * MEL_BANDS];
        self.features = vec![0.0; HISTORY * FEATURES];
        self.frames = 0;
    }

    /// How sure it is, 0 to 1, that the phrase has just been said.
    pub fn score(&mut self, frame: &[i16]) -> Result<f32, String> {
        self.tail.extend(frame.iter().map(|s| *s as f32));
        keep_last(&mut self.tail, OVERLAP + FRAME);
        let mel = run(&self.mel, &[1, OVERLAP + FRAME], &self.tail)?;
        self.rows.extend(mel.iter().map(|v| v / 10.0 + 2.0));
        keep_last(&mut self.rows, MEL_ROWS * MEL_BANDS);
        keep_last(&mut self.tail, OVERLAP);
        let features = run(&self.embedding, &[1, MEL_ROWS, MEL_BANDS, 1], &self.rows)?;
        self.features.extend(features);
        keep_last(&mut self.features, HISTORY * FEATURES);
        self.frames += 1;
        let score = run(&self.phrase, &[1, HISTORY, FEATURES], &self.features)?;
        Ok(if self.frames <= WARM_UP { 0.0 } else { score.first().copied().unwrap_or(0.0) })
    }
}

/// When a hands-free message is over.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum End {
    /// Something was said, then it went quiet (or the message is long enough).
    Said,
    /// Nothing was said after the phrase.
    Nothing,
}

/// Tells talking from the room by loudness alone, measured against the room before the phrase and
/// the phrase itself, so it suits a quiet microphone as well as a loud one.
pub struct Ending {
    talking: f32,
    frames: usize,
    loud: usize,
    quiet: usize,
}

impl Ending {
    const QUIET: usize = (1.3 * FRAMES_PER_S) as usize;
    const NOTHING: usize = (5.0 * FRAMES_PER_S) as usize;
    const MOST: usize = (25.0 * FRAMES_PER_S) as usize;
    /// The end of the phrase itself, which is not yet the message.
    const PHRASE: usize = 3;
    /// About as long as the phrase takes to say.
    const SAID: usize = 12;

    /// `before` is the loudness of the frames up to and including the phrase, oldest first.
    pub fn new(before: &[f32]) -> Ending {
        let mut sorted = before.to_vec();
        sorted.sort_by(f32::total_cmp);
        let room = sorted.get(sorted.len() / 5).copied().unwrap_or(0.0).max(1.0);
        let phrase = before.iter().rev().take(Ending::SAID).copied().fold(room, f32::max);
        // Most of the way down from the voice to the room, in decibels.
        Ending { talking: room * (phrase / room).powf(0.4), frames: 0, loud: 0, quiet: 0 }
    }

    pub fn hear(&mut self, loudness: f32) -> Option<End> {
        self.frames += 1;
        if loudness > self.talking {
            self.quiet = 0;
            if self.frames > Ending::PHRASE {
                self.loud += 1;
            }
        } else {
            self.quiet += 1;
        }
        let said = self.loud >= 3;
        if said && (self.quiet >= Ending::QUIET || self.frames >= Ending::MOST) {
            Some(End::Said)
        } else if !said && self.frames >= Ending::NOTHING {
            Some(End::Nothing)
        } else {
            None
        }
    }
}

fn loudness(frame: &[i16]) -> f32 {
    let sum: f64 = frame.iter().map(|s| (*s as f64).powi(2)).sum();
    (sum / frame.len().max(1) as f64).sqrt() as f32
}

/// What the listener tells the screen.
pub enum Event {
    /// The phrase was heard: a message is being recorded. Cancelling it goes back to listening.
    Heard(Recording),
    Ended(End),
    /// It has stopped, and why.
    Failed(String),
}

#[derive(Debug, Clone, PartialEq)]
pub struct Settings {
    pub models: PathBuf,
    pub word: String,
    /// The score that counts as the phrase, 0 to 1.
    pub threshold: f32,
}

impl Settings {
    /// From settings.toml: None while `wake_word` is empty. The models are in `wake/` beside the
    /// program, or where `$LANTERN_WAKE_MODELS` says.
    pub fn read(map: &std::collections::HashMap<String, crate::config::Value>) -> Option<Settings> {
        let word = crate::config::string(map, "wake_word");
        let safe = word.chars().all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '_');
        if word.is_empty() || !safe {
            return None;
        }
        let sensitivity = match map.get("wake_sensitivity") {
            Some(crate::config::Value::Num(n)) => n.clamp(0.05, 0.95) as f32,
            _ => 0.5,
        };
        let models = std::env::var_os("LANTERN_WAKE_MODELS").map(PathBuf::from).unwrap_or_else(|| {
            std::env::current_exe().ok().and_then(|p| p.parent().map(|d| d.join("wake"))).unwrap_or_default()
        });
        Some(Settings { models, word, threshold: 1.0 - sensitivity })
    }

    /// Whether `text`, read out, could be taken for the phrase: it has the phrase's own name in it.
    pub fn said_in(&self, text: &str) -> bool {
        let name = self.word.rsplit('_').find(|w| w.chars().any(|c| c.is_ascii_alphabetic())).unwrap_or(&self.word);
        text.to_lowercase().split(|c: char| !c.is_alphanumeric()).any(|w| w == name)
    }

    /// The phrase as it is said: "Hey Jarvis".
    pub fn phrase(&self) -> String {
        let capital = |w: &str| w[..1].to_uppercase() + &w[1..];
        self.word.split('_').filter(|w| !w.is_empty()).map(capital).collect::<Vec<_>>().join(" ")
    }
}

/// The open microphone. Dropping it closes it.
pub struct Listener {
    child: Arc<Mutex<Option<Child>>>,
    stopping: Arc<AtomicBool>,
    lent: Arc<Mutex<Option<Feed>>>,
}

impl Listener {
    /// `command` as for `Recording::start_with`; `tell` is called on the listener's own thread.
    pub fn start(
        command: &'static [&'static str],
        settings: Settings,
        device: &str,
        ops: Sender<Value>,
        tell: impl Fn(Event) + Send + 'static,
    ) -> Result<Listener, String> {
        let listener = Listener { child: Arc::default(), stopping: Arc::default(), lent: Arc::default() };
        let (child, stopping, lent) = (listener.child.clone(), listener.stopping.clone(), listener.lent.clone());
        let device = device.to_string();
        let body = move || {
            // The microphone opens once the model is ready, so no audio waits for it.
            let ready = Detector::load(&settings.models, &settings.word)
                .map_err(|e| format!("the model could not be read: {e}"))
                .and_then(|detector| {
                    let mut slot = child.lock().unwrap();
                    if stopping.load(Ordering::SeqCst) {
                        return Err("stopped".into());
                    }
                    let mut arecord = voice::arecord(command, &device, Stdio::null())?;
                    let sound = arecord.stdout.take().expect("a pipe");
                    *slot = Some(arecord);
                    Ok((detector, sound))
                });
            let why = match ready {
                Ok((detector, mut sound)) => listen(&settings, detector, &mut sound, &ops, &lent, &tell),
                Err(why) => why,
            };
            if let Some(feed) = lent.lock().unwrap().take() {
                feed.finish();
            }
            if let Some(mut child) = child.lock().unwrap().take() {
                let _ = child.kill();
                let _ = child.wait();
            }
            if !stopping.load(Ordering::SeqCst) {
                tell(Event::Failed(why));
            }
        };
        std::thread::Builder::new().name("wake".into()).spawn(body).map_err(|e| e.to_string())?;
        Ok(listener)
    }

    /// A recording for a held key or button, from the microphone this already has open.
    pub fn lend(&self, ops: Sender<Value>, changed: impl Fn() + Send + 'static) -> Recording {
        let (recording, feed) = Recording::fed(ops, changed);
        if let Some(old) = self.lent.lock().unwrap().replace(feed) {
            old.finish();
        }
        recording
    }
}

impl Drop for Listener {
    fn drop(&mut self) {
        self.stopping.store(true, Ordering::SeqCst);
        if let Some(child) = self.child.lock().unwrap().as_mut() {
            let _ = child.kill();
        }
    }
}

/// Listens until the microphone stops, and says why it did.
fn listen(
    settings: &Settings,
    mut detector: Detector,
    sound: &mut impl Read,
    ops: &Sender<Value>,
    lent: &Mutex<Option<Feed>>,
    tell: &impl Fn(Event),
) -> String {
    crate::link::log::info(&format!("wake word: listening for \"{}\"", settings.phrase()));
    let mut bytes = vec![0u8; FRAME_BYTES];
    let mut loud: Vec<f32> = Vec::new();
    let mut over: Vec<f32> = Vec::new();
    let mut message: Option<(Feed, Option<Ending>)> = None;
    loop {
        if sound.read_exact(&mut bytes).is_err() {
            if let Some((feed, _)) = message {
                feed.finish();
            }
            return "the microphone stopped".into();
        }
        let frame: Vec<i16> = bytes.as_chunks::<2>().0.iter().map(|s| i16::from_le_bytes(*s)).collect();
        // A held key's recording comes first. The phrase means nothing while one goes on.
        {
            let mut slot = lent.lock().unwrap();
            if let Some(feed) = slot.as_ref() {
                if !feed.push(&bytes) {
                    feed.finish();
                    *slot = None;
                    detector.reset();
                }
                continue;
            }
        }
        let level = loudness(&frame);
        // The desk may be reading a reply out. Its own voice is no guide to how loud the room is, and
        // no part of a message, but someone can say the phrase over it.
        let speaking = crate::speech::hushed();
        if let Some((feed, ending)) = message.as_mut() {
            if !feed.push(&bytes) {
                feed.finish();
                message = None;
                detector.reset();
            } else if speaking {
                // Not quiet yet: the reply was only just told to stop.
            } else if let Some(end) = ending.as_mut().and_then(|e| e.hear(level)) {
                // Once: the screen lets the recording go or cancels it, and the next push says so.
                *ending = None;
                tell(Event::Ended(end));
            }
            continue;
        }
        if speaking {
            keep_last(&mut over, Ending::SAID - 1);
            over.push(level);
        } else {
            over.clear();
            keep_last(&mut loud, (4.0 * FRAMES_PER_S) as usize - 1);
            loud.push(level);
        }
        match detector.score(&frame) {
            Ok(score) if score >= settings.threshold => {
                let how = if speaking { ", over a reply" } else { "" };
                crate::link::log::info(&format!("wake word: heard ({score:.2}{how})"));
                let (recording, feed) = Recording::fed(ops.clone(), || {});
                message = Some((feed, Some(Ending::new(&[&loud[..], &over[..]].concat()))));
                tell(Event::Heard(recording));
            }
            Ok(_) => {}
            Err(e) => return format!("the model failed: {e}"),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::mpsc;
    use std::time::Duration;

    /// Loudness, a frame at a time, until the message ends; and the frame it ended at.
    fn ending(before: &[f32], after: impl Iterator<Item = f32>) -> Option<(End, usize)> {
        let mut e = Ending::new(before);
        after.enumerate().find_map(|(i, l)| e.hear(l).map(|end| (end, i)))
    }

    fn phrase(room: f32, voice: f32) -> Vec<f32> {
        [vec![room; 30], vec![voice; 9]].concat()
    }

    #[test]
    fn a_message_ends_when_the_talking_does() {
        for (room, voice) in [(20.0, 900.0), (300.0, 4000.0), (40.0, 250.0)] {
            // Two seconds of talking with a pause for thought in it, softer than the phrase was.
            let talk = [vec![voice * 0.6; 12], vec![room; 9], vec![voice * 0.6; 12]].concat();
            let after = talk.into_iter().chain(std::iter::repeat_n(room, 100));
            assert_eq!(ending(&phrase(room, voice), after), Some((End::Said, 33 + Ending::QUIET - 1)));
        }
    }

    #[test]
    fn a_reply_with_the_phrases_name_in_it_may_be_the_desks_own_voice() {
        let word = |w: &str| Settings { models: PathBuf::new(), word: w.into(), threshold: 0.5 };
        assert!(word("alexa").said_in("That's what Alexa's for."));
        assert!(!word("alexa").said_in("Alexander is relaxed."));
        assert!(word("hey_hermes").said_in("I'm Hermes.") && !word("hey_hermes").said_in("Hey there."));
    }

    #[test]
    fn nothing_said_is_given_up_and_endless_noise_is_cut() {
        // The phrase's own last sound is not a message.
        let after = [900.0, 700.0].into_iter().chain(std::iter::repeat(20.0));
        assert_eq!(ending(&phrase(20.0, 900.0), after), Some((End::Nothing, Ending::NOTHING - 1)));
        assert_eq!(
            ending(&phrase(20.0, 900.0), std::iter::repeat(900.0)),
            Some((End::Said, Ending::MOST - 1)),
            "music after the phrase"
        );
    }

    #[test]
    fn the_settings() {
        let read = |t: &str| Settings::read(&crate::config::parse(t));
        assert_eq!(read(""), None);
        assert_eq!(read("wake_word = \"\""), None);
        assert_eq!(read("wake_word = \"../../etc/x\""), None);
        let s = read("wake_word = \"hey_jarvis\"\nwake_sensitivity = 0.7").unwrap();
        assert_eq!((s.phrase().as_str(), (s.threshold * 100.0).round()), ("Hey Jarvis", 30.0));
        assert_eq!(read("wake_word = \"alexa\"").unwrap().threshold, 0.5);
    }

    #[test]
    fn a_missing_model_says_so() {
        let settings = Settings { models: "/nonexistent".into(), word: "hey_jarvis".into(), threshold: 0.5 };
        let (ops, _ops) = mpsc::channel();
        let (tx, rx) = mpsc::channel();
        let _l = Listener::start(&["false"], settings, "x", ops, move |e| drop(tx.send(e))).unwrap();
        match rx.recv_timeout(Duration::from_secs(5)) {
            Ok(Event::Failed(why)) => assert!(why.contains("melspectrogram.onnx"), "{why}"),
            _ => panic!("it should have failed"),
        }
    }
}
