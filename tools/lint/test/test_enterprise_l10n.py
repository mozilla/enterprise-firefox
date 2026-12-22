import subprocess

import mozunit
import pytest

LINTER = "enterprise-l10n"

FTL = "toolkit/locales/en-US/toolkit/test.ftl"
OTHER_FTL = "toolkit/locales/en-US/toolkit/other.ftl"
PROPERTIES = "dom/locales/en-US/chrome/test.properties"

BASE_FTL = """\
first = First
# A comment
second = Second
    .label = Label
"""


class Repo:
    def __init__(self, path):
        self.path = path
        path.mkdir()
        self.git("init", "-q")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.com")
        self.git("config", "core.autocrlf", "false")
        self.git("config", "commit.gpgsign", "false")

    def git(self, *args):
        return subprocess.run(
            ["git", *args], cwd=self.path, capture_output=True, check=True, text=True
        ).stdout.strip()

    def write(self, name, contents):
        path = self.path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(contents.encode())

    def commit(self, name, contents):
        self.write(name, contents)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "commit")
        return self.git("rev-parse", "HEAD")

    def mark_pushed(self):
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.delenv("GECKO_BASE_REV", raising=False)
    repo = Repo(tmp_path / "repo")
    repo.commit(FTL, BASE_FTL)
    repo.mark_pushed()
    return repo


@pytest.fixture
def root(repo):
    return str(repo.path)


def flagged(results):
    return [(r.lineno, r.message.split("'")[1]) for r in results]


@pytest.mark.parametrize(
    "contents,expected",
    [
        pytest.param(BASE_FTL + "third = Third\n", [(5, "third")], id="added"),
        pytest.param(
            BASE_FTL.replace("= First", "= Edited"), [(1, "first")], id="edited"
        ),
        pytest.param(
            BASE_FTL.replace("= Label", "= Edited"),
            [(3, "second")],
            id="attribute edited",
        ),
        pytest.param(
            BASE_FTL.replace("first =", "renamed ="), [(1, "renamed")], id="renamed"
        ),
        pytest.param(BASE_FTL.replace("first = First\n", ""), [], id="deleted"),
        pytest.param(BASE_FTL.replace("A comment", "Edited"), [], id="comment edited"),
        pytest.param(
            BASE_FTL.replace("first = First\n", "") + "first = First\n",
            [],
            id="moved",
        ),
    ],
)
def test_committed(lint, repo, root, contents, expected):
    repo.commit(FTL, contents)
    results = lint([root])
    assert flagged(results) == expected
    assert all(r.level == "error" for r in results)


def test_properties(lint, repo, root):
    repo.commit(PROPERTIES, "# A comment\nkey=Value\n")
    assert flagged(lint([root])) == [(2, "key")]


def test_moved_to_another_file(lint, repo, root):
    repo.write(FTL, BASE_FTL.replace("first = First\n", ""))
    repo.commit(OTHER_FTL, "first = First\n")
    results = lint([root])
    assert flagged(results) == [(1, "first")]
    assert results[0].relpath == OTHER_FTL


def test_no_change(lint, root):
    assert lint([root]) == []


def test_uncommitted(lint, repo, root):
    repo.write(FTL, BASE_FTL + "third = Third\n")
    repo.write(PROPERTIES, "key=Value\n")
    assert flagged(lint([root])) == [(1, "key"), (5, "third")]


def test_several_commits(lint, repo, root):
    repo.commit(FTL, BASE_FTL + "third = Third\nreverted = Reverted\n")
    repo.commit(FTL, BASE_FTL + "third = Third\n")
    repo.commit("unrelated.txt", "unrelated")
    assert flagged(lint([root])) == [(5, "third")]


def test_only_requested_paths(lint, repo, root):
    repo.write(FTL, BASE_FTL + "third = Third\n")
    repo.write(PROPERTIES, "key=Value\n")
    assert flagged(lint([str(repo.path / FTL)])) == [(5, "third")]


def test_pushed_commits_need_base_rev(lint, repo, root, monkeypatch):
    base = repo.git("rev-parse", "HEAD")
    repo.commit(FTL, BASE_FTL + "third = Third\n")
    repo.mark_pushed()
    assert lint([root]) == []

    monkeypatch.setenv("GECKO_BASE_REV", base)
    assert flagged(lint([root])) == [(5, "third")]


def test_shallow_checkout(lint, repo, tmp_path, monkeypatch):
    """CI only fetches the base and head revisions, without the history between."""
    base = repo.git("rev-parse", "HEAD")
    repo.commit("unrelated.txt", "unrelated")
    head = repo.commit(FTL, BASE_FTL + "third = Third\n")
    repo.git("config", "uploadpack.allowAnySHA1InWant", "true")

    checkout = Repo(tmp_path / "checkout")
    for rev in (base, head):
        checkout.git("fetch", "-q", "--depth=1", repo.path.as_uri(), rev)
    checkout.git("checkout", "-q", head)
    assert checkout.git("rev-parse", "--is-shallow-repository") == "true"

    monkeypatch.setenv("GECKO_BASE_REV", base)
    monkeypatch.setattr("mozlint.result.ResultSummary.root", str(checkout.path))
    results = lint([str(checkout.path)], root=str(checkout.path))
    assert flagged(results) == [(5, "third")]


def test_missing_base_rev(lint, root, monkeypatch, caplog):
    monkeypatch.setenv("GECKO_BASE_REV", "f" * 40)
    assert lint([root]) == 1
    assert "git failed" in caplog.text


if __name__ == "__main__":
    mozunit.main()
