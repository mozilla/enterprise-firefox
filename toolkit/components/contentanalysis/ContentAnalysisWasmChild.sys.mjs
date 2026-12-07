/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at http://mozilla.org/MPL/2.0/. */

/**
 * Content-process half of the content-analysis WebAssembly runner. This actor
 * runs the module in a null-principal sandbox so that compiling it is permitted.
 */

const SANDBOX_SCRIPT =
  "moz-src:///toolkit/components/contentanalysis/content-analysis-wasm-sandbox.js";

/**
 * Compiles and runs the DLP module in a null-principal sandbox.
 */
export class ContentAnalysisWasmChild extends JSProcessActorChild {
  // The null-principal sandbox that hosts the compiled module, created lazily
  // and reused across requests.
  #sandbox = null;
  // ID (SHA-256 digest) of the module currently compiled in the sandbox, and
  // the version it reports, so we only recompile when the parent switches to
  // a different module.
  #loadedId = null;
  #loadedVersion = null;

  #ensureSandbox() {
    if (!this.#sandbox) {
      const principal = Services.scriptSecurityManager.createNullPrincipal({});
      const sandbox = Cu.Sandbox(principal, {
        wantGlobalProperties: ["TextEncoder", "TextDecoder"],
        sandboxName: "content-analysis-wasm",
      });
      Services.scriptloader.loadSubScript(SANDBOX_SCRIPT, sandbox);
      this.#sandbox = sandbox;
    }
    return this.#sandbox;
  }

  // The analyses received and not yet finished, including those still queued,
  // so that a "Cancel" message can stop them. Each is
  // { userActionId, canceled, readers }, where readers holds the stream readers
  // it is currently reading from.
  #analyses = new Set();

  // Settles when the most recently received analysis finishes. Each new
  // analysis waits on it and then replaces it with its own, so analyses run
  // one at a time rather than interleaving in the sandbox.
  #lastAnalysisDone = Promise.resolve();

  receiveMessage(message) {
    switch (message.name) {
      case "NeedsModule":
        return this.#loadedId !== message.data.id;
      case "LoadModule":
        return this.#loadModule(message.data);
      case "Analyze": {
        // Registered now rather than when its turn comes, so that it can be
        // canceled while it is queued.
        const analysis = {
          userActionId: message.data.userActionId,
          canceled: false,
          readers: new Set(),
        };
        this.#analyses.add(analysis);
        const result = this.#lastAnalysisDone
          .then(() => this.#analyze(analysis, message.data))
          .finally(() => this.#analyses.delete(analysis));
        this.#lastAnalysisDone = result.catch(() => {});
        return result;
      }
      case "Cancel":
        this.#cancel(message.data.userActionId);
        return undefined;
    }
    return undefined;
  }

  // Compile the module, unless it is already loaded. Returns { version } with
  // the version it reports (or null), or { loadError } if the module itself is
  // unusable, e.g. it doesn't compile or has another ABI, as opposed to an
  // error loading it.
  #loadModule({ id, moduleBytes }) {
    if (this.#loadedId === id) {
      return { version: this.#loadedVersion };
    }
    const sandbox = this.#ensureSandbox();
    const clonedBytes = Cu.cloneInto(moduleBytes, sandbox);
    this.#loadedId = null;
    let version;
    try {
      version = sandbox.loadModule(clonedBytes);
    } catch (e) {
      return { loadError: String(e) };
    }
    this.#loadedId = id;
    this.#loadedVersion = version;
    return { version };
  }

  async #analyze(analysis, { request, content, rules }) {
    throwIfCanceled(analysis);
    const sandbox = this.#ensureSandbox();
    try {
      sandbox.beginAnalyze(request.size, content ? content.size : 0);
      await this.#writeBlob(sandbox, analysis, "request", request);
      if (content) {
        await this.#writeBlob(sandbox, analysis, "content", content);
      }
      const responseBytes = sandbox.runAnalyze(
        Cu.cloneInto({ rules }, sandbox)
      );
      // Bulk-copy out of the sandbox compartment into a Uint8Array of our own,
      // which IPC structured-clones and C++ reads directly.
      return new Uint8Array(responseBytes);
    } finally {
      sandbox.finishAnalyze();
    }
  }

  // Stop every analysis for aUserActionId, which has been canceled or has timed
  // out: a queued one is skipped, and a running one stops reading its data, so
  // that it doesn't hold up the analyses queued behind it.
  #cancel(aUserActionId) {
    for (const analysis of this.#analyses) {
      if (analysis.userActionId === aUserActionId) {
        analysis.canceled = true;
        for (const reader of analysis.readers) {
          reader.cancel().catch(() => {});
        }
      }
    }
  }

  // Stream aBlob into the sandbox buffer aBufferName one chunk at a time, so
  // the data is never held in full outside the module's memory. For a file,
  // the blob's size is the file's size when the request was made; if the file
  // has since grown or shrunk, analyzing only part of it, or a buffer that is
  // partly unwritten, could miss content, so that is an error.
  async #writeBlob(sandbox, analysis, aBufferName, aBlob) {
    const size = aBlob.size;
    const reader = aBlob.stream().getReader();
    analysis.readers.add(reader);
    let offset = 0;
    try {
      while (true) {
        const { done, value } = await reader.read();
        throwIfCanceled(analysis);
        if (done) {
          break;
        }
        if (offset + value.length > size) {
          throw new Error(`DLP ${aBufferName} is larger than expected`);
        }
        sandbox.writeBytes(aBufferName, offset, Cu.cloneInto(value, sandbox));
        offset += value.length;
      }
      if (offset !== size) {
        throw new Error(`DLP ${aBufferName} is smaller than expected`);
      }
    } finally {
      analysis.readers.delete(reader);
      reader.cancel().catch(() => {});
    }
  }
}

function throwIfCanceled(aAnalysis) {
  if (aAnalysis.canceled) {
    throw new Error("DLP wasm analysis was canceled");
  }
}
