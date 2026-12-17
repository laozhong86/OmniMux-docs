#!/usr/bin/env python3
"""Public-repository boundary gate for OmniMux-docs.

Enforces public-repo hygiene across:
  1. All tracked files (`git ls-files`) by default.
  2. Staged additions/modifications (`--staged`) for `.githooks/pre-commit`.
  3. Pull Request descriptions (`--pr-body-file <path|->`) for CI.

Rules use structural patterns (never embedding real secrets/Team IDs) and block:
  - Forbidden private/secret files (OPS.md, .env*, .npmrc, *.pem/*.key/*.p8/*.p12)
  - Private ops repository references & internal infra paths
  - Real operator local home paths (while allowing synthetic placeholder users)
  - Hardcoded Apple Developer signing identities / 10-char Team IDs
  - Production Keychain service names & Railway verification records
  - Commercial margin / upstream cost terms & internal channel numbers
  - Reseller/upstream supplier names in customer API docs & PR bodies
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

SELF_EXEMPT_FILES = {
    "scripts/check-public-boundary.py",
    "scripts/test_public_boundary.py",
}

FORBIDDEN_FILENAMES_RE = re.compile(
    r"(?:^|/)(?:OPS\.md|\.npmrc|\.env(?!\.example$)(?:\..*)?)$|\.(?:pem|key|p8|p12|mobileprovision)$",
    re.I,
)

PRIVATE_REPO_INFRA_RE = re.compile(
    r"omnimux-ops"
    r"|laozhong86/(?:OmniMux(?!-docs)|omnimux-ops|omnimux-blog|omnimux-inspiration|omnimux-x-tweet-writer)"
    r"|/data/opt/geminix"
    r"|geminix-origin"
    r"|/Volumes/home/opc-cold"
    r"|NAS-home"
    r"|railway-verify=[0-9a-f]{32,}"
    r"|[a-z0-9-]+\.up\.railway\.app",
    re.I,
)

HOME_PATH_RE = re.compile(
    r"(?<![\w./\\-])(?:file://)?(?:/(?:Users|home)/|[A-Za-z]:[\\/]+Users[\\/]+)([A-Za-z0-9_][\w.@%+\-]*)(?=[\\/'\"\s)]|$)",
)
SYNTHETIC_HOME_USERS = frozenset(
    {
        "alice",
        "demo",
        "dev",
        "dsh",
        "example",
        "local",
        "me",
        "omnimux",
        "someone",
        "test",
        "tester",
        "user",
        "yourusername",
        "zhang",
    }
)

APPLE_SIGNING_RE = re.compile(
    r"Developer ID Application:\s*[^\n\"']*?\([A-Z0-9]{10}\)"
    r"|CSC_NAME\s*[:=]\s*['\"][^$'\"]+\([A-Z0-9]{10}\)"
)

KEYCHAIN_SERVICE_RE = re.compile(
    r"omnimux/production/[A-Za-z0-9_.-]+"
    r"|cloudflare/omnimux-[A-Za-z0-9_.-]+"
    r"|omnimux-cloudflare-purge"
)

COMMERCIAL_COST_RE = re.compile(
    r"\b\d+%\s*(?:approved\s+)?margin\b"
    r"|margin\s+pricing"
    r"|毛利率?\s*[:：]?\s*\d+%"
    r"|上游(?:参考)?成本"
    r"|采购底价"
    r"|渠道(?:成本|底价)"
    r"|scripts/ops/(?:pricing-ledger|config-baseline|model-audit-ledger)"
    r"|(?<![A-Za-z0-9_.-])\.agent-reports/",
    re.I,
)

INTERNAL_CHANNEL_RE = re.compile(
    r"渠道\s*\d+|\bchannel[_-]?id\s*[:=]\s*\d+|social-data-tikhub",
    re.I,
)

RESELLER_RE = re.compile(
    r"\b(?:pidoi|weijinapi|weijin|apikeyfun|evolink|apimart|goeasyapi|runninghub|tikhub|geelark|tokens-flow|muse2api)\b",
    re.I,
)


def _git(root: Path, args: list[str]) -> str:
    proc = subprocess.run(
        ["git", "--no-optional-locks", *args],
        cwd=str(root),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=True,
    )
    return proc.stdout


def _find_home_violations(text: str) -> list[str]:
    hits: list[str] = []
    for match in HOME_PATH_RE.finditer(text):
        user = match.group(1).lower()
        if user in SYNTHETIC_HOME_USERS:
            continue
        hits.append(match.group(0))
    return hits


def inspect_text_content(
    rel_path: str,
    text: str,
    *,
    is_pr_body: bool = False,
) -> list[str]:
    """Return list of human-readable public-boundary violation strings."""
    if not is_pr_body and rel_path in SELF_EXEMPT_FILES:
        return []

    findings: list[str] = []
    label = "PR body" if is_pr_body else rel_path

    if not is_pr_body and FORBIDDEN_FILENAMES_RE.search(rel_path):
        findings.append(f"{label}: forbidden private/secret filename")

    for lineno, line in enumerate(text.splitlines(), start=1):
        loc = label if is_pr_body else f"{label}:{lineno}"

        if m := PRIVATE_REPO_INFRA_RE.search(line):
            findings.append(f"{loc}: private ops/infra reference ({m.group(0)})")

        for home_hit in _find_home_violations(line):
            findings.append(f"{loc}: local operator home path ({home_hit})")

        if APPLE_SIGNING_RE.search(line):
            findings.append(f"{loc}: hardcoded Apple Developer signing identity / Team ID")

        if m := KEYCHAIN_SERVICE_RE.search(line):
            findings.append(f"{loc}: production Keychain service name ({m.group(0)})")

        check_cost_surface = (
            is_pr_body
            or rel_path.startswith(("en/", "zh/", "drafts/", "openapi/"))
            or rel_path in ("AGENTS.md", "README.md", "docs.json")
        )
        if check_cost_surface:
            if m := COMMERCIAL_COST_RE.search(line):
                findings.append(f"{loc}: internal ops/margin/cost term ({m.group(0)})")
            if m := INTERNAL_CHANNEL_RE.search(line):
                findings.append(f"{loc}: internal channel identifier ({m.group(0)})")

        check_reseller_surface = is_pr_body or rel_path.startswith(
            ("en/api-reference/", "zh/api-reference/")
        )
        if check_reseller_surface:
            if m := RESELLER_RE.search(line):
                findings.append(f"{loc}: upstream reseller term in customer-facing surface ({m.group(0)})")

    return findings


def scan_repo(root: Path, *, staged: bool = False) -> list[str]:
    if staged:
        names_raw = _git(root, ["diff", "--cached", "--diff-filter=ACMR", "--name-only", "-z"])
        files = [f for f in names_raw.split("\0") if f]
    else:
        names_raw = _git(root, ["ls-files", "-z"])
        files = [f for f in names_raw.split("\0") if f]

    findings: list[str] = []
    for rel_path in files:
        if staged:
            proc = subprocess.run(
                ["git", "--no-optional-locks", "cat-file", "blob", f":{rel_path}"],
                cwd=str(root),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            if proc.returncode != 0:
                continue
            raw = proc.stdout
        else:
            full = root / rel_path
            if not full.is_file() or full.is_symlink():
                continue
            raw = full.read_bytes()

        if b"\x00" in raw[:4096]:
            if FORBIDDEN_FILENAMES_RE.search(rel_path):
                findings.append(f"{rel_path}: forbidden private/secret binary filename")
            continue

        text = raw.decode("utf-8", errors="replace")
        findings.extend(inspect_text_content(rel_path, text, is_pr_body=False))

    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check OmniMux-docs public repository boundaries.")
    parser.add_argument("--staged", action="store_true", help="Scan staged Git index entries only")
    parser.add_argument("--pr-body-file", help="Validate PR body text from file or '-' for stdin")
    parser.add_argument("--root", default=None, help="Repository root directory")
    args = parser.parse_args(argv)

    if args.pr_body_file:
        if args.pr_body_file == "-":
            body = sys.stdin.read()
        else:
            body = Path(args.pr_body_file).read_text(encoding="utf-8")
        findings = inspect_text_content("PR_BODY", body, is_pr_body=True)
    else:
        root = Path(args.root).resolve() if args.root else Path(__file__).resolve().parents[1]
        findings = scan_repo(root, staged=args.staged)

    if findings:
        print("check-public-boundary: FAIL", file=sys.stderr)
        for item in findings:
            print(f"  - {item}", file=sys.stderr)
        return 1

    mode = "pr-body" if args.pr_body_file else ("staged" if args.staged else "tracked")
    print(f"check-public-boundary: OK ({mode})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
