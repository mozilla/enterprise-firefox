/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at http://mozilla.org/MPL/2.0/. */

const lazy = {};

const FELT_REFRESH_TIMEOUT = 60000;
const FELT_UNRESPONSIVE_PROBE_TIMEOUT_MS = 5000;

// Bound a single console request so a stalled server can't wedge the poller.
const XHR_TIMEOUT_MS = 60000;

// The login flow this client speaks, reported on the SSO login URL: a callback
// carrying a one-time token that the token endpoint redeems with the posture.
const SSO_LOGIN_VERSION = "v2";

ChromeUtils.defineESModuleGetters(lazy, {
  ConsoleConnectionGuard:
    "moz-src:///toolkit/components/enterprise/modules/ConsoleConnectionGuard.sys.mjs",
  EnterpriseCommon:
    "moz-src:///toolkit/components/enterprise/modules/EnterpriseCommon.sys.mjs",
  createEnterpriseLogger:
    "moz-src:///toolkit/components/enterprise/modules/EnterpriseCommon.sys.mjs",
  FeltStorage: "moz-src:///toolkit/components/felt/FeltStorage.sys.mjs",
  ForcedQuitHandler:
    "moz-src:///toolkit/components/enterprise/modules/ForcedQuitHandler.sys.mjs",
  setTimeout: "resource://gre/modules/Timer.sys.mjs",
  clearTimeout: "resource://gre/modules/Timer.sys.mjs",
});

ChromeUtils.defineLazyGetter(lazy, "log", () => {
  return lazy.createEnterpriseLogger("ConsoleClient");
});

/**
 * Remote enterprise console preference
 */
export const CONSOLE_ADDRESS_PREF = "enterprise.console.address";

/**
 * Placeholder value the pref holds on generic (non-repacked) builds, where
 * the AutoConfig file does not bake in a real console address. The actual
 * address then comes from the MOZ_ENTERPRISE_CONSOLE_URL environment
 * variable or from felt.json, filled in by the pre-profile console setup
 * dialog. Keep in sync with CONSOLE_ADDRESS_PLACEHOLDER in the
 * enterprise-console crate (toolkit/components/enterprise/rust), which holds
 * this resolution logic for the native consumers; resolveConsoleAddress below
 * mirrors it in JS.
 */
export const CONSOLE_ADDRESS_PLACEHOLDER = "FIREFOX_ENTERPRISE_GENERIC";

async function resolveConsoleAddress(prefValue) {
  if (prefValue !== CONSOLE_ADDRESS_PLACEHOLDER) {
    return prefValue;
  }
  const envUrl = Services.env.get("MOZ_ENTERPRISE_CONSOLE_URL");
  if (envUrl) {
    return envUrl;
  }
  await lazy.FeltStorage.init();
  const storedUrl = lazy.FeltStorage.getConsoleAddress();
  if (!storedUrl) {
    throw new Error(
      "Console address is the generic placeholder and no stored address exists"
    );
  }
  return storedUrl;
}

/**
 * Error logged when user needs to reauthenticate to obtain new token data
 */
class ReauthRequiredError extends Error {
  /**
   * @param {string} [message="Reauthentication required"]
   * @param {"MISSING_REFRESH_TOKEN"|"INVALID_REFRESH_TOKEN"|"UNKNOWN"} [reason="UNKNOWN"]
   * @param {{status?: number|null, cause?: any}} [options]
   */
  constructor(
    message = "Reauthentication required",
    reason = "UNKNOWN",
    options = { status: null, cause: null }
  ) {
    if (options.cause) {
      super(message, options.cause);
    } else {
      super(message);
    }
    this.name = "ReauthRequiredError";
    this.code = "REAUTH_REQUIRED";
    this.reason = reason;
    if (options.status) {
      this.status = options.status;
    }
  }
}

/**
 * Client taking care of the communication with the enterprise console.
 */
export const ConsoleClient = {
  /**
   * Whether a request failed to reach the console, as opposed to the console
   * rejecting it.
   *
   * @param {Error} error
   * @returns {boolean}
   */
  isTransportError(error) {
    return (
      error instanceof TypeError &&
      ["ConsoleClientXHRError", "NS_ERROR_NET_TIMEOUT"].includes(error.message)
    );
  },

  _refreshRequest: null,
  // Set while FELT owes the browser a refresh result, which can outlive the
  // request that asked for it.
  _refreshInFlight: false,
  _refreshShuttingDown: false,
  _consoleUriReadyPromise: null,

  /**
   * This promise guards agains multiple refresh operations on the console/FELT side, similar
   * to what happens on the browser side (`_refreshRequest`).
   *
   * Concurrent refresh operations are all answered by returning the ongoing promise rather
   * than starting a new refresh process.
   */
  _feltRefreshPromise: null,
  _feltRefreshGeneration: 0,
  _feltRefreshAbortController: null,

  /**
   * Base URL of the remote enterprise console
   *
   * @throws {Error}
   * @returns {Promise<URL>}
   */
  get consoleBaseURI() {
    if (!this._consoleUriReadyPromise) {
      this._consoleUriReadyPromise = new Promise((resolve, reject) => {
        try {
          const consoleURI = Services.prefs.getStringPref(CONSOLE_ADDRESS_PREF);
          resolve(resolveConsoleAddress(consoleURI));
        } catch (e) {
          lazy.log.warn(`Missing console URI. Waiting on pref change.`);
          const consolePrefObserver = {
            observe(_, topic) {
              switch (topic) {
                case "nsPref:changed":
                  Services.prefs.removeObserver(
                    CONSOLE_ADDRESS_PREF,
                    consolePrefObserver
                  );
                  lazy.log.warn(`Missing console URI. Pref changed, checking.`);
                  try {
                    const consoleURI =
                      Services.prefs.getStringPref(CONSOLE_ADDRESS_PREF);
                    resolve(resolveConsoleAddress(consoleURI));
                  } catch (ex) {
                    lazy.log.error(
                      `Critical misconfiguration: Missing console URI`
                    );
                    reject(ex);
                  }
                  break;
              }
            },
          };
          Services.prefs.addObserver(CONSOLE_ADDRESS_PREF, consolePrefObserver);
        }
      });
      // A failure (e.g. felt.json unreadable at that instant) must not be
      // cached for the rest of the session: clear the slot so the next
      // access retries the resolution. Callers still see the rejection.
      this._consoleUriReadyPromise.catch(e => {
        lazy.log.error("Failed to resolve the console address", e);
        this._consoleUriReadyPromise = null;
      });
    }
    return this._consoleUriReadyPromise.then(url => new URL(url));
  },

  /**
   * Paths to API endpoints of the remote enterprise console
   */
  get _paths() {
    // Strip off any trailing "a1", etc.
    let majorMinorPatchVersion = Services.appinfo.version.replace(
      /[a-zA-Z].*$/,
      ""
    );
    return {
      SSO: "/sso/login",
      SIGNOUT: "/sso/logout",
      SSO_CALLBACK: "/sso/callback",
      CONFIG: "/api/browser/config",
      REMOTE_POLICIES: "/api/browser/policies",
      KEY: "/api/browser/key",
      TOKEN: "/api/browser/sso/token",
      WHOAMI: "/api/browser/whoami",
      FXACCOUNT: "/api/browser/account",
      DLP_WASM: `/api/browser/content-analysis-wasm/update/${majorMinorPatchVersion}/${Services.appinfo.appBuildID}`,
    };
  },

  /**
   * Constructs an absolute URL for a console API path.
   *
   * @param {string} path
   * @returns {string} Absolute URL string.
   */
  async constructURI(path) {
    const url = await this.consoleBaseURI;
    url.pathname = path;
    return url.href;
  },

  /**
   * Checks that the configured console is reachable.
   * Any HTTP response means the host is reachable; only network-level failures
   * reject, in the shape FeltErrorReport.handleXhrError expects.
   *
   * @param {object} [options]
   * @param {number} [options.timeoutMs] Request timeout in milliseconds.
   * @param {AbortSignal} [options.signal] Cancels the request.
   * @throws {TypeError} On a network-level failure.
   * @returns {Promise<void>}
   */
  async probeConsoleReachable({ timeoutMs, signal } = {}) {
    const url = await this.constructURI("");
    await this._xhrFetch(url, {
      method: "GET",
      timeoutMs,
      signal,
      bypassCache: true,
    });
  },

  /**
   * Constructs the SSO login URL for the provided email.
   *
   * Identifies the user, the device, and the login flow this client speaks, which
   * selects the callback and the token grant the console answers with. It names no
   * platform: the client selects its own list out of the posture configuration
   * (see EdrAgents in DevicePosture.sys.mjs).
   *
   * @param {string} email - Email address to prefill for SSO initiation.
   * @returns {Promise<nsIURI>}
   */
  async constructSsoLoginURI(email) {
    const deviceId = lazy.FeltStorage.getDeviceId();
    const url = await this.consoleBaseURI;
    url.pathname = this._paths.SSO;
    url.searchParams.set("target", "browser");
    url.searchParams.set("email", email);
    url.searchParams.set("deviceId", deviceId);
    url.searchParams.set("version", SSO_LOGIN_VERSION);
    // Consumer expects uri as nsIURI
    const uri = Services.io.newURI(url.href);
    return uri;
  },

  /**
   * Redeems the SSO one-time-token for the session tokens, reporting the device
   * posture in the same request: the console mints no session without a posture to
   * record against it, so this is the one call that starts a session.
   *
   * @param {string} oneTimeToken
   * @param {DevicePosture|null} posture
   * @returns {Promise<{access_token, refresh_token, expires_in}>}
   * @throws {Error}
   */
  async redeemOneTimeToken(oneTimeToken, posture) {
    const url = await this.constructURI(this._paths.TOKEN);
    const res = await this._xhrFetch(url, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
      },
      body: JSON.stringify({
        grant_type: "one_time_token",
        one_time_token: oneTimeToken,
        posture,
      }),
    });

    if (res.ok) {
      return res.json();
    }

    // The status tells a console that refused the request (4xx, e.g. a posture it
    // will not accept) from one that could not answer.
    const text = await res.text().catch(() => "");
    const e = new Error(
      `One-time-token redemption failed (${res.status}): ${text}`
    );
    e.status = res.status;
    throw e;
  },

  /**
   * SSO callback uri that we match to create Felt actors on
   *
   * @returns {string}
   */
  get ssoCallbackUriMatchPattern() {
    // This should be: await this.consoleBaseURI but the method being a getter
    // it cannot be marked "async", and thus cannot have "await" in its body.
    return this.consoleBaseURI.then(url => {
      url.pathname = this._paths.SSO_CALLBACK;

      // Dropping the port is required here because the matcher being used by
      // JSActors code relies on WebExtensions MatchPattern
      // https://searchfox.org/firefox-main/source/toolkit/components/extensions/MatchPattern.cpp#370-384
      // The match pattern should then NOT use any port otherwise matching would
      // not happen.
      url.port = "";
      return url.href + "?*";
    });
  },

  /**
   * Fetches configurations for Firefox
   *
   * @returns {Promise<object>}
   */
  async getFirefoxConfigs() {
    return this._get(this._paths.CONFIG);
  },

  /**
   * Fetches remote enterprise policies.
   *
   * A plain authenticated GET; posture is reported on the same cadence by the
   * Felt posture monitor, not here.
   *
   * @returns {Promise<{policies: Record<string, any>}>}
   */
  async getRemotePolicies() {
    return this._get(this._paths.REMOTE_POLICIES);
  },

  /**
   * Fetch the account data used for fxa and sync.
   *
   * @returns {Promise<object>}
   */
  async getFxAccountData() {
    const deviceId = Services.prefs.getStringPref(
      lazy.EnterpriseCommon.ENTERPRISE_DEVICE_ID_PREF,
      ""
    );
    const body = {};
    if (deviceId !== "") {
      body.device_id = deviceId;
    }
    return this._post(this._paths.FXACCOUNT, body);
  },

  /**
   * Fetch-like wrapper that exposes detailed network errors.
   * Uses XMLHttpRequest internally to access channel.status on error,
   * which native fetch() does not expose.
   *
   * Limitations compared to native fetch():
   * - Response object only has: ok, status, json(), text(), arrayBuffer()
   * - Missing: statusText, headers, url, redirected, clone(), blob(),
   *   formData()
   * - json()/text() can be called multiple times (no body consumption)
   *
   * If the passed in responseType is "arraybuffer", then calling json() or text()
   * will throw an exception.
   *
   * @param {string} url - The URL to fetch
   * @param {object} options - Fetch-like options
   * @param {string} [options.method="GET"] - HTTP method
   * @param {object} [options.headers={}] - Request headers
   * @param {string|null} [options.body=null] - Request body
   * @param {""|"arraybuffer"} [options.responseType=""] - XHR response type -
   *   use "arraybuffer" for binary responses and "" for text responses.
   * @param {number} [options.timeoutMs] Request timeout in milliseconds.
   * @param {AbortSignal|null} [options.signal] Cancels the request.
   * @param {boolean} [options.bypassCache=false] Requires a network response.
   * @returns {Promise<{ok: boolean, status: number, json: Function, text: Function, arrayBuffer: Function}>}
   */
  _xhrFetch(
    url,
    {
      method = "GET",
      headers = {},
      body = null,
      responseType = "",
      timeoutMs = XHR_TIMEOUT_MS,
      signal = null,
      bypassCache = false,
    } = {}
  ) {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open(method, url, true);
      if (bypassCache) {
        xhr.channel.loadFlags |= Ci.nsIRequest.LOAD_BYPASS_CACHE;
      }
      xhr.timeout = timeoutMs;
      xhr.responseType = responseType;

      if (signal?.aborted) {
        reject(new DOMException("Request cancelled", "AbortError"));
        return;
      }
      const onAbort = () => xhr.abort();
      signal?.addEventListener("abort", onAbort, { once: true });
      const finish = () => signal?.removeEventListener("abort", onAbort);

      // Handle both plain objects and Headers instances
      const headerEntries = Headers.isInstance(headers)
        ? headers.entries()
        : Object.entries(headers);
      for (const [key, value] of headerEntries) {
        xhr.setRequestHeader(key, value);
      }

      xhr.onload = () => {
        finish();
        // Cache hits alone do not prove the console is reachable.
        if (
          xhr.channel instanceof Ci.nsICacheInfoChannel &&
          [
            Ci.nsICacheInfoChannel.kCacheMissed,
            Ci.nsICacheInfoChannel.kCacheMissedViaReval,
            Ci.nsICacheInfoChannel.kCacheHitViaReval,
          ].includes(xhr.channel.getCacheDisposition())
        ) {
          lazy.ConsoleConnectionGuard.recordReachable();
        }
        const response = {
          ok: xhr.status >= 200 && xhr.status < 300,
          status: xhr.status,
          json() {
            try {
              return Promise.resolve(JSON.parse(xhr.responseText));
            } catch (e) {
              return Promise.reject(e);
            }
          },
          text: () => Promise.resolve(xhr.responseText),
          arrayBuffer: () => Promise.resolve(xhr.response),
          getResponseHeader: name => xhr.getResponseHeader(name),
        };
        resolve(response);
      };

      xhr.onerror = () => {
        finish();
        lazy.ConsoleConnectionGuard.recordUnreachable();
        const channelStatus = xhr.channel?.status ?? null;
        reject(
          new TypeError("ConsoleClientXHRError", {
            cause: { hostname: new URL(url).host, channelStatus },
          })
        );
      };

      xhr.ontimeout = () => {
        finish();
        lazy.ConsoleConnectionGuard.recordUnreachable();
        reject(new TypeError("NS_ERROR_NET_TIMEOUT"));
      };

      xhr.onabort = () => {
        finish();
        if (signal?.aborted) {
          reject(new DOMException("Request cancelled", "AbortError"));
          return;
        }
        reject(new TypeError("NS_BINDING_ABORTED"));
      };

      xhr.send(body);
    });
  },

  /**
   * Fetches user information from the current session.
   *
   * @returns {Promise<object>}
   */
  async getLoggedInUserInfo() {
    return this._get(this._paths.WHOAMI);
  },

  /**
   * Retrieves primary secret used for enterprise storage encryption.
   *
   * @returns {Promise<Record<string, any>>}
   */
  async getPrimarySecret() {
    return this._get(this._paths.KEY);
  },

  /**
   * Asks the console for the DLP wasm module it currently distributes.
   *
   * @param {string} [aCurrentVersion] - "MAJOR.MINOR.PATCH" of the module we
   *   already have, or "0.0.0" if none.
   * @param {string|null} [aDigest] - "sha256:<hex>" of the module we already
   *   have, for the console to check it against its own.
   * @returns {Promise<{module: ArrayBuffer|null, upToDate: boolean,
   *   digestVerified: boolean}>} module is the console's module when ours
   *   isn't it; upToDate is whether ours is; digestVerified is whether
   *   the console found that from aDigest. Older consoles ignore aDigest, so
   *   they only set upToDate, from aCurrentVersion. All are unset when the
   *   console has no module for us.
   */
  async getDlpWasmModule(aCurrentVersion = "0.0.0", aDigest = null) {
    const res = await this._authenticatedFetch(
      `${this._paths.DLP_WASM}/${encodeURIComponent(aCurrentVersion)}`,
      {
        responseType: "arraybuffer",
        query: aDigest ? { digest: aDigest } : null,
      }
    );
    switch (res.status) {
      case 200:
        return {
          module: await res.arrayBuffer(),
          upToDate: false,
          digestVerified: false,
        };
      case 204:
        return {
          module: null,
          upToDate: true,
          digestVerified:
            !!aDigest &&
            res.getResponseHeader("X-Content-Analysis-Digest-Verified") === "1",
        };
      case 404:
        return { module: null, upToDate: false, digestVerified: false };
    }
    throw new Error(`Fetch GET DLP wasm module failed (${res.status})`);
  },

  /**
   * Ensures that we have a valid session and performs an authenticated fetch against
   * a registered console endpoint. If we get a 401 or 403 refresh and retry once.
   *
   * @param {string} path - Console API to request
   * @param {"GET"|"POST"} method - Console API method to use
   * @param {{ jsonBody?: object }} [options]
   * @throws {Error}
   * @returns {Promise<any>} Parsed JSON response body.
   */
  async _fetch(path, method, { jsonBody = null } = {}) {
    if (method !== "GET" && method !== "POST") {
      throw new TypeError(
        `Invalid method: ${method}. Expected "GET" or "POST".`
      );
    }

    const headers = new Headers({});
    headers.set("Accept", "application/json");
    if (jsonBody !== null) {
      headers.set("Content-Type", "application/json");
    }

    const res = await this._authenticatedFetch(path, {
      method,
      headers,
      body: jsonBody === null ? undefined : JSON.stringify(jsonBody),
    });

    if (res.ok) {
      return await res.json();
    }

    const text = await res.text().catch(() => "");
    throw new Error(`Fetch ${method} ${path} failed (${res.status}): ${text}`);
  },

  /**
   * Ensures that we have a valid session and performs an authenticated
   * _xhrFetch against a registered console endpoint. If we get a 401 or 403
   * refresh and retry once.
   *
   * @param {string} path - Console API to request
   * @param {object} [options] - _xhrFetch options, plus:
   * @param {Record<string, string>|null} [options.query] - Query parameters
   * @param {boolean} [options._didRefresh]
   * @returns {Promise<object>} The _xhrFetch response, whatever its status.
   */
  async _authenticatedFetch(
    path,
    { query = null, _didRefresh = false, ...options } = {}
  ) {
    const headers = new Headers(options.headers ?? {});
    const accessToken = await this.getAccessToken();
    headers.set("Authorization", `Bearer ${accessToken}`);

    const url = new URL(await this.constructURI(path));
    for (const [name, value] of Object.entries(query ?? {})) {
      url.searchParams.set(name, value);
    }
    const res = await this._xhrFetch(url.href, { ...options, headers });

    if ((res.status === 403 || res.status === 401) && !_didRefresh) {
      await this._refreshSession();
      return this._authenticatedFetch(path, {
        ...options,
        query,
        _didRefresh: true,
      });
    }

    return res;
  },

  /**
   * Initiates a GET request against a registered console endpoint.
   *
   * @param {string} path - Console API to request
   *
   * @throws {Error}
   *
   * @returns {Promise<any>} Promise which resolves to a parsed JSON response body.
   */
  async _get(path) {
    return this._fetch(path, "GET");
  },

  /**
   * Initiates a POST request against a registered console endpoint.
   *
   * @param {string} path - Console API to request
   * @param {object} jsonBody - JSON body
   *
   * @throws {Error}
   *
   * @returns {Promise<any>} Promise which resolves to a parsed JSON response body.
   */
  async _post(path, jsonBody = null) {
    return this._fetch(path, "POST", { jsonBody });
  },

  /**
   * Ensures a non-expired access token is available, refreshing if it's expiring soon.
   *
   * @returns {Promise<string>}
   * @throws {Error}
   */
  async getAccessToken() {
    let accessToken = Services.felt.getAccessTokenIfValid();
    if (Services.felt.isFeltBrowser() && !accessToken) {
      await this._refreshSession();
      accessToken = Services.felt.getAccessTokenIfValid();
    }
    if (!accessToken) {
      // If we are in a Felt-managed Firefox at this point, Felt failed to
      // shut us down correctly after an unsuccessful token refresh.
      // If we are in Felt at this point, the authentication flow has
      // completed, but we do not have a valid token.
      // Either case should not happen normally, so throw an error.
      if (Services.felt.isFeltBrowser()) {
        throw new Error(
          "Firefox does not have a valid token, waiting for Felt to shut us down."
        );
      } else {
        throw new Error(
          "Felt authentication flow has completed, but no valid token is available."
        );
      }
    }
    return accessToken;
  },

  /**
   * Refreshes the session using a refresh token, storing the rotated tokens.
   * Serializes concurrent refreshes via an internal promise.
   * This should only be called from the Felt context.
   *
   * @param {object} [options]
   * @param {DevicePosture|null} [options.posture=null] - Device posture to report
   *   with the refresh, for the console to record.
   * @throws {ReauthRequiredError | Error} If unable to refresh session
   * @returns {Promise<{ access_token, refresh_token, expires_at, posture,
   *   postureSubmitted }>} posture is the refreshed posture configuration (may be
   *   undefined); postureSubmitted is false when this call joined an in-flight
   *   refresh that did not carry the supplied posture.
   */
  async refreshTokens({ posture = null } = {}) {
    // Assert we are in Felt context
    if (!Services.felt.isFeltUI()) {
      throw new Error(
        "refreshTokens(): Called from Browser context, which is not allowed."
      );
    }

    // An in-flight refresh may not have carried this caller's posture, so it
    // reports postureSubmitted=false and the next monitor tick retries.
    if (this._feltRefreshPromise) {
      return this._feltRefreshPromise.then(result => ({
        ...result,
        postureSubmitted: false,
      }));
    }

    // At this point, we are in the Felt UI context and no
    // felt refresh promise exists, so do the actual refresh.
    const generation = this._feltRefreshGeneration;
    const controller = new AbortController();
    this._feltRefreshAbortController = controller;
    const refreshPromise = (async () => {
      const refreshToken = Services.felt.getRefreshToken();
      if (!refreshToken) {
        const e = new ReauthRequiredError(
          "No refresh token available",
          "MISSING_REFRESH_TOKEN"
        );
        lazy.log.error(e);
        throw e;
      }

      const url = await this.constructURI(this._paths.TOKEN);
      if (generation !== this._feltRefreshGeneration) {
        throw new DOMException("Refresh cancelled", "AbortError");
      }
      const body = {
        grant_type: "refresh_token",
        refresh_token: refreshToken,
      };
      if (posture) {
        body.posture = posture;
      }
      // We let any errors that are thrown here bubble up, these should
      // be lower level network errors, i.e. nothing on the HTTP level.
      const res = await this._xhrFetch(url, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json",
        },
        body: JSON.stringify(body),
        signal: controller.signal,
      });
      if (generation !== this._feltRefreshGeneration) {
        throw new DOMException("Refresh cancelled", "AbortError");
      }

      // These are concrete HTTP errors that should trigger
      // a full-blown re-authentication.
      if (res.status === 401 || res.status === 403) {
        throw new ReauthRequiredError(
          "Invalid refresh token",
          "INVALID_REFRESH_TOKEN",
          { status: res.status }
        );
      }

      // Throw an error if the response is not ok (i.e. not a 20x status code),
      // and also neither a 401 or a 403 error (handled above).
      if (!res.ok) {
        const text = await res.text().catch(() => "");
        throw new Error(`Token refresh failed: ${text}, Status: ${res.status}`);
      }

      const {
        access_token,
        refresh_token,
        expires_in,
        posture: postureConfig,
      } = await res.json();
      if (generation !== this._feltRefreshGeneration) {
        throw new DOMException("Refresh cancelled", "AbortError");
      }
      const expires_at = Math.floor(Date.now() / 1000) + Number(expires_in);
      // Store the rotated tokens here rather than in the callers: this runs
      // before the guard below clears, so a refresh starting as this one
      // completes cannot read the refresh token this call just spent.
      Services.felt.setTokens(access_token, refresh_token, expires_at);
      return {
        access_token,
        refresh_token,
        expires_at,
        posture: postureConfig,
        postureSubmitted: !!posture,
      };
    })().finally(() => {
      if (this._feltRefreshPromise === refreshPromise) {
        this._feltRefreshPromise = null;
      }
      if (this._feltRefreshAbortController === controller) {
        this._feltRefreshAbortController = null;
      }
    });
    this._feltRefreshPromise = refreshPromise;
    return refreshPromise;
  },

  /**
   * Aborts the in-flight FELT token refresh, so its response can no longer
   * commit tokens. Call once the session that requested it is over.
   */
  cancelPendingRefresh() {
    this._feltRefreshGeneration += 1;
    this._feltRefreshAbortController?.abort();
    this._feltRefreshPromise = null;
    this._feltRefreshAbortController = null;
  },

  /**
   * Signs the server session out with an explicit access token, for when the
   * stored tokens may already be cleared.
   *
   * @param {string} accessToken
   * @param {number} timeoutMs - How long to wait for the console.
   * @returns {Promise<void>}
   * @throws {Error} If the console rejects the signout.
   */
  async performServerSignoutWithToken(accessToken, timeoutMs) {
    const url = await this.constructURI(this._paths.SIGNOUT);
    const response = await this._xhrFetch(url, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${accessToken}`,
        Accept: "application/json",
      },
      timeoutMs,
    });
    if (!response.ok) {
      throw new Error(`Server signout failed (${response.status})`);
    }
  },

  /**
   * Refreshes the session by asking FELT to fetch an updated token.
   * Serializes concurrent refresh calls via an internal promise.
   * This should only be called from the browser context.
   *
   * @returns {Promise<void>}
   */
  async _refreshSession() {
    // Assert we are in the browser. Currently, there is no use case for
    // Felt to trigger a session refresh by itself.
    if (!Services.felt.isFeltBrowser()) {
      throw new Error(
        "_refreshSession: called from non-Browser context, which is not allowed."
      );
    }

    if (this._refreshShuttingDown) {
      throw new DOMException("Browser shutting down", "AbortError");
    }
    if (this._refreshRequest) {
      return this._refreshRequest.promise;
    }

    const request = {
      ...Promise.withResolvers(),
      networkLossEnforced: lazy.ConsoleConnectionGuard.isEnabled,
      timer: null,
    };
    this._refreshRequest = request;
    request.timer = lazy.setTimeout(
      () => this._onBrowserRefreshTimeout(request),
      FELT_REFRESH_TIMEOUT
    );
    // A second request would let FELT's late result for the first settle it,
    // so wait for the result already owed instead.
    if (!this._refreshInFlight) {
      this._refreshInFlight = true;
      try {
        Services.felt.refreshTokens(request.networkLossEnforced);
      } catch (error) {
        this._refreshInFlight = false;
        // Left to the timeout, which signs out if FELT stays unreachable.
        lazy.log.error(`Unable to ask FELT for a token refresh: ${error}`);
      }
    }
    return request.promise;
  },

  /**
   * Fails the browser's refresh if FELT has not answered it in time, signing
   * out and quitting. Under the NetworkLoss policy, the timeout instead counts
   * as the console being unreachable unless the console answers the browser,
   * which shows FELT itself is unresponsive.
   *
   * @param {object} request - The refresh request that timed out.
   * @returns {Promise<void>}
   */
  async _onBrowserRefreshTimeout(request) {
    if (this._refreshRequest !== request) {
      return;
    }
    // The policy can change while the request is in flight.
    if (lazy.ConsoleConnectionGuard.isEnabled) {
      // On a network that stalls requests, FELT's own console request can
      // outlast this wait, so only a console that answers rules that out.
      try {
        await this.probeConsoleReachable({
          timeoutMs: FELT_UNRESPONSIVE_PROBE_TIMEOUT_MS,
        });
      } catch (error) {
        if (this.isTransportError(error)) {
          this._finishBrowserRefresh(
            request,
            new TypeError("NS_ERROR_NET_TIMEOUT")
          );
          return;
        }
        lazy.log.error(`Console reachability probe failed: ${error}`);
      }
      if (this._refreshRequest !== request) {
        return;
      }
    }
    try {
      Services.felt.performSignout();
    } catch (e) {
      lazy.log.error(`Unable to sign out after FELT did not respond: ${e}`);
    }
    lazy.ForcedQuitHandler.quitIgnoringCanClose();
    this._finishBrowserRefresh(
      request,
      new Error("_refreshSession: Felt failed to respond to re-auth in time.")
    );
  },

  /**
   * Settles the browser's pending refresh request. Ignores stale requests.
   *
   * @param {object} request - The refresh request to settle.
   * @param {Error} [error] - Why the refresh failed, if it did.
   */
  _finishBrowserRefresh(request, error = null) {
    if (!request || this._refreshRequest !== request) {
      return;
    }
    lazy.clearTimeout(request.timer);
    this._refreshRequest = null;
    if (!error) {
      request.resolve();
      return;
    }
    request.reject(error);
  },

  /**
   * Performs a server-side signout POST request.
   * This is to be called only from the Felt side.
   *
   * @returns {Promise<any>}
   */
  async performServerSignout() {
    return this._post(this._paths.SIGNOUT);
  },

  /**
   * Register shutdown observer to clean up the client.
   */
  init() {
    Services.prefs.addObserver(CONSOLE_ADDRESS_PREF, this);

    if (Services.felt.isFeltBrowser()) {
      Services.obs.addObserver(this, "xpcom-shutdown");
      Services.obs.addObserver(this, "felt-firefox-access-token-refreshed");
      Services.obs.addObserver(this, "felt-firefox-token-refresh-result");
      Services.obs.addObserver(this, "felt-firefox-shutdown");

      // FELT can disconnect before this observer is added, while startup runs
      // queued events (e.g. the primary password prompt), so check here too.
      if (Services.felt.isManagedAppDisconnectedFromFelt()) {
        lazy.log.error("FELT IPC connection already lost, shutting down");
        lazy.ForcedQuitHandler.quitIgnoringCanClose();
      }

      // Seed the crash reporter with any token already available at startup.
      this._syncCrashReporterAuthToken();
    }
    return this;
  },

  /**
   * Hand the current access token to the crash reporter so it can authenticate
   * crash report and crash ping uploads with the console.
   * Called on every token update in the browser process.
   */
  _syncCrashReporterAuthToken() {
    try {
      Services.appinfo.setAuthToken(
        Services.felt.getAccessTokenIfValid() || ""
      );
    } catch (e) {
      lazy.log.warn("Failed to sync crash reporter auth token", e);
    }
  },

  observe(_, topic, data) {
    switch (topic) {
      case "xpcom-shutdown": {
        this._refreshShuttingDown = true;
        Services.obs.removeObserver(this, "xpcom-shutdown");
        Services.prefs.removeObserver(CONSOLE_ADDRESS_PREF, this);
        Services.obs.removeObserver(
          this,
          "felt-firefox-access-token-refreshed"
        );
        Services.obs.removeObserver(this, "felt-firefox-shutdown");
        Services.obs.removeObserver(this, "felt-firefox-token-refresh-result");
        this._finishBrowserRefresh(
          this._refreshRequest,
          new DOMException("Browser shutting down", "AbortError")
        );
        break;
      }
      case "felt-firefox-shutdown": {
        this._refreshShuttingDown = true;
        this._finishBrowserRefresh(
          this._refreshRequest,
          new DOMException("Browser shutting down", "AbortError")
        );
        lazy.ForcedQuitHandler.quitIgnoringCanClose();
        break;
      }
      case "felt-firefox-token-refresh-result": {
        // The FELT client thread has already stored a successful result's
        // token, even one for a request this process has given up on.
        this._refreshInFlight = false;
        const { error } = JSON.parse(data);
        const failure = error ? new TypeError(error) : null;
        if (!failure) {
          this._syncCrashReporterAuthToken();
        } else if (this.isTransportError(failure)) {
          // Once the access token expires, the browser's console requests all
          // wait on this refresh, so it is the only sign of an outage.
          lazy.ConsoleConnectionGuard.recordUnreachable();
        }
        this._finishBrowserRefresh(this._refreshRequest, failure);
        break;
      }
      case "felt-firefox-access-token-refreshed": {
        this._syncCrashReporterAuthToken();
        break;
      }
      case "nsPref:changed": {
        // Console pref was changed, make sure new callers gets a new promise
        this._consoleUriReadyPromise = null;
        break;
      }
    }
  },
}.init();
