"""tools/bank/replay.py: what it reads from a replay, the checks that stop a
replay it cannot trust, its guards, and its goldens."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import random
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import manifest as bank_files
import replay
from conftest import BANK_TOOLS, real_bank_search

RATE, FS = 16000, 1280
FB = 2 * FS


def noise(seconds: float, seed: int = 1) -> bytes:
    """Random samples, so no two frames of a test recording are alike."""
    rnd = random.Random(seed)
    n = int(seconds * RATE)
    return b"".join(rnd.randrange(-3000, 3000).to_bytes(2, "little", signed=True) for _ in range(n))


def engine_turn(pcm: bytes, end_frame: int, lag_ms: float, name_ms: float, after: int) -> bytes:
    """A turn's bytes as the session feeds them: the handover (the last
    `lag_ms` before the wake's frame end, its first `name_ms` silenced,
    padded to whole frames), then `after` frames read on from the wake."""
    end = 2 * end_frame * FS
    heard, name = 2 * int(lag_ms * 16), 2 * int(name_ms * 16)
    tail = bytes(name) + pcm[end - heard + name:end]
    return bytes((-len(tail)) % FB) + tail + pcm[end:end + after * FB]


def turn_record(n: int, raw: bytes) -> dict:
    return {"turn": n, "bytes": len(raw), "feed_sizes": [FB] * (len(raw) // FB),
            "fed_sha256": hashlib.sha256(raw).hexdigest(), "cassette": None, "final": "", "partials": 0, "raw": raw}


CONSOLE = """\
emet-listen: emet-sdk 0.5.5, emet-hal 0.5.5, emet-providers 0.5.5, emet-engine 0.5.5; revision abc, working tree matches
listening for 'hey emet'
  engine   pocketsphinx
  source   wav
  audio    16000 Hz, 80 ms frames
  stt      mock (streaming)

  heard 'hey emet'  (confidence 1.00)
    lag 170 ms, name cut 0 ms, level stop alone 0 ms
    then 1.8s of speech, ended on silence
    said nothing the provider could make out
  heard 'hey emet'  (confidence 1.00)
    lag 190 ms, name cut 130 ms, level stop alone 130 ms
    then 1.0s of speech, ended on silence
    said nothing the provider could make out

source ended. heard it 2 time(s).

  frames        50  (4.0s of audio)
  wakes         2   turns 2
  name cut      1 of 2 handover(s)   mean 130 ms   max 130   (the end of the name written as silence)
  verdict       kept up
"""


def a_doc(pcm: bytes) -> dict:
    frames = len(pcm) // 2
    return {
        "format": "emet-bank/1", "id": "t-0.1", "path": "../rec/t-0.1.wav", "sha256": "0" * 64,
        "sample_rate": RATE, "channels": 1, "bits": 16, "frames": frames, "duration_s": frames / RATE,
        "recorded": "2026-10-27", "start_time": None, "device": None, "capture_level": None,
        "room": "unrecorded", "position": None, "distance": "near", "distance_m": None, "facing": None,
        "speaker": "s01", "noise": None, "kind": "takes", "lead_s": 0.0, "prompt_every_s": 2.0,
        "made_with": "a test",
        "takes": [
            {"id": f"t-0.1/0{i + 1}", "kind": "one_breath", "text": "hey emet, stop", "question": "stop",
             "first_sound": "s", "slot": {"start": i * 2 * RATE, "end": (i + 1) * 2 * RATE},
             "expect_wake": True, "retake_of": None, "exclude": None}
            for i in range(2)
        ],
    }


@pytest.fixture
def run():
    """A recording, its manifest, the console and the turns of two wakes:
    frame 10 at a lag of 170 ms, and frame 30 at 190 ms with 130 ms cut."""
    pcm = noise(4.0)
    turns = [turn_record(1, engine_turn(pcm, 10, 170, 0, 5)), turn_record(2, engine_turn(pcm, 30, 190, 130, 4))]
    return a_doc(pcm), pcm, CONSOLE, turns


# ---------------------------------------------------------- reading a run


def test_a_run_is_read_wake_by_wake(run):
    doc, pcm, console, turns = run
    record = replay.read_run(doc, pcm, console, turns)
    assert record["footer"] == {"frames": 50, "wakes": 2, "turns": 2, "name_cut": "1 of 2"}
    first, second = record["wakes"]
    assert (first["take"], first["wake_end_sample"], first["lag_ms"], first["name_ms"]) == ("t-0.1/01", 12800, 170, 0)
    assert (second["take"], second["wake_end_sample"], second["name_ms"], second["level_ms"]) == ("t-0.1/02", 38400, 130, 130)
    assert first["handover_sha256"] == hashlib.sha256(turns[0]["raw"][:3 * FB]).hexdigest()
    assert first["fed_sha256"] == turns[0]["fed_sha256"] and first["cut_short"] is False
    assert record["identity"].startswith("emet-listen: ")
    assert record["all_fed_sha256"] == hashlib.sha256(turns[0]["raw"] + turns[1]["raw"]).hexdigest()


def test_a_tail_cut_short_is_read_as_heard(run):
    doc, pcm, _, _ = run
    console = CONSOLE.replace("    lag 190 ms, name cut 130 ms, level stop alone 130 ms",
                              "    lag 700 ms, name cut 0 ms, level stop alone 0 ms; the last 640 ms handed over as heard")
    console = console.replace("name cut      1 of 2", "name cut      0 of 2")
    turns = [turn_record(1, engine_turn(pcm, 10, 170, 0, 5)), turn_record(2, engine_turn(pcm, 30, 640, 0, 4))]
    second = replay.read_run(doc, pcm, console, turns)["wakes"][1]
    assert (second["lag_ms"], second["heard_ms"], second["cut_short"]) == (700, 640, True)


def test_a_handover_that_is_not_the_recordings_cut_stops_the_run(run):
    doc, pcm, console, turns = run
    raw = bytearray(turns[1]["raw"])
    raw[2 * FB - 2] ^= 1  # one sample inside the handover
    turns[1] = turn_record(2, bytes(raw))
    with pytest.raises(replay.RunProblem, match="wake 2: the handover fed is not the recording's"):
        replay.read_run(doc, pcm, console, turns)


def test_a_misread_name_cut_stops_the_run(run):
    doc, pcm, console, turns = run
    with pytest.raises(replay.RunProblem, match="the handover fed is not the recording's"):
        replay.read_run(doc, pcm, console.replace("name cut 130 ms", "name cut 120 ms"), turns)


def test_bytes_fed_after_the_handover_must_be_the_recordings(run):
    doc, pcm, console, turns = run
    raw = bytearray(turns[0]["raw"])
    raw[-1] ^= 1  # the last frame read after the wake
    turns[0] = turn_record(1, bytes(raw))
    with pytest.raises(replay.RunProblem, match="nowhere in the recording"):
        replay.read_run(doc, pcm, console, turns)


def test_counts_that_disagree_stop_the_run(run):
    doc, pcm, console, turns = run
    with pytest.raises(replay.RunProblem, match="the mock recorded 1 turns"):
        replay.read_run(doc, pcm, console, turns[:1])
    with pytest.raises(replay.RunProblem, match="no --stats footer"):
        replay.read_run(doc, pcm, console.split("source ended")[0], turns)


def test_a_line_under_no_wake_stops_the_run(run):
    doc, pcm, console, turns = run
    moved = console.replace("    then 1.8s of speech, ended on silence\n", "")
    moved = moved.replace("    said nothing the provider could make out\n  heard",
                          "    said nothing the provider could make out\n"
                          "    lag 170 ms, name cut 0 ms, level stop alone 0 ms\n  heard", 1)
    with pytest.raises(replay.RunProblem, match="a line under no wake"):
        replay.read_run(doc, pcm, moved, turns)


def test_the_header_must_say_wav_and_mock(run):
    doc, pcm, console, turns = run
    with pytest.raises(replay.RunProblem, match="transcriber is 'deepgram'"):
        replay.read_run(doc, pcm, console.replace("stt      mock", "stt      deepgram"), turns)
    with pytest.raises(replay.RunProblem, match="source is 'microphone'"):
        replay.read_run(doc, pcm, console.replace("source   wav", "source   microphone"), turns)


@pytest.mark.parametrize("line, provider", [
    ("  stt      mock (streaming)", "mock"),
    ("  stt      mock (streaming), on this body, from emet-providers 0.5.7", "mock"),
    ("  stt      mock, model nova-3 (streaming)", "mock"),
    ("  stt      mock(batch)", "mock"),
    ("  stt      deepgram (streaming), model nova-3, at api.deepgram.com, key EMET_DEEPGRAM_KEY, "
     "from emet-providers 0.5.7", "deepgram"),
    ("  stt      ", None),
])
def test_the_stt_line_names_its_provider_up_to_a_space_a_comma_or_a_bracket(line, provider):
    """Contract 0.5.7 section 3.1: the line goes on after the mode with its
    place and origin, and a comma straight after the name never joins it,
    as `body_log_check.py` and `run.py` read the same lines."""
    assert replay.read_console(line)["header"]["stt"] == provider
    assert replay.provider_of(line) == provider


def test_a_run_whose_boot_lines_name_their_place_and_origin_is_read(run):
    doc, pcm, console, turns = run
    console = console.replace("  stt      mock (streaming)",
                              "  stt      mock (streaming), on this body, from emet-providers 0.5.7")
    console = console.replace("  source   wav", "  source   wav, recording.wav")
    assert replay.read_run(doc, pcm, console, turns)["footer"]["wakes"] == 2
    with pytest.raises(replay.RunProblem, match="transcriber is 'deepgram', not mock"):
        replay.read_run(doc, pcm, console.replace("stt      mock (", "stt      deepgram, model nova-3 ("), turns)


def test_the_footers_stt_line_is_never_the_boot_line():
    footer = "  stt final     mean 410 ms   max 520   (2 turn(s))"
    assert replay.read_console(footer)["header"]["stt"] is None


def test_a_wake_outside_every_slot_has_no_take(run):
    doc, pcm, console, turns = run
    doc["takes"] = doc["takes"][1:]
    assert replay.read_run(doc, pcm, console, turns)["wakes"][0]["take"] is None


def test_turns_on_disk_are_checked_against_their_index(tmp_path):
    raw = noise(0.5)
    (tmp_path / "turn-0001.raw").write_bytes(raw)
    line = {"turn": 1, "bytes": len(raw), "feed_sizes": [len(raw)], "fed_sha256": "0" * 64,
            "cassette": None, "final": "", "partials": 0}
    (tmp_path / "turns.jsonl").write_text(json.dumps(line) + "\n", encoding="utf-8")
    with pytest.raises(replay.RunProblem, match="do not hash to"):
        replay.read_turns(tmp_path)
    line["fed_sha256"] = hashlib.sha256(raw).hexdigest()
    (tmp_path / "turns.jsonl").write_text(json.dumps(line) + "\n", encoding="utf-8")
    assert replay.read_turns(tmp_path)[0]["raw"] == raw


# ------------------------------------------------------------- comparing


def golden_of(record: dict, doc: dict) -> dict:
    return replay.golden_doc(doc, record, {"threshold": "1e-15", "start_mean": "carried",
                                           "cmninit": replay.MEANS["carried"], "flags": replay.FLAGS},
                             "win32-amd64")


def test_a_golden_is_a_sound_file_and_compares_equal_to_itself(run):
    doc, pcm, console, turns = run
    doc["sha256"] = "1" * 64
    golden = golden_of(replay.read_run(doc, pcm, console, turns), doc)
    assert bank_files.problems(golden, "golden") == []
    assert replay.compare(golden, copy.deepcopy(golden)) == []


def test_every_changed_wake_is_one_line(run):
    doc, pcm, console, turns = run
    doc["sha256"] = "1" * 64
    old = golden_of(replay.read_run(doc, pcm, console, turns), doc)
    new = copy.deepcopy(old)
    new["wakes"][1]["lag_ms"] = 200.0
    new["wakes"][1]["handover_sha256"] = "2" * 64
    new["footer"]["name_cut"] = "0 of 2"
    lines = replay.compare(old, new)
    assert lines == ["t-0.1 footer: name_cut \"1 of 2\" -> \"0 of 2\"",
                     "t-0.1 wake 2 (t-0.1/02): lag_ms 190 -> 200, handover_sha256 " + old["wakes"][1]["handover_sha256"][:8] + " -> 22222222"]
    gone = copy.deepcopy(old)
    gone["wakes"].pop()
    assert replay.compare(old, gone) == ["t-0.1 wake 2: gone, was take t-0.1/02 at sample 38400"]


WAKE_CHANGES = {
    "take": "t-0.1/09", "wake_end_sample": 1, "lag_ms": 999.0, "name_ms": 999.0, "level_ms": 999.0,
    "heard_ms": 999.0, "cut_short": True, "handover_sha256": "9" * 64, "fed_sha256": "8" * 64,
    "final": "a word", "cassette": "hit",
}


@pytest.mark.parametrize("key", list(WAKE_CHANGES))
def test_any_field_of_a_wake_that_changes_is_named(run, key):
    doc, pcm, console, turns = run
    doc["sha256"] = "1" * 64
    old = golden_of(replay.read_run(doc, pcm, console, turns), doc)
    assert set(WAKE_CHANGES) == set(old["wakes"][0]) - {"n"}
    new = copy.deepcopy(old)
    new["wakes"][0][key] = WAKE_CHANGES[key]
    lines = replay.compare(old, new)
    assert len(lines) == 1 and lines[0].startswith("t-0.1 wake 1 ") and f" {key} " in lines[0], lines


@pytest.mark.parametrize("part, key, value", [
    ("footer", "frames", 49), ("footer", "wakes", 3), ("footer", "turns", 3), ("footer", "name_cut", "2 of 2"),
    ("conditions", "threshold", "1e-20"), ("conditions", "start_mean", "default"), ("conditions", "cmninit", None),
    ("conditions", "flags", ["--replay"]),
])
def test_any_field_of_the_footer_or_conditions_that_changes_is_named(run, part, key, value):
    doc, pcm, console, turns = run
    doc["sha256"] = "1" * 64
    old = golden_of(replay.read_run(doc, pcm, console, turns), doc)
    new = copy.deepcopy(old)
    new[part][key] = value
    lines = replay.compare(old, new)
    assert len(lines) == 1 and lines[0].startswith(f"t-0.1 {part}: {key} "), lines


def test_a_wake_is_placed_after_everything_the_turn_before_read(run):
    """Turn 2's bytes also sit inside the audio turn 1 read on from its
    wake; the second wake is where turn 2 was, after turn 1's audio."""
    doc, _, _, _ = run
    pcm = bytearray(noise(4.0))
    pcm[15 * FB:18 * FB] = pcm[40 * FB:43 * FB]
    pcm = bytes(pcm)
    console = CONSOLE.replace("    lag 170 ms, name cut 0 ms, level stop alone 0 ms\n", "").replace(
        "    lag 190 ms, name cut 130 ms, level stop alone 130 ms\n", "").replace(
        "  name cut      1 of 2 handover(s)   mean 130 ms   max 130   (the end of the name written as silence)\n", "")
    turns = [turn_record(1, pcm[10 * FB:20 * FB]), turn_record(2, pcm[40 * FB:43 * FB])]
    wakes = replay.read_run(doc, pcm, console, turns)["wakes"]
    assert [w["wake_end_sample"] for w in wakes] == [10 * FS, 40 * FS]


def test_bytes_found_in_two_places_stop_the_run():
    clip = noise(2.0)
    pcm = clip + clip  # frames 25 to 49 repeat 0 to 24, byte for byte
    turn = turn_record(1, pcm[10 * FB:15 * FB])
    with pytest.raises(replay.RunProblem, match=r"at frames \[10, 35\]; which one the wake was cannot be told"):
        replay.locate_wake(turn, 0, pcm, FB, replay.frame_index(pcm, FB), 0)


def test_a_golden_of_another_recording_is_never_compared(run):
    doc, pcm, console, turns = run
    doc["sha256"] = "1" * 64
    old = golden_of(replay.read_run(doc, pcm, console, turns), doc)
    new = {**copy.deepcopy(old), "sha256": "3" * 64}
    assert replay.compare(old, new) == ["t-0.1: the golden was made from another recording (11111111, this is 33333333)"]


def test_the_body_written_for_a_replay_is_the_harmless_one(tmp_path):
    from emet_sdk.validate import load_yaml

    path = tmp_path / "body.yaml"
    path.write_text(replay.body_yaml(replay.MEANS["carried"], "1e-15", tmp_path / "t u", None, None), encoding="utf-8")
    body = load_yaml(path)
    assert body["audio"]["output"]["sink"] == "null"
    assert body["audio"]["wake"]["params"] == {"threshold": 1e-15, "cmninit": replay.MEANS["carried"]}
    assert body["models"]["stt"] == {"provider": "mock", "params": {"record_turns": str(tmp_path / "t u")}}
    path.write_text(replay.body_yaml(None, "1e-20", tmp_path, "c.json", {"provider": "deepgram"}), encoding="utf-8")
    body = load_yaml(path)
    assert "cmninit" not in body["audio"]["wake"]["params"] and body["audio"]["wake"]["params"]["threshold"] == 1e-20
    assert body["models"]["stt"]["params"]["cassette_request"] == {"provider": "deepgram"}


# ------------------------------------------------------------------ guards

GUARD_PROBE = """
import asyncio, socket, sys, _socket
sys.path.insert(0, sys.argv[1])
import replay
refused = []
replay.install_guards(refused)
try:
    import sounddevice
    print("sounddevice imported")
except ImportError:
    print("no sounddevice")

def attempt(what, fn):
    try:
        fn()
        print(what, "connected")
    except OSError as exc:
        print(what, "refused", type(exc).__name__)

for host in ("192.0.2.1", "api.deepgram.com"):
    attempt("create_connection " + host, lambda: socket.create_connection((host, 443), timeout=1))
attempt("socket.socket", lambda: socket.socket().connect(("192.0.2.1", 443)))
attempt("_socket.socket", lambda: _socket.socket().connect(("192.0.2.1", 443)))

async def through_the_loop():
    # A literal address skips the loop's name lookup, so this reaches the
    # loop's own connect: ConnectEx under the proactor on Windows.
    await asyncio.wait_for(asyncio.open_connection("192.0.2.1", 443), 2)

attempt("asyncio", lambda: asyncio.run(through_the_loop()))
a, b = socket.socketpair()
a.sendall(b"x")
print("loopback", b.recv(1))
print("counted", len(refused))
"""


def test_the_guards_refuse_the_network_and_portaudio_and_keep_loopback(tmp_path):
    """Every way out is refused before a packet leaves: a name lookup, a
    Python socket, the C socket under it, and the event loop's own connect
    (ConnectEx on Windows, which no socket audit event sees). Loopback
    stays open for the loop's self-pipe."""
    probe = tmp_path / "probe.py"
    probe.write_text(GUARD_PROBE, encoding="utf-8")
    out = subprocess.run([sys.executable, str(probe), str(BANK_TOOLS)], capture_output=True, text=True, timeout=60).stdout
    assert "no sounddevice" in out
    assert "create_connection 192.0.2.1 refused PermissionError" in out
    assert "create_connection api.deepgram.com refused PermissionError" in out
    assert "socket.socket refused PermissionError" in out and "_socket.socket refused PermissionError" in out
    assert "asyncio refused PermissionError" in out
    assert "loopback b'x'" in out
    assert "counted 5" in out


def fake_child(tmp_path: Path, monkeypatch, result: dict) -> None:
    """A fake of replay_one's child process, which writes `result` and exits 0."""

    def run(cmd, **kwargs):
        cfg = json.loads(Path(cmd[-1]).read_text(encoding="utf-8"))
        Path(cfg["result"]).write_text(json.dumps(result), encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(replay.subprocess, "run", run)


def conditions() -> dict:
    return {"threshold": "1e-15", "start_mean": "carried", "cmninit": replay.MEANS["carried"], "flags": replay.FLAGS}


def test_a_run_that_tried_the_network_fails(tmp_path, monkeypatch):
    fake_child(tmp_path, monkeypatch, {"exit": 0, "refused": ["connect 192.0.2.1"], "preflight": []})
    with pytest.raises(replay.RunProblem, match="1 network attempt"):
        replay.replay_one(a_doc(noise(1.0)), tmp_path / "x.wav", tmp_path / "work", conditions(), None, None)


def test_a_run_refused_before_it_started_fails(tmp_path, monkeypatch):
    fake_child(tmp_path, monkeypatch, {"exit": None, "refused": [], "preflight": ["the sink is 'speaker', not null"]})
    with pytest.raises(replay.RunProblem, match="refused before the run: the sink is 'speaker'"):
        replay.replay_one(a_doc(noise(1.0)), tmp_path / "x.wav", tmp_path / "work", conditions(), None, None)


def child_config(tmp_path: Path) -> Path:
    cfg = {name: str(tmp_path / name) for name in ("manifest", "soul", "wav", "keys", "state", "console", "result")}
    path = tmp_path / "config.json"
    path.write_text(json.dumps(cfg), encoding="utf-8")
    return path


def test_the_child_guards_then_preflights_then_runs_with_the_empty_keys_file(tmp_path, monkeypatch):
    import emet_engine.cli

    calls: list = []
    monkeypatch.setattr(replay, "install_guards", lambda refused: calls.append("guards"))
    monkeypatch.setattr(replay, "preflight", lambda m, s, engine: calls.append(("preflight", str(m), str(s), engine)) or [])
    monkeypatch.setattr(emet_engine.cli, "main", lambda argv: calls.append(("main", argv)) or 0)
    path = child_config(tmp_path)
    assert replay.run_child(path) == 0
    t = str(tmp_path)
    assert calls[0] == "guards"
    assert calls[1] == ("preflight", f"{t}{replay.os.sep}manifest", f"{t}{replay.os.sep}soul", "pocketsphinx")
    assert calls[2][1] == [str(tmp_path / "manifest"), str(tmp_path / "soul"), "--replay", str(tmp_path / "wav"),
                           "--transcribe", "--stats", "--keys", str(tmp_path / "keys"), "--state", str(tmp_path / "state")]
    assert json.loads((tmp_path / "result").read_text(encoding="utf-8"))["exit"] == 0


def test_the_child_never_runs_when_the_preflight_refuses(tmp_path, monkeypatch):
    import emet_engine.cli

    monkeypatch.setattr(replay, "install_guards", lambda refused: None)
    monkeypatch.setattr(replay, "preflight", lambda m, s, engine: ["the transcriber is 'deepgram', not mock"])
    monkeypatch.setattr(emet_engine.cli, "main", lambda argv: pytest.fail("ran past a refused preflight"))
    replay.run_child(child_config(tmp_path))
    result = json.loads((tmp_path / "result").read_text(encoding="utf-8"))
    assert result == {"exit": None, "refused": [], "preflight": ["the transcriber is 'deepgram', not mock"]}


def test_preflight_refuses_a_real_sink_and_a_real_transcriber(tmp_path):
    pytest.importorskip("emet_hal")
    body, soul = tmp_path / "body.yaml", tmp_path / "soul.yaml"
    soul.write_text(replay.SOUL_YAML, encoding="utf-8")
    body.write_text(replay.body_yaml(None, "1e-15", tmp_path / "turns", None, None), encoding="utf-8")
    assert replay.preflight(body, soul) == []
    body.write_text(body.read_text(encoding="utf-8").replace('sink: "null"', 'sink: "speaker"'), encoding="utf-8")
    assert replay.preflight(body, soul) == ["the sink is 'speaker', not null"]
    body.write_text(replay.body_yaml(None, "1e-15", tmp_path / "turns", None, None).replace(
        "provider: mock", "provider: deepgram"), encoding="utf-8")
    assert replay.preflight(body, soul) == ["the transcriber is 'deepgram', not mock"]
    body.write_text(replay.body_yaml(None, "1e-15", tmp_path / "turns", None, None), encoding="utf-8")
    assert replay.preflight(body, soul, "sherpa-onnx") == ["the wake engine is 'pocketsphinx', not sherpa-onnx"]


# --------------------------------------------------------- whole replays


def tiny_bank(tmp_path: Path) -> Path:
    from conftest import write_wav

    wav = write_wav(tmp_path / "rec" / "t-0.1.wav", noise(4.0))
    doc = a_doc(noise(4.0))
    doc["sha256"] = bank_files.sha256_file(wav)
    root = tmp_path / "bank"
    bank_files.write(root / "manifests" / "t-0.1.json", doc, "manifest")
    bank_files.write(root / "bank.json", {
        "format": "emet-bank/1", "version": "2026-10-27", "files": ["manifests/t-0.1.json"],
        "rooms": {"unrecorded": {"description": "no record names the room"}},
        "speakers": {"s01": {"consent": "consent/s01.txt"}}}, "bank")
    return root


def test_a_bank_and_the_other_kinds_golden_folder_are_refused_before_any_replay(tmp_path, monkeypatch, capsys):
    """A generated bank against bank v0's folder would print NO GOLDEN for
    every recording, and with --update write gen-*.json among bank v0's:
    each pairing the wrong way round is refused, naming the right one.

    The folder is named from the repository's root, so the expected words
    are built from the folder the bank tools sit in: `tools/bank` in the
    tree, and `mutants/bank` in mutmut's copy, where the tools' entries sit
    at the copy's root (0.5.6 ledger L127, 0.5.7 L28)."""
    bank = Path(replay.__file__).resolve().parent
    shown = (bank / "golden" / "generated").relative_to(bank.parent.parent).as_posix()
    assert shown.endswith("bank/golden/generated")
    if bank.parent.name == "tools":
        assert shown == "tools/bank/golden/generated"
    root = tiny_bank(tmp_path)
    ran: list = []

    def fake(*args):
        ran.append(args)
        raise replay.RunProblem("stopped by the test")

    monkeypatch.setattr(replay, "replay_one", fake)
    index = json.loads((root / "bank.json").read_text(encoding="utf-8"))
    assert replay.main([str(root), "--golden", str(replay.GENERATED_GOLDEN)]) == 1
    assert (f"{shown} holds the generated bank's goldens, and this bank is a recorded one"
            in capsys.readouterr().err)
    index["speakers"] = {"g01": {"voice": "voices/g01.json"}}
    (root / "bank.json").write_text(json.dumps(index), encoding="utf-8")
    for update in ([], ["--update"]):
        assert replay.main([str(root), *update]) == 1
        assert (f"a generated bank's goldens are in {shown}; give --golden {shown}"
                in capsys.readouterr().err)
    assert ran == [], "nothing was replayed"
    assert replay.main([str(root), "--golden", str(tmp_path / "scratch-golden")]) == 1
    assert len(ran) == 1, "a folder of the caller's own is taken as given"


def test_update_then_compare_on_a_recording_with_no_wake(tmp_path, capsys):
    """The whole path, emet-listen included: no device, no network, a golden
    written and then matched; a golden whose conditions differ is refused."""
    pytest.importorskip("pocketsphinx")
    root, golden = tiny_bank(tmp_path), tmp_path / "golden"
    args = [str(root), "--golden", str(golden), "--platform", "linux-test"]
    assert replay.main(args + ["--update"]) == 0
    written = bank_files.read(golden / "linux-test" / "t-0.1.json", "golden")
    assert written["footer"] == {"frames": 50, "wakes": 0, "turns": 0, "name_cut": None}
    assert replay.main(args) == 0
    assert "same as the golden" in capsys.readouterr().out
    assert replay.main(args + ["--start-mean", "default"]) == 1
    assert "the golden was made under" in capsys.readouterr().out
    written["footer"]["frames"] = 49
    bank_files.write(golden / "linux-test" / "t-0.1.json", written, "golden")
    assert replay.main(args) == 1
    assert "t-0.1 footer: frames 49 -> 50" in capsys.readouterr().out


def test_a_recording_with_no_golden_fails_the_compare(tmp_path, capsys):
    pytest.importorskip("pocketsphinx")
    root = tiny_bank(tmp_path)
    assert replay.main([str(root), "--golden", str(tmp_path / "golden"), "--platform", "linux-test"]) == 1
    assert "t-0.1: NO GOLDEN for linux-test" in capsys.readouterr().out


def test_a_mistyped_recording_id_is_an_error(tmp_path, capsys):
    root = tiny_bank(tmp_path)
    assert replay.main([str(root), "--only", "t-0.2", "--golden", str(tmp_path / "golden")]) == 2
    assert "no recording in the bank is called t-0.2; it holds t-0.1" in capsys.readouterr().err


# ------------------------------------------ a sitting still being recorded

V1 = "tools/bank/record.py, plan v1-sitting-1"
#: The Pi's bank as the body run of 2026-11-25 found it, in small: recordings
#: from before the prompter, two files of a sitting, and a trial's two files.
SITTINGS = {
    "old-1": "tools/one_breath_prompts.sh",
    "old-2": None,
    "v1s1-01": V1,
    "v1s1-02": V1 + "; says again v1s1-01/01",
    "trial-01": "tools/bank/record.py, plan trial-30s",
    "trial-01-2": "tools/bank/record.py, plan trial-30s; again for trial-01",
}


def sittings_bank(tmp_path: Path, made_with: dict[str, str | None]) -> Path:
    """A bank of one-second recordings, each with the `made_with` given."""
    from conftest import write_wav

    root = tmp_path / "bank"
    for seed, (rid, made) in enumerate(made_with.items(), 1):
        pcm = noise(1.0, seed)
        wav = write_wav(tmp_path / "rec" / f"{rid}.wav", pcm)
        doc = a_doc(pcm)
        doc.update(id=rid, path=f"../rec/{rid}.wav", sha256=bank_files.sha256_file(wav), made_with=made, takes=[])
        bank_files.write(root / "manifests" / f"{rid}.json", doc, "manifest")
    bank_files.write(root / "bank.json", {
        "format": "emet-bank/1", "version": "2026-11-25", "files": [f"manifests/{rid}.json" for rid in made_with],
        "rooms": {"unrecorded": {"description": "no record names the room"}},
        "speakers": {"s01": {"consent": "consent/s01.txt"}}}, "bank")
    return root


def quiet_replay(doc, wav, work, conditions, cassette, request) -> dict:
    """What `replay_one` returns for a recording with no wake, with no
    process started: these tests are about which recordings are held."""
    return {"footer": {"frames": 12, "wakes": 0, "turns": 0, "name_cut": None}, "wakes": [],
            "identity": "emet-listen: a test", "all_fed_sha256": hashlib.sha256(b"").hexdigest(),
            "all_fed_bytes": 0, "misses": [], "network_refused": 0}


@pytest.fixture
def sittings(tmp_path, monkeypatch):
    """The bank, and `go(*args)`, which replays it against `golden/` on
    linux-test and returns the exit code."""
    monkeypatch.setattr(replay, "replay_one", quiet_replay)
    root = sittings_bank(tmp_path, SITTINGS)

    def go(*args: str, platform: str = "linux-test") -> int:
        return replay.main([str(root), "--golden", str(tmp_path / "golden"), "--platform", platform, *args])

    return go


def test_the_plan_of_a_recording_is_read_from_what_the_prompter_writes():
    """`plan_of` and `record.py` agree on `made_with`: a manifest head made by
    the prompter itself, plain, as a retake file and as an --again file."""
    import datetime
    import record

    plan = record.load_plan(BANK_TOOLS / "plans" / "trial-30s.json")
    when = datetime.datetime(2026, 11, 25, 0, 2, 12)
    first = plan.files[0]
    assert bank_files.plan_of(record.manifest_head(first, plan, "plughw:3,0", None, when)) == "trial-30s"
    first.replaces = "trial-30s-01-a-near"
    again = record.manifest_head(first, plan, "plughw:3,0", None, when)
    assert again["made_with"].endswith("; again for trial-30s-01-a-near") and bank_files.plan_of(again) == "trial-30s"
    for made_with, plan_id in [
        (V1, "v1-sitting-1"),
        (V1 + "; says again v1s1-01/01; again for v1s1-01", "v1-sitting-1"),
        ("tools/one_breath_prompts.sh", None),
        (None, None),
        ("a test, plan v1-sitting-1", None),
        ("tools/bank/record.py, plan Not_An_Id", None),
        ("tools/bank/record.py, plan v1-sitting-1 and more", None),
    ]:
        assert bank_files.plan_of({"made_with": made_with}) == plan_id, made_with


def test_a_sitting_with_no_golden_anywhere_is_named_and_held_to_nothing(sittings, tmp_path, capsys):
    """The 0.5.6 case: the old recordings match their goldens, and the four
    of two plans that have none are replayed, named in every place a reader
    looks, and fail nothing."""
    assert sittings("--update", "--only", "old-1", "--only", "old-2") == 0
    capsys.readouterr()
    report = tmp_path / "report.json"
    assert sittings("--report", str(report)) == 0
    out = capsys.readouterr().out
    assert "old-1: same as the golden" in out and "old-2: same as the golden" in out
    assert "v1s1-01: UNRELEASED, plan v1-sitting-1 has no golden on any platform; 0 wakes" in out
    assert "trial-01-2: UNRELEASED, plan trial-30s has no golden on any platform" in out
    assert "NO GOLDEN" not in out
    assert out.strip().splitlines()[-1] == (
        "total: 6 replayed on linux-test from the carried mean, 2 held to a golden, 0 changed or without a "
        "golden, 0 problem(s); 4 unreleased and held to nothing: v1s1-01, v1s1-02, trial-01, trial-01-2")
    said = json.loads(report.read_text(encoding="utf-8"))
    assert said["held"] == ["old-1", "old-2"]
    assert said["unreleased"] == ["v1s1-01", "v1s1-02", "trial-01", "trial-01-2"]
    assert set(said["recordings"]) == set(SITTINGS), "an unreleased recording is replayed and reported, never dropped"


@pytest.mark.parametrize("golden_on", ["linux-test", "win32-test"])
def test_a_recording_with_no_golden_fails_once_its_plan_has_one_anywhere(sittings, capsys, golden_on):
    """0.5.5's rule, kept: one golden for one file of the sitting, on this
    platform or on the laptop's alone, and every file of it without one
    fails. The other plan, still with none, stays named."""
    assert sittings("--update", "--only", "old-1", "--only", "old-2") == 0
    assert sittings("--update", "--only", "v1s1-01", platform=golden_on) == 0
    assert "plan v1-sitting-1 had no golden until now" in capsys.readouterr().out
    assert sittings() == 1
    out = capsys.readouterr().out
    assert "v1s1-02: NO GOLDEN for linux-test" in out
    assert ("v1s1-01: NO GOLDEN for linux-test" in out) is (golden_on != "linux-test")
    assert "trial-01: UNRELEASED" in out and "v1s1-02: UNRELEASED" not in out
    missing = 1 if golden_on == "linux-test" else 2
    assert f"{missing} changed or without a golden, 0 problem(s); 2 unreleased and held to nothing: trial-01, trial-01-2" in out


def test_a_recording_that_names_no_plan_always_needs_its_golden(sittings, capsys):
    """Only a plan can be unreleased. A recording made any other way fails
    without a golden, even while no golden exists at all."""
    assert sittings("--only", "old-1", "--only", "old-2") == 1
    out = capsys.readouterr().out
    assert "old-1: NO GOLDEN for linux-test" in out and "old-2: NO GOLDEN for linux-test" in out
    assert "UNRELEASED" not in out


def test_a_compare_that_held_nothing_to_a_golden_fails(sittings, capsys):
    """Every recording replayed is unreleased, so nothing was checked."""
    assert sittings("--only", "v1s1-01", "--only", "trial-01") == 1
    out = capsys.readouterr().out
    assert "replay: no recording was held to a golden, so this run checked nothing" in out
    assert "0 held to a golden, 0 changed or without a golden, 0 problem(s); 2 unreleased" in out


# -------------------------------------------------------------- cassettes


def cassette_file(path: Path, raw: bytes, smart_format: str, final: str) -> Path:
    from emet_providers import cassette

    request = replay.shipped_request(16000)
    request["query"]["smart_format"] = smart_format
    recorder = cassette.TurnRecorder(request)
    recorder.feed(raw)
    return cassette.save(path, [recorder.turn(final, recorded="2026-10-28", source="a test")])


def test_the_shipped_request_is_what_the_plugin_sends():
    from emet_providers.deepgram import FIXED_QUERY

    want = {k: v for k, v in FIXED_QUERY.items()}
    assert replay.shipped_request(16000) == {"provider": "deepgram", "model": "nova-3", "sample_rate": 16000,
                                             "query": dict(sorted(want.items()))}


def test_under_the_shipped_request_a_turn_recorded_with_another_query_never_answers(tmp_path):
    """Two cassettes hold the same bytes, the first by name recorded with
    smart_format true. Without a request the first wins; with the shipped
    one, the turn recorded as the plugin sends today answers."""
    import asyncio

    from emet_providers.mock import MockTranscriber
    from emet_sdk.types import AudioFormat

    raw = noise(0.4)
    (tmp_path / "c").mkdir()
    cassette_file(tmp_path / "c" / "a-old.json", raw, "true", "What's 22")
    cassette_file(tmp_path / "c" / "b-shipped.json", raw, "false", "What's two plus two")

    def final(request):
        params = {"cassette": str(tmp_path / "c")}
        if request is not None:
            params["cassette_request"] = request
        mock = MockTranscriber({"provider": "mock", "params": params}, AudioFormat(sample_rate=16000))

        async def go():
            await mock.start()
            await mock.feed(raw)
            return (await mock.finish()).text

        return asyncio.run(go())

    assert final(None) == "What's 22"
    assert final(replay.shipped_request(16000)) == "What's two plus two"


def test_a_cassette_run_stands_for_the_shipped_request_unless_told_otherwise(tmp_path, monkeypatch, capsys):
    root = tiny_bank(tmp_path)
    seen: list = []

    def fake(doc, wav, work, conditions, cassette, request):
        seen.append((cassette, request))
        raise replay.RunProblem("stopped by the test")

    monkeypatch.setattr(replay, "replay_one", fake)
    args = [str(root), "--golden", str(tmp_path / "golden"), "--cassette", "cassettes"]
    assert replay.main(args) == 1
    other = {"provider": "deepgram", "model": "nova-2", "sample_rate": 16000, "query": {}}
    assert replay.main(args + ["--cassette-request", json.dumps(other)]) == 1
    assert replay.main([str(root), "--golden", str(tmp_path / "golden")]) == 1
    assert seen == [("cassettes", replay.shipped_request(16000)), ("cassettes", other), (None, None)]


def test_the_miss_list_holds_each_missed_turns_bytes_for_the_paid_replay(tmp_path):
    import paid_replay

    raw = noise(0.32)
    misses = [{"recording": "t-0.1", "recording_sha256": "0" * 64, "turn": 3, "take": "t-0.1/02",
               "fed_sha256": hashlib.sha256(raw).hexdigest(), "fed_bytes": len(raw), "feed_sizes": [FB] * 4,
               "handover_feeds": 2, "raw": raw}]
    replay.write_misses(tmp_path / "m" / "misses.json", misses)
    doc = json.loads((tmp_path / "m" / "misses.json").read_text(encoding="utf-8"))
    assert doc["format"] == "emet-misses/1" and doc["turns"][0]["raw"] == "t-0.1-turn-0003.raw"
    assert (tmp_path / "m" / "t-0.1-turn-0003.raw").read_bytes() == raw
    back = paid_replay.read_misses(tmp_path / "m" / "misses.json")
    assert back[0]["bytes"] == raw and back[0]["handover_feeds"] == 2


#: The request dg08 and dg09 of bank v0 were recorded for, 0.5.5's, with
#: smart_format false, before 0.5.6 put mip_opt_out in every request and so in
#: the key. The other seven were recorded with smart_format true.
BEFORE_OPT_OUT = {"provider": "deepgram", "model": "nova-3", "sample_rate": 16000, "query": {
    "channels": "1", "encoding": "linear16", "interim_results": "true", "punctuate": "true", "smart_format": "false"}}


def test_a_miss_on_a_turn_from_before_the_opt_out_key_is_counted_on_its_line_with_the_days(
        tmp_path, monkeypatch, capsys):
    """Four turns miss under today's request. The cassette holds the first
    twice, under 0.5.5's request and with smart_format true, as dg08 and
    dg05 hold two-plus-two; the second once, under 0.5.5's; the third only
    under another request that carries the opt-out; the fourth not at all,
    as with how-far. The line puts two misses down to the key, with the days
    their turns were recorded, and under 0.5.5's request it says nothing."""
    from emet_providers import cassette

    raws = [noise(0.16, seed) for seed in (11, 12, 13, 14)]
    smart = {**BEFORE_OPT_OUT, "query": {**BEFORE_OPT_OUT["query"], "smart_format": "true"}}
    keyed = replay.shipped_request(16000)
    keyed["query"]["smart_format"] = "true"
    turns = []
    for raw, request, day in [(raws[0], BEFORE_OPT_OUT, "2026-10-03"), (raws[0], smart, "2026-10-01"),
                              (raws[1], BEFORE_OPT_OUT, "2026-10-05"), (raws[2], keyed, "2026-11-26")]:
        recorder = cassette.TurnRecorder(request)
        recorder.feed(raw)
        turns.append(recorder.turn("words", recorded=day, source="a test"))
    (tmp_path / "c").mkdir()
    cassette.save(tmp_path / "c" / "dg.json", turns)

    def all_missed(doc, wav, work, conditions, cassette_path, request) -> dict:
        missed = [{**turn_record(n, raw), "cassette": "miss", "handover_feeds": 1} for n, raw in enumerate(raws, 1)]
        return {"footer": {"frames": 50, "wakes": 4, "turns": 4, "name_cut": None},
                "wakes": [{"take": "t-0.1/01", "cassette": "miss"} for _ in raws],
                "identity": "emet-listen: a test", "all_fed_sha256": hashlib.sha256(b"".join(raws)).hexdigest(),
                "all_fed_bytes": sum(map(len, raws)), "misses": missed, "network_refused": 0}

    monkeypatch.setattr(replay, "replay_one", all_missed)
    args = [str(tiny_bank(tmp_path)), "--golden", str(tmp_path / "golden"), "--platform", "linux-test",
            "--cassette", str(tmp_path / "c")]

    def recording_line(*more: str) -> str:
        assert replay.main(args + list(more)) == 1, "no golden, so the compare fails"
        return next(text for text in capsys.readouterr().out.splitlines() if text.startswith("t-0.1: "))

    assert recording_line().endswith(
        "cassette 0 hit and 4 miss; the cassette's turns for 2 of them predate the opt-out key, "
        "recorded from 2026-10-01 to 2026-10-05, and answer no request that carries it; capture not recorded")
    assert recording_line("--cassette-request", json.dumps(BEFORE_OPT_OUT)).endswith(
        "cassette 0 hit and 4 miss; capture not recorded")


def test_bank_v0s_cassettes_answer_no_request_the_plugin_makes_now(real_bank):
    """From 0.5.6 the plugin sends mip_opt_out=true, so not one turn of the
    nine cassettes seeded on 2026-10-28 (dg02 to dg10) stands for today's
    request: a replay under it misses every turn until the reseed."""
    found = sorted((real_bank / "cassettes").glob("dg*.json"))
    if not found:
        pytest.skip("no seeded cassettes on this machine")
    today = replay.shipped_request(16000)
    for path in found:
        turns = bank_files.read(path, "cassette")["turns"]
        assert turns and not any(t["request"] == today for t in turns), path.name
    assert any(t["request"] == BEFORE_OPT_OUT for t in bank_files.read(real_bank / "cassettes" / "dg08.json",
                                                                        "cassette")["turns"])


def test_the_banks_cassettes_answer_two_plus_two_as_the_shipped_plugin_heard_it(real_bank, tmp_path, capsys):
    """dg05 (smart_format true) and dg08 (false) hold the same bytes for
    two-plus-two; the replay under 0.5.5's request, the one dg08 was
    recorded for, takes dg08's, and how-far, which no paid replay heard,
    goes on the miss list."""
    pytest.importorskip("pocketsphinx")
    runs = real_bank.parent / "releases" / "v0.5.3" / "harness" / "runs"
    if not (real_bank / "cassettes" / "dg08.json").is_file() or not runs.is_dir():
        pytest.skip("no seeded cassettes or no paid runs on this machine")
    dg08 = json.loads(next(runs.glob("dg08_*")).joinpath("deepgram.json").read_text(encoding="utf-8"))
    report, misses = tmp_path / "r.json", tmp_path / "m" / "misses.json"
    args = [str(real_bank), "--only", "two-plus-two-0.5.2", "--only", "how-far-0.5.3", "--cassette",
            str(real_bank / "cassettes"), "--cassette-request", json.dumps(BEFORE_OPT_OUT),
            "--report", str(report), "--misses", str(misses)]
    args += [a for d in real_bank_search() for a in ("--search", str(d))]
    try:
        assert replay.main(args) == 0, capsys.readouterr().out
        got = json.loads(report.read_text(encoding="utf-8"))["recordings"]
        assert [w["cassette"] for w in got["two-plus-two-0.5.2"]["wakes"]] == ["hit"] * 7
        assert [w["final"] for w in got["two-plus-two-0.5.2"]["wakes"]] == [t["final"]["text"] for t in dg08["turns"]]
        import paid_replay

        assert len(paid_replay.read_misses(misses)) == len(got["how-far-0.5.3"]["wakes"]) == 8
    finally:
        shutil.rmtree(tmp_path / "m", ignore_errors=True)  # the speaker's bytes
        report.unlink(missing_ok=True)  # and the words they were heard as


def test_a_bank_recording_still_matches_this_platforms_golden(real_bank, capsys):
    """Two-plus-two, the shortest bank recording with a moved cut, against
    the golden for this machine's platform."""
    pytest.importorskip("pocketsphinx")
    if not (replay.GOLDEN / replay.platform_name() / "two-plus-two-0.5.2.json").is_file():
        pytest.skip(f"no golden for {replay.platform_name()}")
    args = [str(real_bank), "--only", "two-plus-two-0.5.2"] + [a for d in real_bank_search() for a in ("--search", str(d))]
    assert replay.main(args) == 0, capsys.readouterr().out


# ------------------------------------------- another engine, another phase


def test_bank_v0s_goldens_are_what_a_default_run_writes_byte_for_byte():
    """Contract 0.5.8 section 2: the new conditions are written only off
    their defaults, so every golden in the tree (bank v0's on both
    platforms, the generated bank's) holds exactly the conditions a default
    run computes, in the bytes it writes, where a default run looks.

    The bytes are git's: CRLF is read as LF, since `.gitattributes` stores
    text with LF, and a checkout made before it was written can still hold
    CRLF on disk (26 goldens on the laptop, 2026-12-01)."""
    paths = sorted(replay.GOLDEN.glob("*/*.json")) + sorted(replay.GENERATED_GOLDEN.glob("*/*.json"))
    assert len(paths) >= 26
    defaults = bank_files.GOLDEN_DEFAULTS
    for path in paths:
        doc = bank_files.read(path, "golden")
        want = replay.run_conditions(engine=defaults["engine"], version=defaults["engine_version"],
                                     start_mean=doc["conditions"]["start_mean"], threshold=replay.THRESHOLD,
                                     params={}, model_hash=None, phase_ms=0)
        assert doc["conditions"] == want, path
        assert list(doc["conditions"]) == ["threshold", "start_mean", "cmninit", "flags"], path
        assert path.read_bytes().replace(b"\r\n", b"\n") == bank_files.dump(doc).encode("utf-8"), path
        assert replay.golden_dir(path.parent.parent, want) == path.parent.parent


@pytest.mark.parametrize("change, key", [
    ({"engine": "sherpa-onnx", "version": "2.0.3", "start_mean": "default", "threshold": None}, "engine"),
    ({"version": "5.2.0"}, "engine_version"),
    ({"model_hash": "a" * 64}, "model_sha256"),
    ({"params": {"num_threads": "1", "boost": "2.0"}}, "engine_params"),
    ({"phase_ms": 40}, "phase_ms"),
])
def test_a_condition_off_its_default_is_written_and_kept(change, key):
    defaults = bank_files.GOLDEN_DEFAULTS
    given = {"engine": defaults["engine"], "version": defaults["engine_version"], "start_mean": "carried",
             "threshold": replay.THRESHOLD, "params": {}, "model_hash": None, "phase_ms": 0, **change}
    made = replay.run_conditions(**given)
    assert key in made
    assert list(made)[:4] == ["threshold", "start_mean", "cmninit", "flags"]
    assert bank_files.problems({"format": "emet-golden/1", "recording": "t-0.1", "sha256": "1" * 64,
                                "platform": "win32-amd64", "conditions": made,
                                "footer": {"frames": 1, "wakes": 0, "turns": 0, "name_cut": None},
                                "wakes": []}, "golden") == []
    if key == "engine_params":
        assert list(made[key]) == ["boost", "num_threads"], "sorted, so one run writes one order"


def test_each_engine_and_phase_has_a_golden_folder_of_its_own(tmp_path):
    """A run under other conditions never writes over bank v0's goldens:
    another engine's go in a folder of its name, a phase's in its own."""
    base, c = tmp_path / "golden", conditions()
    assert replay.golden_dir(base, c) == base
    assert replay.golden_dir(base, {**c, "engine_version": "5.2.0"}) == base, "a version is refused, never filed apart"
    assert replay.golden_dir(base, {**c, "engine": "sherpa-onnx"}) == base / "sherpa-onnx"
    assert replay.golden_dir(base, {**c, "phase_ms": 40}) == base / "phase-40ms"
    assert replay.golden_dir(base, {**c, "engine": "sherpa-onnx", "phase_ms": 3.3125}) == (
        base / "sherpa-onnx" / "phase-3.3125ms")


@pytest.fixture
def rediscover():
    """`PluginRegistry.discover()` reads the entry points once a process, so
    a test that installs a distribution asks again, and leaves no registry
    holding it behind."""
    from emet_sdk.discovery import PluginRegistry

    PluginRegistry.discover.cache_clear()
    yield
    PluginRegistry.discover.cache_clear()


def fake_distribution(site: Path, name: str, version: str, wake: dict[str, str] | None = None,
                      requires: tuple[str, ...] = ()) -> None:
    """A distribution's metadata in `site`, as pip leaves it, with its wake entry points."""
    info = site / f"{name.replace('-', '_')}-{version}.dist-info"
    info.mkdir(parents=True)
    meta = ["Metadata-Version: 2.1", f"Name: {name}", f"Version: {version}", *(f"Requires-Dist: {r}" for r in requires)]
    (info / "METADATA").write_text("\n".join(meta) + "\n", encoding="utf-8")
    if wake:
        (info / "entry_points.txt").write_text(
            "[emet.wake]\n" + "".join(f"{k} = {v}\n" for k, v in wake.items()), encoding="utf-8")


def test_an_engines_version_is_its_librarys_else_its_plugins(tmp_path, monkeypatch, rediscover):
    """pocketsphinx's is pocketsphinx's own, as sherpa-onnx's will be: the
    library its plugin's distribution requires under the engine's name. An
    engine with no such library installed, such as a scratch composite, is
    known by its plugin's distribution and version."""
    from importlib import metadata

    site = tmp_path / "site"
    fake_distribution(site, "emet-fake-host", "1.0", wake={"fake-lib": "nowhere:A", "fake-own": "nowhere:B",
                                                           "fake-gone": "nowhere:C"},
                      requires=("emet-sdk>=0.5", 'fake_lib>=4; extra == "fake"', "fake-gone>=1"))
    fake_distribution(site, "fake-lib", "4.5.6")
    monkeypatch.syspath_prepend(str(site))
    from emet_sdk.discovery import PluginRegistry

    PluginRegistry.discover.cache_clear()
    assert replay.engine_version("fake-lib") == "4.5.6"
    assert replay.engine_version("fake-own") == "emet-fake-host 1.0"
    assert replay.engine_version("fake-gone") == "emet-fake-host 1.0"
    try:
        installed = metadata.version("pocketsphinx")
    except metadata.PackageNotFoundError:
        assert replay.engine_version("pocketsphinx").startswith("emet-hal ")
    else:
        assert replay.engine_version("pocketsphinx") == installed


def test_a_model_is_known_by_its_sha256_as_a_file_or_a_folder(tmp_path):
    """Its path stays out of the golden, since it differs between machines."""
    weights = tmp_path / "m.onnx"
    weights.write_bytes(b"weights")
    assert replay.model_sha256(weights) == hashlib.sha256(b"weights").hexdigest()
    folder = tmp_path / "kws"
    (folder / "sub").mkdir(parents=True)
    (folder / "tokens.txt").write_bytes(b"a")
    (folder / "sub" / "e.onnx").write_bytes(b"e")
    listing = hashlib.sha256(b"e").hexdigest() + "  sub/e.onnx\n" + hashlib.sha256(b"a").hexdigest() + "  tokens.txt\n"
    assert replay.model_sha256(folder) == hashlib.sha256(listing.encode("utf-8")).hexdigest()
    (folder / "tokens.txt").write_bytes(b"b")
    assert replay.model_sha256(folder) != hashlib.sha256(listing.encode("utf-8")).hexdigest()
    (tmp_path / "empty").mkdir()
    with pytest.raises(ValueError, match="holds no file"):
        replay.model_sha256(tmp_path / "empty")


def test_another_engines_body_carries_its_params_typed_and_no_start_mean(tmp_path):
    from emet_sdk.validate import load_yaml

    path = tmp_path / "body.yaml"
    model = str(tmp_path / "a kws model")
    params = {"boost": "2.0", "num_threads": "1", "keywords": "▁HE Y ▁E M E T @hey_emet", "on": "true",
              "model": model, "words": '["a", "b"]', "odd": "NaN"}
    path.write_text(replay.body_yaml(None, "0.25", tmp_path / "turns", None, None, engine="sherpa-onnx",
                                     params=params), encoding="utf-8")
    assert load_yaml(path)["audio"]["wake"] == {"engine": "sherpa-onnx", "params": {
        "threshold": 0.25, "boost": 2.0, "num_threads": 1, "keywords": "▁HE Y ▁E M E T @hey_emet",
        "on": True, "model": model, "words": ["a", "b"], "odd": "NaN"}}
    path.write_text(replay.body_yaml(None, None, tmp_path / "turns", None, None, engine="fake-wake"), encoding="utf-8")
    assert load_yaml(path)["audio"]["wake"] == {"engine": "fake-wake", "params": {}}
    # YAML reads 1e-20 as text: a float is written with a point and a signed exponent.
    path.write_text(replay.body_yaml(None, "1e-20", tmp_path / "t", None, None, params={"x": "1e+16"}),
                    encoding="utf-8")
    assert load_yaml(path)["audio"]["wake"] == {"engine": "pocketsphinx", "params": {"threshold": 1e-20, "x": 1e16}}


def test_a_phase_is_read_back_in_the_recordings_own_samples(run):
    """A replay of the recording less its first 40 ms: each wake's frame end,
    and so its take, is counted from the recording's first sample, as the
    slots are. Read as samples of the shortened file, wake 2 would land in
    the take before."""
    doc, pcm, console, _ = run
    doc["takes"][0]["slot"]["end"] = doc["takes"][1]["slot"]["start"] = 31000
    shifted = pcm[2 * 640:]
    turns = [turn_record(1, engine_turn(shifted, 10, 170, 0, 5)), turn_record(2, engine_turn(shifted, 24, 190, 130, 4))]
    record = replay.read_run(doc, shifted, console, turns, offset=640)
    assert [(w["wake_end_sample"], w["take"]) for w in record["wakes"]] == [
        (12800 + 640, "t-0.1/01"), (30720 + 640, "t-0.1/02")]
    assert [t["end_sample"] for t in record["turns"]] == [15 * FS + 640, 28 * FS + 640]
    assert replay.read_run(doc, shifted, console, turns)["wakes"][1]["take"] == "t-0.1/01"


def test_each_turns_end_and_reason_reach_the_report_and_never_the_golden(run):
    """Handed over by stream A3 for `explain.py`, which classes each turn end
    against the last word. The reasons are read from the lines
    `cli._print_heard` prints, as worded on 2026-12-01."""
    doc, pcm, console, turns = run
    console = console.replace("    then 1.0s of speech, ended on silence", "    then nothing. probably a false wake.")
    record = replay.read_run(doc, pcm, console, turns)
    # Wake 1's frame ends at frame 10 and its turn reads 5 frames on; wake 2's at frame 30, 4 frames on.
    assert record["turns"] == [{"n": 1, "end_sample": 15 * FS, "reason": "silence"},
                               {"n": 2, "end_sample": 34 * FS, "reason": "no_speech"}]
    golden = golden_of(record, doc)
    assert "turns" not in golden and all("end_sample" not in w and "reason" not in w for w in golden["wakes"])
    ended = console.replace("    then nothing. probably a false wake.",
                            "    the recording ended before anything followed.")
    assert replay.read_run(doc, pcm, ended, turns)["turns"][1]["reason"] == "source_ended"


def test_the_header_must_name_the_engine_the_run_asked_for(run):
    doc, pcm, console, turns = run
    with pytest.raises(replay.RunProblem, match="the header's wake engine is 'pocketsphinx', not sherpa-onnx"):
        replay.read_run(doc, pcm, console, turns, engine="sherpa-onnx")
    named = console.replace("  engine   pocketsphinx", "  engine   sherpa-onnx 2.0.3")
    assert replay.read_run(doc, pcm, named, turns, engine="sherpa-onnx")["footer"]["wakes"] == 2
    with pytest.raises(replay.RunProblem, match="the header's wake engine is None, not pocketsphinx"):
        replay.read_run(doc, pcm, console.replace("  engine   pocketsphinx\n", ""), turns)


LEVEL = "Mic: Capture 16 [100%] [23.81dB] [on]; Auto Gain Control: Playback [on]"


def test_each_recordings_line_ends_with_its_capture_state(tmp_path, monkeypatch, capsys):
    """AF1: a reader of the lines sees the gain each recording was made
    under, and no golden holds it."""
    monkeypatch.setattr(replay, "replay_one", quiet_replay)
    root = sittings_bank(tmp_path, {"old-1": None, "old-2": None, "v1s1-01": V1})
    doc = bank_files.read(root / "manifests" / "old-2.json", "manifest")
    bank_files.write(root / "manifests" / "old-2.json", {**doc, "capture_level": LEVEL}, "manifest")
    golden = tmp_path / "golden"

    def lines(*args: str) -> dict[str, str]:
        replay.main([str(root), "--golden", str(golden), "--platform", "linux-test", *args])
        return {line.split(": ")[0]: line for line in capsys.readouterr().out.splitlines() if ": " in line}

    wrote = lines("--update", "--only", "old-1", "--only", "old-2")
    assert wrote["old-1"].endswith("; capture not recorded") and wrote["old-2"].endswith(f"; capture {LEVEL}")
    assert "capture" not in (golden / "linux-test" / "old-2.json").read_text(encoding="utf-8")
    same = lines()
    assert "same as the golden" in same["old-2"] and same["old-2"].endswith(f"; capture {LEVEL}")
    assert "UNRELEASED" in same["v1s1-01"] and same["v1s1-01"].endswith("; capture not recorded")
    moved = bank_files.read(golden / "linux-test" / "old-2.json", "golden")
    moved["footer"]["frames"] = 11
    bank_files.write(golden / "linux-test" / "old-2.json", moved, "golden")
    (golden / "linux-test" / "old-1.json").unlink()
    changed = lines()
    assert "CHANGED" in changed["old-2"] and changed["old-2"].endswith(f"; capture {LEVEL}")
    assert "NO GOLDEN" in changed["old-1"] and changed["old-1"].endswith("; capture not recorded")


def test_a_phase_of_pocketsphinx_is_named_in_the_conditions_the_report_and_the_total(sittings, tmp_path, capsys):
    report = tmp_path / "report.json"
    assert sittings("--update", "--only", "old-1", "--phase-ms", "40") == 0
    assert (tmp_path / "golden" / "phase-40ms" / "linux-test" / "old-1.json").is_file()
    assert not (tmp_path / "golden" / "linux-test").exists(), "a phase never writes among phase 0's goldens"
    capsys.readouterr()
    assert sittings("--only", "old-1", "--phase-ms", "40", "--report", str(report)) == 0
    assert capsys.readouterr().out.splitlines()[-1].startswith(
        "total: 1 replayed on linux-test from the carried mean at a phase of 40 ms, 1 held to a golden")
    said = json.loads(report.read_text(encoding="utf-8"))
    assert (said["engine"], said["phase_ms"], said["conditions"]["phase_ms"]) == ("pocketsphinx", 40, 40)


def test_a_new_pocketsphinx_refuses_the_compare_instead_of_differing_quietly(sittings, monkeypatch, capsys):
    """WK1's goldens keyed by version: pocketsphinx 5.1.1 is the default and
    is never written, and any other version is a condition of its own."""
    monkeypatch.setattr(replay, "engine_version", lambda name: "5.1.1")
    assert sittings("--update", "--only", "old-1") == 0
    monkeypatch.setattr(replay, "engine_version", lambda name: "5.2.0")
    capsys.readouterr()
    assert sittings("--only", "old-1") == 1
    out = capsys.readouterr().out
    assert "old-1: PROBLEM the golden was made under" in out and "'engine_version': '5.2.0'" in out


@pytest.mark.parametrize("other, differs", [
    (["--engine-param", "threshold=1e-20"], 'old-1: threshold "1e-15" -> "1e-20"'),
    (["--start-mean", "default"],
     f'old-1: start_mean "carried" -> "default", cmninit {json.dumps(replay.MEANS["carried"])} -> None'),
])
def test_update_never_writes_into_a_folder_made_under_other_conditions(sittings, tmp_path, capsys, other, differs):
    """A study at another threshold or start mean with --update wrote over
    bank v0's goldens, with no `changed:` line (review G1-code-3). It writes
    nothing there, for a recording with a golden or without one, until
    --replace-conditions names the overwrite."""
    golden = tmp_path / "golden" / "linux-test"
    assert sittings("--update", "--only", "old-1") == 0
    held = (golden / "old-1.json").read_bytes()
    capsys.readouterr()
    for only in ("old-1", "old-2"):
        assert sittings("--update", "--only", only, *other) == 2
        err = capsys.readouterr().err
        assert "holds 1 golden(s) made under other conditions, so --update writes nothing" in err
        assert f"  {differs}\n" in err
    assert (golden / "old-1.json").read_bytes() == held
    assert sorted(p.name for p in golden.iterdir()) == ["old-1.json"]
    assert sittings("--update", "--only", "old-1", *other, "--replace-conditions") == 0
    assert f"  changed: {differs.replace(':', ' conditions:', 1)}" in capsys.readouterr().out
    assert (golden / "old-1.json").read_bytes() != held


@pytest.mark.parametrize("args, expect", [
    (["--engine-param", "lag_frames"], "--engine-param 'lag_frames' is not KEY=VALUE"),
    (["--engine-param", "a=1", "--engine-param", "a=2"], "--engine-param a is given twice"),
    (["--engine-param", "cmninit=40,3,-1"], "pocketsphinx's cmninit is the start mean: give --start-mean"),
    (["--engine", "fake-wake", "--start-mean", "carried"], "a start mean is pocketsphinx's cmninit"),
    (["--engine-param", "model=no-such-model"], "model 'no-such-model' names no file or folder"),
    (["--phase-ms", "-40"], "is not a number of milliseconds, 0 or more"),
])
def test_options_a_golden_cannot_keep_are_refused_before_any_replay(fake_engine, tmp_path, capsys, args, expect):
    with pytest.raises(SystemExit) as stop:
        replay.main([str(tiny_bank(tmp_path)), "--golden", str(tmp_path / "g"), *args])
    assert stop.value.code == 2
    assert expect in capsys.readouterr().err


def test_an_engine_no_plugin_provides_is_refused_before_any_replay(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(replay, "replay_one", lambda *a, **k: pytest.fail("replayed"))
    assert replay.main([str(tiny_bank(tmp_path)), "--golden", str(tmp_path / "g"), "--engine", "no-such-engine"]) == 2
    err = capsys.readouterr().err
    assert "replay: no wake plugin provides 'no-such-engine'; installed: " in err and "pocketsphinx" in err


FAKE_ENGINE = '''\
"""A wake engine registered for tools/tests: emet_hal's mock under a name of its own."""

from pathlib import Path

from emet_hal.mock import MockWake


class FakeWake(MockWake):
    engine = "fake-wake"


class ModelWake(MockWake):
    """Starts only from a `model` folder holding marker.txt, as a real engine needs its model's files."""

    engine = "fake-model-wake"

    async def start(self) -> None:
        model = self.params.get("model")
        if model and (Path(str(model)) / "marker.txt").is_file():
            await super().start()
'''


@pytest.fixture
def fake_engine(tmp_path, monkeypatch, rediscover):
    """`fake-wake`, registered by a distribution of its own, emet-fake-wake
    0.1.2, in a folder on this process's path and the replay's. It is
    emet_hal's mock: it fires `lag_frames` frames after the frame that holds
    the phrase's bytes, and reports those frames as its lag. The same class
    is registered as `Fake_Wake` too, a name no golden folder may take, and
    `fake-model-wake` is the mock that starts only from a model folder."""
    site = tmp_path / "site"
    site.mkdir()
    (site / "fake_wake_a2.py").write_text(FAKE_ENGINE, encoding="utf-8")
    fake_distribution(site, "emet-fake-wake", "0.1.2", wake={"fake-wake": "fake_wake_a2:FakeWake",
                                                             "Fake_Wake": "fake_wake_a2:FakeWake",
                                                             "fake-model-wake": "fake_wake_a2:ModelWake"})
    monkeypatch.syspath_prepend(str(site))
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(filter(None, [str(site), os.environ.get("PYTHONPATH")])))
    from emet_sdk.discovery import PluginRegistry

    PluginRegistry.discover.cache_clear()
    return site


#: The bytes emet_hal's mock wake hears as the phrase.
PHRASE = "hey emet".encode("utf-8")


def marked_bank(tmp_path: Path, capture_level: str | None = None) -> Path:
    """One 8 s recording, `m-0.1`, of two 4 s takes: 1.5 s of noise with the
    phrase's bytes at the take's sample 5100, then 2.5 s of digital silence.
    The bytes lie inside one 80 ms frame at phase 0 and at phase 40 ms."""
    from conftest import write_wav

    pcm = b""
    for seed in (5, 6):
        take = bytearray(noise(1.5, seed))
        take[2 * 5100:2 * 5100 + len(PHRASE)] = PHRASE
        pcm += bytes(take) + bytes(2 * int(2.5 * RATE))
    wav = write_wav(tmp_path / "rec" / "m-0.1.wav", pcm)
    doc = a_doc(pcm)
    doc.update(id="m-0.1", path="../rec/m-0.1.wav", sha256=bank_files.sha256_file(wav), capture_level=capture_level,
               takes=[{"id": f"m-0.1/0{i + 1}", "kind": "one_breath", "text": "hey emet, stop", "question": "stop",
                       "first_sound": "s", "slot": {"start": i * 4 * RATE, "end": (i + 1) * 4 * RATE},
                       "expect_wake": True, "retake_of": None, "exclude": None} for i in range(2)])
    root = tmp_path / "bank"
    bank_files.write(root / "manifests" / "m-0.1.json", doc, "manifest")
    bank_files.write(root / "bank.json", {
        "format": "emet-bank/1", "version": "2026-12-01", "files": ["manifests/m-0.1.json"],
        "rooms": {"unrecorded": {"description": "no record names the room"}},
        "speakers": {"s01": {"consent": "consent/s01.txt"}}}, "bank")
    return root


def test_another_engine_is_replayed_by_name_with_its_goldens_apart(fake_engine, tmp_path, capsys):
    """The whole path with an engine nobody ships: emet-listen in its own
    process loads it by name, its golden lies in its own folder with its
    name, its plugin's version and its params, and a run with other params
    is refused before it is compared."""
    root, golden, report = marked_bank(tmp_path, LEVEL), tmp_path / "golden", tmp_path / "report.json"
    args = [str(root), "--golden", str(golden), "--platform", "linux-test", "--engine", "fake-wake",
            "--engine-param", "lag_frames=2"]
    assert replay.main(args + ["--update"]) == 0, capsys.readouterr().out
    capsys.readouterr()
    written = bank_files.read(golden / "fake-wake" / "linux-test" / "m-0.1.json", "golden")
    assert written["conditions"] == {
        "threshold": None, "start_mean": "default", "cmninit": None, "flags": replay.FLAGS,
        "engine": "fake-wake", "engine_version": "emet-fake-wake 0.1.2", "engine_params": {"lag_frames": "2"}}
    assert [(w["take"], w["wake_end_sample"], w["lag_ms"]) for w in written["wakes"]] == [
        ("m-0.1/01", 7680, 160), ("m-0.1/02", 71680, 160)]
    assert [p.relative_to(golden).as_posix() for p in golden.rglob("*.json")] == ["fake-wake/linux-test/m-0.1.json"]
    assert replay.main(args + ["--report", str(report)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith("m-0.1: same as the golden, 2 wakes, 2 turns") and out[0].endswith(f"; capture {LEVEL}")
    assert out[-1].startswith(
        "total: 1 replayed on linux-test through the fake-wake engine (emet-fake-wake 0.1.2), 1 held to a golden")
    said = json.loads(report.read_text(encoding="utf-8"))
    assert (said["engine"], said["phase_ms"], said["conditions"]) == ("fake-wake", 0, written["conditions"])
    assert said["recordings"]["m-0.1"]["capture_level"] == LEVEL
    assert replay.main(args[:-1] + ["lag_frames=1"]) == 1
    assert "m-0.1: PROBLEM the golden was made under" in capsys.readouterr().out
    assert replay.main([*args[:6], "Fake_Wake"]) == 2
    assert "cannot name a folder of goldens" in capsys.readouterr().err


def test_a_model_param_reaches_the_engine_and_the_golden_keeps_its_hash(fake_engine, tmp_path, capsys):
    """The golden keeps `--engine-param model=DIR` by its sha256 alone, so the
    path must still reach the engine's body (review G1-tests-2).
    `fake-model-wake` starts only from a folder holding marker.txt."""
    from emet_sdk.validate import load_yaml

    root, golden, work, model = marked_bank(tmp_path), tmp_path / "golden", tmp_path / "work", tmp_path / "a model"
    model.mkdir()
    (model / "marker.txt").write_text("a model\n", encoding="utf-8")
    args = [str(root), "--golden", str(golden), "--platform", "linux-test", "--engine", "fake-model-wake",
            "--engine-param", f"model={model}", "--engine-param", "lag_frames=2", "--work", str(work), "--keep"]
    assert replay.main(args + ["--update"]) == 0, capsys.readouterr().out
    assert load_yaml(work / "m-0.1" / "body.yaml")["audio"]["wake"]["params"]["model"] == str(model.resolve())
    written = bank_files.read(golden / "fake-model-wake" / "linux-test" / "m-0.1.json", "golden")
    assert written["conditions"]["model_sha256"] == replay.model_sha256(model)
    assert written["conditions"]["engine_params"] == {"lag_frames": "2"}
    assert [w["take"] for w in written["wakes"]] == ["m-0.1/01", "m-0.1/02"]
    (model / "marker.txt").write_text("another model\n", encoding="utf-8")
    capsys.readouterr()
    assert replay.main(args) == 1, "another model is another condition"
    assert "m-0.1: PROBLEM the golden was made under" in capsys.readouterr().out


def test_a_phase_drops_the_first_ms_and_counts_from_the_recordings_first_sample(fake_engine, tmp_path, capsys):
    """T-turn 0.5 item 2: the same recording at phase 0 and at 40 ms, each
    golden in its own folder. The second's wakes end 640 samples later in
    the recording, in the same takes, over one frame fewer."""
    root, golden = marked_bank(tmp_path), tmp_path / "golden"
    args = [str(root), "--golden", str(golden), "--platform", "linux-test", "--engine", "fake-wake",
            "--engine-param", "lag_frames=2"]
    assert replay.main(args + ["--update"]) == 0
    assert replay.main(args + ["--update", "--phase-ms", "40"]) == 0
    at_0 = bank_files.read(golden / "fake-wake" / "linux-test" / "m-0.1.json", "golden")
    at_40 = bank_files.read(golden / "fake-wake" / "phase-40ms" / "linux-test" / "m-0.1.json", "golden")
    assert at_40["conditions"] == {**at_0["conditions"], "phase_ms": 40}
    assert [w["wake_end_sample"] for w in at_0["wakes"]] == [7680, 71680]
    assert [w["wake_end_sample"] for w in at_40["wakes"]] == [8320, 72320]
    assert [w["take"] for w in at_40["wakes"]] == ["m-0.1/01", "m-0.1/02"]
    assert (at_0["footer"]["frames"], at_40["footer"]["frames"]) == (100, 99)
    capsys.readouterr()
    assert replay.main(args + ["--phase-ms", "40"]) == 0
    assert replay.main(args) == 0
    assert capsys.readouterr().out.count("m-0.1: same as the golden") == 2
    assert replay.main(args + ["--phase-ms", "40.03"]) == 1
    assert "m-0.1: PROBLEM a phase of 40.03 ms is not a whole number of samples at 16000 Hz" in capsys.readouterr().out
