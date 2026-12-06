"""AST check enforcing maximum function length across src/."""

import ast
import sys
from pathlib import Path

MAX_FUNCTION_LINES = 30


def find_long_functions(root: Path, max_lines: int = MAX_FUNCTION_LINES) -> list[str]:
    """Return formatted violations for functions exceeding `max_lines`."""
    violations: list[str] = []
    for path in sorted(root.rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                end = node.end_lineno or node.lineno
                length = end - node.lineno + 1
                if length > max_lines:
                    violations.append(f"{path}:{node.lineno} {node.name} ({length} lines)")
    return violations


def main() -> int:
    """Exit non-zero if any function under src/ exceeds the line cap."""
    violations = find_long_functions(Path("src"))
    if violations:
        for item in violations:
            sys.stderr.write(f"FAIL: {item}\n")
        sys.stderr.write(f"Total violations: {len(violations)}\n")
        return 1
    sys.stdout.write(f"OK: 0 functions exceed {MAX_FUNCTION_LINES} lines.\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
