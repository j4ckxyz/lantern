// SPDX-License-Identifier: GPL-3.0-only
//! The one button: a GPIO key, a one-key pad, or any key the `button` setting names (F8 on a
//! development machine); and Space or Enter with nothing typed, which work the same way.
//!
//! It has three gestures, a press, two presses and a hold, and each does what its setting says
//! (`button_press`, `button_double`, `button_hold`): one of these actions, which mean the
//! following wherever the screen is:
//!
//! | | chat | home, an app | list, menu, picture | question | approval |
//! |---|---|---|---|---|---|
//! | ok | the menu | opens, works | choose | answer | answer; Allow once waits for a hold |
//! | next | the menu | on | next row | next choice | next choice |
//! | back | stop the reply, or the earlier chat | back | back | nothing | Deny |
//! | menu | the menu | the settings | next row | next choice | next choice |
//! | talk (hold only) | push to talk | push to talk | choose | the answering hold | the answering hold |
//!
//! Allow once is never one gesture. An approval starts on Deny; something must move the focus
//! across first. Then either the hold, when it is `ok` or `talk`, answers once it has lasted a
//! whole second (the ring fills as it goes), or `ok` on a press or two presses makes Allow once ask
//! for that whole hold ("Hold to allow"), and anything else lets it go. So an accidental press can
//! never allow, a stray hold on a fresh card can only deny, and a press that began before the card
//! appeared answers nothing.

/// How long a press must last to count as a hold.
pub const HOLD_S: f64 = 0.4;
/// How long a hold must last to answer a prompt.
pub const ANSWER_S: f64 = 1.0;
/// How soon a second press must follow the first, as it is let go, to make two presses.
pub const DOUBLE_S: f64 = 0.3;
/// How long Allow once waits for the hold that confirms it.
pub const CONFIRM_S: f64 = 5.0;
/// The fill appears only after this long, so a tap never flickers it.
const FILL_FROM_S: f64 = 0.15;

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Context {
    Chat,
    /// The home screen, or a mini app.
    Lock,
    /// The menu, the chats, or a picture shown whole.
    Sheet,
    /// A prompt with this many answers, identified so a press that began elsewhere cannot answer it.
    Prompt {
        id: u64,
        answers: usize,
        /// An approval: Deny first, and Allow once only with a whole hold.
        approval: bool,
    },
}

/// What a gesture is set to do (the `button_*` settings).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Does {
    Ok,
    Next,
    Back,
    Menu,
    /// Push to talk: the hold only.
    Talk,
    Nothing,
}

impl Does {
    pub fn parse(s: &str) -> Option<Does> {
        Some(match s {
            "ok" => Does::Ok,
            "next" => Does::Next,
            "back" => Does::Back,
            "menu" => Does::Menu,
            "talk" => Does::Talk,
            "none" => Does::Nothing,
            _ => return None,
        })
    }
}

/// The three gestures.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Gesture {
    Press,
    Double,
    Hold,
}

/// What each gesture does.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Gestures {
    pub press: Does,
    pub double: Does,
    pub hold: Does,
}

impl Default for Gestures {
    fn default() -> Self {
        Gestures::BUTTON
    }
}

impl Gestures {
    /// The button as it comes: a press moves on, a hold talks (and chooses in a list).
    pub const BUTTON: Gestures = Gestures { press: Does::Next, double: Does::Nothing, hold: Does::Talk };
    /// Space and Enter with nothing typed: a tap is OK (the picture just sent), a hold talks.
    pub const KEYS: Gestures = Gestures { press: Does::Ok, double: Does::Nothing, hold: Does::Talk };

    /// A pad's key, or its knob pressed, by what it does (`keypad_left` and the others). However long
    /// it is held it does the one thing, but OK, whose hold is the answering hold and push to talk,
    /// and Talk, which does nothing until it is held.
    pub fn for_control(does: Does) -> Gestures {
        match does {
            Does::Ok => Gestures::KEYS,
            Does::Talk => Gestures { press: Does::Nothing, double: Does::Nothing, hold: Does::Talk },
            d => Gestures { press: d, double: Does::Nothing, hold: d },
        }
    }

    /// From the settings. A value that is not one of the actions is its default, and gestures
    /// that would leave the button stuck are the defaults (the service refuses both, so this is
    /// only for a file edited by hand while the screen runs).
    pub fn from_settings(press: &str, double: &str, hold: &str) -> Gestures {
        let d = Gestures::BUTTON;
        let pick = |s: &str, fallback: Does, talk: bool| match Does::parse(s) {
            Some(Does::Talk) if !talk => fallback,
            Some(v) => v,
            None => fallback,
        };
        let g = Gestures {
            press: pick(press, d.press, false),
            double: pick(double, d.double, false),
            hold: pick(hold, d.hold, true),
        };
        if g.stuck() {
            d
        } else {
            g
        }
    }

    /// Whether the button could not get about: nothing moves through a list, or nothing chooses.
    /// The same rule as `config.gestures_problem`.
    pub fn stuck(&self) -> bool {
        let all = [self.press, self.double, self.hold];
        let moves = all.iter().any(|d| matches!(d, Does::Next | Does::Menu));
        let chooses = all.contains(&Does::Ok) || self.hold == Does::Talk;
        !(moves && chooses)
    }

    pub fn of(&self, g: Gesture) -> Does {
        match g {
            Gesture::Press => self.press,
            Gesture::Double => self.double,
            Gesture::Hold => self.hold,
        }
    }

    /// The first gesture (a press, then two, then a hold) that does one of `these`.
    pub fn first(&self, these: &[Does]) -> Option<Gesture> {
        [Gesture::Press, Gesture::Double, Gesture::Hold].into_iter().find(|g| these.contains(&self.of(*g)))
    }

    /// For a list: "Tap: next. Hold: choose", and back when something goes back. `choose` names
    /// what choosing does there ("choose", "open").
    pub fn list_hint(&self, choose: &str) -> String {
        let word = |g: Gesture| match g {
            Gesture::Press => "Tap",
            Gesture::Double => "Twice",
            Gesture::Hold => "Hold",
        };
        let chooser = self.first(&[Does::Ok]).or((self.hold == Does::Talk).then_some(Gesture::Hold));
        let mut parts = Vec::new();
        if let Some(g) = self.first(&[Does::Next, Does::Menu]) {
            parts.push(format!("{}: next", word(g)));
        }
        if let Some(g) = chooser {
            parts.push(format!("{}: {choose}", word(g)));
        }
        if let Some(g) = self.first(&[Does::Back]) {
            parts.push(format!("{}: back", word(g)));
        }
        parts.join(". ")
    }

    /// What the empty chat says when the button is all there is. `talk`: voice messages work.
    /// `fresh`: a new chat, with an earlier one to go back to.
    pub fn chat_hint(&self, talk: bool, fresh: bool) -> String {
        let talk = talk && self.hold == Does::Talk;
        let (g, what) = match (fresh, self.first(&[Does::Back])) {
            (true, Some(g)) => (Some(g), "for the earlier chat"),
            _ => (self.first(&[Does::Ok, Does::Next, Does::Menu]), "for the menu"),
        };
        match (talk, g) {
            (true, Some(g)) => {
                let it = match g {
                    Gesture::Press => "tap it",
                    Gesture::Double => "press it twice",
                    Gesture::Hold => "hold it",
                };
                format!("Hold the button to talk, or {it} {what}.")
            }
            (true, None) => "Hold the button to talk.".into(),
            (false, Some(g)) => {
                let it = match g {
                    Gesture::Press => "Tap the button",
                    Gesture::Double => "Press the button twice",
                    Gesture::Hold => "Hold the button",
                };
                format!("{it} {what}.")
            }
            (false, None) => String::new(),
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Action {
    /// OK in the chat: the menu (with the button), or the picture just sent (with Space or Enter).
    Ok,
    /// Open the menu.
    Menu,
    /// Back in the chat: stop the reply, or go back to the earlier chat.
    Back,
    TalkStart,
    TalkEnd,
    /// Move the prompt's focus to this answer.
    Focus(usize),
    /// How far the hold to answer has got, 0 to 1 (0 again when let go early).
    Fill(f64),
    /// Answer the prompt with the answer in focus.
    Answer(usize),
    /// Deny the approval.
    Deny,
    /// Allow once now waits for a whole hold (true), or no longer (false).
    Confirm(bool),
    /// In a list: the next row.
    Next,
    /// In a list: choose the row in focus.
    Pick,
    /// In a list: back a step.
    Up,
}

#[derive(Debug, Default)]
pub struct Button {
    down_at: Option<f64>,
    began_in: Option<Context>,
    /// What the gestures of the press under way do (the button's, or Space and Enter's).
    gestures: Gestures,
    /// The press under way came from Space or Enter.
    keys: bool,
    talking: bool,
    /// The press has done its job (answered, chose, or was the waking press); ignore it until let go.
    spent: bool,
    /// A press let go, waiting to see whether a second follows: when, where, and from the keys.
    single: Option<(f64, Context, bool)>,
    /// Since when Allow once has waited for the whole hold that confirms it.
    confirming: Option<f64>,
    focus: usize,
    prompt_id: Option<u64>,
}

impl Button {
    /// A new prompt starts on its first answer: Deny for an approval.
    fn sync(&mut self, ctx: Context) {
        if let Context::Prompt { id, .. } = ctx {
            if self.prompt_id != Some(id) {
                self.prompt_id = Some(id);
                self.focus = 0;
                self.confirming = None;
            }
        } else {
            self.prompt_id = None;
            self.focus = 0;
            self.confirming = None;
        }
    }

    pub fn focus(&self) -> usize {
        self.focus
    }

    /// Allow once is waiting for the whole hold that confirms it.
    pub fn confirming(&self) -> bool {
        self.confirming.is_some()
    }

    /// The last press came from Space or Enter.
    pub fn keys(&self) -> bool {
        self.keys
    }

    /// Something is under way that needs `tick`: a press, a press waiting for a second, or Allow
    /// once waiting for its hold.
    pub fn busy(&self) -> bool {
        self.down_at.is_some() || self.single.is_some() || self.confirming.is_some()
    }

    /// Whether a press now would be the second of two (so it starts no recording).
    pub fn second(&self, now: f64, ctx: Context, keys: bool) -> bool {
        matches!(self.single, Some((at, c, k)) if c == ctx && k == keys && now - at <= DOUBLE_S)
    }

    /// The keyboard or touch moved the focus (or a card came back from sleep): Allow once waits no more.
    pub fn set_focus(&mut self, ctx: Context, focus: usize) {
        self.sync(ctx);
        self.focus = focus;
        self.confirming = None;
    }

    /// The button went down. `waking` is true when this press woke the screen: it does nothing else.
    pub fn press(&mut self, now: f64, ctx: Context, waking: bool, gestures: Gestures, keys: bool) -> Vec<Action> {
        self.sync(ctx);
        let mut out = Vec::new();
        if let Some((at, began, from_keys)) = self.single.take() {
            if !waking && began == ctx && from_keys == keys {
                if now - at <= DOUBLE_S {
                    // Two presses: they act as the second goes down, and the rest of it is spent.
                    self.down_at = Some(now);
                    self.began_in = Some(ctx);
                    self.talking = false;
                    self.spent = true;
                    return self.gesture(Gesture::Double, ctx, now);
                }
                out = self.gesture(Gesture::Press, ctx, now); // the first stands on its own
            }
        }
        self.down_at = Some(now);
        self.began_in = Some(ctx);
        self.gestures = gestures;
        self.keys = keys;
        self.talking = false;
        self.spent = waking;
        out
    }

    /// Called every frame while busy, and when the context changes.
    pub fn tick(&mut self, now: f64, ctx: Context) -> Vec<Action> {
        self.sync(ctx);
        let mut out = Vec::new();
        if let Some(since) = self.confirming {
            if self.down_at.is_none() && now - since >= CONFIRM_S {
                self.confirming = None;
                out.push(Action::Confirm(false));
            }
        }
        if let Some((at, began, _)) = self.single {
            if began != ctx {
                self.single = None; // the screen changed: the press is forgotten
            } else if now - at > DOUBLE_S {
                self.single = None;
                out.extend(self.gesture(Gesture::Press, ctx, now));
            }
        }
        let Some(down) = self.down_at else { return out };
        if self.spent || self.began_in != Some(ctx) {
            return out;
        }
        let held = now - down;
        if self.rings(ctx) {
            if held >= ANSWER_S {
                self.spent = true;
                self.confirming = None;
                out.extend([Action::Fill(0.0), Action::Answer(self.focus)]);
            } else if held >= FILL_FROM_S {
                out.push(Action::Fill((held - FILL_FROM_S) / (ANSWER_S - FILL_FROM_S)));
            }
            return out;
        }
        if held >= HOLD_S {
            if self.gestures.hold == Does::Talk && matches!(ctx, Context::Chat | Context::Lock) {
                if !self.talking {
                    self.talking = true;
                    out.push(Action::TalkStart);
                }
            } else {
                self.spent = true; // one action a hold, however long
                out.extend(self.gesture(Gesture::Hold, ctx, now));
            }
        }
        out
    }

    /// The press is over as far as it goes (Esc cancelled the recording it started): letting go
    /// does nothing.
    pub fn cancel(&mut self) {
        self.single = None;
        if self.down_at.is_some() {
            self.spent = true;
            self.talking = false;
        }
    }

    pub fn release(&mut self, now: f64, ctx: Context) -> Vec<Action> {
        self.sync(ctx);
        let Some(down) = self.down_at.take() else { return Vec::new() };
        let began = self.began_in.take();
        if self.talking {
            self.talking = false;
            return vec![Action::TalkEnd];
        }
        if self.spent {
            self.spent = false;
            return Vec::new();
        }
        if began != Some(ctx) {
            return Vec::new(); // the screen changed under the press: it answers nothing
        }
        let rings = self.rings(ctx);
        if self.confirming.take().is_some() {
            // Let go before the hold confirmed: Allow once waits no more, and nothing is answered.
            return vec![Action::Fill(0.0), Action::Confirm(false)];
        }
        let mut out = if rings { vec![Action::Fill(0.0)] } else { Vec::new() };
        let held = now - down;
        if held >= HOLD_S {
            // A hold that rang and was let go early answers nothing; another acts here if no frame
            // came while it was held.
            if !rings && !(self.gestures.hold == Does::Talk && matches!(ctx, Context::Chat | Context::Lock)) {
                out.extend(self.gesture(Gesture::Hold, ctx, now));
            }
            return out;
        }
        if self.gestures.double != Does::Nothing {
            self.single = Some((now, ctx, self.keys)); // a second press may follow
            return out;
        }
        out.extend(self.gesture(Gesture::Press, ctx, now));
        out
    }

    /// This press is the hold that answers a prompt, with the ring filling as it goes.
    fn rings(&self, ctx: Context) -> bool {
        matches!(ctx, Context::Prompt { answers, .. } if answers > 0)
            && (self.confirming.is_some() || matches!(self.gestures.hold, Does::Ok | Does::Talk))
    }

    /// What a gesture does here.
    fn gesture(&mut self, g: Gesture, ctx: Context, now: f64) -> Vec<Action> {
        let does = self.gestures.of(g);
        match ctx {
            Context::Chat => match does {
                Does::Ok => vec![Action::Ok],
                Does::Next | Does::Menu => vec![Action::Menu],
                Does::Back => vec![Action::Back],
                Does::Talk | Does::Nothing => Vec::new(),
            },
            Context::Lock => match does {
                Does::Ok => vec![Action::Pick],
                Does::Next => vec![Action::Next],
                Does::Back => vec![Action::Up],
                Does::Menu => vec![Action::Menu],
                Does::Talk | Does::Nothing => Vec::new(),
            },
            Context::Sheet => match does {
                Does::Ok | Does::Talk => vec![Action::Pick],
                Does::Next | Does::Menu => vec![Action::Next],
                Does::Back => vec![Action::Up],
                Does::Nothing => Vec::new(),
            },
            Context::Prompt { answers, approval, .. } => match does {
                _ if answers == 0 => Vec::new(), // a question answered in the message box
                Does::Next | Does::Menu => {
                    self.focus = (self.focus + 1) % answers;
                    let was = self.confirming.take().is_some();
                    [vec![Action::Focus(self.focus)], if was { vec![Action::Confirm(false)] } else { Vec::new() }]
                        .concat()
                }
                Does::Back if approval => {
                    self.confirming = None;
                    vec![Action::Deny]
                }
                Does::Ok if approval && self.focus != 0 => {
                    // Allow once: never one gesture. It waits for a whole hold.
                    self.confirming = Some(now);
                    vec![Action::Confirm(true)]
                }
                Does::Ok => vec![Action::Answer(self.focus)],
                Does::Back | Does::Talk | Does::Nothing => Vec::new(),
            },
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const APPROVAL: Context = Context::Prompt { id: 1, answers: 2, approval: true };
    const QUESTION: Context = Context::Prompt { id: 9, answers: 3, approval: false };
    const B: Gestures = Gestures::BUTTON;
    /// A pad where a press goes back, two presses are OK, and a hold is the menu.
    const PAD: Gestures = Gestures { press: Does::Back, double: Does::Ok, hold: Does::Menu };
    /// OK on a press, next on two, talk on the hold.
    const OK_TAP: Gestures = Gestures { press: Does::Ok, double: Does::Next, hold: Does::Talk };

    /// A press from `from` to `to`, with a frame every 20 ms, then frames to `after`.
    fn run_g(b: &mut Button, g: Gestures, ctx: Context, from: f64, to: f64) -> Vec<Action> {
        let mut out = b.press(from, ctx, false, g, false);
        let mut t = from;
        while t < to {
            t += 0.02;
            out.extend(b.tick(t.min(to), ctx));
        }
        out.extend(b.release(to, ctx));
        out
    }

    fn run(b: &mut Button, ctx: Context, from: f64, to: f64) -> Vec<Action> {
        run_g(b, B, ctx, from, to)
    }

    /// Frames until `to`, with nothing pressed.
    fn wait(b: &mut Button, ctx: Context, from: f64, to: f64) -> Vec<Action> {
        let mut out = Vec::new();
        let mut t = from;
        while t < to {
            t += 0.02;
            out.extend(b.tick(t.min(to), ctx));
        }
        out
    }

    /// Two quick presses at `at`.
    fn twice(b: &mut Button, g: Gestures, ctx: Context, at: f64) -> Vec<Action> {
        let mut out = run_g(b, g, ctx, at, at + 0.08);
        out.extend(wait(b, ctx, at + 0.08, at + 0.2));
        out.extend(run_g(b, g, ctx, at + 0.2, at + 0.28));
        out
    }

    #[test]
    fn no_key_of_a_pad_allows_without_the_whole_hold() {
        for does in [Does::Ok, Does::Next, Does::Back, Does::Menu, Does::Talk, Does::Nothing] {
            let g = Gestures::for_control(does);
            let mut b = Button::default();
            b.set_focus(APPROVAL, 1); // the knob moved to Allow once
            assert!(answers(&run_g(&mut b, g, APPROVAL, 0.0, 0.1)).is_empty(), "{does:?}: a tap");
            b.set_focus(APPROVAL, 1);
            assert!(answers(&run_g(&mut b, g, APPROVAL, 1.0, 1.9)).is_empty(), "{does:?}: let go early");
        }
        // The knob pressed for the whole second does; so does a tap on Deny, denying.
        let mut b = Button::default();
        b.set_focus(APPROVAL, 1);
        assert_eq!(answers(&run_g(&mut b, Gestures::for_control(Does::Ok), APPROVAL, 0.0, 1.2)), [1]);
        let mut b = Button::default();
        assert_eq!(answers(&run_g(&mut b, Gestures::for_control(Does::Ok), APPROVAL, 0.0, 0.1)), [0]);
        assert_eq!(run_g(&mut b, Gestures::for_control(Does::Back), APPROVAL, 1.0, 1.1), [Action::Deny]);
    }

    fn answers(actions: &[Action]) -> Vec<usize> {
        actions.iter().filter_map(|a| if let Action::Answer(i) = a { Some(*i) } else { None }).collect()
    }

    #[test]
    fn a_tap_opens_the_menu_and_a_hold_talks() {
        let mut b = Button::default();
        assert_eq!(run(&mut b, Context::Chat, 0.0, 0.1), vec![Action::Menu]);
        let held = run(&mut b, Context::Chat, 1.0, 3.0);
        assert_eq!(held, vec![Action::TalkStart, Action::TalkEnd]);
        // Space and Enter: a tap is OK (the picture just sent), a hold talks.
        let mut out = b.press(4.0, Context::Chat, false, Gestures::KEYS, true);
        out.extend(b.release(4.1, Context::Chat));
        assert_eq!(out, vec![Action::Ok]);
        assert!(b.keys());
    }

    #[test]
    fn an_approval_starts_on_deny_and_a_tap_never_answers() {
        let mut b = Button::default();
        assert_eq!(b.focus(), 0);
        let tap = run(&mut b, APPROVAL, 0.0, 0.1);
        assert!(answers(&tap).is_empty());
        assert!(tap.contains(&Action::Focus(1)));
        // Many quick taps: still nothing answered.
        for i in 0..9 {
            let t = 1.0 + i as f64;
            assert!(answers(&run(&mut b, APPROVAL, t, t + 0.2)).is_empty());
        }
    }

    #[test]
    fn a_whole_hold_answers_the_choice_in_focus() {
        let mut b = Button::default();
        // A stray hold on a fresh card denies.
        assert_eq!(answers(&run(&mut b, APPROVAL, 0.0, 1.5)), vec![0]);
        // A new card, a tap to Allow once, then a whole hold allows.
        let next = Context::Prompt { id: 2, answers: 2, approval: true };
        run(&mut b, next, 2.0, 2.1);
        assert_eq!(b.focus(), 1);
        assert_eq!(answers(&run(&mut b, next, 3.0, 4.2)), vec![1]);
    }

    #[test]
    fn letting_go_early_answers_nothing() {
        let mut b = Button::default();
        run(&mut b, APPROVAL, 0.0, 0.1);
        let early = run(&mut b, APPROVAL, 1.0, 1.7);
        assert!(answers(&early).is_empty());
        assert_eq!(early.last(), Some(&Action::Fill(0.0)));
        assert_eq!(b.focus(), 1, "a long press that was let go does not move the focus");
    }

    #[test]
    fn a_press_that_began_before_the_card_cannot_answer_it() {
        let mut b = Button::default();
        b.press(0.0, Context::Chat, false, B, false);
        let mut out = Vec::new();
        for i in 1..100 {
            out.extend(b.tick(i as f64 * 0.02, APPROVAL));
        }
        out.extend(b.release(2.0, APPROVAL));
        assert!(answers(&out).is_empty());
        // Nor can a press waiting for a second one, nor make two with a press on the card.
        let mut b = Button::default();
        run_g(&mut b, PAD, Context::Chat, 0.0, 0.1);
        assert!(wait(&mut b, APPROVAL, 0.1, 1.0).is_empty());
        run_g(&mut b, PAD, Context::Chat, 2.0, 2.05);
        assert!(run_g(&mut b, PAD, APPROVAL, 2.1, 2.15).is_empty());
    }

    #[test]
    fn a_cancelled_hold_ends_with_nothing() {
        let mut b = Button::default();
        b.press(0.0, Context::Chat, false, B, false);
        assert_eq!(b.tick(0.5, Context::Chat), vec![Action::TalkStart]);
        b.cancel();
        assert!(b.tick(0.9, Context::Chat).is_empty());
        assert!(b.release(1.0, Context::Chat).is_empty());
    }

    #[test]
    fn the_waking_press_does_nothing_else() {
        for g in [B, PAD, OK_TAP] {
            let mut b = Button::default();
            b.press(0.0, APPROVAL, true, g, false);
            let mut out = Vec::new();
            for i in 1..100 {
                out.extend(b.tick(i as f64 * 0.02, APPROVAL));
            }
            out.extend(b.release(2.0, APPROVAL));
            assert!(out.is_empty(), "{out:?}");
            b.press(3.0, Context::Chat, true, g, false);
            assert!(b.release(3.1, Context::Chat).is_empty());
            assert!(wait(&mut b, Context::Chat, 3.1, 4.0).is_empty(), "{g:?}");
        }
    }

    #[test]
    fn in_a_sheet_a_tap_moves_and_a_hold_chooses_once() {
        let mut b = Button::default();
        b.press(0.0, Context::Sheet, false, B, false);
        assert_eq!(b.release(0.1, Context::Sheet), vec![Action::Next]);
        b.press(1.0, Context::Sheet, false, B, false);
        assert_eq!(b.tick(1.2, Context::Sheet), vec![]);
        assert_eq!(b.tick(1.45, Context::Sheet), vec![Action::Pick]);
        assert_eq!(b.tick(3.0, Context::Sheet), vec![], "held on, it chooses nothing more");
        assert_eq!(b.release(3.1, Context::Sheet), vec![]);
        // A press that woke the screen does nothing else here either.
        b.press(5.0, Context::Sheet, true, B, false);
        assert_eq!(b.tick(6.0, Context::Sheet), vec![]);
        assert_eq!(b.release(6.1, Context::Sheet), vec![]);
    }

    #[test]
    fn a_pad_where_a_press_goes_back_two_are_ok_and_a_hold_is_the_menu() {
        let mut b = Button::default();
        // In the chat: a press waits to see whether a second follows, then goes back.
        assert_eq!(run_g(&mut b, PAD, Context::Chat, 0.0, 0.1), vec![]);
        assert_eq!(wait(&mut b, Context::Chat, 0.1, 0.6), vec![Action::Back]);
        // Two presses: OK, as the second goes down, and the second's release does nothing more.
        assert_eq!(twice(&mut b, PAD, Context::Chat, 1.0), vec![Action::Ok]);
        assert!(wait(&mut b, Context::Chat, 1.28, 2.0).is_empty());
        // A hold: the menu, once, and no recording.
        assert_eq!(run_g(&mut b, PAD, Context::Chat, 3.0, 4.5), vec![Action::Menu]);
        // In a list: a press is back, two choose, a hold moves on.
        assert_eq!(run_g(&mut b, PAD, Context::Sheet, 5.0, 5.1), vec![]);
        assert_eq!(wait(&mut b, Context::Sheet, 5.1, 5.5), vec![Action::Up]);
        assert_eq!(twice(&mut b, PAD, Context::Sheet, 6.0), vec![Action::Pick]);
        assert_eq!(run_g(&mut b, PAD, Context::Sheet, 7.0, 7.5), vec![Action::Next]);
        // On the home screen the same, but that the hold is the settings.
        run_g(&mut b, PAD, Context::Lock, 8.0, 8.1);
        assert_eq!(wait(&mut b, Context::Lock, 8.1, 8.5), vec![Action::Up]);
        assert_eq!(run_g(&mut b, PAD, Context::Lock, 9.0, 9.5), vec![Action::Menu]);
    }

    #[test]
    fn with_the_pad_allow_once_still_takes_a_whole_hold() {
        let mut b = Button::default();
        // Two presses on Deny deny at once.
        assert_eq!(answers(&twice(&mut b, PAD, APPROVAL, 0.0)), vec![0]);
        // A new card: a press denies too.
        let card = Context::Prompt { id: 2, answers: 2, approval: true };
        run_g(&mut b, PAD, card, 1.0, 1.1);
        assert_eq!(wait(&mut b, card, 1.1, 1.5), vec![Action::Deny]);
        // Another: a hold moves to Allow once; two presses ask for the hold; a whole hold allows.
        let card = Context::Prompt { id: 3, answers: 2, approval: true };
        assert_eq!(run_g(&mut b, PAD, card, 2.0, 2.5), vec![Action::Focus(1)]);
        let asked = twice(&mut b, PAD, card, 3.0);
        assert_eq!(asked, vec![Action::Confirm(true)]);
        assert!(b.confirming());
        let held = run_g(&mut b, PAD, card, 4.0, 5.1);
        assert_eq!(answers(&held), vec![1]);
        assert!(held.iter().any(|a| matches!(a, Action::Fill(f) if *f > 0.5)), "the ring fills as it is held");
        assert!(!b.confirming());
    }

    #[test]
    fn allow_once_waiting_for_its_hold_lets_go_of_anything_else() {
        let mut b = Button::default();
        let card = APPROVAL;
        run_g(&mut b, PAD, card, 0.0, 0.5); // to Allow once
        twice(&mut b, PAD, card, 1.0);
        assert!(b.confirming());
        // A short press: no answer, and Allow once waits no more.
        let short = run_g(&mut b, PAD, card, 2.0, 2.3);
        assert!(answers(&short).is_empty());
        assert!(short.contains(&Action::Confirm(false)));
        assert!(!b.confirming());
        // Nor does a hold let go before the second.
        twice(&mut b, PAD, card, 3.0);
        let early = run_g(&mut b, PAD, card, 4.0, 4.8);
        assert!(answers(&early).is_empty() && early.contains(&Action::Confirm(false)), "{early:?}");
        // Left alone, it stops waiting after a while.
        twice(&mut b, PAD, card, 5.0);
        let later = wait(&mut b, card, 5.3, 5.3 + CONFIRM_S + 0.1);
        assert_eq!(later, vec![Action::Confirm(false)]);
        // The keyboard or touch moving the focus ends it too.
        twice(&mut b, PAD, card, 12.0);
        b.set_focus(card, 0);
        assert!(!b.confirming());
    }

    #[test]
    fn ok_on_a_press_asks_for_the_hold_and_the_hold_still_answers() {
        let mut b = Button::default();
        // OK_TAP: a press is OK, two presses move, the hold talks (on a prompt: the answering ring).
        twice(&mut b, OK_TAP, APPROVAL, 0.0);
        assert_eq!(b.focus(), 1);
        run_g(&mut b, OK_TAP, APPROVAL, 1.0, 1.1);
        assert_eq!(wait(&mut b, APPROVAL, 1.1, 1.5), vec![Action::Confirm(true)]);
        assert_eq!(answers(&run_g(&mut b, OK_TAP, APPROVAL, 2.0, 3.2)), vec![1]);
        // A question: OK answers at once.
        run_g(&mut b, OK_TAP, QUESTION, 4.0, 4.1);
        assert_eq!(answers(&wait(&mut b, QUESTION, 4.1, 4.5)), vec![0]);
    }

    #[test]
    fn no_single_gesture_ever_allows() {
        // Every setting of the three gestures: from a fresh card, any one gesture answers at most Deny.
        let all = [Does::Ok, Does::Next, Does::Back, Does::Menu, Does::Talk, Does::Nothing];
        for press in all.iter().filter(|d| **d != Does::Talk) {
            for double in all.iter().filter(|d| **d != Does::Talk) {
                for hold in all {
                    let g = Gestures { press: *press, double: *double, hold };
                    for run in [0.1, 0.6, 1.5, 3.0] {
                        let mut b = Button::default();
                        let mut out = run_g(&mut b, g, APPROVAL, 0.0, run);
                        out.extend(wait(&mut b, APPROVAL, run, run + 1.0));
                        assert!(!answers(&out).contains(&1), "{g:?} pressed for {run} s: {out:?}");
                    }
                    let mut b = Button::default();
                    let mut out = twice(&mut b, g, APPROVAL, 0.0);
                    out.extend(wait(&mut b, APPROVAL, 0.28, 1.0));
                    assert!(!answers(&out).contains(&1), "{g:?} twice: {out:?}");
                }
            }
        }
    }

    #[test]
    fn settings_that_would_leave_the_button_stuck_are_the_defaults() {
        let pad = Gestures::from_settings("back", "ok", "menu");
        assert_eq!(pad, PAD);
        assert_eq!(Gestures::from_settings("nope", "none", "talk"), B);
        // Talk is the hold's alone.
        assert_eq!(Gestures::from_settings("talk", "none", "talk"), B);
        // Nothing moves, or nothing chooses: the defaults.
        assert_eq!(Gestures::from_settings("back", "none", "talk"), B);
        assert_eq!(Gestures::from_settings("next", "back", "none"), B);
        assert!(!Gestures::from_settings("menu", "none", "talk").stuck());
    }

    #[test]
    fn hints_follow_the_gestures() {
        assert_eq!(B.list_hint("choose"), "Tap: next. Hold: choose");
        assert_eq!(PAD.list_hint("open"), "Hold: next. Twice: open. Tap: back");
        assert_eq!(B.chat_hint(true, false), "Hold the button to talk, or tap it for the menu.");
        assert_eq!(B.chat_hint(false, false), "Tap the button for the menu.");
        assert_eq!(PAD.chat_hint(true, false), "Press the button twice for the menu.");
        assert_eq!(PAD.chat_hint(true, true), "Tap the button for the earlier chat.");
    }
}
