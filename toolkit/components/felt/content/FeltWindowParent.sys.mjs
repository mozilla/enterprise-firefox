/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at http://mozilla.org/MPL/2.0/. */

const lazy = {};

ChromeUtils.defineESModuleGetters(lazy, {
  ConsoleClient:
    "moz-src:///toolkit/components/enterprise/modules/ConsoleClient.sys.mjs",
  createEnterpriseLogger:
    "moz-src:///toolkit/components/enterprise/modules/EnterpriseCommon.sys.mjs",
});

ChromeUtils.defineLazyGetter(lazy, "log", () => {
  return lazy.createEnterpriseLogger("FeltWindowParent");
});

const FELT_WINDOW_URI = "chrome://felt/content/felt.xhtml";
const SSO_BROWSER_ID = "browser";
const START_FIREFOX_MESSAGE = "FeltChild:StartFirefox";

/**
 * @param {nsIPrincipal|null} principal
 * @returns {string} The kind of a non-content principal, for logging.
 */
function describePrincipalKind(principal) {
  if (!principal) {
    return "missing";
  }
  if (principal.isSystemPrincipal) {
    return "system";
  }
  if (principal.isNullPrincipal) {
    return "null";
  }
  if (principal.isExpandedPrincipal) {
    return "expanded";
  }
  return "unknown";
}

/**
 * Parent-side actor for the SSO callback page.
 *
 * Receives the one-time token from FeltWindowChild, checks the sender and
 * forwards it to FeltProcess.
 *
 * Also needed by the webProgress fallback in window.js: getActor() fails
 * without a registered parent class.
 */
export class FeltWindowParent extends JSWindowActorParent {
  async receiveMessage(message) {
    if (message.name !== START_FIREFOX_MESSAGE) {
      this.#rejectLoginSource(`unexpected message name "${message.name}"`);
      return;
    }

    const embedder = this.browsingContext.top.embedderElement;
    if (!(await this.#isFromConsoleInFeltBrowser(embedder))) {
      return;
    }

    // Only forward what login needs, content must not set isUnlock.
    const { one_time_token, user_id, email, posture } = message.data ?? {};
    if (typeof one_time_token !== "string" || !one_time_token) {
      // Never log the token itself.
      this.#rejectLoginSource(
        `missing one-time token (got ${typeof one_time_token}${
          typeof one_time_token === "string" ? ", empty" : ""
        })`
      );
      return;
    }

    const processActor =
      this.browsingContext.top.embedderWindowGlobal.domProcess.getActor(
        "FeltProcess"
      );
    await processActor.receiveMessage({
      name: START_FIREFOX_MESSAGE,
      data: { one_time_token, user_id, email, posture },
    });
  }

  /**
   * Log why the login message was rejected and surface the
   * "invalidLoginSource" error in the Felt window.
   *
   * @param {string} reason - Why the message was rejected, for the log only.
   */
  #rejectLoginSource(reason) {
    lazy.log.error(`Rejecting ${START_FIREFOX_MESSAGE}: ${reason}`);
    Services.cpmm.sendAsyncMessage("FeltParent:FirefoxLaunchFailure", {
      errorType: "invalidLoginSource",
    });
  }

  /**
   * Check the sender is the console, loaded in the Felt SSO browser.
   * Use the principal and not the document URI: the content process can lie
   * about the URI.
   *
   * @param {Element|null} embedder
   * @returns {Promise<boolean>}
   */
  async #isFromConsoleInFeltBrowser(embedder) {
    // Drop the query string, see Felt._openFeltWindow()
    const feltWindowURI = embedder?.ownerDocument?.documentURI.split(/[?#]/)[0];
    if (embedder?.id !== SSO_BROWSER_ID || feltWindowURI !== FELT_WINDOW_URI) {
      this.#rejectLoginSource(
        `not from the Felt SSO browser (embedder id "${embedder?.id}" in "${feltWindowURI}")`
      );
      return false;
    }

    const principal = this.manager.documentPrincipal;
    let consoleURI;
    try {
      consoleURI = Services.io.newURI(
        (await lazy.ConsoleClient.consoleBaseURI).href
      );
    } catch (e) {
      this.#rejectLoginSource(
        `no console URI to check the sender against: ${e}`
      );
      return false;
    }
    if (!principal?.isContentPrincipal) {
      this.#rejectLoginSource(
        `sender principal is not a content principal (${describePrincipalKind(principal)})`
      );
      return false;
    }
    if (!principal.isSameOrigin(consoleURI)) {
      this.#rejectLoginSource(
        `sender origin "${principal.origin}" is not the console origin "${consoleURI.prePath}"`
      );
      return false;
    }
    return true;
  }
}
