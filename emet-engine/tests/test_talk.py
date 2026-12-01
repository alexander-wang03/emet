"""`emet-talk`, the 0.4 gate as one command, driven offline.

The mocked example body and the mocked stages: a wav for a microphone, the
mock detector, the mock transcriber reading words out of the bytes, the mock
language model repeating them, the mock voice spelling them into the audio,
and a wav sink that can be read back. Nothing here needs a key, a network,
or a sound card, and the whole loop runs through the same entry points the
robot uses.
"""

from __future__ import annotations

import asyncio
import re
import subprocess
import wave
from pathlib import Path

import pytest

from emet_sdk.types import Transcript

from emet_engine import board, cli, talk
from emet_engine.session import ListenSession

PHRASE = "hey emet"
FRAME = 1280


@pytest.fixture(autouse=True)
def no_real_board_or_git(monkeypatch):
    """No test reads this machine's board or asks its git: a tree that
    matches its commit, and a board with neither reader, unless the test
    says otherwise."""
    status = "# branch.oid eb55748541483e9769610526bbaa21bfbe439f0b\n# branch.head master\n"
    monkeypatch.setattr(
        cli, "_run_git", lambda args, directory: subprocess.CompletedProcess(["git", *args], 0, status, "")
    )
    monkeypatch.setattr(board, "find_vcgencmd", lambda: None)
    monkeypatch.setattr(board, "load_average", lambda: None)


def write_wav(path: Path, pcm: bytes) -> str:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(pcm)
    return str(path)


def frame(payload: bytes = b"") -> bytes:
    return payload + bytes(2 * FRAME - len(payload))


def spoken(*words: bytes) -> bytes:
    return frame() + frame(PHRASE.encode()) + b"".join(frame(w) for w in words) + frame() * 20


def false_wake() -> bytes:
    return frame() + frame(PHRASE.encode()) + frame() * 50


def body(path: str, out: str | None = None) -> dict:
    output = {"sink": "null", "device": "none"}
    if out:
        output = {"sink": "wav", "device": "none", "params": {"path": out}}
    return {
        "audio": {
            "input": {"source": "wav", "device": "file", "params": {"path": path}},
            "output": output,
            "wake": {"engine": "mock", "params": {}},
        },
        "models": {"stt": {"provider": "mock"}, "chat": {"provider": "mock"}, "tts": {"provider": "mock"}},
    }


def soul(**extra) -> dict:
    doc = {"identity": {"name": "Emet", "wake_word": PHRASE}}
    doc.update(extra)
    return doc


def stub_loaders(monkeypatch, manifest: dict, soul_doc: dict) -> None:
    monkeypatch.setattr(
        talk, "_load", lambda path, kind, registry: manifest if kind == "manifest" else soul_doc
    )


def test_it_talks(tmp_path, monkeypatch, capsys):
    """The gate. Wake, words, answer, voice, speaker, from the documents and
    nothing else. The wav the sink wrote reads back as the reply."""
    out = str(tmp_path / "said.wav")
    wav = write_wav(tmp_path / "talk.wav", spoken(b"what", b"time", b"is it"))
    stub_loaders(monkeypatch, body(wav, out), soul())

    rc = talk.main(["body.yaml", "soul.yaml"])

    text = capsys.readouterr().out
    assert rc == 0
    assert "Emet is listening for 'hey emet'" in text
    assert "  words    mock" in text and "  answers  mock" in text and "  voice    mock" in text
    assert "  you:  what time is it" in text
    assert "  emet: You said: what time is it" in text
    assert "source ended. 1 exchange(s)." in text
    from emet_providers.mock import read_back

    with wave.open(out, "rb") as w:
        assert read_back(w.readframes(w.getnframes())) == "You said: what time is it"


def test_two_exchanges_in_one_run_and_the_stats_at_the_end(tmp_path, monkeypatch, capsys):
    wav = write_wav(tmp_path / "two.wav", spoken(b"first", b"one") + spoken(b"second", b"two"))
    stub_loaders(monkeypatch, body(wav), soul())

    rc = talk.main(["body.yaml", "soul.yaml", "--stats"])

    text = capsys.readouterr().out
    assert rc == 0
    assert "  you:  first one" in text and "  you:  second two" in text
    assert "2 exchange(s)" in text
    assert "voice first" in text and "verdict" in text


def test_stats_puts_each_wakes_cut_under_it(tmp_path, monkeypatch, capsys):
    """With `--stats`, emet-talk says what went to the transcriber with the
    name, in its own aside style; without it, nothing."""
    pcm = frame() + frame(PHRASE.encode()) + b"what".ljust(2 * FRAME, b" ") + frame(b"time") + frame() * 20
    manifest = body(write_wav(tmp_path / "s.wav", pcm))
    manifest["audio"]["wake"]["params"] = {"lag_frames": 1}
    stub_loaders(monkeypatch, manifest, soul())

    assert talk.main(["body.yaml", "soul.yaml", "--stats"]) == 0
    text = capsys.readouterr().out
    assert "  (heard 'hey emet')\n  (lag 80 ms, name cut 0 ms, level stop alone 0 ms)\n" in text

    assert talk.main(["body.yaml", "soul.yaml"]) == 0
    assert "(lag " not in capsys.readouterr().out


def test_stats_says_when_the_tail_was_handed_over_as_heard(tmp_path, monkeypatch, capsys):
    """A 720 ms lag, past `MAX_WAKE_LAG_MS`, hands over the last 640 ms as
    heard, and emet-talk's aside says so, as emet-listen's line does."""
    manifest = body(write_wav(tmp_path / "late.wav", spoken(*[b"what"] * 9)))
    manifest["audio"]["wake"]["params"] = {"lag_frames": 9}
    stub_loaders(monkeypatch, manifest, soul())

    assert talk.main(["body.yaml", "soul.yaml", "--stats"]) == 0
    aside = "(lag 720 ms, name cut 0 ms, level stop alone 0 ms; the last 640 ms handed over as heard)"
    assert f"  (heard 'hey emet')\n  {aside}\n" in capsys.readouterr().out


def test_a_false_wake_is_reported_and_not_answered(tmp_path, monkeypatch, capsys):
    wav = write_wav(tmp_path / "false.wav", false_wake())
    stub_loaders(monkeypatch, body(wav), soul())

    talk.main(["body.yaml", "soul.yaml"])

    text = capsys.readouterr().out
    assert "(then nothing)" in text
    assert "you:" not in text and "emet:" not in text


def test_the_souls_line_for_a_false_wake_is_spoken_when_it_has_one(tmp_path, monkeypatch, capsys):
    out = str(tmp_path / "hm.wav")
    wav = write_wav(tmp_path / "false2.wav", false_wake())
    stub_loaders(monkeypatch, body(wav, out), soul(persona={"lines": {"nothing_heard": "Yes?"}}))

    talk.main(["body.yaml", "soul.yaml"])

    assert "  emet: Yes?" in capsys.readouterr().out
    from emet_providers.mock import read_back

    with wave.open(out, "rb") as w:
        assert read_back(w.readframes(w.getnframes())) == "Yes?"


def test_a_failed_reply_gets_the_souls_words_for_failure(tmp_path, monkeypatch, capsys):
    wav = write_wav(tmp_path / "fail.wav", spoken(b"hello", b"there"))
    manifest = body(wav)
    manifest["models"]["chat"] = {"provider": "mock"}
    stub_loaders(monkeypatch, manifest, soul(persona={"lines": {"failed": "Lost it. Again?"}}))

    real_start = ListenSession.start

    async def start_then_break_the_model(self):
        await real_start(self)
        self._llm._started = False  # the vendor went away after boot

    monkeypatch.setattr(ListenSession, "start", start_then_break_the_model)

    talk.main(["body.yaml", "soul.yaml"])

    text = capsys.readouterr().out
    assert "(the language model failed:" in text
    assert "  emet: Lost it. Again?" in text


def test_a_missing_stage_names_the_field(tmp_path, monkeypatch, capsys):
    wav = write_wav(tmp_path / "n.wav", spoken(b"hi"))
    manifest = body(wav)
    del manifest["models"]["tts"]
    stub_loaders(monkeypatch, manifest, soul())

    rc = talk.main(["body.yaml", "soul.yaml"])

    err = capsys.readouterr().err
    assert rc == 1
    assert "models.tts.provider" in err


def test_a_reference_voice_with_nothing_installed_says_what_to_do(tmp_path, monkeypatch, capsys):
    import sys

    monkeypatch.setitem(sys.modules, "piper", None)
    wav = write_wav(tmp_path / "p.wav", spoken(b"hi"))
    manifest = body(wav)
    manifest["models"]["tts"] = {"provider": "piper"}
    stub_loaders(monkeypatch, manifest, soul())

    rc = talk.main(["body.yaml", "soul.yaml"])

    err = capsys.readouterr().err
    assert rc == 1
    assert "emet-providers[piper]" in err and "will not run" in err


def test_the_trailing_clause_is_announced(tmp_path, monkeypatch, capsys):
    """A transcript that ends on a word no sentence ends on gets one more
    window, and the console says so."""
    wav = write_wav(tmp_path / "t.wav", spoken(b"tell me", b"about the") + frame() * 20)
    stub_loaders(monkeypatch, body(wav), soul(interaction={"extend_on_incomplete": True}))

    rc = talk.main(["body.yaml", "soul.yaml", "--stats"])

    text = capsys.readouterr().out
    assert rc == 0
    assert "extends once on a trailing clause" in text
    assert "(that sounded unfinished; waiting a little longer)" in text
    assert "extended 1" in text


def test_intents_the_model_tagged_are_listed_and_acted_on_and_never_read_aloud(tmp_path, monkeypatch, capsys):
    """The tag's name is never said; what the body does with it is. On a
    bodiless body curiosity is "hmm?" in the robot's own voice."""
    out = str(tmp_path / "tagged.wav")
    wav = write_wav(tmp_path / "i.wav", spoken(b"hello"))
    manifest = body(wav, out)
    manifest["models"]["chat"] = {"provider": "mock", "params": {"reply": "[express.curiosity] Hello! [attend.speaker] Tell me more."}}
    stub_loaders(monkeypatch, manifest, soul())

    talk.main(["body.yaml", "soul.yaml"])

    text = capsys.readouterr().out
    assert "  emet: Hello! Tell me more." in text
    assert "(intents: express.curiosity, attend.speaker)" in text
    from emet_providers.mock import read_back

    with wave.open(out, "rb") as w:
        assert read_back(w.readframes(w.getnframes())) == "hmm? Hello! Tell me more."


def test_an_interrupted_run_still_reports(tmp_path, monkeypatch, capsys):
    wav = write_wav(tmp_path / "long.wav", spoken(b"one") + spoken(b"two"))
    stub_loaders(monkeypatch, body(wav), soul())
    real_talk = ListenSession.talk

    async def talk_then_ctrl_c(self, **kw):
        async for exchange in real_talk(self, **kw):
            yield exchange
            task = asyncio.current_task()
            assert task is not None
            task.cancel()
            await asyncio.sleep(0)

    monkeypatch.setattr(ListenSession, "talk", talk_then_ctrl_c)

    rc = talk.main(["body.yaml", "soul.yaml", "--stats"])

    text = capsys.readouterr().out
    assert rc == 0
    assert "stopped. 1 exchange(s)." in text and "verdict" in text


def test_a_cancel_during_boot_ends_the_run_the_way_ctrl_c_does(tmp_path, monkeypatch, capsys):
    """SIGTERM or SIGHUP while the voice runs its preflight: "stopped.", a
    clean exit, and every part put to rest, as Ctrl-C at that moment."""
    wav = write_wav(tmp_path / "boot.wav", spoken(b"hello"))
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

    assert talk.main(["body.yaml", "soul.yaml"]) == 0
    assert capsys.readouterr().out.rstrip().endswith("stopped.")
    assert stopped == [True]


def test_help_names_no_stage_flags():
    with pytest.raises(SystemExit) as exc:
        talk.main(["--help"])
    assert exc.value.code == 0


def test_the_header_names_the_body_and_prints_the_binding_table(tmp_path, monkeypatch, capsys):
    wav = write_wav(tmp_path / "hdr.wav", false_wake())
    manifest = body(wav)
    manifest["body"] = {"id": "talk_body", "name": "a test rig", "scale": "desk", "power": "plugged_in"}
    stub_loaders(monkeypatch, manifest, soul())

    talk.main(["body.yaml", "soul.yaml"])

    text = capsys.readouterr().out
    assert "  body     a test rig (talk_body)" in text
    assert "  chains   32 resolved at boot against 0 part(s): 0 to hardware, 32 to voice" in text
    assert "voice  utter" in text and "speak" in text
    assert "  state    " in text and "talk_body.json" in text
    assert "  self     " in text


def test_explain_prints_the_system_prompt_with_the_body_in_it(tmp_path, monkeypatch, capsys):
    wav = write_wav(tmp_path / "exp.wav", false_wake())
    stub_loaders(monkeypatch, body(wav), soul())

    talk.main(["body.yaml", "soul.yaml", "--explain"])

    text = capsys.readouterr().out
    assert "SYSTEM PROMPT" in text and "YOUR BODY" in text
    assert "cannot come to you" in text
    assert "[express.curiosity]" in text


def test_a_transcriber_that_lost_the_network_gets_the_souls_words(tmp_path, monkeypatch, capsys):
    """The Pi with mobile data off: the wake fired, the words never came, and
    0.4 answered with silence because an empty final looked like a cough.
    Somebody spoke, so the robot says its failure line out loud."""
    out = str(tmp_path / "lost.wav")
    wav = write_wav(tmp_path / "lost-in.wav", spoken(b"hello", b"there"))
    stub_loaders(monkeypatch, body(wav, out), soul(persona={"lines": {"failed": "I lost the thread there."}}))

    real_start = ListenSession.start

    async def start_then_cut_the_network(self):
        await real_start(self)

        async def finish():
            return Transcript(
                text="",
                final=True,
                error="OSError: [Errno -3] Temporary failure in name resolution",
            )

        self._stt.finish = finish

    monkeypatch.setattr(ListenSession, "start", start_then_cut_the_network)

    talk.main(["body.yaml", "soul.yaml"])

    text = capsys.readouterr().out
    assert "(the words never arrived: OSError" in text
    assert "  emet: I lost the thread there." in text
    from emet_providers.mock import read_back

    with wave.open(out, "rb") as w:
        assert read_back(w.readframes(w.getnframes())) == "I lost the thread there."


def test_a_false_wake_does_not_get_the_failure_line(tmp_path, monkeypatch, capsys):
    """The same branch, the other way round. Break the distinction and this
    fails: a soul with words for a failure would use them on every cough."""
    wav = write_wav(tmp_path / "quiet.wav", false_wake())
    stub_loaders(monkeypatch, body(wav), soul(persona={"lines": {"failed": "I lost the thread there."}}))

    talk.main(["body.yaml", "soul.yaml"])

    text = capsys.readouterr().out
    assert "(then nothing)" in text
    assert "I lost the thread there." not in text


def test_words_that_arrived_cut_short_are_answered_with_a_caveat(tmp_path, monkeypatch, capsys):
    """Half a question is still a question. The robot answers it and says the
    words may be short rather than throwing them away."""
    wav = write_wav(tmp_path / "cut.wav", spoken(b"hello", b"there"))
    stub_loaders(monkeypatch, body(wav), soul())

    real_start = ListenSession.start

    async def start_then_cut_the_final(self):
        await real_start(self)

        async def finish():
            return Transcript(text="what time is", final=True, error="no final within 5 s")

        self._stt.finish = finish

    monkeypatch.setattr(ListenSession, "start", start_then_cut_the_final)

    talk.main(["body.yaml", "soul.yaml"])

    text = capsys.readouterr().out
    assert "  you:  what time is" in text
    assert "  emet: You said: what time is" in text
    assert "(those words may be cut short: no final within 5 s)" in text


def test_the_first_line_names_the_tree_that_ran(tmp_path, monkeypatch, capsys):
    """emet-talk is what runs on the body, so its log starts with which tree
    ran, in the same shape as emet-listen's."""
    wav = write_wav(tmp_path / "id.wav", false_wake())
    stub_loaders(monkeypatch, body(wav), soul())
    monkeypatch.setattr(cli, "_version", lambda name: "0.5.5")

    talk.main(["body.yaml", "soul.yaml"])

    assert capsys.readouterr().out.splitlines()[0] == (
        "emet-talk: emet-sdk 0.5.5, emet-hal 0.5.5, emet-providers 0.5.5, emet-engine 0.5.5; "
        "revision eb5574854148, working tree matches"
    )


def test_stats_prints_the_board_at_the_start_and_the_end(tmp_path, monkeypatch, capsys):
    """Read once at boot, before the session starts, and once at the
    footer: the readers give two readings and fail on a third, and each
    reading records the phase of the run it was taken in."""
    wav = write_wav(tmp_path / "b.wav", spoken(b"what", b"time"))
    stub_loaders(monkeypatch, body(wav), soul())
    printed = iter(["temp=49.9'C\n", "throttled=0x0\n", "temp=50.4'C\n", "throttled=0x0\n"])
    loads = iter([(0.07, 0.06, 0.05), (0.2, 0.08, 0.06)])
    phase, phases = {"now": "boot"}, []
    real_start, real_footer = ListenSession.start, talk.print_run_footer

    async def start(self):
        phase["now"] = "running"
        await real_start(self)

    def footer(*a, **kw):
        phase["now"] = "footer"
        return real_footer(*a, **kw)

    def load_average():
        phases.append(phase["now"])
        return next(loads)

    monkeypatch.setattr(ListenSession, "start", start)
    monkeypatch.setattr(talk, "print_run_footer", footer)
    monkeypatch.setattr(board, "find_vcgencmd", lambda: lambda command: next(printed))
    monkeypatch.setattr(board, "load_average", load_average)

    assert talk.main(["body.yaml", "soul.yaml", "--stats"]) == 0

    rows = capsys.readouterr().out.splitlines()
    verdict = next(i for i, row in enumerate(rows) if row.startswith("  verdict "))
    assert rows[verdict - 3:verdict] == [
        "  board         at start: temp 49.9'C, throttled 0x0, load 0.07 0.06 0.05",
        "  board         at end:   temp 50.4'C, throttled 0x0, load 0.20 0.08 0.06",
        "  board         during the run: no throttle flag set",
    ]
    assert phases == ["boot", "footer"]


def test_the_identity_line_is_printed_before_discovery(monkeypatch, capsys):
    class NothingInstalled:
        @staticmethod
        def discover():
            print("discovering")
            return {}

    monkeypatch.setattr(talk, "PluginRegistry", NothingInstalled)

    assert talk.main(["body.yaml", "soul.yaml"]) == 2
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith("emet-talk: emet-sdk ") and lines[1] == "discovering"


def test_without_stats_the_board_is_not_read(tmp_path, monkeypatch, capsys):
    wav = write_wav(tmp_path / "n.wav", false_wake())
    stub_loaders(monkeypatch, body(wav), soul())
    read: list[bool] = []
    monkeypatch.setattr(board, "load_average", lambda: read.append(True))

    talk.main(["body.yaml", "soul.yaml"])

    assert read == [] and "  board " not in capsys.readouterr().out


# ------------------------------------------------------------- 0.5.7's lines


def test_each_exchange_ends_with_its_turn_line_under_stats(tmp_path, monkeypatch, capsys):
    """TT8 and OC1: `  (turn gap ...)` closes each exchange, and `--events`
    writes the same turn beside it, with no word said."""
    import json

    wav = write_wav(tmp_path / "two.wav", spoken(b"first", b"one") + spoken(b"second", b"two"))
    stub_loaders(monkeypatch, body(wav), soul())
    path = tmp_path / "talk.jsonl"

    rc = talk.main(["body.yaml", "soul.yaml", "--stats", "--events", str(path)])

    out = capsys.readouterr().out.splitlines()
    assert rc == 0
    turns = [i for i, line in enumerate(out) if line.startswith("  (turn gap ")]
    assert len(turns) == 2
    assert all(out[i - 1].startswith("  emet: ") for i in turns)
    records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    # A5's end-to-end check of 0.5.7: every record emet-talk writes is one
    # the shipped schema holds.
    from jsonschema import Draft202012Validator

    from emet_engine.events import SCHEMA

    validator = Draft202012Validator(json.loads(SCHEMA.read_text(encoding="utf-8")))
    for record in records:
        validator.validate(record)
    assert records[0]["program"] == "emet-talk"
    assert [r.get("kind") for r in records[1:]].count("turn") == 2
    assert records[-1]["kind"] == "footer"
    assert "first one" not in path.read_text(encoding="utf-8")


def test_events_without_stats_is_refused_with_exit_2(capsys, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert talk.main(["body.yaml", "soul.yaml", "--events", "run.jsonl"]) == 2
    assert capsys.readouterr().err == "emet-talk: --events writes what --stats prints; add --stats\n"
    assert list(tmp_path.iterdir()) == [], "refused before the file is opened"


def test_a_declined_reply_prints_no_empty_speaker_tag(tmp_path, monkeypatch, capsys):
    """L16: the speaker's tag is printed with the reply's first word, so a
    reply with none leaves no `  emet: ` line standing empty."""
    from emet_providers.mock import MockLanguageModel
    from emet_sdk.types import ReplyDone

    async def reply(self, prompt):
        yield ReplyDone(text="", stop_reason="refusal", model="mock")

    monkeypatch.setattr(MockLanguageModel, "reply", reply)
    wav = write_wav(tmp_path / "d.wav", spoken(b"hello"))
    stub_loaders(monkeypatch, body(wav), soul(persona={"lines": {"declined": "Not that one."}}))

    talk.main(["body.yaml", "soul.yaml"])

    out = capsys.readouterr().out.splitlines()
    assert "  emet: " not in out
    said = out.index("  you:  hello")
    assert out[said + 1 : said + 3] == ["  (the provider declined)", "  emet: Not that one."]


def test_the_speaker_tag_waits_for_the_first_word():
    import io
    from contextlib import redirect_stdout

    screen = io.StringIO()
    with redirect_stdout(screen):
        speaker = talk.Speaker("  emet: ")
        speaker.said("hello")
        speaker.delta("")
        speaker.close()
        speaker.delta("Hi")
        speaker.delta(" there.")
        speaker.close()
        speaker.close()
    assert screen.getvalue() == "  you:  hello\n  emet: Hi there.\n"


class _Terminal:
    """A stream that says it is a terminal, writing into a journal it
    shares with its partner, each write with the stream's name."""

    def __init__(self, name: str, journal: list[tuple[str, str]]) -> None:
        self.name = name
        self.journal = journal

    def write(self, text: str) -> int:
        self.journal.append((self.name, text))
        return len(text)

    def flush(self) -> None:
        pass

    def isatty(self) -> bool:
        return True


def test_stats_at_a_terminal_draws_the_live_line_and_guards_stderr(tmp_path, monkeypatch):
    """BVB3 stage 1 gives the live line to emet-talk as well: under --stats
    at a terminal it is drawn, a write to stderr while it is drawn clears it
    first, and both streams are the program's own again at exit."""
    wav = write_wav(tmp_path / "l.wav", spoken(b"hello"))
    stub_loaders(monkeypatch, body(wav), soul())
    journal: list[tuple[str, str]] = []
    screen, errors = _Terminal("out", journal), _Terminal("err", journal)
    monkeypatch.setattr("sys.stdout", screen)
    monkeypatch.setattr("sys.stderr", errors)
    real_start = ListenSession.start
    warned: list[bool] = []

    async def start(self):
        drawn = self.on_frame

        def frame(level, speech, quiet):
            drawn(level, speech, quiet)
            if not warned:
                warned.append(True)
                import sys

                print("  ! a warning in the middle of the run", file=sys.stderr)

        self.on_frame = frame
        await real_start(self)

    monkeypatch.setattr(ListenSession, "start", start)

    assert talk.main(["body.yaml", "soul.yaml", "--stats"]) == 0

    import sys

    assert sys.stdout is screen and sys.stderr is errors
    out = [text for name, text in journal if name == "out"]
    assert any(text.startswith("\r    ears ") for text in out), "the line was never drawn"
    at = journal.index(("err", "  ! a warning in the middle of the run"))
    before = [text for name, text in journal[:at] if name == "out"]
    assert before[-1] == "\r\x1b[K", "the warning landed on the drawn line"


def test_a_replay_file_that_will_not_open_is_refused_before_the_boot_tone(tmp_path, monkeypatch, capsys):
    """The refusal comes before the robot makes a sound: the file is opened
    before the rising pair plays, so the sink is handed nothing."""
    out = tmp_path / "said.wav"
    stub_loaders(monkeypatch, body(str(tmp_path / "nothere.wav"), str(out)), soul())

    assert talk.main(["body.yaml", "soul.yaml"]) == 1
    err = capsys.readouterr().err
    assert "the audio source 'wav' cannot start, so the robot would listen to nothing. It will not run." in err
    if out.exists():
        with wave.open(str(out), "rb") as w:
            assert w.getnframes() == 0, "the boot tone reached the sink before the refusal"


UNAVAILABLE = {"provider": "mock", "params": {
    "fail_on_start": True, "fault": "model_unavailable", "fault_detail": "The mock was told its model is retired."}}


def test_a_false_wake_is_silent_while_the_model_cannot_answer(tmp_path, monkeypatch, capsys):
    """Review finding engine-console/code#1, settled by the rule that a false
    wake is silent unless `persona.lines.nothing_heard` says otherwise: with
    the chat model unavailable, a wake with nobody speaking says nothing,
    where it said the unavailable line aloud (contract 0.5.7 section 9)."""
    out = str(tmp_path / "said.wav")
    manifest = body(write_wav(tmp_path / "f.wav", false_wake()), out)
    manifest["models"]["chat"] = UNAVAILABLE
    stub_loaders(monkeypatch, manifest, soul())

    assert talk.main(["body.yaml", "soul.yaml"]) == 0
    text = capsys.readouterr().out
    assert "cannot answer; nothing was sent" not in text
    assert "The part of me that thinks" not in text
    from emet_providers.mock import read_back

    with wave.open(out, "rb") as w:
        assert "The part of me that thinks" not in read_back(w.readframes(w.getnframes()))


def test_a_question_while_the_model_cannot_answer_still_gets_the_line(tmp_path, monkeypatch, capsys):
    """The other half of engine-console/code#1: a wake with speech still gets
    the unavailable line at the end of its turn (C5 (a))."""
    manifest = body(write_wav(tmp_path / "q.wav", spoken(b"what", b"time", b"is it")))
    manifest["models"]["chat"] = UNAVAILABLE
    stub_loaders(monkeypatch, manifest, soul())

    assert talk.main(["body.yaml", "soul.yaml"]) == 0
    text = capsys.readouterr().out
    assert "  (the language model cannot answer; nothing was sent to the transcriber or the model)" in text
    assert "  emet: The part of me that thinks has been switched off. My owner needs to choose another." in text


# ------------------------------------------------------------- 0.5.8's lines


class Written:
    """A distribution held in memory, its name, version and entry points, as
    discovery reads an installed one."""

    def __init__(self, name: str, version: str, entries: dict[str, dict[str, str]]) -> None:
        from importlib import metadata

        files = {
            "METADATA": f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n",
            "entry_points.txt": "".join(
                f"[{group}]\n" + "".join(f"{n} = {v}\n" for n, v in names.items()) for group, names in entries.items()
            ),
        }

        class Dist(metadata.Distribution):
            def read_text(self, filename):
                return files.get(filename)

            def locate_file(self, path):
                return Path(str(path))

        self.dist = Dist()


def installed_and(*extra: Written):
    """What is installed, and the written distributions after it."""
    from importlib.metadata import entry_points

    from emet_sdk.discovery import PluginRegistry

    groups = ("emet.actuators", "emet.sensors", "emet.locomotion", "emet.wake", "emet.audio",
              "emet.audio_out", "emet.stt", "emet.llm", "emet.tts")
    eps = [ep for group in groups for ep in entry_points(group=group)]
    eps += [ep for written in extra for ep in written.dist.entry_points]
    return PluginRegistry.from_entry_points(eps)


def use_registry(monkeypatch, registry) -> None:
    from types import SimpleNamespace

    monkeypatch.setattr(talk, "PluginRegistry", SimpleNamespace(discover=lambda: registry))


#: The mock language model, offered by a package of somebody else's: it
#: names no address, so its boot line says where it sends is not stated.
ACME = Written("acme-models", "1.0", {"emet.llm": {"acme": "emet_providers.mock:MockLanguageModel"}})


def test_a_plugin_that_names_no_address_is_not_stated_on_each_turn_and_in_the_footer(tmp_path, monkeypatch, capsys):
    """0.5.7's L78, answered yes as D27: the turn line and the footer say of
    such a stage what its boot line says, and never that nothing left the
    body; the events file names the stage and sums what it was handed."""
    import json

    from jsonschema import Draft202012Validator

    from emet_engine.events import SCHEMA

    manifest = body(write_wav(tmp_path / "two.wav", spoken(b"first", b"one") + spoken(b"second", b"two")))
    manifest["models"]["chat"] = {"provider": "acme"}
    stub_loaders(monkeypatch, manifest, soul())
    use_registry(monkeypatch, installed_and(ACME))
    path = tmp_path / "talk.jsonl"

    assert talk.main(["body.yaml", "soul.yaml", "--stats", "--events", str(path)]) == 0

    out = capsys.readouterr().out.splitlines()
    assert any(line.startswith("  answers  acme") and line.endswith(", where it sends is not stated, from acme-models 1.0")
               for line in out)
    turns = [line for line in out if line.startswith("  (turn gap ")]
    assert len(turns) == 2
    assert all(re.search(r"; \d+ characters to the language model, where it sends is not stated\)$", t) for t in turns)
    assert not any("nothing left the body" in line for line in out)
    sent = [line for line in out if line.startswith("  sent ")]
    assert len(sent) == 1 and re.fullmatch(
        r"  sent          \d+ characters to the language model, where it sends is not stated", sent[0])
    records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    validator = Draft202012Validator(json.loads(SCHEMA.read_text(encoding="utf-8")))
    for record in records:
        validator.validate(record)
    assert records[0]["version"] == "1.1"
    assert [r["not_stated"] for r in records if r.get("kind") == "turn"] == [["llm"], ["llm"]]
    handed = sum(r["llm_chars"] for r in records if r.get("kind") == "turn")
    assert records[-1]["not_stated"] == [{"stage": "llm", "chars": handed}] and records[-1]["sent"] == []


def test_emets_own_plugins_are_never_not_stated(tmp_path, monkeypatch, capsys):
    stub_loaders(monkeypatch, body(write_wav(tmp_path / "one.wav", spoken(b"first", b"one"))), soul())

    assert talk.main(["body.yaml", "soul.yaml", "--stats"]) == 0

    out = capsys.readouterr().out
    assert "not stated" not in out
    assert "nothing left the body)" in out and "  sent          nothing left the body" in out


def versioned_wake(monkeypatch) -> None:
    """A wake engine whose plugin reads its version, as A1's sherpa-onnx
    plugin does (`sherpa-onnx 2.0.3`): the mock, answering to another name,
    in a module discovery can import."""
    import sys
    from types import ModuleType

    from emet_sdk.types import WakeDescriptor

    from emet_hal.mock import MockWake

    class VersionedWake(MockWake):
        engine = "acme-wake"

        def describe(self) -> WakeDescriptor:
            described = super().describe()
            return WakeDescriptor(engine="acme-wake 1.2.0", phrases=described.phrases, healthy=described.healthy)

    module = ModuleType("a9_versioned_wake")
    module.VersionedWake = VersionedWake  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "a9_versioned_wake", module)


VERSIONED_WAKE = Written("acme-wake", "1.2.0", {"emet.wake": {"acme-wake": "a9_versioned_wake:VersionedWake"}})


def test_the_wake_line_names_the_engine_as_its_plugin_describes_it(tmp_path, monkeypatch, capsys):
    """The `wake` boot line prints `describe().engine`, as contract 0.5.8 section 2 says."""
    versioned_wake(monkeypatch)
    manifest = body(write_wav(tmp_path / "w.wav", false_wake()))
    manifest["audio"]["wake"] = {"engine": "acme-wake", "params": {}}
    stub_loaders(monkeypatch, manifest, soul())
    use_registry(monkeypatch, installed_and(VERSIONED_WAKE))

    assert talk.main(["body.yaml", "soul.yaml"]) == 0
    assert "  wake     acme-wake 1.2.0 on wav, 16000 Hz" in capsys.readouterr().out.splitlines()


def test_the_wake_line_of_pocketsphinx_and_the_mock_is_unchanged(tmp_path, monkeypatch, capsys):
    """Their descriptors name the engine as the manifest does, so the line
    reads as it did before 0.5.8."""
    from types import SimpleNamespace

    from emet_sdk.types import WakeDescriptor

    from emet_hal.pocketsphinx_wake import PocketSphinxWake

    pocketsphinx = PocketSphinxWake({"engine": "pocketsphinx", "params": {}}, PHRASE)
    assert cli.wake_engine(SimpleNamespace(descriptor=pocketsphinx.describe(), engine_name="pocketsphinx")) == (
        "pocketsphinx")
    assert cli.wake_engine(SimpleNamespace(descriptor=WakeDescriptor(engine=""), engine_name="acme")) == "acme"
    stub_loaders(monkeypatch, body(write_wav(tmp_path / "m.wav", false_wake())), soul())
    assert talk.main(["body.yaml", "soul.yaml"]) == 0
    assert "  wake     mock on wav, 16000 Hz" in capsys.readouterr().out.splitlines()


#: A source that is no file: the wav source under another name, so the run
#: counts as one on a sound card, as the microphone's does.
CARD = Written("acme-card", "1.0", {"emet.audio": {"card": "emet_hal.audio:WavSource"}})
MIC_ON = "Mic: Capture 16 [100%] [23.81dB] [on]; Auto Gain Control: Playback [on]"
MIC_OFF = "Mic: Capture 16 [100%] [23.81dB] [on]; Auto Gain Control: Playback [off]"
MIC_SCONTENTS = (
    "Simple mixer control 'Mic',0\n  Capabilities: cvolume cvolume-joined cswitch cswitch-joined\n"
    "  Capture channels: Mono\n  Limits: Capture 0 - 16\n  Mono: Capture 16 [100%] [23.81dB] [on]\n"
    "Simple mixer control 'Auto Gain Control',0\n  Capabilities: pswitch pswitch-joined\n"
    "  Playback channels: Mono\n  Mono: Playback [AGC]\n"
)


def on_a_card(monkeypatch, tmp_path, agc=("on", "on")) -> list[str]:
    """`amixer` and the card list of the reference body, card 3 giving one
    reading before the session starts and one at the footer. Returns the
    phase of the run each reading was taken in."""
    cards = tmp_path / "cards"
    cards.write_text(" 3 [Device         ]: USB-Audio - USB PnP Sound Device\n", encoding="utf-8")
    monkeypatch.setattr(board, "ASOUND_CARDS", cards)
    phase, phases = {"now": "boot"}, []
    readings = iter(agc)
    real_start, real_footer = ListenSession.start, talk.print_run_footer

    async def start(self):
        phase["now"] = "running"
        await real_start(self)

    def footer(*a, **kw):
        phase["now"] = "footer"
        return real_footer(*a, **kw)

    def run(card: int) -> str:
        phases.append(phase["now"])
        return MIC_SCONTENTS.replace("AGC", next(readings))

    monkeypatch.setattr(ListenSession, "start", start)
    monkeypatch.setattr(talk, "print_run_footer", footer)
    monkeypatch.setattr(board, "find_amixer", lambda: run)
    return phases


def card_body(tmp_path) -> dict:
    manifest = body(write_wav(tmp_path / "c.wav", spoken(b"what", b"time")))
    manifest["audio"]["input"] = {"source": "card", "device": "plughw:CARD=Device,DEV=0",
                                  "params": {"path": str(tmp_path / "c.wav")}}
    return manifest


def test_stats_on_a_sound_card_prints_its_capture_controls_after_the_board(tmp_path, monkeypatch, capsys):
    """AF1 stage 1: read before the session starts and again at the footer,
    printed after the `board` lines in the manifest's own words, and written
    to the events file."""
    import json

    stub_loaders(monkeypatch, card_body(tmp_path), soul())
    use_registry(monkeypatch, installed_and(CARD))
    phases = on_a_card(monkeypatch, tmp_path)
    monkeypatch.setattr(board, "load_average", lambda: (0.07, 0.06, 0.05))
    path = tmp_path / "card.jsonl"

    assert talk.main(["body.yaml", "soul.yaml", "--stats", "--events", str(path)]) == 0

    rows = capsys.readouterr().out.splitlines()
    verdict = next(i for i, row in enumerate(rows) if row.startswith("  verdict "))
    assert rows[verdict - 3:verdict] == [
        "  board         at start: load 0.07 0.06 0.05",
        "  board         at end:   load 0.07 0.06 0.05",
        f"  capture       card 3 (Device): {MIC_ON}",
    ]
    assert phases == ["boot", "footer"]
    footer = json.loads(path.read_text(encoding="utf-8").splitlines()[-1])
    assert footer["capture"] == [{"card": 3, "id": "Device", "start": MIC_ON, "end": MIC_ON}]


def test_a_control_changed_during_the_run_is_printed_at_start_and_at_end(tmp_path, monkeypatch, capsys):
    stub_loaders(monkeypatch, card_body(tmp_path), soul())
    use_registry(monkeypatch, installed_and(CARD))
    on_a_card(monkeypatch, tmp_path, agc=("on", "off"))

    assert talk.main(["body.yaml", "soul.yaml", "--stats"]) == 0

    assert [row for row in capsys.readouterr().out.splitlines() if row.startswith("  capture ")] == [
        f"  capture       card 3 (Device) at start: {MIC_ON}",
        f"  capture       card 3 (Device) at end:   {MIC_OFF}",
    ]


@pytest.mark.parametrize("flags", [["--stats"], ["--stats", "--replay"]], ids=["wav", "replay"])
def test_a_replay_reads_no_capture_control(tmp_path, monkeypatch, capsys, flags):
    """A file's audio was captured by no card of this machine, so a replay
    prints no capture line and asks `amixer` nothing."""
    import json

    wav = write_wav(tmp_path / "r.wav", spoken(b"what", b"time"))
    stub_loaders(monkeypatch, body(wav), soul())
    asked: list[str] = []
    monkeypatch.setattr(board, "find_amixer", lambda: asked.append("amixer"))
    path = tmp_path / "r.jsonl"
    argv = [*flags, wav] if "--replay" in flags else list(flags)
    events = ["--events", str(path)] if "--stats" in flags else []

    assert talk.main(["body.yaml", "soul.yaml", *argv, *events]) == 0

    assert asked == [] and "  capture " not in capsys.readouterr().out
    if events:
        assert json.loads(path.read_text(encoding="utf-8").splitlines()[-1])["capture"] is None


def test_a_run_on_a_sound_card_without_stats_reads_no_capture_control(tmp_path, monkeypatch, capsys):
    """Without `--stats` nothing prints the controls, so `amixer` is asked
    nothing, on a sound card as on a file."""
    stub_loaders(monkeypatch, card_body(tmp_path), soul())
    use_registry(monkeypatch, installed_and(CARD))
    phases = on_a_card(monkeypatch, tmp_path)

    assert talk.main(["body.yaml", "soul.yaml"]) == 0

    out = capsys.readouterr().out
    assert "  wake     mock on card, 16000 Hz" in out.splitlines()
    assert phases == [] and "  capture " not in out
