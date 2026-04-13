"""Tests for _reorder_fastapi_routes: route shadowing detection and reordering.

Ensures that FastAPI parameterized routes don't shadow literal routes after
reordering, without breaking non-route code or non-conflicting routes.
"""
from __future__ import annotations

import ast
import json
import textwrap

import pytest

from agentfly.awm.server_pool import _reorder_fastapi_routes


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _extract_routes(code: str) -> list[tuple[str, str]]:
    """Extract (method, path) pairs from FastAPI route decorators in order."""
    tree = ast.parse(code)
    routes = []
    for node in ast.iter_child_nodes(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for dec in node.decorator_list:
            if (
                isinstance(dec, ast.Call)
                and isinstance(dec.func, ast.Attribute)
                and isinstance(dec.func.value, ast.Name)
                and dec.func.value.id == "app"
                and dec.func.attr in ("get", "post", "put", "patch", "delete")
                and dec.args
                and isinstance(dec.args[0], ast.Constant)
            ):
                routes.append((dec.func.attr, dec.args[0].value))
    return routes


def _extract_func_names(code: str) -> list[str]:
    """Extract top-level function names in order."""
    tree = ast.parse(code)
    return [
        node.name
        for node in ast.iter_child_nodes(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]


# ---------------------------------------------------------------------------
# 1. Basic safety — don't break normal code
# ---------------------------------------------------------------------------

class TestBasicSafety:
    """Verify the function is safe on edge cases and non-conflicting inputs."""

    def test_empty_string(self):
        assert _reorder_fastapi_routes("") == ""

    def test_syntax_error_returns_unchanged(self):
        bad = "def foo(:"
        assert _reorder_fastapi_routes(bad) == bad

    def test_no_routes(self):
        code = textwrap.dedent("""\
            import os

            class Foo:
                pass

            x = 42
        """)
        assert _reorder_fastapi_routes(code) == code

    def test_single_route_unchanged(self):
        code = textwrap.dedent("""\
            @app.get("/items/{id}")
            def get_item(id: int):
                return {"id": id}
        """)
        assert _reorder_fastapi_routes(code) == code

    def test_no_conflict_routes_unchanged(self):
        code = textwrap.dedent("""\
            @app.get("/users")
            def list_users():
                return []

            @app.get("/items")
            def list_items():
                return []
        """)
        assert _reorder_fastapi_routes(code) == code


# ---------------------------------------------------------------------------
# 2. Core conflict fixing
# ---------------------------------------------------------------------------

class TestConflictFix:
    """Verify shadowing conflicts are correctly resolved by reordering."""

    def test_simple_shadow(self):
        """GET /{id} before GET /bulk → bulk should move before {id}."""
        code = textwrap.dedent("""\
            @app.get("/{id}")
            def get_by_id(id: int):
                return {"id": id}

            @app.get("/bulk")
            def get_bulk():
                return []
        """)
        result = _reorder_fastapi_routes(code)
        routes = _extract_routes(result)
        assert routes[0] == ("get", "/bulk")
        assert routes[1] == ("get", "/{id}")

    def test_multi_segment_shadow(self):
        """GET /api/items/{id} before GET /api/items/search → search first."""
        code = textwrap.dedent("""\
            @app.get("/api/items/{id}")
            def get_item(id: int):
                return {}

            @app.get("/api/items/search")
            def search_items():
                return []
        """)
        result = _reorder_fastapi_routes(code)
        routes = _extract_routes(result)
        assert routes[0] == ("get", "/api/items/search")
        assert routes[1] == ("get", "/api/items/{id}")

    def test_multiple_literal_routes_shadowed(self):
        """GET /{id} shadows both GET /bulk and GET /top."""
        code = textwrap.dedent("""\
            @app.get("/{id}")
            def get_by_id(id: int):
                return {}

            @app.get("/bulk")
            def get_bulk():
                return []

            @app.get("/top")
            def get_top():
                return []
        """)
        result = _reorder_fastapi_routes(code)
        routes = _extract_routes(result)
        paths = [r[1] for r in routes]
        # Both literal routes must come before the parameterized one
        assert paths.index("/bulk") < paths.index("/{id}")
        assert paths.index("/top") < paths.index("/{id}")

    def test_different_method_no_conflict(self):
        """GET /{id} does NOT conflict with POST /bulk (different method)."""
        code = textwrap.dedent("""\
            @app.get("/{id}")
            def get_by_id(id: int):
                return {}

            @app.post("/bulk")
            def create_bulk():
                return {}
        """)
        result = _reorder_fastapi_routes(code)
        routes = _extract_routes(result)
        # Order should be unchanged
        assert routes[0] == ("get", "/{id}")
        assert routes[1] == ("post", "/bulk")

    def test_different_segment_count_no_conflict(self):
        """GET /items/{id} and GET /items/{id}/detail have different depth."""
        code = textwrap.dedent("""\
            @app.get("/items/{id}")
            def get_item(id: int):
                return {}

            @app.get("/items/{id}/detail")
            def get_item_detail(id: int):
                return {}
        """)
        result = _reorder_fastapi_routes(code)
        routes = _extract_routes(result)
        assert routes[0] == ("get", "/items/{id}")
        assert routes[1] == ("get", "/items/{id}/detail")


# ---------------------------------------------------------------------------
# 3. Code completeness
# ---------------------------------------------------------------------------

class TestCodeCompleteness:
    """Verify reordered code is valid and non-route code stays in place."""

    def test_reordered_code_compiles(self):
        code = textwrap.dedent("""\
            @app.get("/{id}")
            def get_by_id(id: int):
                return {"id": id}

            @app.get("/bulk")
            def get_bulk():
                return []
        """)
        result = _reorder_fastapi_routes(code)
        compile(result, "<test>", "exec")

    def test_non_route_code_preserved(self):
        code = textwrap.dedent("""\
            import os

            DB_URL = "sqlite:///test.db"

            class Model:
                pass

            @app.get("/{id}")
            def get_by_id(id: int):
                return {}

            @app.get("/bulk")
            def get_bulk():
                return []

            helper_var = 123
        """)
        result = _reorder_fastapi_routes(code)
        # Non-route code lines should still be present
        assert "import os" in result
        assert 'DB_URL = "sqlite:///test.db"' in result
        assert "class Model:" in result
        assert "helper_var = 123" in result

    def test_function_body_follows_decorator(self):
        """After reorder, each decorator's function body should match."""
        code = textwrap.dedent("""\
            @app.get("/{id}")
            def get_by_id(id: int):
                return {"handler": "by_id"}

            @app.get("/bulk")
            def get_bulk():
                return {"handler": "bulk"}
        """)
        result = _reorder_fastapi_routes(code)
        funcs = _extract_func_names(result)
        routes = _extract_routes(result)
        # /bulk route should have get_bulk function
        assert routes[0] == ("get", "/bulk")
        assert funcs[0] == "get_bulk"
        assert routes[1] == ("get", "/{id}")
        assert funcs[1] == "get_by_id"


# ---------------------------------------------------------------------------
# 4. Real data regression
# ---------------------------------------------------------------------------

class TestRealDataRegression:
    """Regression tests against real scenario data."""

    def test_health_fitness_tracking_3(self):
        """Known conflict: /api/recipes/bulk shadowed by /api/recipes/{recipe_id}."""
        data_path = "/home/jovyan1/data/AgentWorldModel-1K/gen_envs.jsonl"
        code = None
        with open(data_path) as f:
            for line in f:
                rec = json.loads(line)
                if rec["scenario"] == "health_fitness_tracking_3":
                    code = rec["full_code"]
                    break
        assert code is not None, "health_fitness_tracking_3 not found in dataset"

        result = _reorder_fastapi_routes(code)
        compile(result, "<test>", "exec")

        routes = _extract_routes(result)
        get_routes = [(m, p) for m, p in routes if m == "get"]
        # Find positions
        bulk_positions = [i for i, (_, p) in enumerate(get_routes) if p == "/api/recipes/bulk"]
        param_positions = [i for i, (_, p) in enumerate(get_routes) if p == "/api/recipes/{recipe_id}"]
        assert bulk_positions, "/api/recipes/bulk GET route not found"
        assert param_positions, "/api/recipes/{recipe_id} GET route not found"
        # bulk must come before the first {recipe_id}
        assert bulk_positions[0] < param_positions[0], (
            f"/api/recipes/bulk (pos {bulk_positions[0]}) should precede "
            f"/api/recipes/{{recipe_id}} (pos {param_positions[0]})"
        )

    @pytest.mark.slow
    def test_all_scenarios_no_conflicts_after_reorder(self):
        """All 1000 scenarios: reordered code compiles and has 0 shadowing conflicts."""
        data_path = "/home/jovyan1/data/AgentWorldModel-1K/gen_envs.jsonl"

        def _segments(p: str) -> list[str]:
            return [s for s in p.strip("/").split("/") if s]

        def _shadows(a_path: str, b_path: str) -> bool:
            a_segs, b_segs = _segments(a_path), _segments(b_path)
            if len(a_segs) != len(b_segs):
                return False
            has_param_diff = False
            for a_s, b_s in zip(a_segs, b_segs):
                if "{" in a_s and "{" not in b_s:
                    has_param_diff = True
                elif "{" not in a_s and a_s != b_s:
                    return False
            return has_param_diff

        def _count_conflicts(code: str) -> int:
            routes = _extract_routes(code)
            conflicts = 0
            for i in range(len(routes)):
                for j in range(i + 1, len(routes)):
                    if routes[i][0] != routes[j][0]:
                        continue
                    if _shadows(routes[i][1], routes[j][1]):
                        conflicts += 1
            return conflicts

        failures = []
        with open(data_path) as f:
            for line in f:
                rec = json.loads(line)
                scenario = rec["scenario"]
                code = rec["full_code"]
                result = _reorder_fastapi_routes(code)
                # Must compile
                try:
                    compile(result, f"<{scenario}>", "exec")
                except SyntaxError as e:
                    failures.append(f"{scenario}: SyntaxError after reorder: {e}")
                    continue
                # Must have 0 conflicts
                n = _count_conflicts(result)
                if n > 0:
                    failures.append(f"{scenario}: {n} conflicts remain after reorder")

        assert not failures, f"{len(failures)} scenario(s) failed:\n" + "\n".join(failures[:20])
