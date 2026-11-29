"""Start-Wiki.ps1 -Real (batch reading, task 2).

Runs the real script through powershell. Nothing is started: every case either stops before anything is created
or uses -PrintCommand, which prints the command line and exits. No model, no network, no real run.
Output is checked through the plain-ASCII marker lines ([real-...], ARA-...) because the console code page of a
captured PowerShell is not UTF-8.
"""
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "Start-Wiki.ps1"
REPO = HERE.parent
POWERSHELL = shutil.which("powershell")
MARKER = "SECRET-MARKER-9f3a"
REAL_ITEMS = ("DataDir", "QueryRuntime", "QueryRuntimeSha256", "Codex", "CodexHome", "RunLimits", "Model")


@unittest.skipUnless(POWERSHELL and os.name == "nt", "needs Windows PowerShell")
class StartWikiRealTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="sw"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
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
        done = subprocess.run(cmd, stdin=stdin, capture_output=True, timeout=timeout, cwd=str(REPO))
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
                                      ' --model gpt-x --codex "' + str(self.codex) + '" --codex-home "' + str(self.home) + '" --enable-stage1-run'), line)
        self.assertNotIn("zero-limits", line)
        self.assert_nothing_created()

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


if __name__ == "__main__":
    unittest.main()
