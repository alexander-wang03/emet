#!/usr/bin/env python3
"""Replay the voice bank through emet-listen and compare with the goldens.

    python tools/bank/replay.py BANK [--search DIR ...] [--by-hash] [--only ID ...]
                                [--update [--replace-conditions]] [--golden DIR] [--platform NAME]
                                [--start-mean carried|pi-manifest|default]
                                [--engine NAME] [--engine-param KEY=VALUE ...] [--phase-ms N]
                                [--cassette PATH [--cassette-request JSON]]
                                [--misses FILE] [--report FILE] [--work DIR --keep]

Each recording the bank lists is replayed through `emet_engine.cli.main`
with `--replay --transcribe --stats`, in a process of its own, with a body
manifest and a soul this script writes: the wav source, the null sink,
pocketsphinx at the start mean named, and the mock transcriber with
`record_turns`, so every byte the transcriber was fed is kept. `--keys`
names an empty file and `--state` a scratch directory, so no key and no
carried mean reaches the run.

**What a replay records**, per wake: the take whose slot holds the wake's
frame end; that frame end, found by locating the bytes fed after the
handover in the recording; the figures `--stats` prints under the wake
(`lag N ms, name cut N ms, level stop alone N ms`, and `; the last N ms
handed over as heard` when the tail was cut short); the sha256 of the
handover, the frames fed before the first frame read after the wake, front
padding included; the sha256 of every byte fed in the turn; and the final
with its cassette hit or miss. Per file, the footer's frames, wakes, turns
and `name cut N of M`. Each handover is rebuilt from the recording and the
printed figures and must equal what was fed, so a figure misread here, or
a cut that no longer matches its line, stops the run. Each recording's
line ends with the capture state its manifest records (`capture_level`),
or `capture not recorded`; no golden holds it. Nor does any golden hold
the report's `turns`: per wake, the sample after the last frame its turn
read, counted from the recording's first sample, and the `EndReason` the
console printed for it (`explain.py` reads both, stream A3, 0.5.8).

**Golden files.** With `--update` the records are written to
`tools/bank/golden/<platform>/<id>.json` (`win32-amd64`, `linux-aarch64`,
`linux-x86_64`); without it they are compared with those files exactly,
one line printed for each wake that changed, and the exit code is 1 on any
difference or problem. A golden is compared only under the conditions it
was made under (threshold, start mean, cassette, and those below); other
conditions are refused, never compared. `--update` writes nothing into a
platform folder holding a golden made under other conditions, such as an
`--engine-param threshold` or a `--start-mean` off the folder's: it names
each such golden with the keys that differ, and `--replace-conditions`
writes over them. Timings are never golden: they
depend on the machine and its load. A generated bank's goldens are in
`tools/bank/golden/generated/<platform>/`, named by `--golden
tools/bank/golden/generated`; a generated bank given bank v0's folder, or a
recorded bank given the generated one, is refused before anything is
replayed.

**Engines and phases.** `--engine NAME` replays through the `emet.wake`
plugin of that name and `--engine-param KEY=VALUE`, repeatable, hands it a
param. `--phase-ms N` drops each recording's first N ms, so the 80 ms
frames fall elsewhere against the speech, as 0.5.4's review replayed 18 to
24 phases a recording (releases/v0.5.4/recordings-2026-10-06/hf-method/
method.md). A wake's frame end is still counted from the recording's first
sample, as the slots are. Off its default, each is a condition of the
golden (contract 0.5.8 §2): `engine`; `engine_version`, the version of the
library the plugin requires under the engine's name, or else the plugin's
own distribution and version; `model_sha256`, for a `model` param, which
names a file or a folder and is kept by its hash, never its path;
`engine_params`, the other params as given; and `phase_ms`. At the
defaults (pocketsphinx 5.1.1, no model, phase 0) none is written, so every
golden made before 0.5.8 stands as it was, and a new pocketsphinx is
refused as another condition. Another engine's goldens are in a folder of
its name under `--golden`, a phase's in `phase-Nms` under that, so neither
writes over bank v0's. The start means are pocketsphinx's `cmninit`:
another engine starts from its own, at its `threshold` param or its own
default.

**A sitting still being recorded.** A recording with no golden for the
platform fails the compare, as `NO GOLDEN`. One case is named and held to
nothing: a recording made under a plan (`made_with` reads
`tools/bank/record.py, plan ID`) when no recording of that plan has a
golden on any platform, which is a sitting whose goldens are still to be
written. It is replayed all the same, printed as `UNRELEASED` with its
counts, and listed in the total line and under `unreleased` in the report.
A recording that names no plan, and one whose plan has a golden anywhere,
keeps `NO GOLDEN`. A compare that held no recording to a golden checked
nothing, and exits 1.

**Guards**, from releases/v0.5.3/harness/cut_harness.py: `sounddevice`
cannot be imported in the replay's process, so no microphone or speaker
can open; every socket connection or name lookup that is not loopback is
refused and counted, and a run with one is a failed run; before the run,
the manifest and soul it was given must select the null sink (and that
name must load `emet_hal.audio.NullSink`), the mock transcriber and the
wake engine named, through the same `emet_sdk.models` function the engine
uses; after it, the header must say `source wav`, `stt mock` and the
engine's name. No engine function is patched: a patched function the
session stopped calling once made every 0.5.3 knob run read as hidden
while it exited 0 (`RELEASE_PROCESS.md` §10). The figures come from the
console, and the bytes from the mock's own record.

**Start means.** A replay starts from the manifest's mean by design
(ROADMAP, decided 2026-09-28). `carried` (the default) is the mean the
reference body's state file carried on 2026-09-30, c0 37.8, which the
2026-10-06 wake study and the Deepgram replays 2 to 10 started from
(`releases/v0.5.3/harness/means/carried.yaml`); `pi-manifest` is the 0.4-era
value in `~/pi-speakerphone.yaml`, c0 33.9; `default` names none, so
pocketsphinx starts from its own (it reads back as 40,3,-1).

**Cassettes and misses.** `--cassette` hands the mock a cassette file or a
directory of them (FORMAT.md), and the request the run stands for: the
one `--cassette-request` names, or else the one the shipped Deepgram
plugin makes. Only turns recorded under that request answer, so a turn
recorded with another query (`smart_format=true` in 0.5.3's replays) never
passes for today's. Nor does a turn recorded before 0.5.6 put `mip_opt_out`
in every Deepgram request, so a recording's line counts the misses whose
bytes such a turn holds, with the days those turns were recorded; the
run's `stderr.txt`, kept with `--keep`, gives each miss's own day. A turn
that misses is listed, never failed; `--misses FILE` writes the list as
JSON with each missed turn's bytes beside it, for `paid_replay.py`, which
records them again. The bytes are the speaker's voice, so the file belongs
in the bank, never in the repository.

The standard library and the four packages only. Nothing is written into
the bank. The work directory holds the turns' bytes, and a phase's
shortened copy of each recording, and is deleted at the end unless
`--keep`.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import math
import os
import platform as _platform
import re
import shutil
import subprocess
import sys
import tempfile
import wave
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
GOLDEN = HERE / "golden"
sys.path.insert(0, str(HERE))

import manifest as bank_files  # noqa: E402  the standard library only, so safe before the guards

#: The flags every replay runs with, as the golden records them.
FLAGS = ["--replay", "--transcribe", "--stats"]

#: Start means, by name. See the module docstring for where each comes from.
MEANS: dict[str, str | None] = {
    "carried": "37.7991,-4.37088,0.731673,6.52026,-8.2342,-2.66036,-4.19786,"
               "-1.12147,3.13388,-2.69826,0.0248197,-2.71238,-0.93077",
    "pi-manifest": "33.908,-4.91861,-0.0106799,6.36848,0.139045,3.90264,2.22221,"
                   "2.65637,4.60943,2.24969,1.8505,1.37519,1.47413",
    "default": None,
}

#: pocketsphinx_wake.DEFAULT_THRESHOLD, written out as the harness's means did.
THRESHOLD = "1e-15"

#: The wake engine a replay runs unless `--engine` names another.
DEFAULT_ENGINE: str = bank_files.GOLDEN_DEFAULTS["engine"]

LOOPBACK = {"127.0.0.1", "::1", "localhost"}


# ======================================================== the replay's process


def _host(address: Any) -> str:
    if isinstance(address, tuple) and address:
        return str(address[0])
    if isinstance(address, (bytes, bytearray)):
        return bytes(address).decode("ascii", "replace")
    return str(address)


def install_guards(refused: list[str]) -> None:
    """Before anything from emet is imported: no PortAudio, no network.

    Python's socket calls are refused for any host but loopback, and an
    audit hook refuses the same underneath them, so a library that calls
    the C socket module directly is stopped too. On Windows the event
    loop's proactor connects through ConnectEx, which no socket audit event
    sees (cut_deepgram.py, checked on the laptop, 2026-10-01), so it is
    guarded too. Loopback stays open for the event loop's self-pipe."""
    import socket

    sys.modules["sounddevice"] = None  # type: ignore[assignment]  # no microphone, no speaker, ever
    for name in [n for n in os.environ if n.startswith("EMET_")]:
        os.environ.pop(name)  # no key or keys-file override reaches the run; values never read

    connect, connect_ex, getaddrinfo = socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo

    def refuse(what: str, host: str) -> OSError:
        refused.append(f"{what} {host}")
        return PermissionError(f"replay.py: {what} {host} refused, a replay uses no network")

    def guarded_connect(self, address):
        if _host(address) not in LOOPBACK:
            raise refuse("connect", _host(address))
        return connect(self, address)

    def guarded_connect_ex(self, address):
        if _host(address) not in LOOPBACK:
            raise refuse("connect_ex", _host(address))
        return connect_ex(self, address)

    def guarded_getaddrinfo(host, *args, **kwargs):
        if host is not None and _host(host) not in LOOPBACK:
            raise refuse("getaddrinfo", _host(host))
        return getaddrinfo(host, *args, **kwargs)

    socket.socket.connect = guarded_connect  # type: ignore[method-assign]
    socket.socket.connect_ex = guarded_connect_ex  # type: ignore[method-assign]
    socket.getaddrinfo = guarded_getaddrinfo  # type: ignore[assignment]
    if sys.platform == "win32":
        import asyncio.windows_events as windows_events

        iocp_connect = windows_events.IocpProactor.connect

        def guarded_iocp_connect(self, conn, address):
            if _host(address) not in LOOPBACK:
                raise refuse("ConnectEx", _host(address))
            return iocp_connect(self, conn, address)

        windows_events.IocpProactor.connect = guarded_iocp_connect  # type: ignore[method-assign]

    def audit(event: str, args: tuple) -> None:
        if event in ("socket.connect", "socket.sendto", "socket.sendmsg"):
            address = args[1] if len(args) > 1 else None
            if address is not None and not isinstance(address, (int,)) and _host(address) not in LOOPBACK:
                raise refuse(f"audit {event}", _host(address))
        elif event in ("socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr"):
            if args and args[0] is not None and _host(args[0]) not in LOOPBACK:
                raise refuse(f"audit {event}", _host(args[0]))

    sys.addaudithook(audit)


def preflight(manifest_path: Path, soul_path: Path, engine: str = DEFAULT_ENGINE) -> list[str]:
    """The sink, the transcriber and the wake engine the run will use,
    judged before it starts by the functions the engine itself calls.
    Empty when the first two are the harmless ones and the third is the
    engine the run's conditions name."""
    from emet_sdk.discovery import PluginRegistry
    from emet_sdk.models import stt_selection
    from emet_sdk.validate import load_yaml

    body, soul = load_yaml(manifest_path), load_yaml(soul_path)
    found = []
    sink = str(((body.get("audio") or {}).get("output") or {}).get("sink") or "")
    if sink != "null":
        found.append(f"the sink is {sink!r}, not null")
    else:
        cls = PluginRegistry.discover().load_audio_out("null")
        if f"{cls.__module__}.{cls.__qualname__}" != "emet_hal.audio.NullSink":
            found.append(f"the sink named null loads {cls.__module__}.{cls.__qualname__}, not emet_hal.audio.NullSink")
    stt = stt_selection(body, soul) or {}
    if stt.get("provider") != "mock":
        found.append(f"the transcriber is {stt.get('provider')!r}, not mock")
    if not (stt.get("params") or {}).get("record_turns"):
        found.append("the mock transcriber records no turns")
    named = str(((body.get("audio") or {}).get("wake") or {}).get("engine") or DEFAULT_ENGINE)
    if named != engine:
        found.append(f"the wake engine is {named!r}, not {engine}")
    return found


def run_child(config_path: Path) -> int:
    """The replay itself in its own process, with the guards, the preflight and then cli.main."""
    refused: list[str] = []
    install_guards(refused)
    cfg = json.loads(config_path.read_text(encoding="utf-8"))
    out: dict[str, Any] = {"exit": None, "refused": refused, "preflight": []}
    found = preflight(Path(cfg["manifest"]), Path(cfg["soul"]), cfg.get("engine", DEFAULT_ENGINE))
    out["preflight"] = found
    if not found:
        import emet_engine.cli as cli

        argv = [cfg["manifest"], cfg["soul"], "--replay", cfg["wav"], "--transcribe", "--stats",
                "--keys", cfg["keys"], "--state", cfg["state"]]
        with open(cfg["console"], "w", encoding="utf-8", newline="\n") as console, contextlib.redirect_stdout(console):
            out["exit"] = cli.main(argv)
    Path(cfg["result"]).write_text(json.dumps(out, indent=1), encoding="utf-8")
    return 0


# ========================================================= files for the run


def yaml_value(text: str) -> str:
    """An engine param as the body's YAML hands it to the plugin.

    A JSON number, true, false, null, list or object is given as that
    value, and anything else as text. A float is written with a point and
    a signed exponent, the form YAML 1.1 reads as a float; it reads `1e-15`
    as text. A number that is not finite stays text."""
    try:
        value = json.loads(text)
    except ValueError:
        return json.dumps(text)
    if isinstance(value, float):
        if not math.isfinite(value):
            return json.dumps(text)
        shown = repr(value)
        mantissa, e, exponent = shown.partition("e")
        return f"{mantissa}.0e{exponent}" if e and "." not in mantissa else shown
    return json.dumps(value)


def body_yaml(mean: str | None, threshold: str | None, turns_dir: Path, cassette: str | None,
              request: dict | None, *, engine: str = DEFAULT_ENGINE, params: dict[str, str] | None = None) -> str:
    """The reference body as the harness replayed it (means/carried.yaml),
    with the mock transcriber taking the stage over and the wake engine
    named. JSON strings are YAML double-quoted strings, so paths with
    backslashes survive."""
    q = json.dumps
    wake = []
    if threshold is not None:
        wake.append(f"      threshold: {yaml_value(threshold)}")
    if mean is not None:
        wake.append(f"      cmninit: {q(mean)}")
    # Quoted, so a param called on or no stays a name and never becomes true or false.
    wake += [f"      {q(key)}: {yaml_value(value)}" for key, value in (params or {}).items()]
    stt = [f"      record_turns: {q(str(turns_dir))}"]
    if cassette is not None:
        stt.append(f"      cassette: {q(cassette)}")
    if request is not None:
        stt.append(f"      cassette_request: {q(request)}")
    return "\n".join([
        "# Written by tools/bank/replay.py for one replay. The reference body with the",
        "# null sink and the mock transcriber; nothing here can open a device.",
        'manifest_version: "0.1"',
        "body:",
        "  id: pi_speakerphone",
        '  name: "a Raspberry Pi with a USB microphone and speaker"',
        "  scale: desk",
        "  power: plugged_in",
        '  description: "A bare single-board computer on a desk with a microphone and a speaker plugged into it."',
        "compute: {platform: raspberrypi5, ram_gb: 8, accelerator: none}",
        "audio:",
        '  input: {device: "USB", sample_rate: 16000, channels: 1, aec: none, doa: false}',
        '  output: {sink: "null", device: "USB", gain_db: -6.0, sample_rate: 48000}',
        "  wake:",
        f"    engine: {engine}",
        *(["    params:", *wake] if wake else ["    params: {}"]),
        "capabilities: []",
        "safety: {estop_gpio: null, max_continuous_motion_s: 30, thermal_throttle_c: 75}",
        "models:",
        "  stt:",
        "    provider: mock",
        "    params:",
        *stt,
        "",
    ])


#: The reference soul as the harness replayed it (emet-soul-mockstt.yaml),
#: with every stage the mock: a replay calls no vendor.
SOUL_YAML = """\
# Written by tools/bank/replay.py: the reference soul, every model the mock.
bundle_version: "0.1"
identity: {name: "Emet", wake_word: "hey emet", line: emet, pronouns: "it/its", author: "The Emet Authors", created: "2026-08-08", license: null}
voice: {rate: 1.0, pitch_shift_semitones: 0}
persona:
  summary: "Earnest and plain-spoken."
  system_prompt: "You are Emet."
  traits: {warmth: 0.7, humor: 0.4, verbosity: 0.4, curiosity: 0.9, formality: 0.3}
  drift: {enabled: false, rate: 0.0, locked_traits: []}
  lines: {declined: "I'd rather not answer that one.", failed: "I lost the thread there.", nothing_heard: null}
interaction:
  patience_ms: 900
  extend_on_incomplete: true
  barge_in: true
  backchannel: true
  greeting: {on_recognized: true, on_unknown: true}
idle: {enabled: true, interval_s: [20, 90], weights: {settle: 0.4, look_around: 0.4, fidget: 0.2}, proactivity: 0.0}
memory: {personalization: true, cross_person_disclosure: true, consolidation: nightly, retention_days: 0}
models:
  chat: {provider: mock}
  stt: {provider: mock}
  tts: {provider: mock}
"""


# ============================================== engines, params and phases


def _normal(name: str) -> str:
    """A distribution's name as PEP 503 compares names."""
    return re.sub(r"[-_.]+", "-", name).lower()


#: A requirement's distribution name, at the front of `Requires-Dist`.
_REQUIREMENT = re.compile(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)")


def installed_engines() -> list[str]:
    """The names every installed `emet.wake` plugin answers to."""
    from emet_sdk.discovery import PluginRegistry

    return list(PluginRegistry.discover().wake_names)


def engine_version(name: str) -> str | None:
    """The wake engine's version as a golden records it.

    The installed version of the library the plugin's distribution requires
    under the engine's own name, which is how pocketsphinx (5.1.1, through
    emet-hal's `wake` extra) and sherpa-onnx are known. Otherwise the
    plugin's own distribution and version, such as a scratch composite's
    `emet-composite 0.1`. None for a name no plugin answers to."""
    from importlib import metadata

    from emet_sdk.discovery import GROUP_WAKE, PluginRegistry

    origin = PluginRegistry.discover().origin(GROUP_WAKE, name)
    if origin is None:
        return None
    if origin.distribution:
        try:
            requires = metadata.requires(origin.distribution) or []
        except metadata.PackageNotFoundError:
            requires = []
        for requirement in requires:
            found = _REQUIREMENT.match(requirement)
            if found and _normal(found.group(1)) == _normal(name):
                try:
                    return metadata.version(found.group(1))
                except metadata.PackageNotFoundError:
                    break
    return origin.label


def model_sha256(path: Path) -> str:
    """A wake model's identity in a golden, which its path cannot be.

    A file is known by its sha256. A folder is known by the sha256 of the
    listing `sha256sum` prints for every file under it: the hash, two
    spaces and the path from the folder in forward slashes, one line each,
    sorted by path, in UTF-8."""
    path = Path(path)
    if path.is_file():
        return bank_files.sha256_file(path)
    files = sorted((p for p in path.rglob("*") if p.is_file()), key=lambda p: p.relative_to(path).as_posix())
    if not files:
        raise ValueError(f"the model folder {str(path)!r} holds no file")
    listing = "".join(f"{bank_files.sha256_file(p)}  {p.relative_to(path).as_posix()}\n" for p in files)
    return hashlib.sha256(listing.encode("utf-8")).hexdigest()


_PARAM = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", re.S)


def parse_engine_params(items: list[str], engine: str) -> dict[str, str]:
    """Each `--engine-param KEY=VALUE`, as given; ValueError names one that cannot be kept."""
    params: dict[str, str] = {}
    for item in items:
        found = _PARAM.match(item)
        if not found:
            raise ValueError(f"--engine-param {item!r} is not KEY=VALUE, KEY a name of letters, digits and '_'")
        key, value = found.groups()
        if key in params:
            raise ValueError(f"--engine-param {key} is given twice")
        if engine == DEFAULT_ENGINE and key == "cmninit":
            raise ValueError("pocketsphinx's cmninit is the start mean: give --start-mean")
        params[key] = value
    return params


def _ms(value: float) -> str:
    """Milliseconds as a folder, a line and a message write them, such as 40 or 3.3125."""
    return str(int(value)) if float(value).is_integer() else repr(float(value))


def phase_arg(text: str) -> int | float:
    """The milliseconds `--phase-ms` names, 0 or more, kept whole when whole."""
    try:
        value = float(text)
    except ValueError:
        value = -1.0
    if not math.isfinite(value) or value < 0:
        raise argparse.ArgumentTypeError(f"{text!r} is not a number of milliseconds, 0 or more")
    return int(value) if value.is_integer() else value


def phase_samples(phase_ms: float, rate: int) -> int:
    """The samples a phase drops at this rate; a phase that is no whole number of them is refused."""
    samples = phase_ms * rate / 1000.0
    if abs(samples - round(samples)) > 1e-6:
        raise RunProblem(f"a phase of {_ms(phase_ms)} ms is not a whole number of samples at {rate} Hz")
    return int(round(samples))


def run_conditions(*, engine: str, version: str | None, start_mean: str, threshold: str | None,
                   params: dict[str, str], model_hash: str | None, phase_ms: float) -> dict[str, Any]:
    """The conditions a run's goldens are made and held under: bank v0's
    four, then each key 0.5.8 added whose value is off its default, always
    in this order, so one run writes one file."""
    defaults = bank_files.GOLDEN_DEFAULTS
    out: dict[str, Any] = {"threshold": threshold, "start_mean": start_mean, "cmninit": MEANS[start_mean],
                           "flags": FLAGS}
    if engine != defaults["engine"]:
        out["engine"] = engine
    if engine != defaults["engine"] or version != defaults["engine_version"]:
        out["engine_version"] = version
    if model_hash is not None:
        out["model_sha256"] = model_hash
    if params:
        out["engine_params"] = dict(sorted(params.items()))
    if phase_ms:
        out["phase_ms"] = phase_ms
    return out


def golden_dir(base: Path, conditions: dict[str, Any]) -> Path:
    """The folder under `base` that holds a run's platform folders.

    `base` itself for pocketsphinx at phase 0; inside it, a folder named
    for another engine, and inside that, or `base`, one for a phase
    (`phase-40ms`). A run under either condition never writes over bank
    v0's goldens. A new engine version is no folder: it is refused against
    the golden it differs from."""
    where = Path(base)
    if "engine" in conditions:
        where = where / conditions["engine"]
    if conditions.get("phase_ms"):
        where = where / f"phase-{_ms(conditions['phase_ms'])}ms"
    return where


def capture_note(doc: dict[str, Any]) -> str:
    """The end of a recording's line, the capture state its manifest records, which no golden holds (AF1)."""
    level = doc.get("capture_level")
    return "; capture not recorded" if level is None else f"; capture {level}"


# ============================================================ reading a run

HEARD = re.compile(r"^  heard '.*'  \(confidence [0-9.]+\)$")
LINE = re.compile(r"^    lag (\d+) ms, name cut (\d+) ms, level stop alone (\d+) ms"
                  r"(?:; the last (\d+) ms handed over as heard)?$")
AUDIO = re.compile(r"^  audio    (\d+) Hz, (\d+) ms frames$")
FRAMES = re.compile(r"^  frames +(\d+) ")
WAKES = re.compile(r"^  wakes +(\d+) +turns (\d+)")
NAME_CUT = re.compile(r"^  name cut +(\d+ of \d+) handover")
#: How `cli._print_heard` says a turn ended, as the EndReason it printed. Its
#: wording is emet-engine's (stream A9's in 0.5.8), matched as of 2026-12-01.
THEN = re.compile(r"^    then [0-9.]+s of speech, ended on ([a-z_]+)$")
ENDED = {"    then nothing. probably a false wake.": "no_speech",
         "    the recording ended before anything followed.": "source_ended"}
#: The provider a `source` or `stt` boot line names: its first word, up to a
#: space, a comma or a bracket, as `body_log_check.py`'s TRANSCRIBER and
#: `tools/body/run.py`'s PROVIDER read it. From 0.5.7 the `stt` line goes on
#: after the mode (`  stt      mock (streaming), on this body, from
#: emet-providers 0.5.7`), and a comma straight after the name, as in
#: `deepgram, model nova-3`, would otherwise be read as part of it. The
#: `engine` line is read the same way: from 0.5.8 it prints the plugin's
#: `describe().engine`, as in `sherpa-onnx 2.0.3`.
PROVIDER = re.compile(r"\s*([^\s,(]+)")


def provider_of(line: str) -> str | None:
    """The provider a boot line names after its label, or None for a line with none."""
    m = PROVIDER.match(line, 11)
    return m.group(1) if m else None


class RunProblem(RuntimeError):
    """A replay whose record cannot be trusted. It is never compared."""


def read_console(text: str) -> dict[str, Any]:
    """The header's engine and audio format, the figures under each wake, the footer.

    The line under a wake must be the line straight after it: a line found
    anywhere else is a problem, as `body_log_check.py` holds a body's log."""
    lines = text.splitlines()
    wakes: list[dict[str, Any]] = []
    header: dict[str, Any] = {"engine": None, "source": None, "stt": None, "identity": lines[0] if lines else None}
    footer: dict[str, Any] = {"frames": None, "wakes": None, "turns": None, "name_cut": None}
    after_heard = False
    for line in lines:
        if (m := AUDIO.match(line)):
            header["rate"], header["frame_ms"] = int(m.group(1)), int(m.group(2))
        elif line.startswith("  engine   "):
            header["engine"] = header["engine"] or provider_of(line)
        elif line.startswith("  source   "):
            header["source"] = provider_of(line)
        elif line.startswith("  stt      "):
            header["stt"] = provider_of(line)
        elif HEARD.match(line):
            wakes.append({"line": None, "reason": None})
            after_heard = True
            continue
        elif wakes and wakes[-1]["reason"] is None and ((m := THEN.match(line)) or line in ENDED):
            wakes[-1]["reason"] = m.group(1) if m else ENDED[line]
        elif (m := LINE.match(line)):
            if not after_heard:
                raise RunProblem(f"a line under no wake: {line.strip()!r}")
            lag, name, level, short = m.groups()
            wakes[-1]["line"] = {
                "lag_ms": float(lag), "name_ms": float(name), "level_ms": float(level),
                "heard_ms": float(short if short is not None else lag), "cut_short": short is not None,
            }
        elif (m := FRAMES.match(line)):
            footer["frames"] = int(m.group(1))
        elif (m := WAKES.match(line)):
            footer["wakes"], footer["turns"] = int(m.group(1)), int(m.group(2))
        elif (m := NAME_CUT.match(line)):
            footer["name_cut"] = m.group(1)
        after_heard = False
    return {"header": header, "wakes": wakes, "footer": footer}


def read_turns(turns_dir: Path) -> list[dict[str, Any]]:
    """The mock's turns.jsonl, each line checked against its raw file."""
    index = turns_dir / "turns.jsonl"
    if not index.is_file():
        return []
    turns = []
    for n, line in enumerate(index.read_text(encoding="utf-8").splitlines(), 1):
        turn = json.loads(line)
        if turn.get("turn") != n:
            raise RunProblem(f"turns.jsonl line {n} is turn {turn.get('turn')}")
        raw = (turns_dir / f"turn-{n:04d}.raw").read_bytes()
        if len(raw) != turn["bytes"] or sum(turn["feed_sizes"]) != len(raw):
            raise RunProblem(f"turn {n}: {len(raw)} bytes on disk, {turn['bytes']} in turns.jsonl")
        if hashlib.sha256(raw).hexdigest() != turn["fed_sha256"]:
            raise RunProblem(f"turn {n}: its bytes on disk do not hash to turns.jsonl's fed_sha256")
        turn["raw"] = raw
        turns.append(turn)
    return turns


def frame_index(pcm: bytes, frame_bytes: int) -> dict[bytes, list[int]]:
    """Where each whole frame of the recording starts, in frames, keyed by its digest."""
    index: dict[bytes, list[int]] = {}
    for j in range(len(pcm) // frame_bytes):
        index.setdefault(hashlib.sha256(pcm[j * frame_bytes:(j + 1) * frame_bytes]).digest(), []).append(j)
    return index


def locate_wake(turn: dict, k: int, pcm: bytes, frame_bytes: int, index: dict[bytes, list[int]],
                after_frame: int) -> int:
    """The frame the wake engine fired on ends where the bytes fed after the
    handover begin in the recording: its end, in frames from the start.

    The engine feeds the frames it reads after the wake straight on, so
    those bytes are the recording's from the wake's frame end, frame after
    frame; they are checked all the way. They are looked for from
    `after_frame` on, the end of the audio the turn before consumed. A
    recording that repeats itself byte for byte could put them in two
    places, and a wake placed at the wrong one would carry another take's
    name, so two places are refused. A turn with nothing after the handover
    is a recording that ended on its wake's frame."""
    raw, sizes = turn["raw"], turn["feed_sizes"]
    start = sum(sizes[:k])
    rest = raw[start:]
    whole = len(pcm) // frame_bytes
    if not rest:
        return whole
    if any(s != frame_bytes for s in sizes[k:]):
        raise RunProblem(f"turn {turn['turn']}: a frame after the handover is not {frame_bytes} bytes")
    first = hashlib.sha256(rest[:frame_bytes]).digest()
    found = [j for j in index.get(first, [])
             if j >= after_frame and pcm[j * frame_bytes:j * frame_bytes + len(rest)] == rest]
    if not found:
        raise RunProblem(f"turn {turn['turn']}: the bytes fed after the handover are nowhere in the recording")
    if len(found) > 1:
        raise RunProblem(f"turn {turn['turn']}: the bytes fed after the handover are in the recording at "
                         f"frames {found[:4]}; which one the wake was cannot be told")
    return found[0]


def expected_handover(pcm: bytes, wake_end: int, figures: dict, rate: int, frame_bytes: int) -> bytes:
    """The handover rebuilt from the recording and the printed figures: the
    last `heard_ms` before the wake's frame end, its first `name_ms` written
    as silence, padded at the front to whole frames."""
    heard = 2 * int(round(figures["heard_ms"] * rate / 1000.0))
    name = 2 * int(round(figures["name_ms"] * rate / 1000.0))
    end = 2 * wake_end
    tail = bytes(name) + pcm[end - heard + name:end]
    return bytes((-len(tail)) % frame_bytes) + tail


def read_run(doc: dict, pcm: bytes, console: str, turns: list[dict], *, engine: str = DEFAULT_ENGINE,
             offset: int = 0) -> dict[str, Any]:
    """One replay as the golden records it, every figure cross-checked.

    `pcm` is the audio the run was given, which a phase shortened by
    `offset` samples; each wake's frame end, and so its take, is counted
    from the recording's own first sample, as the manifest's slots are."""
    seen = read_console(console)
    header, footer = seen["header"], seen["footer"]
    if header["source"] != "wav":
        raise RunProblem(f"the header's source is {header['source']!r}, not wav")
    if header["stt"] != "mock":
        raise RunProblem(f"the header's transcriber is {header['stt']!r}, not mock")
    if header["engine"] != engine:
        raise RunProblem(f"the header's wake engine is {header['engine']!r}, not {engine}")
    rate = header.get("rate")
    if rate != doc["sample_rate"] or not header.get("frame_ms"):
        raise RunProblem(f"the header's audio is {rate} Hz; the recording is {doc['sample_rate']} Hz")
    frame_samples = rate * header["frame_ms"] // 1000
    frame_bytes = 2 * frame_samples
    if None in (footer["frames"], footer["wakes"], footer["turns"]):
        raise RunProblem("the run printed no --stats footer")
    if not len(seen["wakes"]) == footer["wakes"] == footer["turns"] == len(turns):
        raise RunProblem(f"{len(seen['wakes'])} wakes printed, the footer says {footer['wakes']} wakes and "
                         f"{footer['turns']} turns, and the mock recorded {len(turns)} turns")
    index = frame_index(pcm, frame_bytes)
    wakes, after, ends = [], 0, []
    for n, (printed, turn) in enumerate(zip(seen["wakes"], turns), 1):
        fig = printed["line"]
        k = 0 if fig is None else math.ceil(int(round(fig["heard_ms"] * rate / 1000.0)) / frame_samples)
        end_frame = locate_wake(turn, k, pcm, frame_bytes, index, after)
        handover = turn["raw"][:sum(turn["feed_sizes"][:k])]
        # The next wake comes after every frame this turn read on from its wake.
        after = end_frame + (len(turn["raw"]) - len(handover)) // frame_bytes
        end = end_frame * frame_samples
        if fig is not None and handover != expected_handover(pcm, end, fig, rate, frame_bytes):
            raise RunProblem(f"wake {n}: the handover fed is not the recording's, cut as its line says")
        take = bank_files.take_at(doc, end + offset)
        turn["handover_feeds"] = k
        # The turn ends after the last frame it read: the report's, never the golden's.
        ends.append({"n": n, "end_sample": after * frame_samples + offset, "reason": printed["reason"]})
        wakes.append({
            "n": n, "take": take["id"] if take else None, "wake_end_sample": end + offset,
            "lag_ms": None if fig is None else fig["lag_ms"],
            "name_ms": None if fig is None else fig["name_ms"],
            "level_ms": None if fig is None else fig["level_ms"],
            "heard_ms": None if fig is None else fig["heard_ms"],
            "cut_short": False if fig is None else fig["cut_short"],
            "handover_sha256": None if fig is None else hashlib.sha256(handover).hexdigest(),
            "fed_sha256": turn["fed_sha256"], "final": turn["final"], "cassette": turn["cassette"],
        })
    lines = sum(1 for w in seen["wakes"] if w["line"] is not None)
    if footer["name_cut"] is not None and int(footer["name_cut"].split(" of ")[1]) != lines:
        raise RunProblem(f"the footer counts {footer['name_cut']} handovers and {lines} wakes printed a line")
    all_fed = b"".join(t["raw"] for t in turns)
    return {
        "footer": {k: footer[k] for k in ("frames", "wakes", "turns", "name_cut")},
        "wakes": wakes,
        "turns": ends,
        "identity": header["identity"],
        "all_fed_sha256": hashlib.sha256(all_fed).hexdigest(),
        "all_fed_bytes": len(all_fed),
        "misses": [t for t in turns if t["cassette"] == "miss"],
    }


# ============================================================== comparing


def short(v: Any) -> str:
    if isinstance(v, str) and re.fullmatch(r"[0-9a-f]{64}", v):
        return v[:8]
    if isinstance(v, float) and v.is_integer():
        return f"{v:.0f}"
    return json.dumps(v) if isinstance(v, str) else str(v)


def compare(old: dict, new: dict) -> list[str]:
    """One line for each wake that changed, one for the footer, and one for
    the conditions, each naming every field that changed."""
    rid = new["recording"]
    lines = []
    if old["sha256"] != new["sha256"]:
        return [f"{rid}: the golden was made from another recording ({old['sha256'][:8]}, this is {new['sha256'][:8]})"]
    if old["conditions"] != new["conditions"]:
        keys = list(dict.fromkeys([*old["conditions"], *new["conditions"]]))
        lines.append(f"{rid} conditions: " + ", ".join(
            f"{k} {short(old['conditions'].get(k))} -> {short(new['conditions'].get(k))}"
            for k in keys if old["conditions"].get(k) != new["conditions"].get(k)))
    if old["footer"] != new["footer"]:
        changed = [f"{k} {short(old['footer'][k])} -> {short(new['footer'][k])}"
                   for k in new["footer"] if old["footer"].get(k) != new["footer"][k]]
        lines.append(f"{rid} footer: " + ", ".join(changed))
    for i in range(max(len(old["wakes"]), len(new["wakes"]))):
        a = old["wakes"][i] if i < len(old["wakes"]) else None
        b = new["wakes"][i] if i < len(new["wakes"]) else None
        if a == b:
            continue
        if a is None:
            lines.append(f"{rid} wake {b['n']}: new, take {b['take']}, at sample {b['wake_end_sample']}")
        elif b is None:
            lines.append(f"{rid} wake {a['n']}: gone, was take {a['take']} at sample {a['wake_end_sample']}")
        else:
            changed = [f"{k} {short(a.get(k))} -> {short(b[k])}" for k in b if a.get(k) != b[k]]
            lines.append(f"{rid} wake {b['n']} ({b['take']}): " + ", ".join(changed))
    return lines


def conditions_clash(plat_dir: Path, conditions: dict) -> list[str]:
    """One line for each sound golden in `plat_dir` made under other conditions, naming the keys that differ."""
    out = []
    for path in sorted(plat_dir.glob("*.json")) if plat_dir.is_dir() else []:
        try:
            old = bank_files.read(path, "golden")["conditions"]
        except bank_files.BankError:
            continue  # the run names an unsound golden and leaves it as it is
        if old != conditions:
            out.append(f"{path.stem}: " + ", ".join(f"{k} {short(old.get(k))} -> {short(conditions.get(k))}"
                                                    for k in dict.fromkeys([*old, *conditions])
                                                    if old.get(k) != conditions.get(k)))
    return out


def platform_name() -> str:
    """The golden's folder for this machine, such as win32-amd64, linux-aarch64 or linux-x86_64."""
    return f"{sys.platform}-{_platform.machine().lower()}"


def released_plans(plans: dict[str, str | None], golden: Path) -> set[str]:
    """The plans with a golden for any of their recordings, on any platform.

    `plans` maps every recording the bank lists to its plan, or to None. A
    plan in this set has been released with goldens, so each of its
    recordings is held to one. Any platform counts: goldens written on the
    laptop alone must fail the body until the body's are written too."""
    with_golden = {path.stem for path in golden.glob("*/*.json")} if golden.is_dir() else set()
    return {plan for rid, plan in plans.items() if plan is not None and rid in with_golden}


# ================================================================== the run


def replay_one(doc: dict, wav: Path, work: Path, conditions: dict, cassette: str | None,
               request: dict | None, *, model: str | None = None) -> dict[str, Any]:
    """Replay one recording in a child process and read what it did.

    The wake engine, its params and the phase come from `conditions`; the
    model, which the conditions hold by its hash alone, from `model`, a
    path. A phase replays a copy of the recording less its first samples,
    written into `work`."""
    engine = conditions.get("engine", DEFAULT_ENGINE)
    phase = phase_samples(conditions.get("phase_ms", 0), doc["sample_rate"])
    if work.exists():
        shutil.rmtree(work)
    (work / "state").mkdir(parents=True)
    source = wav
    if phase:
        source = work / f"phase-{_ms(conditions['phase_ms'])}ms.wav"
        with wave.open(str(wav), "rb") as w, wave.open(str(source), "wb") as out:
            out.setnchannels(w.getnchannels())
            out.setsampwidth(w.getsampwidth())
            out.setframerate(w.getframerate())
            w.readframes(phase)
            out.writeframes(w.readframes(w.getnframes()))
    turns_dir = work / "turns"
    keys = work / "empty-keys.env"
    keys.write_text("", encoding="utf-8")
    engine_params = dict(conditions.get("engine_params") or {})
    if model is not None:
        engine_params["model"] = model
    (work / "body.yaml").write_text(body_yaml(conditions["cmninit"], conditions["threshold"], turns_dir,
                                              cassette, request, engine=engine, params=engine_params),
                                    encoding="utf-8")
    (work / "soul.yaml").write_text(SOUL_YAML, encoding="utf-8")
    cfg = {
        "manifest": str(work / "body.yaml"), "soul": str(work / "soul.yaml"), "wav": str(source),
        "keys": str(keys), "state": str(work / "state"), "console": str(work / "console.txt"),
        "result": str(work / "result.json"), "engine": engine,
    }
    (work / "config.json").write_text(json.dumps(cfg, indent=1), encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith("EMET_")}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    done = subprocess.run([sys.executable, "-B", str(Path(__file__).resolve()), "--child", str(work / "config.json")],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
    (work / "stderr.txt").write_text(done.stderr or "", encoding="utf-8")
    if done.returncode != 0 or not (work / "result.json").is_file():
        raise RunProblem(f"the replay's process exited {done.returncode}: {(done.stderr or '').strip()[-400:]}")
    result = json.loads((work / "result.json").read_text(encoding="utf-8"))
    if result["preflight"]:
        raise RunProblem("refused before the run: " + "; ".join(result["preflight"]))
    if result["refused"]:
        raise RunProblem(f"{len(result['refused'])} network attempt(s) refused: {result['refused'][:3]}")
    if result["exit"] != 0:
        raise RunProblem(f"emet-listen exited {result['exit']}: {(done.stderr or '').strip()[-400:]}")
    with wave.open(str(source), "rb") as w:
        pcm = w.readframes(w.getnframes())
    record = read_run(doc, pcm, (work / "console.txt").read_text(encoding="utf-8"), read_turns(turns_dir),
                      engine=engine, offset=phase)
    record["network_refused"] = 0
    return record


def golden_doc(doc: dict, record: dict, conditions: dict, plat: str) -> dict:
    return {
        "format": bank_files.FORMATS["golden"],
        "recording": doc["id"], "sha256": doc["sha256"], "platform": plat,
        "conditions": conditions, "footer": record["footer"], "wakes": record["wakes"],
    }


def shipped_request(rate: int) -> dict[str, Any]:
    """The request the shipped Deepgram plugin makes at this rate, as a
    cassette records it: every parameter of its query, defaults included.
    A cassette turn recorded under another query, such as the replays of
    0.5.3 with `smart_format=true` that wrote "22" for "two plus two", is
    then never a candidate. Asked of a plugin that is never started."""
    from emet_providers import cassette
    from emet_providers.deepgram import DeepgramTranscriber
    from emet_sdk.types import AudioFormat

    plugin = DeepgramTranscriber({"provider": "deepgram"}, AudioFormat(sample_rate=rate))
    return cassette.request_for("deepgram", plugin.query())


def predating(path: str, request: dict[str, Any]) -> dict[tuple[str, int], set[str]]:
    """The cassette's turns that predate the opt-out key while `request`
    carries it, as the days they were recorded, by the bytes each holds.
    They are `cassette.Player`'s `stale` turns, so the rule is the mock's
    own, and the Player logs their number once, here as in the run."""
    from emet_providers import cassette

    days: dict[tuple[str, int], set[str]] = {}
    for turn in cassette.Player(cassette.load(path), request).stale:
        days.setdefault((turn["fed_sha256"], turn["fed_bytes"]), set()).add(turn["recorded"])
    return days


def predating_note(missed: list[dict], days: dict[tuple[str, int], set[str]]) -> str:
    """The recording line's clause for its misses whose bytes a turn from
    before the opt-out key holds: how many, and the days those turns were
    recorded. Empty when there are none, so a miss that no turn holds, or
    one held only by a turn of another request, is never put down to the key."""
    found = [days[key] for m in missed if (key := (m["fed_sha256"], m["bytes"])) in days]
    if not found:
        return ""
    when = sorted(set().union(*found))
    span = f"on {when[0]}" if len(when) == 1 else f"from {when[0]} to {when[-1]}"
    return (f"; the cassette's turns for {len(found)} of them predate the opt-out key, recorded {span}, "
            "and answer no request that carries it")


def write_misses(path: Path, misses: list[dict]) -> None:
    """Write the paid list of each missed turn's facts, with its bytes beside the list."""
    path.parent.mkdir(parents=True, exist_ok=True)
    out = []
    for m in misses:
        raw_name = f"{m['recording']}-turn-{m['turn']:04d}.raw"
        (path.parent / raw_name).write_bytes(m.pop("raw"))
        out.append({**m, "raw": raw_name})
    path.write_text(json.dumps({"format": "emet-misses/1", "turns": out}, indent=1) + "\n", encoding="utf-8")


#: Where a generated bank's goldens live, beside bank v0's (FORMAT.md).
GENERATED_GOLDEN = GOLDEN / "generated"
_GENERATED_SPEAKER = re.compile(r"^g\d{2,}$")


def golden_mismatch(bank: dict, golden: Path) -> str | None:
    """Why `golden` is the wrong folder for this bank, or None. A generated
    bank (its speakers `g` ids, check.py's rule) is held in GENERATED_GOLDEN
    and a recorded one in GOLDEN, so a replay against the other folder,
    which would print NO GOLDEN for every recording or write a generated
    bank's goldens among bank v0's, is refused first. Any other folder,
    such as a scratch one CI writes into, is the caller's to name."""
    generated = any(_GENERATED_SPEAKER.match(str(sid)) for sid in bank.get("speakers") or {})
    where = Path(golden).resolve()
    if generated and where == GOLDEN.resolve():
        return (f"a generated bank's goldens are in {GENERATED_GOLDEN.relative_to(HERE.parent.parent).as_posix()}; "
                f"give --golden {GENERATED_GOLDEN.relative_to(HERE.parent.parent).as_posix()}")
    if not generated and where == GENERATED_GOLDEN.resolve():
        return (f"{GENERATED_GOLDEN.relative_to(HERE.parent.parent).as_posix()} holds the generated bank's goldens, "
                "and this bank is a recorded one: leave --golden out")
    return None


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["--child"]:
        return run_child(Path(argv[1]))
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("bank", type=Path, help="the bank's root, the folder holding bank.json")
    ap.add_argument("--search", type=Path, action="append", default=[], metavar="DIR",
                    help="a directory to look in for a recording not at its manifest's path")
    ap.add_argument("--by-hash", action="store_true", help="also take any .wav there whose sha256 matches")
    ap.add_argument("--only", action="append", default=[], metavar="ID", help="replay only this recording")
    ap.add_argument("--update", action="store_true", help="write the goldens instead of comparing")
    ap.add_argument("--replace-conditions", action="store_true",
                    help="with --update, write over goldens made under other conditions, which it otherwise refuses")
    ap.add_argument("--golden", type=Path, default=GOLDEN,
                    help="the golden folder (default %(default)s); another engine's goldens are in a folder "
                         "of its name inside it, and a phase's in phase-Nms")
    ap.add_argument("--platform", default=platform_name(), help="the golden's platform (default %(default)s)")
    ap.add_argument("--start-mean", choices=sorted(MEANS), default=None,
                    help="pocketsphinx's start mean (default carried); another engine starts from its own")
    ap.add_argument("--engine", default=DEFAULT_ENGINE,
                    help="the wake engine, by its emet.wake name (default %(default)s)")
    ap.add_argument("--engine-param", action="append", default=[], metavar="KEY=VALUE",
                    help="a param for the wake engine, repeatable. VALUE is read as JSON when it is a number, "
                         "true, false, null, a list or an object, and as text otherwise. threshold is the "
                         "threshold condition; model names a file or folder, kept in the golden by its sha256")
    ap.add_argument("--phase-ms", type=phase_arg, default=0, metavar="N",
                    help="drop the first N ms of each recording; wakes are still counted from its first sample")
    ap.add_argument("--cassette", help="a cassette file or a directory of them, for the mock transcriber")
    ap.add_argument("--cassette-request", metavar="JSON",
                    help="the request the run stands for (provider, model, sample_rate, query); with --cassette "
                         "and none given, the request the shipped Deepgram plugin makes, so a turn recorded "
                         "under another query never answers")
    ap.add_argument("--misses", type=Path, metavar="FILE", help="write the turns the cassette missed, with their bytes")
    ap.add_argument("--report", type=Path, metavar="FILE",
                    help="write every record, footers and streams, with the engine and the phase, as JSON")
    ap.add_argument("--work", type=Path, help="where the runs' files go (default: a new temporary folder)")
    ap.add_argument("--keep", action="store_true", help="keep the work folder")
    args = ap.parse_args(argv)
    if args.update and args.cassette:
        ap.error("goldens are written without a cassette, so a cassette run only compares or reports")
    request = json.loads(args.cassette_request) if args.cassette_request else None
    engine = args.engine
    try:
        params = parse_engine_params(args.engine_param, engine)
    except ValueError as exc:
        ap.error(str(exc))
    start_mean = args.start_mean or ("carried" if engine == DEFAULT_ENGINE else "default")
    if engine != DEFAULT_ENGINE and start_mean != "default":
        ap.error(f"a start mean is pocketsphinx's cmninit, and {engine} starts from its own: leave --start-mean out")
    model = params.pop("model", None)
    model_path = model_hash = None
    if model is not None:
        if not Path(model).exists():
            ap.error(f"--engine-param model {model!r} names no file or folder here, so no golden could keep its sha256")
        try:
            model_hash = model_sha256(Path(model))
        except (OSError, ValueError) as exc:
            ap.error(f"--engine-param model: {exc}")
        model_path = str(Path(model).resolve())
    threshold = params.pop("threshold", THRESHOLD if engine == DEFAULT_ENGINE else None)
    engines = installed_engines()
    if engine not in engines:
        print(f"replay: no wake plugin provides {engine!r}; installed: {', '.join(engines) or 'none'}",
              file=sys.stderr)
        return 2
    if engine != DEFAULT_ENGINE and not bank_files.ENGINE_NAME.match(engine):
        print(f"replay: the engine's name {engine!r} cannot name a folder of goldens: it is lowercase letters, "
              "digits, '.', '_' and '-', and never generated, phase-..., or a platform's", file=sys.stderr)
        return 2
    version = engine_version(engine)
    conditions = run_conditions(engine=engine, version=version, start_mean=start_mean, threshold=threshold,
                                params=params, model_hash=model_hash, phase_ms=args.phase_ms)
    extra = {"model": model_path} if model_path is not None else {}

    root = args.bank.resolve()
    try:
        bank = bank_files.read(root / "bank.json", "bank")
        plans = {doc["id"]: bank_files.plan_of(doc)
                 for doc in (bank_files.read(root / rel, "manifest") for rel in bank["files"])}
    except bank_files.BankError as exc:
        print(f"replay: {exc}", file=sys.stderr)
        return 1
    ids = list(plans)
    mismatch = golden_mismatch(bank, args.golden)
    if mismatch:
        print(f"replay: {mismatch}", file=sys.stderr)
        return 1
    run_golden = golden_dir(args.golden, conditions)
    # Read before anything is written, so --update sees the plans as they were.
    released = released_plans(plans, run_golden)
    unknown = [i for i in args.only if i not in ids]
    if unknown:
        print(f"replay: no recording in the bank is called {', '.join(unknown)}; it holds {', '.join(ids)}",
              file=sys.stderr)
        return 2
    plat_dir = run_golden / args.platform
    clash = conditions_clash(plat_dir, conditions) if args.update and not args.replace_conditions else []
    if clash:
        print(f"replay: {plat_dir} holds {len(clash)} golden(s) made under other conditions, so --update writes "
              "nothing; give --golden DIR to keep this run's apart, or --replace-conditions to write over them",
              file=sys.stderr)
        for line in clash:
            print(f"  {line}", file=sys.stderr)
        return 2
    work =(args.work.resolve() if args.work else Path(tempfile.mkdtemp(prefix="emet-replay-")))
    problems = changed = 0
    report: dict[str, Any] = {"platform": args.platform, "engine": engine, "phase_ms": args.phase_ms,
                              "conditions": conditions, "cassette": args.cassette, "recordings": {}}
    misses: list[dict] = []
    held: list[str] = []        # compared with their golden
    unreleased: list[str] = []  # named and held to nothing: their plan has no golden anywhere
    new_plans: set[str] = set()
    stale_days: dict[str, dict[tuple[str, int], set[str]]] = {}  # predating(), by the request
    try:
        for rel in bank["files"]:
            doc = bank_files.read(root / rel, "manifest")
            if args.only and doc["id"] not in args.only:
                continue
            capture = capture_note(doc)
            wav = bank_files.find_audio(doc, root, args.search, by_hash=args.by_hash)
            if wav is None:
                print(f"{doc['id']}: PROBLEM no audio with sha256 {doc['sha256'][:12]}...{capture}")
                problems += 1
                continue
            wanted = request
            if args.cassette and wanted is None:
                wanted = shipped_request(doc["sample_rate"])
            report.setdefault("cassette_request", wanted)
            try:
                record = replay_one(doc, wav, work / doc["id"], conditions, args.cassette, wanted, **extra)
            except RunProblem as exc:
                print(f"{doc['id']}: PROBLEM {exc}{capture}")
                problems += 1
                continue
            missed = record.pop("misses")
            for m in missed:
                wake = record["wakes"][m["turn"] - 1]
                misses.append({"recording": doc["id"], "recording_sha256": doc["sha256"], "turn": m["turn"],
                               "take": wake["take"], "fed_sha256": m["fed_sha256"], "fed_bytes": m["bytes"],
                               "feed_sizes": m["feed_sizes"], "handover_feeds": m["handover_feeds"],
                               "raw": m["raw"]})
            report["recordings"][doc["id"]] = {**record, "capture_level": doc.get("capture_level")}
            new = golden_doc(doc, record, conditions, args.platform)
            path = plat_dir / f"{doc['id']}.json"
            f = record["footer"]
            summary = (f"{f['wakes']} wakes, {f['turns']} turns, name cut {f['name_cut'] or 'none'}, "
                       f"fed {record['all_fed_sha256'][:8]}")
            hits = sum(1 for w in record["wakes"] if w["cassette"] == "hit")
            if args.cassette:
                summary += f", cassette {hits} hit and {sum(1 for w in record['wakes'] if w['cassette'] == 'miss')} miss"
                if missed:
                    # The child loaded this cassette, or its run would have stopped above.
                    key = json.dumps(wanted, sort_keys=True)
                    if key not in stale_days:
                        stale_days[key] = predating(args.cassette, wanted)
                    summary += predating_note(missed, stale_days[key])
            summary += capture
            old = None
            if path.is_file():
                try:
                    old = bank_files.read(path, "golden")
                except bank_files.BankError as exc:
                    print(f"{doc['id']}: PROBLEM the golden is unsound: {exc}{capture}")
                    problems += 1
                    continue
            if args.update:
                diff = compare(old, new) if old is not None else []
                bank_files.write(path, new, "golden")
                print(f"{doc['id']}: wrote {path.name}, {summary}")
                for line in diff:
                    print(f"  changed: {line}")
                plan = plans[doc["id"]]
                if plan is not None and plan not in released and plan not in new_plans:
                    new_plans.add(plan)
                    print(f"  plan {plan} had no golden until now: from here each of its recordings "
                          "is held to one, on every platform")
                continue
            if old is None:
                plan = plans[doc["id"]]
                if plan is not None and plan not in released:
                    unreleased.append(doc["id"])
                    print(f"{doc['id']}: UNRELEASED, plan {plan} has no golden on any platform; {summary}")
                    continue
                print(f"{doc['id']}: NO GOLDEN for {args.platform}; {summary}")
                changed += 1
                continue
            want = {**old["conditions"]}
            if want != conditions:
                print(f"{doc['id']}: PROBLEM the golden was made under {want}, this run is {conditions}{capture}")
                problems += 1
                continue
            if args.cassette:
                # A cassette run is held to the golden's audio; its finals are reported.
                new = {**new, "wakes": [{**w, "final": o.get("final"), "cassette": o.get("cassette")}
                                        for w, o in zip(new["wakes"], old["wakes"])] + new["wakes"][len(old["wakes"]):]}
            held.append(doc["id"])
            diff = compare(old, new)
            if diff:
                changed += 1
                print(f"{doc['id']}: CHANGED, {summary}")
                for line in diff:
                    print(f"  {line}")
            else:
                print(f"{doc['id']}: same as the golden, {summary}")
    finally:
        if args.keep:
            print(f"replay: the runs' files are in {work}")
        else:
            shutil.rmtree(work, ignore_errors=True)
    if args.misses:
        write_misses(args.misses, misses)
        print(f"replay: {len(misses)} missed turn(s) written to {args.misses}")
    else:
        for m in misses:
            m.pop("raw", None)
    report["held"], report["unreleased"] = held, unreleased
    if args.report:
        report["misses"] = misses if not args.misses else len(misses)
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    replayed = len(report["recordings"])
    how = f"from the {start_mean} mean" if engine == DEFAULT_ENGINE else f"through the {engine} engine ({version})"
    if args.phase_ms:
        how += f" at a phase of {_ms(args.phase_ms)} ms"
    total = f"total: {replayed} replayed on {args.platform} {how}, "
    if args.update:
        print(total + f"{problems} problem(s)")
        return 1 if problems else 0
    if not held:
        print("replay: no recording was held to a golden, so this run checked nothing")
    total += f"{len(held)} held to a golden, {changed} changed or without a golden, {problems} problem(s)"
    if unreleased:
        total += f"; {len(unreleased)} unreleased and held to nothing: {', '.join(unreleased)}"
    print(total)
    return 1 if problems or changed or not held else 0


if __name__ == "__main__":
    raise SystemExit(main())
