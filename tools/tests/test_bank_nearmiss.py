"""The near-miss tool, `tools/bank/nearmiss.py`, the generated bank's set with its own phrases, and the public store.

Nothing here needs Piper, numpy, pocketsphinx or the network. The
dictionary is a few lines written here; the voice is the tone of
`test_bank_generate.py`. The test that reads pocketsphinx's own
dictionary and language model skips without it, and the one that holds
the store's hashes to the packed assets skips without
`Project Emet/genbank/release/`.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import pytest

import check as bank_check
import generate as gen
import label
import manifest as bank_files
import nearmiss as nm
from test_bank_generate import PHRASES, ROOMS, SETS, Lists, fake_voice
from test_ci import ci

REPO = Path(__file__).resolve().parents[2]
DATA = REPO / "tools" / "bank" / "generated"

DICTIONARY = """\
'em AH M
a AH
a(2) EY
a. EY
bay B EY
bey B EY
day D EY
hay HH EY
he HH IY
hee HH IY
heigh HH EY
heigh(2) HH AY
hey HH EY
hate HH EY T
emit IH M IH T
emmett EH M IH T
met M EH T
empt EH M P T
empt(2) EH M T
helmet HH EH L M AH T
"""

LEXICON = {"emet": ("EH M EH T", "IH M EH T")}

#: Commonness for the tests: higher is more common, as the language model's log probability is.
RANK = {"a": 9, "day": 8, "he": 7, "met": 6, "bay": 5, "bey": 5, "hee": 1}


def rank(word: str) -> float:
    return float(RANK.get(word, 0))


@pytest.fixture
def dictionary(tmp_path) -> dict:
    path = tmp_path / "test.dict"
    path.write_text(DICTIONARY, encoding="utf-8")
    return nm.read_dictionary(path)


def nears_of(dictionary: dict) -> list[nm.Near]:
    return nm.near_misses(nm.spellings("hey emet", dictionary, LEXICON), dictionary, rank)


# =============================================================== the list


@pytest.mark.parametrize("a, b, edit", [
    (("HH", "EY"), ("B", "EY"), ("substitute", 1, "HH", "B")),
    (("HH", "EY"), ("HH", "EY", "T"), ("insert", 3, None, "T")),
    (("EH", "M", "EH", "T"), ("M", "EH", "T"), ("delete", 1, "EH", None)),
    (("HH", "EY"), ("HH", "EY"), None),
    (("HH", "EY"), ("B", "AY"), None),
    (("HH", "EY"), ("HH", "EY", "T", "S"), None),
    (("EH", "M", "EH", "T"), ("M", "T"), None),
])
def test_one_edit_names_the_one_phone_that_differs(a, b, edit):
    assert nm.one_edit(a, b) == edit


def test_the_dictionary_keeps_each_pronunciation_of_a_word(dictionary, tmp_path):
    assert dictionary["a"] == [("AH",), ("EY",)] and dictionary["empt"] == [("EH", "M", "P", "T"), ("EH", "M", "T")]
    broken = tmp_path / "broken.dict"
    broken.write_text("hey\n", encoding="utf-8")
    with pytest.raises(nm.NearMissError, match="line 1: a word with no phones"):
        nm.read_dictionary(broken)


def test_each_word_is_spelled_as_the_wake_engine_spells_it(dictionary):
    """The dictionary's entries first, and the lexicon only for a word the
    dictionary lacks, as `PocketSphinxWake._teach` does."""
    assert nm.spellings("hey emet", dictionary, LEXICON) == [
        ("hey", [("HH", "EY")]), ("emet", [("EH", "M", "EH", "T"), ("IH", "M", "EH", "T")])]
    assert nm.spellings("hey emet", dictionary, {**LEXICON, "hey": ("HH AY",)})[0] == ("hey", [("HH", "EY")])
    with pytest.raises(nm.NearMissError, match="no pronunciation for 'barnaby'"):
        nm.spellings("hey barnaby", dictionary, LEXICON)


def test_a_near_miss_is_one_edit_away_and_never_a_homophone(dictionary):
    """"hay" sounds as "hey" does, so the engine should wake on it, and so
    may "heigh", though its second pronunciation is one edit away; "helmet"
    is two edits from "emet"; "a." and "'em" are not words a voice is
    given. Each is left out."""
    found = {(n.replaces, " ".join(n.sound)): n.words for n in nears_of(dictionary)}
    assert found == {
        ("hey", "B EY"): ("bay", "bey"),
        ("hey", "D EY"): ("day",),
        ("hey", "EY"): ("a",),
        ("hey", "HH IY"): ("hee", "he"),
        ("hey", "HH EY T"): ("hate",),
        ("emet", "M EH T"): ("met",),
        ("emet", "EH M IH T"): ("emmett",),
        ("emet", "IH M IH T"): ("emit",),
        ("emet", "EH M P T"): ("empt",),
        ("emet", "EH M T"): ("empt",),
    }


def test_the_words_of_a_sound_come_longest_first_then_most_common(dictionary):
    """"he" is more common than "hee" in the ranking, and two letters long,
    so "hee" is said: a word of one or two letters is often an
    abbreviation a voice reads another way. Among equals, the ranking, then
    the alphabet."""
    by_sound = {" ".join(n.sound): n for n in nears_of(dictionary)}
    assert by_sound["HH IY"].word == "hee" and by_sound["B EY"].words == ("bay", "bey")
    assert by_sound["EY"].word == "a", "a sound with only a short word keeps it"


def test_each_edit_is_placed_in_the_word_and_in_the_whole_phrase(dictionary):
    """`at` counts phones through the phrase, so an edit to "emet" starts
    after the two of "hey": the place the prefix-bias split reads."""
    by_sound = {" ".join(n.sound): n for n in nears_of(dictionary)}
    assert by_sound["B EY"].edit == ("substitute", 1, "HH", "B") and by_sound["B EY"].at == 1
    assert by_sound["HH EY T"].edit == ("insert", 3, None, "T") and by_sound["HH EY T"].at == 3
    assert by_sound["M EH T"].edit == ("delete", 1, "EH", None) and by_sound["M EH T"].at == 3
    assert by_sound["IH M IH T"].spelling == ("IH", "M", "EH", "T"), "the lexicon's second spelling"
    assert by_sound["IH M IH T"].at == 2 + 3
    order = [(n.index, n.at) for n in nears_of(dictionary)]
    assert order == sorted(order), "the list runs through the phrase"


def test_the_decoy_list_says_each_near_miss_in_the_phrase_between_the_controls(dictionary):
    doc = nm.decoy_list("hey emet", nears_of(dictionary), {"by": "the tests"})
    assert doc["format"] == nm.PHRASES_FORMAT and doc["wake"] == "hey emet"
    assert [g["id"] for g in doc["groups"]] == ["control-first", "near-hey", "near-emet", "control-last"]
    assert [g["kind"] for g in doc["groups"]] == ["wake_pause", "decoy", "decoy", "wake_pause"]
    texts = [p["text"] for g in doc["groups"] for p in g["phrases"]]
    assert texts[0] == texts[-1] == texts[-2] == "hey emet"
    assert "bay emet" in texts and "hey emit" in texts and "hay emet" not in texts
    bay = next(p for p in doc["groups"][1]["phrases"] if p["word"] == "bay")
    assert bay == {"id": "hey-bay", "text": "bay emet", "question": None, "first_sound": None, "ends": ".",
                   "word": "bay", "replaces": "hey", "sound": "B EY", "spelling": "HH EY",
                   "edit": {"kind": "substitute", "place": 1, "old": "HH", "new": "B"}, "at": 1, "also": ["bey"]}
    assert gen.phrase_problems(doc, "nearmiss") == [], "the generated bank reads it as a phrase list"


def test_one_word_near_by_two_sounds_is_said_once(dictionary):
    """"empt" is EH M P T and EH M T, both one edit from "emet": one decoy,
    the second sound recorded on it, so no two takes say the same text."""
    doc = nm.decoy_list("hey emet", nears_of(dictionary), {})
    emet = doc["groups"][2]["phrases"]
    assert [p["text"] for p in emet].count("hey empt") == 1
    assert next(p for p in emet if p["word"] == "empt")["other_sounds"] == ["EH M T"]
    ids = [p["id"] for g in doc["groups"] for p in g["phrases"]]
    assert len(ids) == len(set(ids))


def test_the_command_lists_writes_and_checks_with_a_dictionary_given(tmp_path, capsys, monkeypatch):
    """`--dict` and a ranking stand in for pocketsphinx's own, so the command
    runs without it; `--check` is 1 once the file differs from a write."""
    path = tmp_path / "test.dict"
    path.write_text(DICTIONARY, encoding="utf-8")
    monkeypatch.setattr(nm, "lm_rank", lambda _p: rank)
    monkeypatch.setattr(label, "shipped_lexicon", lambda: LEXICON)
    lm = tmp_path / "test.lm"
    lm.write_bytes(b"a model the tests never read")
    common = ["--dict", str(path), "--lm", str(lm)]
    assert nm.main(common) == 0
    out = capsys.readouterr().out
    assert "hey (HH EY): 5 near misses, 7 words" in out and "B EY             bay (and 1 more)" in out
    target = tmp_path / "nearmiss.json"
    assert nm.main([*common, "--write", "--to", str(target)]) == 0
    assert "9 decoys for 10 near sounds, and 3 controls" in capsys.readouterr().out
    assert nm.main([*common, "--check", "--to", str(target)]) == 0
    doc = json.loads(target.read_text(encoding="utf-8"))
    lf = hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    assert doc["made"]["dictionary"] == {"name": "test.dict", "sha256": lf}
    doc["groups"][1]["phrases"][0]["text"] = "pay emet"
    target.write_text(nm.dump(doc), encoding="utf-8")
    assert nm.main([*common, "--check", "--to", str(target)]) == 1
    assert "is not what --write writes from this dictionary" in capsys.readouterr().err


def test_a_dictionary_with_crlf_line_ends_names_the_same_list_as_one_with_lf(tmp_path, capsys, monkeypatch):
    """pocketsphinx 5.1.1's Windows wheel ships its dictionary with CRLF and
    its Linux wheels with LF; a list written on one platform must check on
    the other (GitHub's Linux job failed on a raw hash, 2026-12-01)."""
    monkeypatch.setattr(nm, "lm_rank", lambda _p: rank)
    monkeypatch.setattr(label, "shipped_lexicon", lambda: LEXICON)
    lm = tmp_path / "test.lm"
    lm.write_bytes(b"a model the tests never read")
    text = DICTIONARY.replace("\r\n", "\n").encode("utf-8")
    crlf, plain = tmp_path / "crlf" / "test.dict", tmp_path / "lf" / "test.dict"
    crlf.parent.mkdir()
    plain.parent.mkdir()
    crlf.write_bytes(text.replace(b"\n", b"\r\n"))
    plain.write_bytes(text)
    target = tmp_path / "nearmiss.json"
    assert nm.main(["--dict", str(crlf), "--lm", str(lm), "--write", "--to", str(target)]) == 0
    assert nm.main(["--dict", str(plain), "--lm", str(lm), "--check", "--to", str(target)]) == 0, capsys.readouterr().err


# ========================================== the list in the repository


def repository_list() -> dict:
    return json.loads((DATA / "nearmiss.json").read_text(encoding="utf-8"))


def test_the_repository_list_spells_emet_as_the_wake_engine_does():
    """The decoys are near the phrase the engine listens for only while the
    list's spellings are SHIPPED_LEXICON's; a changed lexicon fails here
    until the list is written again."""
    made = repository_list()["made"]
    assert made["spellings"]["emet"] == list(label.shipped_lexicon()["emet"])
    assert made["spellings"]["hey"] == ["HH EY"]


def test_every_decoy_in_the_repository_list_is_one_edit_from_its_spelling():
    doc = repository_list()
    spellings = {w: [tuple(s.split()) for s in ss] for w, ss in doc["made"]["spellings"].items()}
    decoys = [p for g in doc["groups"] if g["kind"] == "decoy" for p in g["phrases"]]
    assert len(decoys) >= 50, "both words of the phrase have near misses"
    for p in decoys:
        sound, spelling = tuple(p["sound"].split()), tuple(p["spelling"].split())
        assert spelling in spellings[p["replaces"]], p["id"]
        assert nm.one_edit(spelling, sound) is not None, p["id"]
        assert not any(sound == s for s in spellings[p["replaces"]]), f"{p['id']} is a homophone"
        assert p["text"] != doc["wake"] and p["word"] in p["text"].split()
    controls = [p for g in doc["groups"] if g["kind"] != "decoy" for p in g["phrases"]]
    assert [p["text"] for p in controls] == [doc["wake"]] * 3


def test_the_repository_list_is_what_the_tool_writes_from_pocketsphinxs_dictionary(capsys):
    """Read from the installed pocketsphinx: its dictionary, its language
    model and the shipped lexicon. Skips where pocketsphinx is not."""
    pytest.importorskip("pocketsphinx")
    assert nm.main(["--check"]) == 0, capsys.readouterr().err


# ============================================== a set with its own phrases


NEAR = {
    "format": "emet-generated-phrases/1", "wake": "hey emet", "say_as": {},
    "groups": [
        {"id": "control-first", "kind": "wake_pause", "slot_s": 2.0, "source": "the tests",
         "phrases": [{"id": "control-1", "text": "hey emet", "question": None, "first_sound": None, "ends": "."}]},
        {"id": "near-hey", "kind": "decoy", "slot_s": 2.0, "source": "the tests",
         "phrases": [{"id": "hey-bay", "text": "bay emet", "question": None, "first_sound": None, "ends": ".",
                      "word": "bay", "replaces": "hey", "sound": "B EY", "spelling": "HH EY",
                      "edit": {"kind": "substitute", "place": 1, "old": "HH", "new": "B"}, "at": 1, "also": []},
                     {"id": "emet-emit", "text": "hey emit", "question": None, "first_sound": None, "ends": ".",
                      "word": "emit", "replaces": "emet", "sound": "IH M IH T", "spelling": "IH M EH T",
                      "edit": {"kind": "substitute", "place": 3, "old": "EH", "new": "IH"}, "at": 5,
                      "also": []}]},
    ],
}

APART_SETS = {**SETS, "sets": {**SETS["sets"], "near": {"rule": "every-cell", "phrases": "near.json", "parts": 1,
                                                        "version": "2026-12-01", "for": "the tests"}}}


def apart_lists(root: Path, near: dict | None = None, sets: dict | None = None) -> Lists:
    lists = Lists(root, sets=sets or APART_SETS)
    (lists.data / "near.json").write_text(json.dumps(near or NEAR, indent=1), encoding="utf-8")
    return lists


def test_a_set_with_its_own_phrases_moves_no_recording_of_the_others(tmp_path):
    """Adding it changes sets.json alone: small and full plan the same
    recordings, take for take, as before."""
    before = Lists(tmp_path / "before").inputs()
    after = apart_lists(tmp_path / "after").inputs()
    for name in ("small", "full"):
        assert gen.plan(after, name) == gen.plan(before, name), name
    near = gen.plan(after, "near")
    assert [r["id"] for r in near] == ["gen-near-g01-near-1", "gen-near-g01-far-1", "gen-near-g02-near-1",
                                       "gen-near-g02-far-1"], "every cell, one part, named apart"
    assert [t["phrase"] for t in near[0]["takes"]] == ["control-1", "hey-bay", "emet-emit"]
    assert [t["expect_wake"] for t in near[0]["takes"]] == [True, False, False]
    assert gen.plan(after, "small") == gen.plan(before, "small"), "planning the set apart left the inputs as they were"


@pytest.fixture(scope="module")
def built_near(tmp_path_factory):
    """The tests' set apart, four recordings, built once for the tests that only read it."""
    root = tmp_path_factory.mktemp("near")
    lists = apart_lists(root / "lists")
    gen.build(root / "near", "near", lists.inputs(), fake_voice, engine={"name": "fake-voice", "version": "1"},
              cards=lists.cards(), be=gen.backend(plain=True), say=lambda _l: None)
    return lists, root / "near"


@pytest.fixture
def near_bank(built_near) -> Path:
    return built_near[1]


def test_a_set_with_its_own_phrases_names_them_in_its_manifests_and_its_datasheet(built_near, tmp_path):
    lists, bank = built_near
    inputs = lists.inputs()
    lines, _good, bad = bank_check.check(bank, [], False, voices=inputs["voices"])
    assert bad == 0, lines
    assert bank_files.read(bank / "bank.json", "bank")["version"] == "2026-12-01"
    for _path, doc in bank_files.manifests(bank):
        assert doc["recorded"] == "2026-12-01" and doc["id"].startswith("gen-near-")
        assert doc["generated"]["inputs"] == {
            "voices": inputs["sha256"]["voices"], "rooms": inputs["sha256"]["rooms"],
            "near": gen.text_sha256(lists.data / "near.json"), "sets": inputs["sha256"]["sets"]}
    sheet = (bank / "DATASHEET.md").read_text(encoding="utf-8")
    assert sheet.startswith("# The generated bank's near set, version 2026-12-01\n")
    assert "python tools/bank/replay.py BANK --golden tools/bank/golden/generated/near\n" in sheet
    assert "It says `tools/bank/generated/near.json` in place of `tools/bank/generated/phrases.json`" in sheet
    assert "the small set's recordings are each one of the full set's" not in sheet
    archive = gen.pack(bank, tmp_path / "store", say=lambda _l: None, voices=inputs["voices"])
    assert archive.name == "genbank-near-2026-12-01.tar.gz"


@pytest.mark.parametrize("rule, words", [
    ({"rule": "every-cell", "phrases": "phrases.json"}, "none of the four lists"),
    ({"rule": "every-cell", "phrases": "../near.json"}, "a list's file name beside the others"),
    ({"rule": "every-cell", "phrases": "near.json", "parts": 0}, "parts is a whole number, 1 or more"),
    ({"rule": "every-cell", "phrases": "near.json", "version": "1 December"}, "version is its date"),
    ({"rule": "every-cell", "parts": 2}, "which only a set with its own phrases may"),
])
def test_a_set_apart_that_is_unsound_is_refused(rule, words):
    sets = {**SETS, "sets": {**SETS["sets"], "near": rule}}
    found = gen.input_problems({"rooms": ROOMS, "phrases": PHRASES, "sets": sets})
    assert any(words in p for p in found), found


def test_a_set_apart_whose_list_is_unsound_or_missing_builds_nothing(tmp_path):
    twice = json.loads(json.dumps(NEAR))
    twice["groups"][1]["phrases"][1]["id"] = "hey-bay"
    with pytest.raises(gen.GenerateError, match="near: the id 'hey-bay' is used twice"):
        apart_lists(tmp_path / "twice", near=twice).inputs()
    gone = apart_lists(tmp_path / "gone")
    (gone.data / "near.json").unlink()
    with pytest.raises(gen.GenerateError, match="near.json: not readable JSON"):
        gone.inputs()


# ================================================================ the count


def a_report(bank: Path, fire: dict[str, list[int]], engine: str | None = None, outside: str | None = None) -> dict:
    """A replay report: `fire` maps a recording to the take numbers that
    woke it, and `outside` names a recording with one wake in no take."""
    recs = {}
    for _path, doc in bank_files.manifests(bank):
        wakes = [{"n": i + 1, "take": f"{doc['id']}/{t:02d}"} for i, t in enumerate(fire.get(doc["id"], []))]
        wakes += [{"n": len(wakes) + 1, "take": None}] if doc["id"] == outside else []
        recs[doc["id"]] = {"footer": {"wakes": len(wakes)}, "wakes": wakes}
    report = {"platform": "test", "conditions": {"threshold": "1e-15"}, "recordings": recs}
    if engine:
        report["engine"] = engine
    return report


def write_report(tmp_path: Path, name: str, doc: dict) -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def test_the_count_says_per_near_miss_how_many_takes_each_engine_woke_on(near_bank, tmp_path):
    every = {doc["id"]: [1] for _p, doc in bank_files.manifests(near_bank)}
    one = write_report(tmp_path, "one.json", a_report(near_bank, {**every, "gen-near-g01-near-1": [1, 2]},
                                                      outside="gen-near-g02-near-1"))
    two = write_report(tmp_path, "two.json", a_report(near_bank, {"gen-near-g02-far-1": [1, 3]}, engine="two"))
    result = nm.count(near_bank, {"one": one, "two": two}, NEAR)
    rows = {r["phrase"]: r for r in result["rows"]}
    assert rows["control-1"]["woke"] == {"one": 4, "two": 1} and rows["control-1"]["takes"] == 4
    assert rows["hey-bay"]["woke"] == {"one": 1, "two": 0}
    assert rows["emet-emit"]["woke"] == {"one": 0, "two": 1}
    assert rows["hey-bay"]["by_condition"]["one"] == {"far": [0, 2], "near": [1, 2]}
    s = result["summary"]
    assert s["controls"]["woke"] == {"one": 4, "two": 1} and s["decoys"]["takes"] == 8
    assert s["decoys"]["woke"] == {"one": 1, "two": 1} and s["decoys"]["phrases_that_woke"] == {"one": 1, "two": 1}
    assert s["by_word"]["hey"]["woke"] == {"one": 1, "two": 0} and s["by_place"]["5"]["woke"] == {"one": 0, "two": 1}
    assert result["engines"]["one"]["outside"] == 1
    assert s["by_condition"]["near"] == {"controls": {"one": [2, 2], "two": [0, 2]},
                                         "decoys": {"one": [1, 4], "two": [0, 4]}}
    assert s["by_condition"]["far"]["decoys"] == {"one": [0, 4], "two": [1, 4]}
    text = nm.markdown(result, "hey emet")
    assert "| near misses (should not) | 2 | 1 of 8 | 1 of 2 | 1 of 8 | 1 of 2 |" in text
    assert "| hey-bay | bay emet | B EY | substitute at 1 | 1 of 4 | 0 of 4 |" in text
    assert "| far | 2 of 2 | 0 of 4 | 1 of 2 | 1 of 4 |" in text


def test_the_count_refuses_a_report_that_is_not_of_this_bank_or_this_engine(near_bank, tmp_path):
    doc = a_report(near_bank, {})
    first = next(iter(doc["recordings"]))
    short = {**doc, "recordings": {k: v for k, v in doc["recordings"].items() if k != first}}
    with pytest.raises(nm.NearMissError, match=f"not replayed: {first}"):
        nm.count(near_bank, {"one": write_report(tmp_path, "short.json", short)}, NEAR)
    extra = {**doc, "recordings": {**doc["recordings"], "gen-other": {"wakes": []}}}
    with pytest.raises(nm.NearMissError, match="not in the bank: gen-other"):
        nm.count(near_bank, {"one": write_report(tmp_path, "extra.json", extra)}, NEAR)
    named = write_report(tmp_path, "named.json", a_report(near_bank, {}, engine="sherpa-onnx"))
    with pytest.raises(nm.NearMissError, match="a replay through sherpa-onnx, and it was given as pocketsphinx"):
        nm.count(near_bank, {"pocketsphinx": named}, NEAR)
    with pytest.raises(nm.NearMissError, match="given as pocketsphinx:sherpa-onnx"):
        nm.count(near_bank, {"pocketsphinx:sherpa-onnx": named}, NEAR)
    two_runs = nm.count(near_bank, {"sherpa-onnx": named, "sherpa-onnx:other-spelling": named}, NEAR)
    assert list(two_runs["engines"]) == ["sherpa-onnx", "sherpa-onnx:other-spelling"], "a second run is labelled"
    other = json.loads(json.dumps(NEAR))
    other["groups"][1]["phrases"][0]["id"] = "hey-pay"
    with pytest.raises(nm.NearMissError, match="says 'hey-bay', which the phrase list does not have"):
        nm.count(near_bank, {"one": write_report(tmp_path, "ok.json", doc)}, other)


def test_the_count_on_the_command_line_writes_both_files(near_bank, tmp_path, capsys):
    report = write_report(tmp_path, "r.json", a_report(near_bank, {"gen-near-g01-near-1": [2]}))
    phrases = tmp_path / "near.json"
    phrases.write_text(json.dumps(NEAR), encoding="utf-8")
    out = tmp_path / "out"
    assert nm.main(["--count", str(near_bank), "--report", f"pocketsphinx={report}", "--to", str(phrases),
                    "--out", str(out)]) == 0
    assert json.loads((out / "counts.json").read_text(encoding="utf-8"))["summary"]["decoys"]["woke"] == {
        "pocketsphinx": 1}
    assert (out / "counts.md").read_text(encoding="utf-8").startswith('# Near misses of "hey emet"')
    with pytest.raises(SystemExit):
        nm.main(["--count", str(near_bank), "--report", "no-equals-sign"])
    capsys.readouterr()


# ================================================================ the store


def store() -> dict:
    return json.loads((DATA / "store.json").read_text(encoding="utf-8"))


def test_the_store_names_both_published_sets_of_release_v2026_11_26():
    """L55: emet-testaudio published v2026-11-26 on 2026-11-27, so the bank
    jobs run. Each set's url is the release's asset of that set at the
    bank's version, and ci.py's own reader takes it."""
    doc, version = store(), gen.load_inputs()["sets"]["version"]
    for name in ("small", "full"):
        url, digest = ci.store_entry(doc, name)
        assert url and digest, f"the {name} set is published, so its fields are filled"
        assert re.fullmatch(rf"https://github\.com/[A-Za-z0-9-]+/emet-testaudio/releases/download/v{version}/"
                            rf"genbank-{name}-{version}\.tar\.gz", url), url
    assert doc["sets"]["small"]["sha256"] != doc["sets"]["full"]["sha256"]


def test_every_set_has_a_place_in_the_store_whole_or_empty():
    """A set that is built has a store entry, so its publishing fills two
    fields and adds none; the nearmiss set is built and not yet published."""
    doc = store()
    assert set(doc["sets"]) == set(gen.load_inputs()["sets"]["sets"])
    for name in doc["sets"]:
        url, digest = ci.store_entry(doc, name)
        assert (url, digest) == ("", "") or (url and digest), name


def test_the_stores_hashes_are_the_packed_assets_lines():
    """The sha256 in the store is the line `--pack` wrote beside each
    asset, which the release's assets were read against on 2026-12-01.
    Skips without the packed bank beside the repository."""
    release = REPO.parent / "genbank" / "release"
    doc = store()
    for name in ("small", "full"):
        asset = doc["sets"][name]["url"].rsplit("/", 1)[-1]
        line = release / f"{asset}.sha256"
        if not line.is_file():
            pytest.skip(f"no {line.name} on this machine (Project Emet/genbank/release/)")
        assert line.read_text(encoding="utf-8").split() == [doc["sets"][name]["sha256"], asset], name
