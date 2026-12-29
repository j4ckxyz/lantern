// SPDX-License-Identifier: GPL-3.0-only
//! What a key does, wherever it comes from (a keyboard through evdev on the desk, or the window on
//! a development machine):
//!
//! - Typing writes the message; Enter sends it; Esc clears it, or with nothing typed stops Hermes.
//! - With nothing typed, Space (or Enter) works like the one button: a tap shows the picture just
//!   sent (if there is one), a hold talks, and letting go sends what was said. Esc cancels a
//!   recording. These two keep a tap and a hold whatever the button's gestures are set to do.
//! - On an approval, Left and Right (and Tab) choose, starting on Deny; Space or Enter answers with
//!   the choice shown as it is let go; Esc denies.
//! - Ctrl+O lists the chats (Up and Down move, Enter opens, Esc closes), Ctrl+N starts a new one,
//!   Ctrl+L asks for the longer answer, Ctrl+U clears the message. On a fresh chat, Left (with
//!   nothing typed) goes back to the earlier one.
//! - Ctrl+, opens the menu and its settings: Up and Down move, Enter (or Right) chooses, Esc (or
//!   Left) goes back. While a value is typed there, keys go to it, and Esc stops typing.
//! - A picture shown whole: Left and Right step through the chat's pictures; any other key closes.
//! - The home screen's pages turn by [`Act::PageNext`] and [`Act::PagePrevious`], from
//!   a swipe or a keypad's knob; no key of a keyboard does.
//! - While the screen sleeps a key only wakes it; on the home screen the arrows
//!   move, Enter opens and typing opens Hermes.
//!
//! A key's release goes the way its press went, so a hold can never turn into something else part
//! way. Nothing here logs which keys were pressed.

use std::collections::HashMap;

/// A key, as Slint names it (`slint::platform::Key`), sorted into what matters here.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum Key {
    Char(char),
    Enter,
    Esc,
    Backspace,
    Delete,
    Tab,
    BackTab,
    Left,
    Right,
    Up,
    Down,
    PageUp,
    PageDown,
    Home,
    End,
    /// The one button: F8, or the key the `button` setting names (the evdev reader sends that as F8).
    Button,
    /// A modifier on its own (Shift, Control, Alt): Slint keeps track of them.
    Modifier,
    Other,
}

impl Key {
    /// From a Slint key event's text.
    pub fn from_text(text: &str) -> Key {
        let mut chars = text.chars();
        let (Some(c), None) = (chars.next(), chars.next()) else { return Key::Other };
        match c {
            '\n' | '\r' => Key::Enter,
            '\u{1b}' => Key::Esc,
            '\u{8}' => Key::Backspace,
            '\u{7f}' => Key::Delete,
            '\t' => Key::Tab,
            '\u{19}' => Key::BackTab,
            '\u{F702}' => Key::Left,
            '\u{F703}' => Key::Right,
            '\u{F700}' => Key::Up,
            '\u{F701}' => Key::Down,
            '\u{F72C}' => Key::PageUp,
            '\u{F72D}' => Key::PageDown,
            '\u{F729}' => Key::Home,
            '\u{F72B}' => Key::End,
            '\u{F70B}' => Key::Button, // F8
            '\u{10}' | '\u{11}' | '\u{12}' | '\u{13}' | '\u{14}' | '\u{15}' | '\u{16}' | '\u{17}' | '\u{18}' => {
                Key::Modifier
            }
            c if ('\u{F700}'..='\u{F8FF}').contains(&c) => Key::Other,
            c if c.is_control() => Key::Other,
            c => Key::Char(c),
        }
    }
}

#[derive(Debug, Clone, Copy, Default, PartialEq)]
pub struct Mods {
    pub ctrl: bool,
    pub shift: bool,
    pub alt: bool,
}

/// What is on screen, as far as keys care.
#[derive(Debug, Clone, Copy, Default, PartialEq)]
pub struct Screen {
    pub asleep: bool,
    /// The home screen shows.
    pub locked: bool,
    /// A mini app is open.
    pub app: bool,
    /// A prompt that is not only a question to type an answer to: `Some(id)`.
    pub prompt: Option<u64>,
    /// A prompt that takes typed words.
    pub free_text: bool,
    /// The prompt listens (it did not just appear, and the screen did not just wake).
    pub armed: bool,
    /// The chats list is open, with this many rows (0 while it loads).
    pub chats: Option<usize>,
    /// A voice message is being recorded or written down.
    pub voice: bool,
    pub draft_empty: bool,
    /// The message box takes typing (connected and ready).
    pub can_type: bool,
    pub working: bool,
    /// A fresh chat with an earlier one to go back to.
    pub fresh: bool,
    /// The menu is open.
    pub menu: bool,
    /// A value is being typed in the menu.
    pub editing: bool,
    /// A picture is shown whole.
    pub viewer: bool,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Act {
    /// Let the key through to the message box (typing, moving in what is typed).
    Pass,
    Wake,
    /// Open Hermes from the home screen.
    Unlock,
    /// The home screen, from Hermes.
    Home,
    /// The home screen's next page, or the one before. A swipe does these; like a touch, they never
    /// reach what is under the home screen.
    PageNext,
    PagePrevious,
    /// On (1) or back (-1) through the pages, then from app to app; in an app, through its controls.
    Move(i32),
    /// Open the app in focus, or work the control.
    Open,
    /// Back a step: from the apps to the widgets, from an app to the home screen.
    Leave,
    Stop,
    Clear,
    /// Move the prompt's focus by this much.
    Focus(i32),
    /// Move the prompt's focus to the first (Deny) or the other answer.
    FocusTo(usize),
    /// Answer the prompt that was on screen as the key went down with the choice in focus.
    Answer(u64),
    /// Deny the prompt.
    Deny(u64),
    /// The one button.
    ButtonDown,
    ButtonUp,
    /// Space or Enter with nothing typed: the button's gestures, as Space and Enter keep them.
    SpaceDown,
    SpaceUp,
    Chats,
    ChatsMove(i32),
    ChatsPick,
    ChatsClose,
    NewChat,
    Longer,
    Earlier,
    /// Scroll the conversation by this many pages (negative: back).
    Scroll(i32),
    CancelVoice,
    /// Open the menu.
    Menu,
    MenuClose,
    MenuMove(i32),
    /// Choose what is in focus in the menu.
    MenuPick,
    /// Back: from a setting's page (or typing) to the list, from the list to the chat.
    MenuBack,
    ViewerClose,
    /// The next (1) or earlier (-1) picture.
    ViewerStep(i32),
}

/// What a press began as, so that its repeats and its release go the same way.
#[derive(Debug, Clone, Copy, PartialEq)]
enum Began {
    Pass,
    Swallow,
    Button,
    /// Space or Enter with nothing typed, working like the button.
    Space,
    /// Space or Enter on a prompt: answers as it is let go, if the same prompt is still there.
    Select(u64),
    /// A key that acts again as it repeats (scrolling, moving in a list).
    Repeat(Act),
}

#[derive(Debug, Default)]
pub struct Keys {
    held: HashMap<Key, Began>,
}

impl Keys {
    /// A key went down (`repeat`: the keyboard repeating a held key). The actions, and whether the
    /// key was taken (`false`: it goes on to the message box).
    pub fn press(&mut self, key: Key, mods: Mods, repeat: bool, s: &Screen) -> (Vec<Act>, bool) {
        if key == Key::Modifier {
            return (Vec::new(), false);
        }
        if repeat {
            return match self.held.get(&key) {
                Some(Began::Pass) => (vec![Act::Pass], false),
                Some(Began::Repeat(act)) => (vec![*act], true),
                Some(_) => (Vec::new(), true),
                // A key held since before this program saw it: treat it as a new press.
                None => self.press(key, mods, false, s),
            };
        }
        let (began, acts) = decide(key, mods, s);
        self.held.insert(key, began);
        let taken = began != Began::Pass;
        let acts = if taken { acts } else { vec![Act::Pass] };
        (acts, taken)
    }

    /// A key came up.
    pub fn release(&mut self, key: Key, s: &Screen) -> (Vec<Act>, bool) {
        match self.held.remove(&key) {
            Some(Began::Pass) => (vec![Act::Pass], false),
            Some(Began::Button) => (vec![Act::ButtonUp], true),
            Some(Began::Space) => (vec![Act::SpaceUp], true),
            Some(Began::Select(id)) => {
                if s.prompt == Some(id) && s.armed && !s.asleep {
                    (vec![Act::Answer(id)], true)
                } else {
                    (Vec::new(), true)
                }
            }
            Some(_) => (Vec::new(), true),
            None if key == Key::Modifier => (Vec::new(), false),
            None => (Vec::new(), true),
        }
    }
}

fn decide(key: Key, mods: Mods, s: &Screen) -> (Began, Vec<Act>) {
    use Began::*;
    // The one button decides for itself whether a press only wakes the screen.
    if key == Key::Button {
        return (Button, vec![Act::ButtonDown]);
    }
    if s.asleep {
        return (Swallow, vec![Act::Wake]);
    }
    if s.locked || s.app {
        return match key {
            Key::Left | Key::Up | Key::BackTab => (Repeat(Act::Move(-1)), vec![Act::Move(-1)]),
            Key::Right | Key::Down | Key::Tab => (Repeat(Act::Move(1)), vec![Act::Move(1)]),
            Key::PageUp if s.locked => (Swallow, vec![Act::PagePrevious]),
            Key::PageDown if s.locked => (Swallow, vec![Act::PageNext]),
            Key::Enter => (Swallow, vec![Act::Open]),
            Key::Char(' ') if s.app => (Swallow, vec![Act::Open]),
            Key::Esc | Key::Backspace => (Swallow, vec![Act::Leave]),
            _ if s.app => (Swallow, Vec::new()),
            _ => (Swallow, vec![Act::Unlock]),
        };
    }
    if s.voice {
        return match key {
            Key::Esc | Key::Backspace => (Swallow, vec![Act::CancelVoice]),
            _ => (Swallow, Vec::new()),
        };
    }
    if s.viewer {
        return match key {
            Key::Left | Key::Up | Key::PageUp => (Swallow, vec![Act::ViewerStep(-1)]),
            Key::Right | Key::Down | Key::PageDown => (Swallow, vec![Act::ViewerStep(1)]),
            _ => (Swallow, vec![Act::ViewerClose]),
        };
    }
    if s.editing {
        // Typing a setting's value: the text field has the keys (Enter there saves).
        return match key {
            Key::Esc => (Swallow, vec![Act::MenuBack]),
            _ => (Pass, Vec::new()),
        };
    }
    if mods.ctrl {
        let Key::Char(c) = key else { return (Swallow, Vec::new()) };
        let menu: Vec<Act> = if s.menu { vec![Act::MenuClose] } else { Vec::new() };
        return match c.to_ascii_lowercase() {
            ',' if s.prompt.is_none() => (Swallow, vec![if s.menu { Act::MenuClose } else { Act::Menu }]),
            'u' if !s.menu => (Swallow, if s.draft_empty { Vec::new() } else { vec![Act::Clear] }),
            _ if s.prompt.is_some() => (Swallow, Vec::new()),
            'o' => (Swallow, [menu, vec![if s.chats.is_some() { Act::ChatsClose } else { Act::Chats }]].concat()),
            'n' => {
                let mut acts = menu;
                if s.chats.is_some() {
                    acts.push(Act::ChatsClose);
                }
                acts.push(Act::NewChat);
                (Swallow, acts)
            }
            'l' if s.chats.is_none() && !s.menu => (Swallow, vec![Act::Longer]),
            _ if s.menu => (Swallow, Vec::new()),
            // Copy, paste and the rest are the message box's.
            _ => (Pass, Vec::new()),
        };
    }
    if s.menu {
        return match key {
            Key::Up | Key::BackTab => (Repeat(Act::MenuMove(-1)), vec![Act::MenuMove(-1)]),
            Key::Down | Key::Tab => (Repeat(Act::MenuMove(1)), vec![Act::MenuMove(1)]),
            Key::PageUp => (Repeat(Act::MenuMove(-6)), vec![Act::MenuMove(-6)]),
            Key::PageDown => (Repeat(Act::MenuMove(6)), vec![Act::MenuMove(6)]),
            Key::Home => (Swallow, vec![Act::MenuMove(-10_000)]),
            Key::End => (Swallow, vec![Act::MenuMove(10_000)]),
            Key::Enter | Key::Right | Key::Char(' ') => (Swallow, vec![Act::MenuPick]),
            Key::Esc | Key::Left | Key::Backspace => (Swallow, vec![Act::MenuBack]),
            _ => (Swallow, Vec::new()),
        };
    }
    if s.chats.is_some() {
        return match key {
            Key::Up | Key::BackTab => (Repeat(Act::ChatsMove(-1)), vec![Act::ChatsMove(-1)]),
            Key::Down | Key::Tab => (Repeat(Act::ChatsMove(1)), vec![Act::ChatsMove(1)]),
            Key::PageUp => (Repeat(Act::ChatsMove(-5)), vec![Act::ChatsMove(-5)]),
            Key::PageDown => (Repeat(Act::ChatsMove(5)), vec![Act::ChatsMove(5)]),
            Key::Enter | Key::Char(' ') if s.chats != Some(0) => (Swallow, vec![Act::ChatsPick]),
            Key::Esc | Key::Left | Key::Backspace => (Swallow, vec![Act::ChatsClose]),
            _ => (Swallow, Vec::new()),
        };
    }
    if let Some(id) = s.prompt {
        return match key {
            Key::Left => (Swallow, vec![Act::FocusTo(0)]),
            Key::Right => (Swallow, vec![Act::FocusTo(1)]),
            Key::Up | Key::BackTab => (Swallow, vec![Act::Focus(-1)]),
            Key::Down => (Swallow, vec![Act::Focus(1)]),
            Key::Tab if mods.shift => (Swallow, vec![Act::Focus(-1)]),
            Key::Tab => (Swallow, vec![Act::Focus(1)]),
            // Answered as it is let go, and only if it went down on this card once it listened.
            Key::Enter | Key::Char(' ') if s.armed => (Select(id), Vec::new()),
            Key::Esc if s.armed => (Swallow, vec![Act::Deny(id)]),
            _ => (Swallow, Vec::new()),
        };
    }
    let typing = s.can_type && !s.draft_empty;
    match key {
        // With nothing typed, Space and Enter are the button: a tap for the picture, hold to talk.
        Key::Char(' ') | Key::Enter if !typing => (Space, vec![Act::SpaceDown]),
        Key::Esc if !s.draft_empty => (Swallow, vec![Act::Clear]),
        Key::Esc if s.working && !s.free_text => (Swallow, vec![Act::Stop]),
        Key::Esc if !s.free_text => (Swallow, vec![Act::Home]),
        Key::Esc => (Swallow, Vec::new()),
        Key::Left if s.draft_empty && s.fresh => (Swallow, vec![Act::Earlier]),
        Key::Up => (Repeat(Act::Scroll(-1)), vec![Act::Scroll(-1)]),
        Key::Down => (Repeat(Act::Scroll(1)), vec![Act::Scroll(1)]),
        Key::PageUp => (Repeat(Act::Scroll(-1)), vec![Act::Scroll(-1)]),
        Key::PageDown => (Repeat(Act::Scroll(1)), vec![Act::Scroll(1)]),
        Key::Tab | Key::BackTab => (Swallow, Vec::new()),
        _ if !s.can_type => (Swallow, Vec::new()),
        _ => (Pass, Vec::new()),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn chat() -> Screen {
        Screen { armed: true, draft_empty: true, can_type: true, ..Default::default() }
    }

    fn approval(id: u64) -> Screen {
        Screen { prompt: Some(id), ..chat() }
    }

    const NONE: Mods = Mods { ctrl: false, shift: false, alt: false };
    const CTRL: Mods = Mods { ctrl: true, shift: false, alt: false };

    #[test]
    fn keys_from_slint_text() {
        assert_eq!(Key::from_text("a"), Key::Char('a'));
        assert_eq!(Key::from_text("£"), Key::Char('£'));
        assert_eq!(Key::from_text("\n"), Key::Enter);
        assert_eq!(Key::from_text("\u{1b}"), Key::Esc);
        assert_eq!(Key::from_text("\u{F70B}"), Key::Button);
        assert_eq!(Key::from_text("\u{F702}"), Key::Left);
        assert_eq!(Key::from_text("\u{10}"), Key::Modifier);
        assert_eq!(Key::from_text("\u{F704}"), Key::Other); // F1
        assert_eq!(Key::from_text("ab"), Key::Other);
    }

    #[test]
    fn typing_goes_to_the_message_box_and_space_with_nothing_typed_talks() {
        let mut k = Keys::default();
        let s = chat();
        assert_eq!(k.press(Key::Char('h'), NONE, false, &s), (vec![Act::Pass], false));
        assert_eq!(k.release(Key::Char('h'), &s), (vec![Act::Pass], false));
        // Space with nothing typed is the button, its repeats are swallowed, and its release ends it.
        assert_eq!(k.press(Key::Char(' '), NONE, false, &s), (vec![Act::SpaceDown], true));
        assert_eq!(k.press(Key::Char(' '), NONE, true, &s), (vec![], true));
        // Even if something changed under it, the release goes the way the press went.
        let typed = Screen { draft_empty: false, ..s };
        assert_eq!(k.release(Key::Char(' '), &typed), (vec![Act::SpaceUp], true));
        // With something typed, Space and Enter type and send.
        assert_eq!(k.press(Key::Char(' '), NONE, false, &typed), (vec![Act::Pass], false));
        assert_eq!(k.press(Key::Enter, NONE, false, &typed), (vec![Act::Pass], false));
        // Backspace repeats as it is held.
        assert_eq!(k.press(Key::Backspace, NONE, false, &typed), (vec![Act::Pass], false));
        assert_eq!(k.press(Key::Backspace, NONE, true, &typed), (vec![Act::Pass], false));
    }

    #[test]
    fn esc_clears_then_stops_then_goes_home() {
        let mut k = Keys::default();
        let typed = Screen { draft_empty: false, working: true, ..chat() };
        assert_eq!(k.press(Key::Esc, NONE, false, &typed).0, vec![Act::Clear]);
        let working = Screen { working: true, ..chat() };
        assert_eq!(k.press(Key::Esc, NONE, false, &working).0, vec![Act::Stop]);
        assert_eq!(k.press(Key::Esc, NONE, false, &chat()), (vec![Act::Home], true));
    }

    #[test]
    fn approvals_start_on_deny_and_answer_as_the_key_is_let_go() {
        let mut k = Keys::default();
        let s = approval(7);
        assert_eq!(k.press(Key::Right, NONE, false, &s).0, vec![Act::FocusTo(1)]);
        assert_eq!(k.press(Key::Left, NONE, false, &s).0, vec![Act::FocusTo(0)]);
        assert_eq!(k.press(Key::Tab, NONE, false, &s).0, vec![Act::Focus(1)]);
        // Space and Enter answer on release, not on press.
        assert_eq!(k.press(Key::Char(' '), NONE, false, &s), (vec![], true));
        assert_eq!(k.release(Key::Char(' '), &s), (vec![Act::Answer(7)], true));
        assert_eq!(k.press(Key::Enter, NONE, false, &s), (vec![], true));
        assert_eq!(k.release(Key::Enter, &s), (vec![Act::Answer(7)], true));
        // Letters never answer.
        assert_eq!(k.press(Key::Char('y'), NONE, false, &s), (vec![], true));
        assert_eq!(k.press(Key::Esc, NONE, false, &s).0, vec![Act::Deny(7)]);
    }

    #[test]
    fn a_key_held_as_a_new_card_appears_never_answers_it() {
        let mut k = Keys::default();
        // Enter held to send a message; the approval appears under it.
        let typed = Screen { draft_empty: false, ..chat() };
        assert_eq!(k.press(Key::Enter, NONE, false, &typed), (vec![Act::Pass], false));
        let card = approval(9);
        assert_eq!(k.press(Key::Enter, NONE, true, &card), (vec![Act::Pass], false));
        assert_eq!(k.release(Key::Enter, &card), (vec![Act::Pass], false));
        // Pressed on one card, let go on another: nothing.
        assert_eq!(k.press(Key::Char(' '), NONE, false, &approval(1)), (vec![], true));
        assert_eq!(k.release(Key::Char(' '), &approval(2)), (vec![], true));
        // Pressed before the card listens: nothing on release either.
        let deaf = Screen { armed: false, ..approval(3) };
        assert_eq!(k.press(Key::Char(' '), NONE, false, &deaf), (vec![], true));
        assert_eq!(k.release(Key::Char(' '), &approval(3)), (vec![], true));
        assert_eq!(k.press(Key::Esc, NONE, false, &deaf), (vec![], true));
    }

    #[test]
    fn asleep_a_key_only_wakes_and_at_home_keys_move_and_open() {
        let mut k = Keys::default();
        let asleep = Screen { asleep: true, ..approval(4) };
        assert_eq!(k.press(Key::Enter, NONE, false, &asleep).0, vec![Act::Wake]);
        // Its release (the screen awake by now) does nothing.
        assert_eq!(k.release(Key::Enter, &approval(4)), (vec![], true));
        let locked = Screen { locked: true, ..chat() };
        assert_eq!(k.press(Key::Char('a'), NONE, false, &locked).0, vec![Act::Unlock]);
        for (key, act) in
            [(Key::Right, Act::Move(1)), (Key::Up, Act::Move(-1)), (Key::Enter, Act::Open), (Key::Esc, Act::Leave)]
        {
            assert_eq!(k.press(key, NONE, false, &locked).0, vec![act]);
            k.release(key, &locked);
        }
        // In an app nothing typed reaches Hermes.
        let app = Screen { app: true, ..chat() };
        assert_eq!(k.press(Key::Char('b'), NONE, false, &app), (vec![], true));
        assert_eq!(k.release(Key::Char('a'), &chat()), (vec![], true));
        // The button always reaches the button's own rules, which know about waking.
        assert_eq!(k.press(Key::Button, NONE, false, &asleep).0, vec![Act::ButtonDown]);
        assert_eq!(k.release(Key::Button, &chat()).0, vec![Act::ButtonUp]);
    }

    #[test]
    fn chats_new_and_longer() {
        let mut k = Keys::default();
        let s = chat();
        assert_eq!(k.press(Key::Char('o'), CTRL, false, &s).0, vec![Act::Chats]);
        let open = Screen { chats: Some(3), ..s };
        assert_eq!(k.press(Key::Down, NONE, false, &open).0, vec![Act::ChatsMove(1)]);
        assert_eq!(k.press(Key::Down, NONE, true, &open).0, vec![Act::ChatsMove(1)]);
        assert_eq!(k.press(Key::Enter, NONE, false, &open).0, vec![Act::ChatsPick]);
        assert_eq!(k.press(Key::Esc, NONE, false, &open).0, vec![Act::ChatsClose]);
        let loading = Screen { chats: Some(0), ..s };
        assert_eq!(k.press(Key::Enter, NONE, false, &loading).0, vec![]);
        assert_eq!(k.press(Key::Char('n'), CTRL, false, &open).0, vec![Act::ChatsClose, Act::NewChat]);
        assert_eq!(k.press(Key::Char('n'), CTRL, false, &s).0, vec![Act::NewChat]);
        assert_eq!(k.press(Key::Char('l'), CTRL, false, &s).0, vec![Act::Longer]);
        // Not over an approval.
        assert_eq!(k.press(Key::Char('n'), CTRL, false, &approval(1)).0, vec![]);
        // Ctrl+U clears what is typed; Ctrl+C and the like are the message box's.
        let typed = Screen { draft_empty: false, ..s };
        assert_eq!(k.press(Key::Char('u'), CTRL, false, &typed).0, vec![Act::Clear]);
        assert_eq!(k.press(Key::Char('c'), CTRL, false, &typed), (vec![Act::Pass], false));
    }

    #[test]
    fn left_on_a_fresh_chat_goes_back_unless_typing() {
        let mut k = Keys::default();
        let fresh = Screen { fresh: true, ..chat() };
        assert_eq!(k.press(Key::Left, NONE, false, &fresh).0, vec![Act::Earlier]);
        let typed = Screen { draft_empty: false, ..fresh };
        assert_eq!(k.press(Key::Left, NONE, false, &typed), (vec![Act::Pass], false));
        assert_eq!(k.press(Key::Left, NONE, false, &chat()), (vec![Act::Pass], false));
    }

    #[test]
    fn while_recording_only_esc_counts() {
        let mut k = Keys::default();
        let rec = Screen { voice: true, ..chat() };
        assert_eq!(k.press(Key::Char('a'), NONE, false, &rec), (vec![], true));
        assert_eq!(k.press(Key::Esc, NONE, false, &rec).0, vec![Act::CancelVoice]);
    }

    #[test]
    fn the_menu_opens_moves_chooses_and_goes_back() {
        let mut k = Keys::default();
        assert_eq!(k.press(Key::Char(','), CTRL, false, &chat()).0, vec![Act::Menu]);
        let menu = Screen { menu: true, ..chat() };
        assert_eq!(k.press(Key::Down, NONE, false, &menu).0, vec![Act::MenuMove(1)]);
        assert_eq!(k.press(Key::Down, NONE, true, &menu).0, vec![Act::MenuMove(1)], "held, it keeps moving");
        k.release(Key::Down, &menu);
        assert_eq!(k.press(Key::Enter, NONE, false, &menu).0, vec![Act::MenuPick]);
        k.release(Key::Enter, &menu);
        // Space chooses here: it is not the button, so it never starts a recording.
        assert_eq!(k.press(Key::Char(' '), NONE, false, &menu).0, vec![Act::MenuPick]);
        assert_eq!(k.press(Key::Esc, NONE, false, &menu).0, vec![Act::MenuBack]);
        assert_eq!(k.press(Key::Char('a'), NONE, false, &menu), (vec![], true), "nothing types into the chat");
        assert_eq!(k.press(Key::Char(','), CTRL, false, &menu).0, vec![Act::MenuClose]);
        assert_eq!(k.press(Key::Char('n'), CTRL, false, &menu).0, vec![Act::MenuClose, Act::NewChat]);
        // Not over a question: it needs answering first.
        assert_eq!(k.press(Key::Char(','), CTRL, false, &approval(4)).0, vec![]);
        // Typing a value: the keys are the text field's, and Esc stops typing.
        let editing = Screen { editing: true, ..menu };
        assert_eq!(k.press(Key::Char('x'), NONE, false, &editing), (vec![Act::Pass], false));
        assert_eq!(k.press(Key::Enter, NONE, false, &editing), (vec![Act::Pass], false));
        assert_eq!(k.press(Key::Esc, NONE, false, &editing).0, vec![Act::MenuBack]);
    }

    #[test]
    fn a_picture_shown_whole_steps_or_closes() {
        let mut k = Keys::default();
        let viewer = Screen { viewer: true, ..chat() };
        assert_eq!(k.press(Key::Left, NONE, false, &viewer).0, vec![Act::ViewerStep(-1)]);
        assert_eq!(k.press(Key::Right, NONE, false, &viewer).0, vec![Act::ViewerStep(1)]);
        for key in [Key::Esc, Key::Enter, Key::Char(' '), Key::Char('q')] {
            assert_eq!(k.press(key, NONE, false, &viewer).0, vec![Act::ViewerClose], "{key:?}");
        }
    }

    #[test]
    fn nothing_types_while_the_box_is_off() {
        let mut k = Keys::default();
        let off = Screen { can_type: false, ..chat() };
        assert_eq!(k.press(Key::Char('a'), NONE, false, &off), (vec![], true));
    }
}
