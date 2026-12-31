# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

import os
import subprocess

from compare_locales import parser
from mozlint import result
from mozlint.pathutils import expand_exclusions
from mozpack import path as mozpath

BASE_REV_ENV = "GECKO_BASE_REV"

MESSAGE = "'{key}' is new or changed."
HINT = (
    "en-US strings must land in mozilla-central first, then reach Enterprise "
    "through the daily merge or a cherry-pick. Ignore this if it already landed, "
    "or if this is a daily merge or channel promotion."
)


def git(root, *args):
    return subprocess.run(
        ["git", *args], cwd=root, capture_output=True, check=True
    ).stdout


def find_base(root):
    """Return the commit the current change started from.

    In CI, run-task fetches the merge base and passes it in the environment.
    Otherwise this is the parent of the oldest commit that isn't on a remote.
    """
    if base := os.environ.get(BASE_REV_ENV):
        return base
    outgoing = git(
        root, "rev-list", "--first-parent", "HEAD", "--not", "--remotes"
    ).split()
    return f"{outgoing[-1].decode()}^" if outgoing else "HEAD"


def changed_files(root, base):
    """Return the paths that differ between base and the working tree."""
    names = git(root, "diff", "--name-only", "--no-renames", base)
    names += git(root, "ls-files", "--others", "--exclude-standard")
    return set(names.decode().splitlines())


def read_base(root, base, path):
    try:
        return git(root, "show", f"{base}:{path}")
    except subprocess.CalledProcessError:
        return b""


def read_current(root, path):
    with open(os.path.join(root, path), "rb") as fh:
        return fh.read()


def entities(path, contents):
    p = parser.getParser(path)
    p.readContents(contents)
    return {e.key: e for e in p if isinstance(e, parser.Entity)}


def lint(paths, config, **lintargs):
    root = lintargs["root"]
    candidates = {
        mozpath.normsep(os.path.relpath(p, root))
        for p in expand_exclusions(paths, config, root)
        if parser.hasParser(p)
    }

    try:
        base = find_base(root)
        changed = changed_files(root, base)
    except subprocess.CalledProcessError as e:
        lintargs["log"].error(
            f"enterprise-l10n: git failed: {e.stderr.decode().strip()}"
        )
        return 1

    results = []
    for path in sorted(changed & candidates):
        old = entities(path, read_base(root, base, path))
        for key, entity in entities(path, read_current(root, path)).items():
            if key in old and old[key].equals(entity):
                continue
            lineno, column = entity.ctx.linecol(entity.key_span[0])
            results.append(
                result.from_config(
                    config,
                    path=os.path.join(root, path),
                    lineno=lineno,
                    column=column,
                    message=MESSAGE.format(key=key),
                    hint=HINT,
                )
            )
    return results
