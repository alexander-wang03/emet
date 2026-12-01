"""Tests for tools/bank/explain.py, the golden-diff explainer.

Everything here is synthetic: a bank of one recording written in a
temporary folder, its labels with phones placed by hand, and reports shaped
as `replay.py --report` writes them. No audio is read and no replay runs.
"""

from __future__ import annotations

import copy
import json
import re
import sys
from pathlib import Path

import pytest

BANK_TOOLS = Path(__file__).resolve().parents[1] / "bank"
sys.path.insert(0, str(BANK_TOOLS))

import explain  # noqa: E402  a bank tool, imported by its bare name from tools/bank/
import replay  # noqa: E402

RATE = 16000
SLOT = 96000  # 6 s a take
SHA = "ab" * 32


def take(n: int, kind: str = "one_breath", expect: bool = True, exclude: dict | None = None) -> dict:
    return {"id": f"r/{n:02d}", "kind": kind, "text": "hey emet, what time", "question": "what time",
            "first_sound": "w", "slot": {"start": (n - 1) * SLOT, "end": n * SLOT}, "expect_wake": expect,
            "retake_of": None, "exclude": exclude}


def manifest(takes: list[dict]) -> dict:
    frames = 8 * SLOT
    return {"format": "emet-bank/1", "id": "r", "path": "audio/r.wav", "sha256": SHA, "sample_rate": RATE,
            "channels": 1, "bits": 16, "frames": frames, "duration_s": frames / RATE, "recorded": "2026-12-01",
            "start_time": None, "device": None, "capture_level": None, "room": "unrecorded", "position": None,
            "distance": "near", "distance_m": None, "facing": None, "speaker": "s01", "noise": None,
            "kind": "takes", "lead_s": 0.0, "prompt_every_s": 6.0, "made_with": "a test", "takes": takes}


def label_take(n: int, emet: str = "EH M EH T") -> dict:
    """One take's label: "hey emet what time", each phone on 10 ms steps,
    from 1 s into the slot. In the first slot: the name 16000 to 28800, its
    M 20800 to 22400, the -met vowel 22400 to 24800, its T 24800 to 28800,
    the W 28800 to 30400, and the last word ending at 38400."""
    b = (n - 1) * SLOT
    e1, m, e2, t = emet.split()
    phones = [["SIL", b, b + 16000], ["HH", b + 16000, b + 17600], ["EY", b + 17600, b + 19200],
              [e1, b + 19200, b + 20800], [m, b + 20800, b + 22400], [e2, b + 22400, b + 24800],
              [t, b + 24800, b + 28800], ["W", b + 28800, b + 30400], ["AH", b + 30400, b + 31200],
              ["T", b + 31200, b + 32000], ["T", b + 32000, b + 33600], ["AY", b + 33600, b + 36800],
              ["M", b + 36800, b + 38400], ["SIL", b + 38400, b + SLOT]]
    words = [["<sil>", b, b + 16000], ["hey", b + 16000, b + 19200], ["emet", b + 19200, b + 28800],
             ["what", b + 28800, b + 32000], ["time", b + 32000, b + 38400], ["<sil>", b + 38400, b + SLOT]]
    return {"energy": {}, "alignment": {
        "by": "test", "text": "hey emet what time", "failed": None, "unknown": [], "segment": [b, b + SLOT],
        "tried": [], "words": words, "phones": phones, "name": [b + 16000, b + 28800],
        "emet_vowel_end": b + 24800, "emet_t": [t, b + 24800, b + 28800], "first_word": words[3],
        "first_phone": ["W", b + 28800, b + 30400]}, "flags": []}


@pytest.fixture
def bank(tmp_path: Path) -> Path:
    root = tmp_path / "bank"
    (root / "manifests").mkdir(parents=True)
    (root / "labels").mkdir()
    (root / "bank.json").write_text(json.dumps({
        "format": "emet-bank/1", "version": "2026-12-01", "files": ["manifests/r.json"],
        "rooms": {"unrecorded": {"description": "no record names the room"}},
        "speakers": {"s01": {"consent": "consent/s01.txt"}}}), encoding="utf-8")
    takes = [take(1), take(2), take(3), take(4), take(5, "decoy", expect=False),
             take(6, exclude={"reason": "a cough under it", "date": "2026-12-01"})]
    (root / "manifests" / "r.json").write_text(json.dumps(manifest(takes)), encoding="utf-8")
    write_labels(root, {t["id"]: label_take(i + 1) for i, t in enumerate(takes)})
    return root


def write_labels(root: Path, takes: dict, sha: str = SHA) -> None:
    (root / "labels" / "r.json").write_text(json.dumps({
        "format": "emet-labels/1", "recording": "r", "sha256": sha, "takes": takes}), encoding="utf-8")


#: A wake on take n's frame 24 (1.92 s into its slot), 180 ms after the
#: phrase ended: its tail starts at 27840, 190 ms into the T.
def wake(n: int, i: int = 1, *, at: int | None = None, lag: float | None = 180.0, name: float = 0.0,
         **more) -> dict:
    w = {"n": i, "take": f"r/{n:02d}" if n else None,
         "wake_end_sample": (n - 1) * SLOT + 30720 if at is None else at,
         "lag_ms": lag, "name_ms": None if lag is None else name, "level_ms": None if lag is None else name,
         "heard_ms": lag, "cut_short": False, "handover_sha256": f"{n:02d}{int(name):02d}".ljust(64, "0"),
         "fed_sha256": f"{n:02d}".ljust(64, "f"), "final": "", "cassette": None}
    w.update(more)
    return w


def report(wakes: list[dict], turns: list[dict] | None = None, **top) -> dict:
    rec = {"footer": {"frames": 600, "wakes": len(wakes), "turns": len(wakes), "name_cut": None},
           "wakes": wakes, "identity": "emet-listen: test", "all_fed_sha256": "0" * 64, "all_fed_bytes": 0,
           "network_refused": 0}
    if turns is not None:
        rec["turns"] = turns
    return {"platform": "win32-amd64", "conditions": {"threshold": "1e-15", "start_mean": "carried"},
            "cassette": None, "recordings": {"r": rec}, "held": ["r"], "unreleased": [], **top}


def run(bank: Path, before: dict, after: dict, **kw) -> dict:
    return explain.explain(before, after, explain.Bank(bank), **kw)


def lines(bank: Path, before: dict, after: dict, **kw) -> list[str]:
    return explain.render(run(bank, before, after, **kw), "before.json", "after.json", False)


# ---------------------------------------------------------------- pairing


def test_identical_reports_explain_nothing(bank):
    r = report([wake(1), wake(2, 2)])
    ex = run(bank, r, copy.deepcopy(r))
    assert ex["changes"] == [] and ex["conditions"] == []
    assert "no wake changed" in explain.render(ex, "a", "b", False)


def test_a_wake_that_moved_to_the_next_take_reads_as_one_gone_and_one_new(bank):
    before = report([wake(1, 1), wake(2, 2), wake(3, 3)])
    after = report([wake(2, 1), wake(3, 2), wake(4, 3)])
    ex = run(bank, before, after)
    assert [(c["kind"], (c["new"] or c["old"])["take"]) for c in ex["changes"]] == [("gone", "r/01"), ("new", "r/04")]
    # replay.py's compare pairs by order, so every wake reads as changed.
    old = {"recording": "r", "sha256": SHA, "conditions": {}, **before["recordings"]["r"]}
    new = {"recording": "r", "sha256": SHA, "conditions": {}, **after["recordings"]["r"]}
    assert len(replay.compare(old, new)) == 3


def test_two_wakes_in_one_take_pair_with_the_nearer(bank):
    before = report([wake(1, 1), wake(1, 2, at=70400)])
    after = report([wake(1, 1, at=69120)])
    kinds = [(c["kind"], (c["old"] or {}).get("at_s"), (c["new"] or {}).get("at_s")) for c in run(bank, before, after)["changes"]]
    assert kinds == [("gone", 30720 / RATE, None), ("changed", 70400 / RATE, 69120 / RATE)]


def test_wakes_outside_every_take_pair_within_a_second(bank):
    before = report([wake(0, 1, at=7 * SLOT), wake(0, 2, at=7 * SLOT + 40000)])
    after = report([wake(0, 1, at=7 * SLOT + 1280), wake(0, 2, at=7 * SLOT + 60000)])
    ex = run(bank, before, after)
    assert [c["kind"] for c in ex["changes"]] == ["changed", "gone", "new"]
    assert ex["changes"][0]["figures"] == ["wake end +80 ms"]
    text = explain.line(ex["changes"][2])
    assert text.startswith("r at 45.75 s (outside every take), new wake: no take; cut (outside every take)")


# ---------------------------------------------------------------- the cut


@pytest.mark.parametrize("w, cut", [
    (dict(lag=180.0), 27840),                         # the tail's start
    (dict(lag=180.0, name=120.0), 27840 + 1920),      # past what was written as silence
    (dict(lag=None), 30720),                          # nothing handed over: the frame end
    (dict(lag=700.0, heard_ms=640.0, cut_short=True), 30720 - 10240),  # a tail cut short starts at what was heard
])
def test_the_cut_is_the_first_sample_handed_over_as_heard(w, cut):
    assert explain.cut_sample(wake(1, **w), RATE) == cut


def test_the_cut_is_placed_against_the_name_and_the_first_sound(bank):
    before, after = report([wake(1)]), report([wake(1, name=120.0)])
    (c,) = run(bank, before, after)["changes"]
    assert c["old"]["where"] == "in the t +190 ms" and c["new"]["where"] == "in the first sound +60 ms"
    assert (c["old"]["name_passed_ms"], c["new"]["name_passed_ms"]) == (60, 0)
    assert (c["old"]["first_sound_ms"], c["new"]["first_sound_ms"]) == (60, -60)
    text = explain.line(c)
    assert text.startswith("r/01, changed: name cut 0 -> 120; level stop 0 -> 120; ")
    assert "cut in the t +190 ms -> in the first sound +60 ms; name passed 60 -> 0 ms; first sound +60 -> -60 ms" in text


@pytest.mark.parametrize("cut, words", [
    (21008, "in the m +13 ms"),
    (22992, "in the -met vowel +37 ms"),
    (18000, "before the m -175 ms"),
    (31008, "after the first sound +38 ms"),
])
def test_each_landmark_is_named(cut, words):
    mk, why = explain.landmarks(label_take(1))
    assert why is None and explain.where(cut, mk, RATE) == words


def test_the_vowel_is_the_names_last_and_its_m_and_t_are_found_in_it():
    mk, _ = explain.landmarks(label_take(1, "EY M EH T"))
    assert [mk[k][0] for k in ("m", "vowel", "t")] == ["M", "EH", "T"]
    assert mk["vowel"][1:] == [22400, 24800] and mk["last_word_end"] == 38400


def test_a_take_its_label_flags_for_reading_says_so(bank):
    write_labels(bank, {"r/01": {**label_take(1), "flags": ["speech runs to the slot's end"]}})
    (c,) = run(bank, report([wake(1)]), report([wake(1, name=120.0)]))["changes"]
    assert explain.line(c).startswith("r/01 (its label is flagged for reading), changed: ")


def test_a_label_from_another_recording_is_never_used(bank):
    write_labels(bank, {"r/01": label_take(1)}, sha="cd" * 32)
    (c,) = run(bank, report([wake(1)]), report([wake(1, name=120.0)]))["changes"]
    assert c["new"]["where"] is None and explain.placement(c["new"]) == "(a label made from another recording)"


@pytest.mark.parametrize("change, why", [
    (lambda root: (root / "labels" / "r.json").unlink(), "(no label)"),
    (lambda root: write_labels(root, {"r/01": {**label_take(1), "alignment": {**label_take(1)["alignment"],
                                                                              "failed": "word pass: x"}}}),
     "(the label's alignment failed)"),
    (lambda root: write_labels(root, {"r/01": {"energy": {}, "flags": []}}), "(no alignment in the label)"),
    (lambda root: write_labels(root, {}), "(no label for the take)"),
])
def test_a_take_without_phones_says_why(bank, change, why):
    change(bank)
    (c,) = run(bank, report([wake(1)]), report([wake(1, name=120.0)]))["changes"]
    assert explain.placement(c["old"]) == why and c["new"]["turn"] == "unknown"


# ---------------------------------------------------------------- the turn


def test_the_patience_is_the_one_replay_runs_with():
    assert re.search(r"^  patience_ms: (\d+)$", replay.SOUL_YAML, re.M).group(1) == str(explain.PATIENCE_MS)


@pytest.mark.parametrize("anchor, end, reason, cls, err", [
    (30720, 53760, "silence", "ok", 60),
    (30720, 38400 + 14400 + 6400, "silence", "ok", 400),       # exactly the margin is still ok
    (30720, 38400 + 14400 + 6416, "silence", "late", 401),
    (30720, 46080, "too_long", "late", -420),
    (30720, 37120, "silence", "cut", -980),
    (30720, 70400, "no_speech", "miss", 1100),
    (38400, 53760, "silence", "n/a", 60),
    (30720, 53760, "source_ended", "ok", 60),
])
def test_the_turn_is_classed_as_v1_classed_it(anchor, end, reason, cls, err):
    assert explain.turn_class(anchor, {"n": 1, "end_sample": end, "reason": reason}, 38400, RATE) == (cls, err)


def test_a_report_without_turns_leaves_the_turn_unknown(bank):
    (c,) = run(bank, report([wake(1)]), report([wake(1, name=120.0)]))["changes"]
    assert c["old"]["turn"] == c["new"]["turn"] == "unknown"
    assert explain.line(c).endswith("turn unknown -> unknown")


def test_the_turn_is_read_from_the_reports_turns(bank):
    before = report([wake(1)], turns=[{"n": 1, "end_sample": 53760, "reason": "silence"}])
    after = report([wake(1, name=120.0)], turns=[{"n": 1, "end_sample": 60160, "reason": "silence"}])
    (c,) = run(bank, before, after)["changes"]
    assert explain.line(c).endswith("turn ok +60 ms -> late +460 ms")


# ---------------------------------------------------------------- new and gone


def test_a_new_or_gone_wake_names_its_take_and_what_it_expected(bank):
    before = report([wake(1, 1), wake(6, 2)])
    after = report([wake(1, 1), wake(5, 2)])
    new, gone = run(bank, before, after)["changes"]  # in time order: take 05's slot comes first
    assert explain.line(gone).startswith(
        "r/06, wake gone: expect_wake true, excluded (a cough under it); was cut in the t +190 ms")
    assert explain.line(new).startswith("r/05, new wake: expect_wake false; cut in the t +190 ms")


# ---------------------------------------------------------------- keys and words


def test_keys_this_tool_does_not_know_are_named_and_never_fail(bank):
    before = report([wake(1, phase=0), wake(2, 2)])
    after = report([wake(1, phase=40), wake(2, 2, other=1)], engine="sherpa-onnx 2.0.3", phase_ms=40)
    after["conditions"]["engine"] = "sherpa-onnx"
    ex = run(bank, before, after)
    assert ex["conditions"] == ["engine null -> sherpa-onnx", "engine null -> sherpa-onnx 2.0.3", "phase_ms null -> 40"]
    assert [c["figures"] for c in ex["changes"]] == [["also changed: phase"], ["also changed: other"]]


def test_each_transcribers_words_go_beside_the_change(bank):
    before = report([wake(1, 1), wake(2, 2)])
    after = report([wake(1, 1, name=120.0), wake(3, 2)])
    said_before = {"r/01": {"deepgram": "Emmett what time", "whisper": "what time"}, "r/02": {"deepgram": "what"}}
    said_after = {"r/01": {"deepgram": "what time"}, "r/03": {"deepgram": "time"}, "format": "a line passed over"}
    changed, gone, new = run(bank, before, after, said_before=said_before, said_after=said_after)["changes"]
    assert explain.line(changed).endswith('; deepgram "Emmett what time" -> "what time"; whisper "what time" -> -')
    assert explain.line(gone).endswith('; deepgram "what"')
    assert explain.line(new).endswith('; deepgram "time"')


def test_a_take_with_several_wakes_finds_each_wakes_words_by_its_own_n(bank):
    """A13's file keys the wakes of one take `<take>#<n>`; the after side is
    renumbered by a new wake before them, so each side reads its own `n`."""
    before = report([wake(2, 1), wake(2, 2, at=SLOT + 70400)])
    after = report([wake(1, 1), wake(2, 2, name=120.0), wake(2, 3, at=SLOT + 70400, name=120.0)])
    said_before = {"r/02#1": {"deepgram": "what time"}, "r/02#2": {"deepgram": "thank you"}}
    said_after = {"r/01": {"deepgram": "hey"}, "r/02#2": {"deepgram": "time"}, "r/02#3": {"deepgram": "you"}}
    new, first, second = run(bank, before, after, said_before=said_before, said_after=said_after)["changes"]
    assert (new["kind"], first["kind"], second["kind"]) == ("new", "changed", "changed")
    assert new["words"] == ['deepgram "hey"']
    assert first["words"] == ['deepgram "what time" -> "time"']
    assert second["words"] == ['deepgram "thank you" -> "you"']


# ---------------------------------------------------------------- the table and the command


def test_the_table_counts_both_sides(bank):
    before = report([wake(1, 1), wake(2, 2), wake(5, 3)],
                    turns=[{"n": 1, "end_sample": 53760, "reason": "silence"}])
    after = report([wake(1, 1, name=120.0), wake(3, 2), wake(4, 3)],
                   turns=[{"n": 1, "end_sample": 37120, "reason": "silence"}])
    rows = {k.strip(): (b, a) for k, b, a in explain.summary(run(bank, before, after))}
    assert rows["wakes"] == ("3", "3")
    assert rows["on a take expecting a wake"] == ("2", "3") and rows["on a take expecting none"] == ("1", "0")
    assert rows["wakes changed"] == ("1", "1") and rows["wakes gone, wakes new"] == ("2", "2")
    assert rows["first sound whole"] == ("3", "2") and rows["first sound cut into"] == ("0", "1")
    assert rows["turn ok"] == ("1", "0") and rows["turn cut"] == ("0", "1") and rows["turn unknown"] == ("2", "2")


def test_a_footer_that_changed_and_a_recording_in_one_report_only_are_named(bank):
    before, after = report([wake(1)]), report([wake(1, name=120.0)])
    after["recordings"]["r"]["footer"]["name_cut"] = "1 of 1"
    after["recordings"]["s"] = copy.deepcopy(after["recordings"]["r"])
    text = lines(bank, before, after)
    assert "r: footer name_cut None -> 1 of 1" in text
    assert any(t.startswith("s, in one report only") and t.split()[-2:] == ["-", "yes"] for t in text)


def test_markdown_has_one_row_a_change_then_the_table(bank):
    before = report([wake(1, 1), wake(2, 2)])
    after = report([wake(1, 1, name=120.0), wake(3, 2)])
    md = explain.render(run(bank, before, after, said_after={"r/03": {"x": "a | b"}}), "b.json", "a.json", True)
    rows = [t for t in md if t.startswith("| r/")]
    assert len(rows) == 3 and all(len(re.findall(r"(?<!\\)\|", t)) == 9 for t in rows)  # eight cells each
    assert rows[2].endswith('x "a \\| b" |')
    assert "| | Before | After |" in md and any(t.startswith("| wakes | 2 | 2 |") for t in md)


def write(path: Path, doc) -> Path:
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def test_the_command_explains_and_exits_0(bank, tmp_path, capsys):
    b = write(tmp_path / "before.json", report([wake(1)]))
    a = write(tmp_path / "after.json", report([wake(1, name=120.0)]))
    t = write(tmp_path / "said.json", {"format": "a line the reader passes over", "r/01": {"deepgram": "what time"}})
    assert explain.main([str(b), str(a), "--bank", str(bank), "--transcripts-after", str(t)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "explain: before before.json, after after.json"
    assert out[1].startswith("r/01, changed: ") and out[1].endswith('deepgram - -> "what time"')


@pytest.mark.parametrize("which, doc, words", [
    ("before", {"platform": "x"}, "no `recordings` object"),
    ("before", {"recordings": {"r": {"wakes": [{"n": 1}]}}}, "a wake without `take` and `wake_end_sample`"),
    ("before", {"recordings": {"r": {"wakes": [], "turns": [{"end_sample": 1}]}}}, "not a list of numbered turns"),
    ("said", {"r/01": {"deepgram": 3}}, "something other than words"),
    ("said", ["r/01"], "an object keyed by take id"),
])
def test_an_input_of_the_wrong_shape_is_refused(bank, tmp_path, capsys, which, doc, words):
    good = write(tmp_path / "good.json", report([wake(1)]))
    bad = write(tmp_path / "bad.json", doc)
    argv = [str(bad if which == "before" else good), str(good), "--bank", str(bank)]
    if which == "said":
        argv += ["--transcripts-before", str(bad)]
    assert explain.main(argv) == 2
    assert words in capsys.readouterr().err


def test_a_folder_that_is_no_bank_is_refused(tmp_path, capsys):
    good = write(tmp_path / "good.json", report([wake(1)]))
    assert explain.main([str(good), str(good), "--bank", str(tmp_path)]) == 2
    assert "explain: the bank:" in capsys.readouterr().err
