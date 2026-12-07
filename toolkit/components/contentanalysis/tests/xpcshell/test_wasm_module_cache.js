/* Any copyright is dedicated to the Public Domain.
 * http://creativecommons.org/publicdomain/zero/1.0/ */

"use strict";

// Tests for caching the DLP wasm module on disk (ContentAnalysisWasmCache),
// and for how ContentAnalysisWasmRunner has the console check a cached module
// before using it.
//
// Each test drives a fresh runner, as at startup, against a stub of the
// console's responses, beneath the real ConsoleClient.getDlpWasmModule(). The
// modules are variants of the test module bundled as WASM_PATH.

const { ContentAnalysisWasmRunner } = ChromeUtils.importESModule(
  "moz-src:///toolkit/components/contentanalysis/ContentAnalysisWasmRunner.sys.mjs"
);
const { ContentAnalysisWasmCache } = ChromeUtils.importESModule(
  "moz-src:///toolkit/components/contentanalysis/ContentAnalysisWasmCache.sys.mjs"
);
const { TestUtils } = ChromeUtils.importESModule(
  "resource://testing-common/TestUtils.sys.mjs"
);
const { updateAppInfo } = ChromeUtils.importESModule(
  "resource://testing-common/AppInfo.sys.mjs"
);

// What the test module's ca_module_version() reports.
const MODULE_VERSION = "1.2.3";
const UNKNOWN_VERSION = "0.0.0";
const VERIFIED_HEADER = "X-Content-Analysis-Digest-Verified";

// ConsoleClient puts the app's version and build ID in the module's URL.
updateAppInfo();

do_get_profile();
const CACHE_PATH = PathUtils.join(
  PathUtils.localProfileDir,
  "content-analysis",
  "dlp.wasm"
);

let gModule;

function encodeVarU32(aValue) {
  const bytes = [];
  do {
    let byte = aValue & 0x7f;
    aValue >>>= 7;
    if (aValue) {
      byte |= 0x80;
    }
    bytes.push(byte);
  } while (aValue);
  return bytes;
}

// A module that behaves like the test module, but whose bytes differ for each
// aTag, by appending a custom section that holds aTag.
function variant(aTag) {
  const name = new TextEncoder().encode("test_variant");
  const content = [
    ...encodeVarU32(name.length),
    ...name,
    ...new TextEncoder().encode(aTag),
  ];
  return new Uint8Array([
    ...gModule,
    0,
    ...encodeVarU32(content.length),
    ...content,
  ]);
}

async function digestOf(aBytes) {
  const digest = await crypto.subtle.digest("SHA-256", aBytes);
  return `sha256:${new Uint8Array(digest).toHex()}`;
}

function response(aStatus, { body = null, headers = {} } = {}) {
  return {
    ok: aStatus >= 200 && aStatus < 300,
    status: aStatus,
    arrayBuffer: async () => (body ? body.slice().buffer : new ArrayBuffer(0)),
    getResponseHeader: name => headers[name] ?? null,
  };
}

const serve = aBytes => response(200, { body: aBytes });
const verifiedNoContent = () =>
  response(204, { headers: { [VERIFIED_HEADER]: "1" } });

// Answer as the console does when it distributes aCurrent (or nothing, if
// null) and checks digests.
function consoleServing(aCurrent) {
  return async ({ digest }) => {
    if (!aCurrent) {
      return response(404);
    }
    if (digest === (await digestOf(aCurrent))) {
      return verifiedNoContent();
    }
    return serve(aCurrent);
  };
}

// Answer as a console from before digests were checked does when it
// distributes aCurrent (or nothing, if null): only by comparing versions.
function oldConsoleServing(aCurrent) {
  return async ({ version }) =>
    aCurrent && version !== MODULE_VERSION ? serve(aCurrent) : response(204);
}

// Answer the console's module requests with aRespond({ version, digest }),
// which returns a response (or throws, as for a network error). Returns the
// requests the console received.
function stubConsole(aRespond) {
  const requests = [];
  const originals = {
    getAccessToken: ConsoleClient.getAccessToken,
    constructURI: ConsoleClient.constructURI,
    _xhrFetch: ConsoleClient._xhrFetch,
  };
  ConsoleClient.getAccessToken = async () => "access-token";
  ConsoleClient.constructURI = async path =>
    `https://console.example.com${path}`;
  ConsoleClient._xhrFetch = async url => {
    const { pathname, searchParams } = new URL(url);
    const request = {
      version: decodeURIComponent(pathname.split("/").pop()),
      digest: searchParams.get("digest"),
    };
    requests.push(request);
    return aRespond(request);
  };
  registerCleanupFunction(() => Object.assign(ConsoleClient, originals));
  return requests;
}

async function setCache(aBytes) {
  await IOUtils.remove(CACHE_PATH, { ignoreAbsent: true });
  if (aBytes) {
    await ContentAnalysisWasmCache.write(aBytes);
  }
}

async function readCache() {
  return (await IOUtils.exists(CACHE_PATH))
    ? (await IOUtils.read(CACHE_PATH)).toHex()
    : null;
}

add_setup(async function () {
  gModule = await IOUtils.read(do_get_file(WASM_PATH).path);
});

add_task(async function test_request_reports_the_cached_digest() {
  const requests = stubConsole(() => response(404));
  await ConsoleClient.getDlpWasmModule();
  await ConsoleClient.getDlpWasmModule("1.0.0", "sha256:abc");
  Assert.deepEqual(
    requests,
    [
      { version: UNKNOWN_VERSION, digest: null },
      { version: "1.0.0", digest: "sha256:abc" },
    ],
    "the version defaults to 0.0.0, and the digest is a query parameter"
  );
});

add_task(async function test_fetched_module_is_cached() {
  await setCache(null);
  const current = variant("current");
  const requests = stubConsole(consoleServing(current));

  const runner = new ContentAnalysisWasmRunner();
  await runner.ensureModuleReady();

  Assert.deepEqual(
    requests,
    [{ version: UNKNOWN_VERSION, digest: null }],
    "with nothing cached, no digest is reported"
  );
  Assert.equal(
    runner.cachedModuleVersion,
    MODULE_VERSION,
    "the version is the one the module reports"
  );
  Assert.equal(await readCache(), current.toHex(), "the module is cached");
});

add_task(async function test_verified_cached_module_is_used() {
  const current = variant("current");
  await setCache(current);
  const requests = stubConsole(consoleServing(current));

  const runner = new ContentAnalysisWasmRunner();
  await runner.ensureModuleReady();

  Assert.deepEqual(
    requests,
    [{ version: MODULE_VERSION, digest: await digestOf(current) }],
    "the cached module's version and digest are reported"
  );
  Assert.equal(
    runner.cachedModuleVersion,
    MODULE_VERSION,
    "the cached module is used"
  );
  Assert.equal(await readCache(), current.toHex(), "the cache is kept");
});

add_task(
  async function test_cached_module_is_unused_until_the_console_answers() {
    const current = variant("current");
    await setCache(current);
    const answer = Promise.withResolvers();
    const requests = stubConsole(() => answer.promise);

    const runner = new ContentAnalysisWasmRunner();
    let ready = false;
    const readyPromise = runner.ensureModuleReady().then(() => (ready = true));
    await TestUtils.waitForCondition(
      () => requests.length,
      "the console is asked"
    );
    await TestUtils.waitForTick();
    Assert.ok(!ready, "the module isn't ready before the console answers");
    Assert.equal(runner.cachedModuleVersion, "", "no module is in use yet");

    answer.resolve(verifiedNoContent());
    await readyPromise;
    Assert.equal(
      runner.cachedModuleVersion,
      MODULE_VERSION,
      "the cached module is used once the console confirms it"
    );
  }
);

add_task(async function test_other_cached_module_is_replaced() {
  // Whether the cached module is outdated, withdrawn, or was tampered with.
  await setCache(variant("other"));
  const current = variant("current");
  stubConsole(consoleServing(current));

  const runner = new ContentAnalysisWasmRunner();
  await runner.ensureModuleReady();

  Assert.equal(
    await readCache(),
    current.toHex(),
    "the console's module replaces the cached one"
  );
});

add_task(async function test_cache_is_cleared_when_the_console_has_no_module() {
  const cached = variant("cached");
  const reportCached = {
    version: MODULE_VERSION,
    digest: await digestOf(cached),
  };
  for (const [description, answer, expectedRequests, why] of [
    ["", consoleServing(null), [reportCached], "a 404 is final"],
    [
      " from before digests were checked",
      oldConsoleServing(null),
      [reportCached, { version: UNKNOWN_VERSION, digest: null }],
      "without a confirmation, the console is asked again as if nothing were cached",
    ],
  ]) {
    await setCache(cached);
    const requests = stubConsole(answer);

    const runner = new ContentAnalysisWasmRunner();
    await Assert.rejects(
      runner.ensureModuleReady(),
      /No DLP wasm module is available/,
      `there is no module when the console${description} has none`
    );
    Assert.deepEqual(requests, expectedRequests, why);
    Assert.equal(runner.cachedModuleVersion, "", "no module is in use");
    Assert.equal(await readCache(), null, "the cache is removed");
  }
});

add_task(async function test_old_console_204_does_not_confirm_the_cache() {
  // The cached module may have been swapped for one reporting the version of
  // the console's newest module.
  await setCache(variant("swapped"));
  const current = variant("current");
  const requests = stubConsole(oldConsoleServing(current));

  const runner = new ContentAnalysisWasmRunner();
  await runner.ensureModuleReady();

  Assert.deepEqual(
    requests.map(r => r.version),
    [MODULE_VERSION, UNKNOWN_VERSION],
    "the console is asked again as if nothing were cached"
  );
  Assert.equal(
    await readCache(),
    current.toHex(),
    "the console's module is used and cached"
  );
});

add_task(async function test_cache_is_kept_when_the_console_fails() {
  const current = variant("current");
  for (const [description, answer] of [
    ["answers with an error", () => response(500)],
    [
      "can't be reached",
      () => {
        throw new TypeError("ConsoleClientXHRError");
      },
    ],
  ]) {
    await setCache(current);
    stubConsole(answer);

    const runner = new ContentAnalysisWasmRunner();
    await Assert.rejects(
      runner.ensureModuleReady(),
      /DLP wasm module failed|ConsoleClientXHRError/,
      `there is no module while the console ${description}`
    );
    Assert.equal(runner.cachedModuleVersion, "", "the cache isn't used");
    Assert.equal(await readCache(), current.toHex(), "the cache is kept");

    stubConsole(consoleServing(current));
    await runner.ensureModuleReady();
    Assert.equal(
      runner.cachedModuleVersion,
      MODULE_VERSION,
      "a later call uses the cache once the console confirms it"
    );
  }
});

add_task(async function test_cached_module_that_fails_to_load_is_replaced() {
  // A well-formed module without the ABI's exports.
  await setCache(
    new Uint8Array([0x00, 0x61, 0x73, 0x6d, 0x01, 0x00, 0x00, 0x00])
  );
  const current = variant("current");
  const requests = stubConsole(consoleServing(current));

  const runner = new ContentAnalysisWasmRunner();
  await runner.ensureModuleReady();

  Assert.deepEqual(
    requests,
    [{ version: UNKNOWN_VERSION, digest: null }],
    "the console is asked as if nothing were cached"
  );
  Assert.equal(
    await readCache(),
    current.toHex(),
    "the module that fails to load is replaced with the console's"
  );
});

add_task(async function test_cache_is_kept_when_its_process_is_unavailable() {
  const current = variant("current");
  await setCache(current);
  stubConsole(consoleServing(current));
  const { domProcess } =
    await ChromeUtils.ensureHeadlessContentProcess("privilegedabout");
  const actor = domProcess.getActor("ContentAnalysisWasm");
  const originalSendQuery = actor.sendQuery;
  actor.sendQuery = async function (name, data) {
    if (name === "LoadModule") {
      throw new Error("the actor was destroyed");
    }
    return originalSendQuery.call(this, name, data);
  };
  try {
    await Assert.rejects(
      new ContentAnalysisWasmRunner().ensureModuleReady(),
      /the actor was destroyed/,
      "there is no module while its process is unavailable"
    );
    Assert.equal(await readCache(), current.toHex(), "the cache is kept");
  } finally {
    actor.sendQuery = originalSendQuery;
  }

  const runner = new ContentAnalysisWasmRunner();
  await runner.ensureModuleReady();
  Assert.equal(
    runner.cachedModuleVersion,
    MODULE_VERSION,
    "the cached module is used once its process is available"
  );
});

add_task(async function test_no_module_anywhere_fails_and_can_retry() {
  await setCache(null);
  let current = null;
  stubConsole(request => consoleServing(current)(request));

  const runner = new ContentAnalysisWasmRunner();
  await Assert.rejects(
    runner.ensureModuleReady(),
    /No DLP wasm module is available/,
    "there is no module if the console has none and nothing is cached"
  );
  Assert.equal(runner.cachedModuleVersion, "", "no version is reported");

  current = variant("later");
  await runner.ensureModuleReady();
  Assert.equal(
    runner.cachedModuleVersion,
    MODULE_VERSION,
    "a later call fetches the module"
  );
});
