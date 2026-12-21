#!/usr/bin/env python3
"""Validate every skill in this repo.

The point of a skill library is that its contents are trustworthy on sight:
the code blocks compile, the frontmatter loads in both IDEs, and each skill
carries the sections that make it worth more than the model's own priors.
This runs in CI and takes no network and no API key.

    python3 tools/check_skills.py [--quiet]
"""

from __future__ import annotations

import argparse
import ast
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

FENCE = re.compile(r"^( {0,3})(`{3,}|~{3,})(.*)$")
HEADING = re.compile(r"^ {0,3}##(?:[ \t]+(.*))?$")
# Placeholders are intentional in template code; blank them before compiling.
PLACEHOLDER = re.compile(r"<[a-z][a-z0-9_.\- ]*>")


def markdown_parts(text: str, lang: str) -> tuple[dict[int, str], list[tuple[int, str]]]:
    """Collect level-two headings and code blocks in a single pass over the fences."""
    headings: dict[int, str] = {}
    blocks: list[tuple[int, str]] = []
    fence = ""
    in_comment = False
    current: list[str] | None = None
    start = 0
    for number, line in enumerate(text.splitlines(), 1):
        if not fence and (in_comment or re.match(r"^ {0,3}<!--", line)):
            in_comment = "-->" not in line
            continue
        match = FENCE.match(line)
        if not fence:
            if match:
                indent, marker, info = match.groups()
                # Backticks in the info string indicate an inline span, not a fence.
                if marker.startswith("`") and "`" in info:
                    continue
                fence = marker
                if info.split()[:1] == [lang]:
                    current, start = [], number + 1
            elif heading := HEADING.match(line):
                title = re.sub(r"[ \t]+#+$", "", (heading.group(1) or "").rstrip())
                headings[number] = "## " + title
        elif match and match.group(2).startswith(fence) and not match.group(3).strip():
            if current is not None:
                blocks.append((start, "\n".join(current)))
                current = None
            fence = ""
        elif current is not None:
            # A fenced block may be indented by up to three spaces.
            leading = len(line) - len(line.lstrip(" "))
            current.append(line[min(len(indent), leading):])
    return headings, blocks


def check_python(path: Path, text: str, errors: list[str], *, skill: bool = False) -> int:
    checked = 0
    test_blocks: set[int] = set()
    headings, blocks = markdown_parts(text, "python")
    for start, source in blocks:
        checked += 1
        # `<package>` and friends are template slots, not syntax.
        cleaned = PLACEHOLDER.sub("PLACEHOLDER", source)
        try:
            tree = ast.parse(cleaned)
        except SyntaxError as exc:
            line = start + (exc.lineno or 1) - 1
            errors.append(f"{path.relative_to(ROOT)}:{line}: python block does not parse — {exc.msg}")
        else:
            if skill and any(
                isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name.startswith("test_")
                for node in ast.walk(tree)
            ):
                test_blocks.add(start)
    if skill:
        check_sections(path, text, headings, test_blocks, errors)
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


def check_sections(
    path: Path, text: str, headings: dict[int, str], test_blocks: set[int], errors: list[str]
) -> None:
    for section in REQUIRED_SECTIONS:
        present = section in headings.values() if section == "## Required tests" else section in text
        if not present:
            errors.append(f"{path.relative_to(ROOT)}: missing required section '{section}'")

    starts = list(headings)
    for start, end in zip(starts, starts[1:] + [len(text.splitlines()) + 1]):
        if headings[start] == "## Required tests" and not any(start < n < end for n in test_blocks):
            errors.append(
                f"{path.relative_to(ROOT)}:{start}: '## Required tests' needs a test_ function "
                "in a python block"
            )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()

    errors: list[str] = []
    skills = sorted(p for p in SKILLS.glob("*/SKILL.md"))
    if not skills:
        print("no skills found", file=sys.stderr)
        return 1

    total_blocks = 0
    for path in skills:
        text = path.read_text(encoding="utf-8")
        check_frontmatter(path, text, errors)
        total_blocks += check_python(path, text, errors, skill=True)

        command = COMMANDS / f"{path.parent.name}.md"
        if not command.exists():
            errors.append(f"skills/{path.parent.name}: no matching commands/{path.parent.name}.md")

    for path in sorted(COMMANDS.glob("*.md")):
        total_blocks += check_python(path, path.read_text(encoding="utf-8"), errors)

    for path in sorted((ROOT / "references").glob("*.md")):
        total_blocks += check_python(path, path.read_text(encoding="utf-8"), errors)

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
