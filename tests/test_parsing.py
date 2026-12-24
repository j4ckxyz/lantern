"""MEDIA tags, link safety and what gets read aloud: the pure functions."""

from __future__ import annotations

import pytest

from lantern import links, media
from lantern.reading import Reading, speakable


def test_media_tags_are_taken_out_of_the_text():
    paths, text = media.extract("Here you go.\n\nMEDIA:/home/h/.hermes/cache/images/a.png\n**MEDIA:/tmp/report.pdf**")
    assert paths == [("/home/h/.hermes/cache/images/a.png", False), ("/tmp/report.pdf", False)]
    assert text == "Here you go."


def test_examples_in_code_and_quotes_stay_text():
    reply = "Use it like this: `MEDIA:/x/example.png`\n\n```\nMEDIA:/x/in-a-block.png\n```\n> MEDIA:/x/quoted.png"
    paths, text = media.extract(reply)
    assert paths == []
    assert "MEDIA:/x/example.png" in text and "MEDIA:/x/in-a-block.png" in text


def test_voice_marks_audio_only():
    paths, text = media.extract("[[audio_as_voice]]\nMEDIA:/c/tts.mp3\nMEDIA:/c/pic.png")
    assert paths == [("/c/tts.mp3", True), ("/c/pic.png", False)]
    assert text == ""


def test_unknown_extensions_stay_visible_and_duplicates_count_once():
    paths, text = media.extract("MEDIA:/a/run.log\nMEDIA:/a/b.csv\nagain: MEDIA:/a/b.csv")
    assert paths == [("/a/b.csv", False)]
    assert "MEDIA:/a/run.log" in text


def test_markdown_pictures_of_files_on_the_hermes_host_are_delivered():
    reply = ("Here it is:\n\n![a red fox](/home/h/.hermes/cache/images/fox.png)\n\nAnd ![b](file:///tmp/b.JPG \"t\"), "
             "the web one ![w](https://example.com/w.png) stays, as do `![x](/tmp/x.png)`, a PDF ![d](/tmp/d.pdf) "
             "and a relative ![r](pics/r.png).")
    paths, text = media.extract(reply)
    assert paths == [("/home/h/.hermes/cache/images/fox.png", False), ("/tmp/b.JPG", False)]
    assert "fox" not in text and "/tmp/b.JPG" not in text
    assert "![w](https://example.com/w.png)" in text and "`![x](/tmp/x.png)`" in text
    assert "![d](/tmp/d.pdf)" in text and "![r](pics/r.png)" in text
    # A path given both ways is one picture.
    paths, text = media.extract("MEDIA:/tmp/a.png\n![a](/tmp/a.png)")
    assert paths == [("/tmp/a.png", False)] and text == ""
    # Quoted, it is an example.
    assert media.extract("> ![q](/tmp/q.png)")[0] == []


def test_a_tag_being_streamed_never_flashes():
    assert media.displayable("Here it is.\nMEDIA:/home/h/.her") == "Here it is."
    assert media.displayable("Here it is.\nME") == "Here it is."
    assert media.displayable("Media coverage was good") == "Media coverage was good"
    assert media.displayable("Done [[audio_as") == "Done"


def test_media_kinds():
    assert media.kind_of("a.PNG") == "image" and media.kind_of("b.opus") == "audio" and media.kind_of("c.zip") == "file"


@pytest.mark.parametrize("url", [
    "http://127.0.0.1/", "http://localhost:8080/", "http://10.0.0.5/", "http://192.168.1.1/",
    "http://169.254.169.254/latest/meta-data", "http://100.101.102.103/", "http://[fd7a:115c:a1e0::1]/",
    "http://[::1]/", "file:///etc/passwd", "ftp://example.com/", "http://user:pw@example.com/",
    "http://example.com:22/",
])
def test_private_and_odd_addresses_are_never_fetched(url):
    with pytest.raises(links.Blocked):
        links.check_url(url)
        links._resolve(*links.check_url(url)[1:3])


def test_public_addresses_are_allowed():
    assert links.check_url("https://www.raspberrypi.com/products/?a=1")[1] == "www.raspberrypi.com"
    assert links._public("93.184.215.14") and not links._public("100.64.0.1") and not links._public("::ffff:10.0.0.1")


def test_a_page_becomes_a_preview():
    page = b"""<html><head><meta charset="utf-8"><title>Ignored</title>
    <meta property="og:title" content="Touch Display 2 &amp; more">
    <meta name="description" content="A 5&quot; screen.">
    <meta property="og:image" content="/img/hero.jpg"><link rel="icon" href="/fav.png"></head></html>"""
    preview = links.parse_page("https://www.raspberrypi.com/products/x/", page, "text/html")
    assert preview["title"] == "Touch Display 2 & more"
    assert preview["description"] == 'A 5" screen.'
    assert preview["site"] == "raspberrypi.com"
    assert preview["image"] == "/proxy/image?url=https%3A%2F%2Fwww.raspberrypi.com%2Fimg%2Fhero.jpg"
    assert preview["favicon"].endswith("fav.png")


def test_a_picture_link_to_a_private_address_is_not_proxied():
    assert links.proxied("http://192.168.1.10/cam.jpg") is None


def test_speech_leaves_out_code_and_addresses():
    text = speakable("## Plan\n\n- **Buy** milk, see [the list](https://x.example/l)\n\n```py\nprint(1)\n```\nhttps://a.example")
    assert "print" not in text and "https" not in text and "#" not in text and "*" not in text
    assert "Buy milk, see the list" in text


def test_brackets_become_a_pause_a_voice_can_say():
    assert speakable("Rain (light) till four.") == "Rain, light, till four."
    assert speakable("It is 12 degrees (feels like 9).") == "It is 12 degrees, feels like 9."
    assert speakable("(Quietly) yes, call main() [sic]") == "Quietly, yes, call main, sic"


def test_quotes_tables_and_names_read_naturally():
    assert speakable("> Tip: run this_week") == "Tip: run this week"
    assert speakable("| Day | Event |\n|---|---|\n| Tue | Dentist |").split() == ["Day", "Event", "Tue", "Dentist"]


def _said(*texts, end=None):
    """What a Reading says after each of ``texts``, the reply as it grows, then the whole of it."""
    r = Reading("a1")
    out = []
    for text, whole in [(t, False) for t in texts] + ([(end, True)] if end is not None else []):
        before = len(r.said)
        r.write(text, whole)
        out.append("".join(r.said[before:]).strip())
    return out


def test_a_reply_is_read_out_a_sentence_at_a_time():
    assert _said("It's", "It's dry. ", "It's dry. Take", end="It's dry. Take a coat!") == ["", "It's dry.", "", "Take a coat!"]
    # A number, a list's marker, an aside, a link and code are never cut in two.
    assert _said("It is 3.5 now", "1. ", "1. Milk\n", "Yes (I think. ", "See [the. ") == ["", "", "1. Milk", "", ""]
    code = "Try this:\n```py\nprint(1). \nx = 2\n"
    assert _said(code, end=code + "```\nThen run it.") == ["Try this:", "The code is on the screen.\nThen run it."]


def test_words_hermes_replaces_are_not_said_twice():
    r = Reading("a1")
    r.write("One moment. Let me")
    r.write("Something else entirely.", whole=True)
    r.write("Here it is.", whole=True)  # the next part of the same reply
    r.finish()
    r.write("Too late.", whole=True)
    assert "".join(r.said).split("\n") == ["One moment. Here it is.", ""]
