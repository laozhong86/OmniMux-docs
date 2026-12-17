#!/usr/bin/env python3
"""Unit tests for scripts/check-public-boundary.py using synthetic non-secret fixtures."""

from __future__ import annotations

import importlib.util
import subprocess
import tempfile
import unittest
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parent / "check-public-boundary.py"
SPEC = importlib.util.spec_from_file_location("check_public_boundary", MODULE_PATH)
assert SPEC and SPEC.loader
BOUNDARY = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(BOUNDARY)


class PublicBoundaryTests(unittest.TestCase):
    def test_clean_docs_and_pr_body_pass(self) -> None:
        self.assertEqual(
            BOUNDARY.inspect_text_content(
                "en/api-reference/video-series/models/demo.mdx",
                "Use `https://api.omnimux.ai/v1/video/generations` with supported URLs.",
            ),
            [],
        )
        self.assertEqual(
            BOUNDARY.inspect_text_content(
                "PR_BODY",
                "Sync bilingual zh/en documentation and verified with check-i18n.py.",
                is_pr_body=True,
            ),
            [],
        )

    def test_blocks_forbidden_filenames(self) -> None:
        for bad in ("OPS.md", ".env", ".env.production", ".npmrc", "certs/dev.p8", "certs/app.p12"):
            hits = BOUNDARY.inspect_text_content(bad, "content")
            self.assertTrue(hits, f"expected {bad} to fail")

    def test_blocks_private_repo_and_infra_refs(self) -> None:
        for snippet in (
            "Checked against " + "omnimux" + "-ops gate.",
            "See https://github.com/laozhong86/" + "OmniMux/issues/1",
            "Host at /data/opt/" + "geminix",
            "Record railway-" + "verify=" + ("a" * 64),
        ):
            hits = BOUNDARY.inspect_text_content("README.md", snippet)
            self.assertTrue(hits, f"expected failure for {snippet}")

    def test_blocks_real_home_paths_while_allowing_synthetic_placeholders(self) -> None:
        host_home = "/" + "Users/" + "operator1/project/.agent-reports/out.md"
        self.assertTrue(BOUNDARY.inspect_text_content("drafts/test.json", host_home))

        placeholder = "/" + "Users/" + "example/project/guide.md"
        self.assertEqual(BOUNDARY.inspect_text_content("en/quickstart.mdx", placeholder), [])

    def test_blocks_apple_signing_identity_and_production_keychain(self) -> None:
        signing = "Developer ID " + "Application: Sample Developer (ABC1234567)"
        self.assertTrue(BOUNDARY.inspect_text_content("AGENTS.md", signing))

        kc = "service " + "omnimux/" + "production/admin_password"
        self.assertTrue(BOUNDARY.inspect_text_content("AGENTS.md", kc))

    def test_blocks_margin_cost_channel_and_reseller_in_pr_and_api_docs(self) -> None:
        self.assertTrue(
            BOUNDARY.inspect_text_content(
                "PR_BODY",
                "Updated with 30% approved " + "margin pricing and " + "omnimux-ops.",
                is_pr_body=True,
            )
        )
        self.assertTrue(
            BOUNDARY.inspect_text_content(
                "PR_BODY",
                "Enable channel " + "social-data-" + "tikhub with $0.01/call upstream cost.",
                is_pr_body=True,
            )
        )
        self.assertTrue(
            BOUNDARY.inspect_text_content(
                "en/api-reference/video-series/models/sample.mdx",
                "Requires public https:// on " + "APIMart routes.",
            )
        )
        # Historical changelog record keeps dated factual text without tripping API-reference rule
        self.assertEqual(
            BOUNDARY.inspect_text_content(
                "data/changelog/entries/2026-09-10.json",
                '"title": "Evolink-compatible file upload API released"',
            ),
            [],
        )

    def test_staged_mode_inspects_git_index(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            subprocess.run(["git", "init"], cwd=repo, check=True, stdout=subprocess.DEVNULL)
            bad = repo / "OPS.md"
            bad.write_text("# internal\n", encoding="utf-8")
            subprocess.run(["git", "add", "OPS.md"], cwd=repo, check=True)
            findings = BOUNDARY.scan_repo(repo, staged=True)
            self.assertTrue(any("OPS.md" in f for f in findings))


if __name__ == "__main__":
    unittest.main()
