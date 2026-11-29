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


def _make_dir_link(link, target):
    """A junction on Windows (no privilege needed), else a directory symlink."""
    import subprocess

    if os.name == "nt":
        done = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(target)],
            capture_output=True,
        )
        return done.returncode == 0
    try:
        os.symlink(target, link, target_is_directory=True)
        return True
    except OSError:
        return False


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

    def test_a_tree_with_a_junction_or_dir_link_is_never_reused(self):
        first = self.root / "first"
        second = self.root.parent / (self.root.name + "-second")
        first.mkdir()
        (first / "m.py").write_text("aa", encoding="utf-8")
        second.mkdir()
        self.addCleanup(lambda: __import__("shutil").rmtree(second, True))
        (second / "m.py").write_text("bb", encoding="utf-8")
        stat_ = os.stat(first / "m.py")
        os.utime(second / "m.py", ns=(stat_.st_atime_ns, stat_.st_mtime_ns))
        link = self.root.parent / (self.root.name + "-link-root")
        os.mkdir(link)
        self.addCleanup(lambda: __import__("shutil").rmtree(link, True))
        if not _make_dir_link(link / "lib", first):
            self.skipTest("cannot create a junction or directory link here")
        self.assertIsNone(ri.tree_signature(link))
        with patch.object(ri, "_tree_files", wraps=ri._tree_files) as real:
            for _ in range(2):
                try:
                    with ri.request_scope():
                        ri.tree_files(link)
                except LedgerError as error:
                    # POSIX: a directory symlink is refused by the hash itself
                    # (runtime-code-symlink-directory), on every read.
                    self.assertIn("runtime-code-symlink-directory", str(error))
        # Windows junction: hashed in full on every read; POSIX: refused on
        # every read. Either way nothing is cached.
        self.assertEqual(real.call_count, 2)
        self.assertEqual(ri._read_cache, {})

    def test_a_root_that_is_a_junction_binds_its_target(self):
        first = self.root / "first"
        first.mkdir()
        (first / "m.py").write_text("aa", encoding="utf-8")
        link = self.root.parent / (self.root.name + "-junction")
        if not _make_dir_link(link, first):
            self.skipTest("cannot create a junction or directory link here")
        self.addCleanup(lambda: os.rmdir(link) if os.name == "nt" else os.unlink(link))
        signature = ri.tree_signature(link)
        self.assertIsNotNone(signature)
        self.assertIn(("", str(first.resolve())), signature)

    def test_switch_off_restores_the_previous_read_behaviour(self):
        with patch.dict(os.environ, {"ARA_RUNTIME_READ_CACHE": "0"}):
            with patch.object(ri, "tree_signature") as listing:
                with patch.object(ri, "_tree_files", wraps=ri._tree_files) as real:
                    with ri.request_scope():
                        ri.tree_files(self.root)
                        ri.tree_files(self.root)  # same request: reused
                    with ri.request_scope():
                        ri.tree_files(self.root)
        self.assertEqual(real.call_count, 2)
        listing.assert_not_called()
        self.assertEqual(ri._read_cache, {})

    def test_cache_keeps_at_most_max_entries_and_drops_expired(self):
        roots = []
        for index in range(3):
            folder = self.root / f"r{index}"
            folder.mkdir()
            (folder / "x.py").write_text(str(index), encoding="utf-8")
            roots.append(folder)
        with patch.object(ri, "READ_CACHE_MAX_ENTRIES", 2):
            for folder in roots:
                self.clock[0] += 1
                with ri.request_scope():
                    ri.tree_files(folder)
            self.assertEqual(len(ri._read_cache), 2)
            self.assertNotIn((str(roots[0]), False), ri._read_cache)  # oldest
            self.clock[0] += TTL + 1
            with ri.request_scope():
                ri.tree_files(self.root)
        self.assertEqual(list(ri._read_cache), [(str(self.root), False)])

    def test_listing_from_one_request_never_reaches_the_next(self):
        with ri.request_scope():
            ri.reuse_into_scope(self.root, False)
        self.assertIsNone(getattr(ri._scope, "pending", None))

    def test_subdirectories_do_not_count_as_hard_links(self):
        # POSIX listings report 2+ links for every directory and the real
        # count for files; emulate that so the check also runs on Windows.
        from types import SimpleNamespace

        real_scandir = os.scandir
        linked = {"linked.py"}

        class Entry:
            def __init__(self, entry):
                self._entry = entry
                self.name, self.path = entry.name, entry.path

            def is_dir(self, **kwargs):
                return self._entry.is_dir(**kwargs)

            def is_symlink(self):
                return self._entry.is_symlink()

            def stat(self, **kwargs):
                st = self._entry.stat(**kwargs)
                links = 2 if self._entry.is_dir(follow_symlinks=False) else 1
                if self.name in linked:
                    links = 2
                return SimpleNamespace(
                    st_size=st.st_size, st_mtime_ns=st.st_mtime_ns, st_nlink=links
                )

        class Listing:
            def __init__(self, path):
                self._inner = real_scandir(path)

            def __enter__(self):
                return (Entry(e) for e in self._inner.__enter__())

            def __exit__(self, *exc):
                return self._inner.__exit__(*exc)

        (self.root / "pkg" / "deeper").mkdir()
        (self.root / "pkg" / "deeper" / "c.py").write_text("c", encoding="utf-8")
        with patch.object(ri.os, "scandir", Listing):
            self.assertIsNotNone(ri.tree_signature(self.root))
            (self.root / "pkg" / "linked.py").write_text("l", encoding="utf-8")
            self.assertIsNone(ri.tree_signature(self.root))

    def test_switch_accepts_common_off_words_and_anything_else_is_on(self):
        for value, enabled in (
            ("0", False),
            ("false", False),
            ("OFF", False),
            (" No ", False),
            ("1", True),
            ("yes", True),
            ("", True),
        ):
            with self.subTest(value=value):
                with patch.dict(os.environ, {"ARA_RUNTIME_READ_CACHE": value}):
                    self.assertIs(ri.read_cache_enabled(), enabled)

    def test_a_hard_linked_file_makes_the_tree_uncacheable_where_listed(self):
        outside = self.root.parent / (self.root.name + "-outside.py")
        outside.write_text("shared", encoding="utf-8")
        self.addCleanup(lambda: outside.unlink(missing_ok=True))
        try:
            os.link(outside, self.root / "pkg" / "linked.py")
        except OSError:
            self.skipTest("cannot create a hard link here")
        with os.scandir(self.root / "pkg") as entries:
            listed = {e.name: e.stat(follow_symlinks=False).st_nlink for e in entries}
        if listed["linked.py"] == 0:
            self.skipTest(
                "directory listings report no link count here (Windows): "
                "documented blind spot"
            )
        self.assertIsNone(ri.tree_signature(self.root))

    def test_expiry_on_write_keeps_an_entry_another_reader_just_stored(self):
        other = self.root / "pkg"
        real = ri._tree_files

        def slow_hash(root, *, code_only=False):
            if Path(root) == self.root:
                self.clock[0] += TTL + 10  # this hash outlives the TTL
                ri.tree_files(other)  # meanwhile a fresh entry is stored
            return real(root, code_only=code_only)

        with patch.object(ri, "_tree_files", slow_hash):
            with ri.request_scope():
                ri.tree_files(self.root)
        self.assertIn((str(other), False), ri._read_cache)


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

    def test_a_cross_request_hit_is_not_a_verification_pass(self):
        from stage1_retrieval import verification_clock

        with ri.request_scope():
            ri.verify_identity(self.pin)
        meter = verification_clock.Meter()
        with verification_clock.metering(meter):
            with ri.request_scope():
                ri.verify_identity(self.pin)
        snapshot = meter.snapshot()
        self.assertEqual((snapshot["passes"], snapshot["files"]), (0, 0))
        miss = verification_clock.Meter()
        self.entry.write_text("print(1) ", encoding="utf-8")
        with self.assertRaises(LedgerError):
            with verification_clock.metering(miss):
                with ri.request_scope():
                    ri.verify_identity(self.pin)
        self.assertEqual(miss.snapshot()["passes"], 1)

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
