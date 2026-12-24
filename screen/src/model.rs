// SPDX-License-Identifier: GPL-3.0-only
//! Everything the service's events say (docs/local-api.md), as plain Rust.
//!
//! This is the one copy of the screen's state logic.

use crate::scene::Art;
use serde::Deserialize;
use serde_json::{Map, Value};

#[derive(Debug, Clone, Default, Deserialize, PartialEq)]
pub struct Media {
    #[serde(default)]
    pub id: String,
    #[serde(default)]
    pub kind: String,
    #[serde(default)]
    pub name: String,
    #[serde(default)]
    pub mime: String,
    #[serde(default)]
    pub size: Option<u64>,
    #[serde(default)]
    pub url: String,
}

#[derive(Debug, Clone, Default, Deserialize, PartialEq)]
pub struct Message {
    pub id: String,
    pub role: String,
    #[serde(default)]
    pub text: String,
    #[serde(default)]
    pub ts: f64,
    #[serde(default)]
    pub media: Vec<Media>,
    #[serde(default)]
    pub interim: bool,
    #[serde(default)]
    pub error: Option<String>,
    #[serde(default)]
    pub command: Option<String>,
}

#[derive(Debug, Clone, Default, Deserialize, PartialEq)]
pub struct View {
    #[serde(default)]
    pub profile: String,
    #[serde(default)]
    pub session_id: String,
    #[serde(default)]
    pub kind: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub messages: Vec<Message>,
    #[serde(default)]
    pub fresh: bool,
    /// On a fresh chat: the one before it, to go back to.
    #[serde(default)]
    pub earlier: Option<Earlier>,
}

#[derive(Debug, Clone, Default, Deserialize, PartialEq)]
pub struct Earlier {
    #[serde(default)]
    pub session_id: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub preview: String,
    #[serde(default)]
    pub last_active: Option<f64>,
}

#[derive(Debug, Clone, Default, Deserialize, PartialEq)]
pub struct Tool {
    #[serde(default)]
    pub id: String,
    #[serde(default)]
    pub name: String,
    #[serde(default)]
    pub label: String,
    #[serde(default)]
    pub state: String,
    #[serde(default)]
    pub progress: Option<f64>,
}

impl Tool {
    pub fn label(&self) -> String {
        if !self.label.is_empty() {
            self.label.clone()
        } else {
            self.name.replace(['_', '.'], " ")
        }
    }
}

#[derive(Debug, Clone, Default, Deserialize, PartialEq)]
pub struct Turn {
    #[serde(default)]
    pub id: String,
    #[serde(default)]
    pub text: String,
    #[serde(default)]
    pub status: String,
    #[serde(default)]
    pub tools: Vec<Tool>,
    /// The finished reply has arrived as a message; the live one gives way to it.
    #[serde(skip)]
    pub replied: bool,
}

#[derive(Debug, Clone, Default, Deserialize, PartialEq)]
pub struct Choice {
    pub id: String,
    #[serde(default)]
    pub label: String,
}

/// What is playing (the service's `music`).
#[derive(Debug, Clone, Default, Deserialize, PartialEq)]
pub struct Track {
    pub title: String,
    #[serde(default)]
    pub by: String,
    #[serde(default)]
    pub art: Option<String>,
    /// Where it plays: `spotify`, whose mark goes with what it says, or `jellyfin`.
    #[serde(default)]
    pub source: String,
}

#[derive(Debug, Clone, Default, Deserialize, PartialEq)]
pub struct Prompt {
    pub id: String,
    #[serde(default)]
    pub kind: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub text: String,
    #[serde(default)]
    pub command: Option<String>,
    #[serde(default)]
    pub choices: Vec<Choice>,
    #[serde(default)]
    pub free_text: bool,
}

impl Prompt {
    /// The answers this screen offers. Approvals only ever "deny" and "once" (rule 4), Deny first.
    pub fn answers(&self) -> Vec<Choice> {
        if self.kind == "approval" {
            vec![
                Choice { id: "deny".into(), label: "Deny".into() },
                Choice { id: "once".into(), label: "Allow once".into() },
            ]
        } else {
            self.choices.clone()
        }
    }
}

#[derive(Debug, Clone, Default, Deserialize, PartialEq)]
pub struct Profile {
    pub name: String,
    #[serde(default)]
    pub display_name: String,
    #[serde(default)]
    pub is_default: bool,
    #[serde(default)]
    pub avatar: Option<String>,
}

#[derive(Debug, Clone, Default, Deserialize, PartialEq)]
pub struct Aura {
    pub idle: Option<String>,
    pub working: Option<String>,
    pub waiting: Option<String>,
}

#[derive(Debug, Clone, Default, Deserialize, PartialEq)]
pub struct Theme {
    pub accent: Option<String>,
    pub on_accent: Option<String>,
    pub background: Option<String>,
    #[serde(default)]
    pub aura: Aura,
}

/// What changed, so the UI updates only that.
#[derive(Debug, Default, Clone, Copy, PartialEq)]
pub struct Changed {
    pub messages: bool,
    pub turn: bool,
    pub prompt: bool,
    pub header: bool,
    pub theme: bool,
    pub settings: bool,
    pub widgets: bool,
    pub music: bool,
    pub scene: bool,
    pub background: bool,
    pub link: bool,
    pub voice: bool,
    pub notice: bool,
    /// Something that should wake the screen (a new message in the open chat, a prompt).
    pub attention: bool,
    /// Hermes asked for the lock screen (`lock_screen`); `Some(true)`: and the screen off.
    pub lock: Option<bool>,
}

impl Changed {
    fn all() -> Self {
        Changed {
            messages: true,
            turn: true,
            prompt: true,
            header: true,
            theme: true,
            settings: true,
            widgets: true,
            music: true,
            scene: true,
            background: true,
            link: true,
            voice: true,
            notice: false,
            attention: false,
            lock: None,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Mood {
    Idle,
    Working,
    Waiting,
    Away,
}

#[derive(Debug, Default)]
pub struct Model {
    /// Whether the WebSocket to the service is open.
    pub connected: bool,
    /// setup, signin, connecting, offline or ready
    pub state: String,
    pub error: String,
    pub profiles: Vec<Profile>,
    pub view: View,
    pub turn: Option<Turn>,
    pub prompt: Option<Prompt>,
    pub settings: Map<String, Value>,
    pub theme: Theme,
    pub widgets: Vec<Value>,
    /// What is playing, for the lock screen.
    pub music: Option<Track>,
    /// The lock screen's scene, as the service checked it, and the cover it may follow.
    pub scene: Option<Value>,
    /// The picture behind the chat, as the service checked it (null: none), with its `url`.
    pub background: Value,
    pub art: Option<Art>,
    pub device_name: String,
    /// Whether the service can turn speech into text, and if not, why.
    pub voice_available: bool,
    pub voice_error: String,
    /// The latest `voice` event: `(id, state, error)`.
    pub voice: Option<(String, String, String)>,
    /// The latest `notice`: text, whether it is a warning or an error, and for how long.
    pub notice: Option<(String, bool, f64)>,
}

impl Model {
    pub fn disconnected(&mut self) -> Changed {
        self.connected = false;
        Changed { header: true, link: true, ..Default::default() }
    }

    /// Applies one event from the service.
    pub fn apply(&mut self, event: &Value) -> Changed {
        let kind = event.get("type").and_then(Value::as_str).unwrap_or("");
        let field = |name: &str| event.get(name).cloned().unwrap_or(Value::Null);
        let mut changed = Changed::default();
        match kind {
            "hello" => {
                self.connected = true;
                self.state = str_of(event, "state");
                self.error = str_of(event, "error");
                self.profiles = from(field("profiles"));
                self.view = from(field("view"));
                self.turn = from(field("turn"));
                self.prompt = from(field("prompt"));
                self.settings = field("settings").as_object().cloned().unwrap_or_default();
                self.theme = from(field("theme"));
                self.widgets = field("widgets").as_array().cloned().unwrap_or_default();
                self.music = from(field("music"));
                self.scene = Some(field("scene")).filter(Value::is_object);
                self.art = from(field("art"));
                self.background = field("background");
                self.device_name = event.pointer("/device/name").and_then(Value::as_str).unwrap_or("").into();
                self.voice_available = event.pointer("/voice/available").and_then(Value::as_bool).unwrap_or(false);
                self.voice_error = event.pointer("/voice/error").and_then(Value::as_str).unwrap_or("").into();
                changed = Changed::all();
            }
            "link" => {
                self.state = str_of(event, "state");
                self.error = str_of(event, "error");
                changed.link = true;
                changed.header = true;
            }
            "profiles" => {
                self.profiles = from(field("profiles"));
                changed.header = true;
            }
            "view" => {
                self.view = from(field("view"));
                changed.messages = true;
                changed.header = true;
            }
            "title" => {
                if str_of(event, "session_id") == self.view.session_id {
                    self.view.title = str_of(event, "title");
                    changed.header = true;
                }
            }
            "message" => {
                let message: Message = from(field("message"));
                if message.id.is_empty() {
                    return changed;
                }
                if message.role == "assistant" && !message.interim {
                    if let Some(turn) = self.turn.as_mut() {
                        turn.replied = true;
                        changed.turn = true;
                    }
                }
                match self.view.messages.iter_mut().find(|m| m.id == message.id) {
                    Some(existing) => *existing = message,
                    None => {
                        self.view.messages.push(message);
                        changed.attention = true;
                    }
                }
                changed.messages = true;
            }
            "turn.start" => {
                self.turn = from(field("turn"));
                if self.turn.is_none() {
                    self.turn = Some(Turn::default());
                }
                changed.turn = true;
                changed.header = true;
                changed.attention = true;
            }
            "turn.delta" => {
                if let Some(turn) = self.turn.as_mut() {
                    turn.text = str_of(event, "text");
                    changed.turn = true;
                    changed.header = true;
                }
            }
            "turn.activity" => {
                if let Some(turn) = self.turn.as_mut() {
                    turn.status = str_of(event, "status");
                    turn.tools = from(field("tools"));
                    changed.header = true;
                }
            }
            "turn.end" => {
                self.turn = None;
                changed.turn = true;
                changed.header = true;
                changed.messages = true;
            }
            "prompt" => {
                self.prompt = from(field("prompt"));
                changed.prompt = true;
                changed.header = true;
                changed.attention = true;
            }
            "prompt.close" => {
                if self.prompt.as_ref().map(|p| p.id.as_str()) == event.get("id").and_then(Value::as_str) {
                    self.prompt = None;
                    changed.prompt = true;
                    changed.header = true;
                }
            }
            "settings" => {
                if let Some(map) = event.get("settings").and_then(Value::as_object) {
                    for (k, v) in map {
                        self.settings.insert(k.clone(), v.clone());
                    }
                }
                changed.settings = true;
                changed.theme = true;
            }
            "theme" => {
                self.theme = from(field("theme"));
                changed.theme = true;
            }
            "widgets" => {
                self.widgets = field("widgets").as_array().cloned().unwrap_or_default();
                changed.widgets = true;
            }
            "music" => {
                self.music = from(field("music"));
                changed.music = true;
            }
            "scene" => {
                self.scene = Some(field("scene")).filter(Value::is_object);
                changed.scene = true;
            }
            "background" => {
                self.background = field("background");
                changed.background = true;
            }
            "art" => {
                self.art = from(field("art"));
                changed.scene = true;
            }
            "attention" => changed.attention = true,
            "voice" => {
                self.voice = Some((str_of(event, "id"), str_of(event, "state"), str_of(event, "error")));
                changed.voice = true;
            }
            "notice" => {
                let level = str_of(event, "level");
                let ttl = event.get("ttl_s").and_then(Value::as_f64).unwrap_or(6.0).clamp(2.0, 30.0);
                self.notice = Some((str_of(event, "text"), level == "warning" || level == "error", ttl));
                changed.notice = true;
            }
            "lock" => changed.lock = Some(event.get("off").and_then(Value::as_bool) == Some(true)),
            _ => {}
        }
        changed
    }

    pub fn mood(&self) -> Mood {
        if !self.connected || self.state != "ready" {
            Mood::Away
        } else if self.prompt.is_some() {
            Mood::Waiting
        } else if self.turn.is_some() {
            Mood::Working
        } else {
            Mood::Idle
        }
    }

    pub fn profile(&self) -> Option<&Profile> {
        self.profiles
            .iter()
            .find(|p| p.name == self.view.profile)
            .or_else(|| self.profiles.iter().find(|p| p.is_default))
    }

    pub fn name(&self) -> String {
        match self.profile() {
            Some(p) if !p.display_name.is_empty() => p.display_name.clone(),
            Some(p) => p.name.clone(),
            None => "Hermes".into(),
        }
    }

    pub fn setting_str(&self, key: &str, default: &str) -> String {
        self.settings.get(key).and_then(Value::as_str).unwrap_or(default).to_string()
    }

    pub fn setting_f64(&self, key: &str, default: f64) -> f64 {
        self.settings.get(key).and_then(Value::as_f64).unwrap_or(default)
    }

    pub fn setting_bool(&self, key: &str, default: bool) -> bool {
        self.settings.get(key).and_then(Value::as_bool).unwrap_or(default)
    }

    /// The words of Hermes's latest reply, with what it said on the way to it.
    pub fn latest_reply(&self) -> String {
        let written = self.turn.iter().map(|t| t.text.as_str());
        let said = self.view.messages.iter().rev().take_while(|m| m.role == "assistant").map(|m| m.text.as_str());
        written.chain(said).collect::<Vec<_>>().join("\n")
    }

    /// The header's two lines: while Hermes works, what
    /// it is doing and the tool it is running; otherwise its name and, with side chats, the chat.
    pub fn header_lines(&self) -> (String, String) {
        let name = self.name();
        if !self.connected {
            return (name, "Starting up".into());
        }
        match self.state.as_str() {
            "connecting" => return (name, "Connecting".into()),
            "offline" => return (name, "Not connected".into()),
            "setup" | "signin" => return (name, "Not set up".into()),
            _ => {}
        }
        let Some(turn) = &self.turn else {
            let full = self.setting_bool("conversations", false);
            let title = if !full {
                String::new()
            } else if self.view.kind == "main" {
                "Main chat".into()
            } else if self.view.title.is_empty() {
                "New chat".into()
            } else {
                self.view.title.clone()
            };
            return (name, title);
        };
        let tool = turn.tools.iter().rev().find(|t| t.state == "running");
        let line1 = if self.prompt.is_some() {
            "Waiting for you".to_string()
        } else if !turn.status.is_empty() {
            turn.status.clone()
        } else if tool.is_some() {
            "Working".into()
        } else if !turn.text.is_empty() {
            "Writing".into()
        } else {
            "Thinking".into()
        };
        let line2 = match tool {
            Some(t) if self.prompt.is_none() => t.label(),
            _ => String::new(),
        };
        (line1, line2)
    }

    /// A fresh chat with an earlier one to go back to.
    pub fn going_back(&self) -> Option<&Earlier> {
        let earlier = self.view.earlier.as_ref()?;
        let fresh = self.view.fresh && self.view.messages.is_empty() && self.turn.is_none();
        (fresh && !earlier.session_id.is_empty()).then_some(earlier)
    }

    /// The newest reply of Hermes's with an id, for Ctrl+L.
    pub fn newest_reply(&self) -> Option<&Message> {
        self.view.messages.iter().rev().find(|m| m.role == "assistant" && !m.interim && !m.text.trim().is_empty())
    }

    /// How far the running tool has got, if it says.
    pub fn progress(&self) -> Option<f64> {
        let turn = self.turn.as_ref()?;
        turn.tools.iter().rev().find(|t| t.state == "running")?.progress
    }
}

fn str_of(v: &Value, key: &str) -> String {
    v.get(key).and_then(Value::as_str).unwrap_or("").to_string()
}

fn from<T: for<'de> Deserialize<'de> + Default>(v: Value) -> T {
    if v.is_null() {
        return T::default();
    }
    serde_json::from_value(v).unwrap_or_default()
}

/// A streamed reply written out at a reading pace: 40 to 80 characters a
/// second, catching up quickly when the model is far ahead.
#[derive(Debug, Default, Clone)]
pub struct Pacer {
    target: Vec<char>,
    shown: f64,
}

pub const MIN_RATE: f64 = 40.0;
pub const MAX_RATE: f64 = 80.0;
pub const FAR_BEHIND: f64 = 120.0;

fn rate_for(backlog: f64) -> f64 {
    if backlog <= 0.0 {
        0.0
    } else if backlog > FAR_BEHIND {
        MAX_RATE.max(backlog * 4.0)
    } else {
        MIN_RATE + (MAX_RATE - MIN_RATE) * (backlog / FAR_BEHIND).min(1.0)
    }
}

impl Pacer {
    pub fn set_target(&mut self, text: &str) {
        let next: Vec<char> = text.chars().collect();
        let shown = self.shown.floor() as usize;
        if !next.starts_with(&self.target[..shown.min(self.target.len())]) {
            let common = self.target.iter().zip(next.iter()).take_while(|(a, b)| a == b).count();
            self.shown = self.shown.min(common as f64);
        }
        self.target = next;
    }

    /// Advances by `dt` seconds; returns whether the visible text changed.
    pub fn step(&mut self, dt: f64) -> bool {
        let before = self.shown.floor();
        let backlog = self.target.len() as f64 - self.shown;
        if backlog <= 0.0 {
            self.shown = self.target.len() as f64;
            return before != self.shown;
        }
        self.shown = (self.shown + rate_for(backlog) * dt.min(0.25)).min(self.target.len() as f64);
        self.shown.floor() != before
    }

    pub fn done(&self) -> bool {
        self.shown.floor() as usize >= self.target.len()
    }

    /// The visible text, ending at a word so a half-written word never shows.
    pub fn text(&self) -> String {
        let n = (self.shown.floor() as usize).min(self.target.len());
        if n >= self.target.len() {
            return self.target.iter().collect();
        }
        let mut end = n;
        while end > 0 && !self.target[end - 1].is_whitespace() {
            end -= 1;
        }
        self.target[..end].iter().collect()
    }

    pub fn finish(&mut self) {
        self.shown = self.target.len() as f64;
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn hello() -> Value {
        json!({"type": "hello", "version": 2, "state": "ready", "error": "",
            "profiles": [{"name": "default", "display_name": "Hermes", "is_default": true, "avatar": "/avatar/default"}],
            "view": {"profile": "default", "session_id": "bot-1", "kind": "main", "title": "", "has_more": false,
                     "messages": [{"id": "m1", "role": "user", "text": "Morning", "ts": 1.0, "media": []}]},
            "turn": null, "prompt": null, "settings": {"theme": "dark", "conversations": false},
            "theme": {}, "widgets": [], "device": {"name": "Desk"}})
    }

    #[test]
    fn a_turn_from_start_to_end() {
        let mut m = Model::default();
        m.apply(&hello());
        assert_eq!(m.mood(), Mood::Idle);
        assert_eq!(m.header_lines(), ("Hermes".into(), "".into()));
        m.apply(
            &json!({"type": "turn.start", "turn": {"id": "t1", "started": 1, "text": "", "status": "", "tools": []}}),
        );
        assert_eq!(m.mood(), Mood::Working);
        assert_eq!(m.header_lines().0, "Thinking");
        m.apply(&json!({"type": "turn.activity", "status": "", "tools": [{"id": "a", "name": "web_search", "label": "Searching the web", "state": "running", "progress": 0.5}]}));
        assert_eq!(m.header_lines(), ("Working".into(), "Searching the web".into()));
        assert_eq!(m.progress(), Some(0.5));
        m.apply(&json!({"type": "turn.delta", "text": "Three trains"}));
        assert_eq!(m.turn.as_ref().unwrap().text, "Three trains");
        let c = m.apply(&json!({"type": "message", "message": {"id": "m2", "role": "assistant", "text": "Three trains.", "ts": 2.0, "media": []}}));
        assert!(c.messages && c.attention);
        assert!(m.turn.as_ref().unwrap().replied);
        m.apply(&json!({"type": "turn.end", "outcome": "success"}));
        assert!(m.turn.is_none());
        assert_eq!(m.view.messages.len(), 2);
    }

    #[test]
    fn a_message_with_a_known_id_replaces_it() {
        let mut m = Model::default();
        m.apply(&hello());
        let c = m
            .apply(&json!({"type": "message", "message": {"id": "m1", "role": "user", "text": "Morning!", "ts": 1.0}}));
        assert!(!c.attention);
        assert_eq!(m.view.messages.len(), 1);
        assert_eq!(m.view.messages[0].text, "Morning!");
    }

    #[test]
    fn approvals_offer_only_deny_and_once_with_deny_first() {
        let mut m = Model::default();
        m.apply(&hello());
        m.apply(&json!({"type": "prompt", "prompt": {"id": "p1", "kind": "approval", "title": "Allow this command?",
            "text": "Delete the build cache", "command": "rm -rf ~/build/cache",
            "choices": [{"id": "once", "label": "Allow once"}, {"id": "session", "label": "This session"},
                        {"id": "always", "label": "Always"}, {"id": "deny", "label": "Deny"}], "free_text": false}}));
        assert_eq!(m.mood(), Mood::Waiting);
        let ids: Vec<_> = m.prompt.as_ref().unwrap().answers().into_iter().map(|c| c.id).collect();
        assert_eq!(ids, ["deny", "once"]);
        m.apply(&json!({"type": "prompt.close", "id": "other"}));
        assert!(m.prompt.is_some());
        m.apply(&json!({"type": "prompt.close", "id": "p1"}));
        assert!(m.prompt.is_none());
    }

    #[test]
    fn away_until_ready() {
        let mut m = Model::default();
        assert_eq!(m.mood(), Mood::Away);
        m.apply(&hello());
        m.apply(&json!({"type": "link", "state": "offline", "error": "Hermes is not answering."}));
        assert_eq!(m.mood(), Mood::Away);
        assert_eq!(m.header_lines().1, "Not connected");
        m.disconnected();
        assert_eq!(m.header_lines().1, "Starting up");
    }

    #[test]
    fn the_pacer_reads_at_a_steady_pace_and_never_shows_half_a_word() {
        let mut p = Pacer::default();
        p.set_target("Hello there, this is a reply");
        assert!(p.step(0.1)); // 4 or more characters
        assert!(p.text().is_empty() || p.text().ends_with(' '));
        for _ in 0..100 {
            p.step(0.05);
        }
        assert!(p.done());
        assert_eq!(p.text(), "Hello there, this is a reply");
        // The reply is rewritten: what still matches stays shown.
        p.set_target("Hello there, that was");
        assert!(!p.done());
        assert!(p.text().starts_with("Hello there, "));
    }
}
