/* Any copyright is dedicated to the Public Domain.
 * http://creativecommons.org/publicdomain/zero/1.0/ */

"use strict";

const { ConsoleClient } = ChromeUtils.importESModule(
  "moz-src:///toolkit/components/enterprise/modules/ConsoleClient.sys.mjs"
);

// Name the wasm module has as a test support-file. This is a test double, not
// the real policy engine; its source is in ../wasm/, and ../wasm/regenerate.py
// rebuilds it after a change there.
const WASM_PATH = "content_analysis_wasm.wasm";

// The ContentAnalysisWasm process actor is normally registered at browser
// startup (via ActorManagerParent/DesktopActorRegistry), which does not run in
// xpcshell, so register it here.
try {
  ChromeUtils.registerProcessActor("ContentAnalysisWasm", {
    parent: {
      esModuleURI:
        "moz-src:///toolkit/components/contentanalysis/ContentAnalysisWasmParent.sys.mjs",
    },
    child: {
      esModuleURI:
        "moz-src:///toolkit/components/contentanalysis/ContentAnalysisWasmChild.sys.mjs",
    },
    remoteTypes: ["privilegedabout"],
  });
} catch (e) {
  if (e.name !== "NotSupportedError") {
    throw e;
  }
}

// Stub ConsoleClient's DLP wasm endpoints to serve the module bundled under
// WASM_PATH, standing in for the real console.
async function stubDlpWasmModule() {
  const moduleBytes = await IOUtils.read(do_get_file(WASM_PATH).path);

  const originalGetDlpWasmModule = ConsoleClient.getDlpWasmModule;
  const restore = () => {
    ConsoleClient.getDlpWasmModule = originalGetDlpWasmModule;
  };
  registerCleanupFunction(restore);
  ConsoleClient.getDlpWasmModule = async () => ({
    module: moduleBytes.buffer,
    upToDate: false,
    digestVerified: false,
  });
}
