"""Synthetic coverage plan checks; no benchmark or network inputs."""

from copy import deepcopy
from pathlib import Path
import json
import subprocess
import sys
import tempfile
import unittest

PLUGIN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN / "cli"))
# ruff: noqa: E402 -- load the repository CLI without installing it.
from stage1_coverage.plan import (
    schema_validator,
    compile_plan,
    validate_bundle,
    validate_proposal,
)
from stage1_ledger.journal import canonical, digest


def proposal():
    return dict(
        plan_id="synthetic-coverage",
        topic="Synthetic household research question",
        decomposition=dict(
            population="synthetic households",
            phenomenon="synthetic outcomes",
            method="synthetic method",
            validation="synthetic checks",
        ),
        inclusion_criteria=["addresses a declared cluster"],
        exclusion_criteria=["has no traceable source"],
        concepts=[
            dict(
                concept_id="households",
                terms=["synthetic households", "synthetic homes"],
            ),
            dict(concept_id="outcomes", terms=["synthetic outcomes"]),
        ],
        clusters=[
            dict(
                cluster_id=f"cluster-{i}",
                label=f"Synthetic cluster {i}",
                question=f"Synthetic subquestion {i}",
                min_included_works=1,
                query_families=[
                    dict(
                        family_id=f"family-{i}",
                        concept_ids=["households", "outcomes"],
                        adversarial_queries=[f"synthetic contrary evidence {i}"],
                    )
                ],
            )
            for i in range(1, 5)
        ],
        stop_policy=dict(
            max_rounds=3,
            consecutive_zero_yield_rounds=2,
            closest_min_verified=1,
            require_references=True,
            require_cited_by=True,
        ),
    )


AGING_RUBRIC = PLUGIN / "evals/rubrics/aging-bidirectional-rubric.v1.json"
AGING_ROLES = {
    "aging-consumption": "aging, life cycle, retirement, and household-consumption mechanisms",
    "population-transitions": "population synthesis, reweighting, and dynamic demographic transitions",
    "economic-models": "household decision, microsimulation, ABM, and macroeconomic models",
    "llm-behavior": "LLM consumer or household agents and behavioral fidelity",
    "bidirectional-feedback": "bidirectional market, environment, social interaction, and multi-period feedback",
    "independent-validation": "calibration, independent validation, uncertainty, and claim limitations",
}


def aging_case_proposal():
    value = proposal()
    value["plan_id"] = "synthetic-aging-bidirectional"
    value["topic"] = "Synthetic aging and household-agent research question"
    value["concepts"] = [
        dict(concept_id=role_id, terms=[role_name])
        for role_id, role_name in AGING_ROLES.items()
    ]
    value["clusters"] = [
        dict(
            cluster_id=role_id,
            label=role_name,
            question=f"What evidence addresses {role_name}?",
            min_included_works=1,
            query_families=[
                dict(
                    family_id=f"{role_id}-family",
                    concept_ids=[role_id],
                    adversarial_queries=[f"limitations of {role_name}"],
                )
            ],
        )
        for role_id, role_name in AGING_ROLES.items()
    ]
    return value


class CoveragePlanTests(unittest.TestCase):
    def test_aging_rubric_six_named_roles_each_have_one_query_family(self):
        value = aging_case_proposal()
        skill = (PLUGIN / "skills/stage1-literature/SKILL.md").read_text(
            encoding="utf-8"
        )
        self.assertIn("aging-bidirectional-rubric-v1", skill)
        self.assertIn("Map every one of its six roles", skill)
        rubric = json.loads(AGING_RUBRIC.read_text(encoding="utf-8"))
        expected_roles = rubric["coverage_clusters"]
        self.assertEqual(rubric["rubric_version"], "aging-bidirectional-rubric-v1")
        self.assertEqual(len(expected_roles), 6)
        self.assertEqual(list(AGING_ROLES.values()), expected_roles)
        self.assertEqual(len(set(AGING_ROLES)), 6)
        self.assertEqual(len(set(AGING_ROLES.values())), 6)
        self.assertEqual(
            {cluster["cluster_id"]: cluster["label"] for cluster in value["clusters"]},
            AGING_ROLES,
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "plan"
            result = compile_plan(value, root, as_of="2026-09-20", actor="synthetic")
            plan = json.loads((root / "coverage_plan.json").read_text(encoding="utf-8"))
            queries = [
                json.loads(line)
                for line in (root / "query_plan.jsonl")
                .read_text(encoding="utf-8")
                .splitlines()
            ]
            self.assertEqual(
                result["counts"], {"clusters": 6, "families": 6, "planned_queries": 18}
            )
            self.assertEqual(
                {
                    cluster["cluster_id"]: cluster["label"]
                    for cluster in plan["proposal"]["clusters"]
                },
                AGING_ROLES,
            )
            self.assertEqual(
                {
                    cluster: {
                        query["purpose"]
                        for query in queries
                        if query["cluster_id"] == cluster
                    }
                    for cluster in {query["cluster_id"] for query in queries}
                },
                {
                    role_id: {"topical", "adversarial", "recent"}
                    for role_id in AGING_ROLES
                },
            )
            self.assertEqual(
                {query["cluster_id"]: query["family_id"] for query in queries},
                {role_id: f"{role_id}-family" for role_id in AGING_ROLES},
            )
            self.assertTrue(validate_bundle(root)["valid"])

    def test_compile_four_clusters_recent_and_adversarial_with_full_provenance(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "plan"
            result = compile_plan(
                proposal(), root, as_of="2026-09-20", actor="synthetic-planner"
            )
            plan = json.loads((root / "coverage_plan.json").read_text(encoding="utf-8"))
            queries = [
                json.loads(line)
                for line in (root / "query_plan.jsonl")
                .read_text(encoding="utf-8")
                .splitlines()
            ]
            self.assertEqual(
                plan["recent_window"], {"from_year": 2024, "through_year": 2026}
            )
            self.assertEqual(
                result["counts"], {"clusters": 4, "families": 4, "planned_queries": 12}
            )
            self.assertEqual(
                {q["purpose"] for q in queries}, {"topical", "adversarial", "recent"}
            )
            self.assertEqual(len({q["query_id"] for q in queries}), 12)
            self.assertTrue(all(q["family_id"] and q["cluster_id"] for q in queries))
            self.assertTrue(
                all(q["execution_status"] == "not-executed" for q in queries)
            )
            self.assertTrue(validate_bundle(root)["valid"])

    def test_missing_cluster_links_duplicate_ids_and_weak_stops_fail(self):
        cases = [
            lambda p: p["clusters"][0]["query_families"][0].update(
                concept_ids=["missing"]
            ),
            lambda p: p["clusters"][1].update(cluster_id="cluster-1"),
            lambda p: p["stop_policy"].update(consecutive_zero_yield_rounds=0),
            lambda p: p["stop_policy"].update(closest_min_verified=0),
            lambda p: p["clusters"][0].update(query_families=[]),
            lambda p: p["concepts"][0].update(terms=["   "]),
        ]
        for mutate in cases:
            with (
                self.subTest(mutate=mutate),
                tempfile.TemporaryDirectory() as directory,
            ):
                value = deepcopy(proposal())
                mutate(value)
                root = Path(directory) / "plan"
                with self.assertRaises(ValueError):
                    compile_plan(value, root, as_of="2026-09-20", actor="synthetic")
                self.assertFalse(root.exists())

    def test_schema_failure_lists_every_bad_id_at_once(self):
        value = deepcopy(proposal())
        value["plan_id"] = "synthetic_plan"
        value["concepts"][0]["concept_id"] = "house_holds"
        value["clusters"][1]["cluster_id"] = "cluster_two"
        value["clusters"][2]["query_families"][0]["family_id"] = "family_three"
        with self.assertRaises(ValueError) as caught:
            validate_proposal(value)
        text = str(caught.exception)
        self.assertTrue(text.startswith("coverage-schema:Proposal: "))
        for bad in ("synthetic_plan", "house_holds", "cluster_two", "family_three"):
            self.assertIn(f"'{bad}'", text)
        self.assertEqual(text.count("does not match"), 1)
        for path in (
            "[plan_id]",
            "[concepts/0/concept_id]",
            "[clusters/1/cluster_id]",
            "[clusters/2/query_families/0/family_id]",
        ):
            self.assertIn(path, text)

    def test_first_error_stays_first_and_many_long_ids_stay_bounded(self):
        value = deepcopy(proposal())
        value["plan_id"] = "p_" + "x" * 3000
        for cluster in value["clusters"]:
            cluster["cluster_id"] = cluster["cluster_id"].replace("-", "_") + "y" * 200
        for concept in value["concepts"]:
            concept["concept_id"] += "_" + "z" * 200
        natural = list(schema_validator("Proposal").iter_errors(value))
        self.assertGreaterEqual(len(natural), 7)
        with self.assertRaises(ValueError) as caught:
            validate_proposal(value)
        text = str(caught.exception)
        self.assertLessEqual(len(text), 512)
        self.assertNotIn("x" * 70, text)
        self.assertNotIn("y" * 70, text)
        self.assertIn(natural[0].message[:40], text)
        self.assertRegex(text, r"; \+\d+ more$")
        # no entry is cut in half: every entry ends with its [path]
        body = text.rsplit("; +", 1)[0]
        for entry in body[len("coverage-schema:Proposal: ") :].split("; "):
            self.assertTrue(entry.endswith("]"), entry)

    def test_short_bad_ids_list_many_entries_within_the_limit(self):
        value = deepcopy(proposal())
        value["plan_id"] = "bad_plan"
        for i, cluster in enumerate(value["clusters"], 1):
            cluster["cluster_id"] = f"bad_cluster_{i}"
            cluster["query_families"][0]["family_id"] = f"bad_family_{i}"
        with self.assertRaises(ValueError) as caught:
            validate_proposal(value)
        text = str(caught.exception)
        self.assertLessEqual(len(text), 512)
        self.assertGreaterEqual(text.count("["), 7)
        self.assertEqual(text.count("does not match"), 1)

    def test_single_schema_failure_message_is_unchanged(self):
        value = deepcopy(proposal())
        value["plan_id"] = "synthetic_plan"
        with self.assertRaises(ValueError) as caught:
            validate_proposal(value)
        self.assertEqual(
            str(caught.exception),
            "coverage-schema:Proposal: 'synthetic_plan' does not match "
            "'^[a-z][a-z0-9-]*$'",
        )

    def test_existing_bundle_and_tampered_query_are_not_silently_replaced(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "plan"
            compile_plan(proposal(), root, as_of="2026-09-20", actor="synthetic")
            with self.assertRaises(FileExistsError):
                compile_plan(proposal(), root, as_of="2026-09-20", actor="synthetic")
            path = root / "query_plan.jsonl"
            path.write_text("{}\n", encoding="utf-8")
            self.assertFalse(validate_bundle(root)["valid"])
            self.assertEqual(path.read_text(encoding="utf-8"), "{}\n")

    def test_rehashed_query_cannot_bypass_replay(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "plan"
            compile_plan(proposal(), root, as_of="2026-09-20", actor="synthetic")
            path = root / "query_plan.jsonl"
            queries = [
                json.loads(line)
                for line in path.read_text(encoding="utf-8").splitlines()
            ]
            queries[0]["execution_status"] = "success_nonempty"
            raw = b"".join(canonical(q) + b"\n" for q in queries)
            path.write_bytes(raw)
            manifest_path = root / "plan_manifest.json"
            manifest = json.loads(manifest_path.read_bytes())
            entry = manifest["artifacts"][1]
            entry["bytes"] = len(raw)
            entry["ref"].update(
                sha256=digest(raw), artifact_id="artifact-" + digest(raw)
            )
            manifest_path.write_bytes(canonical(manifest))
            report = validate_bundle(root)
            self.assertFalse(report["valid"])
            self.assertEqual(report["errors"], ["query-plan-replay-mismatch"])

    def test_invalid_creation_metadata_leaves_no_bundle(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "plan"
            with self.assertRaises(ValueError):
                compile_plan(
                    proposal(),
                    root,
                    as_of="2026-09-20",
                    actor="synthetic",
                    clock=lambda: "not-a-time",
                )
            self.assertFalse(root.exists())

    def test_plan_cli_does_not_mistake_planned_queries_for_executed_search(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "proposal.json"
            source.write_text(json.dumps(proposal()), encoding="utf-8")
            command = [
                sys.executable,
                str(PLUGIN / "cli/stage1_coverage"),
                "compile",
                "--input",
                str(source),
                "--output",
                str(root / "bundle"),
                "--as-of",
                "2026-09-20",
                "--actor",
                "synthetic-planner",
            ]
            result = subprocess.run(
                command, capture_output=True, text=True, encoding="utf-8"
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(
                json.loads(result.stdout)["execution_status"], "not-executed"
            )


if __name__ == "__main__":
    unittest.main()
