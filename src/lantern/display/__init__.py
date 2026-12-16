"""The small display: Lantern's conversation as text on a low-resolution panel.

A lightweight alternative to the desk's Chromium screen, for a Raspberry Pi with a small SPI,
HDMI or DSI panel and no desktop. It is pure Python with no new dependency, and draws straight
into the Linux framebuffer with bundled bitmap fonts.

    fonts.py    console (PSF) fonts, and the bundled Terminus Font sizes
    canvas.py   pixel formats, drawing, turning the picture, PNG
    outputs.py  the framebuffer, a PNG preview, memory
    text.py     Markdown made plain and wrapped to the screen's columns
    model.py    what the display knows, from the service's events
    painter.py  layout and drawing: header, conversation, status line, clock
    app.py      ``lantern display``: the connection to the service and the frame loop
    demo.py     sample screens, without the service
"""
