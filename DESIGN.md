# The design of Emet

**Emet** (Hebrew אמת, "truth") is an open engine that gives any small companion
robot a portable soul. It installs onto a Raspberry Pi, reads the body its
manifest describes, and runs the *soul*, a personality with its memories and
its voice, on top of it.

In the Golem tradition the word *emet* inscribed on the clay is what brings it
to life; erasing the first letter leaves *met* ("death") and it returns to
stillness. The name is the product: an animating word that turns inert matter
into something alive, and a promise that the thing you are talking to is honest
about what it is.

This document specifies how Emet works: the manifest format, the intent
vocabulary, the fallback mechanism, the memory model, and the plugin contract.
It is the reference for anyone writing a driver, authoring a soul, or trying to
understand why a design decision went the way it did.

**What this document is not.** It does not contain release dates, delivery
plans, or commercial strategy. Section numbering is stable and deliberately
sparse at the start; internal cross-references depend on it.

---

## 0. How to read this document

Every schema field and subsystem carries a tag describing **how settled it
is**: whether the field exists, and whether the engine is meant to read it. The
tags say nothing about when anything ships; `ROADMAP.md` does that.

| Tag | Meaning |
|---|---|
| **`P0`** | In scope for the first product. The engine reads this field, or will by 1.0. Whether it has shipped yet is a question for `ROADMAP.md` and `STATUS.md`, never for this document. |
| **`RSV`** | Reserved. The field exists in the schema and validators accept it, but the engine ignores it. |
| **`V1`** | End-goal. Not in the schema yet. Listed so that today's design does not foreclose it. |

**`RSV` is the important one, and the reason this document exists at all.**
Schema changes are expensive once other people's robots depend on them, while
unused schema fields are free. So the whole shape is written down first and
implemented gradually. A field reserved today costs nothing; the same field
added after a hundred strangers have robots running Emet costs a migration on
every one of their SD cards.

Consequence worth stating plainly: **finding an `RSV` field is not finding a
bug.** It means the shape was settled early on purpose.

---

## 1. The product and the soul line

### 1.1 The product

**Emet.** An open engine that gives any small companion robot a portable
soul. It is the open-source runtime that does personality synthesis,
memory, arbitration, and safety. When someone says "I run Emet on my
robot," this is what they mean.

### 1.2 The soul line (default personality presets)

Emet ships blank-slate, but the project publishes a small family of **reference souls**: complete `soul.yaml` + starter memory, same engine, different default character. These are the recognizable faces of the platform, the thing a newcomer installs before writing their own. Each is named for a word meaning "spirit" or "animating principle," reinforcing that they are *variations on a soul*.

| Soul | Root | Default character sketch |
|---|---|---|
| **Emet** | Hebrew, "truth" | The earnest one. Plain-spoken, curious, honest to a fault. The house character; also the reference implementation for docs. |
| **Hugr** | Old Norse, "mind, will" | The willful one. Opinionated, a bit stubborn, initiates more. Higher `curiosity` and lower `formality`. |
| **Neuma** | from Greek *pneuma*, "breath, spirit" | The airy one. Gentle, reflective, sparing with words. Higher `warmth`, low `verbosity`, long `patience_ms`. |

`RSV`: the soul line is data, not code: new reference souls are just published bundles. Nothing in the engine hardcodes them.


---

## 2. Design principles

The invariants. If an implementation decision violates one of these, the decision is wrong.

1. **The soul never names hardware.** No component of the soul layer may reference a servo channel, a GPIO pin, an I2C address, or a driver. It emits intents. Violating this makes souls non-portable, which is the entire product.
2. **Every intent is always satisfiable.** Because the hardware floor is a microphone and a speaker, every expressive fallback chain terminates in a voice rung. No intent may fail for lack of hardware; it degrades.
3. **The body is part of the character.** The manifest is compiled into the soul's self-description and injected into its context. A robot without wheels knows it cannot come to you, and says so, unprompted.
4. **Reflexes are local, forever.** Anything on a sub-200ms loop: wake word, VAD, speaker ID, gaze tracking, servo control, safety limits, never leaves the Pi, regardless of connectivity or cost.
5. **Degradation is declared, not improvised.** Fallbacks are data in the manifest and intent library, resolved once at boot, not `if hasattr(...)` scattered through the engine.
6. **Truth is the brand.** Per the name: the memory file is readable, the self-model is honest about the body's limits, and the robot does not claim capabilities it lacks. This is a design constraint rather than marketing.

---

## 3. Package layout

**Emet is open source, in full.** One monorepo, four packages, one permissive license.
The boundary between the packages is a product surface; changes to it are breaking changes.
See `CONTRIBUTING.md` for what is open to contribution and what is not.

```
emet/                         one repository, Apache 2.0 throughout
  emet-sdk/         the contract layer
    schemas/          manifest, soul bundle, motion pack (JSON Schema)
    emet_sdk/
      types.py        Intent, Action, CapabilityDescriptor, Pose, Twist,
                      WakeDescriptor, AudioFormat, AudioSource, AudioSink,
                      Transcript, Prompt, ReplyDone, VoiceDescriptor
      plugin.py       ActuatorPlugin, SensorPlugin, LocomotionPlugin, WakePlugin,
                      TranscriberPlugin, LanguageModelPlugin, VoicePlugin ABCs
      intents.py      the canonical intent vocabulary
      chains.py       fallback chain format + the voice-rung rule
      discovery.py    entry-point plugin discovery
      resolve.py      chain resolution → the binding table (§6)
      validate.py     manifest + bundle validators

  emet-hal/         community-contributed
    mock.py           an actuator, a sensor and a wake engine that pretend
    differential.py   two independently driven wheels  (§12.1)
    tracked.py        the same arithmetic, plus tread scrub
    pocketsphinx_wake.py   the shipped wake engine  (§12.2)
    sherpa_onnx_wake.py    an opt-in wake engine, sherpa-onnx keyword spotting  (§12.2)
    audio.py          microphone and speaker through PortAudio; wav and null
    ...               pca9685, tb6612, gc9a01, ws2812: not yet written

  emet-providers/   the plugins that reach a service, or a model on disk (§12.3 to §12.5)
    mock.py           a transcriber, a language model and a voice that pretend
    deepgram.py       speech recognition through Deepgram
    anthropic.py      Claude through the Messages API
    openai.py         GPT, or any server speaking Chat Completions
    piper.py          the local voice, through Piper (the default)
    deepgram_voice.py the cloud voice, Aura through Deepgram

  emet-engine/      the listen loop (wake, VAD, endpointing, §13), the
                    conversation and its prompt, the self-model (§7), chains
                    resolved at boot and acted on (§6), body-local state
                    (§4.1); memory, arbitration, choreography, safety and
                    consolidation as releases arrive.
```

**HAL** is *hardware abstraction layer*: the standard embedded and OS term for the layer separating generic upper software from specific silicon. Emet uses it in Android's sense: the abstraction itself is `emet_sdk.plugin` (the ABCs and capability descriptors), and `emet-hal` is the collection of per-device *implementations* that satisfy it. Spell the acronym out on first use in any document a newcomer might read first; not every contributor arrives from embedded work.

**`emet-providers`** is the HAL's counterpart for what a robot borrows from a computer somewhere else, or from a model on its own disk: speech recognition, language models and speech synthesis. A provider is a plugin in exactly the HAL's sense, satisfying a contract in `emet_sdk.plugin` and reaching the engine by name, and it is a separate package because the HAL is named for hardware, a client for a speech service is not hardware, and provider client libraries are heavy and networked in a way a body that only ever wakes should not have to install.

The engine imports the SDK. Plugins import the SDK. The SDK is types and contracts and almost no logic, and it is about 3,700 lines at 0.4, against a target of under 4,000. The original target of 2,000 predates the wake and audio contracts, which added about 800 lines, and the three provider contracts (speech recognition, the language model, the voice), which added about 900 more; the rest is headroom for the self-model and memory types. It is the only thing both sides must agree on. Enforced in CI by `tools/check_layering.py`, because with one open monorepo the layering is a test rather than a property of how the software is distributed.

**Where the line falls when something is arguably logic:** deterministic pure functions over contract data belong in the SDK; anything stateful, scheduled, or personality-bearing belongs in the engine. Chain resolution (§6) is the former, `(chains, descriptors) → binding table` with no state and no I/O, and it lives in the SDK so that a HAL contributor can check where their driver binds without running an engine. The choreographer, at 50Hz and holding motion state, is the latter.

**One license, permissive, everywhere, settled August 2026.** Apache 2.0 for the SDK, the HAL, and the engine alike. There is no licence boundary inside the repository and nothing about it to explain to a contributor. A hobbyist may do anything with it, and so may a company.

The consequence to hold onto: **anyone may fork Emet, close their fork, and ship it.** That is permitted and deliberate. The only thing that stops such a fork calling itself *Emet* is the trademark. See `TRADEMARK.md`.

**`P0`**: everything public from the first commit, under its final license. Open is a one-way door: once published, it is published, and a permissive release can never be walked back for code already out.

**Layering is enforced by CI, not by a license wall.** An import linter asserts that `emet-sdk` imports nothing internal, and that `emet-hal`, `emet-providers` and `emet-engine` each import only `emet-sdk`. Previously this invariant was maintained by the engine being a separate closed artifact; that structural guarantee is now a test, and it must actually run in CI or it will rot.

Python import namespaces: `emet_sdk`, `emet_hal`, `emet_providers`, `emet_engine`. CLI binaries: `emet` (validate, explain), `emet-listen` (the loop with each stage behind a flag, for finding out which one is wrong) and `emet-talk` (the loop with no flags, for the robot). Config root: `/etc/emet/`. Provider keys: `/etc/emet/keys.env` for the machine, `~/.config/emet/keys.env` for a person, `NAME=value` a line, read into the environment at start-up and never written into a soul or a manifest (§8.1). Soul bundles: `*.emet` directories.

---

## 4. Body Manifest

**File:** `/etc/emet/body.yaml`
**Written by:** hardware autodiscovery, then conversational calibration, then hand-editing.
**Read by:** the engine at boot, and never again until restart.

### 4.1 Top-level structure

```yaml
manifest_version: "0.1"

body:
  id: scout_01                   # P0  stable; keys body-local state, below.
                                 #     NEVER a memory namespace.
  name: "wheeled desk scout"     # P0  human label, not the robot's name
  scale: desk                    # P0  desk | floor | large
  power: plugged_in              # P0  plugged_in | battery
  battery_capacity_wh: null      # RSV
  description: >                 # P0  free text, feeds the self-model
    A small wheeled robot about the size of a coffee mug, with a
    head that turns and two round display eyes.

compute:
  platform: raspberrypi5         # P0
  ram_gb: 8                      # P0
  accelerator: none              # RSV  none | hailo8l | coral

audio:                           # P0  required: this is the hardware floor
  input:
    device: "plughw:1,0"
    sample_rate: 16000
    channels: 4
    aec: hardware                # P0  hardware | software | none
    doa: true                    # P0  direction of arrival available
    source: microphone           # P0  optional. OPEN ENUM naming an installed
                                 #     emet.audio plugin; default microphone.
                                 #     `wav` replays a recording (params.path).
  output:
    device: "plughw:1,0"
    gain_db: -6.0
    sink: speaker                # P0  optional. OPEN ENUM naming an installed
                                 #     emet.audio_out plugin; default speaker.
                                 #     `wav` records, `null` discards.
  wake:                          # P0  optional. Omit for the shipped default.
    engine: pocketsphinx         #     OPEN ENUM naming an installed emet.wake
                                 #     plugin. The PHRASE is on the soul (§8.1).
    params: {}                   #     passed to the engine untouched

models:                          # P0  optional. The body's say over the soul's
                                 #     models block (§8.1), one entry per stage.
  stt:                           #     Set provider and the body takes the stage
    provider: mock               #     over, with its own model and key_env;
    params: {}                   #     params ride along either way (§12.3).
  chat:                          #     OPEN ENUMS: stt against emet.stt, chat
    provider: mock               #     against emet.llm (§12.4), tts against
  tts:                           #     emet.tts (§12.5).
    provider: mock
  micro: {}                      # RSV  reserved, resolved against nothing yet

capabilities: []                 # P0  see 4.2

safety:                          # P0
  estop_gpio: null
  max_continuous_motion_s: 30
  thermal_throttle_c: 75
```

**If `capabilities` is empty, the robot is still valid.** A Pi with a USB speakerphone and nothing else runs the identical soul. Every intent resolves to its voice rung. This case must work on day one: it is the proof that the abstraction is real, and it is the first thing the project builds.

#### What `body.id` is and is not

**`body.id` never appears in `memory.db`.** Memories, people, and episodes belong to the *soul* and travel with the bundle. If retrieval were scoped by body, moving a bundle to a new chassis would silently return zero rows and the robot would greet its owner of six months as a stranger, destroying the flagship demo (§8) in the most disheartening way available, with no error to diagnose.

`body.id` keys **body-local state**: the things that are meaningless or actively wrong on a different body.

| Body-local state | Why it cannot travel |
|---|---|
| `trim_deg` per joint | Calibrated to one servo horn spline |
| Audio device paths | Different USB enumeration |
| DoA reference angle, mic gain | Different array, different mounting |
| Camera intrinsics | Different lens |
| Odometry corrections | The next body may have no wheels |
| Driver health and fault history | About specific hardware |
| Resolved binding table cache | Derived from this manifest |

**Location:** `/etc/emet/state/<body.id>.json`, beside `body.yaml`. Never inside the bundle. This is what makes one Pi swappable between two chassis without their calibrations colliding: the actual and only job of `body.id`. A file already kept for this body is used wherever it is. Otherwise the engine uses that directory when it exists and it can write there, and otherwise, on a body run by an ordinary user as the reference body is, `~/.local/state/emet/<body.id>.json` (`XDG_STATE_HOME` honoured). `--state` names a file, or an existing directory to keep it in: the machine's place and a person's, as for the keys file (§3).

**What the file holds, from 0.5.** Every key is present from the file's first version, the way the manifest's reserved fields are, so the format does not migrate when a key starts being read:

| Key | Written by | Read by |
|---|---|---|
| `bindings` | the engine at every boot: each intent's target, action and rung | people, when a robot does something unexpected |
| `devices` | the engine at boot: the name the input and output device answered to | people; USB enumeration differs per body |
| `health` | the engine at boot: each declared part's `Health` | people; proprioception (§7, `V1`) later |
| `carry` | the engine at shutdown, from each plugin's `carry_over()` | the engine at the next boot, merged over that plugin's `params` |
| `trims` | calibration (1.2) | the engine at boot, over each joint's `trim_deg` |
| `doa_reference_deg`, `camera_intrinsics`, `odometry` | nothing yet | nothing yet |

**Where `trim_deg` lives, decided in 0.5.** The state file wins. A joint's `trim_deg` in the manifest is the builder's first guess, and the value calibration measures is written to the state file under `trims` and laid over the manifest's at every boot. The manifest is never rewritten: it describes a design, the state file describes one physical copy of it.

**What a plugin learns, it carries.** The shipped wake engine adapts its cepstral mean to the room and the microphone as it listens, and starts every boot less sensitive until it has adapted again. That mean is body-local calibration: meaningless on another microphone. `Plugin.carry_over()` returns it at shutdown, the engine keeps it under `carry` keyed by the engine's name, and hands it back through `params` at the next boot on the same body. Before 0.5 `emet-listen` printed the mean and a person pasted it into `audio.wake.params.cmninit`. With a `body.id` the pasted value is only the first boot's guess: once the state file holds a mean, that one is used. Without a `body.id`, or on a live run whose mean was not kept, the footer still prints the mean to paste. A replay of a recording carries no plugin's params in or out, and offers none to paste: the recording is not this body's room, and a replay has to give the same answer twice. It still records the bindings, the devices and each part's health.

#### Experiences travel; conditions do not

The distinction that keeps this clean once proprioception arrives (§7 `V1`):

- *"I couldn't come when you called, and you laughed at me"* is a shared episode. It is a memory, with `subject_person_id = '@self'`, and it travels to the lamp body where it will never happen again.
- *"Left wheel drawing high current"* is a hardware condition. It is body-local state, and it does not follow the soul anywhere.

Fixing this line now is what lets `V1` proprioceptive self-model updates ship later without a memory migration.

### 4.2 Capability blocks

Each entry in `capabilities` is a typed block. `P0` types:

#### `joint_group`

```yaml
- id: head
  type: joint_group
  role: head                     # P0  head | arm | torso | custom
  driver:
    plugin: emet_hal.pca9685
    params: {bus: 1, address: 0x40, pwm_freq: 50}
  joints:
    - id: pan
      axis: yaw                  # P0  yaw | pitch | roll | linear
      channel: 0
      range_deg: [-90, 90]
      home_deg: 0
      max_speed_dps: 180
      invert: false
      trim_deg: 0                # the builder's first guess; calibration's
                                 # value in the state file wins (§4.1)
    - id: tilt
      axis: pitch
      channel: 1
      range_deg: [-30, 45]
      home_deg: 0
      max_speed_dps: 120
  parent: null                   # RSV  kinematic chain parent
```

Declared axes are what let the choreographer generate motion without user code. A `yaw` joint on a `head` group is enough for the engine to know how to look toward a bearing.

#### `drive`

```yaml
- id: base
  type: drive
  kinematics: differential       # P0  OPEN ENUM: any string naming an
                                 #     installed locomotion plugin.
                                 #     Built-in P0: differential | tracked
                                 #     Later: omni | ackermann | legged | ...
  driver:
    plugin: emet_hal.tb6612
    params: {pwm_left: 12, pwm_right: 13, dir_left: [5,6], dir_right: [16,20]}
  geometry:
    wheel_radius_m: 0.032
    track_width_m: 0.14
  limits:
    max_linear_mps: 0.35
    max_angular_rps: 2.0
    accel_limit_mps2: 0.5
  odometry: none                 # P0  none | encoders
                                 # RSV imu_fused | slam
```

`differential` and `tracked` share math and differ only in slip assumptions on turns.
They ship as the two built-in locomotion plugins.

**`kinematics` is an open enum.** It is a string naming a locomotion plugin, not a value
from a frozen list. The engine does not contain wheels-and-treads logic; it asks a
locomotion plugin "how do I move?" and the plugin answers. `legged` is therefore already
expressible: it is simply a plugin nobody has written yet. See §7.1 for the reasoning and
§12.1 for the plugin category.

#### `drive`: legged bodies (`RSV`)

Reserved now, ignored by the P0 engine, so that no manifest anywhere needs to change when
a legged plugin arrives:

```yaml
- id: base
  type: drive
  kinematics: legged             # accepted today; plugin comes later
  legs:                          # RSV  reserved, ignored by the P0 engine
    count: 2
    dof_per_leg: 3
    gait: static                 # RSV  static | dynamic
    balance: none                # RSV  none | imu_feedback
```

#### `display`

```yaml
- id: eyes
  type: display
  role: eyes                     # P0  eyes | face | status | screen
  form: dual_round               # P0  dual_round | single_round | rect | matrix
  driver:
    plugin: emet_hal.gc9a01
    params: {bus: spi0, cs: [8, 7], dc: 25, rst: 24}
  resolution: [240, 240]
  refresh_hz: 30
```

#### `light`

```yaml
- id: ring
  type: light
  role: ambient                  # P0  ambient | status | eyes
  form: ring                     # P0  ring | strip | single
  count: 16
  driver:
    plugin: emet_hal.ws2812
    params: {gpio: 18}
```

#### `camera`

```yaml
- id: front_cam
  type: camera
  role: front                    # P0
  driver:
    plugin: emet_hal.libcamera
    params: {index: 0}
  resolution: [1280, 720]
  fov_deg: 66
  mounted_on: head               # P0  capability id, or "body"
  local_pipeline: [face_detect, motion]   # P0
                                          # RSV pose, hand, object
```

`mounted_on` matters: a camera on a pan/tilt head lets the engine implement "look at what you're talking about" by driving the head, not just cropping the frame. Frames are grabbed on demand and sent to a cloud VLM only on an explicit conversational trigger; video is never streamed. (Principle 6: honest about when it is looking.)

#### `sensor`

```yaml
- id: imu
  type: sensor
  sensor_kind: imu               # P0  imu | range | touch | light | temp
  driver: {plugin: emet_hal.mpu6050, params: {bus: 1, address: 0x68}}
  role: orientation
```

**`V1` capability types:** `manipulator` (gripper with grasp state), `audio_extra` (secondary mic arrays for room-scale), `projector`, `thermal`.

### 4.3 Validation rules

Enforced by `emet_sdk.validate`, run at boot and by the CLI:

- `audio.input` and `audio.output` are **required**. There is no valid manifest without them.
- Capability `id` values are unique and match `[a-z][a-z0-9_]*`.
- Every joint's `home_deg` lies within `range_deg`.
- At most one `drive` block (`P0`). **`V1`:** multiple drives for hybrid locomotion.
- `memory.db` contains **no body-identifying column**. Enforced by schema inspection rather than convention. See §4.1, "What `body.id` is and is not". A bundle whose memory database carries a body reference is invalid.
- `drive.kinematics` must be a **string that resolves to an installed locomotion plugin**, not a member of a frozen list. An unrecognized value fails boot with "no locomotion plugin provides `legged`; install one or change `kinematics`", which is a *missing plugin* error, not a *schema* error. This is what keeps the enum open.
- Every referenced `driver.plugin` resolves to an installed plugin, or boot fails loudly with the missing package name. Never silently degrade because of a typo: that is a *different* failure from missing hardware, and conflating them costs support hours.
- `audio.wake.engine`, `audio.input.source` and `audio.output.sink` resolve to installed plugins, or validation fails. `driver.plugin` may name hardware not yet wired and so only warns outside `--verify-drivers`; these name software that has to exist for the robot to hear or speak at all.
- `models.stt.provider`, `models.chat.provider` and `models.tts.provider`, when a body sets them, resolve to an installed `emet.stt`, `emet.llm` or `emet.tts` plugin on the same terms. The soul's `models` block is never checked against what is installed: a soul is valid on every machine or on none, and that question is answered at boot (§12.3 to §12.5).

---

## 5. Intent vocabulary

Defined in `emet_sdk.intents`. A **closed set**: the soul may only emit these. Adding one is a minor version bump of the SDK.

```python
@dataclass(frozen=True)
class Intent:
    kind: str                  # "express" | "attend" | "speak" | ...
    argument: str | None       # "curiosity", "speaker", ...
    intensity: float = 0.5     # 0.0–1.0
    target: Target | None = None
    duration_ms: int | None = None
    priority: Priority = Priority.EXPRESSIVE
    interruptible: bool = True
```

### 5.1 `P0` intents

| Kind | Arguments | Notes |
|---|---|---|
| `speak` | text | Carries prosody hints. Always available. |
| `acknowledge` | none | Backchannel. Must fire within 300ms of user endpoint. |
| `attend` | `speaker`, `bearing`, `person:<id>`, `none` | Consumes DoA or vision. Head yaw, or body rotation, or nothing. |
| `express` | `curiosity`, `delight`, `confusion`, `concern`, `amusement`, `boredom`, `surprise`, `affection`, `thinking` | The core expressive set. Deliberately small. |
| `signal` | `booting`, `listening`, `thinking`, `speaking`, `muted`, `offline`, `unavailable`, `error` | System state, not emotion. Distinct so a soul can't suppress it. |
| `idle` | `settle`, `look_around`, `fidget`, `doze` | Emitted by the idle loop, lowest priority. |
| `move` | `approach`, `retreat`, `turn_to`, `wander`, `stop` | Only bound if a `drive` exists. |

**Two kinds are the engine's own, since 0.5.** Every sentence of a reply is a `speak` intent performed through its binding, and its action carries a prosody hint: a `contour` read off the end mark (`rising`, `bright`, `level`). It is recorded on the action only: `VoicePlugin.speak()` takes text alone, so reaching a voice needs a contract change in a later release. The engine's state is a `signal` intent: `booting` once it is up, `listening` on a wake, `thinking` while the model works, `speaking` from the first sentence, `offline` when a provider's words or reply do not arrive because the network or the server failed, `unavailable` (since 0.5.7) when the chat model cannot answer at all, one the vendor has retired or does not know (the fault `model_unavailable`), `error` when a declared part is not working at boot, `muted` when it stops listening. Neither is performed for an empty reply at the token cap or an account out of credit, since the network caused neither and the model can still answer once the cap or the account changes; each has its own line (§13). A model's tag naming either kind is dropped: system state is the engine's to report, and speech is the text itself.

### 5.2 Reserved intents (`RSV`)

`manipulate` (grasp/release/offer), `navigate` (goto a named place, requires mapping), `gesture` (arbitrary named clip from a motion pack), `attend_joint` (look at your own hand, needed for anything resembling embodied reasoning).

**These names are reserved in the vocabulary from `P0`, not added later.** They are legal for a soul to emit; the engine logs them at debug level and drops them, at the tag reader before they are reported and again before anything is performed. This costs four entries in an enum today.

The reason is the same as every other `RSV` field, but sharper: the intent set is *closed*, so an unrecognized intent is a **validation failure**, not a no-op. If `manipulate` were added to the vocabulary only when it was implemented, a soul bundle authored years earlier that reached for it would fail to load rather than degrade, and bundles are exactly the artifact strangers publish, copy, and keep for years. Reserving the names makes forward-written souls merely ineffective rather than invalid.

`V1` is the *behavior* behind these names, not the names themselves.

### 5.3 Arbitration

Multiple intents will be live at once. Fixed priority, highest wins, ties broken by recency:

| Priority | Value | Examples |
|---|---|---|
| `SAFETY` | 100 | thermal, estop, joint limit, brownout recovery |
| `SIGNAL` | 90 | `signal`: system state is never suppressed |
| `SPEECH` | 80 | `speak`, `acknowledge` |
| `ATTENTION` | 60 | `attend` |
| `EXPRESSIVE` | 40 | `express` |
| `LOCOMOTION` | 30 | `move` |
| `IDLE` | 10 | `idle` |

**`P0`:** one intent per actuator at a time; a higher-priority intent preempts and the lower one is dropped, not queued.
**`V1`:** blending: express curiosity with the eyes *while* attending with the head, per-actuator rather than global.

---

## 6. Fallback chains

The mechanism that makes one soul run any body. Chains live in the SDK as data, are overridable per-soul, and are **resolved once at boot** against the manifest.

```yaml
# emet_sdk/chains/express.yaml
express.curiosity:
  mode: first                    # P0  first | all (RSV)
  rungs:
    - actuator: {role: head, axis: pitch}
      action: tilt
      params: {angle_deg: 12, speed: 0.4, hold_ms: 700}
    - actuator: {role: eyes}
      action: expression
      params: {preset: squint, hold_ms: 700}
    - actuator: {role: ambient, type: light}
      action: pulse
      params: {hue: 190, period_ms: 1200}
    - actuator: {voice: true}    # terminal rung, ALWAYS binds
      action: inflect
      params: {preset: rising, filler: ["hm?", "hmm."]}
```

**Resolution:** at boot, walk each chain top to bottom, bind the first rung whose actuator selector matches something in the manifest. Log the resolved binding table. It is the single most useful debugging artifact, printable with `emet explain`.

**When two parts fit one rung, the first declared wins it.** The parts are tried in the order the manifest's `capabilities` lists them, so of two lights that both declare the role `status`, the one listed first performs every rung `{role: status, type: light}`. The order of the parts decides which part performs an intent and never which rung binds: a rung binds when any part fits it.

Since 0.5 the engine does this against what the body's parts report: it starts every declared part whose type has a plugin category (a reserved type is listed for the self-model and nothing is built), resolves every chain once against the descriptors the parts return, prints the table in the boot log grouped by what performs each intent, and keeps it in the body's state file (§4.1). A part that will not start is bound past; a driver that is not installed stops the boot, naming the plugin. `--chains` on `emet-listen` and `emet-talk` lays an override file over the SDK's chains, as it does for `emet explain`.

**Validation:** the SDK **rejects** any chain whose final rung is not a voice rung. This is the mechanical enforcement of principle 2.

### 6.1 Voice actions: what the terminal rung actually does

The terminal-rung rule creates a question the rest of the spec does not answer: if
*every* chain ends in voice, what does `idle.doze` sound like on a bodiless robot?
Taken naively, a robot with no actuators would mutter to itself every twenty seconds.

The answer is that a voice rung must always **bind**; it need not always make a
sound. Six voice actions, all `P0`, in four kinds; the last column is what binds to
each on a body with nothing but a speaker:

| Action | What it does | Used by |
|---|---|---|
| `utter` / `inflect` / `tone` | Produces sound: speech, a filler, a system tone. | `speak`, `express.*`, `signal.booting`, `signal.listening`, `signal.muted` |
| `explain` | Says *why the body cannot comply*. | `move.approach`, `move.retreat` and `move.turn_to` on a body that cannot do them, `signal.offline`, `signal.unavailable`, `signal.error` |
| `backchannel` | The thinking-gap filler; binds and fires nothing until 1.0. | `acknowledge` |
| `silence` | Binds and produces nothing. | all `idle.*` and `attend.*`, `move.stop`, `move.wander`, `signal.thinking`, `signal.speaking` |

**`silence` is what makes principle 2 survive contact with the idle loop.** §11.1
requires the idle loop to be a silent no-op on a body with no actuators; without a
silent voice action that would have to be a special case in the engine. With one, it
is a data property of the chain, and the engine needs no idle-specific code at all.

**`explain` is principle 6 at the motor level.** Asked to come closer, a robot with no
wheels reaches the bottom of `move.approach` and says so: *"I cannot come to you. I
have no wheels."* The self-model (§7) already told the soul this in context; the
chain layer tells the same truth at the moment it becomes relevant. The two must never
disagree, which is why both are generated from the same manifest. Since 0.5 they are
one compilation: the self-model quotes, word for word, the line the `explain` rung
speaks, and a test holds every example body to it.

Consequence worth stating plainly: **a chain ending in `silence` is still a satisfied
intent.** The intent resolved, bound, and executed. Producing no sound is the correct
output, not a failure, and nothing downstream should treat it as one.

**As built, 0.5.** `emet_sdk.chains.VOICE_ACTIONS` names the six, and the validator rejects a voice rung naming anything else.

- `utter` says a sentence of the reply, which travels as a `speak` intent.
- `inflect` says the rung's next `filler`, in turn, in the reply's voice, at the place the tag stood: `[express.curiosity]` before a sentence is "hm?" before it, and "hmm." the next time.
- `tone` plays one of three presets the engine renders at the sink's rate: `rising_pair` (`signal.booting`), `soft_click` (`signal.listening`), `falling_pair` (`signal.muted`). They play only with a voice running. On a body that declares no echo cancellation, the endpointer does not take its own click for the start of speech.
- `explain` says `cannot_move` and `cannot_turn` in the self-model's words (§7); `offline` in the soul's `failed` line; `unavailable` in the engine's unavailable line, "The part of me that thinks has been switched off. My owner needs to choose another." (a default of `emet_engine.prompting`, until 0.6 gives the soul a line of its own); `error` by naming the parts that are not working.
- `backchannel` binds and fires nothing until the micro-model arrives with barge-in in 1.0.
- `silence` binds, makes no sound, and is recorded as satisfied.

Without a voice (`emet-listen` without `--speak`) the words and the tones have nowhere to go and are recorded as unvoiced; hardware rungs still act.

What 0.5 leaves for later, said here so nobody reads more into it. An `inflect` rung's `preset` rides on the action unread, as the speak `contour` does, until a voice can inflect. An `explain` does not silence what the model wrote after its tag: a model that ignores its prompt and writes `[move.approach] On my way.` on a speakerphone is heard ignoring it, after the truth. A hardware rung is one `apply()` of the chain's action on the part that won it; the choreographer that turns a move into a bounded `Twist` for the locomotion plugin and repeats `apply()` at 50 Hz arrives in 1.0, and no shipped motor driver exists before it.


**`RSV`, `mode: all`:** bind every matching rung so a well-equipped body tilts its head *and* squints *and* pulses. Needs per-actuator arbitration (5.3), so it waits.

**`V1`, learned chains:** the engine observes which expressions a body renders legibly (via camera self-view or user feedback) and reweights. Listed only to keep the chain format data-driven rather than code.

---

## 7. Self-model generation

At boot, the engine compiles the manifest into a natural-language self-description and injects it into the soul's system context. **`P0`, and the highest value-per-line feature in the spec.** It is also principle 6 made concrete: the robot tells the truth about its own body.

Deterministic template, not an LLM call:

```
YOUR BODY

You are a small wheeled robot, about the size of a coffee mug, sitting on a desk.
You can turn your head left and right, and tilt it up and down.
You have two round eyes that can change expression.
You can drive forward, back, and turn in place, slowly, at about walking pace
  for an ant.
You cannot see: you have no camera.
You have no arms and cannot pick anything up.
You are plugged into the wall, so you cannot go far.
You hear through a four-microphone array and can tell roughly which direction
  a voice came from.
```

Rules: state capabilities *and* their absence. Absences do more work than presences: they stop the robot from offering to do things it cannot do. Plain physical language, never component names. `scale` and `body.description` feed the phrasing.

**As built, 0.5.** `emet_engine.self_model` compiles it at boot, after the body's parts have started, from the manifest and what the parts reported: a part that failed to start is described as not working, and the treads' turning rate is the one the locomotion plugin reports after scrub, never the geometry's. The result is an `emet_sdk.types.SelfModel`: facts keyed by the part they describe (so `self_model_overrides` has something stable to key on later), and the `explain` rung's words per topic. What the bodiless body is told, word for word:

```
YOUR BODY
This is the body you are in right now, and all of it is true. Never offer to do anything it cannot do.
Your builder describes you like this: "A small grey speakerphone. No moving parts, no lights, no screen, just a microphone, a speaker, and whatever is listening through them."
You are small: you sit on a desk or a table.
You are plugged into the wall.
You hear through one microphone.
You cannot tell which direction a voice comes from.
You speak through a speaker.
You have no wheels and no legs, so you cannot move from where you are.
If someone asks you to come to them, the honest answer is "I cannot come to you. I have no wheels."
You have no head, so you cannot turn to look at anyone, nod, or shake your head.
If someone asks you to turn toward them, the honest answer is "I cannot turn toward you. I have no wheels and no head."
You have no arms and no hands, so you cannot pick anything up, point at anything, or hand anything over.
You have no eyes and no face, so nobody can see your expression. Your voice is all the expression you have.
You cannot see: you have no camera.
```

The two quoted answers are the `explain` rung's own lines for `cannot_move` and `cannot_turn` (§6.1), so the prompt and the chain layer say the same words. A declared camera is described as present and unusable ("nothing it sees reaches you yet"), because nothing in 0.x passes a frame to the model; a declared `manipulator`, a type reserved for `V1`, likewise.

**`RSV`:** a `self_model_overrides` block in the soul bundle so a character describes its own body in its own voice.
**`V1`:** proprioceptive updates mid-session. "My left wheel isn't responding" enters context when a driver faults, and the character can *mention* it.

### 7.1 Biped classification, decided

Wheels and treads resolve to motion from declared axes. A biped does not: it is a
balance-control problem: gait generator, state estimator, IMU feedback: that no manifest
resolves. The open question was whether that forces `kinematics` to be a closed enum.

**Decision: `kinematics` is an open enum, and locomotion is a plugin category.** Build the
doorframe now; walk through it later.

Three consequences, all cheap today and all already reflected above:

1. **`kinematics` accepts unknown values.** The validator asks "is this a string that
   resolves to an installed locomotion plugin?", not "is this on the list?" (§4.3).
2. **The `drive` block carries an `RSV` `legs` sub-structure** (§4.2): count, DoF per leg,
   gait, balance strategy. Present in the schema, ignored by the engine, exactly like the
   drift and consolidation fields. When a legged plugin arrives, no existing manifest changes.
3. **Locomotion is a plugin category** (§12.1). `differential` and `tracked` are the first
   two locomotion plugins, not hardwired engine logic. This is the actual doorframe: the
   engine asks a plugin how to move rather than knowing how to move.

The schema work is near-free. The biped itself is not, and the cheap schema decision must
not disguise that.

#### The assumption that makes it tractable: static walking

A tall biped is an inverted pendulum: falling over at all times, catching itself
continuously, requiring fast sensing and control on a hard real-time loop. That is the
research-project version, and Emet is not going to ship it.

**Emet's first-party biped target is deliberately the easy case: short legs, a low centre
of mass, and large feet.** What actually buys the simplification is precise, and worth
stating correctly rather than by slogan:

- **Large feet enlarge the support polygon**, so the centre of mass can stay above it
  throughout the gait. This is the condition for **static walking**: shift weight fully
  onto one foot, move the other, never enter a falling phase.
- **A low centre of mass makes disturbances forgiving.** Height is not itself
  disqualifying, but a tall body converts a small perturbation into a large moment and
  leaves less time to react, which is what forces fast control.
- **Slow, deliberate motion** keeps the gait quasi-static, so inertial effects stay
  negligible and no state estimator is needed.

Together these remove the dynamic balance controller and the high-rate state estimation.
They do not remove leg inverse kinematics, foot trajectory planning, servo coordination,
or a chassis stiff enough not to sag, so this is **weeks of work, not a weekend**. The
honest contrast is weeks against a multi-year control problem, and it is decided by the
*body*, not the software.

It reads as a small character walking deliberately rather than a human running. That is the
entire requirement.

`legs.gait: static` and `legs.balance: none` are therefore the defaults, and `dynamic` /
`imu_feedback` exist in the schema to keep the door open for someone else's harder robot.

**Recorded:** the biped body is designed around the walking model, not the other way around.
Whichever release ships legs inherits this constraint.

---

## 8. Soul Bundle

A portable directory. Moving it to a different body is the flagship demo: same memories, same personality, new form, and it notices.

```
emet.emet/                       # the reference soul; others: hugr.emet, neuma.emet
  soul.yaml           # P0  identity, persona, voice, behavior config
  memory.db           # P0  SQLite, see §9
  motion/
    default.pack.yaml # P0  recorded clips, see §10
  voice/              # RSV  bundled TTS model, or a reference
  wake/
    lexicon.dict      # RSV  pronunciation for this soul's wake phrase, for
                      #      engines that need one. Engine-neutral: a trained
                      #      model may sit here instead.
  bundle.lock         # P0  engine version, schema version, checksum
```

### 8.1 `soul.yaml`

```yaml
bundle_version: "0.1"

identity:
  name: "Emet"                   # P0  what it is called. Free text, any name.
  wake_word: "hey emet"          # P0  the phrase that wakes it. Free text.
                                 #     Whether a body can hear it depends on the
                                 #     wake engine it installs (§14), which this
                                 #     document does not know about.
                                 #     Deliberately separate from `name`, see 8.1.1.
  line: emet                     # P0  emet | hugr | neuma | custom  (soul line, §1.2)
  pronouns: "it/its"             # P0
  author: "The Emet Authors"     # P0  free text; a handle, a name, anything
  created: "2026-08-08"          # P0
  license: null                  # RSV  for the community soul registry

voice:                           # P0  how it sounds, whichever voice speaks
  rate: 1.0                      # P0  a multiplier on speaking speed; a persona
                                 #     trait like patience_ms, honoured by every
                                 #     shipped voice. Which voice is models.tts.
  pitch_shift_semitones: 0       # RSV no shipped voice honours it yet
                                 #     (engine and model, the pre-seam fields,
                                 #     are accepted for older bundles and ignored)

persona:
  summary: >                     # P0  the seed a human writes
    Earnest and plain-spoken. Deeply curious, honest to a fault, and a
    little too eager to tell you a true thing it just learned.
  system_prompt: |               # P0  compiled from summary, or hand-written
    ...
  traits:                        # P0  numeric knobs the engine actually reads
    warmth: 0.7
    humor: 0.4
    verbosity: 0.4
    curiosity: 0.9
    formality: 0.3
  drift:                         # RSV  see §11
    enabled: false
    rate: 0.0
    locked_traits: []
  lines:                         # P0  its own words when the model has none
    declined: "..."              #     the provider refused the request
    failed: "..."                #     the network or the provider broke mid-turn
    nothing_heard: null          #     the name, then no words; null stays quiet

interaction:
  patience_ms: 900               # P0  silence threshold before responding
  extend_on_incomplete: true     # P0  one extra window on a trailing clause,
                                 #     judged on the transcript (§13)
  barge_in: true                 # P0  requires audio.input.aec != none
  backchannel: true              # P0  local micro-model filler
  greeting:
    on_recognized: true          # P0
    on_unknown: true             # P0

idle:                            # P0 (minimal), V1 (full)
  enabled: true
  interval_s: [20, 90]
  weights: {settle: 0.4, look_around: 0.4, fidget: 0.2}
  proactivity: 0.0               # RSV  0.0 = never initiates. See §11.

memory:
  personalization: true          # P0  master toggle, Gemini-style
  cross_person_disclosure: true  # P0  see §9.3
  consolidation: nightly         # RSV  nightly | off
  retention_days: 0              # P0   0 = forever

models:                          # P0  BYOK
  chat:  {provider: openai,   model: "...", key_env: "EMET_OPENAI_KEY"}
                                 #     names an installed emet.llm plugin (§12.4)
  stt:   {provider: deepgram, model: "...", key_env: "EMET_DEEPGRAM_KEY"}
                                 #     names an installed emet.stt plugin (§12.3).
  tts:   {provider: piper, model: "en_US-ljspeech-medium"}
                                 #     names an installed emet.tts plugin (§12.5);
                                 #     model is the voice. All three resolved at
                                 #     boot; a body may take any over with its
                                 #     own models block.
  micro: {provider: local, model: "qwen3-0.6b-q4"}   # backchannel only, RSV
```

#### 8.1.1 Why `name` and `wake_word` are separate fields

An earlier draft split them because P0 could only hear a fixed set of pretrained names, so a soul called "Barnaby" would have been silently unwakeable. That constraint is gone: wake is an open plugin category and the shipped default is a phonetic spotter, which takes any phrase and a pronunciation. `wake_word` is free text.

The fields stay separate for a better reason. **A name is chosen for meaning; a wake phrase has to survive a room.** They optimise against each other:

- **`name`** is what the robot is. It appears in the persona, the greeting, and the docs, and it should be whatever you want.
- **`wake_word`** is an acoustic target. It wants three or more syllables, an uncommon shape, and enough distinctiveness that ordinary conversation does not trip it. Two-syllable names are measurably worse at this, which is why nearly every shipped wake phrase in the industry is "hey *something*".

So a soul is called Barnaby and wakes on "hey barnaby", and both fields got to be right. A household that finds the phrase trips too often changes one field without renaming the robot.

The persona can still be told about the gap when there is one: *"Your name is Barnaby, but people have to say 'hey barnaby' to get your attention, and you find the formality a little undignified."* Principle 6 applies whether the constraint is a licence or a microphone.

Whether a particular body can hear a particular phrase is not knowable from these documents, because it depends on which engine that body installs. It is answered at boot against a live `WakeDescriptor`. A validator that answered it here would make the same soul valid on one machine and invalid on another.

### 8.2 The soul line field

`identity.line` names which reference personality a bundle derives from (§1.2). It is metadata only. The engine does not branch on it. It lets the community registry group and filter souls, and it lets docs say "based on Hugr" meaningfully. Custom souls set `line: custom`.

### 8.3 Portability contract

A bundle is valid on any body. The engine **must not** write body-specific state into the bundle: no joint trims, no calibration, no device paths. Those live in `body.yaml`. If you ever want to store a servo offset in the soul, the abstraction has sprung a leak.

`bundle.lock` records the engine version that last wrote it. Loading a bundle written by a newer engine is a hard error; older is migrated forward on load, with a backup left beside it.

---

## 9. Memory schema

SQLite, one file, plainly readable. **Transparency is the actual privacy defense**, and it is principle 6: a soul named "truth" must keep readable records. The toggle is paperwork; a parent opening the file and reading it is real.

**Do not let this stand in for the whole privacy story.** A readable `memory.db` describes what Emet *retained*; it says nothing about what *left the house*. In P0 every utterance goes to a third-party STT provider and a third-party LLM provider (§14), and for most owners that is the larger fact. The cloud split is declared honestly here in the spec; the obligation is to declare it just as plainly at setup, where a non-technical owner will actually encounter it.

### 9.1 Tables (`P0`)

```sql
CREATE TABLE people (
  id              TEXT PRIMARY KEY,
  display_name    TEXT NOT NULL,
  pronouns        TEXT,
  voiceprint      BLOB,            -- speaker-ID embedding
  enrolled_at     TEXT NOT NULL,
  last_seen_at    TEXT,
  profile         TEXT,            -- JSON, consolidated facts (RSV: rewritten nightly)
  is_owner        INTEGER DEFAULT 0
);

CREATE TABLE memories (
  id                TEXT PRIMARY KEY,
  created_at        TEXT NOT NULL,
  episode_id        TEXT REFERENCES episodes(id),

  source_person_id  TEXT REFERENCES people(id),   -- who said it
  subject_person_id TEXT REFERENCES people(id),   -- who it is ABOUT
                                                  -- NULL = about the world
                                                  -- '@self' = about the robot

  content           TEXT NOT NULL,                -- one fact, plain language
  kind              TEXT NOT NULL,   -- fact | event | preference | promise
                                     -- | feeling | self
  sensitivity       INTEGER NOT NULL DEFAULT 1,   -- §9.2
  confidence        REAL DEFAULT 1.0,
  salience          REAL DEFAULT 0.5,             -- decays; drives recall
  last_recalled_at  TEXT,
  superseded_by     TEXT REFERENCES memories(id)  -- never UPDATE, always supersede
);

CREATE TABLE episodes (
  id            TEXT PRIMARY KEY,
  started_at    TEXT NOT NULL,
  ended_at      TEXT,
  participants  TEXT,      -- JSON array of person ids
  summary       TEXT,      -- RSV: written by nightly consolidation
  transcript    TEXT       -- RSV: retention_days applies here first
);

CREATE INDEX idx_mem_subject ON memories(subject_person_id, salience DESC);
CREATE INDEX idx_mem_source  ON memories(source_person_id);
```

**Never `UPDATE` a memory.** Supersede it. You want the history of what the robot believed, for consolidation quality and because "why does it think that?" is a question users will ask, and a truth-named product should be able to answer.

### 9.2 Sensitivity levels

| Level | Name | Engine behavior |
|---|---|---|
| 0 | `open` | Freely recalled with anyone present. |
| 1 | `personal` | Recalled when the subject is present. With others, gated on `cross_person_disclosure`. Default. |
| 2 | `private` | Recalled **only** when the source person is the sole participant. Mechanically enforced. |
| 3 | `sealed` | Never enters a prompt. Retained solely for user inspection and export. |

**The split that makes "alive, not a servant" workable:** levels 2 and 3 are enforced in the retrieval query: the soul never sees them, so it cannot leak them regardless of what it is talked into. Levels 0 and 1 are left to the character's judgment. Hard floor on the catastrophic cases; personality everywhere above it.

`P0`: the soul assigns sensitivity at write time via a tool call, defaulting to 1. `RSV`: consolidation re-scores overnight with a larger model.

### 9.3 The disclosure toggle

`cross_person_disclosure: true`: the robot may tell one person something it learned about another (level-0 and level-1 memories). This is the default because it is what a companion who *cared* would do, and it is the line between a companion and an appliance. Set `false` and level-1 becomes source-locked, matching personal-assistant expectations.

**`P0` requirements:** surfaced during setup in plain language, not buried; `emet memory export` produces readable JSON; `emet memory forget <id>` is honored immediately.

---

## 10. Motion packs

Tier 1 (declarative kinematics) and tier 3 (recorded clips) are `P0`. Tier 2 (user Python intent handlers) is `V1`, but the interface is shaped for it now.

```yaml
pack_version: "0.1"
name: "scout default"
requires:
  - {role: head, joints: [pan, tilt]}
clips:
  curious_tilt:
    intent: express.curiosity
    easing: ease_in_out
    keyframes:
      - {t_ms: 0,    joints: {pan: 0,  tilt: 0}}
      - {t_ms: 300,  joints: {pan: -8, tilt: 12}}
      - {t_ms: 1000, joints: {pan: -8, tilt: 12}}
      - {t_ms: 1400, joints: {pan: 0,  tilt: 0}}
```

`requires` is matched against the manifest; a pack whose requirements are unmet is skipped and the chain falls through to the next rung. Recording is `emet teach curious_tilt`: relax the servos, let the builder pose the robot, capture keyframes on a keypress. No code, no math, works on bodies you have never seen.

**`V1`, cloud motion generation:** POST the manifest plus `body.description` to a large model, receive a full pack keyed by intent, cache locally forever. How a builder with a tentacle gets expressive motion without writing a line. Depends on nothing in the schema changing, which is why the pack format is declarative data.

---

## 11. Idle, proactivity, and drift

### 11.1 Idle and proactivity

The subsystem that decides whether this is a character or a smart speaker in a costume. Architecturally a **separate loop** from conversation, at low priority.

**`P0`, idle only.** A timer fires on `idle.interval_s`, samples `idle.weights`, emits an `idle` intent. Preempted by anything. On a body with no actuators it is a silent no-op (verify it is silently correct, not crashing).

**`P0`, reactive attention.** This falls short of proactivity while reading as aliveness cheaply: a voice detected in the room with no wake word still triggers `attend`. The robot looks over when you speak near it. Local, cheap, large effect.

**`RSV`, `proactivity` scalar.** Reserved in `soul.yaml`, ignored in P0.

**`V1`, genuine initiation.** The robot starts conversations: a person recognized after an absence, an unresolved thread from a prior episode, a `promise`-kind memory coming due. Needs a salience pass over memory, a social-appropriateness model, and a *very* conservative rate limiter. Highest-risk feature in the product: a companion that talks unprompted is either magical or intolerable, and the difference is mostly frequency. Do not attempt before the conversation loop is boring and solid.

### 11.2 Drift

**`RSV` in schema, `V1` in behaviour.** Fields exist so nothing migrates later.

Constraint fixed now: drift must be **auditable and reversible.** Store trait deltas in a separate append-only table keyed to the episode that caused each change; never mutate `soul.yaml`. A user must see why their robot became quieter and be able to revert. Drift that silently rewrites the persona is unshippable.

---

## 12. Plugin interface

The public contract. Breaking it is a major version bump.

```python
from emet_sdk import ActuatorPlugin, CapabilityDescriptor, Action

class PCA9685Servos(ActuatorPlugin):
    capability_type = "joint_group"

    def describe(self) -> CapabilityDescriptor:
        """Report what this instance can actually do, post-init.
        The engine binds fallback chains against this, not the YAML."""

    async def apply(self, action: Action) -> None:
        """Execute. Must return promptly; long moves are driven by
        repeated apply() calls from the choreographer at 50Hz."""

    async def home(self) -> None: ...
    async def shutdown(self) -> None:
        """Called on SIGTERM and on fault. Must leave hardware safe."""

    def health(self) -> Health:
        """RSV. Polled; feeds proprioceptive self-model updates."""
```

Sensors invert the flow: `SensorPlugin.poll()` returns typed readings the engine consumes; sensors never emit intents.

### 12.1 Locomotion plugins

Locomotion is its own plugin category, for the reason given in §7.1: the engine must not
contain "how to move" logic. It asks.

```python
class DifferentialDrive(LocomotionPlugin):
    kinematics = "differential"        # the string matched against drive.kinematics

    def describe(self) -> LocomotionDescriptor:
        """Degrees of freedom, achievable velocity envelope, whether the body
        can turn in place, whether it can move and turn simultaneously."""

    async def command(self, twist: Twist) -> None:
        """Accept a desired linear/angular velocity. The plugin owns everything
        below this line: wheel math, gait phase, balance, whatever it takes."""

    async def stop(self, hard: bool = False) -> None: ...
```

The engine emits `move` intents; the choreographer converts them to a `Twist`; the
locomotion plugin decides what that means for its body. Wheels solve it with arithmetic.
Treads solve it with the same arithmetic and different slip assumptions. A legged plugin
solves it with a gait generator, and the engine above it does not know or care.

**`P0`:** `emet_hal.differential` and `emet_hal.tracked` ship built in.
**Later:** `omni`, `ackermann`, `legged`: new packages, no schema change, no engine change.

`describe()` matters more here than for actuators: a body that cannot turn in place needs a
different `move.turn_to` realization than one that can, and the self-model (§7) needs to say
so honestly.

**`P0`:** plugins are ordinary Python packages, trusted, in-process. Discovery via entry points.
**`V1`:** a curated registry, signing, then sandboxing. With an open engine the primary defense is provenance and review rather than isolation. Necessary before accepting third-party plugins from strangers at volume; unnecessary while users are people who already trust you.

**Capability tiers (from earlier decision):**
- **Tier 1, declarative** (`P0`): wheels, treads, pan/tilt joints. No user code.
- **Tier 3, recorded** (`P0`): `emet teach`. No user code.
- **Tier 2, user Python** (`V1`): custom intent handlers for exotic bodies, behind the sandbox.

### 12.2 Wake and audio plugins

Nine entry-point groups in total. Three are built from a manifest capability
(`emet.actuators`, `emet.sensors`, `emet.locomotion`). Three are built from the
manifest's `audio` block (`emet.wake`, `emet.audio`, `emet.audio_out`), because
the hardware floor already guarantees a microphone and a speaker, so there is no
capability to declare, only a choice of what runs on them. The seventh, eighth
and ninth, `emet.stt`, `emet.llm` and `emet.tts`, are built from the soul's
`models` block and the body's together (§12.3 to §12.5).

```python
class PocketSphinxWake(WakePlugin):
    engine = "pocketsphinx"            # the string matched against audio.wake.engine

    def __init__(self, config, phrase):
        """The `audio.wake` block from the body and `identity.wake_word` from
        the soul. The one place a soul-declared value reaches a plugin
        constructor. Principle 1 holds: the soul says which name it
        answers to, never which engine hears it or on what device."""

    def describe(self) -> WakeDescriptor:
        """Which phrases this instance actually loaded, and the sample rate and
        frame size it needs. Boot fails if the soul's phrase is not among them:
        a robot that never answers to its name has nothing to degrade to."""

    async def process(self, frame: bytes) -> WakeEvent | None:
        """One frame in, an event out if the phrase was heard. Must return
        promptly; this runs on every frame of the capture path."""
```

**The detector states the audio format and the source conforms to it.** The
reverse silently feeds 48 kHz audio to a 16 kHz model and the robot stops
hearing without an error.

**What a detector learns about a room, it keeps.** A plugin built from the body (the
wake engine, a capability's driver, a drive's locomotion plugin) may return params
from `carry_over()` before it is shut down, and the engine keeps them in the body's
state file (§4.1) and hands them back through `params` at the next boot on the same
body. Providers belong to the soul and are not asked. The shipped engine returns its adapted cepstral mean, so a body boots as
sensitive as its last run ended, without anybody copying a number into a manifest.

`emet.audio` sources and `emet.audio_out` sinks are not `Plugin` subclasses.
They satisfy the `AudioSource` and `AudioSink` protocols in `emet_sdk.types`
and are built as `cls(config, fmt)` from `audio.input` or `audio.output`. Audio
is *pulled* from a source and *pushed* to a sink, which is why they are two
groups and not one: `wav` means a recording to replay in the first and a file to
write in the second.

**Why wake is a category and not a dependency.** Picovoice disabled every free
Porcupine access key on 30 June 2026. Anything that had wired one detector in
directly stopped waking that day, and its owner could not fix it. Behind the
seam, the fix is one line of a manifest.

**Voice activity detection is deliberately not a category.** One real answer,
permissively licensed, and its output feeds turn-taking (§13), which is
personality rather than hardware. Adding a category later is a minor version
bump; removing one is major.

### 12.3 Speech recognition plugins

`emet.stt` is the seventh group, the first whose name comes from the soul, and
the first to have existed before anything real implemented it: the mock
shipped, then Deepgram, through the same seam.

```python
class DeepgramTranscriber(TranscriberPlugin):
    provider = "deepgram"              # the string matched against models.stt.provider

    def __init__(self, config, fmt):
        """The merged provider reference (provider, model, key_env, params)
        and the audio format the wake engine already fixed. The key itself is
        never in the config: read the environment variable `key_env` names,
        in start(), and report unhealthy naming it when it is absent."""

    def describe(self) -> TranscriberDescriptor:
        """The model that answered, whether partials will arrive, and the
        rate this instance will actually run at. Boot refuses a rate other
        than the wake engine's: one microphone feeds both."""

    async def feed(self, frame: bytes) -> Transcript | None:
        """One frame in; the newest partial out if the text so far changed.
        Every partial carries the whole utterance heard so far."""

    async def finish(self) -> Transcript:
        """The turn ended. Flush and return the final, empty if need be."""
```

**Who chooses, and why it is the soul.** `models.stt` on the soul names the
provider, the model, and the environment variable holding the key. Keys are the
owner's (BYOK) and travel with the soul, and a cloud account is not hardware, so
principle 1 holds. The body may take the choice over with its own
`models.stt.provider`, carrying its own `model` and `key_env`: a test rig
running `mock`, or an owner whose key is for a different vendor than the soul's
author had. The override is whole or nothing, because a provider from one
document with a model and a key from the other is a broken reference. Whichever
provider runs, the body's `models.stt.params` ride along untouched: an endpoint,
a timeout, tuning for this deployment. `emet_sdk.models.model_selection` is the
rule in code, one rule for every stage, and the engine uses it rather than
restating it.

A soul's provider is never checked against what is installed. A soul is valid
on every machine or on none, and a validator that asked would make the same
bundle valid on one laptop and invalid on the next. A body's `models.stt.provider`
is checked, and fails as `missing_plugin` like `audio.wake.engine`. Whether the
soul's provider is present is answered at boot, the way `identity.wake_word` is
answered against a live `WakeDescriptor`.

**There is no default provider.** The other audio defaults name the hardware
floor, which every body has. Nobody can be assumed to hold a speech recognition
account, so an absent provider means no transcription, and asking for it anyway
(`emet-listen --transcribe`) is an error that names the field to set. Choosing a
vendor quietly would spend somebody's credits without asking.

**Why a category, before any provider existed.** The same reason wake is one,
arrived at in advance rather than after a shutdown. A vendor's client library
is the easiest possible thing to build a release around, and there are credits
enough at one of them to do so without noticing. The seam was built first so
that the first real call was made through it. Behind the seam, the provider is
one line of a soul; in front of it, it would have been the shape of the engine.
The shipped Deepgram plugin speaks the wire protocol directly and depends on a
WebSocket client alone, for the same reason: a vendor SDK is the vendor's shape
arriving by another door.

**Streaming is the contract; batch is the degenerate case.** Frames go in as
they are captured. A streaming provider answers with partials while the person
is still talking, each carrying the whole text so far, so a live caption
replaces its line rather than splicing fragments and a retracted word leaves
nothing behind. `finish()` returns the final. A batch provider returns nothing
from `feed()` and does its work in `finish()`, and the engine cannot tell the
two apart except by latency and by `describe().streaming`.

**The transcriber hears everything after the wake**, lead-in silence included,
rather than only what the energy detector marked as speech. A quiet speaker the
detector missed is still transcribed. A false wake costs a provider a few
seconds of silence, which is the cheaper mistake.

**It also hears what came just before the wake.** A detector fires a moment
after the phrase ends, and a person who says "hey emet, what time is it" in one
breath has started the question inside that moment. The wake engine reports how
late it fired (`WakeEvent.lag_ms`), and the engine hands the transcriber that
much of the audio before the wake, with the phrase itself written as silence.
Where the wake engine says the phrase ended can be early, with the last vowel
of the name still sounding. When that sound falls 20 dB before anything new
starts, it is written as silence too. A rise of 6 dB in level counts as
something new, and so does a rise of 6 dB in the first difference (each sample
less the one before, which weights high frequencies up) once the sound has
fallen 6 dB below where the handover started: an "s" said straight on from
"emet" shows the second after the vowel has faded, when its level does not, and
the "m" of "emet" opening into its vowel can show it before anything has. In
one of ten one-breath "hey emet, what's two plus two" recorded on the reference
body, 80 ms of "emet" in front of "what's" cost that word on all three replays
at that cut (laptop, 2026-10-01 and 02).
While the energy detector has not seen speech start, the endpointer can also
see the words so far, so an answer said entirely inside the listening click's
deaf window, or before the wake fired, ends the turn one patience later rather
than after the whole lead-in.

**Format.** The wake engine fixed the audio format before the transcriber was
built, and one microphone feeds both, so the transcriber receives the format
rather than stating one, and reports in `describe()` the rate it will actually
run at. The engine refuses a mismatch before it opens the microphone. A
recogniser hearing 16 kHz speech at 8 kHz does not fail; it produces nonsense.

### 12.4 Language model plugins

`emet.llm` is the eighth group, chosen the way `emet.stt` is chosen, and built
the same way: the contract and a mock first, then two vendors in one batch,
because a seam with one implementation is untested as a seam.

```python
class AnthropicLanguageModel(LanguageModelPlugin):
    provider = "anthropic"             # the string matched against models.chat.provider

    def __init__(self, config):
        """The merged provider reference: provider, model, key_env, params.
        No audio format: a language model never hears the microphone."""

    def describe(self) -> LanguageModelDescriptor:
        """The model this instance will ask for, whether text streams, whether
        tools are honoured, and whether the key and the network were there
        at start()."""

    async def reply(self, prompt: Prompt) -> AsyncIterator[ReplyEvent]:
        """Text as TextDeltas, a ToolCall per completed call, and one
        ReplyDone last, on success and on failure alike."""
```

**What the model is handed, and what it is not.** A `Prompt`: a `system`
string the engine assembled, the recent `messages`, and vendor-neutral
`tools`. The persona is the engine's to write into `system`; the self-model
(§7) and the memories the sensitivity floor lets through (§9.2) join it there
in their releases, and the seam does not change when they do. The body enters
the prompt through the self-model, never through a provider: a language model
plugin knows nothing about the robot it speaks for, which is what lets one
soul run on any body with any vendor.

**Streaming is the contract.** A reply is spoken, and a person waits from the
end of their sentence to the first word of the answer, so `reply()` is an
async iterator and the first `TextDelta` is the number that matters. The
engine measures it (`llm first` in `emet-listen --stats`) beside the wait for
the whole reply. A provider that cannot stream sends one delta and says
`streaming: false`.

**Tools are how side effects leave the model.** What is said comes back as
text. What is *done*, a memory written with its sensitivity (§9.2), a fact
looked up, comes back as a `ToolCall`, and the engine answers it with a `tool`
message and asks again. The vocabulary of tools is the engine's; the plugin
translates each `ToolSpec` to its vendor's shape and back.

**Expressive intents leave the model as tags in the text.** Decided with the
conversation loop. A tool round trip ends the text, so an intent that should
land on a sentence (§5) cannot travel as a call without stopping the speech it
belongs to; a tag in the text stream arrives with the words around it, at the
place the model put it. The form is the intent's dotted name in square
brackets, `[express.curiosity]`, anywhere in the reply. The engine lifts every
bracketed token out of the stream before the words reach the voice, so a tag
is never spoken (and neither is a stage direction a model writes despite the
prompt); tokens that name an intent in the closed vocabulary are reported,
the rest are dropped. Since 0.5 the prompt asks for tags, offering only the
ones this body acts on: every `express` tag, since its chain always ends in a
filler, and `attend` and `move` tags where a part performs them. A reported
intent is performed through its binding: a filler is queued with the
sentences, so it is heard before the sentence its tag opened, and a hardware
rung acts when the model writes the tag, ahead of the words, until the
choreographer (1.0) can time a gesture to them. A printed reply
(`emet-listen --reply`) has its tags lifted and performed the same way. Reserved kinds, and `signal` and `speak`, which are the
engine's own (§5.1), are dropped rather than reported.

**Stop reasons are the seam's, in five words.** `end`, `tool`, `length`,
`refusal`, `error`. A vendor's own names map onto them and anything new maps
to `end`, so a vendor adding a reason does not break a robot. `refusal` is
real: a provider's classifier may decline a request the person made in good
faith, and the robot should say that it will not answer rather than say
nothing. `error` carries the text so far, so a dropped connection mid-sentence
loses the rest of the sentence and not the turn.

Since 0.5.7 each stop that is no answer has its own line, held as one table
in `emet_engine/failures.py`, and the engine tells them apart by what the
plugin reports, never by the words of its message. A `length` stop with no
text is a reply that spent its token cap before the first word, which a
reasoning model does when it thinks past the cap: the robot says the failed
line and the console names the cap. After an `error` stop the engine reads
the plugin's `health()`, whose `faults` the plugin sets from the vendor's
response: `model_unavailable`, a model the vendor has retired or does not
know, and `out_of_credit`, an account that cannot pay, each get a line of
their own. Any other `error` is the network or the server, and only that
one performs `signal.offline`.

**No vendor SDK.** Both shipped plugins speak JSON over HTTPS and read
Server-Sent Events through one small HTTP client, for the reason given in
§12.3: a vendor SDK is the vendor's shape arriving by another door. The
OpenAI plugin speaks Chat Completions rather than the vendor's newer surface
because Chat Completions is what every other server speaks too: a local model,
a gateway, a company proxy. `params.url` points it at any of them, which is how
the offline mode reserved in §14 arrives as a manifest line.

**What fails loudly, and where.** `start()` reads the key from the variable
the soul names and refuses to report healthy without one; then one cheap
request to the vendor's models endpoint, so a rejected key, an unreachable
network or a model the vendor no longer serves is known at boot. The engine
refuses to run a robot whose model cannot start, in the terms the owner can
act on: no key, a rejected key, no network, a local server that does not
answer.

**A model that cannot answer boots all the same** (since 0.5.7). When the
only chat model is one the vendor has retired or does not know, its health
names the fault `model_unavailable`, and the robot boots rather than
refusing: a headless robot that refused to boot would tell nobody why. The
boot prints why, and each wake gets one spoken line, "The part of me that
thinks has been switched off. My owner needs to choose another.", through
`signal.unavailable`, with nothing sent to the transcriber or the model.
The line comes when the person stops speaking, at the end of that wake's
turn. A model the vendor stops serving during a run turns the robot the
same way from that turn on. An unknown id, a typo or a key without access
to the model, is treated as a retired one.

### 12.5 Speech synthesis plugins

`emet.tts` is the ninth group, chosen the way the other two are chosen, and
built the same way: the contract and a mock first, then the local voice, then
one cloud voice, because a seam with one implementation is untested as a seam
and a cloud voice is the implementation most likely to pull the engine out of
true.

```python
class PiperVoice(VoicePlugin):
    provider = "piper"                 # the string matched against models.tts.provider

    def __init__(self, config, voice):
        """The merged provider reference (provider, model, key_env, params)
        and the soul's `voice` block. `model` is the voice: a Piper model
        name, a vendor's voice id. `voice.rate` is how fast the soul speaks,
        a persona trait, and the one field every plugin honours."""

    def describe(self) -> VoiceDescriptor:
        """The voice this instance loaded, the sample rate its audio arrives
        at, whether chunks arrive before the sentence is done, and whether
        the model, the key or the library was there at start()."""

    async def speak(self, text: str) -> AsyncIterator[bytes]:
        """One sentence in; mono int16 chunks at describe().sample_rate out,
        in order. A failure raises PluginError after the audio so far, and
        the engine loses that sentence, not the turn."""
```

**Local by default, and why.** §14 has always placed synthesis locally: it
is the stage that costs the most per turn in the cloud, and the one a robot in
a home should manage with the network down. The shipped default is Piper, a
small neural voice on ONNX Runtime that a Raspberry Pi 5 runs in a tenth of
real time. Its current packaging, `piper-tts` 1.8.0 (PyPI, 2026-09-04), ships
one `cp39-abi3` wheel per platform, aarch64 Linux included, so the Pi needs no
compiler; it is GPL-3.0-or-later, because espeak-ng is compiled into it. Emet
imports it through the optional extra `emet-providers[piper]` and never bundles
it, so a body without the extra carries no GPL code, and `CITATIONS.md` records
the terms. A cloud voice is a line of a soul: the shipped one is Deepgram's
Aura over `POST /v1/speak`, raw linear16 streamed back at a rate the body
chooses, one request per sentence, at $0.030 per thousand characters (pricing
page, 2026-09-15). Deepgram's newer Flux TTS speaks a different protocol
(`/v2/speak`, raw audio over WebSocket only, its own turn and interrupt
messages) and is in the deferred register.

**Voices are files, and their licences vary.** A Piper voice is a model and a
config the owner downloads once; the plugin looks in `params.path`,
`params.voices_dir`, `~/.local/share/emet/voices` and `/etc/emet/voices`, and
when it finds nothing it names the command that fixes it rather than fetching
sixty megabytes because a soul asked. Each voice on Hugging Face carries its
own model card. The reference soul names `en_US-ljspeech-medium` because LJ
Speech is public domain; the earlier reference voice, Amy, is fine-tuned from
the Blizzard 2013 Lessac corpus, whose licence forbids use in voice synthesis
products (read 2026-09-15), and a shipped default cannot rest on that.

**Sentences, and why the reply streams.** A voice given one word at a time
loses the sentence's melody; a voice given the whole reply cannot start until
the model has stopped, which on the reference body is two seconds of silence.
So the engine watches the reply's text deltas for sentence ends, hands each
complete sentence to the voice at once, and plays its audio while the model is
still writing the next. Synthesis of sentence two overlaps playback of
sentence one; the voice is asked for one sentence at a time so that any
provider, streaming or not, fits. `emet-listen --stats` reports `voice first`
and `voice done`: the wait from the final transcript to the first sound at the
speaker, measured where a person hears it, and to the last.

**The voice states the rate, the speaker conforms.** The wake rule (§12.2)
run the other way. A local model produces one sample rate and only one, and
the engine opens the sink at whatever the voice reports (22050 Hz for a Piper
medium voice, 24000 Hz for Aura by default) rather than resampling in
between, which would be a second place for audio to go quietly wrong. The
sink is the side that can convert, through the card's `plug` layer.

**A sentence lost is a sentence lost.** A voice that fails on one sentence
raises; the engine logs it, counts it, prints it, and goes on with the next.
The text was still printed, and a robot that skipped a sentence is still a
robot that answered.

---

## 13. Turn-taking

Four decisions, defaults chosen. All `P0`. Turn-taking is what separates charming from infuriating, and no personality prompting fixes it.

1. **Endpoint:** silence threshold, default `patience_ms: 900`, exposed as a persona trait so a thoughtful soul (Neuma) waits longer than an eager one (Hugr).
2. **Barge-in:** on. Speech during playback stops audio *mid-word* and starts listening. Requires mic-array AEC.
3. **Thinking gap:** local micro-model backchannel within 300ms, so a sound arrives before the cloud answer.
4. **Trailing clause:** if the transcript looks incomplete, extend the silence window once (`extend_on_incomplete`). Cheap heuristic, big perceived-intelligence payoff. Since 0.4: judged on the words so far at the moment silence runs out the patience, by `emet_engine.turn.looks_incomplete`, which reads a last word no sentence ends on ("where are my", "and then"), a trailing comma, or a clause with no end mark from a provider that has been supplying them. One extra window per turn; speech resuming inside it returns the turn to plain patience. Off without a transcriber, whatever the soul says.

**When the model has no words, the soul does.** A provider that declines, a network that breaks mid-reply, a name heard with nothing after it: each gets a line from `persona.lines` (§8.1), spoken in the robot's own voice, so it fails loudly and in character rather than in silence. The engine has plain defaults for the first two and stays quiet on the third unless the soul says otherwise. Since 0.5 a provider whose words or reply did not arrive is also `signal.offline`, whose voice rung explains in the soul's `failed` line, so on a body with nothing else to show it the line is said once; where a status light shows it, the light pulses and the line is still said. Since 0.5.7 that signal is for a network or a server that failed and nothing else (§12.4's stop reasons), and `emet-listen --speak` says each line as `emet-talk` does. Three failures have lines of their own: a chat model that cannot answer says the engine's unavailable line through `signal.unavailable`; an account out of credit says "I can't answer right now. The account that pays for my thinking has run out." and performs no signal; an empty reply at the token cap says the `failed` line and performs no signal. Until 0.6 gives the soul fields for them, the first two are the engine's words (`emet_engine.prompting.DEFAULT_LINES`).

**The turn budget** (since 0.5.7, EV3 stage 1). The wait a person feels is the turn gap: from the last loud frame of what they said to the first sound of the answer, which `--stats` prints for each turn and as a median, a mean and a maximum in its footer. Every number is a value to tune:

| Term | Value | Why |
|---|---|---|
| Budget, the turn gap at the median | 2.0 s | For a robot's response time, "ratings level off at two seconds" (Shiwa, Kanda, Imai, Ishiguro and Hagita, "How quickly should communication robots respond?", HRI 2008; `CITATIONS.md`). Reading that as a limit is this project's reading of the abstract |
| Stretch | 1.0 s | The same study: "user preference ... is the highest at one second" |
| The first term, `patience_ms` | 900 ms shipped | The quiet the endpointer waits before the turn ends (item 1 above), the soul's to set. It is written into the gap and never cut to meet the budget |
| Horizon | 380 ms | The median gap between two people in TurnBench (Jiang et al., 2026; `CITATIONS.md`); across ten languages the mean gaps lie within 250 ms of each other (Stivers et al., "Universals and cultural variation in turn-taking in conversation", PNAS 2009; `CITATIONS.md`). A cascade with a 900 ms patience cannot reach it by design, so it is a horizon and never a target |

Each release's body run measures the turn gap's median on the local path, the mock transcriber and language model with Piper into the null sink, as a row of the budget table, held to the last release's value on the same body as every row is (`tools/body/run.py`); 0.5.7 records the first value. The sitting's turns run over the cloud transcriber and model, so their gaps are reported per run beside the maintainer's rating of each wait (`tools/body/sitting.md`), and never rank two vendors. Shiwa's and Stivers's figures are from their abstracts, read 2026-11-25; TurnBench's are from the paper, read 2026-09-03.

**Until barge-in, it does not hear itself.** The listen loop does not read the microphone while the robot speaks, so on a body with no echo cancellation the capture queue ends with the robot's own voice when listening resumes, and the wake engine would hear it: on the reference body "Say, 'Emet, wake up.'" woke it and it answered its own "wake up" (0.5.1's body run). Since 0.5.2, when the wake engine is about to hear again after the robot has made a sound, whatever waited in the queue is thrown away (`discard_queued()`, up to two seconds on the shipped microphone, counted as frames lost while busy), and a phrase that ended in the tail still in the air, the sink's output latency and a frame rounded up to whole frames, is ignored however late the wake engine reports it. A body with echo cancellation, a recording and a sink that plays into no room keep everything; a live source without `discard_queued()` keeps its backlog and is not protected. The system prompt also tells the model the phrase that wakes it, which it could not say before. Barge-in, in 1.0, reads the microphone while the robot speaks and replaces this with echo cancellation.

---

## 14. Cloud vs local split

| Stage | Placement | Note |
|---|---|---|
| Wake word | Local | Open plugin category (`emet.wake`). Default is a phonetic spotter, so any phrase works without a trained model. |
| VAD, speaker ID | Local | Reflex tier. |
| Gaze / DoA / face tracking | Local | Reflex tier. |
| STT | Cloud (streaming) | BYOK. Open plugin category (`emet.stt`, §12.3); the soul names the provider and the body may take it over. |
| LLM | Cloud (streaming) | BYOK. Open plugin category (`emet.llm`, §12.4); Anthropic and OpenAI ship, and any Chat Completions server is a `url` away. Speak first sentence as it streams. |
| TTS | Local (Piper) | The expensive cloud stage; keep it local. Open plugin category (`emet.tts`, §12.5); Piper ships as the default, Deepgram Aura as the opt-in cloud voice, one line of a soul. |
| Backchannel micro-model | Local | Fills the thinking gap. |
| Vision understanding | Cloud (VLM), event-triggered | One frame on an explicit trigger. Never streamed. |
| Nightly consolidation | Cloud (batch) | `RSV`. Nobody waiting; use the biggest model. |
| Persona / motion compilation | Cloud (one-shot) | `RSV`/`V1`. Offline after caching. |

Online-first. Offline degraded mode (a local small model taking over) is `V1`; in P0 the robot fails **loudly and in character** when the network or a key is missing.

---
