#!/usr/bin/env python3
"""mdBook preprocessor for the site (book.toml): links to files outside the book become GitHub links.

The pages in docs/ link to source files, probes and repros with relative paths
(`../src/scan.vx`), which work on GitHub but not on the site, where only the book's pages are
published. This rewrites each relative link whose target is not a page of the book into a link
to that file on GitHub at `main`, and fails the build when the target does not exist in the
repository, so a moved file is caught before the site is deployed. Links inside code are left
alone.
"""

import json
import posixpath
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
BLOB = "https://github.com/minzyfox/vinyl/blob/main/"
TREE = "https://github.com/minzyfox/vinyl/tree/main/"

# An inline link or image target: `](target)` or `](target "title")`.
LINK = re.compile(r"\]\(([^)\s]+)((?:\s+\"[^\"]*\")?)\)")
FENCE = re.compile(r"^\s*(```|~~~)")
INLINE_CODE = re.compile(r"(`+).*?\1")


def chapters(items):
    """Yield every chapter of the book, depth first."""
    for item in items:
        if isinstance(item, dict) and "Chapter" in item:
            chapter = item["Chapter"]
            yield chapter
            yield from chapters(chapter.get("sub_items", []))


def rewrite(target, page_dir, pages, errors, where):
    if re.match(r"^[a-z][a-z0-9+.-]*:", target) or target.startswith(("#", "/")):
        return None
    path, _, fragment = target.partition("#")
    if not path:
        return None
    resolved = posixpath.normpath(posixpath.join(page_dir, path))
    if resolved in pages:
        return None
    repo_path = posixpath.normpath(posixpath.join("docs", resolved))
    if repo_path.startswith("../"):
        errors.append(f"{where}: {target} leaves the repository")
        return None
    on_disk = REPO / repo_path
    if not on_disk.exists():
        errors.append(f"{where}: {target} does not exist ({repo_path})")
        return None
    base = TREE if on_disk.is_dir() else BLOB
    return base + repo_path.rstrip("/") + ("#" + fragment if fragment else "")


def process(chapter, pages, errors):
    source = chapter.get("source_path") or chapter.get("path")
    if not source:
        return
    page_dir = posixpath.dirname(source)
    out, in_fence = [], False
    for number, line in enumerate(chapter["content"].split("\n"), 1):
        if FENCE.match(line):
            in_fence = not in_fence
        if in_fence or FENCE.match(line):
            out.append(line)
            continue
        where = f"{source}:{number}"
        # Leave the links inside inline code as they are.
        parts, last = [], 0
        for code in INLINE_CODE.finditer(line):
            parts.append((line[last:code.start()], True))
            parts.append((code.group(0), False))
            last = code.end()
        parts.append((line[last:], True))

        def fix(match):
            new = rewrite(match.group(1), page_dir, pages, errors, where)
            return match.group(0) if new is None else f"]({new}{match.group(2)})"

        out.append("".join(LINK.sub(fix, text) if prose else text for text, prose in parts))
    chapter["content"] = "\n".join(out)


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "supports":
        return 0
    _context, book = json.load(sys.stdin)
    items = book.get("items", book.get("sections", []))
    pages = {c["path"] for c in chapters(items) if c.get("path")}
    errors = []
    for chapter in chapters(items):
        process(chapter, pages, errors)
    if errors:
        print("book-links: broken links to files outside the book:", file=sys.stderr)
        for error in errors:
            print("  " + error, file=sys.stderr)
        return 1
    json.dump(book, sys.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main())
