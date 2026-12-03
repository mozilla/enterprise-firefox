# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.
"""
Sign the macOS .pkg installers an enterprise repack repackage task produced.

This is the enterprise counterpart of ``repackage_pkg_signing`` (bug 1812480):
the shipped .pkg is the one ``mach repackage pkg`` builds from the signed
.app, not the one iscript builds as a by-product of
``enterprise-repack-mac-signing``. ``mozpack.pkg`` cannot sign, so the
installer is signed here and notarized by
``enterprise-repack-repackage-pkg-notarization``.

What differs from upstream is that every task is specific to one repack, which
holds all of its locales: the label and the treeherder symbol are qualified by
it, and the repack keys are passed along on ``extra`` for
``enterprise_release_definition``. The signed .pkg keeps the path it had in
the repackage task, ``{repack_config}/{locale}/target.pkg``.

On treeherder these tasks, and only these, are ``BMS-Ent(<repack>)`` and
``BMN-Ent(<repack>)``: the groups are the kinds' ``treeherder-group``. The
.app tasks of ``enterprise-repack-mac-{signing,notarization}`` are
``BMSapp-Ent``/``BMNapp-Ent``.
"""

from mozilla_taskgraph.util.attributes import copy_attributes_from_dependent_job
from taskgraph.transforms.base import TransformSequence
from taskgraph.util.dependencies import get_primary_dependency
from taskgraph.util.treeherder import inherit_treeherder_from_dep

from gecko_taskgraph.util.scriptworker import get_signing_type_per_platform

transforms = TransformSequence()

# The keys identifying the repack a task covers, as `chunk_partners` sets them
# on its `extra`. Passed through so downstream consumers find them here too.
REPACK_KEYS = ("repack_config", "repack_locales", "repack_ids")


def pkg_treeherder_symbol(job, repack_config):
    """`{treeherder-group}({repack_config})`, the group coming from the kind."""
    return f"{job.pop('treeherder-group')}({repack_config})"


@transforms.add
def make_task_description(config, jobs):
    for job in jobs:
        dep_job = get_primary_dependency(config, job)
        assert dep_job

        extra = dep_job.task["extra"]
        repack_config = extra["repack_config"]
        build_platform = dep_job.attributes.get("build_platform")
        is_shippable = bool(dep_job.attributes.get("shippable"))

        upstream_artifacts = [
            {
                "taskId": {"task-reference": f"<{dep_job.kind}>"},
                "taskType": "repackage",
                "paths": [path],
                "formats": ["mac_single_file"],
            }
            for path in sorted(dep_job.attributes.get("release_artifacts", []))
            if path.endswith(".pkg")
        ]
        if not upstream_artifacts:
            raise Exception(f"{dep_job.label} does not publish any .pkg to sign")

        treeherder = inherit_treeherder_from_dep(job, dep_job)
        treeherder["symbol"] = pkg_treeherder_symbol(job, repack_config)

        attributes = copy_attributes_from_dependent_job(dep_job)
        attributes["signed"] = True

        # Same worker choice as the `signing` transform does for the .app.
        worker_type = (
            "mac-signing"
            if is_shippable and int(config.params["level"]) == 3
            else "mac-depsigning"
        )

        task = {
            "label": dep_job.label.replace(
                "enterprise-repack-repackage-", f"{config.kind}-"
            ),
            "description": (
                f"Signing of the macOS pkg installers for enterprise repack "
                f"'{repack_config}' for build "
                f"'{build_platform}/{dep_job.attributes.get('build_type')}'"
            ),
            "worker-type": worker_type,
            "worker": {
                "implementation": "iscript",
                "signing-type": get_signing_type_per_platform(
                    build_platform, is_shippable, config
                ),
                "upstream-artifacts": upstream_artifacts,
                "mac-behavior": "mac_sign_pkg",
            },
            "dependencies": {dep_job.kind: dep_job.label},
            "attributes": attributes,
            "run-on-projects": dep_job.attributes.get("run_on_projects"),
            "run-on-repo-type": job.get("run-on-repo-type", ["git", "hg"]),
            "treeherder": treeherder,
            "extra": {key: extra[key] for key in REPACK_KEYS if key in extra},
        }
        for key in ("shipping-product", "shipping-phase"):
            if job.get(key):
                task[key] = job[key]

        yield task
