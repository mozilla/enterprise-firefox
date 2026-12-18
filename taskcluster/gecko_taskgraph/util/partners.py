# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.


import logging
import os
import xml.etree.ElementTree as ET
from urllib.parse import quote, urlencode, urlparse

import requests
import yaml
from mozilla_taskgraph.util.attributes import release_level
from redo import retry
from taskgraph.util import json
from taskgraph.util.copy import deepcopy
from taskgraph.util.schema import resolve_keyed_by
from taskgraph.util.treeherder import inherit_treeherder_from_dep, join_symbol

from gecko_taskgraph.util.attributes import (
    ENTERPRISE_PROMOTION_PROJECTS,
    lacks_release_promotion_support,
)

# Suppress chatty requests logging
logging.getLogger("requests").setLevel(logging.WARNING)

log = logging.getLogger(__name__)

GITHUB_API_ENDPOINT = "https://api.github.com/graphql"

"""
LOGIN_QUERY, MANIFEST_QUERY, and REPACK_CFG_QUERY are all written to the Github v4 API,
which users GraphQL. See https://developer.github.com/v4/
"""

LOGIN_QUERY = """query {
  viewer {
    login
    name
  }
}
"""

# Returns the contents of default.xml from a manifest repository
MANIFEST_QUERY = """query {
  repository(owner:"%(owner)s", name:"%(repo)s") {
    object(expression: "HEAD:%(file)s") {
      ... on Blob {
        text
      }
    }
  }
}
"""
# Example response:
# {
#   "data": {
#     "repository": {
#       "object": {
#         "text": "<?xml version=\"1.0\" ?>\n<manifest>\n  " +
#           "<remote fetch=\"git@github.com:mozilla-partners/\" name=\"mozilla-partners\"/>\n  " +
#           "<remote fetch=\"git@github.com:mozilla/\" name=\"mozilla\"/>\n\n  " +
#           "<project name=\"repack-scripts\" path=\"scripts\" remote=\"mozilla-partners\" " +
#           "revision=\"master\"/>\n  <project name=\"build-tools\" path=\"scripts/tools\" " +
#           "remote=\"mozilla\" revision=\"master\"/>\n  <project name=\"mozilla-EME-free\" " +
#           "path=\"partners/mozilla-EME-free\" remote=\"mozilla-partners\" " +
#           "revision=\"master\"/>\n</manifest>\n"
#       }
#     }
#   }
# }

# Returns the contents of desktop/*/repack.cfg for a partner repository
REPACK_CFG_QUERY = """query{
  repository(owner:"%(owner)s", name:"%(repo)s") {
    object(expression: "%(revision)s:desktop/"){
      ... on Tree {
        entries {
          name
          object {
            ... on Tree {
              entries {
                name
                object {
                  ... on Blob {
                    text
                  }
                }
              }
            }
          }
        }
      }
    }
  }
}
"""
# Example response:
# {
#   "data": {
#     "repository": {
#       "object": {
#         "entries": [
#           {
#             "name": "mozilla-EME-free",
#             "object": {
#               "entries": [
#                 {
#                   "name": "distribution",
#                   "object": {}
#                 },
#                 {
#                   "name": "repack.cfg",
#                   "object": {
#                     "text": "aus=\"mozilla-EMEfree\"\ndist_id=\"mozilla-EMEfree\"\n" +
#                             "dist_version=\"1.0\"\nlinux-i686=true\nlinux-x86_64=true\n" +
#                             " locales=\"ach af de en-US\"\nmac=true\nwin32=true\nwin64=true\n" +
#                             "output_dir=\"%(platform)s-EME-free/%(locale)s\"\n\n" +
#                             "# Upload params\nbucket=\"net-mozaws-prod-delivery-firefox\"\n" +
#                             "upload_to_candidates=true\n"
#                   }
#                 }
#               ]
#             }
#           }
#         ]
#       }
#     }
#   }
# }

# Map platforms in repack.cfg into their equivalents in taskcluster
TC_PLATFORM_PER_FTP = {
    "linux-x86_64": "linux64-shippable",
    "mac": "macosx64-shippable",
    "win32": "win32-shippable",
    "win64": "win64-shippable",
    "win64-aarch64": "win64-aarch64-shippable",
}

PARTNER_FLAGS = ("upload_to_candidates", "publish_to_releases", "repack_stub_installer")

TASKCLUSTER_PROXY_SECRET_ROOT = "http://taskcluster/secrets/v1/secret"

LOCALES_FILE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(__file__)))),
    "browser",
    "locales",
    "l10n-changesets.json",
)

# cache data at the module level
partner_configs = {}


def get_token(params):
    """We use a Personal Access Token from Github to lookup partner config. No extra scopes are
    needed on the token to read public repositories, but need the 'repo' scope to see private
    repositories. This is not fine grained and also grants r/w access, but is revoked at the repo
    level.
    """

    # Allow for local taskgraph debugging
    if os.environ.get("GITHUB_API_TOKEN"):
        return os.environ["GITHUB_API_TOKEN"]

    if not "source" in params:
        params["source"] = "releng/gecko/build"

    # The 'usual' method - via taskClusterProxy for decision tasks
    url = "{secret_root}/project/{source}/level-{level}/partner-github-api".format(
        secret_root=TASKCLUSTER_PROXY_SECRET_ROOT, **params
    )
    try:
        resp = retry(
            requests.get,
            attempts=2,
            sleeptime=10,
            args=(url,),
            kwargs={"timeout": 60, "headers": ""},
        )
        j = resp.json()
        return j["secret"]["key"]
    except (requests.ConnectionError, ValueError, KeyError):
        raise RuntimeError("Could not get Github API token to lookup partner data")


def query_api(query, token):
    """Make a query with a Github auth header, returning the json"""
    headers = {"Authorization": "bearer %s" % token}
    r = requests.post(GITHUB_API_ENDPOINT, json={"query": query}, headers=headers)
    r.raise_for_status()

    j = r.json()
    if "errors" in j:
        raise RuntimeError("Github query error - %s", j["errors"])
    return j


def check_login(token):
    log.debug("Checking we have a valid login")
    query_api(LOGIN_QUERY, token)


def get_repo_params(repo):
    """Parse the organisation and repo name from an https or git url for a repo"""
    if repo.startswith("https"):
        # eg https://github.com/mozilla-partners/mozilla-EME-free
        return repo.rsplit("/", 2)[-2:]
    if repo.startswith("git@"):
        # eg git@github.com:mozilla-partners/mailru.git
        repo = repo.replace(".git", "")
        return repo.split(":")[-1].split("/")


def get_partners(manifestRepo, token, use_path_for_name=False):
    """Given the url to a manifest repository, retrieve the default.xml and parse it into a
    list of partner repos.
    """
    log.debug("Querying for manifest default.xml in %s", manifestRepo)
    owner, repo = get_repo_params(manifestRepo)
    query = MANIFEST_QUERY % {"owner": owner, "repo": repo, "file": "default.xml"}
    raw_manifest = query_api(query, token)
    log.debug("Raw manifest: %s", raw_manifest)
    if not raw_manifest["data"]["repository"]:
        raise RuntimeError(
            "Couldn't load partner manifest at %s, insufficient permissions ?"
            % manifestRepo
        )
    e = ET.fromstring(raw_manifest["data"]["repository"]["object"]["text"])

    remotes = {}
    partners = {}
    for child in e:
        if child.tag == "remote":
            name = child.attrib["name"]
            url = child.attrib["fetch"]
            remotes[name] = url
            log.debug("Added remote %s at %s", name, url)
        elif child.tag == "project":
            # we don't need to check any code repos
            if "scripts" in child.attrib["path"]:
                continue
            owner, _ = get_repo_params(remotes[child.attrib["remote"]] + "_")
            partner_url = {
                "owner": owner,
                "repo": child.attrib["name"],
                "revision": child.attrib["revision"],
            }
            # on enterprise, the partner name is later used to build treeherder
            # symbol that are limited to 25 chars. but "name" from the manifest
            # is the name of the repository, which we do not want to change.
            # however "path" is where the checkout happens and this can be more
            # flexible, so make use of it
            partner_name = (
                child.attrib["path"].split("/")[-1]
                if use_path_for_name
                else child.attrib["name"]
            )
            partners[partner_name] = partner_url
            log.debug(
                "Added partner %s repo %s at revision %s"
                % (partner_name, partner_url["repo"], partner_url["revision"])
            )
    return partners


def _parse_partner_flag(name, value):
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        text = value.lower()
        if text in ("true", "false"):
            return text == "true"
    raise ValueError(f"Invalid value for {name}: {value!r}. Expected true or false.")


def normalize_partner_flags(entry):
    """Convert flags from repack.cfg, action inputs and saved graphs in place."""
    for key in PARTNER_FLAGS:
        if key in entry:
            entry[key] = _parse_partner_flag(key, entry[key])


def should_publish_partner(entry):
    """Only publish explicit opt-ins, including string flags from saved graphs."""
    return _parse_partner_flag(
        "publish_to_releases", entry.get("publish_to_releases", False)
    )


def parse_registry_reference(value):
    """Normalize a ``registry_reference`` value into an ``https`` url.

    The OCI registry an enterprise release is pushed to may be written in
    repack.cfg as a bare reference (``registry.example.com/mozilla/firefox``)
    or as a full url. Anything that is not ``https`` is refused rather than
    quietly turned into a registry nobody meant to publish to.
    """
    url = urlparse(value if "//" in value else f"https://{value}")
    if url.scheme != "https" or not url.netloc:
        raise RuntimeError(
            f"registry_reference must be an https url or a bare registry "
            f"reference, got {value!r}"
        )
    return url.geturl()


def parse_config(data, platform_mapping=TC_PLATFORM_PER_FTP):
    """Parse the locales, platforms, registry_reference and boolean options in repack.cfg."""
    config = {"platforms": []}
    for line in data.splitlines():
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip().strip("'\"")
        if key in platform_mapping:
            if _parse_partner_flag(key, value):
                config["platforms"].append(platform_mapping[key])
        elif key == "locales":
            config[key] = value.split(" ")
        elif key == "registry_reference":
            config[key] = parse_registry_reference(value)
        elif key == "platforms" or key in PARTNER_FLAGS:
            config[key] = value
    normalize_partner_flags(config)
    return config


def get_repack_configs(repackRepo, token, platform_mapping=TC_PLATFORM_PER_FTP):
    """For a partner repository, retrieve all the repack.cfg files and parse them into a dict"""
    log.debug("Querying for configs in %s", repackRepo)
    query = REPACK_CFG_QUERY % repackRepo
    raw_configs = query_api(query, token)
    raw_configs = raw_configs["data"]["repository"]["object"]["entries"]

    configs = {}
    for sub_config in raw_configs:
        name = sub_config["name"]
        for file in sub_config["object"].get("entries", []):
            if file["name"] != "repack.cfg":
                continue
            try:
                configs[name] = parse_config(file["object"]["text"], platform_mapping)
            except ValueError as exc:
                repo = f"{repackRepo['owner']}/{repackRepo['repo']}"
                raise ValueError(f"{repo}/desktop/{name}/repack.cfg: {exc}") from exc
    return configs


def get_attribution_config(manifestRepo, token):
    log.debug("Querying for manifest attribution_config.yml in %s", manifestRepo)
    owner, repo = get_repo_params(manifestRepo)
    query = MANIFEST_QUERY % {
        "owner": owner,
        "repo": repo,
        "file": "attribution_config.yml",
    }
    raw_manifest = query_api(query, token)
    if not raw_manifest["data"]["repository"]:
        raise RuntimeError(
            "Couldn't load partner manifest at %s, insufficient permissions ?"
            % manifestRepo
        )
    # no file has been set up, gracefully continue
    if raw_manifest["data"]["repository"]["object"] is None:
        log.debug("No attribution_config.yml file found")
        return {}

    return yaml.safe_load(raw_manifest["data"]["repository"]["object"]["text"])


def get_partner_config_by_url(
    manifest_url,
    kind,
    token,
    partner_subset=None,
    platform_mapping=TC_PLATFORM_PER_FTP,
    use_path_for_name=False,
):
    """Retrieve partner data starting from the manifest url, which points to a repository
    containing a default.xml that is intended to be drive the Google tool 'repo'. It
    descends into each partner repo to lookup and parse the repack.cfg file(s).

    If partner_subset is a list of sub_config names only return data for those.

    Supports caching data by kind to avoid repeated requests, relying on the related kinds for
    partner repacking, signing, repackage, repackage signing all having the same kind prefix.
    """
    if not manifest_url:
        raise RuntimeError(f"Manifest url for {kind} not defined")
    if kind not in partner_configs:
        log.info("Looking up data for %s from %s", kind, manifest_url)
        check_login(token)
        if kind == "release-partner-attribution":
            partner_configs[kind] = get_attribution_config(manifest_url, token)
        else:
            partners = get_partners(manifest_url, token, use_path_for_name)

            partner_configs[kind] = {}
            for partner, partner_url in partners.items():
                if partner_subset and partner not in partner_subset:
                    continue
                partner_configs[kind][partner] = get_repack_configs(
                    partner_url, token, platform_mapping
                )

    return partner_configs[kind]


def check_if_partners_enabled(config, tasks):
    if (
        (
            (
                # The second test is temporary, see the function.
                config.params.get("release_enable_enterprise_repack", False)
                or lacks_release_promotion_support(config.params)
            )
            and config.kind.startswith("enterprise-repack")
        )
        or (
            config.params["release_enable_partner_repack"]
            and config.kind.startswith("release-partner-repack")
        )
        or (
            config.params["release_enable_partner_attribution"]
            and config.kind.startswith("release-partner-attribution")
        )
        or (
            config.params["release_enable_emefree"]
            and config.kind.startswith("release-eme-free-")
        )
    ):
        yield from tasks


def get_partner_config_by_kind(config, kind):
    """Return a copy of the resolved configuration for this kind."""
    partner_configs = config.params["release_partner_config"] or {}
    for partner_kind, kind_config in partner_configs.items():
        if kind.startswith(partner_kind):
            selected = get_partner_config_subset(
                {partner_kind: kind_config}, partners=config.params["release_partners"]
            )
            return selected[partner_kind]
    return {}


def get_partner_config_entries(partner_config):
    """Yield kind, partner, subpartner and config for repacks and attribution."""
    for kind, configs in partner_config.items():
        if kind == "release-partner-attribution":
            for entry in configs.get("configs", []):
                yield kind, entry["campaign"], entry["content"], entry
        else:
            for partner, subpartners in configs.items():
                for subpartner, entry in subpartners.items():
                    yield kind, partner, subpartner, entry


def get_partner_config_subset(partner_config, partners=None, kinds=None):
    selected = deepcopy(partner_config)
    for kind in list(selected):
        if kinds is not None and kind not in kinds:
            del selected[kind]
        elif partners:
            if kind == "release-partner-attribution":
                selected[kind]["configs"] = [
                    entry
                    for entry in selected[kind].get("configs", [])
                    if entry["campaign"] in partners
                ]
            elif kind == "release-partner-repack":
                selected[kind] = {
                    name: entries
                    for name, entries in selected[kind].items()
                    if name in partners
                }
    for _, _, _, entry in get_partner_config_entries(selected):
        normalize_partner_flags(entry)
    return selected


def merge_partner_configs(configs, *, replace_repack_partners=False):
    """Merge saved configs in caller order, replacing matching subpartner entries.

    With replace_repack_partners, each repack partner's latest config supplies its
    entire set of subpartners.
    """
    result = {}
    for config in configs:
        for kind, entries in config.items():
            if kind == "release-partner-attribution":
                combined = result.setdefault(kind, {"defaults": {}, "configs": []})
                indexed = {
                    (entry["campaign"], entry["content"]): entry
                    for entry in combined["configs"]
                }
                defaults = entries.get("defaults", {})
                for entry in entries.get("configs", []):
                    indexed[(entry["campaign"], entry["content"])] = deepcopy(
                        defaults | entry
                    )
                combined["configs"] = list(indexed.values())
                combined["defaults"].update(deepcopy(defaults))
            elif kind == "release-partner-repack" and replace_repack_partners:
                result.setdefault(kind, {}).update(deepcopy(entries))
            else:
                combined = result.setdefault(kind, {})
                for partner, subpartners in entries.items():
                    combined.setdefault(partner, {}).update(deepcopy(subpartners))
    return result


def get_partner_config_to_publish(config):
    """Return the selected entries and fields Beetmover needs to publish partners."""
    published = {}
    for kind in ("release-partner-repack", "release-partner-attribution"):
        selected = {kind: get_partner_config_by_kind(config, kind)}
        for _, partner, subpartner, entry in get_partner_config_entries(selected):
            if not should_publish_partner(entry):
                continue
            publish_config = {
                "build_number": entry["build_number"],
                "publish_to_releases": True,
            }
            if kind == "release-partner-attribution":
                published.setdefault(kind, {"configs": []})["configs"].append({
                    "campaign": partner,
                    "content": subpartner,
                    **publish_config,
                })
            else:
                published.setdefault(kind, {}).setdefault(partner, {})[subpartner] = (
                    publish_config
                )
    return published


def _fix_subpartner_locales(orig_config, all_locales):
    subpartner_config = deepcopy(orig_config)
    # Get an ordered list of subpartner locales that is a subset of all_locales
    subpartner_config["locales"] = sorted(
        list(set(orig_config["locales"]) & set(all_locales))
    )
    return subpartner_config


def fix_partner_config(orig_config):
    pc = {}
    with open(LOCALES_FILE) as fh:
        all_locales = list(json.load(fh).keys())
    # l10n-changesets.json doesn't include en-US, but the repack list does
    if "en-US" not in all_locales:
        all_locales.append("en-US")
    for kind, kind_config in orig_config.items():
        if kind == "release-partner-attribution":
            pc[kind] = {}
            if kind_config:
                pc[kind] = {"defaults": kind_config["defaults"]}
                for config in kind_config["configs"]:
                    # Make sure our locale list is a subset of all_locales
                    pc[kind].setdefault("configs", []).append(
                        _fix_subpartner_locales(config, all_locales)
                    )
        else:
            for partner, partner_config in kind_config.items():
                for subpartner, subpartner_config in partner_config.items():
                    # get rid of empty subpartner configs
                    if not subpartner_config:
                        continue
                    # Make sure our locale list is a subset of all_locales
                    pc.setdefault(kind, {}).setdefault(partner, {})[subpartner] = (
                        _fix_subpartner_locales(subpartner_config, all_locales)
                    )
    for _, partner, subpartner, entry in get_partner_config_entries(pc):
        normalize_partner_flags(entry)
        number = entry.setdefault("build_number", 1)
        if type(number) is not int or number < 1:
            raise ValueError(
                f"Invalid partner build number for {partner}/{subpartner}: {number!r}"
            )
    return pc


# seems likely this exists elsewhere already
def get_ftp_platform(platform):
    if platform.startswith("win32"):
        return "win32"
    if platform.startswith("win64-aarch64"):
        return "win64-aarch64"
    if platform.startswith("win64"):
        return "win64"
    if platform.startswith("macosx"):
        return "mac"
    if platform.startswith("linux64"):
        return "linux-x86_64"
    raise ValueError(f"Unimplemented platform {platform}")


# Ugh
def locales_per_build_platform(build_platform, locales):
    if build_platform.startswith("mac"):
        exclude = ["ja"]
    else:
        exclude = ["ja-JP-mac"]
    return [locale for locale in locales if locale not in exclude]


def get_partner_url_config(parameters, graph_config):
    partner_url_config = deepcopy(graph_config["partner-urls"])
    substitutions = {
        "release-product": parameters["release_product"],
        "release-level": release_level(graph_config["release-branches"], parameters),
        "release-type": parameters["release_type"],
    }
    # Not every product declares every entry: comm only has the enterprise one.
    for field in (
        "release-eme-free-repack",
        "release-partner-repack",
        "release-partner-attribution",
        "enterprise-repack",
    ):
        if field in partner_url_config:
            resolve_keyed_by(
                partner_url_config, field, f"{field} manifest url", **substitutions
            )
    return partner_url_config


def get_repack_ids_by_platform(config, build_platform):
    partner_config = get_partner_config_by_kind(config, config.kind)
    combinations = []
    for partner, subconfigs in partner_config.items():
        for sub_config_name, sub_config in subconfigs.items():
            if build_platform not in sub_config.get("platforms", []):
                continue
            locales = locales_per_build_platform(
                build_platform, sub_config.get("locales", [])
            )
            for locale in locales:
                combinations.append(f"{partner}/{sub_config_name}/{locale}")
    return sorted(combinations)


def get_repack_configs_by_platform(config, build_platform):
    """The repack configs of ``build_platform``, mapped to their locales.

    A repack config is ``{partner}/{sub_config}``. It is what the enterprise
    repack chain fans out on, one step coarser than the
    ``{partner}/{sub_config}/{locale}`` repack ids the partner and eme-free
    kinds use.
    """
    partner_config = get_partner_config_by_kind(config, config.kind)
    configs = {}
    for partner, subconfigs in partner_config.items():
        for sub_config_name, sub_config in subconfigs.items():
            if build_platform not in sub_config.get("platforms", []):
                continue
            locales = locales_per_build_platform(
                build_platform, sub_config.get("locales", [])
            )
            if not locales:
                continue
            configs[f"{partner}/{sub_config_name}"] = sorted(locales)
    return dict(sorted(configs.items()))


def get_partner_treeherder(config, job, dep_job, group, stage=""):
    """Number repacks per platform to fit Treeherder's 25-character symbol limit."""
    extra = job.get("extra", {})
    dep_extra = dep_job.task["extra"]
    repack_id = extra.get("repack_id", dep_extra.get("repack_id"))
    if repack_id:
        locale = repack_id.rsplit("/", 1)[1]
        if config.kind.startswith("release-eme-free"):
            suffix = locale
        else:
            repack_ids = get_repack_ids_by_platform(
                config, dep_job.attributes["build_platform"]
            )
            suffix = f"{repack_ids.index(repack_id) + 1}-{locale}"
    else:
        suffix = extra.get("repack_suffix", dep_extra.get("repack_suffix"))
        assert suffix, f"Missing repack suffix for {job['label']}"

    prefix = "EME" if config.kind.startswith("release-eme-free") else "P"
    symbol = "-".join(filter(None, (prefix, stage, suffix)))
    treeherder = inherit_treeherder_from_dep(job, dep_job)
    treeherder.update(symbol=join_symbol(group, symbol), kind="test", tier=1)
    return treeherder


def get_partners_to_be_published(config):
    return _get_repack_partners(config) + _get_attribution_partners(config)


def _get_repack_partners(config):
    repack_partner_config = get_partner_config_by_kind(config, "release-partner-repack")
    partners = []

    for partner, subconfigs in repack_partner_config.items():
        for sub_config_name, sub_config in subconfigs.items():
            if should_publish_partner(sub_config):
                partners.append((partner, sub_config_name, sub_config["platforms"]))

    return partners


def _get_attribution_partners(config):
    attribution_partner_config = get_partner_config_by_kind(
        config, "release-partner-attribution"
    )
    partners = []

    for entry in attribution_partner_config.get("configs", []):
        if should_publish_partner(entry):
            partners.append((entry["campaign"], entry["content"], entry["platforms"]))

    return partners


def apply_partner_priority(config, jobs):
    priority = None
    # Reduce the priority of the partner repack jobs because they don't block QE. Meanwhile
    # leave EME-free jobs alone because they do, and they'll get the branch priority like the rest
    # of the release. Only bother with this in production, not on staging releases on try.
    # medium is the same as mozilla-central, see taskcluster/config.yml. ie higher than
    # integration branches because we don't want to wait a lot for the graph to be done, but
    # for multiple releases the partner tasks always wait for non-partner.
    if (
        config.kind.startswith((
            "release-partner-repack",
            "release-partner-attribution",
        ))
        and release_level(config.graph_config["release-branches"], config.params)
        == "production"
    ):
        priority = "medium"
    for job in jobs:
        if priority:
            job["priority"] = priority
        yield job


def generate_attribution_code(defaults, partner):
    effective = defaults | partner
    params = {
        "medium": effective["medium"],
        "source": effective["source"],
        "campaign": partner["campaign"],
        "content": partner["content"],
    }
    if partner.get("variation"):
        params["variation"] = partner["variation"]
    if partner.get("experiment"):
        params["experiment"] = partner["experiment"]

    code = urlencode(params)
    return code


MACOS_ATTRIBUTION_SENTINEL = "__MOZCUSTOM__"


def build_macos_attribution_dmg_command(dmg_app_path, attributions):
    command = []
    for a in attributions:
        output_dir = os.path.dirname(os.path.abspath(a["output"]))
        create_dir_command = f"mkdir -p {output_dir}"
        if create_dir_command not in command:
            command.append(create_dir_command)

        command.append(
            " ".join([
                dmg_app_path,
                "attribute",
                a["input"],
                a["output"],
                MACOS_ATTRIBUTION_SENTINEL,
                _build_macos_attribution_string(attribution_code=a["attribution"]),
            ])
        )
    return " && ".join(command)


def _build_macos_attribution_string(attribution_code):
    quoted_attribution_code = quote(attribution_code)
    attribution_string = f"{MACOS_ATTRIBUTION_SENTINEL}{quoted_attribution_code}"
    # Padding must happen after string is URL-quoted, otherwise the tabs themselves
    # are quoted as well.
    padded_attribution_string = _pad_macos_attribution_code(attribution_string)
    return f"'{padded_attribution_string}'"


def _pad_macos_attribution_code(attribution_string):
    # Attribution length should be aligned with ATTR_CODE_MAX_LENGTH
    #   from browser/components/attribution/AttributionCode.sys
    while len(attribution_string) < 1010:
        attribution_string += "\t"
    return attribution_string


# Cache key for the one enterprise manifest crawl every enterprise kind shares.
# Deliberately not a kind name, so it can't be picked up by
# get_partner_config_by_kind(). There is already caching handled by
# get_partner_config_by_url() but it will still hit the network once for each
# "kind" required to be populated, which can be reduced to only once for all
# the kinds.
ENTERPRISE_MANIFEST_FAKE_KIND = "enterprise-manifest"

# The repack.cfg platform keys each enterprise kind turns into build platforms.
ENTERPRISE_PLATFORM_MAPPINGS = {
    "repackage-deb": {
        "linux-x86_64": "linux64-enterprise-shippable",
        "linux-aarch64": "linux64-aarch64-enterprise-shippable",
    },
    "repackage-msix": {"win64-aarch64": "win64-aarch64-enterprise-shippable"},
    "repackage-msi": {"win64": "win64-enterprise-shippable"},
    "enterprise-repack-repackage": {
        "linux-x86_64": "linux64-enterprise-shippable",
        "linux-aarch64": "linux64-aarch64-enterprise-shippable",
        "mac": "macosx64-enterprise-shippable",
        "win64": "win64-enterprise-shippable",
        "win64-aarch64": "win64-aarch64-enterprise-shippable",
    },
    "enterprise-repack-mac-signing": {"mac": "macosx64-enterprise-shippable"},
    "enterprise-repack-mac-notarization": {"mac": "macosx64-enterprise-shippable"},
}


def make_enterprise_repack_from_url(parameters, graph_config, kind, platform_mapping):
    token = get_token({
        "level": parameters["level"],
        "source": graph_config["trust-domain"],
    })
    partner_url_config = get_partner_url_config(parameters, graph_config)
    return get_partner_config_by_url(
        manifest_url=partner_url_config["enterprise-repack"],
        kind=kind,
        token=token,
        platform_mapping=platform_mapping,
        use_path_for_name=True,
    )


def get_release_partners(parameters):
    if parameters["project"] not in ENTERPRISE_PROMOTION_PROJECTS:
        return []
    return get_enterprise_partner_subset(parameters)


def get_release_partner_config(parameters, graph_config):
    if parameters["project"] not in ENTERPRISE_PROMOTION_PROJECTS:
        return {}
    return get_enterprise_partner_configs(parameters, graph_config)


def get_enterprise_partner_subset(parameters):
    return list(dict.fromkeys(k for v in partner_configs.values() for k in v.keys()))


def _select_platforms(partner_config, platform_mapping):
    """Narrow a partner config to the build platforms a single kind cares about."""
    wanted = set(platform_mapping.values())
    config = deepcopy(partner_config)
    for sub_configs in config.values():
        for sub_config in sub_configs.values():
            sub_config["platforms"] = [
                platform for platform in sub_config["platforms"] if platform in wanted
            ]
    return config


def get_enterprise_partner_configs(parameters, graph_config):
    """Derive the per-kind enterprise partner configs from a single manifest crawl.

    Every enterprise kind reads the same manifest and the same repack.cfg files;
    they only disagree on which platforms to map them to. So crawl once -- that
    is one Github query for the manifest plus one per partner -- with the union
    of the platform mappings, then hand each kind a filtered view.
    """
    all_platforms = {
        ftp_platform: build_platform
        for platform_mapping in ENTERPRISE_PLATFORM_MAPPINGS.values()
        for ftp_platform, build_platform in platform_mapping.items()
    }
    manifest_config = make_enterprise_repack_from_url(
        parameters, graph_config, ENTERPRISE_MANIFEST_FAKE_KIND, all_platforms
    )
    return {
        kind: _select_platforms(manifest_config, platform_mapping)
        for kind, platform_mapping in ENTERPRISE_PLATFORM_MAPPINGS.items()
    }
