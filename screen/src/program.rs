// SPDX-License-Identifier: GPL-3.0-only
//! A scene's program: a small Rhai script Hermes wrote, drawn in a process that can do nothing else.
//!
//! Two walls stand between a script and the desk. Rhai has no way to open a file, reach the network
//! or start a program, and its size, depth and time are limited. And it does not run in the screen,
//! which has the microphone and the service's token: the screen starts itself again with
//! `--program`, with no environment and no open files but two pipes, and before that process reads
//! a word of the script it gives up every system call but reading, writing, memory and the clock
//! (seccomp). A hole in Rhai would let a script do arithmetic. The screen reads back pixels, and a
//! program that is slow, wrong or gone is stopped without it noticing more than a missing layer.

use serde_json::{json, Value};
use std::io::{Read, Write};
use std::process::{Child, ChildStdin, ChildStdout, Command, Stdio};
use std::sync::mpsc::{Receiver, Sender, TryRecvError};
use std::time::{Duration, Instant};

/// How long the screen waits for a frame before it stops the program, the first one included.
const PATIENCE: Duration = Duration::from_secs(2);
/// How long a script may take over one frame.
const FRAME_FOR: Duration = Duration::from_millis(400);
const MAX_OPERATIONS: u64 = 5_000_000;
const MEMORY: u64 = 192 * 1024 * 1024; // address space: the program file's own mapping counts

// -- the screen's side -------------------------------------------------------------------------------

/// A running program, asked for one frame at a time.
pub struct Program {
    child: Child,
    to: ChildStdin,
    from: ChildStdout,
    size: usize,
}

impl Drop for Program {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

impl Program {
    pub fn start(code: &str, w: u32, h: u32) -> Result<Program, String> {
        // This very program, even when an update has just replaced its file.
        let mut child = Command::new("/proc/self/exe")
            .arg("--program")
            .env_clear()
            .current_dir("/")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()
            .map_err(|e| format!("the program could not start: {e}"))?;
        let (to, from) = (child.stdin.take().ok_or("no pipe")?, child.stdout.take().ok_or("no pipe")?);
        let mut p = Program { child, to, from, size: (w * h * 4) as usize };
        p.tell(&json!({"code": code, "w": w, "h": h}))?;
        Ok(p)
    }

    fn tell(&mut self, v: &Value) -> Result<(), String> {
        self.to.write_all(format!("{v}\n").as_bytes()).map_err(|_| "the program stopped".to_string())
    }

    /// The frame at `t`, RGBA. Any error is the end of the program.
    pub fn wait(&mut self, t: f64, frame: u64) -> Result<Vec<u8>, String> {
        use chrono::Timelike;
        let now = chrono::Local::now();
        self.tell(
            &json!({"t": t, "frame": frame, "hour": now.hour(), "minute": now.minute(), "second": now.second()}),
        )?;
        let until = Instant::now() + PATIENCE;
        let mut kind = [0u8; 5];
        self.read(&mut kind, until)?;
        let long = u32::from_le_bytes([kind[1], kind[2], kind[3], kind[4]]) as usize;
        if kind[0] == 0 && long == self.size {
            let mut px = vec![0; long];
            self.read(&mut px, until)?;
            return Ok(px);
        }
        let mut why = vec![0; long.min(600)];
        self.read(&mut why, until)?;
        Err(String::from_utf8_lossy(&why).chars().filter(|c| !c.is_control()).collect())
    }

    fn read(&mut self, buf: &mut [u8], until: Instant) -> Result<(), String> {
        use std::os::unix::io::AsRawFd;
        let mut at = 0;
        while at < buf.len() {
            let left = until.saturating_duration_since(Instant::now()).as_millis() as i32;
            let mut fd = libc::pollfd { fd: self.from.as_raw_fd(), events: libc::POLLIN, revents: 0 };
            // SAFETY: one pollfd, which outlives the call.
            let ready = unsafe { libc::poll(&mut fd, 1, left) };
            if ready == 0 || left <= 0 {
                return Err("the program took too long over a frame".into());
            }
            match self.from.read(&mut buf[at..]) {
                Ok(0) => return Err("the program stopped (it may have used too much memory)".into()),
                Ok(n) => at += n,
                Err(e) if e.kind() == std::io::ErrorKind::Interrupted => {}
                Err(e) => return Err(e.to_string()),
            }
        }
        Ok(())
    }
}

/// A program on a thread of its own, so the screen never waits for it.
pub struct Runner {
    ask: Sender<(f64, u64)>,
    got: Receiver<Result<Vec<u8>, String>>,
    waiting: bool,
    pub picture: Option<Vec<u8>>,
}

impl Runner {
    pub fn start(code: String, w: u32, h: u32) -> Runner {
        let (ask, asked) = std::sync::mpsc::channel::<(f64, u64)>();
        let (give, got) = std::sync::mpsc::channel();
        std::thread::spawn(move || {
            let mut program = match Program::start(&code, w, h) {
                Ok(p) => p,
                Err(e) => {
                    let _ = give.send(Err(e));
                    return;
                }
            };
            while let Ok((t, frame)) = asked.recv() {
                let result = program.wait(t, frame);
                let over = result.is_err();
                if give.send(result).is_err() || over {
                    return;
                }
            }
        });
        Runner { ask, got, waiting: false, picture: None }
    }

    /// Takes the last frame if it has come, and asks for the one at `t`. The error, once, when it stops.
    pub fn step(&mut self, t: f64, frame: u64) -> Result<(), String> {
        match self.got.try_recv() {
            Ok(Ok(px)) => {
                self.picture = Some(px);
                self.waiting = false;
            }
            Ok(Err(e)) => return Err(e),
            Err(TryRecvError::Empty) => {}
            Err(TryRecvError::Disconnected) => return Err("the program stopped".into()),
        }
        if !self.waiting {
            self.waiting = self.ask.send((t, frame)).is_ok();
        }
        Ok(())
    }
}

// -- the program's side ------------------------------------------------------------------------------

/// `lantern-screen --program`: never returns.
pub fn main() -> ! {
    if let Err(e) = confine() {
        reply(1, format!("the program could not be shut in, so it was not run: {e}").as_bytes());
        std::process::exit(1);
    }
    let mut lines = std::io::stdin().lines();
    let next = |lines: &mut std::io::Lines<std::io::StdinLock<'static>>| -> Option<Value> {
        serde_json::from_str(&lines.next()?.ok()?).ok()
    };
    if let Some(first) = next(&mut lines) {
        let size = |k: &str| first.get(k).and_then(Value::as_u64).unwrap_or(1).clamp(1, 640) as i32;
        match script::Script::new(first.get("code").and_then(Value::as_str).unwrap_or(""), size("w"), size("h")) {
            Ok(mut s) => {
                while let Some(v) = next(&mut lines) {
                    match s.frame(&v) {
                        Ok(px) => reply(0, &px),
                        Err(e) => {
                            reply(1, e.as_bytes());
                            break;
                        }
                    }
                }
            }
            Err(e) => {
                let _ = next(&mut lines); // answered when the first frame is asked for
                reply(1, e.as_bytes());
            }
        }
    }
    std::process::exit(0)
}

fn reply(kind: u8, body: &[u8]) {
    let mut out = std::io::stdout().lock();
    let mut head = vec![kind];
    head.extend_from_slice(&(body.len() as u32).to_le_bytes());
    if out.write_all(&head).and_then(|_| out.write_all(body)).and_then(|_| out.flush()).is_err() {
        std::process::exit(0); // the screen has gone
    }
}

/// Gives up everything a drawing does not need, for good.
fn confine() -> Result<(), String> {
    let failed = |what: &str| format!("{what}: {}", std::io::Error::last_os_error());
    // SAFETY: plain system calls on this process alone, with values and pointers that outlive them.
    unsafe {
        libc::prctl(libc::PR_SET_PDEATHSIG, libc::SIGKILL as libc::c_ulong, 0, 0, 0);
        libc::prctl(libc::PR_SET_DUMPABLE, 0, 0, 0, 0);
        libc::nice(10);
        if libc::syscall(libc::SYS_close_range, 3u32, u32::MAX, 0u32) != 0 {
            return Err(failed("closing files"));
        }
        for (what, most) in
            [(libc::RLIMIT_AS, MEMORY), (libc::RLIMIT_NOFILE, 3), (libc::RLIMIT_FSIZE, 0), (libc::RLIMIT_CORE, 0)]
        {
            let limit = libc::rlimit { rlim_cur: most as libc::rlim_t, rlim_max: most as libc::rlim_t };
            if libc::setrlimit(what, &limit) != 0 {
                return Err(failed("limits"));
            }
        }
        if libc::prctl(libc::PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0 {
            return Err(failed("no new privileges"));
        }
        let filter = filter();
        let program = libc::sock_fprog { len: filter.len() as u16, filter: filter.as_ptr() as *mut libc::sock_filter };
        if libc::prctl(libc::PR_SET_SECCOMP, libc::SECCOMP_MODE_FILTER as libc::c_ulong, &program, 0, 0) != 0 {
            return Err(failed("seccomp"));
        }
    }
    Ok(())
}

/// The system calls a program may still make. Anything else ends it. None opens, connects, starts,
/// signals or changes anything, and with every other file closed, read and write reach two pipes.
const ALLOWED: &[libc::c_long] = &[
    libc::SYS_read,
    libc::SYS_write,
    libc::SYS_writev,
    libc::SYS_brk,
    libc::SYS_mmap,
    libc::SYS_munmap,
    libc::SYS_mremap,
    libc::SYS_madvise,
    libc::SYS_futex,
    libc::SYS_clock_gettime,
    libc::SYS_getrandom,
    libc::SYS_sigaltstack,
    libc::SYS_rt_sigprocmask,
    libc::SYS_rt_sigreturn,
    libc::SYS_exit,
    libc::SYS_exit_group,
];

#[cfg(target_arch = "aarch64")]
const ARCH: u32 = 0xc000_00b7;
#[cfg(target_arch = "x86_64")]
const ARCH: u32 = 0xc000_003e;

fn filter() -> Vec<libc::sock_filter> {
    let op = |code: u32, jt: u8, jf: u8, k: u32| libc::sock_filter { code: code as u16, jt, jf, k };
    let load = libc::BPF_LD | libc::BPF_W | libc::BPF_ABS;
    let equal = libc::BPF_JMP | libc::BPF_JEQ | libc::BPF_K;
    let end = libc::BPF_RET | libc::BPF_K;
    let mut out = vec![
        op(load, 0, 0, 4), // seccomp_data.arch
        op(equal, 1, 0, ARCH),
        op(end, 0, 0, libc::SECCOMP_RET_KILL_PROCESS),
        op(load, 0, 0, 0), // seccomp_data.nr
    ];
    for nr in ALLOWED {
        out.push(op(equal, 0, 1, *nr as u32));
        out.push(op(end, 0, 0, libc::SECCOMP_RET_ALLOW));
    }
    out.push(op(end, 0, 0, libc::SECCOMP_RET_KILL_PROCESS));
    out
}

mod script {
    use super::{FRAME_FOR, MAX_OPERATIONS};
    use crate::scene::{glyphs, hex};
    use rhai::{CallFnOptions, Dynamic, Engine, EvalAltResult, ImmutableString, Map, Scope, AST, FLOAT, INT};
    use serde_json::Value;
    use std::cell::RefCell;
    use std::rc::Rc;
    use std::time::Instant;

    struct Page {
        w: i32,
        h: i32,
        px: Vec<u8>,
        seed: u32,
        clock: [INT; 3],
        began: Instant,
    }

    impl Page {
        fn dot(&mut self, x: i32, y: i32, c: [u8; 3]) {
            if x >= 0 && y >= 0 && x < self.w && y < self.h {
                let at = ((y * self.w + x) * 4) as usize;
                self.px[at..at + 4].copy_from_slice(&[c[0], c[1], c[2], 255]);
            }
        }

        fn rect(&mut self, x: i32, y: i32, w: i32, h: i32, c: [u8; 3]) {
            for yy in y.max(0)..y.saturating_add(h).min(self.h) {
                for xx in x.max(0)..x.saturating_add(w).min(self.w) {
                    self.dot(xx, yy, c);
                }
            }
        }
    }

    type Bad = Box<EvalAltResult>;

    /// A whole or decimal number, as the other: scripts mix them freely.
    fn num(v: &Dynamic) -> Result<f64, Bad> {
        v.as_float()
            .or_else(|_| v.as_int().map(|i| i as f64))
            .map_err(|t| format!("a number was needed, not {t}").into())
    }

    fn int(v: &Dynamic) -> Result<i32, Bad> {
        num(v).map(|n| n.floor().clamp(-20_000.0, 20_000.0) as i32)
    }

    fn colour(v: &Dynamic) -> Result<[u8; 3], Bad> {
        if let Ok(n) = v.as_int() {
            return Ok([(n >> 16) as u8, (n >> 8) as u8, n as u8]);
        }
        let text = v.clone().into_immutable_string().unwrap_or_default();
        hex(&text).ok_or_else(|| "a colour is \"#rrggbb\", rgb(r, g, b) or hsv(h, s, v)".into())
    }

    fn pack(r: f64, g: f64, b: f64) -> INT {
        let c = |v: f64| v.clamp(0.0, 255.0) as INT;
        (c(r) << 16) | (c(g) << 8) | c(b)
    }

    fn hash(x: i64, y: i64, z: i64) -> f64 {
        let mut v = (x as u64).wrapping_mul(0x9e37_79b9_7f4a_7c15)
            ^ (y as u64).wrapping_mul(0xc2b2_ae3d_27d4_eb4f)
            ^ (z as u64).wrapping_mul(0x1656_67b1_9e37_79f9);
        v = (v ^ (v >> 31)).wrapping_mul(0x94d0_49bb_1331_11eb);
        ((v ^ (v >> 29)) & 0xf_ffff) as f64 / 1_048_575.0
    }

    /// Smooth value noise, 0 to 1.
    fn noise(x: f64, y: f64, z: f64) -> f64 {
        let (xi, yi, zi) = (x.floor(), y.floor(), z.floor());
        let s = |f: f64| f * f * (3.0 - 2.0 * f);
        let (fx, fy, fz) = (s(x - xi), s(y - yi), s(z - zi));
        let at = |a: i64, b: i64, c: i64| hash(xi as i64 + a, yi as i64 + b, zi as i64 + c);
        let mix = |a: f64, b: f64, f: f64| a + (b - a) * f;
        let plane = |c: i64| mix(mix(at(0, 0, c), at(1, 0, c), fx), mix(at(0, 1, c), at(1, 1, c), fx), fy);
        mix(plane(0), plane(1), fz)
    }

    pub struct Script {
        engine: Engine,
        ast: AST,
        scope: Scope<'static>,
        state: Dynamic,
        page: Rc<RefCell<Page>>,
    }

    impl Script {
        pub fn new(code: &str, w: i32, h: i32) -> Result<Script, String> {
            let page = Rc::new(RefCell::new(Page {
                w,
                h,
                px: vec![0; (w * h * 4) as usize],
                seed: 0x2545_f491,
                clock: [0; 3],
                began: Instant::now(),
            }));
            let mut e = Engine::new();
            e.set_max_operations(MAX_OPERATIONS)
                .set_max_call_levels(32)
                .set_max_expr_depths(64, 64)
                .set_max_string_size(4_000)
                .set_max_array_size(50_000)
                .set_max_map_size(5_000)
                .set_max_variables(200)
                .set_max_functions(100);
            e.disable_symbol("eval");
            e.on_print(|_| {}).on_debug(|_, _, _| {}); // standard output is the way back to the screen
            let p = page.clone();
            e.on_progress(move |_| (p.borrow().began.elapsed() > FRAME_FOR).then(|| "too slow".into()));
            draw(&mut e, &page);
            let p = page.clone();
            #[allow(deprecated)] // marked as subject to change, which a version in Cargo.lock is not
            e.on_var(move |name, _, _| {
                let p = p.borrow();
                Ok(match name {
                    "W" => Some(Dynamic::from_int(p.w as INT)),
                    "H" => Some(Dynamic::from_int(p.h as INT)),
                    "hour" => Some(Dynamic::from_int(p.clock[0])),
                    "minute" => Some(Dynamic::from_int(p.clock[1])),
                    "second" => Some(Dynamic::from_int(p.clock[2])),
                    _ => None,
                })
            });
            let ast = e.compile(code).map_err(|e| format!("the program does not parse: {e}"))?;
            Ok(Script { engine: e, ast, scope: Scope::new(), state: Dynamic::from_map(Map::new()), page })
        }

        pub fn frame(&mut self, v: &Value) -> Result<Vec<u8>, String> {
            {
                let mut p = self.page.borrow_mut();
                p.px.fill(0);
                p.began = Instant::now();
                for (to, key) in p.clock.iter_mut().zip(["hour", "minute", "second"]) {
                    *to = v.get(key).and_then(Value::as_i64).unwrap_or(0) as INT;
                }
            }
            let t = v.get("t").and_then(Value::as_f64).unwrap_or(0.0) as FLOAT;
            let frame = v.get("frame").and_then(Value::as_i64).unwrap_or(0) as INT;
            let how = CallFnOptions::new().eval_ast(false).rewind_scope(true).bind_this_ptr(&mut self.state);
            let done: Result<Dynamic, Bad> =
                self.engine.call_fn_with_options(how, &mut self.scope, &self.ast, "draw", (t, frame));
            let _ = done.map_err(|e| match *e {
                EvalAltResult::ErrorTerminated(..) | EvalAltResult::ErrorTooManyOperations(..) => {
                    "the program does too much in one frame".to_string()
                }
                _ => format!("the program: {e}"),
            })?;
            Ok(self.page.borrow().px.clone())
        }
    }

    /// Everything a script can do to the page, and the sums it needs.
    fn draw(e: &mut Engine, page: &Rc<RefCell<Page>>) {
        let p = page.clone();
        let clear = move |c: Dynamic| -> Result<(), Bad> {
            let c = colour(&c)?;
            let mut p = p.borrow_mut();
            let (w, h) = (p.w, p.h);
            p.rect(0, 0, w, h, c);
            Ok(())
        };
        // By type, as Rhai has a clear() of its own that empties a string, and would be chosen first.
        let same = clear.clone();
        e.register_fn("clear", move |c: ImmutableString| same(c.into()));
        e.register_fn("clear", move |c: INT| clear(c.into()));
        let p = page.clone();
        e.register_fn("px", move |x: Dynamic, y: Dynamic, c: Dynamic| -> Result<(), Bad> {
            p.borrow_mut().dot(int(&x)?, int(&y)?, colour(&c)?);
            Ok(())
        });
        let p = page.clone();
        e.register_fn("rect", move |x: Dynamic, y: Dynamic, w: Dynamic, h: Dynamic, c: Dynamic| -> Result<(), Bad> {
            p.borrow_mut().rect(int(&x)?, int(&y)?, int(&w)?, int(&h)?, colour(&c)?);
            Ok(())
        });
        let p = page.clone();
        e.register_fn("circle", move |x: Dynamic, y: Dynamic, r: Dynamic, c: Dynamic| -> Result<(), Bad> {
            let (x, y, r, c) = (num(&x)?, num(&y)?, num(&r)?.clamp(0.0, 1000.0), colour(&c)?);
            let mut p = p.borrow_mut();
            for yy in ((y - r).floor().max(0.0) as i32)..=((y + r).ceil().min(p.h as f64) as i32) {
                let half = r * r - (yy as f64 - y).powi(2);
                if half >= 0.0 {
                    let (from, to) = ((x - half.sqrt()).round() as i32, (x + half.sqrt()).round() as i32);
                    p.rect(from, yy, to.saturating_sub(from).saturating_add(1), 1, c);
                }
            }
            Ok(())
        });
        let p = page.clone();
        e.register_fn("line", move |x: Dynamic, y: Dynamic, x2: Dynamic, y2: Dynamic, c: Dynamic| -> Result<(), Bad> {
            let (x, y, x2, y2, c) = (int(&x)?, int(&y)?, int(&x2)?, int(&y2)?, colour(&c)?);
            let steps = (x2 - x).abs().max((y2 - y).abs()).clamp(1, 4_000);
            let mut p = p.borrow_mut();
            for i in 0..=steps {
                let f = i as f64 / steps as f64;
                let at = |a: i32, b: i32| (a as f64 + (b - a) as f64 * f).round() as i32;
                p.dot(at(x, x2), at(y, y2), c);
            }
            Ok(())
        });
        let p = page.clone();
        e.register_fn(
            "text",
            move |x: Dynamic, y: Dynamic, k: Dynamic, said: Dynamic, c: Dynamic| -> Result<(), Bad> {
                let (x, y, k, c) = (int(&x)?, int(&y)?, int(&k)?.clamp(1, 16), colour(&c)?);
                let mut p = p.borrow_mut();
                glyphs(&said.to_string(), |cx, cy| p.rect(x + cx * k, y + cy * k, k, k, c));
                Ok(())
            },
        );
        e.register_fn("rgb", |r: Dynamic, g: Dynamic, b: Dynamic| -> Result<INT, Bad> {
            Ok(pack(num(&r)?, num(&g)?, num(&b)?))
        });
        e.register_fn("hsv", |h: Dynamic, s: Dynamic, v: Dynamic| -> Result<INT, Bad> {
            let (h, s, v) = (num(&h)?.rem_euclid(360.0) / 60.0, num(&s)?.clamp(0.0, 1.0), num(&v)?.clamp(0.0, 1.0));
            let part = |n: f64| {
                let k = (n + h) % 6.0;
                (v - v * s * k.min(4.0 - k).clamp(0.0, 1.0)) * 255.0
            };
            Ok(pack(part(5.0), part(3.0), part(1.0)))
        });
        let p = page.clone();
        e.register_fn("rand", move || -> FLOAT {
            let mut p = p.borrow_mut();
            p.seed ^= p.seed << 13;
            p.seed ^= p.seed >> 17;
            p.seed ^= p.seed << 5;
            (p.seed >> 8) as FLOAT / (1u32 << 24) as FLOAT
        });
        e.register_fn("noise", |x: Dynamic, y: Dynamic, z: Dynamic| -> Result<FLOAT, Bad> {
            Ok(noise(num(&x)?, num(&y)?, num(&z)?) as FLOAT)
        });
        // Rhai's own take only decimals.
        for (name, f) in
            [("sin", f64::sin as fn(f64) -> f64), ("cos", f64::cos), ("sqrt", f64::sqrt), ("floor", f64::floor)]
        {
            e.register_fn(name, move |v: INT| f(v as f64) as FLOAT);
        }
    }

    #[cfg(test)]
    mod tests {
        use super::*;
        use serde_json::json;

        fn run(code: &str, frames: i64) -> Result<Vec<u8>, String> {
            let mut s = Script::new(code, 16, 12)?;
            let mut last = Vec::new();
            for f in 0..frames {
                last = s.frame(&json!({"t": f as f64 / 10.0, "frame": f, "hour": 9, "minute": 41, "second": 5}))?;
            }
            Ok(last)
        }

        #[test]
        fn a_script_draws_and_remembers() {
            let px = run(
                "fn draw(t, frame) { if !(\"n\" in this) { this.n = 0; } this.n += 1; clear(\"#000010\"); \
                 px(this.n, H - 1, rgb(255, 0, 0)); rect(0, 0, W / 2, 1.5, hsv(120, 1.0, 1)); \
                 circle(8, 6, 2.5, \"#ffffff\"); text(0, 2, 1, hour, 0xff00ff); line(0, 0, sin(1), 3, \"#0000ff\"); \
                 px(rand() * 3, noise(t, 1, 2), \"#010203\"); }",
                3,
            )
            .unwrap();
            let at = |x: usize, y: usize| &px[(y * 16 + x) * 4..(y * 16 + x) * 4 + 4];
            assert_eq!(at(3, 11), [255, 0, 0, 255]);
            assert_eq!(at(7, 0), [0, 255, 0, 255]);
            assert_eq!(at(15, 11), [0, 0, 16, 255]);
        }

        #[test]
        fn mistakes_and_endless_loops_end_with_a_reason() {
            assert!(run("fn draw(t, frame) { loop { } }", 1).unwrap_err().contains("too much"));
            assert!(run("fn draw(t, frame) { px(1, 2, \"red\"); }", 1).unwrap_err().contains("#rrggbb"));
            assert!(run("fn draw(t, frame) { draw(t, frame) }", 1).is_err());
            assert!(run("fn draw(t, ", 1).unwrap_err().contains("does not parse"));
            assert!(run("fn draw(t, frame) { let a = [0]; loop { a += a; } }", 1).is_err());
            assert!(run("fn draw(t, frame) { let s = \"x\"; loop { s += s; } }", 1).is_err());
        }

        /// Nothing in the language reaches outside it.
        #[test]
        fn there_is_nothing_to_escape_with() {
            for code in ["eval(\"1\")", "import \"x\" as y", "open_file(\"/etc/passwd\")", "system(\"id\")"] {
                assert!(run(&format!("fn draw(t, frame) {{ {code}; }}"), 1).is_err(), "{code}");
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The filter, tried for real: a child that has shut itself in cannot open a file or a socket.
    #[test]
    fn a_program_that_is_shut_in_can_do_nothing_but_draw() {
        let after = |what: fn()| -> i32 {
            // SAFETY: the child only calls async-signal-safe functions, and _exit.
            unsafe {
                let pid = libc::fork();
                if pid == 0 {
                    if confine().is_err() {
                        libc::_exit(3);
                    }
                    what();
                    libc::_exit(0);
                }
                let mut status = 0;
                libc::waitpid(pid, &mut status, 0);
                if libc::WIFSIGNALED(status) {
                    -libc::WTERMSIG(status)
                } else {
                    libc::WEXITSTATUS(status)
                }
            }
        };
        assert_eq!(after(|| ()), 0);
        // SAFETY: plain calls with valid arguments, each expected to end the child.
        unsafe {
            assert_eq!(
                after(|| {
                    libc::open(c"/etc/passwd".as_ptr(), libc::O_RDONLY);
                }),
                -libc::SIGSYS
            );
            assert_eq!(
                after(|| {
                    libc::socket(libc::AF_INET, libc::SOCK_STREAM, 0);
                }),
                -libc::SIGSYS
            );
            assert_eq!(
                after(|| {
                    libc::kill(1, 0);
                }),
                -libc::SIGSYS
            );
            assert_eq!(
                after(|| {
                    libc::fork();
                }),
                -libc::SIGSYS
            );
        }
    }
}
