"""A sitting's preparation, `tools/body/run.py --sitting-prepare` (ledger L47).

The maintainer, 2026-11-28: "Only make me do exactly what requires a human
to do." The runner puts a pushed commit where a sitting runs it: the bank
sitting's own tree for tools/bank/sit.py, or the maintainer's checkout with
his venv reinstalled for the release sitting.

Nothing here opens ssh, a microphone or a speaker. `FakeBody` answers the
scripts by the step their first line names. The tests marked "real shell"
run the scripts as sent, through bash and git, against a public repository,
a runner's folder and a maintainer's checkout that are temporary folders,
with stand-ins for the body's python3, its venv and `emet`.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import test_body_run as base
from test_body_run import FakeBody, run

laptop = base.laptop  # the stand-in laptop's fixture, shared

SIT_PY = Path(run.__file__).resolve().parents[1] / "bank" / "sit.py"
SHA = "e377001e0693d70f0de451295b29dd7c2d60805b"
OLD = "ef515261aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
CHECKOUT = f"{base.HOME}/Documents/emet"


def prepare(tmp_path, laptop, body, kind: str, ref: str = "sixth-list-bank-v1"):
    """A runner for `--sitting-prepare KIND --commit REF` and its exit code."""
    args = run.parse_args(["--release", "0.5.8", "--sitting-prepare", kind, "--commit", ref,
                           "--out", str(tmp_path / "out")])
    runner = run.BodyRun(args, remote=body, laptop=laptop, clock=lambda: base.NOW,
                         log_check=tmp_path / "none.py", history=[], sleep=lambda s: None, top=tmp_path / "top")
    return runner, runner.run()


def prepared(tmp_path) -> dict:
    return json.loads((tmp_path / "out" / "prepare.json").read_text(encoding="utf-8"))


FETCHED = f"sha={SHA}\nsubject=0.5.7: Say plainly\nheld=refs/remotes/origin/sixth-list-bank-v1\nbranch=yes\n"
PLANS = ("plan=tools/bank/plans/v1-sitting-1.json\nplan_code=0\nplan_first=v1-sitting-1: 23 files, 180 takes\n"
         "plan_last=  180  x\nplan=tools/bank/plans/v1-sitting-2.json\nplan_code=0\n"
         "plan_first=v1-sitting-2: 32 files, 214 takes\nplan_last=  214  y\n")


def bank_body(**answers) -> FakeBody:
    return FakeBody({"sitting-fetch": FETCHED + "digest=d1\n", "sitting-swap": "digest=d1\nswapped=yes\n",
                     "sitting-plans": PLANS, **answers})


CHECKED_OUT = (f"before=say-plainly-what-failed\nbefore_head={OLD}\nafter=sixth-list-bank-v1\nhead={SHA}\n")
INSTALLED = "pip_version=26.2\nversions=0.5.8 0.5.8 0.5.8 0.5.8\ndeclared=0.5.8 0.5.8 0.5.8 0.5.8 \n"
VALID = "talk=yes\ncode=0\nsaid=ok   emet-sdk/examples/pi-speakerphone.yaml  (manifest)\n"


def release_body(**answers) -> FakeBody:
    return FakeBody({"sitting-fetch": FETCHED, "sitting-checkout": CHECKED_OUT, "sitting-install": INSTALLED,
                     "sitting-validate": VALID, **answers})


# ------------------------------------------------------------ the options


NEEDS_COMMIT = "--sitting-prepare takes --commit REF, a branch, tag or commit of the public repository"


@pytest.mark.parametrize("argv, says", [
    (["--sitting-prepare", "bank"], "one of the arguments --tree --commit --collect-only"),
    (["--sitting-prepare", "bank", "--tree"], NEEDS_COMMIT),
    (["--sitting-prepare", "release", "--collect-only"], NEEDS_COMMIT),
    (["--sitting-prepare", "bank", "--commit", "x", "--window", "2026-10-28T13:00", "2026-10-28T15:00"],
     "--sitting-prepare runs no step, so it takes no --window"),
    (["--sitting-prepare", "bank", "--commit", "x", "--steps", "sync"],
     "--sitting-prepare runs no step, so it takes no --steps"),
    (["--sitting-prepare", "bank", "--commit", "x", "--soak", "60"],
     "--sitting-prepare runs no step, so it takes no --soak"),
    (["--sitting-prepare", "release", "--commit", "x", "--fetch", "~/sitting-0.5.8.log"],
     "--sitting-prepare runs no step, so it takes no --fetch"),
    (["--sitting-prepare", "release", "--commit", "x", "--netcut", "30"],
     "--sitting-prepare runs no step, so it takes no --netcut"),
    (["--sitting-prepare", "release", "--commit", "x", "--allow-night"],
     "--sitting-prepare runs no step, so it takes no --allow-night"),
    (["--sitting-prepare", "release", "--commit", "pull/12/head"], "--commit 'pull/12/head' names a pull request"),
    (["--sitting-prepare", "release", "--commit", "x; rm -rf ~"],
     "--commit 'x; rm -rf ~' is not a plain commit, branch or tag name"),
    (["--sitting-prepare", "studio", "--commit", "x"], "invalid choice: 'studio'"),
])
def test_a_sitting_is_prepared_from_a_plain_pushed_ref_and_runs_no_step(argv, says, capsys):
    """Each refused by its own rule, which its words name (G3-tests-8)."""
    with pytest.raises(SystemExit):
        run.parse_args(["--release", "0.5.8", *argv])
    assert says in capsys.readouterr().err


def test_a_preparation_never_writes_where_the_merge_gate_reads_body_runs(tmp_path):
    """The merge gate reads releases/vX.Y.Z/body/*/run.json as body runs, and
    a failed step there would count against the head."""
    for kind in run.SITTINGS:
        args = run.parse_args(["--release", "0.5.8", "--sitting-prepare", kind, "--commit", "x"])
        out = run.BodyRun(args, remote=FakeBody(), laptop=None).output_dir()
        assert out.parent.name == "sitting-prepare" and out.parent.parent.name == "v0.5.8", out
    args = run.parse_args(["--release", "0.5.8", "--commit", "x"])
    assert run.BodyRun(args, remote=FakeBody(), laptop=None).output_dir().parent.name == "body"


# ------------------------------------------------------- the bank sitting


def test_the_bank_sitting_gets_a_tree_of_its_own_and_the_value_for_sit_pys_tree(tmp_path, laptop, capsys):
    body = bank_body()
    runner, code = prepare(tmp_path, laptop, body, "bank")
    assert code == 0, runner.verdict
    assert body.steps() == ["preflight", "lock", "sitting-fetch", "sitting-swap", "sitting-plans", "unlock"]
    fetch, swap = body.script("sitting-fetch"), body.script("sitting-swap")
    assert 'rm -rf "$CI/sitting/incoming"' in fetch and "$GIT archive" in fetch
    assert 'B="$CI/sitting"' in swap and '"$B/source.json"' in swap
    for script in body.scripts:
        assert '"$CI/emet"' not in script and "$CI/incoming" not in script, "the runner's own tree is left alone"
        assert "Documents/emet" not in script, "the maintainer's checkout is left alone"
    line = next(line for line in swap.splitlines() if line.startswith("printf "))
    written = json.loads(shlex.split(line)[2])
    assert written["head"] == SHA and written["kind"] == "sitting tree" and written["sitting"] == "bank"
    record = prepared(tmp_path)
    assert record["format"] == run.PREPARE_FORMAT and record["where"] == "~/emet-ci/sitting/emet"
    assert [s["name"] for s in record["steps"]] == ["preflight", "sitting-tree", "plans"]
    assert record["verdict"] == ("sitting prepared: sixth-list-bank-v1 at e377001 in ~/emet-ci/sitting/emet; "
                                 "sit.py --tree '~/emet-ci/sitting/emet'")
    out = capsys.readouterr().out
    assert "  sit.py   --tree '~/emet-ci/sitting/emet'" in out
    assert "tools/bank/plans/v1-sitting-2.json: v1-sitting-2: 32 files, 214 takes" in out
    assert not (tmp_path / "out" / "run.json").exists()
    # A plan check that hangs is ended, and one that reads stdin cannot eat
    # the rest of the script, which reaches the body on bash's (G3-tests-5).
    assert 'timeout 60 python3 tools/bank/record.py "$p" --check < /dev/null' in body.script("sitting-plans")


def test_a_bank_tree_the_body_unpacked_differently_is_not_swapped_in(tmp_path, laptop):
    body = bank_body(**{"sitting-swap": "digest=0000\n"})
    runner, code = prepare(tmp_path, laptop, body, "bank")
    assert code == 2 and runner.verdict == "body run not done: the commit did not reach ~/emet-ci/sitting/emet"
    assert "sitting-plans" not in body.steps() and body.steps()[-1] == "unlock"


@pytest.mark.parametrize("answer, says", [
    ("unknown=yes\n", "x9 is not a commit the public repository has"),
    ("unheld=yes\n", "x9 is on no branch or tag of the repository; pull requests are not run on the body"),
])
def test_a_bank_sitting_takes_only_a_commit_a_branch_or_tag_holds(tmp_path, laptop, answer, says):
    body = bank_body(**{"sitting-fetch": run.Result(3, answer)})
    runner, code = prepare(tmp_path, laptop, body, "bank", ref="x9")
    assert code == 2
    assert next(s for s in runner.steps if s.name == "sitting-tree").reason == says
    assert "sitting-swap" not in body.steps()


@pytest.mark.parametrize("answer, says", [
    ("plan=tools/bank/plans/v1-sitting-2.json\nplan_code=2\nplan_first=record: tools/bank/plans/v1-sitting-2.json:\n"
     "plan_last=file v1s2-31 has no takes\n",
     "record.py --check refused 1 plan(s): tools/bank/plans/v1-sitting-2.json exit 2: file v1s2-31 has no takes"),
    ("missing=tools/bank/record.py\n", "the commit has no tools/bank/record.py, which sit.py runs"),
    ("", "the commit has no plan in tools/bank/plans/"),
])
def test_a_plan_the_body_cannot_read_leaves_the_sitting_not_ready(tmp_path, laptop, answer, says):
    runner, code = prepare(tmp_path, laptop, bank_body(**{"sitting-plans": answer}), "bank")
    assert code == 1
    plans = next(s for s in runner.steps if s.name == "plans")
    assert plans.status == "failed" and plans.reason == says
    assert runner.verdict.startswith("sitting not ready: the tree is in ~/emet-ci/sitting/emet, and ")


def test_a_preparation_gives_way_to_a_sitting_in_progress(tmp_path, laptop):
    """record.py running on the body is the robot in use: the tree it reads
    from is never swapped under it."""
    ps = base.QUIET_PS + "ps=4248 python3 tools/bank/record.py tools/bank/plans/v1-sitting-2.json --bank x\n"
    for kind in run.SITTINGS:
        body = bank_body(preflight=base.preflight_out(ps=ps))
        runner, code = prepare(tmp_path / kind, laptop, body, kind)
        assert code == 2 and "the robot is in use" in runner.verdict
        assert body.steps() == ["preflight"]


# ---------------------------------------------------- the release sitting


SITTING_MD = Path(run.__file__).resolve().with_name("sitting.md")


def test_the_sitting_starts_with_the_laptops_ssh_and_leaves_git_and_pip_to_the_agent():
    """L46 and L47: the sheet's first command is the laptop's `ssh emet-pi`,
    the address fallback `ssh emet-pi-ip` comes next, and none of its
    commands is git or pip, since --sitting-prepare release does both. The
    ratings he gives are named; the agent reads the other four boxes from
    the log (planning/OUTPUT-STYLE.md, "Sittings")."""
    text = SITTING_MD.read_text(encoding="utf-8")
    blocks = re.findall(r"```sh\n(.*?)\n```", text, re.S)
    assert blocks[:2] == ["ssh emet-pi", "ssh emet-pi-ip"]
    for block in blocks:
        assert not re.search(r"\b(?:git|pip)\b", block), block
    flowed = " ".join(text.split())
    assert "`--sitting-prepare release`" in flowed and "You run no git and no pip command." in flowed
    assert "Yours are Voice, Wait, Tries and Notes" in flowed
    assert "Leave Asked, Whole, Held and Body empty." in flowed


def test_the_release_sitting_checks_the_commit_out_and_reinstalls_the_maintainers_venv(tmp_path, laptop):
    body = release_body()
    runner, code = prepare(tmp_path, laptop, body, "release")
    assert code == 0, runner.verdict
    assert body.steps() == ["preflight", "lock", "sitting-fetch", "sitting-checkout", "sitting-install",
                            "sitting-validate", "unlock"]
    assert "$GIT archive" not in body.script("sitting-fetch"), "nothing is unpacked into the runner's folders"
    for name in ("sitting-checkout", "sitting-install", "sitting-validate"):
        assert f"cd {CHECKOUT} " in body.script(name), name
    for name in ("preflight", "lock", "sitting-fetch", "unlock"):
        assert "Documents/emet" not in body.script(name), name
    checkout = body.script("sitting-checkout")
    for word in ("reset", "clean", "stash", "--force", " -f ", "rm -"):
        assert word not in checkout, f"the checkout script never runs {word!r}"
    assert "git status --porcelain --untracked-files=no" in checkout
    assert f"git merge-base --is-ancestor refs/heads/sixth-list-bank-v1 {SHA}" in checkout
    assert f"git checkout -q --no-overwrite-ignore -B sixth-list-bank-v1 {SHA}" in checkout
    install = body.script("sitting-install")
    assert run.pip_installs('"$V/bin/python"', '"$RUN/sitting-install.txt"', run.INSTALL) in install
    assert "-e 'emet-hal[dev,audio,wake,sherpa]'" in install, "the sherpa-onnx wake's library too (critic-2)"
    assert checkout.count("--no-overwrite-ignore") == 1, "an ignored file of his is never written over"
    assert f"--verify-drivers {' '.join(run.REFERENCE_PAIR)}" in body.script("sitting-validate")
    record = prepared(tmp_path)
    assert record["where"] == "~/Documents/emet" and record["source"]["kind"] == "maintainer's checkout"
    assert record["source"]["branch"] == "sixth-list-bank-v1" and record["source"]["head"] == SHA
    assert [s["name"] for s in record["steps"]] == ["preflight", "checkout", "install", "validate"]
    assert runner.verdict == ("sitting prepared: ~/Documents/emet on sixth-list-bank-v1 at e377001, reinstalled "
                              "with 0.5.8 and pip 26.2; the turns are tools/body/sitting.md's")


def test_a_tag_or_a_commit_is_checked_out_detached_from_the_ref_that_holds_it(tmp_path, laptop):
    # for-each-ref sorts by refname, so the body lists a branch that holds the
    # commit before its tag (G3-tests-7), and the first one brings it.
    fetched = f"sha={SHA}\nsubject=0.5.7: Say plainly\nheld=refs/remotes/origin/master\nheld=refs/tags/v0.5.7\n"
    body = release_body(**{"sitting-fetch": fetched,
                           "sitting-checkout": CHECKED_OUT.replace("after=sixth-list-bank-v1", "after=detached")})
    runner, code = prepare(tmp_path, laptop, body, "release", ref="v0.5.7")
    assert code == 0, runner.verdict
    checkout = body.script("sitting-checkout")
    assert f"git checkout -q --no-overwrite-ignore --detach {SHA}" in checkout and "-B" not in checkout
    assert 'git fetch -q --no-tags "$CI/repo.git" refs/remotes/origin/master ' in checkout
    assert prepared(tmp_path)["source"]["branch"] is None


@pytest.mark.parametrize("fetched", [
    "sha=e377001\nheld=refs/tags/v0.5.7\n",
    f"sha={SHA}\nheld=refs/remotes/origin/pull/12/head\n",
    f"sha={SHA}\n",
], ids=["a-short-sha", "a-pull-request", "held-by-nothing"])
def test_the_checkout_takes_a_whole_commit_and_a_branch_or_tag_to_fetch_it_by(tmp_path, laptop, fetched):
    body = release_body(**{"sitting-fetch": fetched})
    runner, code = prepare(tmp_path, laptop, body, "release")
    assert code == 2 and "sitting-checkout" not in body.steps()
    assert runner.verdict == "body run not done: the commit was not checked out in ~/Documents/emet"


@pytest.mark.parametrize("answer, says", [
    ("state=dirty\ndirty= M emet-sdk/examples/pi-speakerphone.yaml\n",
     "~/Documents/emet has changes to tracked files, which a checkout could lose: "
     "M emet-sdk/examples/pi-speakerphone.yaml"),
    ("state=diverged\n", "the local branch sixth-list-bank-v1 holds a commit origin's sixth-list-bank-v1 does not, "
                         "so it was left as it was"),
    ("state=detached-own\nown=4a77eb0 his own work\n",
     "~/Documents/emet is detached at 4a77eb0 his own work, which no branch or tag holds, so it was left as it "
     "was; a checkout would leave that commit to the reflog"),
    ("state=checkout\ntail=error: The following untracked working tree files would be overwritten by checkout:\n",
     "git checkout refused: error: The following untracked working tree files would be overwritten by checkout:"),
    ("state=no-git\n", "~/Documents/emet is not a git checkout"),
    (f"before=master\nafter=master\nhead={OLD}\n", "the checkout ended on ef51526 where e377001 was asked (exit 0)"),
])
def test_a_checkout_that_could_lose_the_maintainers_work_is_refused_and_nothing_installed(
        tmp_path, laptop, answer, says):
    code_of = 3 if answer.startswith("state=") else 0
    body = release_body(**{"sitting-checkout": run.Result(code_of, answer)})
    runner, code = prepare(tmp_path, laptop, body, "release")
    assert code == 2
    assert next(s for s in runner.steps if s.name == "checkout").reason == says
    assert "sitting-install" not in body.steps()


@pytest.mark.parametrize("answer, says", [
    ("pip_version=26.2\nversions=0.5.7 0.5.7 0.5.7 0.5.7\ndeclared=0.5.8 0.5.8 0.5.8 0.5.8 \n",
     "the venv names 0.5.7 0.5.7 0.5.7 0.5.7 where the checkout declares 0.5.8 0.5.8 0.5.8 0.5.8"),
    (run.Result(6, "upgrade=failed\ntail=ERROR: THESE PACKAGES DO NOT MATCH THE HASHES FROM THE REQUIREMENTS FILE.\n"),
     "pip==26.2 could not be installed from its hashed pin (exit 6): "
     "ERROR: THESE PACKAGES DO NOT MATCH THE HASHES FROM THE REQUIREMENTS FILE."),
    (run.Result(6, "pip=failed\ntail=ERROR: No matching distribution found for piper-tts>=1.8\n"),
     "the install exited 6: ERROR: No matching distribution found for piper-tts>=1.8"),
])
def test_a_venv_that_does_not_name_the_checkouts_versions_is_not_reinstalled(tmp_path, laptop, answer, says):
    """The 0.5.6 metadata a venv kept after 0.5.7's checkout (ledger L145)
    is what this catches."""
    runner, code = prepare(tmp_path, laptop, release_body(**{"sitting-install": answer}), "release")
    assert code == 2 and runner.verdict == "body run not done: the venv in ~/Documents/emet was not reinstalled"
    assert next(s for s in runner.steps if s.name == "install").reason == says


@pytest.mark.parametrize("answer, says", [
    ("talk=yes\ncode=1\nsaid=FAIL emet-sdk/examples/pi-speakerphone.yaml  (manifest)\n"
     "said=     x driver_not_installed /audio/input\n",
     "emet validate --verify-drivers exited 1: FAIL emet-sdk/examples/pi-speakerphone.yaml  (manifest)"),
    ("code=0\n", "emet-talk is not in the venv of ~/Documents/emet"),
])
def test_a_reinstalled_venv_whose_drivers_or_emet_talk_are_missing_is_not_ready(tmp_path, laptop, answer, says):
    runner, code = prepare(tmp_path, laptop, release_body(**{"sitting-validate": answer}), "release")
    assert code == 1
    assert next(s for s in runner.steps if s.name == "validate").reason == says
    assert runner.verdict.startswith("sitting not ready: ~/Documents/emet on sixth-list-bank-v1 at e377001, ")


def test_an_unreachable_body_prepares_nothing(tmp_path, laptop):
    for kind in run.SITTINGS:
        runner, code = prepare(tmp_path / kind, laptop, FakeBody(unreachable=True), kind)
        assert code == 2 and runner.verdict.startswith("body run not done: the body did not answer over SSH")


# --------------------------------------------- the scripts in a real shell


GIT = shutil.which("git")


def git_env(home: Path) -> dict[str, str]:
    """Git with no configuration of this machine's and a committer of the
    test's own."""
    return dict(os.environ, HOME=str(home), GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0",
                GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
                GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid")


class Repo:
    """A git work tree of the test's own: the public repository, or the
    maintainer's checkout."""

    def __init__(self, path: Path, env: dict[str, str]) -> None:
        self.path, self.env = path, env

    def git(self, *args: str) -> str:
        return subprocess.run([GIT, *args], cwd=self.path, env=self.env, check=True, capture_output=True,
                              text=True, timeout=60).stdout.strip()

    def commit(self, files: dict[str, str], message: str) -> str:
        for name, text in files.items():
            (self.path / name).parent.mkdir(parents=True, exist_ok=True)
            (self.path / name).write_text(text, encoding="utf-8", newline="\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)
        return self.git("rev-parse", "HEAD")


#: The body's record.py, standing in for the real one: --check reads the plan
#: and prints its id, and refuses a plan that says it is bad.
RECORD_STUB = '''\
import json, sys
plan = json.load(open(sys.argv[1], encoding="utf-8"))
if plan.get("bad"):
    print("record: " + sys.argv[1] + ":", file=sys.stderr)
    print("the plan is bad", file=sys.stderr)
    sys.exit(2)
print(plan["id"] + ": 1 files, 1 takes" + (", checked" if "--check" in sys.argv else ", recorded"))
'''


def versioned(version: str) -> dict[str, str]:
    return {f"{p}/pyproject.toml": f'[project]\nname = "{p}"\nversion = "{version}"\n' for p in run.PACKAGES}


@pytest.fixture
def world(tmp_path, monkeypatch):
    """The public repository with master and a branch, a home with the
    runner's folder and a nightly's tree in it, and python3 on the PATH."""
    if GIT is None:
        pytest.skip("no git on this machine")
    base.posix_bash()
    home = tmp_path / "home"
    home.mkdir()
    env = git_env(home)
    for key in ("HOME", "GIT_CONFIG_NOSYSTEM", "GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME",
                "GIT_COMMITTER_EMAIL"):
        monkeypatch.setenv(key, env[key])
    up = Repo(tmp_path / "up", env)
    up.path.mkdir()
    up.git("init", "-q", "-b", "master")
    files = {"tools/bank/record.py": RECORD_STUB, "tools/bank/plans/a.json": '{"id": "a"}\n',
             "emet-sdk/examples/note.txt": "one\n", **versioned("0.5.7")}
    first = up.commit(files, "0.5.7: the first")
    up.git("tag", "v0.5.7")
    up.git("checkout", "-q", "-b", "sixth")
    second = up.commit({"emet-sdk/examples/note.txt": "two\n", **versioned("0.5.8")}, "Bank v1's sitting")
    up.git("checkout", "-q", "master")
    monkeypatch.setattr(run, "UPSTREAM", up.path.as_posix())
    nightly = home / "emet-ci" / "emet"
    nightly.mkdir(parents=True)
    (nightly / "marker.txt").write_text("master's tree\n", encoding="utf-8")
    (home / "emet-ci" / "source.json").write_text('{"kind": "nightly"}\n', encoding="utf-8")
    base.program(tmp_path / "bin" / "python3", Path(sys.executable).as_posix())
    monkeypatch.setenv("PATH", str(tmp_path / "bin") + os.pathsep + os.environ["PATH"])
    return {"home": home, "up": up, "first": first, "second": second, "env": env, "tmp": tmp_path}


class ShellBody(base.BashBody):
    """The body's shell for every script but the preflight's, whose board
    readings (`ps -eo`, `uptime`, `vcgencmd`) only the body has: that one is
    answered as a quiet body with this home folder would answer it."""

    def __init__(self, home: Path) -> None:
        super().__init__(home)
        self.board = base.preflight_out().replace(f"home={base.HOME}\n", f"home={base.shell_home(home)}\n")

    def run(self, script: str, *, timeout: float = 120.0):
        if FakeBody.step_of(script) == "preflight":
            return run.Result(0, self.board)
        return super().run(script, timeout=timeout)


def real_prepare(world, laptop, kind: str, ref: str, name: str):
    args = run.parse_args(["--release", "0.5.8", "--sitting-prepare", kind, "--commit", ref,
                           "--out", str(world["tmp"] / name)])
    runner = run.BodyRun(args, remote=ShellBody(world["home"]), laptop=laptop, clock=lambda: base.NOW,
                         log_check=world["tmp"] / "none.py", history=[], sleep=lambda s: None,
                         top=world["tmp"] / "top")
    return runner, runner.run()


def test_the_bank_tree_in_a_real_shell_leaves_the_nightlys_tree_alone_and_sit_py_finds_it(world, laptop):
    """Real shell: the branch's commit lands in ~/emet-ci/sitting/emet with
    its source.json beside it, the plan check runs the tree's record.py, the
    tree and source.json the nightly swaps are as they were, and the
    prompter's command line, run from --tree's value, finds the plan. Then a
    commit with a plan record.py refuses leaves the sitting not ready.
    (Each process Git Bash starts costs a second or two on Windows, so one
    test carries both.)"""
    home = world["home"]
    runner, code = real_prepare(world, laptop, "bank", "sixth", "out")
    assert code == 0, (runner.verdict, [(s.name, s.reason) for s in runner.steps])
    tree = home / "emet-ci" / "sitting" / "emet"
    assert (tree / "emet-sdk" / "examples" / "note.txt").read_text(encoding="utf-8") == "two\n"
    source = json.loads((home / "emet-ci" / "sitting" / "source.json").read_text(encoding="utf-8"))
    assert source["head"] == world["second"] and source["ref"] == "sixth" and source["kind"] == "sitting tree"
    assert not (home / "emet-ci" / "sitting" / "incoming").exists()
    assert (home / "emet-ci" / "emet" / "marker.txt").read_text(encoding="utf-8") == "master's tree\n"
    assert (home / "emet-ci" / "source.json").read_text(encoding="utf-8") == '{"kind": "nightly"}\n'
    assert not (home / "emet-ci" / "lock").exists(), "the lock is freed"
    plans = next(s for s in runner.steps if s.name == "plans")
    assert plans.details["plans"] == [{"plan": "tools/bank/plans/a.json", "code": "0", "said": "a: 1 files, 1 takes, checked"}]
    # sit.py's prompter changes to the tree it is given and runs record.py there.
    words = ["python3", "tools/bank/record.py", "tools/bank/plans/a.json", "--bank", "~/voicebank"]
    assert run.SITTING_TREE.startswith("~/")
    line = f'cd "$HOME"/{run.SITTING_TREE[2:]} && ' + " ".join(words)
    said = base.BashBody(home).run(line + "\n")
    assert said.out.strip() == "a: 1 files, 1 takes, recorded", said.err
    help_text = subprocess.run([sys.executable, str(SIT_PY), "--help"], capture_output=True, text=True, timeout=60)
    assert "--tree" in help_text.stdout
    world["up"].git("checkout", "-q", "sixth")
    world["up"].commit({"tools/bank/plans/b.json": '{"id": "b", "bad": true}\n'}, "A plan that is bad")
    runner, code = real_prepare(world, laptop, "bank", "sixth", "out-2")
    assert code == 1
    plans = next(s for s in runner.steps if s.name == "plans")
    assert plans.reason == "record.py --check refused 1 plan(s): tools/bank/plans/b.json exit 2: the plan is bad"
    assert (tree / "tools" / "bank" / "plans" / "b.json").is_file(), "the tree is in place all the same"


def maintainers_checkout(world, *, branch: str = "master") -> Repo:
    """The maintainer's checkout, cloned from the public repository, with a
    venv whose python, emet and emet-talk write down what they are asked
    and answer as an installed venv would."""
    path = world["home"] / "Documents" / "emet"
    path.parent.mkdir(parents=True)
    subprocess.run([GIT, "clone", "-q", "-b", branch, world["up"].path.as_posix(), str(path)], env=world["env"],
                   check=True, capture_output=True, timeout=60)
    checkout = Repo(path, world["env"])
    # The Pi's checkout last fetched before the release's branch was pushed
    # (A8 F1), so it holds no origin/ ref of it; the runner's fetch must
    # bring one for the branch to follow (G3-tests-6).
    checkout.git("update-ref", "-d", "refs/remotes/origin/sixth")
    venv = path / ".venv" / "bin"
    venv.mkdir(parents=True)
    asked = (world["tmp"] / "asked.log").as_posix()
    versions = 'v=$(for p in emet-sdk emet-hal emet-providers emet-engine; do sed -n \'s/^version = "\\(.*\\)"$/\\1/p\' "$p/pyproject.toml"; done | tr "\\n" " ")'
    scripts = {
        "python": (f'#!/bin/sh\necho "python $*" >> "{asked}"\n{versions}\n'
                   'case "$*" in "-m pip --version"*) echo "pip 26.2 from /x (python 3.13)" ;; '
                   '"-c "*) echo "versions=$v" ;; esac\nexit 0\n'),
        "emet": f'#!/bin/sh\necho "emet $*" >> "{asked}"\necho "ok   $3  (manifest)"\nexit 0\n',
        "emet-talk": "#!/bin/sh\nexit 0\n",
    }
    for name, text in scripts.items():
        (venv / name).write_text(text, encoding="utf-8", newline="\n")
        (venv / name).chmod(0o755)
    # The venv is no file of the repository's, as the real one is ignored.
    (path / ".git" / "info" / "exclude").write_text(".venv/\n", encoding="utf-8")
    return checkout


def test_the_release_checkout_in_a_real_shell_follows_the_branch_and_detaches_at_a_tag(world, laptop):
    """Real shell: a clean checkout on master moves to the pushed branch,
    created at its tip and following origin's; the venv is installed pip
    first from its hashed pin; then a tag is checked out detached. The
    maintainer's untracked files stay."""
    checkout = maintainers_checkout(world)
    (checkout.path / "notes-of-mine.txt").write_text("keep me\n", encoding="utf-8")
    runner, code = real_prepare(world, laptop, "release", "sixth", "out")
    assert code == 0, (runner.verdict, [(s.name, s.reason) for s in runner.steps])
    assert checkout.git("rev-parse", "HEAD") == world["second"]
    assert checkout.git("symbolic-ref", "--short", "HEAD") == "sixth"
    assert checkout.git("rev-parse", "--abbrev-ref", "sixth@{upstream}") == "origin/sixth"
    assert (checkout.path / "notes-of-mine.txt").read_text(encoding="utf-8") == "keep me\n"
    steps = {s.name: s for s in runner.steps}
    assert steps["checkout"].details["before"] == "master" and steps["checkout"].details["after"] == "sixth"
    assert steps["install"].details["versions"] == ["0.5.8"] * 4
    asked = (world["tmp"] / "asked.log").read_text(encoding="utf-8").splitlines()
    pip = [line for line in asked if " -m pip install " in f" {line} "]
    assert "--require-hashes --upgrade -r" in pip[0] and pip[1].endswith("-e emet-engine[dev]")
    assert f"emet validate --verify-drivers {' '.join(run.REFERENCE_PAIR)}" in asked
    pin = world["home"] / "emet-ci" / "runs" / runner.stamp / "pip-pin.txt"
    assert pin.read_text(encoding="utf-8") == run.pip_pin() + "\n"
    runner, code = real_prepare(world, laptop, "release", "v0.5.7", "out-2")
    assert code == 0, (runner.verdict, [(s.name, s.reason) for s in runner.steps])
    assert checkout.git("rev-parse", "HEAD") == world["first"]
    assert runner.steps[2].details["versions"] == ["0.5.7"] * 4
    assert subprocess.run([GIT, "symbolic-ref", "-q", "HEAD"], cwd=checkout.path, env=world["env"],
                          capture_output=True, timeout=60).returncode == 1, "a tag is checked out detached"


def test_a_real_checkout_that_could_lose_the_maintainers_work_is_refused(world, laptop):
    """Real shell: a change to a tracked file, a local branch with a commit
    of his own, a detached HEAD at a commit of his own that no branch holds
    (G3-code-1), an untracked file the branch would overwrite, and an
    ignored one (G3-code-5) each stop the checkout before anything of his
    moves, and nothing is installed. The five run one after another on one
    checkout, each put back after."""
    checkout = maintainers_checkout(world)
    note = checkout.path / "emet-sdk" / "examples" / "note.txt"

    def refused(name: str) -> str:
        where = (checkout.git("rev-parse", "HEAD"), checkout.git("rev-parse", "--symbolic-full-name", "HEAD"))
        runner, code = real_prepare(world, laptop, "release", "sixth", name)
        assert code == 2, runner.verdict
        assert (checkout.git("rev-parse", "HEAD"), checkout.git("rev-parse", "--symbolic-full-name", "HEAD")) == where
        assert not (world["tmp"] / "asked.log").exists(), "nothing is installed"
        return next(s for s in runner.steps if s.name == "checkout").reason

    note.write_text("my own edit\n", encoding="utf-8", newline="\n")
    reason = refused("dirty")
    assert reason == ("~/Documents/emet has changes to tracked files, which a checkout could lose: "
                      "M emet-sdk/examples/note.txt"), reason
    assert note.read_text(encoding="utf-8") == "my own edit\n"
    checkout.git("checkout", "--", "emet-sdk/examples/note.txt")

    checkout.git("checkout", "-q", "-b", "sixth", world["first"])
    his = checkout.commit({"mine.txt": "a commit of his own\n"}, "his own")
    checkout.git("checkout", "-q", "master")
    reason = refused("diverged")
    assert reason == "the local branch sixth holds a commit origin's sixth does not, so it was left as it was", reason
    assert checkout.git("rev-parse", "sixth") == his
    checkout.git("branch", "-q", "-D", "sixth")

    checkout.git("checkout", "-q", "--detach")
    own = checkout.commit({"his-work.txt": "a fix he made on the Pi\n"}, "his own work")
    reason = refused("detached-own")
    assert reason == (f"~/Documents/emet is detached at {own[:7]} his own work, which no branch or tag holds, so it "
                      "was left as it was; a checkout would leave that commit to the reflog"), reason
    checkout.git("checkout", "-q", "master")

    world["up"].git("checkout", "-q", "sixth")
    world["up"].commit({"loose.txt": "the branch's\n"}, "Add loose.txt")
    (checkout.path / "loose.txt").write_text("his own, untracked\n", encoding="utf-8")
    reason = refused("untracked")
    assert reason.startswith("git checkout refused: ") and "loose.txt" in reason, reason
    assert (checkout.path / "loose.txt").read_text(encoding="utf-8") == "his own, untracked\n"
    (checkout.path / "loose.txt").unlink()

    exclude = checkout.path / ".git" / "info" / "exclude"
    exclude.write_text(exclude.read_text(encoding="utf-8") + "notes.txt\n", encoding="utf-8")
    notes = checkout.path / "notes.txt"
    notes.write_text("his own notes, kept out of git\n", encoding="utf-8")
    world["up"].commit({"notes.txt": "the branch's notes\n"}, "Add notes.txt")
    reason = refused("ignored")
    assert reason.startswith("git checkout refused: ") and "notes.txt" in reason, reason
    assert notes.read_text(encoding="utf-8") == "his own notes, kept out of git\n"
