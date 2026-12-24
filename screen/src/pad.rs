// SPDX-License-Identifier: GPL-3.0-only
//! Typing by touch: the on-screen keyboard's keys and what they do to the text (ui/pad.slint draws
//! them). It writes a message or an answer, a setting's value, and the desk's address and sign-in.
//!
//! Letters, then two pages that between them have every character of a British keyboard, so any
//! password can be typed. Nothing here logs what is typed.

/// What is being typed.
#[derive(Debug, Clone, PartialEq)]
pub enum Field {
    /// A message, or the answer to the question with this id.
    Message(Option<String>),
    /// A value for the setting whose page is open in the menu.
    Value,
    /// Hermes's address, on a desk that has none. With `Some`, an address that is not encrypted has
    /// been warned about, and the same one again means it.
    Address(Option<String>),
    Username,
    /// The password, for this user name.
    Password(String),
}

#[derive(Debug, Clone, Copy, PartialEq)]
enum Page {
    Letters,
    Symbols,
    More,
}

#[derive(Debug, Clone, Copy, PartialEq)]
enum Shift {
    Off,
    Once,
    Lock,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Kind {
    Char(char),
    Shift,
    Backspace,
    /// To this page
    Letters,
    Symbols,
    More,
    Space,
    Done,
}

/// One key: where it is (across, from 0 to 1, and which row down) and what it says.
#[derive(Debug, Clone, PartialEq)]
pub struct Cap {
    pub kind: Kind,
    pub label: String,
    pub row: usize,
    pub x: f32,
    pub w: f32,
    /// Shift is on.
    pub on: bool,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Pressed {
    /// The text or the keys changed.
    Changed,
    /// Send, save or go on.
    Done,
}

#[cfg(test)]
const ROWS: usize = 4;
/// Longer than anyone types with a stylus; the service has its own limits.
const LONGEST: usize = 4000;

// Clone, but never Debug: it may hold a password.
#[derive(Clone)]
pub struct Pad {
    pub field: Field,
    pub text: String,
    pub warning: String,
    /// Waiting for the service: the keys do nothing.
    pub busy: bool,
    /// The password is shown as typed.
    pub reveal: bool,
    page: Page,
    shift: Shift,
}

impl Pad {
    pub fn new(field: Field, text: String) -> Self {
        let mut pad = Pad {
            field,
            text,
            warning: String::new(),
            busy: false,
            reveal: false,
            page: Page::Letters,
            shift: Shift::Off,
        };
        pad.sentence();
        pad
    }

    pub fn secret(&self) -> bool {
        matches!(self.field, Field::Password(_))
    }

    /// The text as the screen shows it.
    pub fn shown(&self) -> String {
        if self.secret() && !self.reveal {
            "•".repeat(self.text.chars().count())
        } else {
            self.text.clone()
        }
    }

    fn done_label(&self) -> &'static str {
        match self.field {
            Field::Message(None) => "Send",
            Field::Message(Some(_)) => "Answer",
            Field::Value => "Save",
            Field::Address(_) | Field::Username => "Next",
            Field::Password(_) => "Sign in",
        }
    }

    pub fn keys(&self) -> Vec<Cap> {
        let upper = self.shift != Shift::Off;
        let (rows, switch) = match self.page {
            Page::Letters => (["qwertyuiop", "asdfghjkl", "zxcvbnm"], Kind::Shift),
            Page::Symbols => (["1234567890", "@#£&_-()/", "!?'\":;*"], Kind::More),
            Page::More => (["[]{}%^+=$€", "\\|~`<>•§°", "!?'\":;*"], Kind::Symbols),
        };
        let mut out = Vec::new();
        let mut cap = |kind: Kind, label: &str, row: usize, x: f32, w: f32| {
            out.push(Cap { kind, label: label.into(), row, x, w, on: kind == Kind::Shift && upper })
        };
        const W: f32 = 0.1;
        for (row, chars) in rows.iter().enumerate() {
            let n = chars.chars().count() as f32;
            let start = (1.0 - n * W) / 2.0;
            for (i, c) in chars.chars().enumerate() {
                let c = if upper { c.to_ascii_uppercase() } else { c };
                cap(Kind::Char(c), &c.to_string(), row, start + i as f32 * W, W);
            }
        }
        let label = match switch {
            Kind::Shift if self.shift == Shift::Lock => "⇪",
            Kind::Shift => "⇧",
            Kind::More => "#+=",
            _ => "123",
        };
        cap(switch, label, 2, 0.0, 0.15);
        cap(Kind::Backspace, "⌫", 2, 0.85, 0.15);
        match self.page {
            Page::Letters => cap(Kind::Symbols, "123", 3, 0.0, 0.15),
            _ => cap(Kind::Letters, "abc", 3, 0.0, 0.15),
        }
        // An address has no spaces, and plenty of slashes.
        if matches!(self.field, Field::Address(_)) {
            cap(Kind::Char('/'), "/", 3, 0.15, W);
            cap(Kind::Char(':'), ":", 3, 0.25, W);
            cap(Kind::Char('-'), "-", 3, 0.35, W);
            cap(Kind::Char('.'), ".", 3, 0.45, 0.25);
        } else {
            cap(Kind::Char(','), ",", 3, 0.15, W);
            cap(Kind::Space, "space", 3, 0.25, 0.35);
            cap(Kind::Char('.'), ".", 3, 0.6, W);
        }
        cap(Kind::Done, self.done_label(), 3, 0.7, 0.3);
        out
    }

    /// The key at this place in `keys()`.
    pub fn press(&mut self, i: usize) -> Pressed {
        match self.keys().get(i).map(|k| k.kind) {
            Some(Kind::Char(c)) => self.type_char(c),
            Some(Kind::Space) => self.type_char(' '),
            Some(Kind::Backspace) => self.backspace(),
            Some(Kind::Shift) => {
                self.shift = match self.shift {
                    Shift::Off => Shift::Once,
                    Shift::Once => Shift::Lock,
                    Shift::Lock => Shift::Off,
                }
            }
            Some(Kind::Letters) => self.page = Page::Letters,
            Some(Kind::Symbols) => self.page = Page::Symbols,
            Some(Kind::More) => self.page = Page::More,
            Some(Kind::Done) => return if self.busy { Pressed::Changed } else { Pressed::Done },
            None => {}
        }
        Pressed::Changed
    }

    /// A character, from a key here or from a real keyboard.
    pub fn type_char(&mut self, c: char) {
        if self.busy || self.text.chars().count() >= LONGEST {
            return;
        }
        self.warning.clear();
        self.text.push(c);
        if self.shift == Shift::Once {
            self.shift = Shift::Off;
        }
        if c == ' ' {
            self.page = Page::Letters; // back from the comma or the number
        }
        self.sentence();
    }

    pub fn backspace(&mut self) {
        if !self.busy {
            self.warning.clear();
            self.text.pop();
            self.sentence();
        }
    }

    /// A message's sentences start with a capital by themselves. Nothing else does.
    fn sentence(&mut self) {
        if !matches!(self.field, Field::Message(_)) || self.shift == Shift::Lock {
            return;
        }
        let starts = self.text.is_empty() || [". ", "? ", "! "].iter().any(|e| self.text.ends_with(e));
        self.shift = if starts { Shift::Once } else { Shift::Off };
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn tap(p: &mut Pad, label: &str) -> Pressed {
        let i = p.keys().iter().position(|k| k.label == label).unwrap_or_else(|| panic!("no key {label}"));
        p.press(i)
    }

    #[test]
    fn a_message_with_its_capitals() {
        let mut p = Pad::new(Field::Message(None), String::new());
        for k in ["H", "i", ".", "space", "Y", "o"] {
            assert_eq!(tap(&mut p, k), Pressed::Changed);
        }
        assert_eq!(p.text, "Hi. Yo");
        tap(&mut p, "⌫");
        assert_eq!(p.text, "Hi. Y");
        assert_eq!(tap(&mut p, "Send"), Pressed::Done);
    }

    #[test]
    fn shift_once_then_lock_then_off() {
        let mut p = Pad::new(Field::Value, String::new());
        tap(&mut p, "a");
        tap(&mut p, "⇧");
        tap(&mut p, "B");
        tap(&mut p, "c");
        tap(&mut p, "⇧");
        tap(&mut p, "⇧");
        tap(&mut p, "D");
        tap(&mut p, "E");
        tap(&mut p, "⇪");
        tap(&mut p, "f");
        assert_eq!(p.text, "aBcDEf");
    }

    #[test]
    fn every_character_of_a_password_can_be_typed() {
        for c in (' '..='~').chain(['£', '€']) {
            let mut p = Pad::new(Field::Password("ada".into()), String::new());
            let steps: [&[&str]; 4] = [&[], &["⇧"], &["123"], &["123", "#+="]];
            let found = steps.iter().any(|path| {
                p = Pad::new(Field::Password("ada".into()), String::new());
                for k in path.iter() {
                    tap(&mut p, k);
                }
                let key = if c == ' ' { "space".to_string() } else { c.to_string() };
                match p.keys().iter().position(|k| k.label == key) {
                    Some(i) => p.press(i) == Pressed::Changed,
                    None => false,
                }
            });
            assert!(found && p.text == c.to_string(), "{c:?} cannot be typed");
        }
    }

    #[test]
    fn a_password_is_hidden_until_shown_and_never_capitalised() {
        let mut p = Pad::new(Field::Password("ada".into()), String::new());
        tap(&mut p, "p");
        tap(&mut p, "w");
        assert_eq!((p.shown().as_str(), p.text.as_str()), ("••", "pw"));
        p.reveal = true;
        assert_eq!(p.shown(), "pw");
    }

    #[test]
    fn the_keys_fit_and_do_not_overlap() {
        for field in [Field::Message(None), Field::Address(None)] {
            let mut p = Pad::new(field, "x".into());
            for page in [Page::Letters, Page::Symbols, Page::More] {
                p.page = page;
                for row in 0..ROWS {
                    let mut keys: Vec<Cap> = p.keys().into_iter().filter(|k| k.row == row).collect();
                    keys.sort_by(|a, b| a.x.total_cmp(&b.x));
                    let mut end = -0.001;
                    for k in &keys {
                        assert!(k.x >= end - 0.001, "{} overlaps", k.label);
                        end = k.x + k.w;
                    }
                    assert!(end <= 1.001 && !keys.is_empty());
                }
            }
        }
    }

    #[test]
    fn nothing_is_typed_while_the_service_is_asked() {
        let mut p = Pad::new(Field::Password("ada".into()), "pw".into());
        p.busy = true;
        assert_eq!(tap(&mut p, "Sign in"), Pressed::Changed);
        tap(&mut p, "⌫");
        assert_eq!(p.text, "pw");
    }
}
