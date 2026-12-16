"""Tests for tools/bank/sit.py, the laptop's side of a bank sitting.

Nothing here plays a sound or reaches the Pi: ssh is a stand-in that
records its commands, the cue connection blocks until it is stopped as
`tail -F` does, and every player is a list that records the tones. An
autouse fixture makes the real player fail any test that reaches it, and
the one test of the real player's call puts a stand-in winsound module in
its place.
"""

from __future__ import annotations

import io
import queue
import struct
import subprocess
import sys
import time
import types
import wave
from pathlib import Path

import pytest

BANK_TOOLS = Path(__file__).resolve().parents[1] / "bank"
sys.path.insert(0, str(BANK_TOOLS))

import sit  # noqa: E402  a bank tool, imported by its bare name from tools/bank/


@pytest.fixture(autouse=True)
def _no_sound(monkeypatch):
    def refuse():
        raise AssertionError("a test reached the real player")
    monkeypatch.setattr(sit, "winsound_player", refuse)


def frames(wav: bytes) -> tuple[int, list[int]]:
    with wave.open(io.BytesIO(wav), "rb") as w:
        assert (w.getnchannels(), w.getsampwidth()) == (1, 2)
        rate = w.getframerate()
        raw = w.readframes(w.getnframes())
    return rate, list(struct.unpack(f"<{len(raw) // 2}h", raw))


def crossings(x: list[int]) -> int:
    return sum(1 for a, b in zip(x, x[1:]) if (a < 0) != (b < 0))


# ------------------------------------------------------------------ the tones

def test_the_tones_are_quiet_short_and_faded_over_5_ms():
    rate, tick = frames(sit.SOUNDS["count"])
    _, now = frames(sit.SOUNDS["now"])
    assert rate == sit.TONE_RATE == sit.PLAY_RATE
    assert len(tick) == rate * 40 // 1000 and len(now) == rate * 300 // 1000  # NOW about 300 ms
    assert max(map(abs, tick)) <= 0.06 * 32767 + 1 and max(map(abs, now)) <= 0.12 * 32767 + 1
    assert max(map(abs, tick)) > 0.05 * 32767  # quiet, and still there
    fade = rate * 5 // 1000
    for x in (tick, now):  # each end rises and falls over the whole 5 ms
        peak = max(map(abs, x))
        assert max(map(abs, x[:fade // 2])) < 0.5 * peak and max(map(abs, x[-(fade // 2):])) < 0.5 * peak
        assert max(map(abs, x[fade // 2:fade])) >= 0.5 * peak  # and is up to half by 5 ms, not later
    half = len(now) // 2
    assert crossings(now[half:]) > crossings(now[:half]) > 0  # two notes, the second higher
    assert crossings(now) / len(now) > crossings(tick) / len(tick)  # NOW is higher than a tick on the whole


def test_the_warning_is_two_low_tones_with_a_gap():
    rate, x = frames(sit.SOUNDS["warning"])
    one = rate * 120 // 1000
    gap = rate * 80 // 1000
    assert len(x) == 2 * one + gap
    assert max(map(abs, x[one:one + gap])) == 0 and max(map(abs, x[:one])) > 0 and max(map(abs, x[one + gap:])) > 0
    _, tick = frames(sit.SOUNDS["count"])
    assert crossings(x[:one]) / one < crossings(tick) / len(tick)


def test_the_real_player_plays_from_memory_and_waits(monkeypatch):
    """SND_MEMORY with SND_ASYNC raises RuntimeError (the winsound docs), and
    without SND_MEMORY the bytes are refused: the call must be exactly this."""
    monkeypatch.undo()  # the real winsound_player; the module below stands in for winsound
    calls = []
    fake = types.SimpleNamespace(SND_MEMORY=4, SND_ASYNC=1, SND_FILENAME=0x20000,
                                 PlaySound=lambda sound, flags: calls.append((sound, flags)))
    monkeypatch.setitem(sys.modules, "winsound", fake)
    sit.winsound_player()(sit.SOUNDS["now"])
    assert calls == [(sit.SOUNDS["now"], 4)]


def test_the_player_says_what_to_use_without_winsound(monkeypatch):
    monkeypatch.undo()
    monkeypatch.setitem(sys.modules, "winsound", None)
    with pytest.raises(SystemExit, match="only Windows has"):
        sit.winsound_player()


def test_the_test_tone_plays_the_four_once_and_says_to_wear_earbuds():
    played, out = [], io.StringIO()
    sit.test_tone(played.append, out=out)
    (wav,) = played  # one wav, as a take is played
    assert_lead(wav)
    rate, x = frames(wav)
    starts = [round(a, 2) for a, _b in bursts(x, rate)]
    lead = sit.LEAD_S
    assert starts == [round(lead + k, 2) for k in (0.0, 1.0, 2.0, 3.0)]
    assert "earbuds or headphones" in out.getvalue() and "in the recording" in out.getvalue()


# ------------------------------------------------------------------ the cues

class Tail:
    """A stand-in for `ssh ... tail -n0 -F`: its lines block until there is
    one, and it ends only when stopped, or early when told to."""

    def __init__(self, args, lines=(), end_early=False, code=255, **kwargs):
        self.args, self.kwargs = list(args), kwargs
        self.q: queue.Queue = queue.Queue()
        for ln in lines:
            self.q.put(ln)
        if end_early:
            self.q.put(None)
        self.code = code if end_early else None
        self.calls: list[str] = []
        self.stdout = self._lines()

    def _lines(self):
        while True:
            item = self.q.get(timeout=10)
            if item is None:
                return
            yield item

    def poll(self):
        return self.code

    def terminate(self):
        self.calls.append("terminate")
        self.q.put(None)

    def kill(self):
        self.calls.append("kill")


class Prompter:
    """A stand-in for the prompter's `ssh -t`: it runs until `done()` holds,
    then exits with `code`. A wait past `limit` fails the test."""

    def __init__(self, args, done, code=0, limit=500, interrupts=0, **kwargs):
        self.args, self.kwargs = list(args), kwargs
        self.done, self.code, self.limit, self.interrupts = done, code, limit, interrupts
        self.waits = 0
        self.calls: list[str] = []

    def wait(self, timeout=None):
        self.waits += 1
        if self.interrupts:
            self.interrupts -= 1
            raise KeyboardInterrupt
        if self.waits > self.limit:
            raise AssertionError("the prompter never ended")
        if self.done():
            return self.code
        time.sleep(0.01)
        raise subprocess.TimeoutExpired("ssh", timeout)

    def terminate(self):
        self.calls.append("terminate")

    def kill(self):
        self.calls.append("kill")


#: The body runner's record of a tree, as run.py's sync writes it.
SOURCE = {"head": "e377001" + "0" * 33, "kind": "nightly", "ref": "master",
          "subject": "0.5.7: Say plainly what failed, what it spent, and how long you waited",
          "upstream": "https://github.com/example/emet.git"}


class Ssh:
    """The tree's source.json, the mkdir, a tail for each connection asked
    for, and the prompter."""

    def __init__(self, tails, done, made=0, code=0, interrupts=0, source=SOURCE):
        self.tails = list(tails)   # (lines, end_early) for each connection, in order
        self.done, self.made, self.code, self.interrupts = done, made, code, interrupts
        self.source = source       # None: the tree has no source.json
        self.runs: list[tuple[list[str], dict]] = []
        self.tail_procs: list[Tail] = []
        self.prompter: Prompter | None = None

    def run(self, args, **kwargs):
        self.runs.append((list(args), kwargs))
        if args[-1].startswith("cat "):
            if self.made or self.source is None:
                return types.SimpleNamespace(returncode=self.made or 1, stdout="")
            return types.SimpleNamespace(returncode=0, stdout=sit.json.dumps(self.source) + "\n")
        return types.SimpleNamespace(returncode=self.made)

    def popen(self, args, **kwargs):
        if "tail -n0 -F" in args[-1]:
            lines, early = self.tails.pop(0) if self.tails else ((), True)
            t = Tail(args, lines, end_early=early, **kwargs)
            self.tail_procs.append(t)
            return t
        self.prompter = Prompter(args, self.done, code=self.code, interrupts=self.interrupts, **kwargs)
        return self.prompter


def stamp():
    import datetime
    return datetime.datetime(2026, 11, 25, 9, 30, 0)


def cue_lines(due=100.0):
    return [f"count 3 v1s1-03 1 32000 due={due:.3f}\n", f"count 2 v1s1-03 1 48000 due={due + 1:.3f}\n",
            f"count 1 v1s1-03 1 64000 due={due + 2:.3f}\n", f"now v1s1-03 1 80000 due={due + 3:.3f}\n"]


def sitting(ssh, played, **kw):
    out, err = io.StringIO(), io.StringIO()
    code = sit.sit("tools/bank/plans/v1-sitting-1.json", kw.pop("extra", ["--again", "v1s1-02-a-near-wake-1"]),
                   popen=ssh.popen, run=ssh.run, play=played.append, now=stamp, out=out, err=err, **kw)
    return code, out.getvalue(), err.getvalue()


def test_a_sitting_runs_the_prompter_with_the_terminal_and_sounds_its_cues_while_it_runs():
    played: list[bytes] = []
    clock = Clock(1000.0)
    ssh = Ssh(tails=[(cue_lines(), False)], done=lambda: len(played) == 1, code=7)
    began = time.monotonic()
    code, out, err = sitting(ssh, played, wall=clock, sleep=clock.sleep)
    assert code == 7 and time.monotonic() - began < 3  # the cue connection is stopped, then waited for
    cues = "~/voicebank/logs/cues-20261125-093000.txt"
    assert ssh.runs == [(["ssh", "-o", "BatchMode=yes", "emet-pi", 'cat "$HOME"/emet-ci/source.json'],
                         {"stdin": subprocess.DEVNULL, "capture_output": True, "text": True, "timeout": 30}),
                        (["ssh", "-o", "BatchMode=yes", "emet-pi",
                          "mkdir -p \"$HOME\"/voicebank/logs && : >> \"$HOME\"/voicebank/logs/cues-20261125-093000.txt"],
                         {"stdin": subprocess.DEVNULL, "timeout": 60})]
    (tail,) = ssh.tail_procs
    assert tail.args == ["ssh", "-o", "BatchMode=yes", "-o", "ServerAliveInterval=5", "emet-pi",
                         'tail -n0 -F "$HOME"/voicebank/logs/cues-20261125-093000.txt']
    assert tail.kwargs == {"stdin": subprocess.DEVNULL, "stdout": subprocess.PIPE, "text": True, "bufsize": 1}
    assert ssh.prompter.args == ["ssh", "-t", "emet-pi", sit.prompter_command(
        "tools/bank/plans/v1-sitting-1.json", "~/voicebank", cues, ["--again", "v1s1-02-a-near-wake-1"], "~/emet-ci/emet")]
    assert ssh.prompter.kwargs == {}  # the terminal is passed straight through
    assert tail.calls == ["terminate"] and ssh.prompter.calls == []
    # Without --say the first count makes the take's wav: 2, 1 and NOW at their times; the 3 is inside the lead.
    (wav,) = played
    rate, x = frames(wav)
    assert [round(a, 2) for a, _b in bursts(x, rate)] == [0.85, 1.85, 2.85]
    assert out.splitlines()[1] == sit.EARBUDS and "3 cue(s) sounded in 1 sound(s), 0 dropped as late" in out
    assert err == ""


def test_the_trees_commit_is_printed_before_anything_else():
    """A sitting run after the nightly swapped master in says so in its
    first line (0.5.8 stream A7); the sitting's own tree is named with
    --tree, and its record is the source.json beside it."""
    ssh = Ssh(tails=[((), False)], done=lambda: True)
    _code, out, _err = sitting(ssh, [], extra=[], tree="~/emet-ci/sitting/emet")
    assert out.splitlines()[0] == (f"sit: the tree on emet-pi, ~/emet-ci/sitting/emet, is {SOURCE['head']} "
                                   f"(nightly, master): {SOURCE['subject']}")
    assert ssh.runs[0][0][-1] == 'cat "$HOME"/emet-ci/sitting/source.json'
    assert ssh.prompter.args[-1].startswith('cd "$HOME"/emet-ci/sitting/emet && python3 tools/bank/record.py')


@pytest.mark.parametrize("source, says", [(None, "~/emet-ci/source.json not read (ssh exit 1)"),
                                          ({"kind": "nightly"}, "~/emet-ci/source.json names no head")])
def test_a_tree_with_no_record_says_its_commit_is_unknown_and_the_sitting_goes_on(source, says):
    ssh = Ssh(tails=[((), False)], done=lambda: True, source=source)
    code, out, _err = sitting(ssh, [], extra=[])
    assert out.splitlines()[0] == f"sit: the tree on emet-pi, ~/emet-ci/emet: its commit unknown, {says}"
    assert code == 0 and ssh.prompter is not None


def test_the_record_of_a_tree_lies_beside_it():
    assert [sit.source_of(t) for t in ("~/emet-ci/emet", "~/emet-ci/sitting/emet/", "/srv/emet", "emet")] == [
        "~/emet-ci/source.json", "~/emet-ci/sitting/source.json", "/srv/source.json", "./source.json"]


def test_a_cue_that_comes_late_is_dropped_never_played_in_a_burst():
    """The first take's cues arrive on time; the second take's all arrive
    2 s after they were due, against the 0.05 s of the quickest: each is
    dropped, so its ticks never sound as one burst."""
    rig = Rig(voices=None)
    for ln in cue_lines(due=100.0):
        rig.at(float(ln.split("due=")[1]) + 0.05, ln)
    second = [ln.replace("v1s1-03 1", "v1s1-03 2") for ln in cue_lines(due=110.0)]
    for ln in second:
        rig.at(115.0, ln)
    assert len(rig.calls) == 1 and rig.state.late == 4


def test_the_clocks_need_not_agree():
    """With the Pi's clock 40 s behind the laptop's, the NOW still sounds 3 s after the first count."""
    rig = Rig(voices=None)
    for ln in cue_lines(due=100.0):
        rig.at(float(ln.split("due=")[1]) + 40.05, ln)
    ((t, wav),) = rig.calls
    rate, x = frames(wav)
    assert abs(t + bursts(x, rate)[-1][0] - 143.05) < 0.01 and rig.state.late == 0


def test_a_failed_tone_is_said_at_once_and_the_cues_go_on():
    failures = []

    def flaky(wav):
        if not failures:
            failures.append(1)
            raise RuntimeError("Failed to play sound")

    rig = Rig(voices=None, play=flaky)
    rig.at(100.0, cue_lines(due=100.0)[0])
    rig.at(110.0, cue_lines(due=110.0)[0].replace("v1s1-03 1", "v1s1-03 2"))
    assert "a sound failed to play (RuntimeError: Failed to play sound); the cues go on" in rig.err.getvalue()
    assert rig.state.failed == 1 and rig.state.sounds == 1 and rig.state.played == 3


def test_a_cue_connection_that_ends_is_started_again_with_a_warning():
    """The first connection gives one cue and ends while the prompter runs:
    the warning sounds, it is said on the terminal, and a second connection
    on the same file brings the rest, which are already in the take's wav."""
    played: list[bytes] = []
    clock = Clock(0.0)
    first, rest = cue_lines()[:1], cue_lines()[1:]
    ssh = Ssh(tails=[(first, True), (rest, False)], done=lambda: len(played) == 2 and len(ssh.tail_procs) == 2)
    code, out, err = sitting(ssh, played, wall=clock, sleep=clock.sleep)
    assert code == 0 and len(ssh.tail_procs) == 2 and ssh.tail_procs[0].args == ssh.tail_procs[1].args
    assert played[1] == sit.lead_sound(sit.SOUNDS["warning"])
    assert "the cue connection ended (ssh exit 255); cues were lost, starting it again" in err
    assert "the cue connection started again 1 time(s)" in out


def test_a_cue_connection_that_keeps_ending_is_given_up_with_a_warning():
    played: list[bytes] = []
    clock = Clock(0.0)
    warning = sit.lead_sound(sit.SOUNDS["warning"])
    ssh = Ssh(tails=[], done=lambda: played.count(warning) == sit.RESTARTS + 1)
    code, out, err = sitting(ssh, played, wall=clock, sleep=clock.sleep)
    assert len(ssh.tail_procs) == sit.RESTARTS + 1
    assert err.count("starting it again") == sit.RESTARTS and "no more tones in this sitting" in err


def test_a_ctrl_c_on_the_laptop_never_ends_the_prompter():
    ssh = Ssh(tails=[((), False)], done=lambda: True, code=130, interrupts=2)
    code, _out, _err = sitting(ssh, [], extra=[])
    assert code == 130 and ssh.prompter.calls == [] and ssh.prompter.waits == 3


def test_no_prompter_starts_without_its_cue_file():
    ssh = Ssh(tails=[], done=lambda: True, made=255)
    code, _out, err = sitting(ssh, [], extra=[])
    assert code == 2 and ssh.prompter is None and ssh.tail_procs == [] and "could not make the cue file" in err


def test_a_dry_run_through_sit_is_refused():
    ssh = Ssh(tails=[], done=lambda: True)
    code, _out, err = sitting(ssh, [], extra=["--dry-run"])
    assert code == 2 and ssh.runs == [] and ssh.prompter is None and "--test-tone" in err


# ------------------------------------------------------------------ the command line

def test_the_prompter_command_keeps_home_and_quotes_the_rest():
    cmd = sit.prompter_command("tools/bank/plans/v1-sitting-1.json", "~/voicebank",
                               "~/voicebank/logs/cues-1.txt", ["--again", "v1s1-02-a-near-wake-1"], "~/emet-ci/emet")
    assert cmd == ('cd "$HOME"/emet-ci/emet && python3 tools/bank/record.py tools/bank/plans/v1-sitting-1.json '
                   "--bank '~/voicebank' --cues '~/voicebank/logs/cues-1.txt' --again v1s1-02-a-near-wake-1")
    assert sit.on_host("~/my bank/x") == "\"$HOME\"/'my bank/x'" and sit.on_host("/srv/b") == "/srv/b"


def test_main_plays_the_test_tone_and_passes_every_option_on(monkeypatch):
    played = []
    monkeypatch.setattr(sit, "winsound_player", lambda: played.append)
    monkeypatch.setattr(sit.time, "sleep", lambda s: None)
    assert sit.main(["--test-tone"]) == 0 and len(played) == 1
    seen = {}
    monkeypatch.setattr(sit, "sit", lambda plan, extra, **kw: seen.update(plan=plan, extra=extra, kw=kw) or 0)
    assert sit.main(["plans/x.json", "--again", "f-1", "--host", "pi2", "--tree", "~/t", "--bank", "~/rehearsal",
                     "--ssh", "/usr/bin/ssh", "--", "--plain"]) == 0
    assert seen == {"plan": "plans/x.json", "extra": ["--again", "f-1", "--plain"],
                    "kw": {"host": "pi2", "tree": "~/t", "bank": "~/rehearsal", "ssh": "/usr/bin/ssh"}}
    assert sit.main(["plans/x.json", "--say"]) == 0 and seen["kw"]["say"] == sit.SAY_AHEAD_S
    assert sit.main(["plans/x.json", "--say", "--say-ahead", "6"]) == 0 and seen["kw"]["say"] == 6.0


# ------------------------------------------------------------------ the spoken lines

import record  # noqa: E402  imported by sit.py from beside it

PLANS = BANK_TOOLS / "plans"


def speech(seconds: float, rate: int = 24000, level: float = 0.5) -> bytes:
    """A stand-in for a rendered line, a quarter second of silence, a tone, and silence again."""
    quiet = bytes(2 * rate // 4)
    return sit.as_wav(quiet + sit.sine(300.0, int(seconds * 1000), level, rate) + quiet, rate)


def test_each_cue_says_its_line_the_delivery_first():
    q = record.cue_fields
    say = "say f 1 0 due=1.0 until=6.0 "
    assert sit.spoken(say + q({"kind": "one_breath", "delivery": "rising", "text": "hey emet, are you awake"})) == \
        "Say it rising: hey emet, are you awake"
    assert sit.spoken(say + q({"kind": "number", "delivery": "", "text": "hey emet, count to five"})) == \
        "hey emet, count to five"
    assert sit.spoken(say + q({"kind": "room_tone", "text": "nobody speaks", "for": "60"})) == \
        "Stay silent for about a minute. Nothing to say."
    assert sit.spoken(say + q({"kind": "talk", "text": "read aloud from a book or the printed sheet"})).startswith(
        "Read aloud from a book or the printed sheet, until the voice says next file")
    assert sit.spoken(say + q({"kind": "pause", "text": "hey emet, I want to ... go to the shops", "hold": "1.5"})) == \
        "hey emet, I want to, hold 1.5 seconds, go to the shops"
    assert sit.spoken("file f due=1 " + q({"kind": "takes", "take": "", "text": ""})) == \
        "Next file, press Enter when ready."
    assert sit.spoken("place f due=1 " + q({"where": "room-a, about 3 m, facing the robot", "ask": "1"})) == \
        ("You should now be at room A, about 3 metres, facing the robot. Type the distance in metres from the robot "
         "to your mouth, then press Enter.")
    assert sit.spoken("count 3 f 1 0 due=1") is None and sit.spoken("") is None


def test_a_file_at_a_new_place_says_where_before_enter_and_a_room_tone_says_stay_silent():
    """Ledger L141: the place in the file's own line, before Enter. Ledger
    L140: a room-tone file is announced as an instruction."""
    q = record.cue_fields
    where = "room-a, about 3 m, facing the robot"
    assert sit.spoken("file f due=1 " + q({"kind": "takes", "where": where, "take": "", "text": "", "moved": "1"})) == \
        "The next file is at a new place, room A, about 3 metres, facing the robot. Move there, then press Enter."
    tone = {"kind": "room_tone", "where": where, "take": "room_tone", "text": "nobody speaks", "for": "60"}
    assert sit.spoken("file f due=1 " + q(dict(tone, moved="1"))) == (
        "The next file is at a new place, room A, about 3 metres, facing the robot. Move there. Then, stay silent "
        "for about a minute. Nothing to say. Press Enter when ready.")
    assert sit.spoken("file f due=1 " + q(dict(tone, moved="0"))) == \
        "Next file: Stay silent for about a minute. Nothing to say. Press Enter when ready."
    assert sit.spoken("file f due=1 " + q(dict(tone, moved="0"))).count("nobody") == 0
    for path in sorted(PLANS.glob("v1-sitting-*.json")):
        lines = sit.plan_lines(record.load_plan(path), 6)
        assert any(ln.startswith("The next file is at a new place, room A") for ln in lines)


def test_a_value_with_spaces_or_an_equals_sign_survives_the_cue_line():
    text = "due=5 hey emet, a=b ... it's 100% done"
    verb, plain, named = sit.cue_words("say f-1 2 160000 due=7.5 " + record.cue_fields({"text": text}))
    assert (verb, plain, named) == ("say", ["f-1", "2", "160000"], {"due": "7.5", "text": text})


def test_every_take_of_both_plans_has_its_line_rendered_before_the_sitting():
    for path in sorted(PLANS.glob("v1-sitting-*.json")):
        plan = record.load_plan(path)
        lines = set(sit.plan_lines(plan, 5))
        for f in plan.files:
            for t in f.takes:
                d, words = record.delivery_of(t.text)
                assert sit.take_words(t.kind, words, d or "", f"{t.pause_s:g}" if t.pause_s is not None else "",
                                      f"{f.every_s:g}") in lines, (f.id, t.phrase)
        assert "Next file, press Enter when ready." in lines
        assert all("[" not in ln for ln in lines)


def test_a_line_is_trimmed_and_brought_to_its_level():
    out = sit.shape(speech(1.0))
    rate, x = frames(out)
    assert 1.0 <= len(x) / rate <= 1.1  # the quarter seconds of silence each side are gone
    assert abs(max(map(abs, x)) - sit.SAY_PEAK * 32767) <= 2


# ------------------------------------------------------------------ rendering, Deepgram first

class Fetch:
    def __init__(self, fail_after=None):
        self.sent: list[str] = []
        self.fail_after = fail_after

    def __call__(self, text, key):
        assert key == "k"
        if self.fail_after is not None and len(self.sent) >= self.fail_after:
            raise OSError("no network")
        self.sent.append(text)
        return speech(0.5)


def windows_stand_in(said):
    def render(lines, voice, rate):
        said.extend(lines)
        return {ln: speech(0.4, rate=22050) for ln in lines}
    return render


def test_deepgram_renders_each_line_once_and_a_second_sitting_spends_nothing(tmp_path):
    fetch, said = Fetch(), []
    first = sit.render(["a", "b"], key="k", fetch=fetch, windows=windows_stand_in(said), cache=tmp_path)
    assert fetch.sent == ["a", "b"] and said == [] and first.sent_chars == 2 and not first.problems
    assert set(first.voice_of.values()) == {"Deepgram aura-2-thalia-en"}
    again = sit.render(["b", "a"], key="k", fetch=fetch, windows=windows_stand_in(said), cache=tmp_path)
    assert fetch.sent == ["a", "b"] and again.cached == 2 and again.sent_lines == 0
    assert again.wavs["a"] == first.wavs["a"]
    assert len(list(tmp_path.glob("*.wav"))) == 2 and not list(tmp_path.glob("*.part"))


def test_with_no_key_windows_speaks_and_says_so(tmp_path):
    fetch, said = Fetch(), []
    got = sit.render(["a"], key=None, fetch=fetch, windows=windows_stand_in(said), cache=tmp_path)
    assert fetch.sent == [] and said == ["a"] and set(got.voice_of.values()) == {"Windows Microsoft Zira Desktop"}
    assert any(p.startswith("no Deepgram key") for p in got.problems) and "Windows" in got.summary()


def test_a_deepgram_failure_hands_the_rest_to_windows_and_a_key_later_sends_them_again(tmp_path):
    fetch, said = Fetch(fail_after=1), []
    got = sit.render(["a", "b", "c"], key="k", fetch=fetch, windows=windows_stand_in(said), cache=tmp_path)
    assert fetch.sent == ["a"] and said == ["b", "c"] and len(got.wavs) == 3
    assert any("Deepgram failed (OSError: no network)" in p for p in got.problems)
    fetch.fail_after = None
    later = sit.render(["a", "b", "c"], key="k", fetch=fetch, windows=windows_stand_in(said), cache=tmp_path)
    assert fetch.sent == ["a", "b", "c"] and set(later.voice_of.values()) == {"Deepgram aura-2-thalia-en"}


def test_the_deepgram_request_is_the_plugins_with_the_opt_out(monkeypatch):
    import urllib.request
    seen = []

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return bytes(4800)

    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout: seen.append((req, timeout)) or Resp())
    wav = sit.deepgram_fetch("hey emet", "k")
    (req, _timeout), = seen
    assert req.full_url.startswith("https://api.deepgram.com/v1/speak?")
    query = dict(p.split("=") for p in req.full_url.split("?", 1)[1].split("&"))
    assert query == {"model": "aura-2-thalia-en", "encoding": "linear16", "container": "none",
                     "sample_rate": "24000", "mip_opt_out": "true"}
    assert req.get_header("Authorization") == "Token k" and sit.json.loads(req.data) == {"text": "hey emet"}
    assert frames(wav)[0] == 24000 and len(frames(wav)[1]) == 2400


def test_the_key_comes_from_the_environment_then_the_keys_file(tmp_path):
    keys = tmp_path / "keys.env"
    keys.write_text("# keys\nOTHER=x\nexport EMET_DEEPGRAM_KEY='from-file'\n", encoding="utf-8")
    assert sit.deepgram_key(keys, environ={}) == "from-file"
    assert sit.deepgram_key(keys, environ={"EMET_DEEPGRAM_KEY": "from-env"}) == "from-env"
    assert sit.deepgram_key(tmp_path / "none.env", environ={}) is None


def test_windows_speech_reads_back_what_powershell_wrote_and_plays_nothing():
    calls = []

    def run(args, **kw):
        calls.append(args)
        out = Path(args[args.index("-Out") + 1])
        lines = Path(args[args.index("-In") + 1]).read_text(encoding="utf-8").splitlines()
        for i, _ln in enumerate(lines, 1):
            (out / f"{i:04d}.wav").write_bytes(speech(0.2, 22050))
        return types.SimpleNamespace(returncode=0, stderr="")

    got = sit.windows_speech(["one line", "two"], run=run)
    assert list(got) == ["one line", "two"] and calls[0][0] == "powershell"
    assert calls[0][calls[0].index("-Voice") + 1] == "Microsoft Zira Desktop"
    assert "SetOutputToWaveFile" in sit.RENDER_PS1 and "SetOutputToDefaultAudioDevice" not in sit.RENDER_PS1
    with pytest.raises(RuntimeError, match="exited 1"):
        sit.windows_speech(["x"], run=lambda a, **k: types.SimpleNamespace(returncode=1, stderr="no voice"))


# ------------------------------------------------------------------ speaking at the cues

class Clock:
    """The laptop's clock, which a played sound moves on by its length."""

    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += max(0.0, s)


def speaking(lines, voices, clock):
    played: list[bytes] = []

    def play(wav):
        played.append(wav)
        clock.t += sit.wav_seconds(wav)

    err = io.StringIO()
    state = sit.Cues(lambda: Tail(["ssh"], lines), play, err, wall=clock, voices=voices)
    return state, played, err


def wait_for(cond):
    deadline = time.monotonic() + 5
    while not cond() and time.monotonic() < deadline:
        time.sleep(0.01)


def say_line(text, due, ahead=5.0, kind="one_breath", slot=1):
    return (f"say f-1 {slot} 0 due={due:.3f} until={due + ahead:.3f} "
            + record.cue_fields({"kind": kind, "delivery": "", "text": text}) + "\n")


def test_a_line_plays_then_the_ticks_after_it_then_now_and_ticks_under_it_are_passed_over():
    """A 2 s line from the say cue at 100.0, S = 5: the take is one wav; the
    tick 3 s before the NOW falls under the line and is left out, the ticks
    2 and 1 s before it and the NOW sound at their times."""
    line = sit.shape(speech(2.0))
    rig = Rig(voices={"hey emet, thank you": line})
    rig.take("hey emet, thank you", 100.0, ahead=5.0)
    ((t, wav),) = rig.calls
    rate, x = frames(wav)
    parts = bursts(x, rate)
    assert abs(parts[0][0] - sit.LEAD_S - 0.03) < 0.01 and abs(parts[0][1] - parts[0][0] - 2.0) < 0.01
    assert [round(t + a, 2) for a, _b in parts[1:]] == [103.0, 104.0, 105.0]
    assert rig.state.spoke == 1 and rig.state.left_out == 1 and rig.state.played == 3


def test_a_line_that_would_run_past_its_now_is_cut_and_the_log_says_so():
    long = sit.shape(speech(6.0))
    rig = Rig(voices={"a long one": long})
    rig.take("a long one", 100.0, ahead=5.0)
    ((t, wav),) = rig.calls
    rate, x = frames(wav)
    parts = bursts(x, rate)
    line_end, now = t + parts[0][1], t + parts[-1][0]
    assert abs(now - 105.0) < 0.01 and now - line_end >= sit.GUARD_S - 0.01 and rig.state.cut == 1
    assert len(parts) == 2  # the line and the NOW: every tick fell under the line
    err = rig.err.getvalue()
    assert "f-1 prompt 1: its line is 6.1 s" in err and "the screen shows it whole" in err
    end = int(round((parts[-1][0] - sit.GUARD_S) * rate))  # where the line was cut
    assert max(map(abs, x[end - 3:end])) < 0.02 * 32767  # faded, so the cut makes no click


def test_a_line_with_no_room_left_or_no_voice_is_shown_only():
    """The say cue of x arrives 4.6 s after it was written: its NOW 0.4 s
    away, too little for the line, so the wav holds the NOW alone. y has no
    voice: its wav holds its ticks and NOW."""
    rig = Rig(voices={"x": sit.shape(speech(1.0))})
    rig.at(100.0, "count 3 f-0 1 0 due=100.000\n")  # the quickest offset, 0
    rig.at(110.0 + 4.6, say_line("x", 110.0, slot=2))
    rig.take("y", 120.0, slot=3)
    assert len(rig.calls) == 3 and rig.state.unspoken == 2
    err = rig.err.getvalue()
    assert "too little for its line" in err and "no voice for f-1 prompt 3 ('y')" in err
    rate, x = frames(rig.calls[1][1])
    assert len(bursts(x, rate)) == 1
    rate, y = frames(rig.calls[2][1])
    assert len(bursts(y, rate)) == 4


def test_without_voices_the_spoken_cues_are_passed_over_as_before():
    rig = Rig(voices=None)
    rig.at(100.0, say_line("x", 100.0))
    rig.at(100.0, "place f-1 due=100.000 where=x ask=1\n")
    assert rig.calls == [] and "line(s) spoken" not in rig.state.summary()


class SayingSsh(Ssh):
    """The Ssh stand-in, which also serves the plan to `cat`."""

    def __init__(self, *a, plan_text=None, **kw):
        super().__init__(*a, **kw)
        self.plan_text = plan_text

    def run(self, args, **kwargs):
        if args[-1].startswith("cat ") and "plans/" in args[-1]:
            self.runs.append((list(args), kwargs))
            if self.plan_text is None:
                return types.SimpleNamespace(returncode=1, stdout="")
            return types.SimpleNamespace(returncode=0, stdout=self.plan_text)
        return super().run(args, **kwargs)


def test_say_renders_every_line_before_the_prompter_and_passes_say_ahead():
    asked = []

    def voices_for(lines):
        asked.append(list(lines))
        return sit.Voices(wavs={ln: speech(0.5) for ln in lines}, voice_of={ln: "stand-in" for ln in lines})

    ssh = SayingSsh(tails=[((), False)], done=lambda: True,
                    plan_text=(PLANS / "trial-30s.json").read_text(encoding="utf-8"))
    code, out, err = sitting(ssh, [], extra=[], say=5.0, voices_for=voices_for)
    assert code == 0 and err == ""
    assert ssh.runs[1][0][-1] == 'cat "$HOME"/emet-ci/emet/tools/bank/plans/v1-sitting-1.json'
    (lines,) = asked
    assert "hey emet, what time is it" in lines and "Say only this: hey emma, are you still there" in lines
    assert ssh.prompter.args[-1].endswith("--say-ahead 5")
    assert "line(s) ready in stand-in" in out and "0 line(s) spoken" in out


def test_say_with_a_plan_it_cannot_read_starts_no_prompter():
    ssh = SayingSsh(tails=[], done=lambda: True, plan_text=None)
    code, _out, err = sitting(ssh, [], extra=[], say=5.0, voices_for=lambda lines: pytest.fail("rendered"))
    assert code == 2 and ssh.prompter is None and "could not be read" in err


def test_the_test_tone_speaks_a_line_first_when_given_one():
    played = []
    line = sit.shape(speech(0.5))
    sit.test_tone(played.append, out=io.StringIO(), line=line)
    (wav,) = played
    rate, x = frames(wav)
    starts = [a for a, _b in bursts(x, rate)]
    assert len(starts) == 5 and abs(starts[0] - sit.LEAD_S - 0.03) < 0.01
    assert [round(b - a, 2) for a, b in zip(starts[1:], starts[2:])] == [1.0, 1.0, 1.0]


# ------------------------------------------------------------------ the name as the voice is given it (2026-12-09)

def test_only_the_name_and_the_decoy_emmett_are_respelled_and_only_in_what_the_voice_is_sent():
    assert sit.for_voice("Say it rising: hey emet, are you awake", "Ehmet") == "Say it rising: hey Ehmet, are you awake"
    assert sit.for_voice("Emet ... EMET, emet's", "eh-met") == "eh-met ... eh-met, eh-met's"
    assert sit.for_voice("Say only this: hey Emmett, how was school", "Ehmet", "Emmut") == \
        "Say only this: hey Emmut, how was school"
    assert sit.for_voice("emet and EMMETT", "Emmett", "Ehmet") == "Emmett and Ehmet"  # one pass, never read twice
    kept = "hey Emmetts, the cemetery is emetic, a helmet, the Met, hey Emma, hey Emily"
    assert sit.for_voice(kept, "Ehmet", "Emmut") == kept
    q = record.cue_fields
    for text in ("hey emet, hi", "hey Emmett"):
        line = "say f 1 0 due=1.0 until=6.0 " + q({"kind": "decoy", "delivery": "", "text": text})
        assert text in sit.spoken(line)  # what the screen and the terminal show


def test_the_voice_is_sent_the_spelling_and_its_cache_is_keyed_by_it(tmp_path):
    fetch, said = Fetch(), []
    first = sit.render(["hey emet, hi", "Next file, press Enter when ready."], key="k", fetch=fetch,
                       windows=windows_stand_in(said), cache=tmp_path, spelling="Ehmet")
    assert fetch.sent == ["hey Ehmet, hi", "Next file, press Enter when ready."]
    assert set(first.wavs) == {"hey emet, hi", "Next file, press Enter when ready."}
    assert (tmp_path / sit.cache_name(sit.DEEPGRAM_VOICE, "hey Ehmet, hi")).exists()
    assert "the name sent as 'Ehmet'" in first.summary() and first.sent_chars == len("hey Ehmet, hi") + 34
    other = sit.render(["hey emet, hi", "Next file, press Enter when ready."], key="k", fetch=fetch,
                       windows=windows_stand_in(said), cache=tmp_path, spelling="Emmet")
    assert fetch.sent[2:] == ["hey Emmet, hi"] and other.cached == 1  # a line without the name is kept
    again = sit.render(["hey emet, hi"], key="k", fetch=fetch, windows=windows_stand_in(said), cache=tmp_path,
                       spelling="Ehmet")
    assert len(fetch.sent) == 3 and again.cached == 1


def test_the_voice_is_sent_the_decoys_spelling_and_its_cache_is_keyed_by_it(tmp_path):
    fetch, said = Fetch(), []
    line = "Say only this: hey Emmett"
    other = next(d for d in sit.DECOY_SPELLINGS if d != sit.SAY_DECOY_SPELLING)
    got = sit.render([line], key="k", fetch=fetch, windows=windows_stand_in(said), cache=tmp_path,
                     decoy_spelling=other)
    assert fetch.sent == [f"Say only this: hey {other}"] and set(got.wavs) == {line}
    assert f"the decoy Emmett as {other!r}" in got.summary()
    sit.render([line], key="k", fetch=fetch, windows=windows_stand_in(said), cache=tmp_path)
    assert fetch.sent[1:] == [f"Say only this: hey {sit.SAY_DECOY_SPELLING}"]
    none = sit.render([line], key=None, fetch=fetch, windows=windows_stand_in(said), cache=tmp_path / "w",
                      decoy_spelling="Emmyt")
    assert said == ["Say only this: hey Emmyt"] and set(none.wavs) == {line}


def test_windows_is_sent_the_spelling_too(tmp_path):
    said = []
    got = sit.render(["hey emet, hi", "hey emet, hi"], key=None, fetch=Fetch(), windows=windows_stand_in(said),
                     cache=tmp_path, spelling="Ehmet")
    assert said == ["hey Ehmet, hi"] and set(got.wavs) == {"hey emet, hi"}
    assert (tmp_path / sit.cache_name(sit.VOICE, "hey Ehmet, hi")).exists()


def test_the_defaults_are_ones_the_test_plays_and_the_decoy_respelled_is_sitting_1s_only():
    assert sit.SAY_SPELLING in sit.SPELLINGS and sit.SAY_DECOY_SPELLING in sit.DECOY_SPELLINGS
    assert len(set(sit.SPELLINGS)) + len(set(sit.DECOY_SPELLINGS)) + 2 <= len(sit.NUMBERS)
    assert sit.SAY_DECOY_SPELLING != sit.SAY_SPELLING and not sit.NAME_RE.search(sit.SAY_DECOY_SPELLING)
    texts = [(t.kind, t.text) for path in sorted(PLANS.glob("*.json"))
             for f in record.load_plan(path).files for t in f.takes]
    hits = {m.group(0) for _kind, text in texts for m in sit.DECOY_RE.finditer(text)}
    assert hits == {"Emmett"} and {kind for kind, text in texts if sit.DECOY_RE.search(text)} == {"decoy"}
    assert set(sit.TEST_DECOYS) == {text for kind, text in texts if kind == "decoy" and sit.DECOY_RE.search(text)}
    assert sit.TEST_DECOY in sit.TEST_DECOYS
    assert not sit.NAME_RE.search(sit.TEST_DECOY) and sit.NAME_RE.fullmatch(sit.TEST_PHRASE.split()[-1])


def word_wav(text: str) -> bytes:
    """A stand-in rendered line, its length set by the text, so each is told apart."""
    return sit.as_wav(sit.sine(300.0 + len(text), 100 + 10 * len(text), 0.2, sit.PLAY_RATE), sit.PLAY_RATE)


def stand_in_render(asked):
    def render_with(lines, spelling, decoy):
        asked.append((list(lines), spelling, decoy))
        return sit.Voices(wavs={ln: word_wav(sit.for_voice(ln, spelling, decoy)) for ln in lines},
                          voice_of={ln: "stand-in" for ln in lines}, sent_chars=len(lines), spelling=spelling,
                          decoy_spelling=decoy)
    return render_with


def test_say_test_plays_each_spelling_then_each_decoy_numbered_on_through_both():
    played, slept, out = [], [], io.StringIO()
    code = sit.say_test(["Ehmet", "Emmet"], ["Emmut", "Emmyt"], stand_in_render([]), played.append,
                        sleep=slept.append, out=out)
    assert code == 0
    texts = ["Number one.", "hey Ehmet", "Number two.", "hey Emmet", "Number three.", "Say only this: hey Emmut",
             "Say only this: hey Emmut, how was school", "Number four.", "Say only this: hey Emmyt",
             "Say only this: hey Emmyt, how was school"]
    assert played == [sit.lead_sound(word_wav(t)) for t in texts]
    assert slept == [0.4, 1.5] * 2 + [0.4, 0.8, 1.5] * 2
    text = out.getvalue()
    assert "1  'hey Ehmet'   --say-spelling Ehmet   (the default)" in text and "2  'hey Emmet'   --say-spelling Emmet" in text
    assert "then sitting 1's decoys with 'Emmett', as a sitting says them:" in text
    assert ("3  'Say only this: hey Emmut' / 'Say only this: hey Emmut, how was school'   --say-decoy-spelling "
            "Emmut\n") in text
    assert ("4  'Say only this: hey Emmyt' / 'Say only this: hey Emmyt, how was school'   --say-decoy-spelling "
            "Emmyt") in text and sit.EARBUDS in text
    marked = sit.say_test([], [sit.SAY_DECOY_SPELLING], stand_in_render([]), [].append, sleep=lambda s: None,
                          out=io.StringIO())
    assert marked == 0


def test_say_test_says_which_line_has_no_voice():
    played, out = [], io.StringIO()
    code = sit.say_test(["Ehmet"], ["Emmut"], lambda lines, s, d: sit.Voices(), played.append, sleep=lambda s: None,
                        out=out)
    assert code == 1 and played == [] and out.getvalue().count("(no voice for this line)") == 5


def test_main_runs_the_say_test_and_passes_both_spellings_on(monkeypatch):
    monkeypatch.setattr(sit, "winsound_player", lambda: [].append)
    monkeypatch.setattr(sit, "deepgram_key", lambda: None)
    seen = {}
    monkeypatch.setattr(sit, "say_test",
                        lambda spellings, decoys, render_with, play: seen.update(spellings=spellings, decoys=decoys) or 0)
    assert sit.main(["--say-test"]) == 0
    assert seen == {"spellings": list(sit.SPELLINGS), "decoys": list(sit.DECOY_SPELLINGS)}
    assert sit.main(["--say-test", "--say-spelling", "Eh-mett", "--say-decoy-spelling", "Emm-it"]) == 0
    assert seen["spellings"][-1] == "Eh-mett" and seen["decoys"] == list(sit.DECOY_SPELLINGS) + ["Emm-it"]
    assert sit.main(["--say-test", "--say-spelling", "Emmet", "--say-decoy-spelling", "Emmyt"]) == 0
    assert seen == {"spellings": list(sit.SPELLINGS), "decoys": list(sit.DECOY_SPELLINGS)}
    monkeypatch.setattr(sit, "sit", lambda plan, extra, **kw: seen.update(kw=kw) or 0)
    assert sit.main(["plans/x.json", "--say", "--say-spelling", "Eh-mett", "--say-decoy-spelling", "Emmyt"]) == 0
    assert (seen["kw"]["spelling"], seen["kw"]["decoy_spelling"]) == ("Eh-mett", "Emmyt")
    assert sit.main(["plans/x.json", "--say"]) == 0
    assert (seen["kw"]["spelling"], seen["kw"]["decoy_spelling"]) == (sit.SAY_SPELLING, sit.SAY_DECOY_SPELLING)
    for option in ("--say-spelling", "--say-decoy-spelling"):
        for bad in ("", "  ", "123", "x" * 25):
            with pytest.raises(SystemExit):
                sit.main(["plans/x.json", "--say", option, bad])


def test_a_sitting_renders_its_lines_in_the_spellings_given(monkeypatch):
    got = {}
    monkeypatch.setattr(sit, "deepgram_key", lambda: None)
    monkeypatch.setattr(sit, "render", lambda lines, key, spelling, decoy_spelling:
                        got.update(spelling=spelling, decoy=decoy_spelling) or sit.Voices())
    ssh = SayingSsh(tails=[((), False)], done=lambda: True,
                    plan_text=(PLANS / "trial-30s.json").read_text(encoding="utf-8"))
    sitting(ssh, [], extra=[], say=5.0, spelling="Emmet", decoy_spelling="Emmyt")
    assert got == {"spelling": "Emmet", "decoy": "Emmyt"}


# ------------------------------------------------------------------ a key press heard in the earbuds (2026-12-09)

def mark_line(due, until=None, key="r", result="marked", take="f-1/02"):
    tail = "" if until is None else f" until={until:.3f}"
    return (f"mark f-1 3 0 due={due:.3f}{tail} "
            + record.cue_fields({"key": key, "take": take, "result": result}) + "\n")


def test_each_press_has_its_words_and_every_one_is_rendered_before_the_sitting():
    assert [sit.mark_words("r", r) for r in record.MARK_RESULTS] == [
        "Marked.", "No slot left. Marked for after this file.", "Already marked.", "Nothing to mark."]
    assert sit.mark_words("p", "marked") == "Marked the one before."
    assert sit.spoken(mark_line(1.0, key="p")) == "Marked the one before."
    for path in sorted(PLANS.glob("v1-sitting-*.json")):
        lines = set(sit.plan_lines(record.load_plan(path), 5))
        assert {sit.mark_words(k, r) for k in "rp" for r in record.MARK_RESULTS} <= lines


def test_the_mark_tone_is_two_rising_notes_unlike_the_others():
    rate, x = frames(sit.SOUNDS["mark"])
    note, gap = rate * 50 // 1000, rate * 30 // 1000
    assert len(x) == 2 * note + gap and max(map(abs, x[note:note + gap])) == 0
    assert crossings(x[note + gap:]) > crossings(x[:note])  # the second note is higher
    assert max(map(abs, x)) <= 0.08 * 32767 + 1
    assert sit.SOUNDS["mark"] not in (sit.SOUNDS["count"], sit.SOUNDS["now"], sit.SOUNDS["warning"])


def test_a_press_is_confirmed_by_its_words_before_the_next_take_in_a_wav_of_its_own():
    """r pressed just after a NOW, while that take's wav still plays: its
    words wait for the wav to end, then play alone, before the next take."""
    marked = sit.shape(speech(0.7))
    rig = Rig(voices={"Marked.": marked, "one": sit.shape(speech(1.0)), "two": sit.shape(speech(1.0))})
    rig.take("one", 100.0, ahead=5.0)
    rig.at(105.1, mark_line(105.1, until=118.0))  # the next take's say cue at 113.0
    rig.take("two", 113.0, ahead=5.0, slot=2)
    assert [w for _t, w in rig.calls][1] == sit.lead_sound(marked) and len(rig.calls) == 3
    rig.assert_one_at_a_time()
    assert rig.calls[1][0] >= 105.0 + sit.NOW_S  # after the take's wav, never cutting it
    assert rig.state.confirmed == 1 and "1 key press(es) confirmed in the earbuds" in rig.state.summary()
    assert rig.err.getvalue() == ""


def test_a_press_too_close_to_the_next_take_begins_that_takes_wav_words_or_tone():
    """Pressed 0.2 s before the next take's say cue: the confirmation waits
    and the next take's wav begins with it, its words when the line keeps
    room, else the mark tone."""
    marked = sit.shape(speech(0.7))
    words = {"Marked.": marked, "two": sit.shape(speech(1.0)), "long": sit.shape(speech(4.0))}
    for line, expect in (("two", "words"), ("long", "tone")):
        rig = Rig(voices=dict(words))
        rig.take("two", 100.0, ahead=5.0)
        rig.at(112.8, mark_line(112.8, until=118.0))
        rig.take(line, 113.0, ahead=5.0, slot=2)
        assert len(rig.calls) == 2 and rig.state.held == 1 and rig.state.confirmed == 1
        rate, x = frames(rig.calls[1][1])
        first = bursts(x, rate)[0]
        assert abs(first[0] - sit.LEAD_S) < 0.04
        length = first[1] - first[0]
        if expect == "words":
            assert abs(length - 0.7) < 0.02
        else:
            assert length < 0.06  # the mark tone's first note
        assert abs(rig.calls[1][0] + bursts(x, rate)[-1][0] - 118.0) < 0.01  # the NOW kept its time
        assert "confirmed at the start of that take's sound" in rig.err.getvalue()


def test_without_voices_a_press_sounds_the_mark_tone_and_with_no_next_now_its_words_play_whole():
    rig = Rig(voices=None)
    rig.at(100.0, mark_line(100.0, until=110.0))
    assert [w for _t, w in rig.calls] == [sit.lead_sound(sit.SOUNDS["mark"])]
    words = sit.shape(speech(3.0))
    rig = Rig(voices={"No slot left. Marked for after this file.": words})
    rig.at(100.0, mark_line(100.0, result="full"))
    assert [w for _t, w in rig.calls] == [sit.lead_sound(words)]


# ------------------------------------------------------------------ one wav for each take (2026-12-15)
#
# The maintainer, 2026-12-15, after v1s1-17-a-3m-wake-1 with --say --say-ahead 6:
# "The voice gets cut off half the time ... And there are no beeps for
# signifying when a recording starts." winsound plays one sound at a time,
# and an output that sleeps in silence swallows a short tone whole.

def bursts(x: list[int], rate: int, level: float = 0.02 * 32767, gap_ms: int = 8) -> list[tuple[float, float]]:
    """(start, end) seconds of each stretch louder than `level`, in 1 ms windows, joined across gaps under gap_ms."""
    w = rate // 1000
    out: list[list[int]] = []
    for k in range(0, len(x) // w):
        if max(map(abs, x[k * w:(k + 1) * w])) > level:
            if out and k - out[-1][1] <= gap_ms:
                out[-1][1] = k + 1
            else:
                out.append([k, k + 1])
    return [(a / 1000, b / 1000) for a, b in out]


def assert_lead(wav: bytes) -> None:
    """The first LEAD_S of a wav is low noise, with no sample zero and none above twice NOISE_LEVEL."""
    rate, x = frames(wav)
    lead = x[:int(sit.LEAD_S * rate)]
    assert len(lead) == int(sit.LEAD_S * rate) and all(lead), "a wav without its noise lead"
    assert max(map(abs, lead)) <= 2 * sit.NOISE_LEVEL * 32767, "a sound inside the lead"


class Rig:
    """A sitting's Cues fed cue lines by hand on a fake clock. The player
    records each call's time and bytes; with `waits` it moves the clock on
    by the wav's length, as winsound does, else it returns at once, so a
    call made while an earlier wav is due to be playing shows."""

    def __init__(self, voices, play=None, t=0.0, waits=False):
        self.clock = Clock(t)
        self.calls: list[tuple[float, bytes]] = []

        def player(wav):
            self.calls.append((self.clock.t, wav))
            if play is not None:
                play(wav)
            if waits:
                self.clock.t += sit.wav_seconds(wav)
        self.err = io.StringIO()
        self.state = sit.Cues(None, player, self.err, wall=self.clock, voices=voices, sleep=self.clock.sleep)

    def at(self, t, line):
        self.clock.t = max(self.clock.t, t)
        self.state.cue(line)

    def take(self, text, due, ahead=6.0, slot=1, lag=0.0, kind="one_breath"):
        """A take's say cue, its counts and its NOW, each arriving `lag` after it was due."""
        self.at(due + lag, say_line(text, due, ahead, kind=kind, slot=slot))
        for n in record.COUNT_IN:
            self.at(due + ahead - n + lag, f"count {n} f-1 {slot} 0 due={due + ahead - n:.3f}\n")
        self.at(due + ahead + lag, f"now f-1 {slot} 0 due={due + ahead:.3f}\n")

    def assert_one_at_a_time(self):
        for (t0, w0), (t1, _w1) in zip(self.calls, self.calls[1:]):
            assert t1 >= t0 + sit.wav_seconds(w0) - 1e-6, f"a call at {t1:.3f} while a wav played until " \
                                                         f"{t0 + sit.wav_seconds(w0):.3f}"


#: The takes of v1s1-17-a-3m-wake-1, as the maintainer's cue file of 2026-12-15 has them.
HIS_TAKES = ["hey emet ... what time is it", "hey emet ... remind me to call my sister tomorrow morning",
             "hey emet ... how far away is the moon", "hey emet ... I think the kitchen tap is dripping again",
             "hey emet ... play something quiet", "hey emet ... did anyone come to the door while I was out",
             "hey emet ... what is the capital of Mongolia", "hey emet ... I am going to bed early tonight"]


def his_file(rig, ahead=6.0, every=8.0, t=2003.608, after=None):
    """The file's line, its place 60 s later, then its eight takes, a say
    cue every S + every_s seconds; after(k, says) is called after take k."""
    q = record.cue_fields
    where = "room-a, about 3 m, facing the robot"
    rig.at(t, f"file v1s1-17 due={t:.3f} " + q({"kind": "takes", "where": where, "take": "", "text": "",
                                                  "for": "", "moved": "1"}))
    rig.at(t + 60, f"place v1s1-17 due={t + 60:.3f} " + q({"where": where, "ask": "1"}))
    says = [t + 74.336 + k * (ahead + every) for k in range(len(HIS_TAKES))]
    for k, (text, due) in enumerate(zip(HIS_TAKES, says), 1):
        rig.take(text, due, ahead=ahead, slot=k, kind="wake_pause")
        if after is not None:
            after(k, says)
    return says


def his_voices(seconds=2.5):
    lines = [sit.take_words("wake_pause", t) for t in HIS_TAKES]
    q = record.cue_fields
    where = "room-a, about 3 m, facing the robot"
    lines.append(sit.spoken("file x due=1 " + q({"kind": "takes", "where": where, "moved": "1"})))
    lines.append(sit.spoken("place x due=1 " + q({"where": where, "ask": "1"})))
    return {ln: sit.shape(speech(seconds)) for ln in lines}


def take_calls(rig):
    """The calls whose wav ends in a NOW tone, a burst of NOW_S at its end."""
    out = []
    for t, w in rig.calls:
        rate, x = frames(w)
        last = bursts(x, rate)[-1]
        if abs(last[1] - last[0] - sit.NOW_S) < 0.02:
            out.append((t, w, last[0]))
    return out


@pytest.mark.parametrize("waits", [True, False])
def test_each_take_is_one_call_with_its_now_s_seconds_after_its_say_cue(waits):
    """His file again: its line, its place, then each take one call, whose
    NOW tone starts S seconds after the take's say cue, within 10 ms."""
    rig = Rig(voices=his_voices(), waits=waits)
    says = his_file(rig)
    takes = take_calls(rig)
    assert len(rig.calls) == 2 + len(HIS_TAKES) and len(takes) == len(HIS_TAKES)
    for (t, _w, now_at), say in zip(takes, says):
        assert abs(t + now_at - (say + 6.0)) < 0.010
    for k, say in enumerate(says):  # one call from each say cue to the next
        end = says[k + 1] if k + 1 < len(says) else float("inf")
        assert len([c for c in rig.calls if say <= c[0] < end]) == 1
    s = rig.state
    assert (s.spoke, s.cut, s.unspoken, s.late, s.failed, s.played) == (10, 0, 0, 0, 0, 8 * 3)
    assert "24 cue(s) sounded in 10 sound(s)" in s.summary() and "8 tick(s) left out" in s.summary()


def test_the_now_tone_keeps_its_time_when_its_wav_is_made_late_or_waits(monkeypatch):
    """A take's wav made 0.1 s past its start loses 0.1 s of its lead; one
    that waits for a file's line starts when that ends. In both the NOW
    starts at its time."""
    rig = Rig(voices={"a": sit.shape(speech(1.0)), "Next file, press Enter when ready.": sit.shape(speech(2.0))})
    made = sit.take_sound

    def slow(*a, **k):
        rig.clock.t += sit.PREP_S + 0.1
        return made(*a, **k)
    monkeypatch.setattr(sit, "take_sound", slow)
    rig.take("a", 110.0, ahead=6.0, slot=1)
    monkeypatch.setattr(sit, "take_sound", made)
    rig.at(118.0, "file f-2 due=118.000 " + record.cue_fields({"kind": "takes", "where": "x", "take": "",
                                                               "text": "", "for": ""}))
    rig.take("a", 120.4, ahead=6.0, slot=2)  # the file's wav plays until about 120.6
    (t1, w1, now1), (t2, _w2, now2) = take_calls(rig)
    assert abs(t1 + now1 - 116.0) < 0.010 and abs(t2 + now2 - 126.4) < 0.010
    rate, x = frames(w1)
    assert abs(bursts(x, rate)[0][0] - (sit.LEAD_S - 0.1 + 0.03)) < 0.01  # the lead, 0.1 s shorter
    assert t2 >= 118.0 + sit.wav_seconds(rig.calls[1][1]) - 1e-6
    rig.assert_one_at_a_time()


def test_no_call_is_made_while_a_takes_wav_is_due_to_be_playing():
    """A player that returns at once: every press, line and take waits for
    the wav before it to end, and a press too near the next take is mixed
    into that take's wav."""
    rig = Rig(voices={**his_voices(), "Marked.": sit.shape(speech(0.7)),
                      "Takes left over. Press Enter to say them now, or s to leave them.": sit.shape(speech(3.0))})

    def presses(k, says):
        if k == 3:
            rig.at(says[2] + 6.1, mark_line(says[2] + 6.1, until=says[3] + 6.0))  # inside take 3's wav
            rig.at(says[3] - 0.1, mark_line(says[3] - 0.1, until=says[3] + 6.0))  # 0.1 s before take 4's say cue
    says = his_file(rig, after=presses)
    rig.at(says[-1] + 6.2, "retakes v1s1-17 due=0 n=2\n")
    rig.assert_one_at_a_time()
    assert rig.state.held == 1 and rig.state.confirmed == 2


def test_every_wav_begins_with_low_noise_never_digital_zero():
    wavs = []
    rig = Rig(voices={**his_voices(), "Marked.": sit.shape(speech(0.7))})

    def presses(k, says):
        if k == 1:
            rig.at(says[0] + 6.1, mark_line(says[0] + 6.1, until=says[1] + 6.0))
            rig.at(says[1] - 0.1, mark_line(says[1] - 0.1, until=says[1] + 6.0))
    his_file(rig, after=presses)
    wavs += [w for _t, w in rig.calls]
    rig = Rig(voices=None)
    rig.at(100.0, cue_lines(due=100.0)[0])
    rig.at(200.0, "now x 1 0 due=200.000\n")
    rig.at(300.0, mark_line(300.0))
    wavs += [w for _t, w in rig.calls]
    sit.test_tone(wavs.append, out=io.StringIO(), line=sit.shape(speech(1.0)))
    sit.say_test(["Ehmet"], ["Emmet"], stand_in_render([]), wavs.append, sleep=lambda s: None, out=io.StringIO())
    clock = Clock(0.0)
    sit.say_check({ln: sit.shape(speech(1.0)) for ln in sit.check_lines(6)}, wavs.append, ahead=6.0, wall=clock,
                  sleep=clock.sleep, out=io.StringIO())
    wavs.append(sit.lead_sound(sit.SOUNDS["warning"]))
    assert len(wavs) > 20
    for w in wavs:
        assert_lead(w)


def test_say_check_plays_two_takes_and_a_new_places_line_through_the_sittings_path():
    clock = Clock(1000.0)
    calls = []

    def play(w):  # as winsound, which returns when the sound ends
        calls.append((clock.t, w))
        clock.t += sit.wav_seconds(w)
    lines = sit.check_lines(6)
    assert lines == [sit.SAMPLE_LINE, "The next file is at a new place, room A, about 3 metres, facing the robot. "
                                      "Move there, then press Enter."]
    out = io.StringIO()
    code = sit.say_check({ln: sit.shape(speech(2.5)) for ln in lines}, play, ahead=6.0, wall=clock,
                         sleep=clock.sleep, out=out)
    assert code == 0 and len(calls) == 3
    for (t, w), say in zip(calls, (1000.5, 1000.5 + 6.0 + sit.CHECK_GAP_S)):
        rate, x = frames(w)
        parts = bursts(x, rate)
        assert len(parts) == 4 and abs(t + parts[-1][0] - (say + 6.0)) < 0.010  # line, 2, 1, NOW
    assert 20 <= clock.t - 1000 <= 35
    text = out.getvalue()
    assert "take 1: " in text and "take 2: " in text and "the next file, at a new place" in text
    assert sit.say_check({}, [].append, ahead=6.0, wall=Clock(0.0), sleep=lambda s: None, out=io.StringIO()) == 1


def test_main_runs_the_say_check_with_its_lines_rendered(monkeypatch):
    monkeypatch.setattr(sit, "winsound_player", lambda: [].append)
    monkeypatch.setattr(sit, "deepgram_key", lambda: None)
    seen = {}
    monkeypatch.setattr(sit, "render", lambda lines, key, spelling, decoy_spelling:
                        seen.update(lines=lines, spelling=spelling) or sit.Voices())
    monkeypatch.setattr(sit, "say_check", lambda voices, play, ahead: seen.update(ahead=ahead) or 0)
    assert sit.main(["--say-check", "--say-ahead", "6", "--say-spelling", "Emmet"]) == 0
    assert seen == {"lines": sit.check_lines(6.0), "spelling": "Emmet", "ahead": 6.0}
    with pytest.raises(SystemExit):
        sit.main(["--say-check", "--say-ahead", "0"])
