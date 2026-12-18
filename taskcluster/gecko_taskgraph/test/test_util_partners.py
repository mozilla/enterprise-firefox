# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

import unittest
from copy import deepcopy

import pytest
from mozunit import main
from taskgraph.task import Task

from gecko_taskgraph.test.conftest import FakeTransformConfig
from gecko_taskgraph.transforms import job as job_transforms  # noqa: F401
from gecko_taskgraph.util.attributes import (
    lacks_release_promotion_support,
    repacks_on_release_promotion,
)
from gecko_taskgraph.util.partners import (
    check_if_partners_enabled,
    fix_partner_config,
    get_partner_config_entries,
    get_partner_treeherder,
    get_partners_to_be_published,
    get_repack_configs,
    parse_config,
    parse_registry_reference,
)

PLATFORM_MAPPING = {
    "linux-x86_64": "linux64-enterprise-shippable",
    "mac": "macosx64-enterprise-shippable",
    "win64": "win64-enterprise-shippable",
    "win64-aarch64": "win64-aarch64-enterprise-shippable",
}


class TestParseRegistryReference(unittest.TestCase):
    def test_bare_reference(self):
        self.assertEqual(
            parse_registry_reference("registry.example.com/mozilla/firefox"),
            "https://registry.example.com/mozilla/firefox",
        )

    def test_bare_reference_with_port(self):
        self.assertEqual(
            parse_registry_reference("registry.example.com:5000/mozilla/firefox"),
            "https://registry.example.com:5000/mozilla/firefox",
        )

    def test_https_url(self):
        self.assertEqual(
            parse_registry_reference("https://registry.example.com/mozilla/firefox"),
            "https://registry.example.com/mozilla/firefox",
        )

    def test_rejects_other_schemes(self):
        for value in ("http://registry.example.com/mozilla", "ftp://example.com/x"):
            with self.assertRaises(RuntimeError):
                parse_registry_reference(value)


class TestParseConfig(unittest.TestCase):
    def test_registry_reference(self):
        config = parse_config(
            'locales="en-US fr"\n'
            "linux-i686=false\n"
            "linux-x86_64=true\n"
            "mac=true\n"
            "win32=false\n"
            "win64=true\n"
            "win64-aarch64=true\n"
            'registry_reference="registry.example.com/mozilla/firefox"\n',
            PLATFORM_MAPPING,
        )
        self.assertEqual(
            config,
            {
                "locales": ["en-US", "fr"],
                "platforms": [
                    "linux64-enterprise-shippable",
                    "macosx64-enterprise-shippable",
                    "win64-enterprise-shippable",
                    "win64-aarch64-enterprise-shippable",
                ],
                "registry_reference": "https://registry.example.com/mozilla/firefox",
            },
        )

    def test_without_registry_reference(self):
        config = parse_config('locales="en-US"\nwin64=true\n', PLATFORM_MAPPING)
        self.assertNotIn("registry_reference", config)


class TestEnterpriseRepackGating(unittest.TestCase):
    """Which products build their enterprise repacks, and when.

    Firefox Enterprise waits for a release promotion. Thunderbird Enterprise
    cannot, so it repacks on every push. Every other graph builds none: it has
    no partner config, so the repack tasks would be indistinguishable.
    """

    def params(self, product, enabled=False):
        return {
            "release_product": product,
            "release_enable_enterprise_repack": enabled,
            "release_enable_partner_repack": False,
            "release_enable_partner_attribution": False,
            "release_enable_emefree": False,
        }

    def enabled_kinds(self, params):
        config = type("Config", (), {"kind": "enterprise-repack", "params": params})
        return list(check_if_partners_enabled(config, [{"task": 1}]))

    def test_firefox_enterprise_repacks_on_release_promotion(self):
        self.assertTrue(repacks_on_release_promotion(self.params("firefox-enterprise")))
        self.assertFalse(
            lacks_release_promotion_support(self.params("firefox-enterprise"))
        )

    def test_thunderbird_enterprise_lacks_release_promotion_support(self):
        self.assertTrue(
            lacks_release_promotion_support(self.params("thunderbird-enterprise"))
        )
        self.assertFalse(
            repacks_on_release_promotion(self.params("thunderbird-enterprise"))
        )

    def test_firefox_enterprise_needs_the_flag(self):
        self.assertEqual(self.enabled_kinds(self.params("firefox-enterprise")), [])
        self.assertEqual(
            len(self.enabled_kinds(self.params("firefox-enterprise", enabled=True))), 1
        )

    def test_thunderbird_enterprise_ignores_the_flag(self):
        self.assertEqual(
            len(self.enabled_kinds(self.params("thunderbird-enterprise"))), 1
        )

    def test_a_graph_with_no_release_product_builds_no_repack(self):
        """`mach perfdocs` and friends generate the full task set with the
        default parameters, where `release_product` is unset. Letting the
        repack kinds through there builds them with an empty partner config,
        so they carry no repack config and collide on their labels."""
        for product in (None, "firefox", "thunderbird"):
            self.assertFalse(
                lacks_release_promotion_support(self.params(product)), product
            )
            self.assertEqual(self.enabled_kinds(self.params(product)), [], product)


@pytest.fixture
def partner_config():
    return {
        "release-partner-repack": {
            "acme": {
                "one": {
                    "locales": ["en-US"],
                    "platforms": ["linux64-shippable"],
                    "publish_to_releases": True,
                }
            },
            "other": {
                "two": {
                    "locales": ["en-US"],
                    "platforms": ["win32-shippable"],
                    "publish_to_releases": True,
                    "build_number": 4,
                }
            },
        },
        "release-partner-attribution": {
            "defaults": {},
            "configs": [
                {
                    "campaign": "acme",
                    "content": "attribution",
                    "locales": ["en-US"],
                    "platforms": ["win32-shippable"],
                    "publish_to_releases": True,
                    "build_number": 7,
                }
            ],
        },
    }


def test_parse_partner_config():
    config = parse_config(
        'locales="en-US de"\n'
        "win32=true \n"
        "mac=false\t\n"
        "upload_to_candidates= true \n"
        'publish_to_releases="false" \t\n'
        "repack_stub_installer=false\n"
    )
    assert config == {
        "locales": ["en-US", "de"],
        "platforms": ["win32-shippable"],
        "upload_to_candidates": True,
        "publish_to_releases": False,
        "repack_stub_installer": False,
    }


@pytest.mark.parametrize(
    "flag", ["upload_to_candidates", "publish_to_releases", "repack_stub_installer"]
)
@pytest.mark.parametrize(
    "value,expected",
    [
        (True, True),
        (False, False),
        ("true", True),
        ("false", False),
        ("True", True),
        ("False", False),
    ],
)
def test_resolved_partner_flags(partner_config, flag, value, expected):
    kind = "release-partner-repack"
    entry = partner_config[kind]["acme"]["one"]
    entry[flag] = value
    resolved = fix_partner_config(partner_config)[kind]["acme"]["one"]
    assert resolved[flag] is expected
    assert entry[flag] == value


@pytest.mark.parametrize(
    "flag,value",
    [
        ("upload_to_candidates", None),
        ("upload_to_candidates", 0),
        ("publish_to_releases", 1),
        ("publish_to_releases", "ture"),
        ("repack_stub_installer", "yes"),
        ("repack_stub_installer", ""),
    ],
)
def test_invalid_partner_flag(partner_config, flag, value):
    partner_config["release-partner-repack"]["acme"]["one"][flag] = value
    with pytest.raises(ValueError, match=f"Invalid value for {flag}: {value!r}"):
        fix_partner_config(partner_config)


@pytest.mark.parametrize("flag", ["publish_to_releases", "win32"])
def test_invalid_repack_config_flag(mocker, flag):
    repo = {"owner": "partners", "repo": "acme", "revision": "main"}
    config = {"name": "repack.cfg", "object": {"text": f"{flag}=ture"}}
    subpartner = {"name": "one", "object": {"entries": [config]}}
    mocker.patch(
        "gecko_taskgraph.util.partners.query_api",
        return_value={"data": {"repository": {"object": {"entries": [subpartner]}}}},
    )
    with pytest.raises(ValueError) as exc:
        get_repack_configs(repo, "token")
    assert "partners/acme/desktop/one/repack.cfg" in str(exc.value)
    assert f"Invalid value for {flag}: 'ture'" in str(exc.value)


def test_partner_config_build_numbers(partner_config):
    original = deepcopy(partner_config)
    normalized = fix_partner_config(partner_config)
    assert {
        f"{partner}/{subpartner}": entry["build_number"]
        for _, partner, subpartner, entry in get_partner_config_entries(normalized)
    } == {"acme/one": 1, "other/two": 4, "acme/attribution": 7}
    assert partner_config == original


@pytest.mark.parametrize("number", [0, -1, True, 1.5, "2"])
def test_invalid_partner_build_number(partner_config, number):
    partner_config["release-partner-repack"]["acme"]["one"]["build_number"] = number
    with pytest.raises(ValueError, match="Invalid partner build number for acme/one"):
        fix_partner_config(partner_config)


def test_attribution_uploads_use_each_partner_build_number():
    from gecko_taskgraph.transforms.partner_attribution_beetmover import (
        generate_upstream_artifacts,
    )

    artifacts = [
        ("path-one", "acme", "one", "win32", "en-US"),
        ("path-two", "other", "two", "mac", "ja-JP-mac"),
    ]
    result = generate_upstream_artifacts(
        "release-partner-attribution",
        artifacts,
        "partner-repacks/{partner}/{subpartner}/v{partner_build_number}/{platform}/{locale}",
        {("acme", "one"): 3, ("other", "two"): 8},
    )
    assert [item["locale"] for item in result] == [
        "partner-repacks/acme/one/v3/win32/en-US",
        "partner-repacks/other/two/v8/mac/ja-JP-mac",
    ]


@pytest.mark.parametrize(
    "product,release_partners,repack_build,attribution_build",
    [
        ("firefox", [], 1, 1),
        ("firefox", ["acme"], 4, 7),
        ("devedition", [], 1, 1),
    ],
)
def test_push_payload_uses_resolved_partner_config(
    partner_config,
    mocker,
    product,
    release_partners,
    repack_build,
    attribution_build,
):
    from gecko_taskgraph.transforms import task

    mocker.patch.object(
        task, "get_release_config", return_value={"version": "160.0", "build_number": 2}
    )
    repacks = partner_config["release-partner-repack"]
    repacks["acme"]["one"].update(build_number=repack_build, publish_to_releases="true")
    repacks["acme"]["unpublished"] = {"locales": ["en-US"]}
    repacks["acme"]["candidates"] = {
        "locales": ["en-US"],
        "publish_to_releases": "false",
    }
    repacks["other"]["two"]["build_number"] = 1
    partner_config["release-partner-attribution"]["configs"][0]["build_number"] = (
        attribution_build
    )
    partner_config["release-eme-free-repack"] = {"acme": repacks["acme"]}
    resolved_config = fix_partner_config(partner_config)
    original = deepcopy(resolved_config)
    config = FakeTransformConfig(
        params={
            "release_partners": release_partners,
            "release_partner_config": resolved_config,
        }
    )
    result = {}
    task.build_beetmover_push_to_release_payload(
        config, {"worker": {"product": product}}, result
    )
    expected_payload = {"product": product, "version": "160.0", "build_number": 2}
    if product == "firefox":
        published_repacks = {
            "acme": {
                "one": {"build_number": repack_build, "publish_to_releases": True}
            },
        }
        if not release_partners:
            published_repacks["other"] = {
                "two": {"build_number": 1, "publish_to_releases": True}
            }
        expected_payload["partner_config"] = {
            "release-partner-repack": published_repacks,
            "release-partner-attribution": {
                "configs": [
                    {
                        "campaign": "acme",
                        "content": "attribution",
                        "build_number": attribution_build,
                        "publish_to_releases": True,
                    }
                ]
            },
        }
    assert result["payload"] == expected_payload
    assert resolved_config == original


def test_bouncer_skips_unpublished_partners(partner_config):
    repacks = partner_config["release-partner-repack"]
    repacks["acme"]["one"]["publish_to_releases"] = "false"
    repacks["other"]["two"]["publish_to_releases"] = "true"
    attribution = partner_config["release-partner-attribution"]["configs"][0]
    attribution["publish_to_releases"] = False
    config = FakeTransformConfig(
        params={"release_partner_config": partner_config, "release_partners": []}
    )
    assert get_partners_to_be_published(config) == [
        ("other", "two", ["win32-shippable"])
    ]


def test_repack_upload_uses_subpartner_build_number(partner_config, mocker):
    from gecko_taskgraph.transforms import beetmover_repackage_partner as beetmover

    mocker.patch.object(beetmover, "craft_release_properties", return_value={})
    config = FakeTransformConfig(
        kind="release-partner-repack-beetmover",
        params={
            "release_partner_config": fix_partner_config(partner_config),
            "release_partners": [],
            "build_number": 2,
            "version": "160.0",
        },
    )
    task = {
        "attributes": {
            "build_platform": "linux64-shippable",
            "artifact_prefix": "releng/partner",
        },
        "extra": {"repack_id": "other/two/en-US"},
        "dependencies": {"build": "build", "repackage-signing": "signing"},
        "partner-path": "partner-repacks/{partner}/{subpartner}/v{partner_build_number}/{platform}/{locale}",
    }
    result = list(beetmover.make_task_worker(config, [task]))[0]
    assert {item["locale"] for item in result["worker"]["upstream-artifacts"]} == {
        "partner-repacks/other/two/v4/linux-x86_64/en-US"
    }


@pytest.fixture
def dep_job():
    return Task(
        kind="release-partner-repack",
        label="release-partner-repack-win32-shippable",
        attributes={"build_platform": "win32-shippable"},
        task={
            "extra": {
                "treeherder-platform": "win32/opt",
                "treeherder": {
                    "tier": 1,
                    "machine": {"platform": "win32"},
                    "collection": {"opt": True},
                },
            }
        },
    )


def test_partner_symbols_distinguish_long_repack_ids(dep_job):
    partners = {
        partner: {
            "long-subpartner-name": {
                "platforms": ["win32-shippable"],
                "locales": ["en-US"],
            }
        }
        for partner in ["second-long-partner-name", "first-long-partner-name"]
    }
    config = FakeTransformConfig(
        kind="release-partner-repack-repackage-signing",
        params={
            "release_partners": None,
            "release_partner_config": {"release-partner-repack": partners},
        },
    )
    symbols = []
    for partner in sorted(partners):
        job = {"extra": {"repack_id": f"{partner}/long-subpartner-name/en-US"}}
        treeherder = get_partner_treeherder(config, job, dep_job, "rs")
        assert treeherder["platform"] == "win32/opt"
        assert treeherder["tier"] == 1
        symbols.append(treeherder["symbol"])
    assert symbols == ["rs(P-1-en-US)", "rs(P-2-en-US)"]


@pytest.mark.parametrize(
    "kind,extra,dep_extra,stage,expected",
    [
        (
            "release-partner-repack-mac-signing",
            {"repack_suffix": "2"},
            {},
            "s",
            "Rel(P-s-2)",
        ),
        (
            "release-partner-repack-mac-notarization",
            {},
            {"repack_suffix": "2"},
            "n",
            "Rel(P-n-2)",
        ),
        (
            "release-eme-free-repack-mac-signing",
            {"repack_suffix": "2"},
            {},
            "s",
            "Rel(EME-s-2)",
        ),
        (
            "release-eme-free-repack-beetmover-checksums",
            {},
            {"repack_id": "mozilla-EME-free/mozilla-EME-free/ja-JP-mac"},
            "cs",
            "Rel(EME-cs-ja-JP-mac)",
        ),
    ],
)
def test_partner_chunk_and_emefree_symbols(
    dep_job, kind, extra, dep_extra, stage, expected
):
    config = FakeTransformConfig(kind=kind)
    dep_job.task["extra"].update(dep_extra)
    assert (
        get_partner_treeherder(config, {"extra": extra}, dep_job, "Rel", stage)[
            "symbol"
        ]
        == expected
    )


if __name__ == "__main__":
    main()
