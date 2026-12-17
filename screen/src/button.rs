// SPDX-License-Identifier: GPL-3.0-only
//! The one button: a GPIO key, or any key the `button` setting names (F8 on a development
//! machine). A tap is OK; a hold talks. On an approval a tap moves between Deny and Allow once
//! (it starts on Deny) and only a whole hold answers, so an accidental tap never answers and a
//! stray hold on a fresh card can only deny.

/// How long a press must last to count as a hold (push to talk).
pub const HOLD_S: f64 = 0.4;
/// How long a hold must last to answer a prompt.
pub const ANSWER_S: f64 = 1.0;
/// The fill appears only after this long, so a tap never flickers it.
const FILL_FROM_S: f64 = 0.15;

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Context {
    Chat,
    Lock,
    /// The menu, or a picture shown whole: a tap moves on, a hold chooses.
    Sheet,
    /// A prompt with this many answers, identified so a press that began elsewhere cannot answer it.
    Prompt {
        id: u64,
        answers: usize,
    },
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Action {
    /// A tap in the chat: the focused thing (the next page of a long reply, a picture).
    Ok,
    /// A tap on the lock screen: back to the chat.
    Unlock,
    TalkStart,
    TalkEnd,
    /// Move the prompt's focus to this answer.
    Focus(usize),
    /// How far the hold to answer has got, 0 to 1 (0 again when let go early).
    Fill(f64),
    /// Answer the prompt with the answer in focus.
    Answer(usize),
    /// A tap in a sheet: the next row.
    Next,
    /// A hold in a sheet: choose the row in focus.
    Pick,
}

#[derive(Debug, Default)]
pub struct Button {
    down_at: Option<f64>,
    began_in: Option<Context>,
    talking: bool,
    /// The press has done its job (answered, or was the waking press); ignore it until let go.
    spent: bool,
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
            }
        } else {
            self.prompt_id = None;
            self.focus = 0;
        }
    }

    pub fn focus(&self) -> usize {
        self.focus
    }

    /// The keyboard or touch moved the focus.
    pub fn set_focus(&mut self, ctx: Context, focus: usize) {
        self.sync(ctx);
        self.focus = focus;
    }

    /// The button went down. `waking` is true when this press woke the screen: it does nothing else.
    pub fn press(&mut self, now: f64, ctx: Context, waking: bool) -> Vec<Action> {
        self.sync(ctx);
        self.down_at = Some(now);
        self.began_in = Some(ctx);
        self.talking = false;
        self.spent = waking;
        Vec::new()
    }

    /// Called every frame while held, and when the context changes.
    pub fn tick(&mut self, now: f64, ctx: Context) -> Vec<Action> {
        self.sync(ctx);
        let Some(down) = self.down_at else { return Vec::new() };
        if self.spent || self.began_in != Some(ctx) {
            return Vec::new();
        }
        let held = now - down;
        match ctx {
            Context::Chat | Context::Lock => {
                if held >= HOLD_S && !self.talking {
                    self.talking = true;
                    return vec![Action::TalkStart];
                }
                Vec::new()
            }
            Context::Sheet => {
                if held >= HOLD_S {
                    self.spent = true; // one choice a hold, however long
                    return vec![Action::Pick];
                }
                Vec::new()
            }
            Context::Prompt { .. } => {
                if held >= ANSWER_S {
                    self.spent = true;
                    return vec![Action::Fill(0.0), Action::Answer(self.focus)];
                }
                if held >= FILL_FROM_S {
                    return vec![Action::Fill((held - FILL_FROM_S) / (ANSWER_S - FILL_FROM_S))];
                }
                Vec::new()
            }
        }
    }

    /// The press is over as far as it goes (Esc cancelled the recording it started): letting go
    /// does nothing.
    pub fn cancel(&mut self) {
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
        let held = now - down;
        match ctx {
            Context::Chat if held < HOLD_S => vec![Action::Ok],
            Context::Lock if held < HOLD_S => vec![Action::Unlock],
            Context::Sheet if held < HOLD_S => vec![Action::Next],
            Context::Prompt { answers, .. } => {
                if held < HOLD_S && answers > 0 {
                    self.focus = (self.focus + 1) % answers;
                    vec![Action::Fill(0.0), Action::Focus(self.focus)]
                } else {
                    vec![Action::Fill(0.0)] // let go before the fill completed: nothing
                }
            }
            _ => Vec::new(),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const APPROVAL: Context = Context::Prompt { id: 1, answers: 2 };

    fn run(b: &mut Button, ctx: Context, from: f64, to: f64) -> Vec<Action> {
        let mut out = b.press(from, ctx, false);
        let mut t = from;
        while t < to {
            t += 0.02;
            out.extend(b.tick(t.min(to), ctx));
        }
        out.extend(b.release(to, ctx));
        out
    }

    fn answers(actions: &[Action]) -> Vec<usize> {
        actions.iter().filter_map(|a| if let Action::Answer(i) = a { Some(*i) } else { None }).collect()
    }

    #[test]
    fn a_tap_is_ok_and_a_hold_talks() {
        let mut b = Button::default();
        assert_eq!(run(&mut b, Context::Chat, 0.0, 0.1), vec![Action::Ok]);
        let held = run(&mut b, Context::Chat, 1.0, 3.0);
        assert_eq!(held, vec![Action::TalkStart, Action::TalkEnd]);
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
        let next = Context::Prompt { id: 2, answers: 2 };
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
        b.press(0.0, Context::Chat, false);
        let mut out = Vec::new();
        for i in 1..100 {
            out.extend(b.tick(i as f64 * 0.02, APPROVAL));
        }
        out.extend(b.release(2.0, APPROVAL));
        assert!(answers(&out).is_empty());
    }

    #[test]
    fn a_cancelled_hold_ends_with_nothing() {
        let mut b = Button::default();
        b.press(0.0, Context::Chat, false);
        assert_eq!(b.tick(0.5, Context::Chat), vec![Action::TalkStart]);
        b.cancel();
        assert!(b.tick(0.9, Context::Chat).is_empty());
        assert!(b.release(1.0, Context::Chat).is_empty());
    }

    #[test]
    fn the_waking_press_does_nothing_else() {
        let mut b = Button::default();
        b.press(0.0, APPROVAL, true);
        let mut out = Vec::new();
        for i in 1..100 {
            out.extend(b.tick(i as f64 * 0.02, APPROVAL));
        }
        out.extend(b.release(2.0, APPROVAL));
        assert!(out.is_empty(), "{out:?}");
        b.press(3.0, Context::Chat, true);
        assert!(b.release(3.1, Context::Chat).is_empty());
    }

    #[test]
    fn in_a_sheet_a_tap_moves_and_a_hold_chooses_once() {
        let mut b = Button::default();
        b.press(0.0, Context::Sheet, false);
        assert_eq!(b.release(0.1, Context::Sheet), vec![Action::Next]);
        b.press(1.0, Context::Sheet, false);
        assert_eq!(b.tick(1.2, Context::Sheet), vec![]);
        assert_eq!(b.tick(1.45, Context::Sheet), vec![Action::Pick]);
        assert_eq!(b.tick(3.0, Context::Sheet), vec![], "held on, it chooses nothing more");
        assert_eq!(b.release(3.1, Context::Sheet), vec![]);
        // A press that woke the screen does nothing else here either.
        b.press(5.0, Context::Sheet, true);
        assert_eq!(b.tick(6.0, Context::Sheet), vec![]);
        assert_eq!(b.release(6.1, Context::Sheet), vec![]);
    }
}
