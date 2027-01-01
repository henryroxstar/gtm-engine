"""Confined script execution and interpreter evaluation checks (PRD-048 R2).

Blocks scripts executing or sourcing from a tenant's writable content or profile trees,
inline interpreter evaluation, and dangerous loader/interpreter environment variable injections.
"""

from __future__ import annotations

import re
from pathlib import Path

from gtm_core.confine import within_any_root

from .path_confinement import (
    RESOURCE_EXHAUSTION,
    UNRESOLVABLE,
    WRITABLE_SCRIPT_EXEC,
    Confinement,
    check_read,
    check_write,
    resolve,
)
from .shell_awk import awk_redirect_targets, awk_runs_exec
from .shell_env_reads import DANGEROUS_EXEC_ENV as _DANGEROUS_EXEC_ENV
from .shell_indirection import PY_M_CLUSTER_RE
from .shell_sed import iter_sed_cmds, sed_scripts
from .shell_split import fork_bomb_match

#: Backwards-compatible re-export; the canonical set lives in ``agent/shell_env_reads.py`` (PRD-112 R4d).
__all_exec_env = _DANGEROUS_EXEC_ENV
_SCRIPT_INTERPRETER_RE = re.compile(
    r"^(?:python(?:\d+(?:\.\d+)*[a-z]?)?|perl|ruby|node|nodejs|php|lua|luajit|tclsh|wish|Rscript|julia"
    r"|pytest|py\.test|make|gmake)$"
)
#: ``python -m <these> path`` imports and runs the file at ``path`` (a test file, a doctest, a script).
_FILE_RUNNING_MODULES = frozenset(
    "pytest unittest doctest runpy trace cProfile profile compileall py_compile".split()
)
_INLINE_EVAL_INTERPRETERS = frozenset({"perl", "ruby", "node", "nodejs"})
_PYTHON_VALUE_FLAGS = frozenset({"-W", "-X", "--check-hash-based-pycs"})
#: Test runners collect recursively from the cwd and import every ``conftest.py`` they meet, so from
#: the workspace root they run code the tenant wrote under ``content/``. No skill or pack calls one.
_TEST_RUNNERS = frozenset({"pytest", "py.test"})
_HOSTED_REFUSED_PY_MODULES = frozenset({"pytest", "_pytest", "unittest", "runpy", "doctest"})
#: What ``python -m MODULE`` may name in a hosted run (TI-R12 A13): a reviewed allowlist of exact
#: names. Anything not on :data:`HOSTED_PY_MODULES` (including ``agent``, ``agent.__main__``,
#: ``agent.tenant_identity``, ``agent.sequencer_settings_cli``, ``agent.dnc_sync``, ``agent.optout_sweep``,
#: ``gtm_core.knowledge_meta``, ``gtm_core.skills.codegen``, and installed third-party CLI packages) is
#: refused. The allowlist is exact names rather than the earlier ``gtm_core.``/``agent.`` prefixes because
#: a prefix admits every module that will ever be added under it, and because an installed package's
#: command line (python-dotenv's ``run -- CMD``, typer, fastapi, pip, http.server...) runs whatever it is
#: handed, and the denials on ``rm``/``tee`` do not see through it. Hand-pinned and held by
#: tests/agent/test_permissions_hosted_script_exec.py; ``confine=None`` (the operator) never reaches it.
#:
#: Membership rule (reviewed 2026-11-14): a module is on the list when a skill under ``plugin/skills/``
#: runs it and a hosted run can reach that skill. Most entries come from the census of skills that pack
#: graphs name; the rest are called by skills in no pack graph, which a hosted PROMPT-mode run still
#: reaches (``gtm_core.gating.entitled_skills`` admits every registered skill the entitlement clears, not
#: the pack union), so they are hosted-reachable too, one line each:
#:   ``agent.onboard_cli`` and ``gtm_core.check_env`` (setup); ``gtm_core.budget_status`` (budget);
#:   ``gtm_core.commercial`` (commercial-proposal); ``gtm_core.connector_categories`` (crm-hygiene-check,
#:   deal-slip-scenario); ``gtm_core.journey.gitscan`` (builder-evidence, builder-radar);
#:   ``gtm_core.prospect_status_cli`` (status); ``gtm_core.slugify`` (battlecard); ``gtm_core.voc.roster``
#:   (market-harvest). ``agent.ledger_cli`` has no skill caller but CLAUDE.md names it as the ledger entry
#:   point; it is a shim over ``gtm_core.ledger_cli``, which is allowed, so refusing one and not the other
#:   would only confuse the brain. ``gtm_core.knowledge_meta`` (``seed --all`` writes frontmatter into every
#:   managed knowledge topic; an operator-invoked writer in docs/RULES.md's writer set) has no caller and is
#:   NOT on the list.
#: ``gtm_core.linters.partnership_brief_linter`` (was ``tests.linter.…``, PI-R4.2): the brief gate the
#: product-partner-brief skill calls. Its ``--check-links`` pass makes an HTTP HEAD request to every URL
#: in the brain-supplied brief with no host allowlist — egress a hosted run does not get (§R6) — so its
#: operands are allowlisted by :func:`_linter_operands_refusal` (a literal path, ``--mode``, ``--strict``,
#: ``--help``) and that flag, every argparse abbreviation of it, and any shell-computed operand are refused.
#: ``gtm_core.outreach_lint`` and ``gtm_core.content_lint`` (2026-11-17): the email-quality, email-sequence
#: and content-studio copy gates, which skills had run as ``tests/linter/*.py`` (a path a hosted run cannot
#: read); each is a fixed entry point that finds its linter from gtm_core's own location, never the cwd.
#: ``json.tool``: stdlib, reads a JSON file and prints (its output-file operand is modelled as a write in
#: shell_ledger). ``site``: stdlib, prints the interpreter's paths.
HOSTED_PY_MODULES = frozenset(
    "agent.ledger_cli agent.onboard_cli agent.source_capture agent.spec_regen "
    "gtm_core.account_folder gtm_core.account_integrity gtm_core.active_profile "
    "gtm_core.adjudication gtm_core.animatic gtm_core.audio_plan gtm_core.brand_intake "
    "gtm_core.brandkit gtm_core.brief_lint gtm_core.budget_status gtm_core.build_eval_sheet "
    "gtm_core.capabilities gtm_core.cells gtm_core.check_env gtm_core.commercial "
    "gtm_core.community_signal.render gtm_core.community_signal.score "
    "gtm_core.connector_categories gtm_core.content_lint gtm_core.content_outcomes gtm_core.content_quality "
    "gtm_core.cover_frame gtm_core.creator_brief gtm_core.credit_rates gtm_core.dataset_fetch "
    "gtm_core.deck_consistency gtm_core.deck_lint gtm_core.demo_scenario gtm_core.design_lint "
    "gtm_core.design_render gtm_core.diagrams gtm_core.elements "
    "gtm_core.email_campaign_dashboard gtm_core.email_compliance gtm_core.eval_calibration "
    "gtm_core.eval_writeback gtm_core.exclude_set gtm_core.experiments gtm_core.film "
    "gtm_core.film.cli gtm_core.firmographics gtm_core.funnel gtm_core.gtm_capacity gtm_core.gtm_distill "
    "gtm_core.hook_coverage gtm_core.hook_score gtm_core.hooks gtm_core.icp_gates gtm_core.journey.gitscan "
    "gtm_core.keyframe_request gtm_core.knowledge_refresh "
    "gtm_core.knowledge_staging gtm_core.lanes gtm_core.ledger_cli gtm_core.list_fit "
    "gtm_core.material_intake gtm_core.media_fetch gtm_core.merge_hygiene gtm_core.messaging "
    "gtm_core.messaging_intake gtm_core.outcomes gtm_core.outreach_lint gtm_core.outreach_log gtm_core.paths "
    "gtm_core.people gtm_core.preflight gtm_core.preflight_report gtm_core.preview_card "
    "gtm_core.profile gtm_core.profile_readiness gtm_core.prospect_guards gtm_core.prospect_status_cli gtm_core.prospects "
    "gtm_core.prospects_consolidate gtm_core.prospects_import gtm_core.prospects_state "
    "gtm_core.prospects_verify gtm_core.radar gtm_core.reap_upload gtm_core.render_engines "
    "gtm_core.render_manifest gtm_core.render_prompt gtm_core.render_state "
    "gtm_core.resolve_knowledge gtm_core.role_vocabulary gtm_core.rule_baseline "
    "gtm_core.run_scope gtm_core.run_state gtm_core.run_summary gtm_core.sampling_curve "
    "gtm_core.score_prospects gtm_core.scorecard gtm_core.screen_ui gtm_core.screen_ui.build "
    "gtm_core.screen_ui.mc_video.render gtm_core.screen_ui.mc_video.validate "
    "gtm_core.send_cards gtm_core.sequence_health gtm_core.sequencer_outcomes "
    "gtm_core.sequencer_reconcile gtm_core.sequencer_sends gtm_core.sequencer_snapshot "
    "gtm_core.sequencer_unsubscribes gtm_core.sequencers gtm_core.shots_coverage "
    "gtm_core.shots_lint gtm_core.signal_backfill gtm_core.signal_events.cli gtm_core.slugify "
    "gtm_core.spoiler_check gtm_core.storyboard gtm_core.style_override gtm_core.suppression "
    "gtm_core.tweet_patterns gtm_core.video_finish gtm_core.video_finish.cli_decompile "
    "gtm_core.video_lint gtm_core.video_lint.decompile gtm_core.video_preflight "
    "gtm_core.video_presets gtm_core.vo_timings gtm_core.voc.capture gtm_core.voc.collect "
    "gtm_core.voc.delta gtm_core.voc.evidence gtm_core.voc.registry gtm_core.voc.roster "
    "gtm_core.voc.signals gtm_core.voc.watermark gtm_core.web_sweep "
    "json.tool site gtm_core.linters.partnership_brief_linter".split()
)
#: Refused by name even though they sit under the repo's own package (TI-R12), so a future allowlist
#: edit cannot admit them by accident: ``agent.__main__`` builds its permission callback with
#: ``confine=None`` (no workspace confinement), and ``agent.tenant_identity`` assigns workspace OS
#: identities and builds launcher plans (MM9). ``email-quality`` uses ``agent.spec_regen``, which stays allowed.
HOSTED_DENIED_PY_MODULES = frozenset({"agent", "agent.__main__", "agent.tenant_identity"})
_BRIEF_LINTER = "gtm_core.linters.partnership_brief_linter"
_UNBOUNDED_WRITE_PROGS = frozenset({"yes", "dd", "fallocate", "mkfile", "shred"})
#: ``truncate`` is a plain write (``-s 0`` empties a file; the ledger/path checks judge the target) unless
#: its size is in the gigabytes or above: the file is sparse until written, but its apparent size is what
#: ``RLIMIT_FSIZE`` and the pre-run tree-size check (``check_workspace_tree_size``) measure.
_TRUNCATE_SIZE_RE = re.compile(r"^[-+<>/%]?(?P<n>\d+)(?P<unit>[KMGTPEZY]?)B?$", re.IGNORECASE)
_TRUNCATE_UNBOUNDED_BYTES = 1 << 30


def _truncate_is_unbounded(args: list[str]) -> bool:
    size = None
    for i, a in enumerate(args):
        if a in ("-s", "--size") and i + 1 < len(args):
            size = args[i + 1]
        elif a.startswith("--size="):
            size = a[len("--size=") :]
        elif a.startswith("-s") and len(a) > 2 and not a.startswith("--"):
            size = a[2:]
    if size is None:
        return False
    m = _TRUNCATE_SIZE_RE.match(size)
    if not m:
        return True  # a size we cannot read is not a size we can bound
    unit = m.group("unit").upper()
    if unit in ("", "K", "M"):
        mult = {"": 1, "K": 1 << 10, "M": 1 << 20}[unit]
        return int(m.group("n")) * mult >= _TRUNCATE_UNBOUNDED_BYTES
    return True


def resource_command_refusal(text: str) -> tuple[str, str] | None:
    """Refuse shell fork bombs before segment splitting (TI-R16): a function whose body names itself
    in a pipeline or background job (``NAME() { ... }``, ``NAME() ( ... )``, or ``function NAME``),
    or a ``while``/``until``/``for`` loop launching background jobs — scanned in linear O(N) time."""
    if hit := fork_bomb_match(text):
        return (RESOURCE_EXHAUSTION, hit)
    return None


def _sed_script_refusal(text: str, c: Confinement, cwd: Path) -> tuple[str, str] | None:
    for op, target in iter_sed_cmds(text):
        if op == "e":
            return (WRITABLE_SCRIPT_EXEC, text[:80])
        if not target:
            return (UNRESOLVABLE, text[:80])
        checker = check_read if op in ("r", "R") else check_write
        if bad := checker(target, c, cwd):
            return bad
    return None


def dangerous_exec_env_refusal(name: str, word: str) -> tuple[str, str] | None:
    """Refuse dangerous environment variables that influence interpreter/loader behavior."""
    if name in _DANGEROUS_EXEC_ENV:
        return (WRITABLE_SCRIPT_EXEC, word[:80])
    return None


def tenant_trees(c: Confinement) -> tuple[Path, ...]:
    """Roots considered tenant-owned/writable where scripts must never execute from."""
    return c.write_roots + tuple(r for r in c.read_roots if r.name == "profiles")


def check_not_tenant_script(tok: str, c: Confinement, cwd: Path) -> tuple[str, str] | None:
    """Refuse execution/sourcing if tok resolves inside a tenant's tree or cannot be verified."""
    if tok in ("-", "{}"):
        return (WRITABLE_SCRIPT_EXEC, tok)
    p = resolve(tok, cwd)
    if p is None or within_any_root(p, tenant_trees(c)):
        return (WRITABLE_SCRIPT_EXEC, tok)
    if "/" in tok or tok.startswith(("~", "./", "../")) or tok in (".", ".."):
        return check_read(tok, c, cwd)
    return None


def _inline_eval_flag(args: list[str]) -> str | None:
    if not args:
        return ""
    for tok in args:
        if (
            tok == "-"
            or tok in ("-e", "-E", "-p", "--eval", "--print")
            or tok.startswith(("--eval=", "--print="))
        ):
            return tok
        if tok.startswith("-") and not tok.startswith("--") and any(ch in tok[1:] for ch in "eEp"):
            return tok
    return None


def _program_refusal(base: str, args: list[str], c: Confinement, cwd: Path) -> str | None:
    """What refuses this interpreter before its operands are read: inline code, a test runner, or
    ``make`` in a tenant folder (the Makefile there is the run's own)."""
    if base in _INLINE_EVAL_INTERPRETERS and (flag := _inline_eval_flag(args)) is not None:
        return f"{base} {flag}".strip()
    if base in _TEST_RUNNERS:
        return f"{base}: a test runner in a hosted run"
    if base in ("make", "gmake") and within_any_root(cwd, tenant_trees(c)):
        return f"{base} in {cwd.name}"
    return None


_MODULE_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*")


def hosted_module_allowed(mod: str) -> bool:
    """Whether ``python -m MOD`` may run in a hosted run: a plain dotted name on the reviewed
    :data:`HOSTED_PY_MODULES` allowlist (and never in :data:`HOSTED_DENIED_PY_MODULES`)."""
    return (
        bool(_MODULE_NAME.fullmatch(mod))
        and mod not in HOSTED_DENIED_PY_MODULES
        and mod in HOSTED_PY_MODULES
    )


def _spec_regen_operand_refusal(
    rest: list[str], c: Confinement, cwd: Path
) -> tuple[str, str] | None:
    """Check path operands passed to ``agent.spec_regen`` or ``gtm_core.gtm_capacity`` against confinement."""
    it = iter(rest)
    for tok in it:
        name, eq, val = tok.partition("=")
        if len(name) >= 4 and ("--spec".startswith(name) or "--defect-report".startswith(name)):
            if bad := check_read(val if eq else next(it, ""), c, cwd):
                return bad
        elif len(name) >= 4 and "--out".startswith(name):
            if bad := check_write(val if eq else next(it, ""), c, cwd):
                return bad
    return None


_LINTER_FLAGS = frozenset({"--strict", "--help", "-h"})
_LINTER_MODES = frozenset({"md", "html", "auto"})
_LITERAL_WORD_RE = re.compile(r"^[A-Za-z0-9_./-]+$")


def _linter_operands_refusal(mod: str, rest: list[str]) -> tuple[str, str] | None:
    """Allowlist the brief linter's command line: one literal path, ``--mode md|html|auto``, ``--strict``,
    ``--help``. Anything else is refused, which covers ``--check-links``, every argparse abbreviation of
    it (``--check``, ``--c``; the linter also sets ``allow_abbrev=False`` so the two layers agree) and an
    operand the shell computes (``"$F"``, ``$(...)``, a backtick), because a flag this code cannot read
    is not one it can allow."""
    toks = list(rest)
    while toks:
        tok = toks.pop(0)
        if tok in _LINTER_FLAGS:
            continue
        name, eq, inline = tok.partition("=")
        if name == "--mode":
            value = inline if eq else (toks.pop(0) if toks else "")
            if value in _LINTER_MODES:
                continue
        elif not tok.startswith("-") and _LITERAL_WORD_RE.match(tok):
            continue
        return (
            WRITABLE_SCRIPT_EXEC,
            f"-m {mod} {tok}: not a literal lint operand; egress refused in a hosted run",
        )
    return None


def _module_operand_refusal(
    mod: str, rest: list[str], c: Confinement, cwd: Path
) -> tuple[str, str] | None:
    if mod in _FILE_RUNNING_MODULES:
        return _file_operand_refusal(rest, c, cwd)
    if mod in ("agent.spec_regen", "gtm_core.gtm_capacity"):
        return _spec_regen_operand_refusal(rest, c, cwd)
    if mod == _BRIEF_LINTER:
        # the one allowed module with a network pass: a HEAD to every URL in the brief, no host allowlist
        return _linter_operands_refusal(mod, rest)
    return None


def _interpreter_script_refusal(
    base: str, args: list[str], c: Confinement, cwd: Path
) -> tuple[str, str] | None:
    if why := _program_refusal(base, args, c, cwd):
        return (WRITABLE_SCRIPT_EXEC, why)
    it = iter(args)
    python = base.startswith("python")
    for tok in it:
        # `-m`, `-mMOD`, or a flag cluster that ends in it: `-Im`, `-BmMOD`
        cluster = PY_M_CLUSTER_RE.fullmatch(tok) if python else None
        if cluster or (not python and tok.startswith("-m")):
            mod = (cluster.group(1) if cluster else tok[2:]) or next(it, "")
            if mod.split(".")[0].casefold() in _HOSTED_REFUSED_PY_MODULES:
                return (WRITABLE_SCRIPT_EXEC, f"{base} -m {mod}: a test runner in a hosted run")
            mod_p = resolve(mod.replace(".", "/"), cwd) if mod else None
            if within_any_root(cwd, tenant_trees(c)) or (
                mod_p and within_any_root(mod_p, tenant_trees(c))
            ):
                return (WRITABLE_SCRIPT_EXEC, f"{base} -m {mod}".strip())
            if python and not hosted_module_allowed(mod):
                return (WRITABLE_SCRIPT_EXEC, f"{base} -m {mod}: not a module a hosted run may run")
            return _module_operand_refusal(mod, list(it), c, cwd)
        if tok in _PYTHON_VALUE_FLAGS:
            next(it, None)
        elif not tok.startswith("-") or tok == "-":
            return check_not_tenant_script(tok, c, cwd)
    return None


def _file_operand_refusal(rest: list[str], c: Confinement, cwd: Path) -> tuple[str, str] | None:
    """A module that runs the FILES it is given (``-m pytest``, ``-m doctest``): none may be one the run
    wrote, so every operand that names a path is checked like a script."""
    for tok in rest:
        if tok.startswith("-"):
            continue
        if bad := check_not_tenant_script(tok, c, cwd):
            return bad
    return None


def sqlite_refusal(
    args: list[str], reads: list[str], c: Confinement, cwd: Path
) -> tuple[str, str] | None:
    """``sqlite3`` runs a script file with ``.read`` or a redirect, and a script can use ``.shell``."""
    if any(a.lstrip().startswith((".read", ".import")) for a in args):
        return (WRITABLE_SCRIPT_EXEC, "sqlite3 .read")
    for tok in reads:
        if bad := check_not_tenant_script(tok, c, cwd):
            return bad
    return None


def _awk_script_refusal(text: str, c: Confinement, cwd: Path) -> tuple[str, str] | None:
    """An awk program that runs a command (including ``print | cmd`` pipes), accesses ``ARGV`` or
    ``SYMTAB``/``FUNCTAB``, or prints into a file: the redirect target must be a literal path the
    confined run is allowed to write, scanned in linear O(N) time without regex backtracking."""
    if awk_runs_exec(text):
        return (WRITABLE_SCRIPT_EXEC, text[:80])
    for target in awk_redirect_targets(text):
        if not target.startswith('"'):
            return (UNRESOLVABLE, target)
        if bad := check_write(target.strip('"'), c, cwd):
            return bad
    return None


def _inline_texts(
    args: list[str], operands: list[str], pattern_given: bool, long_flag: str
) -> list[str]:
    texts = [operands[0]] if not pattern_given and operands else []
    it = iter(args)
    for tok in it:
        if tok in ("-e", long_flag):
            texts.append(next(it, ""))
        elif tok.startswith(f"{long_flag}="):
            texts.append(tok.split("=", 1)[1])
        elif tok.startswith("-") and not tok.startswith("--") and len(tok) > 1:
            for idx, ch in enumerate(tok[1:]):
                if not ch.isalpha() or ch in ("f", "i", "F", "v", "l"):
                    break
                if ch == "e":
                    tail = tok[idx + 2 :]
                    texts.append(tail if tail else next(it, ""))
                    break
    return texts


def awk_sed_refusal(
    base: str,
    args: list[str],
    extra_reads: list[str],
    operands: list[str],
    pattern_given: bool,
    c: Confinement,
    cwd: Path,
) -> tuple[str, str] | None:
    """Refuse awk/sed/rg scripts pointing to tenant trees or inline execution/file redirects."""
    if base == "rg":
        if any(
            a in ("--pre", "--pre-glob") or a.startswith(("--pre=", "--pre-glob=")) for a in args
        ):
            return (WRITABLE_SCRIPT_EXEC, "rg --pre")
        return None
    for r_file in extra_reads:
        if bad := check_not_tenant_script(r_file, c, cwd):
            return bad
    if base in ("awk", "gawk", "mawk", "nawk"):
        if any(
            a in ("-l", "--load")
            or (a.startswith("-l") and not a.startswith("--"))
            or a.startswith("--load=")
            for a in args
        ):
            return (WRITABLE_SCRIPT_EXEC, f"{base} -l")
        for text in _inline_texts(args, operands, pattern_given, "--source"):
            if bad := _awk_script_refusal(text, c, cwd):
                return bad
    if base in ("sed", "gsed"):
        seen_scripts = list(
            dict.fromkeys(
                [*_inline_texts(args, operands, pattern_given, "--expression"), *sed_scripts(args)]
            )
        )
        for text in seen_scripts:
            if bad := _sed_script_refusal(text, c, cwd):
                return bad
    return None


def find_exec_refusal(args: list[str], c: Confinement, cwd: Path) -> tuple[str, str] | None:
    """Scan and refuse executable subcommands passed to find -exec/-execdir/-ok/-okdir."""
    i = 0
    while i < len(args):
        if args[i] in ("-exec", "-execdir", "-ok", "-okdir"):
            j = i + 1
            while j < len(args) and args[j] not in (";", "+"):
                j += 1
            if j > i + 1 and args[i + 1] == "{}":
                return (WRITABLE_SCRIPT_EXEC, "find -exec {}")  # the found file IS the command
            if j > i + 1 and (bad := script_exec_refusal(args[i + 1 : j], c, cwd)):
                return bad
            i = j + 1
        else:
            i += 1
    return None


def script_exec_refusal(words: list[str], c: Confinement, cwd: Path) -> tuple[str, str] | None:
    """Refuse commands attempting to execute tenant scripts or inline interpreter code."""
    if not words:
        return None
    head, args = words[0], words[1:]
    base = head.rsplit("/", 1)[-1]
    if base in _UNBOUNDED_WRITE_PROGS or (base == "truncate" and _truncate_is_unbounded(args)):
        return (RESOURCE_EXHAUSTION, f"{base}: unbounded write/allocation in a hosted run")
    if base == "uv":
        from .shell_uv import (
            uv_unwrap,
        )  # imported here: shell_uv reads tenant_trees from this module

        bad, inner, inner_cwd = uv_unwrap(args, c, cwd)
        return bad or (script_exec_refusal(inner, c, inner_cwd) if inner else None)
    if base == "find":
        return find_exec_refusal(args, c, cwd)
    if (
        "/" in head or head.startswith(("~", "./", "../")) or head in (".", "..")
    ) and not _SCRIPT_INTERPRETER_RE.match(base):
        return check_not_tenant_script(head, c, cwd)
    if base in ("source", "."):
        return check_not_tenant_script(args[0], c, cwd) if args else (UNRESOLVABLE, base)
    return (
        _interpreter_script_refusal(base, args, c, cwd)
        if _SCRIPT_INTERPRETER_RE.match(base)
        else None
    )
