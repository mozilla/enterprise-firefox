# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

import unittest

import pytest
from mozunit import main
from taskgraph.task import Task

from gecko_taskgraph.test.conftest import FakeTransformConfig
from gecko_taskgraph.util.attributes import (
    lacks_release_promotion_support,
    repacks_on_release_promotion,
)
from gecko_taskgraph.util.partners import (
    check_if_partners_enabled,
    get_partner_treeherder,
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
