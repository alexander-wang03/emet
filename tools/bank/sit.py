#!/usr/bin/env python3
"""Run a bank sitting from the laptop, with quiet tones in the laptop's earbuds.

    python tools/bank/sit.py --test-tone [--say] [--say-spelling TEXT]
    python tools/bank/sit.py --say-test [--say-spelling TEXT]
    python tools/bank/sit.py --say-check [--say-ahead S] [--say-spelling TEXT]
    python tools/bank/sit.py tools/bank/plans/v1-sitting-1.json [--say [--say-ahead S] [--say-spelling TEXT]] [--again FILE_ID] [-- more record.py options]

It starts the prompter, tools/bank/record.py, on the reference body over
`ssh -t`, with this terminal passed straight through, so the screen and the
keys are the prompter's own. Over a second SSH connection it follows the
cue file the prompter writes (`record.py --cues`, a line at each count and
each NOW) and plays a soft tick at each 3, 2, 1 and a higher tone at each
NOW on the laptop's default output. Nothing plays on the Pi.

**Why tones.** In the first sitting, 2026-11-25, the terminal bell of
`record.py --bell` went unheard in the maintainer's headphones. A terminal
sounds BEL only when it is set to: VS Code's integrated terminal and mintty
can each be set to none, and which this laptop uses was not checked (no
~/.minttyrc and no bell setting in VS Code's settings.json, 2026-11-25, so
both run at their defaults, unverified). The laptop plays these tones
itself.

**Earbuds or headphones.** Through the laptop's speakers the tones are in
the recording. `--test-tone` plays the four tones once, so the volume can be
set before a sitting.

The tones are made in memory, short and at a low level with a fade at
each end, played by winsound with SND_MEMORY, which cannot set a volume, so
the level is in the samples. winsound is Windows only, as the laptop is.

**One wav for each thing heard (2026-12-15).** winsound plays one sound at
a time, and earbuds and many laptop outputs power down in silence and
swallow the start of the next sound; in the sitting of 2026-12-15 the lines
were clipped and no NOW tone was heard. So a take is one wav, played by
one call: a noise lead of LEAD_S at about -60 dBFS, its line, the ticks
that fall clear of the line, and the NOW tone (two rising notes, about 300
ms), placed so the NOW starts S seconds after the take's `say` cue on the
Pi's clock. Every other wav (a file's line, a place's, a confirmation, the
warning) begins with the same noise lead, and none starts while an earlier
one is due to be playing. `--say-check` plays a sample take twice and a new
place's line, about 30 s, through that path.

The cues travel by `tail -n0 -F` over SSH: on the Pi (GNU tail 9.7) lines
written a second apart reached the laptop a second apart to within 7 ms,
one at a time, and the remote tail ended when the local SSH did (laptop and
Pi, 2026-11-25).

While the prompter runs, sit.py checks the cue connection each second.
One that ended is said on the terminal, sounds as two low tones, and is
started again on the same file; a tone that fails to play is said at once.
A cue that reaches the laptop late is dropped, so a stall never plays 3, 2,
1 and NOW as one burst. A dry run is refused, since it writes every cue at
once: `--test-tone` tries the tones, and record.py's `--dry-run` on the Pi
the schedule.

**Spoken lines.** With `--say` the laptop also speaks each line in the
earbuds, so a sitting needs no look at the terminal (the maintainer,
2026-12-09). It passes `--say-ahead S` to record.py, which gives each slot S
more seconds before its NOW and writes each take's kind, delivery and text
into the cue file. Before the prompter starts, sit.py reads the plan from
the tree on the Pi and renders every line the sitting may need, in
Deepgram's Aura-2 voice kept in a cache on the laptop, or in Windows' own
speech (System.Speech's SpeechSynthesizer, through PowerShell, to WAV files)
without a key or network: at each take its words, the delivery said first
("Say it rising: hey emet, are you awake"), in the take's wav; at a file's
start "Next file, press Enter when ready", and for a file at a new place
where it is, before Enter ("The next file is at a new place, room A, about
3 metres ... Move there, then press Enter"); at the metres prompt the place
again. A line never sounds over its NOW tone: one that would run past it is
cut short, said on the terminal, and the screen still shows it whole; a
tick that would fall inside a line is left out.

**The name.** The voice is sent "emet" as SAY_SPELLING ("Ehmet"), so it
says EH-met as the maintainer does, and sitting 1's decoy "Emmett" as
SAY_DECOY_SPELLING ("Emmet", picked by ear), so the decoy never sounds like the
name; the screen, the cue file and every manifest keep the words as
written. `--say-test` plays "hey emet" in each spelling of SPELLINGS, then
"Say only this: hey Emmett" in each of DECOY_SPELLINGS, numbered on through
both, so each can be chosen by ear and given as `--say-spelling` and
`--say-decoy-spelling`.

**Keys.** `r` at the prompter marks the take said last, until the next
take's NOW, and `p` the one before it. Each press reaches the laptop as a
`mark` cue and is confirmed in the earbuds: "Marked.", "Marked the one
before.", "No slot left. Marked for after this file.", "Already marked."
or "Nothing to mark."; without --say, two short rising notes. A press too
near the next take is confirmed at the start of that take's wav.

**The tree first.** Before anything else it prints the commit of the tree
the prompter runs from, read from the `source.json` the body runner writes
beside that tree (`--tree`, default `~/emet-ci/emet`). The nightly swaps
master into the default tree at 03:17, so a sitting run after a swap says
it ran master; a tree with no record says its commit is unknown, and the
sitting goes on.

Standard library only. Tests replace ssh and the player.

Exit: the prompter's exit, or 2 when the cue file could not be made or a dry
run was asked for.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import io
import json
import math
import random
import re
import shlex
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import wave
from array import array
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import record  # noqa: E402  the prompter, beside this file: its plan reader and its cue lines

HOST = "emet-pi"
#: Where the body runner's sync puts the tree on the Pi, and the Pi's bank.
REMOTE_TREE = "~/emet-ci/emet"
REMOTE_BANK = "~/voicebank"

EARBUDS = ("Wear earbuds or headphones on the laptop: through its speakers the tones are in the recording. "
           "Nothing plays on the Pi.")

#: Every sound sit.py plays is one wav at this rate, made in memory: the
#: rate Deepgram's lines arrive at. Windows' lines (22050 Hz) are resampled
#: to it once, when they are rendered.
PLAY_RATE = 24000
TONE_RATE = PLAY_RATE
#: (Hz, ms, peak level of full scale). A tick for each count. A peak of
#: 0.06 is about -24 dBFS.
TICK = (1000.0, 40, 0.06)
#: NOW is two rising notes with no gap, about 300 ms in all, at about -18
#: dBFS. The single 160 ms note before it went unheard (the maintainer,
#: 2026-12-15, "there are no beeps for signifying when a recording starts").
NOW_NOTES = ((1000.0, 150, 0.12), (1500.0, 150, 0.12))
NOW_S = sum(ms for _hz, ms, _lv in NOW_NOTES) / 1000
#: Two of these, WARNING_GAP_MS apart, say the cues were lost.
WARNING = (400.0, 120, 0.10)
WARNING_GAP_MS = 80
FADE_MS = 5
#: Every wav begins with this much very low noise, never digital zero, so
#: an output that powers down in silence (Bluetooth earbuds, many laptop
#: drivers) is awake before the first word or tone. The noise runs under the
#: whole wav, so the output never sees silence inside one either. 0.4 s is a
#: choice: a sleeping output is said to swallow the first few hundred
#: milliseconds (unmeasured on this laptop and these earbuds).
LEAD_S = 0.4
#: The noise's peak, of full scale: about -60 dBFS.
NOISE_LEVEL = 0.001
#: Noise after the last sound of a wav, so its end is never the stream's end.
TAIL_S = 0.15
#: A take's wav is made this long before it starts, and starts on time: the
#: mixing takes tens of milliseconds in pure Python.
PREP_S = 0.15
#: A tick this close after a line or a confirmation ends is left out.
CLEAR_S = 0.1
#: The gap between two lines in one wav.
GAP_S = 0.3
#: A cue that reaches the laptop more than LATE_S later than the quickest
#: cue so far is dropped unplayed. After a stall the cues arrive together,
#: and 3, 2, 1, NOW played as one burst would read as NOW. The quickest is
#: the link's fastest delivery plus the two clocks' difference, so the
#: clocks need not agree. 0.3 s is a choice, far over the 7 ms spread the
#: cues showed on the home network (laptop and Pi, 2026-11-25).
LATE_S = 0.3
#: Times the cue connection is started again before the tones are given
#: up for the sitting, with a warning.
RESTARTS = 5


def sine(hz: float, ms: int, level: float, rate: int = TONE_RATE) -> bytes:
    """A sine as 16-bit mono samples, with a raised-cosine fade over FADE_MS
    at each end so it starts and stops without a click."""
    n = int(rate * ms / 1000)
    fade = max(1, int(rate * FADE_MS / 1000))
    frames = bytearray()
    for i in range(n):
        env = 1.0
        if i < fade:
            env = 0.5 - 0.5 * math.cos(math.pi * i / fade)
        elif i >= n - fade:
            env = 0.5 - 0.5 * math.cos(math.pi * (n - 1 - i) / fade)
        frames += struct.pack("<h", int(round(32767 * level * env * math.sin(2 * math.pi * hz * i / rate))))
    return bytes(frames)


def as_wav(frames: bytes, rate: int = TONE_RATE) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(frames)
    return buf.getvalue()


def tone(hz: float, ms: int, level: float, rate: int = TONE_RATE) -> bytes:
    return as_wav(sine(hz, ms, level, rate), rate)


def warning(rate: int = TONE_RATE) -> bytes:
    """Two low tones with a gap, which say the cues were lost or the tones stopped."""
    one = sine(*WARNING, rate=rate)
    return as_wav(one + bytes(2 * int(rate * WARNING_GAP_MS / 1000)) + one, rate)


#: Two short notes, the second higher, which say a key press marked a take
#: when no spoken line is ready for it or there is no room for one.
MARK_NOTES = ((800.0, 50, 0.08), (1200.0, 50, 0.08))
MARK_GAP_MS = 30


def mark_tone(rate: int = TONE_RATE) -> bytes:
    """Two short rising notes with a gap, unlike the tick, the NOW and the warning."""
    low, high = (sine(*n, rate=rate) for n in MARK_NOTES)
    return as_wav(low + bytes(2 * int(rate * MARK_GAP_MS / 1000)) + high, rate)


def now_tone(rate: int = TONE_RATE) -> bytes:
    """The NOW tone, two rising notes joined, each faded at both ends."""
    return as_wav(b"".join(sine(*n, rate=rate) for n in NOW_NOTES), rate)


SOUNDS = {"count": tone(*TICK), "now": now_tone(), "warning": warning(), "mark": mark_tone()}

# ---------------------------------------------------------------- one wav for each thing heard
#
# winsound.PlaySound plays one sound at a time, and a second call stops the
# first (unverified in Microsoft's documentation; the cause the maintainer's
# clipped lines of 2026-12-15 point to). So each thing he hears is one wav,
# played by one call: a take's line, its ticks and its NOW together, placed
# by the Pi's clock; a file's line with a confirmation that waited for it.


def _samples(wav: bytes) -> tuple[int, array]:
    with wave.open(io.BytesIO(wav), "rb") as w:
        rate, width, channels = w.getframerate(), w.getsampwidth(), w.getnchannels()
        raw = w.readframes(w.getnframes())
    if (width, channels) != (2, 1):
        raise ValueError(f"a sound is {8 * width}-bit with {channels} channel(s); sit.py plays 16-bit mono")
    x = array("h")
    x.frombytes(raw)
    if sys.byteorder == "big":
        x.byteswap()
    return rate, x


def _as_wav(x: array) -> bytes:
    if sys.byteorder == "big":
        x = array("h", x)
        x.byteswap()
    return as_wav(x.tobytes(), PLAY_RATE)


def resample(x: array, rate: int) -> array:
    """Samples at `rate` brought to PLAY_RATE by linear interpolation."""
    if rate == PLAY_RATE or not x:
        return array("h", x)
    n = int(len(x) * PLAY_RATE / rate)
    step = rate / PLAY_RATE
    last = len(x) - 1
    out = array("h", bytes(2 * n))
    for i in range(n):
        p = i * step
        j = int(p)
        b = x[j + 1] if j < last else x[j]
        out[i] = int(round(x[j] + (b - x[j]) * (p - j)))
    return out


def pcm(wav: bytes) -> array:
    """A wav's samples at PLAY_RATE."""
    rate, x = _samples(wav)
    return resample(x, rate)


def _noise_block() -> array:
    """One second of noise at NOISE_LEVEL, no sample zero, the same each run."""
    rnd = random.Random(20261215)
    top = max(1, int(32767 * NOISE_LEVEL))
    return array("h", (rnd.randint(1, top) * rnd.choice((-1, 1)) for _ in range(PLAY_RATE)))


NOISE = _noise_block()


def noise_floor(n: int) -> array:
    """n samples of the low noise every wav is laid on."""
    out = array("h")
    while len(out) < n:
        out.extend(NOISE[:n - len(out)])
    return out


def lay(into: array, at_s: float, x: array) -> None:
    """Add x into `into` from at_s seconds, cut at its end."""
    at = max(0, int(round(at_s * PLAY_RATE)))
    n = min(len(x), len(into) - at)
    if n <= 0:
        return
    try:
        into[at:at + n] = array("h", map(int.__add__, into[at:at + n], x[:n]))
    except OverflowError:
        into[at:at + n] = array("h", (max(-32768, min(32767, a + b)) for a, b in zip(into[at:at + n], x[:n])))


def _seconds_of(x: array) -> float:
    return len(x) / PLAY_RATE


def _cut(x: array, seconds: float) -> array:
    """The first `seconds` of x, faded out over FADE_MS so it stops without a click."""
    y = x[:max(0, int(PLAY_RATE * seconds))]
    fade = min(len(y), max(1, int(PLAY_RATE * FADE_MS / 1000)))
    for i in range(fade):
        y[len(y) - 1 - i] = int(y[len(y) - 1 - i] * i / fade)
    return y


def lead_sound(*wavs: bytes) -> bytes:
    """One wav of the noise lead, each sound in turn GAP_S apart, and the tail."""
    parts = [pcm(w) for w in wavs]
    length = LEAD_S + sum(_seconds_of(p) for p in parts) + GAP_S * max(0, len(parts) - 1) + TAIL_S
    out = noise_floor(int(round(length * PLAY_RATE)))
    at = LEAD_S
    for p in parts:
        lay(out, at, p)
        at += _seconds_of(p) + GAP_S
    return _as_wav(out)


@dataclass
class Placed:
    """What one take's wav holds, and where."""

    wav: bytes
    #: Seconds into the wav where the NOW tone starts.
    now_at: float
    #: Each tick kept, by its count, in seconds into the wav.
    ticks: dict[int, float] = field(default_factory=dict)
    #: Ticks left out, under a line or a confirmation or inside the lead.
    left_out: int = 0
    #: "whole", "cut", "no room" or "" with no line.
    line: str = ""
    #: The line's length as rendered, and the room it had.
    line_s: float = 0.0
    room_s: float = 0.0
    #: Whether a confirmation given went in, and as words or the mark tone.
    first: str = ""


def take_sound(now_at: float, line: bytes | None = None, first: tuple[bytes, ...] = ()) -> Placed:
    """One wav from the noise lead to just past a NOW tone `now_at` seconds
    into it: a waiting confirmation first (its words when the line still
    fits whole after them, else its tone, while the line keeps MIN_LINE_S),
    then the line, ended GUARD_S before the NOW and cut there when it would
    run on, then each tick of COUNT_IN that falls clear of both and of the
    lead, then the NOW."""
    now_at = max(now_at, LEAD_S)
    parts: list[tuple[float, array]] = []
    at = LEAD_S
    out = Placed(b"", now_at)
    need = MIN_LINE_S if line is not None else 0.0
    whole = wav_seconds(line) if line is not None else 0.0
    for k, c in enumerate(first):
        x = pcm(c)
        end = at + _seconds_of(x) + CLEAR_S
        if end + whole + GUARD_S <= now_at or (k == len(first) - 1 and end + need + GUARD_S <= now_at):
            parts.append((at, x))
            at += _seconds_of(x) + CLEAR_S
            out.first = "words" if k == 0 and len(first) > 1 else "tone"
            break
    if line is not None:
        x = pcm(line)
        out.line_s, out.room_s = _seconds_of(x), now_at - GUARD_S - at
        if out.room_s < MIN_LINE_S:
            out.line = "no room"
        else:
            if out.line_s > out.room_s:
                x, out.line = _cut(x, out.room_s), "cut"
            else:
                out.line = "whole"
            parts.append((at, x))
            at += _seconds_of(x) + CLEAR_S
    for n in record.COUNT_IN:
        t = now_at - n
        if t >= at - 1e-6 and t >= LEAD_S - 1e-6:
            out.ticks[n] = t
            parts.append((t, pcm(SOUNDS["count"])))
        else:
            out.left_out += 1
    parts.append((now_at, pcm(SOUNDS["now"])))
    floor = noise_floor(int(round((now_at + NOW_S + TAIL_S) * PLAY_RATE)))
    for t, x in parts:
        lay(floor, t, x)
    out.wav = _as_wav(floor)
    return out

# ---------------------------------------------------------------- the spoken lines

#: The name as the plans, the screen, the cue file and every manifest write it,
#: a whole word in any case.
NAME_RE = re.compile(r"\bemet\b", re.IGNORECASE)
#: The spellings `--say-test` plays, each in TEST_PHRASE.
SPELLINGS = ("eh-met", "Ehmet", "Emmet", "eh met", "Em-met")
#: How the voice is given the name. Deepgram's aura-2-thalia-en says "emet"
#: as EE-met, and the maintainer says EH-met (2026-12-09). Only the text the
#: voice is sent changes; the screen, the cue file and the manifests keep
#: "emet", as 0.5.7 respelled the fillers the reference voice read as
#: letters only in what the voice is given. `--say-spelling` names another.
#: "Ehmet" is provisional, chosen by measurement until the maintainer picks
#: by ear with --say-test. In "hey Ehmet" the vowel before the /m/ has F1
#: about 810 Hz and F2 about 2150 Hz, an EH, where "hey emet" gave about 335
#: and 2900, an EE; the vowel after it is an EH as well, the wake lexicon's
#: EH M EH T; and the phrase lasts 1.00 s against 0.96 s. "eh-met" and
#: "eh met" began the name with an EY or an EE, and "Em-met" put 0.43 s of
#: silence after "hey" (LPC formants of the renders, laptop, 2026-12-09).
SAY_SPELLING = "Ehmet"
#: Sitting 1's decoy "Emmett", a whole word in any case, the one decoy word
#: the voice said with the name's vowels: "hey Emmett" measured EH M EH T,
#: as "hey Ehmet" does. "Emma", "Emily", "a met", "the Met", "helmet",
#: "hemmed in", "hey men", "hey mate" and "hey, met" each differ from the
#: name in a vowel or a consonant (laptop, 2026-12-09).
DECOY_RE = re.compile(r"\bemmett\b", re.IGNORECASE)
#: The decoy's spellings `--say-test` plays, after the name's.
DECOY_SPELLINGS = ("Emmuht", "Emmet", "Emmut", "Emmyt")
#: How the voice is given the decoy "Emmett": "Emmet", the maintainer's
#: pick by ear in `--say-test` (2026-12-10: of the four, "Emmet",
#: "Emmut" and "Emmyt" sounded right as "Emmett" and "Emmuht" did not).
#: Of those three, "Emmet" measured least like the name: in "Say only
#: this: hey Emmet" its second vowel opened to F1 800 to 1000 Hz where the
#: name's has about 730, while "Emmut" and "Emmyt" kept the name's vowel
#: in both lines (LPC formants of the renders, laptop, 2026-12-09 and 10).
#: `--say-decoy-spelling` names another.
SAY_DECOY_SPELLING = "Emmet"
#: Both words in one pass, so neither spelling is read again as the other word.
_RESPELT_RE = re.compile(f"{NAME_RE.pattern}|{DECOY_RE.pattern}", re.IGNORECASE)


def for_voice(line: str, spelling: str = SAY_SPELLING, decoy: str = SAY_DECOY_SPELLING) -> str:
    """The text a voice is sent for a line, each "emet" written as `spelling` and each "Emmett" as `decoy`."""
    return _RESPELT_RE.sub(lambda m: spelling if NAME_RE.fullmatch(m.group(0)) else decoy, line)


def mark_words(key: str, result: str) -> str:
    """What the laptop says when a key press reaches a take (record.py's `mark` cue)."""
    if result == "none":
        return "Nothing to mark."
    if result == "already":
        return "Already marked."
    if result == "full":
        return "No slot left. Marked for after this file."
    return "Marked the one before." if key == "p" else "Marked."


#: Seconds each slot gains before its NOW with --say (record.py --say-ahead).
#: The longest one-breath line of both plans in Deepgram's aura-2-thalia-en
#: is 4.43 s, "Say it quickly: hey emet, how far away is the moon"; that and
#: about 1 s, in the whole seconds arecord's -d needs, is 5 (rendered on the
#: laptop, 2026-12-09).
SAY_AHEAD_S = 5
#: Windows' voices, both installed on the laptop (2026-12-09).
VOICE = "Microsoft Zira Desktop"
#: SpeechSynthesizer.Rate, -10 to 10; 0 is the voice's own speed.
SAY_RATE = 0
#: A line ends this long before its NOW, so the NOW tone never meets it.
GUARD_S = 0.25
#: A line with less room than this left is not started.
MIN_LINE_S = 0.5
#: The peak a rendered line is scaled to. A tone peaks at 0.06 and 0.10; a
#: line at 0.20, about -14 dBFS, is meant to sound a little louder than the
#: NOW tone through the same earbuds (unmeasured by ear).
SAY_PEAK = 0.20
#: Below this level, a rendered line's leading and trailing samples are silence, trimmed.
SILENCE = 0.01
#: The script PowerShell runs: each line of the input file, in turn, to a
#: wav file of its own at the tones' rate. It writes files and opens no
#: audio device.
RENDER_PS1 = r"""param([string]$In, [string]$Out, [string]$Voice, [int]$Rate)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$s.SelectVoice($Voice)
$s.Rate = $Rate
$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(22050,
    [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)
$i = 0
foreach ($line in [System.IO.File]::ReadAllLines($In, [System.Text.Encoding]::UTF8)) {
    $i++
    $s.SetOutputToWaveFile((Join-Path $Out ('{0:d4}.wav' -f $i)), $fmt)
    $s.Speak($line)
    $s.SetOutputToNull()
}
$s.Dispose()
"""


def cue_words(line: str) -> tuple[str, list[str], dict[str, str]]:
    """(the verb, its plain fields, its key=value fields unquoted) of one cue line."""
    words = line.split()
    if not words:
        return "", [], {}
    plain, named = [], {}
    for w in words[1:]:
        key, eq, value = w.partition("=")
        if eq:
            named[key] = urllib.parse.unquote(value)
        else:
            plain.append(w)
    return words[0], plain, named


def _seconds(text: str) -> str:
    try:
        s = float(text)
    except ValueError:
        return "a while"
    return "a minute" if s == 60 else f"{s:g} seconds"


def _place_words(where: str) -> str:
    """A place as record.py's where_line has it, in words a voice reads well."""
    words = re.sub(r"\broom-([a-z])\b", lambda m: f"room {m.group(1).upper()}", where)
    return re.sub(r"(\d+(?:\.\d+)?) m\b", r"\1 metres", words)


def take_words(kind: str, text: str, delivery: str = "", hold: str = "", every: str = "") -> str:
    """What the laptop says for a take, the delivery said plainly first."""
    if kind == "room_tone":
        return f"Stay silent for about {_seconds(every)}. Nothing to say."
    if kind == "room_response":
        return "Play the sweep on your phone at mouth height, then keep still."
    if kind == "talk":
        return f"{text[:1].upper()}{text[1:]}, until the voice says next file. Never say the name."
    if kind == "long":
        return "Read the paragraph on screen in one go, starting with the name."
    if kind == "pause":
        # The hold said where it falls, with commas: Deepgram's voice makes a
        # "..." a long silence, and these lines ran to 7.2 s (2026-12-09).
        first, _, rest = text.partition("...")
        return f"{first.strip().rstrip(',')}, hold {hold or 'a few'} seconds, {rest.strip()}"
    if kind == "wake_pause":
        # The voice pauses at the "...", so the line says how without a
        # prefix: "Pause after the name:" made half of these run past 4.75 s
        # (Deepgram aura-2-thalia-en, 2026-12-09).
        return text
    if kind == "decoy":
        return f"Say only this: {text}"
    return f"Say it {delivery}: {text}" if delivery else text


def spoken(line: str) -> str | None:
    """The words the laptop says for one cue line, or None for a cue it only sounds."""
    verb, _plain, f = cue_words(line)
    if verb == "say":
        return take_words(f.get("kind", ""), f.get("text", ""), f.get("delivery", ""), f.get("hold", ""),
                          f.get("for", ""))
    if verb == "file":
        what = (take_words(f["take"], f.get("text", ""), every=f.get("for", "")).rstrip(".")
                if f.get("take") else "")
        if f.get("moved") == "1":
            # Ledger L141: the new place said before Enter, in the file's own line.
            where = _place_words(f.get("where", "the next place"))
            if what:
                return f"The next file is at a new place, {where}. Move there. Then, {what[:1].lower()}{what[1:]}. " \
                       "Press Enter when ready."
            return f"The next file is at a new place, {where}. Move there, then press Enter."
        if what:
            return f"Next file: {what}. Press Enter when ready."
        return "Next file, press Enter when ready."
    if verb == "place":
        where = _place_words(f.get("where", "the next place"))
        if f.get("ask") == "1":
            return f"You should now be at {where}. Type the distance in metres from the robot to your mouth, " \
                   "then press Enter."
        return f"You should now be at {where}."
    if verb == "retakes":
        return "Takes left over. Press Enter to say them now, or s to leave them."
    if verb == "mark":
        return mark_words(f.get("key", "r"), f.get("result", "marked"))
    return None


class _Lines(record.CueScreen):
    """A cue screen whose lines go to a list, so sit.py builds the very cue lines record.py writes."""

    def __init__(self) -> None:
        self.inner, self.wall, self.spoken, self.lines = None, lambda: 0.0, True, []

    def _cue(self, line: str) -> None:
        self.lines.append(line)


def plan_lines(plan: "record.Plan", ahead: float,
               verbs: tuple[str, ...] = ("say", "file", "place", "retakes", "mark")) -> list[str]:
    """Every line a sitting of this plan may speak, each once, in the plan's order."""
    cues = _Lines()
    for f in record.say_ahead(plan, ahead).files:
        cues.file(f, True)
        cues.file(f, False)
        cues.place(f, True)
        cues.place(f, False)
        cues.retakes(f, 1)
        for k, t in enumerate(f.takes):
            cues.listen(f, k, record.Entry(t), 0, int(ahead * record.RATE))
        for key in ("r", "p"):
            for result in record.MARK_RESULTS:
                cues.mark(f, 0, key, None, result, 0, None)
    out: list[str] = []
    for line in cues.lines:
        words = spoken(line) if cue_words(line)[0] in verbs else None
        if words is not None and words not in out:
            out.append(words)
    return out


def shape(wav: bytes, peak: float = SAY_PEAK) -> bytes:
    """A rendered line with its leading and trailing silence trimmed, at `peak` of full scale and PLAY_RATE."""
    rate, x = _samples(wav)
    top = max((max(x), -min(x))) if len(x) else 0
    if top == 0:
        return as_wav(b"", PLAY_RATE)
    loud = [i for i, v in enumerate(x) if abs(v) >= SILENCE * top]
    keep = int(rate * 0.03)
    x = x[max(0, loud[0] - keep):loud[-1] + keep]
    gain = peak * 32767 / top
    y = array("h", (max(-32768, min(32767, int(round(v * gain)))) for v in x))
    return _as_wav(resample(y, rate))


def wav_seconds(wav: bytes) -> float:
    with wave.open(io.BytesIO(wav), "rb") as w:
        return w.getnframes() / w.getframerate()


def windows_speech(lines: list[str], voice: str = VOICE, rate: int = SAY_RATE, run=subprocess.run,
                   powershell: str = "powershell") -> dict[str, bytes]:
    """Each line rendered by Windows' SpeechSynthesizer to a wav in a
    temporary folder, read back into memory; nothing is played. A line the
    voice could not render is missing from the result."""
    with tempfile.TemporaryDirectory(prefix="emet-sit-say-") as tmp:
        root = Path(tmp)
        (root / "render.ps1").write_text(RENDER_PS1, encoding="utf-8")
        (root / "lines.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
        done = run([powershell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                    "-File", str(root / "render.ps1"), "-In", str(root / "lines.txt"), "-Out", str(root),
                    "-Voice", voice, "-Rate", str(rate)],
                   stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60 + 5 * len(lines))
        if done.returncode != 0:
            raise RuntimeError(f"Windows' speech exited {done.returncode}: {(done.stderr or '').strip()[:300]}")
        out = {}
        for i, line in enumerate(lines, 1):
            path = root / f"{i:04d}.wav"
            if path.exists():
                out[line] = path.read_bytes()
        return out


#: Deepgram's speak API, as emet-providers' deepgram_voice.py sends it
#: (verified there against Deepgram's API reference, 2026-09-15): raw 16-bit
#: mono PCM, which sit.py wraps as a wav, and mip_opt_out=true, which every
#: Deepgram request of this project carries (the maintainer, 2026-11-24).
DEEPGRAM_URL = "https://api.deepgram.com/v1/speak"
DEEPGRAM_VOICE = "aura-2-thalia-en"
DEEPGRAM_RATE = 24000
DEEPGRAM_KEY_ENV = "EMET_DEEPGRAM_KEY"
#: Aura-2 pay as you go, per 1000 characters (deepgram_voice.py, from the
#: pricing page on 2026-09-15; unverified since).
DEEPGRAM_USD_PER_1000 = 0.030


def keys_file() -> Path:
    """The person's keys file, as emet_engine.keys finds it."""
    import os
    base = os.environ.get("XDG_CONFIG_HOME")
    return (Path(base) if base else Path.home() / ".config") / "emet" / "keys.env"


def deepgram_key(path: Path | None = None, environ=None) -> str | None:
    """The Deepgram key from the environment, else from the keys file; never printed."""
    import os
    environ = os.environ if environ is None else environ
    if environ.get(DEEPGRAM_KEY_ENV):
        return environ[DEEPGRAM_KEY_ENV]
    try:
        text = (path or keys_file()).read_text(encoding="utf-8")
    except OSError:
        return None
    for raw in text.splitlines():
        line = raw.strip().removeprefix("export ").strip()
        name, eq, value = line.partition("=")
        if eq and name.strip() == DEEPGRAM_KEY_ENV:
            value = value.strip()
            if value[:1] in ("'", '"') and value.find(value[0], 1) > 0:
                value = value[1:value.find(value[0], 1)]
            return value or None
    return None


def deepgram_fetch(text: str, key: str, voice: str = DEEPGRAM_VOICE, timeout: float = 30) -> bytes:
    """One line from Deepgram's speak API, as a wav."""
    import urllib.request
    query = urllib.parse.urlencode({"model": voice, "encoding": "linear16", "container": "none",
                                    "sample_rate": str(DEEPGRAM_RATE), "mip_opt_out": "true"})
    req = urllib.request.Request(f"{DEEPGRAM_URL}?{query}", data=json.dumps({"text": text}).encode("utf-8"),
                                 headers={"Authorization": f"Token {key}", "Content-Type": "application/json"},
                                 method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        pcm = resp.read()
    if len(pcm) < 2:
        raise ValueError("Deepgram sent no audio")
    return as_wav(pcm[:len(pcm) // 2 * 2], DEEPGRAM_RATE)


def cache_dir() -> Path:
    """Where rendered lines are kept on the laptop, outside the repository."""
    return Path.home() / ".cache" / "emet" / "sit-voice"


def cache_name(voice: str, text: str) -> str:
    return hashlib.sha256(f"{voice}\n{text}".encode("utf-8")).hexdigest() + ".wav"


@dataclass
class Voices:
    """The rendered lines, and what rendering them cost and used."""

    wavs: dict[str, bytes] = field(default_factory=dict)
    #: The voice each line is in.
    voice_of: dict[str, str] = field(default_factory=dict)
    cached: int = 0
    sent_chars: int = 0
    sent_lines: int = 0
    problems: list[str] = field(default_factory=list)
    #: How the voice was given the name, and the decoy "Emmett".
    spelling: str = SAY_SPELLING
    decoy_spelling: str = SAY_DECOY_SPELLING

    def summary(self) -> str:
        names = sorted(set(self.voice_of.values()))
        return (f"{len(self.wavs)} line(s) ready in {', '.join(names) or 'no voice'}, the name sent as "
                f"{self.spelling!r} and the decoy Emmett as {self.decoy_spelling!r}: {self.cached} from the cache, "
                f"{self.sent_lines} sent to Deepgram ({self.sent_chars} characters, about "
                f"${self.sent_chars * DEEPGRAM_USD_PER_1000 / 1000:.4f})")


def render(lines: list[str], *, key: str | None, fetch=deepgram_fetch, windows=windows_speech,
           cache: Path | None = None, voice: str = DEEPGRAM_VOICE, windows_voice: str = VOICE,
           rate: int = SAY_RATE, spelling: str = SAY_SPELLING, decoy_spelling: str = SAY_DECOY_SPELLING) -> Voices:
    """Each line in Deepgram's voice, from the cache when it is there, else
    rendered once and kept there; with no key, or after Deepgram fails,
    the rest in Windows' voice. Nothing is played. Each voice is sent the
    line with the name in `spelling` and the decoy "Emmett" in
    `decoy_spelling` (for_voice), and the cache is keyed by that text; the
    result is keyed by the line as given, which the screen shows."""
    out = Voices(spelling=spelling, decoy_spelling=decoy_spelling)
    cache = cache if cache is not None else cache_dir()
    deepgram = f"Deepgram {voice}"
    local = f"Windows {windows_voice}"
    sent = {line: for_voice(line, spelling, decoy_spelling) for line in lines}
    if key is None:
        out.problems.append(f"no Deepgram key ({DEEPGRAM_KEY_ENV} in the environment or {keys_file()}); "
                            "Windows' voice speaks")
    todo: list[str] = []
    for line in lines:
        hit = None
        text = sent[line]
        for name, label in ((cache_name(voice, text), deepgram), (cache_name(windows_voice, text), local)):
            if key is not None and label == local:
                continue  # with a key, a line Windows spoke before is sent to Deepgram
            try:
                hit = ((cache / name).read_bytes(), label)
                break
            except OSError:
                continue
        if hit is not None:
            out.wavs[line], out.voice_of[line] = hit
            out.cached += 1
        else:
            todo.append(line)
    rest: list[str] = []
    for line in todo:
        if key is None or rest:
            rest.append(line)
            continue
        try:
            wav = fetch(sent[line], key)
            out.sent_lines += 1
            out.sent_chars += len(sent[line])
        except Exception as exc:  # noqa: BLE001  urllib raises URLError, HTTPError, TimeoutError, OSError
            out.problems.append(f"Deepgram failed ({type(exc).__name__}: {str(exc)[:120]}); Windows' voice "
                                "speaks the lines not yet rendered")
            rest.append(line)
            continue
        out.wavs[line], out.voice_of[line] = wav, deepgram
        _keep(cache, cache_name(voice, sent[line]), wav)
    if rest:
        texts = list(dict.fromkeys(sent[line] for line in rest))
        try:
            got = windows(texts, voice=windows_voice, rate=rate)
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            out.problems.append(f"Windows' speech failed too ({exc}); those lines are shown only")
            got = {}
        for text, wav in got.items():
            _keep(cache, cache_name(windows_voice, text), wav)
        for line in rest:
            if sent[line] in got:
                out.wavs[line], out.voice_of[line] = got[sent[line]], local
    for line in dict.fromkeys(lines):
        if line in out.wavs:
            try:
                out.wavs[line] = shape(out.wavs[line])
            except (wave.Error, EOFError, ValueError) as exc:
                del out.wavs[line]
                out.problems.append(f"a rendered line could not be read ({exc}): {line!r}")
    missing = [ln for ln in lines if ln not in out.wavs]
    if missing:
        out.problems.append(f"{len(missing)} line(s) have no voice and are shown only, the first: {missing[0]!r}")
    return out


def _keep(cache: Path, name: str, wav: bytes) -> None:
    """Keep a rendered line, written whole then moved into place; a cache that cannot be written is passed over."""
    try:
        cache.mkdir(parents=True, exist_ok=True)
        tmp = cache / (name + ".part")
        tmp.write_bytes(wav)
        tmp.replace(cache / name)
    except OSError:
        pass


def winsound_player() -> Callable[[bytes], None]:
    """Play a wav from memory on the default output, waiting for it to end.
    SND_MEMORY with SND_ASYNC raises RuntimeError: "This module does not
    support playing from a memory image asynchronously"
    (docs.python.org/3.13/library/winsound.html, read 2026-11-25)."""
    try:
        import winsound
    except ImportError:
        raise SystemExit("sit.py plays its tones with winsound, which only Windows has; "
                         "on another system use record.py's --bell") from None

    def play(wav: bytes) -> None:
        winsound.PlaySound(wav, winsound.SND_MEMORY)
    return play


#: The cues sit.py speaks only with voices.
SPOKEN_VERBS = ("say", "file", "place", "retakes")


def _trim_head(wav: bytes, seconds: float) -> bytes:
    """A wav without its first `seconds`, which are lead noise."""
    return _as_wav(pcm(wav)[int(round(seconds * PLAY_RATE)):])


class Cues:
    """The cue connection and the sounds it plays.

    A thread reads the connection's lines and acts on each. Each thing heard
    is one wav, played by one call, and no call is made while an earlier
    wav is due to be playing: winsound plays one sound at a time, and a
    second call stops the first.

    A take is one wav from its `say` cue to just past its NOW: the noise
    lead, the line, the ticks that fall clear of it, and the NOW tone, which
    starts exactly at the Pi's NOW on the laptop's clock (`until` plus the
    quickest offset between the clocks). The take's own `count` and `now`
    cues, which arrive while it plays, are already in it. Without --say, or
    when a take's `say` cue was lost, its first `count` cue makes the wav
    instead, with the ticks still to come and the NOW; a `now` cue alone
    makes one with the NOW alone, late by its lead. A cue that reaches the
    laptop late (LATE_S) is dropped, so a stall never plays its ticks as one
    burst, and a take whose NOW would sound more than LATE_S late is not
    played at all.

    The `file`, `place` and `retakes` lines are each a wav of their own.
    A `mark` cue, a key press at the prompter, is confirmed by its spoken
    line ("Marked.") or, with no line, by the mark tone, in a wav of its own
    when it ends before the next take's wav begins; else it waits, and the
    next wav begins with it (its words while that take's line keeps
    MIN_LINE_S, else its tone).

    A sound that fails is reported at once, the first time, and counted,
    and the cues go on. While the prompter runs, check() is called each
    second: a connection that ended is reported, the warning sounds, and it
    is started again on the same file, up to RESTARTS times. The cues
    written while it was down are lost."""

    def __init__(self, start_tail: Callable[[], object] | None, play: Callable[[bytes], None], err,
                 wall: Callable[[], float] = time.time, voices: dict[str, bytes] | None = None,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.start_tail, self.play, self.err, self.wall, self.sleep = start_tail, play, err, wall, sleep
        self.voices = voices
        self.played = self.failed = self.late = self.restarts = self.warned = self.sounds = 0
        self.spoke = self.cut = self.unspoken = self.left_out = 0
        self.confirmed = self.unconfirmed = self.held = 0
        #: The laptop's clock when the wav played last is due to end.
        self.busy_until = float("-inf")
        #: The takes, (file, slot), whose wav has played: their ticks and NOW are in it.
        self.taken: set[tuple[str, ...]] = set()
        #: S, each take's seconds from its `say` cue to its NOW, from the last `say` cue.
        self.ahead: float | None = None
        #: A confirmation waiting for the next wav: its words, then its tone.
        self.waiting: tuple[bytes, ...] = ()
        self.fastest: float | None = None
        self.given_up = False
        self.lock = threading.Lock()
        self.tail = self.thread = None
        if start_tail is not None:
            self._begin()

    def _begin(self) -> None:
        self.tail = self.start_tail()
        self.thread = threading.Thread(target=self._follow, args=(self.tail,), daemon=True)
        self.thread.start()

    def _follow(self, tail) -> None:
        for line in tail.stdout:
            self.cue(line)

    def _sound(self, wav: bytes) -> bool:
        try:
            self.play(wav)
            return True
        except Exception as exc:  # noqa: BLE001  winsound raises RuntimeError, a bad argument TypeError
            self.failed += 1
            if self.failed == 1:
                print(f"sit: a sound failed to play ({type(exc).__name__}: {exc}); the cues go on",
                      file=self.err, flush=True)
            return False

    def _play_at(self, wav: bytes, start: float) -> bool:
        """Play one wav at `start` on the laptop's clock, and never before
        the wav played last is due to end. One made early waits; one that
        starts late loses as much of its lead as it is late, up to half, so
        what follows the lead keeps its time."""
        with self.lock:
            start = max(start, self.busy_until)
            wait = start - self.wall()
            if wait > 0:
                self.sleep(wait)
            lost = self.wall() - start
            if lost > 0.001:
                wav = _trim_head(wav, min(lost, LEAD_S / 2))
            self.busy_until = self.wall() + wav_seconds(wav)
            ok = self._sound(wav)
            self.sounds += ok
            return ok

    def _where(self, verb: str, plain: list[str]) -> str:
        if verb in ("say", "mark") and len(plain) >= 2:
            return f"{plain[0]} prompt {plain[1]}"
        return plain[0] if plain else verb

    def cue(self, line: str) -> None:
        verb, plain, named = cue_words(line)
        timed = verb in ("count", "now")
        if not timed and verb != "mark" and not (self.voices is not None and verb in SPOKEN_VERBS):
            return
        due = _float(named.get("due"))
        late = False
        if due is not None:
            offset = self.wall() - due
            quickest = self.fastest is None or offset < self.fastest
            if quickest:
                self.fastest = offset
            late = not quickest and offset > self.fastest + LATE_S
        if timed:
            self.timed(verb, plain, due, late)
        elif verb == "say":
            self.take(plain, named, line, due)
        elif verb == "mark":
            self.confirm(plain, named, line)
        else:
            if verb == "file":
                self.taken.clear()
            self.speak(verb, plain, line)

    def _start(self) -> float:
        """When a take's wav made now starts, PREP_S from now or when the wav playing ends."""
        return max(self.wall() + PREP_S, self.busy_until)

    def _too_late(self, now_at: float) -> bool:
        if now_at >= LEAD_S - LATE_S:
            return False
        self.late += 1
        return True

    def timed(self, verb: str, plain: list[str], due: float | None, late: bool) -> None:
        """A count or a NOW, already in its take's wav when that has played, else the first of its take makes one."""
        slot = tuple(plain[1:3]) if verb == "count" else tuple(plain[0:2])
        if slot in self.taken:
            return
        if late or due is None or self.fastest is None:
            self.late += 1
            return
        n = int(plain[0]) if verb == "count" and plain and plain[0].isdigit() else 0
        start = self._start()
        now_at = due + n + self.fastest - start
        self.taken.add(slot)
        if verb == "count" and self._too_late(now_at):
            return
        first = self._take_waiting()
        self._played(take_sound(now_at, first=first), start, plain, first)

    def take(self, plain: list[str], named: dict[str, str], line: str, due: float | None) -> None:
        """A `say` cue, which plays the take's line, its ticks and its NOW in one wav."""
        until = _float(named.get("until"))
        if until is None or due is None or self.fastest is None:
            self.speak("say", plain, line)
            return
        self.ahead = until - due
        words = spoken(line) or ""
        wav = (self.voices or {}).get(words)
        where = self._where("say", plain)
        if wav is None:
            self.unspoken += 1
            print(f"sit: no voice for {where} ({words!r}); the screen shows it", file=self.err, flush=True)
        start = self._start()
        now_at = until + self.fastest - start
        self.taken.add(tuple(plain[0:2]))
        if self._too_late(now_at):
            return
        first = self._take_waiting()
        placed = take_sound(now_at, line=wav, first=first)
        if placed.line == "no room":
            self.unspoken += 1
            print(f"sit: {where}: {placed.room_s:.1f} s left before its NOW, too little for its line; "
                  "the screen shows it", file=self.err, flush=True)
        elif placed.line == "cut":
            self.cut += 1
            print(f"sit: {where}: its line is {placed.line_s:.1f} s and {placed.room_s:.1f} s were left before its "
                  "NOW, so it was cut there; the screen shows it whole", file=self.err, flush=True)
        if self._played(placed, start, plain, first) and placed.line in ("whole", "cut"):
            self.spoke += 1

    def _take_waiting(self) -> tuple[bytes, ...]:
        first, self.waiting = self.waiting, ()
        return first

    def _played(self, placed: Placed, start: float, plain: list[str], first: tuple[bytes, ...]) -> bool:
        ok = self._play_at(placed.wav, start)
        if ok:
            self.played += len(placed.ticks) + 1
        self.left_out += placed.left_out
        if placed.first:
            self.confirmed += ok
        elif first:
            self.unconfirmed += 1
            print(f"sit: {self._where('say', plain)}: a key press waited for this take's sound and found no room "
                  "in it before the NOW; the screen shows it", file=self.err, flush=True)
        return ok

    def confirm(self, plain: list[str], named: dict[str, str], line: str) -> None:
        """A key press confirmed by its words, else the mark tone, alone when it ends before the next take's wav begins, else at that wav's start."""
        words = spoken(line) or ""
        wav = (self.voices or {}).get(words)
        choices = tuple(c for c in (wav, SOUNDS["mark"]) if c is not None)
        until = _float(named.get("until"))
        start = max(self.wall(), self.busy_until)
        if until is None or self.fastest is None:
            self.confirmed += self._play_at(lead_sound(choices[0]), start)
            return
        # The next take's wav starts PREP_S after its `say` cue, S before its
        # NOW; without --say, after its first count.
        ahead = self.ahead if self.ahead is not None else record.COUNT_IN[0]
        next_start = until - ahead + self.fastest + PREP_S
        for c in choices:
            if start + LEAD_S + wav_seconds(c) + TAIL_S <= next_start:
                self.confirmed += self._play_at(lead_sound(c), start)
                return
        self.waiting = choices
        self.held += 1
        print(f"sit: {self._where('mark', plain)}: {named.get('key', 'a key')} ({words.rstrip('.')}) came too close "
              "to the next take to be confirmed alone; it is confirmed at the start of that take's sound",
              file=self.err, flush=True)

    def speak(self, verb: str, plain: list[str], line: str) -> None:
        """A file's, a place's or the retakes' line, in a wav of its own, after a confirmation that waited."""
        words = spoken(line)
        wav = (self.voices or {}).get(words or "")
        first = self._take_waiting()
        if wav is None:
            self.unspoken += 1
            print(f"sit: no voice for {self._where(verb, plain)} ({words!r}); the screen shows it",
                  file=self.err, flush=True)
            if not first:
                return
        ok = self._play_at(lead_sound(*([first[0]] if first else []), *([wav] if wav is not None else [])),
                           max(self.wall(), self.busy_until))
        self.spoke += ok and wav is not None
        self.confirmed += ok and bool(first)

    def check(self) -> None:
        if self.given_up or self.thread is None or self.thread.is_alive():
            return
        code = self.tail.poll()
        self.restarts += 1
        self.warned += self._play_at(lead_sound(SOUNDS["warning"]), self.wall())
        if self.restarts > RESTARTS:
            self.given_up = True
            print(f"sit: the cue connection ended again (ssh exit {code}); no more tones in this sitting",
                  file=self.err, flush=True)
            return
        print(f"sit: the cue connection ended (ssh exit {code}); cues were lost, starting it again",
              file=self.err, flush=True)
        self._begin()

    def stop(self) -> None:
        if self.tail is not None:
            self.tail.terminate()
            self.thread.join(timeout=5)

    def summary(self) -> str:
        said = ("" if self.voices is None else
                f", {self.spoke} line(s) spoken, {self.cut} cut short at their NOW, {self.unspoken} shown only")
        marks = ("" if not (self.confirmed or self.unconfirmed or self.held) else
                 f", {self.confirmed} key press(es) confirmed in the earbuds, {self.held} held for the start "
                 f"of the next take, {self.unconfirmed} shown only")
        return (f"{self.played} cue(s) sounded in {self.sounds} sound(s), {self.late} dropped as late, "
                f"{self.failed} sound(s) failed, the cue connection started again {self.restarts} time(s), "
                f"{self.left_out} tick(s) left out under a line or too soon{said}{marks}")


def _float(text: str | None) -> float | None:
    try:
        return float(text) if text is not None else None
    except ValueError:
        return None


#: The line --test-tone --say speaks after the tones, to set the volume by.
SAMPLE_LINE = "Say it rising: hey emet, are you awake"
#: The phrase --say-test says in each spelling of the name.
TEST_PHRASE = "hey emet"
#: Sitting 1's decoy nearest the name, said last by --say-test as a sitting
#: says it, so a spelling that sounds the same can be heard as such.
TEST_DECOY = "hey Emmett"
#: Both of sitting 1's decoys that hold "Emmett", which --say-test says in
#: each decoy spelling: the voice's vowel moved with the words around it
#: ("Emmuht" measured a reduced vowel in the first and an OO in the second).
TEST_DECOYS = (TEST_DECOY, "hey Emmett, how was school")
NUMBERS = ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve")


def say_test(spellings: list[str], decoys: list[str], render_with: Callable[[list[str], str, str], Voices],
             play: Callable[[bytes], None], sleep: Callable[[float], None] = time.sleep, out=None) -> int:
    """Each spelling of the name in TEST_PHRASE, then each spelling of the
    decoy in TEST_DECOY as a sitting says it, numbered on through both, each
    number said first; nothing is recorded. 1 when a line has no voice."""
    out = out or sys.stdout
    numbers = [f"Number {NUMBERS[i]}." for i in range(len(spellings) + len(decoys))]
    decoy_lines = [take_words("decoy", t) for t in TEST_DECOYS]
    plain = render_with(numbers, SAY_SPELLING, SAY_DECOY_SPELLING)
    said = [([TEST_PHRASE], render_with([TEST_PHRASE], s, SAY_DECOY_SPELLING)) for s in spellings]
    said += [(decoy_lines, render_with(decoy_lines, SAY_SPELLING, d)) for d in decoys]
    print(EARBUDS, file=out)
    for v in [plain] + [got for _lines, got in said]:
        for p in v.problems:
            print(f"sit: {p}", file=out)
    missing = 0
    for i, (lines, got) in enumerate(said):
        if i < len(spellings):
            s, option, default = spellings[i], "--say-spelling", SAY_SPELLING
            words = [for_voice(ln, s) for ln in lines]
        else:
            if i == len(spellings):
                print("  then sitting 1's decoys with 'Emmett', as a sitting says them:", file=out)
            s, option, default = decoys[i - len(spellings)], "--say-decoy-spelling", SAY_DECOY_SPELLING
            words = [for_voice(ln, decoy=s) for ln in lines]
        mark = "   (the default)" if s == default else ""
        print(f"  {i + 1}  {' / '.join(map(repr, words))}   {option} {shlex.quote(s)}{mark}", file=out, flush=True)
        missing += _play_lines(play, sleep, [plain.wavs.get(numbers[i])] + [got.wavs.get(ln) for ln in lines], out)
    sent = sum(v.sent_chars for v in [plain] + [got for _lines, got in said])
    voices = sorted({name for v in [plain] + [got for _l, got in said] for name in v.voice_of.values()})
    print(f"sit: in {', '.join(voices) or 'no voice'}; {sent} characters sent to Deepgram, about "
          f"${sent * DEEPGRAM_USD_PER_1000 / 1000:.4f}. Choose with --say-spelling and --say-decoy-spelling, "
          "as above.", file=out)
    return 1 if missing else 0


def _play_lines(play, sleep, wavs: list[bytes | None], out) -> int:
    """The number, a short gap, each line with a gap after it, the last one longer, each in a wav with its lead; the lines missing, counted."""
    missing = 0
    for k, wav in enumerate(wavs):
        if wav is None:
            missing += 1
            print("     (no voice for this line)", file=out)
            continue
        play(lead_sound(wav))
        sleep(0.4 if k == 0 else 1.5 if k == len(wavs) - 1 else 0.8)
    return missing


def test_tone(play: Callable[[bytes], None], out=None, line: bytes | None = None) -> None:
    """The ticks and the NOW once, in one wav as a sitting plays a take, after a spoken line when given."""
    out = out or sys.stdout
    print(EARBUDS, file=out)
    if line is not None:
        print(f"  (spoken) {SAMPLE_LINE}", file=out)
    print("  3, 2, 1, NOW", file=out, flush=True)
    said = wav_seconds(line) + CLEAR_S if line is not None else 0.0
    play(take_sound(LEAD_S + said + record.COUNT_IN[0], line=line).wav)


#: The place --say-check names, as a sitting announces a file at a new place.
CHECK_WHERE = "room-a, about 3 m, facing the robot"
#: Seconds from one sample take's NOW to the next take's `say` cue.
CHECK_GAP_S = 3.0


def check_cues(t: float, ahead: float) -> list[tuple[str, str]]:
    """The cue lines --say-check feeds a sitting's Cues from the laptop's
    clock t, as record.py writes them: one sample take twice, each with its
    count-in and NOW, then a file at a new place. Each with what the
    terminal says as it is fed, or "" for a cue that is part of a take."""
    lines: list[tuple[str, str]] = []
    for k in (1, 2):
        lines.append((f"take {k}: {SAMPLE_LINE!r}, then 3, 2, 1, and NOW {ahead:g} s after the line began",
                      f"say check {k} 0 due={t:.3f} until={t + ahead:.3f} " + record.cue_fields(
                          {"kind": "one_breath", "delivery": "rising", "text": "hey emet, are you awake",
                           "again": "0", "hold": "", "for": "6"})))
        lines += [("", f"count {n} check {k} 0 due={t + ahead - n:.3f}") for n in record.COUNT_IN]
        lines.append(("", f"now check {k} 0 due={t + ahead:.3f}"))
        t += ahead + CHECK_GAP_S
    lines.append(("the next file, at a new place", f"file check-2 due={t:.3f} " + record.cue_fields(
        {"kind": "takes", "where": CHECK_WHERE, "take": "", "text": "", "for": "", "moved": "1"})))
    return lines


def check_lines(ahead: float = SAY_AHEAD_S) -> list[str]:
    """The words --say-check speaks, to render before it plays."""
    return list(dict.fromkeys(w for _say, ln in check_cues(0.0, ahead) if (w := spoken(ln)) is not None))


def say_check(voices: dict[str, bytes], play: Callable[[bytes], None], *, ahead: float = SAY_AHEAD_S,
              wall: Callable[[], float] = time.time, sleep: Callable[[float], None] = time.sleep, out=None) -> int:
    """One sample take twice, then a file at a new place, through the Cues a
    sitting uses, fed at their times the cue lines record.py would write;
    about 30 s, nothing recorded. 1 when a line has no voice."""
    out = out or sys.stdout
    print(EARBUDS, file=out)
    state = Cues(None, play, out, wall=wall, voices=voices, sleep=sleep)
    for say, line in check_cues(wall() + 0.5, ahead):
        wait = float(cue_words(line)[2]["due"]) - wall()
        if wait > 0:
            sleep(wait)
        if say:
            print(f"  {say}", file=out, flush=True)
        state.cue(line)
    print(f"sit: {state.summary()}", file=out)
    return 1 if state.unspoken or state.failed else 0


def on_host(path: str) -> str:
    """A path for the Pi's shell: `~/x` as "$HOME"/x, so the shell expands
    the home and nothing else; any other path quoted whole."""
    if path == "~":
        return '"$HOME"'
    if path.startswith("~/"):
        return '"$HOME"/' + shlex.quote(path[2:])
    return shlex.quote(path)


def source_of(tree: str) -> str:
    """The body runner's record of a tree on the Pi, source.json beside it."""
    bare = tree.rstrip("/") or "/"
    parent = bare.rsplit("/", 1)[0] if "/" in bare else "."
    return f"{parent}/source.json"


def tree_line(tree: str, host: str, *, ssh: str, run) -> str:
    """One line naming the commit of the tree on the Pi, or why it is unknown."""
    where = source_of(tree)
    try:
        done = run([ssh, "-o", "BatchMode=yes", host, f"cat {on_host(where)}"], stdin=subprocess.DEVNULL,
                   capture_output=True, text=True, timeout=30)
    except subprocess.TimeoutExpired:
        return f"sit: the tree on {host}, {tree}: its commit unknown, {where} not read within 30 s"
    if done.returncode != 0:
        return f"sit: the tree on {host}, {tree}: its commit unknown, {where} not read (ssh exit {done.returncode})"
    try:
        doc = json.loads(done.stdout or "")
        head = doc["head"]
    except (ValueError, KeyError, TypeError):
        return f"sit: the tree on {host}, {tree}: its commit unknown, {where} names no head"
    subject = f": {doc['subject']}" if doc.get("subject") else ""
    return (f"sit: the tree on {host}, {tree}, is {head} ({doc.get('kind', 'kind unstated')}, "
            f"{doc.get('ref', 'ref unstated')}){subject}")


def prompter_command(plan: str, bank: str, cues: str, extra: list[str], tree: str) -> str:
    """The prompter's command line on the Pi. record.py expands `~` in
    --bank and --cues itself."""
    words = ["python3", "tools/bank/record.py", plan, "--bank", bank, "--cues", cues] + list(extra)
    return f"cd {on_host(tree)} && " + " ".join(shlex.quote(w) for w in words)


def sit(plan: str, extra: list[str], *, host: str = HOST, tree: str = REMOTE_TREE, bank: str = REMOTE_BANK,
        ssh: str = "ssh", popen=subprocess.Popen, run=subprocess.run,
        play: Callable[[bytes], None] | None = None, now: Callable[[], datetime.datetime] = datetime.datetime.now,
        wall: Callable[[], float] = time.time, sleep: Callable[[float], None] = time.sleep, out=None, err=None,
        say: float | None = None,
        voices_for: Callable[[list[str]], Voices] | None = None, spelling: str = SAY_SPELLING,
        decoy_spelling: str = SAY_DECOY_SPELLING) -> int:
    out = out or sys.stdout
    err = err or sys.stderr
    if "--dry-run" in extra:
        print("sit: a dry run writes all its cues at once, which would sound as one burst. Try the tones with "
              "--test-tone, and the schedule with record.py --dry-run on the Pi", file=err)
        return 2
    play = play or winsound_player()
    # stdin from nowhere: an ssh that runs a command forwards its stdin, and
    # would take keys typed for the prompter.
    print(tree_line(tree, host, ssh=ssh, run=run), file=out, flush=True)
    print(EARBUDS, file=out, flush=True)
    voices = None
    if say is not None:
        voices = ready_voices(plan, say, host=host, tree=tree, ssh=ssh, run=run, out=out, err=err,
                              voices_for=voices_for or (lambda lines: render(
                                  lines, key=deepgram_key(), spelling=spelling, decoy_spelling=decoy_spelling)))
        if voices is None:
            return 2
        extra = ["--say-ahead", f"{say:g}"] + list(extra)
    cues = f"{bank.rstrip('/')}/logs/cues-{now():%Y%m%d-%H%M%S}.txt"
    try:
        made = run([ssh, "-o", "BatchMode=yes", host,
                    f"mkdir -p {on_host(cues.rsplit('/', 1)[0])} && : >> {on_host(cues)}"],
                   stdin=subprocess.DEVNULL, timeout=60)
    except subprocess.TimeoutExpired:
        made = None
    if made is None or made.returncode != 0:
        print(f"sit: could not make the cue file {cues} on {host}", file=err)
        return 2

    def start_tail():
        # ServerAliveInterval: a link that dies is noticed in about 15 s,
        # three unanswered probes 5 s apart (OpenSSH's ServerAliveCountMax
        # of 3, unverified on Git's ssh), well before TCP would give up.
        return popen([ssh, "-o", "BatchMode=yes", "-o", "ServerAliveInterval=5", host, f"tail -n0 -F {on_host(cues)}"],
                     stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True, bufsize=1)

    state = Cues(start_tail, play, err, wall=wall, voices=voices, sleep=sleep)
    prompter = popen([ssh, "-t", host, prompter_command(plan, bank, cues, extra, tree)])
    try:
        while True:
            try:
                code = prompter.wait(timeout=1)
                break
            except subprocess.TimeoutExpired:
                state.check()
            except KeyboardInterrupt:
                # The Ctrl-C is the prompter's: it reaches it over the
                # terminal, and it stops the prompts while the recording
                # runs to its end. The connection to it stays open.
                continue
    finally:
        state.stop()
    print(f"sit: {state.summary()}; the cues are in {cues} on {host}", file=out)
    return code


def ready_voices(plan: str, say: float, *, host: str, tree: str, ssh: str, run, out, err,
                 voices_for: Callable[[list[str]], Voices]) -> dict[str, bytes] | None:
    """Read the plan from the tree on the Pi and render each line its
    sitting may speak, before the prompter starts; None when it cannot be read."""
    where = plan if plan.startswith(("/", "~")) else f"{tree.rstrip('/')}/{plan}"
    try:
        done = run([ssh, "-o", "BatchMode=yes", host, f"cat {on_host(where)}"], stdin=subprocess.DEVNULL,
                   capture_output=True, text=True, timeout=30)
    except subprocess.TimeoutExpired:
        done = None
    if done is None or done.returncode != 0:
        print(f"sit: --say reads the plan from {host}, and {where} could not be read", file=err)
        return None
    try:
        parsed = record.say_ahead(record.parse_plan(json.loads(done.stdout or "")), say)
    except (ValueError, record.PlanError) as exc:
        print(f"sit: the plan {where} on {host}, with --say-ahead {say:g}: {exc}", file=err)
        return None
    lines = plan_lines(parsed, say)
    print(f"sit: rendering {len(lines)} spoken line(s), each slot {say:g} s longer before its NOW "
          f"({parsed.seconds // 60} min {parsed.seconds % 60} s of audio)", file=out, flush=True)
    got = voices_for(lines)
    print(f"sit: {got.summary()}", file=out, flush=True)
    for p in got.problems:
        print(f"sit: {p}", file=err, flush=True)
    room = say - GUARD_S - LEAD_S
    long = sorted(((wav_seconds(got.wavs[ln]), ln) for ln in plan_lines(parsed, say, verbs=("say",))
                   if ln in got.wavs and wav_seconds(got.wavs[ln]) > room), reverse=True)
    if long:
        print(f"sit: {len(long)} take line(s) run past the {room:g} s before their NOW and will be cut there, "
              f"the longest {long[0][0]:.1f} s: {long[0][1]!r}", file=out, flush=True)
    return got.wavs


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("plan", nargs="?", help="the plan, as a path inside the tree on the Pi")
    ap.add_argument("--test-tone", action="store_true", help="play the four tones once, to set the volume")
    ap.add_argument("--again", metavar="FILE_ID", help="passed to record.py: record this file again")
    ap.add_argument("--host", default=HOST)
    ap.add_argument("--tree", default=REMOTE_TREE, help=f"the tree on the Pi (default {REMOTE_TREE})")
    ap.add_argument("--bank", default=REMOTE_BANK, help=f"the bank on the Pi (default {REMOTE_BANK})")
    ap.add_argument("--ssh", default="ssh", help="the ssh program")
    ap.add_argument("--say", action="store_true", help="speak each line in the earbuds before its NOW, so the "
                    "terminal need not be read; Deepgram's voice, else Windows'")
    ap.add_argument("--say-ahead", type=float, default=SAY_AHEAD_S, metavar="S",
                    help=f"with --say: seconds each slot gains before its NOW (default {SAY_AHEAD_S})")
    ap.add_argument("--say-spelling", default=SAY_SPELLING, metavar="TEXT",
                    help=f"how the voice is given the name; the screen and the manifests keep 'emet' "
                         f"(default {SAY_SPELLING!r})")
    ap.add_argument("--say-decoy-spelling", default=SAY_DECOY_SPELLING, metavar="TEXT",
                    help=f"how the voice is given sitting 1's decoy 'Emmett'; the screen and the manifests keep "
                         f"'Emmett' (default {SAY_DECOY_SPELLING!r})")
    ap.add_argument("--say-test", action="store_true",
                    help=f"play 'hey emet' in each spelling of {', '.join(SPELLINGS)}, then the decoy "
                         f"'{TEST_DECOY}' in each of {', '.join(DECOY_SPELLINGS)}, numbered, each number said "
                         "first; a --say-spelling or --say-decoy-spelling not in its list is played last in it")
    ap.add_argument("--say-check", action="store_true",
                    help="play one sample take twice (its line, 3, 2, 1 and NOW, at --say-ahead) and a new "
                         "place's line, as a sitting plays them; about 30 s, nothing recorded")
    args, extra = ap.parse_known_args(argv)
    extra = [a for a in extra if a != "--"]
    spelling, decoy = args.say_spelling.strip(), args.say_decoy_spelling.strip()
    for option, text in (("--say-spelling", spelling), ("--say-decoy-spelling", decoy)):
        if not re.search(r"[A-Za-z]", text) or len(text) > 24 or not text.isprintable():
            ap.error(f"{option} {text!r}: give the word in up to 24 printable characters, with a letter")
    if args.say_test:
        spellings = list(SPELLINGS) + ([spelling] if spelling not in SPELLINGS else [])
        decoys = list(DECOY_SPELLINGS) + ([decoy] if decoy not in DECOY_SPELLINGS else [])
        key = deepgram_key()
        return say_test(spellings, decoys, lambda lines, s, d: render(lines, key=key, spelling=s, decoy_spelling=d),
                        winsound_player())
    if args.say_check:
        if not 0 < args.say_ahead <= 10:
            ap.error("--say-ahead: give seconds above 0 and up to 10")
        got = render(check_lines(args.say_ahead), key=deepgram_key(), spelling=spelling, decoy_spelling=decoy)
        print(f"sit: {got.summary()}")
        for p in got.problems:
            print(f"sit: {p}")
        return say_check(got.wavs, winsound_player(), ahead=args.say_ahead)
    if args.test_tone:
        line = None
        if args.say:
            got = render([SAMPLE_LINE], key=deepgram_key(), spelling=spelling)
            print(f"sit: {got.summary()}")
            line = got.wavs.get(SAMPLE_LINE)
        test_tone(winsound_player(), line=line)
        return 0
    if not args.plan:
        ap.error("name a plan, or --test-tone, --say-test or --say-check")
    if args.again:
        extra = ["--again", args.again] + extra
    said = {"say": args.say_ahead, "spelling": spelling, "decoy_spelling": decoy} if args.say else {}
    return sit(args.plan, extra, host=args.host, tree=args.tree, bank=args.bank, ssh=args.ssh, **said)


if __name__ == "__main__":
    raise SystemExit(main())
