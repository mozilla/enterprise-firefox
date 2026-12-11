/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at http://mozilla.org/MPL/2.0/. */

/**
 * Parent-process driver for the in-process WebAssembly DLP module. Called by the
 * C++ WasmModuleBackend, which passes a serialized ContentAnalysisRequest and
 * expects a serialized ContentAnalysisResponse back.
 *
 * This runs in the parent process so it cannot compile or run the module -
 * that work is done by the ContentAnalysisWasm actor.
 *
 * The module is set up once, on the first call to ensureModuleReady() (from
 * WasmModuleBackend::EnsureReady() at startup, or from analyze() if that races
 * it). The module in ContentAnalysisWasmCache, if there is one, is loaded to
 * learn its version, and the console is asked for its current module with
 * that version and the cached module's digest. The cached module is only used
 * once the console confirms it is that module; otherwise the console's module
 * is used and cached. If the console says there is no valid module at all,
 * then the cache is cleared.
 */

const lazy = {};
ChromeUtils.defineESModuleGetters(lazy, {
  ConsoleClient:
    "moz-src:///toolkit/components/enterprise/modules/ConsoleClient.sys.mjs",
  ContentAnalysisWasmCache:
    "moz-src:///toolkit/components/contentanalysis/ContentAnalysisWasmCache.sys.mjs",
  E10SUtils: "resource://gre/modules/E10SUtils.sys.mjs",
});

const ACTOR_NAME = "ContentAnalysisWasm";

// The version shown for a module that doesn't report a valid version of its
// own, and reported to the console when we have no module.
const UNKNOWN_VERSION = "0.0.0";
const VERSION_REGEX = /^\d{1,9}\.\d{1,9}\.\d{1,9}$/;

/**
 * The module itself is unusable, as opposed to the process that runs it being
 * unavailable.
 */
class ModuleLoadError extends Error {}

/**
 * nsIContentAnalysisWasmRunner implementation. See the module comment above.
 */
export class ContentAnalysisWasmRunner {
  QueryInterface = ChromeUtils.generateQI(["nsIContentAnalysisWasmRunner"]);

  // The module analyses run against: { bytes, id, version }, where id is the
  // SHA-256 digest of bytes and version is the version the module reports.
  #module = null;

  // The in-flight (or settled) setup of the module. Cleared on failure so
  // a later call will retry.
  #modulePromise = null;

  get cachedModuleVersion() {
    return this.#module?.version ?? "";
  }

  async analyze(aUserActionId, aRequest, aContent, aRules) {
    const actor = await this.#getAndInitializeActor();
    // Resolves with a Uint8Array, which the C++ caller reads in bulk.
    return actor.sendQuery("Analyze", {
      userActionId: aUserActionId,
      request: aRequest,
      content: aContent,
      rules: toPlainRules(aRules),
    });
  }

  // The child can only stop analyses it has received, so an analysis that is
  // still waiting to be sent when its user action is canceled is analyzed
  // anyway, and its verdict is discarded.
  cancel(aUserActionId) {
    this.#getActor()
      .then(actor =>
        actor.sendAsyncMessage("Cancel", { userActionId: aUserActionId })
      )
      .catch(() => {});
  }

  /**
   * Ensures a module is available, from the cache or the console. Safe to call
   * redundantly.
   *
   * @returns {Promise<void>}
   */
  ensureModuleReady() {
    if (!this.#modulePromise) {
      this.#modulePromise = this.#setUpModule().catch(e => {
        this.#modulePromise = null;
        throw e;
      });
    }
    return this.#modulePromise;
  }

  // We tell the console which module we have cached, if any, and it answers
  // with its current module if ours isn't it, says ours is up to date by
  // checking its digest, or says it has no module for us. An error from the
  // console (or reaching it) leaves the cache as it is, for a later call to
  // try again.
  async #setUpModule() {
    const cached = await this.#loadCachedModule();
    let answer = await this.#checkForModuleUpdate(cached);
    // Older consoles ignore the digest and say a module is up to date from its
    // version alone, which a modified module can report. To avoid using an
    // unverified module, ask again as if we had no cache.
    if (cached && answer.upToDate && !answer.digestVerified) {
      answer = await this.#checkForModuleUpdate(null);
    }

    if (answer.module?.byteLength) {
      this.#module = await this.#prepareModule(new Uint8Array(answer.module));
      await this.#writeCache(this.#module.bytes);
    } else if (cached && answer.digestVerified) {
      this.#module = cached;
    } else {
      await lazy.ContentAnalysisWasmCache.remove();
      throw new Error("No DLP wasm module is available");
    }
  }

  // Ask the console for its current module, reporting aModule (if any).
  #checkForModuleUpdate(aModule) {
    return lazy.ConsoleClient.getDlpWasmModule(
      aModule?.version ?? UNKNOWN_VERSION,
      aModule && `sha256:${aModule.id}`
    );
  }

  // Load the cached module, to check that it loads and learn its version. It
  // isn't used until the console confirms it.
  async #loadCachedModule() {
    const bytes = await lazy.ContentAnalysisWasmCache.read();
    if (!bytes) {
      return null;
    }
    try {
      return await this.#prepareModule(bytes);
    } catch (e) {
      if (!(e instanceof ModuleLoadError)) {
        throw e;
      }
      // E.g. a module that this build's ABI no longer supports.
      console.warn("Discarding a cached DLP wasm module that fails to load", e);
      await lazy.ContentAnalysisWasmCache.remove();
      return null;
    }
  }

  async #writeCache(aBytes) {
    try {
      await lazy.ContentAnalysisWasmCache.write(aBytes);
    } catch (e) {
      console.warn("Could not cache the DLP wasm module", e);
    }
  }

  // Load aBytes into the module's process, both to check that it loads and to
  // learn its version.
  async #prepareModule(aBytes) {
    const module = { bytes: aBytes, id: await sha256Hex(aBytes) };
    const version = await this.#loadModule(await this.#getActor(), module);
    module.version = VERSION_REGEX.test(version) ? version : UNKNOWN_VERSION;
    return module;
  }

  // Load aModule in aActor's process. Returns the version the module reports,
  // or throws ModuleLoadError if the module is unusable.
  async #loadModule(aActor, aModule) {
    const { version, loadError } = await aActor.sendQuery("LoadModule", {
      id: aModule.id,
      moduleBytes: aModule.bytes,
    });
    if (loadError) {
      throw new ModuleLoadError(loadError);
    }
    return version;
  }

  async #getActor() {
    // We use the privilegedabout process for this because:
    // - it's essentially always running, so it won't add any overhead
    // - it has the ability to compile and run WASM
    const keepAlive = await ChromeUtils.ensureHeadlessContentProcess(
      lazy.E10SUtils.PRIVILEGEDABOUT_REMOTE_TYPE
    );
    if (!keepAlive?.domProcess?.canSend) {
      throw Components.Exception(
        "could not start a content process for the DLP wasm module",
        Cr.NS_ERROR_NOT_AVAILABLE
      );
    }
    return keepAlive.domProcess.getActor(ACTOR_NAME);
  }

  // Get the actor, first making sure the child has the current module loaded.
  // The module's bytes are only sent when the child doesn't already have this
  // module, e.g. on the first request to a new process.
  async #getAndInitializeActor() {
    await this.ensureModuleReady();
    const actor = await this.#getActor();
    if (await actor.sendQuery("NeedsModule", { id: this.#module.id })) {
      await this.#loadModule(actor, this.#module);
    }
    return actor;
  }
}

async function sha256Hex(aBytes) {
  return new Uint8Array(await crypto.subtle.digest("SHA-256", aBytes)).toHex();
}

// Convert the C++-supplied nsIContentAnalysisRule objects into plain,
// structured-cloneable objects to ship to the content process.
function toPlainRules(aRules) {
  return Array.from(aRules || [], rule => ({
    name: rule.name,
    operations: Array.from(rule.operations),
    domains: Array.from(rule.domains),
    contentPatterns: Array.from(rule.contentPatterns),
    ruleType: rule.verdict,
    message: rule.message,
  }));
}
