#!/usr/bin/env python3
"""Prompt and record one sitting of the voice bank on the reference body.

Run on the Pi over SSH from the laptop, with a terminal (`ssh -t`), from a
plan in `tools/bank/plans/`. For each file of the plan it starts the
recorder itself, shows each prompt in large text when the recording reaches
that prompt's sample, writes the take's slot and text into the file's
manifest as it goes (`tools/bank/FORMAT.md`), and hashes the file when the
recorder closes it.

Why each rule holds:

    a fixed -d      `arecord -d N` ends the recording by itself. In 0.3 a
                    SIGINT from `timeout` made arecord abort mid-read and
                    leave a bad file (RELEASE_PROCESS.md section 10), so the
                    recorder is never signalled: it runs in a session of its
                    own, a Ctrl-C at the terminal reaches only the prompter,
                    and the prompter waits for -d to run out.
    a 5 s lead      a clip made for --replay needs at least 5 s of room
                    before its first phrase, because the wake decoder first
                    updates its mean about 3 s in (the 0.5 row of the same
                    ledger).
    6 s and 8 s     a prompt every 6 s holds the name and a question said in
                    one breath. A take with a pause gets 8 s: a pause take
                    holds up to 2.5 s more, and a wake_pause take a pause
                    after the name and then a whole sentence
                    (verification-design.md 5.1, "prompts every 6 s (8 s for
                    pause takes)"); the first sitting, 2026-11-25, gave
                    wake_pause 6 s and the maintainer found the text gone too
                    soon. One long take (a paragraph, talk, room tone, a
                    room's response) fills one slot of the length its plan
                    gives.
    100 s at most   a spoiled file costs little.
    the first       prompts are placed in samples from the recording's first
    sample          sample, estimated from the file as the recorder writes
                    it, so a slot in the manifest is where the prompt
                    appeared in the audio, whatever the SSH link's delay.
    read ahead      each prompt screen shows the take after it as "next:",
    and count in    and 3, 2, 1, a second apart, comes before each prompt,
                    which then shows marked NOW. A prompt's sample and its
                    slot stay where they were; only the screen tells the
                    speaker earlier. On the 30 s trial of 2026-11-24 the
                    speech began about 3.4 s after each prompt appeared, over
                    half of a 6 s slot, and the one-breath take came out with
                    a pause after the name. The count-in is a line under the
                    take on screen, which stays until the next NOW: in the
                    first sitting, 2026-11-25, a large count that took the
                    take's place took the text away too soon.
    cues            with `--cues FILE` the prompter adds a line to FILE at
                    each count and each NOW ("count 3 FILE_ID 2 160000
                    due=1795594772.806", 3 s before "now FILE_ID 2 208000
                    due=1795594775.806" in an 8 s file), which
                    tools/bank/sit.py follows over SSH and sounds as quiet
                    tones on the laptop; `due=` is the Pi's clock as the
                    line was written. The terminal bell of `--bell` went
                    unheard in that sitting.
    say ahead       with `--say-ahead S` each take's slot gains S seconds
                    before its NOW, so sit.py `--say` can speak the line in
                    the laptop's earbuds, then the ticks, then the NOW
                    (the maintainer, 2026-12-09: "audibly told the line
                    first", and the ticks 3 s into a 6 s take read as
                    "stop"). The slot in the manifest runs from the start
                    of that window, `prompt_every_s` is the slot as used,
                    and `made_with` names S. The count-in never starts
                    before the window, and a key pressed during it marks
                    the take said before. The cue file then also has a
                    `say` line at each window with the take's kind, its
                    bracketed delivery and its text, and a `file`,
                    `place` and `retakes` line where the prompter waits
                    for a key (CUE_VERBS). The 100 s rule holds for the
                    plan's own slots; the S of each slot is added to it.
    no sound on     a sound would be in the recording, so the prompter starts
    the Pi          no player. By default it writes no bell either. With
                    `--bell` it writes the terminal's bell at each NOW, which
                    the laptop's terminal sounds; through the laptop's
                    speakers that bell is in the recording too, so `--bell`
                    is for earbuds or headphones on the laptop.
    the sheet       `--check` prints the plan with each take numbered through
                    the sitting, and each screen shows that number, so the
                    speaker can read along from paper.
    retakes         `r` marks the take said last as fluffed, and `p` the one
                    before it: the take whose NOW came last, until the next
                    take's NOW, so a slip can be marked while the next line
                    is spoken (the maintainer, 2026-12-09: "There is not
                    enough time after messing up a recording to press r").
                    The take keeps its slot and gains an exclusion with its
                    reason, and its prompt goes again at the end of the
                    file, into a slot the plan held back for it. A retake
                    that finds no slot left is recorded at the same place in
                    a file of its own, straight after, whose `made_with`
                    names the takes it says again (manifest.py lets
                    `retake_of` name a take of the same file only). Each
                    press writes a `mark` cue saying what it found
                    (MARK_RESULTS), which sit.py confirms in the earbuds.
                    An unused slot asks for nothing, so a take marked
                    during one goes to the next slot or the file after.
    consent         a real run refuses a speaker whom the bank's `bank.json`
                    does not list with a consent file that exists.
    the lock        a real run holds the body runner's ~/emet-ci/lock for
                    the whole sitting, in the runner's format, and refuses
                    to start while anyone else holds it: the runner never
                    plays into a bank recording, nor a sitting into its run.
    append-only     a file whose recording or manifest exists is never
                    recorded again, so running a plan a second time resumes
                    it where it stopped.
    --again ID      a file the maintainer wants again is recorded under the
                    next free id (`ID-2`, `ID-3`), its `made_with` naming the
                    recording it replaces. That recording keeps its audio and
                    its manifest, and once the new file has closed, each of
                    its takes not yet excluded is excluded with the reason
                    and the date, so a failed new recording leaves the old one
                    as it was.
    the gain        a plan may set its card's switches: `"capture": {"Auto
    control         Gain Control": "on"}` at its top, and `"off"` on a file.
                    Before each file each control is read, set where it
                    differs and read back, and a file whose control reads
                    otherwise is not recorded: the sitting stops there. The
                    state found at the start goes back, and is read back,
                    when the sitting ends however it ends: at its end, at q,
                    Ctrl-C, a dropped session, SIGTERM or an error. Until it
                    is back, ~/.local/state/emet/record-capture.json holds
                    it, so a run that died with a control changed is put
                    right at the end of the next. ALSA stores the mixer at a
                    clean shutdown (alsa-restore.service on the Pi, read
                    2026-12-01), so a control left off comes back off at
                    boot. The dry run prints each write and runs no amixer.
    the card by     a plan names its card by its ALSA id,
    its id          `plughw:CARD=Device,DEV=0`: the Pi pins no card number,
                    and a power cycle may number the USB cards again.
                    amixer's -c takes the same id (alsa-utils 1.2.14,
                    amixer.c, through alsa-lib's snd_card_get_index, read
                    2026-12-01).
    provenance      each file's log names the plan's sha256, with CRLF read
                    as LF, and the commit in the tree's source.json, which
                    the body runner writes beside the tree it syncs.
    the metres      at each new place the prompter asks for the tape's
                    metres from the robot to the speaker's mouth, and writes
                    them into each manifest there as `distance_m`. Enter
                    alone leaves it null; a number the plan's position gives
                    is used as it stands, and nothing is asked.

How the first sample is estimated: the recorder writes the file a block at a
time, so `now - samples_on_disk / 16000` is never earlier than the true
start and comes closest to it just after a write. The estimate is the
smallest such value seen, and never earlier than the moment the recorder was
launched. How far arecord's blocks lag on the Pi is unmeasured until the
maintainer's 30 s trial, which `label.py` can check against the takes'
onsets.

`--dry-run` records nothing and opens no device: a stub writes a silent wav
of the requested length, a virtual clock runs the schedule at once, and the
schedule is printed while the manifests are written as in a real run.

With `--again`, a dry run reads the bank it is given, prints what it would
change there, changes nothing in it, and runs the schedule against a new
temporary directory.

Usage:
    python3 tools/bank/record.py PLAN [--bank ~/voicebank] [--only ID,...] [--from ID] [--bell]
    python3 tools/bank/record.py PLAN --again FILE_ID [--bank ~/voicebank] [--bell]
    python3 tools/bank/record.py PLAN --dry-run [--bank DIR] [--dry-keys FILE:SLOT:KEY,...] [--say-ahead S]
    python3 tools/bank/record.py PLAN --check
    python3 tools/bank/record.py PLAN --close FILE_ID [--bank ~/voicebank]
Exit:   0 every file recorded or checked, 1 a problem (printed), 2 a refusal
        before anything was recorded, 130 stopped at the terminal.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import math
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.parse
import uuid
import wave
from array import array
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import manifest as bank_files  # noqa: E402  the bank's one reader and writer, beside this file

PLAN_FORMAT = "emet-bank-plan/1"
BANK_FORMAT = "emet-bank/1"

RATE = 16000
CHANNELS = 1
BITS = 16
#: Bytes before the first sample in the canonical PCM wav header that
#: arecord writes. Only the start estimate uses it, and 44 bytes is 22
#: samples, so a longer header would move the estimate by under 2 ms.
HEADER_BYTES = 44

MAX_FILE_S = 100
MIN_LEAD_S = 5
EVERY_S = 6
PAUSE_EVERY_S = 8
#: Takes that hold a pause, and so a slot of PAUSE_EVERY_S.
PAUSED_KINDS = frozenset({"pause", "wake_pause"})
#: After the last slot, so `-d` is a whole number of seconds with the last
#: words inside the file.
TAIL_S = 1
#: How often the prompter looks at the clock, the file and the keys.
POLL_S = 0.005
#: How long after a pause take's first part the prompter shows HOLD, unless
#: the plan's phrase says otherwise: about the time "hey emet, I want to"
#: takes to say.
PAUSE_SAY_S = 1.5
#: The most --say-ahead gives a slot before its NOW.
MAX_AHEAD_S = 10
#: A bracket at the start of a take's text says how to say it ("[rising]"),
#: and is never said (FORMAT.md).
DELIVERY_RE = re.compile(r"^\[([a-z]+)\]\s*")
#: The cue file's lines. `count` and `now` are timed; with --say-ahead,
#: `say` opens a take's window, and `file`, `place` and `retakes` come
#: where the prompter waits for a key. Fields after the first word are
#: either plain (file id, slot, sample) or key=value, each value
#: percent-quoted, so no value holds a space or an "=".
CUE_VERBS = ("count", "now", "say", "file", "place", "retakes", "mark")
#: What a press of r or p found, as its `mark` cue says: a take marked with
#: a slot left for it in this file, one marked with none left (it goes to a
#: file of its own after this one), one marked already, or no take to mark.
MARK_RESULTS = ("marked", "full", "already", "none")

#: FORMAT.md's kinds of a take and of a recording.
TAKE_KINDS = ("wake_pause", "one_breath", "number", "short", "decoy", "pause",
              "long", "talk", "room_tone", "room_response")
RECORDING_KINDS = ("takes", "talk", "room_tone", "soak")
#: A take of these kinds fills one slot whose length the plan sets.
LONG_KINDS = frozenset({"long", "talk", "room_tone", "room_response"})
#: Takes that must not wake the robot.
NO_WAKE_KINDS = frozenset({"decoy", "talk", "room_tone", "room_response"})

#: The microphone by its ALSA id, which a power cycle keeps (card 3 on
#: /proc/asound/cards of the Pi, read 2026-12-01); its number may change.
DEFAULT_DEVICE = "plughw:CARD=Device,DEV=0"
#: The recorder, as RELEASE_PROCESS.md section 10 has it: a fixed -d.
RECORDER = ("arecord", "-D", "{device}", "-f", "S16_LE", "-r", str(RATE), "-c", "1",
            "-d", "{seconds}", "{path}")
#: A capture control a plan sets is a switch, and these are its states.
SWITCH_STATES = ("on", "off")
#: Where a run that changed the mixer keeps the state it found, until it is back.
CAPTURE_STATE_FORMAT = "emet-record-capture/1"
#: What a tape may read, robot to mouth, in metres.
MAX_METRES = 20.0
#: Times the metres are asked at one place before it is left unmeasured.
METRES_TRIES = 3
#: The tree this prompter runs from; the body runner's source.json lies beside it.
TREE = Path(__file__).resolve().parents[2]

ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
#: A speaker is an id and never a name (FORMAT.md).
SPEAKER_RE = re.compile(r"^s[0-9]{2}$")
#: A generated voice's id (FORMAT.md, "A generated bank"). A sitting records
#: a person, so a plan that names one is refused in words that say so.
GENERATED_RE = re.compile(r"^g[0-9]{2,}$")
GENERATED_REFUSAL = ("a generated voice: tools/bank/generate.py builds its audio, and a generated voice is "
                     "never recorded")

#: The line above each prompt, by the take's kind.
INSTRUCTIONS = {
    "wake_pause": "the name, a short pause, then the sentence",
    "one_breath": "in one breath: no pause after the name",
    "number": "in one breath: no pause after the name",
    "short": "in one breath: no pause after the name",
    "decoy": "say only this. It must not wake the robot",
    "pause": "read the first part, hold while HOLD shows, then read the rest",
    "long": "the name, then read the paragraph in one go",
    "talk": "talk as asked. Never say the name",
    "room_tone": "STAY SILENT and keep still. Nothing to say",
    "room_response": "play the sweep on your phone at mouth height, then keep still",
}

KEYS_LINE = "r: redo the take you said last   p: the one before it   Ctrl-C: stop, the file runs on"
EXCLUDE_REASON = "marked a retake at the prompter"
#: Why --again excludes the takes of the recording it replaces.
AGAIN_REASON = "the maintainer asked for this file again; recorded again as {new} (record.py --again)"
#: The seconds counted in before each prompt, a second apart.
COUNT_IN = (3, 2, 1)
#: The terminal's bell, which the laptop's terminal sounds over SSH. Never
#: written unless --bell asks for it.
BEL = chr(7)
BELL_NOTE = ("--bell: the bell rings in this SSH terminal, on the laptop, at each NOW. Use earbuds or "
             "headphones on the laptop: through its speakers the bell is in the recording. Nothing plays on the Pi.")


class PlanError(Exception):
    """A plan that cannot be recorded as written. The message lists every problem."""


@dataclass(frozen=True)
class PlanTake:
    phrase: str
    kind: str
    text: str
    question: str | None
    first_sound: str | None
    expect_wake: bool
    pause_s: float | None = None
    say_s: float | None = None


@dataclass
class PlanFile:
    id: str
    kind: str
    at: str
    where: dict
    every_s: float
    lead_s: float
    retake_slots: int
    takes: list[PlanTake]
    say: str | None = None
    #: A retake file's takes, each with the id of the take it says again.
    entries: list["Entry"] | None = None
    #: The sheet's number of this file's first take, counted through the plan.
    first_number: int = 1
    #: The recording a file made with --again replaces.
    replaces: str | None = None
    #: Each capture control's state for this file: the plan's, then the file's own.
    capture: dict = field(default_factory=dict)
    #: The controls this file sets away from the plan's, which the screen names.
    capture_own: dict = field(default_factory=dict)
    #: Seconds of each slot before its NOW, given by --say-ahead.
    ahead_s: float = 0.0

    @property
    def slots(self) -> int:
        return len(self.takes) + self.retake_slots

    @property
    def slot_s(self) -> float:
        """The slot as recorded, the plan's every_s and the seconds said ahead."""
        return self.every_s + self.ahead_s

    @property
    def seconds(self) -> int:
        return int(round(self.lead_s + self.slot_s * self.slots + TAIL_S))


@dataclass
class Plan:
    id: str
    title: str
    speaker: str
    device: str
    positions: dict
    files: list[PlanFile]
    path: Path | None = None
    #: Each capture control the plan sets, with the state its files take
    #: unless a file says otherwise.
    capture: dict = field(default_factory=dict)
    #: The plan file's sha256 with CRLF read as LF, so a checkout with
    #: either line end names the same plan.
    sha256: str | None = None

    @property
    def seconds(self) -> int:
        return sum(f.seconds for f in self.files)

    def rooms(self) -> set[str]:
        return {f.where["room"] for f in self.files}


def _every_for(kinds: set[str], every: float | None, problems: list[str], fid: str) -> float:
    """The slot length a file's takes allow: 6 s, 8 s with a take that holds
    a pause, and a longer one only for a file of one long kind."""
    want = PAUSE_EVERY_S if kinds & PAUSED_KINDS else EVERY_S
    if every is None:
        if kinds & LONG_KINDS:
            problems.append(f"{fid}: a file of {sorted(kinds & LONG_KINDS)} takes names its every_s")
            return want
        return want
    if kinds & LONG_KINDS:
        if len(kinds) != 1:
            problems.append(f"{fid}: a long take ({sorted(kinds & LONG_KINDS)}) shares a file with {sorted(kinds - LONG_KINDS)}")
        return float(every)
    if float(every) != want:
        problems.append(f"{fid}: every_s {every}; takes of {sorted(kinds)} are prompted every {want} s")
    return float(every)


def card_of(device: str) -> str | None:
    """The card an ALSA device names, by number or by id, as amixer's -c takes it."""
    m = re.match(r"^(?:plug)?hw:(?:CARD=)?([A-Za-z0-9_]+)", device)
    return m.group(1) if m else None


def _capture(value, where: str, problems: list[str]) -> dict[str, str]:
    """The control names a plan's or a file's capture field sets, each on or off."""
    if value is None:
        return {}
    if not isinstance(value, dict) or not value:
        problems.append(f"{where}: capture names each control it sets, on or off")
        return {}
    out: dict[str, str] = {}
    for name, state in value.items():
        if not isinstance(name, str) or not name.strip() or state not in SWITCH_STATES:
            problems.append(f"{where}: capture {name!r} is {state!r}; a control a plan sets is a switch, on or off")
        else:
            out[name] = state
    return out


def parse_plan(doc: dict, path: Path | None = None) -> Plan:
    """Check a plan and expand its phrases into takes. Every rule in the
    module docstring that a plan can break is checked here, before any
    device opens."""
    problems: list[str] = []
    if doc.get("format") != PLAN_FORMAT:
        raise PlanError(f"format is {doc.get('format')!r}; this prompter reads {PLAN_FORMAT!r}")
    pid = doc.get("id", "")
    if not ID_RE.match(str(pid)):
        problems.append(f"plan id {pid!r} is not lowercase letters, digits and hyphens")
    speaker = doc.get("speaker", "")
    if GENERATED_RE.match(str(speaker)):
        problems.append(f"speaker {speaker!r} is {GENERATED_REFUSAL}")
    elif not SPEAKER_RE.match(str(speaker)):
        problems.append(f"speaker {speaker!r} is not an id like s01: a speaker is an id and never a name")
    device = doc.get("device", DEFAULT_DEVICE)
    baseline = _capture(doc.get("capture"), "the plan", problems)
    if baseline and card_of(str(device)) is None:
        problems.append(f"device {device!r} names no card, and the plan sets its capture controls")
    lead = float(doc.get("lead_s", MIN_LEAD_S))
    retake_default = int(doc.get("retake_slots", 1))
    positions = doc.get("positions") or {}
    for key, pos in positions.items():
        for need in ("room", "distance"):
            if not pos.get(need):
                problems.append(f"position {key}: no {need}")
    phrases = doc.get("phrases") or {}
    for key, ph in phrases.items():
        kind = ph.get("kind")
        if kind not in TAKE_KINDS:
            problems.append(f"phrase {key}: kind {kind!r} is not one of FORMAT.md's {TAKE_KINDS}")
        if kind == "pause":
            if "..." not in ph.get("text", ""):
                problems.append(f"phrase {key}: a pause take marks its pause with '...'")
            if not isinstance(ph.get("pause_s"), (int, float)):
                problems.append(f"phrase {key}: a pause take names its pause_s")
    files: list[PlanFile] = []
    seen: set[str] = set()
    for i, fd in enumerate(doc.get("files") or []):
        fid = fd.get("id", f"files[{i}]")
        if not ID_RE.match(str(fid)):
            problems.append(f"{fid}: a file id is lowercase letters, digits and hyphens")
        if fid in seen:
            problems.append(f"{fid}: two files have this id")
        seen.add(fid)
        at = fd.get("at")
        if at not in positions:
            problems.append(f"{fid}: position {at!r} is not in the plan's positions")
            continue
        kind = fd.get("kind", "takes")
        if kind not in RECORDING_KINDS:
            problems.append(f"{fid}: kind {kind!r} is not one of FORMAT.md's {RECORDING_KINDS}")
        takes: list[PlanTake] = []
        for ref in fd.get("takes") or []:
            ph = phrases.get(ref)
            if ph is None:
                problems.append(f"{fid}: phrase {ref!r} is not in the plan's phrases")
                continue
            tkind = ph.get("kind")
            takes.append(PlanTake(
                phrase=ref, kind=tkind, text=ph.get("text", ""), question=ph.get("question"),
                first_sound=ph.get("first_sound"),
                expect_wake=bool(ph.get("expect_wake", tkind not in NO_WAKE_KINDS)),
                pause_s=ph.get("pause_s"), say_s=ph.get("say_s")))
        if not takes:
            problems.append(f"{fid}: no takes")
            continue
        file_lead = float(fd.get("lead_s", lead))
        if file_lead < MIN_LEAD_S:
            problems.append(f"{fid}: lead {file_lead} s; a replay clip needs at least {MIN_LEAD_S} s of room first")
        every = _every_for({t.kind for t in takes}, fd.get("every_s"), problems, fid)
        retakes = int(fd.get("retake_slots", 0 if {t.kind for t in takes} & LONG_KINDS else retake_default))
        for t in takes:
            if t.kind == "pause" and t.pause_s is not None:
                say = t.say_s if t.say_s is not None else PAUSE_SAY_S
                if say + t.pause_s + 1.5 > every:
                    problems.append(f"{fid}: {t.phrase} holds {t.pause_s} s after {say} s, too long for a {every} s slot")
        own = _capture(fd.get("capture"), fid, problems)
        if set(own) - set(baseline):
            problems.append(f"{fid}: capture sets {sorted(set(own) - set(baseline))}, which the plan's own capture "
                            "does not name; the plan names each control with the state the other files take")
        pf = PlanFile(id=fid, kind=kind, at=at, where=dict(positions[at], position=at),
                      every_s=every, lead_s=file_lead, retake_slots=retakes, takes=takes, say=fd.get("say"),
                      capture=dict(baseline, **own),
                      capture_own={k: v for k, v in own.items() if v != baseline.get(k)})
        exact = pf.lead_s + pf.every_s * pf.slots + TAIL_S
        if abs(exact - round(exact)) > 1e-9:
            problems.append(f"{fid}: {exact} s is not a whole number of seconds, which arecord's -d needs")
        if pf.seconds > MAX_FILE_S:
            problems.append(f"{fid}: {pf.seconds} s; a file lasts at most {MAX_FILE_S} s")
        files.append(pf)
    if not files and not problems:
        problems.append("the plan has no files")
    number = 1
    for pf in files:
        pf.first_number = number
        number += len(pf.takes)
    if problems:
        raise PlanError("\n".join(problems))
    return Plan(id=pid, title=doc.get("title", pid), speaker=speaker, device=device,
                positions=positions, files=files, path=path, capture=baseline)


def say_ahead(plan: Plan, seconds: float) -> Plan:
    """The plan with each slot S seconds longer, the S before its NOW, so
    sit.py --say can speak the line first. PlanError lists each problem."""
    s = float(seconds)
    if not (math.isfinite(s) and 0 < s <= MAX_AHEAD_S):
        raise PlanError(f"--say-ahead {seconds}: give seconds above 0 and up to {MAX_AHEAD_S}")
    files = [replace(f, ahead_s=s) for f in plan.files]
    problems = []
    for f in files:
        exact = f.lead_s + f.slot_s * f.slots + TAIL_S
        if abs(exact - round(exact)) > 1e-9:
            problems.append(f"{f.id}: {exact:g} s with --say-ahead {s:g} is not a whole number of seconds, "
                            "which arecord's -d needs")
    if problems:
        raise PlanError("\n".join(problems))
    return replace(plan, files=files)


def delivery_of(text: str) -> tuple[str | None, str]:
    """(the bracketed delivery, the words said), as "[rising] hey emet" gives ("rising", "hey emet")."""
    m = DELIVERY_RE.match(text)
    return (m.group(1), text[m.end():]) if m else (None, text)


def text_sha256(raw: bytes) -> str:
    """A text file's sha256 with its line ends as LF, as generate.py hashes
    its lists, so the laptop's CRLF checkout and the Pi's LF tree agree."""
    return hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest()


def load_plan(path: Path) -> Plan:
    raw = Path(path).read_bytes()
    plan = parse_plan(json.loads(raw.decode("utf-8")), Path(path))
    plan.sha256 = text_sha256(raw)
    return plan


# ---------------------------------------------------------------- the big font

#: A 5 by 7 dot font, one glyph a string, rows split by "/". Large enough to
#: read from about 3 m on a laptop screen at a normal terminal size; a printed
#: sheet (`--check` prints one) covers what the screen cannot.
FONT = {
    "A": ".###./#...#/#...#/#####/#...#/#...#/#...#",
    "B": "####./#...#/#...#/####./#...#/#...#/####.",
    "C": ".###./#...#/#..../#..../#..../#...#/.###.",
    "D": "####./#...#/#...#/#...#/#...#/#...#/####.",
    "E": "#####/#..../#..../####./#..../#..../#####",
    "F": "#####/#..../#..../####./#..../#..../#....",
    "G": ".###./#...#/#..../#.###/#...#/#...#/.####",
    "H": "#...#/#...#/#...#/#####/#...#/#...#/#...#",
    "I": ".###./..#../..#../..#../..#../..#../.###.",
    "J": "..###/...#./...#./...#./...#./#..#./.##..",
    "K": "#...#/#..#./#.#../##.../#.#../#..#./#...#",
    "L": "#..../#..../#..../#..../#..../#..../#####",
    "M": "#...#/##.##/#.#.#/#.#.#/#...#/#...#/#...#",
    "N": "#...#/#...#/##..#/#.#.#/#..##/#...#/#...#",
    "O": ".###./#...#/#...#/#...#/#...#/#...#/.###.",
    "P": "####./#...#/#...#/####./#..../#..../#....",
    "Q": ".###./#...#/#...#/#...#/#.#.#/#..#./.##.#",
    "R": "####./#...#/#...#/####./#.#../#..#./#...#",
    "S": ".####/#..../#..../.###./....#/....#/####.",
    "T": "#####/..#../..#../..#../..#../..#../..#..",
    "U": "#...#/#...#/#...#/#...#/#...#/#...#/.###.",
    "V": "#...#/#...#/#...#/#...#/#...#/.#.#./..#..",
    "W": "#...#/#...#/#...#/#.#.#/#.#.#/#.#.#/.#.#.",
    "X": "#...#/#...#/.#.#./..#../.#.#./#...#/#...#",
    "Y": "#...#/#...#/.#.#./..#../..#../..#../..#..",
    "Z": "#####/....#/...#./..#../.#.../#..../#####",
    "0": ".###./#...#/#..##/#.#.#/##..#/#...#/.###.",
    "1": "..#../.##../..#../..#../..#../..#../.###.",
    "2": ".###./#...#/....#/...#./..#../.#.../#####",
    "3": "#####/...#./..#../...#./....#/#...#/.###.",
    "4": "...#./..##./.#.#./#..#./#####/...#./...#.",
    "5": "#####/#..../####./....#/....#/#...#/.###.",
    "6": "..##./.#.../#..../####./#...#/#...#/.###.",
    "7": "#####/....#/...#./..#../.#.../.#.../.#...",
    "8": ".###./#...#/#...#/.###./#...#/#...#/.###.",
    "9": ".###./#...#/#...#/.####/....#/...#./.##..",
    " ": "...../...../...../...../...../...../.....",
    ",": "...../...../...../...../.##../..#../.#...",
    ".": "...../...../...../...../...../.##../.##..",
    "?": ".###./#...#/....#/...#./..#../...../..#..",
    "!": "..#../..#../..#../..#../..#../...../..#..",
    "'": "..#../..#../.#.../...../...../...../.....",
    "-": "...../...../...../#####/...../...../.....",
    "+": "...../..#../..#../#####/..#../..#../.....",
    ":": "...../.##../.##../...../.##../.##../.....",
    "(": "...#./..#../.#.../.#.../.#.../..#../...#.",
    ")": ".#.../..#../...#./...#./...#./..#../.#...",
    # A bracket marks how a take is said ("[rising]"), which is never said.
    "[": ".###./.#.../.#.../.#.../.#.../.#.../.###.",
    "]": ".###./...#./...#./...#./...#./...#./.###.",
}
GLYPH_W = 6  # five dots and a gap


def big(text: str, width: int) -> list[str]:
    """The text in the dot font, wrapped at words to `width` columns. A
    character the font lacks is drawn as a space."""
    per_line = max(1, width // GLYPH_W)
    lines: list[str] = []
    cur = ""
    for word in text.upper().split():
        while len(word) > per_line:
            if cur:
                lines.append(cur)
                cur = ""
            lines.append(word[:per_line])
            word = word[per_line:]
        if not cur:
            cur = word
        elif len(cur) + 1 + len(word) <= per_line:
            cur += " " + word
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    out: list[str] = []
    for n, line in enumerate(lines):
        if n:
            out.append("")
        rows = [""] * 7
        for ch in line:
            glyph = FONT.get(ch, FONT[" "]).split("/")
            for r in range(7):
                rows[r] += glyph[r].replace("#", "█").replace(".", " ") + " "
        out.extend(r.rstrip() for r in rows)
    return out


# ---------------------------------------------------------------- what the prompter talks to

class RealClock:
    def now(self) -> float:
        return time.monotonic()

    def sleep(self, s: float) -> None:
        time.sleep(s)


class VirtualClock:
    """The dry run's clock, which a sleep moves on at once."""

    def __init__(self) -> None:
        self.t = 0.0

    def now(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.t += max(0.0, s)


class NoKeys:
    """No key is ever pressed; every question between files is answered Enter."""

    def poll(self, file_id: str, slot: int) -> str | None:
        return None

    def ask(self, prompt: str) -> str:
        return "go"

    def line(self, prompt: str) -> str:
        """A line typed and ended with Enter; here always an empty one."""
        return ""


class ScriptedKeys(NoKeys):
    """Keys pressed while a given slot of a given file is on screen, each
    once: {(file_id, slot_index): key}. The dry run's --dry-keys and the
    tests use it. `answers` answer the questions between files, and `lines`
    the lines asked for, in turn."""

    def __init__(self, presses: dict[tuple[str, int], str], answers: list[str] | None = None,
                 lines: list[str] | None = None) -> None:
        self.presses = dict(presses)
        self.answers = list(answers or [])
        self.lines = list(lines or [])
        self.asked: list[str] = []

    def poll(self, file_id: str, slot: int) -> str | None:
        return self.presses.pop((file_id, slot), None)

    def ask(self, prompt: str) -> str:
        return self.answers.pop(0) if self.answers else "go"

    def line(self, prompt: str) -> str:
        self.asked.append(prompt)
        return self.lines.pop(0) if self.lines else ""


class TerminalKeys:
    """Single keys from the SSH terminal, without waiting for Enter. The
    terminal is put in cbreak mode, which keeps Ctrl-C as an interrupt, and
    restored on exit."""

    def __enter__(self) -> "TerminalKeys":
        self.fd = sys.stdin.fileno()
        if os.name == "posix":
            import termios
            import tty
            self._saved = termios.tcgetattr(self.fd)
            tty.setcbreak(self.fd)
        return self

    def __exit__(self, *exc: object) -> None:
        if os.name == "posix":
            import termios
            termios.tcsetattr(self.fd, termios.TCSADRAIN, self._saved)

    def _read(self, timeout: float | None) -> str | None:
        if os.name == "posix":
            import select
            ready, _, _ = select.select([self.fd], [], [], timeout)
            return os.read(self.fd, 1).decode(errors="replace") if ready else None
        import msvcrt  # the laptop, for trying the screen out
        end = None if timeout is None else time.monotonic() + timeout
        while not msvcrt.kbhit():
            if end is not None and time.monotonic() >= end:
                return None
            time.sleep(0.01)
        return msvcrt.getwch()

    def poll(self, file_id: str, slot: int) -> str | None:
        return self._read(0)

    def ask(self, prompt: str) -> str:
        print(prompt, flush=True)
        while True:
            ch = self._read(None)
            if ch in ("\r", "\n"):
                return "go"
            if ch in ("s", "q"):
                return {"s": "skip", "q": "quit"}[ch]

    def line(self, prompt: str) -> str:
        """A short line ended by Enter. cbreak mode echoes nothing, so each
        key is written back here, and a backspace takes the last one away."""
        print(prompt, flush=True)
        typed = ""
        while True:
            ch = self._read(None)
            if ch in ("\r", "\n"):
                print(flush=True)
                return typed
            if ch in ("\x7f", "\b"):
                if typed:
                    typed = typed[:-1]
                    sys.stdout.write("\b \b")
            elif ch and ch.isprintable() and len(typed) < 12:
                typed += ch
                sys.stdout.write(ch)
            sys.stdout.flush()


def next_line(entry: "Entry | None") -> str:
    """The read-ahead under a prompt, naming the take the next slot asks for."""
    if entry is None:
        return "next: nothing more in this file"
    if entry.take.kind in SILENT_KINDS:
        return f"next{sheet_mark(entry)}: ({INSTRUCTIONS[entry.take.kind]})"
    return f"next{sheet_mark(entry)}: {prompt_words(entry.take, 1) if entry.take.kind == 'pause' else entry.take.text}"


#: Kinds whose text describes the take and is never said: the screen shows
#: their instruction alone, with no words in the large letters (ledger L140:
#: "nobody speaks" in the words' place was read aloud into
#: v1s1-01-a-near-room-tone-2, 2026-12-07).
SILENT_KINDS = frozenset({"room_tone"})


def screen_words(t: PlanTake, part: int) -> str | None:
    """The words the screen shows in large letters for a take, or None for a take with nothing to say."""
    return None if t.kind in SILENT_KINDS else prompt_words(t, part)


def sheet_mark(entry: "Entry | None") -> str:
    return "" if entry is None or entry.number is None else f" (sheet {entry.number})"


class Screen:
    """The SSH terminal: one prompt at a time, cleared between prompts, and
    fitted to the terminal's rows as well as its columns."""

    CLEAR = "\x1b[2J\x1b[H"

    def __init__(self, out=None, plain: bool = False, width: int | None = None, bell: bool = False,
                 height: int | None = None) -> None:
        self.out = out or sys.stdout
        self.plain = plain
        self.width = width
        self.height = height
        self.bell = bell
        #: The take on screen, (file id, head, instruction, words), kept
        #: until the next NOW so the count-in can sit under it.
        self._take: tuple[str, str, str, str | None] | None = None

    def _write(self, text: str) -> None:
        try:
            self.out.write(text)
            self.out.flush()
        except OSError:
            pass  # the SSH session has gone; the recorder runs on regardless

    def _size(self) -> tuple[int, int]:
        size = shutil.get_terminal_size((100, 30))
        return self.width or size.columns, self.height or size.lines

    def _head(self, f: PlanFile, slot: int, entry: "Entry | None", pos: int) -> str:
        return (f"{f.id}   prompt {slot + 1} of {f.slots}{sheet_mark(entry)}   {where_line(f)}"
                f"   {pos / RATE:5.1f} s")

    def _render(self, head: str, instruction: str, words: str | None, count: str | None,
                upcoming: "Entry | None") -> str:
        """The screen as text the terminal can hold without scrolling: the
        take, then the count-in on a line of its own (never in the take's
        place), then "next:". When that is taller than the terminal, the
        blank lines and the keys line go first, then the large letters give
        way to plain words, and last the bottom is cut, so the head, the
        instruction and the first words always show. At 100 by 30, 354 of
        sitting 1 and 2's 1035 count-in screens were taller than the
        terminal before this (the review of 2026-11-25)."""
        cols, rows = self._size()
        tail = ([count] if count else []) + [next_line(upcoming)]
        lines: list[str] = []
        for large, spaced in ((not self.plain, True), (not self.plain, False), (False, False)):
            body = [] if not words else (big(words, cols) if large else [words])
            blocks = [[head]] + ([[instruction]] if instruction else []) + ([body] if body else []) + [tail]
            if spaced:
                blocks.append([KEYS_LINE])
                lines = [ln for i, b in enumerate(blocks) for ln in ([""] if i else []) + b]
            else:
                lines = [ln for b in blocks for ln in b]
            if screen_rows(lines, cols) <= rows - 1:
                return "\n".join(lines) + "\n"
        kept, used = [], 0
        for ln in lines:
            room = rows - 1 - used
            if room <= 0:
                break
            if screen_rows([ln], cols) > room:
                kept.append(ln[:room * cols])  # a paragraph keeps its first words
                break
            kept.append(ln)
            used += screen_rows([ln], cols)
        return "\n".join(kept) + "\n"

    def waiting(self, f: PlanFile, upcoming: "Entry | None", pos: int) -> None:
        """The screen while the lead runs, before the first prompt."""
        self._take = (f.id, f"{f.id}   recording   {where_line(f)}",
                      f"the room first: the first prompt comes at {f.lead_s:g} s", None)
        self._write(self.CLEAR + self._render(*self._take[1:], None, upcoming))

    def countdown(self, f: PlanFile, slot: int, n: int, upcoming: "Entry | None", pos: int) -> None:
        """n seconds to the coming prompt, under the take still on screen,
        which is no longer marked NOW."""
        if self._take is None or self._take[0] != f.id:
            self._take = (f.id, f"{f.id}   {where_line(f)}", "", None)
        _fid, head, instruction, words = self._take
        if instruction.startswith("NOW: "):
            instruction = instruction[len("NOW: "):]
        get_ready = INSTRUCTIONS[upcoming.take.kind] if upcoming is not None else ""
        self._write(self.CLEAR + self._render(head, instruction, words, f"next prompt in {n} s: {get_ready}",
                                              upcoming))

    def show(self, f: PlanFile, slot: int, entry: "Entry | None", part: int, pos: int,
             upcoming: "Entry | None" = None) -> None:
        if entry is None:
            words, instruction = "nothing", "keep still: this slot was kept for a retake"
        else:
            t = entry.take
            words = screen_words(t, part)
            instruction = INSTRUCTIONS[t.kind] + ("   (again)" if entry.retake_of else "")
            if part == 1:
                instruction = "NOW: " + instruction
        ring = BEL if self.bell and entry is not None and part == 1 else ""
        self._take = (f.id, self._head(f, slot, entry, pos), instruction, words)
        self._write(ring + self.CLEAR + self._render(*self._take[1:], None, upcoming))

    def listen(self, f: PlanFile, slot: int, entry: "Entry", pos: int, now_at: int,
               upcoming: "Entry | None" = None) -> None:
        """The take whose line the laptop speaks now, before its NOW at now_at."""
        t = entry.take
        instruction = (f"LISTEN: at NOW, {INSTRUCTIONS[t.kind]}" + ("   (again)" if entry.retake_of else ""))
        self._take = (f.id, self._head(f, slot, entry, pos), instruction, screen_words(t, 1) and t.text)
        self._write(self.CLEAR + self._render(*self._take[1:], None, upcoming))

    def note(self, text: str) -> None:
        self._write(text + "\n")


def screen_rows(lines: list[str], cols: int) -> int:
    """The rows these lines take on a terminal this wide, each wrapped."""
    return sum(max(1, -(-len(ln) // cols)) for ln in lines)


class DryScreen:
    """The dry run's screen: one line a prompt and one a count-in, which is
    the schedule. With --bell it marks each NOW the bell would ring at."""

    def __init__(self, out=None, bell: bool = False) -> None:
        self.out = out or sys.stdout
        self.bell = bell

    def waiting(self, f: PlanFile, upcoming: "Entry | None", pos: int) -> None:
        pass

    def countdown(self, f: PlanFile, slot: int, n: int, upcoming: "Entry | None", pos: int) -> None:
        if n == COUNT_IN[0]:
            print(f"  {pos / RATE:6.1f} s  {pos:>8}  {slot + 1:02d}.0  count in "
                  + ", ".join(str(c) for c in COUNT_IN), file=self.out)

    def show(self, f: PlanFile, slot: int, entry: "Entry | None", part: int, pos: int,
             upcoming: "Entry | None" = None) -> None:
        if entry is None:
            line = "(kept for a retake, unused)"
        else:
            t = entry.take
            line = f"{t.kind:<13} {prompt_words(t, part)}"
            if entry.retake_of:
                line += f"   (again: {entry.retake_of})"
            if self.bell and part == 1:
                line += "   (bell)"
        print(f"  {pos / RATE:6.1f} s  {pos:>8}  {slot + 1:02d}.{part}  {line}", file=self.out)

    def listen(self, f: PlanFile, slot: int, entry: "Entry", pos: int, now_at: int,
               upcoming: "Entry | None" = None) -> None:
        print(f"  {pos / RATE:6.1f} s  {pos:>8}  {slot + 1:02d}.s  said ahead, {(now_at - pos) / RATE:g} s "
              "to its NOW", file=self.out)

    def note(self, text: str) -> None:
        print(text, file=self.out)


class CueScreen:
    """A line a cue in a file, ahead of the screen it wraps: `count N` at
    each count-in and `now` at each prompt, with the file, the prompt and
    the sample, and `due=` the Pi's clock when it was written, so the
    laptop can drop a cue that reaches it late. tools/bank/sit.py follows the
    file from the laptop. A cue that cannot be written is lost; the
    recording never waits for it."""

    def __init__(self, inner, path: Path, wall: Callable[[], float] = time.time, spoken: bool = False) -> None:
        self.inner = inner
        self.path = path
        self.wall = wall
        #: With --say-ahead: the `say`, `file`, `place` and `retakes` lines too.
        self.spoken = spoken
        path.parent.mkdir(parents=True, exist_ok=True)

    def _cue(self, line: str) -> None:
        try:
            with open(self.path, "a", encoding="utf-8", newline="\n") as fh:
                fh.write(line + "\n")
        except OSError:
            pass

    def waiting(self, f: PlanFile, upcoming: "Entry | None", pos: int) -> None:
        self.inner.waiting(f, upcoming, pos)

    def countdown(self, f: PlanFile, slot: int, n: int, upcoming: "Entry | None", pos: int) -> None:
        self._cue(f"count {n} {f.id} {slot + 1} {pos} due={self.wall():.3f}")
        self.inner.countdown(f, slot, n, upcoming, pos)

    def show(self, f: PlanFile, slot: int, entry: "Entry | None", part: int, pos: int,
             upcoming: "Entry | None" = None) -> None:
        if entry is not None and part == 1:
            self._cue(f"now {f.id} {slot + 1} {pos} due={self.wall():.3f}")
        self.inner.show(f, slot, entry, part, pos, upcoming=upcoming)

    def listen(self, f: PlanFile, slot: int, entry: "Entry", pos: int, now_at: int,
               upcoming: "Entry | None" = None) -> None:
        """The `say` line, with the take's kind, delivery and text, and `until=`,
        the Pi's clock at its NOW, so the laptop can end the line before the NOW tone."""
        wall = self.wall()
        t = entry.take
        delivery, words = delivery_of(t.text)
        fields = {"kind": t.kind, "delivery": delivery or "", "text": words,
                  "again": "1" if entry.retake_of else "0",
                  "hold": f"{t.pause_s:g}" if t.kind == "pause" and t.pause_s is not None else "",
                  "for": f"{f.every_s:g}"}
        self._cue(f"say {f.id} {slot + 1} {pos} due={wall:.3f} until={wall + (now_at - pos) / RATE:.3f} "
                  + cue_fields(fields))
        tell(self.inner, "listen", f, slot, entry, pos, now_at, upcoming=upcoming)

    def file(self, f: PlanFile, moved: bool = False) -> None:
        """The `file` line, at a file's start screen, which waits for Enter;
        `moved=1` when the file is at a new place, so the laptop says where
        before Enter (ledger L141)."""
        if self.spoken:
            kinds = {t.kind for t in f.takes}
            long = f.takes[0] if len(kinds) == 1 and kinds <= LONG_KINDS else None
            self._cue(f"file {f.id} due={self.wall():.3f} " + cue_fields({
                "kind": f.kind, "where": where_line(f), "take": long.kind if long else "",
                "text": long.text if long else "", "for": f"{f.every_s:g}" if long else "",
                "moved": "1" if moved else "0"}))

    def place(self, f: PlanFile, ask: bool) -> None:
        """The `place` line, at a new place, before the metres are asked for there."""
        if self.spoken:
            self._cue(f"place {f.id} due={self.wall():.3f} " + cue_fields({"where": where_line(f),
                                                                           "ask": "1" if ask else "0"}))

    def retakes(self, f: PlanFile, n: int) -> None:
        """The `retakes` line, for takes left over, which wait for Enter or s."""
        if self.spoken:
            self._cue(f"retakes {f.id} due={self.wall():.3f} " + cue_fields({"n": str(n)}))

    def mark(self, f: PlanFile, slot: int, key: str, take: str | None, result: str, pos: int,
             next_now: int | None) -> None:
        """The `mark` line, at each press of r or p, with what it found and
        `until=`, the Pi's clock at the next NOW, so the laptop confirms it
        before that NOW. Written with or without --say-ahead."""
        wall = self.wall()
        until = "" if next_now is None else f" until={wall + (next_now - pos) / RATE:.3f}"
        self._cue(f"mark {f.id} {slot + 1} {pos} due={wall:.3f}{until} "
                  + cue_fields({"key": key, "take": take or "", "result": result}))

    def note(self, text: str) -> None:
        self.inner.note(text)


def cue_fields(fields: dict[str, str]) -> str:
    """key=value words, each value percent-quoted, so none holds a space or an "="."""
    return " ".join(f"{k}={urllib.parse.quote(v, safe='')}" for k, v in fields.items())


def tell(screen, name: str, *args, **kwargs) -> None:
    """Call the screen's method of this name, when it has one; a screen
    from before --say-ahead has no `listen`, `file`, `place` or `retakes`."""
    method = getattr(screen, name, None)
    if method is not None:
        method(*args, **kwargs)


def with_cues(screen, path: Path | None, spoken: bool = False):
    """The screen, with its cues written to path when one is named."""
    return screen if path is None else CueScreen(screen, path.expanduser(), spoken=spoken)


def prompt_words(t: PlanTake, part: int) -> str:
    """A pause take shows its first part, then HOLD, then the rest."""
    if t.kind != "pause":
        return t.text
    first, _, rest = t.text.partition("...")
    return {1: first.strip(), 2: "HOLD", 3: rest.strip()}[part]


def where_line(f: PlanFile) -> str:
    w = f.where
    bits = [w["room"], w["distance"]]
    if w.get("facing"):
        bits.append(f"facing {w['facing']}")
    if w.get("noise"):
        bits.append(f"noise: {w['noise']}")
    bits.extend(f"{name} {state}" for name, state in f.capture_own.items())
    return ", ".join(bits)


# ---------------------------------------------------------------- recording one file

@dataclass
class Entry:
    take: PlanTake
    retake_of: str | None = None
    #: The take's number on the printed sheet.
    number: int | None = None


@dataclass
class FileResult:
    id: str
    manifest: Path
    wav: Path
    sha256: str | None = None
    takes: int = 0
    marked: int = 0
    leftover: list[Entry] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    stopped: bool = False
    unprompted: int = 0
    peak_dbfs: float | None = None
    clipped: int = 0


class Stopped(Exception):
    """Ctrl-C or a dropped SSH session while prompting."""


class StartEstimate:
    """When the recording's first sample was captured, on the prompter's clock."""

    def __init__(self, wav: Path, launched: float) -> None:
        self.wav = wav
        self.launched = launched
        self.best: float | None = None

    def update(self, now: float) -> None:
        try:
            size = os.stat(self.wav).st_size
        except OSError:
            return
        n = (size - HEADER_BYTES) // 2
        if n > 0:
            cand = now - n / RATE
            if self.best is None or cand < self.best:
                self.best = cand

    @property
    def t0(self) -> float:
        return self.launched if self.best is None else max(self.launched, self.best)

    def position(self, now: float) -> int:
        return int(round((now - self.t0) * RATE))


def recorder_command(template, device: str, seconds: int, path: Path) -> list[str]:
    return [part.format(device=device, seconds=seconds, path=str(path)) for part in template]


def write_json(path: Path, doc: dict) -> None:
    """Replace the file whole, so a reader never sees half a manifest. A
    manifest in progress has no hash yet, so `manifest.write`, which checks
    first, writes only the closed one; this lays it out the same way."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(bank_files.dump(doc), encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def _num(x: float) -> float | int:
    return int(x) if float(x).is_integer() else x


def read_capture_level(device: str) -> str | None:
    """The card's capture controls as amixer prints them, for the manifest.
    amixer reads the mixer only and opens no stream."""
    card = card_of(device)
    if not card or not shutil.which("amixer"):
        return None
    try:
        out = subprocess.run(["amixer", "-c", card, "scontents"], capture_output=True,
                             text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    parts, name = [], None
    for line in out.splitlines():
        hit = re.match(r"^Simple mixer control '(.+)',\d+", line)
        if hit:
            name = hit.group(1)
        elif name and re.match(r"^\s+(Mono|Front Left|Front Right):", line):
            parts.append(f"{name}: {line.split(':', 1)[1].strip()}")
    return "; ".join(parts) or None


# ---------------------------------------------------------------- the capture controls

def amixer_command(card: str, control: str, state: str | None = None) -> list[str]:
    """amixer's read of one control, or its write of one state."""
    if state is None:
        return ["amixer", "-c", card, "sget", control]
    return ["amixer", "-q", "-c", card, "sset", control, state]


def switch_state(text: str) -> str | None:
    """'on' or 'off' when every channel line amixer printed for a control
    ends in that state, as `  Mono: Playback [on]` does; else None."""
    states = {hits[-1] for hits in (re.findall(r"\[(on|off)\]", ln) for ln in text.splitlines()) if hits}
    return states.pop() if len(states) == 1 else None


class Amixer:
    """One card's switches through amixer, which reads and writes the mixer
    and opens no stream. The tests stand a fake in for `run`."""

    dry = False

    def __init__(self, card: str, run=subprocess.run) -> None:
        self.card = card
        self.run = run

    def command(self, control: str, state: str | None = None) -> list[str]:
        return amixer_command(self.card, control, state)

    def read(self, control: str) -> str | None:
        try:
            done = self.run(self.command(control), capture_output=True, text=True, timeout=5)
        except (OSError, subprocess.SubprocessError):
            return None
        return switch_state(done.stdout or "") if done.returncode == 0 else None

    def write(self, control: str, state: str) -> None:
        try:
            self.run(self.command(control, state), capture_output=True, text=True, timeout=5)
        except (OSError, subprocess.SubprocessError):
            pass  # the read-back says whether it took


class DryMixer:
    """The dry run's mixer: each control starts as the plan has it, a write
    is kept, and amixer never runs."""

    dry = True

    def __init__(self, card: str, start: dict[str, str]) -> None:
        self.card = card
        self.state = dict(start)

    def command(self, control: str, state: str | None = None) -> list[str]:
        return amixer_command(self.card, control, state)

    def read(self, control: str) -> str | None:
        return self.state.get(control)

    def write(self, control: str, state: str) -> None:
        self.state[control] = state


def capture_state_path() -> Path:
    """Where a run that changed the mixer keeps the state it found until it is back."""
    return Path.home() / ".local" / "state" / "emet" / "record-capture.json"


class Capture:
    """A plan's capture controls through one sitting: each file's state set
    and read back before its recorder starts, and the state found at the
    start put back when the sitting ends."""

    def __init__(self, plan: Plan, mixer, note: Callable[[str], None], state_path: Path | None) -> None:
        self.plan = plan
        self.mixer = mixer
        self.note = note
        self.state_path = state_path
        #: The state to put back at the end, once read.
        self.found: dict[str, str] | None = None

    def _tag(self) -> str:
        return " (a dry run: amixer is not run)" if self.mixer.dry else ""

    def _left(self) -> dict[str, str]:
        """The state an earlier run found and never put back, from its note."""
        if self.state_path is None or not self.state_path.exists():
            return {}
        try:
            doc = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.note(f"{self.state_path} cannot be read; the state found now is put back at the end")
            return {}
        if doc.get("format") != CAPTURE_STATE_FORMAT or doc.get("card") != self.mixer.card:
            return {}
        return {k: v for k, v in (doc.get("found") or {}).items() if k in self.plan.capture and v in SWITCH_STATES}

    def start(self) -> list[str]:
        """Read each control once; a control that cannot be read refuses the sitting."""
        if self.found is not None:
            return []
        now: dict[str, str] = {}
        problems = []
        for name in self.plan.capture:
            state = self.mixer.read(name)
            if state is None:
                problems.append(f"{name} on card {self.mixer.card} does not read as on or off "
                                f"({shlex.join(self.mixer.command(name))}), and the plan sets it for each file")
            else:
                now[name] = state
        if problems:
            return problems
        found = dict(now)
        left = self._left()
        if left:
            found.update(left)
            self.note(f"an earlier sitting changed the capture controls and never put them back ({self.state_path}); "
                      "it found " + ", ".join(f"{k} {v}" for k, v in left.items()) + ", which goes back at the end")
        for name, state in now.items():
            if name not in left and state != self.plan.capture[name]:
                self.note(f"{name} is {state} at the start, where the plan's files take {self.plan.capture[name]} "
                          "outside any block. A sitting stopped inside a block leaves a note, and there is none, so "
                          f"{state} is taken as chosen: each file is set as the plan says, and {state} goes back at the end")
        self.found = found
        return []

    def _keep_found(self) -> None:
        if self.state_path is None:
            return
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        doc = {"format": CAPTURE_STATE_FORMAT, "card": self.mixer.card, "found": self.found,
               "by": "tools/bank/record.py", "plan": self.plan.id}
        tmp = self.state_path.with_name(self.state_path.name + ".tmp")
        tmp.write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8", newline="\n")
        os.replace(tmp, self.state_path)

    def apply(self, f: PlanFile) -> list[str]:
        """Set each control to the file's state where it differs, and read
        it back. A problem means the file must not be recorded."""
        problems = self.start()
        if problems:
            return problems
        for name, want in f.capture.items():
            now = self.mixer.read(name)
            if now == want:
                continue
            self._keep_found()
            self.mixer.write(name, want)
            back = self.mixer.read(name)
            if back != want:
                return [f"{f.id}: {name} reads {back or 'nothing'} after it was set {want}; this file is not "
                        "recorded and the sitting stops here"]
            self.note(f"{f.id}: {name} set {want}, read back {back} (it was {now or 'unread'}){self._tag()}")
        return []

    def restore(self) -> list[str]:
        """Put back the state found at the start and read it back; print both."""
        if self.found is None:
            return []
        problems = []
        for name, was in self.found.items():
            now = self.mixer.read(name)
            if now != was:
                self.mixer.write(name, was)
                now = self.mixer.read(name)
            if now == was:
                self.note(f"{name}: {was} at the start, {now} now, read back{self._tag()}")
            else:
                problems.append(f"{name} reads {now or 'nothing'} after it was put back {was}: set it with "
                                + shlex.join(self.mixer.command(name, was)))
        for p in problems:
            self.note(f"problem: {p}")
        if not problems and self.state_path is not None:
            self.state_path.unlink(missing_ok=True)
        return problems


# ---------------------------------------------------------------- what the log says recorded it

def read_source(tree: Path) -> tuple[Path, dict | None, str | None]:
    """(where source.json is, its record, why it could not be read). The
    body runner writes it beside the tree it syncs."""
    path = tree.parent / "source.json"
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return path, None, "there is none"
    except (OSError, ValueError) as exc:
        return path, None, f"it cannot be read ({type(exc).__name__})"
    if not isinstance(doc, dict) or not isinstance(doc.get("head"), str):
        return path, None, "it names no head"
    return path, doc, None


def provenance(plan: Plan, tree: Path) -> list[str]:
    """The log's lines naming the plan and the tree that recorded the file."""
    where = plan.path.as_posix() if plan.path is not None else f"plan {plan.id}, read from no file"
    lines = [f"plan: {where}, sha256 {plan.sha256 or 'unknown'} (CRLF read as LF)"]
    path, doc, why = read_source(tree)
    if doc is None:
        lines.append(f"tree: {tree}, its commit unknown: {path} {why}")
    else:
        lines.append(f"tree: {doc['head']} ({doc.get('kind', 'kind unstated')}, {doc.get('ref', 'ref unstated')}), "
                     f"from {path}")
    return lines


# ---------------------------------------------------------------- the metres at each place

def parse_metres(text: str) -> float | None:
    """The tape's metres as typed: None for nothing, else a number above 0
    and up to MAX_METRES, to the centimetre. ValueError says what is wrong."""
    t = text.strip().lower().removesuffix("m").strip().replace(",", ".")
    if not t:
        return None
    try:
        m = round(float(t), 2)
    except ValueError:
        raise ValueError(f"{text.strip()!r} is not a number of metres") from None
    if not (math.isfinite(m) and 0 < m <= MAX_METRES):
        raise ValueError(f"{t} m is outside 0 to {MAX_METRES:g} m, to the centimetre")
    return m


def ask_metres(f: PlanFile, keys, screen) -> float | None:
    """Ask for the tape's metres at the place a file is recorded."""
    for _ in range(METRES_TRIES):
        text = keys.line(f"\nAt a new place, {where_line(f)}: type the tape's metres from the robot to your mouth, "
                         "then Enter. Enter alone leaves it unmeasured.")
        try:
            m = parse_metres(text)
        except ValueError as exc:
            screen.note(f"{exc}; type it again")
            continue
        screen.note(f"{f.at}: {m:g} m, written into each manifest at this place" if m is not None
                    else f"{f.at}: no metres given; distance_m stays null")
        return m
    screen.note(f"{f.at}: no metres after {METRES_TRIES} tries; distance_m stays null")
    return None


def manifest_head(f: PlanFile, plan: Plan, device: str, level: str | None,
                  started: datetime.datetime) -> dict:
    w = f.where
    return {
        "format": BANK_FORMAT,
        "id": f.id,
        "path": f"audio/{f.id}.wav",
        "sha256": None,
        "sample_rate": RATE, "channels": CHANNELS, "bits": BITS,
        "frames": None, "duration_s": None,
        "recorded": started.date().isoformat(),
        "start_time": started.isoformat(timespec="seconds"),
        "device": device, "capture_level": level,
        "room": w["room"], "position": w["position"],
        "distance": w["distance"], "distance_m": w.get("distance_m"), "facing": w.get("facing"),
        "speaker": plan.speaker, "noise": w.get("noise"),
        "kind": f.kind,
        "lead_s": _num(f.lead_s), "prompt_every_s": _num(f.slot_s),
        # manifest.plan_of reads the plan back from this text, and replay.py takes a plan as one sitting.
        "made_with": f"tools/bank/record.py, plan {plan.id}" + (
            f"; each prompt said {f.ahead_s:g} s ahead of its NOW" if f.ahead_s else "") + (
            "; says again " + ", ".join(sorted({str(e.retake_of) for e in f.entries})) if f.entries else "") + (
            f"; again for {f.replaces}" if f.replaces else ""),
        "takes": [],
    }


def manifest_text(t: PlanTake) -> str:
    """The prompt as the manifest keeps it. A pause take's held pause is
    written into its text, as `[hold 1.5 s]` where the plan has `...`,
    since a take has no field for it; label.py drops the brackets before it
    compares words."""
    if t.kind != "pause":
        return t.text
    first, _, rest = t.text.partition("...")
    return f"{first.strip()} [hold {t.pause_s:g} s] {rest.strip()}"


def take_record(f: PlanFile, n: int, entry: Entry, start: int) -> dict:
    """A take as FORMAT.md has it. `retake_of` names only a take of this
    recording, as manifest.py requires, so a take said again in a retake
    file of its own is linked by that file's `made_with` instead."""
    t = entry.take
    same_file = entry.retake_of if entry.retake_of and entry.retake_of.startswith(f.id + "/") else None
    return {
        "id": f"{f.id}/{n:02d}",
        "kind": t.kind,
        "text": manifest_text(t),
        "question": t.question,
        "first_sound": t.first_sound,
        "slot": {"start": start, "end": None},
        "expect_wake": t.expect_wake,
        "retake_of": same_file,
        "exclude": None,
    }


def close_wav(path: Path) -> tuple[str, int, float, int]:
    """sha256, frames, peak in dBFS and samples at full scale, after a check
    that the recorder wrote what the bank holds."""
    with wave.open(str(path), "rb") as w:
        if (w.getframerate(), w.getnchannels(), w.getsampwidth()) != (RATE, CHANNELS, BITS // 8):
            raise ValueError(f"{path.name}: {w.getframerate()} Hz, {w.getnchannels()} channel(s), "
                             f"{8 * w.getsampwidth()} bits; the bank holds {RATE} Hz mono 16-bit")
        frames = w.getnframes()
        x = array("h")
        x.frombytes(w.readframes(frames))
    if sys.byteorder == "big":
        x.byteswap()
    peak = max((max(x), -min(x))) if len(x) else 0
    peak_db = 20 * math.log10(peak / 32768) if peak else float("-inf")
    clipped = x.count(32767) + x.count(-32768)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return digest, frames, peak_db, clipped


def record_file(f: PlanFile, plan: Plan, bank: Path, *, clock, screen, keys, recorder,
                popen=subprocess.Popen, device: str, level: Callable[[str], str | None],
                today: str, wall: Callable[[], datetime.datetime], made_by: list[str] | None = None) -> FileResult:
    wav = bank / "audio" / f"{f.id}.wav"
    man = bank / "manifests" / f"{f.id}.json"
    res = FileResult(id=f.id, manifest=man, wav=wav)
    for p in (wav, man):
        if p.exists():
            res.problems.append(f"{f.id}: {p} exists; the bank is append-only, so this file is not recorded again")
            return res
    for d in (wav.parent, man.parent, bank / "logs"):
        d.mkdir(parents=True, exist_ok=True)
    cmd = recorder_command(recorder, device, f.seconds, wav)
    doc = manifest_head(f, plan, device, level(device), wall())
    log = open(bank / "logs" / f"{f.id}.txt", "w", encoding="utf-8")
    log.write(f"command: {' '.join(cmd)}\nlaunched: {doc['start_time']}\n")
    log.writelines(line + "\n" for line in made_by or [])
    log.flush()
    kwargs = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": log}
    if os.name == "posix":
        kwargs["start_new_session"] = True  # a Ctrl-C at the terminal never reaches the recorder
    else:
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    launched = clock.now()
    try:
        proc = popen(cmd, **kwargs)
    except BaseException:
        log.close()
        raise
    est = StartEstimate(wav, launched)
    queue = (list(f.entries) if f.entries else
             [Entry(t, number=f.first_number + i) for i, t in enumerate(f.takes)])
    #: What each slot started so far asks for; None for a slot kept for a
    #: retake that had none to ask, which takes nothing from the queue.
    asked: list[Entry | None] = []
    shown: dict[int, dict] = {}
    marked: set[str] = set()
    write_json(man, doc)

    def used() -> int:
        """Entries of the queue a slot has asked for."""
        return sum(1 for e in asked if e is not None)

    def mark(current: int, key: str, pos: int) -> None:
        """r marks the take whose NOW came last, at or before slot `current`,
        and p the take before it; the press is noted and cued either way."""
        said = sorted(s for s in shown if s <= current)
        pick = said[-1:] if key == "r" else said[-2:-1]
        rec = shown[pick[0]] if pick else None
        if rec is None:
            result = "none"
            screen.note(f"nothing to mark ({key})" + (" before the take said last" if said else " yet in this file"))
        elif rec["id"] in marked:
            result = "already"
            screen.note(f"{rec['id']} is marked already ({key})")
        else:
            marked.add(rec["id"])
            rec["exclude"] = {"reason": EXCLUDE_REASON, "date": today}
            queue.append(Entry(rec["_entry"].take, retake_of=rec["id"], number=rec["_entry"].number))
            res.marked += 1
            write_json(man, public(doc))
            result = "full" if len(queue) - used() > f.slots - len(asked) else "marked"
            screen.note(f"marked {rec['id']} ({key}): " + (
                "no slot is left in this file, so it is asked in a file of its own after it" if result == "full"
                else "it is asked again at the end of this file"))
        tell(screen, "mark", f, current, key, rec["id"] if rec else None, result, pos,
             now_of(current + 1) if current + 1 < f.slots else None)

    def wait_until(sample: int, current: int) -> int:
        while True:
            now = clock.now()
            est.update(now)
            pos = est.position(now)
            key = keys.poll(f.id, current)
            if key in ("r", "p"):
                mark(current, key, pos)
            if pos >= sample:
                return pos
            clock.sleep(max(0.0, min(POLL_S, est.t0 + sample / RATE - now)))

    def public(d: dict) -> dict:
        return dict(d, takes=[{k: v for k, v in t.items() if k != "_entry"} for t in d["takes"]])

    def start_of(k: int) -> int:
        """Slot k's first sample, its NOW, or with --say-ahead the start of its window."""
        return int(round((f.lead_s + f.slot_s * k) * RATE))

    def now_of(k: int) -> int:
        """Slot k's NOW, f.ahead_s after its start."""
        return int(round((f.lead_s + f.slot_s * k + f.ahead_s) * RATE))

    def upcoming(k: int) -> Entry | None:
        """The take slot k asks for, as the queue stands now: a slot started
        asks what it asked, and a slot not yet started the queue's next
        entries in turn."""
        if k < len(asked):
            return asked[k]
        i = used() + k - len(asked)
        return queue[i] if k < f.slots and i < len(queue) else None

    def count_in(k: int, after: int) -> None:
        """3, 2, 1 before slot k's NOW, a second apart, never before what
        is on screen now was shown. The prompt's own sample is unchanged."""
        for n_left in COUNT_IN:
            at = now_of(k) - n_left * RATE
            if at < after:
                continue
            pos = wait_until(at, k - 1)
            coming = upcoming(k)
            if coming is not None:
                screen.countdown(f, k, n_left, coming, pos)

    last: dict | None = None
    n = 0
    try:
        screen.waiting(f, upcoming(0), 0)
        shown_at = 0
        for k in range(f.slots):
            if not f.ahead_s:
                count_in(k, shown_at)
            start = start_of(k)
            pos = wait_until(start, k - 1)
            if last is not None:
                last["slot"]["end"] = pos
                last = None
            entry = upcoming(k)
            asked.append(entry)
            if entry is not None:
                n += 1
                rec = take_record(f, n, entry, pos)
                rec["_entry"] = entry
                doc["takes"].append(rec)
                shown[k] = rec
                last = rec
            write_json(man, public(doc))
            if f.ahead_s:
                # The window: the line is spoken on the laptop, then the
                # count-in, then the NOW. A key pressed in it marks the
                # take said before, the one the speaker has just said.
                if entry is not None:
                    tell(screen, "listen", f, k, entry, pos, now_of(k), upcoming=upcoming(k + 1))
                count_in(k, start)
                pos = wait_until(now_of(k), k - 1)
            screen.show(f, k, entry, 1, pos, upcoming=upcoming(k + 1))
            now = now_of(k)
            shown_at = now
            if entry is not None and entry.take.kind == "pause":
                say = entry.take.say_s if entry.take.say_s is not None else PAUSE_SAY_S
                shown_at = now + int(round(say * RATE))
                wait_until(shown_at, k)
                screen.show(f, k, entry, 2, est.position(clock.now()), upcoming=upcoming(k + 1))
                shown_at = now + int(round((say + entry.take.pause_s) * RATE))
                wait_until(shown_at, k)
                screen.show(f, k, entry, 3, est.position(clock.now()), upcoming=upcoming(k + 1))
        end = int(round((f.lead_s + f.slot_s * f.slots) * RATE))
        pos = wait_until(end, f.slots - 1)
        if last is not None:
            last["slot"]["end"] = pos
    except (KeyboardInterrupt, Stopped):
        res.stopped = True
        if last is not None:
            last["slot"]["end"] = est.position(clock.now())
        screen.note(f"stopped: the recorder runs to its fixed {f.seconds} s and is never signalled; waiting for it")
    write_json(man, public(doc))
    res.takes = len(doc["takes"])
    # Entries no slot asked for: those that would have fit in the slots not
    # reached (a stopped file) were never prompted, the rest are retakes for
    # a file of their own.
    pending, free = queue[used():], f.slots - len(asked)
    res.leftover = pending[free:]
    res.unprompted = min(len(pending), free)
    try:
        code = proc.wait(timeout=f.seconds + 30)
    except subprocess.TimeoutExpired:
        res.problems.append(f"{f.id}: the recorder still runs {f.seconds + 30} s after its start; "
                            "it is left alone, and the file is not hashed")
        log.close()
        return res
    except (KeyboardInterrupt, Stopped):
        res.stopped = True
        res.problems.append(f"{f.id}: stopped while waiting; the recorder finishes on its own, and the "
                            f"file is not hashed: close it with --close {f.id}")
        log.close()
        return res
    log.write(f"exit: {code}\nfirst sample: {1000 * (est.t0 - launched):.1f} ms after launch (estimated)\n")
    log.close()
    if code != 0:
        res.problems.append(f"{f.id}: the recorder exited {code}; its output is in logs/{f.id}.txt")
    try:
        digest, frames, peak, clipped = close_wav(wav)
    except (OSError, EOFError, wave.Error, ValueError) as exc:
        res.problems.append(f"{f.id}: {exc}")
        return res
    doc["sha256"] = digest
    doc["frames"] = frames
    doc["duration_s"] = round(frames / RATE, 6)
    res.sha256, res.peak_dbfs, res.clipped = digest, peak, clipped
    try:
        bank_files.write(man, public(doc), "manifest")
    except bank_files.BankError as exc:
        write_json(man, public(doc))
        res.problems.extend(f"{f.id}: {p}" for p in exc.problems)
        return res
    res.problems.extend(add_to_index(bank, f"manifests/{f.id}.json", today))
    return res


def add_to_index(bank: Path, rel: str, today: str) -> list[str]:
    """List a closed manifest in bank.json, dated today, when the bank has
    an index; a dry run's new bank has none."""
    index = bank / "bank.json"
    if not index.exists():
        return []
    try:
        doc = bank_files.read(index, "bank")
        if rel not in doc["files"]:
            doc["files"].append(rel)
            doc["version"] = today
            bank_files.write(index, doc, "bank")
    except bank_files.BankError as exc:
        return [f"bank.json: {p}" for p in exc.problems]
    return []


def close_open(bank: Path, file_id: str, today: str) -> list[str]:
    """Close a manifest the prompter left open when it died before the
    recorder finished: the last slot ends where the file does, and the hash
    and length come from the file. The audio is read, never changed."""
    man = bank / "manifests" / f"{file_id}.json"
    doc = json.loads(man.read_text(encoding="utf-8"))
    if doc.get("sha256"):
        return [f"{file_id}: closed already"]
    digest, frames, _peak, _clipped = close_wav(bank / doc["path"])
    for t in doc["takes"]:
        if t["slot"]["end"] is None:
            t["slot"]["end"] = frames
    doc.update(sha256=digest, frames=frames, duration_s=round(frames / RATE, 6))
    try:
        bank_files.write(man, doc, "manifest")
    except bank_files.BankError as exc:
        return [f"{file_id}: {p}" for p in exc.problems]
    return add_to_index(bank, f"manifests/{file_id}.json", today)


class AgainError(Exception):
    """A file --again cannot record again, and why."""


def taken(bank: Path, file_id: str) -> bool:
    """Whether an id is in use, which it is when its manifest or its audio exists."""
    return (bank / "manifests" / f"{file_id}.json").exists() or (bank / "audio" / f"{file_id}.wav").exists()


def plan_again(plan: Plan, bank: Path, file_id: str) -> tuple[PlanFile, str]:
    """(the plan's file under its next free id, the recording it replaces).
    The replaced one is the latest recording of ID: ID itself, or an `ID-N`
    whose `made_with` says it was recorded again for the one before it in
    that chain. Another plan file that happens to be named `ID-N`, or a file
    no --again made, is never taken for a recording of ID. The bank is only
    read."""
    f = next((pf for pf in plan.files if pf.id == file_id), None)
    if f is None:
        raise AgainError(f"{file_id} is not a file of plan {plan.id}")
    if not (bank / "manifests" / f"{file_id}.json").exists():
        raise AgainError(f"{file_id} was never recorded in {bank}: record it with the plan instead")
    plan_ids = {pf.id for pf in plan.files}
    replaced, n = file_id, 2
    while True:
        cand = f"{file_id}-{n}"
        if cand not in plan_ids and not taken(bank, cand):
            break
        man = bank / "manifests" / f"{cand}.json"
        if cand not in plan_ids and man.exists():
            made_with = json.loads(man.read_text(encoding="utf-8")).get("made_with") or ""
            if made_with.endswith(f"; again for {replaced}"):
                replaced = cand
        n += 1
    old = json.loads((bank / "manifests" / f"{replaced}.json").read_text(encoding="utf-8"))
    if not old.get("sha256"):
        raise AgainError(f"{replaced} is still open: close it first with --close {replaced}")
    return replace(f, id=cand, replaces=replaced), replaced


def exclude_replaced(bank: Path, replaced: str, new_id: str, today: str) -> tuple[int, list[str]]:
    """Exclude each take of the replaced recording not yet excluded, with the
    reason and the date; its audio is never touched. (takes excluded, problems)"""
    path = bank / "manifests" / f"{replaced}.json"
    try:
        doc = bank_files.read(path, "manifest")
    except bank_files.BankError as exc:
        return 0, [f"{replaced}: {p}" for p in exc.problems]
    count = 0
    for t in doc["takes"]:
        if t["exclude"] is None:
            t["exclude"] = {"reason": AGAIN_REASON.format(new=new_id), "date": today}
            count += 1
    try:
        bank_files.write(path, doc, "manifest")
    except bank_files.BankError as exc:
        return 0, [f"{replaced}: {p}" for p in exc.problems]
    return count, []


def run_again(plan: Plan, bank: Path, file_id: str, **kw) -> SittingResult:
    """Record one plan file again under its next free id, then exclude the
    takes of the recording it replaces, only once the new file has closed."""
    new, replaced = plan_again(plan, bank, file_id)
    today = kw.get("today") or datetime.date.today().isoformat()
    res = run_sitting(replace(plan, files=[new]), bank, **kw)
    done = next((r for r in res.files if r.id == new.id), None)
    screen = kw["screen"]
    if done is not None and done.sha256:
        count, problems = exclude_replaced(bank, replaced, new.id, today)
        done.problems.extend(problems)
        if not problems:
            screen.note(f"{replaced}: {count} take(s) excluded; {new.id} replaces it")
    else:
        screen.note(f"{replaced} is left as it was: {new.id} did not close")
    return res


def retake_files(f: PlanFile, entries: list[Entry], round_no: int) -> list[PlanFile]:
    """The takes left over after a file, recorded at the same place in files
    of their own, as many to a file as fit in 100 s."""
    out: list[PlanFile] = []
    rest = list(entries)
    part = 0
    while rest:
        part += 1
        fit = max(1, int((MAX_FILE_S - f.lead_s - TAIL_S) // f.every_s) - f.retake_slots)
        chunk, rest = rest[:fit], rest[fit:]
        suffix = f"-retake{round_no}" + (f"{chr(ord('a') + part - 1)}" if part > 1 or rest else "")
        out.append(PlanFile(id=f.id + suffix, kind=f.kind, at=f.at, where=f.where, every_s=f.every_s,
                            lead_s=f.lead_s, retake_slots=f.retake_slots, takes=[e.take for e in chunk],
                            say=f"retakes of {f.id}", entries=chunk, capture=f.capture,
                            capture_own=f.capture_own, ahead_s=f.ahead_s))
    return out


# ---------------------------------------------------------------- the sitting

@dataclass
class SittingResult:
    files: list[FileResult] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    left: list[str] = field(default_factory=list)
    stopped: bool = False
    #: Why the sitting stopped before a recorder, and what could not be put back.
    refused: list[str] = field(default_factory=list)

    @property
    def problems(self) -> list[str]:
        return [p for r in self.files for p in r.problems] + self.refused


def lock_path() -> Path:
    """The body runner's lock (tools/body/run.py). A sitting holds it, so the
    runner never opens the microphone or plays through the speaker into a
    bank recording, and a sitting never starts during the runner's run."""
    return Path.home() / "emet-ci" / "lock"


def lock_holder(path: Path) -> list[str] | None:
    """The lines of the lock when it is held, else None."""
    try:
        return path.read_text(encoding="utf-8").splitlines() or ["(an empty lock file)"]
    except FileNotFoundError:
        return None


def take_lock(path: Path, now: datetime.datetime) -> tuple[str | None, list[str]]:
    """(token, []) when the lock was free and is now ours, or (None, the
    holder's lines). The file is made only when none exists, as the runner's
    `set -C` makes it, and holds the same three lines."""
    token = uuid.uuid4().hex
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    except FileExistsError:
        return None, lock_holder(path) or []
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(f"token {token}\nby tools/bank/record.py\nstarted {now.isoformat(timespec='seconds')}\n")
    return token, []


def release_lock(path: Path, token: str) -> bool:
    """Remove the lock only when it holds this token, as the runner does."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return False
    if f"token {token}" not in lines:
        return False
    path.unlink()
    return True


def check_consent(plan: Plan, bank: Path) -> list[str]:
    """A real run records only a speaker whom bank.json lists with a consent
    file that is not empty (decided 2026-10-27, D7), as check.py holds it."""
    index = bank / "bank.json"
    if not index.exists():
        return [f"{index} does not exist; the bank's index lists each speaker and their consent file"]
    try:
        doc = bank_files.read(index, "bank")
    except bank_files.BankError as exc:
        return [f"{index}: {p}" for p in exc.problems]
    sp = doc["speakers"].get(plan.speaker)
    if not sp:
        return [f"{index}: speaker {plan.speaker} is not listed; nothing of theirs is recorded without consent"]
    if GENERATED_RE.match(plan.speaker) or "consent" not in sp:
        # bank.json gives a generated voice a voice record where a person has a consent file.
        return [f"{index}: speaker {plan.speaker} is {GENERATED_REFUSAL}"]
    consent = bank / sp["consent"]
    if not consent.is_file() or not consent.read_text(encoding="utf-8").strip():
        return [f"speaker {plan.speaker}'s consent file {consent} is missing or empty"]
    return []


def run_sitting(plan: Plan, bank: Path, *, clock, screen, keys, recorder=RECORDER,
                popen=subprocess.Popen, device: str | None = None,
                level: Callable[[str], str | None] = read_capture_level,
                only: set[str] | None = None, start_from: str | None = None,
                today: str | None = None,
                wall: Callable[[], datetime.datetime] | None = None,
                capture: Capture | None = None, tree: Path = TREE) -> SittingResult:
    """Record the plan's files in order. With `capture`, each file's
    controls are set and read back before its recorder starts, and the state
    found at the start goes back however the sitting ends."""
    device = device or plan.device
    today = today or datetime.date.today().isoformat()
    wall = wall or (lambda: datetime.datetime.now().astimezone())
    out = SittingResult()
    files = plan.files
    if start_from:
        ids = [f.id for f in files]
        files = files[ids.index(start_from):]
    if only:
        files = [f for f in files if f.id in only]
    made_by = provenance(plan, tree)
    #: The place the speaker last stood for a file, and the metres there.
    place: str | None = None
    metres: float | None = None
    try:
        for i, f in enumerate(files):
            if (bank / "manifests" / f"{f.id}.json").exists():
                screen.note(f"{f.id}: recorded already, skipped")
                out.skipped.append(f.id)
                continue
            tell(screen, "file", f, f.at != place)
            answer = keys.ask(f"\nnext: {f.id}, {f.seconds} s, {len(f.takes)} takes at {where_line(f)}"
                              + (f". {f.say}" if f.say else "")
                              + f"\nEnter starts it, s skips it, q ends the sitting ({i + 1} of {len(files)})")
            if answer == "quit":
                break
            if answer == "skip":
                out.skipped.append(f.id)
                continue
            if f.at != place:
                place = f.at
                given = f.where.get("distance_m") is not None
                tell(screen, "place", f, not given)
                metres = None if given else ask_metres(f, keys, screen)
            if metres is not None:
                f = replace(f, where=dict(f.where, distance_m=metres))
            pending = [f]
            round_no = 0
            while pending:
                cur = pending.pop(0)
                refused = capture.apply(cur) if capture is not None else []
                if refused:
                    out.refused.extend(refused)
                    for p in refused:
                        screen.note(f"  problem: {p}")
                    return out
                res = record_file(cur, plan, bank, clock=clock, screen=screen, keys=keys,
                                  recorder=recorder, popen=popen, device=device, level=level,
                                  today=today, wall=wall, made_by=made_by)
                out.files.append(res)
                report_file(res, screen)
                if res.stopped:
                    out.stopped = True
                    out.left.extend(str(e.retake_of) for e in res.leftover)
                    return out
                if res.leftover:
                    round_no += 1
                    more = retake_files(cur, res.leftover, round_no)
                    tell(screen, "retakes", cur, len(res.leftover))
                    ans = keys.ask(f"{len(res.leftover)} retake(s) left over from {cur.id}. Stay where you are: "
                                   f"Enter records them now ({', '.join(m.id for m in more)}), s leaves them")
                    if ans == "go":
                        pending.extend(more)
                    else:
                        out.left.extend(str(e.retake_of) for e in res.leftover)
        return out
    finally:
        if capture is not None:
            out.refused.extend(capture.restore())


def report_file(res: FileResult, screen) -> None:
    if res.sha256:
        peak = "silent" if res.peak_dbfs == float("-inf") else f"peak {res.peak_dbfs:.1f} dBFS"
        screen.note(f"{res.id}: {res.takes} take(s), {res.marked} marked for a retake, {peak}, "
                    f"{res.clipped} samples at full scale, sha256 {res.sha256[:12]}")
    if res.unprompted:
        screen.note(f"  {res.unprompted} take(s) of {res.id} were never prompted; a later plan asks them")
    for p in res.problems:
        screen.note(f"  problem: {p}")


def summary(plan: Plan) -> str:
    """The plan's files, takes and minutes, for --check and the dry run."""
    takes = sum(len(f.takes) for f in plan.files)
    moves = sum(1 for a, b in zip(plan.files, plan.files[1:]) if a.at != b.at)
    secs = plan.seconds
    by_kind: dict[str, int] = {}
    for f in plan.files:
        for t in f.takes:
            by_kind[t.kind] = by_kind.get(t.kind, 0) + 1
    kinds = ", ".join(f"{k} {v}" for k, v in sorted(by_kind.items()))
    return (f"{plan.id}: {len(plan.files)} files, {takes} takes ({kinds}), "
            f"{secs // 60} min {secs % 60} s of audio, {moves} move(s) between positions")


def write_silence(seconds: str, path: str) -> int:
    """The dry run's recorder: a silent wav of the requested length, written
    whole and then moved into place, so the start estimate sees all or
    nothing."""
    p = Path(path)
    tmp = p.with_name(p.name + ".part")
    with wave.open(str(tmp), "wb") as w:
        w.setnchannels(CHANNELS)
        w.setsampwidth(BITS // 8)
        w.setframerate(RATE)
        w.writeframes(bytes(2 * RATE * int(seconds)))
    os.replace(tmp, p)
    return 0


def install_stop_signals() -> None:
    """SIGHUP, a dropped SSH session, and SIGTERM, a shutdown, stop the
    prompting the way Ctrl-C does, so the capture controls go back and the
    lock is freed; the recorder, in its own session, runs to its end. Only
    the first stops: a second, while the state goes back, is passed over."""
    stopping: list[int] = []

    def _stop(*_: object) -> None:
        if not stopping:
            stopping.append(1)
            raise Stopped()

    for name in ("SIGHUP", "SIGTERM"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), _stop)


def parse_dry_keys(text: str) -> dict[tuple[str, int], str]:
    out: dict[tuple[str, int], str] = {}
    for item in filter(None, (s.strip() for s in text.split(","))):
        fid, slot, key = item.rsplit(":", 2)
        out[(fid, int(slot) - 1)] = key
    return out


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["--write-silence"]:
        return write_silence(argv[1], argv[2])
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("plan", type=Path)
    ap.add_argument("--bank", type=Path, help="the bank's root (default ~/voicebank; a new temporary directory for --dry-run)")
    ap.add_argument("--device", help=f"the capture device (default: the plan's, else {DEFAULT_DEVICE})")
    ap.add_argument("--only", help="record only these file ids, comma-separated")
    ap.add_argument("--from", dest="start_from", help="start at this file id")
    ap.add_argument("--plain", action="store_true", help="prompts in ordinary text")
    ap.add_argument("--check", action="store_true", help="check the plan and print it as a sheet; record nothing")
    ap.add_argument("--dry-run", action="store_true", help="the stub recorder and a virtual clock: print the schedule, write the manifests")
    ap.add_argument("--dry-keys", default="", help="for --dry-run: FILE:PROMPT:KEY,... keys pressed at those prompts")
    ap.add_argument("--recorder", help="the recorder command as a JSON list with {device}, {seconds} and {path}")
    ap.add_argument("--close", metavar="ID", help="close a manifest the prompter left open: hash the file, end the last slot")
    ap.add_argument("--again", metavar="ID", help="record this file of the plan again under its next free id, and "
                    "exclude the takes of the recording it replaces once the new file closes")
    ap.add_argument("--bell", action="store_true", help="ring this SSH terminal's bell, on the laptop, at each NOW. "
                    "Use earbuds or headphones on the laptop: through its speakers the bell is in the recording. "
                    "Nothing plays on the Pi")
    ap.add_argument("--cues", type=Path, help="add a line to this file at each count and each NOW, for "
                    "tools/bank/sit.py to sound on the laptop")
    ap.add_argument("--say-ahead", type=float, metavar="S", help="give each slot S more seconds before its NOW, "
                    "in which tools/bank/sit.py --say speaks the line on the laptop; with --cues, write each "
                    "take's text and kind for it")
    args = ap.parse_args(argv)
    try:
        plan = load_plan(args.plan)
        if args.say_ahead is not None:
            plan = say_ahead(plan, args.say_ahead)
    except (OSError, ValueError, PlanError) as exc:
        print(f"record: {args.plan}:\n{exc}", file=sys.stderr)
        return 2
    print(summary(plan))
    if args.check:
        print("The numbers run through the sitting; each prompt's screen shows its take's.")
        if plan.capture:
            print("Capture: record.py sets " + ", ".join(f"{k} {v}" for k, v in plan.capture.items())
                  + " before each file, or the state a file names below, reads each back, and puts back the "
                  "state it found when the sitting ends.")
        for f in plan.files:
            print(f"\n{f.id}  ({f.seconds} s, {where_line(f)})" + (f"\n      {f.say}" if f.say else ""))
            for n, t in enumerate(f.takes, f.first_number):
                print(f"  {n:3d}  {manifest_text(t)}")
        return 0
    if args.again and (args.only or args.start_from):
        print("record: --again records one file; it takes no --only or --from", file=sys.stderr)
        return 2
    if args.bell:
        print(BELL_NOTE)
    if args.close:
        bank = (args.bank or Path("~/voicebank")).expanduser()
        found = close_open(bank, args.close, datetime.date.today().isoformat())
        for p in found:
            print(f"problem: {p}", file=sys.stderr)
        return 1 if found else 0
    only = set(args.only.split(",")) if args.only else None
    recorder = json.loads(args.recorder) if args.recorder else list(RECORDER)
    card = card_of(args.device or plan.device)
    if args.dry_run:
        if not args.recorder:
            recorder = [sys.executable, str(Path(__file__).resolve()), "--write-silence", "{seconds}", "{path}"]
        capture = None
        if plan.capture:
            print("dry run: amixer is not run; each capture control starts as the plan has it")
            capture = Capture(plan, DryMixer(card or "", plan.capture), note=print, state_path=None)
        dry = dict(clock=VirtualClock(), screen=with_cues(DryScreen(bell=args.bell), args.cues, spoken=bool(args.say_ahead)),
                   keys=ScriptedKeys(parse_dry_keys(args.dry_keys)), recorder=recorder,
                   device=args.device, level=lambda d: None, capture=capture)
        if args.again:
            bank = (args.bank or Path("~/voicebank")).expanduser()
            try:
                new, replaced = plan_again(plan, bank, args.again)
            except AgainError as exc:
                print(f"record: {exc}", file=sys.stderr)
                return 2
            old = json.loads((bank / "manifests" / f"{replaced}.json").read_text(encoding="utf-8"))
            open_takes = [t["id"] for t in old["takes"] if t["exclude"] is None]
            today = datetime.date.today().isoformat()
            scratch = Path(tempfile.mkdtemp(prefix="emet-bank-dry-"))
            print(f"dry run of --again {args.again}, reading {bank} and changing nothing in it:\n"
                  f"  would record the plan's {args.again} again as {new.id}, listed in bank.json, "
                  f"made_with ending \"again for {replaced}\"\n"
                  f"  once {new.id} closes, would exclude {len(open_takes)} take(s) of {replaced} "
                  f"({', '.join(open_takes) or 'none'}), reason \"{AGAIN_REASON.format(new=new.id)}\", "
                  f"date {today}; its audio and manifest stay\n"
                  f"  the schedule, against {scratch}:")
            res = run_sitting(replace(plan, files=[new]), scratch, **dry)
        else:
            bank = (args.bank.expanduser() if args.bank else Path(tempfile.mkdtemp(prefix="emet-bank-dry-")))
            bank.mkdir(parents=True, exist_ok=True)
            print(f"dry run: nothing is recorded; manifests go to {bank}; consent is not checked")
            res = run_sitting(plan, bank, only=only, start_from=args.start_from, **dry)
    else:
        bank = (args.bank or Path("~/voicebank")).expanduser()
        refusals = check_consent(plan, bank)
        if not sys.stdin.isatty():
            refusals.append("no terminal for the keys: run it with ssh -t")
        if not shutil.which(recorder[0]):
            refusals.append(f"{recorder[0]} is not on PATH")
        need = plan.seconds * RATE * 2
        if bank.exists() and shutil.disk_usage(bank).free < 2 * need:
            refusals.append(f"{bank} has under twice the {need // 1_000_000} MB the plan needs")
        missing = plan.rooms() - set(_bank_rooms(bank))
        lock = lock_path()
        holder = lock_holder(lock)
        if holder is not None:
            refusals.append(f"{lock} is held: " + " / ".join(holder))
        if args.again:
            try:
                plan_again(plan, bank, args.again)
            except AgainError as exc:
                refusals.append(str(exc))
        capture = None
        if plan.capture:
            if card is None:
                refusals.append(f"device {args.device or plan.device!r} names no card, and the plan sets its "
                                "capture controls")
            elif not shutil.which("amixer"):
                refusals.append("amixer is not on PATH, and the plan sets its capture controls")
            else:
                capture = Capture(plan, Amixer(card), note=print, state_path=capture_state_path())
                refusals.extend(capture.start())
        if refusals:
            for r in refusals:
                print(f"record: {r}", file=sys.stderr)
            return 2
        token, holder = take_lock(lock, datetime.datetime.now().astimezone())
        if token is None:
            print(f"record: {lock} is held: " + " / ".join(holder), file=sys.stderr)
            return 2
        if missing:
            print(f"note: bank.json has no record of {sorted(missing)}; add one before check.py runs")
        install_stop_signals()
        try:
            with TerminalKeys() as keys:
                real = dict(clock=RealClock(), keys=keys,
                            screen=with_cues(Screen(plain=args.plain, bell=args.bell), args.cues, spoken=bool(args.say_ahead)),
                            recorder=recorder, device=args.device, capture=capture)
                if args.again:
                    res = run_again(plan, bank, args.again, **real)
                else:
                    res = run_sitting(plan, bank, only=only, start_from=args.start_from, **real)
        finally:
            release_lock(lock, token)
    print(f"\n{len(res.files)} file(s) written, {len(res.skipped)} skipped, "
          f"{sum(r.takes for r in res.files)} takes, {sum(r.marked for r in res.files)} marked for a retake")
    if res.left:
        print(f"not retaken: {', '.join(res.left)}")
    for p in res.problems:
        print(f"problem: {p}", file=sys.stderr)
    if res.stopped:
        return 130
    return 1 if res.problems else 0


def _bank_rooms(bank: Path) -> list[str]:
    try:
        return list(bank_files.read(bank / "bank.json", "bank")["rooms"])
    except bank_files.BankError:
        return []


if __name__ == "__main__":
    raise SystemExit(main())
