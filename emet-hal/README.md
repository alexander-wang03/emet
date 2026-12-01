# emet-hal

The hardware abstraction layer for [Emet](../DESIGN.md): drivers, locomotion
plugins, wake engines, and audio in and out.

Apache 2.0, community-contributed. This is the package the project most wants
pull requests against: a driver that turns out to be wrong is reverted in a
minute, while a change to the SDK's contracts is with every robot in the field
for years.

## What ships today

| Entry point | Group | What it is |
|---|---|---|
| `emet_hal.mock` | `emet.actuators` | Logs what it was asked to do and moves nothing |
| `emet_hal.mock_sensor` | `emet.sensors` | Returns fixed readings |
| `differential` | `emet.locomotion` | Two independently driven wheels |
| `tracked` | `emet.locomotion` | The same arithmetic, plus tread scrub |
| `pocketsphinx` | `emet.wake` | Phonetic wake word detection. Carries its adapted cepstral mean to the next boot. Extra: `wake` |
| `sherpa-onnx` | `emet.wake` | Opt-in keyword spotting through sherpa-onnx, with a model the owner downloads once. Extra: `sherpa` |
| `mock` | `emet.wake` | Fires when a frame literally contains the phrase. `params.carry_over` is what it carries to the next boot |
| `microphone` | `emet.audio` | Live capture through PortAudio. Reports `device_name`. Extra: `audio` |
| `wav` | `emet.audio` | Replays a recording through the same path |
| `speaker` | `emet.audio_out` | Playback through PortAudio, one stream kept open across plays, at `audio.output.gain_db`. Reports `device_name`. Extra: `audio` |
| `wav` | `emet.audio_out` | Writes what the robot said to a file, with no gain applied |
| `null` | `emet.audio_out` | Discards audio, so the loop can run silently |

`device_name` is what PortAudio called the device `start()` resolved: the
card's own name; for the system default, `default (<card>)` naming the card
the default stood for, or plain `default` when the default is ALSA's own
`default` device, which names no card.
The engine keeps it in the body's state file, because a manifest's "USB"
matches whichever card enumerated with that in its name. `gain_db` scales
the speaker's audio in decibels, -6.0 being about half; the `wav` and `null`
sinks ignore it, so a recording holds what the voice produced.

Plugins that reach a service rather than a chip (speech recognition,
language models and voices) live in `emet-providers`, next door.

**No hardware drivers yet.** The locomotion plugins are arithmetic: they turn
a desired velocity into per-wheel speeds and touch no GPIO, so they need no
robot and are fully testable against the mock. Wake and audio are optional
extras, `emet-hal[wake]` and `emet-hal[audio]`, because a body that never
wakes should not pull down an acoustic model. On Linux, `audio` needs the
system PortAudio: `apt install libportaudio2`.

## sherpa-onnx, the opt-in wake engine

pocketsphinx is the default and stays so. `sherpa-onnx` is a second wake
engine for an owner who wants the name heard from across a room. On one
voice in one room, replayed from recordings, it woke 24 of 45 one-breath
"hey emet" at about 3 m where pocketsphinx at its shipped threshold woke 6,
and fired 0 times in five minutes of talk where pocketsphinx fired 3. Near
the microphone it woke slightly less often (22 of 30 against 24). Those are
0.5.5's numbers on sherpa-onnx 2.0.1; the extra pins 2.0.3, on which the
same recordings, replayed again for 0.5.8, gave the same wakes.

Like pocketsphinx it takes any phrase with no training: the phrase is
spelled in the model's phones from the model's own dictionary, and "emet",
which no dictionary has, is spelled `EH1 M AH0`. That spelling has the same
phones as "hey emma", which wakes it too.

To use it, install the extra, fetch the model once, and name the engine:

```sh
pip install "emet-hal[sherpa]"
curl -LO https://github.com/k2-fsa/sherpa-onnx/releases/download/kws-models/sherpa-onnx-kws-zipformer-zh-en-3M-2025-12-20.tar.bz2
echo '68447f4fbc67e70eee3a93961f36e81e98f47aef73ce7e7ca00885c6cd3616a6  sherpa-onnx-kws-zipformer-zh-en-3M-2025-12-20.tar.bz2' | sha256sum -c && \
  mkdir -p ~/.local/share/emet/wake && \
  tar xjf sherpa-onnx-kws-zipformer-zh-en-3M-2025-12-20.tar.bz2 -C ~/.local/share/emet/wake
```

The model unpacks only when its sha256 matches: the plugin checks no file
it loads, so the archive's sha256 is the one check there is.

```yaml
audio:
  wake:
    engine: sherpa-onnx
```

The plugin never downloads the model. It looks in `params.model` (a
directory), then `$XDG_DATA_HOME/emet/wake/<model>` (by default
`~/.local/share/emet/wake/<model>`), then `/etc/emet/wake/<model>`, and when
it finds none it refuses to boot and prints the commands above. Its params:
`threshold` (0.1, higher is stricter), `boost` (1.5, higher fires more),
`keywords` (a line of the model's tokens, such as `HH EY1 EH1 M AH0`, in
place of the phrase's spelling), `num_threads` (1). A phrase it cannot
spell stops the boot, naming the word. The boot line names the engine as
`sherpa-onnx 2.0.3`, read from the installed package.

**What the model is.** `sherpa-onnx-kws-zipformer-zh-en-3M-2025-12-20`, from
sherpa-onnx's `kws-models` release on GitHub. Its card says Apache-2.0. Its
training data is stated nowhere: not on its card, which leaves the
description and the datasets empty, and not in sherpa-onnx's documentation
(both read 2026-12-01). Emet does not ship the model, does not name it as
a default, and cannot say what it learned from. That is why the engine is
opt-in. The other English keyword model in the same release was trained on
GigaSpeech, whose terms allow non-commercial research only, and it woke 7
of the 45.

**What the extra brings.** `sherpa-onnx` (Apache-2.0) and
`sherpa-onnx-core` (Apache-2.0 by its PyPI metadata; its wheel carries no
licence file), which carries its own onnxruntime (MIT by the `onnxruntime`
package's PyPI metadata, with no notice in the wheel).
On Linux the wheel also carries alsa-lib (LGPL-2.1), a shared library the
binding links, which pip installs and Emet never ships; the licence gate
records it as an exception. A body without the extra carries none of
this.

## How a plugin is found

Nothing scans directories, and the engine has no compiled-in list of known
hardware. Plugins advertise themselves through entry points:

```toml
[project.entry-points."emet.actuators"]
"emet_hal.pca9685" = "emet_hal.pca9685:PCA9685Servos"

[project.entry-points."emet.locomotion"]
"legged" = "your_package.legged:StaticGait"
```

For actuators and sensors the entry-point name is what a manifest puts in
`driver.plugin`. For locomotion it is the value of `drive.kinematics`, which
is what makes that enum genuinely open. `kinematics: legged` is legal today
and resolves the moment somebody publishes a package registering `legged`.
The same rule covers the three audio groups: `audio.wake.engine` names an
`emet.wake` plugin, `audio.input.source` an `emet.audio` source, and
`audio.output.sink` an `emet.audio_out` sink.

## Writing one

Implement `ActuatorPlugin`, `SensorPlugin`, `LocomotionPlugin` or `WakePlugin`
from `emet_sdk.plugin`, register an entry point, and install the package.
Audio sources and sinks are not plugins in that sense: they satisfy the
`AudioSource` and `AudioSink` protocols in `emet_sdk.types` and are built as
`cls(config, fmt)` from the manifest's `audio.input` or `audio.output` block.

Two things worth getting right:

**`describe()` reports what the instance can *actually* do, after `start()`.**
Chains bind against your descriptor, not against the manifest. Claiming an
axis you cannot drive means a chain binds to you and the robot silently does
nothing, which is worse than falling through to a light ring.

**`apply()` must return promptly.** Long moves are driven by repeated calls
from the choreographer at 50Hz. Sleeping for the duration of a gesture blocks
the loop that would otherwise let a higher-priority intent preempt it.

A plugin that learns something true of this hardware returns it from
`carry_over()`. The engine asks the wake engine, each capability's driver and
a drive's locomotion plugin before `shutdown()`, keeps the result in the
body's state file when the manifest has a `body.id`, and merges it over
`params` at the next boot on that body. A replay of a recording carries
nothing in or out. The pocketsphinx wake engine carries
its adapted cepstral mean this way, as `cmninit`, so a boot starts as
sensitive as the last run ended. Nothing carried ever reaches the soul.

## Develop and test

```sh
pip install -e ../emet-sdk -e ".[dev]"
pip install -e ".[audio,wake]"   # optional; the tests that need them skip otherwise
pytest
```
