# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

from types import SimpleNamespace

import pytest
from mozunit import main
from taskgraph.task import Task

from gecko_taskgraph.test.conftest import FakeParameters
from gecko_taskgraph.transforms.enterprise_repack_pkg_notarization import (
    make_notarization_job,
)
from gecko_taskgraph.transforms.enterprise_repack_pkg_signing import (
    make_task_description,
)
from gecko_taskgraph.transforms.repackage_routes import add_indexes
from gecko_taskgraph.util.signed_artifacts import (
    generate_specifications_of_artifacts_to_sign,
)
from gecko_taskgraph.util.verify import _verify_enterprise_mac_repack_groups

PLATFORM = "macosx64-enterprise-shippable"
PREFIX = "project/enterprise/repacks"
REPACK = "moz/stageGCP"
LOCALES = ["de", "en-US", "fr"]
SIGNING_KIND = "enterprise-repack-repackage-pkg-signing"
NOTARIZATION_KIND = "enterprise-repack-repackage-pkg-notarization"
REPACK_EXTRA = {
    "repack_config": REPACK,
    "repack_locales": LOCALES,
    "repack_ids": [f"{REPACK}/{locale}" for locale in LOCALES],
}


def pkg_paths():
    return [f"{PREFIX}/{REPACK}/{locale}/target.pkg" for locale in LOCALES]


def dep_task(kind, label, release_artifacts):
    return Task(
        kind=kind,
        label=label,
        attributes={
            "artifact_prefix": PREFIX,
            "build_platform": PLATFORM,
            "build_type": "opt",
            "shippable": True,
            "shipping_phase": "promote",
            "shipping_product": "firefox-enterprise",
            "run_on_projects": [],
            "release_artifacts": release_artifacts,
        },
        task={
            "extra": dict(
                REPACK_EXTRA,
                treeherder={
                    "machine": {"platform": "osx-cross-enterprise-shippable"},
                    "collection": {"opt": True},
                    "tier": 1,
                },
            )
        },
    )


def repackage_dep(release_artifacts=None):
    """An ``enterprise-repack-repackage`` task: dmg, mar and pkg per locale."""
    if release_artifacts is None:
        release_artifacts = [
            f"{PREFIX}/{REPACK}/{locale}/target.{ext}"
            for locale in LOCALES
            for ext in ("dmg", "complete.mar", "pkg")
        ]
    return dep_task(
        "enterprise-repack-repackage",
        f"enterprise-repack-repackage-moz_stageGCP-{PLATFORM}/opt",
        release_artifacts,
    )


def sign(run_transform, dep, level="3"):
    job = {
        "attributes": {"primary-dependency-label": dep.label},
        "shipping-product": "firefox-enterprise",
        "shipping-phase": "promote",
        "treeherder-group": "BMS-Ent",
    }
    return list(
        run_transform(
            make_task_description,
            [job],
            kind=SIGNING_KIND,
            params=FakeParameters({
                "level": level,
                "project": "enterprise-firefox",
                "head_ref": "refs/heads/enterprise-main",
            }),
            kind_dependencies_tasks={dep.label: dep},
        )
    )[0]


def test_signs_only_the_pkgs_one_by_one(run_transform):
    task = sign(run_transform, repackage_dep())

    assert task["label"] == f"{SIGNING_KIND}-moz_stageGCP-{PLATFORM}/opt"
    assert task["worker"]["implementation"] == "iscript"
    assert task["worker"]["mac-behavior"] == "mac_sign_pkg"
    assert task["worker"]["upstream-artifacts"] == [
        {
            "taskId": {"task-reference": "<enterprise-repack-repackage>"},
            "taskType": "repackage",
            "paths": [path],
            "formats": ["mac_single_file"],
        }
        for path in pkg_paths()
    ]
    assert task["dependencies"] == {
        "enterprise-repack-repackage": repackage_dep().label
    }


def test_signing_is_shown_with_the_app_signing_of_the_repack(run_transform):
    task = sign(run_transform, repackage_dep())

    assert task["treeherder"]["symbol"] == "BMS-Ent(moz/stageGCP)"
    assert task["treeherder"]["platform"] == "osx-cross-enterprise-shippable/opt"
    assert task["extra"] == REPACK_EXTRA
    assert task["shipping-phase"] == "promote"
    assert task["shipping-product"] == "firefox-enterprise"
    assert task["attributes"]["signed"] is True


@pytest.mark.parametrize(
    "level,worker_type", [("3", "mac-signing"), ("1", "mac-depsigning")]
)
def test_signing_worker_follows_the_level(run_transform, level, worker_type):
    assert sign(run_transform, repackage_dep(), level=level)["worker-type"] == (
        worker_type
    )


def test_a_repackage_without_pkg_is_an_error(run_transform):
    dep = repackage_dep([f"{PREFIX}/{REPACK}/de/target.dmg"])
    with pytest.raises(Exception, match="does not publish any .pkg"):
        sign(run_transform, dep)


def pkg_signing_dep():
    return dep_task(
        SIGNING_KIND,
        f"{SIGNING_KIND}-moz_stageGCP-{PLATFORM}/opt",
        pkg_paths(),
    )


def notarize(run_transform, dep):
    job = {
        "attributes": {"primary-dependency-label": dep.label},
        "shipping-product": "firefox-enterprise",
        "shipping-phase": "promote",
        "treeherder-group": "BMN-Ent",
    }
    return list(
        run_transform(
            make_notarization_job,
            [job],
            kind=NOTARIZATION_KIND,
            params=FakeParameters({"level": "3", "project": "enterprise-firefox"}),
            kind_dependencies_tasks={dep.label: dep},
        )
    )[0]


def test_notarizes_the_signed_pkgs(run_transform):
    job = notarize(run_transform, pkg_signing_dep())

    assert job["label"] == f"{NOTARIZATION_KIND}-moz_stageGCP-{PLATFORM}/opt"
    assert job["upstream-artifacts"] == [
        {
            "taskId": {"task-reference": f"<{SIGNING_KIND}>"},
            "taskType": "signing",
            "paths": pkg_paths(),
            "formats": ["apple_notarization_stacked"],
        }
    ]
    assert job["treeherder"]["symbol"] == "BMN-Ent(moz/stageGCP)"
    assert "treeherder-group" not in job
    assert job["extra"] == REPACK_EXTRA


def test_notarization_takes_over_the_repack_index(run_transform):
    """The job name must stay the one `enterprise-repack-mac-notarization`
    used, so the repack's .pkg is found at the same index path."""
    job = notarize(run_transform, pkg_signing_dep())
    job = list(run_transform(add_indexes, [job]))[0]

    assert job["index"] == {
        "job-name": f"{PLATFORM}-enterprise-repack-moz_stageGCP",
        "product": "firefox",
        # A `locale` attribute would turn this into the `l10n` index.
        "type": "shippable",
    }


@pytest.mark.parametrize(
    "kind,ships_pkg",
    [
        ("enterprise-repack-mac-notarization", False),
        ("release-partner-repack-mac-notarization", True),
        ("release-eme-free-repack-mac-notarization", True),
    ],
)
def test_app_notarization_of_enterprise_repacks_leaves_the_pkg_out(kind, ships_pkg):
    job = {"attributes": {"build_platform": PLATFORM, "artifact_prefix": PREFIX}}
    specs = generate_specifications_of_artifacts_to_sign(
        SimpleNamespace(kind=kind), job, kind=kind
    )

    artifacts = [path for spec in specs for path in spec["artifacts"]]
    assert f"{PREFIX}/{{locale}}/target.tar.gz" in artifacts
    assert (f"{PREFIX}/{{locale}}/target.pkg" in artifacts) is ships_pkg


def th_task(kind, repack_config=None):
    extra = {"repack_config": repack_config} if repack_config else {}
    return Task(kind=kind, label=f"{kind}-label", attributes={}, task={"extra": extra})


@pytest.mark.parametrize(
    "kind,group",
    [
        ("enterprise-repack-repackage-pkg-signing", "BMS-Ent"),
        ("enterprise-repack-repackage-pkg-notarization", "BMN-Ent"),
        ("enterprise-repack-mac-signing", "BMSapp-Ent"),
        ("enterprise-repack-mac-notarization", "BMNapp-Ent"),
    ],
)
def test_verify_mac_repack_groups_accepts_the_kind_group(kind, group):
    _verify_enterprise_mac_repack_groups(th_task(kind, REPACK), group, REPACK)


@pytest.mark.parametrize(
    "kind,group,symbol",
    [
        # The .app must not take the .pkg groups, and the other way around.
        ("enterprise-repack-mac-signing", "BMS-Ent", REPACK),
        ("enterprise-repack-repackage-pkg-notarization", "BMNapp-Ent", REPACK),
        # The symbol is the repack, nothing more.
        ("enterprise-repack-repackage-pkg-signing", "BMS-Ent", f"{REPACK}-pkg"),
        # No other kind may use those groups, as a group or a bare symbol.
        ("repackage", None, "BMS-Ent"),
        ("enterprise-repack-repackage", "BMN-Ent", REPACK),
    ],
)
def test_verify_mac_repack_groups_rejects(kind, group, symbol):
    with pytest.raises(Exception, match="Enterprise job"):
        _verify_enterprise_mac_repack_groups(th_task(kind, REPACK), group, symbol)


if __name__ == "__main__":
    main()
