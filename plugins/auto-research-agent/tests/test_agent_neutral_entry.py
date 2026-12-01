"""Agent-neutral operator entry: manifests, skills, guide and offline smoke runs.

No model, network or credential is used. Every command below is an offline
Harness command run in a subprocess, the way a non-Codex operator would run it.
"""

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
PLUGIN_ROOT = HERE.parent
REPO_ROOT = PLUGIN_ROOT.parents[1]
CLI_ROOT = PLUGIN_ROOT / "cli"
sys.path[:0] = [str(HERE), str(CLI_ROOT)]
# ruff: noqa: E402 -- reuse the repository's synthetic fixtures.
from stage2_fixture_helpers import write_stage2_fixture
from test_research_brief import brief, search_request
from test_stage1_coverage import proposal
from test_stage2_checker import assessment

CLAUDE_MANIFEST = PLUGIN_ROOT / ".claude-plugin/plugin.json"
CODEX_MANIFEST = PLUGIN_ROOT / "plugin.json"
MARKETPLACE = REPO_ROOT / ".claude-plugin/marketplace.json"
GUIDE = PLUGIN_ROOT / "references/operator-guide.md"
DESIGN = PLUGIN_ROOT / "references/agent-neutral-design.md"
README = PLUGIN_ROOT / "README.md"
SKILLS = PLUGIN_ROOT / "skills"
LOCAL_PATH = re.compile(r"\b[A-Za-z]:[\\/]|/Users/|/home/")


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def normalized(path):
    return " ".join(Path(path).read_text(encoding="utf-8").split())


def frontmatter(path):
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    assert lines[0] == "---", path
    end = lines.index("---", 1)
    fields = {}
    for line in lines[1:end]:
        key, _, value = line.partition(":")
        fields[key.strip()] = value.strip()
    return fields


def cli_packages():
    return sorted(path.parent.name for path in CLI_ROOT.glob("*/__main__.py"))


def run_tool(package, *args, cwd=None):
    environment = dict(
        os.environ, PYTHONPATH=str(CLI_ROOT), PYTHONDONTWRITEBYTECODE="1"
    )
    return subprocess.run(
        [sys.executable, "-m", package, *args],
        cwd=cwd,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=300,
    )


def run_json(test, expected_code, package, *args, stream="stdout"):
    result = run_tool(package, *args)
    test.assertEqual(
        result.returncode,
        expected_code,
        f"{package} {args}: {result.stdout[-500:]} {result.stderr[-500:]}",
    )
    text = getattr(result, stream).strip()
    return json.loads(text) if text else None


class ClaudeCodeManifestTests(unittest.TestCase):
    def test_plugin_manifest_matches_codex_manifest(self):
        claude = read_json(CLAUDE_MANIFEST)
        codex = read_json(CODEX_MANIFEST)
        self.assertTrue(claude["name"])
        for field in ("name", "version", "description", "repository", "license"):
            with self.subTest(field=field):
                self.assertEqual(claude[field], codex[field])

    def test_marketplace_points_at_a_loadable_plugin_directory(self):
        market = read_json(MARKETPLACE)
        self.assertTrue(market["name"])
        self.assertEqual(market["owner"], {"name": "WenyuChiou"})
        self.assertIsInstance(market["plugins"], list)
        self.assertTrue(market["plugins"])
        codex_name = read_json(CODEX_MANIFEST)["name"]
        for entry in market["plugins"]:
            with self.subTest(plugin=entry["name"]):
                self.assertEqual(entry["name"], codex_name)
                source = entry["source"]
                self.assertIsInstance(source, str)
                self.assertTrue(source.startswith("./"), source)
                self.assertNotIn("..", Path(source).parts)
                root = (MARKETPLACE.parent.parent / source).resolve()
                self.assertEqual(root, PLUGIN_ROOT.resolve())
                self.assertTrue((root / ".claude-plugin/plugin.json").is_file())
                self.assertTrue((root / "skills").is_dir())
                self.assertEqual(
                    read_json(root / ".claude-plugin/plugin.json")["name"],
                    entry["name"],
                )
                self.assertTrue(entry["description"])

    def test_codex_marketplace_and_manifest_are_untouched_in_name(self):
        codex = json.loads(
            (REPO_ROOT / ".agents/plugins/marketplace.json").read_text(encoding="utf-8")
        )
        self.assertEqual(
            [entry["name"] for entry in codex["plugins"]],
            [read_json(CLAUDE_MANIFEST)["name"]],
        )

    def test_every_skill_folder_has_named_and_described_skill(self):
        folders = sorted(path for path in SKILLS.iterdir() if path.is_dir())
        self.assertTrue(folders)
        for folder in folders:
            with self.subTest(skill=folder.name):
                skill = folder / "SKILL.md"
                self.assertTrue(skill.is_file())
                fields = frontmatter(skill)
                self.assertEqual(fields["name"], folder.name)
                self.assertTrue(fields["description"])

    def test_new_files_are_lf_and_carry_no_local_paths(self):
        for path in (
            CLAUDE_MANIFEST,
            MARKETPLACE,
            GUIDE,
            DESIGN,
            *SKILLS.glob("*/SKILL.md"),
            README,
        ):
            with self.subTest(path=path.name):
                raw = path.read_bytes()
                self.assertNotIn(b"\r", raw)
                if path in {CLAUDE_MANIFEST, MARKETPLACE, GUIDE, DESIGN}:
                    self.assertIsNone(LOCAL_PATH.search(raw.decode("utf-8")))


class GuideBoundaryTests(unittest.TestCase):
    def test_guide_states_evidence_and_human_input_boundaries(self):
        text = normalized(GUIDE)
        for sentence in (
            "not eligible for formal A/B",
            "offline registration-level evidence",
            "Harness effectiveness for non-Codex operators is Unknown",
            "must not hand-write Codex-shaped log lines",
            "ProjectHost submission",
            "codex-exec-json-v1",
            "execution_authorized=false",
            "Never invent a user answer",
            "Install the lock before the first command",
            "only `stage1_operator` answers `--help` on a bare Python",
        ):
            with self.subTest(sentence=sentence):
                self.assertIn(sentence, text)
        for label in ("any agent", "Codex runtime only", "needs network"):
            with self.subTest(label=label):
                self.assertIn(label, text)

    def test_guide_lists_codex_only_capabilities_and_install_routes(self):
        text = normalized(GUIDE)
        for name in (
            "research_workspace_native",
            "stage2_live",
            "stage1_ab",
            "stage1_eval",
            "stage2_eval",
            "NativePlanner",
            "claude --plugin-dir",
            "/plugin marketplace add",
            "/auto-research-agent:stage1-literature",
            ".agents/skills/",
            "Not tested on these agents",
        ):
            with self.subTest(name=name):
                self.assertIn(name, text)

    def test_guide_and_design_links_resolve(self):
        for source in (GUIDE, DESIGN, README):
            text = source.read_text(encoding="utf-8")
            for link in re.findall(r"\]\(([^)#]+)(?:#[^)]*)?\)", text):
                if "://" in link:
                    continue
                with self.subTest(source=source.name, link=link):
                    self.assertTrue((source.parent / link).resolve().exists())

    def test_design_summary_is_short_and_dated(self):
        text = DESIGN.read_text(encoding="utf-8")
        self.assertLessEqual(len(text.splitlines()), 150)
        self.assertIn("2026-11-30", text)
        self.assertIn("is Unknown", normalized(DESIGN))

    def test_skills_gain_a_conditional_section_without_losing_codex_text(self):
        for folder in ("stage1-literature", "stage2-directions"):
            with self.subTest(skill=folder):
                skill = SKILLS / folder / "SKILL.md"
                text = skill.read_text(encoding="utf-8")
                self.assertEqual(text.count("## Hosts other than Codex"), 1)
                self.assertIn("references/operator-guide.md", text)
                self.assertIn("not eligible for formal A/B", normalized(skill))
                self.assertIn("Codex", text.split("## Hosts other than Codex")[0])
                self.assertEqual(frontmatter(skill)["name"], folder)

    def test_readme_links_the_guide_and_states_the_limit(self):
        text = normalized(README)
        self.assertIn("[operator guide](references/operator-guide.md)", text)
        self.assertIn("claude --plugin-dir plugins/auto-research-agent", text)
        self.assertIn("is Unknown", text)


class OfflineCommandSmokeTests(unittest.TestCase):
    """Every command package answers --help and is documented."""

    @classmethod
    def setUpClass(cls):
        cls.packages = cli_packages()
        cls.help = {name: run_tool(name, "--help") for name in cls.packages}
        cls.guide = GUIDE.read_text(encoding="utf-8")

    def test_package_inventory_is_not_empty(self):
        self.assertGreaterEqual(len(self.packages), 17)

    def test_every_package_answers_help_with_exit_zero(self):
        for name in self.packages:
            with self.subTest(package=name):
                result = self.help[name]
                self.assertEqual(result.returncode, 0, result.stderr[-500:])
                self.assertIn("usage:", result.stdout)

    def test_guide_mentions_every_package(self):
        for name in self.packages:
            with self.subTest(package=name):
                self.assertIn(f"`{name}`", self.guide)

    def test_guide_subcommands_exist_in_help(self):
        rows = [
            [cell.strip() for cell in line.strip().strip("|").split(" | ")]
            for line in self.guide.splitlines()
            if re.match(r"\| `[a-z0-9_]+` \|", line)
        ]
        rows = [row for row in rows if len(row) == 5]
        self.assertEqual({row[0].strip("`") for row in rows}, set(self.packages))
        for row in rows:
            package = row[0].strip("`")
            for token in re.findall(r"`([a-z0-9][a-z0-9-]*)`", row[2]):
                with self.subTest(package=package, subcommand=token):
                    pattern = rf"(?<![\w-]){re.escape(token)}(?![\w-])"
                    self.assertRegex(self.help[package].stdout, pattern)


class OfflineChainTests(unittest.TestCase):
    """Real offline commands on small synthetic inputs, as the guide documents."""

    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory()
        self.addCleanup(self.scratch.cleanup)
        # Several tools refuse linked paths; macOS temp lives under a /var symlink.
        self.root = Path(os.path.realpath(self.scratch.name))

    def write(self, name, value):
        path = self.root / name
        path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
        return path

    def test_stage1_ledger_then_export_run_offline(self):
        run = self.root / "run"
        created = run_json(
            self,
            0,
            "stage1_ledger",
            "--run",
            str(run),
            "init",
            "--run-id",
            "smoke-run",
            "--objective",
            "Synthetic question",
        )
        self.assertEqual(created["mode"], "offline-import")
        self.assertIsNone(created["research_hub_pin"])
        checked = run_json(self, 0, "stage1_ledger", "--run", str(run), "validate")
        self.assertTrue(checked["valid"])
        self.assertEqual(checked["scientific_truth"], "not-evaluated")
        gate = run_json(self, 0, "stage1_ledger", "--run", str(run), "gate")
        self.assertEqual(gate["gate"]["outcome"], "review-required")
        self.assertEqual(gate["next_allowed_action"], "continue")
        run_json(self, 0, "stage1_ledger", "--run", str(run), "checkpoint")
        replay = run_json(
            self, 0, "stage1_ledger", "--run", str(run), "replay-artifacts"
        )
        self.assertTrue(replay["artifact_valid"])
        self.assertEqual(replay["runtime_attestation"], "not-rechecked")
        exported = self.root / "export"
        made = run_json(
            self,
            0,
            "stage1_export",
            "create",
            "--run",
            str(run),
            "--output",
            str(exported),
        )
        self.assertTrue(made["valid"])
        self.assertEqual(made["evaluation_status"], "not-scored")
        replayed = run_json(self, 0, "stage1_export", "replay-artifacts", str(exported))
        self.assertTrue(replayed["artifact_valid"])
        self.assertEqual(replayed["runtime_attestation"], "not-rechecked")
        again = run_json(self, 0, "stage1_ab", "validate-ledger-export", str(exported))
        self.assertTrue(again["valid"])

    def test_stage1_ledger_failure_is_json_with_exit_one(self):
        missing = self.root / "missing-run"
        report = run_json(self, 1, "stage1_ledger", "--run", str(missing), "validate")
        self.assertFalse(report["valid"])
        self.assertTrue(report["errors"])

    def test_stage1_brief_records_validates_and_compiles_a_plan(self):
        request = self.write("brief-request.json", brief("unrestricted"))
        search = self.write("search-request.json", search_request())
        saved = self.root / "brief-v1.json"
        recorded = run_json(self, 0, "stage1_brief", "record", str(request), str(saved))
        self.assertTrue(recorded["valid"])
        confirmed = run_json(
            self, 0, "stage1_brief", "validate", str(saved), "--confirmed"
        )
        self.assertTrue(confirmed["necessary_clarification_complete"])
        plan = self.root / "plan-v1"
        compiled = run_json(
            self,
            0,
            "stage1_brief",
            "compile",
            str(saved),
            str(search),
            str(plan),
            "--as-of",
            "2026-09-26",
            "--actor",
            "researcher",
        )
        self.assertEqual(compiled["execution_status"], "not-executed")
        bound = run_json(
            self, 0, "stage1_brief", "validate-plan", str(plan), str(saved)
        )
        self.assertTrue(bound["valid"])

    def test_stage1_brief_error_is_json_on_stdout_with_exit_one(self):
        report = run_json(
            self, 1, "stage1_brief", "validate", str(self.root / "absent.json")
        )
        self.assertFalse(report["valid"])
        self.assertIn("error", report)

    def test_stage1_coverage_freezes_a_plan_without_executing_it(self):
        source = self.write("coverage-input.json", proposal())
        plan = self.root / "coverage-plan"
        compiled = run_json(
            self,
            0,
            "stage1_coverage",
            "compile",
            "--input",
            str(source),
            "--output",
            str(plan),
            "--as-of",
            "2026-09-26",
            "--actor",
            "researcher",
        )
        self.assertTrue(compiled["artifacts"])
        checked = run_json(self, 0, "stage1_coverage", "validate", str(plan))
        self.assertTrue(checked["valid"])
        self.assertEqual(checked["execution_status"], "not-executed")

    def test_stage2_direct_request_then_workflow_init_and_inspect(self):
        request = self.root / "request.txt"
        request.write_bytes(b"Synthetic question about household energy habits.")
        digest = hashlib.sha256(request.read_bytes()).hexdigest()
        seed = self.root / "seed"
        prepared = run_json(
            self,
            0,
            "stage2_ideation",
            "direct-request",
            "--request",
            str(request),
            "--expected-request-sha256",
            digest,
            "--output",
            str(seed),
        )
        self.assertFalse(prepared["stage1_lineage"])
        self.assertFalse(prepared["user_selection_recorded"])
        self.assertFalse(prepared["stage3_authorized"])
        settings = self.write("settings.json", {})
        policy = self.write("policy.json", {})
        workflow = self.root / "workflow"
        started = run_json(
            self,
            0,
            "stage2_workflow",
            "init",
            "--packet",
            str(seed / "packet.json"),
            "--source-root",
            str(seed),
            "--output",
            str(workflow),
            "--settings",
            str(settings),
            "--policy-ref",
            str(policy),
            "--expected-packet-sha256",
            prepared["packet_sha256"],
        )
        self.assertEqual(started["kind"], "Stage2WorkflowRun")
        state = run_json(self, 0, "stage2_workflow", "inspect", "--run", str(workflow))
        self.assertEqual(state["snapshot_count"], 1)
        self.assertEqual(state["action_ids"], [])

    def test_stage2_errors_are_text_on_stderr_with_exit_two(self):
        result = run_tool(
            "stage2_workflow", "inspect", "--run", str(self.root / "absent-run")
        )
        self.assertEqual(result.returncode, 2)
        self.assertTrue(result.stderr.startswith("stage2-workflow:"))
        result = run_tool("stage2_check", "export", "--run", str(self.root / "absent"))
        self.assertEqual(result.returncode, 2)
        self.assertTrue(result.stderr.startswith("stage2-check:"))

    def test_stage2_check_then_stage3_legacy_mapping_stays_unauthorized(self):
        sources = self.root / "sources"
        packet = write_stage2_fixture(sources, candidate_count=1)
        packet["unresolved"] = []
        packet_path = self.write("packet.json", packet)
        run = self.root / "check-run"
        run_json(
            self,
            0,
            "stage2_check",
            "init",
            "--packet",
            str(packet_path),
            "--source-root",
            str(sources),
            "--output",
            str(run),
        )
        applied = run_json(
            self,
            0,
            "stage2_check",
            "apply",
            "--run",
            str(run),
            "--assessment",
            str(self.write("assessment.json", assessment(packet))),
        )
        self.assertEqual(applied["kind"], "Stage2CheckEvent")
        exported = run_json(self, 0, "stage2_check", "export", "--run", str(run))
        self.assertEqual(exported["action_record_status"], "complete")
        digest = hashlib.sha256(packet_path.read_bytes()).hexdigest()
        mapping = self.root / "legacy-mapping"
        made = run_json(
            self,
            0,
            "stage3_plan",
            "prepare-legacy-mapping",
            "--packet",
            str(packet_path),
            "--source-root",
            str(sources),
            "--expected-packet-sha256",
            digest,
            "--output",
            str(mapping),
        )
        self.assertFalse(made["manifest"]["execution_authorized"])
        self.assertEqual(made["manifest"]["origin"], "legacy-manual-v1")
        inspected = run_json(
            self,
            0,
            "stage3_plan",
            "inspect-legacy-mapping",
            "--package",
            str(mapping),
            "--expected-manifest-sha256",
            made["manifest"]["manifest_sha256"],
        )
        self.assertFalse(inspected["manifest"]["execution_authorized"])

    def test_stage3_failure_is_json_on_stderr_with_exit_one(self):
        failure = run_json(
            self,
            1,
            "stage3_plan",
            "inspect",
            "--package",
            str(self.root / "absent-package"),
            "--expected-manifest-sha256",
            "0" * 64,
            stream="stderr",
        )
        self.assertEqual(failure["status"], "failed")
        self.assertIs(failure["execution_authorized"], False)


if __name__ == "__main__":
    unittest.main()
