# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.
"""
The comm decision and comm action tasks, copied from the tasks that the real
`.taskcluster.yml` renders, with the real replicate transform, up to the
definitions submitted to the queue.

See gecko_taskgraph/util/comm_decision.py. These tests compare the copies
with the tasks they copy, so that a change of `.taskcluster.yml`, of
mozilla_taskgraph's replicate transform, of `mach taskgraph` or of the cron
jobs which the copies don't follow fails here rather than in automation.
"""

import copy
import datetime
import functools
import importlib.util
import json
import os
import re
import shlex
import subprocess
from types import SimpleNamespace

import jsone
import pytest
from mozunit import main
from taskcluster import TaskclusterRestFailure
from taskgraph import create
from taskgraph.graph import Graph
from taskgraph.parameters import Parameters
from taskgraph.task import Task
from taskgraph.taskgraph import TaskGraph
from taskgraph.util.parameterization import resolve_timestamps
from taskgraph.util.yaml import load_yaml

from gecko_taskgraph import GECKO
from gecko_taskgraph import decision as decision_mod
from gecko_taskgraph.actions import registry
from gecko_taskgraph.actions import util as actions_util
from gecko_taskgraph.parameters import ChildGraph
from gecko_taskgraph.transforms import comm_decision as comm_decision_transforms
from gecko_taskgraph.util import comm_decision
from gecko_taskgraph.util import taskgraph as util_taskgraph

DECISION_ID = "DDDDDDDDDDDDDDDDDDDDDD"
COMM_DECISION_ID = "XXXXXXXXXXXXXXXXXXXXXX"
ACTION_ID = "AAAAAAAAAAAAAAAAAAAAAA"
COMM_TASK_ID = "TTTTTTTTTTTTTTTTTTTTTT"
CRON_ID = "CCCCCCCCCCCCCCCCCCCCCC"
REV = "8a7d396c7a8bfb881c82226b8fa85636611cfe84"
BASE_REV = "6c50365df54875a4f88cef4f73f37e531b8e3942"
COMM_REV = "b38b9f797b910623b3b552ef7b400382fa177c42"
OWNER = "someone@mozilla.com"
REPO = "https://github.com/mozilla/enterprise-firefox"
NOW = "2026-12-09T00:00:00.000Z"

COMM_REV_FILE_CONTENT = f"""\
base-repository: https://github.com/thunderbird/thunderbird-desktop
head-repository: https://github.com/someone/thunderbird-desktop
refs:
    enterprise-main: refs/heads/main
    enterprise-beta: refs/heads/beta
    enterprise-release: refs/heads/release
    default: refs/heads/main
base-rev: {COMM_REV}
head-rev: {COMM_REV}
"""

# The values of the comm decision task that may differ from the Gecko decision
# task's, each checked by the tests below. Everything else must be the same.
COMM_DECISION_CHANGES = (
    ("routes",),
    ("metadata", "name"),
    ("metadata", "description"),
    ("metadata", "source"),
    ("tags", "project"),
    ("extra", "treeherder"),
    ("payload", "env"),
    ("payload", "command"),
)
# The same for the comm action task and the action task the hook created.
COMM_ACTION_CHANGES = (
    ("taskGroupId",),
    ("dependencies",),
    ("routes",),
    ("metadata", "name"),
    ("metadata", "description"),
    ("metadata", "source"),
    ("extra", "treeherder"),
    ("extra", "parent"),
    ("payload", "env"),
    ("payload", "command"),
)
# The environment variables of the copied task that the comm copies change.
CHANGED_ENV = ("REPOSITORIES", "RUN_TASK_RESOURCE_USAGE_NAME")


def make_arguments(job):
    """The `mach taskgraph decision` arguments of a cron job, copied from
    build_decision.cron.decision.make_arguments in fxci-config."""
    arguments = []
    if "target-tasks-method" in job:
        arguments.append("--target-tasks-method={}".format(job["target-tasks-method"]))
    if job.get("optimize-target-tasks") is not None:
        arguments.append(
            "--optimize-target-tasks={}".format(
                str(job["optimize-target-tasks"]).lower(),
            )
        )
    if "include-push-tasks" in job:
        arguments.append("--include-push-tasks")
    if "rebuild-kinds" in job:
        for kind in job["rebuild-kinds"]:
            arguments.append(f"--rebuild-kind={kind}")
    return arguments


def enterprise_cron_jobs():
    """The decision task cron jobs of enterprise-firefox in `.cron.yml`, with a
    branch they run on."""
    jobs = []
    for job in load_yaml(GECKO, ".cron.yml")["jobs"]:
        if job["job"]["type"] != "decision-task":
            continue
        if "enterprise-firefox" not in job.get("run-on-projects", []):
            continue
        when = job.get("when", {})
        by_project = when.get("by-project", {}) if isinstance(when, dict) else {}
        by_branch = by_project.get("enterprise-firefox", {})
        branches = [
            branch
            for branch, schedule in by_branch.get("by-branch", {}).items()
            if schedule and branch != "default"
        ]
        jobs.append(
            pytest.param(
                job, branches[0] if branches else "enterprise-main", id=job["name"]
            )
        )
    return jobs


def github_push_context(project="enterprise-firefox", branch="enterprise-main"):
    return {
        "tasks_for": "github-push",
        "event": {
            "pusher": {"name": "someone", "email": OWNER},
            "repository": {
                "html_url": f"https://github.com/mozilla/{project}",
                "name": project,
            },
            "ref": f"refs/heads/{branch}",
            "before": BASE_REV,
            "after": REV,
            "head_commit": {"committer": {"email": OWNER}},
        },
        "as_slugid": lambda name: DECISION_ID,
    }


def github_pull_request_context():
    return {
        "tasks_for": "github-pull-request",
        "event": {
            "action": "synchronize",
            "pull_request": {
                "number": 42,
                "user": {"login": "someone"},
                "base": {
                    "repo": {"html_url": REPO, "name": "enterprise-firefox"},
                    "ref": "enterprise-beta",
                    "sha": BASE_REV,
                },
                "head": {
                    "repo": {
                        "html_url": "https://github.com/someone/enterprise-firefox"
                    },
                    "ref": "some-feature",
                    "sha": REV,
                },
            },
        },
        "as_slugid": lambda name: DECISION_ID,
    }


def cron_context(job, branch):
    """The context of fxci-config's build_decision.cron.decision."""
    return {
        "tasks_for": "cron",
        "push": {
            "revision": REV,
            "branch": branch,
            "pushlog_id": "0",
            "pushdate": 0,
            "owner": "cron",
        },
        "repository": {
            "url": REPO,
            "project": "enterprise-firefox",
            "level": "3",
            "type": "git",
        },
        "cron": {
            "task_id": CRON_ID,
            "job_name": job["name"],
            "job_symbol": job["job"]["treeherder-symbol"],
            "quoted_args": " ".join(shlex.quote(a) for a in make_arguments(job["job"])),
            "input": {},
        },
        "ownTaskId": DECISION_ID,
    }


SCENARIOS = {
    "push-main": github_push_context(branch="enterprise-main"),
    "push-beta": github_push_context(branch="enterprise-beta"),
    "push-release": github_push_context(branch="enterprise-release"),
    "push-try": github_push_context(project="enterprise-firefox-try", branch="main"),
    "pull-request": github_pull_request_context(),
}


def render_taskcluster_yml(context):
    """The first task of `.taskcluster.yml`, rendered as the GitHub
    integration, cron or the action hooks do."""
    taskcluster_yml = load_yaml(GECKO, ".taskcluster.yml")
    (task,) = jsone.render(taskcluster_yml, dict(context, now=NOW))["tasks"]
    return task


def as_queue_definition(task):
    """The definition of the rendered task `task` as the queue returns it."""
    definition = copy.deepcopy(task)
    definition.pop("taskId", None)
    definition["taskQueueId"] = f"{task['provisionerId']}/{task['workerType']}"
    definition["projectId"] = "none"
    return definition


def resolve(task_def):
    """`task_def` with its relative datestamps resolved as `.taskcluster.yml`
    resolves its `$fromNow`."""
    now = datetime.datetime.fromisoformat(NOW.replace("Z", "+00:00"))
    return resolve_timestamps(now, copy.deepcopy(task_def))


def without(task_def, paths):
    task_def = copy.deepcopy(task_def)
    for path in paths:
        parent = task_def
        for key in path[:-1]:
            parent = parent.get(key, {})
        parent.pop(path[-1], None)
    return task_def


@functools.cache
def mach_commands():
    """taskcluster/mach_commands.py, which builds the parsers of `mach
    taskgraph` from the commands of gecko_taskgraph.main."""
    from mach.registrar import Registrar  # noqa: PLC0415

    saved = (
        Registrar.categories.copy(),
        copy.deepcopy(Registrar.commands_by_category),
        Registrar.command_handlers.copy(),
    )
    Registrar.register_category("ci", "CI", "")
    try:
        spec = importlib.util.spec_from_file_location(
            "taskcluster_mach_commands",
            os.path.join(GECKO, "taskcluster", "mach_commands.py"),
        )
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        (
            Registrar.categories,
            Registrar.commands_by_category,
            Registrar.command_handlers,
        ) = saved
    return module


def parse_mach_taskgraph(task_def):
    """(subcommand, options) of the `mach taskgraph` command run by a decision
    or action task, with the variables of its environment expanded."""
    env = task_def["payload"]["env"]
    tokens = shlex.split(task_def["payload"]["command"][-1])
    # The arguments after the last `taskgraph`, without the line continuations
    # of `.taskcluster.yml`.
    start = len(tokens) - tokens[::-1].index("taskgraph")
    args = [
        re.sub(r"\$(\w+)", lambda m: env[m.group(1)], arg)
        for arg in tokens[start:]
        if arg.strip()
    ]
    subcommand, args = args[0], args[1:]
    if subcommand == "decision":
        parser = mach_commands().get_taskgraph_decision_parser()
    else:
        parser = mach_commands().get_taskgraph_command_parser(subcommand)
    options = vars(parser.parse_args(args))
    options.pop("func")
    return subcommand, options


def decision_parameters(options):
    """The parameters of `get_decision_parameters` that the comm decision task
    uses."""
    names = (
        "base_repository",
        "base_ref",
        "base_rev",
        "head_repository",
        "head_ref",
        "head_rev",
        "project",
        "owner",
        "level",
        "repository_type",
        "target_tasks_method",
        "tasks_for",
        "pushlog_id",
    )
    return Parameters(strict=False, **{n: options[n] for n in names if n in options})


@pytest.fixture
def comm_rev_file(monkeypatch, tmp_path):
    """Independent of the Thunderbird revision the tree pins."""
    path = tmp_path / ".comm_rev.yml"
    path.write_text(COMM_REV_FILE_CONTENT)
    monkeypatch.setattr(comm_decision, "COMM_REV_FILE", str(path))


@pytest.fixture
def queue(monkeypatch, tmp_path, comm_rev_file):
    """Task definitions of the queue, and the tasks the code under test
    submits to it, with their datestamps resolved at NOW."""
    definitions = {}
    created = {}
    monkeypatch.setattr(
        comm_decision,
        "get_task_definition",
        lambda task_id: copy.deepcopy(definitions[task_id]),
    )
    monkeypatch.setattr(
        create,
        "current_json_time",
        lambda datetime_format=False: datetime.datetime.fromisoformat(
            NOW.replace("Z", "+00:00")
        ),
    )

    def create_task(session, task_id, label, task_def):
        created[label] = (task_id, resolve(task_def))

    monkeypatch.setattr(create, "create_task", create_task)
    monkeypatch.setattr(decision_mod, "ARTIFACTS_DIR", str(tmp_path / "artifacts"))
    return SimpleNamespace(
        definitions=definitions,
        created=created,
        artifacts=tmp_path / "artifacts",
    )


def generate_comm_decision(graph_config, queue, monkeypatch, context):
    """Render the Gecko decision task of `context`, then run the comm-decision
    kind in it and submit its task.

    Returns (Gecko decision task, its parameters, submitted comm decision
    task)."""
    original = as_queue_definition(render_taskcluster_yml(context))
    queue.definitions[DECISION_ID] = original
    monkeypatch.setenv("TASK_ID", DECISION_ID)
    _, options = parse_mach_taskgraph(original)
    params = decision_parameters(options)

    config = SimpleNamespace(
        kind="comm-decision", graph_config=graph_config, params=params
    )
    (taskdesc,) = comm_decision_transforms.transforms(
        config, [{"name": "comm-decision", "description": "comm decision"}]
    )
    task = Task(
        kind="comm-decision",
        label=taskdesc["label"],
        description=taskdesc["description"],
        attributes=taskdesc["attributes"],
        task=taskdesc["task"],
        optimization=taskdesc["optimization"],
        dependencies=taskdesc["dependencies"],
    )
    # As the decision task does it, see `create_tasks` in taskgraph.create.
    graph = TaskGraph({COMM_DECISION_ID: task}, Graph({COMM_DECISION_ID}, set()))
    create.create_tasks(
        graph_config,
        graph,
        {task.label: COMM_DECISION_ID},
        params,
        DECISION_ID,
    )
    _, comm_task = queue.created[comm_decision.COMM_DECISION_LABEL]
    return resolve(original), params, comm_task


def check_comm_decision(original, params, comm_task):
    """The checks that hold for the comm decision task of any decision task."""
    # Only the expected values differ from the Gecko decision task, apart from
    # the decision task dependency of every task of the graph.
    assert comm_task["dependencies"] == [DECISION_ID]
    assert without(comm_task, COMM_DECISION_CHANGES + (("dependencies",),)) == (
        without(original, COMM_DECISION_CHANGES + (("dependencies",),))
    )
    comm_project = comm_decision.COMM_PROJECTS[params["project"]]
    assert comm_task["tags"]["project"] == comm_project

    # The environment of the Gecko decision task, and the Thunderbird checkout.
    env = comm_task["payload"]["env"]
    comm_env = comm_decision.get_comm_env(params.get("base_ref") or params["head_ref"])
    child_graph = json.loads(env[comm_decision.CHILD_GRAPH_ENV])
    assert env == {
        **original["payload"]["env"],
        **comm_env,
        comm_decision.CHILD_GRAPH_ENV: env[comm_decision.CHILD_GRAPH_ENV],
        "REPOSITORIES": json.dumps(comm_decision.REPOSITORIES),
        "RUN_TASK_RESOURCE_USAGE_NAME": comm_task["metadata"]["name"],
    }
    assert set(original["payload"]["env"]) >= set(CHANGED_ENV)
    assert comm_env["COMM_HEAD_REV"] == COMM_REV
    # A valid `child_graph` parameter.
    ChildGraph.validate(child_graph)
    assert child_graph["project"] == params["project"]

    # The `run-task` command of the Gecko decision task, which also checks out
    # Thunderbird.
    command = comm_task["payload"]["command"]
    gecko_command = original["payload"]["command"]
    separator = gecko_command.index("--")
    assert command == (
        gecko_command[:separator]
        + comm_decision.COMM_CHECKOUT_ARGS
        + gecko_command[separator:-1]
        + [command[-1]]
    )
    # Its script starts like the Gecko one.
    script, gecko_script = command[-1], gecko_command[-1]
    assert script.startswith(gecko_script[: gecko_script.index("./mach")])

    # `mach taskgraph decision` with the arguments of the Gecko decision task,
    # for the comm project and graph.
    gecko_subcommand, gecko_options = parse_mach_taskgraph(original)
    subcommand, options = parse_mach_taskgraph(comm_task)
    assert subcommand == gecko_subcommand == "decision"
    expected = dict(gecko_options, project=comm_project, root="comm/taskcluster")
    if gecko_options["allow_parameter_override"]:
        expected["try_task_config_file"] = comm_decision.COMM_TRY_TASK_CONFIG
    assert options == expected

    # The comm decision task is in the Gecko decision task's index namespaces,
    # which its scopes grant, and indexed where the comm graph's lookups find
    # it.
    gecko_namespaces = {
        route.split(".revision.")[0].split(".branch.")[0]
        for route in original["routes"]
        if route.startswith("index.")
    }
    for route in comm_task["routes"]:
        assert isinstance(route, str)
        if route.startswith("index."):
            assert route.split(".revision.")[0].split(".branch.")[0] in gecko_namespaces
    assert [r for r in comm_task["routes"] if not r.startswith("index.")] == [
        r for r in original["routes"] if not r.startswith("index.")
    ]
    # The comm graph's index namespace is next to the revision index of the
    # Gecko decision task, and the comm decision task has one index route for
    # each of the Gecko decision task's.
    (revision_route,) = [
        route
        for route in original["routes"]
        if re.match(
            rf"^index\..+\.revision\.{params['head_rev']}\.taskgraph\.decision", route
        )
    ]
    child_index = child_graph["index"]
    assert child_index == (
        revision_route[len("index.") : revision_route.index(".taskgraph.decision")]
        + ".taskgraph.comm"
    )
    expected_routes = []
    for route in original["routes"]:
        if match := re.match(r"^index\.(.+)\.revision\.[^.]+\.cron\.(.+)$", route):
            expected_routes.append(f"index.{child_index}-cron.{match.group(2)}")
        elif ".revision." in route and ".taskgraph.decision" in route:
            suffix = route.split(".taskgraph.decision")[1]
            expected_routes.append(f"index.{child_index}-decision{suffix}")
        elif route.startswith("index."):
            expected_routes.append(
                route.replace(".taskgraph.decision", ".taskgraph.comm-decision")
            )
        else:
            expected_routes.append(route)
    assert comm_task["routes"] == expected_routes
    comm_params = dict(params, project=comm_project, child_graph=child_graph)

    # Treeherder: next to the Gecko decision task.
    treeherder = comm_task["extra"]["treeherder"]
    gecko_treeherder = original["extra"]["treeherder"]
    assert treeherder["machine"] == gecko_treeherder["machine"]
    assert treeherder["collection"] == {"opt": True}
    assert treeherder.get("groupSymbol") == gecko_treeherder.get("groupSymbol")

    # Chain of trust: the source of a task with a Thunderbird checkout is in
    # the Thunderbird repository.
    assert comm_task["metadata"]["source"] == (
        f"{comm_env['COMM_HEAD_REPOSITORY']}/raw/{COMM_REV}/.taskcluster.yml"
    )
    assert comm_task["metadata"]["name"] == f"Comm {original['metadata']['name']}"

    # Taskcluster rejects artifacts that outlive their task, and tasks whose
    # deadline is after their expiration.
    for artifact in comm_task["payload"]["artifacts"].values():
        assert artifact["expires"] <= comm_task["expires"]
    assert comm_task["deadline"] < comm_task["expires"]
    return comm_params


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_comm_decision_task(monkeypatch, graph_config, queue, scenario):
    """The comm decision task of each kind of push is its Gecko decision task,
    for the comm graph."""
    original, params, comm_task = generate_comm_decision(
        graph_config, queue, monkeypatch, SCENARIOS[scenario]
    )
    comm_params = check_comm_decision(original, params, comm_task)
    assert comm_task["extra"]["treeherder"]["symbol"] == "DC"

    # The lookups of the comm graph's decision task (actions, Ship-It) and of
    # the push's tasks find it.
    found = []
    monkeypatch.setattr(
        util_taskgraph, "find_task_id", lambda index: found.append(index) or "id"
    )
    util_taskgraph.find_decision_task(comm_params, graph_config)
    assert [f"index.{index}" for index in found] == [
        route
        for route in comm_task["routes"]
        if route.endswith(".comm-decision") and ".revision." in route
    ]


@pytest.mark.parametrize("branch", ("enterprise-beta", "enterprise-release"))
def test_comm_decision_task_shipit_index(monkeypatch, graph_config, queue, branch):
    """Ship-It finds the decision task of a Thunderbird Enterprise release at
    this index of the enterprise-firefox revision (`find_decision_task_id` in
    shipit_api.admin.tasks)."""
    _, _, comm_task = generate_comm_decision(
        graph_config, queue, monkeypatch, github_push_context(branch=branch)
    )
    assert (
        f"index.enterprise.v2.enterprise-firefox.revision.{REV}.taskgraph.comm-decision"
        in comm_task["routes"]
    )


def test_comm_decision_task_routes(monkeypatch, graph_config, queue):
    _, _, comm_task = generate_comm_decision(
        graph_config, queue, monkeypatch, SCENARIOS["push-main"]
    )
    assert comm_task["routes"] == [
        "checks",
        f"tc-treeherder.v2.enterprise-main.{REV}",
        "index.enterprise.v2.enterprise-firefox.branch.enterprise-main.latest.taskgraph.comm-decision",
        f"index.enterprise.v2.enterprise-firefox.revision.{REV}.taskgraph.comm-decision",
    ]


def test_comm_decision_task_pull_request(monkeypatch, graph_config, queue):
    """A pull request builds against the Thunderbird ref of its base branch."""
    _, params, comm_task = generate_comm_decision(
        graph_config, queue, monkeypatch, SCENARIOS["pull-request"]
    )
    assert params["level"] == "1"
    assert comm_task["payload"]["env"]["COMM_HEAD_REF"] == "refs/heads/beta"
    assert comm_task["routes"] == [
        "checks",
        f"tc-treeherder.v2.enterprise-firefox-pr.{REV}",
        f"index.enterprise.v2.enterprise-firefox-pr.revision.{REV}.taskgraph.comm-decision",
    ]


@pytest.mark.parametrize("job,branch", enterprise_cron_jobs())
def test_comm_decision_task_cron(monkeypatch, graph_config, queue, job, branch):
    """The Enterprise cron jobs that generate the comm graph pass their options
    on to it, and the others don't generate it."""
    context = cron_context(job, branch)
    params = decision_parameters(
        parse_mach_taskgraph(render_taskcluster_yml(context))[1]
    )
    method = job["job"]["target-tasks-method"]
    config = SimpleNamespace(params=params)
    scheduled = list(
        comm_decision_transforms.filter_projects(config, [{"name": "comm-decision"}])
    )
    assert bool(scheduled) == (method in comm_decision.COMM_CRON_TARGET_TASKS_METHODS)
    if not scheduled:
        return

    original, params, comm_task = generate_comm_decision(
        graph_config, queue, monkeypatch, context
    )
    comm_params = check_comm_decision(original, params, comm_task)
    _, options = parse_mach_taskgraph(comm_task)
    assert options["target_tasks_method"] == method
    assert options["tasks_for"] == "cron"

    # Actions find the tasks of the comm cron graph in this namespace, with
    # one task per cron decision task.
    assert (
        f"index.{comm_decision.child_graph_index(comm_params, 'cron')}.{DECISION_ID}"
        in comm_task["routes"]
    )
    assert comm_task["extra"]["treeherder"]["symbol"] == (
        f"{job['job']['treeherder-symbol']}-comm"
    )


def test_comm_cron_target_tasks_methods():
    """Each Gecko target tasks method that generates the comm graph is the
    method of an Enterprise cron job, and a registered target tasks method."""
    from taskgraph.target_tasks import get_method  # noqa: PLC0415

    import gecko_taskgraph.target_tasks  # noqa: F401, PLC0415

    methods = {
        job.values[0]["job"]["target-tasks-method"] for job in enterprise_cron_jobs()
    }
    assert comm_decision.COMM_CRON_TARGET_TASKS_METHODS <= methods
    for method in comm_decision.COMM_CRON_TARGET_TASKS_METHODS:
        assert get_method(method)


def test_cron_decision_options():
    """The comm decision task passes on every option a cron job can set, which
    are options of `mach taskgraph decision`."""
    job = {
        "target-tasks-method": "nightly_enterprise",
        "optimize-target-tasks": False,
        "include-push-tasks": True,
        "rebuild-kinds": ["build", "test"],
    }
    arguments = make_arguments(job)
    command = "./mach taskgraph decision --pushlog-id='0' " + " ".join(
        shlex.quote(a) for a in arguments
    )
    assert comm_decision.get_cron_decision_options(command) == arguments

    parser = mach_commands().get_taskgraph_decision_parser()
    known = {option for action in parser._actions for option in action.option_strings}
    assert set(comm_decision.CRON_DECISION_OPTIONS) <= known


def test_comm_decision_kind_outside_decision_task(monkeypatch, graph_config):
    """Outside of a decision task, the kind only provides the label, for `mach
    try` and `mach taskgraph`."""
    monkeypatch.delenv("TASK_ID", raising=False)
    params = Parameters(
        strict=False,
        project="enterprise-firefox",
        tasks_for="github-push",
        level="1",
        target_tasks_method="default",
    )
    config = SimpleNamespace(
        kind="comm-decision", graph_config=graph_config, params=params
    )
    (taskdesc,) = comm_decision_transforms.transforms(
        config,
        [{"name": "comm-decision", "description": "d", "attributes": {"a": 1}}],
    )
    assert taskdesc["label"] == comm_decision.COMM_DECISION_LABEL
    assert taskdesc["attributes"] == {"a": 1}
    assert taskdesc["task"]["extra"]["treeherder"]["symbol"] == "DC"


@pytest.mark.parametrize(
    "project,tasks_for",
    (
        ("enterprise-firefox", "action"),
        ("mozilla-central", "github-push"),
        ("try", "github-push"),
    ),
)
def test_comm_decision_kind_skipped(project, tasks_for):
    config = SimpleNamespace(
        params={
            "project": project,
            "tasks_for": tasks_for,
            "target_tasks_method": "default",
        }
    )
    assert not list(
        comm_decision_transforms.filter_projects(config, [{"name": "comm-decision"}])
    )


def test_comm_decision_task_unexpected_command(monkeypatch, graph_config, queue):
    """A decision task command that isn't `run-task <options> -- bash -cx
    <script>` fails loudly, rather than generating a broken copy."""
    original = as_queue_definition(render_taskcluster_yml(SCENARIOS["push-main"]))
    original["payload"]["command"] = original["payload"]["command"][-1]
    queue.definitions[DECISION_ID] = original
    monkeypatch.setenv("TASK_ID", DECISION_ID)
    _, options = parse_mach_taskgraph(render_taskcluster_yml(SCENARIOS["push-main"]))
    with pytest.raises(Exception, match="run-task <options> -- bash -cx"):
        comm_decision.make_comm_decision_task(
            graph_config, decision_parameters(options)
        )


def test_comm_decision_task_without_revision_index(monkeypatch, graph_config, queue):
    """The comm graph's index comes from the revision index of the decision
    task."""
    original = as_queue_definition(render_taskcluster_yml(SCENARIOS["push-main"]))
    original["routes"] = [r for r in original["routes"] if ".revision." not in r]
    queue.definitions[DECISION_ID] = original
    monkeypatch.setenv("TASK_ID", DECISION_ID)
    _, options = parse_mach_taskgraph(original)
    with pytest.raises(Exception, match="don't index it by revision"):
        comm_decision.make_comm_decision_task(
            graph_config, decision_parameters(options)
        )


def test_comm_checkout_args_not_repeated(monkeypatch, graph_config, queue):
    """Copying a task that already checks out Thunderbird doesn't add the
    checkout again."""
    original = as_queue_definition(render_taskcluster_yml(SCENARIOS["push-main"]))
    command = original["payload"]["command"]
    separator = command.index("--")
    command[separator:separator] = comm_decision.COMM_CHECKOUT_ARGS
    queue.definitions[DECISION_ID] = original
    monkeypatch.setenv("TASK_ID", DECISION_ID)
    _, options = parse_mach_taskgraph(original)
    taskdesc = comm_decision.make_comm_decision_task(
        graph_config, decision_parameters(options)
    )
    assert taskdesc["task"]["payload"]["command"][:-1] == command[:-1]


@pytest.mark.skipif(
    not os.path.exists(os.path.join(GECKO, "comm", "taskcluster", "config.yml")),
    reason="needs a Thunderbird checkout",
)
def test_comm_script_trust_domain(monkeypatch, graph_config, queue, tmp_path):
    """The script of the comm decision task runs the comm graph in the
    Enterprise trust domain and scope prefix."""
    _, _, comm_task = generate_comm_decision(
        graph_config, queue, monkeypatch, SCENARIOS["push-main"]
    )
    config_dir = tmp_path / "comm" / "taskcluster"
    config_dir.mkdir(parents=True)
    with open(os.path.join(GECKO, "comm", "taskcluster", "config.yml")) as fh:
        (config_dir / "config.yml").write_text(fh.read())
    # The `sed` commands of the script.
    seds = [
        part.strip()
        for part in comm_task["payload"]["command"][-1].split(" && ")
        if part.startswith("sed ")
    ]
    assert len(seds) == 2
    for sed in seds:
        subprocess.run(sed, shell=True, check=True, cwd=tmp_path)
    config = load_yaml(str(config_dir), "config.yml")
    trust_domain = graph_config["trust-domain"]
    assert config["trust-domain"] == trust_domain
    assert config["scriptworker"]["scope-prefix"] == f"project:{trust_domain}:releng"


COMM_PARAMS_BASE = {
    "comm_base_repository": "https://github.com/thunderbird/thunderbird-desktop",
    "comm_base_ref": "refs/heads/main",
    "comm_base_rev": COMM_REV,
    "comm_head_repository": "https://github.com/someone/thunderbird-desktop",
    "comm_head_ref": "refs/heads/main",
    "comm_head_rev": COMM_REV,
}


TARGET_TAGS = {"kind": "build", "label": "build-linux64/opt", "retrigger": "true"}


def trigger_action(graph_config, actions_json, name, task_group_id, task_id, input):
    """The action task that the hook of the action `name` of `actions_json`
    creates, see ciadmin.generate.in_tree_actions in fxci-config."""
    # The first action with this name whose context matches the tags of the
    # targeted task, as the Taskcluster UI and Treeherder pick it.
    action = next(
        a
        for a in actions_json["actions"]
        if a["name"] == name
        and (
            # A task action, or a task group action.
            any(
                all(TARGET_TAGS.get(k) == v for k, v in context.items())
                for context in a["context"]
            )
            if task_id
            else not a["context"]
        )
    )
    assert action["kind"] == "hook"
    payload = jsone.render(
        action["hookPayload"],
        {"input": input, "taskId": task_id, "taskGroupId": task_group_id},
    )
    action_perm = re.match(r"^in-tree-action-\d-(.+)/", action["hookId"]).group(1)
    template = {
        "$let": {
            "tasks_for": "action",
            "action": {
                "name": "${payload.decision.action.name}",
                "title": "${payload.decision.action.title}",
                "description": "${payload.decision.action.description}",
                "taskGroupId": "${payload.decision.action.taskGroupId}",
                "symbol": "${payload.decision.action.symbol}",
                "cb_name": "${payload.decision.action.cb_name}",
                "repo_scope": "assume:repo:${payload.decision.repository.url[8:]}:action:"
                + action_perm,
                "action_perm": action_perm,
            },
            "push": {"$eval": "payload.decision.push"},
            "repository": {"$eval": "payload.decision.repository"},
            "input": {"$eval": "payload.user.input"},
            "parameters": {"$eval": "payload.decision['parameters']"},
            "taskId": {"$eval": "payload.user.taskId"},
            "taskGroupId": {"$eval": "payload.user.taskGroupId"},
            "ownTaskId": {"$eval": "taskId"},
        },
        "in": load_yaml(GECKO, ".taskcluster.yml")["tasks"][0],
    }
    # The hooks service renders it with the taskId of the task it creates, and
    # the clientId that triggered the hook.
    rendered = jsone.render(
        template,
        {
            "payload": payload,
            "taskId": ACTION_ID,
            "clientId": "mozilla-auth0/someone",
            "now": NOW,
        },
    )
    return action, as_queue_definition(rendered)


@pytest.fixture
def action_graphs(monkeypatch, graph_config, queue):
    """The parameters and actions.json of the Gecko and comm graphs of the
    push `scenario`."""
    return lambda scenario="push-main": make_action_graphs(
        monkeypatch, graph_config, queue, scenario
    )


def make_action_graphs(monkeypatch, graph_config, queue, scenario):
    original, params, comm_task = generate_comm_decision(
        graph_config, queue, monkeypatch, SCENARIOS[scenario]
    )
    _, comm_options = parse_mach_taskgraph(comm_task)
    child_graph = json.loads(comm_task["payload"]["env"][comm_decision.CHILD_GRAPH_ENV])
    gecko_params = dict(params, base_ref="", pushlog_id="0")
    comm_params = dict(
        decision_parameters(comm_options),
        base_ref="",
        pushlog_id="0",
        child_graph=child_graph,
        **COMM_PARAMS_BASE,
    )
    comm_config = copy.deepcopy(graph_config)
    comm_config._config["project-repo-param-prefix"] = "comm_"
    gecko_actions = registry.render_actions_json(
        Parameters(strict=False, **gecko_params), graph_config, DECISION_ID
    )
    comm_actions = registry.render_actions_json(
        Parameters(strict=False, **comm_params), comm_config, COMM_DECISION_ID
    )
    monkeypatch.setattr(
        actions_util,
        "get_parameters",
        lambda task_id: {DECISION_ID: gecko_params, COMM_DECISION_ID: comm_params}[
            task_id
        ],
    )
    queue.definitions[COMM_TASK_ID] = {
        "taskGroupId": COMM_DECISION_ID,
        "tags": TARGET_TAGS,
    }
    return SimpleNamespace(
        decision=original,
        gecko_params=gecko_params,
        comm_params=comm_params,
        gecko_actions=gecko_actions,
        comm_actions=comm_actions,
    )


@pytest.mark.parametrize("source", ("taskcluster-ui", "treeherder"))
@pytest.mark.parametrize("name", ("retrigger", "cancel"))
def test_comm_action_task(
    monkeypatch, graph_config, queue, action_graphs, source, name
):
    """An action on a task of the comm graph, triggered from the comm decision
    task (Taskcluster UI) or the Gecko one (Treeherder), runs from a comm copy
    of the action task the hook created."""
    action_graphs = action_graphs()
    if source == "taskcluster-ui":
        actions_json, task_group_id = action_graphs.comm_actions, COMM_DECISION_ID
    else:
        actions_json, task_group_id = action_graphs.gecko_actions, DECISION_ID
    action, action_task = trigger_action(
        graph_config, actions_json, name, task_group_id, COMM_TASK_ID, {}
    )
    # Both graphs use the hook of the Gecko repository.
    gecko_action = next(
        a for a in action_graphs.gecko_actions["actions"] if a["name"] == name
    )
    assert action["hookId"] == gecko_action["hookId"]
    queue.definitions[ACTION_ID] = action_task
    monkeypatch.setenv("TASK_ID", ACTION_ID)

    # What `mach taskgraph action-callback` does, from the action task's
    # environment.
    env = action_task["payload"]["env"]
    _, options = parse_mach_taskgraph(action_task)
    task_group_id = env["ACTION_TASK_GROUP_ID"]
    assert comm_decision.redirect_action_to_child_graph(
        options["root"],
        task_group_id,
        json.loads(env["ACTION_TASK_ID"]),
        actions_util.get_parameters(task_group_id),
    )

    comm_task_id, comm_task = queue.created[comm_decision.COMM_ACTION_LABEL]
    action_task = resolve(action_task)
    # Only the expected values differ from the action task.
    assert without(comm_task, COMM_ACTION_CHANGES) == without(
        action_task, COMM_ACTION_CHANGES
    )
    assert comm_task["taskGroupId"] == COMM_DECISION_ID
    assert comm_task["extra"]["parent"] == ACTION_ID
    assert comm_task["payload"]["env"]["ACTION_CALLBACK"] == name
    assert set(comm_task["dependencies"]) == {ACTION_ID, COMM_DECISION_ID}

    comm_env = comm_decision.get_comm_env_from_parameters(action_graphs.comm_params)
    assert comm_task["payload"]["env"] == {
        **action_task["payload"]["env"],
        **comm_env,
        "ACTION_TASK_GROUP_ID": COMM_DECISION_ID,
        "REPOSITORIES": json.dumps(comm_decision.REPOSITORIES),
        "RUN_TASK_RESOURCE_USAGE_NAME": comm_task["metadata"]["name"],
    }
    assert comm_task["metadata"]["source"] == (
        f"{comm_env['COMM_HEAD_REPOSITORY']}/raw/{COMM_REV}/.taskcluster.yml"
    )

    command, gecko_command = (
        comm_task["payload"]["command"],
        action_task["payload"]["command"],
    )
    separator = gecko_command.index("--")
    assert command[:-1] == (
        gecko_command[:separator]
        + comm_decision.COMM_CHECKOUT_ARGS
        + gecko_command[separator:-1]
    )
    subcommand, comm_options = parse_mach_taskgraph(comm_task)
    assert subcommand == "action-callback"
    assert comm_options == dict(options, root="comm/taskcluster")

    # The comm graph's actions find the tasks this action creates.
    actions_index = comm_decision.child_graph_index(
        action_graphs.comm_params, "actions"
    )
    assert comm_task["routes"] == [
        r for r in action_task["routes"] if not r.startswith("index.")
    ] + [f"index.{actions_index}.{comm_task_id}"]
    assert comm_task["extra"]["treeherder"] == dict(
        action_task["extra"]["treeherder"],
        symbol=f"{action_task['extra']['treeherder']['symbol']}-comm",
    )

    # Release promotion finds the comm action task from the action task.
    with open(queue.artifacts / "label-to-taskid.json") as fh:
        label_to_taskid = json.load(fh)
    monkeypatch.setattr(
        comm_decision,
        "get_artifact",
        lambda task_id, name: {ACTION_ID: label_to_taskid}[task_id],
    )
    assert comm_decision.get_child_action_task_id(ACTION_ID) == comm_task_id


def test_gecko_action_task_not_redirected(
    monkeypatch, graph_config, queue, action_graphs
):
    """An action on a task of the Gecko graph runs from the action task."""
    action_graphs = action_graphs()
    queue.definitions[COMM_TASK_ID] = {"taskGroupId": DECISION_ID, "tags": TARGET_TAGS}
    _, action_task = trigger_action(
        graph_config,
        action_graphs.gecko_actions,
        "retrigger",
        DECISION_ID,
        COMM_TASK_ID,
        {},
    )
    queue.definitions[ACTION_ID] = action_task
    monkeypatch.setenv("TASK_ID", ACTION_ID)
    assert not comm_decision.redirect_action_to_child_graph(
        "taskcluster", DECISION_ID, COMM_TASK_ID, action_graphs.gecko_params
    )
    assert comm_decision.COMM_ACTION_LABEL not in queue.created


@pytest.mark.parametrize("branch", ("enterprise-beta", "enterprise-release"))
def test_comm_release_promotion_action_task(
    monkeypatch, graph_config, queue, action_graphs, branch
):
    """Ship-It triggers the release promotion of the comm graph from the comm
    decision task's actions.json: the hook of the Gecko repository creates an
    action task with the release promotion scopes, which runs the action from
    a comm copy."""
    action_graphs = action_graphs(f"push-{branch.removeprefix('enterprise-')}")
    name = "enterprise-release-promotion"
    input = {"release_promotion_flavor": "promote_thunderbird_ent", "build_number": 1}
    action, action_task = trigger_action(
        graph_config, action_graphs.comm_actions, name, COMM_DECISION_ID, None, input
    )
    gecko_action = next(
        a for a in action_graphs.gecko_actions["actions"] if a["name"] == name
    )
    assert action["hookId"] == gecko_action["hookId"]
    assert action_task["scopes"] == [
        "assume:repo:github.com/mozilla/enterprise-firefox:action:release-promotion"
    ]
    queue.definitions[ACTION_ID] = action_task
    monkeypatch.setenv("TASK_ID", ACTION_ID)

    env = action_task["payload"]["env"]
    assert env["ACTION_TASK_GROUP_ID"] == COMM_DECISION_ID
    assert env["GECKO_HEAD_REF"] == f"refs/heads/{branch}"
    assert comm_decision.redirect_action_to_child_graph(
        "taskcluster",
        COMM_DECISION_ID,
        json.loads(env["ACTION_TASK_ID"]),
        actions_util.get_parameters(COMM_DECISION_ID),
    )
    _, comm_task = queue.created[comm_decision.COMM_ACTION_LABEL]
    assert comm_task["scopes"] == action_task["scopes"]
    comm_env = comm_task["payload"]["env"]
    assert json.loads(comm_env["ACTION_INPUT"]) == input
    assert comm_env["ACTION_CALLBACK"] == name
    assert comm_env["ACTION_TASK_GROUP_ID"] == COMM_DECISION_ID
    assert comm_env["GECKO_HEAD_REF"] == f"refs/heads/{branch}"


OTHER_REV = "0f3f0d0ed3e0d7e57e1d2f4c7c5b0c9e0a3a0b7c"
OTHER_DECISION_ID = "OOOOOOOOOOOOOOOOOOOOOO"
OTHER_COMM_DECISION_ID = "YYYYYYYYYYYYYYYYYYYYYY"


def index_decision_tasks(monkeypatch, action_graphs, comm_decisions):
    """Index the Gecko decision task of the push at its own routes, and the
    one of the push of OTHER_REV at the same routes for that revision.

    `comm_decisions` maps each Gecko decision task to the comm decision task
    it created, as in its `label-to-taskid.json`.
    """
    indexes = {}
    for route in action_graphs.decision["routes"]:
        if route.startswith("index."):
            indexes[route[len("index.") :]] = DECISION_ID
            indexes[route[len("index.") :].replace(REV, OTHER_REV)] = OTHER_DECISION_ID

    def find_task_id(index_path):
        if index_path not in indexes:
            raise TaskclusterRestFailure("not found", None, status_code=404)
        return indexes[index_path]

    monkeypatch.setattr(util_taskgraph, "find_task_id", find_task_id)
    monkeypatch.setattr(
        comm_decision,
        "get_artifact",
        lambda task_id, name: {
            "public/label-to-taskid.json": {
                "decision-label": task_id,
                **(
                    {comm_decision.COMM_DECISION_LABEL: comm_decisions[task_id]}
                    if task_id in comm_decisions
                    else {}
                ),
            }
        }[name],
    )


def run_action_callback(action_task):
    """What `mach taskgraph action-callback` does before running the callback,
    from the action task's environment."""
    env = action_task["payload"]["env"]
    _, options = parse_mach_taskgraph(action_task)
    task_group_id = env["ACTION_TASK_GROUP_ID"]
    return comm_decision.redirect_action_to_child_graph(
        options["root"],
        task_group_id,
        json.loads(env["ACTION_TASK_ID"]),
        actions_util.get_parameters(task_group_id),
        json.loads(env["ACTION_INPUT"]),
        env["ACTION_CALLBACK"],
    )


def test_release_promotion_flavors(graph_config, action_graphs):
    """The Gecko graph's `enterprise-release-promotion` offers the Firefox
    and Thunderbird Enterprise flavors, the comm graph's only its own."""
    action_graphs = action_graphs("push-beta")

    def flavors(actions_json):
        (action,) = [
            a
            for a in actions_json["actions"]
            if a["name"] == comm_decision.ENTERPRISE_RELEASE_PROMOTION
        ]
        return set(action["schema"]["properties"]["release_promotion_flavor"]["enum"])

    gecko_flavors = flavors(action_graphs.gecko_actions)
    assert set(comm_decision.COMM_RELEASE_PROMOTION_FLAVORS) <= gecko_flavors
    assert "promote_firefox_ent" in gecko_flavors
    # The test's comm graph config is a copy of Gecko's.
    assert not set(comm_decision.COMM_RELEASE_PROMOTION_FLAVORS) & flavors(
        action_graphs.comm_actions
    )


@pytest.mark.skipif(
    not os.path.exists(os.path.join(GECKO, "comm", "taskcluster", "config.yml")),
    reason="needs a Thunderbird checkout",
)
def test_comm_release_promotion_flavors_match_comm_config():
    """The Thunderbird Enterprise flavors that the Gecko graph offers are the
    ones of the comm graph."""
    config = load_yaml(os.path.join(GECKO, "comm", "taskcluster"), "config.yml")
    flavors = config["release-promotion"]["flavors"]
    assert set(comm_decision.COMM_RELEASE_PROMOTION_FLAVORS) == {
        flavor
        for flavor, flavor_config in flavors.items()
        if flavor_config["product"] == "thunderbird-enterprise"
    }


@pytest.mark.parametrize("flavor", comm_decision.COMM_RELEASE_PROMOTION_FLAVORS)
@pytest.mark.parametrize("branch", ("enterprise-beta", "enterprise-release"))
def test_comm_release_promotion_from_treeherder(
    monkeypatch, graph_config, queue, action_graphs, branch, flavor
):
    """Treeherder's "Custom Push Action" triggers the release promotion of a
    Thunderbird flavor from the Gecko decision task's actions.json: it runs
    from a comm copy of the action task, on the comm graph of the push, as
    when Ship-It triggers it from the comm decision task's actions.json."""
    action_graphs = action_graphs(f"push-{branch.removeprefix('enterprise-')}")
    index_decision_tasks(monkeypatch, action_graphs, {DECISION_ID: COMM_DECISION_ID})
    name = comm_decision.ENTERPRISE_RELEASE_PROMOTION
    input = {"release_promotion_flavor": flavor, "build_number": 1}
    action, action_task = trigger_action(
        graph_config, action_graphs.gecko_actions, name, DECISION_ID, None, input
    )
    # The same hook and scopes as from Ship-It.
    shipit_action, shipit_action_task = trigger_action(
        graph_config, action_graphs.comm_actions, name, COMM_DECISION_ID, None, input
    )
    assert action["hookId"] == shipit_action["hookId"]
    assert action_task["scopes"] == shipit_action_task["scopes"]
    queue.definitions[ACTION_ID] = action_task
    monkeypatch.setenv("TASK_ID", ACTION_ID)

    assert action_task["payload"]["env"]["ACTION_TASK_GROUP_ID"] == DECISION_ID
    assert run_action_callback(action_task)

    comm_task_id, comm_task = queue.created[comm_decision.COMM_ACTION_LABEL]
    action_task = resolve(action_task)
    assert without(comm_task, COMM_ACTION_CHANGES) == without(
        action_task, COMM_ACTION_CHANGES
    )
    assert comm_task["taskGroupId"] == COMM_DECISION_ID
    assert comm_task["extra"]["parent"] == ACTION_ID
    assert set(comm_task["dependencies"]) == {ACTION_ID, COMM_DECISION_ID}
    assert comm_task["scopes"] == action_task["scopes"]
    comm_env = comm_task["payload"]["env"]
    assert comm_env == {
        **action_task["payload"]["env"],
        **comm_decision.get_comm_env_from_parameters(action_graphs.comm_params),
        "ACTION_TASK_GROUP_ID": COMM_DECISION_ID,
        "REPOSITORIES": json.dumps(comm_decision.REPOSITORIES),
        "RUN_TASK_RESOURCE_USAGE_NAME": comm_task["metadata"]["name"],
    }
    assert json.loads(comm_env["ACTION_INPUT"]) == input
    assert comm_env["ACTION_CALLBACK"] == name
    assert comm_env["GECKO_HEAD_REF"] == f"refs/heads/{branch}"
    subcommand, comm_options = parse_mach_taskgraph(comm_task)
    assert subcommand == "action-callback"
    assert comm_options["root"] == "comm/taskcluster"
    actions_index = comm_decision.child_graph_index(
        action_graphs.comm_params, "actions"
    )
    assert f"index.{actions_index}.{comm_task_id}" in comm_task["routes"]


def test_comm_release_promotion_from_treeherder_revision(
    monkeypatch, graph_config, queue, action_graphs
):
    """With a `revision` input, the release promotion of a Thunderbird flavor
    runs on the comm graph of the Gecko push of that revision."""
    action_graphs = action_graphs("push-beta")
    other_comm_params = dict(
        action_graphs.comm_params,
        head_rev=OTHER_REV,
        child_graph=comm_decision.child_graph_at_revision(
            action_graphs.comm_params["child_graph"], OTHER_REV
        ),
    )
    monkeypatch.setattr(
        actions_util,
        "get_parameters",
        lambda task_id: {
            DECISION_ID: action_graphs.gecko_params,
            COMM_DECISION_ID: action_graphs.comm_params,
            OTHER_COMM_DECISION_ID: other_comm_params,
        }[task_id],
    )
    index_decision_tasks(
        monkeypatch,
        action_graphs,
        {DECISION_ID: COMM_DECISION_ID, OTHER_DECISION_ID: OTHER_COMM_DECISION_ID},
    )
    input = {
        "release_promotion_flavor": "promote_thunderbird_ent",
        "build_number": 1,
        "revision": OTHER_REV,
    }
    _, action_task = trigger_action(
        graph_config,
        action_graphs.gecko_actions,
        comm_decision.ENTERPRISE_RELEASE_PROMOTION,
        DECISION_ID,
        None,
        input,
    )
    queue.definitions[ACTION_ID] = action_task
    monkeypatch.setenv("TASK_ID", ACTION_ID)
    assert run_action_callback(action_task)

    _, comm_task = queue.created[comm_decision.COMM_ACTION_LABEL]
    assert comm_task["taskGroupId"] == OTHER_COMM_DECISION_ID
    assert set(comm_task["dependencies"]) == {ACTION_ID, OTHER_COMM_DECISION_ID}
    assert comm_task["payload"]["env"]["ACTION_TASK_GROUP_ID"] == (
        OTHER_COMM_DECISION_ID
    )
    other_index = comm_decision.child_graph_index(other_comm_params, "actions")
    assert any(r.startswith(f"index.{other_index}.") for r in comm_task["routes"])


def test_firefox_release_promotion_from_treeherder_not_redirected(
    monkeypatch, graph_config, queue, action_graphs
):
    """The release promotion of a Firefox flavor runs from the action task."""
    action_graphs = action_graphs("push-beta")
    index_decision_tasks(monkeypatch, action_graphs, {DECISION_ID: COMM_DECISION_ID})
    _, action_task = trigger_action(
        graph_config,
        action_graphs.gecko_actions,
        comm_decision.ENTERPRISE_RELEASE_PROMOTION,
        DECISION_ID,
        None,
        {"release_promotion_flavor": "promote_firefox_ent", "build_number": 1},
    )
    queue.definitions[ACTION_ID] = action_task
    monkeypatch.setenv("TASK_ID", ACTION_ID)
    assert not run_action_callback(action_task)
    assert comm_decision.COMM_ACTION_LABEL not in queue.created


def test_comm_release_promotion_without_comm_graph(
    monkeypatch, graph_config, queue, action_graphs
):
    """The release promotion of a Thunderbird flavor fails when the push has
    no comm graph, rather than running on the Gecko graph."""
    action_graphs = action_graphs("push-beta")
    index_decision_tasks(monkeypatch, action_graphs, {})
    _, action_task = trigger_action(
        graph_config,
        action_graphs.gecko_actions,
        comm_decision.ENTERPRISE_RELEASE_PROMOTION,
        DECISION_ID,
        None,
        {"release_promotion_flavor": "ship_thunderbird_ent", "build_number": 1},
    )
    queue.definitions[ACTION_ID] = action_task
    monkeypatch.setenv("TASK_ID", ACTION_ID)
    with pytest.raises(Exception, match="didn't create the comm-decision task"):
        run_action_callback(action_task)
    assert comm_decision.COMM_ACTION_LABEL not in queue.created


@pytest.mark.parametrize(
    "callback,input",
    (
        # Another action with the same input.
        ("release-promotion", {"release_promotion_flavor": "promote_thunderbird_ent"}),
        ("retrigger-multiple", {"release_promotion_flavor": "promote_thunderbird_ent"}),
        (comm_decision.ENTERPRISE_RELEASE_PROMOTION, None),
        (comm_decision.ENTERPRISE_RELEASE_PROMOTION, {}),
    ),
)
def test_comm_release_promotion_target_other_actions(graph_config, callback, input):
    """Only the Enterprise release promotion of a Thunderbird flavor targets
    the comm graph, without looking anything up."""
    assert (
        comm_decision.get_comm_release_promotion_target(
            graph_config, {"project": "enterprise-firefox"}, input, callback
        )
        is None
    )


if __name__ == "__main__":
    main()
