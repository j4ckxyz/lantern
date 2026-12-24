// SPDX-License-Identifier: GPL-3.0-only
//! Replies read aloud: the service turns a reply into sound (`speech.*`, docs/local-api.md) and
//! this plays it with `aplay`, on the device the `speaker` setting names (a Bluetooth speaker
//! through BlueALSA, say). Without that setting the native screen is silent.
//!
//! Anyone in the room hears it, so only an answer to something asked at this desk is read out
//! ([`Asked`]), and never from the clock (bind.rs).
//!
//! The desk must not take its own voice for someone's: while it speaks, and for a moment after,
//! [`hushed`] says so, and nothing the microphone picks up is recorded. The wake word is still
//! listened for, so that someone can talk over a reply (wake.rs).

use std::io::Write;
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::mpsc::{Receiver, RecvTimeoutError, Sender};
use std::sync::{Arc, Mutex, OnceLock};
use std::time::{Duration, Instant};

/// Bluetooth speakers swallow the first moment of a stream as they start.
const LEAD: Duration = Duration::from_millis(300);
/// Hermes is read out as it writes, so its next sentence may be a while coming (it may be using a
/// tool). Silence fills the wait, or the speaker would stop and swallow the start of what follows.
const AHEAD: Duration = Duration::from_millis(400);
const FILL: Duration = Duration::from_millis(100);
/// Sound still on its way through the speaker once `aplay` has finished, or has been stopped.
const TAIL: Duration = Duration::from_millis(800);
const TAIL_STOPPED: Duration = Duration::from_millis(400);

// -- not hearing itself -----------------------------------------------------------------------

/// Milliseconds since the first use, up to which the microphone is not to be believed.
static HUSH_UNTIL: AtomicU64 = AtomicU64::new(0);

fn now_ms() -> u64 {
    static START: OnceLock<Instant> = OnceLock::new();
    START.get_or_init(Instant::now).elapsed().as_millis() as u64
}

/// Whether the desk is speaking, or has only just stopped.
pub fn hushed() -> bool {
    now_ms() < HUSH_UNTIL.load(Ordering::SeqCst)
}

fn hush() {
    HUSH_UNTIL.store(u64::MAX, Ordering::SeqCst);
}

fn hush_ends(after: Duration) {
    HUSH_UNTIL.store(now_ms() + after.as_millis() as u64, Ordering::SeqCst);
}

// -- which replies ----------------------------------------------------------------------------

/// Follows a question from this desk to its answer. The chat is shared with the phone and with
/// Hermes's routines, whose replies are not for the room.
#[derive(Debug, Clone, Copy, Default, PartialEq)]
pub enum Asked {
    #[default]
    No,
    /// Sent from here; Hermes has not begun.
    Sent,
    Answering,
    /// The answer has come. Its sound follows within a moment.
    Answered(Instant),
}

impl Asked {
    const SOON: Duration = Duration::from_secs(60);

    pub fn turn_started(&mut self) {
        *self = match self {
            Asked::Sent | Asked::Answering => Asked::Answering,
            _ => Asked::No,
        };
    }

    pub fn turn_ended(&mut self, now: Instant) {
        if *self == Asked::Answering {
            *self = Asked::Answered(now);
        }
    }

    /// Whether the speech that has just begun is the answer. Only once for each question.
    pub fn take(&mut self, now: Instant) -> bool {
        let yes = match *self {
            Asked::Answering => true,
            Asked::Answered(at) => now.duration_since(at) < Asked::SOON,
            Asked::No | Asked::Sent => false,
        };
        if yes {
            *self = Asked::No;
        }
        yes
    }
}

// -- pace -------------------------------------------------------------------------------------

/// Speaks faster or slower at the same pitch, whatever the voice (WSOLA): short pieces of the sound
/// are laid closer together or further apart, each moved a little to where it fits the last.
struct Pace {
    speed: f64,
    /// Samples in a piece, in the fade between two, and how far a piece may move.
    piece: usize,
    fade: usize,
    seek: usize,
    waiting: Vec<i16>,
    /// Where the next piece would start, in `waiting`.
    at: f64,
    /// The end of the last piece, to fade out of.
    tail: Vec<i16>,
}

impl Pace {
    fn new(speed: f64, rate: u32) -> Pace {
        let ms = |ms: usize| rate as usize * ms / 1000;
        Pace {
            speed: speed.clamp(0.5, 2.0),
            piece: ms(40),
            fade: ms(8),
            seek: ms(12),
            waiting: Vec::new(),
            at: 0.0,
            tail: Vec::new(),
        }
    }

    fn change(&mut self, sound: Vec<i16>) -> Vec<i16> {
        if (self.speed - 1.0).abs() < 0.01 {
            return sound;
        }
        self.waiting.extend(sound);
        let mut out = Vec::new();
        while self.at as usize + self.seek + self.piece <= self.waiting.len() {
            let from = self.at as usize;
            let start = from + self.best(&self.waiting[from..from + self.seek + self.fade]);
            let piece = self.waiting[start..start + self.piece].to_vec();
            self.tail_into(&mut out, &piece[..self.fade]);
            out.extend(&piece[self.fade..self.piece - self.fade]);
            self.tail = piece[self.piece - self.fade..].to_vec();
            self.at += (self.piece - self.fade) as f64 * self.speed;
        }
        let used = (self.at as usize).min(self.waiting.len());
        self.waiting.drain(..used);
        self.at -= used as f64;
        out
    }

    /// What is left, when nothing follows for now.
    fn flush(&mut self) -> Vec<i16> {
        let left = std::mem::take(&mut self.waiting);
        let left = &left[(self.at as usize).min(left.len())..];
        self.at = 0.0;
        let mut out = Vec::new();
        let fade = left.len().min(self.fade);
        self.tail_into(&mut out, &left[..fade]);
        out.extend(&left[fade..]);
        out
    }

    /// The last piece's end, fading into `next`.
    fn tail_into(&mut self, out: &mut Vec<i16>, next: &[i16]) {
        let tail = std::mem::take(&mut self.tail);
        if tail.is_empty() {
            return out.extend(next);
        }
        for (i, old) in tail.iter().enumerate() {
            let k = i as f32 / tail.len() as f32;
            let new = next.get(i).copied().unwrap_or(0);
            out.push((*old as f32 * (1.0 - k) + new as f32 * k) as i16);
        }
    }

    /// Where in `within` the last piece's end is most like what is there.
    fn best(&self, within: &[i16]) -> usize {
        if self.tail.is_empty() {
            return 0;
        }
        let fit = |at: usize| {
            let (mut like, mut power) = (0f32, 1f32);
            for (a, b) in self.tail.iter().zip(&within[at..]) {
                like += *a as f32 * *b as f32;
                power += *b as f32 * *b as f32;
            }
            like / power.sqrt()
        };
        (0..within.len() - self.fade).step_by(2).max_by(|a, b| fit(*a).total_cmp(&fit(*b))).unwrap_or(0)
    }
}

fn bytes_of(sound: &[i16]) -> Vec<u8> {
    sound.iter().flat_map(|s| s.to_le_bytes()).collect()
}

// -- playing ----------------------------------------------------------------------------------

/// How it ended, told once: Ok when it was played to the end or stopped.
pub type Ended = Result<(), String>;

/// One reply being read out. Dropping it stops it.
pub struct Speech {
    /// The service's id for it.
    pub id: String,
    feed: Option<Sender<Vec<i16>>>,
    child: Arc<Mutex<Option<Child>>>,
    stopped: Arc<AtomicBool>,
    done: Arc<AtomicBool>,
    volume: f32,
    /// Half a sample, when a frame ended inside one.
    odd: Option<u8>,
    bytes_per_second: usize,
    bytes: usize,
    /// When the last of it came.
    finished: Option<Instant>,
}

impl Speech {
    /// Starts `aplay` on `device`. `command` is the program (and any arguments before aplay's
    /// own): a stand-in in tests. `tell` is called on the playing thread when it is over.
    pub fn start(
        command: &[&str],
        device: &str,
        id: &str,
        rate: u32,
        volume: f64,
        speed: f64,
        tell: impl FnOnce(Ended) + Send + 'static,
    ) -> Result<Speech, String> {
        let mut child = Command::new(command[0])
            .args(&command[1..])
            .args(["-q", "-D", device, "-f", "S16_LE", "-r", &rate.to_string(), "-c", "1", "-t", "raw"])
            .stdin(Stdio::piped())
            .stdout(Stdio::null())
            .stderr(Stdio::inherit()) // the journal says what ALSA made of the speaker
            .spawn()
            .map_err(|e| {
                if e.kind() == std::io::ErrorKind::NotFound {
                    "Reading aloud needs aplay: sudo apt install alsa-utils".to_string()
                } else {
                    format!("Can't start the speaker: {e}")
                }
            })?;
        let mut stdin = child.stdin.take().expect("a pipe");
        let (feed, sound): (Sender<Vec<i16>>, Receiver<Vec<i16>>) = std::sync::mpsc::channel();
        let child = Arc::new(Mutex::new(Some(child)));
        let (stopped, done) = (Arc::new(AtomicBool::new(false)), Arc::new(AtomicBool::new(false)));
        let bytes_per_second = rate as usize * 2;
        let silence = move |t: Duration| vec![0u8; (bytes_per_second as f32 * t.as_secs_f32()) as usize & !1];
        hush();
        let (c, s, d) = (child.clone(), stopped.clone(), done.clone());
        let body = move || {
            let begun = Instant::now();
            let mut open = stdin.write_all(&silence(LEAD)).is_ok();
            let mut given = LEAD;
            let mut pace = Pace::new(speed, rate);
            loop {
                let chunk = match sound.recv_timeout(FILL / 2) {
                    Ok(chunk) => bytes_of(&pace.change(chunk)),
                    Err(RecvTimeoutError::Timeout) if given < begun.elapsed() + AHEAD => {
                        [bytes_of(&pace.flush()), silence(FILL)].concat()
                    }
                    Err(RecvTimeoutError::Timeout) => continue,
                    Err(RecvTimeoutError::Disconnected) => break,
                };
                given += Duration::from_secs_f64(chunk.len() as f64 / bytes_per_second as f64);
                // Gone (stopped, or the speaker went): the rest is taken and thrown away.
                open = open && stdin.write_all(&chunk).is_ok();
            }
            if open {
                let _ = stdin.write_all(&bytes_of(&pace.flush()));
            }
            drop(stdin); // it plays what it has, then exits
            let status = loop {
                match c.lock().unwrap().as_mut().map(Child::try_wait) {
                    Some(Ok(None)) => {}
                    Some(Ok(Some(status))) => break Some(status),
                    _ => break None,
                }
                std::thread::sleep(Duration::from_millis(20));
            };
            *c.lock().unwrap() = None;
            if s.load(Ordering::SeqCst) {
                return; // dropped, which ends the hush itself; another may be speaking by now
            }
            hush_ends(TAIL);
            d.store(true, Ordering::SeqCst);
            tell(if status.is_some_and(|st| st.success()) {
                Ok(())
            } else {
                Err("Can't play on the speaker. Is it switched on?".into())
            });
        };
        if let Err(e) = std::thread::Builder::new().name("speech".into()).spawn(body) {
            hush_ends(Duration::ZERO);
            return Err(e.to_string());
        }
        Ok(Speech {
            id: id.to_string(),
            feed: Some(feed),
            child,
            stopped,
            done,
            volume: volume.clamp(0.0, 1.0) as f32,
            odd: None,
            bytes_per_second,
            bytes: 0,
            finished: None,
        })
    }

    /// More of it: signed 16-bit little-endian mono.
    pub fn push(&mut self, pcm: &[u8]) {
        let Some(feed) = &self.feed else { return };
        let mut bytes: Vec<u8> = self.odd.take().into_iter().chain(pcm.iter().copied()).collect();
        if bytes.len() % 2 == 1 {
            self.odd = bytes.pop();
        }
        self.bytes += bytes.len();
        let sound = bytes.as_chunks::<2>().0.iter().map(|s| (i16::from_le_bytes(*s) as f32 * self.volume) as i16);
        let _ = feed.send(sound.collect());
    }

    /// No more is coming: it plays to its end.
    pub fn finish(&mut self) {
        self.feed = None;
        self.finished.get_or_insert_with(Instant::now);
    }

    /// Everything has come and there has been ample time to play it, yet it goes on: the speaker
    /// went away without a word.
    pub fn stuck(&self) -> bool {
        let length = Duration::from_secs_f64(self.bytes as f64 / self.bytes_per_second as f64);
        !self.done.load(Ordering::SeqCst)
            && self.finished.is_some_and(|at| at.elapsed() > length * 2 + Duration::from_secs(20))
    }
}

impl Drop for Speech {
    fn drop(&mut self) {
        if self.done.load(Ordering::SeqCst) {
            return;
        }
        self.stopped.store(true, Ordering::SeqCst);
        if let Some(child) = self.child.lock().unwrap().as_mut() {
            let _ = child.kill();
        }
        hush_ends(TAIL_STOPPED);
    }
}

/// A whole spoken clip (`speech.clip`), from a Hermes voice that cannot stream, as mono samples:
/// `(rate, signed 16-bit little-endian)`.
pub fn decode(clip: Vec<u8>) -> Result<(u32, Vec<u8>), String> {
    use symphonia::core::{audio::SampleBuffer, io::MediaSourceStream};
    let sound = MediaSourceStream::new(Box::new(std::io::Cursor::new(clip)), Default::default());
    let mut format = symphonia::default::get_probe()
        .format(&Default::default(), sound, &Default::default(), &Default::default())
        .map_err(|e| e.to_string())?
        .format;
    let track = format.default_track().ok_or("no sound in it")?;
    let mut decoder =
        symphonia::default::get_codecs().make(&track.codec_params, &Default::default()).map_err(|e| e.to_string())?;
    let (mut rate, mut out) = (0, Vec::new());
    while let Ok(packet) = format.next_packet() {
        let Ok(audio) = decoder.decode(&packet) else { continue };
        let spec = *audio.spec();
        rate = spec.rate;
        let mut samples = SampleBuffer::<i16>::new(audio.capacity() as u64, spec);
        samples.copy_interleaved_ref(audio);
        for frame in samples.samples().chunks(spec.channels.count().max(1)) {
            let mean = frame.iter().map(|s| *s as i32).sum::<i32>() / frame.len() as i32;
            out.extend((mean as i16).to_le_bytes());
        }
    }
    if out.is_empty() {
        return Err("no sound in it".into());
    }
    Ok((rate, out))
}

/// Tests that speak or record go one at a time: [`hushed`] is for the whole program.
#[cfg(test)]
pub static ONE: Mutex<()> = Mutex::new(());

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::mpsc;

    fn script(name: &str, body: &str) -> (std::path::PathBuf, String) {
        let dir = std::env::temp_dir().join(format!("lantern-speech-{name}-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let path = dir.join("aplay");
        std::fs::write(&path, body.replace("DIR", &dir.to_string_lossy())).unwrap();
        (dir, path.to_string_lossy().to_string())
    }

    #[test]
    fn plays_what_it_is_given_and_hears_nothing_meanwhile() {
        let _one = ONE.lock().unwrap_or_else(|e| e.into_inner());
        let (dir, program) = script("a", "echo \"$@\" >DIR/args\ncat >DIR/sound\n");
        let (tx, rx) = mpsc::channel();
        let mut s =
            Speech::start(&["sh", &program], "bluealsa", "x", 24000, 0.5, 1.0, move |e| drop(tx.send(e))).unwrap();
        assert!(hushed());
        // 1000 and -1000, cut in the middle of a sample.
        s.push(&[0xe8, 0x03, 0x18]);
        s.push(&[0xfc]);
        s.finish();
        assert_eq!(rx.recv_timeout(Duration::from_secs(5)).unwrap(), Ok(()));
        assert!(hushed(), "the end of it is still in the speaker");
        let sound = std::fs::read(dir.join("sound")).unwrap();
        assert_eq!(sound.len(), 24000 * 2 * 3 / 10 + 4);
        assert_eq!(sound[sound.len() - 4..], [500i16.to_le_bytes(), (-500i16).to_le_bytes()].concat());
        assert!(std::fs::read_to_string(dir.join("args"))
            .unwrap()
            .starts_with("-q -D bluealsa -f S16_LE -r 24000 -c 1"));
        std::thread::sleep(TAIL);
        assert!(!hushed());
        std::fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn a_faster_voice_takes_less_time_at_the_same_pitch() {
        let tone: Vec<i16> = (0..48_000)
            .map(|i| ((i as f64 * 200.0 * std::f64::consts::TAU / 24_000.0).sin() * 9000.0) as i16)
            .collect();
        for speed in [0.7, 1.0, 1.25, 1.6] {
            let mut pace = Pace::new(speed, 24_000);
            let mut out: Vec<i16> = tone.chunks(1000).flat_map(|c| pace.change(c.to_vec())).collect();
            out.extend(pace.flush());
            let seconds = out.len() as f64 / 24_000.0;
            assert!((seconds - 2.0 / speed).abs() < 0.06, "{speed}: {seconds}");
            let crossings = out.windows(2).filter(|w| w[0] < 0 && w[1] >= 0).count() as f64;
            assert!((crossings / seconds - 200.0).abs() < 6.0, "{speed}: {}", crossings / seconds);
            // Nothing clicks: no step is bigger than the tone's own.
            assert!(out.windows(2).all(|w| (w[0] as i32 - w[1] as i32).abs() < 900), "{speed}");
        }
    }

    #[test]
    fn a_wait_between_sentences_is_filled_with_silence() {
        let _one = ONE.lock().unwrap_or_else(|e| e.into_inner());
        let (dir, program) = script("d", "cat >DIR/sound\n");
        let (tx, rx) = mpsc::channel();
        let mut s = Speech::start(&["sh", &program], "x", "x", 24000, 1.0, 1.0, move |e| drop(tx.send(e))).unwrap();
        s.push(&[1; 4800]); // a tenth of a second
        std::thread::sleep(Duration::from_millis(1000));
        s.push(&[2; 4800]);
        s.finish();
        assert_eq!(rx.recv_timeout(Duration::from_secs(5)).unwrap(), Ok(()));
        let sound = std::fs::read(dir.join("sound")).unwrap();
        let at = |v: u8| sound.iter().position(|b| *b == v).unwrap() as f64 / 48_000.0;
        assert!((0.3..0.5).contains(&at(1)), "{}", at(1));
        // As long after the first as it came, give or take what is kept in hand.
        assert!((0.9..1.8).contains(&at(2)), "{}", at(2));
        std::thread::sleep(TAIL);
        std::fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn stopping_is_quiet_and_at_once() {
        let _one = ONE.lock().unwrap_or_else(|e| e.into_inner());
        let (dir, program) = script("b", "exec sleep 30\n");
        let (tx, rx) = mpsc::channel();
        let mut s = Speech::start(&["sh", &program], "x", "x", 24000, 1.0, 1.0, move |e| drop(tx.send(e))).unwrap();
        s.push(&vec![0; 480_000]); // more than the pipe holds
        drop(s);
        assert!(rx.recv_timeout(Duration::from_secs(5)).is_err(), "nothing to tell");
        std::thread::sleep(TAIL_STOPPED);
        assert!(!hushed());
        std::fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn a_speaker_that_is_off_says_so() {
        let _one = ONE.lock().unwrap_or_else(|e| e.into_inner());
        let (dir, program) = script("c", "exit 1\n");
        let (tx, rx) = mpsc::channel();
        let mut s = Speech::start(&["sh", &program], "x", "x", 24000, 1.0, 1.0, move |e| drop(tx.send(e))).unwrap();
        s.push(&vec![0; 480_000]);
        s.finish();
        assert!(rx.recv_timeout(Duration::from_secs(5)).unwrap().unwrap_err().contains("switched on"));
        std::thread::sleep(TAIL);
        std::fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn only_the_answer_to_this_desk_is_read_out() {
        let now = Instant::now();
        // The phone's question, or a routine.
        let mut a = Asked::No;
        a.turn_started();
        a.turn_ended(now);
        assert!(!a.take(now));
        // This desk's, whether its sound begins before or after the turn is over.
        let mut a = Asked::Sent;
        assert!(!a.take(now), "the last answer is not this one's");
        a.turn_started();
        assert!(a.clone().take(now));
        a.turn_ended(now);
        assert!(a.clone().take(now));
        assert!(!a.clone().take(now + Duration::from_secs(61)));
        let mut next = a;
        next.turn_started(); // someone else's, before this one's sound came
        assert!(!next.take(now));
        assert!(a.take(now) && !a.take(now), "once");
    }

    #[test]
    fn a_whole_clip_becomes_mono_samples() {
        // A stereo WAV of two frames: (100, 300) and (-100, -300).
        let data: Vec<u8> = [100i16, 300, -100, -300].iter().flat_map(|s| s.to_le_bytes()).collect();
        let mut wav = b"RIFF\x2c\0\0\0WAVEfmt \x10\0\0\0\x01\0\x02\0".to_vec();
        wav.extend(24000u32.to_le_bytes());
        wav.extend(96000u32.to_le_bytes());
        wav.extend(b"\x04\0\x10\0data\x08\0\0\0");
        wav.extend(&data);
        let (rate, pcm) = decode(wav).unwrap();
        assert_eq!((rate, pcm), (24000, [200i16.to_le_bytes(), (-200i16).to_le_bytes()].concat()));
        assert!(decode(b"not sound".to_vec()).is_err());
    }

    #[test]
    fn a_recording_leaves_the_desks_own_voice_out() {
        let _one = ONE.lock().unwrap_or_else(|e| e.into_inner());
        let (ops, _ops) = mpsc::channel();
        let (r, feed) = crate::voice::Recording::fed(ops, || {});
        hush();
        assert!(feed.push(&[1; 3200]));
        assert_eq!(r.seconds(), 0.0);
        hush_ends(Duration::ZERO);
        assert!(feed.push(&[1; 3200]));
        assert_eq!(r.seconds(), 0.1);
    }
}
