"""Temporary loopback HTTP + real journals + fake channel; no browser/native/model."""

from concurrent.futures import ThreadPoolExecutor
import http.client
import json
from pathlib import Path
import socket
import sys
import threading
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).parents[1] / "cli"))
import test_research_workspace_native_session_api as fixtures
from research_workspace_native.http import (
    RequestDeadline,
    SessionHandler,
    SessionHttpServer,
    token_authenticator,
)
from research_workspace_native.session_api import SessionApi
from stage1_retrieval import verification_clock


class SessionHttpTests(unittest.TestCase):
    project = fixtures.SessionApiTests.project
    push = fixtures.SessionApiTests.push

    def setUp(self):
        fixtures.SessionApiTests.setUp(self)
        self.token, self.other = "a" * 40, "b" * 40
        authenticate = token_authenticator(
            {self.token: "principal-a", self.other: "principal-b"}
        )

        def record(credential):
            self.auth.append(credential)
            return authenticate(credential)

        self.api = SessionApi(authenticate=record)
        self.server = SessionHttpServer(self.api)
        self.server_errors = []
        self.server.handle_error = lambda request, address: self.server_errors.append(
            address
        )
        self.worker = threading.Thread(
            target=self.server.serve_forever,
            kwargs={"poll_interval": 0.05},
            daemon=True,
        )
        self.worker.start()
        self.addCleanup(self.stop)

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.worker.join(2)
        self.assertFalse(self.worker.is_alive())

    def test_numeric_loopback_bind_never_performs_reverse_dns(self):
        with patch.object(socket, "getfqdn", side_effect=AssertionError("reverse DNS")):
            server = SessionHttpServer(self.api)
        try:
            self.assertEqual(server.server_name, "127.0.0.1")
            self.assertEqual(server.server_port, server.server_address[1])
            self.assertEqual(
                server.expected_origin, f"http://127.0.0.1:{server.server_port}"
            )
        finally:
            server.server_close()

    def request(self, p, method="item/tool/requestUserInput"):
        self.push(
            p,
            {
                "id": 83,
                "method": method,
                "params": {
                    "threadId": p.thread,
                    "turnId": "private-turn",
                    "itemId": "private-item",
                    "questions": [{"id": "q", "question": "Choose?"}],
                },
            },
        )
        return self.api.view(self.token, p.ref)["requests"][-1]

    def body(self, p, request, **changes):
        body = dict(
            key="answer",
            revision=self.api.view(self.token, p.ref)["revision"],
            index_sha256=p.hash,
            input_version=p.version,
            request_ref=request["request_ref"],
            request_sha256=request["request_sha256"],
            result=fixtures.ANSWER,
        )
        body.update(changes)
        return body

    def call(
        self, method, path, body=None, headers=None, token=None, omit_origin=False
    ):
        connection = http.client.HTTPConnection(
            "127.0.0.1", self.server.server_port, timeout=3
        )
        supplied = {
            "Host": self.server.expected_host,
            "Origin": self.server.expected_origin,
            "Authorization": "Bearer " + (token or self.token),
        }
        if body is not None:
            supplied["Content-Type"] = "application/json"
            body = json.dumps(body).encode() if isinstance(body, dict) else body
        supplied.update(headers or {})
        if omit_origin:
            supplied.pop("Origin", None)
        try:
            connection.request(method, path, body=body, headers=supplied)
            response = connection.getresponse()
            return (
                response.status,
                json.loads(response.read()),
                dict(response.getheaders()),
            )
        finally:
            connection.close()

    def bounded_server(self, timeout=0.8, cap=1):
        server = SessionHttpServer(self.api, timeout=timeout, max_connections=cap)
        errors = []
        server.handle_error = lambda request, address: errors.append(address)
        worker = threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
        )
        worker.start()

        def cleanup():
            server.shutdown()
            server.server_close()
            worker.join(2)
            self.assertFalse(worker.is_alive())
            self.assertEqual(errors, [])

        self.addCleanup(cleanup)
        return server

    def test_setup_failures_release_capacity_exactly_once(self):
        for stage in ("constructor", "timer-start", "handler-start"):
            with self.subTest(stage=stage):
                server = SessionHttpServer(self.api, max_connections=1)
                self.addCleanup(server.server_close)
                request = Mock()
                with (
                    patch("research_workspace_native.http.threading.Timer") as timers,
                    patch(
                        "research_workspace_native.http.ThreadingHTTPServer.process_request"
                    ) as handlers,
                ):
                    timer = timers.return_value
                    if stage == "constructor":
                        timers.side_effect = RuntimeError(stage)
                    elif stage == "timer-start":
                        timer.start.side_effect = RuntimeError(stage)
                    else:
                        handlers.side_effect = RuntimeError(stage)
                    with self.assertRaisesRegex(RuntimeError, stage):
                        server.process_request(request, ("127.0.0.1", 0))
                    if stage != "constructor":
                        timer.cancel.assert_called_once()
                self.assertEqual(server._deadlines, {})
                self.assertTrue(server._slots.acquire(blocking=False))
                self.assertFalse(server._slots.acquire(blocking=False))
                server._slots.release()
                server._release(request)  # Racing completion cannot over-release.
                self.assertTrue(server._slots.acquire(blocking=False))
                self.assertFalse(server._slots.acquire(blocking=False))
                server._slots.release()

    def test_connection_cap_refuses_excess_and_releases_completed_slot(self):
        server = self.bounded_server(timeout=2)
        first = socket.create_connection(server.server_address, timeout=2)
        self.addCleanup(first.close)
        first.sendall(b"G")
        deadline = time.monotonic() + 2
        while not server._deadlines and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(len(server._deadlines), 1)
        with socket.create_connection(server.server_address, timeout=2) as excess:
            self.assertEqual(excess.recv(1), b"")
        self.assertEqual(len(server._deadlines), 1)
        first.close()
        while server._deadlines and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(server._deadlines, {})
        with socket.create_connection(server.server_address, timeout=2) as later:
            later.sendall(b"GET / HTTP/1.0\r\n\r\n")
            self.assertIn(b"403", later.recv(1024))

    def test_total_deadline_bounds_trickled_line_headers_and_body(self):
        server = self.bounded_server()
        self.api.answer = Mock(side_effect=AssertionError("unexpected dispatch"))
        prefixes = [
            b"G",
            b"GET / HTTP/1.1\r\nX-Slow: ",
            (
                f"POST /api/native/projects/project-a/answers HTTP/1.1\r\n"
                f"Host: {server.expected_host}\r\nOrigin: {server.expected_origin}\r\n"
                f"Authorization: Bearer {self.token}\r\nContent-Type: application/json\r\n"
                "Content-Length: 1000\r\n\r\n{"
            ).encode(),
        ]
        for prefix in prefixes:
            deadline = time.monotonic() + 2
            while server._deadlines and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual(server._deadlines, {})
            with (
                self.subTest(prefix=prefix[:5]),
                socket.create_connection(server.server_address, timeout=2) as client,
            ):
                started = time.monotonic()
                client.sendall(prefix)
                disconnected = threading.Event()

                def trickle():
                    for _ in range(60):
                        if disconnected.wait(0.05):
                            return
                        try:
                            client.sendall(b" ")
                        except OSError:
                            return

                sender = threading.Thread(target=trickle)
                sender.start()
                try:
                    self.assertEqual(client.recv(1024), b"")
                    elapsed = time.monotonic() - started
                    self.assertGreater(elapsed, 0.5)
                    self.assertLess(elapsed, 2)
                finally:
                    disconnected.set()
                    sender.join(2)
                    self.assertFalse(sender.is_alive())
        self.api.answer.assert_not_called()

    def test_reads_auth_project_isolation_and_no_native_identity(self):
        a, b = self.project(), self.project("b", "principal-b")
        self.request(a)
        before = list(a.channel.calls)
        status, view, headers = self.call("GET", f"/api/native/projects/{a.ref}")
        self.assertEqual(status, 200)
        self.assertEqual(a.channel.calls, before)
        self.assertNotIn("project_id", view)
        self.assertEqual(
            (view["project_ref"], view["index_sha256"], view["input_version"]),
            (a.ref, a.hash, a.version),
        )
        encoded = json.dumps(view)
        for private in (a.pid, a.thread, a.epoch, a.owner, str(a.root)):
            self.assertNotIn(private, encoded)
        self.assertEqual(headers["Cache-Control"], "no-store")
        baseline = len(b.source_checks)
        for path, options in (
            (f"/api/native/projects/{b.ref}", {}),
            (f"/api/native/projects/{a.ref}", {"token": "wrong"}),
            (f"/api/native/projects/{a.ref}", {"headers": {"Host": "evil.example"}}),
            (
                f"/api/native/projects/{a.ref}",
                {"headers": {"Origin": "https://evil.example"}},
            ),
        ):
            self.assertIn(self.call("GET", path, **options)[0], (401, 403, 404))
        self.assertEqual(len(b.source_checks), baseline)
        self.assertEqual(b.channel.calls, [])

    def test_concurrent_posts_and_history_recovery_write_once(self):
        p = self.project()
        body = self.body(p, self.request(p))
        path = f"/api/native/projects/{p.ref}/answers"
        with ThreadPoolExecutor(max_workers=4) as pool:
            responses = list(
                pool.map(lambda _: self.call("POST", path, body), range(4))
            )
        self.assertTrue(all(r[0] == 200 for r in responses))
        self.assertEqual(sum(c == "write" for c in p.channel.calls), 1)
        ref = responses[0][1]["action_ref"]
        before = list(p.channel.calls)
        # Recover the saved receipt with GET; this case keeps the HTTP response.
        recovered = self.call("GET", f"/api/native/projects/{p.ref}/actions/{ref}")
        self.assertEqual(recovered[0], 200)
        self.assertEqual(recovered[1]["status"], responses[0][1]["status"])
        self.call("GET", f"/api/native/projects/{p.ref}")
        changed = dict(body, result={"answers": {"q": {"answers": ["other"]}}})
        self.assertEqual(self.call("POST", path, changed)[0], 409)
        self.assertEqual(p.channel.calls, before)

    def test_same_origin_get_without_origin_and_mutations_stay_guarded(self):
        p = self.project()
        body = self.body(p, self.request(p))
        path = f"/api/native/projects/{p.ref}"
        before = list(p.channel.calls)
        self.assertEqual(self.call("GET", path, omit_origin=True)[0], 200)
        self.assertEqual(
            self.call("POST", path + "/answers", body, omit_origin=True)[0], 403
        )
        for origin in ("null", "https://evil.example"):
            self.assertEqual(self.call("GET", path, headers={"Origin": origin})[0], 403)
        self.assertEqual(p.channel.calls, before)
        status, receipt, _ = self.call("POST", path + "/answers", body)
        self.assertEqual(status, 200)
        before = list(p.channel.calls)
        history = self.call(
            "GET", path + "/actions/" + receipt["action_ref"], omit_origin=True
        )
        self.assertEqual(history[0], 200)
        self.assertEqual(history[1]["action_ref"], receipt["action_ref"])
        self.assertEqual(p.channel.calls, before)

    def test_stale_and_untrusted_fields_reject_without_dispatch(self):
        p = self.project()
        body = self.body(p, self.request(p))
        before = list(p.channel.calls)
        path = f"/api/native/projects/{p.ref}/answers"
        for changes in (
            {"owner": p.owner},
            {"root": str(p.root)},
            {"threadId": p.thread},
            {"revision": True},
            {"revision": body["revision"] - 1},
            {"request_sha256": "f" * 64},
            {"input_version": "f" * 64},
        ):
            self.assertIn(self.call("POST", path, dict(body, **changes))[0], (400, 409))
        self.assertEqual(p.channel.calls, before)
        self.assertFalse(p.store.snapshot(p.pid).get("session_api_actions"))

    def test_strict_http_and_json_reject_before_dispatch(self):
        p = self.project()
        path = f"/api/native/projects/{p.ref}/answers"
        before = list(p.channel.calls)
        for raw in (
            b'{"key":"x","key":"y"}',
            b'{"x":NaN}',
            b'{"x":1e1000}',
            b"[]",
            b"\xff",
        ):
            self.assertEqual(self.call("POST", path, raw)[0], 400)
        self.assertEqual(
            self.call("POST", path, b"{}", {"Content-Type": "text/plain"})[0], 415
        )
        self.assertEqual(
            self.call("GET", f"/api/native/projects/{p.ref}?token=x")[0], 404
        )
        self.assertEqual(
            self.call("POST", path, headers={"Content-Length": str(256 * 1024 + 1)})[0],
            413,
        )
        for field in ("Host", "Authorization", "Origin", "Content-Length"):
            connection = http.client.HTTPConnection(
                "127.0.0.1", self.server.server_port, timeout=3
            )
            connection.putrequest("POST", path, skip_host=True)
            for name, value in (
                ("Host", self.server.expected_host),
                ("Authorization", "Bearer " + self.token),
                ("Origin", self.server.expected_origin),
                ("Content-Length", "2"),
                ("Content-Type", "application/json"),
            ):
                connection.putheader(name, value)
                if field == name:
                    connection.putheader(name, value)
            connection.endheaders(b"{}")
            response = connection.getresponse()
            self.assertEqual(response.status, 400)
            response.read()
            connection.close()
        self.assertEqual(
            self.call("POST", path, b"{}", {"Transfer-Encoding": "chunked"})[0], 400
        )
        self.assertEqual(p.channel.calls, before)

    def test_decline_and_interrupt_use_saved_native_targets(self):
        p = self.project()
        request = self.request(p, "item/commandExecution/requestApproval")
        status, _, _ = self.call(
            "POST",
            f"/api/native/projects/{p.ref}/answers",
            self.body(p, request, result={"decision": "decline"}),
        )
        self.assertEqual(status, 200)
        self.assertEqual(
            p.channel.messages()[0], {"id": 83, "result": {"decision": "decline"}}
        )
        p.controller.client_action(
            "server-start",
            "turn/start",
            {"threadId": p.thread},
            p.controller.view()["revision"],
        )
        wire = p.channel.messages()[-1]
        self.push(p, {"id": wire["id"], "result": {"turn": {"id": "saved-turn"}}})
        view = self.api.view(self.token, p.ref)
        operation = view["operations"][0]
        body = dict(
            key="interrupt",
            revision=view["revision"],
            index_sha256=p.hash,
            input_version=p.version,
            action_ref=operation["action_ref"],
            action_sha256=operation["action_sha256"],
        )
        self.assertEqual(
            self.call("POST", f"/api/native/projects/{p.ref}/interrupts", body)[0], 200
        )
        self.assertEqual(
            p.channel.messages()[-1]["params"],
            {"threadId": p.thread, "turnId": "saved-turn"},
        )
        before = list(p.channel.calls)
        self.call("POST", f"/api/native/projects/{p.ref}/interrupts", body)
        self.assertEqual(p.channel.calls, before)

    def test_partial_native_write_is_unknown_and_get_does_not_retry(self):
        p = self.project()
        body = self.body(p, self.request(p))
        p.channel.writes.extend([3, OSError("partial write")])
        status, result, _ = self.call(
            "POST", f"/api/native/projects/{p.ref}/answers", body
        )
        self.assertEqual(status, 409)
        self.assertEqual(result, {"error": "controller-action-failed"})
        result = self.call("GET", f"/api/native/projects/{p.ref}")[1]["actions"][-1]
        self.assertEqual(result["status"], "execution-unknown")
        before = list(p.channel.calls)
        self.call("GET", f"/api/native/projects/{p.ref}/actions/{result['action_ref']}")
        self.call("GET", f"/api/native/projects/{p.ref}")
        self.call("POST", f"/api/native/projects/{p.ref}/answers", body)
        self.assertEqual(p.channel.calls, before)
        self.assertEqual(len(p.store.snapshot(p.pid)["intents"]), 1)

    def test_closed_client_response_recovers_with_get_without_resend(self):
        p = self.project()
        body = self.body(p, self.request(p))
        raw = json.dumps(body).encode()
        path = f"/api/native/projects/{p.ref}/answers"
        with socket.create_connection(
            ("127.0.0.1", self.server.server_port), 3
        ) as client:
            headers = (
                f"POST {path} HTTP/1.1\r\nHost: {self.server.expected_host}\r\n"
                f"Origin: {self.server.expected_origin}\r\n"
                f"Authorization: Bearer {self.token}\r\n"
                f"Content-Type: application/json\r\nContent-Length: {len(raw)}\r\n\r\n"
            ).encode()
            client.sendall(headers + raw)
            client.shutdown(socket.SHUT_WR)
            # Close without reading any response; recover only from GET history.
        deadline = time.monotonic() + 3
        view = self.call("GET", f"/api/native/projects/{p.ref}")[1]
        while not view["actions"] and time.monotonic() < deadline:
            time.sleep(0.01)
            view = self.call("GET", f"/api/native/projects/{p.ref}")[1]
        self.assertEqual(len(view["actions"]), 1)
        self.assertEqual(sum(c == "write" for c in p.channel.calls), 1)
        before = list(p.channel.calls)
        ref = view["actions"][0]["action_ref"]
        recovered = self.call("GET", f"/api/native/projects/{p.ref}/actions/{ref}")
        self.assertEqual(recovered[0], 200)
        self.assertEqual(recovered[1]["status"], "dispatched")
        self.assertEqual(p.channel.calls, before)
        self.assertEqual(self.server_errors, [])

    def test_listener_bounds_and_token_factory_do_not_launch(self):
        for args in (
            {"host": "0.0.0.0"},
            {"port": True},
            {"timeout": float("nan")},
            {"max_connections": 0},
            {"max_connections": True},
            {"max_connections": 129},
        ):
            with self.assertRaises(ValueError):
                SessionHttpServer(self.api, **args)
        for tokens in ({}, {"short": "p"}, {"x" * 32: ""}):
            with self.assertRaises(ValueError):
                token_authenticator(tokens)
        check = token_authenticator({"x" * 40: "p"})
        self.assertEqual(check("x" * 40), "p")
        self.assertIsNone(check("y" * 40))
        self.assertIsNone(check(None))
        with (
            patch.object(SessionHttpServer, "server_bind"),
            patch.object(SessionHttpServer, "server_activate"),
        ):
            server = SessionHttpServer(self.api, port=80)
            try:
                self.assertEqual(server.expected_host, "127.0.0.1")
                self.assertEqual(server.expected_origin, "http://127.0.0.1")
            finally:
                server.server_close()

    def test_response_timeout_does_not_issue_a_second_response(self):
        # Inject a response writer fault; no socket/process/native lifecycle.
        handler = SessionHandler.__new__(SessionHandler)
        handler.send_response = Mock()
        handler.send_header = Mock()
        handler.end_headers = Mock(side_effect=TimeoutError("slow client"))
        handler.wfile = Mock()
        handler._reply(200, {"status": "saved"})
        handler.send_response.assert_called_once_with(200)
        handler.wfile.write.assert_not_called()
        self.assertTrue(handler.close_connection)

    def read_bounded(self, server, path="/api/native/projects/project-a"):
        """GET through a bounded server; return (status or None, body, seconds)."""
        connection = http.client.HTTPConnection(
            "127.0.0.1", server.server_port, timeout=10
        )
        started = time.monotonic()
        try:
            connection.request(
                "GET",
                path,
                headers={
                    "Host": server.expected_host,
                    "Origin": server.expected_origin,
                    "Authorization": "Bearer " + self.token,
                },
            )
            response = connection.getresponse()
            return (
                response.status,
                json.loads(response.read()),
                time.monotonic() - started,
            )
        except (http.client.HTTPException, OSError):
            return None, None, time.monotonic() - started
        finally:
            connection.close()

    def test_local_verification_does_not_count_against_request_deadline(self):
        # A read whose marked local verification lasts past the request's own
        # deadline still answers; each request has its own meter.
        #
        # The countdown under test starts when the handler reaches the view,
        # not at accept: the server deadline is 30 s (so the unmarked prefix --
        # thread start, parsing, authentication -- can never use it up, however
        # slow the machine), and the view restarts this request's deadline at
        # 0.8 s from now with a fresh timer, then holds a marked pass until
        # 0.7 s after that point. Only RequestDeadline.left()'s exclusion of
        # the marked pass keeps the socket open; without it the restarted
        # timer closes it and the read gets no reply.
        #
        # Earlier versions failed intermittently with (None, None): the second
        # request was refused for lack of a connection slot (see below), and a
        # slow unmarked prefix could use up a short accept-time deadline.
        meters, late = [], []

        def view(credential, ref):
            meters.append(verification_clock.current())
            with server._deadline_lock:
                # The previous request's entry may not be released yet; this
                # request still carries its 30 s deadline, the latest one.
                request, (_, timer, deadline) = max(
                    server._deadlines.items(), key=lambda item: item[1][0]
                )
                timer.cancel()
                deadline.until = time.monotonic() + 0.8
                restarted = threading.Timer(0.8, server._expire, (request,))
                restarted.daemon = True
                server._deadlines[request] = (deadline.until, restarted, deadline)
                restarted.start()
            with verification_clock.local_verification(10):
                time.sleep(max(0.0, deadline.until + 0.7 - time.monotonic()))
            late.append(time.monotonic() - deadline.until)
            return {"status": "read", "ref": ref}

        self.api.view = Mock(side_effect=view)
        # Two slots: the first request's handler releases its slot only after
        # its reply is sent, so with one slot the second connection could
        # arrive first and be refused outright (also a (None, None) reply).
        server = self.bounded_server(timeout=30, cap=2)
        for _ in range(2):
            status, body, _ = self.read_bounded(server)
            self.assertEqual(
                (status, body), (200, {"status": "read", "ref": "project-a"})
            )
        # Both replies were produced after their restarted 0.8 s deadline.
        self.assertEqual(len(late), 2)
        self.assertTrue(all(seconds > 0.5 for seconds in late), late)
        self.assertIsInstance(meters[0], verification_clock.Meter)
        self.assertIsNot(meters[0], meters[1])

    def test_stuck_request_work_is_still_closed_at_the_deadline(self):
        # Unmarked work (a stuck callback or I/O) keeps the previous 0.8 s cap.
        released = threading.Event()

        def view(credential, ref):
            released.wait(3)
            return {"status": "late"}

        self.api.view = Mock(side_effect=view)
        server = self.bounded_server(timeout=0.8)
        status, _, seconds = self.read_bounded(server)
        released.set()
        self.assertIsNone(status)
        self.assertGreater(seconds, 0.6)
        self.assertLess(seconds, 2.0)

    def test_stuck_verification_is_closed_after_its_own_allowance(self):
        # A marked pass that never ends extends the deadline only by the
        # meter's allowance (0.5 s here), so the socket still closes.
        released = threading.Event()

        def view(credential, ref):
            with verification_clock.local_verification(1):
                released.wait(4)
            return {"status": "late"}

        self.api.view = Mock(side_effect=view)
        with (
            patch.object(verification_clock, "BASE_SECONDS", 0.5),
            patch.object(verification_clock, "PASS_SECONDS", 0.0),
            patch.object(verification_clock, "PER_FILE_SECONDS", 0.0),
        ):
            server = self.bounded_server(timeout=0.8)
            status, _, seconds = self.read_bounded(server)
        released.set()
        self.assertIsNone(status)
        self.assertGreater(seconds, 1.1)
        self.assertLess(seconds, 2.6)

    def test_verification_over_its_budget_fails_with_its_own_reason(self):
        # The allowance base is the request timeout (1 s here); a pass of
        # 1.3 s exceeds it and answers before the extended deadline (2 s).
        def view(credential, ref):
            with verification_clock.local_verification(1):
                time.sleep(1.3)
            return {"status": "read"}

        self.api.view = Mock(side_effect=view)
        with (
            patch.object(verification_clock, "BASE_SECONDS", 0.2),
            patch.object(verification_clock, "PASS_SECONDS", 0.0),
            patch.object(verification_clock, "PER_FILE_SECONDS", 0.0),
        ):
            server = self.bounded_server(timeout=1)
            status, body, _ = self.read_bounded(server)
        self.assertEqual(
            (status, body), (503, {"error": "local-verification-budget-exceeded"})
        )

    def test_write_requests_only_extend_the_deadline_never_fail_on_budget(self):
        # Review 2026-11-28 P1-1/P1-2: a write may verify after saving its
        # intent; a budget error there would leave execution-unknown. For
        # non-GET requests the meter only moves the deadline: a 1.3 s pass
        # over a 1 s allowance and past the 1 s request cap still answers.
        meters = []

        def answer(credential, ref, body):
            meters.append(verification_clock.current())
            with verification_clock.local_verification(1):
                time.sleep(1.3)
            return {"status": "saved"}

        self.api.answer = Mock(side_effect=answer)
        with (
            patch.object(verification_clock, "BASE_SECONDS", 0.2),
            patch.object(verification_clock, "PASS_SECONDS", 0.0),
            patch.object(verification_clock, "PER_FILE_SECONDS", 0.0),
            patch.object(verification_clock, "MAX_PASSES", 0),
        ):
            server = self.bounded_server(timeout=1)
            connection = http.client.HTTPConnection(
                "127.0.0.1", server.server_port, timeout=10
            )
            started = time.monotonic()
            try:
                connection.request(
                    "POST",
                    "/api/native/projects/project-a/answers",
                    body=b"{}",
                    headers={
                        "Host": server.expected_host,
                        "Origin": server.expected_origin,
                        "Authorization": "Bearer " + self.token,
                        "Content-Type": "application/json",
                    },
                )
                response = connection.getresponse()
                status, body = response.status, json.loads(response.read())
            finally:
                connection.close()
        self.assertEqual((status, body), (200, {"status": "saved"}))
        self.assertGreater(time.monotonic() - started, 1.2)
        self.assertFalse(meters[0].enforce)
        self.assertEqual(meters[0].snapshot()["passes"], 1)

    def test_session_read_over_budget_is_503_not_a_changed_source(self):
        # Review of 66c57004, P2-1: the session API rewrote any verifier error
        # as 409 source-check-failed, which reads like a changed file.
        p = self.project()
        original = self.api._projects[p.ref]

        def slow(binding):
            raise verification_clock.LocalVerificationBudgetExceeded(
                verification_clock.BUDGET_CODE
            )

        self.api._projects[p.ref] = (*original[:3], slow)
        status, body, _ = self.call("GET", "/api/native/projects/" + p.ref)
        self.assertEqual(
            (status, body), (503, {"error": "local-verification-budget-exceeded"})
        )

    def test_verification_inside_the_old_cap_never_fails_on_budget(self):
        # Review P1-1: a request that used to finish inside the absolute cap
        # (here 0.7 s of verification under a 2 s cap) must not turn into a
        # budget failure even when the file formula alone allows less (0.2 s).
        def view(credential, ref):
            with verification_clock.local_verification(1):
                time.sleep(0.7)
            return {"status": "read"}

        self.api.view = Mock(side_effect=view)
        with (
            patch.object(verification_clock, "BASE_SECONDS", 0.2),
            patch.object(verification_clock, "PASS_SECONDS", 0.0),
            patch.object(verification_clock, "PER_FILE_SECONDS", 0.0),
        ):
            server = self.bounded_server(timeout=2)
            status, body, _ = self.read_bounded(server)
        self.assertEqual((status, body), (200, {"status": "read"}))

    def test_deadline_timer_rearms_with_a_floor_during_a_late_pass(self):
        # Review P1-2: a pass that starts just before the deadline keeps left()
        # constant; the timer must not re-arm in a tight loop.
        def view(credential, ref):
            # Start the pass 200 ms before this request's own deadline (below
            # the 0.25 s floor, so an unfloored timer would spin), however long
            # parsing and authentication took. The margin absorbs sleep
            # overshoot on loaded CI runners (a 50 ms margin flaked on macOS).
            (until,) = [row[0] for row in server._deadlines.values()]
            time.sleep(max(0.0, until - 0.2 - time.monotonic()))
            with verification_clock.local_verification(1):
                time.sleep(1.5)
            return {"status": "read"}

        self.api.view = Mock(side_effect=view)
        server = self.bounded_server(timeout=1.0)
        calls = []
        original = server._expire

        def counted(request):
            calls.append(time.monotonic())
            return original(request)

        server._expire = counted
        status, body, _ = self.read_bounded(server)
        self.assertEqual((status, body), (200, {"status": "read"}))
        # 1.5 s at a 0.25 s floor is about 7 timer runs; a tight loop is far more.
        self.assertLessEqual(len(calls), 10)

    def test_request_deadline_hard_bound_and_raw_float_are_kept(self):
        with patch.object(verification_clock, "MAX_SECONDS", 7.0):
            deadline = RequestDeadline(30)
        self.assertAlmostEqual(deadline.hard - deadline.until, 7.0)
        self.assertLessEqual(deadline.left(), 30)
        with verification_clock.metering(deadline.meter):
            with verification_clock.local_verification(1):
                time.sleep(0.2)
        self.assertGreater(deadline.left(), 29.9)


if __name__ == "__main__":
    unittest.main()
