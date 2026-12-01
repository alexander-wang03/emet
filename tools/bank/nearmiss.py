#!/usr/bin/env python3
"""List the dictionary words one phone edit from each word of the wake phrase, and count which of them wake an engine.

    python tools/bank/nearmiss.py [--phrase "hey emet"] [--dict FILE] [--lm FILE] [--every-word]
    python tools/bank/nearmiss.py --write [--to FILE]
    python tools/bank/nearmiss.py --check [--to FILE]
    python tools/bank/nearmiss.py --count BANK --report ENGINE[:NOTE]=FILE [...] [--out DIR]

WK2's first stage. A household finds the names that trip the robot: the
soak's decoys woke pocketsphinx on "hey Emily" and sherpa-onnx on "hey
emma" (0.5.5, `releases/v0.5.5/wake-3m-2026-10-27/result.md`, "The
answer" and section 1). This finds them before a household does.

**The list.** Each word of the phrase is spelled as the wake engine
spells it: the pronouncing dictionary's own entries, and for a word it
lacks, such as "emet", `SHIPPED_LEXICON` in `emet_hal/pocketsphinx_wake.py`
(read from its source by `label.shipped_lexicon`). A near miss is a
dictionary word one phone substitution, insertion or deletion from a
spelling of a word of the phrase. A word with a spelling equal to one of
the phrase word's is a homophone ("hay" for "hey"), which the engine
should wake on, so it is left out. Words that sound the same are one near
miss, listed under the sound: words of SHORT letters or more first, then
the most common, and the first is the one the decoy set says.

The dictionary is `cmudict-en-us.dict` and "most common" is the unigram
probability of `en-us.lm.bin`, both as pocketsphinx 5.1.1 ships them in
its `model/en-us/` folder (CMU Sphinx, BSD-2-Clause, the wheel's
`licenses/LICENSE`, read 2026-12-01). Neither is copied here: the tool
reads them from the installed package, and `--write` records their sha256.

**The decoy set.** `--write` writes `generated/nearmiss.json`, a phrase
list in `phrases.json`'s format that the generated bank's `nearmiss` set
says (`generated/sets.json`): the phrase with one word swapped for each
near miss's most common word ("say emet", "hey emit"), and the phrase
itself, first and last, as controls that should wake it. It is a list of
its own because `sets.json` gives phrase k to part k modulo the parts, so
a decoy appended to `phrases.json` would move every existing generated
recording and golden. `--check` says whether the file is what `--write`
would write now.

The idea of confusable negatives said by a voice is LLM-Synth4KWS (Zhu,
Wang, Agarwal and Partridge, Interspeech 2025, arXiv 2505.22995), where a
language model lists the confusable keywords; here the pronouncing
dictionary lists them. `--count` splits the count by where in the phrase
the edit falls, after the prefix bias that Liu, Huang and Quan report
("No Word Left Behind", 2026, arXiv 2602.08930): their keyword models
over-weight a phrase's first phonemes, so a decoy that keeps the start
fires more. Both papers' records verified 2026-12-01 at export.arxiv.org;
their licences are unread (unverified). Ideas only, no text or code.

**The count.** `--count BANK` reads a built `nearmiss` set and the
`--report` file of one `replay.py` run per engine, and prints and writes,
per near miss, in how many of its takes each engine woke, beside the
controls each engine woke on. Generated speech in a simulated room
screens a phrase; it gives no false-wake rate for a real room
(`generate.py`, "What it may decide").

The standard library only, and pocketsphinx when the dictionary is read
from it.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

HERE = Path(__file__).resolve().parent
DATA = HERE / "generated"
OUT = DATA / "nearmiss.json"
sys.path.insert(0, str(HERE))

import manifest as bank_files  # noqa: E402  the bank's one reader and writer, beside this file

__all__ = [
    "NearMissError", "Near", "read_dictionary", "one_edit", "spellings", "near_misses", "decoy_list",
    "count", "write_counts", "main",
]

#: The phrase the reference soul answers to (emet-sdk/examples/emet-soul.yaml).
PHRASE = "hey emet"

#: The phrase list's format, the one `generate.py` reads.
PHRASES_FORMAT = "emet-generated-phrases/1"

#: A word the decoy set may say: letters only, so no "'em", "a." or "a's".
WORD = re.compile(r"[a-z]+")

#: pocketsphinx writes a word's second pronunciation as `word(2)`.
ALTERNATE = re.compile(r"\(\d+\)$")

#: A take's slot in the decoy set. A wake that hears no question waits 2.5 s
#: for one (`turn.py`, lead_in_ms) before the engine listens again, so a
#: decoy that wakes it must still leave the next take heard; the wake
#: phrase alone has 6.0 s in `phrases.json` for the same reason.
SLOT_S = 6.0

#: A word of one or two letters is often a letter's name or an abbreviation
#: ("k", "fe", "ne"), which a voice may read with another sound than the
#: dictionary's, so a sound's longer words come first when it has one.
SHORT = 3

Pron = tuple[str, ...]


class NearMissError(RuntimeError):
    """A phrase, a dictionary or a report the tool cannot use."""


@dataclass(frozen=True)
class Near:
    """One near miss, a sound one phone edit from a spelling of one word of the phrase."""

    index: int          # which word of the phrase, from 0
    replaces: str       # that word
    sound: Pron         # the near miss's pronunciation
    words: tuple[str, ...]  # every dictionary word said that way, in near_misses' order
    spelling: Pron      # the spelling of `replaces` it is one edit from
    edit: tuple[str, int, str | None, str | None]  # (kind, place in the word from 1, old phone, new phone)
    at: int             # the edit's place in the whole phrase, counted in phones from 1

    @property
    def word(self) -> str:
        return self.words[0]


# ============================================================== the list


def read_dictionary(path: Path) -> dict[str, list[Pron]]:
    """A pronouncing dictionary in pocketsphinx's form, `word PH PH`, one
    line a pronunciation, `word(2)` for the second: {word: [pronunciations]}."""
    out: dict[str, list[Pron]] = {}
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise NearMissError(f"{path}: not a readable dictionary: {exc}") from None
    for n, line in enumerate(text.splitlines(), 1):
        fields = line.split()
        if not fields or line.startswith(";;;"):
            continue
        if len(fields) < 2:
            raise NearMissError(f"{path}, line {n}: a word with no phones")
        word = ALTERNATE.sub("", fields[0]).lower()
        out.setdefault(word, []).append(tuple(fields[1:]))
    if not out:
        raise NearMissError(f"{path}: no word in it")
    return out


def one_edit(a: Pron, b: Pron) -> tuple[str, int, str | None, str | None] | None:
    """How `a` becomes `b` by one phone substituted, inserted or deleted,
    as (kind, place in `a` counted from 1, old phone, new phone); None when
    they are the same or further apart."""
    if a == b:
        return None
    if len(a) == len(b):
        differ = [i for i, (x, y) in enumerate(zip(a, b)) if x != y]
        return ("substitute", differ[0] + 1, a[differ[0]], b[differ[0]]) if len(differ) == 1 else None
    if len(b) == len(a) + 1:
        for i in range(len(b)):
            if b[:i] + b[i + 1:] == a:
                return ("insert", i + 1, None, b[i])
        return None
    if len(a) == len(b) + 1:
        for i in range(len(a)):
            if a[:i] + a[i + 1:] == b:
                return ("delete", i + 1, a[i], None)
    return None


def spellings(phrase: str, dictionary: dict[str, list[Pron]],
              lexicon: dict[str, Iterable[str]]) -> list[tuple[str, list[Pron]]]:
    """Each word of the phrase with every spelling the wake engine gives it:
    the dictionary's, or for a word the dictionary lacks, the lexicon's, as
    `pocketsphinx_wake.PocketSphinxWake._teach` does."""
    out = []
    for word in phrase.lower().split():
        prons = dictionary.get(word) or [tuple(p.split()) for p in lexicon.get(word, ())]
        if not prons:
            raise NearMissError(f"no pronunciation for {word!r}: it is in neither the dictionary nor the lexicon")
        out.append((word, prons))
    if not out:
        raise NearMissError("the phrase has no word")
    return out


def near_misses(spelled: list[tuple[str, list[Pron]]], dictionary: dict[str, list[Pron]],
                rank: Callable[[str], float]) -> list[Near]:
    """Every near miss of every word of the phrase, one a sound.

    `rank` gives a word's commonness, higher first. The words of one sound
    are ordered with words of SHORT letters or more first, then by `rank`,
    then alphabetically, so the first is the one the decoy set says. The
    list is ordered by the phrase's word, then by where the edit falls, then
    by the sound."""
    found: dict[tuple[int, Pron], dict[str, Any]] = {}
    offset = 0
    for index, (word, prons) in enumerate(spelled):
        for other, other_prons in dictionary.items():
            if other == word or not WORD.fullmatch(other) or any(p in prons for p in other_prons):
                continue
            for sound in other_prons:
                for spelling in prons:
                    edit = one_edit(spelling, sound)
                    if edit is None:
                        continue
                    entry = found.setdefault((index, sound), {"spelling": spelling, "edit": edit, "words": set()})
                    entry["words"].add(other)
                    break
        for (i, sound), entry in found.items():
            if i == index and "at" not in entry:
                entry["at"] = offset + entry["edit"][1]
        offset += len(prons[0])
    out = []
    for (index, sound), entry in found.items():
        words = tuple(sorted(entry["words"], key=lambda w: (len(w) < SHORT, -rank(w), w)))
        out.append(Near(index=index, replaces=spelled[index][0], sound=sound, words=words,
                        spelling=entry["spelling"], edit=entry["edit"], at=entry["at"]))
    return sorted(out, key=lambda n: (n.index, n.at, n.sound))


def said(phrase: str, near: Near) -> str:
    """The phrase with the near miss's first word in place of the word it is near."""
    words = phrase.lower().split()
    words[near.index] = near.word
    return " ".join(words)


def edit_words(near: Near) -> str:
    kind, place, old, new = near.edit
    if kind == "substitute":
        return f"{old} becomes {new}, phone {place} of {near.replaces}"
    if kind == "insert":
        return f"{new} added at phone {place} of {near.replaces}"
    return f"{old} dropped, phone {place} of {near.replaces}"


# ================================================= the dictionary's source


def pocketsphinx_model() -> Path:
    """pocketsphinx's `model/en-us` folder, found without importing it."""
    spec = importlib.util.find_spec("pocketsphinx")
    if spec is None or not spec.submodule_search_locations:
        raise NearMissError("pocketsphinx is not installed (pip install 'emet-hal[wake]'), and its dictionary "
                            "and language model are what this reads; or name them with --dict and --lm")
    return Path(list(spec.submodule_search_locations)[0]) / "model" / "en-us"


def pocketsphinx_version() -> str | None:
    try:
        from importlib.metadata import version

        return version("pocketsphinx")
    except Exception:  # noqa: BLE001  a version is a record, never a reason to stop
        return None


def lm_rank(path: Path) -> Callable[[str], float]:
    """A word's unigram log probability in pocketsphinx's language model,
    higher for a more common word; a word the model lacks reads very low.
    Only the model is read: no decoder starts and no audio device opens."""
    try:
        import pocketsphinx
    except ImportError:
        raise NearMissError("--lm is read through pocketsphinx, which is not installed") from None
    model = pocketsphinx.NGramModel.readfile(str(path))
    cache: dict[str, float] = {}

    def rank(word: str) -> float:
        if word not in cache:
            cache[word] = float(model.prob([word]))
        return cache[word]

    return rank


def sha256_of(path: Path) -> str:
    return bank_files.sha256_file(Path(path))


def text_sha256_of(path: Path) -> str:
    """A text file's sha256 with its line ends as LF, as generate.py's `text_sha256` takes it.

    pocketsphinx 5.1.1's Windows wheel ships `cmudict-en-us.dict` with CRLF
    line ends and its Linux wheels with LF (sha256 f25c7729 and 20b5c293 of
    the same words, read 2026-12-01 on the laptop and the Pi), so a raw hash
    named the platform that wrote the list and failed GitHub's Linux job.
    """
    return hashlib.sha256(Path(path).read_bytes().replace(b"\r\n", b"\n")).hexdigest()


# ============================================================ the decoy set


def decoy_list(phrase: str, nears: list[Near], made: dict[str, Any]) -> dict[str, Any]:
    """The decoy set's phrase list: the phrase first, every near miss said in
    the phrase, grouped by the word it replaces, and the phrase twice last."""
    def control(n: int, ends: str) -> dict[str, Any]:
        return {"id": f"control-{n}", "text": phrase, "question": None, "first_sound": None, "ends": ends}

    groups: list[dict[str, Any]] = [{
        "id": "control-first", "kind": "wake_pause", "slot_s": SLOT_S,
        "source": "generated/phrases.json, group wake",
        "note": "the wake phrase alone, which should wake it, before the near misses",
        "phrases": [control(1, ".")],
    }]
    for index, word in enumerate(phrase.lower().split()):
        mine: dict[str, dict[str, Any]] = {}
        for n in (n for n in nears if n.index == index):
            text = said(phrase, n)
            if text in mine:
                # One word with two near sounds ("empt", EH M P T and EH M T) is one decoy.
                mine[text].setdefault("other_sounds", []).append(" ".join(n.sound))
                continue
            mine[text] = {
                "id": f"{word}-{n.word}", "text": text, "question": None, "first_sound": None,
                "ends": ".", "word": n.word, "replaces": word, "sound": " ".join(n.sound),
                "spelling": " ".join(n.spelling),
                "edit": {"kind": n.edit[0], "place": n.edit[1], "old": n.edit[2], "new": n.edit[3]},
                "at": n.at, "also": list(n.words[1:]),
            }
        if not mine:
            continue
        groups.append({
            "id": f"near-{word}", "kind": "decoy", "slot_s": SLOT_S,
            "source": "tools/bank/nearmiss.py, from pocketsphinx's cmudict-en-us.dict",
            "note": f"the phrase with {word!r} swapped for a word one phone edit from it",
            "phrases": list(mine.values()),
        })
    groups.append({
        "id": "control-last", "kind": "wake_pause", "slot_s": SLOT_S,
        "source": "generated/phrases.json, group wake",
        "note": "the wake phrase alone, which should wake it, after the near misses",
        "phrases": [control(2, "!"), control(3, "?")],
    })
    return {
        "format": PHRASES_FORMAT,
        "note": ("What the generated bank's nearmiss set says (WK2 stage 1). Written by tools/bank/nearmiss.py "
                 "--write and never by hand: `--check` says whether it is still what the tool writes. Each decoy "
                 "is the phrase with one word swapped for the most common dictionary word one phone edit from it; "
                 "`also` lists the other words said the same way, and `at` is the edit's place in the phrase in "
                 "phones from 1. A word that sounds the same as the phrase's word is left out, since the engine "
                 "should wake on it. The phrase alone, first and last, is a control that should wake it."),
        "wake": phrase,
        "say_as": {},
        "made": made,
        "groups": groups,
    }


def dump(doc: dict[str, Any]) -> str:
    return json.dumps(doc, indent=2, ensure_ascii=False) + "\n"


# ================================================================ the count


def _report(label: str, path: Path) -> dict[str, Any]:
    """A replay report, held to the engine its label names: `ENGINE`, or
    `ENGINE:NOTE` for a second run of one engine under other params."""
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise NearMissError(f"{path}: not a readable replay report: {exc}") from None
    if not isinstance(doc, dict) or not isinstance(doc.get("recordings"), dict):
        raise NearMissError(f"{path}: not a replay.py --report file (no recordings)")
    named = doc.get("engine")
    if named is not None and label.split(":", 1)[0] != named:
        raise NearMissError(f"{path} is a replay through {named}, and it was given as {label}")
    return doc


def count(bank: Path, reports: dict[str, Path], phrases: dict[str, Any]) -> dict[str, Any]:
    """Per near miss and per engine, the takes that woke it, from a built
    nearmiss set and one replay report per engine.

    Every recording of the bank must be in every report, and no report may
    hold a recording the bank lacks, or the count would be short."""
    by_phrase = {p["id"]: (g, p) for g in phrases["groups"] for p in g["phrases"]}
    docs = {doc["id"]: doc for _path, doc in bank_files.manifests(Path(bank))}
    if not docs:
        raise NearMissError(f"{bank}: no recording in it")
    takes: dict[str, dict[str, Any]] = {}
    for rid, doc in docs.items():
        made = (doc.get("generated") or {}).get("takes") or {}
        for take in doc["takes"]:
            pid = (made.get(take["id"]) or {}).get("phrase")
            if pid not in by_phrase:
                raise NearMissError(f"{rid}: take {take['id']} says {pid!r}, which the phrase list does not have: "
                                    "a bank built from another list")
            takes[take["id"]] = {"phrase": pid, "recording": rid, "expect_wake": take["expect_wake"],
                                 "condition": doc["position"].rsplit(" ", 1)[-1], "speaker": doc["speaker"]}
    engines: dict[str, dict[str, Any]] = {}
    for label, path in reports.items():
        doc = _report(label, path)
        missing = sorted(set(docs) - set(doc["recordings"]))
        extra = sorted(set(doc["recordings"]) - set(docs))
        if missing or extra:
            raise NearMissError(f"{path}: the report and the bank hold other recordings"
                                + (f"; not replayed: {', '.join(missing)}" if missing else "")
                                + (f"; not in the bank: {', '.join(extra)}" if extra else ""))
        fired: dict[str, int] = {}
        outside = 0
        for rid, rec in doc["recordings"].items():
            for wake in rec.get("wakes") or []:
                if wake.get("take") in takes:
                    fired[wake["take"]] = fired.get(wake["take"], 0) + 1
                else:
                    outside += 1
        engines[label] = {"conditions": doc.get("conditions"), "platform": doc.get("platform"),
                          "fired": fired, "outside": outside}
    rows = []
    for pid, (group, phrase) in by_phrase.items():
        mine = [tid for tid, t in takes.items() if t["phrase"] == pid]
        rows.append({
            "phrase": pid, "text": phrase["text"], "group": group["id"], "kind": group["kind"],
            "word": phrase.get("word"), "replaces": phrase.get("replaces"), "sound": phrase.get("sound"),
            "edit": phrase.get("edit"), "at": phrase.get("at"), "takes": len(mine),
            "woke": {e: sum(1 for tid in mine if tid in engines[e]["fired"]) for e in engines},
            "by_condition": {e: _split(mine, takes, engines[e]["fired"], "condition") for e in engines},
        })
    return {"bank": Path(bank).name, "recordings": len(docs), "takes": len(takes),
            "engines": {e: {k: v for k, v in info.items() if k != "fired"} for e, info in engines.items()},
            "rows": rows, "summary": _summary(rows, list(engines))}


def _split(mine: list[str], takes: dict[str, dict[str, Any]], fired: dict[str, int], key: str) -> dict[str, list[int]]:
    out: dict[str, list[int]] = {}
    for tid in mine:
        cell = out.setdefault(takes[tid][key], [0, 0])
        cell[0] += 1 if tid in fired else 0
        cell[1] += 1
    return dict(sorted(out.items()))


def _summary(rows: list[dict[str, Any]], engines: list[str]) -> dict[str, Any]:
    """Totals per engine: the controls, the decoys, both by the room's
    condition, and the decoys split by the word they replace, the kind of
    edit and its place in the phrase."""
    def total(selected: list[dict[str, Any]]) -> dict[str, Any]:
        return {"phrases": len(selected), "takes": sum(r["takes"] for r in selected),
                "woke": {e: sum(r["woke"][e] for r in selected) for e in engines},
                "phrases_that_woke": {e: sum(1 for r in selected if r["woke"][e]) for e in engines}}

    decoys = [r for r in rows if r["kind"] == "decoy"]
    controls = [r for r in rows if r["kind"] != "decoy"]
    out: dict[str, Any] = {"controls": total(controls), "decoys": total(decoys), "by_word": {}, "by_edit": {},
                           "by_place": {}}
    for r in decoys:
        for key, value in (("by_word", r["replaces"]), ("by_edit", r["edit"]["kind"]), ("by_place", str(r["at"]))):
            out[key].setdefault(value, []).append(r)
    for key in ("by_word", "by_edit", "by_place"):
        out[key] = {k: total(v) for k, v in sorted(out[key].items(), key=lambda kv: (len(kv[0]), kv[0]))}
    conditions = sorted({c for r in rows for e in engines for c in r["by_condition"][e]})
    out["by_condition"] = {
        c: {side: {e: [sum(r["by_condition"][e].get(c, [0, 0])[i] for r in chosen) for i in (0, 1)]
                   for e in engines}
            for side, chosen in (("controls", controls), ("decoys", decoys))}
        for c in conditions}
    return out


def markdown(result: dict[str, Any], phrase: str) -> str:
    engines = list(result["engines"])
    s = result["summary"]

    def cell(t: dict[str, Any], e: str) -> str:
        return f"{t['woke'][e]} of {t['takes']}"

    lines = [
        f"# Near misses of \"{phrase}\": the takes each engine woke on",
        "",
        f"Bank `{result['bank']}`: {result['recordings']} recordings, {result['takes']} takes. Written by "
        "`tools/bank/nearmiss.py --count`. Generated speech in simulated rooms: a screen, never a false-wake "
        "rate for a real room.",
        "",
        "| Engine | Conditions | Wakes outside any take |",
        "|---|---|---|",
        *[f"| {e} | {json.dumps(info['conditions'], sort_keys=True) if info['conditions'] else 'not given'} | "
          f"{info['outside']} |" for e, info in result["engines"].items()],
        "",
        "## Totals",
        "",
        "| | Phrases | " + " | ".join(f"{e}: takes woken | {e}: phrases that woke" for e in engines) + " |",
        "|---|---|" + "---|---|" * len(engines),
        *[f"| {name} | {t['phrases']} | " + " | ".join(f"{cell(t, e)} | {t['phrases_that_woke'][e]} of "
                                                        f"{t['phrases']}" for e in engines) + " |"
          for name, t in (("controls (should wake)", s["controls"]), ("near misses (should not)", s["decoys"]))],
        "",
    ]
    lines += ["## By the room's condition", "",
              "| Condition | " + " | ".join(f"{e}: controls woken | {e}: near misses woken" for e in engines) + " |",
              "|---|" + "---|---|" * len(engines),
              *[f"| {c} | " + " | ".join(f"{t['controls'][e][0]} of {t['controls'][e][1]} | "
                                         f"{t['decoys'][e][0]} of {t['decoys'][e][1]}" for e in engines) + " |"
                for c, t in s["by_condition"].items()], ""]
    for key, title in (("by_word", "Near misses by the word they replace"),
                       ("by_edit", "Near misses by the kind of edit"),
                       ("by_place", "Near misses by the edit's place in the phrase, in phones from 1")):
        lines += [f"## {title}", "", "| | Phrases | " + " | ".join(f"{e}: takes woken" for e in engines) + " |",
                  "|---|---|" + "---|" * len(engines),
                  *[f"| {k} | {t['phrases']} | " + " | ".join(cell(t, e) for e in engines) + " |"
                    for k, t in s[key].items()], ""]
    lines += ["## Every phrase", "",
              "| Phrase | Said | Sound | Edit | " + " | ".join(f"{e}: woke" for e in engines) + " |",
              "|---|---|---|---|" + "---|" * len(engines)]
    for r in result["rows"]:
        edit = "control" if r["edit"] is None else f"{r['edit']['kind']} at {r['at']}"
        lines.append(f"| {r['phrase']} | {r['text']} | {r['sound'] or ''} | {edit} | "
                     + " | ".join(f"{r['woke'][e]} of {r['takes']}" for e in engines) + " |")
    return "\n".join(lines) + "\n"


def write_counts(result: dict[str, Any], out: Path, phrase: str) -> tuple[Path, Path]:
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    as_json, as_md = out / "counts.json", out / "counts.md"
    as_json.write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8", newline="\n")
    as_md.write_text(markdown(result, phrase), encoding="utf-8", newline="\n")
    return as_json, as_md


# ============================================================== the command


def build_list(phrase: str, dict_path: Path | None, lm_path: Path | None,
               lexicon: dict[str, Iterable[str]] | None = None,
               rank: Callable[[str], float] | None = None) -> tuple[list[Near], dict[str, Any]]:
    """The near misses of `phrase` and the record of what made them."""
    if dict_path is None or (lm_path is None and rank is None):
        model = pocketsphinx_model()
        dict_path = dict_path or model / "cmudict-en-us.dict"
        lm_path = lm_path or model / "en-us.lm.bin"
    if lexicon is None:
        import label

        lexicon = label.shipped_lexicon()
    dictionary = read_dictionary(dict_path)
    spelled = spellings(phrase, dictionary, lexicon)
    nears = near_misses(spelled, dictionary, rank or lm_rank(lm_path))
    made = {
        "by": "tools/bank/nearmiss.py",
        "pocketsphinx": pocketsphinx_version(),
        "dictionary": {"name": Path(dict_path).name, "sha256": text_sha256_of(dict_path)},
        "rank": ({"name": Path(lm_path).name, "sha256": sha256_of(lm_path), "by": "unigram log probability"}
                 if lm_path is not None else None),
        "spellings": {word: [" ".join(p) for p in prons] for word, prons in spelled},
        "near_misses": {word: sum(1 for n in nears if n.index == i) for i, (word, _p) in enumerate(spelled)},
        "words": {word: len({w for n in nears if n.index == i for w in n.words}) for i, (word, _p) in enumerate(spelled)},
    }
    return nears, made


def _report_arg(text: str) -> tuple[str, Path]:
    label, sep, path = text.partition("=")
    if not sep or not label or not path:
        raise argparse.ArgumentTypeError("--report is ENGINE=FILE, such as pocketsphinx=report.json")
    return label, Path(path)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--phrase", default=PHRASE, help="the wake phrase (default %(default)r)")
    ap.add_argument("--dict", type=Path, help="a pronouncing dictionary (default: pocketsphinx's cmudict-en-us.dict)")
    ap.add_argument("--lm", type=Path, help="the language model that ranks words (default: pocketsphinx's "
                                            "en-us.lm.bin)")
    ap.add_argument("--every-word", action="store_true", help="print every word of each sound, not only the first")
    ap.add_argument("--write", action="store_true", help="write the decoy set's phrase list")
    ap.add_argument("--check", action="store_true", help="exit 1 when the phrase list is not what --write writes")
    ap.add_argument("--to", type=Path, default=OUT, help="the phrase list (default %(default)s)")
    ap.add_argument("--count", type=Path, metavar="BANK", help="count the takes each engine woke on in a built "
                                                               "nearmiss set")
    ap.add_argument("--report", type=_report_arg, action="append", default=[], metavar="ENGINE=FILE",
                    help="a replay.py --report file of BANK through ENGINE, or ENGINE:NOTE for a second run of "
                         "one engine; one a label")
    ap.add_argument("--out", type=Path, metavar="DIR", help="where --count writes counts.json and counts.md")
    args = ap.parse_args(argv)
    try:
        if args.count:
            if not args.report:
                ap.error("--count needs at least one --report ENGINE=FILE")
            reports = dict(args.report)
            if len(reports) != len(args.report):
                ap.error("one --report a label")
            phrases = json.loads(args.to.read_text(encoding="utf-8"))
            result = count(args.count, reports, phrases)
            text = markdown(result, phrases.get("wake", args.phrase))
            if args.out:
                for path in write_counts(result, args.out, phrases.get("wake", args.phrase)):
                    print(f"nearmiss: wrote {path}")
            else:
                print(text, end="")
            return 0
        nears, made = build_list(args.phrase, args.dict, args.lm)
        if args.write or args.check:
            doc = decoy_list(args.phrase, nears, made)
            text = dump(doc)
            if args.check:
                now = args.to.read_text(encoding="utf-8").replace("\r\n", "\n") if args.to.is_file() else None
                if now == text:
                    print(f"nearmiss: {args.to.name} is what --write writes from this dictionary")
                    return 0
                print(f"nearmiss: {args.to} is not what --write writes from this dictionary; write it again "
                      "with --write, and build and replay the nearmiss set again", file=sys.stderr)
                return 1
            args.to.write_text(text, encoding="utf-8", newline="\n")
            every = sum(len(g["phrases"]) for g in doc["groups"])
            decoys = sum(len(g["phrases"]) for g in doc["groups"] if g["kind"] == "decoy")
            print(f"nearmiss: wrote {args.to}, {decoys} decoys for {len(nears)} near sounds, and "
                  f"{every - decoys} controls")
            return 0
        for word, spelled in made["spellings"].items():
            mine = [n for n in nears if n.replaces == word]
            print(f"{word} ({' or '.join(spelled)}): {len(mine)} near misses, {made['words'][word]} words")
            for n in mine:
                more = (" " + " ".join(n.words[1:])) if args.every_word and len(n.words) > 1 else (
                    f" (and {len(n.words) - 1} more)" if len(n.words) > 1 else "")
                print(f"  {' '.join(n.sound):<16} {n.word}{more}; {edit_words(n)}")
        return 0
    except NearMissError as exc:
        print(f"nearmiss: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
