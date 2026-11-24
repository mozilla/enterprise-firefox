# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

import os
import subprocess

from compare_locales import parser
from mozlint import result
from mozlint.pathutils import expand_exclusions
from mozpack import path as mozpath

BASE_REV_ENV = "MOZLINT_ENTERPRISE_L10N_BASE_REV"
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"

MESSAGE = "'{key}' is new or changed in {where}."
HINT = (
    "en-US strings must land in mozilla-central first, then reach Enterprise "
    "through the daily merge or a cherry-pick. Ignore this if it already landed."
)


def git(root, *args):
    return subprocess.run(
        ["git", *args], cwd=root, capture_output=True, check=True
    ).stdout.decode()


def changed_commits(root):
    """Return (commit, parents) for the commits of the current change, oldest first.

    The current change is the first-parent chain from HEAD back to the base
    revision given by the environment, or to the first commit found on a remote.
    """
    base = os.environ.get(BASE_REV_ENV)
    exclude = [base] if base else ["--remotes"]
    commits = git(
        root, "rev-list", "--first-parent", "--reverse", "HEAD", "--not", *exclude
    ).split()
    if not commits:
        return []
    out = git(root, "rev-list", "--no-walk=unsorted", "--parents", *commits)
    return [(line.split()[0], line.split()[1:]) for line in out.splitlines()]


def read(root, rev, path):
    """Return the contents of path at rev, or in the working tree if rev is None."""
    if rev is None:
        try:
            with open(os.path.join(root, path), "rb") as fh:
                return fh.read()
        except FileNotFoundError:
            return None
    try:
        return subprocess.run(
            ["git", "show", f"{rev}:{path}"], cwd=root, capture_output=True, check=True
        ).stdout
    except subprocess.CalledProcessError:
        return None


def entities(path, contents):
    if contents is None:
        return {}
    p = parser.getParser(path)
    p.readContents(contents)
    return {e.key: e for e in p if isinstance(e, parser.Entity)}


def changed_files(root, old, new):
    if new is None:
        names = git(root, "diff", "--name-only", "--no-renames", old)
        names += git(root, "ls-files", "--others", "--exclude-standard")
    else:
        names = git(root, "diff", "--name-only", "--no-renames", old, new)
    return set(names.splitlines())


def introduced(root, rev, parents, candidates):
    """Yield (path, entity) for entities in rev that differ from every parent.

    For a merge commit, this only matches strings written while resolving it.
    """
    parents = parents or [EMPTY_TREE]
    files = set.intersection(*(changed_files(root, p, rev) for p in parents))
    for path in files & candidates:
        new = entities(path, read(root, rev, path))
        olds = [entities(path, read(root, p, path)) for p in parents]
        for key, entity in new.items():
            if all(key not in old or not old[key].equals(entity) for old in olds):
                yield path, entity


def lint(paths, config, **lintargs):
    root = lintargs["root"]
    log = lintargs["log"]
    candidates = {
        mozpath.normsep(os.path.relpath(p, root))
        for p in expand_exclusions(paths, config, root)
        if parser.hasParser(p)
    }

    base = os.environ.get(BASE_REV_ENV)
    try:
        if base:
            git(root, "cat-file", "-e", f"{base}^{{commit}}")
        changes = [(rev, parents, rev[:12]) for rev, parents in changed_commits(root)]
    except subprocess.CalledProcessError as e:
        log.error(f"enterprise-l10n: git failed: {e.stderr.decode().strip()}")
        return 1
    changes.append((None, ["HEAD"], "uncommitted changes"))

    found = {}
    for rev, parents, where in changes:
        for path, entity in introduced(root, rev, parents, candidates):
            found[(path, entity.key)] = (entity, where)

    results = []
    current = {}
    for (path, key), (entity, where) in sorted(found.items()):
        if path not in current:
            current[path] = entities(path, read(root, None, path))
        final = current[path].get(key)
        if final is None or not final.equals(entity):
            continue
        lineno, column = final.ctx.linecol(final.key_span[0])
        results.append(
            result.from_config(
                config,
                path=os.path.join(root, path),
                lineno=lineno,
                column=column,
                message=MESSAGE.format(key=key, where=where),
                hint=HINT,
            )
        )
    return results
