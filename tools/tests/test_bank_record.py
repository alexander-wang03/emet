"""Tests for tools/bank/record.py, the bank's prompter, and for the plans in
tools/bank/plans/.

No test opens a device: the recorder is a stub that writes a silent wav of
the length it was asked for, and the clock is virtual, so a 100 s file runs
in milliseconds. The plans are checked against the bank v1 table of
research/references-2026-10-26/verification-design.md 5.1, copied below,
so a plan edited away from the design fails here.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import subprocess
import sys
import wave
from pathlib import Path

import pytest

BANK_TOOLS = Path(__file__).resolve().parents[1] / "bank"
sys.path.insert(0, str(BANK_TOOLS))

import check  # noqa: E402  a bank tool, imported by its bare name from tools/bank/
import label  # noqa: E402  a bank tool, imported by its bare name from tools/bank/
import record  # noqa: E402  a bank tool, imported by its bare name from tools/bank/

PLANS = BANK_TOOLS / "plans"
TRIAL = PLANS / "trial-30s.json"
SITTINGS = [PLANS / "v1-sitting-1.json", PLANS / "v1-sitting-2.json"]


# ------------------------------------------------------------------ stubs


class FakeProc:
    """A recorder that writes a silent wav of its -d at once and records
    every signal anyone sends it."""

    launched: list["FakeProc"] = []

    def __init__(self, cmd, **kwargs):
        self.cmd = list(cmd)
        self.kwargs = kwargs
        self.signals: list[object] = []
        self.waited = False
        seconds = int(self.cmd[self.cmd.index("-d") + 1])
        with wave.open(self.cmd[-1], "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            w.writeframes(bytes(2 * 16000 * seconds))
        FakeProc.launched.append(self)

    def wait(self, timeout=None):
        self.waited = True
        return 0

    def poll(self):
        return 0

    def send_signal(self, sig):
        self.signals.append(sig)

    def terminate(self):
        self.signals.append("terminate")

    def kill(self):
        self.signals.append("kill")


class ListScreen:
    def __init__(self, on_show=None):
        self.shows: list[tuple[str, int, object, int, int]] = []
        self.nexts: list[tuple[int, int, object]] = []      # (slot, part, the take shown as next)
        self.counts: list[tuple[str, int, int, int]] = []   # (file, slot, n, pos)
        self.events: list[tuple[int, str]] = []             # (pos, what) in the order shown
        self.notes: list[str] = []
        self.on_show = on_show

    def waiting(self, f, upcoming, pos):
        self.events.append((pos, "waiting"))

    def countdown(self, f, slot, n, upcoming, pos):
        self.counts.append((f.id, slot, n, pos))
        self.events.append((pos, f"count {n} for {slot}"))

    def show(self, f, slot, entry, part, pos, upcoming=None):
        self.shows.append((f.id, slot, entry, part, pos))
        self.nexts.append((slot, part, upcoming))
        self.events.append((pos, f"show {slot}.{part}"))
        if self.on_show:
            self.on_show(f, slot, entry, part, pos)

    def note(self, text):
        self.notes.append(text)


class InterruptAt(record.ScriptedKeys):
    """Ctrl-C while a given slot is on screen."""

    def __init__(self, at):
        super().__init__({})
        self.at = at

    def poll(self, file_id, slot):
        if slot == self.at:
            raise KeyboardInterrupt
        return None


@pytest.fixture(autouse=True)
def _fresh():
    FakeProc.launched = []


def make_bank(root: Path, rooms=("room-a", "room-b"), consent="test consent, 2026-10-27\n") -> Path:
    (root / "consent").mkdir(parents=True)
    (root / "consent" / "s01.txt").write_text(consent, encoding="utf-8")
    (root / "bank.json").write_text(json.dumps({
        "format": "emet-bank/1", "version": "2026-10-01", "files": [],
        "rooms": {r: {"description": "a test room"} for r in rooms},
        "speakers": {"s01": {"consent": "consent/s01.txt"}},
    }), encoding="utf-8")
    return root


def run(plan, bank, keys=None, screen=None, **kw):
    return record.run_sitting(plan, bank, clock=record.VirtualClock(), screen=screen or ListScreen(),
                              keys=keys or record.NoKeys(), popen=FakeProc, level=lambda d: None,
                              today="2026-10-27", **kw)


def manifest(bank: Path, fid: str) -> dict:
    return json.loads((bank / "manifests" / f"{fid}.json").read_text(encoding="utf-8"))


def minimal_plan(takes, every_s=None, phrases=None, **file_kw):
    doc = {
        "format": "emet-bank-plan/1", "id": "t", "speaker": "s01", "lead_s": 5, "retake_slots": 1,
        "positions": {"p": {"room": "room-a", "distance": "near"}},
        "phrases": phrases or {
            "a": {"kind": "one_breath", "text": "hey emet, what time is it", "question": "what time is it", "first_sound": "w"},
            "z": {"kind": "pause", "text": "hey emet, I want to ... go to the shops", "question": "I want to go to the shops",
                  "first_sound": "ay", "pause_s": 1.5},
        },
        "files": [dict({"id": "t-01", "at": "p", "takes": takes}, **file_kw)],
    }
    if every_s is not None:
        doc["files"][0]["every_s"] = every_s
    return doc


# ------------------------------------------------------------------ the plans against the design's table

#: verification-design.md 5.1, the bank v1 table, maintainer only: takes by
#: class and place. "Others" are 10 each of wake and one breath at 3 m
#: facing away, near with a TV, about 5 m, room B near and room B 3 m.
TABLE = {
    ("wake_pause", "a-near"): 20, ("wake_pause", "a-3m"): 15,
    ("one_breath", "a-near"): 80 + 11, ("one_breath", "a-3m"): 20,
    ("number", "a-near"): 24, ("number", "a-3m"): 6,
    ("short", "a-near"): 24, ("short", "a-3m"): 8,
    ("decoy", "a-near"): 18, ("decoy", "a-3m"): 9,
    ("pause", "a-near"): 10,
    ("long", "a-near"): 2,
}
OTHERS = ("a-3m-away", "a-near-tv", "a-5m", "b-near", "b-3m")
for _place in OTHERS:
    TABLE[("wake_pause", _place)] = 10
    TABLE[("one_breath", _place)] = 10
#: Beyond the design's table, by the maintainer's answers of 2026-12-01:
#: 0.5.8-D1 (a), the name said flat, rising and quickly, 12 takes near and
#: 12 at about 3 m; 0.5.8-D1 (b), 10 one-breath takes at about 3 m inside
#: the block with the gain control off.
ADDED = {("one_breath", "a-near"): 12, ("one_breath", "a-3m"): 12 + 10}
#: The styles of 0.5.8-D1 (a), each a bracket at the start of the take's
#: text, which label.py drops before it compares words.
STYLES = ("flat", "rising", "quickly")
#: The microphone by its ALSA id (ledger L59 of 0.5.8).
CARD = "plughw:CARD=Device,DEV=0"
#: Seconds of file for talk and room tone, by place, across both sittings.
#: Room tone is recorded once a room in each sitting, so either stands alone.
TALK_S = {"a-near": 300, "a-3m": 120, "b-near": 120, "a-near-tv": 120}
#: Every English onset the table names, as ARPAbet the aligner prints.
ONSETS = {"ih", "aa", "ow", "eh", "ah", "hh", "f", "v", "th", "dh", "s", "z", "sh", "ch", "jh",
          "p", "b", "t", "d", "k", "g", "m", "n", "l", "r", "w", "y"}
WEAK = {"hh", "f", "th", "s"}


def plans():
    return [record.load_plan(p) for p in SITTINGS]


def test_the_two_sittings_hold_the_bank_v1_table():
    got: dict[tuple[str, str], int] = {}
    talk: dict[str, int] = {}
    for plan in plans():
        for f in plan.files:
            for t in f.takes:
                if t.kind == "talk":
                    talk[f.at] = talk.get(f.at, 0) + f.seconds
                elif t.kind not in ("room_tone", "room_response"):
                    got[(t.kind, f.at)] = got.get((t.kind, f.at), 0) + 1
    want = dict(TABLE)
    for key, n in ADDED.items():
        want[key] += n
    assert got == want
    assert talk == TALK_S


def test_sitting_2_says_the_name_three_ways_near_and_at_3m_where_he_stands():
    """0.5.8-D1 (a): v1s2-31 after v1s2-05 and v1s2-32 after v1s2-10, each
    four questions said flat, rising and quickly in one breath, so the place
    is the one before and no move is added. Each style is said once in each
    place of a run of three, and 3 m says the near file's takes reversed."""
    plan = plans()[1]
    ids = [f.id for f in plan.files]
    near, far = (plan.files[ids.index(i)] for i in ("v1s2-31-a-near-intonation", "v1s2-32-a-3m-intonation"))
    assert ids[ids.index(near.id) - 1] == "v1s2-05-a-near-long" and ids[ids.index(far.id) - 1] == "v1s2-10-a-3m-numbers-short-1"
    for f in (near, far):
        before = plan.files[ids.index(f.id) - 1]
        # 84 s with one slot kept for a retake, 96 s with three (2026-12-09).
        assert f.at == before.at and f.seconds == 96 and f.retake_slots == 3 and len(f.takes) == 12
        assert {t.kind for t in f.takes} == {"one_breath"}
        said = [(t.text.split("] ", 1)[0].lstrip("["), t.question, t.first_sound) for t in f.takes]
        assert sorted((s, q) for s, q, _ in said) == sorted((s, q) for s in STYLES for q in {q for _, q, _ in said})
        assert {(q, fs) for _, q, fs in said} == {("what time is it", "w"), ("how far away is the moon", "hh"),
                                                 ("tell me a joke", "t"), ("are you awake", "aa")}
        for k in range(0, 12, 3):
            assert sorted(s for s, _, _ in said[k:k + 3]) == sorted(STYLES) and len({q for _, q, _ in said[k:k + 3]}) == 1
        assert all({s for s, _, _ in said[place::3]} == set(STYLES) for place in range(3))
        for t in f.takes:
            assert t.text == f"[{t.text[1:].split(']')[0]}] hey emet, {t.question}"
            # label.py drops the bracket before it compares the words said.
            assert label.words_of(t.text) == label.words_of(f"hey emet, {t.question}")
    assert [t.text for t in far.takes] == [t.text for t in reversed(near.takes)]
    assert "never said" in near.say and "never said" in far.say


def test_a_bracket_shows_on_screen_in_the_big_letters():
    rows = record.big("[rising] hey", 100)
    assert rows[0].startswith(" ███") and rows != record.big(" rising  hey", 100)


def test_both_sittings_name_the_microphone_by_its_alsa_id():
    """Ledger L59 of 0.5.8: the Pi pins no card number, and sitting 2 moves
    the robot to room B, where a power cycle may number the USB cards again.
    The id is card 3's on /proc/asound/cards (read 2026-12-01); the speaker's
    is UACDemoV10, so the id names one card."""
    for plan in plans():
        assert plan.device == CARD and record.card_of(plan.device) == "Device", plan.id
    assert record.DEFAULT_DEVICE == CARD
    assert [record.card_of(d) for d in ("plughw:3,0", "hw:CARD=Device,DEV=0", "default")] == ["3", "Device", None]


#: sha256 of v1-sitting-1.json as master holds it at e377001, the plan its
#: first two files were recorded from on 2026-11-25 (releases/v0.5.8/
#: reports/stage0/B-bank.md, the state table).
SITTING_1_RECORDED = "64c32e98f708f1d8d9c795ba0383179e692a69fa0815da63f5b1eb5a2d03dbd8"


#: The first file of sitting 1 not yet recorded when its files gained retake
#: slots (the Pi's bank, read 2026-12-09 23:25: v1s1-01 to v1s1-09 recorded).
SITTING_1_FIRST_OPEN = "v1s1-10-a-near-one-breath-7"


def test_sitting_1_is_the_plan_it_was_recorded_from_but_for_its_card_and_its_open_files_retake_slots():
    """Its recorded files keep the plan they were recorded from, so sitting
    1's plan changes in its device line and in the retake_slots each file
    from v1s1-10 on names (the maintainer, 2026-12-09); the plan's own
    default stays 1."""
    doc = json.loads(SITTINGS[0].read_text(encoding="utf-8"))
    ids = [f["id"] for f in doc["files"]]
    assert doc["retake_slots"] == 1
    assert not any("retake_slots" in f for f in doc["files"][:ids.index(SITTING_1_FIRST_OPEN)])
    for f in doc["files"][ids.index(SITTING_1_FIRST_OPEN):]:
        f.pop("retake_slots", None)
    raw = (json.dumps(doc, indent=1, ensure_ascii=False) + "\n").encode("utf-8")
    assert raw.count(f'"device": "{CARD}"'.encode()) == 1
    then = raw.replace(f'"device": "{CARD}"'.encode(), b'"device": "plughw:3,0"')
    assert record.hashlib.sha256(then).hexdigest() == SITTING_1_RECORDED
    assert not record.load_plan(SITTINGS[0]).capture


def test_no_second_voice_without_consent():
    """The second voice's class waits for written consent (D7)."""
    for plan in plans() + [record.load_plan(TRIAL)]:
        assert plan.speaker == "s01"


def test_one_breath_has_every_onset_and_the_weak_ones_three_times_near():
    """The design's onsets; the takes said in a style (0.5.8-D1 (a)) are
    counted by their own test."""
    per_text: dict[str, int] = {}
    sounds = set()
    for plan in plans():
        for f in plan.files:
            for t in f.takes:
                if t.kind == "one_breath" and f.at == "a-near" and not t.text.startswith("["):
                    per_text[t.text] = per_text.get(t.text, 0) + 1
                    sounds.add(t.first_sound)
    assert sounds == ONSETS
    assert len(per_text) == 40
    phrase = {t.text: t.first_sound for plan in plans() for f in plan.files for t in f.takes}
    for text, n in per_text.items():
        assert n == (3 if phrase[text] in WEAK else 2), text


def test_the_3m_one_breath_says_the_weak_sounds_first():
    files = [f for f in plans()[0].files if f.at == "a-3m" and f.takes[0].kind == "one_breath"]
    sounds = [t.first_sound for f in files for t in f.takes]
    n_weak = sum(1 for s in sounds if s in WEAK)
    assert len(files) == 2 and n_weak == 11 and all(s in WEAK for s in sounds[:n_weak])


def test_each_sitting_stands_alone():
    """Each room a sitting records in has its room tone in that sitting, so
    neither sitting needs the other."""
    for plan in plans():
        tone_rooms = {f.where["room"] for f in plan.files if f.kind == "room_tone"}
        speech = [f for f in plan.files if f.takes[0].kind != "room_tone"]
        assert {f.where["room"] for f in speech} <= tone_rooms, plan.id


def test_every_take_with_a_pause_has_8_seconds():
    """verification-design.md 5.1: "prompts every 6 s (8 s for pause
    takes)". The first sitting gave wake_pause 6 s and lost the text. Every
    plan says 8 s in its own file, for both kinds, beyond what is derived."""
    for plan in plans() + [record.load_plan(TRIAL)]:
        for f in plan.files:
            kinds = {t.kind for t in f.takes}
            if kinds & {"wake_pause", "pause"}:
                assert f.every_s == 8, f.id
            elif not kinds & record.LONG_KINDS:
                assert f.every_s == 6, f.id
    seen = set()
    for path in SITTINGS + [TRIAL]:
        doc = json.loads(path.read_text(encoding="utf-8"))
        for f in doc["files"]:
            kinds = {doc["phrases"][k]["kind"] for k in f["takes"]} & {"wake_pause", "pause"}
            if kinds:
                assert f.get("every_s") == 8, (path.name, f["id"])
                seen |= kinds
    assert seen == {"wake_pause", "pause"}


def test_only_the_block_with_the_gain_control_off_asks_for_a_room_response():
    """The microphone's automatic gain control is on (amixer -c 3, read
    2026-10-28), and a swept-sine response assumes a gain that holds still
    through the sweep, so a room response is taken only inside sitting 2's
    block with the gain control off (E13 (a)), whose files end `-gain-off`.
    tools/tests/test_bank_sweep.py holds the block."""
    for plan in plans() + [record.load_plan(TRIAL)]:
        for f in plan.files:
            if any(t.kind == "room_response" for t in f.takes):
                assert plan.id == "v1-sitting-2" and f.id.endswith("-gain-off"), f.id


def test_each_sitting_holds_the_minutes_the_maintainer_agreed():
    """Sitting 1 was 31 min of audio, about 45 at the robot (D5). Sitting 2
    was 33 min 40 s and gained 4 min (0.5.8-D1 (a) and (b)): 37 min 40 s,
    about 70 to 75 at the robot with its nine moves, which the maintainer
    took on 2026-12-01, able to stop after v1s2-21, the last file in room A.
    The retake slots he asked for on 2026-12-09 add 1 min 38 s and 3 min 20 s
    of the plans' own slots: 32 min 38 s and 41 min."""
    assert [p.seconds for p in plans()] == [32 * 60 + 38, 41 * 60]
    for plan in plans():
        assert all(f.seconds <= 100 for f in plan.files)
    plan2 = plans()[1]
    ids = [f.id for f in plan2.files]
    room_a = plan2.files[:ids.index("v1s2-21-a-near-pauses-2-gain-off") + 1]
    assert {f.where["room"] for f in room_a} == {"room-a"}
    assert {f.where["room"] for f in plan2.files[len(room_a):]} == {"room-b"}


def test_each_file_not_yet_recorded_holds_up_to_three_retake_slots_within_100_s():
    """The maintainer, 2026-12-09: a second slip in one file had nowhere to
    go. Each file not yet recorded holds three slots for retakes at its end,
    or as many as keep it within 100 s (verification-design.md 5.1); a file
    of one long take holds none, and the recorded files keep the one they
    were recorded with."""
    s1, s2 = plans()
    first_open = [f.id for f in s1.files].index(SITTING_1_FIRST_OPEN)
    fewer = []
    for f in s1.files[:first_open]:
        assert f.retake_slots == (0 if {t.kind for t in f.takes} & record.LONG_KINDS else 1), f.id
    for f in s1.files[first_open:] + s2.files:
        if {t.kind for t in f.takes} & record.LONG_KINDS:
            assert f.retake_slots == 0, f.id
            continue
        assert f.seconds <= record.MAX_FILE_S and (
            f.retake_slots == 3 or record.replace(f, retake_slots=f.retake_slots + 1).seconds > record.MAX_FILE_S), f.id
        if f.retake_slots < 3:
            fewer.append((f.id, f.retake_slots))
    assert fewer == [("v1s1-10-a-near-one-breath-7", 2)] + [(i, 1) for i in (
        "v1s2-06-a-near-tv-wake", "v1s2-11-a-3m-away-wake", "v1s2-13-a-5m-wake", "v1s2-25-b-near-wake",
        "v1s2-29-b-3m-wake")]


def test_the_trial_is_38_seconds():
    """Three takes, one a wake_pause, so every 8 s, and a slot kept for a retake."""
    plan = record.load_plan(TRIAL)
    assert plan.seconds == 38 and plan.files[0].every_s == 8


# ------------------------------------------------------------------ the plan rules

@pytest.mark.parametrize("edit, says", [
    (lambda d: d.update(lead_s=3), "at least 5 s"),
    (lambda d: d["files"][0].update(every_s=7), "every 6 s"),
    (lambda d: d["files"][0].update(takes=["a"] * 16), "at most 100 s"),
    (lambda d: d["files"][0].update(takes=["z"], every_s=6), "every 8 s"),
    (lambda d: (d["phrases"].update(w={"kind": "wake_pause", "text": "hey emet ... hi", "question": "hi"}),
                d["files"][0].update(takes=["w"], every_s=6)), "every 8 s"),
    (lambda d: d.update(speaker="alex"), "never a name"),
    (lambda d: d["files"][0].update(takes=["nope"]), "not in the plan's phrases"),
    (lambda d: d["files"].append(dict(d["files"][0])), "two files have this id"),
    (lambda d: d["phrases"]["a"].update(kind="question"), "is not one of"),
    (lambda d: d["files"][0].update(lead_s=5.5), "whole number of seconds"),
])
def test_a_plan_that_breaks_a_rule_is_refused(edit, says):
    doc = minimal_plan(["a"])
    edit(doc)
    with pytest.raises(record.PlanError, match=says):
        record.parse_plan(doc)


def test_a_long_take_names_its_slot_and_sits_alone():
    phrases = {"tone": {"kind": "room_tone", "text": "nobody speaks"},
               "a": {"kind": "one_breath", "text": "hey emet, hi"}}
    with pytest.raises(record.PlanError, match="names its every_s"):
        record.parse_plan(minimal_plan(["tone"], phrases=phrases))
    with pytest.raises(record.PlanError, match="shares a file"):
        record.parse_plan(minimal_plan(["tone", "a"], every_s=30, phrases=phrases))
    plan = record.parse_plan(minimal_plan(["tone"], every_s=60, phrases=phrases, kind="room_tone"))
    assert plan.files[0].seconds == 66 and plan.files[0].retake_slots == 0


# ------------------------------------------------------------------ recording against the stub

def test_prompts_are_timed_from_the_first_sample_and_the_file_is_hashed(tmp_path):
    bank = make_bank(tmp_path)
    res = run(record.load_plan(TRIAL), bank)
    assert not res.problems and len(res.files) == 1
    doc = manifest(bank, "trial-30s-01-a-near")
    slots = [(t["slot"]["start"], t["slot"]["end"]) for t in doc["takes"]]
    assert slots == [(80000, 208000), (208000, 336000), (336000, 464000)]
    wav = bank / "audio" / "trial-30s-01-a-near.wav"
    assert doc["sha256"] == hashlib.sha256(wav.read_bytes()).hexdigest()
    assert doc["frames"] == 38 * 16000 and doc["duration_s"] == 38
    assert doc["lead_s"] == 5 and doc["prompt_every_s"] == 8


def test_each_log_names_the_plan_its_sha256_and_the_tree(tmp_path):
    """The plan is hashed with CRLF read as LF, so the laptop's CRLF checkout
    and the Pi's LF tree name it alike; the tree's commit comes from the
    source.json the body runner writes beside it."""
    lf = TRIAL.read_bytes().replace(b"\r\n", b"\n")
    crlf = tmp_path / "plans" / "trial-30s.json"
    crlf.parent.mkdir()
    crlf.write_bytes(lf.replace(b"\n", b"\r\n"))
    plan = record.load_plan(crlf)
    assert plan.sha256 == record.load_plan(TRIAL).sha256 == hashlib.sha256(lf).hexdigest()
    ci = tmp_path / "emet-ci"
    (ci / "emet").mkdir(parents=True)
    (ci / "source.json").write_text(json.dumps({"head": "a" * 40, "kind": "pushed commit", "ref": "sixth-list-bank-v1",
                                                "subject": "x"}), encoding="utf-8")
    bank = make_bank(tmp_path / "bank")
    run(plan, bank, tree=ci / "emet")
    log = (bank / "logs" / "trial-30s-01-a-near.txt").read_text(encoding="utf-8").splitlines()
    assert log[2:4] == [f"plan: {crlf.as_posix()}, sha256 {plan.sha256} (CRLF read as LF)",
                        f"tree: {'a' * 40} (pushed commit, sixth-list-bank-v1), from {ci / 'source.json'}"]
    assert log[0].startswith("command: arecord") and log[1].startswith("launched: ")


def test_a_log_says_when_the_trees_commit_is_unknown(tmp_path):
    bank = make_bank(tmp_path / "bank")
    run(record.load_plan(TRIAL), bank, tree=tmp_path / "bare" / "emet")
    log = (bank / "logs" / "trial-30s-01-a-near.txt").read_text(encoding="utf-8")
    assert f"tree: {tmp_path / 'bare' / 'emet'}, its commit unknown: {tmp_path / 'bare' / 'source.json'} there is none" in log
    (tmp_path / "bare").mkdir()
    (tmp_path / "bare" / "source.json").write_text("{not json", encoding="utf-8")
    assert record.provenance(record.load_plan(TRIAL), tmp_path / "bare" / "emet")[1].endswith(
        "cannot be read (JSONDecodeError)")


def test_the_recorder_has_a_fixed_duration_and_a_session_of_its_own(tmp_path):
    bank = make_bank(tmp_path)
    run(record.load_plan(TRIAL), bank)
    (proc,) = FakeProc.launched
    wav = str(bank / "audio" / "trial-30s-01-a-near.wav")
    assert proc.cmd == ["arecord", "-D", "plughw:3,0", "-f", "S16_LE", "-r", "16000", "-c", "1", "-d", "38", wav]
    if os.name == "posix":
        assert proc.kwargs.get("start_new_session") is True
    else:
        assert proc.kwargs.get("creationflags", 0) & subprocess.CREATE_NEW_PROCESS_GROUP


def test_ctrl_c_stops_the_prompts_and_waits_for_the_recorder_unsignalled(tmp_path):
    bank = make_bank(tmp_path)
    screen = ListScreen()
    res = run(record.load_plan(TRIAL), bank, keys=InterruptAt(1), screen=screen)
    (proc,) = FakeProc.launched
    assert res.stopped and proc.waited and proc.signals == []
    doc = manifest(bank, "trial-30s-01-a-near")
    assert len(doc["takes"]) == 2 and doc["sha256"]
    assert res.files[0].unprompted == 1
    assert check.check(bank, [], False)[2] == 0


def test_the_manifest_is_on_disk_before_each_prompt_shows(tmp_path):
    bank = make_bank(tmp_path)
    seen = []

    def look(f, slot, entry, part, pos):
        doc = manifest(bank, f.id)
        seen.append((len(doc["takes"]), doc["takes"][-1]["text"] if doc["takes"] else None))

    run(record.load_plan(TRIAL), bank, screen=ListScreen(look))
    assert seen[:3] == [(1, "hey emet, what time is it"), (2, "hey emet ... how far away is the moon"),
                        (3, "hey emma, are you still there")]


def test_r_marks_the_take_on_screen_and_asks_it_again_at_the_end(tmp_path):
    bank = make_bank(tmp_path)
    run(record.load_plan(TRIAL), bank, keys=record.ScriptedKeys({("trial-30s-01-a-near", 1): "r"}))
    takes = manifest(bank, "trial-30s-01-a-near")["takes"]
    assert takes[1]["exclude"] == {"reason": "marked a retake at the prompter", "date": "2026-10-27"}
    assert takes[3]["text"] == takes[1]["text"] and takes[3]["retake_of"] == takes[1]["id"]
    assert takes[3]["slot"]["start"] == 464000
    assert check.check(bank, [], False)[2] == 0


def test_p_marks_the_take_before(tmp_path):
    bank = make_bank(tmp_path)
    run(record.load_plan(TRIAL), bank, keys=record.ScriptedKeys({("trial-30s-01-a-near", 2): "p"}))
    takes = manifest(bank, "trial-30s-01-a-near")["takes"]
    assert [t["exclude"] is not None for t in takes] == [False, True, False, False]
    assert takes[3]["retake_of"] == takes[1]["id"]


def test_retakes_past_the_kept_slot_go_to_a_file_at_the_same_place(tmp_path):
    bank = make_bank(tmp_path)
    keys = record.ScriptedKeys({("trial-30s-01-a-near", 0): "r", ("trial-30s-01-a-near", 1): "r"})
    res = run(record.load_plan(TRIAL), bank, keys=keys)
    assert [r.id for r in res.files] == ["trial-30s-01-a-near", "trial-30s-01-a-near-retake1"]
    again = manifest(bank, "trial-30s-01-a-near-retake1")
    first = manifest(bank, "trial-30s-01-a-near")
    assert again["position"] == first["position"] and again["distance"] == first["distance"]
    assert [t["text"] for t in again["takes"]] == ["hey emet ... how far away is the moon"]
    assert "says again trial-30s-01-a-near/02" in again["made_with"]
    lines, good, bad = check.check(bank, [], False)
    assert (good, bad) == (2, 0), lines
    index = json.loads((bank / "bank.json").read_text(encoding="utf-8"))
    assert index["files"] == ["manifests/trial-30s-01-a-near.json", "manifests/trial-30s-01-a-near-retake1.json"]
    assert index["version"] == "2026-10-27"


def test_a_pause_take_shows_hold_and_the_rest_at_its_planned_samples(tmp_path):
    bank = make_bank(tmp_path)
    plan = record.parse_plan(minimal_plan(["z"]))
    screen = ListScreen()
    run(plan, bank, screen=screen)
    parts = [(part, pos) for _f, slot, entry, part, pos in screen.shows if slot == 0]
    assert parts == [(1, 80000), (2, 80000 + 24000), (3, 80000 + 48000)]
    words = [record.prompt_words(entry.take, part) for _f, slot, entry, part, _p in screen.shows if slot == 0]
    assert words == ["hey emet, I want to", "HOLD", "go to the shops"]
    assert manifest(bank, "t-01")["takes"][0]["text"] == "hey emet, I want to [hold 1.5 s] go to the shops"
    assert manifest(bank, "t-01")["prompt_every_s"] == 8


def test_no_cue_is_played_or_rung(tmp_path, capsys):
    """A cue would be in the recording: by default the screen writes no
    bell, and the only process the prompter starts is the recorder, once a
    file, so nothing ever plays on the Pi."""
    bank = make_bank(tmp_path)
    plan = record.load_plan(TRIAL)
    rec_screen = record.Screen()
    record.run_sitting(plan, bank, clock=record.VirtualClock(), screen=rec_screen,
                       keys=record.ScriptedKeys({("trial-30s-01-a-near", 1): "r"}), popen=FakeProc,
                       level=lambda d: None, today="2026-10-27")
    out = capsys.readouterr().out
    assert "█" in out and "\a" not in out
    assert [p.cmd[0] for p in FakeProc.launched] == ["arecord"]
    source = (BANK_TOOLS / "record.py").read_text(encoding="utf-8")
    for player in ("aplay", "paplay", "pw-play", "speaker-test", "sounddevice", "\\a", "\\x07", "\\007"):
        assert player not in source, player


def test_the_bell_rings_in_the_terminal_at_each_now_and_nowhere_else(tmp_path, capsys):
    """--bell writes BEL once at each NOW, just before that prompt's screen,
    to the SSH terminal; the recorder stays the one process started."""
    bank = make_bank(tmp_path)
    record.run_sitting(record.load_plan(TRIAL), bank, clock=record.VirtualClock(),
                       screen=record.Screen(bell=True, width=100, height=60),
                       keys=record.ScriptedKeys({("trial-30s-01-a-near", 1): "r"}), popen=FakeProc,
                       level=lambda d: None, today="2026-11-24")
    out = capsys.readouterr().out
    rings = out.split("\a")[1:]
    assert len(rings) == 4  # three takes and the retake, none for a count-in
    for r in rings:  # each bell comes just before a NOW screen
        head, instruction = r.split("\n\n", 2)[:2]
        assert head.startswith(record.Screen.CLEAR + "trial-30s-01-a-near   prompt") and instruction.startswith("NOW: ")
    assert [p.cmd[0] for p in FakeProc.launched] == ["arecord"]


def test_the_bell_and_its_warning_come_only_with_the_flag(tmp_path, capsys):
    code = record.main([str(TRIAL), "--dry-run", "--bank", str(tmp_path / "dry")])
    plain = capsys.readouterr().out
    code_bell = record.main([str(TRIAL), "--dry-run", "--bank", str(tmp_path / "dry2"), "--bell"])
    rung = capsys.readouterr().out
    assert code == code_bell == 0
    assert "(bell)" not in plain and "earbuds or headphones" not in plain
    assert rung.count("(bell)") == 3 and "earbuds or headphones on the laptop" in rung


@pytest.mark.parametrize("cued", [False, True])
def test_each_prompt_is_counted_in_and_shows_the_next_take(tmp_path, cued):
    """3, 2, 1 a second apart before each prompt, the prompt at its own
    sample, and the take after it read ahead; a retake marked in slot 2 is
    counted in for the kept slot and read ahead from slot 3. The cue file
    changes nothing the screen is given."""
    bank = make_bank(tmp_path)
    inner = ListScreen()
    screen = record.CueScreen(inner, tmp_path / "cues.txt") if cued else inner
    run(record.load_plan(TRIAL), bank, screen=screen, keys=record.ScriptedKeys({("trial-30s-01-a-near", 1): "r"}))
    s = 16000
    assert inner.counts == [("trial-30s-01-a-near", k, n, (5 + 8 * k - n) * s) for k in range(4) for n in (3, 2, 1)]
    assert [pos for _f, _k, _e, part, pos in inner.shows if part == 1] == [5 * s, 13 * s, 21 * s, 29 * s]
    assert inner.events == sorted(inner.events, key=lambda e: e[0]) and inner.events[0] == (0, "waiting")
    texts = [None if e is None else e.take.text for _k, _p, e in inner.nexts]
    assert texts == ["hey emet ... how far away is the moon", "hey emma, are you still there",
                     "hey emet ... how far away is the moon", None]
    nums = [e.number for _f, _k, e, _p, _pos in inner.shows]
    assert nums == [1, 2, 3, 2]
    assert any(n.startswith("marked trial-30s-01-a-near/02") for n in inner.notes)


@pytest.mark.parametrize("cued", [False, True])
def test_the_take_stays_on_screen_with_the_count_in_below_it(capsys, tmp_path, cued):
    """From each NOW to the next, and from the last to the end, that take's
    whole text stays on screen; the count-in is a line under it, never in
    its place, and "next:" is under that (the first sitting, 2026-11-25:
    the text of the wake_pause takes went too soon). The lead keeps its own
    line through its count-in. The cue file changes nothing on screen."""
    bank = make_bank(tmp_path)
    screen = record.Screen(width=100, height=60)
    if cued:
        screen = record.CueScreen(screen, tmp_path / "cues.txt")
    record.run_sitting(record.load_plan(TRIAL), bank, clock=record.VirtualClock(), screen=screen,
                       keys=record.NoKeys(), popen=FakeProc, level=lambda d: None, today="2026-11-24")
    screens = capsys.readouterr().out.split(record.Screen.CLEAR)[1:]
    nows = [i for i, sc in enumerate(screens) if "\n\nNOW: " in sc]
    takes = record.load_plan(TRIAL).files[0].takes
    assert len(nows) == 3
    rest_after = ["next (sheet 2): hey emet ... how far away is the moon",
                  "next (sheet 3): hey emma, are you still there", "next: nothing more in this file"]
    get_ready = ["the name, a short pause, then the sentence", "say only this. It must not wake the robot", None]
    for k, at in enumerate(nows):
        upto = nows[k + 1] if k + 1 < len(nows) else len(screens)
        text = "\n".join(record.big(takes[k].text, 100))
        assert f"prompt {k + 1} of 4 (sheet {k + 1})" in screens[at] and "NOW: " + record.INSTRUCTIONS[takes[k].kind] in screens[at]
        counts = []
        for sc in screens[at:upto]:
            if not sc.startswith(f"trial-30s-01-a-near   prompt {k + 1} of 4"):
                break  # the kept slot's screen, or the file's closing notes
            assert text in sc, (k, sc[:200])
            lines = sc.partition(text)[2].strip("\n").splitlines()
            if lines[0].startswith("next prompt in"):
                counts.append(lines.pop(0))
            assert lines[0] == rest_after[k]
        want = [] if get_ready[k] is None else [f"next prompt in {n} s: {get_ready[k]}" for n in (3, 2, 1)]
        assert counts == want, k
    lead = screens[:nows[0]]
    assert [sc.count("next prompt in") for sc in lead] == [0, 1, 1, 1]
    assert all("the room first: the first prompt comes at 5 s" in sc for sc in lead)
    assert all("next (sheet 1): hey emet, what time is it" in sc for sc in lead)


def test_the_cue_file_has_a_line_at_each_count_and_each_now(tmp_path):
    cues = tmp_path / "logs" / "cues.txt"
    code = record.main([str(TRIAL), "--dry-run", "--bank", str(tmp_path / "dry"), "--cues", str(cues),
                        "--dry-keys", "trial-30s-01-a-near:2:r"])
    assert code == 0
    lines = cues.read_text(encoding="utf-8").splitlines()
    want = []
    for k in range(4):
        want += [f"count {n} trial-30s-01-a-near {k + 1} {(5 + 8 * k - n) * 16000}" for n in (3, 2, 1)]
        want.append(f"now trial-30s-01-a-near {k + 1} {(5 + 8 * k) * 16000}")
    # The r pressed after the second NOW is a `mark` line there, ahead of the third take's count-in.
    want.insert(8, "mark trial-30s-01-a-near 2 208000")
    assert [ln.split(" due=", 1)[0] for ln in lines] == want
    mark = record_cue(lines[8])
    assert {k: mark[k] for k in ("key", "take", "result")} == {
        "key": "r", "take": "trial-30s-01-a-near/02", "result": "marked"}
    assert float(mark["until"]) - float(mark["due"]) == pytest.approx(8.0, abs=0.01)  # the third NOW, 8 s on
    dues = [float(record_cue(ln)["due"]) for ln in lines]
    assert dues == sorted(dues)


def test_each_cue_carries_the_time_it_was_due(tmp_path):
    clock = iter([100.0, 101.0, 102.0, 103.0])
    screen = record.CueScreen(ListScreen(), tmp_path / "cues.txt", wall=lambda: next(clock))
    f = record.load_plan(TRIAL).files[0]
    entry = record.Entry(f.takes[0], number=1)
    for n in (3, 2, 1):
        screen.countdown(f, 0, n, entry, 80000 - n * 16000)
    screen.show(f, 0, entry, 1, 80000)
    assert (tmp_path / "cues.txt").read_text(encoding="utf-8").splitlines() == [
        "count 3 trial-30s-01-a-near 1 32000 due=100.000", "count 2 trial-30s-01-a-near 1 48000 due=101.000",
        "count 1 trial-30s-01-a-near 1 64000 due=102.000", "now trial-30s-01-a-near 1 80000 due=103.000"]


def test_a_pause_take_cues_one_now_for_its_three_screens(tmp_path):
    """The NOW cue of a pause take comes at its prompt, never at HOLD or at
    the rest of its sentence."""
    bank = make_bank(tmp_path)
    cues = tmp_path / "cues.txt"
    screen = record.CueScreen(ListScreen(), cues, wall=lambda: 0.0)
    run(record.parse_plan(minimal_plan(["z"])), bank, screen=screen)
    assert cues.read_text(encoding="utf-8").splitlines() == [
        "count 3 t-01 1 32000 due=0.000", "count 2 t-01 1 48000 due=0.000", "count 1 t-01 1 64000 due=0.000",
        "now t-01 1 80000 due=0.000"]


def test_a_cue_that_cannot_be_written_never_stops_the_recording(tmp_path):
    bank = make_bank(tmp_path)
    blocked = tmp_path / "cues-dir"
    blocked.mkdir()
    screen = record.CueScreen(ListScreen(), blocked)  # a directory: every write fails
    res = record.run_sitting(record.load_plan(TRIAL), bank, clock=record.VirtualClock(), screen=screen,
                             keys=record.NoKeys(), popen=FakeProc, level=lambda d: None, today="2026-11-25")
    assert not res.problems and manifest(bank, "trial-30s-01-a-near")["sha256"]


def screens_of(plan, width, height):
    """Every screen the prompter draws for a plan's takes, as text."""
    out = io.StringIO()
    screen = record.Screen(out=out, width=width, height=height)
    for f in plan.files:
        entries = [record.Entry(t, number=f.first_number + i) for i, t in enumerate(f.takes)]
        screen.waiting(f, entries[0], 0)
        for k, e in enumerate(entries):
            nxt = entries[k + 1] if k + 1 < len(entries) else None
            for n in (3, 2, 1):
                screen.countdown(f, k, n, e, 0)
            for part in ((1, 2, 3) if e.take.kind == "pause" else (1,)):
                screen.show(f, k, e, part, 0, upcoming=nxt)
                yield f, e, part, out.getvalue().split(record.Screen.CLEAR)[-1]
                for n in (3, 2, 1):
                    screen.countdown(f, k + 1, n, nxt, 0)
                    yield f, e, part, out.getvalue().split(record.Screen.CLEAR)[-1]


@pytest.mark.parametrize("width, height", [(100, 30), (80, 24)])
def test_every_screen_fits_the_terminal_with_its_head_and_first_words(width, height):
    """At 100 by 30, 354 of 1035 count-in screens were taller than the
    terminal (the review of 2026-11-25). Now every screen fits, and its
    first lines are the head, the instruction and the take's first words."""
    count = 0
    for plan in plans() + [record.load_plan(TRIAL)]:
        for f, e, part, sc in screens_of(plan, width, height):
            count += 1
            lines = sc.rstrip("\n").split("\n")
            assert record.screen_rows(lines, width) <= height - 1, (f.id, len(lines))
            real = [ln for ln in lines if ln]
            assert real[0].startswith(f.id + "   prompt") and real[1].removeprefix("NOW: ").startswith(record.INSTRUCTIONS[e.take.kind][:10])
            if e.take.kind in record.SILENT_KINDS:
                # Ledger L140: a room tone's text is never shown as words to say.
                assert e.take.text not in sc and real[2].startswith("next"), (f.id, real[2][:60])
                continue
            words = record.prompt_words(e.take, part)
            first = record.big(words.split()[0], width)[0]
            assert real[2] == words[:len(real[2])] or real[2].startswith(first), (f.id, real[2][:60])
    assert count > 1000


def test_a_short_terminal_drops_spacing_then_letters_never_the_head():
    plan = record.load_plan(SITTINGS[0])
    tall = [sc for _f, _e, _p, sc in screens_of(plan, 100, 60)]
    short = [sc for _f, _e, _p, sc in screens_of(plan, 100, 30)]
    tiny = [sc for _f, _e, _p, sc in screens_of(plan, 100, 12)]
    assert any(record.KEYS_LINE in sc for sc in tall) and any(record.KEYS_LINE not in sc for sc in short)
    assert any("█" in sc for sc in short) and any("█" not in sc for sc in tiny)
    assert all(record.screen_rows(sc.rstrip("\n").split("\n"), 100) <= 11 for sc in tiny)
    assert all(sc.split("\n")[0].startswith("v1s1-") for sc in tiny)


def test_a_screen_too_tall_even_in_plain_words_is_cut_at_the_bottom():
    """A paragraph on a terminal six rows high: the head, the instruction and
    the paragraph's first words stay; what does not fit goes from the end."""
    plan = record.load_plan(SITTINGS[1])
    f = next(f for f in plan.files if f.takes[0].kind == "long")
    out = io.StringIO()
    screen = record.Screen(out=out, width=100, height=6)
    entry = record.Entry(f.takes[0], number=f.first_number)
    screen.show(f, 0, entry, 1, 0, upcoming=record.Entry(f.takes[1], number=f.first_number + 1))
    screen.countdown(f, 1, 3, record.Entry(f.takes[1]), 0)
    for sc in out.getvalue().split(record.Screen.CLEAR)[1:]:
        lines = sc.rstrip("\n").split("\n")
        assert record.screen_rows(lines, 100) <= 5
        assert lines[0].startswith(f.id + "   prompt") and lines[1].endswith("the name, then read the paragraph in one go")
        assert lines[2].startswith(f.takes[0].text[:40])


def test_a_real_sitting_writes_its_cues_where_home_is(fake_home, tmp_path, monkeypatch):
    """sit.py sends --cues '~/...' quoted, so record.py must expand the ~
    itself, and a real sitting's screen must be the one that writes cues."""
    bank = make_bank(tmp_path / "bank")
    seen: list[str] = []
    sitting_ready(monkeypatch, bank, seen)
    assert record.main([str(TRIAL), "--bank", str(bank), "--cues", "~/v/cues.txt"]) == 0
    screen = SITTING_KW[-1]["screen"]
    assert isinstance(screen, record.CueScreen) and screen.path == fake_home / "v" / "cues.txt"
    assert isinstance(screen.inner, record.Screen)


def test_a_dry_run_bank_named_with_a_tilde_is_in_home(fake_home, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert record.main([str(TRIAL), "--dry-run", "--bank", "~/drybank"]) == 0
    assert (fake_home / "drybank" / "manifests" / "trial-30s-01-a-near.json").is_file()
    assert not (tmp_path / "~").exists()


def test_again_never_takes_another_plan_file_for_a_recording_of_it(tmp_path):
    """A plan whose files are t-01 and t-01-2: --again t-01 replaces t-01,
    never the other file, and records t-01-3."""
    phrases = {"a": {"kind": "one_breath", "text": "hey emet, hi", "question": "hi", "first_sound": "hh"}}
    doc = minimal_plan(["a"], phrases=phrases)
    doc["files"].append({"id": "t-01-2", "at": "p", "takes": ["a"]})
    plan = record.parse_plan(doc)
    bank = make_bank(tmp_path)
    run(plan, bank)
    record.run_again(plan, bank, "t-01", clock=record.VirtualClock(), screen=ListScreen(), keys=record.NoKeys(),
                     popen=FakeProc, level=lambda d: None, today="2026-11-25")
    assert manifest(bank, "t-01-3")["made_with"].endswith("; again for t-01")
    assert all(t["exclude"] for t in manifest(bank, "t-01")["takes"])
    assert all(t["exclude"] is None for t in manifest(bank, "t-01-2")["takes"])
    new, replaced = record.plan_again(plan, bank, "t-01")
    assert (new.id, replaced) == ("t-01-4", "t-01-3")


def test_again_never_takes_a_file_no_again_made_for_a_recording_of_it(tmp_path):
    """A manifest named t-01-2 that --again did not make (another plan's, or
    one copied in) is passed over: the replaced recording is still t-01."""
    phrases = {"a": {"kind": "one_breath", "text": "hey emet, hi", "question": "hi", "first_sound": "hh"}}
    plan = record.parse_plan(minimal_plan(["a"], phrases=phrases))
    bank = make_bank(tmp_path)
    run(plan, bank)
    other = manifest(bank, "t-01")
    other.update(id="t-01-2", path="audio/t-01-2.wav", made_with="tools/bank/record.py, plan another")
    for take in other["takes"]:
        take["id"] = take["id"].replace("t-01/", "t-01-2/")
    (bank / "manifests" / "t-01-2.json").write_text(json.dumps(other), encoding="utf-8")
    new, replaced = record.plan_again(plan, bank, "t-01")
    assert (new.id, replaced) == ("t-01-3", "t-01")


def test_the_sheet_numbers_the_takes_through_the_sitting(capsys):
    plan = record.load_plan(SITTINGS[0])
    assert record.main([str(SITTINGS[0]), "--check"]) == 0
    lines = [ln for ln in capsys.readouterr().out.splitlines() if ln[:6].strip().isdigit()]
    assert [int(ln.split()[0]) for ln in lines] == list(range(1, 181))
    second = plan.files[1]
    assert second.first_number == len(plan.files[0].takes) + 1
    assert lines[second.first_number - 1].split(None, 1)[1] == record.manifest_text(second.takes[0])


# ------------------------------------------------------------------ --again

def recorded_trial(tmp_path) -> tuple[Path, object]:
    bank = make_bank(tmp_path)
    plan = record.load_plan(TRIAL)
    run(plan, bank)
    return bank, plan


def test_again_records_the_file_under_the_next_id_and_excludes_the_old_takes(tmp_path):
    bank, plan = recorded_trial(tmp_path)
    old_wav = (bank / "audio" / "trial-30s-01-a-near.wav").read_bytes()
    res = record.run_again(plan, bank, "trial-30s-01-a-near", clock=record.VirtualClock(), screen=ListScreen(),
                           keys=record.NoKeys(), popen=FakeProc, level=lambda d: None, today="2026-11-24")
    assert [r.id for r in res.files] == ["trial-30s-01-a-near-2"] and not res.problems
    new = manifest(bank, "trial-30s-01-a-near-2")
    assert new["made_with"] == "tools/bank/record.py, plan trial-30s; again for trial-30s-01-a-near"
    assert [t["text"] for t in new["takes"]] == [t.text for t in plan.files[0].takes]
    old = manifest(bank, "trial-30s-01-a-near")
    assert all(t["exclude"] == {"reason": "the maintainer asked for this file again; recorded again as "
                                          "trial-30s-01-a-near-2 (record.py --again)", "date": "2026-11-24"}
               for t in old["takes"])
    assert (bank / "audio" / "trial-30s-01-a-near.wav").read_bytes() == old_wav
    index = json.loads((bank / "bank.json").read_text(encoding="utf-8"))
    assert index["files"] == ["manifests/trial-30s-01-a-near.json", "manifests/trial-30s-01-a-near-2.json"]
    lines, good, bad = check.check(bank, [], False)
    assert (good, bad) == (2, 0), lines


def test_again_twice_replaces_the_latest_and_keeps_earlier_reasons(tmp_path):
    bank, plan = recorded_trial(tmp_path)
    kw = dict(clock=record.VirtualClock(), screen=ListScreen(), keys=record.NoKeys(), popen=FakeProc,
              level=lambda d: None)
    record.run_again(plan, bank, "trial-30s-01-a-near", today="2026-11-24", **kw)
    record.run_again(plan, bank, "trial-30s-01-a-near", today="2026-11-25", **kw)
    assert manifest(bank, "trial-30s-01-a-near-3")["made_with"].endswith("again for trial-30s-01-a-near-2")
    assert {t["exclude"]["date"] for t in manifest(bank, "trial-30s-01-a-near")["takes"]} == {"2026-11-24"}
    assert {t["exclude"]["date"] for t in manifest(bank, "trial-30s-01-a-near-2")["takes"]} == {"2026-11-25"}
    assert all(t["exclude"] is None for t in manifest(bank, "trial-30s-01-a-near-3")["takes"])


def test_again_keeps_the_reason_of_a_take_excluded_already(tmp_path):
    """A take marked for a retake keeps that reason; only the takes still
    open are excluded for the new recording."""
    bank = make_bank(tmp_path)
    plan = record.load_plan(TRIAL)
    run(plan, bank, keys=record.ScriptedKeys({("trial-30s-01-a-near", 1): "r"}))
    record.run_again(plan, bank, "trial-30s-01-a-near", clock=record.VirtualClock(), screen=ListScreen(),
                     keys=record.NoKeys(), popen=FakeProc, level=lambda d: None, today="2026-11-24")
    reasons = [t["exclude"]["reason"] for t in manifest(bank, "trial-30s-01-a-near")["takes"]]
    assert reasons[1] == "marked a retake at the prompter"
    assert [r.startswith("the maintainer asked for this file again") for r in reasons] == [True, False, True, True]


def test_again_leaves_the_old_takes_when_the_new_file_does_not_close(tmp_path):
    bank, plan = recorded_trial(tmp_path)

    class Hung(FakeProc):
        def wait(self, timeout=None):
            raise subprocess.TimeoutExpired("arecord", timeout)

    screen = ListScreen()
    record.run_again(plan, bank, "trial-30s-01-a-near", clock=record.VirtualClock(), screen=screen,
                     keys=record.NoKeys(), popen=Hung, level=lambda d: None, today="2026-11-24")
    assert all(t["exclude"] is None for t in manifest(bank, "trial-30s-01-a-near")["takes"])
    assert "trial-30s-01-a-near is left as it was: trial-30s-01-a-near-2 did not close" in screen.notes


def test_again_refuses_a_file_the_plan_lacks_or_never_recorded(tmp_path, capsys):
    bank = make_bank(tmp_path)
    plan = record.load_plan(TRIAL)
    with pytest.raises(record.AgainError, match="is not a file of plan trial-30s"):
        record.plan_again(plan, bank, "no-such-file")
    with pytest.raises(record.AgainError, match="was never recorded"):
        record.plan_again(plan, bank, "trial-30s-01-a-near")
    assert record.main([str(TRIAL), "--dry-run", "--again", "trial-30s-01-a-near", "--bank", str(bank)]) == 2
    assert "was never recorded" in capsys.readouterr().err


def test_a_real_again_is_refused_before_anything_records(fake_home, tmp_path, monkeypatch, capsys):
    bank = make_bank(tmp_path / "bank")
    seen: list[str] = []
    sitting_ready(monkeypatch, bank, seen)
    assert record.main([str(TRIAL), "--bank", str(bank), "--again", "trial-30s-01-a-near"]) == 2
    assert seen == [] and "was never recorded" in capsys.readouterr().err
    assert not record.lock_path().exists()


def test_a_dry_run_of_again_says_what_it_would_do_and_changes_nothing(tmp_path, capsys):
    bank, _plan = recorded_trial(tmp_path)
    before = {p: p.read_bytes() for p in bank.rglob("*") if p.is_file()}
    capsys.readouterr()
    assert record.main([str(TRIAL), "--dry-run", "--again", "trial-30s-01-a-near", "--bank", str(bank)]) == 0
    out = capsys.readouterr().out
    assert "would record the plan's trial-30s-01-a-near again as trial-30s-01-a-near-2" in out
    assert "would exclude 3 take(s) of trial-30s-01-a-near" in out
    assert "     5.0 s     80000  01.1  one_breath    hey emet, what time is it" in out
    after = {p: p.read_bytes() for p in bank.rglob("*") if p.is_file()}
    assert after == before


def test_the_bank_is_append_only(tmp_path):
    bank = make_bank(tmp_path)
    plan = record.load_plan(TRIAL)
    run(plan, bank)
    before = (bank / "audio" / "trial-30s-01-a-near.wav").read_bytes()
    res = run(plan, bank)
    assert res.skipped == ["trial-30s-01-a-near"] and len(FakeProc.launched) == 1
    assert (bank / "audio" / "trial-30s-01-a-near.wav").read_bytes() == before
    (bank / "manifests" / "trial-30s-01-a-near.json").unlink()
    res = run(plan, bank)
    assert res.problems and "append-only" in res.problems[0] and len(FakeProc.launched) == 1


def test_consent_is_checked_before_a_real_run(tmp_path):
    plan = record.load_plan(TRIAL)
    assert "does not exist" in record.check_consent(plan, tmp_path / "none")[0]
    bank = make_bank(tmp_path / "ok")
    assert record.check_consent(plan, bank) == []
    (bank / "consent" / "s01.txt").write_text("  \n", encoding="utf-8")
    assert "missing or empty" in record.check_consent(plan, bank)[0]
    other = make_bank(tmp_path / "other")
    doc = json.loads((other / "bank.json").read_text(encoding="utf-8"))
    doc["speakers"] = {"s02": {"consent": "consent/s01.txt"}}
    (other / "bank.json").write_text(json.dumps(doc), encoding="utf-8")
    assert "not listed" in record.check_consent(plan, other)[0]


def test_a_generated_voice_is_never_recorded(tmp_path):
    """A sitting records a person. A plan that names a generated voice
    (`g` and digits, FORMAT.md) is refused in words that say so, where the
    loader used to call the id a name; and a plan built without the loader
    is refused by the consent check, which used to raise KeyError on the
    voice record a generated bank lists in place of a consent file."""
    doc = minimal_plan(["a"])
    doc["speaker"] = "g01"
    with pytest.raises(record.PlanError, match="a generated voice is never recorded") as refused:
        record.parse_plan(doc)
    assert "never a name" not in str(refused.value)

    bank = make_bank(tmp_path / "generated")
    index = json.loads((bank / "bank.json").read_text(encoding="utf-8"))
    index["speakers"] = {"g01": {"voice": "voices/g01.json"}}
    (bank / "bank.json").write_text(json.dumps(index), encoding="utf-8")
    plan = record.load_plan(TRIAL)
    plan.speaker = "g01"
    problems = record.check_consent(plan, bank)
    assert len(problems) == 1 and "a generated voice is never recorded" in problems[0]
    assert "consent file" not in problems[0]


def test_a_manifest_left_open_is_closed_from_its_file(tmp_path):
    bank = make_bank(tmp_path)

    class Hung(FakeProc):
        def wait(self, timeout=None):
            raise subprocess.TimeoutExpired("arecord", timeout)

    res = record.run_sitting(record.load_plan(TRIAL), bank, clock=record.VirtualClock(), screen=ListScreen(),
                             keys=record.NoKeys(), popen=Hung, level=lambda d: None, today="2026-10-27")
    assert "left alone" in res.problems[0]
    path = bank / "manifests" / "trial-30s-01-a-near.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    assert doc["sha256"] is None
    doc["takes"][-1]["slot"]["end"] = None  # as a prompter killed in its last slot leaves it
    path.write_text(json.dumps(doc), encoding="utf-8")
    assert check.check(bank, [], False)[2] == 0  # not in the index yet
    assert record.close_open(bank, "trial-30s-01-a-near", "2026-10-27") == []
    assert manifest(bank, "trial-30s-01-a-near")["takes"][-1]["slot"]["end"] == 38 * 16000
    lines, good, bad = check.check(bank, [], False)
    assert (good, bad) == (1, 0), lines


@pytest.fixture
def fake_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    assert record.lock_path() == home / "emet-ci" / "lock"
    return home


RUNNER_LOCK = "token 0123abcd\nby tools/body/run.py\nstarted 2026-10-28T01:00:00-07:00\n"


def test_the_lock_is_the_runners_made_once_and_freed_only_with_its_token(fake_home):
    lock = record.lock_path()
    now = record.datetime.datetime(2026, 10, 28, 1, 2, 3).astimezone()
    token, held = record.take_lock(lock, now)
    lines = lock.read_text(encoding="utf-8").splitlines()
    assert token and held == [] and lines == [f"token {token}", "by tools/bank/record.py", f"started {now.isoformat(timespec='seconds')}"]
    again, held = record.take_lock(lock, now)
    assert again is None and held == lines and lock.read_text(encoding="utf-8").splitlines() == lines
    assert record.release_lock(lock, "not-ours") is False and lock.exists()
    assert record.release_lock(lock, token) is True and not lock.exists()


SITTING_KW: list[dict] = []


def sitting_ready(monkeypatch, bank, seen):
    """main's real path with the terminal, arecord and the sitting stood in for."""

    class Keys:
        def __enter__(self):
            return record.NoKeys()

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(record.sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(record, "TerminalKeys", Keys)
    monkeypatch.setattr(record.shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(record.signal, "signal", lambda *a: None)

    def sitting(plan, bank_, **kw):
        seen.append(record.lock_path().read_text(encoding="utf-8"))
        SITTING_KW.append(kw)
        return record.SittingResult()

    monkeypatch.setattr(record, "run_sitting", sitting)


def test_a_sitting_holds_the_lock_and_frees_it(fake_home, tmp_path, monkeypatch):
    bank = make_bank(tmp_path / "bank")
    seen: list[str] = []
    sitting_ready(monkeypatch, bank, seen)
    assert record.main([str(TRIAL), "--bank", str(bank)]) == 0
    assert len(seen) == 1 and "by tools/bank/record.py" in seen[0]
    assert not record.lock_path().exists()


def test_a_sitting_refuses_while_the_runner_holds_the_lock(fake_home, tmp_path, monkeypatch, capsys):
    bank = make_bank(tmp_path / "bank")
    seen: list[str] = []
    sitting_ready(monkeypatch, bank, seen)
    lock = record.lock_path()
    lock.parent.mkdir(parents=True)
    lock.write_text(RUNNER_LOCK, encoding="utf-8")
    assert record.main([str(TRIAL), "--bank", str(bank)]) == 2
    assert seen == [] and "is held: token 0123abcd / by tools/body/run.py" in capsys.readouterr().err
    assert lock.read_text(encoding="utf-8") == RUNNER_LOCK


def test_a_stopped_sitting_still_frees_the_lock(fake_home, tmp_path, monkeypatch):
    bank = make_bank(tmp_path / "bank")

    def stopped(plan, bank_, **kw):
        assert record.lock_path().exists()
        raise KeyboardInterrupt

    sitting_ready(monkeypatch, bank, [])
    monkeypatch.setattr(record, "run_sitting", stopped)
    with pytest.raises(KeyboardInterrupt):
        record.main([str(TRIAL), "--bank", str(bank)])
    assert not record.lock_path().exists()


def test_a_dropped_session_while_waiting_leaves_the_file_to_close(tmp_path):
    bank = make_bank(tmp_path)

    class Dropped(FakeProc):
        def wait(self, timeout=None):
            raise record.Stopped()

    res = record.run_sitting(record.load_plan(TRIAL), bank, clock=record.VirtualClock(), screen=ListScreen(),
                             keys=record.NoKeys(), popen=Dropped, level=lambda d: None, today="2026-10-27")
    assert res.stopped and "--close trial-30s-01-a-near" in res.problems[0]
    assert FakeProc.launched[0].signals == []


def test_the_start_estimate_comes_down_to_the_earliest_write(tmp_path):
    wav = tmp_path / "x.wav"
    est = record.StartEstimate(wav, launched=10.0)
    assert est.t0 == 10.0
    wav.write_bytes(bytes(44 + 2 * 1600))      # 0.1 s on disk at 10.25: started by 10.15
    est.update(10.25)
    assert est.t0 == pytest.approx(10.15)
    wav.write_bytes(bytes(44 + 2 * 3200))      # 0.2 s on disk at 10.32: started by 10.12
    est.update(10.32)
    assert est.t0 == pytest.approx(10.12)
    wav.write_bytes(bytes(44 + 2 * 16000 * 5))  # all of it at once, as the stub writes
    est.update(10.40)
    assert est.t0 == 10.0                       # never before the launch
    assert est.position(10.5) == 8000


def test_the_dry_run_prints_the_schedule_and_writes_the_manifests(tmp_path, capsys):
    bank = tmp_path / "dry"
    code = record.main([str(TRIAL), "--dry-run", "--bank", str(bank), "--dry-keys", "trial-30s-01-a-near:2:r"])
    out = capsys.readouterr().out
    assert code == 0
    assert "     5.0 s     80000  01.1  one_breath    hey emet, what time is it" in out
    assert "(again: trial-30s-01-a-near/02)" in out
    doc = manifest(bank, "trial-30s-01-a-near")
    assert len(doc["takes"]) == 4 and doc["sha256"]


def test_big_text_wraps_at_words_and_draws_seven_rows():
    rows = record.big("hey emet, what time is it", 60)
    assert len(rows) == 7 * 3 + 2  # three lines of ten glyphs, a blank row between
    assert all(len(r) <= 60 for r in rows)
    assert record.big("~", 60) == [""] * 7


# ------------------------------------------------------------------ the capture controls (0.5.8-D2)

AGC = "Auto Gain Control"
GET = ["amixer", "-c", "Device", "sget", AGC]


def sget_text(name: str, state: str) -> str:
    """amixer's sget of a playback switch, its channel line as the Pi printed
    it into the manifests of 2026-11-25 (`Auto Gain Control: Playback [on]`)."""
    return (f"Simple mixer control '{name}',0\n  Capabilities: pswitch pswitch-joined\n"
            f"  Playback channels: Mono\n  Mono: Playback [{state}]\n")


class FakeAmixer:
    """amixer on card Device, in memory, standing in for the subprocess.run
    that record.Amixer calls. Writes listed in `ignore` (1 for the first)
    leave the control as it was, as a card that refuses one would; with
    `unreadable` every read fails. Every command is kept."""

    def __init__(self, state="on", ignore=(), unreadable=False):
        self.state = {AGC: state}
        self.calls: list[list[str]] = []
        self.writes = 0
        self.ignore = set(ignore)
        self.unreadable = unreadable

    def __call__(self, cmd, **kw):
        assert kw.get("timeout") and kw.get("capture_output") and kw.get("text"), kw
        assert cmd[0] == "amixer" and cmd[cmd.index("-c") + 1] == "Device", cmd
        self.calls.append(list(cmd))
        if "sget" in cmd:
            name = cmd[-1]
            if self.unreadable or name not in self.state:
                return subprocess.CompletedProcess(cmd, 1, "", f"amixer: Unable to find simple control '{name}',0\n")
            return subprocess.CompletedProcess(cmd, 0, sget_text(name, self.state[name]), "")
        assert cmd[1] == "-q" and cmd[-3] == "sset" and cmd[-1] in ("on", "off"), cmd
        self.writes += 1
        if self.writes not in self.ignore:
            self.state[cmd[-2]] = cmd[-1]
        return subprocess.CompletedProcess(cmd, 0, "", "")

    def sets(self) -> list[str]:
        return [c[-1] for c in self.calls if "sset" in c]


def capture_doc(states=("on", "off", "on")) -> dict:
    """Files t-01, t-02, ... at one place, a take each, the gain control as
    given; the plan's own state is on, as sitting 2's is."""
    doc = minimal_plan(["a"], phrases={"a": {"kind": "one_breath", "text": "hey emet, hi", "question": "hi",
                                             "first_sound": "hh"}})
    doc.update(device=CARD, capture={AGC: "on"})
    doc["files"] = [dict({"id": f"t-{i:02d}", "at": "p", "takes": ["a"]}, **({"capture": {AGC: s}} if s != "on" else {}))
                    for i, s in enumerate(states, 1)]
    return doc


def run_captured(plan, bank, amixer, state_path, keys=None, popen=FakeProc, notes=None, **kw):
    """A sitting with the capture guard on the fake amixer. Each recorder's
    launch notes the file and the control's state as it started."""
    notes = [] if notes is None else notes
    launched: list[tuple[str, str]] = []

    def start(cmd, **pkw):
        launched.append((Path(cmd[-1]).stem, amixer.state[AGC]))
        return popen(cmd, **pkw)

    cap = record.Capture(plan, record.Amixer("Device", run=amixer), note=notes.append, state_path=state_path)
    res = record.run_sitting(plan, bank, clock=record.VirtualClock(), screen=ListScreen(), keys=keys or record.NoKeys(),
                             popen=start, level=lambda d: f"{AGC}: Playback [{amixer.state[AGC]}]",
                             today="2026-12-01", capture=cap, tree=bank / "no-tree", **kw)
    return res, launched, notes


def test_amixer_is_asked_for_one_control_and_its_state_read_from_every_channel():
    assert record.switch_state(sget_text(AGC, "off")) == "off" and record.switch_state(sget_text(AGC, "on")) == "on"
    two = "  Front Left: Capture 16 [100%] [23.81dB] [on]\n  Front Right: Capture 16 [100%] [23.81dB] [off]\n"
    assert record.switch_state(two) is None and record.switch_state("Simple mixer control 'Mic',0\n") is None
    assert record.amixer_command("Device", AGC) == GET
    assert record.amixer_command("Device", AGC, "off") == ["amixer", "-q", "-c", "Device", "sset", AGC, "off"]


@pytest.mark.parametrize("edit, says", [
    (lambda d: d.update(capture={AGC: "half"}), "a switch, on or off"),
    (lambda d: d.update(capture={}), "names each control it sets"),
    (lambda d: d["files"][1].update(capture={"Mic": "off"}), "which the plan's own capture does not name"),
    (lambda d: d.update(device="default"), "names no card"),
])
def test_a_capture_field_that_breaks_a_rule_is_refused(edit, says):
    doc = capture_doc()
    edit(doc)
    with pytest.raises(record.PlanError, match=says):
        record.parse_plan(doc)


def test_each_file_is_set_and_read_back_before_its_recorder_starts(tmp_path):
    amixer = FakeAmixer()
    plan = record.parse_plan(capture_doc(("on", "off", "off", "on")))
    bank = make_bank(tmp_path / "bank")
    res, launched, notes = run_captured(plan, bank, amixer, tmp_path / "state.json")
    assert not res.problems
    assert launched == [("t-01", "on"), ("t-02", "off"), ("t-03", "off"), ("t-04", "on")]
    assert [manifest(bank, f"t-0{i}")["capture_level"] for i in range(1, 5)] == [
        f"{AGC}: Playback [{s}]" for s in ("on", "off", "off", "on")]
    off, on = (["amixer", "-q", "-c", "Device", "sset", AGC, s] for s in ("off", "on"))
    assert amixer.calls == [GET, GET,            # found at the start; t-01 on already
                            GET, off, GET,       # t-02
                            GET,                 # t-03 off already
                            GET, on, GET,        # t-04
                            GET]                 # the end: on, as found
    assert notes == [f"t-02: {AGC} set off, read back off (it was on)", f"t-04: {AGC} set on, read back on (it was off)",
                     f"{AGC}: on at the start, on now, read back"]
    assert record.where_line(plan.files[1]).endswith(f"{AGC} off") and AGC not in record.where_line(plan.files[0])
    assert check.check(bank, [], False)[1:] == (4, 0)


def test_a_control_that_reads_otherwise_is_refused_before_the_recorder(tmp_path):
    amixer = FakeAmixer(ignore={1})
    plan = record.parse_plan(capture_doc(("on", "off", "on")))
    bank = make_bank(tmp_path / "bank")
    res, launched, _ = run_captured(plan, bank, amixer, tmp_path / "state.json")
    assert launched == [("t-01", "on")]
    assert res.problems == [f"t-02: {AGC} reads on after it was set off; this file is not recorded and the sitting "
                            "stops here"]
    assert not (bank / "manifests" / "t-02.json").exists() and not (bank / "audio" / "t-02.wav").exists()
    assert amixer.state[AGC] == "on"


class RaiseAt(record.ScriptedKeys):
    """`exc` at the n-th question between files, or while a slot is on screen."""

    def __init__(self, exc, ask=None, slot=None):
        super().__init__({})
        self.exc, self.ask_at, self.slot, self.asks = exc, ask, slot, 0

    def ask(self, prompt):
        self.asks += 1
        if self.asks == self.ask_at:
            raise self.exc
        return "go"

    def poll(self, file_id, slot):
        if slot == self.slot:
            raise self.exc
        return None


class Broken(FakeProc):
    def __init__(self, cmd, **kwargs):
        raise OSError("the recorder could not start")


@pytest.mark.parametrize("states, keys, popen, ignore, raises", [
    pytest.param(("off",), None, FakeProc, (), None, id="the end"),
    pytest.param(("off", "off"), record.ScriptedKeys({}, answers=["go", "quit"]), FakeProc, (), None, id="q"),
    pytest.param(("off",), RaiseAt(KeyboardInterrupt, slot=0), FakeProc, (), None, id="ctrl-c at a prompt"),
    pytest.param(("off", "off"), RaiseAt(KeyboardInterrupt, ask=2), FakeProc, (), KeyboardInterrupt,
                 id="ctrl-c between files"),
    pytest.param(("off",), RaiseAt(record.Stopped, slot=0), FakeProc, (), None, id="sighup at a prompt"),
    pytest.param(("off", "off"), RaiseAt(record.Stopped, ask=2), FakeProc, (), record.Stopped,
                 id="sighup between files"),
    pytest.param(("off",), None, Broken, (), OSError, id="an error in record_file"),
    pytest.param(("off", "on"), None, FakeProc, {2}, None, id="a refusal after a write"),
])
def test_the_state_found_goes_back_however_the_sitting_ends(tmp_path, states, keys, popen, ignore, raises):
    """Each way leaves the control off when the sitting ends, and each puts
    back the on it found, reads it back and says so; the note that held the
    found state is gone once it is back."""
    amixer = FakeAmixer(ignore=ignore)
    state = tmp_path / "state" / "record-capture.json"
    plan = record.parse_plan(capture_doc(states))
    notes: list[str] = []
    if raises is None:
        _res, launched, _ = run_captured(plan, make_bank(tmp_path / "bank"), amixer, state, keys=keys, popen=popen,
                                         notes=notes)
        assert launched[0] == ("t-01", "off")
    else:
        with pytest.raises(raises):
            run_captured(plan, make_bank(tmp_path / "bank"), amixer, state, keys=keys, popen=popen, notes=notes)
    assert "off" in amixer.sets() and amixer.sets()[-1] == "on" and amixer.state[AGC] == "on"
    assert notes[-1] == f"{AGC}: on at the start, on now, read back"
    assert not state.exists()


def test_the_state_found_is_kept_on_disk_while_a_control_is_changed(tmp_path):
    amixer = FakeAmixer()
    state = tmp_path / "state" / "record-capture.json"
    plan = record.parse_plan(capture_doc(("off", "on")))
    seen = []

    def popen(cmd, **kw):
        seen.append(json.loads(state.read_text(encoding="utf-8")) if state.exists() else None)
        return FakeProc(cmd, **kw)

    run_captured(plan, make_bank(tmp_path / "bank"), amixer, state, popen=popen)
    assert seen[0] == {"format": "emet-record-capture/1", "card": "Device", "found": {AGC: "on"},
                       "by": "tools/bank/record.py", "plan": "t"}
    assert not state.exists()


def test_a_run_that_died_with_the_control_changed_is_put_right_by_the_next(tmp_path):
    """A run killed inside the block (SIGKILL, or a power cut after a clean
    shutdown stored the mixer off) leaves the control off and its note on
    disk. The next run puts back the on that run found, even from inside the
    block, where without the note it would keep off."""
    state = tmp_path / "state" / "record-capture.json"
    amixer = FakeAmixer()
    plan = record.parse_plan(capture_doc(("off",)))
    died = record.Capture(plan, record.Amixer("Device", run=amixer), note=lambda s: None, state_path=state)
    assert died.apply(plan.files[0]) == []
    assert amixer.state[AGC] == "off" and json.loads(state.read_text(encoding="utf-8"))["found"] == {AGC: "on"}
    res, launched, notes = run_captured(plan, make_bank(tmp_path / "bank"), amixer, state)
    assert launched == [("t-01", "off")] and not res.problems
    assert notes[0].startswith("an earlier sitting changed the capture controls and never put them back")
    assert amixer.state[AGC] == "on" and not state.exists()


def test_a_restore_the_card_refuses_keeps_the_note_and_the_next_sitting_puts_it_back(tmp_path):
    """The card takes the write to off and refuses the write back to on
    (review G1-tests-1). The problem names the control and the line that
    sets it, the note stays, and the next sitting, inside the same block,
    puts back the on the first one found."""
    state = tmp_path / "state" / "record-capture.json"
    amixer = FakeAmixer(ignore={2})
    plan = record.parse_plan(capture_doc(("off",)))
    res, launched, notes = run_captured(plan, make_bank(tmp_path / "bank-1"), amixer, state)
    assert launched == [("t-01", "off")] and amixer.state[AGC] == "off"
    problem = f"{AGC} reads off after it was put back on: set it with amixer -q -c Device sset '{AGC}' on"
    assert res.refused == [problem] and notes[-1] == f"problem: {problem}"
    assert json.loads(state.read_text(encoding="utf-8"))["found"] == {AGC: "on"}
    res, launched, notes = run_captured(plan, make_bank(tmp_path / "bank-2"), amixer, state)
    assert launched == [("t-01", "off")] and not res.problems
    assert notes[0].startswith("an earlier sitting changed the capture controls and never put them back")
    assert amixer.state[AGC] == "on" and not state.exists()


def test_a_note_another_card_left_is_never_taken_for_this_one(tmp_path):
    """The note names its card; on Device, a note from Other says nothing,
    so the off found is taken as chosen and goes back as off."""
    state = tmp_path / "state" / "record-capture.json"
    state.parent.mkdir(parents=True)
    state.write_text(json.dumps({"format": "emet-record-capture/1", "card": "Other", "found": {AGC: "on"},
                                 "by": "tools/bank/record.py", "plan": "t"}), encoding="utf-8")
    amixer = FakeAmixer(state="off")
    plan = record.parse_plan(capture_doc(("off",)))
    res, launched, notes = run_captured(plan, make_bank(tmp_path / "bank"), amixer, state)
    assert launched == [("t-01", "off")] and not res.problems
    assert notes[0].startswith(f"{AGC} is off at the start, where the plan's files take on outside any block")
    assert amixer.state[AGC] == "off" and amixer.sets() == []


def test_a_found_off_start_is_set_on_for_its_files_and_off_goes_back(tmp_path):
    """No note says a sitting left it off, so off was somebody's choice:
    each file is set as the plan says, and off goes back at the end."""
    amixer = FakeAmixer(state="off")
    plan = record.parse_plan(capture_doc(("on", "off")))
    res, launched, notes = run_captured(plan, make_bank(tmp_path / "bank"), amixer, tmp_path / "state.json")
    assert launched == [("t-01", "on"), ("t-02", "off")] and not res.problems
    assert notes[0].startswith(f"{AGC} is off at the start, where the plan's files take on outside any block")
    assert notes[-1] == f"{AGC}: off at the start, off now, read back" and amixer.state[AGC] == "off"


def test_from_inside_the_block_sets_the_control_off_again(tmp_path):
    amixer = FakeAmixer()
    plan = record.parse_plan(capture_doc(("on", "off", "off", "on")))
    _res, launched, _ = run_captured(plan, make_bank(tmp_path / "bank"), amixer, tmp_path / "s.json", start_from="t-03")
    assert launched == [("t-03", "off"), ("t-04", "on")] and amixer.state[AGC] == "on"


def test_a_retake_file_keeps_its_files_gain_and_metres(tmp_path):
    amixer = FakeAmixer()
    plan = record.parse_plan(capture_doc(("off",)))
    bank = make_bank(tmp_path / "bank")
    keys = record.ScriptedKeys({("t-01", 0): "r", ("t-01", 1): "r"}, lines=["1.5"])
    _res, launched, _ = run_captured(plan, bank, amixer, tmp_path / "s.json", keys=keys)
    assert launched == [("t-01", "off"), ("t-01-retake1", "off")]
    assert manifest(bank, "t-01-retake1")["distance_m"] == manifest(bank, "t-01")["distance_m"] == 1.5


def test_a_dry_run_from_inside_the_block_runs_no_amixer(tmp_path, monkeypatch, capsys):
    def refuse(*a, **k):
        raise AssertionError(f"the dry run ran {a}")
    monkeypatch.setattr(record.subprocess, "run", refuse)
    monkeypatch.setattr(record, "Amixer", refuse)
    first = "v1s2-17-a-3m-numbers-short-2-gain-off"
    assert record.main([str(SITTINGS[1]), "--dry-run", "--bank", str(tmp_path / "dry"), "--from", first,
                        "--only", first]) == 0
    out = capsys.readouterr().out
    assert "dry run: amixer is not run; each capture control starts as the plan has it" in out
    assert f"{first}: {AGC} set off, read back off (it was on) (a dry run: amixer is not run)" in out
    assert f"{AGC}: on at the start, on now, read back (a dry run: amixer is not run)" in out


def test_a_control_that_cannot_be_read_refuses_the_sitting_before_the_lock(fake_home, tmp_path, monkeypatch, capsys):
    bank = make_bank(tmp_path / "bank")
    seen: list[str] = []
    sitting_ready(monkeypatch, bank, seen)
    amixer = FakeAmixer(unreadable=True)
    real = record.Amixer
    monkeypatch.setattr(record, "Amixer", lambda card: real(card, run=amixer))
    plan_file = tmp_path / "cap.json"
    plan_file.write_text(json.dumps(capture_doc()), encoding="utf-8")
    assert record.main([str(plan_file), "--bank", str(bank)]) == 2
    assert seen == [] and not record.lock_path().exists() and amixer.sets() == []
    assert f"{AGC} on card Device does not read as on or off (amixer -c Device sget '{AGC}')" in capsys.readouterr().err


def test_a_real_run_reads_the_found_state_first_and_keeps_it_in_home(fake_home, tmp_path, monkeypatch):
    bank = make_bank(tmp_path / "bank")
    sitting_ready(monkeypatch, bank, [])
    amixer = FakeAmixer()
    real = record.Amixer
    monkeypatch.setattr(record, "Amixer", lambda card: real(card, run=amixer))
    plan_file = tmp_path / "cap.json"
    plan_file.write_text(json.dumps(capture_doc()), encoding="utf-8")
    assert record.main([str(plan_file), "--bank", str(bank)]) == 0
    cap = SITTING_KW[-1]["capture"]
    assert cap.mixer.card == "Device" and cap.found == {AGC: "on"} and amixer.calls == [GET]
    assert cap.state_path == fake_home / ".local" / "state" / "emet" / "record-capture.json"


def test_sighup_and_sigterm_stop_the_prompting_once(monkeypatch):
    """A shutdown sends SIGTERM, whose default would end the prompter
    before the state goes back; a second signal while it goes back is
    passed over."""
    handlers = {}
    monkeypatch.setattr(record.signal, "signal", lambda sig, h: handlers.__setitem__(sig, h))
    record.install_stop_signals()
    present = [getattr(record.signal, n) for n in ("SIGHUP", "SIGTERM") if hasattr(record.signal, n)]
    assert record.signal.SIGTERM in present and sorted(handlers) == sorted(present)
    with pytest.raises(record.Stopped):
        handlers[record.signal.SIGTERM]()
    assert all(h() is None for h in handlers.values())


# ------------------------------------------------------------------ the metres at each place

@pytest.mark.parametrize("typed, metres", [("", None), ("  ", None), ("1.2", 1.2), ("3,05 m", 3.05), ("2M", 2.0),
                                           ("0.456", 0.46), ("20", 20.0)])
def test_the_metres_read_as_typed(typed, metres):
    assert record.parse_metres(typed) == metres


@pytest.mark.parametrize("typed", ["0", "-1", "20.5", "three", "nan", "inf", "1.2.3", "0.001", "0.004"])
def test_metres_no_tape_reads_are_refused(typed):
    """0.004 rounds to 0.0 at the centimetre, which a manifest would keep (review G1-code-5)."""
    with pytest.raises(ValueError):
        record.parse_metres(typed)


def test_the_metres_are_asked_at_each_new_place_and_written_into_its_manifests(tmp_path):
    """q skipped, then p, p, q, p: asked at the first p, at q (a word, then a
    number), and at p once more, where Enter alone leaves it null. The
    skipped file is never stood at, so it asks nothing."""
    doc = minimal_plan(["a"])
    doc["positions"]["q"] = {"room": "room-a", "distance": "about 3 m"}
    doc["files"] = [{"id": f"t-0{i}", "at": at, "takes": ["a"]} for i, at in enumerate(("q", "p", "p", "q", "p"), 1)]
    keys = record.ScriptedKeys({}, answers=["skip"], lines=["1.2", "three", "3.05", ""])
    bank = make_bank(tmp_path)
    screen = ListScreen()
    run(record.parse_plan(doc), bank, keys=keys, screen=screen)
    assert not (bank / "manifests" / "t-01.json").exists()
    assert [manifest(bank, f"t-0{i}")["distance_m"] for i in range(2, 6)] == [1.2, 1.2, 3.05, None]
    assert len(keys.asked) == 4 and all("type the tape's metres from the robot to your mouth" in a for a in keys.asked)
    assert "'three' is not a number of metres; type it again" in screen.notes
    assert "p: no metres given; distance_m stays null" in screen.notes
    assert check.check(bank, [], False)[1:] == (4, 0)


def test_a_place_the_plan_measured_is_never_asked(tmp_path):
    doc = minimal_plan(["a"])
    doc["positions"]["p"]["distance_m"] = 2.5
    keys = record.ScriptedKeys({}, lines=["9"])
    bank = make_bank(tmp_path)
    run(record.parse_plan(doc), bank, keys=keys)
    assert keys.asked == [] and manifest(bank, "t-01")["distance_m"] == 2.5


# ------------------------------------------------------------------ --say-ahead: the line first, then the NOW

def said_ahead(s=4):
    return record.say_ahead(record.load_plan(TRIAL), s)


def record_cue(line):
    """A cue line's key=value fields, unquoted."""
    import urllib.parse
    return {k: urllib.parse.unquote(v) for k, eq, v in (w.partition("=") for w in line.split()[1:]) if eq}


def test_say_ahead_gives_each_slot_s_more_before_its_now_and_the_file_follows(tmp_path):
    """Each slot starts S before its NOW and lasts every_s + S; the count-in
    sits inside the window, never in the take before; arecord's -d and every
    slot follow."""
    bank = make_bank(tmp_path)
    inner = ListScreen()
    res = run(said_ahead(4), bank, screen=record.CueScreen(inner, tmp_path / "cues.txt", wall=lambda: 0.0, spoken=True))
    assert not res.problems
    s = 16000
    (proc,) = FakeProc.launched
    assert proc.cmd[proc.cmd.index("-d") + 1] == str(5 + 12 * 4 + 1)
    doc = manifest(bank, "trial-30s-01-a-near")
    assert [(t["slot"]["start"], t["slot"]["end"]) for t in doc["takes"]] == [
        ((5 + 12 * k) * s, (5 + 12 * (k + 1)) * s) for k in range(3)]
    assert [pos for _f, _k, _e, part, pos in inner.shows if part == 1] == [(9 + 12 * k) * s for k in range(4)]
    assert inner.counts == [("trial-30s-01-a-near", k, n, (9 + 12 * k - n) * s) for k in range(3) for n in (3, 2, 1)]
    assert all((5 + 12 * k) * s <= pos < (9 + 12 * k) * s for _f, k, _n, pos in inner.counts)
    assert doc["prompt_every_s"] == 12 and doc["frames"] == 54 * s
    assert doc["made_with"] == "tools/bank/record.py, plan trial-30s; each prompt said 4 s ahead of its NOW"


def test_a_file_said_ahead_reads_in_check_label_and_replay(tmp_path):
    """check.py passes it, the bank's reader, which replay.py uses, reads it
    and its plan, and label.py labels each take of it."""
    import manifest as bank_files
    bank = make_bank(tmp_path)
    run(said_ahead(4), bank, keys=record.ScriptedKeys({("trial-30s-01-a-near", 1): "r"}))
    lines, good, bad = check.check(bank, [], False)
    assert (good, bad) == (1, 0), lines
    doc = bank_files.read(bank / "manifests" / "trial-30s-01-a-near.json", "manifest")
    assert bank_files.plan_of(doc) == "trial-30s" and len(doc["takes"]) == 4
    x = label.load_samples(bank / "audio" / "trial-30s-01-a-near.wav")
    out = label.label_recording(doc, x, transcribe=None, whisper_by=None, lexicon={"emet": ("EH M EH T",)},
                                aligner=lambda *a: {"unknown": [], "seg": None, "words": [], "phones": [],
                                                    "failed": "a stand-in"})
    assert sorted(out["takes"]) == [t["id"] for t in doc["takes"]]


class KeyInWindow(record.ScriptedKeys):
    """r pressed once, while the line of slot `window` is spoken."""

    def __init__(self, listened, window):
        super().__init__({})
        self.listened, self.window, self.pressed = listened, window, False
        self.polls, self.shown = [], []

    def poll(self, file_id, slot):
        self.polls.append((len(self.listened), len(self.shown), slot))
        if not self.pressed and self.listened and self.listened[-1] == self.window and slot == self.window - 1:
            self.pressed = True
            return "r"
        return None

    def in_windows(self):
        """The slots polled while a window was open, after slot k's listen and before its NOW."""
        return {(listened - 1, slot) for listened, shown, slot in self.polls if listened > shown}


class ListenScreen(ListScreen):
    def __init__(self):
        super().__init__()
        self.listened = []

    def listen(self, f, slot, entry, pos, now_at, upcoming=None):
        self.listened.append(slot)
        self.events.append((pos, f"listen {slot}"))


def test_a_key_in_the_window_marks_the_take_just_said_and_its_retake_cue_carries_its_text(tmp_path):
    """While slot 3's line is spoken, r marks take 2, the one said last; its
    retake goes to the end, and that slot's cue carries take 2's own text."""
    bank = make_bank(tmp_path)
    cues = tmp_path / "cues.txt"
    inner = ListenScreen()
    keys = KeyInWindow(inner.listened, 2)
    inner.on_show = lambda f, slot, entry, part, pos: keys.shown.append(slot) if part == 1 else None
    run(said_ahead(4), bank, screen=record.CueScreen(inner, cues, wall=lambda: 0.0, spoken=True), keys=keys)
    assert keys.in_windows() == {(0, -1), (1, 0), (2, 1), (3, 2)}  # through each window, the take before
    takes = manifest(bank, "trial-30s-01-a-near")["takes"]
    assert [t["exclude"] is not None for t in takes] == [False, True, False, False]
    assert takes[3]["retake_of"] == takes[1]["id"]
    say = [record_cue(ln) for ln in cues.read_text(encoding="utf-8").splitlines() if ln.startswith("say ")]
    assert [c["text"] for c in say] == ["hey emet, what time is it", "hey emet ... how far away is the moon",
                                        "hey emma, are you still there", "hey emet ... how far away is the moon"]
    assert [(c["kind"], c["again"]) for c in say] == [("one_breath", "0"), ("wake_pause", "0"), ("decoy", "0"),
                                                      ("wake_pause", "1")]
    assert inner.listened == [0, 1, 2, 3]


def test_the_spoken_cues_name_the_file_the_place_and_each_take_with_its_delivery(tmp_path):
    cues = tmp_path / "logs" / "cues.txt"
    assert record.main([str(SITTINGS[1]), "--dry-run", "--bank", str(tmp_path / "dry"), "--cues", str(cues),
                        "--say-ahead", "4", "--only", "v1s2-01-a-near-room-tone,v1s2-31-a-near-intonation"]) == 0
    lines = cues.read_text(encoding="utf-8").splitlines()
    verbs = [ln.split()[0] for ln in lines]
    assert verbs[:3] == ["file", "place", "say"] and verbs.count("file") == 2 and verbs.count("place") == 1
    first = record_cue(lines[0])
    assert (first["kind"], first["take"], first["for"]) == ("room_tone", "room_tone", "60")
    assert record_cue(lines[1])["where"] == "room-a, near, facing the robot" and record_cue(lines[1])["ask"] == "1"
    say = [record_cue(ln) for ln in lines if ln.startswith("say ")]
    rising = [c for c in say if c["delivery"] == "rising"]
    assert len(rising) == 4 and all(c["kind"] == "one_breath" and c["text"].startswith("hey emet, ") for c in rising)
    assert all("[" not in c["text"] for c in say)
    for c in say:
        assert abs(float(c["until"]) - float(c["due"]) - 4) < 0.5  # the dry run's wall clock runs on as it writes


def test_a_file_at_a_new_place_says_so_in_its_own_cue_before_enter(tmp_path):
    """Ledger L141: the `file` cue, written before Enter, carries moved=1 at
    a new place, so the laptop says where before the speaker presses Enter."""
    cues = tmp_path / "cues.txt"
    assert record.main([str(SITTINGS[0]), "--dry-run", "--bank", str(tmp_path / "dry"), "--cues", str(cues),
                        "--say-ahead", "4", "--only",
                        "v1s1-15-a-near-talk-type,v1s1-16-a-3m-room-tone,v1s1-17-a-3m-wake-1"]) == 0
    lines = cues.read_text(encoding="utf-8").splitlines()
    files = [(ln.split()[1], record_cue(ln)["moved"]) for ln in lines if ln.startswith("file ")]
    assert files == [("v1s1-15-a-near-talk-type", "1"), ("v1s1-16-a-3m-room-tone", "1"),
                     ("v1s1-17-a-3m-wake-1", "0")]
    verbs = [ln.split()[0] for ln in lines if ln.split()[0] in ("file", "place")]
    assert verbs == ["file", "place", "file", "place", "file"]  # each new place's line comes first in its file's


def test_a_room_tone_take_shows_its_instruction_and_no_words_to_say():
    """Ledger L140: "nobody speaks" in the words' place was read aloud into
    v1s1-01-a-near-room-tone-2. The screen shows an instruction alone."""
    plan = record.load_plan(SITTINGS[0])
    f = next(f for f in plan.files if f.kind == "room_tone")
    out = io.StringIO()
    screen = record.Screen(out=out, width=100, height=30)
    e = record.Entry(f.takes[0])
    screen.listen(f, 0, e, 0, 64000)
    screen.show(f, 0, e, 1, 64000)
    assert record.next_line(e) == "next: (STAY SILENT and keep still. Nothing to say)"
    for sc in out.getvalue().split(record.Screen.CLEAR)[1:]:
        assert "nobody speaks" not in sc and "STAY SILENT" in sc
    assert record.screen_words(f.takes[0], 1) is None


def test_without_say_ahead_the_cue_file_holds_only_counts_and_nows(tmp_path):
    cues = tmp_path / "cues.txt"
    assert record.main([str(SITTINGS[1]), "--dry-run", "--bank", str(tmp_path / "dry"), "--cues", str(cues),
                        "--only", "v1s2-31-a-near-intonation"]) == 0
    assert {ln.split()[0] for ln in cues.read_text(encoding="utf-8").splitlines()} == {"count", "now"}


@pytest.mark.parametrize("s, says", [(0, "above 0"), (11, "up to 10"), (float("nan"), "above 0"),
                                     (0.3, "not a whole number of seconds")])
def test_a_say_ahead_that_cannot_be_recorded_is_refused(s, says):
    with pytest.raises(record.PlanError, match=says):
        said_ahead(s)


def test_say_ahead_keeps_a_pause_takes_hold_after_its_now(tmp_path):
    bank = make_bank(tmp_path)
    screen = ListScreen()
    run(record.say_ahead(record.parse_plan(minimal_plan(["z"])), 3), bank, screen=screen)
    parts = [(part, pos) for _f, slot, entry, part, pos in screen.shows if slot == 0]
    assert parts == [(1, 128000), (2, 128000 + 24000), (3, 128000 + 48000)]
    assert manifest(bank, "t-01")["takes"][0]["slot"]["start"] == 80000


def test_both_sittings_check_and_dry_run_with_say_ahead(tmp_path, capsys):
    for p in SITTINGS:
        assert record.main([str(p), "--check", "--say-ahead", "4"]) == 0
    assert record.main([str(SITTINGS[0]), "--dry-run", "--bank", str(tmp_path / "d"), "--say-ahead", "4",
                        "--only", "v1s1-04-a-near-one-breath-1"]) == 0
    assert "01.s  said ahead, 4 s to its NOW" in capsys.readouterr().out
    plan = record.say_ahead(record.load_plan(SITTINGS[0]), 4)
    assert plan.seconds == record.load_plan(SITTINGS[0]).seconds + 4 * sum(f.slots for f in plan.files)


# ------------------------------------------------------------------ r and p: the take said last (2026-12-09)

class Presses(record.ScriptedKeys):
    """Keys pressed in turn, each at the first poll whose slot is the one it names."""

    def __init__(self, presses):
        super().__init__({})
        self.queue = list(presses)

    def poll(self, file_id, slot):
        if self.queue and self.queue[0][0] == slot:
            return self.queue.pop(0)[1]
        return None


class EventKeys(record.ScriptedKeys):
    """Keys pressed in turn while the screen's last event is the one named."""

    def __init__(self, screen, presses):
        super().__init__({})
        self.screen, self.presses = screen, {ev: list(keys) for ev, keys in presses.items()}
        self.slots: list[tuple[str, int]] = []

    def poll(self, file_id, slot):
        last = self.screen.events[-1][1] if self.screen.events else ""
        keys = self.presses.get(last)
        if keys:
            self.slots.append((last, slot))
            return keys.pop(0)
        return None


def mark_cues(path):
    return [record_cue(ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln.startswith("mark ")]


def test_each_press_is_cued_with_what_it_found(tmp_path):
    """Before any NOW r finds nothing; then r marks take 1, a second r finds
    it marked, p finds no take before it; r after the second NOW marks take
    2, and with the one kept slot taken, says it goes to a file after."""
    bank = make_bank(tmp_path)
    cues = tmp_path / "cues.txt"
    inner = ListScreen()
    keys = Presses([(-1, "r"), (0, "r"), (0, "r"), (0, "p"), (1, "r")])
    res = run(record.load_plan(TRIAL), bank, keys=keys, screen=record.CueScreen(inner, cues, wall=lambda: 0.0))
    got = [(c["key"], c["take"], c["result"]) for c in mark_cues(cues)]
    fid = "trial-30s-01-a-near"
    assert got == [("r", "", "none"), ("r", f"{fid}/01", "marked"), ("r", f"{fid}/01", "already"),
                   ("p", "", "none"), ("r", f"{fid}/02", "full")]
    assert [n for n in inner.notes if "mark" in n][:5] == [
        "nothing to mark (r) yet in this file", f"marked {fid}/01 (r): it is asked again at the end of this file",
        f"{fid}/01 is marked already (r)", "nothing to mark (p) before the take said last",
        f"marked {fid}/02 (r): no slot is left in this file, so it is asked in a file of its own after it"]
    assert [r.id for r in res.files] == [fid, f"{fid}-retake1"]
    assert [t["retake_of"] for t in manifest(bank, fid)["takes"]] == [None, None, None, f"{fid}/01"]
    assert all(set(record.MARK_RESULTS) >= {c["result"]} for c in mark_cues(cues))


def test_r_reaches_the_take_said_last_until_the_next_now_and_p_the_one_before(tmp_path):
    """Said ahead: while take 4's line plays, r marks take 3 and p take 2;
    once take 4's NOW has come, r marks take 4."""
    bank = make_bank(tmp_path)
    cues = tmp_path / "cues.txt"
    inner = ListenScreen()
    keys = EventKeys(inner, {"listen 3": ["r", "p"], "show 3.1": ["r"]})
    plan = record.say_ahead(record.parse_plan(minimal_plan(["a", "a", "a", "a"])), 4)
    run(plan, bank, keys=keys, screen=record.CueScreen(inner, cues, wall=lambda: 0.0, spoken=True))
    assert keys.slots == [("listen 3", 2), ("listen 3", 2), ("show 3.1", 3)]
    assert [(c["key"], c["take"], c["result"]) for c in mark_cues(cues)] == [
        ("r", "t-01/03", "marked"), ("p", "t-01/02", "full"), ("r", "t-01/04", "full")]
    takes = manifest(bank, "t-01")["takes"]
    assert [t["id"] for t in takes if t["exclude"]] == ["t-01/02", "t-01/03", "t-01/04"]
    assert takes[4]["retake_of"] == "t-01/03"
    for c in mark_cues(cues):  # each confirmation is due before the NOW after the press
        assert 0 < float(c["until"]) - float(c["due"]) <= 4 + 6


def test_a_take_marked_while_a_kept_slot_goes_unused_is_asked_in_the_next(tmp_path):
    """A slot kept for a retake that had none asks for nothing. Marks made
    after it started go to the slots after it, in turn: the retake of take
    2 (r) in slot 4 and of take 1 (p) in slot 5, and none is lost."""
    bank = make_bank(tmp_path)
    plan = record.parse_plan(minimal_plan(["a", "a"], retake_slots=3))
    res = run(plan, bank, keys=Presses([(2, "r"), (2, "p")]))
    takes = manifest(bank, "t-01")["takes"]
    assert [(t["id"], t["retake_of"], t["slot"]["start"]) for t in takes] == [
        ("t-01/01", None, 5 * 16000), ("t-01/02", None, 11 * 16000),
        ("t-01/03", "t-01/02", 23 * 16000), ("t-01/04", "t-01/01", 29 * 16000)]
    assert [r.id for r in res.files] == ["t-01"] and res.files[0].unprompted == 0 and not res.left
    assert check.check(bank, [], False)[2] == 0


def test_the_screen_says_what_r_and_p_mark():
    assert "r: redo the take you said last" in record.KEYS_LINE and "p: the one before it" in record.KEYS_LINE
