"""``python -m agent.permissions`` prints the external-effect leaf set (send-leaves export)."""

from .mcp import _EXTERNAL_EFFECT_LEAVES

print("\n".join(sorted(_EXTERNAL_EFFECT_LEAVES)))
