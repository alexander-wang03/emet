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
    assert rate == sit.TONE_RATE
    assert len(tick) == rate * 40 // 1000 and len(now) == rate * 160 // 1000
    assert max(map(abs, tick)) <= 0.06 * 32767 + 1 and max(map(abs, now)) <= 0.10 * 32767 + 1
    assert max(map(abs, tick)) > 0.05 * 32767  # quiet, and still there
    fade = rate * 5 // 1000
    for x in (tick, now):  # each end rises and falls over the whole 5 ms
        peak = max(map(abs, x))
        assert max(map(abs, x[:fade // 2])) < 0.5 * peak and max(map(abs, x[-(fade // 2):])) < 0.5 * peak
        assert max(map(abs, x[fade // 2:fade])) >= 0.5 * peak  # and is up to half by 5 ms, not later
    assert crossings(now) / len(now) > crossings(tick) / len(tick)  # NOW is the higher tone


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
    played, slept, out = [], [], io.StringIO()
    sit.test_tone(played.append, sleep=slept.append, out=out)
    assert played == [sit.SOUNDS["count"]] * 3 + [sit.SOUNDS["now"]] and slept == [1.0, 1.0, 1.0]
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
    ssh = Ssh(tails=[(cue_lines(), False)], done=lambda: len(played) == 4, code=7)
    began = time.monotonic()
    code, out, err = sitting(ssh, played, wall=lambda: 1000.0)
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
    assert played == [sit.SOUNDS["count"]] * 3 + [sit.SOUNDS["now"]]  # all four before the prompter ended
    assert out.splitlines()[1] == sit.EARBUDS and "4 cue(s) sounded, 0 dropped as late, 0 tone(s) failed" in out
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
    """The first three arrive on time; the NOW comes 2 s after it was due,
    against the 0.05 s of the quickest, so it is dropped."""
    played: list[bytes] = []
    arrivals = iter([100.05, 101.05, 102.06, 105.0])
    state = sit.Cues(lambda: Tail(["ssh"], cue_lines(due=100.0)), played.append, io.StringIO(),
                     wall=lambda: next(arrivals))
    deadline = time.monotonic() + 5
    while state.played + state.late < 4 and time.monotonic() < deadline:
        time.sleep(0.01)
    state.stop()
    assert played == [sit.SOUNDS["count"]] * 3 and state.late == 1


def test_the_clocks_need_not_agree():
    """With the Pi's clock 40 s behind the laptop's, every cue is on time."""
    played: list[bytes] = []
    arrivals = iter([140.05, 141.06, 142.05, 143.07])
    state = sit.Cues(lambda: Tail(["ssh"], cue_lines(due=100.0)), played.append, io.StringIO(),
                     wall=lambda: next(arrivals))
    deadline = time.monotonic() + 5
    while state.played < 4 and time.monotonic() < deadline:
        time.sleep(0.01)
    state.stop()
    assert state.played == 4 and state.late == 0


def test_a_failed_tone_is_said_at_once_and_the_cues_go_on():
    played: list[bytes] = []
    failures = []

    def flaky(wav):
        if not failures:
            failures.append(1)
            raise RuntimeError("Failed to play sound")
        played.append(wav)

    err = io.StringIO()
    state = sit.Cues(lambda: Tail(["ssh"], cue_lines()), flaky, err, wall=lambda: 0.0)
    deadline = time.monotonic() + 5
    while state.played + state.failed < 4 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert "a tone failed to play (RuntimeError: Failed to play sound); the cues go on" in err.getvalue()
    state.stop()
    assert state.failed == 1 and state.played == 3 and played[-1] == sit.SOUNDS["now"]


def test_a_cue_connection_that_ends_is_started_again_with_a_warning():
    """The first connection gives one cue and ends while the prompter runs:
    the warning sounds, it is said on the terminal, and a second connection
    on the same file brings the rest."""
    played: list[bytes] = []
    first, rest = cue_lines()[:1], cue_lines()[1:]
    ssh = Ssh(tails=[(first, True), (rest, False)],
              done=lambda: played.count(sit.SOUNDS["count"]) + played.count(sit.SOUNDS["now"]) == 4)
    code, out, err = sitting(ssh, played, wall=lambda: 0.0)
    assert code == 0 and len(ssh.tail_procs) == 2 and ssh.tail_procs[0].args == ssh.tail_procs[1].args
    assert played == [sit.SOUNDS["count"], sit.SOUNDS["warning"]] + [sit.SOUNDS["count"]] * 2 + [sit.SOUNDS["now"]]
    assert "the cue connection ended (ssh exit 255); cues were lost, starting it again" in err
    assert "the cue connection started again 1 time(s)" in out


def test_a_cue_connection_that_keeps_ending_is_given_up_with_a_warning():
    played: list[bytes] = []
    ssh = Ssh(tails=[], done=lambda: played.count(sit.SOUNDS["warning"]) == sit.RESTARTS + 1)
    code, out, err = sitting(ssh, played, wall=lambda: 0.0)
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
    assert sit.main(["--test-tone"]) == 0 and len(played) == 4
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
        "Move to room A, about 3 metres, facing the robot. Type the distance in metres, then press Enter."
    assert sit.spoken("count 3 f 1 0 due=1") is None and sit.spoken("") is None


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


def say_line(text, due, ahead=5.0, kind="one_breath"):
    return (f"say f-1 1 0 due={due:.3f} until={due + ahead:.3f} "
            + record.cue_fields({"kind": kind, "delivery": "", "text": text}) + "\n")


def test_a_line_plays_then_the_ticks_after_it_then_now_and_ticks_under_it_are_passed_over():
    """A 2 s line from 100.0: the tick due at 102.0 falls under it (the line
    and its fade end after 102.0), the ticks at 103.0 and 104.0 and the NOW
    at 105.0 play."""
    clock = Clock(100.0)
    line = sit.shape(speech(2.0))
    lines = [say_line("hey emet, thank you", 100.0)]
    lines += [f"count {n} f-1 1 0 due={105.0 - n:.3f}\n" for n in (3, 2, 1)] + ["now f-1 1 0 due=105.000\n"]
    state, played, _err = speaking(lines, {"hey emet, thank you": line}, clock)
    wait_for(lambda: state.played + state.under_line + state.late >= 4)
    state.stop()
    assert played[0] == line and state.spoke == 1
    assert state.under_line == 1 and played[1:] == [sit.SOUNDS["count"]] * 2 + [sit.SOUNDS["now"]]


def test_a_line_that_would_run_past_its_now_is_cut_and_the_log_says_so():
    clock = Clock(100.0)
    long = sit.shape(speech(6.0))
    state, played, err = speaking([say_line("a long one", 100.0, ahead=5.0)], {"a long one": long}, clock)
    wait_for(lambda: state.spoke + state.failed >= 1)
    state.stop()
    (wav,) = played
    assert sit.wav_seconds(wav) <= 5.0 - sit.GUARD_S + 0.01 and state.cut == 1
    assert "f-1 prompt 1: its line is 6.1 s" in err.getvalue() and "the screen shows it whole" in err.getvalue()
    _rate, x = frames(wav)
    assert abs(x[-1]) < 0.01 * 32767  # faded, so the cut makes no click


def test_a_line_with_no_room_left_or_no_voice_is_shown_only():
    clock = Clock(104.8)  # the say cue arrives 4.8 s after it was written, its NOW 0.2 s away
    state, played, err = speaking([f"count 3 f-1 1 0 due=104.750\n", say_line("x", 100.0), say_line("y", 104.8)],
                                  {"x": speech(1.0)}, clock)
    wait_for(lambda: state.unspoken >= 2)
    state.stop()
    assert played == [sit.SOUNDS["count"]] and state.unspoken == 2
    assert "too little for its line" in err.getvalue() and "no voice for f-1 prompt 1 ('y')" in err.getvalue()


def test_without_voices_the_spoken_cues_are_passed_over_as_before():
    clock = Clock(100.0)
    state, played, _err = speaking([say_line("x", 100.0), "now f-1 1 0 due=100.000\n"], None, clock)
    wait_for(lambda: state.played >= 1)
    state.stop()
    assert played == [sit.SOUNDS["now"]] and "line(s) spoken" not in state.summary()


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
    played, slept = [], []
    line = speech(0.5)
    sit.test_tone(played.append, sleep=slept.append, out=io.StringIO(), line=line)
    assert played == [line] + [sit.SOUNDS["count"]] * 3 + [sit.SOUNDS["now"]]
