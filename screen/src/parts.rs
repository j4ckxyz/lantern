// SPDX-License-Identifier: GPL-3.0-only
//! Custom widgets: the parts Hermes lays one out from, already checked and filled in by the
//! service (src/lantern/parts.py), turned into what ui/widget-parts.slint draws. Each part has one
//! fixed drawing, and one this screen does not know is left out: nothing here runs, fetches or
//! opens anything.

use crate::{PartCell, PartData, PartItem, PartRow};
use serde_json::Value;
use slint::{Image, Model, ModelRc, Rgba8Pixel, SharedPixelBuffer, SharedString, VecModel};

/// Where parts are drawn: the small panel or a roomy one, and how wide the card is inside.
#[derive(Clone, Copy)]
pub struct Space {
    pub mini: bool,
    pub width: f32,
    /// A widget with the screen to itself: how large, 1 being the small panel's. 0 for a card.
    pub big: f32,
    /// On a page: shorter charts, so that everything fits.
    pub tight: bool,
    /// Room to spare, for each button and slider to be taller by.
    pub grow: f32,
}

impl Space {
    /// The size of captions, units and labels.
    pub fn meta(&self) -> f32 {
        match (self.big > 0.0, self.mini) {
            (true, _) => 14.0 * self.big,
            (false, true) => 11.0,
            (false, false) => 12.0,
        }
    }
}

const COLUMN_GAP: f32 = 8.0;
/// Pictures are drawn at a whole number of pixels a cell, up to this tall.
const PICTURE: f32 = 64.0;

/// An icon's outline on a 24 by 24 grid, drawn with a round 2 px line. The names are parts.py's.
pub fn icon_path(name: &str) -> Option<&'static str> {
    Some(match name {
        "alert" => "M12 3 L22 20 L2 20 Z M12 10 L12 14 M12 17 L12 17.1",
        "battery" => "M2 7 L18 7 L18 17 L2 17 Z M22 11 L22 13 M6 11 L6 13 M10 11 L10 13",
        "bell" => "M6 17 L6 10 A6 6 0 0 1 18 10 L18 17 L20 17 L4 17 M10 21 L14 21",
        "bin" => "M3 6 L21 6 M8 6 L8 3 L16 3 L16 6 M5 6 L6 21 L18 21 L19 6 M10 11 L10 16 M14 11 L14 16",
        "bolt" => "M13 2 L4 14 L11 14 L10 22 L20 10 L13 10 Z",
        "book" => "M12 6 L12 21 M12 6 L3 4 L3 19 L12 21 L21 19 L21 4 Z",
        "calendar" => "M3 5 L21 5 L21 21 L3 21 Z M3 10 L21 10 M8 2 L8 6 M16 2 L16 6",
        "car" => "M3 17 L3 12 L6 6 L18 6 L21 12 L21 17 Z M3 12 L21 12 M6 17 L6 20 M18 17 L18 20",
        "chart" => "M3 3 L3 21 L21 21 M8 17 L8 12 M13 17 L13 7 M18 17 L18 10",
        "check" => "M4 13 L9 18 L20 6",
        "clock" => "M3 12 A9 9 0 1 1 21 12 A9 9 0 1 1 3 12 M12 7 L12 12 L16 14",
        "cloud" => "M7 19 A5 5 0 0 1 7 9 A6 6 0 0 1 18 11 A4 4 0 0 1 18 19 Z",
        "cpu" => "M6 6 L18 6 L18 18 L6 18 Z M10 10 L14 10 L14 14 L10 14 Z M9 2 L9 6 M15 2 L15 6 M9 18 L9 22 M15 18 L15 22 M2 9 L6 9 M2 15 L6 15 M18 9 L22 9 M18 15 L22 15",
        "cross" => "M6 6 L18 18 M18 6 L6 18",
        "disk" => "M3 5 L21 5 L21 19 L3 19 Z M3 13 L21 13 M7 16 L7.1 16 M11 16 L11.1 16",
        "drop" => "M12 3 L17.5 11 A7 7 0 1 1 6.5 11 Z",
        "heart" => "M12 21 L4 13 A5 5 0 0 1 12 6 A5 5 0 0 1 20 13 Z",
        "home" => "M3 11 L12 3 L21 11 M5 9 L5 21 L19 21 L19 9 M10 21 L10 14 L14 14 L14 21",
        "info" => "M3 12 A9 9 0 1 1 21 12 A9 9 0 1 1 3 12 M12 11 L12 16 M12 8 L12 8.1",
        "mail" => "M2 5 L22 5 L22 19 L2 19 Z M2 6 L12 13 L22 6",
        "memory" => "M2 7 L22 7 L22 16 L2 16 Z M7 10 L7 13 M12 10 L12 13 M17 10 L17 13 M6 16 L6 19 M12 16 L12 19 M18 16 L18 19",
        "moon" => "M20 14 A8.5 8.5 0 1 1 10 4 A7 7 0 0 0 20 14 Z",
        "music" => "M9 18 L9 5 L20 3 L20 16 M3 18 A3 3 0 1 1 9 18 A3 3 0 1 1 3 18 M14 16 A3 3 0 1 1 20 16 A3 3 0 1 1 14 16",
        "parcel" => "M3 7 L12 2 L21 7 L21 17 L12 22 L3 17 Z M3 7 L12 12 L21 7 M12 12 L12 22",
        "person" => "M8 7 A4 4 0 1 1 16 7 A4 4 0 1 1 8 7 M4 21 A8 7 0 0 1 20 21",
        "pin" => "M12 22 L6 13 A7 7 0 1 1 18 13 Z M10 9 A2 2 0 1 1 14 9 A2 2 0 1 1 10 9",
        "rain" => "M7 15 A5 5 0 0 1 7 5 A6 6 0 0 1 18 7 A4 4 0 0 1 18 15 Z M8 18 L7 21 M13 18 L12 21 M18 18 L17 21",
        "snow" => "M12 2 L12 22 M3.3 7 L20.7 17 M20.7 7 L3.3 17",
        "star" => "M12 2 L15 9 L22 9.5 L16.7 14.2 L18.5 21.5 L12 17.5 L5.5 21.5 L7.3 14.2 L2 9.5 L9 9 Z",
        "sun" => "M8 12 A4 4 0 1 1 16 12 A4 4 0 1 1 8 12 M12 2 L12 4 M12 20 L12 22 M2 12 L4 12 M20 12 L22 12 M5 5 L6.4 6.4 M17.6 17.6 L19 19 M5 19 L6.4 17.6 M17.6 6.4 L19 5",
        "thermometer" => "M9 14 L9 5 A3 3 0 0 1 15 5 L15 14 A5 5 0 1 1 9 14 Z M12 9 L12 17",
        "train" => "M5 3 L19 3 L19 17 L5 17 Z M5 11 L19 11 M8 14 L8.1 14 M16 14 L16.1 14 M8 17 L5 22 M16 17 L19 22",
        "bulb" => "M9 18 L15 18 M10 21 L14 21 M9 18 L9 15 A7 7 0 1 1 15 15 L15 18",
        "chat" => "M4 4 L20 4 L20 16 L11 16 L6 20 L6 16 L4 16 Z M8 8.5 L16 8.5 M8 12 L13 12",
        "minus" => "M5 12 L19 12",
        "play" => "M7 4 L20 12 L7 20 Z",
        "plus" => "M12 5 L12 19 M5 12 L19 12",
        "power" => "M12 3 L12 12 M7 6 A8 8 0 1 0 17 6",
        "sliders" => "M3 7 L13 7 M19 7 L21 7 M3 17 L5 17 M11 17 L21 17 M13 7 A3 3 0 1 1 19 7 A3 3 0 1 1 13 7 M5 17 A3 3 0 1 1 11 17 A3 3 0 1 1 5 17",
        "wifi" => "M2 9 A15 15 0 0 1 22 9 M5.5 13 A10 10 0 0 1 18.5 13 M9 16.5 A5 5 0 0 1 15 16.5 M12 20 L12 20.1",
        _ => return None,
    })
}

fn words(p: &Value, key: &str) -> SharedString {
    p.get(key).and_then(Value::as_str).unwrap_or("").into()
}

/// About how wide words are, in logical pixels, at a size of type.
fn wide(text: &str, size: f32) -> f32 {
    text.chars()
        .map(|c| {
            if c >= '\u{1100}' {
                1.0
            } else if "il.,:;'|! ".contains(c) {
                0.32
            } else {
                0.6
            }
        })
        .sum::<f32>()
        * size
}

fn lines(text: &str, size: f32, width: f32) -> f32 {
    if !text.trim().contains(char::is_whitespace) {
        return 1.0; // one word ends in "…" rather than breaking
    }
    // A little over, as words do not break anywhere.
    (wide(text, size) * 1.08 / width.max(1.0)).ceil().max(1.0)
}

/// A part with its size and its height worked out, or None for one this screen cannot draw.
fn part(p: &Value, s: Space) -> Option<PartData> {
    let kind = p.get("type").and_then(Value::as_str)?;
    let meta = s.meta();
    let big = s.big > 0.0;
    let mut out = PartData {
        kind: kind.into(),
        tone: words(p, "tone"),
        caption: words(p, "caption"),
        icon: p.get("icon").and_then(Value::as_str).and_then(icon_path).unwrap_or("").into(),
        ..Default::default()
    };
    let caption = if out.caption.is_empty() { 0.0 } else { lines(&out.caption, meta, s.width).min(2.0) * meta * 1.25 };
    match kind {
        "text" => {
            out.text = words(p, "text");
            let size = match (p.get("size").and_then(Value::as_str), s.mini) {
                (Some("small"), _) if big => meta,
                (Some("large"), _) if big => 22.0 * s.big,
                _ if big => 15.0 * s.big,
                (Some("small"), true) => 11.0,
                (Some("small"), false) => 12.0,
                (Some("large"), true) => 16.0,
                (Some("large"), false) => 20.0,
                (_, true) => 13.0,
                (_, false) => 15.0,
            };
            let icon = if out.icon.is_empty() { 0.0 } else { size + 6.0 };
            out.lines = lines(&out.text, size, s.width - icon).min(4.0) as i32;
            out.size = size;
            out.height = out.lines as f32 * (size * 1.25).ceil();
        }
        "stat" => {
            out.text = words(p, "value");
            out.unit = words(p, "unit");
            out.trend = match p.get("trend").and_then(Value::as_str) {
                Some("up") => "↗",
                Some("down") => "↘",
                Some("flat") => "→",
                _ => "",
            }
            .into();
            // The largest size its value fits on one line at.
            let large = [54.0, 46.0, 38.0, 30.0, 24.0, 18.0].map(|n| n * s.big);
            let sizes: &[f32] = if big {
                &large
            } else if s.mini {
                &[20.0, 17.0, 15.0, 13.0, 11.0]
            } else {
                &[28.0, 24.0, 20.0, 16.0, 13.0]
            };
            let extra = if out.unit.is_empty() { 0.0 } else { wide(&out.unit, meta) + 4.0 }
                + if out.trend.is_empty() { 0.0 } else { 16.0_f32.max(26.0 * s.big) };
            let fits = |size: &&f32| {
                let icon = if out.icon.is_empty() { 0.0 } else { (*size * 0.8).max(13.0) + 5.0 };
                wide(&out.text, **size) * 1.1 + extra + icon <= s.width
            };
            out.size = *sizes.iter().find(fits).unwrap_or(&sizes[sizes.len() - 1]);
            out.height = (out.size * 1.22).ceil() + caption;
        }
        "progress" => {
            out.value = p.get("value").and_then(Value::as_f64).unwrap_or(0.0).clamp(0.0, 1.0) as f32;
            out.text = words(p, "label");
            out.unit = words(p, "note");
            let label = if out.text.is_empty() && out.unit.is_empty() { 0.0 } else { (meta * 1.25_f32).ceil() + 3.0 };
            out.height = label + if big { 10.0 * s.big } else { 6.0 };
        }
        "chart" => {
            let points: Vec<f32> = p
                .get("points")
                .and_then(Value::as_array)?
                .iter()
                .filter_map(|v| v.as_f64().map(|f| f.clamp(0.0, 1.0) as f32))
                .take(48)
                .collect();
            out.bars = p.get("kind").and_then(Value::as_str) == Some("bars");
            out.points = ModelRc::new(VecModel::from(points));
            out.size = if big {
                (if s.tight { 32.0 } else { 50.0 }) * s.big
            } else if s.mini {
                30.0
            } else {
                44.0
            };
            out.height = out.size + if caption > 0.0 { caption + 2.0 } else { 0.0 };
        }
        "list" => {
            let items: Vec<PartItem> = p
                .get("items")
                .and_then(Value::as_array)?
                .iter()
                .take(6)
                .map(|i| PartItem { text: words(i, "text"), detail: words(i, "detail"), meta: words(i, "meta") })
                .collect();
            if items.is_empty() {
                return part(
                    &serde_json::json!({"type": "text", "text": words(p, "empty").as_str(), "tone": "muted"}),
                    s,
                );
            }
            out.height = items.len() as f32 * line_height(s);
            out.items = ModelRc::new(VecModel::from(items));
        }
        "pixels" => {
            let (image, cols, rows) = picture(p)?;
            let tall = if big { 120.0 * s.big } else { PICTURE };
            let scale = (tall / rows as f32).min(s.width / cols as f32).floor().clamp(1.0, 8.0);
            out.image = image;
            out.size = cols as f32 * scale;
            out.height = rows as f32 * scale;
        }
        "divider" => out.height = 5.0,
        "button" => {
            out.text = words(p, "label");
            out.control = p.get("control").and_then(Value::as_i64)? as i32;
            out.on = p.get("on").and_then(Value::as_bool) == Some(true);
            let icon = if out.icon.is_empty() { 0.0 } else { 26.0 };
            out.size = 15.0 * s.big.max(1.0) * if big { s.big.clamp(0.87, 1.0) } else { 1.0 };
            while out.size > 10.0 && wide(&out.text, out.size) + icon + 20.0 > s.width {
                out.size -= 1.0;
            }
            out.height = control_height(s);
        }
        "slider" => {
            let number = |k: &str, or: f64| p.get(k).and_then(Value::as_f64).unwrap_or(or);
            let (min, max, value) = (number("min", 0.0), number("max", 100.0), number("value", 0.0));
            out.text = words(p, "label");
            out.unit = crate::applet::reading(value, min, max, words(p, "unit").as_str()).into();
            out.control = p.get("control").and_then(Value::as_i64)? as i32;
            out.value = ((value - min) / (max - min)).clamp(0.0, 1.0) as f32;
            out.size = control_height(s);
            out.height = out.size + (meta * 1.25).ceil() + 3.0;
        }
        _ => return None,
    }
    Some(out)
}

/// A button, or a slider's track: never too small for a finger on a resistive panel.
fn control_height(s: Space) -> f32 {
    (42.0 * s.big).max(32.0).round() + s.grow
}

/// The numbers of the controls among these rows.
pub fn controls(rows: &[PartRow]) -> Vec<usize> {
    let cells = rows.iter().flat_map(|r| r.cells.iter().collect::<Vec<_>>());
    let parts = cells.flat_map(|c| c.parts.iter().collect::<Vec<_>>());
    parts.filter(|p| p.kind == "button" || p.kind == "slider").map(|p| p.control as usize).collect()
}

/// How many of these rows have a control in them.
pub fn rows_of_controls(rows: &[PartRow]) -> usize {
    rows.iter().filter(|r| !controls(std::slice::from_ref(*r)).is_empty()).count()
}

/// One line of a list.
pub fn line_height(s: Space) -> f32 {
    if s.big > 0.0 {
        24.0 * s.big
    } else if s.mini {
        20.0
    } else {
        26.0
    }
}

/// A grid of palette colours as a picture, one pixel a cell. Checked here as well: a wrong one is
/// left out.
fn picture(p: &Value) -> Option<(Image, u32, u32)> {
    let side = |k: &str| p.get(k).and_then(Value::as_u64).filter(|n| (1..=64).contains(n)).map(|n| n as u32);
    let (cols, rows) = (side("cols")?, side("rows")?);
    let colours: Vec<[u8; 3]> = p
        .get("colours")?
        .as_array()?
        .iter()
        .map(|c| {
            let c = c.as_str()?.strip_prefix('#').filter(|c| c.len() == 6 && c.is_ascii())?;
            let channel = |i: usize| u8::from_str_radix(&c[i..i + 2], 16).ok();
            Some([channel(0)?, channel(2)?, channel(4)?])
        })
        .collect::<Option<_>>()?;
    let cells = p.get("cells")?.as_str()?.as_bytes();
    if cells.len() != (cols * rows) as usize {
        return None;
    }
    let mut pixels = SharedPixelBuffer::<Rgba8Pixel>::new(cols, rows);
    for (to, cell) in pixels.make_mut_slice().iter_mut().zip(cells) {
        let [r, g, b] = *colours.get((*cell as char).to_digit(16)? as usize)?;
        *to = Rgba8Pixel { r, g, b, a: 255 };
    }
    Some((Image::from_rgba8(pixels), cols, rows))
}

/// A widget's parts as rows of columns: one column for a part on its own.
pub fn rows(parts: &[Value], s: Space) -> Vec<PartRow> {
    let mut out = Vec::new();
    for p in parts.iter().take(6) {
        let columns: Vec<&[Value]> = match p.get("type").and_then(Value::as_str) {
            Some("columns") => p
                .get("columns")
                .and_then(Value::as_array)
                .map(|c| c.iter().take(3).filter_map(|c| c.as_array().map(Vec::as_slice)).collect())
                .unwrap_or_default(),
            _ => vec![std::slice::from_ref(p)],
        };
        let n = columns.len().max(1) as f32;
        let inside = Space { width: (s.width - COLUMN_GAP * (n - 1.0)) / n, ..s };
        let mut height: f32 = 0.0;
        let cells: Vec<PartCell> = columns
            .iter()
            .map(|c| {
                let parts: Vec<PartData> = c.iter().take(3).filter_map(|p| part(p, inside)).collect();
                height = height.max(stacked(parts.iter().map(|p| p.height), s));
                PartCell { parts: ModelRc::new(VecModel::from(parts)) }
            })
            .collect();
        if height > 0.0 {
            out.push(PartRow { cells: ModelRc::new(VecModel::from(cells)), height });
        }
    }
    out
}

/// Between parts, down a card.
fn gap(s: Space) -> f32 {
    if s.mini {
        4.0
    } else {
        7.0
    }
}

fn stacked(heights: impl Iterator<Item = f32>, s: Space) -> f32 {
    let (mut total, mut n) = (0.0, 0);
    for h in heights {
        total += h;
        n += 1;
    }
    total + gap(s) * (n as f32 - 1.0).max(0.0)
}

pub fn height(rows: &[PartRow], s: Space) -> f32 {
    stacked(rows.iter().map(|r| r.height), s)
}

/// Drops lines of a list at the end, then whole parts, until the rest fits. True if any went.
pub fn trim(rows: &mut Vec<PartRow>, room: f32, s: Space) -> bool {
    let mut cut = false;
    while height(rows, s) > room {
        let Some(last) = rows.last_mut() else { break };
        let list = last.cells.row_data(0).and_then(|c| c.parts.row_data(0)).filter(|p| p.items.row_count() > 1);
        if let Some(mut list) = list {
            let keep = list.items.row_count() - 1;
            list.items = ModelRc::new(VecModel::from(list.items.iter().take(keep).collect::<Vec<_>>()));
            list.height = keep as f32 * line_height(s);
            *last = PartRow {
                height: list.height,
                cells: ModelRc::new(VecModel::from(vec![PartCell { parts: ModelRc::new(VecModel::from(vec![list])) }])),
            };
        } else if rows.len() > 1 {
            rows.pop();
        } else {
            return true; // one part alone, taller than the screen: shown as far as it goes
        }
        cut = true;
    }
    cut
}

/// A line chart as path commands, for a chart `width` by `height`.
pub fn line(points: &ModelRc<f32>, width: f32, height: f32) -> SharedString {
    let n = points.row_count();
    if n < 2 || width <= 2.0 || height <= 2.0 {
        return SharedString::default();
    }
    let step = width / (n - 1) as f32;
    let mut out = String::with_capacity(n * 14);
    for (i, v) in points.iter().enumerate() {
        let (x, y) = (i as f32 * step, (1.0 - v) * height);
        out.push_str(&format!("{}{x:.1} {y:.1} ", if i == 0 { 'M' } else { 'L' }));
    }
    out.into()
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    const S: Space = Space { mini: true, width: 136.0, big: 0.0, tight: false, grow: 0.0 };

    fn all(v: Value) -> Vec<PartRow> {
        rows(v.as_array().unwrap(), S)
    }

    #[test]
    fn parts_it_does_not_know_and_broken_pictures_are_left_out() {
        assert!(all(
            json!([{"type": "script", "text": "x"}, {"type": "columns"}, {"type": "columns", "columns": [7]}, 3])
        )
        .is_empty());
        let art =
            |cells: &str| json!([{"type": "pixels", "cols": 2, "rows": 1, "colours": ["#ff0000"], "cells": cells}]);
        assert_eq!(all(art("00")).len(), 1);
        assert!(all(art("01")).is_empty() && all(art("0")).is_empty() && all(art("é")).is_empty());
    }

    #[test]
    fn a_long_value_gets_a_smaller_size_in_a_column() {
        let size = |v: Value| all(v)[0].cells.row_data(0).unwrap().parts.row_data(0).unwrap().size;
        let stat = json!({"type": "stat", "value": "5 h 57 min"});
        let lines = |t: &str| super::lines(t, 13.0, 40.0);
        assert!(lines("thermometer") == 1.0 && lines("a warm room") > 1.0);
        assert_eq!(size(json!([stat])), 20.0);
        assert!(size(json!([{"type": "columns", "columns": [[stat], [stat]]}])) < 15.0);
    }

    #[test]
    fn what_does_not_fit_goes_from_the_end() {
        let items: Vec<Value> = (0..6).map(|i| json!({"text": format!("{i}")})).collect();
        let mut rows = all(json!([{"type": "stat", "value": "4"}, {"type": "list", "items": items}]));
        let before = height(&rows, S);
        assert!(!trim(&mut rows, before, S) && rows.len() == 2);
        assert!(trim(&mut rows, 75.0, S) && height(&rows, S) <= 75.0);
        assert_eq!(rows[1].cells.row_data(0).unwrap().parts.row_data(0).unwrap().items.row_count(), 2);
        assert!(trim(&mut rows, 30.0, S) && rows.len() == 1);
    }

    #[test]
    fn a_line_chart_stays_inside_its_box() {
        let points = ModelRc::new(VecModel::from(vec![0.0_f32, 1.0, 0.5]));
        assert_eq!(line(&points, 102.0, 32.0).as_str(), "M0.0 32.0 L51.0 0.0 L102.0 16.0 ");
        assert_eq!(line(&ModelRc::new(VecModel::from(vec![0.5_f32])), 102.0, 32.0).as_str(), "");
    }
}
