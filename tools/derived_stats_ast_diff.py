"""Inventory function changes between two historical Git revisions.

Run from the repository root, for example:

    uv run python tools/derived_stats_ast_diff.py \
        --base 9581048810a422089dc6fb4e19046b5fee81a59d \
        --target 53dc2512d75a47fbe8248e63d9577db18c575e25

The report compares qualified function and method names in ``DerivedStats.py``.
It ignores source locations and treats docstring-only changes separately;
signature, decorator, and executable-body changes remain visible.
"""

from __future__ import annotations

import argparse
import ast
import copy
import difflib
import subprocess
from dataclasses import dataclass


@dataclass(frozen=True)
class Function:
    qualified_name: str
    start_line: int
    end_line: int
    ast_dump: str
    executable_dump: str
    source: str


def _function_map(source: str) -> dict[str, Function]:
    tree = ast.parse(source)
    functions: dict[str, Function] = {}

    def visit(node: ast.AST, prefix: tuple[str, ...] = ()) -> None:
        for child in getattr(node, "body", ()):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                qualified_name = ".".join((*prefix, child.name))
                body = copy.deepcopy(child)
                if body.body and isinstance(body.body[0], ast.Expr):
                    value = body.body[0].value
                    if isinstance(value, ast.Constant) and isinstance(value.value, str):
                        body.body.pop(0)
                functions[qualified_name] = Function(
                    qualified_name=qualified_name,
                    start_line=child.lineno,
                    end_line=child.end_lineno or child.lineno,
                    ast_dump=ast.dump(child, include_attributes=False),
                    executable_dump=ast.dump(body, include_attributes=False),
                    source=ast.get_source_segment(source, child) or "",
                )
            elif isinstance(child, ast.ClassDef):
                visit(child, (*prefix, child.name))

    visit(tree)
    return functions


def _source_at(revision: str, path: str) -> str:
    return subprocess.check_output(["git", "show", f"{revision}:{path}"], text=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True, help="Baseline Git revision")
    parser.add_argument("--target", required=True, help="Target Git revision")
    parser.add_argument("--file", default="DerivedStats.py", help="Source path at both revisions")
    parser.add_argument("--function", help="Show a unified source diff for one qualified function")
    args = parser.parse_args()

    before = _function_map(_source_at(args.base, args.file))
    after = _function_map(_source_at(args.target, args.file))

    if args.function:
        old = before.get(args.function)
        new = after.get(args.function)
        if old is None and new is None:
            parser.error(f"function not found at either revision: {args.function}")
        print(f"# Source diff: `{args.function}`")
        print()
        print(f"Base: `{args.base}`  Target: `{args.target}`")
        print()
        print("```diff")
        old_lines = old.source.splitlines() if old else []
        new_lines = new.source.splitlines() if new else []
        print("\n".join(difflib.unified_diff(old_lines, new_lines, fromfile="base", tofile="target", lineterm="")))
        print("```")
        return

    print(f"# AST inventory: `{args.file}`")
    print()
    print(f"Base: `{args.base}`  Target: `{args.target}`")
    print()
    print("| Function or method | Base lines | Target lines | AST disposition |")
    print("| --- | ---: | ---: | --- |")

    for name in sorted(before.keys() | after.keys()):
        old = before.get(name)
        new = after.get(name)
        if old is None:
            disposition = "added"
        elif new is None:
            disposition = "removed"
        elif old.executable_dump != new.executable_dump:
            disposition = "executable AST changed"
        elif old.ast_dump != new.ast_dump:
            disposition = "docstring-only change"
        else:
            continue

        old_lines = f"{old.start_line}–{old.end_line}" if old else "—"
        new_lines = f"{new.start_line}–{new.end_line}" if new else "—"
        print(f"| `{name}` | {old_lines} | {new_lines} | {disposition} |")


if __name__ == "__main__":
    main()
