"""Cached function lookup must find the enclosing function after nested scopes."""
import shutil
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from yasa_mcp.core.cache_status import CacheStatusMask
from yasa_mcp.service import code_search_service
from yasa_mcp.service.code_search_service import _find_nearest_function_from_rows
from yasa_mcp.tools.ripgrep.ripgrep_tool import RipgrepTool


def node(name, start, end):
    return {"function_fqn": name, "start_line": start, "end_line": end}


def test_outer_function_after_nested_function():
    outer = node("outer", 1, 20)
    inner = node("inner", 3, 5)
    rows = [outer, inner]
    assert _find_nearest_function_from_rows(rows, [1, 3], 12) == outer


def test_prefer_innermost_when_hit_is_contained():
    outer = node("outer", 1, 20)
    inner = node("inner", 3, 5)
    rows = [outer, inner]
    assert _find_nearest_function_from_rows(rows, [1, 3], 4) == inner


def test_containing_outer_beats_nearby_finished_inner():
    outer = node("outer", 1, 20)
    inner = node("inner", 3, 5)
    rows = [outer, inner]
    assert _find_nearest_function_from_rows(rows, [1, 3], 6) == outer


def test_keep_previous_nearby_fallback_when_nothing_contains_line():
    first = node("first", 1, 5)
    second = node("second", 10, 15)
    rows = [first, second]
    assert _find_nearest_function_from_rows(rows, [1, 10], 7) == first
    assert _find_nearest_function_from_rows(rows, [1, 10], 25) is None


@pytest.mark.anyio
async def test_cached_search_returns_outer_function_for_real_hit(tmp_path, monkeypatch):
    rg = shutil.which("rg")
    if not rg:
        pytest.skip("ripgrep not installed")
    local_rg = tmp_path / "rg"
    shutil.copy2(rg, local_rg)
    root = tmp_path / "project"
    root.mkdir()
    filename = "nested.py"
    (root / filename).write_text(
        "def outer():\n    def inner():\n        return 'inside'\n"
        "    x = 1\n    x += 1\n    x += 1\n    x += 1\n    return 'needle'\n",
        encoding="utf-8",
    )
    ctx = MagicMock()
    ctx.project_path = root
    ctx.is_cache_ready.side_effect = lambda mask: mask in (CacheStatusMask.REPO, CacheStatusMask.ALL)
    ctx.get_tool.return_value = RipgrepTool(SimpleNamespace(rg_bin=local_rg))
    rows = [
        {**node("outer", 1, 8), "function_signature": "outer()", "file_path": filename,
         "start_column": 0, "end_column": 0},
        {**node("inner", 2, 3), "function_signature": "inner()", "file_path": filename,
         "start_column": 4, "end_column": 0},
    ]
    repo = object()
    processor = MagicMock()
    processor.search_files.return_value = rows
    monkeypatch.setattr(code_search_service, "_get_codegraph_repo_or_warn", lambda _: repo)
    monkeypatch.setattr(code_search_service, "FunctionAnalysisProcessor",
                        SimpleNamespace(for_files=lambda *args: processor))
    monkeypatch.setattr(code_search_service, "extract_annotations", lambda *args: ([], []))
    result = await code_search_service.get_function_by_code(ctx, "needle", max_results=1)
    assert [row.function_fqn for row in result.results] == ["outer"]
    result = await code_search_service.get_function_by_code(ctx, "inside", max_results=1)
    assert [row.function_fqn for row in result.results] == ["inner"]
