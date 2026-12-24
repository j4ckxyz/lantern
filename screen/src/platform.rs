// SPDX-License-Identifier: GPL-3.0-only
//! Lantern's own Slint platform: the event loop, frame pacing and the framebuffer.
//!
//! Slint's software renderer redraws only the dirty part of the window into a buffer kept here
//! (`RepaintBufferType::ReusedBuffer`) and says which part that was; only that part is copied
//! to the panel. On an SPI panel this is what makes small changes cost small writes.
//!
//! Outputs: memory (screenshots, tests, Hermes's `look_at_screen`), and a Linux framebuffer: fbtft's,
//! found by its driver's name, or the one the kernel keeps for a display on HDMI or DSI (the Touch
//! Display 2), turned here when the panel is mounted the other way round.

use slint::platform::software_renderer::{MinimalSoftwareWindow, RepaintBufferType, Rgb565Pixel};
use slint::platform::{EventLoopProxy, Platform, WindowAdapter};
use slint::PlatformError;
use std::cell::RefCell;
use std::collections::VecDeque;
use std::rc::Rc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Condvar, Mutex};
use std::time::{Duration, Instant};

type Task = Box<dyn FnOnce() + Send>;

#[derive(Default)]
struct Queue {
    tasks: Mutex<VecDeque<Task>>,
    cv: Condvar,
    quit: AtomicBool,
}

struct Proxy(Arc<Queue>);

impl EventLoopProxy for Proxy {
    fn quit_event_loop(&self) -> Result<(), slint::EventLoopError> {
        self.0.quit.store(true, Ordering::SeqCst);
        self.0.cv.notify_all();
        Ok(())
    }

    fn invoke_from_event_loop(&self, event: Box<dyn FnOnce() + Send>) -> Result<(), slint::EventLoopError> {
        self.0.tasks.lock().unwrap().push_back(event);
        self.0.cv.notify_all();
        Ok(())
    }
}

/// Where frames go.
pub enum Sink {
    /// Kept in memory only.
    Memory,
    /// A Linux framebuffer device, written row by row with pwrite (fbtft sends the rows written).
    Fbdev(Fbdev),
}

/// The frame, in the panel's own depth.
pub enum Pixels {
    Rgb565(Vec<Rgb565Pixel>),
    Rgb888(Vec<slint::Rgb8Pixel>),
}

#[derive(Debug, Default, Clone, Copy)]
pub struct Stats {
    pub frames: u64,
    pub render_s: f64,
    pub dirty_px: u64,
    pub last_render_s: f64,
    pub last_dirty: (u32, u32, u32, u32),
    /// The first frame, which draws everything
    pub first_render_s: f64,
    pub max_render_s: f64,
    /// Frames that touched no more than a tenth of the screen, and their time
    pub small_frames: u64,
    pub small_render_s: f64,
    /// Copying frames to the panel's memory, and the longest copy
    pub present_s: f64,
    pub max_present_s: f64,
}

pub struct Frame {
    pub width: u32,
    pub height: u32,
    pub pixels: Pixels,
    pub sink: Sink,
    /// False while the screen sleeps: nothing is drawn or sent.
    pub drawing: bool,
    pub stats: Stats,
}

impl Frame {
    /// The frame as 8-bit RGB, exactly as the panel shows it (RGB565 expanded).
    pub fn rgb(&self) -> Vec<u8> {
        let mut out = Vec::with_capacity((self.width * self.height * 3) as usize);
        match &self.pixels {
            Pixels::Rgb565(px) => {
                for p in px {
                    let v = p.0;
                    let (r, g, b) = ((v >> 11) & 31, (v >> 5) & 63, v & 31);
                    out.extend_from_slice(&[
                        ((r << 3) | (r >> 2)) as u8,
                        ((g << 2) | (g >> 4)) as u8,
                        ((b << 3) | (b >> 2)) as u8,
                    ]);
                }
            }
            Pixels::Rgb888(px) => {
                for p in px {
                    out.extend_from_slice(&[p.r, p.g, p.b]);
                }
            }
        }
        out
    }

    /// The frame as PNG bytes, for Hermes's `look_at_screen`.
    pub fn png(&self) -> Result<Vec<u8>, String> {
        let mut out = Vec::new();
        image::ImageEncoder::write_image(
            image::codecs::png::PngEncoder::new(&mut out),
            &self.rgb(),
            self.width,
            self.height,
            image::ExtendedColorType::Rgb8,
        )
        .map_err(|e| e.to_string())?;
        Ok(out)
    }

    pub fn write_png(&self, path: &str) -> Result<(), String> {
        image::save_buffer(path, &self.rgb(), self.width, self.height, image::ExtendedColorType::Rgb8)
            .map_err(|e| e.to_string())
    }
}

thread_local! {
    static FRAME: RefCell<Option<Rc<RefCell<Frame>>>> = const { RefCell::new(None) };
    static WINDOW: RefCell<Option<Rc<MinimalSoftwareWindow>>> = const { RefCell::new(None) };
}

/// The current frame, on the UI thread (None in a desktop window, which Slint draws itself).
pub fn with_frame<R>(f: impl FnOnce(&mut Frame) -> R) -> Option<R> {
    FRAME.with(|fr| fr.borrow().as_ref().map(|frame| f(&mut frame.borrow_mut())))
}

/// Switches a framebuffer panel off or on with FBIOBLANK. False when there is no framebuffer,
/// or its driver cannot (most fbtft panels without a backlight pin).
pub fn blank(off: bool) -> bool {
    with_frame(|f| match &f.sink {
        Sink::Fbdev(fb) => fb.blank(off),
        Sink::Memory => false,
    })
    .unwrap_or(false)
}

/// Starts or stops drawing (the screen's sleep). Starting again redraws everything.
pub fn set_drawing(on: bool) {
    with_frame(|f| f.drawing = on);
    if on {
        WINDOW.with(|w| {
            if let Some(w) = w.borrow().as_ref() {
                w.request_redraw();
            }
        });
    }
}

pub struct DeskPlatform {
    window: Rc<MinimalSoftwareWindow>,
    start: Instant,
    queue: Arc<Queue>,
    frame: Rc<RefCell<Frame>>,
    interval: Duration,
}

impl DeskPlatform {
    /// A platform drawing `width` by `height` physical pixels at `scale`, at most `fps` frames a second.
    pub fn new(width: u32, height: u32, scale: f32, depth16: bool, fps: u32, sink: Sink) -> Self {
        let window = MinimalSoftwareWindow::new(RepaintBufferType::ReusedBuffer);
        window.set_size(slint::PhysicalSize::new(width, height));
        window.dispatch_event(slint::platform::WindowEvent::ScaleFactorChanged { scale_factor: scale });
        let n = (width * height) as usize;
        let pixels = if depth16 {
            Pixels::Rgb565(vec![Rgb565Pixel(0); n])
        } else {
            Pixels::Rgb888(vec![slint::Rgb8Pixel { r: 0, g: 0, b: 0 }; n])
        };
        let frame =
            Rc::new(RefCell::new(Frame { width, height, pixels, sink, drawing: true, stats: Stats::default() }));
        FRAME.with(|f| *f.borrow_mut() = Some(frame.clone()));
        WINDOW.with(|w| *w.borrow_mut() = Some(window.clone()));
        DeskPlatform {
            window,
            start: Instant::now(),
            queue: Arc::new(Queue::default()),
            frame,
            interval: Duration::from_secs_f64(1.0 / fps.max(1) as f64),
        }
    }

    fn draw(&self) -> bool {
        let mut frame = self.frame.borrow_mut();
        if !frame.drawing {
            return false;
        }
        let frame = &mut *frame;
        let width = frame.width as usize;
        self.window.draw_if_needed(|renderer| {
            let t = Instant::now();
            let region = match &mut frame.pixels {
                Pixels::Rgb565(px) => renderer.render(px.as_mut_slice(), width),
                Pixels::Rgb888(px) => renderer.render(px.as_mut_slice(), width),
            };
            let rects: Vec<(u32, u32, u32, u32)> =
                region.iter().map(|(o, s)| (o.x.max(0) as u32, o.y.max(0) as u32, s.width, s.height)).collect();
            let elapsed = t.elapsed().as_secs_f64();
            let st = &mut frame.stats;
            st.frames += 1;
            st.render_s += elapsed;
            st.last_render_s = elapsed;
            if st.frames == 1 {
                st.first_render_s = elapsed;
            }
            st.max_render_s = st.max_render_s.max(elapsed);
            let dirty = rects.iter().map(|r| (r.2 * r.3) as u64).sum::<u64>();
            st.dirty_px += dirty;
            if dirty * 10 <= (frame.width * frame.height) as u64 {
                st.small_frames += 1;
                st.small_render_s += elapsed;
            }
            let (o, s) = (region.bounding_box_origin(), region.bounding_box_size());
            st.last_dirty = (o.x.max(0) as u32, o.y.max(0) as u32, s.width, s.height);
            if let Sink::Fbdev(fb) = &mut frame.sink {
                let t = Instant::now();
                fb.present(&frame.pixels, frame.width, &rects);
                let copy = t.elapsed().as_secs_f64();
                frame.stats.present_s += copy;
                frame.stats.max_present_s = frame.stats.max_present_s.max(copy);
            }
        })
    }
}

impl Platform for DeskPlatform {
    fn create_window_adapter(&self) -> Result<Rc<dyn WindowAdapter>, PlatformError> {
        Ok(self.window.clone())
    }

    fn duration_since_start(&self) -> Duration {
        self.start.elapsed()
    }

    fn new_event_loop_proxy(&self) -> Option<Box<dyn EventLoopProxy>> {
        Some(Box::new(Proxy(self.queue.clone())))
    }

    fn run_event_loop(&self) -> Result<(), PlatformError> {
        let mut last = Instant::now() - self.interval;
        loop {
            slint::platform::update_timers_and_animations();
            let tasks: Vec<Task> = self.queue.tasks.lock().unwrap().drain(..).collect();
            for task in tasks {
                task();
            }
            if self.queue.quit.load(Ordering::SeqCst) {
                return Ok(());
            }
            // At most one frame per interval: an SPI panel cannot take more.
            let since = last.elapsed();
            if since >= self.interval {
                slint::platform::update_timers_and_animations();
                if self.draw() {
                    last = Instant::now();
                }
            }
            let wait = if self.window.has_active_animations() {
                self.interval.saturating_sub(last.elapsed()).max(Duration::from_millis(1))
            } else {
                slint::platform::duration_until_next_timer_update()
                    .unwrap_or(Duration::from_secs(1))
                    .min(Duration::from_secs(1))
            };
            let tasks = self.queue.tasks.lock().unwrap();
            if tasks.is_empty() && !self.queue.quit.load(Ordering::SeqCst) {
                let _ = self.queue.cv.wait_timeout(tasks, wait).unwrap();
            }
        }
    }
}

/// Which framebuffer is the panel: `setting` (settings.toml's `display_fb`) as a device such as
/// `/dev/fb1` or a driver's name such as `fb_ili9341`; with no setting, the first fbtft panel
/// (its driver's name starts with `fb_`), else `/dev/fb0`. `root` is `/sys/class/graphics`.
pub fn find_fb(setting: &str, root: &std::path::Path) -> Option<String> {
    let setting = setting.trim();
    if setting.starts_with('/') {
        return Some(setting.to_string());
    }
    let mut fbs: Vec<(u32, String)> = std::fs::read_dir(root)
        .ok()?
        .filter_map(|e| e.ok())
        .filter_map(|e| {
            let n = e.file_name().to_string_lossy().to_string();
            let number = n.strip_prefix("fb")?.parse::<u32>().ok()?;
            let name = std::fs::read_to_string(e.path().join("name")).ok()?.trim().to_string();
            Some((number, name))
        })
        .collect();
    fbs.sort();
    let pick = if setting.is_empty() || setting == "auto" {
        fbs.iter().find(|(_, name)| name.starts_with("fb_")).or_else(|| fbs.first())
    } else {
        fbs.iter().find(|(_, name)| name == setting)
    };
    pick.map(|(n, _)| format!("/dev/fb{n}"))
}

/// A part of the picture on a panel turned from it: where it goes there, and how to walk the picture
/// along a row of the panel (`right`) and down to the next (`down`) from `start`.
#[derive(Debug, PartialEq)]
struct Part {
    x: u32,
    y: u32,
    w: u32,
    h: u32,
    start: isize,
    right: isize,
    down: isize,
}

/// `rect` of a picture `width` by `height`, on a panel that shows it turned clockwise by `turn` degrees.
fn turned((x, y, w, h): (u32, u32, u32, u32), width: u32, height: u32, turn: u32) -> Part {
    let (w, h) = (w.min(width.saturating_sub(x)), h.min(height.saturating_sub(y)));
    let at = |x: u32, y: u32| y as isize * width as isize + x as isize;
    if w == 0 || h == 0 {
        return Part { x: 0, y: 0, w: 0, h: 0, start: 0, right: 0, down: 0 };
    }
    let (r, b, line) = (x + w - 1, y + h - 1, width as isize);
    match turn {
        90 => Part { x: height - 1 - b, y: x, w: h, h: w, start: at(x, b), right: -line, down: 1 },
        180 => Part { x: width - 1 - r, y: height - 1 - b, w, h, start: at(r, b), right: -1, down: -line },
        270 => Part { x: y, y: width - 1 - r, w: h, h: w, start: at(r, y), right: line, down: -1 },
        _ => Part { x, y, w, h, start: at(x, y), right: 1, down: line },
    }
}

/// How large to draw on a display of `w` by `h` pixels that nobody gave a scale for: small panels as
/// they are, others so that the short side is about 360, as the wide layout is drawn for.
pub fn scale_for(w: u32, h: u32) -> f32 {
    let short = w.min(h) as f32;
    if short < 600.0 {
        1.0
    } else {
        (short / 360.0 * 4.0).floor() / 4.0
    }
}

/// A Linux framebuffer (fbtft's, or any other: HDMI and the Touch Display 2 through the kernel's own).
///
/// Frames are written through a shared mapping: fbtft's deferred I/O then sends only the rows
/// whose memory pages changed. (A `write()` to an fbtft device marks the whole panel dirty, so it
/// is only the fallback when the device cannot be mapped.)
pub struct Fbdev {
    file: std::fs::File,
    pub width: u32,
    pub height: u32,
    bpp: u32,
    line: u32,
    offset: u64,
    map: Option<Mapping>,
    /// How far the panel shows the picture turned, clockwise: 0, 90, 180 or 270.
    pub turn: u32,
    /// An fbtft panel: on SPI, so slow to send to.
    pub spi: bool,
}

struct Mapping {
    ptr: *mut u8,
    len: usize,
}

impl Drop for Mapping {
    fn drop(&mut self) {
        // SAFETY: ptr and len are exactly what mmap returned and was given.
        unsafe {
            libc::munmap(self.ptr.cast(), self.len);
        }
    }
}

const FBIOGET_VSCREENINFO: libc::c_ulong = 0x4600;
const FBIOGET_FSCREENINFO: libc::c_ulong = 0x4602;
const FBIOBLANK: libc::c_ulong = 0x4611;

impl Fbdev {
    pub fn open(path: &str) -> Result<Fbdev, String> {
        use std::os::unix::io::AsRawFd;
        let file = std::fs::OpenOptions::new().read(true).write(true).open(path).map_err(|e| format!("{path}: {e}"))?;
        let mut var = [0u32; 40];
        let mut fix = [0u8; 128];
        // SAFETY: both buffers are larger than the kernel's structures for these requests.
        unsafe {
            if libc::ioctl(file.as_raw_fd(), FBIOGET_VSCREENINFO as _, var.as_mut_ptr()) != 0 {
                return Err(format!("{path} is not a framebuffer"));
            }
            if libc::ioctl(file.as_raw_fd(), FBIOGET_FSCREENINFO as _, fix.as_mut_ptr()) != 0 {
                return Err(format!("{path} is not a framebuffer"));
            }
        }
        let (width, height, xoff, yoff, bpp) = (var[0], var[1], var[4], var[5], var[6]);
        // fb_fix_screeninfo.line_length follows id[16], smem_start (a pointer-sized integer),
        // four u32 and three u16, with native alignment.
        let word = std::mem::size_of::<usize>();
        let at = (16 + word + 4 * 4 + 2 * 3 + 3) & !3;
        let line = u32::from_ne_bytes(fix[at..at + 4].try_into().unwrap());
        // smem_len, the size of the framebuffer's memory, comes straight after smem_start.
        let smem_len = u32::from_ne_bytes(fix[16 + word..16 + word + 4].try_into().unwrap()) as usize;
        if bpp != 16 && bpp != 32 {
            return Err(format!("{path} has {bpp} bits a pixel; 16 and 32 are supported"));
        }
        let offset = yoff as u64 * line as u64 + xoff as u64 * (bpp as u64 / 8);
        // SAFETY: a shared read-write mapping of the device's own memory, of the length it reports.
        let map = unsafe {
            let ptr = libc::mmap(
                std::ptr::null_mut(),
                smem_len,
                libc::PROT_READ | libc::PROT_WRITE,
                libc::MAP_SHARED,
                file.as_raw_fd(),
                0,
            );
            (smem_len > 0 && ptr != libc::MAP_FAILED).then(|| Mapping { ptr: ptr.cast(), len: smem_len })
        };
        let spi = fix.starts_with(b"fb_"); // the driver's name comes first
        Ok(Fbdev { file, width, height, bpp, line, offset, map, turn: 0, spi })
    }

    pub fn depth16(&self) -> bool {
        self.bpp == 16
    }

    /// Copies the changed parts of the picture to the panel, turned as it is mounted.
    fn present(&mut self, pixels: &Pixels, width: u32, rects: &[(u32, u32, u32, u32)]) {
        use std::os::unix::fs::FileExt;
        let bytes = (self.bpp / 8) as usize;
        let count = match pixels {
            Pixels::Rgb565(px) => px.len(),
            Pixels::Rgb888(px) => px.len(),
        };
        let mut row = Vec::with_capacity(self.width as usize * bytes);
        for &rect in rects {
            let part = turned(rect, width, count as u32 / width.max(1), self.turn);
            for yy in part.y..(part.y + part.h).min(self.height) {
                row.clear();
                let from = part.start + (yy - part.y) as isize * part.down;
                let along = (0..part.w.min(self.width.saturating_sub(part.x)) as isize)
                    .map(|i| (from + i * part.right) as usize);
                match pixels {
                    Pixels::Rgb565(px) if self.bpp == 16 => along.for_each(|i| row.extend(px[i].0.to_ne_bytes())),
                    Pixels::Rgb888(px) if self.bpp == 32 => {
                        along.for_each(|i| row.extend(u32::from_be_bytes([0, px[i].r, px[i].g, px[i].b]).to_ne_bytes()))
                    }
                    _ => return,
                }
                let at = self.offset + yy as u64 * self.line as u64 + part.x as u64 * bytes as u64;
                match &self.map {
                    Some(m) if at as usize + row.len() <= m.len => {
                        // SAFETY: the range was just checked against the mapping's length, and this
                        // thread is the only one that writes it.
                        let there = unsafe { std::slice::from_raw_parts_mut(m.ptr.add(at as usize), row.len()) };
                        // A row left alone is a row fbtft need not send: a scene is drawn whole every
                        // frame, but often only part of it moved. (Other displays have no such cost,
                        // and their memory may be slow to read back.)
                        if !self.spi || *there != row[..] {
                            there.copy_from_slice(&row);
                        }
                    }
                    _ => {
                        let _ = self.file.write_at(&row, at);
                    }
                }
            }
        }
    }

    /// Switches the panel off or on (fbtft turns its backlight pin off with it).
    pub fn blank(&self, off: bool) -> bool {
        use std::os::unix::io::AsRawFd;
        // SAFETY: FBIOBLANK takes an integer argument.
        unsafe { libc::ioctl(self.file.as_raw_fd(), FBIOBLANK as _, if off { 4 as libc::c_ulong } else { 0 }) == 0 }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Every turn, a piece at a time, against the plain definition of turning a picture.
    #[test]
    fn a_turned_panel_shows_the_whole_picture_whatever_part_changed() {
        let (w, h) = (5u32, 3u32);
        for turn in [0, 90, 180, 270] {
            let (pw, ph) = if turn % 180 == 0 { (w, h) } else { (h, w) };
            let mut panel = vec![-1isize; (pw * ph) as usize];
            for rect in [(0, 0, 2, 3), (2, 0, 3, 1), (2, 1, 9, 9), (7, 0, 1, 1)] {
                let p = turned(rect, w, h, turn);
                for yy in 0..p.h {
                    for xx in 0..p.w {
                        panel[((p.y + yy) * pw + p.x + xx) as usize] =
                            p.start + yy as isize * p.down + xx as isize * p.right;
                    }
                }
            }
            for y in 0..h {
                for x in 0..w {
                    let (px, py) = match turn {
                        90 => (h - 1 - y, x),
                        180 => (w - 1 - x, h - 1 - y),
                        270 => (y, w - 1 - x),
                        _ => (x, y),
                    };
                    assert_eq!(panel[(py * pw + px) as usize], (y * w + x) as isize, "{turn}: {x},{y}");
                }
            }
        }
    }

    #[test]
    fn a_scale_for_every_display() {
        for (w, h, scale) in [(320, 240, 1.0), (800, 480, 1.0), (720, 1280, 2.0), (1024, 600, 1.5), (1920, 1080, 3.0)] {
            assert_eq!(scale_for(w, h), scale, "{w}x{h}");
        }
    }

    #[test]
    fn the_panel_by_its_driver() {
        let root = std::env::temp_dir().join(format!("lantern-fb-{}", std::process::id()));
        let fb = |n: u32, name: &str| {
            std::fs::create_dir_all(root.join(format!("fb{n}"))).unwrap();
            std::fs::write(root.join(format!("fb{n}/name")), format!("{name}\n")).unwrap();
        };
        // A Pi with only the SPI panel (as this desk has it): the panel is fb0.
        fb(0, "fb_ili9341");
        assert_eq!(find_fb("", &root).as_deref(), Some("/dev/fb0"));
        // With HDMI as fb0, the SPI panel beside it.
        fb(0, "vc4drmfb");
        fb(1, "fb_ili9341");
        assert_eq!(find_fb("", &root).as_deref(), Some("/dev/fb1"));
        assert_eq!(find_fb("auto", &root).as_deref(), Some("/dev/fb1"));
        assert_eq!(find_fb("vc4drmfb", &root).as_deref(), Some("/dev/fb0"));
        assert_eq!(find_fb("/dev/fb7", &root).as_deref(), Some("/dev/fb7"));
        assert_eq!(find_fb("fb_st7789v", &root), None);
        std::fs::remove_dir_all(&root).ok();
        assert_eq!(find_fb("", &root), None);
    }
}
