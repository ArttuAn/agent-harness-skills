#!/usr/bin/env python3
"""Validate every skill in this repo.

The point of a skill library is that its contents are trustworthy on sight:
the code blocks compile, the frontmatter loads in both IDEs, and each skill
carries the sections that make it worth more than the model's own priors.
This runs in CI and takes no network and no API key.

    python3 tools/check_skills.py [--quiet] [--json]
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILLS = ROOT / "skills"
COMMANDS = ROOT / "commands"

# Sections every skill must carry. These are the load-bearing ones: the parts
# a frontier model does not produce from a bare spec.
REQUIRED_SECTIONS = [
    "## Use this when",
    "## The decisions that matter",
    "## Failure modes",
    "## Required tests",
    "## Verify",
]

FENCE = re.compile(r"^```(\w+)?[ \t]*$")
# Placeholders are intentional in template code; blank them before compiling.
PLACEHOLDER = re.compile(r"<[a-z][a-z0-9_.\- ]*>")


def code_blocks(text: str, lang: str) -> list[tuple[int, str]]:
    """Return (start_line, source) for each fenced block of the given language."""
    blocks: list[tuple[int, str]] = []
    current: list[str] | None = None
    start = 0
    for number, line in enumerate(text.splitlines(), 1):
        match = FENCE.match(line)
        if match and current is None:
            if (match.group(1) or "") == lang:
                current, start = [], number + 1
        elif line.strip() == "```" and current is not None:
            blocks.append((start, "\n".join(current)))
            current = None
        elif current is not None:
            current.append(line)
    return blocks


def check_python(path: Path, text: str, errors: list[str]) -> int:
    checked = 0
    for start, source in code_blocks(text, "python"):
        checked += 1
        # `<package>` and friends are template slots, not syntax.
        cleaned = PLACEHOLDER.sub("PLACEHOLDER", source)
        try:
            ast.parse(cleaned)
        except SyntaxError as exc:
            line = start + (exc.lineno or 1) - 1
            errors.append(f"{path.relative_to(ROOT)}:{line}: python block does not parse — {exc.msg}")
    return checked


def check_frontmatter(path: Path, text: str, errors: list[str]) -> dict[str, str]:
    if not text.startswith("---\n"):
        errors.append(f"{path.relative_to(ROOT)}: missing YAML frontmatter")
        return {}
    end = text.find("\n---\n", 4)
    if end == -1:
        errors.append(f"{path.relative_to(ROOT)}: frontmatter is not terminated")
        return {}

    fields: dict[str, str] = {}
    for line in text[4:end].splitlines():
        if line.strip() and not line.startswith((" ", "#")) and ":" in line:
            key, _, value = line.partition(":")
            fields[key.strip()] = value.strip().strip('"').strip("'")

    for required in ("name", "description"):
        if not fields.get(required):
            errors.append(f"{path.relative_to(ROOT)}: frontmatter missing '{required}'")

    expected = f"harness-{path.parent.name}"
    if fields.get("name") not in (expected, path.parent.name):
        errors.append(
            f"{path.relative_to(ROOT)}: frontmatter name '{fields.get('name')}' "
            f"does not match directory (expected '{expected}')"
        )
    if len(fields.get("description", "")) > 220:
        errors.append(f"{path.relative_to(ROOT)}: description is too long to skim (>220 chars)")
    return fields


def check_sections(path: Path, text: str, errors: list[str]) -> None:
    for section in REQUIRED_SECTIONS:
        if section not in text:
            errors.append(f"{path.relative_to(ROOT)}: missing required section '{section}'")


def json_report(skills: int, python_blocks: int, errors: list[str]) -> None:
    diagnostics = []
    for error in errors:
        # Validator messages start with a relative path and optional line.
        # Split only the prefix: the message itself may contain colons.
        location, _, message = error.partition(": ")
        path, separator, number = location.rpartition(":")
        line = int(number) if separator and number.isascii() and number.isdecimal() else None
        diagnostics.append({
            "path": Path(path if line is not None else location).as_posix(),
            "line": line,
            "message": message,
        })
    print(json.dumps({
        "ok": not errors,
        "skills": skills,
        "python_blocks": python_blocks,
        "errors": diagnostics,
    }))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--quiet", action="store_true")
    parser.add_argument("--json", action="store_true",
                        help="Emit JSON instead of human output (takes precedence over --quiet).")
    args = parser.parse_args()

    errors: list[str] = []
    skills = sorted(p for p in SKILLS.glob("*/SKILL.md"))
    if not skills:
        if args.json:
            json_report(0, 0, ["skills: no skills found"])
        else:
            print("no skills found", file=sys.stderr)
        return 1

    total_blocks = 0
    for path in skills:
        text = path.read_text(encoding="utf-8")
        check_frontmatter(path, text, errors)
        check_sections(path, text, errors)
        total_blocks += check_python(path, text, errors)

        command = COMMANDS / f"{path.parent.name}.md"
        if not command.exists():
            errors.append(f"skills/{path.parent.name}: no matching commands/{path.parent.name}.md")

    for path in sorted(COMMANDS.glob("*.md")):
        total_blocks += check_python(path, path.read_text(encoding="utf-8"), errors)

    for path in sorted((ROOT / "references").glob("*.md")):
        total_blocks += check_python(path, path.read_text(encoding="utf-8"), errors)

    if args.json:
        json_report(len(skills), total_blocks, errors)
        return 1 if errors else 0

    if errors:
        print(f"FAIL — {len(errors)} problem(s):\n")
        for error in errors:
            print(f"  {error}")
        return 1

    if not args.quiet:
        print(f"OK — {len(skills)} skills, {total_blocks} python blocks compiled, "
              f"{len(REQUIRED_SECTIONS)} required sections present in each")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
