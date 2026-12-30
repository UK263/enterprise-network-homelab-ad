#!/usr/bin/env python3
"""Prüft relative Links, Bildpfade und Markdown-Anker."""

from __future__ import annotations

import re
import sys
import unicodedata
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {".git", ".github"}
EXTERNAL_SCHEMES = {"http", "https", "mailto", "tel", "ftp", "data"}

INLINE_LINK_RE = re.compile(r"!?\[(?:[^\]]*)\]\(([^)]+)\)")
REF_DEF_RE = re.compile(r"^\[([^\]]+)\]:\s+(\S+)")
REF_USE_RE = re.compile(r"!?\[([^\]]*)\]\[([^\]]*)\]")
HTML_ATTR_RE = re.compile(
    r"""<(?:img|a|source)\b[^>]*\b(?:src|href)=["']([^"']+)["']""",
    re.IGNORECASE,
)
ATX_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
SETEXT_RE = re.compile(r"^(=+|-+)\s*$")
HTML_ID_RE = re.compile(r"""\b(?:id|name)=["']([^"']+)["']""", re.IGNORECASE)
FENCE_RE = re.compile(r"^(```+|~~~+)")
SLUG_STRIP_RE = re.compile(r"[^\w\- ]", re.UNICODE)


def markdown_files() -> list[Path]:
    files: list[Path] = []
    for path in ROOT.rglob("*.md"):
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        files.append(path)
    return sorted(files)


def strip_title(raw: str) -> str:
    target = raw.strip()
    if target.startswith("<") and ">" in target:
        return target[1 : target.index(">")].strip()
    for quote in (' "', " '", ' "'):
        if quote in target:
            target = target.split(quote, 1)[0]
    return target.strip()


def is_external(target: str) -> bool:
    if target.startswith("//"):
        return True
    parsed = urlsplit(target)
    return parsed.scheme.lower() in EXTERNAL_SCHEMES


def github_slug(text: str) -> str:
    text = re.sub(r"<[^>]+>", "", text)
    text = unicodedata.normalize("NFC", text).strip().lower()
    text = SLUG_STRIP_RE.sub("", text)
    return text.replace(" ", "-")


def collect_anchors(path: Path) -> set[str]:
    anchors: set[str] = set()
    seen: dict[str, int] = {}
    lines = path.read_text(encoding="utf-8").splitlines()
    in_fence = False
    fence_marker = ""
    previous = ""

    def add_heading(title: str) -> None:
        base = github_slug(title)
        if not base:
            return
        count = seen.get(base, 0)
        slug = base if count == 0 else f"{base}-{count}"
        while slug in anchors:
            count += 1
            slug = f"{base}-{count}"
        seen[base] = count + 1
        anchors.add(slug)

    for line in lines:
        stripped = line.lstrip()
        fence = FENCE_RE.match(stripped)
        if fence:
            marker = fence.group(1)[0]
            if not in_fence:
                in_fence = True
                fence_marker = marker
            elif stripped.startswith(fence_marker * 3):
                in_fence = False
            previous = ""
            continue
        if in_fence:
            continue
        for match in HTML_ID_RE.finditer(line):
            anchors.add(match.group(1))
        atx = ATX_HEADING_RE.match(line)
        if atx:
            add_heading(atx.group(2))
            previous = ""
            continue
        if previous and SETEXT_RE.match(line) and not line.startswith(" "):
            add_heading(previous)
            previous = ""
            continue
        previous = line.strip()
    return anchors


def extract_targets(path: Path) -> list[tuple[int, str]]:
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    targets: list[tuple[int, str]] = []
    refs: dict[str, str] = {}
    in_fence = False
    fence_marker = ""

    for index, line in enumerate(lines, start=1):
        stripped = line.lstrip()
        fence = FENCE_RE.match(stripped)
        if fence:
            marker = fence.group(1)[0]
            if not in_fence:
                in_fence = True
                fence_marker = marker
            elif stripped.startswith(fence_marker * 3):
                in_fence = False
            continue
        if in_fence:
            continue
        ref = REF_DEF_RE.match(line)
        if ref:
            refs[ref.group(1).strip().lower()] = strip_title(ref.group(2))
            targets.append((index, strip_title(ref.group(2))))
            continue
        for match in INLINE_LINK_RE.finditer(line):
            targets.append((index, strip_title(match.group(1))))
        for match in HTML_ATTR_RE.finditer(line):
            targets.append((index, match.group(1).strip()))

    for index, line in enumerate(lines, start=1):
        stripped = line.lstrip()
        if FENCE_RE.match(stripped):
            continue
        for match in REF_USE_RE.finditer(line):
            label = (match.group(2) or match.group(1)).strip().lower()
            if label in refs:
                targets.append((index, refs[label]))
    return targets


def resolve_target(source: Path, target: str) -> tuple[Path | None, str]:
    parsed = urlsplit(target)
    fragment = unquote(parsed.fragment)
    raw_path = unquote(parsed.path)
    if not raw_path:
        return source, fragment
    candidate = (source.parent / raw_path).resolve()
    try:
        candidate.relative_to(ROOT)
    except ValueError:
        return None, fragment
    return candidate, fragment


def check_file(path: Path, errors: list[str]) -> None:
    rel = path.relative_to(ROOT)
    for line, target in extract_targets(path):
        if not target or is_external(target):
            continue
        resolved, fragment = resolve_target(path, target)
        if resolved is None:
            errors.append(f"{rel}:{line}: Pfad liegt außerhalb des Repos: {target}")
            continue
        if not resolved.exists():
            errors.append(f"{rel}:{line}: Datei fehlt: {target}")
            continue
        if fragment and resolved.suffix.lower() == ".md":
            anchors = collect_anchors(resolved)
            if fragment not in anchors:
                errors.append(f"{rel}:{line}: Anker fehlt: {target}")


def main() -> int:
    files = markdown_files()
    if not files:
        print("Keine Markdown-Dateien gefunden.", file=sys.stderr)
        return 1
    errors: list[str] = []
    for path in files:
        check_file(path, errors)
    if errors:
        print("Kaputte relative Links oder Bilder:")
        for error in errors:
            print(f"  {error}")
        return 1
    print(f"{len(files)} Markdown-Datei(en) geprüft, relative Links und Bilder sind vorhanden.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
