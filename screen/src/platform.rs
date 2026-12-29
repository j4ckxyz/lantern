// SPDX-License-Identifier: GPL-3.0-only
//! Lantern's own Slint platform: the event loop, frame pacing and the framebuffer.
//!
//! Slint's software renderer redraws only the dirty part of the window into a buffer kept here
//! (`RepaintBufferType::ReusedBuffer`) and says which part that was; only that part is copied
//! to the panel. On an SPI panel this is what makes small changes cost small writes.
//!
//! Outputs: memory (screenshots, tests, Hermes's `look_at_screen`), and a Linux framebuffer
//! (fbtft's, found by its driver's name). DRM (mipi-dbi-spi, the Touch Display 2) is designed in
//! docs/native-ui.md and not written yet.

use slint::platform::software_renderer::{MinimalSoftwareWindow, RepaintBufferType};
use slint::platform::{EventLoopProxy, Platform, WindowAdapter};
use slint::PlatformError;
use std::cell::{Cell, RefCell};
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

/// A colour as a 16-bit panel takes it, each part to the nearest it has.
fn rgb565(p: &slint::Rgb8Pixel) -> u16 {
    let part = |v: u8, most: u16| (v as u16 * most + 127) / 255;
    part(p.r, 31) << 11 | part(p.g, 63) << 5 | part(p.b, 31)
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
    /// Always in 8 bits a colour. Drawn in a 16-bit panel's own depth, everything half
    /// transparent is rounded down each time it is blended, and a fade turns green on the way.
    pub pixels: Vec<slint::Rgb8Pixel>,
    /// The panel has 16 bits a pixel.
    pub depth16: bool,
    pub sink: Sink,
    /// False while the screen sleeps: nothing is drawn or sent.
    pub drawing: bool,
    pub stats: Stats,
}

impl Frame {
    /// The frame as 8-bit RGB, exactly as the panel shows it (RGB565 expanded).
    pub fn rgb(&self) -> Vec<u8> {
        let mut out = Vec::with_capacity((self.width * self.height * 3) as usize);
        for p in &self.pixels {
            if self.depth16 {
                let v = rgb565(p);
                let (r, g, b) = ((v >> 11) & 31, (v >> 5) & 63, v & 31);
                out.extend_from_slice(&[
                    ((r << 3) | (r >> 2)) as u8,
                    ((g << 2) | (g >> 4)) as u8,
                    ((b << 3) | (b >> 2)) as u8,
                ]);
            } else {
                out.extend_from_slice(&[p.r, p.g, p.b]);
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
    /// Much of the screen has moved since it was last drawn whole.
    moved: Cell<bool>,
}

impl DeskPlatform {
    /// A platform drawing `width` by `height` physical pixels at `scale`, at most `fps` frames a second.
    pub fn new(width: u32, height: u32, scale: f32, depth16: bool, fps: u32, sink: Sink) -> Self {
        let window = MinimalSoftwareWindow::new(RepaintBufferType::ReusedBuffer);
        window.set_size(slint::PhysicalSize::new(width, height));
        window.dispatch_event(slint::platform::WindowEvent::ScaleFactorChanged { scale_factor: scale });
        let n = (width * height) as usize;
        let pixels = vec![slint::Rgb8Pixel { r: 0, g: 0, b: 0 }; n];
        let frame = Rc::new(RefCell::new(Frame {
            width,
            height,
            pixels,
            depth16,
            sink,
            drawing: true,
            stats: Stats::default(),
        }));
        FRAME.with(|f| *f.borrow_mut() = Some(frame.clone()));
        WINDOW.with(|w| *w.borrow_mut() = Some(window.clone()));
        DeskPlatform {
            window,
            start: Instant::now(),
            queue: Arc::new(Queue::default()),
            frame,
            interval: Duration::from_secs_f64(1.0 / fps.max(1) as f64),
            moved: Cell::new(false),
        }
    }

    fn draw(&self) -> bool {
        let mut frame = self.frame.borrow_mut();
        if !frame.drawing {
            return false;
        }
        let frame = &mut *frame;
        let width = frame.width as usize;
        // Where two of the parts Slint redraws overlap, it draws a path's soft edges twice, and an icon
        // is left looking bolder than it is. In passing nobody sees it; once a move is over, the
        // screen is drawn whole, once.
        let moving = self.window.has_active_animations();
        let whole = !moving && self.moved.replace(false);
        if whole {
            self.window.request_redraw();
        }
        self.window.draw_if_needed(|renderer| {
            let t = Instant::now();
            if whole {
                renderer.set_repaint_buffer_type(RepaintBufferType::NewBuffer);
            }
            let region = renderer.render(frame.pixels.as_mut_slice(), width);
            if whole {
                renderer.set_repaint_buffer_type(RepaintBufferType::ReusedBuffer);
            }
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
            if moving && rects.len() > 1 && dirty * 5 >= (frame.width * frame.height) as u64 {
                self.moved.set(true);
            }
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
            if last.elapsed() >= self.interval {
                slint::platform::update_timers_and_animations();
                // From the start of one frame to the start of the next, however long it takes to draw.
                let started = Instant::now();
                if self.draw() {
                    last = started;
                }
            }
            let wait = if self.window.has_active_animations() || self.moved.get() {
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

/// A Linux framebuffer (fbtft's, or any other).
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
        Ok(Fbdev { file, width, height, bpp, line, offset, map })
    }

    pub fn depth16(&self) -> bool {
        self.bpp == 16
    }

    fn present(&mut self, pixels: &[slint::Rgb8Pixel], width: u32, rects: &[(u32, u32, u32, u32)]) {
        use std::os::unix::fs::FileExt;
        let bytes = (self.bpp / 8) as usize;
        for &(x, y, w, h) in rects {
            let (x, w) = (x.min(self.width), w.min(self.width.saturating_sub(x)));
            let mut row = Vec::with_capacity(w as usize * bytes);
            for yy in y..(y + h).min(self.height) {
                row.clear();
                let start = (yy * width + x) as usize;
                for p in &pixels[start..start + w as usize] {
                    if self.bpp == 16 {
                        row.extend_from_slice(&rgb565(p).to_ne_bytes());
                    } else {
                        row.extend_from_slice(&u32::from_be_bytes([0, p.r, p.g, p.b]).to_ne_bytes());
                    }
                }
                let at = self.offset + yy as u64 * self.line as u64 + (x as u64) * bytes as u64;
                match &self.map {
                    Some(m) if at as usize + row.len() <= m.len => {
                        // SAFETY: the range was just checked against the mapping's length.
                        unsafe { std::ptr::copy_nonoverlapping(row.as_ptr(), m.ptr.add(at as usize), row.len()) }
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

    #[test]
    fn colours_for_a_16_bit_panel() {
        let c = |r, g, b| rgb565(&slint::Rgb8Pixel { r, g, b });
        assert_eq!((c(0, 0, 0), c(255, 255, 255)), (0, 0xffff));
        // A colour the panel has stays as it is: what light.rs dithers for it is not changed.
        for v in 0..=31u16 {
            let up = (v << 3 | v >> 2) as u8;
            assert_eq!(c(up, 0, up), v << 11 | v);
        }
        // A grey stays as near to grey as it can be: green is never a whole step of red ahead.
        for v in 0..=255u8 {
            let p = c(v, v, v);
            let (r, g) = ((p >> 11) as f32 / 31.0, (p >> 5 & 63) as f32 / 63.0);
            assert!((r - g).abs() < 0.025, "{v}: {r} {g}");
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
