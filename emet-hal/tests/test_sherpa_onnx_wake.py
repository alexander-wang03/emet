"""The opt-in wake engine, sherpa-onnx keyword spotting.

Every test here runs with sherpa-onnx absent and with no model on disk: a
fake `sherpa_onnx` module stands in for the library, and a folder of the
model's file names with a handful of tokens stands in for the model. The
conftest points both default model places into each test's own folder, so
a model a developer downloaded is never found.

What a fake cannot show is whether the real model hears a real voice.
That was measured on recordings, outside the tests: 0.5.5's report set on
sherpa-onnx 2.0.1 (`releases/v0.5.5/wake-3m-2026-10-27/result.md`) and the
same set on 2.0.3 (`releases/v0.5.8/evidence/wk1/`).
"""

from __future__ import annotations

import asyncio
import importlib.metadata
import subprocess
import sys
import types
from array import array
from pathlib import Path

import pytest

from emet_hal import sherpa_onnx_wake as W
from emet_hal.sherpa_onnx_wake import (
    DEFAULT_BOOST,
    DEFAULT_THRESHOLD,
    MODEL_FILES,
    MODEL_NAME,
    MODEL_SHA256,
    MODEL_URL,
    SherpaOnnxWake,
)
from emet_sdk.discovery import PluginRegistry


def run(coro):
    return asyncio.run(coro)


#: Samples a fake decode call needs: 320 ms, four of the engine's frames.
CALL_SAMPLES = 5120
SILENCE = b"\x00\x00" * 1280


# ------------------------------------------------------------- the fakes


class FakeResult:
    def __init__(self, keyword: str = "", tokens=(), timestamps=()) -> None:
        self.keyword = keyword
        self.tokens = list(tokens)
        self.timestamps = list(timestamps)


class FakeStream:
    def __init__(self) -> None:
        self.samples: list[float] = []
        self.calls = 0
        self.pending = FakeResult()

    def accept_waveform(self, rate, samples) -> None:
        assert rate == 16000
        self.samples.extend(samples)


class FakeInner:
    """The binding's spotter, `KeywordSpotter.keyword_spotter`."""

    def __init__(self, outer: "FakeSpotter") -> None:
        self.outer = outer

    def get_result(self, stream: FakeStream) -> FakeResult:
        # A second fetch after a keyword comes back empty, as the real one does.
        result, stream.pending = stream.pending, FakeResult()
        self.outer.fetches += 1
        return result


class FakeSpotter:
    """sherpa_onnx.KeywordSpotter, scripted.

    `script` maps a decode call's index on a stream to a keyword whose last
    token is at an absolute encoder frame; `resets_at` is the call at which
    the real spotter would have reset the stream by itself, after which its
    frame indices count from that call's first frame.
    """

    instances: list["FakeSpotter"] = []
    script: dict[int, tuple[str, list[str], list[int]]] = {}
    resets_at: int | None = None
    refuse: Exception | None = None

    def __init__(self, **kwargs) -> None:
        if FakeSpotter.refuse is not None:
            raise FakeSpotter.refuse
        self.kwargs = kwargs
        self.keywords_path = Path(kwargs["keywords_file"])
        self.keywords_text = self.keywords_path.read_text(encoding="utf-8")
        self.keyword_spotter = FakeInner(self)
        self.streams: list[FakeStream] = []
        self.fetches = 0
        FakeSpotter.instances.append(self)

    def create_stream(self) -> FakeStream:
        stream = FakeStream()
        self.streams.append(stream)
        return stream

    def is_ready(self, stream: FakeStream) -> bool:
        return len(stream.samples) >= (stream.calls + 1) * CALL_SAMPLES

    def decode_stream(self, stream: FakeStream) -> None:
        k = stream.calls
        stream.calls += 1
        if k in self.script:
            keyword, tokens, frames = self.script[k]
            base = 8 * self.resets_at if self.resets_at is not None and k >= self.resets_at else 0
            stream.pending = FakeResult(keyword, tokens, [(f - base) * 0.04 for f in frames])


@pytest.fixture
def fake(monkeypatch):
    """A `sherpa_onnx` module whose KeywordSpotter is FakeSpotter, installed for one test."""
    FakeSpotter.instances = []
    FakeSpotter.script = {}
    FakeSpotter.resets_at = None
    FakeSpotter.refuse = None
    module = types.ModuleType("sherpa_onnx")
    module.KeywordSpotter = FakeSpotter
    monkeypatch.setitem(sys.modules, "sherpa_onnx", module)
    monkeypatch.setattr(W, "installed_version", lambda: "2.0.3")
    return FakeSpotter


TOKENS = ["<blk>", "<sos/eos>", "<unk>", "HH", "EY1", "EH1", "M", "AH0", "B", "AA1", "R", "N", "IY0", "IY1", "D", "Z", "AO1", "K", "S"]
LEXICON = {
    "HEY": ["HH EY1"],
    "BARNABY": ["B AA1 R N AH0 B IY0"],
    "EMMA": ["EH1 M AH0"],
    "READ": ["R IY1 D", "R EH1 D"],
}


def make_model(folder: Path, *, leave_out: tuple[str, ...] = ()) -> Path:
    """A folder with the model's file names, a few tokens and a tiny dictionary."""
    folder.mkdir(parents=True, exist_ok=True)
    for role, name in MODEL_FILES.items():
        if role in leave_out:
            continue
        path = folder / name
        if role == "tokens":
            path.write_text("".join(f"{t} {i}\n" for i, t in enumerate(TOKENS)), encoding="utf-8")
        elif role == "lexicon":
            path.write_text("".join(f"{w} {p}\n" for w, ps in LEXICON.items() for p in ps), encoding="utf-8")
        else:
            path.write_bytes(b"")
    return folder


@pytest.fixture
def model(tmp_path) -> Path:
    return make_model(tmp_path / "model")


def started(phrase: str, **params) -> SherpaOnnxWake:
    plugin = SherpaOnnxWake({"engine": "sherpa-onnx", "params": params}, phrase)
    run(plugin.start())
    return plugin


def frames(n: int, frame: bytes = SILENCE) -> list[bytes]:
    return [frame] * n


def feed(plugin: SherpaOnnxWake, n: int, frame: bytes = SILENCE) -> list:
    async def go():
        return [await plugin.process(f) for f in frames(n, frame)]

    return run(go())


# ------------------------------------------------------- spelling a phrase


def test_hey_emet_is_spelled_from_the_shipped_lexicon(fake, model):
    """`emet` is in no dictionary; the shipped line is the one 0.5.5 measured."""
    plugin = started("hey emet", model=str(model))
    assert plugin.describe().healthy, plugin.health().detail
    assert plugin.keyword_lines == ("HH EY1 EH1 M AH0 @HEY_EMET",)
    assert fake.instances[0].keywords_text == "HH EY1 EH1 M AH0 @HEY_EMET\n"
    assert plugin.describe().can_detect("hey emet")


def test_an_english_phrase_needs_no_lexicon(fake, model):
    plugin = started("hey barnaby", model=str(model))
    assert plugin.describe().healthy, plugin.health().detail
    assert plugin.keyword_lines == ("HH EY1 B AA1 R N AH0 B IY0 @HEY_BARNABY",)


def test_every_pronunciation_of_a_word_is_a_line_of_its_own(fake, model):
    plugin = started("read emet", model=str(model))
    assert plugin.keyword_lines == ("R IY1 D EH1 M AH0 @READ_EMET", "R EH1 D EH1 M AH0 @READ_EMET")


def test_an_unknown_word_is_unpronounceable_and_says_where_to_fix_it(fake, model):
    """The message has pocketsphinx's shape, naming the word, the phrase and the param to write."""
    plugin = started("hey zorbax", model=str(model))
    health = plugin.health()
    assert health.faults == ("unpronounceable_phrase",)
    assert health.detail.startswith("no pronunciation for 'zorbax' in 'hey zorbax'.")
    assert "`audio.wake.params.keywords`" in health.detail
    assert not plugin.describe().healthy
    assert plugin.describe().phrases == frozenset()
    assert not plugin.describe().can_detect("hey zorbax")
    assert fake.instances == [], "no spotter is built for a phrase it cannot spell"


def test_keywords_override_the_phrases_spelling(fake, model):
    plugin = started("hey zorbax", model=str(model), keywords="HH EY1  Z AO1 R B AA1 K S")
    assert plugin.describe().healthy, plugin.health().detail
    assert plugin.keyword_lines == ("HH EY1 Z AO1 R B AA1 K S @HEY_ZORBAX",)


def test_keywords_may_be_a_list_and_may_carry_their_own_marks(fake, model):
    lines = ["HH EY1 EH1 M AH0 :2.0 #0.2 @HEY_EMET", "EH1 M AH0"]
    plugin = started("hey emet", model=str(model), keywords=lines)
    assert plugin.describe().healthy, plugin.health().detail
    assert plugin.keyword_lines == ("HH EY1 EH1 M AH0 :2.0 #0.2 @HEY_EMET", "EH1 M AH0 @HEY_EMET")


def test_a_token_the_model_lacks_is_refused_before_the_spotter_is_built(fake, model):
    """sherpa-onnx 2.0.3 ends the whole process on such a line (exit 127,
    2026-12-01), so the plugin has to find it first and say so."""
    plugin = started("hey emet", model=str(model), keywords="HH EY1 EH1 M QQ9")
    health = plugin.health()
    assert health.faults == ("unpronounceable_phrase",)
    assert "'QQ9'" in health.detail
    assert "tokens.txt" in health.detail
    assert fake.instances == []


@pytest.mark.parametrize("given", [
    "@HEY_EMET", ":2.0", "<blk>", "<sos/eos> <unk> #0.2", ["HH EY1 EH1 M AH0", "<blk> @HEY_EMET"],
])
def test_a_keywords_line_that_spells_no_sound_is_refused(fake, model, given):
    """Such a line built a spotter that booted healthy and never fired
    (review G1-code-1). The model's own tokens are in the fixture's
    tokens.txt, so it is this check that refuses them."""
    assert {"<blk>", "<sos/eos>", "<unk>"} <= W.read_tokens(model / MODEL_FILES["tokens"])
    plugin = started("hey emet", model=str(model), keywords=given)
    health = plugin.health()
    assert health.faults == ("unpronounceable_phrase",)
    assert "holds no token of the model's tokens.txt that spells a sound" in health.detail
    assert "`audio.wake.params.keywords`" in health.detail
    assert not plugin.describe().healthy
    assert fake.instances == []


@pytest.mark.parametrize("word", ["#abc", "#", ":x", ":", "#2.0", "#nan", "#inf", ":-50", "#0", ":0", ":inf"])
def test_a_mark_out_of_its_range_is_refused_naming_the_param_and_the_word(fake, model, word):
    """A word that is no number reached std::stof, and the owner read
    "invalid stof argument" with neither the param nor the word (review
    G1-code-4). A number out of the range the params hold booted healthy
    and never fired on the real library (verifier-1)."""
    plugin = started("hey emet", model=str(model), keywords=f"HH EY1 EH1 M AH0 {word}")
    health = plugin.health()
    assert health.faults == ("start_failed",)
    assert f"holds {word!r}" in health.detail and "`audio.wake.params.keywords`" in health.detail
    assert fake.instances == []


@pytest.mark.parametrize("given", [5, "", [], [""], ["HH EY1", 3], {"HH": "EY1"}])
def test_keywords_that_are_no_token_lines_are_refused(fake, model, given):
    plugin = started("hey emet", model=str(model), keywords=given)
    assert plugin.health().faults == ("start_failed",)
    assert "`audio.wake.params.keywords`" in plugin.health().detail
    assert fake.instances == []


# ---------------------------------------------------- what start() reports


def test_without_the_library_it_names_the_extra(monkeypatch, model):
    monkeypatch.setitem(sys.modules, "sherpa_onnx", None)
    plugin = started("hey emet", model=str(model))
    health = plugin.health()
    assert health.faults == ("no_library",)
    assert "`emet-hal[sherpa]`" in health.detail
    assert not plugin.describe().healthy


def test_without_a_model_it_names_the_fetch_and_the_sha256(fake):
    plugin = started("hey emet")
    health = plugin.health()
    assert health.faults == ("no_model",)
    assert MODEL_URL in health.detail
    assert f"echo '{MODEL_SHA256}  {MODEL_NAME}.tar.bz2' | sha256sum -c" in health.detail
    assert str(W.user_models_dir() / MODEL_NAME) in health.detail
    assert str(W.SYSTEM_MODELS / MODEL_NAME) in health.detail
    assert "never fetched at boot" in health.detail
    assert fake.instances == []


def test_the_fetch_hint_unpacks_only_when_the_sha256_matches():
    """Pasted as printed, the hint unpacked an archive whose sha256 had just
    failed, since its lines ran one after another (review G3-code-6)."""
    commands = [line.strip() for line in W.fetch_hint().replace(" \\\n", " ").splitlines()]
    assert commands[0] == f"curl -LO {MODEL_URL}"
    check, folder, unpack = (part.strip() for part in commands[1].split("&&"))
    assert check == f"echo '{MODEL_SHA256}  {MODEL_NAME}.tar.bz2' | sha256sum -c"
    assert folder == f"mkdir -p '{W.user_models_dir()}'"
    assert unpack == f"tar xjf {MODEL_NAME}.tar.bz2 -C '{W.user_models_dir()}'"
    assert len(commands) == 2


def test_the_users_folder_is_looked_in(fake):
    make_model(W.user_models_dir() / MODEL_NAME)
    plugin = started("hey emet")
    assert plugin.describe().healthy, plugin.health().detail
    assert plugin.model_dir == W.user_models_dir() / MODEL_NAME


def test_the_machines_folder_is_looked_in_after_the_users(fake):
    make_model(W.SYSTEM_MODELS / MODEL_NAME)
    plugin = started("hey emet")
    assert plugin.model_dir == W.SYSTEM_MODELS / MODEL_NAME
    make_model(W.user_models_dir() / MODEL_NAME)
    assert started("hey emet").model_dir == W.user_models_dir() / MODEL_NAME


def test_a_default_folder_missing_a_file_is_passed_over(fake):
    """A half-unpacked archive in the user's folder is never handed to the
    spotter, whose missing joiner is an AssertionError (review G1-tests-7)."""
    make_model(W.user_models_dir() / MODEL_NAME, leave_out=("joiner",))
    plugin = started("hey emet")
    assert plugin.health().faults == ("no_model",) and fake.instances == []
    make_model(W.SYSTEM_MODELS / MODEL_NAME)
    assert started("hey emet").model_dir == W.SYSTEM_MODELS / MODEL_NAME


def test_a_named_folder_wins_outright(fake, model):
    make_model(W.user_models_dir() / MODEL_NAME)
    assert started("hey emet", model=str(model)).model_dir == model


def test_a_named_folder_missing_a_file_names_the_file(fake, tmp_path):
    folder = make_model(tmp_path / "half", leave_out=("joiner",))
    plugin = started("hey emet", model=str(folder))
    assert plugin.health().faults == ("no_model",)
    assert MODEL_FILES["joiner"] in plugin.health().detail
    assert fake.instances == []


def test_the_guard_keeps_a_developers_models_out(tmp_path):
    """The conftest's guard puts both default places inside this test's folder."""
    assert W.user_models_dir().is_relative_to(tmp_path)
    assert W.SYSTEM_MODELS.is_relative_to(tmp_path)


def test_the_measured_settings_reach_the_spotter(fake, model):
    started("hey emet", model=str(model))
    kwargs = fake.instances[0].kwargs
    assert kwargs["keywords_threshold"] == DEFAULT_THRESHOLD == 0.1
    assert kwargs["keywords_score"] == DEFAULT_BOOST == 1.5
    assert kwargs["num_threads"] == 1
    assert kwargs["num_trailing_blanks"] == 1
    assert kwargs["max_active_paths"] == 4
    assert kwargs["provider"] == "cpu"
    assert kwargs["encoder"] == str(model / MODEL_FILES["encoder"])
    assert kwargs["tokens"] == str(model / MODEL_FILES["tokens"])


def test_a_manifest_can_tune_them(fake, model):
    started("hey emet", model=str(model), threshold=0.25, boost=1.0, num_threads=2)
    kwargs = fake.instances[0].kwargs
    assert (kwargs["keywords_threshold"], kwargs["keywords_score"], kwargs["num_threads"]) == (0.25, 1.0, 2)


@pytest.mark.parametrize("params", [
    {"threshold": 0}, {"threshold": 1.5}, {"threshold": "x"}, {"boost": 0}, {"boost": -1.0},
    {"num_threads": 0}, {"num_threads": 1.5}, {"num_threads": True},
])
def test_a_bad_setting_is_refused_by_name(fake, model, params):
    plugin = started("hey emet", model=str(model), **params)
    assert plugin.health().faults == ("start_failed",)
    assert f"`audio.wake.params.{next(iter(params))}`" in plugin.health().detail
    assert fake.instances == []


def test_a_spotter_that_will_not_build_is_start_failed(fake, model):
    fake.refuse = RuntimeError("bad model")
    plugin = started("hey emet", model=str(model))
    assert plugin.health().faults == ("start_failed",)
    assert "RuntimeError: bad model" in plugin.health().detail


def test_the_keywords_file_is_gone_once_the_spotter_has_read_it(fake, model):
    started("hey emet", model=str(model))
    path = fake.instances[0].keywords_path
    assert not path.exists()
    assert not path.parent.exists()


def test_describe_names_the_installed_version(fake, model, monkeypatch):
    """The boot line prints `describe().engine`, so the version measured shows."""
    plugin = started("hey emet", model=str(model))
    assert plugin.describe().engine == "sherpa-onnx 2.0.3"
    assert SherpaOnnxWake.engine == "sherpa-onnx", "the manifest's name stays bare"
    monkeypatch.setattr(W, "installed_version", lambda: None)
    assert started("hey emet", model=str(model)).describe().engine == "sherpa-onnx"


def test_installed_version_reads_the_distribution(monkeypatch):
    monkeypatch.setattr(importlib.metadata, "version", lambda name: {"sherpa-onnx": "9.9.9"}[name])
    assert W.installed_version() == "9.9.9"

    def missing(name):
        raise importlib.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(importlib.metadata, "version", missing)
    assert W.installed_version() is None


def test_the_descriptor_states_the_rate_and_frame_it_wants(fake, model):
    descriptor = started("hey emet", model=str(model)).describe()
    assert (descriptor.sample_rate, descriptor.frame_samples) == (16000, 1280)
    assert descriptor.supports_custom_phrases


def test_the_module_imports_without_the_library():
    """The engine lists entry points and imports this module on a body with
    no extra; only `start()` imports sherpa_onnx."""
    code = ("import sys; sys.modules['sherpa_onnx'] = None; "
            "import emet_hal.sherpa_onnx_wake as m; print(m.SherpaOnnxWake.engine)")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "sherpa-onnx"


# ------------------------------------------------------------- detection


def test_frames_go_in_as_int16_scaled_to_one(fake, model):
    plugin = started("hey emet", model=str(model))
    frame = array("h", [-32768, 0, 16384, 32767] + [0] * 1276).tobytes()
    feed(plugin, 1, frame)
    assert fake.instances[0].streams[0].samples[:4] == [-1.0, 0.0, 0.5, 32767 / 32768]


def test_one_event_per_keyword_until_reset(fake, model):
    fake.script = {1: ("HEY_EMET", ["HH", "EY1", "EH1", "M", "AH0"], [5, 7, 9, 10, 12]),
                   2: ("HEY_EMET", ["HH", "EY1", "EH1", "M", "AH0"], [13, 15, 17, 18, 19])}
    plugin = started("hey emet", model=str(model))
    events = feed(plugin, 12)
    woke = [i for i, e in enumerate(events) if e is not None]
    assert woke == [7], "the second keyword waits for the engine's reset"
    assert events[7].phrase == "hey emet"
    assert events[7].confidence == 1.0
    run(plugin.reset())
    assert len(fake.instances[0].streams) == 2, "reset starts a fresh stream"
    assert any(e is not None for e in feed(plugin, 12))


def test_the_lag_is_the_audio_fed_after_the_last_token(fake, model):
    """Call 1 reports the keyword after 640 ms fed; the last token's frame
    is 12, which ends at 520 ms; so 120 ms were heard after the phrase."""
    fake.script = {1: ("HEY_EMET", ["HH", "EY1", "EH1", "M", "AH0"], [5, 7, 9, 10, 12])}
    plugin = started("hey emet", model=str(model))
    event = next(e for e in feed(plugin, 8) if e is not None)
    assert event.lag_ms == pytest.approx(120.0)
    assert plugin.last["last_end_ms"] == pytest.approx(520.0)
    assert plugin.last["base_frames"] == 0


def test_the_lag_survives_the_spotters_own_reset(fake, model):
    """The spotter restarted its frame count at call 3, so it reports the
    last token at frame 26 where the stream's clock says 50. Fired at call
    6 (2240 ms fed), the phrase ended at 51 x 40 = 2040 ms: a lag of 200.
    Read without the correction it would be 1160 ms, past the engine's 640."""
    fake.resets_at = 3
    fake.script = {6: ("HEY_EMET", ["HH", "EY1", "EH1", "M", "AH0"], [42, 45, 47, 49, 50])}
    plugin = started("hey emet", model=str(model))
    event = next(e for e in feed(plugin, 28) if e is not None)
    assert plugin.last["rel_frames"] == [18, 21, 23, 25, 26]
    assert plugin.last["base_frames"] == 24
    assert event.lag_ms == pytest.approx(200.0)


def test_the_result_is_fetched_once_a_decode(fake, model):
    """A second fetch after a keyword comes back empty, so one read a call."""
    fake.script = {1: ("HEY_EMET", ["HH", "EY1", "EH1", "M", "AH0"], [5, 7, 9, 10, 12])}
    plugin = started("hey emet", model=str(model))
    feed(plugin, 8)
    spotter = fake.instances[0]
    assert spotter.fetches == spotter.streams[0].calls


def test_silence_does_not_wake_it(fake, model):
    plugin = started("hey emet", model=str(model))
    assert feed(plugin, 40) == [None] * 40


def test_an_engine_that_did_not_start_hears_nothing(fake):
    plugin = started("hey emet")
    assert run(plugin.process(SILENCE)) is None


def test_shutdown_stops_listening(fake, model):
    plugin = started("hey emet", model=str(model))
    run(plugin.shutdown())
    assert not plugin.describe().healthy
    assert run(plugin.process(SILENCE)) is None


def test_it_carries_nothing_to_the_next_boot(fake, model):
    assert started("hey emet", model=str(model)).carry_over() == {}


# ------------------------------------------------------------ its caller


def test_the_engine_finds_it_by_name():
    """`audio.wake.engine: sherpa-onnx` resolves through the installed entry point."""
    points = {ep.name: ep.value for ep in importlib.metadata.entry_points(group="emet.wake")}
    assert points.get("sherpa-onnx") == "emet_hal.sherpa_onnx_wake:SherpaOnnxWake"
    assert PluginRegistry.discover().load_wake("sherpa-onnx") is SherpaOnnxWake
