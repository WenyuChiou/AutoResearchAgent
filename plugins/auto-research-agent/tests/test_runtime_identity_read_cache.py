"""Cross-request runtime hash reuse: read requests only, signature-keyed, TTL-bound."""

# ruff: noqa: E402 -- exercise repository CLI.
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / "cli")]
from stage1_ledger.journal import LedgerError, canonical, digest
from stage1_retrieval import runtime_identity as ri


TTL = getattr(ri, "READ_CACHE_TTL_SECONDS", 60.0)


class ReadCacheTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        (self.root / "pkg").mkdir()
        self.file = self.root / "pkg" / "a.py"
        self.file.write_text("one", encoding="utf-8")
        (self.root / "b.py").write_text("bee", encoding="utf-8")
        getattr(ri, "_read_cache", {}).clear()
        self.addCleanup(getattr(ri, "_read_cache", {}).clear)
        self.clock = [1000.0]
        clock = patch("time.monotonic", lambda: self.clock[0])
        clock.start()
        self.addCleanup(clock.stop)

    def read(self):
        with ri.request_scope():
            return ri.tree_files(self.root)

    def rewrite_same_size_keep_mtime(self, text):
        stat = os.stat(self.file)
        self.file.write_text(text, encoding="utf-8")
        os.utime(self.file, ns=(stat.st_atime_ns, stat.st_mtime_ns))

    def test_a_second_read_request_reuses_the_hash_while_unchanged(self):
        with patch.object(ri, "_tree_files", wraps=ri._tree_files) as real:
            first = self.read()
            self.clock[0] += 30
            second = self.read()
        self.assertEqual(first, second)
        self.assertEqual(real.call_count, 1)

    def test_every_kind_of_tree_change_invalidates(self):
        stat = os.stat(self.file)
        changes = {
            "same-size-new-mtime": lambda: (
                self.file.write_text("two", encoding="utf-8"),
                os.utime(self.file, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10**9)),
            ),
            "size": lambda: self.file.write_text("longer", encoding="utf-8"),
            "added": lambda: (self.root / "pkg" / "new.py").write_text("x"),
            "added-cache": lambda: (
                self.root / "pkg" / "a.cpython-311.pyc"
            ).write_bytes(b"\0"),
            "removed": lambda: (self.root / "b.py").unlink(),
            "renamed": lambda: self.file.rename(self.root / "pkg" / "z.py"),
        }
        for name, change in changes.items():
            with self.subTest(name):
                before = self.read()
                change()
                with patch.object(ri, "_tree_files", wraps=ri._tree_files) as real:
                    after = self.read()
                self.assertEqual(real.call_count, 1)
                self.assertNotEqual(after, before)
                self.assertEqual(after, ri._tree_files(self.root))

    def test_ttl_expiry_forces_a_full_hash(self):
        with patch.object(ri, "_tree_files", wraps=ri._tree_files) as real:
            self.read()
            self.clock[0] += TTL
            self.read()
            self.assertEqual(real.call_count, 1)  # at the TTL, still reused
            self.clock[0] += 0.001
            self.read()
            self.assertEqual(real.call_count, 2)
            self.clock[0] += 1
            self.read()
            self.assertEqual(real.call_count, 2)  # age counts from the new hash

    def test_write_path_never_uses_the_cache(self):
        self.read()
        with patch.object(ri, "_tree_files", wraps=ri._tree_files) as real:
            ri.tree_files(self.root)
            ri.tree_files(self.root)
        self.assertEqual(real.call_count, 2)

    def test_same_size_rewrite_with_restored_mtime_tradeoff(self):
        # Documented limit: a read may miss this for at most the TTL; a write
        # (outside request_scope) sees it at once.
        before = self.read()
        self.rewrite_same_size_keep_mtime("two")
        if ri.tree_signature(self.root) != ri._read_cache[(str(self.root), False)][0]:
            self.skipTest("filesystem did not keep the restored mtime")
        self.assertEqual(self.read(), before)
        self.assertNotEqual(ri.tree_files(self.root), before)
        self.clock[0] += TTL + 1
        self.assertNotEqual(self.read(), before)

    def test_a_change_during_hashing_is_not_cached(self):
        real = ri._tree_files

        def hash_then_change(root, *, code_only=False):
            result = real(root, code_only=code_only)
            (self.root / "late.py").write_text("late", encoding="utf-8")
            return result

        with patch.object(ri, "_tree_files", hash_then_change):
            self.read()
        self.assertNotIn((str(self.root), False), ri._read_cache)
        with patch.object(ri, "_tree_files", wraps=real) as counted:
            self.assertIn(str(self.root / "late.py"), self.read())
        self.assertEqual(counted.call_count, 1)

    def test_unlistable_tree_is_never_cached(self):
        with patch.object(ri, "tree_signature", lambda root: None):
            with patch.object(ri, "_tree_files", wraps=ri._tree_files) as real:
                self.read()
                self.read()
        self.assertEqual(real.call_count, 2)
        self.assertEqual(ri._read_cache, {})

    def test_a_file_root_is_cached_by_its_own_size_and_mtime(self):
        with patch.object(ri, "_tree_files", wraps=ri._tree_files) as real:
            with ri.request_scope():
                ri.tree_files(self.file)
            with ri.request_scope():
                ri.tree_files(self.file)
            self.assertEqual(real.call_count, 1)
            self.file.write_text("changed", encoding="utf-8")
            with ri.request_scope():
                self.assertEqual(
                    ri.tree_files(self.file),
                    {str(self.file): digest(b"changed")},
                )
            self.assertEqual(real.call_count, 2)


class VerifyIdentityTests(unittest.TestCase):
    """The real verify_identity: reads may reuse, writes always re-hash."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.entry = self.root / "main.py"
        self.entry.write_text("print(1)", encoding="utf-8")
        getattr(ri, "_read_cache", {}).clear()
        self.addCleanup(getattr(ri, "_read_cache", {}).clear)
        self.clock = [1000.0]
        clock = patch("time.monotonic", lambda: self.clock[0])
        clock.start()
        self.addCleanup(clock.stop)
        executable = str(Path(sys.executable).resolve())
        prefix = [executable, "-I", "-B", str(self.entry)]
        files = {executable: digest(Path(executable).read_bytes())}
        files.update(ri._tree_files(self.root))
        self.pin = dict(
            argv_prefix=prefix,
            executable_sha256=files[executable],
            code_identity=dict(
                scope="isolated-python-import-paths-and-entry-tree",
                mode="script",
                argv_prefix=prefix,
                entry=str(self.entry),
                roots={str(self.root): False},
                files=files,
                absent_paths=[],
                files_sha256=digest(canonical(files)),
            ),
        )

    def test_reads_reuse_writes_rehash_and_a_tamper_is_caught(self):
        with patch.object(ri, "_tree_files", wraps=ri._tree_files) as real:
            with ri.request_scope():
                ri.verify_identity(self.pin)
            with ri.request_scope():
                ri.verify_identity(self.pin)
            self.assertEqual(real.call_count, 1)
            ri.verify_identity(self.pin)
            self.assertEqual(real.call_count, 2)
        self.entry.write_text("print(2)", encoding="utf-8")
        os.utime(self.entry, ns=(0, os.stat(self.entry).st_mtime_ns + 10**9))
        with self.assertRaisesRegex(LedgerError, "runtime-code-changed"):
            with ri.request_scope():
                ri.verify_identity(self.pin)
        with self.assertRaisesRegex(LedgerError, "runtime-code-changed"):
            ri.verify_identity(self.pin)

    def test_write_path_catches_a_restored_mtime_tamper_reads_after_ttl(self):
        with ri.request_scope():
            ri.verify_identity(self.pin)
        stat = os.stat(self.entry)
        self.entry.write_text("print(9)", encoding="utf-8")
        os.utime(self.entry, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        with self.assertRaisesRegex(LedgerError, "runtime-code-changed"):
            ri.verify_identity(self.pin)
        self.clock[0] += TTL + 1
        with self.assertRaisesRegex(LedgerError, "runtime-code-changed"):
            with ri.request_scope():
                ri.verify_identity(self.pin)


if __name__ == "__main__":
    unittest.main()
