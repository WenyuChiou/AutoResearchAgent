"""Lock every reading snapshot point of ProjectModelService by AST.

The end-to-end order is checked in project_model_reading_reuse_cases; this
fast test pins the source: each ``_guard`` call (full, reuse, or the admission
phase rule), each direct saved-snapshot call, and their enclosing functions.
"""

import ast
from pathlib import Path
import unittest

SOURCE = (
    Path(__file__).resolve().parents[1]
    / "cli/research_workspace_native/project_model.py"
)
CALLS = {
    "_guard",
    "_operation_reading_snapshot",
    "_reading_guard",
    "_snapshot_evidence",
}
HELP = (
    "a reading snapshot point changed. Full points (authorize work, execute "
    "reservation, background job start, provider spawn, every action "
    "admission incl. turn/start, after the model returns, finish transaction) "
    "must stay full; the reuse branch must consult _snapshot_evidence(ref, pin) "
    "and the job end must drop its key. Changing one needs this signature and "
    "the PR to state the security reason."
)

# (enclosing function, called name, kind). Kind for _guard: "full" (no reuse
# keyword), "reuse" (reuse=True) or the literal admission phase expression;
# plus the job scope when one is passed.
SIGNATURE = [
    # _reading_guard: reuse branch, before and after evidence of a full one.
    ("ProjectModelService._reading_guard", "_snapshot_evidence", "ref, pin"),
    ("ProjectModelService._reading_guard", "_snapshot_evidence", "ref, pin"),
    ("ProjectModelService._reading_guard", "_operation_reading_snapshot", ""),
    ("ProjectModelService._reading_guard", "_snapshot_evidence", "ref, pin"),
    ("ProjectModelService._full_source_offer", "_operation_reading_snapshot", ""),
    ("ProjectModelService.register", "_snapshot_evidence", "project_ref"),
    ("ProjectModelService.register", "_operation_reading_snapshot", ""),
    ("authorize.work", "_snapshot_evidence", "project_ref"),
    ("authorize.work", "_operation_reading_snapshot", ""),
    ("authorize.work", "_snapshot_evidence", "project_ref"),
    ("ProjectModelService._guard", "_reading_guard", "args"),
    ("ProjectModelService.offers", "_guard", "full"),
    ("_native_action.pre_admission", "_guard", "full"),
    ("execute.reserve", "_guard", "full"),
    (
        "ProjectModelService._admit",
        "_guard",
        "phase:event['phase'] in {'reserve', 'lifecycle', 'attach'} scope=('job', key)",
    ),
    (
        "ProjectModelService._run",
        "pop",
        "(ref, offer['offer_ref'], ('job', key)), None",
    ),
    ("ProjectModelService._run_job", "_guard", "full scope=('job', key)"),
    ("ProjectModelService._run_job", "_guard", "reuse scope=('job', key)"),
    ("ProjectModelService._run_job", "_guard", "full scope=('job', key)"),
    ("_run_job.finish", "_guard", "full scope=('job', key)"),
]


def _kind(call):
    if call.func.attr in {"_snapshot_evidence", "pop"}:
        return ", ".join(ast.unparse(arg) for arg in call.args)
    if call.func.attr != "_guard":
        return "args" if call.func.attr == "_reading_guard" else ""
    keywords = {keyword.arg: keyword.value for keyword in call.keywords}
    reuse = keywords.get("reuse")
    if reuse is None:
        kind = "full"
    elif isinstance(reuse, ast.Constant) and reuse.value in (True, False):
        kind = "reuse" if reuse.value else "full"
    else:
        kind = "phase:" + ast.unparse(reuse)
    if "scope" in keywords:
        kind += " scope=" + ast.unparse(keywords["scope"])
    return kind


def signature(tree):
    rows, stack = [], []

    class Visitor(ast.NodeVisitor):
        def visit_ClassDef(self, node):
            stack.append(node.name)
            self.generic_visit(node)
            stack.pop()

        def visit_FunctionDef(self, node):
            stack.append(node.name)
            self.generic_visit(node)
            stack.pop()

        def visit_Call(self, node):
            func = node.func
            cache_drop = (
                isinstance(func, ast.Attribute)
                and func.attr == "pop"
                and isinstance(func.value, ast.Attribute)
                and func.value.attr == "_snapshot_evidence_cache"
                and stack[-1:] == ["_run"]
            )
            if isinstance(func, ast.Attribute) and (func.attr in CALLS or cache_drop):
                rows.append((".".join(stack[-2:]), func.attr, _kind(node)))
            self.generic_visit(node)

    Visitor().visit(tree)
    return rows


class ProjectModelGuardSignatureTests(unittest.TestCase):
    def test_reading_snapshot_points(self):
        tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
        self.assertEqual(
            [list(row) for row in signature(tree)],
            [list(row) for row in SIGNATURE],
            HELP,
        )

    def test_signature_detects_a_removed_full_point(self):
        # Mutation check of the checker itself: downgrading the finish guard
        # to a reuse point must change the signature.
        text = SOURCE.read_text(encoding="utf-8")
        old = 'self._guard(ref, offer, scope=("job", key))\n                current'
        self.assertIn(old, text)
        mutated = text.replace(
            old,
            'self._guard(ref, offer, scope=("job", key), reuse=True)\n'
            "                current",
        )
        self.assertNotEqual(signature(ast.parse(mutated)), SIGNATURE)


if __name__ == "__main__":
    unittest.main()
