# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

import copy
import json

import pytest
from mozunit import main
from taskgraph.parameters import Parameters

from gecko_taskgraph.actions import registry
from gecko_taskgraph.util import comm_decision
from gecko_taskgraph.util import taskgraph as util_taskgraph

DECISION_ID = "DDDDDDDDDDDDDDDDDDDDDD"
COMM_DECISION_ID = "XXXXXXXXXXXXXXXXXXXXXX"
ACTION_ID = "AAAAAAAAAAAAAAAAAAAAAA"
COMM_TASK_ID = "TTTTTTTTTTTTTTTTTTTTTT"
REV = "8a7d396c7a8bfb881c82226b8fa85636611cfe84"
CHILD_INDEX = f"enterprise.v2.enterprise-firefox.revision.{REV}.taskgraph.comm"

PARAMS = {
    "base_repository": "https://github.com/mozilla/enterprise-firefox",
    "base_rev": "6c50365df54875a4f88cef4f73f37e531b8e3942",
    "head_ref": "refs/heads/enterprise-main",
    "head_repository": "https://github.com/mozilla/enterprise-firefox",
    "head_rev": REV,
    "level": "3",
    "owner": "someone@mozilla.com",
    "project": "enterprise-firefox",
    "pushlog_id": "0",
    "repository_type": "git",
    "tasks_for": "github-push",
}
COMM_PARAMS = dict(
    PARAMS,
    project="enterprise-thunderbird",
    comm_base_repository="https://github.com/thunderbird/thunderbird-desktop",
    comm_base_ref="refs/heads/main",
    comm_base_rev="b38b9f797b910623b3b552ef7b400382fa177c42",
    comm_head_repository="https://github.com/thunderbird/thunderbird-desktop",
    comm_head_ref="refs/heads/main",
    comm_head_rev="b38b9f797b910623b3b552ef7b400382fa177c42",
    child_graph={"project": "enterprise-firefox", "index": CHILD_INDEX},
)


def make_definition(command_args, env, routes, extra):
    return {
        "taskGroupId": DECISION_ID,
        "schedulerId": "enterprise-level-3",
        "provisionerId": "enterprise-3",
        "workerType": "decision",
        "priority": "very-low",
        "created": "2026-11-06T00:00:00.000Z",
        "deadline": "2026-11-07T00:00:00.000Z",
        "expires": "2027-11-06T00:00:01.000Z",
        "dependencies": [],
        "requires": "all-completed",
        "retries": 5,
        "routes": routes,
        "scopes": [
            "assume:repo:github.com/mozilla/enterprise-firefox:branch:enterprise-main"
        ],
        "tags": {"kind": "decision-task", "project": "enterprise-firefox"},
        "metadata": {
            "name": "Decision Task (push)",
            "description": "The task that creates all of the other tasks",
            "owner": "someone@mozilla.com",
            "source": f"https://github.com/mozilla/enterprise-firefox/raw/{REV}/.taskcluster.yml",
        },
        "payload": {
            "env": dict(
                {
                    "GECKO_BASE_REPOSITORY": PARAMS["base_repository"],
                    "GECKO_BASE_REV": PARAMS["base_rev"],
                    "GECKO_HEAD_REPOSITORY": PARAMS["head_repository"],
                    "GECKO_HEAD_REF": PARAMS["head_ref"],
                    "GECKO_HEAD_REV": REV,
                    "GECKO_REPOSITORY_TYPE": "git",
                    "REPOSITORIES": json.dumps({"gecko": "Mozilla Firefox"}),
                },
                **env,
            ),
            "cache": {
                "enterprise-level-3-enterprise-firefox-checkouts-git-shallow-v1": "/builds/worker/checkouts"
            },
            "image": "mozillareleases/gecko_decision:6.0.0",
            "command": [
                "/builds/worker/bin/run-task-git",
                "--gecko-checkout=/builds/worker/checkouts/gecko",
                "--gecko-shallow-clone",
                "--",
                "bash",
                "-cx",
                "cd /builds/worker/checkouts/gecko && ./mach taskgraph " + command_args,
            ],
            "artifacts": {
                "public": {
                    "type": "directory",
                    "path": "/builds/worker/artifacts",
                    "expires": "2027-11-06T00:00:00.000Z",
                },
                "public/docker-contexts": {
                    "type": "directory",
                    "path": "/builds/worker/checkouts/gecko/docker-contexts",
                    "expires": "2026-11-13T00:00:00.000Z",
                },
            },
        },
        "extra": extra,
    }


DECISION_DEF = make_definition(
    "decision --project=enterprise-firefox",
    {},
    [
        "checks",
        f"tc-treeherder.v2.enterprise-main.{REV}",
        "index.enterprise.v2.enterprise-firefox.branch.enterprise-main.latest.taskgraph.decision",
        f"index.enterprise.v2.enterprise-firefox.revision.{REV}.taskgraph.decision",
    ],
    {
        "tasks_for": "github-push",
        "treeherder": {"machine": {"platform": "gecko-decision"}, "symbol": "D"},
    },
)

ACTION_DEF = make_definition(
    "action-callback",
    {
        "ACTION_TASK_GROUP_ID": DECISION_ID,
        "ACTION_TASK_ID": json.dumps(COMM_TASK_ID),
        "ACTION_INPUT": "{}",
        "ACTION_CALLBACK": "retrigger",
    },
    [
        "checks",
        f"tc-treeherder.v2.enterprise-main.{REV}",
        f"index.enterprise.v2.enterprise-firefox.revision.{REV}.taskgraph.actions.{ACTION_ID}",
    ],
    {
        "tasks_for": "action",
        "parent": DECISION_ID,
        "action": {"name": "retrigger"},
        "treeherder": {
            "machine": {"platform": "gecko-decision"},
            "groupSymbol": "AC",
            "symbol": "rt",
        },
    },
)


COMM_REV_FILE_CONTENT = """\
base-repository: https://github.com/thunderbird/thunderbird-desktop
head-repository: https://github.com/thunderbird/thunderbird-desktop
refs:
    enterprise-main: refs/heads/main
    enterprise-beta: refs/heads/beta
    enterprise-release: refs/heads/release
    default: refs/heads/main
base-rev: b38b9f797b910623b3b552ef7b400382fa177c42
head-rev: b38b9f797b910623b3b552ef7b400382fa177c42
"""


@pytest.fixture
def task_definitions(monkeypatch, tmp_path):
    # Independent of the revision the tree pins.
    comm_rev = tmp_path / ".comm_rev.yml"
    comm_rev.write_text(COMM_REV_FILE_CONTENT)
    monkeypatch.setattr(comm_decision, "COMM_REV_FILE", str(comm_rev))
    definitions = {
        DECISION_ID: DECISION_DEF,
        ACTION_ID: ACTION_DEF,
        COMM_TASK_ID: {"taskGroupId": COMM_DECISION_ID},
    }
    monkeypatch.setattr(
        comm_decision,
        "get_task_definition",
        lambda task_id: copy.deepcopy(definitions[task_id]),
    )
    return definitions


def test_make_comm_decision_task(monkeypatch, graph_config, task_definitions):
    monkeypatch.setenv("TASK_ID", DECISION_ID)
    taskdesc = comm_decision.make_comm_decision_task(
        graph_config, Parameters(strict=False, **PARAMS)
    )
    task = taskdesc["task"]
    env = task["payload"]["env"]

    assert taskdesc["label"] == "comm-decision"
    assert taskdesc["optimization"] is None
    # Copied from the decision task by the replicate transform.
    assert task["taskGroupId"] == DECISION_ID
    assert task["scopes"] == DECISION_DEF["scopes"]
    assert task["payload"]["cache"] == DECISION_DEF["payload"]["cache"]
    assert task["priority"] == "very-low"
    # Revisions put back after the replicate transform removed them.
    assert env["GECKO_HEAD_REV"] == REV
    assert env["GECKO_BASE_REV"] == PARAMS["base_rev"]
    assert env["COMM_HEAD_REPOSITORY"] == (
        "https://github.com/thunderbird/thunderbird-desktop"
    )
    assert env["COMM_HEAD_REF"] == "refs/heads/main"
    assert json.loads(env["TASKGRAPH_CHILD_GRAPH"]) == {
        "project": "enterprise-firefox",
        "index": CHILD_INDEX,
    }
    assert json.loads(env["REPOSITORIES"]) == comm_decision.REPOSITORIES

    command = task["payload"]["command"]
    assert command[3:6] == [
        "--comm-checkout=/builds/worker/checkouts/gecko/comm",
        "--comm-shallow-clone",
        "--",
    ]
    assert "taskgraph decision" in command[-1]
    assert "--project=enterprise-thunderbird" in command[-1]
    assert "--root=comm/taskcluster" in command[-1]
    assert "--allow-parameter-override" not in command[-1]

    assert task["routes"] == [
        "checks",
        f"tc-treeherder.v2.enterprise-main.{REV}",
        "index.enterprise.v2.enterprise-firefox.branch.enterprise-main.latest.taskgraph.comm-decision",
        f"index.{CHILD_INDEX}-decision",
    ]
    assert task["extra"]["treeherder"] == {
        "machine": {"platform": "gecko-decision"},
        "collection": {"opt": True},
        "symbol": "DC",
    }
    assert task["metadata"]["source"].startswith(
        "https://github.com/thunderbird/thunderbird-desktop/raw/"
    )
    assert task["tags"]["project"] == "enterprise-thunderbird"
    # The lifetimes of the decision task, which replicate shortens.
    assert task["expires"] == {"relative-datestamp": f"{365 * 86400 + 1} seconds"}
    assert task["payload"]["artifacts"]["public"]["expires"] == {
        "relative-datestamp": f"{365 * 86400} seconds"
    }
    assert task["payload"]["artifacts"]["public/docker-contexts"]["expires"] == {
        "relative-datestamp": f"{7 * 86400} seconds"
    }


def test_make_comm_decision_task_cron(monkeypatch, graph_config, task_definitions):
    """The comm copy of a cron decision task takes over its cron options, and
    is indexed next to it."""
    monkeypatch.setenv("TASK_ID", DECISION_ID)
    task_definitions[DECISION_ID] = definition = copy.deepcopy(DECISION_DEF)
    definition["payload"]["command"][-1] = (
        "cd /builds/worker/checkouts/gecko && ./mach taskgraph decision "
        "--pushlog-id='0' --project='enterprise-firefox' "
        "--target-tasks-method=nightly_enterprise --include-push-tasks"
    )
    definition["routes"] = [
        "checks",
        f"tc-treeherder.v2.enterprise-main.{REV}",
        "index.enterprise.v2.enterprise-firefox.branch.enterprise-main.latest.taskgraph.decision-nightly-enterprise",
        f"index.enterprise.v2.enterprise-firefox.revision.{REV}.taskgraph.decision-nightly-enterprise",
        f"index.enterprise.v2.enterprise-firefox.revision.{REV}.cron.{DECISION_ID}",
    ]
    definition["extra"]["treeherder"] = {
        "machine": {"platform": "gecko-decision"},
        "groupSymbol": "cron",
        "symbol": "Nent",
    }
    params = dict(PARAMS, tasks_for="cron", target_tasks_method="nightly_enterprise")
    task = comm_decision.make_comm_decision_task(
        graph_config, Parameters(strict=False, **params)
    )["task"]

    script = task["payload"]["command"][-1]
    assert "--tasks-for=cron" in script
    assert "--target-tasks-method=nightly_enterprise --include-push-tasks" in script
    assert task["routes"] == [
        "checks",
        f"tc-treeherder.v2.enterprise-main.{REV}",
        "index.enterprise.v2.enterprise-firefox.branch.enterprise-main.latest.taskgraph.comm-decision-nightly-enterprise",
        f"index.{CHILD_INDEX}-decision-nightly-enterprise",
        f"index.{CHILD_INDEX}-cron.{DECISION_ID}",
    ]
    assert json.loads(task["payload"]["env"]["TASKGRAPH_CHILD_GRAPH"]) == {
        "project": "enterprise-firefox",
        "index": CHILD_INDEX,
    }
    assert task["extra"]["treeherder"]["groupSymbol"] == "cron"
    assert task["extra"]["treeherder"]["symbol"] == "Nent-comm"


@pytest.mark.parametrize(
    "tasks_for,method,expected",
    (
        ("github-push", "enterprise_firefox_with_tests_tasks", True),
        ("cron", "nightly_enterprise", True),
        ("cron", "daily_releases_enterprise", True),
        ("cron", "searchfox_index", False),
    ),
)
def test_comm_decision_kind_tasks_for(tasks_for, method, expected):
    from types import SimpleNamespace

    from gecko_taskgraph.transforms.comm_decision import filter_projects

    config = SimpleNamespace(
        params={
            "project": "enterprise-firefox",
            "tasks_for": tasks_for,
            "target_tasks_method": method,
        }
    )
    assert bool(list(filter_projects(config, [{"name": "comm-decision"}]))) == expected


def test_get_comm_env(monkeypatch, tmp_path):
    comm_rev = tmp_path / ".comm_rev.yml"
    comm_rev.write_text(
        "base-repository: https://github.com/thunderbird/thunderbird-desktop\n"
        "head-repository: https://github.com/someone/thunderbird-desktop\n"
        "refs:\n"
        "    enterprise-beta: refs/heads/beta\n"
        "    default: refs/heads/main\n"
        "base-rev: aaaa\n"
        "head-rev: bbbb\n"
    )
    monkeypatch.setattr(comm_decision, "COMM_REV_FILE", str(comm_rev))
    assert comm_decision.get_comm_env("refs/heads/enterprise-beta") == {
        "COMM_BASE_REPOSITORY": "https://github.com/thunderbird/thunderbird-desktop",
        "COMM_BASE_REF": "refs/heads/beta",
        "COMM_BASE_REV": "aaaa",
        "COMM_HEAD_REPOSITORY": "https://github.com/someone/thunderbird-desktop",
        "COMM_HEAD_REF": "refs/heads/beta",
        "COMM_HEAD_REV": "bbbb",
        "COMM_REPOSITORY_TYPE": "git",
    }
    assert (
        comm_decision.get_comm_env("refs/heads/some-feature")["COMM_HEAD_REF"]
        == "refs/heads/main"
    )


def test_make_comm_decision_task_try(monkeypatch, graph_config, task_definitions):
    monkeypatch.setenv("TASK_ID", DECISION_ID)
    task_definitions[DECISION_ID] = definition = copy.deepcopy(DECISION_DEF)
    definition["payload"]["command"][-1] += " --allow-parameter-override"
    definition["routes"] = [
        route.replace(".enterprise-firefox.", ".enterprise-firefox-try.")
        for route in definition["routes"]
    ]
    params = dict(PARAMS, project="enterprise-firefox-try")
    taskdesc = comm_decision.make_comm_decision_task(
        graph_config, Parameters(strict=False, **params)
    )
    script = taskdesc["task"]["payload"]["command"][-1]
    assert "--project=enterprise-thunderbird-try" in script
    assert "--allow-parameter-override" in script
    assert "--try-task-config-file=comm_try_task_config.json" in script


def test_make_comm_decision_task_pull_request(
    monkeypatch, graph_config, task_definitions
):
    monkeypatch.setenv("TASK_ID", DECISION_ID)
    task_definitions[DECISION_ID] = definition = copy.deepcopy(DECISION_DEF)
    definition["routes"] = [
        "checks",
        f"tc-treeherder.v2.enterprise-firefox-pr.{REV}",
        f"index.enterprise.v2.enterprise-firefox-pr.revision.{REV}.taskgraph.decision",
    ]
    params = dict(
        PARAMS,
        tasks_for="github-pull-request",
        level="1",
        base_ref="refs/heads/enterprise-beta",
        head_ref="refs/heads/some-feature",
    )
    taskdesc = comm_decision.make_comm_decision_task(
        graph_config, Parameters(strict=False, **params)
    )
    task = taskdesc["task"]
    child_index = f"enterprise.v2.enterprise-firefox-pr.revision.{REV}.taskgraph.comm"
    assert task["routes"] == [
        "checks",
        f"tc-treeherder.v2.enterprise-firefox-pr.{REV}",
        f"index.{child_index}-decision",
    ]
    env = task["payload"]["env"]
    assert json.loads(env["TASKGRAPH_CHILD_GRAPH"])["index"] == child_index
    # The Thunderbird ref of the pull request's base branch.
    assert env["COMM_HEAD_REF"] == "refs/heads/beta"
    assert "--tasks-for=github-pull-request" in task["payload"]["command"][-1]


@pytest.mark.parametrize(
    "task_group_id,parameters",
    (
        # From the Taskcluster UI: the action comes from the comm decision task.
        (COMM_DECISION_ID, COMM_PARAMS),
        # From Treeherder: the action comes from the Gecko decision task.
        (DECISION_ID, PARAMS),
    ),
)
def test_redirect_action_to_child_graph(
    monkeypatch, task_definitions, task_group_id, parameters
):
    import gecko_taskgraph.actions.util as actions_util

    monkeypatch.setenv("TASK_ID", ACTION_ID)
    monkeypatch.setattr(
        actions_util,
        "get_parameters",
        lambda task_id: {COMM_DECISION_ID: COMM_PARAMS}[task_id],
    )
    created = []
    monkeypatch.setattr(
        actions_util,
        "create_tasks",
        lambda graph_config, to_run, graph, label_to_taskid, params, decision_task_id: (
            created.append((graph[to_run[0]].task, decision_task_id))
        ),
    )

    assert comm_decision.redirect_action_to_child_graph(
        "taskcluster", task_group_id, COMM_TASK_ID, parameters
    )
    ((task, group),) = created
    env = task["payload"]["env"]
    assert group == COMM_DECISION_ID
    assert env["ACTION_TASK_GROUP_ID"] == COMM_DECISION_ID
    assert env["ACTION_CALLBACK"] == "retrigger"
    assert env["GECKO_HEAD_REV"] == REV
    assert env["COMM_HEAD_REV"] == COMM_PARAMS["comm_head_rev"]
    assert task["scopes"] == ACTION_DEF["scopes"]
    assert "action-callback --root=comm/taskcluster" in task["payload"]["command"][-1]
    assert task["routes"] == [
        "checks",
        f"tc-treeherder.v2.enterprise-main.{REV}",
        {"task-reference": f"index.{CHILD_INDEX}-actions.<self>"},
    ]
    assert task["extra"]["treeherder"]["symbol"] == "rt-comm"


def test_no_redirect_on_gecko_graph(monkeypatch, task_definitions):
    task_definitions[COMM_TASK_ID] = {"taskGroupId": DECISION_ID}
    monkeypatch.setenv("TASK_ID", ACTION_ID)
    assert not comm_decision.redirect_action_to_child_graph(
        "taskcluster", DECISION_ID, COMM_TASK_ID, PARAMS
    )
    assert not comm_decision.redirect_action_to_child_graph(
        "taskcluster", DECISION_ID, None, PARAMS
    )


def test_find_decision_task_child(monkeypatch, graph_config):
    found = []
    monkeypatch.setattr(
        util_taskgraph, "find_task_id", lambda index: found.append(index) or "id"
    )
    util_taskgraph.find_decision_task(COMM_PARAMS, graph_config)
    util_taskgraph.find_decision_task(PARAMS, graph_config)
    assert found == [
        f"{CHILD_INDEX}-decision",
        f"enterprise.v2.enterprise-firefox.revision.{REV}.taskgraph.decision",
    ]


def test_child_actions_json(graph_config):
    """The actions of a child graph use the top-level repository's hooks."""
    comm_config = copy.deepcopy(graph_config)
    comm_config._config["project-repo-param-prefix"] = "comm_"
    actions = registry.render_actions_json(
        Parameters(strict=False, **COMM_PARAMS), comm_config, COMM_DECISION_ID
    )["actions"]
    gecko_actions = registry.render_actions_json(
        Parameters(strict=False, **PARAMS), graph_config, DECISION_ID
    )["actions"]
    action = actions[0]
    assert action["hookId"] == gecko_actions[0]["hookId"]
    decision = action["hookPayload"]["decision"]
    assert decision["action"]["taskGroupId"] == COMM_DECISION_ID
    assert decision["repository"] == {
        "url": PARAMS["head_repository"],
        "project": "enterprise-firefox",
        "level": "3",
        "base_url": PARAMS["base_repository"],
    }
    assert decision["push"]["revision"] == REV
    assert decision["push"]["base_revision"] == PARAMS["base_rev"]


def test_child_graph_at_revision():
    other = "0123456789abcdef0123456789abcdef01234567"
    assert comm_decision.child_graph_at_revision(COMM_PARAMS["child_graph"], other) == {
        "project": "enterprise-firefox",
        "index": f"enterprise.v2.enterprise-firefox.revision.{other}.taskgraph.comm",
    }


@pytest.mark.parametrize(
    "label_to_taskid,expected",
    (
        # A redirected action task: its graph only has the comm action task.
        ({"comm-action": COMM_TASK_ID}, COMM_TASK_ID),
        # A comm action task, or a decision task.
        ({"build-linux64/opt": COMM_TASK_ID}, ACTION_ID),
        ({}, ACTION_ID),
    ),
)
def test_get_child_action_task_id(monkeypatch, label_to_taskid, expected):
    monkeypatch.setattr(
        comm_decision,
        "get_artifact",
        lambda task_id, name: {
            (ACTION_ID, "public/label-to-taskid.json"): label_to_taskid
        }[(task_id, name)],
    )
    assert comm_decision.get_child_action_task_id(ACTION_ID) == expected


@pytest.fixture
def run_release_promotion(monkeypatch, graph_config):
    """Run the release promotion callback on a graph with `params`, and return
    the decision task ids it looked up and the task ids of the previous graphs
    it read."""
    from gecko_taskgraph.actions import release_promotion  # noqa: PLC0415

    found, read = [], []

    def get_artifact(task_id, name):
        read.append(task_id)
        return {} if name == "public/full-task-graph.json" else dict(COMM_PARAMS)

    monkeypatch.setenv("TASK_ID", COMM_TASK_ID)
    monkeypatch.setattr(
        util_taskgraph,
        "find_task_id",
        lambda index: found.append(index) or COMM_DECISION_ID,
    )
    monkeypatch.setattr(release_promotion, "get_artifact", get_artifact)
    monkeypatch.setattr(
        comm_decision,
        "get_artifact",
        lambda task_id, name: (
            {"comm-action": COMM_TASK_ID}
            if task_id == ACTION_ID
            else {"build-linux64/opt": "B"}
        ),
    )
    monkeypatch.setattr(
        release_promotion, "list_task_group_incomplete_tasks", lambda _: []
    )
    monkeypatch.setattr(
        release_promotion, "find_existing_tasks_from_previous_kinds", lambda *args: {}
    )
    monkeypatch.setattr(
        release_promotion,
        "get_partner_url_config",
        lambda *args: {"enterprise-repack": "git@github.com:org/manifests.git"},
    )
    monkeypatch.setattr(
        release_promotion, "get_release_partner_config", lambda *args: {}
    )
    monkeypatch.setattr(release_promotion, "get_release_partners", lambda *args: [])
    monkeypatch.setattr(
        release_promotion, "taskgraph_decision", lambda *args, **kw: None
    )

    def run(params, **input):
        release_promotion.release_promotion_action(
            Parameters(strict=False, **params),
            graph_config,
            {"release_promotion_flavor": "push_firefox_enterprise", "build_number": 1}
            | input,
            COMM_DECISION_ID,
            None,
        )
        return found, read

    return run


def test_release_promotion_child_graph_revision(run_release_promotion):
    """The revision to promote on a child graph is a top-level one, whose
    push generated the child graph."""
    other = "0123456789abcdef0123456789abcdef01234567"
    found, read = run_release_promotion(COMM_PARAMS, revision=other)
    assert found == [
        f"enterprise.v2.enterprise-firefox.revision.{other}.taskgraph.comm-decision"
    ]
    assert read[0] == COMM_DECISION_ID


def test_release_promotion_child_graph_previous_action(run_release_promotion):
    """A previous graph id can be the action task the hook created, which
    redirected the action to a comm action task."""
    _, read = run_release_promotion(
        COMM_PARAMS, previous_graph_ids=[COMM_DECISION_ID, ACTION_ID]
    )
    assert ACTION_ID not in read
    assert read == [COMM_DECISION_ID, COMM_DECISION_ID, COMM_TASK_ID]


if __name__ == "__main__":
    main()
