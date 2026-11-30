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
                                      ' --model gpt-x --codex "' + str(self.codex) + '" --codex-home "' + str(self.home) + '"'
                                      ' --source-cap-seconds 300 --model-cap-seconds 600'), line)
        self.assertNotIn('--enable-stage1-run', line, 'the run grant registration is off unless asked for')
        self.assertIn('ARA-REAL-RUN-GRANT: no', out)
        self.assertNotIn("zero-limits", line)
        self.assert_nothing_created()

    def test_source_cap_defaults_to_300_and_can_be_lowered_within_range(self):
        base = ["-ConfirmReal", "START-REAL", "-PrintCommand"]
        code, out = self.run_script(self.real_args(extra=base))
        self.assertEqual(code, 0, out)
        self.assertIn(" --source-cap-seconds 300", self.command_of(out))
        code, out = self.run_script(self.real_args(extra=base + ["-SourceCapSeconds", "120"]))
        self.assertEqual(code, 0, out)
        self.assertIn(" --source-cap-seconds 120", self.command_of(out))
        for bad in ("0", "301"):
            code, out = self.run_script(self.real_args(extra=base + ["-SourceCapSeconds", bad]))
            self.assertNotEqual(code, 0, out)
            self.assertNotIn("ARA-COMMAND: ", out)

    def test_model_cap_defaults_to_600_and_can_be_lowered_within_range(self):
        base = ["-ConfirmReal", "START-REAL", "-PrintCommand"]
        code, out = self.run_script(self.real_args(extra=base))
        self.assertEqual(code, 0, out)
        self.assertIn(" --model-cap-seconds 600", self.command_of(out))
        code, out = self.run_script(self.real_args(extra=base + ["-ModelCapSeconds", "300"]))
        self.assertEqual(code, 0, out)
        self.assertIn(" --model-cap-seconds 300", self.command_of(out))

    def test_out_of_range_caps_give_a_readable_message_and_start_nothing(self):
        base = ["-ConfirmReal", "START-REAL", "-PrintCommand"]
        cases = (("-SourceCapSeconds", "0", "real-bad-source-cap"), ("-SourceCapSeconds", "301", "real-bad-source-cap"),
                 ("-ModelCapSeconds", "0", "real-bad-model-cap"), ("-ModelCapSeconds", "601", "real-bad-model-cap"),
                 ("-SourceCapSeconds", "abc", "real-bad-source-cap"), ("-SourceCapSeconds", "99999999999999", "real-bad-source-cap"),
                 ("-ModelCapSeconds", "abc", "real-bad-model-cap"), ("-ModelCapSeconds", "-5", "real-bad-model-cap"),
                 ("-ModelCapSeconds", "99999999999999", "real-bad-model-cap"))
        for name, bad, tag in cases:
            code, out = self.run_script(self.real_args(extra=base + [name, bad]))
            self.assertEqual(code, 2, out)
            self.assertIn(tag, out)
            self.assertIn("300" if "source" in tag else "600", out, "the message names the upper limit")
            self.assertNotIn("ARA-COMMAND: ", out)
        self.assert_nothing_created()

    def test_seconds_hint_shows_the_formula_when_run_limits_are_too_small_and_never_blocks(self):
        # 3 model calls, 5 source reads, 600 s total: need 600 + 5 * (600 + 300) = 5100 s.
        code, out = self.run_script(self.real_args(extra=["-ConfirmReal", "START-REAL", "-PrintCommand"]))
        self.assertEqual(code, 0, out)
        self.assertIn("ARA-REAL-SECONDS-HINT: have=600 need=5100", out)
        self.assertIn("ARA-COMMAND: ", out)
        self.limits.write_text('{"model_calls":3,"search_calls":4,"source_reads":5,"rounds":2,"seconds":5100}')
        code, out = self.run_script(self.real_args(extra=["-ConfirmReal", "START-REAL", "-PrintCommand"]))
        self.assertEqual(code, 0, out)
        self.assertNotIn("ARA-REAL-SECONDS-HINT", out)

    def test_enable_run_grant_is_an_explicit_switch_with_its_own_confirmation_line(self):
        code, out = self.run_script(self.real_args(extra=["-ConfirmReal", "START-REAL", "-PrintCommand", "-EnableRunGrant"]))
        self.assertEqual(code, 0, out)
        self.assertTrue(self.command_of(out).endswith(' --source-cap-seconds 300 --model-cap-seconds 600 --enable-stage1-run'), out)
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


SHADOWED_UTILITY = ("ConvertFrom-Json", "ConvertTo-Json")  # beside the function Get-FileHash
SHADOWED_MANAGEMENT = ("Get-Process",)
SHADOWED_CIM = ("Get-CimInstance",)
# Everything the two scripts call from these modules. Hiding all of a module's names (see hide_whole_module below) is the only
# way to keep a command hidden for the whole run: Windows PowerShell loads the real module when it resolves ANY name the
# shadow manifest does not list, and from then on every command of that module is found again.
UTILITY_USED = ("Get-Date", "Invoke-WebRequest", "New-Object", "Read-Host", "Select-Object", "Select-String", "Start-Sleep", "Write-Host")
MANAGEMENT_USED = ("Get-Content", "Join-Path", "Move-Item", "New-Item", "Remove-Item", "Resolve-Path", "Start-Process", "Test-Path")


def ps7_shadowed_env(hide_whole_module=()):
    """The GitHub windows runner starts test steps in pwsh 7, so powershell.exe 5.1 inherits a PSModulePath whose first
    entries are PowerShell 7 modules of the same names (Core edition, PowerShellVersion 7.0). 5.1 cannot load them and
    does not fall back: Get-FileHash and Get-CimInstance are then 'not recognized' (run 46258287386). These manifests
    reproduce that locally without PowerShell 7. By default only the commands the scripts used to call are hidden, and
    only until the real module has been loaded by another command (see above), so this reproduces the situation but is not
    proof by itself: test_scripts_do_not_call_the_hidden_commands checks the script text. hide_whole_module=('Utility',)
    and/or ('Management',) hide every command the scripts use from that module, for the whole run."""
    root = Path(tempfile.mkdtemp(prefix="ps7shadow"))
    quote = lambda names: ",".join("'" + n + "'" for n in names)
    utility = SHADOWED_UTILITY + (UTILITY_USED if "Utility" in hide_whole_module else ())
    management = SHADOWED_MANAGEMENT + (MANAGEMENT_USED if "Management" in hide_whole_module else ())
    for name, functions, cmdlets in (("Microsoft.PowerShell.Utility", ("Get-FileHash",), utility),
                                     ("CimCmdlets", (), SHADOWED_CIM),
                                     ("Microsoft.PowerShell.Management", (), management)):
        d = root / name / "7.0.0.0"
        d.mkdir(parents=True)
        (d / (name + ".psd1")).write_text(
            "@{ GUID='1da87e53-152b-403e-98dc-74d7b4d63d59'; ModuleVersion='7.0.0.0'; CompatiblePSEditions=@('Core');"
            " PowerShellVersion='7.0'; FunctionsToExport=@(" + quote(functions) + "); CmdletsToExport=@(" + quote(cmdlets) + ") }\n",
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


# ---- commands that used to be hidden, and what the scripts do when a command they still need is missing --------------
FORBIDDEN_COMMANDS = ("ConvertFrom-Json", "ConvertTo-Json", "Get-Process", "Get-FileHash", "Get-CimInstance")

AST_PROBE = """
$ErrorActionPreference = 'Stop'
foreach ($file in '%s', '%s') {
    $ast = [System.Management.Automation.Language.Parser]::ParseFile($file, [ref]$null, [ref]$null)
    $used = @($ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.CommandAst] }, $true) | ForEach-Object { $_.GetCommandName() } | Where-Object { $_ } | Sort-Object -Unique)
    $listed = @()
    foreach ($assign in $ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.AssignmentStatementAst] -and $n.Left.Extent.Text -match '^[$](needed|Needed)Commands$' }, $true)) {
        $listed += @($assign.Right.FindAll({ param($n) $n -is [System.Management.Automation.Language.StringConstantExpressionAst] }, $true) | ForEach-Object { $_.Value })
    }
    $risky = @($used | Where-Object { $c = Get-Command $_ -ErrorAction SilentlyContinue; $c -and $c.ModuleName -in 'Microsoft.PowerShell.Utility', 'Microsoft.PowerShell.Management' })
    'FILE ' + (Split-Path $file -Leaf)
    'USED ' + ($used -join ',')
    'LISTED ' + ($listed -join ',')
    'RISKY ' + ($risky -join ',')
}
"""


@unittest.skipUnless(POWERSHELL and os.name == "nt", "needs Windows PowerShell")
class ScriptTextTests(unittest.TestCase):
    def facts(self):
        command = AST_PROBE % (SCRIPT, HERE / "doctor.ps1")
        done = subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command], capture_output=True, timeout=120)
        out = done.stdout.decode("utf-8", "replace")
        self.assertEqual(done.returncode, 0, out + done.stderr.decode("utf-8", "replace"))
        result, current = {}, None
        for line in out.splitlines():
            key, _, value = line.strip().partition(" ")
            if key == "FILE":
                current = result.setdefault(value, {})
            elif current is not None:
                current[key] = [x for x in value.split(",") if x]
        return result

    def test_scripts_do_not_call_the_hidden_commands(self):
        for name, facts in self.facts().items():
            with self.subTest(script=name):
                self.assertEqual([c for c in facts["USED"] if c in FORBIDDEN_COMMANDS], [])

    def test_every_utility_or_management_command_is_in_the_up_front_check(self):
        for name, facts in self.facts().items():
            with self.subTest(script=name):
                self.assertTrue(facts["LISTED"], "no $NeededCommands list found")
                self.assertEqual(sorted(set(facts["RISKY"]) - set(facts["LISTED"])), [], "called but not checked first")


@unittest.skipUnless(POWERSHELL and os.name == "nt", "needs Windows PowerShell")
class ShadowReproductionTests(unittest.TestCase):
    def test_the_default_shadow_hides_what_it_says_when_nothing_else_ran_first(self):
        shadow, env = ps7_shadowed_env()
        try:
            names = ("Get-FileHash", "Get-CimInstance", "ConvertFrom-Json", "ConvertTo-Json", "Get-Process")
            command = "foreach ($c in %s) { $c + '=' + [bool](Get-Command $c -ErrorAction SilentlyContinue) }" % ",".join("'" + n + "'" for n in names)
            done = subprocess.run([POWERSHELL, "-NoProfile", "-Command", command], capture_output=True, env=env)
        finally:
            shutil.rmtree(shadow, True)
        out = done.stdout.decode("utf-8", "replace")
        for name in names:
            self.assertIn(name + "=False", out, "the reproduction no longer hides " + name)


HELPER_LOADER = """
$ErrorActionPreference = 'Stop'
$ast = [System.Management.Automation.Language.Parser]::ParseInput([System.IO.File]::ReadAllText('%s'), [ref]$null, [ref]$null)
foreach ($name in %s) {
    $fn = $ast.Find({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq $name }, $true)
    if ($fn) { Invoke-Expression $fn.Extent.Text }
}
"""
INSTANCE_FUNCTIONS = "'New-JsonSerializer','ConvertTo-PlainObject','ConvertFrom-JsonText','ConvertTo-JsonText','Get-ProcessLiveness','Test-Contains','Get-ListenerPids','Get-TreePids','Test-WikiResponds','Get-InstanceState'"


@unittest.skipUnless(POWERSHELL and os.name == "nt", "needs Windows PowerShell")
class JsonAndProcessHelperTests(unittest.TestCase):
    """The .NET helpers that replace ConvertFrom-Json / ConvertTo-Json / Get-Process, loaded out of Start-Wiki.ps1."""

    def run_ps(self, body, functions=INSTANCE_FUNCTIONS):
        command = HELPER_LOADER % (SCRIPT, functions) + body
        done = subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command], capture_output=True, timeout=120)
        return done.returncode, done.stdout.decode("utf-8", "replace") + done.stderr.decode("utf-8", "replace")

    def test_json_helpers_behave_like_the_cmdlets_the_scripts_used(self):
        code, out = self.run_ps(
            "$o = ConvertFrom-JsonText '{\"v\":[3,11,9],\"missing\":[],\"one\":[7],\"n\":{\"a\":1},\"big\":9999999999,\"f\":1.5}'\n"
            "'v=' + ($o.v -join '.'); 'missing=' + @($o.missing).Count; 'one=' + @($o.one).Count + ',' + $o.one.GetType().Name; "
            "'a=' + $o.n.a + ',' + $o.n.a.GetType().Name; 'big=' + $o.big.GetType().Name; 'f=' + ($o.f -is [int]); "
            "'names=' + (@($o.PSObject.Properties.Name) -join ',')\n"
            "$st = [ordered]@{ pid = 7; process_started_filetime = [long]134404387408399530; mode = 'real'; data_dir = 'C:\\ara' }\n"
            "$j = ConvertTo-JsonText $st; 'json=' + $j; $b = ConvertFrom-JsonText $j; 'back=' + $b.process_started_filetime + ',' + $b.data_dir")
        self.assertEqual(code, 0, out)
        for line in ("v=3.11.9", "missing=0", "one=1,Object[]", "a=1,Int32", "big=Int64", "f=False", "names=v,missing,one,n,big,f"):
            self.assertIn(line, out)
        parsed = json.loads(re.search(r"^json=(.*)$", out, re.M).group(1))
        self.assertEqual(parsed, {"pid": 7, "process_started_filetime": 134404387408399530, "mode": "real", "data_dir": "C:\\ara"})
        self.assertIn("back=134404387408399530,C:\\ara", out)

    def test_broken_json_raises_instead_of_returning_nothing(self):
        code, out = self.run_ps("try { $r = ConvertFrom-JsonText 'not json'; 'NO-ERROR' } catch { 'RAISED' }")
        self.assertIn("RAISED", out)
        self.assertNotIn("NO-ERROR", out)

    def test_liveness_tells_alive_from_gone(self):
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: (proc.kill(), proc.wait(timeout=15)))
        code, out = self.run_ps("'alive=' + (Get-ProcessLiveness %d)" % proc.pid)
        self.assertIn("alive=alive", out, out)
        proc.kill()
        proc.wait(timeout=15)
        code, out = self.run_ps("'gone=' + (Get-ProcessLiveness %d)" % proc.pid)
        self.assertIn("gone=gone", out, out)


@unittest.skipUnless(POWERSHELL and os.name == "nt", "needs Windows PowerShell")
class InstanceStateWhenProcessFactsAreWrongTests(unittest.TestCase):
    """Get-InstanceState with the process lookup answering 'no such process' (or failing) for a process that is alive.
    On the runner the lookup used to fail inside a catch and answer $null; a recorded live Wiki then counted as 'stale', and
    -Stop / a new start deleted the record. It must say 'unknown' (hands off) unless the process is really gone."""

    def setUp(self):
        self.tmp = Path(short_temp_dir("is"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: (self.proc.kill(), self.proc.wait(timeout=15)))

    def status(self, pid, override):
        ft = subprocess.run([POWERSHELL, "-NoProfile", "-Command", "[System.Diagnostics.Process]::GetProcessById(%d).StartTime.ToFileTimeUtc()" % self.proc.pid],
                            capture_output=True, text=True).stdout.strip()
        state = self.tmp / "wiki.json"
        state.write_text(json.dumps({"pid": pid, "process_started_filetime": int(ft), "port": 62499, "mode": "zero-quota"}))
        body = ("$StateFile = '%s'; $RunV9 = '%s'; $ProjectsRoot = '%s'\n%s\n$r = Get-InstanceState; 'STATUS=' + $r.Status; 'REASON=' + $r.Reason"
                % (state, HERE / "run_v9.py", self.tmp / "projects", override))
        command = HELPER_LOADER % (SCRIPT, INSTANCE_FUNCTIONS) + body
        done = subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command], capture_output=True, timeout=120)
        out = done.stdout.decode("utf-8", "replace") + done.stderr.decode("utf-8", "replace")
        match = re.search(r"^STATUS=(\w+)", out, re.M)
        self.assertTrue(match, out)
        return match.group(1), out

    def test_a_live_process_the_lookup_cannot_find_is_unknown_not_stale(self):
        status, out = self.status(self.proc.pid, "function Get-ProcInfo { param([int]$ProcessId) return $null }")
        self.assertEqual(status, "unknown", out)

    def test_a_failed_lookup_is_unknown_not_stale(self):
        status, out = self.status(self.proc.pid, "function Get-ProcInfo { param([int]$ProcessId) return [pscustomobject]@{ Pid = $ProcessId; Parent = 0; CommandLine = ''; Created = $null; Failed = $true; Error = 'boom' } }")
        self.assertEqual(status, "unknown", out)

    def test_control_a_process_that_really_exited_is_still_stale(self):
        gone = subprocess.Popen([sys.executable, "-c", "pass"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        gone.wait(timeout=30)
        status, out = self.status(gone.pid, "function Get-ProcInfo { param([int]$ProcessId) return $null }")
        self.assertEqual(status, "stale", out)


@unittest.skipUnless(POWERSHELL and os.name == "nt", "needs Windows PowerShell")
class StartWikiStopUnderPs7ModulePathTests(unittest.TestCase):
    """-Stop of a live fake Wiki through the real script, with the runner's module path (control: it must keep working)."""

    @classmethod
    def setUpClass(cls):
        cls.shadow, cls.ENV = ps7_shadowed_env()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.shadow, True)

    setUp = StartWikiRealTests.setUp
    values = StartWikiRealTests.values
    run_script = StartWikiRealTests.run_script
    start_fake = StartWikiRunningInstanceTests.start_fake

    def test_stop_ends_it_and_removes_the_record(self):
        port = self.start_fake(self.data, "zero-quota")
        code, out = self.run_script(["-Stop", "-DataDir", str(self.data)])
        self.assertEqual(code, 0, out)
        self.assertFalse((self.data / "launcher" / "wiki.json").exists())
        with self.assertRaises(Exception):
            urllib.request.urlopen("http://127.0.0.1:%d/" % port, timeout=3)


@unittest.skipUnless(POWERSHELL and os.name == "nt", "needs Windows PowerShell")
class MissingCommandStopsEarlyTests(unittest.TestCase):
    """If commands the scripts still call are hidden for the whole run, both scripts stop first and name them."""

    setUp = StartWikiRealTests.setUp
    values = StartWikiRealTests.values

    def run_hidden(self, args, hide, script=SCRIPT):
        shadow, env = ps7_shadowed_env(hide_whole_module=hide)
        try:
            done = subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), *args],
                                  stdin=subprocess.DEVNULL, capture_output=True, timeout=180, cwd=str(REPO), env=env)
        finally:
            shutil.rmtree(shadow, True)
        return done.returncode, done.stdout.decode("utf-8", "replace") + done.stderr.decode("utf-8", "replace")

    def test_start_wiki_names_the_missing_commands_and_creates_nothing(self):
        before = set(self.data.iterdir())
        code, out = self.run_hidden(["-PrintCommand", "-Python", sys.executable, "-DataDir", str(self.data)], ("Utility",))
        self.assertEqual(code, 3, out)
        self.assertIn("[ps-command-missing:Select-String]", out)
        self.assertIn("[ps-command-missing:Get-Date]", out)
        self.assertNotIn("ARA-COMMAND", out)
        self.assertEqual(set(self.data.iterdir()), before)

    def test_stop_also_checks_first(self):
        code, out = self.run_hidden(["-Stop", "-DataDir", str(self.data)], ("Management",))
        self.assertEqual(code, 3, out)
        self.assertIn("[ps-command-missing:Remove-Item]", out)

    def test_doctor_fails_and_names_the_missing_commands(self):
        code, out = self.run_hidden(["-DataDir", str(self.data), "-SkipCodex"], ("Management",), script=HERE / "doctor.ps1")
        self.assertEqual(code, 1, out)
        self.assertIn("[ps-command-missing:", out)
        self.assertIn("Test-Path", out)

    def test_doctor_with_passthru_returns_a_failed_required_item_not_an_empty_result(self):
        shadow, env = ps7_shadowed_env(hide_whole_module=("Management",))
        try:
            command = ("& '%s' -DataDir '%s' -SkipCodex -PassThru -Quiet | ForEach-Object { 'ITEM ' + $_.Id + ' ok=' + $_.Ok }" % (HERE / "doctor.ps1", self.data))
            done = subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command], capture_output=True, env=env, timeout=180, cwd=str(REPO))
        finally:
            shutil.rmtree(shadow, True)
        out = done.stdout.decode("utf-8", "replace") + done.stderr.decode("utf-8", "replace")
        self.assertEqual(out.strip(), "ITEM ps-commands ok=False", out)


@unittest.skipUnless(POWERSHELL and os.name == "nt", "needs Windows PowerShell")
class DoctorVendorHashTests(unittest.TestCase):
    """The three.core.js hash check must run or fail with a reason; an unreadable record is never a pass."""

    ENV = None

    def setUp(self):
        self.root = Path(short_temp_dir("dr"))
        self.addCleanup(shutil.rmtree, self.root, True)
        assert_short_enough(self, self.root)
        self.data = self.root / "d"
        self.vendor = self.root / "r" / "harness-ui" / "renderer" / "vendor"
        self.vendor.mkdir(parents=True)
        self.doctor = self.vendor.parents[1] / "doctor.ps1"
        shutil.copy(HERE / "doctor.ps1", self.doctor)
        self.core = b"console.log('three');\n"
        (self.vendor / "three.core.js").write_bytes(self.core)
        self.sha = hashlib.sha256(self.core).hexdigest()

    def vendor_item(self):
        command = ("& '%s' -DataDir '%s' -Python '%s' -SkipCodex -PassThru -Quiet | Where-Object { $_.Id -eq 'vendor' } | "
                   "ForEach-Object { 'VENDOR ok=' + $_.Ok + ' ' + $_.Message }" % (self.doctor, self.data, sys.executable))
        done = subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command], capture_output=True, env=self.ENV, timeout=180, cwd=str(self.root))
        return done.stdout.decode("utf-8", "replace") + done.stderr.decode("utf-8", "replace")

    def write_record(self, text):
        (self.vendor / "three.core.provenance.json").write_text(text, encoding="utf-8")

    def test_matching_hash_passes(self):
        self.write_record(json.dumps({"archive_member_sha256": self.sha}))
        out = self.vendor_item()
        self.assertIn("VENDOR ok=True", out, out)

    def test_a_different_hash_fails_as_before(self):
        self.write_record(json.dumps({"archive_member_sha256": "0" * 64}))
        out = self.vendor_item()
        self.assertIn("VENDOR ok=False", out, out)
        self.assertNotIn("[vendor-provenance-unreadable]", out)

    def test_record_that_is_not_json_fails_with_a_reason(self):
        self.write_record("{ this is not json")
        out = self.vendor_item()
        self.assertIn("VENDOR ok=False", out, out)
        self.assertIn("[vendor-provenance-unreadable]", out)

    def test_missing_record_fails_with_a_reason(self):
        out = self.vendor_item()
        self.assertIn("VENDOR ok=False", out, out)
        self.assertIn("[vendor-provenance-unreadable]", out)

    def test_record_without_the_hash_field_fails_with_a_reason(self):
        self.write_record(json.dumps({"version": "0.186.0"}))
        out = self.vendor_item()
        self.assertIn("VENDOR ok=False", out, out)
        self.assertIn("[vendor-provenance-unreadable]", out)


@unittest.skipUnless(POWERSHELL and os.name == "nt", "needs Windows PowerShell")
class DoctorVendorHashUnderPs7ModulePathTests(DoctorVendorHashTests):
    @classmethod
    def setUpClass(cls):
        cls.shadow, cls.ENV = ps7_shadowed_env()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.shadow, True)


if __name__ == "__main__":
    unittest.main()
