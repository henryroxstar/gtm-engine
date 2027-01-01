"""Print a DRAFT ``knowledge/icp-scoring.toml`` for a profile that was promoted before onboarding wrote one.

    uv run python -m agent.onboard.icp_scoring --vertical "Regional banks" --vertical "Insurers" \\
        --market SG --market AU --size "50-500" > icp-scoring.toml

It uses the same renderer onboarding uses (``_render_icp_scoring_toml``), so the file is derived from the
verticals, markets and company size you give it, never a generic default, and its first line says it is a
draft to review. ``--as-stage-body`` prints the JSON body for the knowledge stage route instead, so it can
be sent as-is; ``profiles/`` is read-only at runtime, which is why the file goes in through stage and promote
and not by editing the profile:

    POST /v1/profiles/<profile>/knowledge/icp-scoring.toml/stage      {"content": "<the file>"}
    POST /v1/profiles/<profile>/knowledge/icp-scoring.toml/promote

Nothing here reads or writes a profile; it prints text.
"""

from __future__ import annotations

import argparse
import json
import sys
import tomllib
from datetime import UTC, datetime

from gtm_core.icp_gates import normalise_rubric

from .render import _render_icp_scoring_toml


def _render_gates_snippet(
    *,
    exclude_industries: list[str] | None = None,
    exclude_phrases: list[str] | None = None,
    exclude_domains: list[str] | None = None,
    academic_tlds: list[str] | None = None,
    use_account_relations: bool = False,
    intent_topics: list[str] | None = None,
) -> tuple[str, str]:
    cleaned_topics = [t.strip() for t in (intent_topics or ()) if t.strip()]
    intent_line = f"topics = {json.dumps(cleaned_topics)}\n" if cleaned_topics else ""
    exclude_lines: list[str] = []
    for key, vals in (
        ("industry_keywords", exclude_industries),
        ("description_phrases", exclude_phrases),
        ("domains", exclude_domains),
        ("academic_tlds", academic_tlds),
    ):
        cleaned = [x.strip() for x in (vals or ()) if x.strip()]
        if cleaned:
            exclude_lines.append(f"{key} = {json.dumps(cleaned)}")
    if use_account_relations:
        exclude_lines.append("use_account_relations = true")
    exclude_block = ("[exclude]\n" + "\n".join(exclude_lines) + "\n") if exclude_lines else ""
    return intent_line, exclude_block


def render_draft(
    verticals: list[str],
    markets: list[str],
    company_size: str = "",
    today: str | None = None,
    *,
    exclude_industries: list[str] | None = None,
    exclude_phrases: list[str] | None = None,
    exclude_domains: list[str] | None = None,
    academic_tlds: list[str] | None = None,
    use_account_relations: bool = False,
    intent_topics: list[str] | None = None,
) -> str:
    """The draft rubric text for these verticals, markets, size, exclusions, and intent topics."""
    text = _render_icp_scoring_toml(
        {"verticals": verticals, "company_size": company_size},
        {"markets": markets},
        None,
        today or datetime.now(UTC).date().isoformat(),
    )
    intent_line, exclude_block = _render_gates_snippet(
        exclude_industries=exclude_industries,
        exclude_phrases=exclude_phrases,
        exclude_domains=exclude_domains,
        academic_tlds=academic_tlds,
        use_account_relations=use_account_relations,
        intent_topics=intent_topics,
    )
    if intent_line:
        if "[intent]\n" in text:
            text = text.replace("[intent]\n", f"[intent]\n{intent_line}", 1)
        else:
            text = text.rstrip("\n") + f"\n\n[intent]\n{intent_line}"
    if exclude_block:
        text = text.rstrip("\n") + f"\n\n{exclude_block}"
    normalise_rubric(tomllib.loads(text))
    return text


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="agent.onboard.icp_scoring", description=__doc__, allow_abbrev=False
    )
    parser.add_argument(
        "--vertical", action="append", default=[], help="a target vertical; repeat for several"
    )
    parser.add_argument(
        "--market", action="append", default=[], help="a target market; repeat for several"
    )
    parser.add_argument(
        "--size", default="", help='target company size in employees, e.g. "50-500"'
    )
    parser.add_argument("--exclude-industry", action="append", default=[])
    parser.add_argument("--exclude-phrase", action="append", default=[])
    parser.add_argument("--exclude-domain", action="append", default=[])
    parser.add_argument("--academic-tld", action="append", default=[])
    parser.add_argument("--use-account-relations", action="store_true")
    parser.add_argument("--intent-topic", action="append", default=[])
    parser.add_argument(
        "--as-stage-body",
        action="store_true",
        help="print the JSON body for POST .../knowledge/icp-scoring.toml/stage instead of the file",
    )
    args = parser.parse_args(argv)
    if not args.vertical:
        parser.error("give at least one --vertical: the rubric is derived from them")
    try:
        text = render_draft(
            args.vertical,
            args.market,
            args.size,
            exclude_industries=args.exclude_industry,
            exclude_phrases=args.exclude_phrase,
            exclude_domains=args.exclude_domain,
            academic_tlds=args.academic_tld,
            use_account_relations=args.use_account_relations,
            intent_topics=args.intent_topic,
        )
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    sys.stdout.write(json.dumps({"content": text}) + "\n" if args.as_stage_body else text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
