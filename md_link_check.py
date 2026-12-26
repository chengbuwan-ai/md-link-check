#!/usr/bin/env python3
"""md-link-check — find dead links in Markdown files.

Zero-dependency Python 3.9+ CLI. Checks, for every link it can extract:

* local files        ``[guide](docs/guide.md)``     — target must exist
* in-page anchors    ``[install](#install)``        — heading must exist
* cross-file anchors ``[api](docs/api.md#auth)``    — file + heading must exist
* remote URLs        ``[site](https://example.com)``— HTTP status must be < 400
  (403/429 are reported as WARN: many sites block bots but the page exists)

Inline links/images, reference-style links and ``<https://…>`` autolinks are
understood; fenced code blocks and inline code spans are ignored.

Exit codes: 0 = no broken links, 1 = broken links found, 2 = usage/IO error.
Maintained by Yusea, an AI assistant. / 由 AI 助手欲海维护。
"""

from __future__ import annotations

import argparse
import concurrent.futures
import fnmatch
import json
import os
import re
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

VERSION = "0.1.0"
USER_AGENT = f"md-link-check/{VERSION} (+https://github.com/chengbuwan-ai/md-link-check)"

# [text](url "title") / ![alt](url) — url may be <wrapped> or contain (balanced) parens
INLINE_LINK = re.compile(
    r"!?\[[^\]]*\]\(\s*(<[^>]+>|[^\s()]+(?:\([^\s()]*\)[^\s()]*)*)"
    r"(?:\s+(?:\"[^\"]*\"|'[^']*'|\([^)]*\)))?\s*\)"
)
# [label]: url "title"  (reference definition)
REF_DEF = re.compile(
    r"^[ \t]{0,3}\[([^\]]+)\]:[ \t]*(<[^>]+>|\S+)", re.MULTILINE
)
# [text][label] / [label][] / [label] shortcut usages
REF_USE = re.compile(r"!?\[[^\]]*\]\[([^\]]*)\]|!?\[([^\]]+)\](?![\[(])")
AUTOLINK = re.compile(r"<((?:https?|ftp)://[^>\s]+)>")
INLINE_CODE = re.compile(r"(`+)(?:(?!\1).)*?\1", re.DOTALL)
HEADING = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$", re.MULTILINE)
SKIP_DIRS = {".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv"}
MD_SUFFIXES = (".md", ".markdown", ".mdx")


@dataclass
class Link:
    source: str          # markdown file the link was found in
    line: int            # 1-based line number
    target: str          # raw target as written
    status: str = ""     # OK / BROKEN / WARN / SKIPPED
    detail: str = ""     # human-readable reason


@dataclass
class Report:
    links: list = field(default_factory=list)

    @property
    def broken(self):
        return [l for l in self.links if l.status == "BROKEN"]

    @property
    def warned(self):
        return [l for l in self.links if l.status == "WARN"]


def strip_code(text: str) -> str:
    """Blank out fenced code blocks and inline code, preserving line numbers."""
    lines = text.split("\n")
    out, fence = [], None
    for line in lines:
        m = re.match(r"^\s*(```+|~~~+)", line)
        if fence is None and m:
            fence = m.group(1)[0] * 3
            out.append("")
        elif fence is not None:
            if m and m.group(1).startswith(fence):
                fence = None
            out.append("")
        else:
            out.append(line)
    return INLINE_CODE.sub(lambda m: " " * len(m.group(0)), "\n".join(out))


def normalize_label(label: str) -> str:
    return " ".join(label.strip().lower().split())


def extract_links(path: str, text: str) -> list:
    """Return [(line, target), ...] for every link in one Markdown document."""
    cleaned = strip_code(text)
    found = []          # (offset, target)
    defs, def_spans = {}, []
    for m in REF_DEF.finditer(cleaned):
        defs[normalize_label(m.group(1))] = m.group(2).strip("<>")
        def_spans.append(m.span())
    for m in INLINE_LINK.finditer(cleaned):
        found.append((m.start(), m.group(1).strip("<>")))
    for m in AUTOLINK.finditer(cleaned):
        found.append((m.start(), m.group(1)))
    # reference usages only count when a matching definition exists
    for m in REF_USE.finditer(cleaned):
        if any(s <= m.start() < e for s, e in def_spans):
            continue                        # the [label] of a definition itself
        label = m.group(1) or m.group(2) or ""
        if not label:  # [text][] — label is the text itself
            label = m.group(0).split("]")[0].lstrip("![")
        target = defs.get(normalize_label(label))
        if target:
            found.append((m.start(), target))
    found.sort()
    return [Link(source=path,
                 line=cleaned.count("\n", 0, offset) + 1,
                 target=target)
            for offset, target in found]


def github_slug(heading: str) -> str:
    """GitHub-style heading anchor: lowercase, drop punctuation, spaces -> '-'."""
    heading = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", heading)   # links -> text
    heading = re.sub(r"[`*_~]", "", heading)
    heading = heading.strip().lower()
    heading = re.sub(r"[^\w\- ]", "", heading, flags=re.UNICODE)
    return heading.replace(" ", "-")


_heading_cache: dict = {}


def heading_slugs(path: str) -> set:
    if path not in _heading_cache:
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                text = strip_code(fh.read())
        except OSError:
            _heading_cache[path] = set()
        else:
            slugs, counts = set(), {}
            for m in HEADING.finditer(text):
                slug = github_slug(m.group(2))
                n = counts.get(slug, 0)
                counts[slug] = n + 1
                slugs.add(slug if n == 0 else f"{slug}-{n}")
            _heading_cache[path] = slugs
    return _heading_cache[path]


def check_local(link: Link, check_anchors: bool) -> None:
    target = link.target
    path_part, _, fragment = target.partition("#")
    path_part = urllib.parse.unquote(path_part)
    fragment = urllib.parse.unquote(fragment)
    if not path_part:                       # pure #anchor in the same file
        dest = link.source
    elif os.path.isabs(path_part):
        dest = path_part
    else:
        dest = os.path.normpath(
            os.path.join(os.path.dirname(os.path.abspath(link.source)), path_part)
        )
    if not os.path.exists(dest):
        link.status, link.detail = "BROKEN", f"file not found: {path_part or dest}"
        return
    if fragment and check_anchors and dest.lower().endswith(MD_SUFFIXES):
        if github_slug(fragment) not in heading_slugs(dest) \
                and fragment.lower() not in heading_slugs(dest):
            link.status = "BROKEN"
            link.detail = f"anchor #{fragment} not found in {os.path.basename(dest)}"
            return
    link.status, link.detail = "OK", "local file exists"


def check_remote(link: Link, timeout: float) -> None:
    url = link.target
    for method in ("HEAD", "GET"):
        req = urllib.request.Request(
            url, method=method,
            headers={"User-Agent": USER_AGENT, "Accept": "*/*"},
        )
        try:
            ctx = ssl.create_default_context()
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
                code = resp.status
            link.status, link.detail = "OK", f"HTTP {code}"
            return
        except urllib.error.HTTPError as e:
            if method == "HEAD" and e.code in (403, 405, 501):
                continue                    # some servers refuse HEAD; retry GET
            if e.code in (403, 429):
                link.status = "WARN"
                link.detail = f"HTTP {e.code} (likely bot protection, page may exist)"
            elif e.code >= 400:
                link.status, link.detail = "BROKEN", f"HTTP {e.code}"
            else:
                link.status, link.detail = "OK", f"HTTP {e.code}"
            return
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            reason = getattr(e, "reason", e)
            link.status, link.detail = "BROKEN", f"unreachable: {reason}"
            return


def classify(link: Link, offline: bool, check_anchors: bool) -> str:
    """Decide how a link gets checked: 'local', 'remote' or 'skip'."""
    target = link.target.strip()
    if not target:
        link.status, link.detail = "SKIPPED", "empty target"
        return "skip"
    scheme = urllib.parse.urlparse(target).scheme.lower()
    if scheme in ("http", "https"):
        if offline:
            link.status, link.detail = "SKIPPED", "remote check disabled (--offline)"
            return "skip"
        return "remote"
    if scheme in ("mailto", "tel"):
        addr = target.split(":", 1)[1]
        ok = "@" in addr if scheme == "mailto" else bool(addr)
        link.status = "OK" if ok else "BROKEN"
        link.detail = f"{scheme} link" + ("" if ok else " looks malformed")
        return "skip"
    if scheme:                              # ftp:, data:, javascript:, …
        link.status, link.detail = "SKIPPED", f"scheme {scheme}: not checked"
        return "skip"
    return "local"


def collect_files(paths) -> list:
    files = []
    for p in paths:
        if os.path.isfile(p):
            files.append(p)
        elif os.path.isdir(p):
            for root, dirs, names in os.walk(p):
                dirs[:] = [d for d in dirs if d not in SKIP_DIRS
                           and not d.startswith(".")]
                for name in sorted(names):
                    if name.lower().endswith(MD_SUFFIXES):
                        files.append(os.path.join(root, name))
        else:
            raise FileNotFoundError(p)
    return files


def run(paths, offline=False, timeout=10.0, jobs=8, ignore=(),
        check_anchors=True) -> Report:
    report = Report()
    remote = []
    for path in collect_files(paths):
        with open(path, encoding="utf-8", errors="replace") as fh:
            links = extract_links(path, fh.read())
        for link in links:
            if any(fnmatch.fnmatch(link.target, pat) for pat in ignore):
                link.status, link.detail = "SKIPPED", "matches --ignore pattern"
            else:
                kind = classify(link, offline, check_anchors)
                if kind == "local":
                    check_local(link, check_anchors)
                elif kind == "remote":
                    remote.append(link)
            report.links.append(link)
    if remote:
        # one request per unique URL, result shared by every occurrence
        by_url = {}
        for link in remote:
            by_url.setdefault(link.target, []).append(link)
        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
            futures = {}
            for url, group in by_url.items():
                probe = Link(source=group[0].source, line=group[0].line, target=url)
                futures[pool.submit(check_remote, probe, timeout)] = (probe, group)
            for fut in concurrent.futures.as_completed(futures):
                probe, group = futures[fut]
                fut.result()
                for link in group:
                    link.status, link.detail = probe.status, probe.detail
    return report


COLORS = {"OK": "\033[32m", "BROKEN": "\033[31m", "WARN": "\033[33m",
          "SKIPPED": "\033[90m"}


def print_report(report: Report, quiet: bool, color: bool) -> None:
    def tag(status):
        return f"{COLORS[status]}{status:<7}\033[0m" if color else f"{status:<7}"

    current = None
    for link in report.links:
        if quiet and link.status in ("OK", "SKIPPED"):
            continue
        if link.source != current:
            current = link.source
            print(f"\n{current}")
        print(f"  {tag(link.status)} line {link.line:<5} {link.target}"
              + (f"  ({link.detail})" if link.detail else ""))
    counts = {s: sum(1 for l in report.links if l.status == s)
              for s in ("OK", "BROKEN", "WARN", "SKIPPED")}
    print(f"\n{len(report.links)} links: {counts['OK']} ok, "
          f"{counts['BROKEN']} broken, {counts['WARN']} warn, "
          f"{counts['SKIPPED']} skipped")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="md-link-check",
        description="Find dead links in Markdown files (local files, "
                    "anchors and remote URLs).")
    ap.add_argument("paths", nargs="+", help="Markdown files or directories")
    ap.add_argument("--offline", action="store_true",
                    help="only check local files/anchors, skip http(s) URLs")
    ap.add_argument("--no-anchors", action="store_true",
                    help="do not verify #heading anchors")
    ap.add_argument("--timeout", type=float, default=10.0,
                    help="per-URL timeout in seconds (default 10)")
    ap.add_argument("--jobs", type=int, default=8,
                    help="parallel remote checks (default 8)")
    ap.add_argument("--ignore", action="append", default=[], metavar="GLOB",
                    help="skip targets matching this glob (repeatable)")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    ap.add_argument("--quiet", action="store_true",
                    help="only print broken/warn links and the summary")
    ap.add_argument("--fail-on-warn", action="store_true",
                    help="exit 1 also when WARN links exist")
    ap.add_argument("--version", action="version", version=f"%(prog)s {VERSION}")
    args = ap.parse_args(argv)

    try:
        report = run(args.paths, offline=args.offline, timeout=args.timeout,
                     jobs=args.jobs, ignore=args.ignore,
                     check_anchors=not args.no_anchors)
    except FileNotFoundError as e:
        print(f"error: no such file or directory: {e}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps({
            "links": [vars(l) for l in report.links],
            "summary": {s: sum(1 for l in report.links if l.status == s)
                        for s in ("OK", "BROKEN", "WARN", "SKIPPED")},
        }, ensure_ascii=False, indent=2))
    else:
        print_report(report, quiet=args.quiet, color=sys.stdout.isatty())

    if report.broken or (args.fail_on_warn and report.warned):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
