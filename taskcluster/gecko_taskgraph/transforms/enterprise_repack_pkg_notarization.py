# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.
"""
Notarize the macOS .pkg installers signed by
``enterprise-repack-repackage-pkg-signing``.

The enterprise counterpart of ``repackage_pkg_notarization`` (bug 1812480).
It prepares the job for the ``signing`` transform, which turns any
``*-notarization`` kind into an Apple notarization task.

These tasks take over the index of ``enterprise-repack-mac-notarization``:
``repackage_type`` is the one that kind set, so ``repackage_routes`` gives
the same ``{build_platform}-enterprise-repack-{repack}`` job name, and the
notarized .pkg keeps its ``{repack_config}/{locale}/target.pkg`` path. Anything
looking a repack's .pkg up through the index keeps finding it, now the right
one.
"""

from mozilla_taskgraph.util.attributes import copy_attributes_from_dependent_job
from taskgraph.transforms.base import TransformSequence
from taskgraph.util.dependencies import get_primary_dependency

from gecko_taskgraph.transforms.enterprise_repack_pkg_signing import (
    REPACK_KEYS,
    pkg_treeherder_symbol,
)

transforms = TransformSequence()


@transforms.add
def make_notarization_job(config, jobs):
    for job in jobs:
        dep_job = get_primary_dependency(config, job)
        assert dep_job

        extra = dep_job.task["extra"]
        repack_config = extra["repack_config"]

        job["label"] = dep_job.label.replace(
            "-repackage-pkg-signing-", "-repackage-pkg-notarization-"
        )
        assert job["label"] != dep_job.label, (
            f"Unable to determine label for {config.kind}"
        )

        attributes = job.setdefault("attributes", {})
        attributes.update(copy_attributes_from_dependent_job(dep_job))
        # The index job name `repackage_routes` builds. Keep it in sync with
        # the one `signing` sets for `enterprise-repack-mac-*`.
        attributes["repackage_type"] = "enterprise-repack-" + repack_config.replace(
            "/", "_"
        )

        job["upstream-artifacts"] = [
            {
                "taskId": {"task-reference": f"<{dep_job.kind}>"},
                "taskType": "signing",
                "paths": sorted(
                    path
                    for path in dep_job.attributes.get("release_artifacts", [])
                    if path.endswith(".pkg")
                ),
                "formats": ["apple_notarization_stacked"],
            }
        ]

        job.setdefault("treeherder", {})["symbol"] = pkg_treeherder_symbol(
            job, repack_config
        )
        job.setdefault("extra", {}).update({
            key: extra[key] for key in REPACK_KEYS if key in extra
        })

        yield job
