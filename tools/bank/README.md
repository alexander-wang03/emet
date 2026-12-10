# The voice bank's tools

The voice bank is recordings of real speech, each with a manifest that says
what was said where. It is replayed through the engine to check, on every
change, that the robot still hears what it heard before. The audio never
enters this repository: the bank lives at `Project Emet/voicebank/` on the
laptop and `~/voicebank/` on the reference body (decision D4, 2026-10-27).
The repository keeps the tools and what they derive, golden files of numbers
and hashes. `FORMAT.md` is every file's format.

| Tool | Does | Needs |
|---|---|---|
| `manifest.py` | reads, checks and writes the bank's files; the one reader every tool shares | the standard library |
| `check.py` | checks a bank: index, manifests, hashes, slots, consent; a generated bank's voices, provenance and sums | the standard library |
| `generate.py` | builds the generated bank from public voices and simulated rooms; packs and fetches it | the standard library, numpy to be fast; Piper in a venv of its own, run and never imported |
| `record.py` | prompts and records a sitting on the reference body | the standard library, `arecord` |
| `sweep.py` | writes the sine sweep a phone plays for sitting 2's room responses, outside the repository | the standard library |
| `label.py` | labels takes: energy, forced alignment, a whisper transcript, flags | a tools venv (`requirements.txt`) |
| `replay.py` | replays the bank through `emet-listen`, against the goldens | the repo's venv |
| `explain.py` | explains a golden diff wake by wake: the cut against the take's aligned phones, the turn end in V1's classes, each transcriber's words | the standard library |
| `seed_cassettes.py` | turns paid Deepgram replays already made into cassettes | the repo's venv |
| `paid_replay.py` | replays the turns no cassette holds through Deepgram, on the ledger | the repo's venv, a key |
| `canary.py` | each month, checks the cassettes still say what Deepgram says | the repo's venv, a key |

Paths below are from `emet/`, with `PY` the repo's venv:
`PY=emet-sdk/.venv/Scripts/python.exe` on the laptop.

## Check a bank

```sh
"$PY" tools/bank/check.py ../voicebank
python3 tools/bank/check.py ~/voicebank --search ~/voicebank/audio    # on the Pi
python3 tools/bank/check.py ~/voicebank --search ~ --by-hash          # copies kept under other names
```

One line a recording, `ok` or its problems, then a total. Exit 1 on any
problem. A recording is found at its manifest's `path`, or by name in a
`--search` directory; `--by-hash` also takes any `.wav` there whose sha256
matches. The hash is the recording's identity, so a file whose hash differs
is never used.

## Record and label (bank v1)

```sh
# On the laptop, from emet/, with earbuds or headphones in: the tones once, to set the volume, then the sitting.
python tools/bank/sit.py --test-tone --say
python tools/bank/sit.py --say-test   # the name in five spellings, then the decoy 'Emmett' in four, numbered; choose with --say-spelling and --say-decoy-spelling
python tools/bank/sit.py tools/bank/plans/v1-sitting-2.json --say --tree '~/emet-ci/sitting/emet'   # the tree run.py --sitting-prepare bank printed
python tools/bank/sit.py tools/bank/plans/v1-sitting-1.json   # tones only, the slots as the plan gives them
# On the laptop, in a tools venv made from requirements.txt:
<tools-venv>/python tools/bank/label.py --bank ../voicebank
```

`sit.py` runs on the laptop. Its first line names the commit of the tree
the prompter runs from, read from the `source.json` the body runner writes
beside that tree, or says the commit is unknown. The nightly swaps master
into the default tree, `~/emet-ci/emet`, at 03:17; `--tree` names another.
It starts `record.py` on the reference body
over `ssh -t`, with the terminal passed straight through, and follows the
prompter's cue file over a second SSH connection, playing a soft tick at
each 3, 2, 1 and a higher tone at each NOW on the laptop. Wear earbuds or
headphones: through the laptop's speakers the tones are in the recording.
A cue that arrives late is dropped, so a stall never sounds as one burst; when the
cue connection ends, two low tones sound, the terminal says so and it is
started again; a tone that fails to play is said at once. `sit.py` refuses
a dry run, whose cues would all come at once: `--test-tone` tries the
tones. With `--say` the laptop also speaks each line in the earbuds, the
take's words with any delivery first ("Say it rising: ..."), the next file
and where to stand, so the terminal need not be read: it passes
`--say-ahead 5` to `record.py`, whose cue file then carries each take's
kind, delivery and text, and each slot gains 5 s before its NOW, 17 min
35 s and 23 min 5 s more audio for sittings 1 and 2 (21 min 6 s and 27
min 42 s at `--say-ahead 6`). The voice is sent the name as `Ehmet`, so
it says EH-met where it said EE-met, and sitting 1's decoy "Emmett" as
`Emmet` (picked by ear, 2026-12-10), since it said "Emmett" with the name's vowels; the screen, the cue file
and the manifests keep the words as written. `--say-test` plays "hey
emet" in each candidate spelling, then both decoys that hold "Emmett" in
each decoy spelling, numbered on through both with each number said
first, and `--say-spelling TEXT` and `--say-decoy-spelling TEXT` give the
voice the ones chosen by ear. Every line is rendered
before the prompter starts, in Deepgram's `aura-2-thalia-en` with the key
from `keys.env` and kept in `~/.cache/emet/sit-voice/` so a second sitting
sends nothing, or in Windows' own voice without a key or network; a line
that would run past its NOW is cut there and the screen still shows it.
The terminal bell of `record.py --bell` still works for a terminal
that rings, and went unheard in the first sitting, 2026-11-25. That
sitting recorded `v1s1-02-a-near-wake-1` at 6 s a take; resuming the plan
skips it, so record it again first with `--again v1s1-02-a-near-wake-1`.

`record.py` starts `arecord` itself with a fixed `-d`, shows each prompt when
the recording reaches it, writes each take's slot into the file's manifest
as it goes, plays nothing on the Pi, and hashes each file when it closes.
Before each prompt it counts in 3, 2, 1, a second apart, on a line under
the take on screen, which stays until the next NOW, and shows the take after
it as "next:". A take said in one breath gets 6 s; a take with a pause,
wake_pause among them, 8 s. `--check` prints the plan as a sheet with each
take numbered through the sitting, and each screen shows its take's number.
A plan is a sitting: `plans/v1-sitting-1.json` (room A, near and about 3 m;
32 min 38 s of audio) and `plans/v1-sitting-2.json` (numbers, short answers,
pauses and long turns; the name said flat, rising and quickly, near and at
about 3 m; a TV, facing away, about 5 m; room B; a block with the gain
control off that holds the room responses and 10 one-breath takes at about
3 m; 41 min of audio, 30 min 42 s of it in room A, up to v1s2-21),
and `plans/trial-30s.json`, which tried the prompter on one file first, 38 s
since its wake_pause take has 8 s. Before each file it says where to stand:
Enter starts it, `s` skips it, `q` ends the sitting. While a file records,
`r` marks the take said last, until the next take's NOW, to be said again
at the end of the file, and `p` the one before it. A file keeps up to
three slots for these, as many as fit in its 100 s, and a take marked with
none left is said in a file of its own straight after. `sit.py` confirms
each press in the earbuds ("Marked.", "Marked the one before.", "No slot
left. Marked for after this file."), or with two short rising notes. Ctrl-C stops the prompts, and the recording runs to its fixed
length. Running a plan again resumes it: a file already recorded is never
recorded again; `--again FILE_ID` records it once more as `FILE_ID-2` (then
`-3`), and once that file closes it excludes the takes of the one it
replaces, whose audio and manifest stay. It refuses to start without a
terminal, without `arecord`, without `bank.json` listing the plan's speaker
with a consent file, or while the body runner holds `~/emet-ci/lock`, and it
holds that lock for the sitting.

Both sittings name the microphone by its ALSA id,
`plughw:CARD=Device,DEV=0`, which a power cycle keeps where a card number
may change. A plan may set its card's switches,
`"capture": {"Auto Gain Control": "on"}` at its top and `"off"` on a file:
before each file `record.py` reads each one, sets it where it differs and
reads it back, and records no file whose switch reads otherwise. When the
sitting ends, however it ends, it puts back and reads back the state it
found; until then `~/.local/state/emet/record-capture.json` holds that
state, so the next run puts right one that died. At each new place it asks
for the tape's metres from the robot to the mouth and writes them into the
manifests there as `distance_m`; Enter alone leaves it null. Each file's log
in `logs/` names the plan's sha256 and the tree's commit.

```sh
python3 tools/bank/record.py PLAN --check          # the plan as a sheet to print, for 3 m
python3 tools/bank/record.py PLAN --dry-run        # the schedule and manifests against a stub; opens no device, runs no amixer
python3 tools/bank/record.py PLAN --close FILE_ID  # close a manifest a killed prompter left open
python3 tools/bank/record.py PLAN --again FILE_ID --dry-run       # what --again would do; changes nothing
python3 tools/bank/record.py PLAN --cues FILE      # a line at each count and NOW, which sit.py sounds
python tools/bank/sit.py PLAN --again FILE_ID      # on the laptop: record a file again, with the tones
```

`label.py` writes `<bank>/labels/<id>.json` and never a manifest, and prints
the takes a person should read. `--no-whisper` labels by level and
alignment only, which needs pocketsphinx alone. The first run downloads the
model, `Systran/faster-whisper-small.en` at a pinned revision, about 480 MB.
Both say more in their own docstrings.

## Replay against the goldens

```sh
"$PY" tools/bank/replay.py ../voicebank                     # compare; exit 1 on any difference
"$PY" tools/bank/replay.py ../voicebank --only stop-0.5.3   # one recording
"$PY" tools/bank/replay.py ../voicebank --update            # write tools/bank/golden/<platform>/
"$PY" tools/bank/replay.py ../voicebank --phase-ms 40       # each recording less its first 40 ms
"$PY" tools/bank/replay.py ../voicebank --engine sherpa-onnx --engine-param model=DIR   # another wake engine
```

Each recording is replayed in a process of its own through
`emet_engine.cli.main` with `--replay --transcribe --stats`, the null sink,
pocketsphinx from the carried start mean (`--start-mean` names another),
an empty keys file, a scratch state directory and the mock transcriber with
`record_turns`. `sounddevice` cannot be imported there and every connection
or lookup that is not loopback is refused; a run that tries one fails.
Per wake the golden holds the take, the wake's frame end, the lag, the name
cut, the level stop's cut, the audio handed over, whether it was cut short,
the handover's sha256 and the turn's; per file, the footer's counts. Every
handover is rebuilt from the recording and its printed figures and must
equal what was fed. A changed wake prints one line, and that line, with its
reason, goes in the pull request. Goldens are per platform
(`win32-amd64`, `linux-aarch64`, `linux-x86_64`); on 2026-10-27 the
laptop's and the reference body's agreed in every field of all 115 wakes.

`--engine NAME` replays through another `emet.wake` plugin,
`--engine-param KEY=VALUE` hands it a param, and `--phase-ms N` drops each
recording's first N ms, so the 80 ms frames fall elsewhere against the
speech. Each is kept in the golden's conditions only off its default, so
no golden made before changes, and each has a folder of its own:
`golden/<engine>/<platform>/`, and `phase-Nms/` inside it or inside
`golden/`. A model is named by path, `model=DIR`, and kept by its sha256.
`--update` writes nothing into a folder holding goldens made under other
conditions, such as another `threshold`, start mean or pocketsphinx, and
names them; `--update --replace-conditions` writes over them.
sherpa-onnx's goldens of bank v0 for win32-amd64 were written on
2026-12-01. Each recording's line ends with the capture state its manifest
records.

A recording with no golden fails the compare. A sitting still being
recorded is the one case held to nothing: while no recording of its plan
has a golden on any platform, each is replayed, printed as `UNRELEASED`
and named in the total line. `--update` on such a recording writes its
golden and says that the plan is held from then on, on every platform, so
a sitting's goldens are written on the laptop and on the body in one
change. A compare that held no recording to a golden exits 1.

A replay is never a hardware result (`RELEASING.md` §6): a number from it
names its platform, commit, bank version and start mean.

## Explain a golden diff

```sh
"$PY" tools/bank/replay.py ../voicebank --report before.json    # on the base
"$PY" tools/bank/replay.py ../voicebank --report after.json     # on the change
"$PY" tools/bank/explain.py before.json after.json --markdown   # for the pull request
```

A changed golden makes the second replay print CHANGED and exit 1; its
report is written all the same. `explain.py` pairs each recording's wakes by
take, so a wake that moved to another take reads as one gone and one new. Per
change it prints one line: the figures that moved; the cut, the first sample
handed over as heard, against the label's "m", "-met" vowel, "t" and the
question's first phone; `name passed`, the ms of the name after the cut;
`first sound`, the ms from the cut to the question, negative when it was cut
into; and the turn end against the last word plus the patience, as ok, late,
cut, miss or n/a. A new or gone wake gives its take and `expect_wake`.
`--transcripts-before FILE` and `--transcripts-after FILE` add each
transcriber's words (`{"<take id>": {"<transcriber>": "words"}}`). A table of
counts follows. The labels come from `label.py`; a take without them is
named and left unplaced.

## The generated bank

A second bank that anybody may hold: speech made by Piper from public
voices (`generated/voices.json`: LJ Speech's voice and three others whose
every dataset allows it, each pinned by sha256), played through simulated
rooms (`generated/rooms.json`), saying phrases whose text is already in
this repository (`generated/phrases.json`). Its store is published
(decision D8, `emet-testaudio`), so it screens a change on every pull
request and every week without the maintainer's voice. **It never
sets or moves a default**: a synthetic voice is no second voice and a
simulated room is no second room, so its numbers never stand for a body or
a real room. `FORMAT.md`, "A generated bank", has its files.

```sh
python tools/bank/generate.py --plan                    # both sets' recordings and takes; needs no voice
"$PY" tools/bank/check.py ../genbank/small              # its voices, provenance and sums, as for any bank
"$PY" tools/bank/replay.py ../genbank/small --golden tools/bank/golden/generated
```

To build it, Piper goes in a venv of its own (GPL-3.0, CLAUDE.md), and the
builder runs it as a child process. numpy makes the room and the resampler
fast and gives the same integers as the plain Python the tests use:

```sh
python -m venv ../genbank-piper && ../genbank-piper/bin/python -m pip install piper-tts==1.8.0 onnxruntime==1.31.1
python -m venv ../genbank-tools && ../genbank-tools/bin/python -m pip install numpy==2.5.5
../genbank-tools/bin/python tools/bank/generate.py --fetch-voices ../genbank-voices
../genbank-tools/bin/python tools/bank/generate.py ../genbank/small --set small --voices ../genbank-voices --piper ../genbank-piper/bin/python
python tools/bank/generate.py --compare ../genbank/small OTHER_BUILD
```

`small` is one recording a condition, 75 takes, 9.1 minutes: every phrase
once, for every pull request. `full` is every voice in every condition,
100 recordings and 181 minutes, for the weekly run. Both come from
`generated/sets.json` by `generate.py`'s `plan`, and each small recording
is one of full's, byte for byte. Everything after the voice is whole-number
arithmetic, so the same utterances give the same bytes on any machine;
Piper runs with both noise scales at 0, and gave the same samples twice on
the laptop (2026-11-26).

`--pack BANK --to DIR` writes the release asset and its `.sha256`;
`--fetch URL --sha256 HEX --to DIR` takes it back, keeps it only when the
hash matches, and unpacks it only when every member lies inside it and the
bank passes `check.py`. `--sums BANK` writes a built bank's `SHA256SUMS`
again after a file is added, such as the store's cassettes under
`cassettes/`, and checks the bank. `--clip FILE` writes the wake clip of
`emet-hal/tests/clips/`. The goldens exist for win32-amd64 (2026-11-26);
on another platform every recording prints `NO GOLDEN` until that
platform's first replay writes them with `--update --platform NAME` for a
pull request.

**The near-miss set (WK2).** `nearmiss.py` lists the dictionary words one
phone edit from each word of the wake phrase, from pocketsphinx's
`cmudict-en-us.dict`, each sound's words of three letters or more first,
then the most common by its `en-us.lm.bin`, and writes
`generated/nearmiss.json`: each near miss said in the phrase ("say emet",
"hey emit"), between the phrase alone first and last as controls. The
`nearmiss` set says it in place of `phrases.json`
(`"phrases": "nearmiss.json"` in `sets.json`), so it moves no recording of
`small` or `full`; its recordings are `gen-nearmiss-...` and its goldens are in
`golden/generated/nearmiss/`. No CI job replays it.

```sh
"$PY" tools/bank/nearmiss.py            # the near misses of "hey emet", by word and sound
"$PY" tools/bank/nearmiss.py --check    # whether generated/nearmiss.json is what --write writes now
"$PY" tools/bank/nearmiss.py --count ../genbank/nearmiss --report pocketsphinx=ps.json --report sherpa-onnx=so.json --out DIR
```

`small` and `full` are published (emet-testaudio release v2026-11-26) and
their `url` and `sha256` are in `generated/store.json`. A set published
later is filled in by the pull request after its release; until then its
job says it was not run.

## Cassettes and paid replays

```sh
# A replay answered from the bank's cassettes, under the request the
# shipped Deepgram plugin makes (--cassette-request JSON names another):
"$PY" tools/bank/replay.py ../voicebank --cassette ../voicebank/cassettes \
    --misses ../voicebank/misses/2026-10-28/misses.json

# What the turns no cassette held would cost, spending nothing:
"$PY" tools/bank/paid_replay.py ../voicebank/misses/2026-10-28/misses.json --ledger ../voicebank/ledger.json \
    --cassette ../voicebank/cassettes/paid-2026-10-28.json --dry-run

# Spending the miss list's minutes of the month's allowance:
"$PY" tools/bank/paid_replay.py ../voicebank/misses/2026-10-28/misses.json --ledger ../voicebank/ledger.json \
    --cassette ../voicebank/cassettes/paid-2026-10-28.json --keys ~/.config/emet/keys.env --expect-spent 10
```

A cassette is what Deepgram said for exact bytes under one request
(`emet_providers.cassette`). A replay takes only the turns recorded under
its request, by default the shipped plugin's, so the 0.5.3 replays made
with `smart_format=true` never answer for today's plugin, which sends it
false. From 0.5.6 the plugin sends `mip_opt_out=true` with every request,
so no turn of bank v0's nine cassettes answers it, and every turn misses
until the lead's reseed of 0.5.6 writes the reseeded turns to a new
cassette (`--cassette-request` with 0.5.5's request still answers from the
old ones). A turn whose bytes changed misses, is listed
and never failed, and its bytes go on the miss list: that list is the paid
list. `paid_replay.py` sends those bytes through the real plugin and writes
what came back as a new cassette. It refuses before spending: a request URL
other than `wss://api.deepgram.com/v1/listen` with the expected query
(checked offline, nothing started), a query key the plugin fixes or one
named like a credential, a ledger that does not read, `--expect-spent`
that is not the ledger's count, more audio than the month's replay minutes
have left, a keys file with no Deepgram key, and no `websockets`. The entry
is written and read back before anything connects, and only Deepgram's
host is reachable after it.

**The allowance** (the maintainer, 2026-11-24, replacing D6's 20 replay
entries of at most 130 s, decided 2026-10-27): 1,000 minutes of replay
audio a month, counted from each replay entry's `audio_s`, with no cap on
the number of entries and an entry as long as its recording; one canary a
month; 200 live vendor turns a release. 1,000 minutes is about $4.80 at
Deepgram's promotional $0.0048 a minute for nova-3 streaming, $7.70 at
the $0.0077 it replaces (deepgram.com/pricing, verified 2026-11-24). The
ledger's own `"monthly": {"replay_minutes": N, "canaries": N}` wins, so
the numbers change in one line of `ledger.json`. The refusal past it says
how many minutes are left; anything more asks the maintainer first.

`seed_cassettes.py` made the bank's first nine cassettes, 75 turns, from
nine of the ten replays the 0.5.3 ledger paid for
(`releases/v0.5.3/harness/runs/dg02_*` to `dg10_*`; dg01 was logged only as
text and kept no hashes of its bytes): it replays the same recording through the mock
at settings that feed the same bytes, twice, the second time with the paid
run's partials so the endpointer ends each turn where it did, and keeps a
turn only when every byte matches.

`canary.py` runs once a month: the four live-vendor tests and one cassette
turn replayed live. A new model version or a final with other words marks
the cassettes stale; a final that differs in case or punctuation alone is a
note (ledger L45). It spends the month's canary, so without `--spend` it runs
only the checks that need no network and spends nothing.

## Where things live

| What | Where | In git |
|---|---|---|
| tools, formats, plans, goldens | `emet/tools/bank/` | yes |
| recordings | `Project Emet/recordings/`, `voicebank/audio/` on the Pi | never |
| index, manifests, consent | `voicebank/bank.json`, `manifests/`, `consent/` | never |
| labels, cassettes, miss lists, the ledger | `voicebank/labels/`, `cassettes/`, `misses/`, `ledger.json` | never |
| the generated bank's lists and goldens | `emet/tools/bank/generated/`, `golden/generated/` | yes |
| the generated bank | `Project Emet/genbank/`, published as release assets of its own repository (D8) | never |

## Tests

```sh
"$PY" -m pytest -q -p no:cacheprovider tools/tests
```

A test that needs the real bank skips without it; `EMET_BANK` names the
bank's root and `EMET_BANK_SEARCH` more directories for its audio, separated
as `PATH` is. `EMET_GENBANK` names the generated bank's small set, which is
otherwise looked for at `Project Emet/genbank/small/`. The builder's tests
need neither Piper nor numpy nor the network: a fake voice gives a tone for
each text.
