"""`emet-listen`, driven the way a person drives it.

Offline, like the rest of the suite: a wav file for a microphone, the mock
detector for pocketsphinx, and a sink that discards. The manifest and soul
loaders are stubbed so the loop can be exercised without a full document,
which the session tests already cover from the other side.

The case that matters is the interrupted one. A microphone never ends, so
Ctrl-C is how every live run finishes, and `asyncio.run` delivers Ctrl-C as a
cancellation of the running task. A run that dropped its numbers at that point
would make the ten-minute live soak in the 0.3 criteria unreportable.
"""

from __future__ import annotations

import argparse
import asyncio
import re
import subprocess
import sys
import wave
from pathlib import Path

import pytest

from emet_sdk.types import Transcript

from emet_engine import board, cli
from emet_engine.session import ListenSession

PHRASE = "hey emet"
FRAME = 1280  # samples per frame at 16 kHz, 80 ms

#: `git status --porcelain=v2 --branch` in a tree that matches its commit.
COMMIT = "eb55748541483e9769610526bbaa21bfbe439f0b"
CLEAN = f"# branch.oid {COMMIT}\n# branch.head master\n"

#: The shape of the identity line, as a body runner would read it.
IDENTITY = re.compile(
    r"^(emet-listen|emet-talk): emet-sdk (\S+), emet-hal (\S+), emet-providers (\S+), emet-engine (\S+); "
    r"revision (?:([0-9a-f]{12}), working tree (matches|differs)|unknown: (.+))$"
)

REAL_RUN_GIT = cli._run_git


def git_says(stdout: str = CLEAN, code: int = 0, stderr: str = "", calls: list | None = None):
    def run(args, directory):
        if calls is not None:
            calls.append((list(args), directory))
        if isinstance(stdout, BaseException):
            raise stdout
        return subprocess.CompletedProcess(["git", *args], code, stdout, stderr)

    return run


@pytest.fixture(autouse=True)
def no_real_board_or_git(monkeypatch):
    """No test reads this machine's board or asks its git. Every run here
    sees a tree that matches its commit and a board with neither reader,
    which is Windows' footer, unless the test says otherwise."""
    monkeypatch.setattr(cli, "_run_git", git_says())
    monkeypatch.setattr(board, "find_vcgencmd", lambda: None)
    monkeypatch.setattr(board, "load_average", lambda: None)


def on_the_body(monkeypatch, *, temps=("49.9", "51.2"), flags=("0x0", "0x0"), loads=((0.07, 0.06, 0.05), (0.35, 0.12, 0.08))):
    """The board readers of a Raspberry Pi, giving one reading at boot and
    one at the footer. Returns the phase of the run each reading was taken
    in: `boot` before the session starts, `running` after, `footer` once
    the footer is printing. Values handed out in order cannot tell two
    footer readings from one at boot and one at the footer; the phases can.
    """
    taken: dict[str, list[str]] = {"phases": []}
    phase = {"now": "boot"}
    printed = iter([f"temp={temps[0]}'C\n", f"throttled={flags[0]}\n", f"temp={temps[1]}'C\n", f"throttled={flags[1]}\n"])
    load = iter(loads)

    def load_average():
        taken["phases"].append(phase["now"])
        return next(load)

    real_start, real_footer = ListenSession.start, cli.print_run_footer

    async def start(self):
        phase["now"] = "running"
        await real_start(self)

    def footer(*a, **kw):
        phase["now"] = "footer"
        return real_footer(*a, **kw)

    monkeypatch.setattr(ListenSession, "start", start)
    monkeypatch.setattr(cli, "print_run_footer", footer)
    monkeypatch.setattr(board, "find_vcgencmd", lambda: lambda command: next(printed))
    monkeypatch.setattr(board, "load_average", load_average)
    return taken


def write_wav(path: Path, pcm: bytes) -> str:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(pcm)
    return str(path)


def silence(frames: int) -> bytes:
    return bytes(2 * frames)


def saying(times: int) -> bytes:
    """Frames whose bytes spell the phrase, which is what the mock hears.

    Four seconds of silence after each phrase: the endpointer waits a 2.5 s
    lead-in for speech before it gives up on a wake, and the next phrase must
    arrive after that, or it is swallowed by the turn still in progress.
    """
    return (silence(FRAME) + PHRASE.encode() + silence(FRAME * 50)) * times


def body(path: str) -> dict:
    return {
        "audio": {
            "input": {"source": "wav", "device": "file", "params": {"path": path}},
            "output": {"sink": "null", "device": "none"},
            "wake": {"engine": "mock", "params": {}},
        }
    }


def soul(chat: dict | None = None, **stt) -> dict:
    doc = {"identity": {"name": "Emet", "wake_word": PHRASE}}
    models: dict = {}
    if stt:
        models["stt"] = stt
    if chat is not None:
        models["chat"] = chat
    if models:
        doc["models"] = models
    return doc


def stub_loaders(monkeypatch, manifest: dict, soul_doc: dict) -> None:
    monkeypatch.setattr(
        cli, "_load", lambda path, kind, registry: manifest if kind == "manifest" else soul_doc
    )


def args(**overrides) -> argparse.Namespace:
    base = {
        "manifest": "body.yaml",
        "soul": "soul.yaml",
        "replay": None,
        "echo": False,
        "stats": True,
        "transcribe": False,
        "reply": False,
        "speak": False,
        "keys": None,
        "chains": None,
        "state": None,
        "explain": False,
        "events": None,
    }
    base.update(overrides)
    return argparse.Namespace(**base)


def test_a_finished_replay_reports(tmp_path, monkeypatch, capsys):
    wav = write_wav(tmp_path / "three.wav", saying(3))
    stub_loaders(monkeypatch, body(wav), soul())

    rc = asyncio.run(cli._run(args()))

    out = capsys.readouterr().out
    assert rc == 0
    assert "source ended. heard it 3 time(s)." in out
    assert "realtime" in out and "verdict" in out


def test_an_interrupted_live_run_still_reports(tmp_path, monkeypatch, capsys):
    """Cancel the task after the first turn, as `asyncio.run` does on SIGINT.

    A real microphone blocks between frames, so the cancellation lands at an
    await inside the loop. A file never blocks, so the stand-in yields to the
    event loop once after cancelling, which is where the cancellation is
    delivered. The run must still print what it measured, and exit cleanly.
    """
    wav = write_wav(tmp_path / "long.wav", saying(3))
    stub_loaders(monkeypatch, body(wav), soul())

    real_turns = ListenSession.turns

    async def turns_then_ctrl_c(self):
        async for turn in real_turns(self):
            yield turn
            task = asyncio.current_task()
            assert task is not None
            task.cancel()
            await asyncio.sleep(0)

    monkeypatch.setattr(ListenSession, "turns", turns_then_ctrl_c)

    rc = asyncio.run(cli._run(args()))

    out = capsys.readouterr().out
    assert rc == 0
    assert "stopped. heard it 1 time(s)." in out
    assert "source ended" not in out
    assert "realtime" in out and "verdict" in out


def loud(amplitude: int = 4000) -> bytes:
    from array import array

    return array("h", [amplitude, -amplitude] * (FRAME // 2)).tobytes()


def test_frames_dropped_during_echo_are_explained_not_blamed(tmp_path, monkeypatch, capsys):
    """The loop does not read the microphone while it plays audio back, so an
    echo run always drops frames during playback. Calling that "not keeping
    up" would be wrong; the reference body's first echo run said so."""
    pcm = silence(FRAME) + PHRASE.encode() + silence(FRAME - len(PHRASE) // 2) + loud() * 5 + silence(FRAME * 20)
    stub_loaders(monkeypatch, body(write_wav(tmp_path / "e.wav", pcm)), soul())
    lost = {"frames": 0}
    monkeypatch.setattr(ListenSession, "dropped", property(lambda self: lost["frames"]))
    real_say = ListenSession.say

    async def say_while_the_queue_overflows(self, pcm):
        real_play = self._sink.play

        async def play(chunk):
            lost["frames"] += 32  # the capture queue overflowing behind the playback
            await real_play(chunk)

        self._sink.play = play
        try:
            await real_say(self, pcm)
        finally:
            self._sink.play = real_play

    monkeypatch.setattr(ListenSession, "say", say_while_the_queue_overflows)

    rc = asyncio.run(cli._run(args(echo=True)))
    out = capsys.readouterr().out
    assert rc == 0
    assert "played it back" in out
    assert "32 frame(s) were dropped while the robot was speaking" in out
    assert "not keeping up" not in out


def test_frames_dropped_while_listening_are_a_warning(tmp_path, monkeypatch, capsys):
    wav = write_wav(tmp_path / "w.wav", saying(1))
    stub_loaders(monkeypatch, body(wav), soul())
    monkeypatch.setattr(ListenSession, "dropped", property(lambda self: 32))

    asyncio.run(cli._run(args()))
    assert "not keeping up" in capsys.readouterr().out


# ------------------------------------------------------------- --transcribe


def spoken(*words: bytes) -> bytes:
    """A turn: the phrase, then frames that spell words, then silence.

    The mock transcriber reads a frame's leading text; the energy detector
    hears those same bytes as loud, so the endpointer captures them as speech
    and closes the turn on the silence after.
    """
    def frame(payload: bytes = b"") -> bytes:
        return payload + bytes(2 * FRAME - len(payload))

    return frame() + frame(PHRASE.encode()) + b"".join(frame(w) for w in words) + frame() * 20


def test_transcribe_prints_partials_as_they_arrive_and_then_what_was_said(
    tmp_path, monkeypatch, capsys
):
    wav = write_wav(tmp_path / "said.wav", spoken(b"what", b"time", b"is it"))
    stub_loaders(monkeypatch, body(wav), soul(provider="mock"))

    rc = asyncio.run(cli._run(args(transcribe=True)))

    out = capsys.readouterr().out
    assert rc == 0
    assert "  stt      mock (streaming)" in out
    assert "    hearing 'what time'" in out
    assert "    said 'what time is it'" in out
    assert "stt final" in out, "the time to the final transcript is part of --stats"
    # The wake prints when it is heard, before the words that follow it.
    assert out.index("heard 'hey emet'") < out.index("hearing 'what'")


def handing_over(tmp_path, name: str) -> dict:
    """A body whose wake engine fires a frame after the phrase, so the frame
    it fired on goes to the transcriber with the name; two turns, one whose
    handover ends on the name falling quiet and one whose words fill it."""
    def frame(payload: bytes = b"") -> bytes:
        return payload + bytes(2 * FRAME - len(payload))

    from array import array

    fading = array("h", [8000, -8000] * 240).tobytes() + array("h", [50, -50] * 400).tobytes()

    # 2.4 s of silence after each turn: past the 1.8 s of a turn the trailing
    # clause extends, so the second phrase always starts a turn of its own.
    def turn(handed: bytes, word: bytes) -> bytes:
        return frame() + frame(PHRASE.encode()) + handed + frame(word) + frame(b"x") + frame() * 30

    pcm = turn(fading, b"what") + turn(b"what".ljust(2 * FRAME, b" "), b"time")
    manifest = body(write_wav(tmp_path / name, pcm))
    manifest["audio"]["wake"]["params"] = {"lag_frames": 1}
    return manifest


def test_stats_prints_each_handover_under_its_wake(tmp_path, monkeypatch, capsys):
    """Under `--stats`, a line under each wake that handed audio over: 30 ms
    of the name written as silence in the first, none in the second, as the
    footer counts them."""
    stub_loaders(monkeypatch, handing_over(tmp_path, "h.wav"), soul(provider="mock"))

    assert asyncio.run(cli._run(args(transcribe=True))) == 0

    rows = capsys.readouterr().out.splitlines()
    under = [rows[i + 1] for i, row in enumerate(rows) if row.startswith("  heard 'hey emet'")]
    assert under == [
        "    lag 80 ms, name cut 30 ms, level stop alone 30 ms",
        "    lag 80 ms, name cut 0 ms, level stop alone 0 ms",
    ]
    assert any(row.startswith("  name cut      1 of 2 handover(s)") for row in rows)


def test_without_stats_there_is_no_line_under_a_wake(tmp_path, monkeypatch, capsys):
    stub_loaders(monkeypatch, handing_over(tmp_path, "q.wav"), soul(provider="mock"))

    asyncio.run(cli._run(args(transcribe=True, stats=False)))

    assert "    lag " not in capsys.readouterr().out


def test_a_replay_prints_the_same_lines_under_its_wakes_every_time(tmp_path, monkeypatch, capsys):
    """Every figure on the line is audio, never wall time, so two replays of
    one recording print the same line under each wake."""
    import re

    stub_loaders(monkeypatch, handing_over(tmp_path, "r.wav"), soul(provider="mock"))
    runs = []
    for _ in range(2):
        asyncio.run(cli._run(args(transcribe=True)))
        runs.append([row for row in capsys.readouterr().out.splitlines() if row.startswith("    lag ")])
    assert runs[0] == runs[1] and len(runs[0]) == 2
    assert all(re.fullmatch(r"    lag \d+ ms, name cut \d+ ms, level stop alone \d+ ms", row) for row in runs[0])


def test_a_tail_cut_short_prints_the_same_line_on_every_replay(tmp_path, monkeypatch, capsys):
    """The fourth figure, how much of a tail cut short was handed over, is
    printed only for such a tail, and it is audio too: a 720 ms lag, past
    `MAX_WAKE_LAG_MS`, prints the same line on every replay."""
    manifest = body(write_wav(tmp_path / "late.wav", spoken(*[b"what"] * 9)))
    manifest["audio"]["wake"]["params"] = {"lag_frames": 9}
    stub_loaders(monkeypatch, manifest, soul(provider="mock"))
    runs = []
    for _ in range(2):
        asyncio.run(cli._run(args(transcribe=True)))
        runs.append([row for row in capsys.readouterr().out.splitlines() if row.startswith("    lag ")])
    assert runs[0] == runs[1] == [
        "    lag 720 ms, name cut 0 ms, level stop alone 0 ms; the last 640 ms handed over as heard"
    ]


def test_without_the_flag_nothing_is_transcribed(tmp_path, monkeypatch, capsys):
    wav = write_wav(tmp_path / "quiet.wav", spoken(b"what", b"time"))
    stub_loaders(monkeypatch, body(wav), soul(provider="mock"))

    asyncio.run(cli._run(args()))

    out = capsys.readouterr().out
    assert "said" not in out and "hearing" not in out and "stt" not in out


def test_transcribe_with_no_provider_configured_says_which_field_to_set(
    tmp_path, monkeypatch, capsys
):
    wav = write_wav(tmp_path / "none.wav", saying(1))
    stub_loaders(monkeypatch, body(wav), soul())

    rc = cli.main(["body.yaml", "soul.yaml", "--transcribe"])

    err = capsys.readouterr().err
    assert rc == 1
    assert "models.stt.provider" in err
    assert "in the body" in err


def test_transcribe_with_an_uninstalled_provider_is_a_missing_plugin(
    tmp_path, monkeypatch, capsys
):
    """A provider nobody has packaged has to be the plain missing-plugin
    message, not a stack trace."""
    wav = write_wav(tmp_path / "dg.wav", saying(1))
    stub_loaders(monkeypatch, body(wav), soul(provider="whisper", key_env="EMET_OPENAI_KEY"))

    rc = cli.main(["body.yaml", "soul.yaml", "--transcribe"])

    err = capsys.readouterr().err
    assert rc == 1
    assert "whisper" in err and "missing_plugin" in err


def test_transcribe_with_the_reference_provider_and_no_key_names_the_variable(
    tmp_path, monkeypatch, capsys
):
    """The reference soul names deepgram. Without the key, the run must stop
    before any network is touched and say which variable to export."""
    monkeypatch.delenv("EMET_DEEPGRAM_KEY", raising=False)
    wav = write_wav(tmp_path / "nokey.wav", saying(1))
    stub_loaders(monkeypatch, body(wav), soul(provider="deepgram", key_env="EMET_DEEPGRAM_KEY"))

    rc = cli.main(["body.yaml", "soul.yaml", "--transcribe"])

    err = capsys.readouterr().err
    assert rc == 1
    assert "EMET_DEEPGRAM_KEY" in err
    assert "will not run" in err


def test_a_false_wake_under_transcribe_reports_an_empty_final(tmp_path, monkeypatch, capsys):
    wav = write_wav(tmp_path / "false.wav", saying(1))
    stub_loaders(monkeypatch, body(wav), soul(provider="mock"))

    rc = asyncio.run(cli._run(args(transcribe=True)))

    out = capsys.readouterr().out
    assert rc == 0
    assert "probably a false wake" in out
    assert "said nothing the provider could make out" in out


# ------------------------------------------------------------------ --reply


def test_reply_prints_the_answer_as_it_streams_and_implies_transcribe(tmp_path, monkeypatch, capsys):
    wav = write_wav(tmp_path / "r.wav", spoken(b"what", b"time", b"is it"))
    stub_loaders(monkeypatch, body(wav), soul(provider="mock", chat={"provider": "mock"}))

    rc = asyncio.run(cli._run(args(reply=True)))

    out = capsys.readouterr().out
    assert rc == 0
    assert "  stt      mock (streaming)" in out, "--reply implies --transcribe"
    assert "  llm      mock" in out
    assert "    said 'what time is it'" in out
    assert "    reply: You said: what time is it" in out
    assert "llm first" in out and "llm done" in out


def test_reply_with_no_language_model_configured_names_the_field(tmp_path, monkeypatch, capsys):
    wav = write_wav(tmp_path / "n.wav", saying(1))
    stub_loaders(monkeypatch, body(wav), soul(provider="mock"))

    rc = cli.main(["body.yaml", "soul.yaml", "--reply"])

    err = capsys.readouterr().err
    assert rc == 1
    assert "models.chat.provider" in err


def test_reply_with_the_reference_provider_and_no_key_names_the_variable(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("EMET_OPENAI_KEY", raising=False)
    wav = write_wav(tmp_path / "k.wav", saying(1))
    stub_loaders(
        monkeypatch,
        body(wav),
        soul(provider="mock", chat={"provider": "openai", "key_env": "EMET_OPENAI_KEY"}),
    )

    rc = cli.main(["body.yaml", "soul.yaml", "--reply"])

    err = capsys.readouterr().err
    assert rc == 1
    assert "EMET_OPENAI_KEY" in err and "will not run" in err


def test_a_false_wake_gets_no_reply(tmp_path, monkeypatch, capsys):
    wav = write_wav(tmp_path / "f.wav", saying(1))
    stub_loaders(monkeypatch, body(wav), soul(provider="mock", chat={"provider": "mock"}))

    asyncio.run(cli._run(args(reply=True)))

    out = capsys.readouterr().out
    assert "said nothing the provider could make out" in out
    assert "reply:" not in out


# ------------------------------------------------------------------ --keys


def test_keys_are_read_from_a_file_before_the_providers_start(tmp_path, monkeypatch, capsys):
    """The BYOK noun is a key file, loaded once, with its names printed and its values never shown."""
    monkeypatch.delenv("EMET_TEST_KEY", raising=False)
    keys = tmp_path / "keys.env"
    keys.write_text("EMET_TEST_KEY=hunter2\n", encoding="utf-8")
    wav = write_wav(tmp_path / "k.wav", saying(1))
    stub_loaders(monkeypatch, body(wav), soul())

    rc = cli.main(["body.yaml", "soul.yaml", "--keys", str(keys)])

    out = capsys.readouterr().out
    assert rc == 0
    assert f"  keys     EMET_TEST_KEY from {keys}" in out
    assert "hunter2" not in out
    import os

    assert os.environ["EMET_TEST_KEY"] == "hunter2"


def test_the_suite_never_sees_a_developers_keys_file():
    """The guard in conftest.py. Without it, a laptop holding real keys turns
    every 'no key' test into a live call to a vendor."""
    from emet_engine import keys

    assert keys.default_paths() == []


def test_a_missing_keys_file_stops_the_run_with_its_path(tmp_path, monkeypatch, capsys):
    wav = write_wav(tmp_path / "m.wav", saying(1))
    stub_loaders(monkeypatch, body(wav), soul())

    rc = cli.main(["body.yaml", "soul.yaml", "--keys", str(tmp_path / "absent.env")])

    err = capsys.readouterr().err
    assert rc == 1
    assert "absent.env" in err and "no keys file" in err


def test_without_keys_and_without_default_files_the_header_says_nothing_about_keys(
    tmp_path, monkeypatch, capsys
):
    from emet_engine import keys as keys_module

    monkeypatch.setattr(keys_module, "default_paths", lambda: [tmp_path / "none.env"])
    monkeypatch.delenv("EMET_KEYS", raising=False)
    wav = write_wav(tmp_path / "q.wav", saying(1))
    stub_loaders(monkeypatch, body(wav), soul())

    asyncio.run(cli._run(args(keys=None)))

    assert "  keys " not in capsys.readouterr().out


# ------------------------------------------------------------------ --speak


def talking_soul() -> dict:
    return soul(provider="mock", chat={"provider": "mock"}) | {"models": {"stt": {"provider": "mock"}, "chat": {"provider": "mock"}, "tts": {"provider": "mock"}}}


def test_speak_says_the_reply_and_implies_reply_and_transcribe(tmp_path, monkeypatch, capsys):
    wav = write_wav(tmp_path / "s.wav", spoken(b"what", b"time", b"is it"))
    stub_loaders(monkeypatch, body(wav), talking_soul())

    rc = asyncio.run(cli._run(args(speak=True)))

    out = capsys.readouterr().out
    assert rc == 0
    assert "  stt      mock (streaming)" in out
    assert "  llm      mock" in out
    assert "  voice    mock (16000 Hz)" in out
    assert "    reply: You said: what time is it" in out
    assert "    spoke 1 sentence(s)" in out
    assert "voice first" in out and "voice done" in out


def test_speak_writes_what_was_said_through_the_wav_sink(tmp_path, monkeypatch, capsys):
    """The whole 0.4 path runs on a laptop, through wake, words, reply, voice and sink."""
    wav = write_wav(tmp_path / "w.wav", spoken(b"hello", b"there"))
    manifest = body(wav)
    out = str(tmp_path / "said.wav")
    manifest["audio"]["output"] = {"sink": "wav", "device": "none", "params": {"path": out}}
    stub_loaders(monkeypatch, manifest, talking_soul())

    rc = asyncio.run(cli._run(args(speak=True)))
    assert rc == 0
    from emet_providers.mock import read_back

    with wave.open(out, "rb") as w:
        assert w.getframerate() == 16000
        assert read_back(w.readframes(w.getnframes())) == "You said: hello there"


def test_a_lost_sentence_is_printed_with_its_reason(tmp_path, monkeypatch, capsys):
    wav = write_wav(tmp_path / "l.wav", spoken(b"hello", b"there"))
    manifest = body(wav)
    manifest["models"] = {
        "chat": {"provider": "mock", "params": {"reply": "Fine. The POISON word. Fine again."}},
        "tts": {"provider": "mock", "params": {"fail_on": "POISON"}},
    }
    stub_loaders(monkeypatch, manifest, talking_soul())

    asyncio.run(cli._run(args(speak=True)))

    out = capsys.readouterr().out
    assert "    spoke 2 sentence(s)" in out
    assert "the voice could not say 'The POISON word.'" in out


def test_the_sentence_count_leaves_out_a_filler_for_a_tag(tmp_path, monkeypatch, capsys):
    wav = write_wav(tmp_path / "f.wav", spoken(b"hello", b"there"))
    manifest = body(wav)
    manifest["models"] = {"chat": {"provider": "mock", "params": {"reply": "[express.curiosity] Well. That is odd."}}}
    stub_loaders(monkeypatch, manifest, talking_soul())

    asyncio.run(cli._run(args(speak=True)))

    out = capsys.readouterr().out
    assert "    reply: Well. That is odd." in out
    assert "    spoke 2 sentence(s)" in out


def test_speak_with_no_voice_configured_names_the_field(tmp_path, monkeypatch, capsys):
    wav = write_wav(tmp_path / "n.wav", saying(1))
    stub_loaders(monkeypatch, body(wav), soul(provider="mock", chat={"provider": "mock"}))

    rc = cli.main(["body.yaml", "soul.yaml", "--speak"])

    err = capsys.readouterr().err
    assert rc == 1
    assert "models.tts.provider" in err


def test_speak_with_the_reference_voice_and_nothing_installed_says_what_to_do(tmp_path, monkeypatch, capsys):
    """The reference soul names piper. Without the extra, or without the
    voice model, the run must stop before the microphone opens and say
    which command fixes it."""
    import sys

    monkeypatch.setitem(sys.modules, "piper", None)
    wav = write_wav(tmp_path / "p.wav", saying(1))
    doc = talking_soul()
    doc["models"]["tts"] = {"provider": "piper", "model": "en_US-ljspeech-medium"}
    stub_loaders(monkeypatch, body(wav), doc)

    rc = cli.main(["body.yaml", "soul.yaml", "--speak"])

    err = capsys.readouterr().err
    assert rc == 1
    assert "will not run" in err and "emet-providers[piper]" in err


def test_speak_with_the_cloud_voice_and_no_key_names_the_variable(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("EMET_DEEPGRAM_KEY", raising=False)
    wav = write_wav(tmp_path / "k.wav", saying(1))
    doc = talking_soul()
    doc["models"]["tts"] = {"provider": "deepgram", "key_env": "EMET_DEEPGRAM_KEY"}
    stub_loaders(monkeypatch, body(wav), doc)

    rc = cli.main(["body.yaml", "soul.yaml", "--speak"])

    err = capsys.readouterr().err
    assert rc == 1
    assert "EMET_DEEPGRAM_KEY" in err and "will not run" in err


def test_echo_and_speak_exclude_each_other(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["body.yaml", "soul.yaml", "--echo", "--speak"])
    assert exc.value.code == 2
    assert "not allowed with" in capsys.readouterr().err


def test_a_false_wake_is_not_spoken_to(tmp_path, monkeypatch, capsys):
    wav = write_wav(tmp_path / "f.wav", saying(1))
    stub_loaders(monkeypatch, body(wav), talking_soul())

    asyncio.run(cli._run(args(speak=True)))

    out = capsys.readouterr().out
    # Neither note: the per-turn line under --stats says the turn was silent.
    assert not re.search(r"(?m)^    spoke", out) and "reply:" not in out
    assert "    turn gap - (nothing was spoken)" in out


def footer_session(**overrides):
    fields = {"source_name": "wav", "dropped": 0, "underflows": 0, "starved": 0}
    fields.update(overrides)
    return type("Session", (), {**fields, "warm_start_hint": lambda self: None})()


def test_the_footer_reports_late_callbacks_and_a_voice_that_fell_behind(capsys):
    """Two silences with different causes, and the footer used to blame one
    counter for both. PortAudio reports a late callback when this process
    missed the card's deadline. It reports nothing at all when the queue ran
    dry, because it was served on time with silence, so the engine counts
    that itself."""
    cli.print_run_footer(footer_session(underflows=3, starved=7), stats=False)

    out = capsys.readouterr().out
    assert "fell behind real time 7 time(s)" in out and "inside a word" in out
    assert "3 late callback(s)" in out


def test_a_clean_run_says_nothing_about_either(capsys):
    cli.print_run_footer(footer_session(), stats=False)

    out = capsys.readouterr().out
    assert "late callback" not in out and "fell behind" not in out
    assert "dropped" not in out


def test_wakes_in_the_tail_of_its_own_voice_are_reported(capsys):
    """So a run on the body shows the tail rule at work."""
    cli.print_run_footer(footer_session(own_voice_wakes=2), stats=False)
    assert "2 wake(s) were ignored because the phrase ended in the tail" in capsys.readouterr().out

    cli.print_run_footer(footer_session(), stats=False)
    assert "tail" not in capsys.readouterr().out


def test_frames_dropped_waiting_for_the_words_are_explained_without_a_reply(capsys):
    """`emet-listen --transcribe` waits for every final and was never counted
    busy by its flags, so a five-second final read as the loop not keeping
    up. The session charges those frames as it loses them; the footer reads
    the charge."""
    from types import SimpleNamespace

    cli.print_run_footer(footer_session(dropped=37, stats=SimpleNamespace(dropped_busy=37)), stats=False)

    out = capsys.readouterr().out
    assert "37 frame(s) were dropped while the robot was speaking, thinking or waiting for the words" in out
    assert "not keeping up" not in out


def test_a_run_that_lost_frames_both_ways_says_both(capsys):
    from types import SimpleNamespace

    cli.print_run_footer(footer_session(dropped=40, stats=SimpleNamespace(dropped_busy=37)), stats=False)

    out = capsys.readouterr().out
    assert "37 frame(s) were dropped while the robot was speaking" in out
    assert "3 frame(s) were dropped while it was listening" in out and "not keeping up" in out


def test_on_a_terminal_the_caption_is_redrawn_in_place(capsys):
    """Each whole-text partial replaces the line, which is what they were for."""
    import io

    screen = io.StringIO()
    caption = cli.Caption(screen, tty=True)
    for text in ("what", "what time", "what time is it"):
        caption.show(Transcript(text=text))
    caption.close()
    drawn = screen.getvalue()
    assert drawn.count("\r") == 3 and drawn.count("\n") == 1, "one line, drawn three times"
    assert drawn.split("\r")[-1] == "    hearing 'what time is it'\n"


def test_a_shorter_partial_blanks_what_the_longer_one_left_behind():
    import io

    screen = io.StringIO()
    caption = cli.Caption(screen, tty=True)
    caption.show(Transcript(text="what time is it"))
    caption.show(Transcript(text="what"))
    last = screen.getvalue().split("\r")[-1]
    assert last.rstrip() == "    hearing 'what'" and len(last) == len("    hearing 'what time is it'")


def test_written_to_a_file_each_partial_keeps_its_own_line():
    import io

    log = io.StringIO()
    caption = cli.Caption(log, tty=False)
    caption.show(Transcript(text="what"))
    caption.show(Transcript(text="what time"))
    caption.close()
    assert log.getvalue() == "    hearing 'what'\n    hearing 'what time'\n"


def test_the_header_names_the_body_and_the_state_file(tmp_path, monkeypatch, capsys):
    wav = write_wav(tmp_path / "h.wav", saying(1))
    manifest = body(wav)
    manifest["body"] = {"id": "cli_body", "name": "a laptop pretending"}
    stub_loaders(monkeypatch, manifest, soul())

    asyncio.run(cli._run(args()))

    out = capsys.readouterr().out
    assert "  body     a laptop pretending (cli_body)" in out
    assert "  chains   32 resolved at boot" in out
    assert "cli_body.json" in out
    assert "  self " not in out, "without a language model nobody reads the self-model"


def test_explain_without_a_language_model_prints_the_self_model(tmp_path, monkeypatch, capsys):
    wav = write_wav(tmp_path / "x.wav", saying(1))
    stub_loaders(monkeypatch, body(wav), soul())

    asyncio.run(cli._run(args(explain=True)))

    out = capsys.readouterr().out
    assert "SELF-MODEL" in out and "cannot come to you" in out


def test_a_run_that_learned_something_keeps_it_and_says_where(tmp_path, monkeypatch, capsys):
    """A live run keeps what the wake engine learned. The file here stands in
    for a microphone, so the session is told to carry as a live one would."""
    import functools

    wav = write_wav(tmp_path / "k.wav", saying(1))
    manifest = body(wav)
    manifest["body"] = {"id": "keeps"}
    manifest["audio"]["wake"]["params"] = {"carry_over": {"cmninit": "1,2,3"}}
    stub_loaders(monkeypatch, manifest, soul())
    monkeypatch.setattr(cli, "ListenSession", functools.partial(ListenSession, carry=True))
    path = tmp_path / "keeps.json"

    asyncio.run(cli._run(args(state=str(path))))

    out = capsys.readouterr().out
    assert f"state: kept wake.mock (cmninit) for the next boot on this body, in {path}" in out
    assert "put it under audio.wake.params.cmninit" not in out.lower()


def test_a_replay_carries_nothing_in_or_out(tmp_path, monkeypatch, capsys):
    """A replay reproduces a run exactly. The mean a live run left is not
    handed to the detector, and the mean the recording taught it is not
    kept as this body's: the recording is somebody's room, maybe this one's
    on another day, and replaying it twice has to give the same answer."""
    import json

    wav = write_wav(tmp_path / "r.wav", saying(1))
    manifest = body(wav)
    manifest["body"] = {"id": "replayed"}
    manifest["audio"]["wake"]["params"] = {"cmninit": "manual", "carry_over": {"cmninit": "from-the-recording"}}
    stub_loaders(monkeypatch, manifest, soul())
    path = tmp_path / "replayed.json"
    path.write_text(json.dumps({"state_version": "0.1", "body_id": "replayed", "carry": {"wake.mock": {"cmninit": "live"}}}), encoding="utf-8")
    seen: list[dict] = []
    real_start = ListenSession.start

    async def start(self):
        await real_start(self)
        seen.append(dict(self._wake.params))

    monkeypatch.setattr(ListenSession, "start", start)

    asyncio.run(cli._run(args(state=str(path), replay=wav)))

    out = capsys.readouterr().out
    assert seen[0]["cmninit"] == "manual", "the live mean was not handed to a replay"
    assert json.loads(path.read_text(encoding="utf-8"))["carry"] == {"wake.mock": {"cmninit": "live"}}
    assert "nothing carried in or out" in out and "state: kept" not in out


def test_transcribe_says_when_the_words_never_arrived(tmp_path, monkeypatch, capsys):
    """`emet-listen --transcribe` used to report a dead speech service as
    "said nothing the provider could make out", which is a sentence about
    the person when the fault is the network's."""
    wav = write_wav(tmp_path / "gone.wav", saying(1))
    stub_loaders(monkeypatch, body(wav), soul(provider="mock"))

    real_start = ListenSession.start

    async def start_then_cut_the_network(self):
        await real_start(self)

        async def finish():
            return Transcript(text="", final=True, error="OSError: name resolution failed")

        self._stt.finish = finish

    monkeypatch.setattr(ListenSession, "start", start_then_cut_the_network)

    rc = asyncio.run(cli._run(args(transcribe=True)))

    out = capsys.readouterr().out
    assert rc == 0
    assert "the words never arrived: OSError" in out
    assert "said nothing the provider could make out" not in out


@pytest.mark.skipif(sys.platform.startswith("win"), reason="Windows' event loop takes no signal handlers")
@pytest.mark.parametrize("name", ["SIGTERM", "SIGHUP"])
def test_sigterm_and_sighup_end_the_run_the_way_ctrl_c_does(name):
    """An SSH session that drops with the hotspot sends SIGHUP; `systemctl
    stop` sends SIGTERM. Either one cancels the run, so its footer is printed,
    what it learned is kept, and its parts are put to rest."""
    import os
    import signal

    async def run_until_signalled():
        cli.install_stop_signals()
        os.kill(os.getpid(), getattr(signal, name))
        try:
            await asyncio.sleep(5)
        except asyncio.CancelledError:
            return "cancelled"
        return "slept"

    assert asyncio.run(run_until_signalled()) == "cancelled"


@pytest.mark.skipif(sys.platform.startswith("win"), reason="Windows has no SIGHUP")
def test_a_run_started_under_nohup_outlives_the_hangup():
    """`nohup emet-talk ... &` asked for a run that survives the SSH session
    dropping with the hotspot. A hangup that was ignored stays ignored."""
    import os
    import signal

    async def run_through_a_hangup():
        cli.install_stop_signals()
        os.kill(os.getpid(), signal.SIGHUP)
        try:
            await asyncio.sleep(0.2)
        except asyncio.CancelledError:
            return "cancelled"
        return "slept"

    before = signal.signal(signal.SIGHUP, signal.SIG_IGN)
    try:
        assert asyncio.run(run_through_a_hangup()) == "slept"
    finally:
        signal.signal(signal.SIGHUP, before)


def test_a_cancel_during_boot_ends_the_run_the_way_ctrl_c_does(tmp_path, monkeypatch, capsys):
    """SIGTERM and SIGHUP cancel the task. One that lands while the body boots
    (a voice's preflight over a slow hotspot) used to escape `main()` as a
    traceback, where Ctrl-C at the same moment printed "stopped."."""
    wav = write_wav(tmp_path / "boot.wav", saying(1))
    stub_loaders(monkeypatch, body(wav), soul())
    stopped: list[bool] = []
    real_start, real_stop = ListenSession.start, ListenSession.stop

    async def start(self):
        await real_start(self)
        asyncio.current_task().cancel()
        await asyncio.sleep(0)

    async def stop(self):
        await real_stop(self)
        stopped.append(True)

    monkeypatch.setattr(ListenSession, "start", start)
    monkeypatch.setattr(ListenSession, "stop", stop)

    assert cli.main(["body.yaml", "soul.yaml"]) == 0
    assert capsys.readouterr().out.rstrip().endswith("stopped.")
    assert stopped == [True], "the parts were put to rest"


def test_a_replay_offers_no_mean_to_paste():
    """The header of a replay says nothing is carried in or out, and the
    footer used to go on to offer the recording's mean for the manifest."""
    replayed = type("Session", (), {
        "source_name": "wav", "dropped": 0, "underflows": 0, "starved": 0, "carry": False,
        "warm_start_hint": lambda self: "warm start: put it under audio.wake.params.cmninit",
    })()
    live = type(replayed)()
    live.carry = True
    import contextlib
    import io

    printed = []
    for session in (replayed, live):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli.print_run_footer(session, stats=False)
        printed.append(out.getvalue())
    assert "warm start" not in printed[0]
    assert "warm start" in printed[1], "a live run with nowhere to keep it is still asked"


def test_installing_the_stop_signals_is_harmless_where_there_are_none():
    async def install():
        cli.install_stop_signals()
        return "ok"

    assert asyncio.run(install()) == "ok"


def test_the_header_prints_the_speakers_own_latency_when_it_has_one(tmp_path, monkeypatch, capsys):
    wav = write_wav(tmp_path / "l.wav", saying(1))
    stub_loaders(monkeypatch, body(wav), soul())
    real_start = ListenSession.start

    async def start(self):
        await real_start(self)
        self._sink.stream_latency_s = 0.085

    monkeypatch.setattr(ListenSession, "start", start)
    asyncio.run(cli._run(args()))
    assert "  output   85 ms of stream latency, as the speaker reports it" in capsys.readouterr().out


def test_a_warning_from_the_state_file_is_printed_even_when_something_was_kept(tmp_path, monkeypatch, capsys):
    """One plugin carried something JSON cannot hold, another carried a plain
    value. The good one is kept and said to be kept; the bad one is not
    claimed, and the reason is printed."""
    import functools

    from emet_hal import mock

    wav = write_wav(tmp_path / "w.wav", saying(1))
    manifest = body(wav)
    manifest["body"] = {"id": "warns"}
    manifest["audio"]["wake"]["params"] = {"carry_over": {"cmninit": "1,2,3"}}
    manifest["capabilities"] = [{"id": "eyes", "type": "display", "role": "eyes", "driver": {"plugin": "emet_hal.mock"}}]
    stub_loaders(monkeypatch, manifest, soul())
    monkeypatch.setattr(mock.MockActuator, "carry_over", lambda self: {"blob": b"bytes"})
    monkeypatch.setattr(cli, "ListenSession", functools.partial(ListenSession, carry=True))

    asyncio.run(cli._run(args(state=str(tmp_path / "warns.json"))))

    out = capsys.readouterr().out
    assert "state: kept wake.mock (cmninit) for the next boot" in out
    assert "capability.eyes" not in out.split("state: kept", 1)[1].split("\n", 1)[0]
    assert "warning: capability.eyes gave a value that cannot be written down" in out


# ------------------------------------------------------- the identity line


def test_the_first_line_of_a_run_names_the_tree_that_ran(tmp_path, monkeypatch, capsys):
    """The body runner's record of which tree ran: the four versions and the
    revision, one line in a fixed shape, before anything else."""
    wav = write_wav(tmp_path / "id.wav", saying(1))
    stub_loaders(monkeypatch, body(wav), soul())
    monkeypatch.setattr(cli, "_version", lambda name: "0.5.5")

    asyncio.run(cli._run(args()))

    first = capsys.readouterr().out.splitlines()[0]
    assert first == (
        "emet-listen: emet-sdk 0.5.5, emet-hal 0.5.5, emet-providers 0.5.5, emet-engine 0.5.5; "
        "revision eb5574854148, working tree matches"
    )
    assert IDENTITY.match(first)


def test_a_boot_that_fails_still_names_its_tree(tmp_path, monkeypatch, capsys):
    """A manifest that cannot be read stops the boot; the line was printed
    before it, so the log says which tree failed."""
    assert cli.main([str(tmp_path / "missing.yaml"), str(tmp_path / "soul.yaml")]) == 1

    captured = capsys.readouterr()
    assert IDENTITY.match(captured.out.splitlines()[0])
    assert "could not read" in captured.err


@pytest.mark.parametrize(
    "stdout, code, stderr, expected",
    [
        (CLEAN, 0, "", "eb5574854148, working tree matches"),
        (CLEAN + "1 .M N... 100644 100644 100644 0123 0123 emet-engine/emet_engine/cli.py\n", 0, "",
         "eb5574854148, working tree differs"),
        (CLEAN + "? tools/bank/\n", 0, "", "eb5574854148, working tree differs"),
        ("# branch.oid (initial)\n# branch.head master\n", 0, "", "unknown: no commit yet"),
        ("", 128, "fatal: not a git repository (or any of the parent directories): .git\n", "unknown: not a git checkout"),
        ("", 129, "error: unknown option `no-ahead-behind'\n", "unknown: git exited 129"),
    ],
    ids=["clean", "a changed file", "an untracked file", "no commit", "not a checkout", "git fails"],
)
def test_the_revision_reads_git_status(monkeypatch, stdout, code, stderr, expected):
    monkeypatch.setattr(cli, "_run_git", git_says(stdout, code, stderr))
    assert cli.revision() == expected
    assert IDENTITY.match(cli.identity_line("emet-talk"))


def test_without_git_the_revision_is_unknown(monkeypatch):
    monkeypatch.setattr(cli, "_run_git", git_says(FileNotFoundError("git")))
    assert cli.revision() == "unknown: git not found"


def test_a_git_that_hangs_is_given_up(monkeypatch):
    monkeypatch.setattr(cli, "_run_git", git_says(subprocess.TimeoutExpired(["git"], cli.GIT_TIMEOUT_S)))
    assert cli.revision() == "unknown: git took longer than 2 s"


def test_an_installed_copy_never_asks_git(monkeypatch, tmp_path):
    """A wheel's copy sits under site-packages, inside whatever checkout its
    venv is in; git there would name a commit the copy was never built from."""
    calls: list = []
    monkeypatch.setattr(cli, "_run_git", git_says(calls=calls))
    for installed in (
        tmp_path / ".venv" / "lib" / "python3.13" / "site-packages" / "emet_engine",
        tmp_path / "usr" / "lib" / "python3" / "dist-packages" / "emet_engine",
    ):
        assert cli.revision(installed) == "unknown: installed, not a checkout"
    assert calls == []


def test_git_is_asked_once_with_a_time_limit_and_without_the_index_lock(monkeypatch, tmp_path):
    seen: list = []

    def run(argv, **kwargs):
        seen.append((argv, kwargs))
        return subprocess.CompletedProcess(argv, 0, CLEAN, "")

    monkeypatch.setattr(cli, "_run_git", REAL_RUN_GIT)
    monkeypatch.setattr(cli.subprocess, "run", run)

    assert cli.revision(tmp_path) == "eb5574854148, working tree matches"
    ((argv, kwargs),) = seen
    assert argv[:4] == ["git", "-C", str(tmp_path), "status"]
    assert "--porcelain=v2" in argv and "--untracked-files=normal" in argv and "--no-ahead-behind" in argv
    assert kwargs["timeout"] == cli.GIT_TIMEOUT_S and kwargs["stdin"] is subprocess.DEVNULL
    assert kwargs["env"]["GIT_OPTIONAL_LOCKS"] == "0" and kwargs["env"]["LC_ALL"] == "C"


def test_bytes_git_prints_that_are_not_utf8_never_stop_the_run(monkeypatch, tmp_path):
    """A branch named "Á" (UTF-8 C3 81, which Windows' cp1252 cannot read)
    and a lone 0xC1 (which UTF-8 cannot): decoded with the locale, the first
    gave a false "no commit yet" on Windows and the second stopped
    emet-listen before boot on the reference body (review, 2026-10-28).
    A Python child prints the bytes in git's place, through `_run_git`'s
    own arguments to `subprocess.run`, so the decoding tested is the real
    one and no git is run."""
    printed = (
        b"# branch.oid " + COMMIT.encode() + b"\n# branch.head "
        + "Á".encode("utf-8") + bytes([0xC1]) + b"\n"
    )
    child = f"import sys; sys.stdout.buffer.write(bytes({list(printed)}))"
    real_run = subprocess.run

    def as_git(argv, **kwargs):
        return real_run([sys.executable, "-c", child], **kwargs)

    monkeypatch.setattr(cli, "_run_git", REAL_RUN_GIT)
    monkeypatch.setattr(cli.subprocess, "run", as_git)

    assert cli.revision(tmp_path) == "eb5574854148, working tree matches"


@pytest.mark.parametrize(
    "failure, reason",
    [
        (PermissionError(13, "Permission denied"), "unknown: git could not run (PermissionError)"),
        (OSError(8, "Exec format error"), "unknown: git could not run (OSError)"),
        (subprocess.SubprocessError("broken pipe"), "unknown: git could not run (SubprocessError)"),
    ],
    ids=["not allowed", "will not start", "fails otherwise"],
)
def test_a_git_that_cannot_run_costs_the_revision_and_never_the_run(tmp_path, monkeypatch, capsys, failure, reason):
    monkeypatch.setattr(cli, "_run_git", git_says(failure))
    assert cli.revision() == reason

    wav = write_wav(tmp_path / "g.wav", saying(1))
    stub_loaders(monkeypatch, body(wav), soul())
    assert asyncio.run(cli._run(args())) == 0
    first = capsys.readouterr().out.splitlines()[0]
    assert first.endswith(f"; revision {reason}") and IDENTITY.match(first)


def test_the_identity_line_is_printed_before_discovery(monkeypatch, capsys):
    """Before discovery, so a body whose plugins will not load still names
    its tree: discovery here prints a line of its own and finds nothing."""

    class NothingInstalled:
        @staticmethod
        def discover():
            print("discovering")
            return {}

    monkeypatch.setattr(cli, "PluginRegistry", NothingInstalled)

    assert asyncio.run(cli._run(args())) == 2
    lines = capsys.readouterr().out.splitlines()
    assert IDENTITY.match(lines[0]) and lines[1] == "discovering"


def test_a_package_that_is_not_installed_is_one_token(monkeypatch):
    real_version = cli.metadata.version

    def version(name):
        if name == "emet-hal":
            raise cli.metadata.PackageNotFoundError(name)
        return real_version(name)

    monkeypatch.setattr(cli.metadata, "version", version)
    line = cli.identity_line("emet-listen")
    assert ", emet-hal not-installed, " in line and IDENTITY.match(line)


# ------------------------------------------------------ the board's state


BOARD_LINES = [
    "  board         at start: temp 49.9'C, throttled 0x0, load 0.07 0.06 0.05",
    "  board         at end:   temp 51.2'C, throttled 0x0, load 0.35 0.12 0.08",
    "  board         during the run: no throttle flag set",
]


def test_stats_prints_the_board_above_the_verdict_read_twice(tmp_path, monkeypatch, capsys):
    """Once at boot, before the session starts, and once at the footer, and
    never per frame: the readers give two readings and fail on a third, and
    each reading records the phase it was taken in."""
    wav = write_wav(tmp_path / "b.wav", saying(3))
    stub_loaders(monkeypatch, body(wav), soul())
    taken = on_the_body(monkeypatch)

    assert asyncio.run(cli._run(args())) == 0

    rows = capsys.readouterr().out.splitlines()
    verdict = next(i for i, row in enumerate(rows) if row.startswith("  verdict "))
    assert rows[verdict - 3:verdict] == BOARD_LINES
    assert taken["phases"] == ["boot", "footer"]


def test_without_stats_the_board_is_never_read(tmp_path, monkeypatch, capsys):
    wav = write_wav(tmp_path / "q.wav", saying(1))
    stub_loaders(monkeypatch, body(wav), soul())
    taken = on_the_body(monkeypatch)

    asyncio.run(cli._run(args(stats=False)))

    assert taken["phases"] == []
    assert "  board " not in capsys.readouterr().out


def test_where_neither_reader_exists_the_footer_has_no_board_line(tmp_path, monkeypatch, capsys):
    """Windows: no vcgencmd and no load average, so nothing is printed for
    either, where a line naming what is missing would be the same in every
    footer."""
    wav = write_wav(tmp_path / "w.wav", saying(1))
    stub_loaders(monkeypatch, body(wav), soul())

    asyncio.run(cli._run(args()))

    out = capsys.readouterr().out
    assert "verdict" in out and "  board " not in out


def test_the_footers_name_cut_line_is_still_the_only_one_that_starts_so(tmp_path, monkeypatch, capsys):
    """`footer_name_cut.py` takes the first line that starts with `name cut`
    once stripped, and `body_log_check.py` tells the footer's line from the
    line under each wake the same way. A board with every flag decoded
    leaves that alone."""
    stub_loaders(monkeypatch, handing_over(tmp_path, "n.wav"), soul(provider="mock"))
    on_the_body(monkeypatch, flags=("0x50000", "0x50005"))

    asyncio.run(cli._run(args(transcribe=True)))

    rows = capsys.readouterr().out.splitlines()
    starting = [row for row in rows if row.strip().startswith("name cut")]
    assert len(starting) == 1 and starting[0].startswith("  name cut      1 of 2 handover(s)")
    assert "  board         during the run: under-voltage now, throttled now" in rows


# ------------------------------------------------------------- 0.5.7's lines


class _Terminal:
    """A stream that says it is a terminal and keeps what was written."""

    def __init__(self) -> None:
        self.written: list[str] = []

    def write(self, text: str) -> int:
        self.written.append(text)
        return len(text)

    def flush(self) -> None:
        pass

    def isatty(self) -> bool:
        return True

    @property
    def text(self) -> str:
        return "".join(self.written)


def test_events_writes_a_record_beside_each_line_stats_prints(tmp_path, monkeypatch, capsys):
    """BVP12: the header, a record for each line under a wake, one for each
    turn's line and one for the footer, and never a word anybody said."""
    import json

    wav = write_wav(tmp_path / "e.wav", spoken(b"what", b"time", b"is it") + spoken(b"and", b"now"))
    stub_loaders(monkeypatch, body(wav), soul(provider="mock", chat={"provider": "mock"}))
    path = tmp_path / "run.jsonl"

    rc = asyncio.run(cli._run(args(reply=True, events=str(path))))

    out = capsys.readouterr().out
    assert rc == 0
    records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert records[0]["format"] == "emet-events" and records[0]["program"] == "emet-listen"
    kinds = [r.get("kind") for r in records[1:]]
    printed_wakes = len(re.findall(r"(?m)^    lag ", out))
    printed_turns = len(re.findall(r"(?m)^    turn gap ", out))
    assert printed_turns == 2
    assert kinds.count("wake") == printed_wakes and kinds.count("turn") == printed_turns
    assert kinds[-1] == "footer"
    assert [r["wake"] for r in records if r.get("kind") == "wake"] == list(range(1, printed_wakes + 1))
    words = path.read_text(encoding="utf-8")
    assert "what time" not in words and "You said" not in words


def _schema_checked(path: Path) -> list[dict]:
    """Every record of an events file, each held to the shipped schema."""
    import json

    from jsonschema import Draft202012Validator

    from emet_engine.events import SCHEMA

    validator = Draft202012Validator(json.loads(SCHEMA.read_text(encoding="utf-8")))
    records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    for record in records:
        validator.validate(record)
    return records


def test_events_writes_a_wake_record_for_each_handover_line_with_its_confidence(tmp_path, monkeypatch, capsys):
    """Two wakes whose engine fires a frame late, so each hands audio over
    and prints its line: two wake records, numbered from 1, each carrying the
    score its `heard` line printed, every record valid against the schema."""
    stub_loaders(monkeypatch, handing_over(tmp_path, "h.wav"), soul(provider="mock", chat={"provider": "mock"}))
    path = tmp_path / "run.jsonl"

    rc = asyncio.run(cli._run(args(transcribe=True, reply=True, events=str(path))))

    out = capsys.readouterr().out
    assert rc == 0
    printed = [float(c) for c in re.findall(r"(?m)^  heard 'hey emet'  \(confidence (\d\.\d\d)\)$", out)]
    assert len(re.findall(r"(?m)^    lag ", out)) == 2 and len(printed) == 2
    wakes = [r for r in _schema_checked(path) if r.get("kind") == "wake"]
    assert [r["wake"] for r in wakes] == [1, 2]
    assert [round(r["confidence"], 2) for r in wakes] == printed


def test_events_writes_no_turn_record_for_a_turn_that_printed_no_line(tmp_path, monkeypatch, capsys):
    """A wake-only run with `--stats`: no stage ran, so no turn prints its
    line and no handover prints one either, and the file holds the header
    and the footer only."""
    wav = write_wav(tmp_path / "w.wav", saying(2))
    stub_loaders(monkeypatch, body(wav), soul())
    path = tmp_path / "run.jsonl"

    rc = asyncio.run(cli._run(args(events=str(path))))

    out = capsys.readouterr().out
    assert rc == 0 and out.count("  heard 'hey emet'") == 2
    assert "    turn gap " not in out and "    lag " not in out
    assert [r.get("kind") for r in _schema_checked(path)[1:]] == ["footer"]


def test_events_changes_no_line_the_console_prints(tmp_path, monkeypatch, capsys):
    """The same run with the file and without it prints the same, timings
    aside."""
    wav = write_wav(tmp_path / "same.wav", spoken(b"what", b"time"))
    stub_loaders(monkeypatch, body(wav), soul(provider="mock", chat={"provider": "mock"}))

    def lines(**extra) -> list[str]:
        asyncio.run(cli._run(args(reply=True, **extra)))
        return [re.sub(r"\d+(\.\d+)?", "N", line) for line in capsys.readouterr().out.splitlines()]

    assert lines(events=str(tmp_path / "run.jsonl")) == lines()


def test_events_without_stats_is_refused_with_exit_2(capsys, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert cli.main(["body.yaml", "soul.yaml", "--events", "run.jsonl"]) == 2
    assert capsys.readouterr().err == "emet-listen: --events writes what --stats prints; add --stats\n"
    # Refused before the file is opened: a mid-build tree once left an
    # emet-engine/run.jsonl behind this very call (I1's finding F1 of 0.5.7).
    assert list(tmp_path.iterdir()) == []


def test_each_turn_ends_with_its_own_line_under_stats(tmp_path, monkeypatch, capsys):
    """The turn's line under --stats is its last, after the sentences
    spoken (TT8 and OC1 of 0.5.7)."""
    wav = write_wav(tmp_path / "t.wav", spoken(b"what", b"time", b"is it"))
    stub_loaders(monkeypatch, body(wav), talking_soul())

    asyncio.run(cli._run(args(speak=True)))

    out = capsys.readouterr().out.splitlines()
    turn = next(i for i, line in enumerate(out) if line.startswith("    turn gap "))
    assert out[turn - 1].startswith("    spoke ")
    assert out[turn + 1] == ""


def test_without_stats_no_turn_line_is_printed(tmp_path, monkeypatch, capsys):
    wav = write_wav(tmp_path / "q.wav", spoken(b"what", b"time"))
    stub_loaders(monkeypatch, body(wav), talking_soul())

    asyncio.run(cli._run(args(speak=True, stats=False)))

    assert "turn gap" not in capsys.readouterr().out


def test_a_reply_that_fails_before_any_word_prints_no_empty_reply_tag(tmp_path, monkeypatch, capsys):
    """The `reply: ` tag is printed with the first word (ledger L16)."""
    from emet_providers.mock import MockLanguageModel

    wav = write_wav(tmp_path / "f.wav", spoken(b"hello"))
    stub_loaders(monkeypatch, body(wav), soul(provider="mock", chat={"provider": "mock"}))
    real_start = ListenSession.start

    async def start(self):
        await real_start(self)
        self._llm._started = False

    monkeypatch.setattr(ListenSession, "start", start)
    assert MockLanguageModel  # the mock answers an unstarted model with an error

    asyncio.run(cli._run(args(reply=True, stats=False)))

    out = capsys.readouterr().out
    assert "reply:" not in out
    assert "    the language model failed: the mock language model was not started" in out


def test_the_stt_line_keeps_a_space_after_the_provider(tmp_path, monkeypatch, capsys):
    """`tools/bank/replay.py` reads the line's second word as the provider
    and refuses any but `mock`, so the mode follows the name and a comma
    never does."""
    wav = write_wav(tmp_path / "s.wav", saying(1))
    stub_loaders(monkeypatch, body(wav), soul(provider="mock"))

    asyncio.run(cli._run(args(transcribe=True)))

    line = next(l for l in capsys.readouterr().out.splitlines() if l.startswith("  stt      "))
    assert line.split()[1] == "mock"
    assert line == "  stt      mock (streaming), on this body, from emet-providers " + cli._version("emet-providers")


def test_a_provider_line_names_the_host_the_key_and_the_package(monkeypatch):
    """SF2 stage 1: where the stage sends, the variable its key came from,
    and the distribution that offered the plugin; never the key itself."""
    from types import SimpleNamespace

    from emet_sdk.discovery import PluginOrigin
    from emet_sdk.types import LanguageModelDescriptor, TranscriberDescriptor, VoiceDescriptor

    origins = {"openai": PluginOrigin("emet.llm", "openai", "x:Y", "emet-providers", "0.5.7"),
               "piper": PluginOrigin("emet.tts", "piper", "x:Z", "emet_providers", "0.5.7")}
    session = SimpleNamespace(
        registry=SimpleNamespace(origin=lambda group, name: origins.get(name)),
        stt_name="deepgram",
        stt_descriptor=TranscriberDescriptor(provider="deepgram", model="nova-3", streaming=True, sample_rate=16000,
                                             endpoint="wss://api.deepgram.com/v1/listen", key_env="EMET_DEEPGRAM_KEY"),
        chat_name="openai",
        llm_descriptor=LanguageModelDescriptor(provider="openai", model="qwen3",
                                               endpoint="http://user:pw@127.0.0.1:9380/v1"),
        tts_name="piper",
        tts_descriptor=VoiceDescriptor(provider="piper", model="en_US-ljspeech-medium", sample_rate=22050),
    )
    assert cli.provider_lines(session, "emet-listen") == [
        "  stt      deepgram (streaming), model nova-3, at api.deepgram.com, key EMET_DEEPGRAM_KEY",
        "  llm      openai, model qwen3, at 127.0.0.1:9380, from emet-providers 0.5.7",
        "  voice    piper, model en_US-ljspeech-medium (22050 Hz), on this body, from emet_providers 0.5.7",
    ]
    assert cli.provider_lines(session, "emet-talk") == [
        "  words    deepgram, nova-3, at api.deepgram.com, key EMET_DEEPGRAM_KEY",
        "  answers  openai, qwen3, at 127.0.0.1:9380, from emet-providers 0.5.7",
        "  voice    piper, en_US-ljspeech-medium (22050 Hz), on this body, from emet_providers 0.5.7",
    ]


def test_a_plugin_from_another_package_with_no_endpoint_is_not_said_to_stay_on_the_body():
    """Every plugin of Emet's own fills `endpoint`, so one of theirs with
    none runs on the body. A plugin from another package may have been
    written before the field existed, and its None says nothing, so the
    line says the place is not stated rather than claim the audio stayed."""
    from emet_sdk.discovery import PluginOrigin
    from emet_sdk.types import TranscriberDescriptor

    outside = TranscriberDescriptor(provider="acme-cloud", sample_rate=16000, streaming=True)
    acme = PluginOrigin("emet.stt", "acme-cloud", "acme:Stt", "acme-cloud", "2.0")
    hal = PluginOrigin("emet.stt", "acme-cloud", "acme:Stt", "emet-hal", "0.5.7")
    assert cli.place_line(outside, acme) == ", where it sends is not stated"
    assert cli.place_line(outside, None) == ", where it sends is not stated"
    assert cli.place_line(outside, hal) == ", on this body"


def test_the_stages_not_stated_are_the_ones_whose_boot_line_says_so():
    """0.5.7's L78 (D27): `not_stated_stages` reads `place_line` from the same
    descriptor and origin as each provider line, for the stages the run
    prints a line for, so a turn line cannot disagree with its boot line."""
    from types import SimpleNamespace

    from emet_sdk.discovery import PluginOrigin
    from emet_sdk.types import LanguageModelDescriptor, TranscriberDescriptor, VoiceDescriptor

    origins = {"acme": PluginOrigin("emet.llm", "acme", "a:B", "acme-models", "1.0"),
               "mock": PluginOrigin("emet.tts", "mock", "x:Z", "emet-providers", "0.5.8")}
    session = SimpleNamespace(
        registry=SimpleNamespace(origin=lambda group, name: origins.get(name)),
        stt_name="deepgram",
        stt_descriptor=TranscriberDescriptor(provider="deepgram", streaming=True, sample_rate=16000,
                                             endpoint="wss://api.deepgram.com/v1/listen"),
        chat_name="acme",
        llm_descriptor=LanguageModelDescriptor(provider="acme", model="m"),
        tts_name="mock",
        tts_descriptor=VoiceDescriptor(provider="mock", sample_rate=16000),
    )
    lines = cli.provider_lines(session, "emet-listen")
    assert [line.endswith("from acme-models 1.0") and "where it sends is not stated" in line for line in lines] == [
        False, True, False]
    assert cli.not_stated_stages(session) == ("llm",)
    assert cli.not_stated_stages(session, reply=False) == ()
    session.chat_name = None
    assert cli.not_stated_stages(session) == ()


def test_the_engine_line_names_the_engine_as_its_plugin_describes_it(tmp_path, monkeypatch, capsys):
    """Contract 0.5.8 section 2, for `emet-listen`'s wake line, whose label
    is `engine`: the plugin's `describe().engine`, which for the mock and
    pocketsphinx is the manifest's name, so their line is unchanged."""
    from emet_sdk.types import WakeDescriptor

    wav = write_wav(tmp_path / "e.wav", saying(1))
    stub_loaders(monkeypatch, body(wav), soul())
    asyncio.run(cli._run(args()))
    assert "  engine   mock" in capsys.readouterr().out.splitlines()

    real = ListenSession.start

    async def start(self):
        await real(self)
        self.descriptor = WakeDescriptor(engine="sherpa-onnx 2.0.3", phrases=self.descriptor.phrases)

    monkeypatch.setattr(ListenSession, "start", start)
    asyncio.run(cli._run(args()))
    assert "  engine   sherpa-onnx 2.0.3" in capsys.readouterr().out.splitlines()


def test_emet_listen_on_a_replay_asks_amixer_nothing(tmp_path, monkeypatch, capsys):
    """AF1 stage 1: a replay's audio was captured by no card of this
    machine, so `--stats` prints no capture line and reads no mixer."""
    wav = write_wav(tmp_path / "r.wav", saying(1))
    stub_loaders(monkeypatch, body(wav), soul())
    asked: list[str] = []
    monkeypatch.setattr(board, "find_amixer", lambda: asked.append("amixer"))

    asyncio.run(cli._run(args(replay=wav)))

    out = capsys.readouterr().out
    assert asked == [] and "  capture " not in out and "  verdict " in out


def test_the_footer_reads_the_capture_controls_again_on_a_sound_card(monkeypatch, capsys):
    """`print_run_footer` takes the reading made before the session started,
    reads again, and prints both after the board's lines; a file prints
    neither."""
    from types import SimpleNamespace

    from emet_engine.metrics import SessionStats

    mic = board.CaptureReading(3, "Device", "Mic: Capture 16 [100%] [23.81dB] [on]")
    reads: list[str] = []
    monkeypatch.setattr(board, "read_capture", lambda cards=None: reads.append("end") or (mic,))
    for source, want in (("microphone", [f"  capture       card 3 (Device): {mic.controls}"]), ("wav", [])):
        session = SimpleNamespace(stats=SessionStats(), source_name=source, starved=0, underflows=0, dropped=0,
                                  carry=False, warm_start_hint=lambda: None)
        cli.print_run_footer(session, stats=True, capture_start=(mic,))
        rows = capsys.readouterr().out.splitlines()
        verdict = next(i for i, row in enumerate(rows) if row.startswith("  verdict "))
        assert rows[verdict - len(want):verdict] == want and not any(r.startswith("  capture ") for r in rows[verdict:])
    assert reads == ["end"], "read at the footer for the sound card only"


def installed_and(*extra: tuple[str, str, str]):
    """What is installed, and these entry points after it, each a group, a
    name and a target. No distribution declared them, so a boot line names
    no package for them."""
    from importlib.metadata import EntryPoint, entry_points

    from emet_sdk.discovery import PluginRegistry

    # One group at a time, as `discover()` reads them: on Python 3.11 the
    # whole of `entry_points()` is a dict whose iteration is deprecated, and
    # the suite turns that warning into a failure (GitHub's 3.11 job,
    # 2026-12-01).
    installed = [ep for group in _NINE_GROUPS for ep in entry_points(group=group)]
    return PluginRegistry.from_entry_points([*installed, *(EntryPoint(n, v, g) for g, n, v in extra)])


#: The nine entry point groups (CLAUDE.md, "Architecture in one paragraph").
_NINE_GROUPS = ("emet.actuators", "emet.sensors", "emet.locomotion", "emet.wake", "emet.audio",
                "emet.audio_out", "emet.stt", "emet.llm", "emet.tts")


#: Another package's language model, the mock under another name, which
#: names no address, so its boot line says where it sends is not stated.
ACME_LLM = ("emet.llm", "acme", "emet_providers.mock:MockLanguageModel")

#: A source that is no file: the wav source under another name, so the run
#: counts as one on a sound card, as the microphone's does.
CARD_SOURCE = ("emet.audio", "card", "emet_hal.audio:WavSource")
MIC_SCONTENTS = (
    "Simple mixer control 'Mic',0\n  Capabilities: cvolume cvolume-joined cswitch cswitch-joined\n"
    "  Capture channels: Mono\n  Limits: Capture 0 - 16\n  Mono: Capture 16 [100%] [23.81dB] [on]\n"
    "Simple mixer control 'Auto Gain Control',0\n  Capabilities: pswitch pswitch-joined\n"
    "  Playback channels: Mono\n  Mono: Playback [on]\n"
)
MIC_CONTROLS = "Mic: Capture 16 [100%] [23.81dB] [on]; Auto Gain Control: Playback [on]"


def test_emet_listen_says_a_stage_that_names_no_address_is_not_stated_on_each_turn(tmp_path, monkeypatch, capsys):
    """0.5.7's L78 (D27) in emet-listen, as `test_talk.py` holds it in
    emet-talk: each turn line and the footer say of such a stage what its
    boot line says, never that nothing left the body, and the events file
    names the stage."""
    import json
    from types import SimpleNamespace

    wav = write_wav(tmp_path / "a.wav", spoken(b"what", b"time", b"is it") + spoken(b"and", b"now"))
    stub_loaders(monkeypatch, body(wav), soul(provider="mock", chat={"provider": "acme"}))
    monkeypatch.setattr(cli, "PluginRegistry", SimpleNamespace(discover=lambda: installed_and(ACME_LLM)))
    path = tmp_path / "a.jsonl"

    assert asyncio.run(cli._run(args(reply=True, events=str(path)))) == 0

    out = capsys.readouterr().out.splitlines()
    assert "  llm      acme, where it sends is not stated" in out
    turns = [line for line in out if line.startswith("    turn gap ")]
    assert len(turns) == 2
    assert all(re.search(r"; \d+ characters to the language model, where it sends is not stated$", t) for t in turns)
    assert not any("nothing left the body" in line for line in out)
    sent = [line for line in out if line.startswith("  sent ")]
    assert len(sent) == 1 and re.fullmatch(
        r"  sent          \d+ characters to the language model, where it sends is not stated", sent[0])
    records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert [r["not_stated"] for r in records if r.get("kind") == "turn"] == [["llm"], ["llm"]]


@pytest.mark.parametrize("stats", [True, False], ids=["stats", "no stats"])
def test_emet_listen_on_a_sound_card_reads_its_capture_controls_under_stats_only(tmp_path, monkeypatch, capsys, stats):
    """AF1 stage 1 in emet-listen: under `--stats` the controls are read
    before the session starts and again at the footer, and printed after
    the board's lines; without it `amixer` is asked nothing."""
    from types import SimpleNamespace

    wav = write_wav(tmp_path / "c.wav", saying(1))
    manifest = body(wav)
    manifest["audio"]["input"] = {"source": "card", "device": "plughw:CARD=Device,DEV=0", "params": {"path": wav}}
    stub_loaders(monkeypatch, manifest, soul())
    monkeypatch.setattr(cli, "PluginRegistry", SimpleNamespace(discover=lambda: installed_and(CARD_SOURCE)))
    cards = tmp_path / "cards"
    cards.write_text(" 3 [Device         ]: USB-Audio - USB PnP Sound Device\n", encoding="utf-8")
    monkeypatch.setattr(board, "ASOUND_CARDS", cards)
    phase, phases = {"now": "boot"}, []
    real_start, real_footer = ListenSession.start, cli.print_run_footer

    async def start(self):
        phase["now"] = "running"
        await real_start(self)

    def footer(*a, **kw):
        phase["now"] = "footer"
        return real_footer(*a, **kw)

    monkeypatch.setattr(ListenSession, "start", start)
    monkeypatch.setattr(cli, "print_run_footer", footer)
    monkeypatch.setattr(board, "find_amixer", lambda: lambda card: phases.append(phase["now"]) or MIC_SCONTENTS)

    assert asyncio.run(cli._run(args(stats=stats))) == 0

    rows = capsys.readouterr().out.splitlines()
    assert "  source   card" in rows
    if stats:
        verdict = next(i for i, row in enumerate(rows) if row.startswith("  verdict "))
        assert rows[verdict - 1] == f"  capture       card 3 (Device): {MIC_CONTROLS}"
        assert phases == ["boot", "footer"]
    else:
        assert phases == [] and not any(row.startswith("  capture ") for row in rows)


def test_a_failure_line_takes_its_detail_from_the_stage_that_failed():
    from types import SimpleNamespace

    from emet_sdk.types import ReplyDone

    from emet_engine.failures import row
    from emet_engine.turn import Utterance

    session = SimpleNamespace(stt_name="deepgram", chat_name="openai", tts_name="piper", reply_cap=300,
                              chat_unavailable="the model is gone.")
    heard = SimpleNamespace(transcript=Transcript(text="", final=True, error="the words were lost."))
    failed = ReplyDone(text="", stop_reason="error", model="m", error="the reply was lost.")
    assert cli.failure_text(session, row("llm-failed"), "emet-talk", heard, failed) == (
        "  (the language model failed: the reply was lost.)")
    assert cli.failure_text(session, row("stt-words-lost"), "emet-listen", heard, None) == (
        "    the words never arrived: the words were lost.")
    assert cli.failure_text(session, row("llm-unavailable-on-reply"), "emet-talk", heard, None) == (
        "  (the language model cannot answer: the model is gone.)")
    assert cli.failure_text(session, row("llm-empty-at-cap"), "emet-listen", heard, failed).startswith(
        "    no words: the reply stopped at its cap of 300 tokens")
    assert Utterance  # the session's own type; a namespace stands in for it here


def test_the_live_line_is_drawn_at_a_terminal_and_the_streams_are_put_back(tmp_path, monkeypatch):
    """BVB3 stage 1: under --stats at a terminal the session draws the ears'
    line through the program's one LiveLine, every other write clears it
    first, and stdout and stderr are the program's own again at exit."""
    wav = write_wav(tmp_path / "l.wav", saying(1))
    stub_loaders(monkeypatch, body(wav), soul())
    screen, errors = _Terminal(), _Terminal()
    monkeypatch.setattr(sys, "stdout", screen)
    monkeypatch.setattr(sys, "stderr", errors)
    hooks: dict[str, object] = {}
    real_start = ListenSession.start

    async def start(self):
        hooks["frame"] = self.on_frame
        await real_start(self)

    monkeypatch.setattr(ListenSession, "start", start)

    asyncio.run(cli._run(args()))

    assert sys.stdout is screen and sys.stderr is errors
    assert hooks["frame"] is not None
    assert "\r    ears " in screen.text
    # The first frame draws it; the wake's own line clears it first.
    drawn = screen.text.index("\r    ears ")
    assert screen.text.index("\r\x1b[K", drawn) < screen.text.index("  heard 'hey emet'", drawn)


class _Journalled(_Terminal):
    """A terminal whose writes, and those of its partner, go into one
    journal in the order they were made, each with the stream's name."""

    def __init__(self, name: str, journal: list[tuple[str, str]]) -> None:
        super().__init__()
        self.name = name
        self.journal = journal

    def write(self, text: str) -> int:
        self.journal.append((self.name, text))
        return super().write(text)


def _cleared_before(journal: list[tuple[str, str]], stream: str, text: str) -> bool:
    """Whether the last write to stdout before `text` reached `stream` was
    the line's clear, so the drawn line had gone from the screen."""
    at = next(i for i, (name, written) in enumerate(journal) if name == stream and written.startswith(text))
    before = [written for name, written in journal[:at] if name == "out"]
    return bool(before) and before[-1] == "\r\x1b[K"


def test_a_write_to_stderr_while_the_live_line_is_drawn_clears_it_first(tmp_path, monkeypatch):
    """C12: with stderr a terminal too, the program puts the line's guarded
    stderr in `sys.stderr` for the run, so a warning written in the middle
    of a drawn line clears it first and never lands on it."""
    wav = write_wav(tmp_path / "w.wav", saying(1))
    stub_loaders(monkeypatch, body(wav), soul())
    journal: list[tuple[str, str]] = []
    screen, errors = _Journalled("out", journal), _Journalled("err", journal)
    monkeypatch.setattr(sys, "stdout", screen)
    monkeypatch.setattr(sys, "stderr", errors)
    real_start = ListenSession.start
    warned: list[bool] = []

    async def start(self):
        drawn = self.on_frame

        def frame(level, speech, quiet):
            drawn(level, speech, quiet)
            if not warned:
                warned.append(True)
                print("  ! a warning in the middle of the run", file=sys.stderr)

        self.on_frame = frame
        await real_start(self)

    monkeypatch.setattr(ListenSession, "start", start)

    asyncio.run(cli._run(args()))

    assert warned and "\r    ears " in screen.text
    assert _cleared_before(journal, "err", "  ! a warning in the middle of the run")
    assert sys.stderr is errors


def test_a_caption_at_a_terminal_clears_the_drawn_line_first(tmp_path, monkeypatch):
    """The caption reads `sys.stdout` at each write, so while the live line
    wraps it the caption's redraw clears the drawn line before it."""
    from emet_engine import live

    monkeypatch.setattr(live, "INTERVAL_S", -1.0)  # draw at every frame a line has ended
    # A quiet frame after the name, so the line is drawn inside the turn
    # before the first words arrive.
    wav = write_wav(tmp_path / "c.wav", spoken(b"", b"what", b"time"))
    stub_loaders(monkeypatch, body(wav), soul(provider="mock"))
    journal: list[tuple[str, str]] = []
    monkeypatch.setattr(sys, "stdout", _Journalled("out", journal))
    monkeypatch.setattr(sys, "stderr", _Journalled("err", journal))

    asyncio.run(cli._run(args(transcribe=True)))

    assert _cleared_before(journal, "out", "\r    hearing 'what")


def test_off_a_terminal_there_is_no_live_line_and_no_level_is_asked_for(tmp_path, monkeypatch, capsys):
    wav = write_wav(tmp_path / "n.wav", saying(1))
    stub_loaders(monkeypatch, body(wav), soul())
    hooks: dict[str, object] = {}
    real_start = ListenSession.start

    async def start(self):
        hooks["frame"] = self.on_frame
        await real_start(self)

    monkeypatch.setattr(ListenSession, "start", start)

    asyncio.run(cli._run(args()))

    assert hooks["frame"] is None
    assert "\x1b[K" not in capsys.readouterr().out
