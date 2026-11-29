"""Bind a Python entry point to its code bytes, independently of build labels."""

import json
import os
from pathlib import Path
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
import threading
import time

from stage1_ledger.journal import LedgerError, canonical, digest
from stage1_retrieval.verification_clock import local_verification


def absolute(value):
    path = Path(value)
    if not path.is_absolute() or not path.is_file():
        raise LedgerError("runtime-code-path-must-be-absolute-file: " + str(value))
    return path.resolve()


def inspect_python(prefix, *, process_options=None):
    """Use the pinned interpreter's public import paths, without importing the CLI."""
    absolute(prefix[0])
    if prefix[1:3] != ["-I", "-B"]:
        raise LedgerError("runtime-requires-isolated-python-and-no-bytecode-writes")
    args = prefix[3:]
    if len(args) == 1:
        entry = absolute(args[0])
        mode, module = "script", None
    elif len(args) == 2 and args[0] == "-m" and re.fullmatch(r"[A-Za-z_]\w*", args[1]):
        entry, mode, module = None, "module", args[1]
    else:
        raise LedgerError("runtime-prefix-must-name-one-script-or-top-level-module")
    probe = (
        "import json,sys,importlib.machinery; "
        "s=importlib.machinery.PathFinder.find_spec(sys.argv[1],sys.path) if sys.argv[1] else None; "
        "print(json.dumps({'paths':sys.path,'origin':s.origin if s else None,'package':list(s.submodule_search_locations or []) if s else []}))"
    )
    try:
        result = subprocess.run(
            [prefix[0], "-I", "-B", "-c", probe, module or ""],
            capture_output=True,
            check=True,
            timeout=30,
            encoding="utf-8",
            **(process_options or {}),
        )
        info = json.loads(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise LedgerError("runtime-import-path-probe-failed") from error
    if mode == "module":
        if not info["origin"]:
            raise LedgerError("runtime-module-not-found")
        entry = absolute(info["origin"])
    return mode, str(entry), info


_scope = threading.local()


@contextmanager
def request_scope():
    """Within ONE read request, hash each runtime root once instead of per caller.

    A Wiki read verifies the same runtime pin from several places (offer, seal,
    expansion); each verification re-reads every file under the runtime roots
    (about 27,000 files for a virtual environment, ~5 s). Inside this scope the
    first verification of a root is reused by the later ones of the *same
    request only*; the scope ends with the request. Across read requests a root
    hash is reused only while its metadata signature is unchanged and for at
    most READ_CACHE_TTL_SECONDS (see _read_cached). Use it for reads, never
    around a write that re-verifies before launching a process.
    """
    if getattr(_scope, "trees", None) is not None:
        yield
        return
    _scope.trees = {}
    try:
        yield
    finally:
        _scope.trees = None


def in_read_scope():
    """True only inside ``request_scope``, the marker for a read-only request."""
    return getattr(_scope, "trees", None) is not None


# Cross-request reuse for READ requests only (inside request_scope). A root's
# full hash is reused while its metadata signature (relative path, size,
# mtime_ns of every entry) is unchanged and the hash is at most this old. A
# same-size rewrite that restores mtime_ns is seen by reads only after the TTL;
# writes, authorisation and execution never consult this cache and always
# re-hash every byte. In memory only: not shared across processes, never saved.
READ_CACHE_TTL_SECONDS = 60.0
_read_cache = {}
_read_cache_lock = threading.Lock()
_SKIPPED_DIRS = {
    ".git",
    ".pytest_cache",
    ".ruff_cache",
    "site-packages",
    "dist-packages",
}


def tree_signature(root):
    """Metadata of every entry tree_files would read, or None when unsure.

    One directory listing per folder (no file is opened), so it costs a small
    fraction of hashing. Any listing error, or a symlinked directory (which
    tree_files refuses), gives None and the caller hashes in full.
    """
    root = Path(root)
    try:
        if root.is_file():
            stat = os.stat(root)
            return (("", stat.st_size, stat.st_mtime_ns),)
        rows = []
        stack = [str(root)]
        while stack:
            folder = stack.pop()
            with os.scandir(folder) as entries:
                for entry in entries:
                    if entry.is_dir(follow_symlinks=False):
                        if entry.name not in _SKIPPED_DIRS:
                            stack.append(entry.path)
                        continue
                    if entry.is_symlink():
                        if entry.is_dir():
                            return None
                        # A link binds its text and its target's bytes.
                        target = os.stat(entry.path)
                        rows.append(
                            (
                                entry.path,
                                "link",
                                os.readlink(entry.path),
                                target.st_size,
                                target.st_mtime_ns,
                            )
                        )
                        continue
                    stat = entry.stat(follow_symlinks=False)
                    rows.append((entry.path, stat.st_size, stat.st_mtime_ns))
        return tuple(sorted(rows))
    except OSError:
        return None


def tree_files(root, *, code_only=False):
    """Include executable/cache bytes and detect additions, not just old filenames."""
    trees = getattr(_scope, "trees", None)
    key = (str(root), bool(code_only))
    if trees is None:
        # Write, authorisation and launch paths: always a full hash, no cache.
        return dict(_tree_files(root, code_only=code_only))
    if key in trees:
        return dict(trees[key])
    result = _read_cached(root, code_only, key)
    trees[key] = result
    return dict(result)


def _read_cached(root, code_only, key):
    signature = tree_signature(root)
    now = time.monotonic()
    with _read_cache_lock:
        entry = _read_cache.get(key)
    if (
        signature is not None
        and entry is not None
        and entry[0] == signature
        and 0 <= now - entry[1] <= READ_CACHE_TTL_SECONDS
    ):
        return entry[2]
    result = _tree_files(root, code_only=code_only)
    # Keep it only if nothing changed while hashing; the age counts from the
    # listing taken before the hash.
    with _read_cache_lock:
        if signature is not None and tree_signature(root) == signature:
            _read_cache[key] = (signature, now, result)
        else:
            _read_cache.pop(key, None)
    return result


def _tree_files(root, *, code_only=False):
    root = Path(root)
    if not root.is_absolute():
        raise LedgerError("runtime-root-not-absolute")
    if root.is_file():
        return {str(root.resolve()): digest(root.read_bytes())}
    if not root.is_dir():
        raise LedgerError("runtime-code-root-missing: " + str(root))
    paths = []
    for folder, dirs, names in os.walk(root, followlinks=False):
        # A stdlib root may contain an inactive global installation. The active
        # environment's site-packages is inventoried separately from sys.path.
        dirs[:] = [
            d
            for d in dirs
            if d not in {".git", ".pytest_cache", ".ruff_cache"}
            and d not in {"site-packages", "dist-packages"}
        ]
        for directory in dirs:
            if (Path(folder) / directory).is_symlink():
                raise LedgerError(
                    "runtime-code-symlink-directory: " + str(Path(folder) / directory)
                )
        for name in names:
            path = Path(folder) / name
            if code_only and path.suffix.lower() not in {
                ".py",
                ".pyw",
                ".pyc",
                ".pyd",
                ".so",
                ".dll",
                ".zip",
                ".pth",
            }:
                continue
            paths.append(path)

    def hash_file(path):
        if path.is_symlink():
            target = path.resolve(strict=True)
            if not target.is_file():
                raise LedgerError("runtime-code-link-not-file: " + str(path))
            # Preserve the alias as well as its target; neither retargeting a
            # link nor changing external target bytes may reuse a frozen pin.
            binding = dict(
                link=os.readlink(path),
                target=str(target),
                sha256=digest(path.read_bytes()),
            )
            return str(path.absolute()), digest(canonical(binding))
        return str(path.resolve()), digest(path.read_bytes())

    def hash_chunk(chunk):
        return [hash_file(path) for path in chunk]

    # One task per 64 files instead of one per file: same reads and same result
    # order, without 27,000 futures to create and wait for.
    chunks = [paths[start : start + 64] for start in range(0, len(paths), 64)]
    with ThreadPoolExecutor(max_workers=8) as workers:
        return dict(row for part in workers.map(hash_chunk, chunks) for row in part)


def capture_identity(prefix, *, process_options=None, verification_files=0):
    mode, entry, info = inspect_python(
        prefix, **({"process_options": process_options} if process_options else {})
    )
    roots = {
        str(Path(p).resolve()): False for p in info["paths"] if p and Path(p).exists()
    }
    if mode == "script":
        roots.setdefault(str(Path(entry).parent), True)
    # Venv selection changes import resolution even when python itself is a symlink.
    venv_config = Path(prefix[0]).parent.parent / "pyvenv.cfg"
    if venv_config.is_file():
        roots[str(venv_config.resolve())] = False
    # Avoid hashing overlapping interpreter roots several times. Active package
    # directories remain separate because tree_files excludes nested installations.
    roots = {
        p: code_only
        for p, code_only in roots.items()
        if not any(
            p != parent
            and not parent_code_only
            and Path(p).is_relative_to(Path(parent))
            and not {"site-packages", "dist-packages"}.intersection(
                Path(p).relative_to(Path(parent)).parts
            )
            for parent, parent_code_only in roots.items()
        )
    }
    # The import-path probe above is an external action; only this local
    # read/hash pass is excluded from business deadlines (verification_clock).
    with local_verification(verification_files):
        files = {str(absolute(prefix[0])): digest(Path(prefix[0]).read_bytes())}
        for root, code_only in roots.items():
            files.update(tree_files(root, code_only=code_only))
    if entry not in files:
        raise LedgerError("runtime-entry-not-in-inventory")
    return dict(
        scope="isolated-python-import-paths-and-entry-tree",
        mode=mode,
        argv_prefix=prefix,
        entry=entry,
        roots=roots,
        files=files,
        absent_paths=[
            str(Path(p).resolve()) for p in info["paths"] if p and not Path(p).exists()
        ],
        files_sha256=digest(canonical(files)),
    )


def verify_identity(pin, *, probe=False, process_options=None):
    # probe=True belongs to the write path that precedes a launch; it must never
    # run inside a read request's reuse scope.
    if probe and getattr(_scope, "trees", None) is not None:
        raise LedgerError("runtime-probe-inside-read-scope")
    identity = pin.get("code_identity")
    if not identity:
        raise LedgerError("runtime-code-identity-required")
    files = identity["files"]
    if digest(canonical(files)) != identity["files_sha256"]:
        raise LedgerError("runtime-code-inventory-hash")
    prefix = pin["argv_prefix"]
    if identity["argv_prefix"] != prefix or any(
        Path(p).exists() for p in identity["absent_paths"]
    ):
        raise LedgerError("runtime-import-resolution-changed")
    if prefix[1:3] != ["-I", "-B"]:
        raise LedgerError("runtime-requires-isolated-python-and-no-bytecode-writes")
    executable = str(absolute(prefix[0]))
    # Pure local read/hash of the pinned inventory; no process or network. A
    # read request that already hashed every root (request_scope) reuses them
    # and only re-reads the executable, so that is not counted as a pass.
    trees = getattr(_scope, "trees", None)
    reused = trees is not None and all(
        (str(root), bool(code_only)) in trees
        for root, code_only in identity["roots"].items()
    )
    with nullcontext() if reused else local_verification(len(files)):
        actual = {executable: digest(Path(executable).read_bytes())}
        for root, code_only in identity["roots"].items():
            actual.update(tree_files(root, code_only=code_only))
    if actual != files:
        changed = sorted(
            k for k in set(actual) | set(files) if actual.get(k) != files.get(k)
        )
        raise LedgerError("runtime-code-changed: " + ", ".join(changed[:3]))
    args = prefix[3:]
    if identity["mode"] == "script":
        if len(args) != 1 or str(absolute(args[0])) != identity["entry"]:
            raise LedgerError("runtime-entry-mismatch")
    elif (
        len(args) != 2 or args[0] != "-m" or not re.fullmatch(r"[A-Za-z_]\w*", args[1])
    ):
        raise LedgerError("runtime-entry-mismatch")
    if (
        identity["entry"] not in files
        or files.get(executable) != pin["executable_sha256"]
    ):
        raise LedgerError("runtime-entry-not-in-inventory")
    if probe:
        # Recheck import resolution before launch; replay itself starts no process.
        fresh = capture_identity(
            prefix,
            verification_files=len(files),
            **({"process_options": process_options} if process_options else {}),
        )
        if fresh != identity:
            raise LedgerError("runtime-import-resolution-changed")
