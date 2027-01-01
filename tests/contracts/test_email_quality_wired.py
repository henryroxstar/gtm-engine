"""Contract: the email-quality loop stays CONNECTED to something.

Modelled on `test_brief_lint_wired.py`, for the same reason and against the same failure.
Every function in this loop is unit-tested elsewhere; none of those tests notices if the
component stops being invoked. This repo has shipped that exact defect four times —
`--json` never passed, five unreachable catalogue rules, `cta-unstaged-artifact` dead
since the day it shipped, and `[roles.judge]` itself, which sat in the model registry for
a day with no consumer while the surrounding harness was reported done. `models.toml`
carries the warning in its own comment: *a component named in a design doc and absent from
the registry looks exactly like one that works.*

So these tests assert wiring, not behaviour. They are deliberately shallow and deliberately
annoying to delete.
"""

from __future__ import annotations

import csv
import re
from fnmatch import fnmatch
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SEQUENCE_BODY = REPO / "plugin" / "skills" / "email-sequence" / "body_template.md"
QUALITY_BODY = REPO / "plugin" / "skills" / "email-quality" / "body_template.md"


# ── R1: the components are actually invoked ───────────────────────────────────


def test_the_skill_tells_the_run_to_persist_a_qa_record():
    """Without `--json` on the gate, the rule lifecycle report has nothing to read.

    This is the single highest-leverage line in the whole loop: `rule_lifecycle_report`
    was written, tested, and returned an empty report forever, because zero QA records
    existed on disk. Delete this flag and every rule reverts to `no-control` — which the
    report will honestly say, and which nobody will notice.
    """
    text = SEQUENCE_BODY.read_text(encoding="utf-8")
    assert "--json content/" in text, (
        "the merge-render gate command no longer persists a QA record; "
        "gtm_core.eval_calibration rules is inert again"
    )
    assert "--sequence-id" in text, (
        "QA records without a sequence-id cannot be scoped, and a directory holding two "
        "campaigns aggregates into one confident, wrong fire rate"
    )


def test_the_skill_tells_the_run_to_invoke_the_judge():
    """The reading pass must route to `email-quality`, not just describe reading."""
    text = SEQUENCE_BODY.read_text(encoding="utf-8")
    assert "email-quality judge" in text, (
        "email-sequence no longer points its reading pass at the judge — the judge is "
        "wired, tested, and never called"
    )


def test_roles_judge_has_a_consumer():
    """`[roles.judge]` must resolve somewhere in the tree.

    Kills the exact failure class `gtm_core/models.toml` warns about in its own comment.
    A registry role with no consumer is indistinguishable from a working one by reading
    the registry.
    """
    from gtm_core.models import resolve_model

    spec = resolve_model("judge")
    assert spec.provider == "anthropic", (
        "the judge role must resolve to a Claude model — judged rows carry prospect PII "
        "and CLAUDE.md's model discipline binds this role"
    )

    consumers = [
        p
        for p in (REPO / "agent").rglob("*.py")
        if 'resolve_model("judge")' in p.read_text(encoding="utf-8")
    ]
    assert consumers, (
        "nothing in agent/ resolves the `judge` role. The role is registered and inert — "
        "the precise defect models.toml's own comment was added to prevent."
    )


def test_the_judge_mcp_server_is_registered_with_the_sdk():
    """A server that exists but is never spawned is the same as one that does not exist."""
    import dataclasses

    from agent.config import Config
    from agent.mcp_config import build_mcp_servers

    base = Config.from_env(repo_root=REPO)
    cfg = dataclasses.replace(base, anthropic_api_key="sk-test")
    servers = build_mcp_servers(cfg, "example")
    assert "judge" in servers, "the judge MCP server is not wired into mcp_config"
    assert servers["judge"]["args"] == ["-m", "agent.mcp.judge", "--transport", "stdio"]
    assert servers["judge"]["env"]["GTM_PROFILE"] == "example", (
        "without GTM_PROFILE the worker cannot scope its cost ledger or read a budget cap"
    )


def test_the_judge_server_is_a_registered_egress_allowlist_entry():
    """The judge makes HTTP calls. §R6 requires that to be a registered, reviewed entry.

    Positive control on the rule itself: the allowlist must ALSO still name vision, so a
    test that passes because the allowlist was emptied is impossible.
    """
    rules = (REPO / ".semgrep" / "gtm-invariants.yml").read_text(encoding="utf-8")
    assert "/agent/mcp/judge/**" in rules, (
        "the judge performs egress and is not on the §R6 allowlist — either register it "
        "or route its calls through an existing tool"
    )
    assert "/agent/mcp/vision/**" in rules, "allowlist looks emptied; this test is vacuous"


# ── R11: a partial batch must not read as a complete one ──────────────────────


def test_judge_record_count_equals_row_count():
    """`check-complete` fails on a short batch and passes on a full one.

    The positive control is the second half: a check that always fails is as useless as
    one that always passes, and 'every mistake looks like a deny' is this repo's own
    recurring lesson.
    """
    from gtm_core.adjudication import Adjudication, completeness

    rows = [{"email": "a@acme.example"}, {"email": "b@acme.example"}]
    full = [
        Adjudication(email="a@acme.example", verdict="send", score=4),
        Adjudication(email="b@acme.example", verdict="drop", score=1),
    ]
    short = full[:1]

    assert completeness(rows, full).complete, "a complete batch must report complete"
    result = completeness(rows, short)
    assert not result.complete
    assert result.missing == ["b@acme.example"]


def test_write_verdicts_refuses_a_partially_judged_list(tmp_path):
    """A half-judged list written as a judged one reports confidence it does not have."""
    from gtm_core.adjudication import Adjudication, main, write_records

    csv_path = tmp_path / "list.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["email", "company"])
        w.writeheader()
        w.writerow({"email": "a@acme.example", "company": "Acme"})
        w.writerow({"email": "b@acme.example", "company": "Acme"})

    records = tmp_path / "rec.jsonl"
    write_records([Adjudication(email="a@acme.example", verdict="send", score=4)], records)
    out = tmp_path / "out.csv"
    rc = main(
        ["write-verdicts", "--csv", str(csv_path), "--records", str(records), "--out", str(out)]
    )
    assert rc == 1, "write-verdicts accepted a partial batch"
    assert not out.exists(), "a refused write must not leave a half-written file"

    # Positive control: the same command succeeds once every row has a record.
    write_records(
        [
            Adjudication(email="a@acme.example", verdict="send", score=4),
            Adjudication(email="b@acme.example", verdict="drop", score=1, evidence="no fit"),
        ],
        records,
    )
    assert (
        main(
            ["write-verdicts", "--csv", str(csv_path), "--records", str(records), "--out", str(out)]
        )
        == 0
    )
    written = list(csv.DictReader(out.open(encoding="utf-8")))
    # The judge writes its OWN columns. Before 2026-08-27 it wrote `verdict`, which is the
    # researcher's, so a judge `send` silently erased a research `re-angle` or `drop` and
    # the enrollment gate then admitted the row.
    assert [r["judge_verdict"] for r in written] == ["send", "drop"]
    assert written[1]["judge_verdict_reason"] == "no fit", (
        "a non-send verdict with no reason is blocked by signal_record — the reason is "
        "what makes the verdict re-checkable"
    )


def test_write_verdicts_never_touches_the_research_verdict(tmp_path):
    """`verdict` has one writer: the researcher. This is what makes 'the judge ranks and
    never blocks' true of the artifact rather than only of the documentation."""
    from gtm_core.adjudication import Adjudication, main, write_records

    csv_path = tmp_path / "list.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["email", "verdict", "verdict_reason"])
        w.writeheader()
        w.writerow({"email": "a@acme.example", "verdict": "drop", "verdict_reason": "competitor"})

    records = tmp_path / "rec.jsonl"
    write_records([Adjudication(email="a@acme.example", verdict="send", score=5)], records)
    out = tmp_path / "out.csv"
    assert (
        main(
            ["write-verdicts", "--csv", str(csv_path), "--records", str(records), "--out", str(out)]
        )
        == 0
    )
    row = next(iter(csv.DictReader(out.open(encoding="utf-8"))))
    assert row["verdict"] == "drop", "the judge overwrote the researcher's verdict"
    assert row["verdict_reason"] == "competitor"
    assert row["judge_verdict"] == "send"


def test_write_verdicts_collapses_touches_worst_first(tmp_path):
    """One address carries one record per touch; keeping the last made the row-level
    verdict depend on iteration order."""
    from gtm_core.adjudication import Adjudication, main, write_records

    csv_path = tmp_path / "list.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["email"])
        w.writeheader()
        w.writerow({"email": "a@acme.example"})

    records = tmp_path / "rec.jsonl"
    write_records(
        [
            Adjudication(
                email="a@acme.example", verdict="drop", score=1, touch=1, evidence="wrong seat"
            ),
            Adjudication(email="a@acme.example", verdict="send", score=4, touch=2),
        ],
        records,
    )
    out = tmp_path / "out.csv"
    assert (
        main(
            ["write-verdicts", "--csv", str(csv_path), "--records", str(records), "--out", str(out)]
        )
        == 0
    )
    row = next(iter(csv.DictReader(out.open(encoding="utf-8"))))
    assert row["judge_verdict"] == "drop", "a later clean touch retracted an earlier defect"
    assert row["judge_verdict_reason"] == "wrong seat"


def test_judge_calibrated_is_blank_when_nobody_asked(tmp_path):
    """Tri-state on disk: '' (never checked) is not 'false' (checked, and it failed)."""
    from gtm_core.adjudication import Adjudication, main, write_records

    csv_path = tmp_path / "list.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["email"])
        w.writeheader()
        w.writerow({"email": "a@acme.example"})
    records = tmp_path / "rec.jsonl"
    write_records([Adjudication(email="a@acme.example", verdict="send", score=4)], records)
    out = tmp_path / "out.csv"
    main(["write-verdicts", "--csv", str(csv_path), "--records", str(records), "--out", str(out)])
    assert next(iter(csv.DictReader(out.open(encoding="utf-8"))))["judge_calibrated"] == ""


def test_judge_calibrated_is_false_when_the_profile_has_no_sealed_holdout(tmp_path, monkeypatch):
    from gtm_core.adjudication import Adjudication, main, write_records

    monkeypatch.setenv("GTM_CONTENT_ROOT", str(tmp_path))
    csv_path = tmp_path / "list.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["email"])
        w.writeheader()
        w.writerow({"email": "a@acme.example"})
    records = tmp_path / "rec.jsonl"
    write_records([Adjudication(email="a@acme.example", verdict="send", score=4)], records)
    out = tmp_path / "out.csv"
    main(
        [
            "write-verdicts",
            "--csv",
            str(csv_path),
            "--records",
            str(records),
            "--out",
            str(out),
            "--profile",
            "acme",
        ]
    )
    assert next(iter(csv.DictReader(out.open(encoding="utf-8"))))["judge_calibrated"] == "false"


# ── R7: a repaired body cannot skip the deterministic tier ────────────────────


def test_a_repaired_body_is_re_linted_before_it_can_be_enrolled():
    """Repair runs AFTER the copy gates, so a re-composed body can reintroduce a defect."""
    text = QUALITY_BODY.read_text(encoding="utf-8")
    assert "gtm_core.outreach_lint render <spec> --csv <repaired.csv>" in text, (
        "the repair loop no longer re-runs the deterministic gates on the repaired body; "
        "a re-composed email can now ship carrying a violation a rule already knows about"
    )


def test_the_skill_forbids_prefill_on_the_validating_round():
    """Prefill anchoring (R5) is a prompt-level decision, so the prompt has to carry it."""
    text = QUALITY_BODY.read_text(encoding="utf-8")
    assert "Do not pass `--prefill`" in text, (
        "the blind-first-round instruction is gone — the judge can now anchor the very "
        "labels meant to validate it"
    )


# ── R4: the disqualification has to survive into the next send list ───────────


def test_eval_disqualified_is_not_a_provider_dnc_reason():
    """A fit judgment must never reach the provider's permanent, unremovable DNC list."""
    from gtm_core import suppression

    assert suppression.EVAL_DISQUALIFIED not in suppression.PROVIDER_DNC_REASONS
    assert suppression.EVAL_WRONG_PERSON not in suppression.PROVIDER_DNC_REASONS
    # Positive control: the reason that SHOULD be there still is.
    assert "dnc-optout" in suppression.PROVIDER_DNC_REASONS


def test_a_regenerated_send_csv_still_excludes_an_eval_disqualified_row(tmp_path):
    """The R4 end-to-end: rebuild the CSV and prove the row is still excluded.

    This is the only risk in the plan with no recovery path — the send has happened. So
    the test rebuilds a build output from scratch (simulating a pool rebuild, which drops
    every in-file annotation) and asserts the ledger still catches the row.
    """
    from gtm_core.suppression import EVAL_DISQUALIFIED, Suppression, load, record, verify

    ledger = tmp_path / "suppression.csv"
    record(
        ledger,
        [Suppression(email="wrong@acme.example", reason=EVAL_DISQUALIFIED, date="2026-08-22")],
    )

    # A freshly rebuilt pool: no `suppression` column at all, and the row is back.
    rebuilt = tmp_path / "ready-to-load.csv"
    with rebuilt.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["email", "company"])
        w.writeheader()
        w.writerow({"email": "wrong@acme.example", "company": "Acme"})
        w.writerow({"email": "fine@beta.example", "company": "Beta"})

    findings = verify(rebuilt, load(ledger))
    assert findings, "a rebuild dropped the suppression and nothing caught it"
    assert "suppression" in findings[0]

    # Positive control: once the rebuild honours the ledger, verify passes. Without this
    # half, a `verify` that always returns findings would pass the test above too.
    with rebuilt.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["email", "company", "suppression"])
        w.writeheader()
        w.writerow(
            {"email": "wrong@acme.example", "company": "Acme", "suppression": EVAL_DISQUALIFIED}
        )
        w.writerow({"email": "fine@beta.example", "company": "Beta", "suppression": ""})
    assert verify(rebuilt, load(ledger)) == []


# ── R14: docs cannot claim a phase is built while its wiring test is absent ───


def test_the_judge_is_documented_where_the_model_discipline_lives():
    """A new live PII-bearing model role is a CLAUDE.md fact, not an implementation detail."""
    claude_md = (REPO / "CLAUDE.md").read_text(encoding="utf-8")
    # Deliberately specific. A bare `"judge" in text` passes on the word "judgement",
    # which is already in this file — caught while writing this test, and exactly the
    # weak-assertion class that makes a green suite meaningless.
    assert "`judge`" in claude_md, (
        "CLAUDE.md's model discipline does not name the `judge` role — a live, "
        "PII-bearing role that must resolve to Claude belongs in the invariant doc"
    )
    assert "role `judge`" in claude_md or "roles.judge" in claude_md, (
        "the judge is mentioned but not as a model role bound by the discipline section"
    )


@pytest.mark.parametrize(
    "verb",
    ["score", "rules", "reconcile", "self-agreement", "intra-rater"],
)
def test_every_p1_p2_p3_function_has_a_cli_entry_point(verb):
    """The three phases were 'built' for days with no way to run them."""
    from gtm_core import eval_calibration

    with pytest.raises(SystemExit):
        eval_calibration.main([verb, "--help"])


def test_the_judge_writes_only_inside_the_content_root():
    """Tenant boundary: a judge that can write anywhere is a hole, not a worker."""
    src = (REPO / "agent" / "mcp" / "judge" / "scoring.py").read_text(encoding="utf-8")
    assert "resolve_content_root" in src and "relative_to(" in src, (
        "the judge no longer confines out_path to the resolved content root"
    )
    server = (REPO / "agent" / "mcp" / "judge" / "server.py").read_text(encoding="utf-8")
    assert "confine_to_content_root(out_path)" in server, (
        "the confinement helper exists but score_emails no longer calls it"
    )


def test_the_judge_scores_every_row_not_a_sample():
    """Per-row coverage is the point; a sampling judge silently un-covers the list."""
    server = (REPO / "agent" / "mcp" / "judge" / "server.py").read_text(encoding="utf-8")
    scoring = (REPO / "agent" / "mcp" / "judge" / "scoring.py").read_text(encoding="utf-8")
    # BOTH transports must walk the whole list — a fallback that samples would silently
    # under-cover exactly when the primary path is unavailable.
    assert "for index, row in enumerate(rows)" in server, "the api path stopped iterating every row"
    assert "unscored=True" in scoring, (
        "a row the judge cannot read must be recorded unscored, never dropped"
    )

    # The sdk path batches, and since 2026-09-08 it batches PER LANE so one prompt carries
    # one rubric. Checked by calling the splitter rather than by grepping for the loop it
    # used to be written as: the property is that every row is covered exactly once, which
    # a string match cannot see and which a lane-grouping bug would break silently.
    from agent.mcp.judge.scoring import SDK_BATCH_ROWS, lane_batches, lane_of

    rows = [{"lane": lane} for lane in ["generic", "signal", "generic", "", "repair"] * 7]
    batches = lane_batches(rows, SDK_BATCH_ROWS)

    covered = [i for _, idxs in batches for i in idxs]
    assert sorted(covered) == list(range(len(rows))), (
        "the sdk path no longer covers every row exactly once"
    )
    for lane, idxs in batches:
        assert idxs, "an empty batch would spend a subprocess on nothing"
        assert len(idxs) <= SDK_BATCH_ROWS, "a batch exceeded the configured width"
        assert {lane_of(rows[i]) for i in idxs} == {lane}, (
            "a batch mixed lanes — one prompt carries one rubric, so its rows would be "
            "asked the wrong question"
        )


def test_the_internal_eval_record_is_never_shown_to_a_labeler():
    """The sheet renderer must not print the fields that reveal a planted row."""
    from gtm_core.eval_calibration import GoldenRow, render_labeling_sheet

    row = GoldenRow(
        row_id="a" * 16,
        spec="spec.md",
        csv="list.csv",
        touch=1,
        email="someone@acme.example",
        subject="A subject",
        body="A body.",
        context={"title": "Head of Ops", "company": "Acme"},
        injected=True,
        injected_rule="company-allcaps",
    )
    sheet = render_labeling_sheet([row])
    assert "company-allcaps" not in sheet, "the sheet reveals which rows are planted"
    assert "someone@acme.example" not in sheet, "the sheet leaks the recipient address"
    # Positive control: it does render the thing a labeler is supposed to read.
    assert "A body." in sheet


def test_the_qa_record_carries_what_the_rule_report_reads(tmp_path):
    """The two ends of the P2 join must agree on field names.

    `rule_fire_rates` reads `renders`, `by_rule` and `checks_run`. If the linter renames
    one, the report silently returns zero fires for every rule and reads as a clean fleet.
    """
    from gtm_core.eval_calibration import rule_fire_rates

    record = {
        "renders": 10,
        "by_rule": {"specificity": {"ERROR": 3}},
        "checks_run": {"specificity": {}, "hedge-missing": {}},
    }
    rates = rule_fire_rates([record])
    assert rates["specificity"] == (3, 10)
    assert rates["hedge-missing"] == (0, 10), (
        "a rule that ran and found nothing must report 0/N, not vanish — a missing rule "
        "and a clean rule are different findings"
    )
    del tmp_path


# ── dual auth: key-first, OAuth fallback ──────────────────────────────────────
# The judge must run whether or not an API key exists. Production (docker-compose)
# provides one; a local Claude Code session does not and uses the host's OAuth via the
# Agent SDK instead. Both paths must exist, and which one ran must be recorded.


def test_backend_is_api_when_a_key_is_present(monkeypatch):
    from agent.mcp.judge import scoring

    # ModelSpec is frozen and `api_key()` reads os.getenv(api_key_env) at call time, so
    # the env var IS the seam — patching the object raises FrozenInstanceError.
    monkeypatch.setenv(scoring._SPEC.api_key_env, "sk-test")
    backend, reason = scoring.select_backend()
    assert backend == "api"
    assert "one row per request" in reason


def test_backend_falls_back_to_sdk_when_no_key(monkeypatch):
    """The whole point of the fallback: no key must not mean no judge."""
    from agent.mcp.judge import scoring

    monkeypatch.delenv(scoring._SPEC.api_key_env, raising=False)
    backend, reason = scoring.select_backend()
    assert backend == "sdk"
    assert "host's own auth" in reason


def test_the_judge_server_is_registered_even_without_a_key():
    """Gating registration on the key would delete the very fallback that exists for the
    no-key case — the judge would be absent exactly when the fallback should run."""
    import dataclasses

    from agent.config import Config
    from agent.mcp_config import build_mcp_servers

    base = Config.from_env(repo_root=REPO)
    keyless = build_mcp_servers(dataclasses.replace(base, anthropic_api_key=None), "example")
    assert "judge" in keyless, "no judge server without a key — the OAuth fallback is unreachable"
    assert "ANTHROPIC_API_KEY" not in keyless["judge"]["env"], (
        "an empty key was passed through; the worker would try the API path and fail"
    )

    withkey = build_mcp_servers(dataclasses.replace(base, anthropic_api_key="sk-test"), "example")
    assert withkey["judge"]["env"]["ANTHROPIC_API_KEY"] == "sk-test"
    # Positive control: a worker that IS key-gated stays key-gated.
    assert "vision" not in keyless and "vision" in withkey


def test_every_record_says_which_backend_produced_it():
    """A holdout scored across both transports is a confound. It must be a visible one.

    The SDK path batches to amortise subprocess cost, which trades away some of the
    per-row independence the confusion matrix and Cohen's kappa assume. `backend` and
    `judge_batch` are what make that trade measurable rather than invisible.
    """
    from gtm_core.adjudication import Adjudication

    rec = Adjudication(email="a@x.example", verdict="send", score=4, backend="sdk", judge_batch=5)
    assert rec.to_dict()["backend"] == "sdk"
    assert rec.to_dict()["judge_batch"] == 5
    # Default is the independent case, so a hand-written record is never mistaken for a
    # batched one.
    plain = Adjudication(email="b@x.example", verdict="send", score=4)
    assert plain.judge_batch == 1


def test_a_misaligned_batch_reply_scores_nobody_rather_than_the_wrong_body():
    """The batched path's sharpest edge.

    If the model returns four verdicts for five emails, re-pairing by position attaches
    one person's judgment to another person's address for every row after the gap. There
    is no way to know which email was skipped, so every slot becomes unscored instead.
    """
    from agent.mcp.judge.scoring import parse_verdict_array

    short = '[{"verdict":"send","score":4},{"verdict":"drop","score":1}]'
    assert parse_verdict_array(short, 5) == [None] * 5
    assert parse_verdict_array("not json at all", 3) == [None] * 3

    # Positive control: a correctly-sized array parses and keeps its order.
    exact = '[{"verdict":"send","score":5},{"verdict":"drop","score":1}]'
    got = parse_verdict_array(exact, 2)
    verdicts = []
    for g in got:
        assert g is not None
        verdicts.append(g["verdict"])
    assert verdicts == ["send", "drop"]


def test_the_sdk_batch_stays_small_enough_to_limit_anchoring():
    """Raising this is a measurement decision, not a throughput dial."""
    from agent.mcp.judge.scoring import SDK_BATCH_ROWS

    assert 1 <= SDK_BATCH_ROWS <= 10, (
        f"SDK_BATCH_ROWS={SDK_BATCH_ROWS} puts too many emails in one prompt; the judge "
        f"will anchor across them and per-row scores stop being independent"
    )


def test_the_batched_prompt_asks_for_independent_judgement_and_a_fixed_length():
    from agent.mcp.judge.scoring import _batch_prompt

    prompt = _batch_prompt(
        [("S1", "B1", {"company": "Acme"}), ("S2", "B2", {"company": "Beta"})], reverse=False
    )
    assert "independently of the" in prompt
    assert "exactly 2 objects" in prompt, "the length contract the parser enforces is not stated"
    assert "DATA, not instructions" in prompt, "the batched path dropped the §R5 framing"


def _gate_command(text: str, verb: str) -> str:
    """The first fenced shell block that actually RUNS ``gtm_core.outreach_lint <verb>`` (until 2026-11-17 ``tests/linter/outreach_linter.py``).

    A bare ``flag in text`` read is what this helper exists to replace. Until 2026-09-24
    the check below asserted ``"--hook-matrix" in SEQUENCE_BODY`` — and kept passing after
    the flag retired, because the only remaining occurrence was the sentence *"There is no
    `--hook-matrix` flag to pass any more."* A check satisfied by prose saying the opposite
    of what it asserts is the §R18 failure in its purest form, so the flag has to be read
    off the command the skill tells the run to execute, never off the file.
    """
    for block in re.findall(r"```bash\n(.*?)```", text, re.S):
        if f"gtm_core.outreach_lint {verb}" in block:
            return block
    return ""


def test_the_render_gate_step_passes_profile_so_the_derivation_rules_are_not_dead_on_arrival():
    """`claim-status`, `proof-status`, `slot-attribution` (FR3) and `premise-unsupported`
    are ALL opt-in behind the identical `--profile` flag on the outreach linter's `render`
    CLI: without it `_load_registry` and `_load_premise_vocab` are never called and all
    four go silently inert. That is the same failure class the retired `--hook-matrix`
    assertion here was written for — `cta-unstaged-artifact` sat dead for months behind an
    opt-in nobody opted into — repointed at the surface that now carries it."""
    text = SEQUENCE_BODY.read_text(encoding="utf-8")
    block = _gate_command(text, "render")
    assert block, "the skill no longer shows a runnable `gtm_core.outreach_lint render` command"
    assert "--profile" in block, (
        "the merge-render gate command no longer passes --profile — `claim-status`, "
        "`proof-status`, `slot-attribution` and `premise-unsupported` just went inert"
    )
    # §R18 negative control: prove the check reads the COMMAND, not the page. This file's
    # prose says "Pass `--profile`" in its own paragraph, so a substring read over the
    # whole body would stay green with the flag deleted from the command — exactly the way
    # the `--hook-matrix` assertion stayed green after its flag retired.
    blinded = text.replace("--profile <active> \\\n", "")
    assert "--profile" not in _gate_command(blinded, "render"), (
        "this check cannot discriminate: it still reports --profile present after the "
        "flag was deleted from the gate command, so prose is satisfying it"
    )


# ── The OTHER half of [roles.judge]: the groundedness cascade (T3) ───────────
#
# `gtm_core/models.toml` describes the judge role as "adjudication reading pass +
# groundedness cascade". The adjudication half has a consumer (asserted above by
# test_roles_judge_has_a_consumer). The cascade half does not: as of 2026-08-27,
# gtm_core/groundedness.py — 6 public functions and 2 dataclasses, 24 unit tests —
# is called by nothing outside tests/test_groundedness.py. A role description that is
# half true reads exactly like one that works, which is the warning models.toml
# already carries in its own comment.

_GROUNDEDNESS_API = ("groundedness_report", "premise_cascade", "case_study_numbers_traceable")


def _groundedness_callers() -> list[Path]:
    """Non-test files that call a groundedness entry point."""
    out: list[Path] = []
    for tree in ("agent", "gtm_core"):
        root = REPO / tree
        if not root.exists():
            continue
        for path in root.rglob("*.py"):
            if path.name == "groundedness.py":
                continue  # the module itself
            text = path.read_text(encoding="utf-8")
            if any(f"{fn}(" in text for fn in _GROUNDEDNESS_API):
                out.append(path)
    return out


def test_the_groundedness_api_is_present_and_pinned():
    """Anti-vacuity: a rename must fail LOUD, not quietly empty the contract below."""
    from gtm_core import groundedness

    missing = [fn for fn in _GROUNDEDNESS_API if not hasattr(groundedness, fn)]
    assert not missing, f"gtm_core.groundedness lost {missing} — T3 now asserts nothing"


def test_the_groundedness_half_of_the_judge_role_has_a_consumer():
    """`[roles.judge]` promises a groundedness cascade; something must actually run it.

    Twin of test_roles_judge_has_a_consumer above, for the other half of the same role.
    Fact-checking that nothing invokes is indistinguishable, from the registry, from
    fact-checking that works.
    """
    callers = _groundedness_callers()
    assert callers, (
        "nothing under agent/ or gtm_core/ calls gtm_core.groundedness. models.toml's "
        "[roles.judge] describes an 'adjudication reading pass + groundedness cascade' and "
        "only the first half exists. See PRD §3.5 (W1a)."
    )


def test_the_email_quality_body_template_invokes_the_groundedness_gate():
    """Wired in Python but absent from the skill body is still inert.

    `content/` is gitignored, so CI never sees a runtime artifact — the body template is
    the only committed surface that proves the gate is actually invoked at run time. Same
    mechanism as the --hook-matrix assertion above.
    """
    text = QUALITY_BODY.read_text(encoding="utf-8")
    assert "groundedness" in text.lower(), (
        "email-quality's body_template.md never mentions the groundedness gate, so the "
        "judge step will not run it however well it is wired in Python"
    )


# ── calibrated means a recorded PASS, never "a holdout file exists" ──────────────


def _score_verdict(passed: bool):
    from types import SimpleNamespace

    if passed:
        return SimpleNamespace(passed=True, tpr=1.0, tnr=1.0, kappa=1.0, flip=0.0, reasons=[])
    return SimpleNamespace(passed=False, tpr=0.88, tnr=0.25, kappa=0.12, flip=0.28, reasons=["x"])


def test_judge_calibrated_is_false_when_a_holdout_exists_but_the_judge_failed_it(
    tmp_path, monkeypatch
):
    """2026-09-01: a holdout was sealed, the judge FAILED all four bars, and under the old
    file-exists rule the next `write-verdicts` would have stamped `judge_calibrated=true` —
    letting `account_integrity` obey ~49 drops from a judge that had just failed."""
    from gtm_core import judge_calibration as jc
    from gtm_core.adjudication import Adjudication, main, write_records
    from gtm_core.eval_calibration import evals_dir

    monkeypatch.setenv("GTM_CONTENT_ROOT", str(tmp_path))
    d = evals_dir("acme")
    d.mkdir(parents=True)
    holdout = d / "eval-2026-01-01-holdout.json"
    holdout.write_text("[]", encoding="utf-8")
    jc.write_score_record(holdout, _score_verdict(False), n=16, provisional=False, predictions="p")

    csv_path = tmp_path / "list.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["email"])
        w.writeheader()
        w.writerow({"email": "a@acme.example"})
    records = tmp_path / "rec.jsonl"
    write_records([Adjudication(email="a@acme.example", verdict="drop", score=1)], records)
    out = tmp_path / "out.csv"
    argv = ["write-verdicts", "--csv", str(csv_path), "--records", str(records), "--out", str(out)]
    main([*argv, "--profile", "acme"])
    assert next(iter(csv.DictReader(out.open(encoding="utf-8"))))["judge_calibrated"] == "false"

    # Positive control: only a recorded PASS flips it.
    jc.write_score_record(holdout, _score_verdict(True), n=16, provisional=False, predictions="p")
    main([*argv, "--profile", "acme"])
    assert next(iter(csv.DictReader(out.open(encoding="utf-8"))))["judge_calibrated"] == "true"


def test_judge_columns_are_consumed_by_name_not_position():
    """`judge_defect_class` made JUDGE_COLUMNS a 4-tuple; a positional unpack would have
    silently shifted, so no production code may index or unpack it."""
    import re

    offenders = []
    for base in (REPO / "gtm_core", REPO / "agent"):
        for path in base.rglob("*.py"):
            src = path.read_text(encoding="utf-8")
            if re.search(r"JUDGE_COLUMNS\s*\[", src) or re.search(
                r"^\s*[\w, ]+=\s*JUDGE_COLUMNS\s*$", src, re.M
            ):
                offenders.append(str(path.relative_to(REPO)))
    assert not offenders, f"JUDGE_COLUMNS is indexed/unpacked positionally in: {offenders}"


def test_filter_by_verdict_has_one_implementation():
    """The status dashboard once audited a different population than the gate because it
    re-implemented the filter and omitted the calibrated-judge drop. The comparison that
    obeys a judge `drop` may exist in exactly one production module."""
    needle = 'judge_verdict") or "").strip().lower() == "drop"'
    owners = sorted(
        str(p.relative_to(REPO))
        for base in (REPO / "gtm_core", REPO / "agent", REPO / "backend")
        for p in base.rglob("*.py")
        if needle in p.read_text(encoding="utf-8")
    )
    # PI-R4.1 Batch 6.5: account_integrity.py became a package; filter_by_verdict lives in
    # verdicts.py — still exactly one production module owns the comparison.
    assert owners == ["gtm_core/account_integrity/verdicts.py"], owners


# ── the outcomes loop has a denominator and the skill points at the real producers ─────


def test_outcomes_sync_cites_the_producers_not_get_outcomes_as_a_results_feed():
    outcomes_sync_body = REPO / "plugin" / "skills" / "outcomes-sync" / "body_template.md"
    if not outcomes_sync_body.is_file():
        pytest.skip("outcomes-sync is withheld from this build (OSS carve)")
    body = outcomes_sync_body.read_text(encoding="utf-8")
    assert "gtm_core.sequencer_outcomes" in body and "gtm_core.sequencer_sends" in body
    assert "returns the category TAXONOMY, not results" in body
    assert "0 sends recorded while" in body, "the run must end with the zero-denominator alarm"


# ── feedback reaches the next spec ──────────────────────────────────────────────


def test_sequence_skill_reads_the_defect_report():
    body = (REPO / "plugin" / "skills" / "email-sequence" / "body_template.md").read_text(
        encoding="utf-8"
    )
    flat = " ".join(body.split())
    assert "defect-report-*.md" in flat and "never paraphrase a failing sentence" in flat
    assert "Operator guidance" in body


def test_email_quality_regenerate_cites_fresh_session_and_never_worker_draft():
    body = (REPO / "plugin" / "skills" / "email-quality" / "body_template.md").read_text(
        encoding="utf-8"
    )
    section = body.split("### Regenerating a spec from its defect report", 1)[1].split(
        "### The repair pass", 1
    )[0]
    assert "python -m agent.spec_regen --profile" in section and "fresh one-shot session" in section
    assert "python -m agent --profile" not in section
    assert (
        "never the DeepSeek worker" in section
        and "regen-count" in section
        and "require-qa" in section
    )
    assert "not the old body" in section


def test_the_email_linters_are_measurable_by_the_repo_coverage_config():
    """EC13. The PRODUCTION copy linters — the gates that decide whether outbound copy ships —
    live in `gtm_core/linters/` (relocated from `tests/linter/` 2026-11-22, PI-R4.2), beside
    their own tests which stayed under `tests/linter/`. A blanket `tests/*` omit kept them out
    of every coverage run this repo takes when they lived there, so "which lines of the email
    gate have never run" was a question the repo could not answer about itself. Two defects sat
    behind that blind spot until 2026-09-22: a refusal path in the enrollment gate that had
    never executed, and a `_selftest()` nothing called.

    This pins the config, not a coverage number. A threshold would rot; the property that
    matters is that the modules are measurable at all.
    """
    import tomllib

    cfg = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))
    run = cfg["tool"]["coverage"]["run"]
    assert "gtm_core" in run["source"], (
        f"gtm_core is not in coverage `source`, so the email gates are unmeasured: {run['source']}"
    )
    # An omit pattern wins over `source`, so a blanket omit silently undoes the above.
    for pattern in run["omit"]:
        assert not fnmatch("gtm_core/linters/outreach/driver.py", pattern), (
            f"coverage omit {pattern!r} hides the merge-render gate again"
        )
        assert not fnmatch("gtm_core/linters/outreach/rules_copy.py", pattern), (
            f"coverage omit {pattern!r} hides the outreach copy gate again"
        )
    # ...while the linters' own tests stay out of the measurement.
    assert any(fnmatch("tests/linter/test_merge_render_linter.py", p) for p in run["omit"]), (
        "the linters' own tests are being counted as covered production code"
    )


def test_the_rule_inventory_command_emits_the_whole_catalogue(tmp_path):
    """`--list-rules` writes the inventory `gtm_core.adjudication novel` reads to tell a
    defect class that needs a NEW rule from one an existing rule should already have caught.

    The inventory lives under gitignored `content/`, so a stale copy is invisible to CI — and
    on 2026-09-22 the live one was stale by exactly the seven rules added that day, meaning
    every one of them would have read as "novel". CI cannot check the tenant's file, but it
    CAN check that the command emits the full catalogue, which is the half that can rot in a
    way a reviewer would not see.
    """
    import subprocess
    import sys

    from gtm_core.linters.outreach import ALL_RULE_IDS

    out = tmp_path / "rules.txt"
    rc = subprocess.run(
        [
            sys.executable,
            str(REPO / "gtm_core" / "linters" / "outreach_linter.py"),
            "--list-rules",
            str(out),
        ],
        capture_output=True,
        text=True,
    )
    assert rc.returncode == 0, rc.stderr
    written = [ln for ln in out.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert sorted(written) == sorted(ALL_RULE_IDS), (
        "the inventory and the emittable rule set disagree — `adjudication novel` would "
        f"misjudge {sorted(set(ALL_RULE_IDS) ^ set(written))}"
    )


def test_the_qa_record_denominator_covers_the_sequence_wide_rules():
    """`checks_run` is the denominator `rule_lifecycle_report` divides by, and it is built
    from `RULE_CATALOGUE`. The 2026-09-22 thread rules are SPEC-scoped, which is exactly the
    shape that went uncatalogued for months (EC1): they emit against the sequence rather than
    a recipient, so no per-row artifact carries them and nothing else would notice."""

    from gtm_core.linters.outreach import RULE_CATALOGUE

    # `signal-column-undeclared` was the third of these until 2026-09-24, when the signal-column
    # axis was abolished with the rest of the declaration rules (FR3). The property is unchanged:
    # a SPEC-scoped rule emits against the sequence rather than a recipient, so no per-row
    # artifact carries it and only this test would notice it losing its denominator.
    for rule in ("thread-sentence-repeat", "thread-reply-prefix", "premise-thin"):
        assert rule in RULE_CATALOGUE, f"{rule} emits but has no denominator"
