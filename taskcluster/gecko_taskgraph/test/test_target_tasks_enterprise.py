# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

import pytest
from mozunit import main
from taskgraph.graph import Graph
from taskgraph.task import Task
from taskgraph.taskgraph import TaskGraph

from gecko_taskgraph import target_tasks

# The `{partner}/{sub_config}` repack configs the enterprise manifest hands
# out. `moz` and `hosted` are what `enterprise-firefox` resolves to, `smp` is
# the test partner `enterprise-firefox-try` uses.
REPACK_CONFIGS = (
    "moz/generic",
    "moz/prodGCP",
    "moz/stageGCP",
    "hosted/pilotProd",
    "hosted/pilotStage",
    "smp/prodGCP",
    "smp/stageGCP",
)

PARAMETERS = {"release_product": "firefox-enterprise"}

NOT_A_REPACK = "build-linux64-enterprise-shippable/opt"

# The phase each per-repack kind runs in. The release promotion flavors select
# on it, the nightly ignores it.
REPACK_KINDS = {
    "enterprise-repack-repackage": "promote",
    "enterprise-oci-upload": "push",
    "enterprise-oci-tag": "ship",
}


def _task(kind, label, repack_config=None, **attributes):
    attributes = {
        "shippable": True,
        "shipping_product": "firefox-enterprise",
        **attributes,
    }
    extra = {"repack_config": repack_config} if repack_config else {}
    return Task(kind=kind, label=label, attributes=attributes, task={"extra": extra})


@pytest.fixture(autouse=True)
def no_cron_index(monkeypatch):
    """Without this the nightly bails out as soon as its index exists."""
    monkeypatch.setattr(target_tasks, "cron_index_exists", lambda *args, **kw: False)


@pytest.fixture
def graph():
    """One upload and one tag task per repack config, plus a task that is not
    fanned out per repack and so belongs to every variant."""
    tasks = {
        NOT_A_REPACK: _task("build", NOT_A_REPACK, shipping_phase="build"),
    }
    for repack_config in REPACK_CONFIGS:
        for kind, phase in REPACK_KINDS.items():
            label = f"{kind}-{repack_config.replace('/', '-')}"
            tasks[label] = _task(kind, label, repack_config, shipping_phase=phase)
    return TaskGraph(tasks=tasks, graph=Graph(nodes=set(tasks), edges=set()))


def repacks_of(labels, kind):
    """The repack configs `kind` was scheduled for, read back off the labels."""
    prefix = f"{kind}-"
    return sorted(
        label[len(prefix) :].replace("-", "/", 1)
        for label in labels
        if label.startswith(prefix)
    )


def test_nightly_schedules_upload_and_tag(graph):
    """What a nightly ends up with, as the union of its stage and prod
    variants. The try variant only runs on `enterprise-firefox-try`."""
    labels = target_tasks.target_tasks_nightly_enterprise(graph, PARAMETERS, {})

    assert repacks_of(labels, "enterprise-oci-upload") == [
        "moz/generic",
        "moz/prodGCP",
        "moz/stageGCP",
    ]
    assert repacks_of(labels, "enterprise-oci-tag") == [
        "moz/generic",
        "moz/prodGCP",
        "moz/stageGCP",
    ]


def test_nightly_builds_generic(graph):
    """`moz/generic` is built alongside the uploaded repacks, `hosted/*` is not."""
    labels = target_tasks.target_tasks_nightly_enterprise(graph, PARAMETERS, {})

    assert repacks_of(labels, "enterprise-repack-repackage") == [
        "moz/generic",
        "moz/prodGCP",
        "moz/stageGCP",
    ]


def test_smp_is_tagged_on_both_gcp_targets(graph):
    labels = target_tasks.target_tasks_nightly_enterprise_try(graph, PARAMETERS, {})

    assert repacks_of(labels, "enterprise-oci-upload") == [
        "smp/prodGCP",
        "smp/stageGCP",
    ]
    assert repacks_of(labels, "enterprise-oci-tag") == ["smp/prodGCP", "smp/stageGCP"]


def test_moz_is_tagged_on_stage_prod_generic(graph):
    """The console only imports tagged builds; serving them to users is gated
    by the console's own approval setting, not by the tag."""
    stage = target_tasks.target_tasks_nightly_enterprise_stage(graph, PARAMETERS, {})

    assert repacks_of(stage, "enterprise-oci-upload") == ["moz/stageGCP"]
    assert repacks_of(stage, "enterprise-oci-tag") == ["moz/stageGCP"]

    prod = target_tasks.target_tasks_nightly_enterprise_prod(graph, PARAMETERS, {})

    assert repacks_of(prod, "enterprise-oci-upload") == ["moz/prodGCP"]
    assert repacks_of(prod, "enterprise-oci-tag") == ["moz/prodGCP"]

    generic = target_tasks.target_tasks_nightly_enterprise_generic(
        graph, PARAMETERS, {}
    )

    assert repacks_of(generic, "enterprise-oci-upload") == ["moz/generic"]
    assert repacks_of(generic, "enterprise-oci-tag") == ["moz/generic"]


@pytest.mark.parametrize("kind", ("enterprise-oci-upload", "enterprise-oci-tag"))
def test_hosted_partner_is_not_scheduled(graph, kind):
    """`hosted/pilotProd` and `hosted/pilotStage` are in the `enterprise-firefox`
    manifest but in none of the variants' partner/sub_config maps, so the
    nightly neither uploads nor tags them. Asserted to pin the current
    behaviour: scheduling them is a change to those maps, not an accident."""
    labels = target_tasks.target_tasks_nightly_enterprise(graph, PARAMETERS, {})
    assert [r for r in repacks_of(labels, kind) if r.startswith("hosted/")] == []


def test_tasks_without_a_repack_config_are_always_scheduled(graph):
    """The filter only narrows tasks that name a repack; everything else the
    product ships is kept."""
    for method in (
        target_tasks.target_tasks_nightly_enterprise,
        target_tasks.target_tasks_nightly_enterprise_stage,
        target_tasks.target_tasks_nightly_enterprise_prod,
        target_tasks.target_tasks_nightly_enterprise_try,
    ):
        assert NOT_A_REPACK in method(graph, PARAMETERS, {})


def test_other_products_are_not_scheduled(graph):
    """`release_product` gates the whole filter."""
    labels = target_tasks.target_tasks_nightly_enterprise(
        graph, {"release_product": "firefox"}, {}
    )
    assert labels == []


def test_release_promotion_does_not_filter_on_the_repack_config(graph):
    """Unlike the nightly, the promotion flavors select on `shipping_phase`
    alone and never look at the repack config, so they schedule every upload
    and tag task the graph holds.

    What a repack publishes is decided earlier instead: a repack.cfg with no
    `registry_reference` gets no upload task built at all, so there is nothing
    here to select (see
    `enterprise_oci_registry.drop_repacks_without_a_registry`)."""
    push = target_tasks.target_tasks_push_firefox_enterprise(graph, PARAMETERS, {})
    ship = target_tasks.target_tasks_ship_firefox_enterprise(graph, PARAMETERS, {})

    every_config = sorted(REPACK_CONFIGS)
    assert repacks_of(push, "enterprise-oci-upload") == every_config
    assert repacks_of(push, "enterprise-oci-tag") == []
    assert repacks_of(ship, "enterprise-oci-upload") == every_config
    assert repacks_of(ship, "enterprise-oci-tag") == every_config


def test_ship_never_tags_what_push_did_not_upload(graph):
    """Holds whatever the partner/sub_config rules end up being: a tag moves
    the reference users follow, so the image it points at has to have been
    pushed by the same release."""
    push = target_tasks.target_tasks_push_firefox_enterprise(graph, PARAMETERS, {})
    ship = target_tasks.target_tasks_ship_firefox_enterprise(graph, PARAMETERS, {})

    assert set(repacks_of(ship, "enterprise-oci-tag")) <= set(
        repacks_of(push, "enterprise-oci-upload")
    )


def test_nightly_never_tags_what_it_did_not_upload(graph):
    labels = target_tasks.target_tasks_nightly_enterprise(graph, PARAMETERS, {})

    assert set(repacks_of(labels, "enterprise-oci-tag")) <= set(
        repacks_of(labels, "enterprise-oci-upload")
    )


def _test_task(
    kind,
    test_platform,
    build_platform,
    provisioner="enterprise-t",
    label=None,
    treeherder_platform=None,
    **attributes,
):
    label = label or f"{kind}-{test_platform}-{provisioner}"
    task = {"provisionerId": provisioner}
    if treeherder_platform:
        task["extra"] = {"treeherder": {"machine": {"platform": treeherder_platform}}}
    return Task(
        kind=kind,
        label=label,
        attributes={
            "build_platform": build_platform,
            "build_type": "debug",
            "test_platform": test_platform,
            **attributes,
        },
        task=task,
    )


def _with_tests(monkeypatch, tasks, level):
    tasks = {t.label: t for t in tasks}
    graph = TaskGraph(tasks=tasks, graph=Graph(nodes=set(tasks), edges=set()))
    monkeypatch.setattr(
        target_tasks, "target_tasks_default", lambda g, *args: list(g.tasks)
    )
    parameters = {
        "tasks_for": "github-push",
        "project": "enterprise-firefox",
        "level": level,
        "release_product": "firefox-enterprise",
    }
    return target_tasks.target_tasks_enterprise_firefox_with_tests(
        graph, parameters, {}
    )


@pytest.mark.parametrize("level", ("1", "3"))
@pytest.mark.parametrize(
    "task",
    (
        _test_task("valgrind", None, "linux64-enterprise/debug"),
        _test_task("test-apk", None, "android-arm-enterprise/debug"),
        _test_task("instrumented-build-apk", None, "android-arm-enterprise/debug"),
        _test_task(
            "generate-baseline-profile-firebase", None, "android-arm-enterprise/debug"
        ),
        _test_task(
            "instrumented-build-macrobenchmark-apk",
            None,
            "android-arm-enterprise/debug",
        ),
        _test_task("run-macrobenchmark-firebase", None, "android-arm-enterprise/debug"),
        _test_task("ui-test-apk", None, "android-arm-enterprise/debug"),
        _test_task(
            "web-platform-tests",
            "linux2404-64-enterprise/debug",
            "linux64-enterprise/debug",
        ),
        _test_task(
            "reftest", "linux2404-64-enterprise/debug", "linux64-enterprise/debug"
        ),
        _test_task(
            "mochitest",
            "linux2404-64-enterprise/debug",
            "linux64-enterprise/debug",
            provisioner="proj-autophone",
        ),
        _test_task("mochitest", "android-hw-a55-14-0-arm8/debug", "android-arm/debug"),
        _test_task("mochitest", "windows11-aarch64-24h2/debug", "win64-aarch64/debug"),
        _test_task(
            "mochitest",
            "android-em-14-x86_64/debug",
            "android-x86_64",
            label="test-android-em-14-x86_64/debug-geckoview-mochitest-plain-1",
        ),
        _test_task(
            "toolchain",
            None,
            None,
            label="toolchain-linux64-android34-avd-x86_64-repack",
        ),
        _test_task(
            "webrender",
            None,
            "android",
            label="webrender-android-emulator-debug",
        ),
        _test_task(
            "source-test",
            None,
            None,
            label="source-test-android-gradle-test",
            treeherder_platform="android-5-0-x86_64",
        ),
    ),
    ids=lambda t: t.label,
)
def test_with_tests_skips(monkeypatch, level, task):
    kept = _test_task(
        "mochitest", "linux2404-64-enterprise/debug", "linux64-enterprise/debug"
    )

    assert _with_tests(monkeypatch, [kept, task], level) == [kept.label]


@pytest.mark.parametrize(
    "task",
    (
        _test_task(
            "build",
            None,
            "android-x86_64",
            label="build-android-x86_64/debug",
            run_on_projects=["enterprise-firefox"],
        ),
        _test_task(
            "upload-symbols",
            None,
            "android-x86_64",
            label="build-android-x86_64/debug-upload-symbols",
        ),
        _test_task(
            "source-test",
            None,
            None,
            label="source-test-android-detekt-detekt-focus",
            treeherder_platform="lint",
        ),
    ),
    ids=lambda t: t.label,
)
def test_with_tests_keeps_android_builds_and_lints(monkeypatch, task):
    """Level 3 only: below it, builds not named enterprise are dropped anyway."""
    assert _with_tests(monkeypatch, [task], "3") == [task.label]


@pytest.mark.parametrize(
    "project,simulated",
    [
        ("enterprise-firefox", "enterprise-firefox"),
        ("enterprise-firefox-try", "enterprise-firefox"),
        # The comm decision runs on the `enterprise` trust domain too, and its
        # tasks only list enterprise-thunderbird (bug 2096500).
        ("enterprise-thunderbird", "enterprise-thunderbird"),
        ("enterprise-thunderbird-try", "enterprise-thunderbird"),
        # Upstream test parameters keep simulating enterprise-firefox.
        ("mozilla-central", "enterprise-firefox"),
    ],
)
def test_staging_release_simulates_the_project_of_the_product(project, simulated):
    keep = target_tasks._filter_by_release_project(
        {"project": project, "release_type": "release-enterprise", "level": "1"},
        {"trust-domain": "enterprise"},
    )
    for target in ("enterprise-firefox", "enterprise-thunderbird"):
        task = _task("build", f"build-{target}", run_on_projects=[target])
        assert keep(task) is (target == simulated)


def _graph_of(*tasks):
    tasks = {task.label: task for task in tasks}
    return TaskGraph(tasks=tasks, graph=Graph(nodes=set(tasks), edges=set()))


def _comm_decision():
    return Task(kind="comm-decision", label="comm-decision", attributes={}, task={})


def test_nightly_generates_the_comm_graph(graph):
    """The Gecko nightly also schedules the comm decision task, which runs the
    same method on the comm graph."""
    graph = _graph_of(*graph.tasks.values(), _comm_decision())
    labels = target_tasks.target_tasks_nightly_enterprise(graph, PARAMETERS, {})
    assert "comm-decision" in labels


def test_nightly_already_ran_skips_the_comm_graph(graph, monkeypatch):
    monkeypatch.setattr(target_tasks, "cron_index_exists", lambda *args, **kw: True)
    graph = _graph_of(*graph.tasks.values(), _comm_decision())
    assert target_tasks.target_tasks_nightly_enterprise(graph, PARAMETERS, {}) == []


def test_thunderbird_nightly_repacks_every_partner_config():
    """In the comm graph, the nightly selects the Thunderbird Enterprise tasks,
    with every partner config of the Thunderbird manifest."""
    graph = _graph_of(
        _task(
            "build",
            "build-linux64-enterprise-shippable/opt",
            shipping_product="thunderbird-enterprise",
        ),
        *(
            _task(
                "enterprise-repack-repackage",
                f"enterprise-repack-repackage-{config.replace('/', '-')}",
                config,
                shipping_product="thunderbird-enterprise",
            )
            for config in ("moz/generic", "moz/sbxTb", "hosted/vesta", "smp/sbxTb")
        ),
        _task("build", "build-linux64-firefox/opt"),
    )
    parameters = {
        "release_product": "thunderbird-enterprise",
        "release_partner_config": {
            "enterprise-repack-repackage": {
                "moz": {"generic": {}, "sbxTb": {}},
                "hosted": {"vesta": {}},
            },
            "repackage-msi": {"moz": {"generic": {}}},
        },
    }
    labels = target_tasks.target_tasks_nightly_enterprise(graph, parameters, {})
    assert sorted(labels) == [
        "build-linux64-enterprise-shippable/opt",
        "enterprise-repack-repackage-hosted-vesta",
        "enterprise-repack-repackage-moz-generic",
        "enterprise-repack-repackage-moz-sbxTb",
    ]


@pytest.mark.parametrize(
    "release_product,with_comm_decision,expected",
    (
        (
            "firefox-enterprise",
            True,
            ["maybe-release-firefox-enterprise", "comm-decision"],
        ),
        # The comm graph has no comm decision task.
        ("thunderbird-enterprise", False, ["maybe-release-thunderbird-enterprise"]),
    ),
)
def test_daily_releases_enterprise(release_product, with_comm_decision, expected):
    tasks = [
        _task("maybe-release", f"maybe-release-{product}", shipping_product=product)
        for product in ("firefox", "firefox-enterprise", "thunderbird-enterprise")
    ]
    if with_comm_decision:
        tasks.append(_comm_decision())
    labels = target_tasks.target_tasks_daily_releases_enterprise(
        _graph_of(*tasks), {"release_product": release_product}, {}
    )
    assert labels == expected


if __name__ == "__main__":
    main()
