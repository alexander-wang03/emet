"""An opt-in wake word engine: sherpa-onnx keyword spotting.

pocketsphinx stays the default (D16). This engine is for an owner who
wants the name heard from across a room and will download a model for it.
On 0.5.5's recordings at about 3 m (one voice, one room, offline replays)
it woke 24 of 45 one-breath "hey emet" where pocketsphinx at 1e-15 woke 6,
and it fired 0 times in five minutes of talk where pocketsphinx fired 3
(`releases/v0.5.5/wake-3m-2026-10-27/result.md`, 2026-10-27). Near the
microphone it wakes slightly less often than pocketsphinx.

**Open vocabulary, as pocketsphinx has.** The phrase is taught at start as
a line of the model's tokens, with no training, so `identity.wake_word`
stays free text. The model's tokens are stressed ARPAbet phones, and an
English word is looked up in the model's own `en.phone` (CMU dictionary
format). A word outside it needs a pronunciation, as with pocketsphinx:
`SHIPPED_LEXICON` gives "emet" one, and `params.keywords` overrides the
whole phrase's spelling with a token line of the owner's.

**The model is a file the owner downloads once.** The plugin never fetches
it: a robot that downloaded thirty megabytes because a manifest named an
engine would be doing something nobody asked for. It looks in
`params.model`, then `$XDG_DATA_HOME/emet/wake/<model>`
(`~/.local/share/emet/wake/<model>`), then `/etc/emet/wake/<model>`, the
places `emet_providers.piper` uses for voices, and when it finds nothing it
names the commands that fetch the model and check its sha256. The model is
`sherpa-onnx-kws-zipformer-zh-en-3M-2025-12-20` from sherpa-onnx's
`kws-models` release. Its card says Apache-2.0; its training data is
stated nowhere (verified 2026-12-01, the ModelScope card and the sherpa-onnx
docs page), which is why the plugin is opt-in and the docs say so
(0.5.8-D3).

**Where the phrase ended.** The engine hands the transcriber the audio
after the phrase ended, so `WakeEvent.lag_ms` is how much audio was fed
after the keyword's last token. sherpa-onnx reports each token's encoder
frame (40 ms: 10 ms features, subsampled by 4), counted from the stream's
last reset, and the spotter resets a stream by itself after 1.5 s of
blanks, which restarts that count. `_hit()` puts the frame back on the
stream's own clock. The arithmetic comes from reading
`keyword-spotter-transducer-impl.h` and `transducer-keyword-decoder.cc` in
sherpa-onnx's source (Apache-2.0) and is 0.5.5's `kws_core.py`, which
checked it against streams that cannot have reset themselves: 32 of 32
detections within one 40 ms frame, and 0 of 32 with the correction
removed (`kws_check.out`, 2026-10-27).

**On confidence.** sherpa-onnx gives the caller no calibrated score, so
every `WakeEvent` carries `confidence=1.0`, as pocketsphinx's do. Tune
`params.threshold` and `params.boost` instead.

Params, all optional, from the manifest's `audio.wake.params`:

    model        a directory holding the model's files; wins outright over
                 the default places.
    threshold    keywords_threshold, 0 to 1, higher is stricter. Default
                 DEFAULT_THRESHOLD.
    boost        keywords_score; larger lets the keyword survive the beam
                 more easily, so it fires more. Default DEFAULT_BOOST.
    keywords     a token line, or a list of them, used as given in place
                 of the phrase's spelling, such as "HH EY1 EH1 M AH0".
                 Each line holds at least one token that spells a sound;
                 a `#` threshold on it is above 0 and at most 1, and a
                 `:` boost above 0, as `threshold` and `boost` are.
    num_threads  onnxruntime threads. Default 1, the measured setting.

Dependencies: `sherpa-onnx` (Apache-2.0), pinned to the measured 2.0.3
through the `sherpa` extra, and through it `sherpa-onnx-core`, which
carries onnxruntime; its Linux wheel also carries alsa-lib (LGPL-2.1),
recorded in `tools/licences.json` (0.5.8-D4). No numpy: the frames go in
as Python floats, which gave the same detections as numpy's float32 on
2026-12-01.
"""

from __future__ import annotations

import asyncio
import importlib.metadata
import itertools
import logging
import math
import os
import shutil
import tempfile
from array import array
from pathlib import Path
from typing import Any, Mapping, Sequence

from emet_sdk.plugin import WakePlugin
from emet_sdk.types import Health, WakeDescriptor, WakeEvent

__all__ = [
    "SherpaOnnxWake",
    "SHIPPED_LEXICON",
    "DEFAULT_THRESHOLD",
    "DEFAULT_BOOST",
    "MODEL_NAME",
    "MODEL_SHA256",
    "MODEL_URL",
    "MODEL_FILES",
    "SYSTEM_MODELS",
    "user_models_dir",
    "model_dirs",
    "fetch_hint",
]

log = logging.getLogger("emet_hal.sherpa_onnx")

#: The distribution the engine comes from, whose version `describe()` names.
DISTRIBUTION = "sherpa-onnx"

#: Audio this engine expects: 16 kHz mono int16 in 80 ms frames, the
#: frame pocketsphinx takes, so the engine's capture path is unchanged.
SAMPLE_RATE = 16000
FRAME_SAMPLES = 1280

#: The keyword model, its archive in sherpa-onnx's `kws-models` release,
#: and that archive's sha256 (the release's `checksum.txt` and GitHub's own
#: digest agree, verified 2026-12-01).
MODEL_NAME = "sherpa-onnx-kws-zipformer-zh-en-3M-2025-12-20"
MODEL_URL = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/kws-models/{MODEL_NAME}.tar.bz2"
MODEL_SHA256 = "68447f4fbc67e70eee3a93961f36e81e98f47aef73ce7e7ca00885c6cd3616a6"

#: The files read from the model's directory: the int8 encoder and joiner
#: with the fp32 decoder (the decoder ships fp32 only), chunk 16, the
#: combination 0.5.5 measured. `lexicon` is needed only to spell a phrase.
MODEL_FILES: Mapping[str, str] = {
    "tokens": "tokens.txt",
    "encoder": "encoder-epoch-13-avg-2-chunk-16-left-64.int8.onnx",
    "decoder": "decoder-epoch-13-avg-2-chunk-16-left-64.onnx",
    "joiner": "joiner-epoch-13-avg-2-chunk-16-left-64.int8.onnx",
    "lexicon": "en.phone",
}

#: The machine's models, beside its voices.
SYSTEM_MODELS = Path("/etc/emet/wake")

#: The operating point 0.5.5 chose on its tuning recordings by a rule
#: written before the sweep was read (at most one soak decoy and no extra
#: soak wake, then the most wakes; `stable.py`), and that the report set
#: then measured: threshold 0.1, boost 1.5.
DEFAULT_THRESHOLD = 0.1
DEFAULT_BOOST = 1.5
DEFAULT_THREADS = 1

#: The spotter's own settings, as measured: a keyword fires on the first
#: frame with more than one blank after its last token, and four paths
#: survive the beam.
TRAILING_BLANKS = 1
MAX_ACTIVE_PATHS = 4

#: The encoder's frame, and how many of them one decode call advances for
#: chunk 16 (32 feature frames, subsampled by 4; measured by 0.5.5's
#: `kws_check.py`).
ENCODER_FRAME_MS = 40.0
FRAMES_PER_DECODE = 8

#: Pronunciations for names the model's dictionary lacks, in its stressed
#: ARPAbet. "emet" is spelled without its final T: spelled as pocketsphinx
#: spells it (EH1 M EH0 T and two others), it woke 0 of 109 tuning takes,
#: since on this voice the model never emits the released T in time
#: (0.5.5's `pilot_spell.out`, 2026-10-27). The cost is that "hey emma" has
#: the same tokens and wakes it too.
SHIPPED_LEXICON: Mapping[str, tuple[str, ...]] = {
    "emet": ("EH1 M AH0",),
}

#: Marks a keyword line may carry after its tokens, in sherpa-onnx's
#: keywords format: `:boost`, `#threshold`, `@phrase`.
_LINE_MARKS = (":", "#", "@")

#: The model's own tokens, the first three of its tokens.txt, which spell
#: no sound: a line of these and marks alone builds a spotter that never fires.
_NO_SOUND = frozenset({"<blk>", "<sos/eos>", "<unk>"})


def user_models_dir() -> Path:
    """A person's wake models folder, `$XDG_DATA_HOME/emet/wake` or else `~/.local/share/emet/wake`."""
    base = os.environ.get("XDG_DATA_HOME")
    root = Path(base) if base else Path.home() / ".local" / "share"
    return root / "emet" / "wake"


def model_dirs(params: Mapping[str, Any]) -> list[Path]:
    """Where the model's directory is looked for, in order, with `params.model` winning outright."""
    explicit = params.get("model")
    if explicit:
        return [Path(str(explicit)).expanduser()]
    return [user_models_dir() / MODEL_NAME, SYSTEM_MODELS / MODEL_NAME]


def fetch_hint() -> str:
    """The commands that fetch the model, check its sha256 and unpack it where the plugin looks, only when it matches."""
    folder = user_models_dir()
    archive = f"{MODEL_NAME}.tar.bz2"
    return (
        f"    curl -LO {MODEL_URL}\n"
        f"    echo '{MODEL_SHA256}  {archive}' | sha256sum -c && \\\n"
        f"      mkdir -p '{folder}' && tar xjf {archive} -C '{folder}'"
    )


def installed_version() -> str | None:
    """The installed sherpa-onnx's version, or None when it is not installed."""
    try:
        return importlib.metadata.version(DISTRIBUTION)
    except importlib.metadata.PackageNotFoundError:
        return None


def read_tokens(path: Path) -> frozenset[str]:
    """The model's token set, the first column of `tokens.txt`."""
    with open(path, encoding="utf-8") as f:
        return frozenset(line.split()[0] for line in f if line.split())


def read_lexicon(path: Path, words: Sequence[str]) -> dict[str, list[str]]:
    """The pronunciations `en.phone` gives each of `words`, upper-cased, read in one pass."""
    wanted = {w.upper() for w in words}
    found: dict[str, list[str]] = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            parts = line.split()
            if len(parts) >= 2 and parts[0] in wanted:
                found.setdefault(parts[0], []).append(" ".join(parts[1:]))
    return found


def label_of(phrase: str) -> str:
    """The keyword's label in sherpa-onnx's format, the phrase upper-cased with `_` between words."""
    return "@" + "_".join(phrase.upper().split())


class SherpaOnnxWake(WakePlugin):
    """Wake detection through sherpa-onnx keyword spotting, opt-in."""

    engine = "sherpa-onnx"

    def __init__(self, config: Mapping[str, Any], phrase: str) -> None:
        super().__init__(config, phrase)
        self._spotter: Any = None
        self._stream: Any = None
        self._fault: str | None = None
        self._fault_kind = "start_failed"
        self._listening = False
        self._fired = False
        self._version = installed_version()
        #: Samples fed since the stream began, and decode calls made on it.
        self._fed = 0
        self._calls = 0
        #: The model's directory once found, and the keyword lines taught.
        self.model_dir: Path | None = None
        self.keyword_lines: tuple[str, ...] = ()
        #: The detection behind the last event, for a replay's record.
        self.last: dict[str, Any] | None = None

    # ------------------------------------------------------------ lifecycle

    async def start(self) -> None:
        """Find the model, spell the phrase, and build the spotter.

        Does not raise. A missing library, a missing model, a phrase it
        cannot spell and a bad parameter are each reported through
        `describe()` as `healthy=False` with a fault kind in `health()`,
        as pocketsphinx's are, so the boot check names the problem.
        """
        try:
            import sherpa_onnx
        except ImportError:
            self._fail(
                "sherpa-onnx is not installed. It is an optional dependency: "
                "install `emet-hal[sherpa]`, or point `audio.wake.engine` at an "
                "engine you do have.",
                kind="no_library",
            )
            return

        try:
            threshold, boost, threads = self._settings()
        except ValueError as exc:
            self._fail(str(exc))
            return

        folder = self._find_model()
        if folder is None:
            return

        try:
            tokens = read_tokens(folder / MODEL_FILES["tokens"])
            lines = self._lines(folder)
        except OSError as exc:
            self._fail(f"could not read the keyword model in {folder}: {exc}", kind="no_model")
            return
        if lines is None:
            return
        # sherpa-onnx ends the whole process when a keyword line holds a
        # token its model lacks (2.0.3, read 2026-12-01: exit status 127
        # from `EncodeBase`), so every token is checked here first.
        unknown = sorted({t for line in lines for t in line.split() if not t.startswith(_LINE_MARKS)} - tokens)
        if unknown:
            shown = ", ".join(repr(t) for t in unknown)
            self._fail(
                f"the keyword line for {self.phrase!r} holds {shown}, which the model's "
                f"tokens.txt does not have. Write the phrase in the model's stressed "
                f"ARPAbet phones under `audio.wake.params.keywords`, such as "
                f"'HH EY1 EH1 M AH0', or leave it out to spell the phrase from the "
                f"model's dictionary.",
                kind="unpronounceable_phrase",
            )
            return
        if self._unsound(lines):
            return

        try:
            self._spotter = await asyncio.to_thread(self._build, sherpa_onnx, folder, lines, threshold, boost, threads)
        except Exception as exc:  # noqa: BLE001 - onnxruntime and the binding raise broadly
            self._fail(f"could not start sherpa-onnx keyword spotting from {folder}: {type(exc).__name__}: {exc}")
            return
        self.model_dir = folder
        self.keyword_lines = tuple(lines)
        self._new_stream()
        self._listening = True
        log.info("sherpa-onnx: listening for %r with %s from %s", self.phrase, "; ".join(lines), folder)

    def _settings(self) -> tuple[float, float, int]:
        """The threshold, boost and thread count, each checked, or ValueError naming the bad one."""
        p = self.params
        try:
            threshold = float(p.get("threshold", DEFAULT_THRESHOLD))
            boost = float(p.get("boost", DEFAULT_BOOST))
        except (TypeError, ValueError):
            raise ValueError(
                f"`audio.wake.params.threshold` and `boost` must be numbers; got "
                f"{p.get('threshold')!r} and {p.get('boost')!r}"
            ) from None
        if not 0.0 < threshold <= 1.0:
            raise ValueError(f"`audio.wake.params.threshold` must be above 0 and at most 1; got {threshold!r}")
        if not boost > 0.0:
            raise ValueError(f"`audio.wake.params.boost` must be above 0; got {boost!r}")
        threads = p.get("num_threads", DEFAULT_THREADS)
        if isinstance(threads, bool) or not isinstance(threads, int) or threads < 1:
            raise ValueError(f"`audio.wake.params.num_threads` must be a whole number from 1; got {threads!r}")
        return threshold, boost, threads

    def _find_model(self) -> Path | None:
        """The first model directory holding every file the spotter loads, or None with the fault set."""
        candidates = model_dirs(self.params)
        needed = [MODEL_FILES[k] for k in ("tokens", "encoder", "decoder", "joiner")]
        for folder in candidates:
            if folder.is_dir():
                missing = [name for name in needed if not (folder / name).is_file()]
                if not missing:
                    return folder
                if self.params.get("model"):
                    self._fail(
                        f"{folder} holds no {', '.join(missing)}. The plugin reads {MODEL_NAME}; "
                        f"fetch it once with:\n{fetch_hint()}\nand name the unpacked "
                        f"folder under `audio.wake.params.model`, or leave that out.",
                        kind="no_model",
                    )
                    return None
        looked = ", ".join(str(p) for p in candidates)
        self._fail(
            f"no keyword model {MODEL_NAME}. Looked for {looked}. Fetch it once, check "
            f"its sha256 and unpack it with:\n{fetch_hint()}\nand the plugin finds it there "
            f"on the next boot. A model is never fetched at boot, so that a manifest "
            f"naming this engine cannot make the robot download anything unasked.",
            kind="no_model",
        )
        return None

    def _lines(self, folder: Path) -> list[str] | None:
        """The keyword lines to teach, or None with the fault set when the phrase cannot be spelled."""
        label = label_of(self.phrase)
        given = self.params.get("keywords")
        if given is not None:
            raw = [given] if isinstance(given, str) else list(given) if isinstance(given, (list, tuple)) else []
            if not raw or not all(isinstance(line, str) and line.split() for line in raw):
                self._fail(f"`audio.wake.params.keywords` must be a token line or a list of them; got {given!r}")
                return None
            return [line if "@" in line else f"{line.strip()} {label}" for line in (" ".join(r.split()) for r in raw)]

        words = self.phrase.lower().split()
        lexicon = {w: list(p) for w, p in SHIPPED_LEXICON.items()}
        unlisted = [w for w in words if w not in lexicon]
        table = read_lexicon(folder / MODEL_FILES["lexicon"], unlisted) if unlisted else {}
        prons: list[list[str]] = []
        missing: list[str] = []
        for word in words:
            found = lexicon.get(word) or table.get(word.upper())
            if not found:
                missing.append(word)
                continue
            prons.append(found)
        if missing:
            shown = ", ".join(repr(w) for w in missing)
            self._fail(
                f"no pronunciation for {shown} in {self.phrase!r}. The model's dictionary "
                f"does not know the word and no shipped entry supplies it. Write the "
                f"whole phrase in the model's stressed ARPAbet phones under "
                f"`audio.wake.params.keywords`, such as 'HH EY1 EH1 M AH0', or choose a "
                f"phrase of ordinary English words, which need nothing.",
                kind="unpronounceable_phrase",
            )
            return None
        # Every combination of each word's pronunciations, one line each.
        return [" ".join(combo) + f" {label}" for combo in itertools.product(*prons)]

    def _unsound(self, lines: Sequence[str]) -> bool:
        """True, with the fault set, when a line spells no sound or carries a `:` or `#` mark out of its range."""
        for line in lines:
            words = line.split()
            for word in words:
                if word.startswith((":", "#")):
                    # sherpa-onnx reads the number with std::stof, which
                    # stops on a word that is no number (2.0.3). It takes
                    # nan, inf, a threshold above 1 and a boost of -50, and
                    # then the keyword never fires (verifier-1), so each is
                    # held to the range `_settings` holds its param to.
                    try:
                        value = float(word[1:])
                    except ValueError:
                        value = math.nan
                    if not (0.0 < value <= 1.0 if word[0] == "#" else 0.0 < value < math.inf):
                        self._fail(
                            f"the keyword line {line!r} holds {word!r}. In `audio.wake.params.keywords` a "
                            f"'#' threshold is a number above 0 and at most 1, and a ':' boost a number "
                            f"above 0, such as '#0.2' or ':2.0'."
                        )
                        return True
            if all(w.startswith(_LINE_MARKS) or w in _NO_SOUND for w in words):
                self._fail(
                    f"the keyword line {line!r} for {self.phrase!r} holds no token of the model's "
                    f"tokens.txt that spells a sound, only marks or the model's own "
                    f"{', '.join(sorted(_NO_SOUND))}, so it could never fire. Write the phrase in the "
                    f"model's stressed ARPAbet phones under `audio.wake.params.keywords`, such as "
                    f"'HH EY1 EH1 M AH0', or leave it out to spell the phrase from the model's dictionary.",
                    kind="unpronounceable_phrase",
                )
                return True
        return False

    @staticmethod
    def _build(sherpa_onnx: Any, folder: Path, lines: Sequence[str], threshold: float, boost: float,
               threads: int) -> Any:
        """The spotter, built from a keywords file that is removed as soon as it has been read."""
        scratch = tempfile.mkdtemp(prefix="emet-kws-")
        try:
            keywords = Path(scratch) / "keywords.txt"
            keywords.write_text("\n".join(lines) + "\n", encoding="utf-8")
            return sherpa_onnx.KeywordSpotter(
                tokens=str(folder / MODEL_FILES["tokens"]),
                encoder=str(folder / MODEL_FILES["encoder"]),
                decoder=str(folder / MODEL_FILES["decoder"]),
                joiner=str(folder / MODEL_FILES["joiner"]),
                keywords_file=str(keywords),
                num_threads=threads,
                max_active_paths=MAX_ACTIVE_PATHS,
                keywords_score=boost,
                keywords_threshold=threshold,
                num_trailing_blanks=TRAILING_BLANKS,
                provider="cpu",
            )
        finally:
            shutil.rmtree(scratch, ignore_errors=True)

    def _fail(self, reason: str, *, kind: str = "start_failed") -> None:
        # INFO: the engine prints the reason through `health().detail`.
        self._fault = reason
        self._fault_kind = kind
        log.info("wake: %s", reason)

    async def shutdown(self) -> None:
        self._listening = False
        self._stream = None
        self._spotter = None

    # ------------------------------------------------------------ reporting

    def describe(self) -> WakeDescriptor:
        return WakeDescriptor(
            engine=f"{DISTRIBUTION} {self._version}" if self._version else DISTRIBUTION,
            phrases=frozenset({self.phrase}) if self._listening else frozenset(),
            supports_custom_phrases=True,
            sample_rate=SAMPLE_RATE,
            frame_samples=FRAME_SAMPLES,
            healthy=self._listening,
        )

    def health(self) -> Health:
        if self._fault:
            return Health(ok=False, detail=self._fault, faults=(self._fault_kind,))
        return Health()

    # ------------------------------------------------------------ detection

    def _new_stream(self) -> None:
        self._stream = self._spotter.create_stream()
        self._fed = 0
        self._calls = 0

    async def process(self, frame: bytes) -> WakeEvent | None:
        if not self._listening:
            return None
        samples = array("h")
        samples.frombytes(frame)
        self._stream.accept_waveform(SAMPLE_RATE, [s / 32768.0 for s in samples])
        self._fed += len(samples)
        hit = None
        while self._spotter.is_ready(self._stream):
            self._spotter.decode_stream(self._stream)
            self._calls += 1
            # One read of the result: the wrapper's get_result(), tokens()
            # and timestamps() each fetch it again, and a second fetch
            # after a keyword comes back empty (0.5.5's smoke_selftest.py).
            result = self._spotter.keyword_spotter.get_result(self._stream)
            if result.keyword.strip():
                hit = self._hit(result.keyword.strip(), list(result.tokens), list(result.timestamps))
                break
        if hit is None or self._fired:
            return None
        self._fired = True
        self.last = hit
        return WakeEvent(phrase=self.phrase, confidence=1.0, lag_ms=max(0.0, hit["fed_ms"] - hit["last_end_ms"]))

    def _hit(self, keyword: str, tokens: list[str], stamps: list[float]) -> dict[str, Any]:
        """A detection, its token frames put back on the stream's own clock.

        The spotter's frame indices restart when it resets the stream by
        itself, which happens only at the start of a decode call, so the
        reset's base is a multiple of the frames a call advances (F). The
        keyword fires in the call holding the first frame with more than
        `TRAILING_BLANKS` blanks after its last token, so with k the
        reporting call's index and r the last token's reported frame, the
        base is F * (k - (r + TRAILING_BLANKS + 1) // F).
        """
        rel = [int(round(t * 1000.0 / ENCODER_FRAME_MS)) for t in stamps]
        call = self._calls - 1
        base = FRAMES_PER_DECODE * (call - (rel[-1] + TRAILING_BLANKS + 1) // FRAMES_PER_DECODE) if rel else 0
        first, last = (rel[0] + base, rel[-1] + base) if rel else (0, 0)
        return {
            "keyword": keyword,
            "tokens": tokens,
            "rel_frames": rel,
            "call": call,
            "base_frames": base,
            "first_ms": first * ENCODER_FRAME_MS,
            "last_end_ms": (last + 1) * ENCODER_FRAME_MS if rel else self._fed * 1000.0 / SAMPLE_RATE,
            "fed_ms": self._fed * 1000.0 / SAMPLE_RATE,
        }

    async def reset(self) -> None:
        """Start a fresh stream, discarding the keyword that just fired."""
        self._fired = False
        if self._listening:
            self._new_stream()
