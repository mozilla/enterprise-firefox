/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at http://mozilla.org/MPL/2.0/. */

/**
 * On-disk cache of the DLP wasm module, so that it needn't be downloaded from
 * the console on every launch.
 *
 * Anyone who can write to the profile could replace the cached module, so a
 * cached module is never trusted by itself: ContentAnalysisWasmRunner only
 * uses it once the console has confirmed that its digest is that of the
 * module the console distributes.
 */

const CACHE_DIR_NAME = "content-analysis";
const CACHE_FILE_NAME = "dlp.wasm";

function getCachePath() {
  return PathUtils.join(
    PathUtils.localProfileDir,
    CACHE_DIR_NAME,
    CACHE_FILE_NAME
  );
}

export const ContentAnalysisWasmCache = {
  /**
   * @returns {Promise<Uint8Array|null>} The cached module, or null if there
   *   is none or it can't be read.
   */
  async read() {
    try {
      return await IOUtils.read(getCachePath());
    } catch (e) {
      if (!DOMException.isInstance(e) || e.name !== "NotFoundError") {
        console.warn("Could not read the cached DLP wasm module", e);
      }
      return null;
    }
  },

  /**
   * @param {Uint8Array} aBytes
   */
  async write(aBytes) {
    const path = getCachePath();
    await IOUtils.makeDirectory(PathUtils.parent(path));
    await IOUtils.write(path, aBytes, { tmpPath: `${path}.tmp` });
  },

  async remove() {
    try {
      await IOUtils.remove(getCachePath(), { ignoreAbsent: true });
    } catch (e) {
      console.warn("Could not remove the cached DLP wasm module", e);
    }
  },
};
