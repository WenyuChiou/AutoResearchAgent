"""Server-owned facade over an existing injected controller, without HTTP.

Trusted bootstrap supplies identity/source checks; neither callback proves native
authentication or lifecycle admission. Reads never pump. A persisted API intent
is never retried, including a crash before the controller records its own intent.
Ordinary text starts require a separately configured trusted, version-bound
offer. This facade supplies no native authentication, model authority, token
budget enforcement, launcher, scope activation or automatic reconnection.
It exposes no retirement: API-only unknowns require server reconciliation, and
settled/retired journal evidence must agree with the saved controller action.
"""

from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
import json
import re
import threading

from stage1_deliverable.common import canonical, private_output, sha
from stage1_retrieval import verification_clock
from .controller import InjectedSessionController
from .model_input_profile import (
    input_limit,
    record_limit,
    turn_input,
    supports_full_source_hello,
)
from .bootstrap_context import _rpc_id
from .frame_journal import _validated
from .process_deadline import SessionLeaseExpired
from .store import JournalError
from .transport import validate_answer, _encode
from .transcript import project_transcript


class SessionApiError(JournalError):
    def __init__(self, code, status=409, *, detail=None):
        super().__init__(code)
        self.code, self.status = code, status
        self.receipt = None
        # Optional plain refusal context for the page; never part of the code.
        self.detail = detail


def _check(condition, code, status=409):
    if not condition:
        raise SessionApiError(code, status)


def _text(value):
    return isinstance(value, str) and 0 < len(value) <= 128


MAX_MODEL_INPUT_BYTES = 10000


def _bounded_text_inputs(text, *, input_profile=None):
    # Historical callers can only request one bounded user message.
    _check(input_profile is None, "context-profile-requires-turn-input", 400)
    return turn_input(text)["input"]


def _hash(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) is not None


def _pick(value, fields):
    return {k: deepcopy(value[k]) for k in fields.split() if k in value}


def _unsettled_messages(state):
    for key, item in state.get("session_api_actions", {}).items():
        if item["kind"] != "message":
            continue
        action = state.get("controller_actions", {}).get(key, {})
        intent = state["intents"].get(key)
        if action.get("status") == "refused" and intent is None:
            continue
        if (
            action.get("status") in {"completed", "retired"}
            and intent is not None
            and intent["method"] == "turn/start"
            and intent["status"] == action["status"]
        ):
            continue
        return True
    return False


def _full_source_bootstrap(boot, connection_id):
    """Recheck the saved request/reply witness; no version string grants authority."""
    proof = boot.get("correlations", {}).get(_rpc_id(1), {})
    request, response = proof.get("request", {}), proof.get("response") or {}
    _check(
        boot.get("phase") == "adopted"
        and boot.get("connection_id") == connection_id
        and request.get("method") == "initialize"
        and type(request.get("id")) is int
        and request["id"] == 1
        and request.get("params", {}).get("capabilities", {}).get("experimentalApi")
        is True
        and type(response.get("id")) is int
        and response["id"] == 1
        and "error" not in response
        and supports_full_source_hello(response.get("result"))
        and sha(_encode(request) + b"\n") in boot.get("written", {})
        and all(
            any(
                frame.get("direction") == direction
                and frame.get("connection_id") == connection_id
                and frame.get("message") == message
                and _validated(frame)[1] is None
                for frame in boot.get("frames", [])
            )
            for direction, message in (("outgoing", request), ("incoming", response))
        ),
        "full-source-native-support-required",
    )


class SessionApi:
    def __init__(self, *, authenticate):
        _check(callable(authenticate), "identity-check-required")
        self._authenticate, self._projects = authenticate, {}
        self._start_offers = {}
        self._approval_policies = {}
        self._trusted_stage_units = set()
        self._input_profiles = {}
        self._lock = threading.RLock()
        self._guards = threading.local()

    @contextmanager
    def admission_guard(self, check):
        """Trusted transport deadline, not a browser permit or execution grant."""
        _check(callable(check), "deadline-check-required")
        previous = getattr(self._guards, "check", None)
        self._guards.check = check
        try:
            yield
        finally:
            self._guards.check = previous

    def _admission_check(self, limit=10):
        check = getattr(self._guards, "check", None)
        remaining = check() if check else None
        return min(limit, remaining) if remaining is not None else limit

    def register(
        self,
        project_ref,
        *,
        controller,
        principals,
        source_root,
        index_sha256,
        input_version,
        verify_source,
        start_offer=None,
        approval_policy=None,
        trusted_stage_unit=False,
        input_profile=None,
    ):
        """Trusted startup only; all roots and controller identities stay server-side."""
        _check(type(trusted_stage_unit) is bool, "literal-stage-unit-optin-required")
        input_limit(input_profile)
        _check(
            input_profile is None or trusted_stage_unit,
            "profile-requires-trusted-stage-unit",
        )
        _check(
            _text(project_ref) and isinstance(controller, InjectedSessionController),
            "invalid-registration",
        )
        if input_profile is not None:
            _check(
                type(controller.thread_id) is str
                and 0 < len(controller.thread_id.encode("utf8")) <= 128,
                "full-source-thread-id-bound",
            )
        _check(
            not isinstance(principals, str)
            and principals
            and all(map(_text, principals)),
            "principal-allowlist-required",
        )
        _check(
            _hash(index_sha256) and _hash(input_version) and callable(verify_source),
            "source-binding-required",
        )
        root = Path(source_root)
        _check(
            root.is_absolute() and root.is_dir(), "absolute-source-directory-required"
        )
        root = private_output(root).resolve()
        binding = dict(
            project_ref=project_ref,
            project_id=controller.project_id,
            source_root=root.as_posix(),
            index_sha256=index_sha256,
            input_version=input_version,
            thread_id=controller.thread_id,
        )
        if trusted_stage_unit:
            binding["trusted_stage_unit"] = True
        if input_profile is not None:
            binding["input_profile"] = input_profile
        registration = (controller, frozenset(principals), binding, verify_source)
        _check(start_offer is None or callable(start_offer), "invalid-start-offer")
        _check(
            approval_policy is None or callable(approval_policy),
            "invalid-approval-policy",
        )
        with self._lock, controller.store._lock:
            _check(
                project_ref not in self._projects
                and not any(
                    item[0] is controller
                    or (
                        item[0].store.path == controller.store.path
                        and item[0].project_id == controller.project_id
                    )
                    for item in self._projects.values()
                ),
                "project-already-registered",
            )
            self._source(registration)
            state = controller._context()
            if input_profile is not None:
                _full_source_bootstrap(
                    state.get("bootstrap", {}), controller.connection_id
                )
            with controller.store._edit(
                controller.project_id,
                controller.owner,
                state["revision"],
                "session-api-bound",
                binding,
            ) as current:
                _check(
                    current.get("session_api_binding", binding) == binding,
                    "saved-source-binding-differs",
                )
                current["session_api_binding"] = deepcopy(binding)
            self._projects[project_ref] = registration
            self._input_profiles[project_ref] = input_profile
            self._start_offers[project_ref] = start_offer
            self._approval_policies[project_ref] = approval_policy
            if trusted_stage_unit:
                self._trusted_stage_units.add(project_ref)

    def _can_accept(self, binding, principal, request):
        """A displayed approval is not authority; recheck its trusted policy on POST."""
        if (
            request["method"]
            not in {
                "item/commandExecution/requestApproval",
                "item/fileChange/requestApproval",
            }
            or request["status"] != "pending"
        ):
            return False
        policy = self._approval_policies.get(binding["project_ref"])
        if policy is None:
            return False
        try:
            return (
                policy(
                    deepcopy(
                        dict(binding=binding, principal=principal, request=request)
                    )
                )
                is True
            )
        except Exception:
            return False

    def _message_offer(self, controller, principal, binding):
        callback = self._start_offers.get(binding["project_ref"])
        _check(callable(callback), "message-disabled", 403)
        context = dict(
            binding,
            principal=principal,
            owner=controller.owner,
            connection_id=controller.connection_id,
        )
        try:
            offer = deepcopy(callback(deepcopy(context)))
        except Exception:
            raise SessionApiError("start-offer-unavailable", 403) from None
        fields = {
            "project_id",
            "index_sha256",
            "input_version",
            "source_root",
            "model",
            "limits",
            "permit_sha256",
        }
        _check(
            isinstance(offer, dict) and set(offer) == fields,
            "start-offer-unavailable",
            403,
        )
        _check(
            all(offer[name] == binding[name] for name in fields & set(binding)),
            "start-offer-binding-differs",
        )
        limits = offer["limits"]
        trusted_stage_unit = binding["project_ref"] in self._trusted_stage_units
        _check(
            _text(offer["model"])
            and _hash(offer["permit_sha256"])
            and isinstance(limits, dict)
            and set(limits) == {"max_text_bytes", "max_starts", "timeout_seconds"}
            and all(type(value) is int for value in limits.values())
            and 1
            <= limits["max_text_bytes"]
            <= (
                input_limit(self._input_profiles[binding["project_ref"]])
                if self._input_profiles[binding["project_ref"]] is not None
                else (32768 if trusted_stage_unit else 16384)
            )
            and 1 <= limits["max_starts"] <= 128
            and (not trusted_stage_unit or limits["max_starts"] == 1)
            and 1 <= limits["timeout_seconds"] <= 30,
            "invalid-start-offer-limits",
            403,
        )
        document = dict(
            offer,
            **{
                name: context[name]
                for name in (
                    "principal",
                    "owner",
                    "connection_id",
                    "thread_id",
                    "project_ref",
                )
            },
        )
        document["limits"]["max_text_bytes"] = min(
            document["limits"]["max_text_bytes"],
            input_limit(self._input_profiles[binding["project_ref"]]),
        )
        if self._input_profiles[binding["project_ref"]] is not None:
            document["input_profile"] = self._input_profiles[binding["project_ref"]]
        digest = sha(canonical(document))
        return dict(
            offer_ref=self._ref(binding, "start-offer", digest),
            offer_sha256=digest,
            document=document,
        )

    def offer(self, credential, project_ref):
        """Read an explicit server offer; no native I/O or controller intent occurs."""
        with self._access(credential, project_ref) as (
            controller,
            principal,
            binding,
            state,
        ):
            offer = self._message_offer(controller, principal, binding)
            existing = state.get("session_api_start_offers", {}).get(offer["offer_ref"])
            if existing is None:
                with controller.store._edit(
                    controller.project_id,
                    controller.owner,
                    state["revision"],
                    "session-api-start-offer",
                    offer,
                ) as current:
                    offers = current.setdefault("session_api_start_offers", {})
                    _check(len(offers) < 128, "start-offer-bound-exceeded")
                    offers[offer["offer_ref"]] = offer
                state = controller._context()
            else:
                _check(existing == offer, "saved-start-offer-differs")
            return dict(
                offer_ref=offer["offer_ref"],
                offer_sha256=offer["offer_sha256"],
                revision=state["revision"],
                max_text_bytes=offer["document"]["limits"]["max_text_bytes"],
            )

    @staticmethod
    def _source(registration):
        controller, _, binding, verifier = registration
        try:
            root = private_output(Path(binding["source_root"]))
            valid = root.is_dir() and controller.index_sha256 == binding["index_sha256"]
            valid = valid and controller.project_id == binding["project_id"]
            valid = valid and controller.thread_id == binding["thread_id"]
            checked = dict(binding, connection_id=controller.connection_id)
            _check(valid and verifier(deepcopy(checked)) is True, "source-check-failed")
        except verification_clock.LocalVerificationBudgetExceeded:
            raise  # Slow local verification, not a changed source: own 503.
        except SessionLeaseExpired:
            raise SessionApiError("session-lease-expired") from None
        except Exception:
            raise SessionApiError("source-check-failed") from None

    @contextmanager
    def _access(self, credential, project_ref):
        try:
            principal = self._authenticate(credential)
        except Exception:
            raise SessionApiError("authentication-required", 401) from None
        _check(_text(principal), "authentication-required", 401)
        with self._lock:
            registration = (
                self._projects.get(project_ref) if _text(project_ref) else None
            )
        _check(
            registration is not None and principal in registration[1],
            "project-unavailable",
            404,
        )
        controller, _, binding, _ = registration
        with controller.store._lock:
            self._admission_check()
            self._source(registration)
            self._admission_check()
            try:
                state = controller._context()
                _check(
                    state.get("session_api_binding") == binding,
                    "saved-source-binding-differs",
                )
                yield controller, principal, binding, state
            except (
                SessionApiError,
                TimeoutError,
                ConnectionError,
                verification_clock.LocalVerificationBudgetExceeded,
            ):
                raise
            except Exception:
                raise SessionApiError("session-unavailable") from None

    @staticmethod
    def _ref(binding, kind, key):
        return sha(
            canonical(
                [
                    binding["project_ref"],
                    binding["index_sha256"],
                    binding["input_version"],
                    kind,
                    key,
                ]
            )
        )

    def _operation(self, binding, key, item, state):
        return dict(
            action_ref=self._ref(binding, "operation", key),
            action_sha256=item["record_sha256"],
            status=item["status"],
            can_interrupt=item["status"] == "dispatched"
            and item["native_turn_id"] not in state["turns"]
            and not any(
                row["method"] == "turn/interrupt"
                and row["payload"].get("turnId") == item["native_turn_id"]
                for row in state["intents"].values()
            ),
        )

    def _public_action(self, binding, key, item, state, replayed=False):
        observed = state.get("controller_actions", {}).get(key, {})
        return dict(
            action_ref=self._ref(binding, "action", key),
            action_sha256=item["action_sha256"],
            kind=item["kind"],
            client_key=item["request"]["key"],
            target_ref=item["request"].get(
                "request_ref",
                item["request"].get("action_ref", item["request"].get("offer_ref")),
            ),
            status=observed.get("status", "dispatch-unobserved"),
            replayed=replayed,
            failure=item.get("failure"),
        )

    def view(self, credential, project_ref):
        with self._access(credential, project_ref) as (
            controller,
            principal,
            binding,
            state,
        ):
            requests = []
            for key, item in state["requests"].items():
                fields = (
                    "questions"
                    if item["method"] == "item/tool/requestUserInput"
                    else "command reason"
                )
                payload = _pick(item["payload"], fields)
                if "questions" in payload:
                    payload["questions"] = [
                        _pick(q, "id header question isOther isSecret options")
                        for q in payload["questions"]
                    ]
                    for question in payload["questions"]:
                        if isinstance(question.get("options"), list):
                            question["options"] = [
                                _pick(o, "label description")
                                for o in question["options"]
                            ]
                requests.append(
                    dict(
                        request_ref=self._ref(binding, "request", key),
                        request_sha256=item["record_sha256"],
                        method=item["method"],
                        status=item["status"],
                        payload=payload,
                        can_accept=self._can_accept(binding, principal, item),
                    )
                )
            actions = [
                self._public_action(binding, key, item, state)
                for key, item in state.get("session_api_actions", {}).items()
                if item["principal"] == principal
            ]
            operations = [
                self._operation(binding, key, item, state)
                for key, item in state["intents"].items()
                if item["method"] == "turn/start" and item.get("native_turn_id")
            ]
            return dict(
                project_ref=project_ref,
                index_sha256=binding["index_sha256"],
                input_version=binding["input_version"],
                revision=state["revision"],
                failure="session-stopped" if controller.failure else None,
                requests=requests,
                actions=actions,
                operations=operations,
                transcript=project_transcript(
                    controller.store, state, binding, principal, self._ref
                ),
            )

    def action(self, credential, project_ref, action_ref):
        with self._access(credential, project_ref) as (_, principal, binding, state):
            for key, item in state.get("session_api_actions", {}).items():
                if (
                    item["principal"] == principal
                    and self._ref(binding, "action", key) == action_ref
                ):
                    return self._public_action(binding, key, item, state, True)
            raise SessionApiError("action-unavailable", 404)

    def answer(self, credential, project_ref, body):
        return self._submit(credential, project_ref, "answer", body)

    def interrupt(self, credential, project_ref, body):
        return self._submit(credential, project_ref, "interrupt", body)

    def message(self, credential, project_ref, body):
        return self._submit(credential, project_ref, "message", body)

    @contextmanager
    def _pre_admission_rejection(
        self,
        controller,
        credential,
        project_ref,
        principal,
        binding,
        state,
        key,
        kind,
        body,
    ):
        """Attach an unsent receipt only before a new intent is admitted."""
        offer = (
            state.get("session_api_start_offers", {}).get(body.get("offer_ref"))
            if kind == "message" and _hash(body.get("offer_ref"))
            else None
        )
        eligible = (
            offer is not None
            and _hash(body.get("offer_sha256"))
            and offer["offer_sha256"] == body["offer_sha256"]
            and offer["document"]["principal"] == principal
            and all(
                offer["document"][name] == binding[name]
                for name in (
                    "project_ref",
                    "project_id",
                    "index_sha256",
                    "input_version",
                    "source_root",
                    "thread_id",
                )
            )
            and offer["document"]["connection_id"] == controller.connection_id
            and offer["document"]["owner"] == controller.owner
            and key not in state.get("session_api_actions", {})
            and key not in state["intents"]
            and key not in state.get("controller_actions", {})
        )
        try:
            yield
        except SessionApiError as error:
            if eligible:
                try:
                    self._admission_check()
                    self._source(self._projects[project_ref])
                    _check(
                        self._authenticate(credential) == principal,
                        "authentication-required",
                        401,
                    )
                    self._admission_check()
                except Exception:
                    raise error from None
                error.receipt = dict(
                    schema_version="NativeKnownUnsent.v1",
                    status="known-unsent",
                    operation="message",
                    project_ref=project_ref,
                    index_sha256=binding["index_sha256"],
                    input_version=binding["input_version"],
                    client_key=body["key"],
                    offer_ref=body["offer_ref"],
                    offer_sha256=body["offer_sha256"],
                )
            raise

    def _submit(self, credential, project_ref, kind, body):
        with self._access(credential, project_ref) as (
            controller,
            principal,
            binding,
            state,
        ):
            extra = (
                {"offer_ref", "offer_sha256", "text"}
                if kind == "message"
                else (
                    {"request_ref", "request_sha256", "result"}
                    if kind == "answer"
                    else {"action_ref", "action_sha256"}
                )
            )
            fields = {"key", "revision"} | extra
            if kind != "message":
                fields |= {"index_sha256", "input_version"}
            _check(
                isinstance(body, dict) and set(body) == fields,
                "invalid-action-fields",
                400,
            )
            _check(
                _text(body["key"])
                and type(body["revision"]) is int
                and 0 <= body["revision"] <= 2**63 - 1,
                "invalid-action-identity",
                400,
            )
            _check(
                kind == "message"
                or body["index_sha256"] == binding["index_sha256"]
                and body["input_version"] == binding["input_version"],
                "source-version-differs",
            )
            key = "api-" + sha(
                canonical([controller.project_id, principal, body["key"]])
            )
            with self._pre_admission_rejection(
                controller,
                credential,
                project_ref,
                principal,
                binding,
                state,
                key,
                kind,
                body,
            ):
                try:
                    json.dumps(body, allow_nan=False)
                    encoded = canonical(body)
                    limit = (
                        record_limit(self._input_profiles[project_ref])
                        if kind == "message"
                        and project_ref in self._trusted_stage_units
                        else 32768
                    )
                    _check(len(encoded) <= limit, "action-too-large", 400)
                    body = deepcopy(body)
                except SessionApiError:
                    raise
                except (TypeError, ValueError):
                    raise SessionApiError("invalid-action-json", 400) from None
                semantic = {k: v for k, v in body.items() if k != "revision"}
                request_hash = sha(canonical(dict(kind=kind, body=semantic)))
                prior = state.get("session_api_actions", {}).get(key)
                if prior is not None:
                    _check(
                        prior["action_sha256"] == request_hash,
                        "idempotency-payload-differs",
                    )
                    return self._public_action(binding, key, prior, state, True)
                _check(body["revision"] == state["revision"], "stale-revision")
                _check(
                    key not in state["intents"]
                    and key not in state.get("controller_actions", {}),
                    "existing-controller-action",
                )
                if kind == "message":
                    _check(
                        not _unsettled_messages(state),
                        "message-reconciliation-required",
                    )
                    _check(not controller.failure, "session-stopped")
                    controller.transport._healthy()
                    _check(
                        controller.transport.verify_binding() is not False,
                        "runtime-check-failed",
                    )
                    _check(
                        _hash(body["offer_ref"]) and _hash(body["offer_sha256"]),
                        "invalid-start-offer-identity",
                        400,
                    )
                    offer = state.get("session_api_start_offers", {}).get(
                        body["offer_ref"]
                    )
                    _check(offer is not None, "start-offer-unavailable", 404)
                    _check(
                        offer["offer_sha256"] == body["offer_sha256"],
                        "start-offer-hash-differs",
                    )
                    _check(
                        offer == self._message_offer(controller, principal, binding),
                        "start-offer-expired",
                    )
                    limits = offer["document"]["limits"]
                    _check(
                        isinstance(body["text"], str)
                        and body["text"].strip()
                        and len(body["text"].encode("utf-8"))
                        <= limits["max_text_bytes"],
                        "invalid-message-text",
                        400,
                    )
                    _check(
                        sum(
                            item["kind"] == "message"
                            for item in state.get("session_api_actions", {}).values()
                        )
                        < limits["max_starts"],
                        "start-budget-exhausted",
                        403,
                    )
                    _check(
                        not any(
                            item["method"] == "turn/start"
                            and item["status"] not in {"completed", "retired"}
                            for item in state["intents"].values()
                        ),
                        "start-in-progress",
                    )
                    _check(
                        not any(
                            item["status"] != "request-resolved"
                            for item in state["requests"].values()
                        ),
                        "native-reply-required",
                    )
                    params = dict(
                        threadId=controller.thread_id,
                        cwd=offer["document"]["source_root"],
                        model=offer["document"]["model"],
                        **turn_input(body["text"], self._input_profiles[project_ref]),
                    )
                elif kind == "answer":
                    matches = [
                        (k, row)
                        for k, row in state["requests"].items()
                        if self._ref(binding, "request", k) == body["request_ref"]
                    ]
                    _check(len(matches) == 1, "request-unavailable", 404)
                    request_key, request = matches[0]
                    _check(
                        request["record_sha256"] == body["request_sha256"]
                        and request["status"] == "pending",
                        "request-not-pending",
                    )
                    identity = request["request_identity"]
                    _check(
                        identity["connection_id"] == controller.connection_id,
                        "request-epoch-expired",
                    )
                    result = validate_answer(
                        dict(
                            id=identity["native_id"],
                            method=request["method"],
                            params=request["payload"],
                        ),
                        body["result"],
                    )
                    if result.get("decision") == "accept":
                        _check(
                            self._can_accept(binding, principal, request),
                            "approval-not-admitted",
                            403,
                        )
                else:
                    matches = [
                        (k, row)
                        for k, row in state["intents"].items()
                        if row["method"] == "turn/start"
                        and row.get("native_turn_id")
                        and self._ref(binding, "operation", k) == body["action_ref"]
                    ]
                    _check(len(matches) == 1, "operation-unavailable", 404)
                    operation_key, operation = matches[0]
                    public = self._operation(binding, operation_key, operation, state)
                    _check(
                        public["can_interrupt"]
                        and public["action_sha256"] == body["action_sha256"],
                        "operation-not-active",
                    )
                    params = dict(
                        threadId=controller.thread_id,
                        turnId=operation["native_turn_id"],
                    )
            entry = dict(
                principal=principal,
                kind=kind,
                action_sha256=request_hash,
                request=semantic,
                admitted_revision=body["revision"],
                connection_id=controller.connection_id,
                failure=None,
            )
            if kind == "message":
                entry["start_offer"] = deepcopy(offer)
            self._admission_check()
            with controller.store._edit(
                controller.project_id,
                controller.owner,
                state["revision"],
                "session-api-intent",
                dict(key=key, entry=entry),
            ) as current:
                actions = current.setdefault("session_api_actions", {})
                _check(len(actions) < 512, "api-action-bound-exceeded")
                actions[key] = entry
            try:
                self._source(self._projects[project_ref])
                revision = controller._context()["revision"]
                if kind == "answer":

                    def answer_admission(limit=10):
                        self._admission_check(limit)
                        self._source(self._projects[project_ref])
                        if result.get("decision") == "accept":
                            _check(
                                self._can_accept(binding, principal, request),
                                "approval-not-admitted",
                                403,
                            )
                        return self._admission_check(limit)

                    controller.answer(
                        key,
                        request_key,
                        body["request_sha256"],
                        result,
                        revision,
                        timeout=self._admission_check(),
                        pre_dispatch=answer_admission,
                    )
                elif kind == "message":
                    _check(
                        offer == self._message_offer(controller, principal, binding),
                        "start-offer-expired",
                    )
                    controller.client_action(
                        key,
                        "turn/start",
                        params,
                        revision,
                        timeout=self._admission_check(limits["timeout_seconds"]),
                        pre_dispatch=self._admission_check,
                    )
                else:
                    controller.client_action(
                        key,
                        "turn/interrupt",
                        params,
                        revision,
                        timeout=self._admission_check(),
                        pre_dispatch=self._admission_check,
                    )
            except Exception as error:
                with controller.store._edit(
                    controller.project_id,
                    controller.owner,
                    None,
                    "session-api-call-failed",
                    dict(key=key, error=type(error).__name__),
                ) as current:
                    current["session_api_actions"][key]["failure"] = type(
                        error
                    ).__name__
                raise SessionApiError("controller-action-failed") from None
            current = controller._context()
            return self._public_action(
                binding, key, current["session_api_actions"][key], current
            )
