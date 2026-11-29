"""Start-Wiki.ps1 -Real (batch reading, task 2).

Runs the real script through powershell. Nothing is started: every case either stops before anything is created
or uses -PrintCommand, which prints the command line and exits. No model, no network, no real run.
Output is checked through the plain-ASCII marker lines ([real-...], ARA-...) because the console code page of a
captured PowerShell is not UTF-8.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import unittest

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "Start-Wiki.ps1"
REPO = HERE.parent
POWERSHELL = shutil.which("powershell")
MARKER = "SECRET-MARKER-9f3a"
REAL_ITEMS = ("DataDir", "QueryRuntime", "QueryRuntimeSha256", "Codex", "CodexHome", "RunLimits", "Model")
PROJECTS_ROOT_LIMIT = 60  # doctor.ps1 refuses a data directory whose <DataDir>/projects is longer than this


def short_temp_dir(prefix="sw"):
    """A temporary directory with a short path. doctor.ps1 refuses a projects root over 60 characters (do not relax that),
    and the GitHub runner's own TEMP (C:/Users/runneradmin/AppData/Local/Temp) is 39 characters before the random name
    and <dir>/d/projects are added. So make it directly under a drive root; if that is not writable, use the system temp."""
    drive = os.environ.get("SystemDrive") or os.path.splitdrive(tempfile.gettempdir())[0] or "C:"
    try:
        return tempfile.mkdtemp(prefix=prefix, dir=drive + "\\")
    except OSError:
        return tempfile.mkdtemp(prefix=prefix)


def assert_short_enough(test, root, tail="d\\projects"):
    """The next too-long path fails here with a reason, not as a dozen doctor failures."""
    projects = os.path.join(str(root), tail)
    test.assertLessEqual(len(projects), PROJECTS_ROOT_LIMIT,
                         "the test data directory %r is %d characters, doctor.ps1 allows %d: make the temporary root shorter "
                         "(tempdir is %r)" % (projects, len(projects), PROJECTS_ROOT_LIMIT, tempfile.gettempdir()))


@unittest.skipUnless(POWERSHELL and os.name == "nt", "needs Windows PowerShell")
class StartWikiRealTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(short_temp_dir("sw"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        assert_short_enough(self, self.tmp)
        self.data = self.tmp / "d"
        self.data.mkdir()
        self.mat = self.data / "materials"
        self.mat.mkdir()
        self.home = self.tmp / "home"
        self.home.mkdir()
        (self.home / "config.toml").write_text("token = '" + MARKER + "'\n")
        self.query = self.tmp / "q.json"
        self.query.write_text('{"note": "' + MARKER + '"}')
        self.sha = hashlib.sha256(self.query.read_bytes()).hexdigest()
        self.codex = self.tmp / "codex.exe"
        self.codex.write_bytes(b"")
        self.limits = self.tmp / "lim.json"
        self.limits.write_text('{"model_calls":3,"search_calls":4,"source_reads":5,"rounds":2,"seconds":600}')
        self.entries_before = set(self.data.iterdir())

    def values(self):
        return {"DataDir": str(self.data), "QueryRuntime": str(self.query), "QueryRuntimeSha256": self.sha,
                "Codex": str(self.codex), "CodexHome": str(self.home), "RunLimits": str(self.limits), "Model": "gpt-x"}

    def run_script(self, args, stdin=subprocess.DEVNULL, timeout=180):
        cmd = [POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(SCRIPT), *args]
        done = subprocess.run(cmd, stdin=stdin, capture_output=True, timeout=timeout, cwd=str(REPO), env=getattr(self, "ENV", None))
        return done.returncode, done.stdout.decode("utf-8", "replace") + done.stderr.decode("utf-8", "replace")

    def real_args(self, skip=(), extra=()):
        out = ["-Real", "-Python", sys.executable]
        for key, value in self.values().items():
            if key not in skip:
                out += ["-" + key, value]
        return out + list(extra)

    def assert_nothing_created(self):
        self.assertEqual(set(self.data.iterdir()), self.entries_before, "no directory or state file was created")

    # ---- missing items -------------------------------------------------------------------------------
    def test_each_missing_item_stops_with_exit_2_and_creates_nothing(self):
        for item in REAL_ITEMS:
            with self.subTest(missing=item):
                code, out = self.run_script(self.real_args(skip=(item,), extra=["-ConfirmReal", "START-REAL"]))
                self.assertEqual(code, 2, out)
                self.assertIn("[real-missing:" + item + "]", out)
                self.assertEqual(re.findall(r"\[real-missing:(\w+)\]", out), [item], "only the missing one is named")
                self.assertNotIn("ARA-REAL-CONFIRMED", out)
                self.assertNotIn("ARA-COMMAND", out)
                self.assert_nothing_created()

    def test_bare_real_names_every_item(self):
        code, out = self.run_script(["-Real"])
        self.assertEqual(code, 2, out)
        self.assertEqual(re.findall(r"\[real-missing:(\w+)\]", out), list(REAL_ITEMS))

    def test_zero_quota_run_limits_file_is_refused(self):
        values = self.values()
        values["RunLimits"] = str(HERE / "zero-limits.json")
        args = ["-Real", "-Python", sys.executable, "-ConfirmReal", "START-REAL"]
        for key, value in values.items():
            args += ["-" + key, value]
        code, out = self.run_script(args)
        self.assertEqual(code, 2, out)
        self.assertIn("[real-zero-limits]", out)
        self.assertNotIn("ARA-REAL-CONFIRMED", out)

    def test_missing_files_are_reported_and_nothing_is_created(self):
        self.codex.unlink()
        code, out = self.run_script(self.real_args(extra=["-ConfirmReal", "START-REAL"]))
        self.assertEqual(code, 2, out)
        self.assertIn("[real-not-found:Codex]", out)
        self.assertNotIn("ARA-REAL-CONFIRMED", out)

    def test_materials_root_must_already_exist(self):
        self.mat.rmdir()
        code, out = self.run_script(self.real_args(extra=["-ConfirmReal", "START-REAL"]))
        self.assertEqual(code, 2, out)
        self.assertIn("[real-not-found:MaterialsRoot]", out)
        self.assertFalse(self.mat.exists(), "the script does not create it")

    # ---- hash ----------------------------------------------------------------------------------------
    def test_wrong_sha256_is_refused(self):
        self.sha = "0" * 64
        code, out = self.run_script(self.real_args(extra=["-ConfirmReal", "START-REAL"]))
        self.assertEqual(code, 2, out)
        self.assertIn("[real-sha-mismatch]", out)
        self.assertNotIn("ARA-REAL-CONFIRMED", out)
        self.assert_nothing_created()

    def test_sha256_is_case_insensitive_and_checks_the_file_bytes(self):
        self.sha = self.sha.upper()
        code, out = self.run_script(self.real_args(extra=["-ConfirmReal", "START-REAL", "-PrintCommand"]))
        self.assertEqual(code, 0, out)
        self.query.write_text('{"note": "changed"}')
        code, out = self.run_script(self.real_args(extra=["-ConfirmReal", "START-REAL", "-PrintCommand"]))
        self.assertEqual(code, 2, out)
        self.assertIn("[real-sha-mismatch]", out)

    # ---- confirmation --------------------------------------------------------------------------------
    def test_wrong_or_missing_confirmation_word_starts_nothing(self):
        for word in ("start-real", "YES", "START-REAL "):
            with self.subTest(word=word):
                code, out = self.run_script(self.real_args(extra=["-ConfirmReal", word, "-PrintCommand"]))
                self.assertEqual(code, 1, out)
                self.assertIn("[real-declined]", out)
                self.assertNotIn("ARA-COMMAND", out)
                self.assertNotIn("ARA-REAL-CONFIRMED", out)
                self.assert_nothing_created()
        code, out = self.run_script(self.real_args(extra=["-PrintCommand"]), stdin=subprocess.DEVNULL)
        self.assertEqual(code, 1, "no answer on stdin is a refusal: " + out)
        self.assertNotIn("ARA-COMMAND", out)

    def test_confirmation_shows_network_model_and_the_five_limits(self):
        code, out = self.run_script(self.real_args(extra=["-ConfirmReal", "START-REAL", "-PrintCommand"]))
        self.assertEqual(code, 0, out)
        self.assertIn("ARA-REAL-NETWORK: yes", out)
        self.assertIn("ARA-REAL-MODEL-CALLS: yes model=gpt-x", out)
        self.assertIn("ARA-REAL-LIMITS: model_calls=3 search_calls=4 source_reads=5 rounds=2 seconds=600", out)
        self.assertLess(out.index("ARA-REAL-LIMITS"), out.index("ARA-REAL-CONFIRMED"), "limits are shown before the word counts")

    def test_script_never_prints_file_contents(self):
        code, out = self.run_script(self.real_args(extra=["-ConfirmReal", "START-REAL", "-PrintCommand"]))
        self.assertEqual(code, 0, out)
        self.assertNotIn(MARKER, out)

    def test_script_text_does_not_read_config_codex_or_credentials(self):
        text = SCRIPT.read_text(encoding="utf-8-sig")
        reads = [line for line in text.splitlines() if re.search(r"Get-Content|ReadAll|\[System\.IO\.File\]::Open", line)]
        for line in reads:
            self.assertNotRegex(line, r"RealQueryRuntime|RealCodex|CodexHome|config\.toml|auth", line)
        self.assertNotRegex(text, r"(?i)api[_-]?key|password|secret|bearer")

    # ---- the command line ------------------------------------------------------------------------------
    def expected_zero(self, port=8765):
        helper = REPO / "plugins" / "auto-research-agent" / "cli" / "research_workspace_native" / "atlas_local_source.py"
        helper_sha = hashlib.sha256(helper.read_bytes()).hexdigest()
        d = os.path.normpath(str(self.data))
        return ('-X utf8 "' + str(HERE / "run_v9.py") + '" --repo "' + str(REPO) + '" --source-helper-sha256 ' + helper_sha +
                ' --projects-root "' + os.path.join(d, "projects") + '" --ui-state-root "' + os.path.join(d, "ui-state") +
                '" --incoming-root "' + os.path.join(d, "incoming") + '" --run-limits "' + str(HERE / "zero-limits.json") +
                '" --port ' + str(port))

    def command_of(self, out):
        lines = [line for line in out.splitlines() if line.startswith("ARA-COMMAND: ")]
        self.assertEqual(len(lines), 1, out)
        return lines[0][len("ARA-COMMAND: "):]

    def test_correct_word_builds_the_real_command_line(self):
        code, out = self.run_script(self.real_args(extra=["-ConfirmReal", "START-REAL", "-PrintCommand", "-Port", "8800"]))
        self.assertEqual(code, 0, out)
        self.assertIn("ARA-MODE: real", out)
        line = self.command_of(out)
        d = os.path.normpath(str(self.data))
        zero_part = self.expected_zero(8800).replace(str(HERE / "zero-limits.json"), str(self.limits))
        self.assertTrue(line.endswith(zero_part + ' --stage1-query-runtime "' + str(self.query) + '" --stage1-query-runtime-sha256 ' + self.sha +
                                      ' --stage1-materials-root "' + os.path.join(d, "materials") + '" --enable-public-sources --enable-content-model'
                                      ' --model gpt-x --codex "' + str(self.codex) + '" --codex-home "' + str(self.home) + '"'), line)
        self.assertNotIn('--enable-stage1-run', line, 'the run grant registration is off unless asked for')
        self.assertIn('ARA-REAL-RUN-GRANT: no', out)
        self.assertNotIn("zero-limits", line)
        self.assert_nothing_created()

    def test_enable_run_grant_is_an_explicit_switch_with_its_own_confirmation_line(self):
        code, out = self.run_script(self.real_args(extra=["-ConfirmReal", "START-REAL", "-PrintCommand", "-EnableRunGrant"]))
        self.assertEqual(code, 0, out)
        self.assertTrue(self.command_of(out).endswith(' --codex-home "' + str(self.home) + '" --enable-stage1-run'), out)
        self.assertIn("ARA-REAL-RUN-GRANT: yes", out)
        self.assertIn("-EnableRunGrant", out, "the confirmation names the switch on its own line")
        code, out = self.run_script(self.real_args(extra=["-ConfirmReal", "START-REAL", "-PrintCommand"]))
        self.assertNotIn("--enable-stage1-run", out)
        self.assertNotIn("ARA-REAL-RUN-GRANT: yes", out)

    def test_materials_root_option_is_passed(self):
        other = self.tmp / "m2"
        other.mkdir()
        code, out = self.run_script(self.real_args(extra=["-ConfirmReal", "START-REAL", "-PrintCommand", "-MaterialsRoot", str(other)]))
        self.assertEqual(code, 0, out)
        self.assertIn('--stage1-materials-root "' + str(other) + '"', self.command_of(out))

    def test_zero_quota_command_line_is_unchanged(self):
        code, out = self.run_script(["-PrintCommand", "-Python", sys.executable, "-DataDir", str(self.data)])
        self.assertEqual(code, 0, out)
        self.assertIn("ARA-MODE: zero-quota", out)
        self.assertEqual(self.command_of(out), '"' + sys.executable + '" ' + self.expected_zero())
        self.assertNotRegex(out, r"START-REAL|ARA-REAL")
        self.assert_nothing_created()

    def test_zero_quota_ignores_the_real_only_options(self):
        args = ["-PrintCommand", "-Python", sys.executable, "-DataDir", str(self.data), "-Codex", str(self.codex), "-Model", "gpt-x",
                "-QueryRuntime", str(self.query), "-RunLimits", str(self.limits)]
        code, out = self.run_script(args)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.command_of(out), '"' + sys.executable + '" ' + self.expected_zero())

    def test_enable_run_grant_without_real_is_refused_not_ignored(self):
        code, out = self.run_script(["-PrintCommand", "-Python", sys.executable, "-DataDir", str(self.data), "-EnableRunGrant"])
        self.assertEqual(code, 2, out)
        self.assertIn("[run-grant-needs-real]", out)
        self.assertNotIn("--enable-stage1-run", out)
        self.assert_nothing_created()


@unittest.skipUnless(POWERSHELL and os.name == "nt", "needs Windows PowerShell")
class StartWikiRunningInstanceTests(unittest.TestCase):
    """A fake 'Wiki' (a tiny HTTP server whose command line carries run_v9.py and --projects-root) plus a state file."""

    setUp = StartWikiRealTests.setUp
    values = StartWikiRealTests.values
    run_script = StartWikiRealTests.run_script
    real_args = StartWikiRealTests.real_args

    def start_fake(self, data, mode):
        sock = None
        for port in range(62482, 62498):
            probe = socket.socket()
            try:
                probe.bind(("127.0.0.1", port))
                probe.close()
                break
            except OSError:
                probe.close()
        else:
            self.skipTest("no free port in 62482-62497")
        root = os.path.join(os.path.normpath(str(data)), "projects")
        code = "import http.server;http.server.HTTPServer(('127.0.0.1',%d),http.server.SimpleHTTPRequestHandler).serve_forever()" % port
        cmdline = '"%s" -c "%s" "%s" --projects-root "%s"' % (sys.executable, code, HERE / "run_v9.py", root)
        proc = subprocess.Popen(cmdline, cwd=str(data), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        def stop():
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
            proc.wait(timeout=15)
        self.addCleanup(stop)
        for _ in range(60):
            try:
                if urllib.request.urlopen("http://127.0.0.1:%d/" % port, timeout=2).status == 200:
                    break
            except Exception:
                time.sleep(0.5)
        else:
            self.fail("fake wiki did not answer")
        ft = subprocess.run([POWERSHELL, "-NoProfile", "-Command", "[System.Diagnostics.Process]::GetProcessById(%d).StartTime.ToFileTimeUtc()" % proc.pid],
                            capture_output=True, text=True, env=getattr(self, "ENV", None)).stdout.strip()
        launcher = Path(data) / "launcher"
        launcher.mkdir(exist_ok=True)
        (launcher / "wiki.json").write_text(json.dumps({"pid": proc.pid, "process_started_filetime": int(ft), "port": port,
                                                        "url": "http://127.0.0.1:%d/" % port, "data_dir": str(data), "mode": mode}))
        return port

    def test_real_never_reuses_a_running_wiki_whatever_its_mode(self):
        for mode in ("real", "zero-quota"):
            with self.subTest(mode=mode):
                self.start_fake(self.data, mode)
                code, out = self.run_script(self.real_args(extra=["-ConfirmReal", "START-REAL", "-PrintCommand"]))
                self.assertEqual(code, 1, out)
                self.assertIn("[real-already-running]", out)
                self.assertNotIn("ARA-REAL-CONFIRMED", out, "refused before the confirmation counts")
                self.assertNotIn("ARA-COMMAND", out)

    def test_zero_quota_start_refuses_a_running_real_wiki_and_reuses_a_zero_one(self):
        self.start_fake(self.data, "real")
        code, out = self.run_script(["-Python", sys.executable, "-DataDir", str(self.data)])
        self.assertEqual(code, 1, out)
        self.assertIn("[mode-mismatch]", out)
        (self.data / "launcher" / "wiki.json").unlink()
        self.start_fake(self.data, "zero-quota")
        code, out = self.run_script(["-Python", sys.executable, "-DataDir", str(self.data)])
        self.assertEqual(code, 0, out)
        self.assertNotIn("[mode-mismatch]", out)


def ps7_shadowed_env():
    """The GitHub windows runner starts test steps in pwsh 7, so powershell.exe 5.1 inherits a PSModulePath whose first
    entries are PowerShell 7 modules of the same names (Core edition, PowerShellVersion 7.0). 5.1 cannot load them and
    does not fall back: Get-FileHash and Get-CimInstance are then 'not recognized' (run 46258287386). These manifests
    reproduce that locally without PowerShell 7."""
    root = Path(tempfile.mkdtemp(prefix="ps7shadow"))
    for name, functions, cmdlets in (("Microsoft.PowerShell.Utility", "'Get-FileHash'", "'ConvertFrom-Json'"),
                                     ("CimCmdlets", "", "'Get-CimInstance'"),
                                     ("Microsoft.PowerShell.Management", "", "'Get-Process'")):
        d = root / name / "7.0.0.0"
        d.mkdir(parents=True)
        (d / (name + ".psd1")).write_text(
            "@{ GUID='1da87e53-152b-403e-98dc-74d7b4d63d59'; ModuleVersion='7.0.0.0'; CompatiblePSEditions=@('Core');"
            " PowerShellVersion='7.0'; FunctionsToExport=@(" + functions + "); CmdletsToExport=@(" + cmdlets + ") }\n",
            encoding="utf-8")
    env = dict(os.environ)
    env["PSModulePath"] = str(root) + os.pathsep + env.get("PSModulePath", "")
    return root, env


@unittest.skipUnless(POWERSHELL and os.name == "nt", "needs Windows PowerShell")
class StartWikiUnderPs7ModulePathTests(unittest.TestCase):
    """The same launcher paths with the runner's inherited PowerShell 7 module path."""

    @classmethod
    def setUpClass(cls):
        cls.shadow, cls.ENV = ps7_shadowed_env()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.shadow, True)

    setUp = StartWikiRealTests.setUp
    values = StartWikiRealTests.values
    run_script = StartWikiRealTests.run_script
    real_args = StartWikiRealTests.real_args
    assert_nothing_created = StartWikiRealTests.assert_nothing_created
    command_of = StartWikiRealTests.command_of
    expected_zero = StartWikiRealTests.expected_zero

    def test_the_shadow_really_hides_get_filehash(self):
        done = subprocess.run([POWERSHELL, "-NoProfile", "-Command", "Get-FileHash -LiteralPath $PSHOME\\powershell.exe"],
                              capture_output=True, env=self.ENV)
        self.assertIn(b"Get-FileHash", done.stdout + done.stderr, "the reproduction no longer reproduces")

    test_zero_quota_command_line_is_unchanged = StartWikiRealTests.test_zero_quota_command_line_is_unchanged
    test_correct_word_builds_the_real_command_line = StartWikiRealTests.test_correct_word_builds_the_real_command_line
    test_wrong_sha256_is_refused = StartWikiRealTests.test_wrong_sha256_is_refused


@unittest.skipUnless(POWERSHELL and os.name == "nt", "needs Windows PowerShell")
class StartWikiRunningInstanceUnderPs7ModulePathTests(StartWikiRunningInstanceTests):
    """Running-instance proof reads process facts; it must work with the runner's module path too."""

    @classmethod
    def setUpClass(cls):
        cls.shadow, cls.ENV = ps7_shadowed_env()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.shadow, True)


if __name__ == "__main__":
    unittest.main()
