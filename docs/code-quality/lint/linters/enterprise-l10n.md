# Enterprise L10n

This linter only exists in the Firefox Enterprise repository. It reports `en-US`
strings that a change adds or edits. Strings have to land in `mozilla-central`
first, so that they get translated, and then reach Enterprise through the daily
merge or a cherry-pick.

Deleting a string or only editing its comment is fine.

## Run Locally

This linter can be run using mach:

```{eval-rst}
.. parsed-literal::

    $ mach lint --outgoing --linter enterprise-l10n
```

Alternatively, omit `--linter enterprise-l10n` to run all the linters that apply
to your changes.

Unlike most linters, it looks at your changes rather than at whole files: commits
that aren't on any remote yet, and uncommitted changes. It goes quiet once a branch
is pushed, and linting a file you didn't change reports nothing.

## When It Fails

Land the string in `mozilla-central`, then wait for the daily merge or cherry-pick
the commit.

The linter doesn't know what already landed upstream, so it also reports strings
that did. In that case the failure can be ignored, both on the pull request and on
the push that lands it.

## In CI

The job shows up as `l10n(enterprise)` and compares against the revision that the
pull request or push started from. It doesn't run on daily merges and channel
promotions, which bring in upstream's strings. These are recognized by changes to
`browser/locales/l10n-changesets.json` or `config/milestone.txt`.

## Sources

- [Configuration (YAML)](https://searchfox.org/enterprise-main/source/tools/lint/enterprise-l10n.yml)
- [Source](https://searchfox.org/enterprise-main/source/tools/lint/enterprise-l10n/__init__.py)
