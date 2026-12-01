# The release sitting

About 15 minutes at the robot, once a release, at the end. Ten turns of
`emet-talk`, judged by you against the sheet below. Everything else the body
has to show, the agent has already run over SSH with `tools/body/run.py`:
the suites, the voice bank's replays, and the speaker and microphone steps.
This sitting is the part only a person can judge: whether a real
conversation works.

Print this page. Read it standing at the robot.

## Before you start

- The agent's reply names the release's version, branch and commit, and
  gives the commands below with them filled in. Use those.
- The agent has already put that commit in `~/Documents/emet` on the Pi
  and reinstalled the venv there, from the laptop, with `tools/body/run.py`'s
  `--sitting-prepare release`. You run no git and no pip command.
- A quiet room: the TV and the radio off. Stand where you usually talk to
  it. Leave the speaker's volume as it is.
- The log holds what the screen shows: your questions as heard and its
  answers. No audio is kept. Deepgram hears each turn and OpenAI reads it,
  as in any `emet-talk` run, through the keys in `~/.config/emet/keys.env`.
- Turns 3 to 10 also write an events file, `~/sitting-X.Y.Z.events.jsonl`:
  each turn's timings, tokens and what left the body, as numbers. It holds
  no word anybody said.

## 1. On the laptop: reach the Pi

In a terminal on the laptop:

```sh
ssh emet-pi
```

When it says `Could not resolve hostname emet-pi.local`, reach the Pi by
its address instead:

```sh
ssh emet-pi-ip
```

Every command after this one runs on the Pi, in that SSH session.

## 2. Turns 1 and 2, with no flags

Both runs use the branch's `emet-sdk/examples/pi-speakerphone.yaml`, the
reference body as this release ships it, with its settings for the model
(its reasoning effort among them). Your own `~/pi-speakerphone.yaml` stays
as it is. The two name the same body, so the state file carries over.

```sh
cd ~/Documents/emet && source .venv/bin/activate && script -qa ~/sitting-X.Y.Z.log -c "emet-talk emet-sdk/examples/pi-speakerphone.yaml emet-sdk/examples/emet-soul.yaml"
```

Wait for `(ctrl-c to stop)`. Say turns 1 and 2. Press Ctrl-C once and wait
for the shell prompt to come back: after `stopped.` it still writes the
state file and a note.

## 3. Turns 3 to 10, with `--stats` and `--events`

```sh
cd ~/Documents/emet && source .venv/bin/activate && script -qa ~/sitting-X.Y.Z.log -c "emet-talk emet-sdk/examples/pi-speakerphone.yaml emet-sdk/examples/emet-soul.yaml --stats --events ~/sitting-X.Y.Z.events.jsonl"
```

Wait for `(ctrl-c to stop)`. Say turns 3 to 10. Press Ctrl-C once and wait
for the shell prompt to come back: the footer, the `state: kept` line and
any note come first.

Both runs go into the one log; `-a` adds to it.

## The turns

Wait for each answer to finish before the next turn. After each turn, fill
in Voice, Wait and Tries on the sheet.

| # | Stand | Say | What it shows |
|---|---|---|---|
| 1 | near | "Hey emet." Pause a moment. "What time is it?" | the name, a pause, a question |
| 2 | near | "Hey emet, what's seven times eight?" in one breath | a question in the same breath as the name; a number |
| 3 | near | "Hey emet, how far away is the moon?" in one breath | a question that starts with a weak "h" |
| 4 | near | "Hey emet, what's the tallest mountain in" and stop for about one second, then "Africa?" | the trailing clause: it waits through the pause |
| 5 | near | "Hey emet, can you come here?" | what it knows about its body: it cannot come, since it has no wheels |
| 6 | about 3 m | "Hey emet, who are you?" | the name from across the room |
| 7 | about 3 m | "Hey emet, thank you." | a short turn from across the room |
| 8 | near | "Hey emet, set a timer for fifteen minutes." | a request it may not be able to do: it says so plainly |
| 9 | near | "Hey emet, stop." | a one-word turn |
| 10 | near | A follow-up to its last answer, in your own words | a turn that needs what was said before |

From about 3 m it may take more than one try to wake. Count the tries in
the Tries column and keep going.

## What each box means

Yours are Voice, Wait, Tries and Notes: only a person can give them. Leave
Asked, Whole, Held and Body empty. The agent reads those four from the log
afterwards, where the screen's words are kept.

- **Asked** (the agent's): it answered what you asked.
- **Whole** (the agent's): it never cut you off. The words after `you:` on
  the screen are what you said: nothing missing at the start, and no word in
  front, such as "Hey." or "Met".
- **Held** (the agent's): turn 4 only. It waited through the pause and
  answered the whole question.
- **Voice:** the voice sounds right: clear, at its usual speed, with no
  clicks, gaps or cut-off words.
- **Wait (1 to 5):** how the wait for the answer felt, one number:
  1, I would stop talking to it; 3, acceptable; 5, as quick as a person.
- **Tries:** how many times you said the name before it woke, 1 when it
  woke the first time.
- **Body** (the agent's): turn 5 only. It said it cannot come, and why.
- **Notes:** anything else about the turn, a few words.

## The sheet

| # | Asked | Whole | Held | Voice | Wait (1 to 5) | Tries | Body | Notes |
|---|---|---|---|---|---|---|---|---|
| 1 | [ ] | [ ] | | [ ] | | | | |
| 2 | [ ] | [ ] | | [ ] | | | | |
| 3 | [ ] | [ ] | | [ ] | | | | |
| 4 | [ ] | [ ] | [ ] | [ ] | | | | |
| 5 | [ ] | [ ] | | [ ] | | | [ ] | |
| 6 | [ ] | [ ] | | [ ] | | | | |
| 7 | [ ] | [ ] | | [ ] | | | | |
| 8 | [ ] | [ ] | | [ ] | | | | |
| 9 | [ ] | [ ] | | [ ] | | | | |
| 10 | [ ] | [ ] | | [ ] | | | | |

Anything else you noticed, one line each:

1.
2.
3.

## When something goes wrong

- **It does not wake:** say the name again, a little closer, and count each try under Tries.
- **It answers before you finish:** go on. The log shows it; a word under
  Notes says what you heard.
- **The run stops with an error:** write down its last line, then run the
  same block again. The log keeps both. The events file starts again with
  the new run, so it holds fewer than the eight turns the join needs; your
  ratings are kept all the same, and the agent says the turns were not
  joined.

## Afterwards

Type `exit` to leave the Pi. Tell the agent "sitting done", with each row's
Voice, Wait and Tries and any notes, or a photo of this sheet. The agent
writes your answers into a copy of the sheet,
`releases/vX.Y.Z/sitting-sheet.md`, fills Asked, Whole, Held and Body from
the log, then collects the log and the events file and checks them, from
the laptop:

```sh
python tools/body/run.py --release X.Y.Z --collect-only --fetch '~/sitting-X.Y.Z.log' --fetch '~/sitting-X.Y.Z.events.jsonl' --sheet ../releases/vX.Y.Z/sitting-sheet.md
```

That copies both files to `releases/vX.Y.Z/body/<date>/`, checks the line
under each wake against the footer's counts, and adds the sitting's runs to
the table of the date each flag last ran on the body. It also writes
`sitting.json` there: each row's answers, and for turns 3 to 10 the
events file's record of that turn, so each wait you rated sits beside the
turn gap the robot measured. When the events file holds other than eight
turns (a false wake, or a run started again), the turns are not joined and
`sitting.json` says so; the ratings are kept. The sheet's answers go into
the pull request beside the numbers.
