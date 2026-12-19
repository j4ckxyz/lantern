// SPDX-License-Identifier: GPL-3.0-only
//! Hermes's Markdown, as a closed set of blocks (rule 3: agent output is untrusted).
//!
//! pulldown-cmark parses the reply; what comes out is only ever one of [`Block`]'s kinds, so
//! nothing Hermes writes can add an element, run, or navigate. Each paragraph's inline styling
//! is written back out as Markdown that *we* control, with every other punctuation mark escaped,
//! for Slint's `StyledText`. Its parser accepts a few HTML tags (`<u>`, `<font>`); escaping means
//! Hermes's own markup only ever reaches it as text.

use pulldown_cmark::{CodeBlockKind, Event, HeadingLevel, Options, Parser, Tag, TagEnd};

#[derive(Debug, Clone, PartialEq)]
pub enum Block {
    /// A paragraph, as escaped inline Markdown for `StyledText`.
    Para(String),
    Heading(u8, String),
    Item {
        depth: u8,
        marker: String,
        text: String,
    },
    Quote(String),
    Code {
        lang: String,
        text: String,
    },
    Rule,
    Image {
        url: String,
        alt: String,
    },
}

/// Escapes every ASCII punctuation mark, so text is only ever text.
pub fn escape(text: &str) -> String {
    let mut out = String::with_capacity(text.len() + 8);
    for c in text.chars() {
        if c.is_ascii_punctuation() {
            out.push('\\');
        }
        out.push(c);
    }
    out
}

/// An inline code span that holds any text: a fence longer than any run of backticks in it.
fn code_span(text: &str) -> String {
    let mut longest = 0;
    let mut run = 0;
    for c in text.chars() {
        if c == '`' {
            run += 1;
            longest = longest.max(run);
        } else {
            run = 0;
        }
    }
    let fence = "`".repeat(longest + 1);
    let pad = if text.starts_with('`') || text.ends_with('`') { " " } else { "" };
    format!("{fence}{pad}{text}{pad}{fence}")
}

fn safe_link(url: &str) -> Option<String> {
    let lower = url.trim().to_ascii_lowercase();
    if !(lower.starts_with("https://") || lower.starts_with("http://") || lower.starts_with("mailto:")) {
        return None;
    }
    // Inside <...> only < > and line breaks matter; percent-encode them.
    Some(url.trim().replace('<', "%3C").replace('>', "%3E").replace(['\n', '\r'], ""))
}

/// Whether `url` is a picture on the web: an http or https address whose path ends as a picture
/// does, or on a host Hermes's image tools hand out. Hermes's own chat adapters send the same ones
/// as pictures (`gateway/platforms/base.py`, `_IMAGE_URL_MARKERS`).
fn picture_url(url: &str) -> bool {
    let lower = url.trim().to_ascii_lowercase();
    let Some(rest) = lower.strip_prefix("https://").or_else(|| lower.strip_prefix("http://")) else {
        return false;
    };
    if rest.is_empty() || rest.chars().any(|c| c.is_whitespace() || c == '<' || c == '>') {
        return false;
    }
    let host = rest.split(['/', '?', '#']).next().unwrap_or("");
    let path = rest.split(['?', '#']).next().unwrap_or("");
    [".png", ".jpg", ".jpeg", ".gif", ".webp"].iter().any(|e| path.ends_with(e))
        || ["fal.media", "fal-cdn", "replicate.delivery"].iter().any(|h| host.contains(h))
}

/// A line that is only a picture's address (`https://…/fox.png`, or the same in `<…>`) becomes
/// a picture, outside code: models often paste what an image tool gave them as it came.
fn pictures_from_addresses(markdown: &str) -> std::borrow::Cow<'_, str> {
    let mut fence: Option<(char, usize)> = None;
    let mut out = String::new();
    let mut changed = false;
    for line in markdown.split_inclusive('\n') {
        let body = line.trim_end_matches(['\n', '\r']);
        let trimmed = body.trim();
        let indent = body.len() - body.trim_start().len();
        if indent <= 3 {
            let mark = trimmed.chars().next().filter(|c| *c == '`' || *c == '~');
            if let Some(c) = mark {
                let run = trimmed.chars().take_while(|x| *x == c).count();
                if run >= 3 {
                    match fence {
                        None => fence = Some((c, run)),
                        Some((f, n)) if f == c && run >= n && trimmed.chars().all(|x| x == c) => fence = None,
                        _ => {}
                    }
                    out.push_str(line);
                    continue;
                }
            }
        }
        let url = trimmed.strip_prefix('<').and_then(|u| u.strip_suffix('>')).unwrap_or(trimmed);
        if fence.is_none() && indent <= 3 && picture_url(url) {
            out.push_str(&format!("![](<{}>)", url.replace('<', "%3C").replace('>', "%3E")));
            out.push_str(&line[body.len()..]);
            changed = true;
        } else {
            out.push_str(line);
        }
    }
    if changed {
        std::borrow::Cow::Owned(out)
    } else {
        std::borrow::Cow::Borrowed(markdown)
    }
}

/// An `<img src="…" alt="…">` tag's picture, when its address is on the web. Anything else in the
/// HTML stays text.
fn html_picture(html: &str) -> Option<(String, String)> {
    let t = html.trim();
    if !t.get(..4).is_some_and(|p| p.eq_ignore_ascii_case("<img")) || !t.ends_with('>') {
        return None;
    }
    let attr = |name: &str| -> Option<String> {
        let lower = t.to_ascii_lowercase();
        let mut from = 0;
        while let Some(i) = lower[from..].find(name) {
            let at = from + i;
            from = at + name.len();
            if !lower[..at].ends_with(|c: char| c.is_whitespace()) {
                continue;
            }
            let rest = t[from..].trim_start().strip_prefix('=')?.trim_start();
            let value = match rest.chars().next()? {
                q @ ('"' | '\'') => rest[1..].split(q).next()?,
                _ => rest.split(|c: char| c.is_whitespace() || c == '>').next()?.trim_end_matches('/'),
            };
            return Some(value.to_string());
        }
        None
    };
    let src = attr("src")?;
    let lower = src.to_ascii_lowercase();
    if !(lower.starts_with("https://") || lower.starts_with("http://")) || src.chars().any(char::is_whitespace) {
        return None;
    }
    Some((src, attr("alt").unwrap_or_default()))
}

#[derive(Default)]
struct Inline {
    out: String,
    /// The open links: whether each was kept (an http, https or mailto address).
    links: Vec<Option<String>>,
}

impl Inline {
    fn take(&mut self) -> String {
        self.links.clear();
        std::mem::take(&mut self.out).trim().to_string()
    }
}

struct ListState {
    next: Option<u64>,
}

/// Parses Hermes's Markdown into blocks.
pub fn parse(markdown: &str) -> Vec<Block> {
    let options = Options::ENABLE_TABLES | Options::ENABLE_STRIKETHROUGH | Options::ENABLE_TASKLISTS;
    let mut blocks = Vec::new();
    let mut inline = Inline::default();
    let mut lists: Vec<ListState> = Vec::new();
    let mut item_marker: Option<String> = None;
    let mut quote = 0usize;
    let mut heading: Option<u8> = None;
    let mut code: Option<(String, String)> = None;
    let mut image: Option<(String, String)> = None;
    let mut table: Option<Vec<Vec<String>>> = None;
    let mut cell = String::new();

    // Ends the text gathered so far as the block it belongs to.
    let flush = |inline: &mut Inline,
                 blocks: &mut Vec<Block>,
                 lists: &Vec<ListState>,
                 item_marker: &mut Option<String>,
                 quote: usize,
                 heading: Option<u8>| {
        let text = inline.take();
        if text.is_empty() {
            return;
        }
        if let Some(level) = heading {
            blocks.push(Block::Heading(level, text));
        } else if let Some(marker) = item_marker.take() {
            blocks.push(Block::Item { depth: lists.len().max(1) as u8, marker, text });
        } else if !lists.is_empty() {
            // A list item's second paragraph: indented, without a marker.
            blocks.push(Block::Item { depth: lists.len() as u8, marker: String::new(), text });
        } else if quote > 0 {
            blocks.push(Block::Quote(text));
        } else {
            blocks.push(Block::Para(text));
        }
    };

    let markdown = pictures_from_addresses(markdown);
    for event in Parser::new_ext(&markdown, options) {
        if let Some((_, alt)) = image.as_mut() {
            match &event {
                Event::End(TagEnd::Image) => {
                    let (url, alt) = image.take().unwrap();
                    blocks.push(Block::Image { url, alt });
                }
                Event::Text(t) | Event::Code(t) => alt.push_str(t),
                _ => {}
            }
            continue;
        }
        if let Some(rows) = table.as_mut() {
            match &event {
                Event::Start(Tag::TableRow) | Event::Start(Tag::TableHead) => rows.push(Vec::new()),
                Event::End(TagEnd::TableCell) => {
                    if let Some(row) = rows.last_mut() {
                        row.push(std::mem::take(&mut cell).trim().to_string());
                    }
                }
                Event::Text(t) | Event::Code(t) => cell.push_str(t),
                Event::End(TagEnd::Table) => {
                    let rows = table.take().unwrap();
                    blocks.push(Block::Code { lang: "table".into(), text: grid(&rows) });
                }
                _ => {}
            }
            continue;
        }
        if let Some((_, text)) = code.as_mut() {
            match &event {
                Event::Text(t) => text.push_str(t),
                Event::End(TagEnd::CodeBlock) => {
                    let (lang, text) = code.take().unwrap();
                    blocks.push(Block::Code { lang, text: text.trim_end_matches('\n').to_string() });
                }
                _ => {}
            }
            continue;
        }
        match event {
            Event::Start(Tag::Paragraph) => {}
            Event::End(TagEnd::Paragraph) => flush(&mut inline, &mut blocks, &lists, &mut item_marker, quote, heading),
            Event::Start(Tag::Heading { level, .. }) => {
                flush(&mut inline, &mut blocks, &lists, &mut item_marker, quote, None);
                heading = Some(match level {
                    HeadingLevel::H1 => 1,
                    HeadingLevel::H2 => 2,
                    HeadingLevel::H3 => 3,
                    _ => 4,
                });
            }
            Event::End(TagEnd::Heading(_)) => {
                flush(&mut inline, &mut blocks, &lists, &mut item_marker, quote, heading);
                heading = None;
            }
            Event::Start(Tag::BlockQuote(_)) => {
                flush(&mut inline, &mut blocks, &lists, &mut item_marker, quote, heading);
                quote += 1;
            }
            Event::End(TagEnd::BlockQuote(_)) => {
                flush(&mut inline, &mut blocks, &lists, &mut item_marker, quote, heading);
                quote = quote.saturating_sub(1);
            }
            Event::Start(Tag::List(start)) => {
                flush(&mut inline, &mut blocks, &lists, &mut item_marker, quote, heading);
                lists.push(ListState { next: start });
            }
            Event::End(TagEnd::List(_)) => {
                flush(&mut inline, &mut blocks, &lists, &mut item_marker, quote, heading);
                lists.pop();
            }
            Event::Start(Tag::Item) => {
                flush(&mut inline, &mut blocks, &lists, &mut item_marker, quote, heading);
                let marker = match lists.last_mut() {
                    Some(ListState { next: Some(n) }) => {
                        let m = format!("{n}.");
                        *n += 1;
                        m
                    }
                    _ => "•".to_string(),
                };
                item_marker = Some(marker);
            }
            Event::End(TagEnd::Item) => flush(&mut inline, &mut blocks, &lists, &mut item_marker, quote, heading),
            Event::TaskListMarker(done) => {
                item_marker = Some(if done { "☑".into() } else { "☐".into() });
            }
            Event::Start(Tag::CodeBlock(kind)) => {
                flush(&mut inline, &mut blocks, &lists, &mut item_marker, quote, heading);
                let lang = match kind {
                    CodeBlockKind::Fenced(lang) => lang.split_whitespace().next().unwrap_or("").to_string(),
                    CodeBlockKind::Indented => String::new(),
                };
                code = Some((lang, String::new()));
            }
            Event::Start(Tag::Table(_)) => {
                flush(&mut inline, &mut blocks, &lists, &mut item_marker, quote, heading);
                table = Some(Vec::new());
            }
            Event::Start(Tag::Image { dest_url, .. }) => {
                flush(&mut inline, &mut blocks, &lists, &mut item_marker, quote, heading);
                image = Some((dest_url.to_string(), String::new()));
            }
            Event::Rule => {
                flush(&mut inline, &mut blocks, &lists, &mut item_marker, quote, heading);
                blocks.push(Block::Rule);
            }
            Event::Start(Tag::Strong) => inline.out.push_str("**"),
            Event::End(TagEnd::Strong) => inline.out.push_str("**"),
            Event::Start(Tag::Emphasis) => inline.out.push('*'),
            Event::End(TagEnd::Emphasis) => inline.out.push('*'),
            Event::Start(Tag::Strikethrough) => inline.out.push_str("~~"),
            Event::End(TagEnd::Strikethrough) => inline.out.push_str("~~"),
            Event::Start(Tag::Link { dest_url, .. }) => {
                let kept = safe_link(&dest_url);
                if kept.is_some() {
                    inline.out.push('[');
                }
                inline.links.push(kept);
            }
            Event::End(TagEnd::Link) => {
                if let Some(Some(url)) = inline.links.pop() {
                    inline.out.push_str(&format!("](<{url}>)"));
                }
            }
            Event::Code(text) => inline.out.push_str(&code_span(&text)),
            Event::Text(text) => inline.out.push_str(&escape(&text)),
            // A picture's tag is a picture; any other raw HTML is shown as the text it is.
            Event::Html(text) | Event::InlineHtml(text) => match html_picture(&text) {
                Some((url, alt)) => {
                    flush(&mut inline, &mut blocks, &lists, &mut item_marker, quote, heading);
                    blocks.push(Block::Image { url, alt });
                }
                None => inline.out.push_str(&escape(&text)),
            },
            Event::SoftBreak => inline.out.push(' '),
            Event::HardBreak => inline.out.push_str("  \n"),
            Event::FootnoteReference(text) => inline.out.push_str(&escape(&format!("[{text}]"))),
            _ => {}
        }
    }
    flush(&mut inline, &mut blocks, &lists, &mut item_marker, quote, heading);
    blocks
}

/// A table as aligned columns of monospaced text: the small screen has no room for borders.
fn grid(rows: &[Vec<String>]) -> String {
    let columns = rows.iter().map(|r| r.len()).max().unwrap_or(0);
    let mut widths = vec![0usize; columns];
    for row in rows {
        for (i, cell) in row.iter().enumerate() {
            widths[i] = widths[i].max(cell.chars().count());
        }
    }
    rows.iter()
        .map(|row| {
            row.iter()
                .enumerate()
                .map(|(i, cell)| format!("{cell:<w$}", w = widths[i]))
                .collect::<Vec<_>>()
                .join("  ")
                .trim_end()
                .to_string()
        })
        .collect::<Vec<_>>()
        .join("\n")
}

/// The plain words of some inline Markdown we wrote: for measuring and for tests.
#[cfg(test)]
pub fn plain(inline: &str) -> String {
    let mut out = String::new();
    let mut chars = inline.chars().peekable();
    while let Some(c) = chars.next() {
        match c {
            '\\' => {
                if let Some(next) = chars.next() {
                    out.push(next);
                }
            }
            '*' | '`' | '~' => {}
            _ => out.push(c),
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn paragraphs_keep_their_styling() {
        let blocks = parse("Good morning. Two things: the **parents' evening** is at 18:00, and *rain*.");
        assert_eq!(blocks.len(), 1);
        let Block::Para(text) = &blocks[0] else { panic!("{blocks:?}") };
        assert!(text.contains("**parents\\' evening**"), "{text}");
        assert!(text.contains("*rain*"));
        assert!(text.contains("18\\:00"));
    }

    #[test]
    fn html_is_only_ever_text() {
        let blocks = parse("Hello <font color=\"red\">red</font> and <u>under</u>\n\n<script>alert(1)</script>");
        for b in &blocks {
            let text = match b {
                Block::Para(t) => t,
                other => panic!("unexpected block {other:?}"),
            };
            // Every < is escaped, so no tag reaches Slint's parser.
            let bytes = text.as_bytes();
            for (i, c) in bytes.iter().enumerate() {
                if *c == b'<' {
                    assert!(i > 0 && bytes[i - 1] == b'\\', "an unescaped < in {text}");
                }
            }
            assert!(text.contains("\\<font") || text.contains("\\<script"), "{text}");
        }
        // Slint's own parser accepts what we wrote, and sees no tags in it.
        for b in &blocks {
            if let Block::Para(t) = b {
                slint::StyledText::from_markdown(t).expect("escaped Markdown parses");
            }
        }
    }

    #[test]
    fn links_are_kept_only_for_web_and_mail() {
        let blocks =
            parse("[ok](https://example.com/a?b=c) and [bad](javascript:alert(1)) and [file](file:///etc/passwd)");
        let Block::Para(text) = &blocks[0] else { panic!() };
        assert!(text.contains("[ok](<https://example.com/a?b=c>)"), "{text}");
        assert!(!text.contains("javascript"), "{text}");
        assert!(!text.contains("file:"), "{text}");
        assert!(text.contains("bad") && text.contains("file"));
        slint::StyledText::from_markdown(text).expect("parses");
    }

    #[test]
    fn lists_headings_quotes_and_code() {
        let md = "## Your week\n\n1. **One**\n2. Two\n   - nested\n\n> quoted\n\n```python\nprint('hi')\n```\n\n---\n";
        let blocks = parse(md);
        assert_eq!(blocks[0], Block::Heading(2, "Your week".into()));
        assert_eq!(blocks[1], Block::Item { depth: 1, marker: "1.".into(), text: "**One**".into() });
        assert_eq!(blocks[2], Block::Item { depth: 1, marker: "2.".into(), text: "Two".into() });
        assert_eq!(blocks[3], Block::Item { depth: 2, marker: "•".into(), text: "nested".into() });
        assert_eq!(blocks[4], Block::Quote("quoted".into()));
        assert_eq!(blocks[5], Block::Code { lang: "python".into(), text: "print('hi')".into() });
        assert_eq!(blocks[6], Block::Rule);
    }

    #[test]
    fn tables_become_aligned_columns() {
        let blocks = parse("| Day | Event |\n|---|---|\n| Tue | Parents' evening |\n| Fri | Ferry |\n");
        let Block::Code { lang, text } = &blocks[0] else { panic!("{blocks:?}") };
        assert_eq!(lang, "table");
        assert_eq!(text, "Day  Event\nTue  Parents' evening\nFri  Ferry");
    }

    #[test]
    fn images_are_blocks_of_their_own() {
        let blocks = parse("Look: ![a garden](https://example.com/g.png) nice");
        assert_eq!(blocks[0], Block::Para("Look\\:".into()));
        assert_eq!(blocks[1], Block::Image { url: "https://example.com/g.png".into(), alt: "a garden".into() });
        assert_eq!(blocks[2], Block::Para("nice".into()));
    }

    #[test]
    fn addresses_of_pictures_on_their_own_line_are_pictures() {
        let md = "Here you go:\n\nhttps://v3.fal.media/files/abc/out\n\n<https://example.com/a/fox.PNG?w=2>\n\n\
                  See https://example.com/b.png inline.\n\nhttps://example.com/page\n\n```\nhttps://example.com/c.png\n```";
        let blocks = parse(md);
        assert_eq!(blocks[1], Block::Image { url: "https://v3.fal.media/files/abc/out".into(), alt: "".into() });
        assert_eq!(blocks[2], Block::Image { url: "https://example.com/a/fox.PNG?w=2".into(), alt: "".into() });
        assert!(matches!(&blocks[3], Block::Para(t) if t.contains("b\\.png")), "{blocks:?}");
        assert!(matches!(&blocks[4], Block::Para(_)), "{blocks:?}");
        assert_eq!(blocks[5], Block::Code { lang: "".into(), text: "https://example.com/c.png".into() });
        assert!(!picture_url("javascript:alert(1).png") && !picture_url("file:///etc/a.png"));
    }

    #[test]
    fn img_tags_are_pictures_and_other_html_stays_text() {
        let blocks =
            parse("Look <img src=\"https://example.com/g.png\" alt='a garden'/> there\n\n<img src=x onerror=alert(1)>");
        assert_eq!(blocks[0], Block::Para("Look".into()));
        assert_eq!(blocks[1], Block::Image { url: "https://example.com/g.png".into(), alt: "a garden".into() });
        assert_eq!(blocks[2], Block::Para("there".into()));
        assert!(matches!(&blocks[3], Block::Para(t) if t.contains("\\<img")), "{blocks:?}");
        assert_eq!(html_picture("<IMG SRC=https://e.com/a.jpg>"), Some(("https://e.com/a.jpg".into(), "".into())));
        assert_eq!(html_picture("<img data-src=\"https://e.com/a.jpg\">"), None);
    }

    #[test]
    fn code_spans_hold_backticks_and_markup() {
        let blocks = parse("Run `` a`b `` and `<b>x</b>`");
        let Block::Para(text) = &blocks[0] else { panic!() };
        assert!(text.contains("``a`b``"), "{text}");
        assert!(text.contains("`<b>x</b>`"), "{text}");
        slint::StyledText::from_markdown(text).expect("parses");
    }

    #[test]
    fn every_ascii_mark_survives_as_text() {
        let all: String = (0x21u8..0x7f).map(char::from).filter(|c| c.is_ascii_punctuation()).collect();
        let blocks = parse(&format!("x {all} y"));
        let Block::Para(text) = &blocks[0] else { panic!("{blocks:?}") };
        slint::StyledText::from_markdown(text).expect("parses");
        assert!(plain(text).contains(&all[..5]));
    }
}
