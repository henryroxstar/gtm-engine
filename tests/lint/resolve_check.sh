#!/usr/bin/env bash
# Functional resolve check (integrity): grep-zero is necessary but NOT sufficient. Every skill must still
# FUNCTION — resolve the active profile and read real paths. This verifies:
#   1. no stale working-folder PROFILE refs (skills must read profiles/<active>/PROFILE.md)
#   2. no stale in-plugin company-knowledge refs (company knowledge lives in profiles/<active>/knowledge/)
#   3. every profiles/<active>/... path a skill references resolves against a sample profile
#      (<active> -> $RESOLVE_PROFILE, <product> -> the sample profile's default/first product)
#   4. no hardcoded profiles/<active>/knowledge/<file> read for a file the resolver resolves per product
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
SKILLS="$ROOT/plugin/skills"
# Sample profile: the canonical COMPLETE scaffold `_template` — every profile clones it, and it must
# resolve every skill path. Deliberately NOT "first real tenant": a partial tenant (e.g. a
# marketing-only profile with no gateway product / no SA-chain reference docs) legitimately can't
# satisfy the generic skill-path contract, and must not fail this gate. Spot-check a specific tenant
# with RESOLVE_PROFILE=<name>. Keep in sync with tests/smoke/skill_manifest.sh.
RESOLVE_PROFILE="${RESOLVE_PROFILE:-_template}"
PROFILE="$RESOLVE_PROFILE"
# A product is a FOLDER. A file beside them (the template's products/README.md sorts first) is not one.
PRODUCT="${RESOLVE_PRODUCT:-$(cd "$ROOT/profiles/$PROFILE/products" 2>/dev/null && ls -d -- */ 2>/dev/null | head -1 | tr -d /)}"
# Scan the generated SKILL.md + prompt bodies under plugin/skills/, the canonical manifests under
# gtm_core/skills/, AND the OSS overlay skills (when present in the private tree) so an overlay
# regression fails at commit/pre-push time instead of waiting for nightly oss-carve.yml.
SCAN=("$SKILLS")
[ -d "$ROOT/gtm_core/skills" ] && SCAN+=("$ROOT/gtm_core/skills")
[ -d "$ROOT/oss/overlays/plugin/skills" ] && SCAN+=("$ROOT/oss/overlays/plugin/skills")
fail=0

# 1. stale working-folder PROFILE refs (old single-file model)
if hits="$(grep -rInE --exclude-dir=__pycache__ '[a-z][a-z0-9-]*-PROFILE\.md' "${SCAN[@]}" 2>/dev/null)" && [ -n "$hits" ]; then
  echo "✗ stale working-folder PROFILE ref (skills must read profiles/<active>/PROFILE.md):"
  echo "$hits" | sed 's/^/    /'; fail=1
fi

# 2. stale in-plugin company-knowledge refs (knowledge moved to the profile)
if hits="$(grep -rInE --exclude-dir=__pycache__ 'CLAUDE_PLUGIN_ROOT\}/knowledge' "${SCAN[@]}" 2>/dev/null)" && [ -n "$hits" ]; then
  echo "✗ stale in-plugin knowledge ref (company knowledge lives in profiles/<active>/knowledge/):"
  echo "$hits" | sed 's/^/    /'; fail=1
fi

# 3. every profiles/<active>/ path referenced resolves against the sample profile
missing=0
while read -r p; do
  [ -z "$p" ] && continue
  rel="$(printf '%s' "$p" | sed -e "s#<active>#$PROFILE#g" -e "s#<product>#$PRODUCT#g")"
  # skip pure structural placeholders that survive substitution (e.g. <company>, <slug>)
  case "$rel" in *'<'*'>'*) continue ;; esac
  rel="${rel%>}"   # drop a trailing '>' left by a path embedded in a <...> prose placeholder
  if [ ! -e "$ROOT/$rel" ]; then
    echo "✗ unresolved skill ref: $p  ->  $rel"; missing=$((missing+1))
  fi
done < <(grep -rhoIE --exclude-dir=__pycache__ 'profiles/<active>/[A-Za-z0-9_./<>-]+' "${SCAN[@]}" 2>/dev/null | sed -E 's/[`).,:*]+$//' | sort -u)
[ "$missing" -gt 0 ] && fail=1

# 4. a knowledge file that can have a per-product or overlay copy is read through the resolver, never
#    by a hardcoded profiles/<active>/knowledge/<file> path (that path is the company default: the
#    right company with the wrong product). The file set is read from the code that decides it —
#    gtm_core/product_manifest.py (PRODUCT_REQUIRED, SHARED_BY_DEFAULT, PRODUCT_OWN_ONLY) and
#    gtm_core/experiments.py (OVERLAYABLE) — so a newly classified file is covered with no edit here.
#    TENANT_WIDE and unclassified files (company.md, voice.md, brand-notes.md, ...) stay direct.
#    A line that names the path is allowed only when it is itself a resolver call (`resolve_knowledge`).
PM="$ROOT/gtm_core/product_manifest.py"; EX="$ROOT/gtm_core/experiments.py"
resolvable="$( {
  awk '/^PRODUCT_REQUIRED = frozenset\(/,/^\)/' "$PM"
  awk '/^SHARED_BY_DEFAULT: dict\[str, str\] = \{/,/^\}/' "$PM"
  awk '/^PRODUCT_OWN_ONLY = frozenset\(/,/\)/' "$PM"
  awk '/^OVERLAYABLE: frozenset\[str\] = frozenset\(/,/^\)/' "$EX"
} 2>/dev/null | grep -oE '"[A-Za-z0-9._-]+\.(md|toml|txt|json|csv)"' | tr -d '"' | sort -u )"
# A parse that finds nothing (or loses a known member) would pass everything: fail loud instead.
if ! printf '%s\n' "$resolvable" | grep -qx 'icp-personas.md' \
  || ! printf '%s\n' "$resolvable" | grep -qx 'claims.toml' \
  || ! printf '%s\n' "$resolvable" | grep -qx 'signal-sources.toml' \
  || ! printf '%s\n' "$resolvable" | grep -qx 'role-vocabulary.toml'; then
  echo "✗ resolve check: could not read the per-product file set from product_manifest.py / experiments.py"
  fail=1
else
  alt="$(printf '%s\n' "$resolvable" | sed 's/\./\\./g' | paste -sd'|' -)"
  if hits="$(grep -rnIE --exclude-dir=__pycache__ "profiles/<active>/knowledge/($alt)([^A-Za-z0-9._-]|\$)" "${SCAN[@]}" 2>/dev/null \
      | grep -v 'resolve_knowledge')" && [ -n "$hits" ]; then
    echo "✗ hardcoded per-product knowledge path (resolve it: python -m gtm_core.resolve_knowledge <file> --profile <active> [--product <slug>]):"
    echo "$hits" | sed 's/^/    /'; fail=1
  fi
fi

if [ "$fail" -eq 0 ]; then
  echo "✓ resolve check: all skill refs resolve (profile=$PROFILE, product=$PRODUCT); no stale PROFILE/knowledge refs; per-product knowledge read via the resolver"
fi
exit "$fail"
