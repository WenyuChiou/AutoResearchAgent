"""The long-job shapes the V1 page tests use (fixtures/long_job_shapes.json) against the backend code that builds them.

Three times a test fixture invented a response shape the backend never sends, the tests passed and the real page misbehaved
(review-v1-refresh-policy-1129, R-P1). This test ties the fixture to the backend:
  * where the backend has a cheap static builder, it is called on an internal row and its key set must equal the fixture's
    (ProjectModelService._public_job / _public_offer, ProjectStage1SourceService._public_job, ProjectIntakeService._receipt);
  * elsewhere the construction code is parsed (ast) and the dict keys and status literals it builds must equal the fixture's
    (the work() results that become the POST answers, the read() views the overview carries, the follow-up dicts, the planned-query row);
  * the status lists in renderer/src/real-runtime.js are compared with the statuses the backend writes.
If the backend renames or drops a key the page relies on (status, model_status, job / job.status, dispatch.submitted, replayed,
query_status, operation, key, started_at, reservation_seconds, original_deadline_utc, followup.status, expires_at, active_jobs,
source_saved_pipeline_registered, stage1_status), a test here fails.
"""
import ast
import inspect
import json
import re
import textwrap
import unittest
from pathlib import Path

from research_workspace_native import (
    planned_queries,
    project_intake,
    project_model,
    project_model_recovery,
    project_source_dispatcher,
    project_source_saved_pipeline,
    project_stage1,
    project_stage1_queries,
    project_stage1_source_http,
    project_stage1_source_service,
)

HERE = Path(__file__).resolve().parent
SHAPES = json.loads((HERE / "fixtures/long_job_shapes.json").read_text(encoding="utf-8"))["kinds"]
PAGE = (HERE / "renderer/src/real-runtime.js").read_text(encoding="utf-8")
Model = project_model.ProjectModelService
Source = project_stage1_source_service.ProjectStage1SourceService
Intake = project_intake.ProjectIntakeService


# ---------------------------------------------------------------- ast helpers
def function(obj):
    """The ast node of a function or method."""
    tree = ast.parse(textwrap.dedent(inspect.getsource(obj)))
    return tree.body[0]


def nested(fn, name):
    for node in ast.walk(fn):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name and node is not fn:
            return node
    raise AssertionError(f"no nested function {name}")


def literal(node):
    try:
        return ast.literal_eval(node)
    except ValueError:
        return Ellipsis


def keys_of(node):
    """Keys built by a dict display or a dict(...) call (including ** dict displays inside), as a set."""
    out = set()
    if isinstance(node, ast.Dict):
        for k, v in zip(node.keys, node.values):
            if k is None:
                inner = v.body if isinstance(v, ast.IfExp) else v
                if isinstance(inner, (ast.Dict, ast.Call)):
                    out |= keys_of(inner)
            else:
                out.add(literal(k))
    elif isinstance(node, ast.Call) and getattr(node.func, "id", None) == "dict":
        for kw in node.keywords:
            if kw.arg is None:
                inner = kw.value.body if isinstance(kw.value, ast.IfExp) else kw.value
                if isinstance(inner, (ast.Dict, ast.Call)):
                    out |= keys_of(inner)
            else:
                out.add(kw.arg)
    else:
        raise AssertionError("not a dict construction: " + ast.dump(node)[:120])
    return out


def value_of(node, key):
    if isinstance(node, ast.Dict):
        for k, v in zip(node.keys, node.values):
            if k is not None and literal(k) == key:
                return literal(v)
    for kw in getattr(node, "keywords", []):
        if kw.arg == key:
            return literal(kw.value)
    return Ellipsis


def returned(fn):
    """The dict constructions a function returns (its own returns, not nested functions')."""
    out = []

    def visit(node):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                continue
            if isinstance(child, ast.Return) and isinstance(child.value, (ast.Dict, ast.Call)):
                out.append(child.value)
            visit(child)

    visit(fn)
    return out


def dicts_with(fn, **match):
    """Every dict construction under fn whose literal fields equal `match` (e.g. status='processing-intent')."""
    found = []
    for node in ast.walk(fn):
        if isinstance(node, ast.Dict) or (isinstance(node, ast.Call) and getattr(node.func, "id", None) == "dict"):
            if all(value_of(node, k) == v for k, v in match.items()):
                found.append(node)
    return found


def updates_with(fn, **match):
    """x.update(status=...) calls whose literal keywords equal `match`; returns their keyword names."""
    found = []
    for node in ast.walk(fn):
        if isinstance(node, ast.Call) and getattr(node.func, "attr", None) == "update":
            kws = {kw.arg: kw.value for kw in node.keywords if kw.arg}
            if all(k in kws and literal(kws[k]) == v for k, v in match.items()):
                found.append(set(kws))
    return found


def constants(node):
    """"x" -> {"x"}; "x" if c else "y" -> {"x", "y"}; anything else -> set()."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    if isinstance(node, ast.IfExp):
        return constants(node.body) | constants(node.orelse)
    return set()


def status_literals(fn):
    """Every status a function writes: status="x" keywords, ["status"] = "x" assignments, "status": "x" displays, and
    `*_status = "x" if c else "y"` names (both branches)."""
    out = set()
    for node in ast.walk(fn):
        if isinstance(node, ast.keyword) and node.arg == "status":
            out |= constants(node.value)
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Subscript) and literal(target.slice) == "status":
                    out |= constants(node.value)
                if isinstance(target, ast.Name) and target.id.endswith("status"):
                    out |= constants(node.value)
        if isinstance(node, ast.Dict):
            for k, v in zip(node.keys, node.values):
                if k is not None and literal(k) == "status":
                    out |= constants(v)
    return out


def page_list(name):
    match = re.search(r"const " + name + r"=\[([^\]]*)\]", PAGE)
    assert match, "page constant missing: " + name
    return re.findall(r"'([^']*)'", match.group(1))


def receipt_keys():
    """Keys of the intake receipt of a committed write as the POST answer carries it."""
    perform = function(Intake._perform)
    built = [n for n in ast.walk(perform) if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", None) == "receipt"]
    assert len(built) == 1
    keys = keys_of(built[0].value)
    assert value_of(built[0].value, "status") == "intent-recorded"
    assert updates_with(perform, status="saved"), "receipt.update(status='saved', **result) after commit (project_intake.py:276)"
    row = {k: "x" for k in keys}
    row["status"] = "saved"
    public = Intake._receipt(row)  # drops request, adds replayed and execution_authorized
    return set(public)


class Reading(unittest.TestCase):
    kind = SHAPES["reading"]

    def internal_job(self, public):
        """An internal job row as execute() builds it (project_model.py:1813-1852), from the fixture's public row."""
        row = {k: v for k, v in public.items() if k not in {"kind", "output_ref", "retirement", "retirement_offer", "output_preview",
                                                             "output_truncated", "output_sha256", "output_bytes"}}
        row.update(project_id="p", permit_sha256="9" * 64, deadline_at=public["started_at"] + public["reservation_seconds"],
                   provider_reserved=public["status"] not in {"intent-recorded", "queued"}, owner="t", runtime_binding={}, runtime_dir="x")
        for name in ("raw_output", "verified_receipt"):
            if name in row:
                row[name] = dict(row[name], path=name + ".txt")
        if "output_preview" in public:
            row["output_preview"] = public["output_preview"]
        return row

    def test_dispatch_answer_is_receipt_plus_queued_result_plus_job(self):
        execute = function(Model.execute)
        queued = returned(nested(execute, "queued"))
        self.assertEqual(len(queued), 1)
        self.assertEqual(keys_of(queued[0]), {"model_status", "offer_ref", "calls_reserved"})
        self.assertEqual(value_of(queued[0], "model_status"), "queued")
        final = returned(execute)[-1]
        self.assertIsInstance(final, ast.Dict)
        self.assertIn(None, final.keys, "{**receipt, ...}")
        self.assertIn("job", keys_of(final))
        answer = self.kind["dispatch"]["answer"]
        self.assertEqual(set(answer), (receipt_keys() - {"request"}) | {"model_status", "offer_ref", "calls_reserved", "job"})
        self.assertEqual(answer["status"], "saved")
        self.assertIs(answer["replayed"], False)
        self.assertEqual(answer["model_status"], "queued")

    def test_job_rows_equal_the_public_job_builder(self):
        execute = function(Model.execute)
        rows = [n for n in ast.walk(execute) if isinstance(n, ast.Call) and getattr(n.func, "id", None) == "dict"
                and value_of(n, "status") == "intent-recorded"]
        self.assertTrue(rows)
        self.assertTrue({"key", "status", "started_at", "reservation_seconds", "offer_ref"} <= keys_of(rows[0]))
        overview = self.kind["inflight"]["overview"]["models"]
        jobs = [self.kind["dispatch"]["answer"]["job"], overview["jobs"][0],
                self.kind["terminal"]["success"]["overview"]["models"]["jobs"][0], self.kind["terminal"]["failure"]["overview"]["models"]["jobs"][0]]
        for public in jobs:
            internal = self.internal_job(public)
            if "analysis_draft" in public:
                internal["analysis_draft"] = public["analysis_draft"]
            built = Model._public_job(internal, "p")
            self.assertEqual(set(built), set(public), public["status"])
            for key in ("key", "operation", "status", "started_at", "reservation_seconds"):
                self.assertEqual(built[key], public[key], key)
        self.assertEqual(Model._public_job(self.internal_job(jobs[3]), "p")["retirement_offer"]["blocked_reason"],
                         jobs[3]["retirement_offer"]["blocked_reason"])

    def test_models_view_keys_and_active_jobs_fields(self):
        read = function(Model.read)
        views = returned(read)
        self.assertEqual(len(views), 1)
        models = self.kind["inflight"]["overview"]["models"]
        self.assertEqual(keys_of(views[0]), set(models))
        tuples = [literal(n) for n in ast.walk(read) if isinstance(n, ast.Tuple) and literal(n) == ("key", "status", "input_version", "brief_sha256")]
        self.assertTrue(tuples, "active_jobs rows carry only key/status/input_version/brief_sha256 (project_model.py:1149-1156)")
        self.assertEqual(set(models["active_jobs"][0]), set(tuples[0]))

    def test_offer_keys(self):
        offer = self.kind["inflight"]["overview"]["model_offers"]["offers"][0]
        context = {k: offer[k] for k in ("operation", "input_version", "brief_sha256", "budget_sha256", "prompt_sha256", "max_calls", "max_seconds",
                                          "expires_at", "work_ref", "snapshot_sha256")}
        public = Model._public_offer({"context": context, "offer_ref": offer["offer_ref"], "offer_sha256": offer["offer_sha256"]})
        offers = function(Model.offers)
        added = {literal(n.targets[0].slice) for n in ast.walk(offers) if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Subscript)
                 and getattr(n.targets[0].value, "id", None) == "public"}
        self.assertEqual(set(public) | added, set(offer))
        self.assertEqual(public["scope"], offer["scope"])

    def test_page_status_and_operation_lists_are_the_backends(self):
        written = status_literals(function(Model.execute)) | status_literals(function(Model._run))
        self.assertTrue({"intent-recorded", "queued", "running"} <= written)
        self.assertEqual(set(page_list("REAL_MODEL_ACTIVE")), {"intent-recorded", "queued", "running"})
        self.assertFalse(set(page_list("REAL_MODEL_ACTIVE")) & project_model.TERMINAL)
        self.assertEqual(set(page_list("REAL_MODEL_OPERATIONS")), project_model.OPERATIONS)
        for phase in ("success", "failure"):
            self.assertIn(self.kind["terminal"][phase]["overview"]["models"]["jobs"][0]["status"], project_model.TERMINAL)
        self.assertEqual(project_model_recovery.UNKNOWN & {"failed-or-unknown"}, {"failed-or-unknown"})


class SourceFetch(unittest.TestCase):
    kind = SHAPES["source"]

    def test_dispatch_answer(self):
        execute = function(Source.execute)
        work = returned(nested(execute, "work"))
        self.assertEqual(len(work), 1)
        work_keys = keys_of(work[0])
        self.assertEqual(value_of(work[0], "job_status"), "queued")
        http = inspect.getsource(project_stage1_source_http.handle_sources)
        for needle in ('result.get("status") == "saved"', 'result.get("job_status") == "queued"', 'result.get("replayed") is False',
                       "dispatch=dispatcher.submit_saved("):
            self.assertIn(needle, http)
        answer = self.kind["dispatch"]["answer"]
        self.assertEqual(set(answer), (receipt_keys() - {"request"}) | work_keys | {"dispatch"})
        submit = function(project_source_dispatcher.ProjectSourceDispatcher.submit_saved)
        ok = dicts_with(submit, submitted=True)
        self.assertEqual(len(ok), 1)
        self.assertEqual(keys_of(ok[0]), set(answer["dispatch"]))
        self.assertEqual({k: value_of(ok[0], k) for k in answer["dispatch"]}, answer["dispatch"])
        failed = self.kind["dispatch"]["not_dispatched_answers"]["start_unobserved"]["dispatch"]
        self.assertTrue(any(keys_of(n) == set(failed) and value_of(n, "status") == failed["status"] for n in dicts_with(submit, submitted=False)))
        replayed = self.kind["dispatch"]["not_dispatched_answers"]["replayed"]["dispatch"]
        self.assertTrue(any(keys_of(n) == set(replayed) for n in dicts_with(submit, submitted=False)))

    def test_source_view_and_job_rows(self):
        se = self.kind["inflight"]["overview"]["stage1"]["source_execution"]
        read = function(Source.read)
        self.assertEqual(keys_of(returned(read)[-1]), set(se))
        grant_rows = [n for n in ast.walk(read) if isinstance(n, ast.Call) and getattr(n.func, "id", None) == "dict" and "grant_ref" in keys_of(n)]
        self.assertEqual(keys_of(grant_rows[0]), set(se["grants"]["grant-1"]))
        public = next(iter(se["jobs"].values()))
        internal = dict(key=public["key"], grant_ref=public["grant_ref"], job_binding_sha256=public["job_binding_sha256"],
                        binding=dict(input_version=1, brief_sha256="b" * 64, scope=dict(selected=dict(work_id=public["work_ref"]))),
                        status=public["saved_status"], runner_invoked=public["runner_invoked"], invocation_claimed=public["invocation_claimed"],
                        invocation_observation=public["invocation_observation"], result=public["result"], failure=public["failure"])
        owned = Source._public_job(dict(internal), owned=True)
        self.assertEqual(set(owned), set(public))
        self.assertEqual(owned["status"], "dispatching")
        self.assertEqual(Source._public_job(dict(internal), owned=False)["status"], "execution-unknown", "an unowned unsettled job reads execution-unknown")
        for phase in ("success", "failure"):
            patch = self.kind["terminal"][phase]["job_patch"]
            row = dict(internal)
            row.update({k: v for k, v in patch.items() if k != "saved_status"})
            row["status"] = patch["saved_status"]
            built = Source._public_job(row, owned=True)
            self.assertEqual(set(built), set(public), phase)
            self.assertEqual({k: built[k] for k in patch}, patch, phase)

    def test_page_status_list_is_the_backends(self):
        service = inspect.getsource(Source)
        written = status_literals(ast.parse(textwrap.dedent(service)))
        self.assertTrue({"intent-recorded", "queued", "dispatching", "source-observation-saved", "failed-observed", "execution-unknown"} <= written)
        self.assertEqual(set(page_list("REAL_SOURCE_ACTIVE")), project_stage1_source_service.UNSETTLED - {"execution-unknown"})
        self.assertIn("source_saved_pipeline_registered", inspect.getsource(Source.read))


class SourceFollowup(unittest.TestCase):
    kind = SHAPES["sourceFollowup"]
    pipeline = function(project_source_saved_pipeline.SourceSavedPipeline.run_saved)

    def test_followup_dicts(self):
        start = dicts_with(self.pipeline, status="processing-intent")
        self.assertEqual(len(start), 1)
        followup = self.kind["inflight"]["job_patch"]["followup"]
        self.assertEqual(keys_of(start[0]), set(followup))
        self.assertIn('original_deadline_utc=job["transport_request"]["deadline_utc"]', inspect.getsource(project_source_saved_pipeline.SourceSavedPipeline.run_saved))
        self.assertEqual(updates_with(self.pipeline, status="parser-observation-saved"), [set(self.kind["inflight"]["parsed"]["followup_patch"])])
        self.assertEqual(updates_with(self.pipeline, status="source-core-registered"), [set(self.kind["terminal"]["success"]["followup_patch"])])
        failed = dicts_with(self.pipeline, status="execution-unknown")
        self.assertTrue(failed)
        patch = self.kind["terminal"]["failure"]["followup_patch"]
        self.assertTrue(set(patch) - {"failure"} <= keys_of(failed[0]) | {"status"})
        failure = [n for n in ast.walk(failed[0]) if isinstance(n, ast.Call) and getattr(n.func, "id", None) == "dict" and value_of(n, "code") == patch["failure"]["code"]]
        self.assertEqual(keys_of(failure[0]), set(patch["failure"]))
        # the job deadline the follow-up carries is written as isoformat (project_stage1_source_service.py:731-734)
        self.assertIn(".isoformat()", inspect.getsource(Source.execute))

    def test_page_followup_states(self):
        self.assertEqual(page_list("REAL_FOLLOWUP_ACTIVE"), ["processing-intent", "parser-observation-saved"])


class Bootstrap(unittest.TestCase):
    kind = SHAPES["bootstrap"]
    Service = project_stage1_queries.ProjectStage1QueryService

    def test_dispatch_answer(self):
        work = returned(nested(function(self.Service.bootstrap), "work"))
        self.assertEqual(len(work), 1)
        self.assertEqual(value_of(work[0], "query_status"), "bootstrap-queued")
        self.assertEqual(set(self.kind["dispatch"]["answer"]), (receipt_keys() - {"request"}) | keys_of(work[0]))

    def test_view_and_job_statuses(self):
        read = function(self.Service.read)
        built = [n for n in ast.walk(read) if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", None) == "result"]
        keys = keys_of(built[0].value)
        added = set()
        for node in ast.walk(read):
            if isinstance(node, ast.Call) and getattr(node.func, "attr", None) == "update" and getattr(node.func.value, "id", None) == "result":
                added |= {kw.arg for kw in node.keywords if kw.arg}
        q = self.kind["inflight"]["overview"]["stage1"]["query_execution"]
        self.assertTrue(set(q) <= keys | added | {"query_history", "query_offer"}, set(q) - keys - added)
        job_fields = [literal(n) for n in ast.walk(read) if isinstance(n, ast.Tuple) and isinstance(literal(n), tuple) and "permit_sha256" in literal(n)]
        self.assertTrue(set(q["jobs"][0]) <= set(job_fields[0]))
        written = status_literals(function(self.Service.bootstrap)) | status_literals(function(self.Service._bootstrap_worker))
        self.assertIn("dispatch-unobserved", written)
        self.assertIn("dispatching", inspect.getsource(self.Service))
        self.assertEqual(set(page_list("REAL_BOOTSTRAP_ACTIVE")), {"dispatch-unobserved", "dispatching"})


class Query(unittest.TestCase):
    kind = SHAPES["query"]

    def test_dispatch_answer(self):
        work = returned(nested(function(project_stage1_queries.ProjectStage1QueryService.execute), "work"))
        self.assertEqual(len(work), 1)
        self.assertEqual(keys_of(work[0]), {"query_status", "query_action_key", "query_request_sha256", "stage1_complete"})
        self.assertEqual(set(self.kind["dispatch"]["answer"]), (receipt_keys() - {"request"}) | keys_of(work[0]))
        execute = function(planned_queries.PlannedQueryService.execute)
        rows = dicts_with(execute, status="dispatch-unobserved")
        self.assertEqual(len(rows), 1)
        self.assertEqual(self.kind["dispatch"]["answer"]["query_status"], "dispatch-unobserved")
        self.assertEqual(keys_of(rows[0]), set(self.kind["inflight"]["overview"]["stage1"]["query_execution"]["query_history"]["history"][0]))

    def test_history_view_and_stage1_status(self):
        view = returned(function(planned_queries.PlannedQueryService.view))
        history = self.kind["inflight"]["overview"]["stage1"]["query_execution"]["query_history"]
        self.assertEqual(keys_of(view[0]) | {"project_id", "index_sha256", "input_version"}, set(history))
        self.assertIn('"query-action-" + pending[-1]["status"]', inspect.getsource(project_stage1.ProjectStage1Service.read))
        self.assertEqual(self.kind["inflight"]["overview"]["stage1"]["stage1_status"], "query-action-dispatching")
        worker = inspect.getsource(planned_queries.PlannedQueryService._run_metered)
        self.assertIn('state["intents"][key]["status"] = "dispatching"', worker)
        self.assertEqual(set(page_list("REAL_QUERY_ACTIVE")), {"dispatch-unobserved", "dispatching"})
        ended = status_literals(function(planned_queries.PlannedQueryService._run_metered))
        self.assertTrue({"completed", "execution-unknown"} <= ended)


class PageFields(unittest.TestCase):
    def test_the_page_reads_these_fields(self):
        """The recognition code reads exactly the fields the tests above tie to the backend."""
        start = PAGE.index("function realDispatchStarted(")
        dispatch = PAGE[start:PAGE.index("\n}\n", start)]
        for needle in ("answer.status!=='saved'", "answer.replayed!==false", "answer.job_status==='queued'", "answer.dispatch?.submitted===true",
                       "answer.model_status==='queued'", "answer.job.status", "answer.query_status==='bootstrap-queued'", "answer.query_status==='dispatch-unobserved'"):
            self.assertIn(needle, dispatch)
        start = PAGE.index("function realLongJobs(")
        jobs = PAGE[start:PAGE.index("\n}\n", start)]
        for needle in ("f?.original_deadline_utc", "se.source_saved_pipeline_registered===true", "grants?.[j.grant_ref]?.expires_at", "m?.active_jobs",
                       "j.reservation_seconds", "j?.started_at", "j?.operation==='plan-search'", "q.query_history?.history", "s.stage1_status"):
            self.assertIn(needle, jobs)


if __name__ == "__main__":
    unittest.main()
