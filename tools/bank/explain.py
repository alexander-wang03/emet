#!/usr/bin/env python3
"""Explain the wakes that changed between two replay reports, against the labels.

    python tools/bank/explain.py BEFORE AFTER [--bank DIR] [--labels DIR]
                                 [--transcripts-before FILE] [--transcripts-after FILE]
                                 [--markdown]

BEFORE and AFTER are `replay.py --report` files. Each recording's wakes are
paired by take, so a wake that moved to the next take reads as one wake
gone and one new, where `replay.py`'s compare pairs them by their order and
shows every later wake as changed. Wakes outside every take are paired
when they lie within `OUTSIDE_PAIR_MS` of each other.

**Per change, one line.** A paired wake that differs prints its figures
(the wake end's shift, the lag, the name cut, the level stop, what was
heard); then the old and new cut against the take's aligned phones in its
label (`label.py`): the "m" of the name, the vowel of "-met", the "t", and
the question's first sound. The cut is the first sample handed over as
heard: the wake's frame end less `heard_ms`, plus the `name_ms` written as
silence. `name passed` is how much of the name, up to the end of its "t",
lies after the cut and so reaches the transcriber; `first sound` is the
time from the cut to the question's first phone, below 0 when that much of
it was written as silence or never handed over. Then the turn end against
the last aligned word plus the patience, in the classes of 0.5.5's V1
(`releases/v0.5.5/vad-2026-10-27/turns.py`, outside the repository): `miss`
for a turn that heard no speech, `cut` for one that ended before the last
word did, `late` for one that ran to the cap or ended more than `LATE_MS`
after the last word plus the patience, `ok` otherwise, and `n/a` when the
wake came after the last word. V1 also called a turn a miss when its speech
began only after the last word; a report does not say when speech began,
so such a turn is classed here by its end. A turn the engine extended on a
trailing clause waits up to twice the patience and can read as late; a
replay without a cassette gives the transcriber no words to judge a clause
by, so none is extended there. A new or gone wake prints its take and the
take's `expect_wake`, and the same cut and turn.

**What a report must hold.** Today's report gives each wake's figures and
frame end. The turn's end and its reason come from a `turns` list beside a
recording's `wakes` (`{"n": 1, "end_sample": 640000, "reason":
"silence"}`), which the goldens never hold; a report without it prints the
turn as `unknown`. Keys this tool does not know are named when they change
and otherwise passed over.

**Transcripts.** `--transcripts-before` and `--transcripts-after` each take
a file of `{"<take id>": {"<transcriber>": "words"}}`, what each
transcriber made of that side's turn, and print the words beside the change.
A take that holds several wakes keys each one `<take id>#<n>` by the wake's
`n` (A13's `transcripts.json`, where `talk-5min/01` holds three); each side
looks up its own wake's `n` first, then the take id.

After the lines, a table: wakes on each side by what their take expected,
and the cut and turn classes of the wakes that changed, came or went.
`--markdown` prints both as Markdown for a pull request. The standard
library only. Exit 0 when explained, 2 when an input cannot be read.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import label as bank_labels  # noqa: E402  the labels' format and the name's vowels, beside this file
import manifest as bank_files  # noqa: E402  the bank's one reader

#: The patience of the soul `replay.py` writes (SOUL_YAML), in ms.
PATIENCE_MS = 900
#: V1's late margin: a turn ending this long after the last word plus the patience is late.
LATE_MS = 400
#: Two wakes outside every take are taken for the same wake within this.
OUTSIDE_PAIR_MS = 1000
#: The turn classes, in the order the table prints them.
CLASSES = ("ok", "late", "cut", "miss", "n/a", "unknown")
#: The figures a report gives per wake, with the words this tool prints for them.
FIGURES = {"lag_ms": "lag", "name_ms": "name cut", "level_ms": "level stop", "heard_ms": "heard"}
#: Keys of a wake that are read here; any other that changes is named.
KNOWN = {"n", "take", "wake_end_sample", "cut_short", "handover_sha256", "fed_sha256", "final", "cassette",
         *FIGURES}
#: Top-level report keys that are not run conditions.
NOT_CONDITIONS = {"recordings", "held", "unreleased", "misses"}


class ExplainError(Exception):
    """An input that cannot be read as what it should be."""


# ================================================================ inputs


def load_report(path: Path) -> dict[str, Any]:
    """A `replay.py --report` file, refused when it lacks what pairing needs."""
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise ExplainError(f"{path}: not a readable report: {exc}") from None
    recs = doc.get("recordings") if isinstance(doc, dict) else None
    if not isinstance(recs, dict):
        raise ExplainError(f"{path}: no `recordings` object, so not a replay.py --report file")
    for rid, rec in recs.items():
        wakes = rec.get("wakes") if isinstance(rec, dict) else None
        if not isinstance(wakes, list):
            raise ExplainError(f"{path}: recording {rid} has no `wakes` list")
        for w in wakes:
            if not isinstance(w, dict) or not isinstance(w.get("wake_end_sample"), int) or "take" not in w:
                raise ExplainError(f"{path}: recording {rid} has a wake without `take` and `wake_end_sample`")
        turns = rec.get("turns")
        if turns is not None and not (isinstance(turns, list)
                                      and all(isinstance(t, dict) and "n" in t for t in turns)):
            raise ExplainError(f"{path}: recording {rid} has a `turns` that is not a list of numbered turns")
    return doc


def load_transcripts(path: Path | None) -> dict[str, dict[str, str | None]]:
    """A transcript file, `{"<take id>": {"<transcriber>": "words"}}`, a key
    `<take id>#<n>` for one wake of several in a take; a top-level entry that
    is no object, such as a format line, is passed over."""
    if path is None:
        return {}
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise ExplainError(f"{path}: not a readable transcript file: {exc}") from None
    if not isinstance(doc, dict):
        raise ExplainError(f"{path}: a transcript file is an object keyed by take id")
    out: dict[str, dict[str, str | None]] = {}
    for tid, by in doc.items():
        if not isinstance(by, dict):
            continue
        if not all(isinstance(k, str) and (v is None or isinstance(v, str)) for k, v in by.items()):
            raise ExplainError(f"{path}: take {tid} maps a transcriber to something other than words")
        out[tid] = by
    return out


class Bank:
    """The manifests' takes and the labels, read once each."""

    def __init__(self, root: Path, labels: Path | None = None) -> None:
        try:
            self.docs = {doc["id"]: doc for _path, doc in bank_files.manifests(root)}
        except bank_files.BankError as exc:
            raise ExplainError(f"the bank: {exc}") from None
        self.takes = {t["id"]: t for doc in self.docs.values() for t in doc["takes"]}
        self.labels_dir = labels or root / "labels"
        self._labels: dict[str, tuple[dict | None, str | None]] = {}

    def rate(self, rid: str) -> int:
        doc = self.docs.get(rid)
        return int(doc["sample_rate"]) if doc else 16000

    def label(self, rid: str) -> tuple[dict | None, str | None]:
        """The recording's labels by take, or None and why there are none."""
        if rid not in self._labels:
            self._labels[rid] = self._read_label(rid)
        return self._labels[rid]

    def _read_label(self, rid: str) -> tuple[dict | None, str | None]:
        path = self.labels_dir / f"{rid}.json"
        if not path.is_file():
            return None, "no label"
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, ValueError):
            return None, "an unreadable label"
        if not isinstance(doc, dict) or doc.get("format") != bank_labels.LABEL_FORMAT:
            return None, f"a label not in {bank_labels.LABEL_FORMAT}"
        manifest = self.docs.get(rid)
        if manifest is None:
            return None, "no manifest in the bank"
        if doc.get("sha256") != manifest["sha256"]:
            return None, "a label made from another recording"
        return doc.get("takes") or {}, None


# ============================================================ one wake


def landmarks(label_take: dict | None) -> tuple[dict | None, str | None]:
    """The take's aligned phones of interest and its last word's end, in
    samples, or None and why: the "m", the vowel and the "t" of the name
    (each `[phone, start, end]`, as `label.place` finds them), the
    question's first phone and the start of the name."""
    if label_take is None:
        return None, "no label for the take"
    al = label_take.get("alignment")
    if not al:
        return None, "no alignment in the label"
    if al.get("failed"):
        return None, "the label's alignment failed"
    words = [w for w in al.get("words") or [] if w[0] not in ("<sil>", "<s>", "</s>")]
    phones = al.get("phones") or []
    out: dict[str, Any] = {"last_word_end": max((w[2] for w in words), default=None),
                           "first": al.get("first_phone"), "name_start": (al.get("name") or [None])[0],
                           "m": None, "vowel": None, "t": None}
    emet = next((w for w in words if w[0].startswith("emet")), None)
    if emet is not None:
        inside = [p for p in phones if emet[1] <= p[1] < emet[2]]
        for key, test in (("m", lambda p: p[0] == "M"), ("vowel", lambda p: p[0] in bank_labels.EMET_VOWELS),
                          ("t", lambda p: p[0] == "T")):
            found = [p for p in inside if test(p)]
            out[key] = found[-1] if found else None
    return out, None


def cut_sample(wake: dict, rate: int) -> int:
    """The first sample handed over as heard: the tail's start plus the
    part written as silence, or the frame end when nothing was handed over."""
    end = wake["wake_end_sample"]
    if wake.get("heard_ms") is None:
        return end
    heard = int(round(wake["heard_ms"] * rate / 1000.0))
    name = int(round((wake.get("name_ms") or 0.0) * rate / 1000.0))
    return end - heard + name


SPANS = (("m", "the m"), ("vowel", "the -met vowel"), ("t", "the t"), ("first", "the first sound"))


def where(cut: int, mk: dict, rate: int) -> str:
    """The landmark the cut falls in, or the nearest one before or after it."""
    ms = lambda n: round(n * 1000 / rate)  # noqa: E731
    spans = [(words, mk[key]) for key, words in SPANS if mk.get(key)]
    for words, p in spans:
        if p[1] <= cut < p[2]:
            return f"in {words} +{ms(cut - p[1])} ms"
    before = [(p[2], words) for words, p in spans if p[2] <= cut]
    if before:
        end, words = max(before)
        return f"after {words} +{ms(cut - end)} ms"
    if spans:
        start, words = min((p[1], words) for words, p in spans)
        return f"before {words} -{ms(start - cut)} ms"
    return "with no phone to place it by"


def turn_class(anchor: int, turn: dict | None, last_word_end: int | None, rate: int,
               patience_ms: int = PATIENCE_MS) -> tuple[str, float | None]:
    """V1's class of the turn and its end error in ms (the end less the last word's end and the patience)."""
    if turn is None or turn.get("end_sample") is None or last_word_end is None:
        return "unknown", None
    end = turn["end_sample"]
    err = (end - last_word_end) * 1000 / rate - patience_ms
    if anchor >= last_word_end:
        return "n/a", err
    if turn.get("reason") == "no_speech":
        return "miss", err
    if end < last_word_end:
        return "cut", err
    if turn.get("reason") == "too_long" or err > LATE_MS:
        return "late", err
    return "ok", err


def view(rid: str, wake: dict, turn: dict | None, bank: Bank) -> dict[str, Any]:
    """Everything one line says about one wake on one side."""
    rate = bank.rate(rid)
    tid = wake.get("take")
    take = bank.takes.get(tid) if tid else None
    labels, why = bank.label(rid)
    label_take = labels.get(tid) if labels is not None and tid else None
    mk, no_marks = landmarks(label_take)
    if tid is None:
        no_marks = "outside every take"
    elif labels is None:
        no_marks = why
    cut = cut_sample(wake, rate)
    v: dict[str, Any] = {
        "take": tid, "at_s": wake["wake_end_sample"] / rate, "rate": rate,
        "expect": None if take is None else take.get("expect_wake"),
        "excluded": None if take is None or not take.get("exclude") else take["exclude"].get("reason"),
        "cut": cut, "where": None, "name_passed_ms": None, "first_sound_ms": None, "no_marks": no_marks,
        "label_flagged": bool((label_take or {}).get("flags")),
    }
    if mk is not None:
        v["where"] = where(cut, mk, rate)
        t = mk.get("t")
        if t is not None:
            start = mk["name_start"] if mk.get("name_start") is not None else t[1]
            v["name_passed_ms"] = max(0, t[2] - max(cut, start)) * 1000 / rate
        if mk.get("first") is not None:
            v["first_sound_ms"] = (mk["first"][1] - cut) * 1000 / rate
    last = mk.get("last_word_end") if mk else None
    v["turn"], v["turn_err_ms"] = turn_class(wake["wake_end_sample"], turn, last, rate)
    v["turn_len_s"] = None if not turn or turn.get("end_sample") is None else \
        (turn["end_sample"] - wake["wake_end_sample"]) / rate
    return v


# ============================================================ pairing


def pair(old: list[dict], new: list[dict], window: int | None) -> list[tuple[dict | None, dict | None]]:
    """Two sides' wakes of one take paired in time order: as few left
    unpaired as can be, then the least distance between pairs. With a
    `window` in samples, wakes farther apart than it are never paired."""
    a = sorted(old, key=lambda w: w["wake_end_sample"])
    b = sorted(new, key=lambda w: w["wake_end_sample"])
    big = (len(a) + len(b) + 1, 0)
    best = [[big] * (len(b) + 1) for _ in range(len(a) + 1)]
    best[0][0] = (0, 0)
    for i in range(len(a) + 1):
        for j in range(len(b) + 1):
            here = best[i][j]
            if i < len(a):
                best[i + 1][j] = min(best[i + 1][j], (here[0] + 1, here[1]))
            if j < len(b):
                best[i][j + 1] = min(best[i][j + 1], (here[0] + 1, here[1]))
            if i < len(a) and j < len(b):
                gap = abs(a[i]["wake_end_sample"] - b[j]["wake_end_sample"])
                if window is None or gap <= window:
                    best[i + 1][j + 1] = min(best[i + 1][j + 1], (here[0], here[1] + gap))
    out: list[tuple[dict | None, dict | None]] = []
    i, j = len(a), len(b)
    while i or j:
        if i and j:
            gap = abs(a[i - 1]["wake_end_sample"] - b[j - 1]["wake_end_sample"])
            if (window is None or gap <= window) and best[i][j] == (best[i - 1][j - 1][0], best[i - 1][j - 1][1] + gap):
                out.append((a[i - 1], b[j - 1]))
                i, j = i - 1, j - 1
                continue
        if i and best[i][j] == (best[i - 1][j][0] + 1, best[i - 1][j][1]):
            out.append((a[i - 1], None))
            i -= 1
        else:
            out.append((None, b[j - 1]))
            j -= 1
    return out[::-1]


def pair_recording(old: list[dict], new: list[dict], rate: int) -> list[tuple[dict | None, dict | None]]:
    """Every wake of a recording paired by its take, in time order."""
    takes = list(dict.fromkeys([w.get("take") for w in old] + [w.get("take") for w in new]))
    out = []
    for tid in takes:
        window = None if tid is not None else OUTSIDE_PAIR_MS * rate // 1000
        out += pair([w for w in old if w.get("take") == tid], [w for w in new if w.get("take") == tid], window)
    return sorted(out, key=lambda ab: (ab[1] or ab[0])["wake_end_sample"])


# ============================================================ words


def _num(v: Any) -> str:
    return f"{v:.0f}" if isinstance(v, float) and v.is_integer() else str(v)


def figures(a: dict, b: dict, rate: int) -> list[str]:
    """What changed in a paired wake's own record, in words."""
    out = []
    if a["wake_end_sample"] != b["wake_end_sample"]:
        out.append(f"wake end {(b['wake_end_sample'] - a['wake_end_sample']) * 1000 / rate:+.0f} ms")
    for key, words in FIGURES.items():
        if a.get(key) != b.get(key):
            out.append(f"{words} {_num(a.get(key))} -> {_num(b.get(key))}")
    if a.get("cut_short") != b.get("cut_short"):
        out.append(f"cut short {a.get('cut_short')} -> {b.get('cut_short')}")
    if not out and a.get("handover_sha256") != b.get("handover_sha256"):
        out.append("the handover's bytes differ under the same figures")
    if a.get("handover_sha256") == b.get("handover_sha256") and a.get("fed_sha256") != b.get("fed_sha256"):
        out.append("the turn's bytes after the handover differ")
    for key in ("final", "cassette"):
        if a.get(key) != b.get(key):
            out.append(f"{key} {json.dumps(a.get(key))} -> {json.dumps(b.get(key))}")
    unknown = sorted(k for k in set(a) | set(b) if k not in KNOWN and a.get(k) != b.get(k))
    if unknown:
        out.append("also changed: " + ", ".join(unknown))
    return out


def _ms(v: float | None, sign: bool = False) -> str:
    if v is None:
        return "-"
    return f"{v:+.0f}" if sign else f"{v:.0f}"


def placement(v: dict) -> str:
    """The cut against the phones, or why it cannot be placed."""
    return v["where"] if v["where"] is not None else f"({v['no_marks']})"


def turn_words(v: dict) -> str:
    """The turn's class with its end error, or its length when it cannot be judged."""
    if v["turn"] == "unknown":
        return "unknown" if v["turn_len_s"] is None else f"unknown ({v['turn_len_s']:.2f} s long)"
    if v["turn"] == "n/a":
        return "n/a"
    return f"{v['turn']} {_ms(v['turn_err_ms'], True)} ms"


def said_by(w: dict | None, said: dict) -> dict:
    """Each transcriber's words for one wake's turn, keyed `<take>#<n>` by its own `n`, else by its take."""
    if w is None or not w.get("take"):
        return {}
    return said.get(f"{w['take']}#{w.get('n')}", said.get(w["take"])) or {}


def words_of(a: dict | None, b: dict | None, before: dict, after: dict) -> list[str]:
    """Each transcriber's words for a wake before and after, each side looked up by its own wake."""
    old_said, new_said = said_by(a, before), said_by(b, after)
    out = []
    for name in dict.fromkeys([*old_said, *new_said]):
        old = json.dumps(old_said[name]) if name in old_said else "-"
        new = json.dumps(new_said[name]) if name in new_said else "-"
        if a is not None and b is not None:
            out.append(f"{name} {old} -> {new}")
        else:
            out.append(f"{name} {new if a is None else old}")
    return out


def take_name(rid: str, v: dict) -> str:
    """The take's id, marked when its label asks a person to read it, or where a wake outside every take fell."""
    if not v["take"]:
        return f"{rid} at {v['at_s']:.2f} s (outside every take)"
    return v["take"] + (" (its label is flagged for reading)" if v["label_flagged"] else "")


def expect_words(v: dict) -> str:
    if v["take"] is None:
        return "no take"
    words = "expect_wake " + ("unknown" if v["expect"] is None else str(v["expect"]).lower())
    return words + (f", excluded ({v['excluded']})" if v["excluded"] else "")


# ============================================================ the whole


def explain(before: dict, after: dict, bank: Bank, said_before: dict | None = None,
            said_after: dict | None = None) -> dict[str, Any]:
    """The changes between two reports, each with both sides' views, and the counts for the table."""
    said_before, said_after = said_before or {}, said_after or {}
    changes: list[dict[str, Any]] = []
    recordings: list[dict[str, Any]] = []
    sides = {"before": [], "after": []}
    old_recs, new_recs = before["recordings"], after["recordings"]
    for rid in list(dict.fromkeys([*new_recs, *old_recs])):
        if rid not in old_recs or rid not in new_recs:
            recordings.append({"id": rid, "only": "after" if rid in new_recs else "before"})
            continue
        o, n = old_recs[rid], new_recs[rid]
        old_turns = {t["n"]: t for t in o.get("turns") or []}
        new_turns = {t["n"]: t for t in n.get("turns") or []}
        rate = bank.rate(rid)
        for w in o["wakes"]:
            sides["before"].append(view(rid, w, old_turns.get(w.get("n")), bank))
        for w in n["wakes"]:
            sides["after"].append(view(rid, w, new_turns.get(w.get("n")), bank))
        mine = []
        for a, b in pair_recording(o["wakes"], n["wakes"], rate):
            if a is not None and b is not None and {k: v for k, v in a.items() if k != "n"} == \
                    {k: v for k, v in b.items() if k != "n"}:
                continue
            va = None if a is None else view(rid, a, old_turns.get(a.get("n")), bank)
            vb = None if b is None else view(rid, b, new_turns.get(b.get("n")), bank)
            kind = "changed" if a and b else "new" if b else "gone"
            mine.append({"recording": rid, "kind": kind, "old": va, "new": vb,
                         "figures": figures(a, b, rate) if a and b else [],
                         "words": words_of(a, b, said_before, said_after)})
        fo, fn = o.get("footer") or {}, n.get("footer") or {}
        footer = [f"{k} {_num(fo.get(k))} -> {_num(fn.get(k))}" for k in dict.fromkeys([*fo, *fn])
                  if fo.get(k) != fn.get(k)]
        if mine or footer:
            recordings.append({"id": rid, "footer": footer, "changes": len(mine)})
        changes += mine
    return {"changes": changes, "recordings": recordings, "sides": sides,
            "conditions": conditions(before, after), "compared": sum(1 for r in old_recs if r in new_recs)}


def conditions(before: dict, after: dict) -> list[str]:
    """The run-wide keys that differ, a dict's keys one by one."""
    out = []
    for key in dict.fromkeys([*before, *after]):
        if key in NOT_CONDITIONS or before.get(key) == after.get(key):
            continue
        a, b = before.get(key), after.get(key)
        if isinstance(a, dict) and isinstance(b, dict):
            name = "" if key == "conditions" else f"{key}."
            for sub in dict.fromkeys([*a, *b]):
                if a.get(sub) != b.get(sub):
                    out.append(f"{name}{sub} {_short(a.get(sub))} -> {_short(b.get(sub))}")
        else:
            out.append(f"{key} {_short(a)} -> {_short(b)}")
    return out


def _short(v: Any) -> str:
    text = v if isinstance(v, str) else json.dumps(v)
    return text if len(text) <= 24 else text[:20] + "..."


def line(c: dict) -> str:
    """One change as one line of text."""
    a, b, rid = c["old"], c["new"], c["recording"]
    v = b or a
    head = take_name(rid, v)
    if c["kind"] == "changed":
        parts = ["; ".join(c["figures"]) or "no figure changed",
                 f"cut {placement(a)} -> {placement(b)}",
                 f"name passed {_ms(a['name_passed_ms'])} -> {_ms(b['name_passed_ms'])} ms",
                 f"first sound {_ms(a['first_sound_ms'], True)} -> {_ms(b['first_sound_ms'], True)} ms",
                 f"turn {turn_words(a)} -> {turn_words(b)}"]
        lead = f"{head}, changed"
    else:
        was = "" if c["kind"] == "new" else "was "
        parts = [expect_words(v), f"{was}cut {placement(v)}", f"name passed {_ms(v['name_passed_ms'])} ms",
                 f"first sound {_ms(v['first_sound_ms'], True)} ms", f"turn {turn_words(v)}"]
        lead = f"{head}, {'new wake' if c['kind'] == 'new' else 'wake gone'}"
    return f"{lead}: " + "; ".join(parts + c["words"])


def summary(ex: dict) -> list[tuple[str, str, str]]:
    """The table's rows, each a label with its before and after columns."""
    rows: list[tuple[str, str, str]] = []
    sb, sa = ex["sides"]["before"], ex["sides"]["after"]
    changes = ex["changes"]
    rows.append(("recordings in both reports", str(ex["compared"]), ""))
    rows.append(("recordings with a change", str(sum(1 for r in ex["recordings"] if r.get("changes"))), ""))
    for r in ex["recordings"]:
        if r.get("only"):
            rows.append((f"{r['id']}, in one report only", "yes" if r["only"] == "before" else "-",
                         "yes" if r["only"] == "after" else "-"))
    rows.append(("wakes", str(len(sb)), str(len(sa))))
    for words, test in (("on a take expecting a wake", lambda v: v["expect"] is True),
                        ("on a take expecting none", lambda v: v["expect"] is False),
                        ("outside every take", lambda v: v["take"] is None)):
        rows.append((f"  {words}", str(sum(1 for v in sb if test(v))), str(sum(1 for v in sa if test(v)))))
    count = {k: sum(1 for c in changes if c["kind"] == k) for k in ("changed", "new", "gone")}
    rows.append(("wakes changed", str(count["changed"]), str(count["changed"])))
    rows.append(("wakes gone, wakes new", str(count["gone"]), str(count["new"])))
    old = [c["old"] for c in changes if c["old"]]
    new = [c["new"] for c in changes if c["new"]]
    rows.append(("of those changed, gone or new:", "", ""))
    for words, test in (("  first sound whole", lambda v: v["first_sound_ms"] is not None and v["first_sound_ms"] >= 0),
                        ("  first sound cut into", lambda v: v["first_sound_ms"] is not None and v["first_sound_ms"] < 0),
                        ("  cut not placed", lambda v: v["where"] is None)):
        rows.append((words, str(sum(1 for v in old if test(v))), str(sum(1 for v in new if test(v)))))
    med = [[v["name_passed_ms"] for v in side if v["name_passed_ms"] is not None] for side in (old, new)]
    rows.append(("  name passed, median ms", *(f"{statistics.median(m):.0f}" if m else "-" for m in med)))
    for cls in CLASSES:
        n_old, n_new = sum(1 for v in old if v["turn"] == cls), sum(1 for v in new if v["turn"] == cls)
        if n_old or n_new or cls != "unknown":
            rows.append((f"  turn {cls}", str(n_old), str(n_new)))
    return rows


def render(ex: dict, before: str, after: str, markdown: bool) -> list[str]:
    """The lines to print, plain or Markdown."""
    out: list[str] = []
    if markdown:
        out += [f"**Golden diff explained**: before `{before}`, after `{after}`.", ""]
        out += [f"- Conditions: `{c}`" for c in ex["conditions"]]
        out += [f"- {r['id']}: footer " + ", ".join(r["footer"]) for r in ex["recordings"] if r.get("footer")]
        if ex["conditions"] or any(r.get("footer") for r in ex["recordings"]):
            out.append("")
        if ex["changes"]:
            out += ["| Take | Change | Figures | Cut | Name passed, ms | First sound, ms | Turn | Words |",
                    "|---|---|---|---|---|---|---|---|"]
            out += [_row(c) for c in ex["changes"]]
        else:
            out.append("No wake changed.")
        out += ["", "| | Before | After |", "|---|---|---|"]
        out += [f"| {_cell(k.strip()) if not k.startswith('  ') else '&nbsp;&nbsp;' + _cell(k.strip())} | {b} | {a} |"
                for k, b, a in summary(ex)]
        return out
    out.append(f"explain: before {before}, after {after}")
    out += [f"conditions: {c}" for c in ex["conditions"]]
    out += [f"{r['id']}: footer " + ", ".join(r["footer"]) for r in ex["recordings"] if r.get("footer")]
    out += [line(c) for c in ex["changes"]] or ["no wake changed"]
    rows = summary(ex)
    width = max(len(k) for k, _b, _a in rows)
    out += ["", f"{'':{width}}  {'before':>7}  {'after':>7}"]
    out += [f"{k:{width}}  {b:>7}  {a:>7}" for k, b, a in rows]
    return out


def _cell(text: str) -> str:
    return text.replace("|", "\\|")


def _row(c: dict) -> str:
    a, b, v = c["old"], c["new"], c["new"] or c["old"]
    if c["kind"] == "changed":
        cells = ["changed", "; ".join(c["figures"]), f"{placement(a)} -> {placement(b)}",
                 f"{_ms(a['name_passed_ms'])} -> {_ms(b['name_passed_ms'])}",
                 f"{_ms(a['first_sound_ms'], True)} -> {_ms(b['first_sound_ms'], True)}",
                 f"{turn_words(a)} -> {turn_words(b)}"]
    else:
        cells = [f"{'new' if c['kind'] == 'new' else 'gone'}, {expect_words(v)}", "", placement(v),
                 _ms(v["name_passed_ms"]), _ms(v["first_sound_ms"], True), turn_words(v)]
    return "| " + " | ".join(_cell(x) for x in [take_name(c["recording"], v), *cells, "; ".join(c["words"])]) + " |"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("before", type=Path, help="the replay.py --report file before the change")
    ap.add_argument("after", type=Path, help="the replay.py --report file after it")
    ap.add_argument("--bank", type=Path, help="the bank's root (default: Project Emet/voicebank, else ~/voicebank)")
    ap.add_argument("--labels", type=Path, help="where the labels are (default <bank>/labels)")
    ap.add_argument("--transcripts-before", type=Path, metavar="FILE", help="each transcriber's words before")
    ap.add_argument("--transcripts-after", type=Path, metavar="FILE", help="each transcriber's words after")
    ap.add_argument("--markdown", action="store_true", help="print Markdown for a pull request")
    args = ap.parse_args(argv)
    try:
        before, after = load_report(args.before), load_report(args.after)
        said_before, said_after = load_transcripts(args.transcripts_before), load_transcripts(args.transcripts_after)
        bank = Bank((args.bank or bank_labels.default_bank()).resolve(), args.labels)
    except ExplainError as exc:
        print(f"explain: {exc}", file=sys.stderr)
        return 2
    ex = explain(before, after, bank, said_before, said_after)
    for text in render(ex, args.before.name, args.after.name, args.markdown):
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
