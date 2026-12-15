# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.
"""
Transform the repackage task into an actual task description.
"""

import copy
from typing import Optional, Union

from mozilla_taskgraph.util.attributes import copy_attributes_from_dependent_job
from taskgraph.transforms.base import TransformSequence
from taskgraph.util.copy import deepcopy
from taskgraph.util.dependencies import get_primary_dependency
from taskgraph.util.schema import Schema, optionally_keyed_by, resolve_keyed_by
from taskgraph.util.taskcluster import get_artifact_prefix

from gecko_taskgraph.transforms.job import JobDescriptionSchema
from gecko_taskgraph.util.platforms import architecture, archive_format
from gecko_taskgraph.util.workertypes import worker_type_implementation


class MozharnessSchema(Schema, forbid_unknown_fields=False, kw_only=True):
    # Config files passed to the mozharness script
    config: optionally_keyed_by("build-platform", list[str], use_msgspec=True)  # type: ignore  # noqa: F821
    # Additional paths to look for mozharness configs in. These should be
    # relative to the base of the source checkout
    config_paths: Optional[list[str]] = None
    # if true, perform a checkout of a comm-central based branch inside the
    # gecko checkout
    comm_checkout: Optional[bool] = None
    run_as_root: Optional[bool] = None
    use_caches: Optional[Union[bool, list[str]]] = None
    sparse_profile: Optional[str] = None


class MsiSchema(Schema, kw_only=True):
    display_name: Optional[  # type: ignore
        optionally_keyed_by(
            "shipping-product",
            "release-type",
            str,
            use_msgspec=True,
        )
    ] = None


class MsixSchema(Schema, kw_only=True):
    channel: Optional[  # type: ignore
        optionally_keyed_by(
            "package-format",
            "level",
            "build-platform",
            "release-type",
            "shipping-product",
            str,
            use_msgspec=True,
        )
    ] = None
    identity_name: Optional[  # type: ignore
        optionally_keyed_by(
            "package-format",
            "level",
            "build-platform",
            "release-type",
            "shipping-product",
            str,
            use_msgspec=True,
        )
    ] = None
    publisher: Optional[  # type: ignore
        optionally_keyed_by(
            "package-format",
            "level",
            "build-platform",
            "release-type",
            "shipping-product",
            str,
            use_msgspec=True,
        )
    ] = None
    publisher_display_name: Optional[  # type: ignore
        optionally_keyed_by(
            "package-format",
            "level",
            "build-platform",
            "release-type",
            "shipping-product",
            str,
            use_msgspec=True,
        )
    ] = None
    vendor: Optional[str] = None


class FlatpakSchema(Schema, kw_only=True):
    name: optionally_keyed_by(  # type: ignore  # noqa: F821
        "level",
        "build-platform",
        "release-type",
        "shipping-product",
        str,
        use_msgspec=True,
    )
    branch: optionally_keyed_by(  # type: ignore  # noqa: F821
        "level",
        "build-platform",
        "release-type",
        "shipping-product",
        str,
        use_msgspec=True,
    )


class PackagingDescriptionSchema(Schema, kw_only=True):
    # unique label to describe this repackaging task
    label: Optional[str] = None
    worker_type: Optional[str] = None
    worker: Optional[object] = None
    attributes: JobDescriptionSchema.__annotations__["attributes"] = None
    dependencies: JobDescriptionSchema.__annotations__["dependencies"] = None
    # treeherder is allowed here to override any defaults we use for repackaging.  See
    # taskcluster/gecko_taskgraph/transforms/task.py for the schema details, and the
    # below transforms for defaults of various values.
    treeherder: JobDescriptionSchema.__annotations__["treeherder"] = None
    # If a l10n task, the corresponding locale
    locale: Optional[str] = None
    # Routes specific to this task, if defined
    routes: Optional[list[str]] = None
    # passed through directly to the job description
    extra: JobDescriptionSchema.__annotations__["extra"] = None
    # passed through to job description
    fetches: JobDescriptionSchema.__annotations__["fetches"] = None
    run_on_projects: JobDescriptionSchema.__annotations__["run_on_projects"] = None
    run_on_repo_type: JobDescriptionSchema.__annotations__["run_on_repo_type"] = None
    # Shipping product and phase
    shipping_product: JobDescriptionSchema.__annotations__["shipping_product"] = None
    shipping_phase: JobDescriptionSchema.__annotations__["shipping_phase"] = None
    package_formats: optionally_keyed_by(  # type: ignore  # noqa: F821
        "build-platform",
        "release-type",
        "build-type",
        list[str],
        use_msgspec=True,
    )
    msi: Optional[MsiSchema] = None
    msix: Optional[MsixSchema] = None
    flatpak: Optional[FlatpakSchema] = None
    # All l10n jobs use mozharness
    mozharness: MozharnessSchema  # noqa: F821
    task_from: JobDescriptionSchema.__annotations__["task_from"] = None


# The configuration passed to the mozharness repackage script. This defines the
# arguments passed to `mach repackage`
# - `args` is interpolated by mozharness (`{package-name}`, `{installer-tag}`,
#   `{stub-installer-tag}`, `{sfx-stub}`, `{wsx-stub}`, `{fetch-dir}`), with values
#    from mozharness.
# - `inputs` are passed as long-options, with the filename prefixed by
#   `MOZ_FETCH_DIR`. The filename is interpolated by taskgraph
#   (`{archive_format}`).
# - `output` is passed to `--output`, with the filename prefixed by the output
#   directory.
PACKAGE_FORMATS = {
    "mar": {
        "args": [
            "mar",
            "--arch",
            "{architecture}",
            "--mar-channel-id",
            "{mar-channel-id}",
        ],
        "inputs": {
            "input": "target{archive_format}",
            "mar": "mar-tools/mar",
        },
        "output": "target.complete.mar",
    },
    "msi": {
        "args": [
            "msi",
            "--wsx",
            "{wsx-stub}",
            "--version",
            "{version_display}",
            "--locale",
            "{_locale}",
            "--arch",
            "{architecture}",
            "--candle",
            "{fetch-dir}/candle.exe",
            "--light",
            "{fetch-dir}/light.exe",
        ],
        "inputs": {
            "setupexe": "target.installer.exe",
        },
        "output": "target.installer.msi",
    },
    "msix": {
        "args": [
            "msix",
            "--channel",
            "{msix-channel}",
            "--publisher",
            "{msix-publisher}",
            "--publisher-display-name",
            "{msix-publisher-display-name}",
            "--identity-name",
            "{msix-identity-name}",
            "--vendor",
            "{msix-vendor}",
            "--arch",
            "{architecture}",
            # For langpacks.  Ignored if directory does not exist.
            "--distribution-dir",
            "{fetch-dir}/distribution",
            "--verbose",
            "--makeappx",
            "{fetch-dir}/msix-packaging/makemsix",
        ],
        "inputs": {
            "input": "target{archive_format}",
        },
        "output": "target.installer.msix",
    },
    "msix-store": {
        "args": [
            "msix",
            "--channel",
            "{msix-channel}",
            "--publisher",
            "{msix-publisher}",
            "--publisher-display-name",
            "{msix-publisher-display-name}",
            "--identity-name",
            "{msix-identity-name}",
            "--vendor",
            "{msix-vendor}",
            "--arch",
            "{architecture}",
            # For langpacks.  Ignored if directory does not exist.
            "--distribution-dir",
            "{fetch-dir}/distribution",
            "--verbose",
            "--makeappx",
            "{fetch-dir}/msix-packaging/makemsix",
        ],
        "inputs": {
            "input": "target{archive_format}",
        },
        "output": "target.store.msix",
    },
    "dmg": {
        "args": [
            "dmg",
            "--compression",
            "lzma",
        ],
        "inputs": {
            "input": "target{archive_format}",
        },
        "output": "target.dmg",
    },
    "dmg-attrib": {
        "args": [
            "dmg",
            "--compression",
            "lzma",
            "--attribution_sentinel",
            "__MOZCUSTOM__",
        ],
        "inputs": {
            "input": "target{archive_format}",
        },
        "output": "target.dmg",
    },
    "pkg": {
        "args": ["pkg"],
        "inputs": {
            "input": "target{archive_format}",
        },
        "output": "target.pkg",
    },
    "installer": {
        "args": [
            "installer",
            "--package-name",
            "{package-name}",
            "--tag",
            "{installer-tag}",
            "--sfx-stub",
            "{sfx-stub}",
        ],
        "inputs": {
            "package": "target{archive_format}",
            "setupexe": "setup.exe",
        },
        "output": "target.installer.exe",
    },
    "installer-stub": {
        "args": [
            "installer",
            "--tag",
            "{stub-installer-tag}",
            "--sfx-stub",
            "{sfx-stub}",
        ],
        "inputs": {
            "setupexe": "setup-stub.exe",
        },
        "output": "target.stub-installer.exe",
    },
    "deb": {
        "args": [
            "deb",
            "--arch",
            "{architecture}",
            "--templates",
            "{deb-templates}",
            "--version",
            "{version_display}",
            "--build-number",
            "{build_number}",
            "--product",
            "{shipping_product}",
            "--release-type",
            "{release_type}",
        ],
        "inputs": {
            "input": "target{archive_format}",
        },
        "output": "target.deb",
    },
    "deb-l10n": {
        "args": [
            "deb-l10n",
            "--version",
            "{version_display}",
            "--build-number",
            "{build_number}",
            "--templates",
            "{deb-l10n-templates}",
            "--product",
            "{shipping_product}",
            "--extensions-dir",
            "{extensions-dir}",
        ],
        "inputs": {
            "input-xpi-file": "target.langpack.xpi",
            "input-tar-file": "target{archive_format}",
        },
        "output": "target.langpack.deb",
    },
    "rpm": {
        "args": [
            "rpm",
            "--arch",
            "{architecture}",
            "--templates",
            "{rpm-templates}",
            "--version",
            "{version_display}",
            "--build-number",
            "{build_number}",
            "--product",
            "{shipping_product}",
            "--release-type",
            "{release_type}",
            "--input-xpi-dir",
            "{fetch-dir}/extensions",
        ],
        "inputs": {
            "input": "target{archive_format}",
        },
        "output": "target.rpm",
    },
    "flatpak": {
        "args": [
            "flatpak",
            "--name",
            "{flatpak-name}",
            "--arch",
            "{architecture}",
            "--version",
            "{version_display}",
            "--product",
            "{package-name}",
            "--release-type",
            "{release_type}",
            "--flatpak-branch",
            "{flatpak-branch}",
            "--template-dir",
            "{flatpak-templates}",
            "--langpack-pattern",
            "{fetch-dir}/extensions/*/target.langpack.xpi",
        ],
        "inputs": {
            "input": "target{archive_format}",
        },
        "output": "target.flatpak.tar.xz",
    },
}

# Langpacks are platform independent, so the multi-locale MSIX takes all of
# them from a single build platform. Which one depends on the product: each
# ships its own locale set, signed by its own `l10n-signing` tasks, so reading
# them off another product's platform would bundle the wrong locales.
#
# A product missing from the map takes no langpack from here. That is how
# Thunderbird works: it does not sign them, so
# `comm_taskgraph.transforms.repackage_msix` adds them from `shippable-l10n`.
MSIX_LANGPACK_PLATFORMS = {
    "firefox": "linux64-shippable",
    # devedition has `l10n-signing` tasks of its own, but has always taken the
    # Firefox langpacks here. Left alone deliberately.
    "devedition": "linux64-shippable",
    "firefox-enterprise": "linux64-enterprise-shippable",
}

MOZHARNESS_EXPANSIONS = [
    "package-name",
    "installer-tag",
    "fetch-dir",
    "stub-installer-tag",
    "deb-templates",
    "rpm-templates",
    "deb-l10n-templates",
    "sfx-stub",
    "wsx-stub",
    "flatpak-templates",
    "extensions-dir",
]

transforms = TransformSequence()


@transforms.add
def remove_name(config, jobs):
    for job in jobs:
        if "name" in job:
            del job["name"]
        yield job


transforms.add_validate(PackagingDescriptionSchema)


@transforms.add
def copy_in_useful_magic(config, jobs):
    """Copy attributes from upstream task to be used for keyed configuration."""
    for job in jobs:
        dep = get_primary_dependency(config, job)
        assert dep

        job["build-platform"] = dep.attributes.get("build_platform")
        job["shipping-product"] = dep.attributes.get("shipping_product")
        job["build-type"] = dep.attributes.get("build_type")
        yield job


@transforms.add
def handle_keyed_by(config, jobs):
    """Resolve fields that can be keyed by platform, etc, but not `msix.*` fields
    that can be keyed by `package-format`.  Such fields are handled specially below.
    """
    fields = [
        "mozharness.config",
        "msi.display-name",
        "msix.identity-name",
        "package-formats",
        "worker.max-run-time",
        "flatpak.name",
        "flatpak.branch",
        "treeherder",
    ]
    for job in jobs:
        job = deepcopy(job)  # don't overwrite dict values here
        for field in fields:
            resolve_keyed_by(
                item=job,
                field=field,
                item_name="?",
                **{
                    "release-type": config.params["release_type"],
                    "level": config.params["level"],
                    "shipping-product": job.get("shipping-product"),
                },
            )
        yield job


@transforms.add
def make_repackage_description(config, jobs):
    for job in jobs:
        dep_job = get_primary_dependency(config, job)
        assert dep_job

        label = job.get("label", dep_job.label.replace("signing-", "repackage-"))
        job["label"] = label

        yield job


@transforms.add
def make_job_description(config, jobs):  # noqa: PLR0912, PLR0915
    for job in jobs:
        dep_job = get_primary_dependency(config, job)
        assert dep_job

        dependencies = {dep_job.kind: dep_job.label}

        attributes = copy_attributes_from_dependent_job(dep_job)
        attributes["repackage_type"] = "repackage"

        locale = attributes.get("locale", job.get("locale"))
        if locale:
            attributes["locale"] = locale

        description = (
            "Repackaging for locale '{locale}' for build '"
            "{build_platform}/{build_type}'".format(
                locale=attributes.get("locale", "en-US"),
                build_platform=attributes.get("build_platform"),
                build_type=attributes.get("build_type"),
            )
        )

        treeherder = job.get("treeherder", {})
        treeherder.setdefault("symbol", "Rpk")
        if "enterprise" in attributes.get("build_platform", ""):
            if "enterprise-repack" in dep_job.kind:
                job["label"] = job["label"].replace(
                    "repackage", "repackage-enterprise-repack"
                )

            variant = (
                (
                    config.kind.replace("repackage-", "").replace(
                        attributes.get("build_platform", ""), ""
                    )
                )
                if config.kind != "repackage"
                else ""
            )

            family = "Rpk"

            repack_config = dep_job.task.get("extra", {}).get("repack_config")
            if repack_config:
                family = "Rpk-Ent"
                variant = f"{repack_config}"

            if locale:
                variant = f"{variant}-{locale}"

            # Follow central behavior and have rs() on Windows
            if "repackage-signing-win" in dep_job.label:
                family = "rs"

            symbol = f"{family}({variant})"

            # The generic (non repack) macOS repackage shows as plain Rpk, like
            # central does. BMS-Ent/BMN-Ent are kept for the signing and
            # notarization of the repacks' .pkg.
            if (
                "repackage-mac" in job["label"]
                and "build-mac" in dep_job.label
                and not repack_config
            ):
                symbol = family

            if "build-signing-win" in dep_job.label:
                symbol = "Bs"

            # We want Rpk Rpk-deb Rpk-deb-REPACK_ID on Linux
            if "linux" in job["label"]:
                if variant:
                    symbol = f"{family}-{variant}"
                else:
                    symbol = family

            treeherder["symbol"] = symbol

        dep_th_platform = dep_job.task.get("extra", {}).get("treeherder-platform")
        # TODO: Hack because we loose the platform that was from enterprise-repack
        if not dep_th_platform and "enterprise-repack-repackage" in dep_job.kind:
            build_platform = attributes.get("build_platform")
            if "linux64" in build_platform and "aarch64" in build_platform:
                dep_th_platform = "linux64-aarch64-enterprise/opt"
            elif "linux64" in build_platform:
                dep_th_platform = "linux64-enterprise/opt"
            elif "macosx64" in build_platform:
                dep_th_platform = "osx-cross-enterprise/opt"
            elif "win64" in build_platform:
                if "aarch64" in build_platform:
                    dep_th_platform = "windows2012-aarch64-enterprise/opt"
                else:
                    dep_th_platform = "windows2012-64-enterprise/opt"
            else:
                raise ValueError(f"Unsupported {build_platform}")

        treeherder.setdefault("platform", dep_th_platform)
        treeherder.setdefault("tier", 1)
        treeherder.setdefault("kind", "build")

        # Search dependencies before adding langpack dependencies
        signing_task = None
        repackage_signing_task = None
        for dependency in dependencies.keys():
            if "repackage-signing" in dependency:
                repackage_signing_task = dependency
            elif "enterprise-repack-repackage" in dependency:
                repackage_signing_task = dependency
            elif "signing" in dependency or "notarization" in dependency:
                signing_task = dependency
            elif "shippable-l10n" in dependency:
                # Thunderbird does not sign langpacks, so we find them in the langpack build task
                signing_task = dependency
            elif "enterprise-repack" in dependency:
                signing_task = dependency

        if config.kind == "repackage-msi":
            if "enterprise-repack" in dep_job.label:
                repack_config = dep_job.task.get("extra", {}).get("repack_config")
                treeherder["symbol"] = f"MSI-Ent({repack_config})"
            else:
                treeherder["symbol"] = "MSI({})".format(locale or "N")

            if display_name := job.get("msi", {}).get("display-name"):
                attributes["msi_display_name"] = display_name

        elif config.kind == "repackage-msix":
            assert not locale

            if identity_name := job.get("msix", {}).get("identity-name"):
                attributes["msix_identity_name"] = identity_name

            if "enterprise-repack" in dep_job.label:
                # Like DEB, filled in once the repack configs are known.
                treeherder["symbol"] = "MSIX-Ent({repack_config})"
            else:
                # Like "MSIXs(Bs)".
                msix_symbol = (
                    dep_job.task
                    .get("extra", {})
                    .get("treeherder", {})
                    .get("symbol", "B")
                )
                treeherder["symbol"] = f"MSIX({msix_symbol})"

        elif config.kind == "repackage-shippable-l10n-msix":
            assert not locale

            if attributes.get("l10n_chunk") or attributes.get("chunk_locales"):
                # We don't want to produce MSIXes for single-locale repack builds.
                continue

            description = (
                "Repackaging with multiple locales for build '"
                "{build_platform}/{build_type}'".format(
                    build_platform=attributes.get("build_platform"),
                    build_type=attributes.get("build_type"),
                )
            )

            # Like "MSIXs(Bs-multi)".
            treeherder["symbol"] = "MSIX({}-multi)".format(
                dep_job.task.get("extra", {}).get("treeherder", {}).get("symbol", "B")
            )

            fetches = job.setdefault("fetches", {})

            langpack_platform = MSIX_LANGPACK_PLATFORMS.get(job["shipping-product"])

            # The keys are unique, like `l10n-signing-linux64-shippable-1/opt`, so we
            # can't ask for the tasks directly, we must filter for them.
            for t in config.kind_dependencies_tasks.values():
                if t.kind != "l10n-signing":
                    continue
                if t.attributes["build_platform"] != langpack_platform:
                    continue
                if t.attributes["build_type"] != "opt":
                    continue

                dependencies.update({t.label: t.label})

                fetches.update({
                    t.label: [
                        {
                            "artifact": f"{loc}/target.langpack.xpi",
                            "extract": False,
                            # Otherwise we can't disambiguate locales!
                            "dest": f"distribution/extensions/{loc}",
                        }
                        for loc in t.attributes["chunk_locales"]
                    ]
                })

        elif config.kind in ("repackage-deb", "repackage-rpm"):
            attributes["repackage_type"] = config.kind
            description = (
                "Repackaging the '{build_platform}/{build_type}' "
                "{version} build into a '.{package}' package"
            ).format(
                build_platform=attributes.get("build_platform"),
                build_type=attributes.get("build_type"),
                version=config.params["version"],
                package=config.kind.split("-")[1],
            )

            if "enterprise-repack" in dep_job.label:
                if config.kind == "repackage-deb":
                    # will be replaced later
                    treeherder["symbol"] = "DEB-Ent({repack_config})"
                attributes["repackage_type"] = f"{config.kind}-enterprise-repack"

        elif config.kind == "repackage-flatpak":
            build_platform = attributes["build_platform"]
            build_type = attributes["build_type"]
            description = f"Flatpak repackaging for build {build_platform}/{build_type}"
            attributes["flatpak_name"] = job["flatpak"]["name"]

        langpack_locales = []
        if config.kind in ("repackage-flatpak", "repackage-rpm"):
            assert not locale

            if attributes.get("l10n_chunk") or attributes.get("chunk_locales"):
                # We don't want to produce flatpaks for single-locale repack builds.
                continue

            fetches = job.setdefault("fetches", {})
            # The keys are unique, like `l10n-signing-linux64-shippable-1/opt`, so we
            # can't ask for the tasks directly, we must filter for them.
            for t in config.kind_dependencies_tasks.values():
                # Filter out tasks that are either not the wrong kind, not the
                # right product or not the right platform to keep one langpack
                # per locale
                if attributes.get("shippable"):
                    if t.kind != "l10n-signing":
                        continue
                    if t.attributes["shipping_product"] != job["shipping-product"]:
                        continue
                    if t.attributes["build_platform"] not in (
                        "linux64-shippable",
                        "linux64-devedition",
                    ):
                        continue
                elif t.kind != "l10n" or t.attributes["build_platform"] != "linux64":
                    continue
                if t.attributes["build_type"] != "opt":
                    continue

                chunk_locales = t.attributes.get(
                    "chunk_locales", t.attributes.get("all_locales")
                )
                langpack_locales.extend(chunk_locales)

                dependencies.update({t.label: t.label})

                fetches.update({
                    t.label: [
                        {
                            "artifact": f"{loc}/target.langpack.xpi",
                            "extract": False,
                            # Otherwise we can't disambiguate locales!
                            "dest": f"extensions/{loc}",
                        }
                        for loc in chunk_locales
                    ]
                })

        _fetch_subst_locale = "en-US"
        if locale:
            _fetch_subst_locale = locale

        worker_type = job["worker-type"]
        build_platform = attributes["build_platform"]

        use_stub = attributes.get("stub-installer")

        repackage_config = []
        package_formats = job.get("package-formats")
        if use_stub and not repackage_signing_task and "msix" not in package_formats:
            # if repackage_signing_task doesn't exists, generate the stub installer
            package_formats += ["installer-stub"]
        for format in package_formats:
            command = deepcopy(PACKAGE_FORMATS[format])
            substs = {
                "archive_format": archive_format(build_platform),
                "_locale": _fetch_subst_locale,
                "architecture": architecture(build_platform),
                "version_display": config.params["version"],
                "mar-channel-id": attributes.get("mar-channel-id", ""),
                "build_number": config.params["build_number"],
                "shipping_product": job["shipping-product"],
                "release_type": config.params["release_type"],
                "flatpak-name": job.get("flatpak", {}).get("name"),
                "flatpak-branch": job.get("flatpak", {}).get("branch"),
            }
            # Allow us to replace `args` as well, but specifying things expanded in mozharness
            # without breaking .format and without allowing unknown through.
            substs.update({name: f"{{{name}}}" for name in MOZHARNESS_EXPANSIONS})

            # We need to resolve `msix.*` values keyed by `package-format` for each format, not
            # just once, so we update a temporary copy just for extracting these values.
            temp_job = deepcopy(job)
            for msix_key in (
                "channel",
                "identity-name",
                "publisher",
                "publisher-display-name",
                "vendor",
            ):
                resolve_keyed_by(
                    item=temp_job,
                    field=f"msix.{msix_key}",
                    item_name="?",
                    **{
                        "package-format": format,
                        "release-type": config.params["release_type"],
                        "level": config.params["level"],
                    },
                )

                # Turn `msix.channel` into `msix-channel`, etc.
                value = temp_job.get("msix", {}).get(msix_key)
                if value:
                    substs.update(
                        {f"msix-{msix_key}": value},
                    )

            command["inputs"] = {
                name: filename.format(**substs)
                for name, filename in command["inputs"].items()
            }
            command["args"] = [arg.format(**substs) for arg in command["args"]]
            if "installer" in format and "aarch64" not in build_platform:
                command["args"].append("--use-upx")

            repackage_config.append(command)

        run = job.get("mozharness", {})
        run.update({
            "using": "mozharness",
            "script": "mozharness/scripts/repackage.py",
            "job-script": "taskcluster/scripts/builder/repackage.sh",
            "actions": ["setup", "repackage"],
            "extra-config": {
                "repackage_config": repackage_config,
            },
            "run-as-root": run.get("run-as-root", False),
        })
        report_installer_size = (
            build_platform.startswith("win")
            and not locale
            and "installer" in package_formats
        )
        if report_installer_size:
            run["extra-config"].update({
                "perfherder_installer_path": PACKAGE_FORMATS["installer"]["output"],
                "nightly_build": bool(attributes.get("shippable")),
            })

        worker = job.get("worker", {})
        worker.update({
            "chain-of-trust": True,
            # Don't add generic artifact directory.
            "skip-artifacts": True,
        })
        worker.setdefault("max-run-time", 3600)

        if locale:
            # Make sure we specify the locale-specific upload dir
            worker.setdefault("env", {})["LOCALE"] = locale

        worker["artifacts"] = _generate_task_output_files(
            dep_job,
            worker_type_implementation(config.graph_config, config.params, worker_type),
            repackage_config=repackage_config,
            locale=locale,
        )
        attributes["release_artifacts"] = [
            artifact["name"] for artifact in worker["artifacts"]
        ]
        if report_installer_size:
            worker["artifacts"].append(
                _generate_perfherder_output_file(
                    dep_job,
                    worker_type_implementation(
                        config.graph_config, config.params, worker_type
                    ),
                )
            )
        if config.kind == "repackage-rpm":
            artifact_prefix = get_artifact_prefix(dep_job)
            for loc in langpack_locales:
                attributes["release_artifacts"].append(
                    f"{artifact_prefix}/langpack-{loc}.noarch.rpm"
                )

        task = {
            "label": job["label"],
            "description": description,
            "worker-type": worker_type,
            "dependencies": dependencies,
            "if-dependencies": [dep_job.kind],
            "attributes": attributes,
            "run-on-projects": job.get(
                "run-on-projects", dep_job.attributes.get("run_on_projects")
            ),
            "run-on-repo-type": job.get("run-on-repo-type", ["git", "hg"]),
            "optimization": dep_job.optimization,
            "treeherder": treeherder,
            "routes": job.get("routes", []),
            "extra": job.get("extra", {}),
            "worker": worker,
            "run": run,
            "fetches": job.get("fetches"),
        }

        if build_platform.startswith("macosx"):
            task.setdefault("fetches", {}).setdefault("toolchain", []).extend([
                "linux64-libdmg",
                "linux64-hfsplus",
                "linux64-node",
                "linux64-xar",
                "linux64-mkbom",
            ])

        if "shipping-phase" in job:
            task["shipping-phase"] = job["shipping-phase"]

        if "shipping-product" in job and job["shipping-product"] is not None:
            task["shipping-product"] = job["shipping-product"]

        # The repack configs of this platform, mapped to their locales. All
        # the locales of a config stay in one task, so this is the whole
        # fan-out.
        repacks = {}
        if "enterprise-repack" in dep_job.kind:
            dep_extra = dep_job.task.get("extra", {})
            if inherited := dep_extra.get("repack_config"):
                # The upstream already fanned out (the windows installer
                # chain), so reuse its config.
                repacks[inherited] = dep_extra["repack_locales"]
            else:
                release_partner_config = (
                    config.params.get("release_partner_config") or {}
                )
                for enterprise_name, entries in release_partner_config.get(
                    config.kind, {}
                ).items():
                    for repack_name, entry in entries.items():
                        if build_platform not in entry["platforms"]:
                            continue
                        repacks[f"{enterprise_name}/{repack_name}"] = sorted(
                            entry["locales"]
                        )

        for repack_config, repack_locales in (repacks or {None: None}).items():
            repack_task = copy.deepcopy(task)

            repack_task["fetches"] = _generate_download_config(
                config,
                dep_job,
                build_platform,
                signing_task,
                repackage_signing_task,
                locale=locale,
                existing_fetch=task["fetches"],
                enterprise_repack=repack_config,
                enterprise_locales=repack_locales,
                msi_archive_format="target.installer.exe"
                if "msi_display_name" in repack_task["attributes"]
                else None,
                msix_archive_format="target.zip"
                if "msix_identity_name" in repack_task["attributes"]
                else None,
            )

            if repack_config:
                repack_label = repack_config.replace("/", "_")
                build_platform_with_repack = f"{build_platform}-{repack_label}"
                repack_task["label"] = repack_task["label"].replace(
                    build_platform, build_platform_with_repack
                )
                repack_task["extra"].update({
                    "repack_config": repack_config,
                    "repack_locales": repack_locales,
                })

                if "{repack_config}" in repack_task["treeherder"]["symbol"]:
                    repack_task["treeherder"]["symbol"] = repack_task["treeherder"][
                        "symbol"
                    ].replace("{repack_config}", repack_config)
                    repack_task["attributes"]["repackage_type"] += f"-{repack_label}"

                per_locale = expand_repackage_config_per_locale(
                    repackage_config, repack_locales, repack_task["fetches"]
                )
                repack_task["run"]["extra-config"]["repackage_config"] = per_locale
                repack_task["worker"]["artifacts"] = _generate_task_output_files(
                    dep_job,
                    worker_type_implementation(
                        config.graph_config, config.params, worker_type
                    ),
                    repackage_config=per_locale,
                    locale=locale,
                )
                repack_task["attributes"]["release_artifacts"] = [
                    artifact["name"] for artifact in repack_task["worker"]["artifacts"]
                ]

            yield repack_task


def expand_repackage_config_per_locale(repackage_config, locales, fetches):
    """One command per (format, locale), with the locale in its paths.

    ``mozharness/scripts/repackage.py`` runs every entry of ``repackage_config``
    in turn. It resolves ``inputs`` under ``MOZ_FETCHES_DIR`` and ``output``
    under the task's output directory, so a locale subdirectory in both is all
    it takes to repackage several locales in one task.
    ``_generate_task_output_files`` builds the artifact paths from ``output``,
    so those follow.

    Only inputs that ``fetches`` puts in a per-locale ``dest`` move with it.
    Toolchain inputs like the ``mar`` binary are fetched once, at the root, and
    shared by every locale.
    """
    localized = {
        entry["artifact"].rsplit("/", 1)[-1]
        for entries in fetches.values()
        for entry in entries
        if isinstance(entry, dict) and entry.get("dest")
    }
    expanded = []
    for locale in locales:
        for command in repackage_config:
            command = deepcopy(command)
            command["inputs"] = {
                name: f"{locale}/{filename}" if filename in localized else filename
                for name, filename in command["inputs"].items()
            }
            command["output"] = f"{locale}/{command['output']}"
            expanded.append(command)
    return expanded


def _generate_download_config(  # noqa: PLR0913
    config,
    task,
    build_platform,
    signing_task,
    repackage_signing_task,
    locale=None,
    existing_fetch=None,
    enterprise_repack=None,
    enterprise_locales=None,
    msi_archive_format=None,
    msix_archive_format=None,
):
    fetch = {}
    if existing_fetch:
        fetch.update(existing_fetch)

    # Where the upstream published this task's inputs, and where they have to
    # land under MOZ_FETCHES_DIR. An enterprise repack task covers all the
    # locales of its repack config, so it takes one set of inputs per locale,
    # each in its own directory.
    if enterprise_repack:
        sources = [(f"{enterprise_repack}/{loc}/", loc) for loc in enterprise_locales]
    else:
        sources = [(f"{locale}/" if locale else "", None)]

    # Per dependency, the artifacts to fetch from each source, as
    # (name, extract) pairs.
    specs = {}
    if build_platform.startswith("linux") or build_platform.startswith("macosx"):
        specs[signing_task] = [(f"target{archive_format(build_platform)}", False)]
        if config.kind == "repackage-deb-l10n":
            specs[signing_task].append(("target.langpack.xpi", False))
    elif build_platform.startswith("win"):
        if repackage_signing_task:
            if not msi_archive_format:
                raise NotImplementedError("repackage_signing_task with non -msi- task")
            specs[repackage_signing_task] = [(msi_archive_format, None)]
        if signing_task:
            if msix_archive_format:
                specs[signing_task] = [(msix_archive_format, False)]
            else:
                specs[signing_task] = [("target.zip", False), ("setup.exe", None)]

        if task.attributes.get("stub-installer") and signing_task:
            specs[signing_task].append(("setup-stub.exe", None))

    for dep, dep_specs in specs.items():
        fetch[dep] = [
            fetch_entry(locale_path, dest, artifact, extract)
            for locale_path, dest in sources
            for artifact, extract in dep_specs
        ]

    if fetch:
        return fetch

    raise NotImplementedError(f'Unsupported build_platform: "{build_platform}"')


def fetch_entry(locale_path, dest, artifact, extract=None):
    """A fetches entry for ``artifact``, published under ``locale_path``."""
    if extract is None and not dest:
        return f"{locale_path}{artifact}"
    entry = {"artifact": f"{locale_path}{artifact}"}
    if extract is not None:
        entry["extract"] = extract
    if dest:
        entry["dest"] = dest
    return entry


def _local_workspace_prefix(worker_implementation):
    if worker_implementation == ("docker-worker", "linux"):
        return "/builds/worker/workspace/"
    if worker_implementation == ("generic-worker", "windows"):
        return "workspace/"
    raise NotImplementedError(
        f'Unsupported worker implementation: "{worker_implementation}"'
    )


def _generate_perfherder_output_file(task, worker_implementation):
    local_prefix = _local_workspace_prefix(worker_implementation)
    artifact_prefix = get_artifact_prefix(task)
    return {
        "type": "file",
        "path": f"{local_prefix}perfherder/perfherder-data-repackage.json",
        "name": f"{artifact_prefix}/perfherder-data-repackage.json",
    }


def _generate_task_output_files(
    task, worker_implementation, repackage_config, locale=None
):
    locale_output_path = f"{locale}/" if locale else ""
    artifact_prefix = get_artifact_prefix(task)
    local_prefix = _local_workspace_prefix(worker_implementation)

    output_files = []
    for config in repackage_config:
        output_files.append({
            "type": "file",
            "path": "{}outputs/{}{}".format(
                local_prefix, locale_output_path, config["output"]
            ),
            "name": "{}/{}{}".format(
                artifact_prefix, locale_output_path, config["output"]
            ),
        })
    return output_files
