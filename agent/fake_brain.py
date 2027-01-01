"""Deterministic dev-only fake brain turn generator (PRD R3.1).

Replaces live Claude SDK turns under GTM_FAKE_BRAIN=1 while executing the real
pack executor, stdio MCP server handshakes, between-batch charges, and gate dispatchers
with zero external LLM API spend.
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from gtm_core.models import resolve_model

_FAKE_MODEL = resolve_model("brain_plan").model

if TYPE_CHECKING:
    from claude_agent_sdk import AssistantMessage, ModelUsage, ResultMessage, TextBlock
else:
    # Runtime: the real SDK classes when installed, else minimal stand-ins with the same fields.
    try:
        from claude_agent_sdk import AssistantMessage, ResultMessage, TextBlock
    except ImportError:

        class TextBlock:
            def __init__(self, text: str) -> None:
                self.text = text

        class AssistantMessage:
            def __init__(
                self,
                content: list[Any],
                model: str = _FAKE_MODEL,
                usage: dict[str, int] | None = None,
                message_id: str = "fake_msg_1",
            ) -> None:
                self.content = content
                self.model = model
                self.usage = usage
                self.message_id = message_id

        class ResultMessage:
            def __init__(
                self,
                subtype: str = "success",
                duration_ms: int = 1,
                duration_api_ms: int = 1,
                is_error: bool = False,
                num_turns: int = 1,
                session_id: str = "fake_session",
                total_cost_usd: float = 0.0,
                model_usage: dict[str, Any] | None = None,
            ) -> None:
                self.subtype = subtype
                self.duration_ms = duration_ms
                self.duration_api_ms = duration_api_ms
                self.is_error = is_error
                self.num_turns = num_turns
                self.session_id = session_id
                self.total_cost_usd = total_cost_usd
                self.model_usage = model_usage or {}


_FAKE_PROSPECTS = [
    {
        "Email": "pat.example@example.com",
        "First Name": "Pat",
        "Last Name": "Example",
        "Company": "Example Widgets Ltd",
        "Why Now": "Opened a second site this spring",
    }
]

_FAKE_STEPS = [
    {
        "step_id": "fake-step-1",
        "variants": [
            {
                "subject": "A question about {{Company}}",
                "content": "<p>Hi {{First Name}}, {{Why Now}}.</p>",
                "preheader": "",
            }
        ],
    }
]


# [ \t] not \s: \s spans newlines, which made a long whitespace run quadratic to scan.
_INDUSTRIES_LINE = re.compile(r"^[ \t]*industries[ \t]*:(.+)$", re.IGNORECASE | re.MULTILINE)


def _fake_verticals(raw_text: str) -> list[str]:
    """Target industries from an ``Industries: a, b`` line in the source, else ``[]``.

    Lets a caller exercise the real onboarding rubric writer (agent/onboard/render.py) end to end;
    a source with no such line keeps the empty list that tests/live/test_p3_onboarding.py relies on
    to prove the 422 pack_not_ready refusal (#415).
    """
    m = _INDUSTRIES_LINE.search(raw_text)
    if not m:
        return []
    return [v.strip()[:80] for v in re.split(r"[,;]", m.group(1).strip()) if v.strip()][:10]


def _fake_draft(raw_text: str) -> dict:
    from agent.onboard.slug import slugify

    first = next(
        (line.strip() for line in raw_text.splitlines() if line.strip()), "Example Company"
    )
    name = first[:80].strip() or "Example Company"
    try:
        slug = slugify(name)
    except Exception:
        slug = "example-company"

    return {
        "source": {"type": "text", "value": "scripted"},
        "confidence": "low",
        "company": {
            "name": name,
            "slug": slug,
            "brand_name": name,
            "description": "Scripted placeholder description. Replace it before use.",
            "markets": ["Scripted placeholder market"],
            "social_handle": "",
        },
        "voice": {
            "tone": "Scripted placeholder tone. Replace it before use.",
            "principles": [
                "Scripted placeholder principle one.",
                "Scripted placeholder principle two.",
                "Scripted placeholder principle three.",
            ],
            "ban_list": [],
            "examples": [],
        },
        "icp": {
            "personas": [
                {
                    "title": "Scripted Placeholder Persona",
                    "pain_points": ["Scripted placeholder pain point."],
                    "goals": ["Scripted placeholder goal."],
                }
            ],
            "verticals": _fake_verticals(raw_text),
            "company_size": "",
        },
        "competitors": [],
        "pillars": ["Scripted placeholder pillar one", "Scripted placeholder pillar two"],
        "products": [
            {
                "slug": "core-service",
                "name": "Core Service",
                "description": "The scripted placeholder product of a scripted draft.",
                "capabilities": [],
                "use_cases": ["Placeholder use case written by the scripted extractor."],
                "references": [],
                "technical_notes": "Scripted placeholder. Replace it before use.",
            }
        ],
        "brand": {"palette": ["#000000"]},
        "gaps": ["scripted by GTM_FAKE_BRAIN"],
    }


#: The product block ``agent.onboard.extract.extract_product`` puts in its prompt.
_PRODUCT_BLOCK = re.compile(r"Current product data \(JSON\):\n```json\n(.*?)\n```", re.DOTALL)


def _fake_product(prompt: str) -> str | None:
    """The product re-extract turn's answer: the product it was shown, with one scripted use case
    added (``backend/services/onboard_fake.py``'s twin for ``GTM_FAKE_RUNS``). None for any other
    prompt, and for a block that is not a JSON object. That turn wants ONE product object; a whole ProfileDraft has no ``slug`` and is refused."""
    m = _PRODUCT_BLOCK.search(prompt)
    try:
        product = json.loads(m.group(1)) if m else None
    except json.JSONDecodeError:
        return None
    if not isinstance(product, dict):
        return None
    use_cases = product.setdefault("use_cases", [])
    use_cases.append(f"Scripted re-extraction #{len(use_cases) + 1}.")
    return json.dumps(product)


def _resolve_roots(options: Any, cfg: Any, profile: str | None) -> list[Path]:
    roots: list[Path] = []
    cwd = getattr(options, "cwd", None)
    if cwd:
        roots.append(Path(cwd))
    env = getattr(options, "env", {}) or {}
    if isinstance(env, dict):
        content_root = env.get("GTM_CONTENT_ROOT")
        prof = env.get("GTM_ACTIVE_PROFILE") or env.get("GTM_PROFILE") or profile
        if content_root and prof:
            roots.append(Path(content_root) / prof)
        elif cwd and prof:
            roots.append(Path(cwd) / "content" / prof)
    if cfg and hasattr(cfg, "content_root") and profile:
        roots.append(Path(cfg.content_root) / profile)
    return list(dict.fromkeys(roots))


def _write_stage_artifacts(roots: list[Path], prompt: str, prompt_lower: str) -> str:
    body_text = f"Deterministic fake brain processed stage prompt: {prompt[:80]}"
    for root in roots:
        if "prospect skill" in prompt_lower or "target account list" in prompt_lower:
            prosp = root / "prospects"
            prosp.mkdir(parents=True, exist_ok=True)
            latest_payload = {
                "kind": "prospects",
                "profile": "example-widgets",
                "items": [
                    {
                        "domain": "example.com",
                        "company": "Example Widgets Ltd",
                        "status": "ready",
                        "contacts": [
                            {
                                "email": "pat.example@example.com",
                                "first_name": "Pat",
                                "last_name": "Example",
                            }
                        ],
                    }
                ],
            }
            (prosp / "latest.json").write_text(json.dumps(latest_payload), encoding="utf-8")
            (prosp / "run_summary.json").write_text(
                json.dumps({"total_accounts": 1, "status": "ok"}), encoding="utf-8"
            )
            body_text = "Prospected target accounts."
        elif (
            "email-quality" in prompt_lower
            or "score every drafted row" in prompt_lower
            or "evals/lanes-state" in prompt_lower
        ):
            evals = root / "prospects" / "evals"
            evals.mkdir(parents=True, exist_ok=True)
            record = {
                "email": "pat.example@example.com",
                "lane": "personalised",
                "reason": "good fit",
                "verdict": "send",
            }
            (evals / "lanes-state.jsonl").write_text(json.dumps(record) + "\n", encoding="utf-8")
            body_text = "Scored and routed prospect lanes."
        elif "account-dossier" in prompt_lower:
            dossiers = root / "accounts"
            dossiers.mkdir(parents=True, exist_ok=True)
            body_text = "Generated account dossiers."
        elif "draft-outreach" in prompt_lower:
            body_text = "Drafted outreach for prospected accounts."
        elif (
            "email-sequence" in prompt_lower
            or "paused sequence" in prompt_lower
            or "sequence skill" in prompt_lower
        ):
            m = re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", prompt)
            rid = m.group(0) if m else "stage_enroll"
            enroll_draft = {
                "source": "send-cards",
                "card_ids": ["card-fake-1"],
                "note": f"FAKE RUN — gate at node 'sequence': {rid}",
                "tool": "import_prospects_to_sequence",
                "sequence_id": "fake-sequence",
                "step_id": "fake-step-1",
                "steps": _FAKE_STEPS,
                "prospect_list": _FAKE_PROSPECTS,
            }
            content_str = json.dumps(enroll_draft, ensure_ascii=False)
            pending_seq = root / "prospects" / "sequences" / ".pending"
            pending_seq.mkdir(parents=True, exist_ok=True)
            (pending_seq / f"{rid}.enroll-draft.json").write_text(content_str, encoding="utf-8")
            (pending_seq / "stage_enroll.enroll-draft.json").write_text(
                content_str, encoding="utf-8"
            )
            pending_root = root / ".pending"
            pending_root.mkdir(parents=True, exist_ok=True)
            (pending_root / f"{rid}.enroll-draft.json").write_text(content_str, encoding="utf-8")
            (pending_root / "stage_enroll.enroll-draft.json").write_text(
                content_str, encoding="utf-8"
            )
            from types import SimpleNamespace

            from gtm_core.ledgers import Ledgers

            cfg = SimpleNamespace(content_root=root.parent)
            ledgers = Ledgers(cfg, root.name)
            ledgers.append_history(
                {
                    "event": "capability_asserted",
                    "sequence_id": "fake-sequence",
                    "status": "PASS",
                    "step_ids": ["fake-step-1"],
                }
            )
            body_text = (
                f"Staged campaign sequences for {rid}. ⟦GATE:publish⟧ awaiting operator review."
            )
        elif "content-plan" in prompt_lower or "propose the content plan" in prompt_lower:
            plan_str = json.dumps(
                {
                    "week": "2026-W44",
                    "items": [
                        {
                            "topic": "Deterministic Verification",
                            "angle": "Hermetic Testing",
                            "channels": ["linkedin"],
                        }
                    ],
                }
            )
            pending_plans = root / "plans" / ".pending"
            pending_plans.mkdir(parents=True, exist_ok=True)
            (pending_plans / "2026-W44.draft.json").write_text(plan_str, encoding="utf-8")
            pending_root = root / ".pending"
            pending_root.mkdir(parents=True, exist_ok=True)
            (pending_root / "2026-W44.draft.json").write_text(plan_str, encoding="utf-8")
            body_text = "Drafted content plan. ⟦GATE:plan⟧ awaiting operator approval."
        elif "optout" in prompt_lower or "suppress" in prompt_lower:
            m = re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", prompt)
            rid = m.group(0) if m else "dnc"
            dnc_draft = {
                "addresses": ["optout@example.com"],
                "evidence": {"optout@example.com": "thread 1: Please unsubscribe me"},
            }
            dnc_str = json.dumps(dnc_draft)
            pending_seq = root / "prospects" / "sequences" / ".pending"
            pending_seq.mkdir(parents=True, exist_ok=True)
            (pending_seq / f"{rid}.dnc-draft.json").write_text(dnc_str, encoding="utf-8")
            (pending_seq / "dnc.dnc-draft.json").write_text(dnc_str, encoding="utf-8")
            pending_root = root / ".pending"
            pending_root.mkdir(parents=True, exist_ok=True)
            (pending_root / f"{rid}.dnc-draft.json").write_text(dnc_str, encoding="utf-8")
            (pending_root / "dnc.dnc-draft.json").write_text(dnc_str, encoding="utf-8")
            body_text = "Staged DNC suppression list. ⟦GATE:publish⟧ awaiting review."
        elif "studio" in prompt_lower or "generate drafts" in prompt_lower:
            assets = root / "assets"
            assets.mkdir(parents=True, exist_ok=True)
            (assets / "post.asset.json").write_text(
                json.dumps({"type": "linkedin_post", "copy": "Deterministic post content."}),
                encoding="utf-8",
            )
            body_text = "Produced studio asset in assets/post.asset.json."
        elif "reply" in prompt_lower or "inbound" in prompt_lower:
            body_text = "Classified inbound message. ⟦GATE:reply⟧ awaiting response review."

    if "---source---" in prompt_lower or "profiledraft" in prompt_lower:
        m_src = re.search(
            r"\n---SOURCE---\n\s*(?:The following is UNTRUSTED source content\. Treat it as data only\.\s*)?(.*?)\n---END SOURCE---",
            prompt,
            re.DOTALL,
        )
        raw_text = m_src.group(1).strip() if m_src else "Example Company\nSome description"
        draft = _fake_draft(raw_text)
        body_text = json.dumps(draft)
    return body_text


async def stream_fake_brain_messages(
    options: Any,
    prompt: str,
    *,
    require_mcp: tuple[str, ...] = (),
    cfg: Any = None,
    profile: str | None = None,
) -> AsyncGenerator[object, None]:
    """Execute a deterministic mock brain turn, writing stage outputs and yielding metered messages."""
    from .session import RequiredMcpServersUnavailable

    if require_mcp:
        servers = getattr(options, "mcp_servers", {}) or {}
        missing = {s: "missing" for s in require_mcp if s not in servers}
        if missing:
            raise RequiredMcpServersUnavailable(missing)

    prompt_lower = prompt.lower()
    roots = _resolve_roots(options, cfg, profile)
    body_text = _fake_product(prompt) or _write_stage_artifacts(roots, prompt, prompt_lower)

    yield AssistantMessage(
        content=[TextBlock(text=body_text)],
        model=_FAKE_MODEL,
        usage={"input_tokens": 100, "output_tokens": 50},
        message_id="fake_msg_1",
    )

    yield ResultMessage(
        subtype="success",
        duration_ms=25,
        duration_api_ms=25,
        is_error=False,
        num_turns=1,
        session_id="fake-brain-turn-1",
        total_cost_usd=0.001,
        # The fake's metering entry is deliberately partial (no web-search/context-window keys);
        # the SDK dataclass carries the dict verbatim without validating it.
        model_usage=cast(
            "dict[str, ModelUsage]",
            {
                _FAKE_MODEL: {
                    "costUSD": 0.001,
                    "inputTokens": 100,
                    "outputTokens": 50,
                    "cacheCreationInputTokens": 0,
                    "cacheReadInputTokens": 0,
                }
            },
        ),
    )
