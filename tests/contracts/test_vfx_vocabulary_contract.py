"""The `production.vfx` vocabulary is a dependency-free leaf shared by lint, coverage and finish.

PRD-077 R2 / T6. `gtm_core/shots_lint/vfx.py` is public: it must import nothing third-party and
nothing from the withheld `video_*` packages, exactly as `overlay.py` and `transition.py` do, and
its linter rule must be one `active_rules()` can see and describe.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

from gtm_core import shots_lint as sl
from gtm_core.shots_lint import vfx

VFX_SOURCE = Path(vfx.__file__)


def _imported_modules() -> list[tuple[int, str | None]]:
    tree = ast.parse(VFX_SOURCE.read_text(encoding="utf-8"))
    found: list[tuple[int, str | None]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.extend((0, alias.name) for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            found.append((node.level, node.module))
    return found


def test_vfx_module_imports_only_the_standard_library_and_its_siblings():
    for level, module in _imported_modules():
        if level:
            assert module is None or not module.startswith("video"), module
            continue
        root = (module or "").split(".")[0]
        assert root in sys.stdlib_module_names, f"{module} is not standard library"


def test_vfx_module_never_names_a_withheld_package():
    for _, module in _imported_modules():
        assert "video_" not in (module or "")


def test_recipe_tiers_partition_the_vocabulary():
    subtle, editorial, full = (
        vfx.VFX_SUBTLE_RECIPES,
        vfx.VFX_EDITORIAL_RECIPES,
        vfx.VFX_FULL_RECIPES,
    )
    assert subtle == {"fake_camera_zoom_110", "speed_ramp_timelapse"}
    assert editorial == {"split_mask_clone", "clean_plate_appear", "occluded_text_sandwich"}
    assert full == {"screen_blend_portal"}
    assert subtle.isdisjoint(editorial) and subtle.isdisjoint(full) and editorial.isdisjoint(full)
    assert vfx.VFX_RECIPES == subtle | editorial | full
    assert len(vfx.VFX_RECIPES) == 6


def test_vfx_entries_mirrors_overlay_entries():
    assert vfx.vfx_entries({}) == []
    assert vfx.vfx_entries({"production": "x"}) == []
    assert vfx.vfx_entries({"production": {"vfx": {"recipe": "a"}}}) == [{"recipe": "a"}]
    assert vfx.vfx_entries({"production": {"vfx": [{"recipe": "a"}, {"recipe": "b"}]}}) == [
        {"recipe": "a"},
        {"recipe": "b"},
    ]


def test_the_lint_rule_is_visible_to_the_rule_registry_with_a_docstring():
    rules = {r["name"]: r["summary"] for r in sl.active_rules()}
    assert "_lint_vfx" in rules
    assert rules["_lint_vfx"] != "(no docstring)"


def test_vfx_errors_is_a_pure_function_of_its_inputs():
    entry = {"recipe": "fake_camera_zoom_110", "end_scale": 1.02}
    assert vfx.vfx_errors(entry, "w", shot_duration_s=4) == vfx.vfx_errors(
        entry, "w", shot_duration_s=4
    )
    assert vfx.vfx_errors({"recipe": "fake_camera_zoom_110"}, "w") == []
