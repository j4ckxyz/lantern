"""Small pictures for the small display, drawn pixel by pixel for a 16-pixel line of Terminus.

Each is a list of rows, ``#`` for a lit pixel. They are drawn in one colour at whole-number
scales, so they stay as crisp as the font beside them. The large microphone on the voice screens
is drawn from shapes instead (``Painter._big_mic``), where curves matter more.
"""

from __future__ import annotations

from .canvas import Icon

MIC = Icon([
    "....####....",
    "...######...",
    "...######...",
    "...######...",
    "...######...",
    "#..######..#",
    "#..######..#",
    "#..######..#",
    "#...####...#",
    ".#........#.",
    "..########..",
    ".....##.....",
    ".....##.....",
    "...######...",
])

MIC_OFF = Icon([
    "#...####....",
    ".#.######...",
    "..#######...",
    "...######...",
    "...#.####...",
    "#..##.###..#",
    "#..###.##..#",
    "#..####.#..#",
    "#...####...#",
    ".#.......#..",
    "..######..#.",
    ".....##....#",
    ".....##.....",
    "...######...",
])

CHEVRON_LEFT = Icon([
    "...##",
    "..##.",
    ".##..",
    "##...",
    ".##..",
    "..##.",
    "...##",
])

CHEVRON_RIGHT = Icon([
    "##...",
    ".##..",
    "..##.",
    "...##",
    "..##.",
    ".##..",
    "##...",
])

CHECK = Icon([
    "..........##",
    ".........###",
    "........###.",
    "##.....###..",
    "###...###...",
    ".###.###....",
    "..#####.....",
    "...###......",
])

CROSS = Icon([
    "##....##",
    "###..###",
    ".######.",
    "..####..",
    "..####..",
    ".######.",
    "###..###",
    "##....##",
])

# What the agent sent, which this screen cannot show: a picture, a sound, a file.
PICTURE = Icon([
    "##########",
    "#........#",
    "#......#.#",
    "#........#",
    "#...#....#",
    "#..###.#.#",
    "#.#######.",
    "##########",
])

AUDIO = Icon([
    "...######",
    "...######",
    "...#....#",
    "...#....#",
    "...#....#",
    ".###..###",
    "####.####",
    "####.####",
    ".##...##.",
])

FILE = Icon([
    "#####...",
    "#...##..",
    "#...###.",
    "#......#",
    "#......#",
    "#......#",
    "#......#",
    "########",
])

MEDIA = {"image": PICTURE, "audio": AUDIO, "file": FILE}
