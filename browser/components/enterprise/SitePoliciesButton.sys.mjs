/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at http://mozilla.org/MPL/2.0/. */

const lazy = {};

ChromeUtils.defineESModuleGetters(lazy, {
  createEnterpriseLogger:
    "moz-src:///toolkit/components/enterprise/modules/EnterpriseCommon.sys.mjs",
});

ChromeUtils.defineLazyGetter(lazy, "log", () => {
  return lazy.createEnterpriseLogger("SitePoliciesButton");
});

const BUTTON_ID = "lockdown-mode-button";
const PANEL_ID = "panelUI-lockdown-mode";
const DETAILS_FOOTER_ID = "lockdown-mode-details-footer";
const DETAILS_BUTTON_ID = "lockdown-mode-details-button";
const DETAILS_COUNT_ID = "lockdown-mode-details-count";
const DETAILS_PANEL_ID = "panelUI-lockdown-mode-details";
const DETAILS_LIST_ID = "lockdown-mode-details-list";
const POLICY_UPDATES_TOPIC = "EnterprisePolicies:PolicyUpdatesApplied";

/**
 * What the SitePolicies enforcement code looks at for a page.
 *
 * @typedef {object} PageInfo
 * @property {nsIURI|null} siteURI - The site origin of the page's principal,
 *   which JIT and HTTPS-Only enforcement check. Null for non-content pages.
 * @property {nsIURI} documentURI - The document URI, which service worker and
 *   container enforcement check.
 * @property {number} userContextId - The container the page is loaded in.
 */

/**
 * Whether the URI is one that service worker and container enforcement apply
 * to.
 *
 * @param {nsIURI} uri
 * @returns {boolean}
 */
function isHttpURI(uri) {
  return uri.schemeIs("http") || uri.schemeIs("https");
}

/**
 * The SitePolicies protections that can be listed in the details panel, in
 * display order. Protections marked `atLoad` are decided when a page loads,
 * so they are recorded then rather than checked against the current policy.
 *
 * @type {Array<{policy: string, l10nId: string, atLoad: boolean, isApplied: function(PageInfo): boolean}>}
 */
export const SITE_PROTECTIONS = [
  {
    policy: "HttpsOnly",
    l10nId: "lockdown-mode-protection-https-only",
    atLoad: false,
    isApplied: page =>
      !!page.siteURI &&
      !Services.policies.isAllowedForURI("http", page.siteURI),
  },
  {
    policy: "DisableServiceWorkers",
    l10nId: "lockdown-mode-protection-disable-service-workers",
    atLoad: true,
    isApplied: page =>
      isHttpURI(page.documentURI) &&
      !Services.policies.isAllowedForURI("serviceworkers", page.documentURI),
  },
  {
    policy: "Container",
    l10nId: "lockdown-mode-protection-container",
    atLoad: true,
    // Tabs only move into the policy container for some navigations.
    isApplied: page => {
      if (!isHttpURI(page.documentURI)) {
        return false;
      }
      const container = Services.policies.getContainerForURI(page.documentURI);
      return container != 0 && container == page.userContextId;
    },
  },
  {
    policy: "DisableJit",
    l10nId: "lockdown-mode-protection-disable-jit",
    atLoad: true,
    isApplied: page =>
      !!page.siteURI && !Services.policies.isAllowedForURI("jit", page.siteURI),
  },
];

/**
 * SitePoliciesButton manages the urlbar button and panels shown when
 * SitePolicies apply to the current page, for a single browser window.
 */
export class SitePoliciesButton {
  #window = null;
  #tabsProgressListener = null;
  #onClick = null;
  #onMainShowing = null;
  #onDetailsCommand = null;
  #onDetailsShowing = null;
  #onPolicyUpdates = null;

  /**
   * The `atLoad` protections in effect for each browser's current page.
   *
   * @type {WeakMap<Element, Set<string>>}
   */
  #loadTimeProtections = new WeakMap();

  /**
   * @param {Window} window - The chrome window that owns the button.
   */
  constructor(window) {
    const { document } = window;
    const button = document.getElementById(BUTTON_ID);
    if (!button) {
      return;
    }

    this.#window = window;

    this.#onClick = event => {
      window.PanelUI.showSubView(PANEL_ID, button, event);
    };
    button.addEventListener("click", this.#onClick);

    this.#onMainShowing = () => this.#updateDetailsCount();
    this.#mainView.addEventListener("ViewShowing", this.#onMainShowing);

    this.#onDetailsCommand = event => {
      window.PanelUI.showSubView(DETAILS_PANEL_ID, event.target);
    };
    document
      .getElementById(DETAILS_BUTTON_ID)
      .addEventListener("command", this.#onDetailsCommand);

    this.#onDetailsShowing = event => this.#populateDetails(event);
    this.#detailsView.addEventListener("ViewShowing", this.#onDetailsShowing);

    this.#tabsProgressListener = {
      onLocationChange: (browser, webProgress, _request, _location, flags) => {
        if (
          !webProgress.isTopLevel ||
          flags & Ci.nsIWebProgressListener.LOCATION_CHANGE_SAME_DOCUMENT
        ) {
          return;
        }
        this.#recordLoadTimeProtections(browser);
        if (browser == this.#gBrowser.selectedBrowser) {
          this.#update();
        }
      },
    };
    window.gBrowser.addTabsProgressListener(this.#tabsProgressListener);
    window.gBrowser.tabContainer.addEventListener("TabSelect", this);

    this.#onPolicyUpdates = () => this.#update();
    Services.obs.addObserver(this.#onPolicyUpdates, POLICY_UPDATES_TOPIC);
  }

  /**
   * Refreshes the button when another tab is selected.
   *
   * @param {Event} _event - The TabSelect event.
   */
  handleEvent(_event) {
    this.#update();
  }

  /**
   * The tabbrowser of the owning window.
   *
   * @returns {object}
   */
  get #gBrowser() {
    return this.#window.gBrowser;
  }

  /**
   * The document of the owning window.
   *
   * @returns {Document}
   */
  get #document() {
    return this.#window.document;
  }

  /**
   * Resolves the urlbar button element on demand from the window.
   *
   * @returns {Element}
   */
  get #button() {
    return this.#document.getElementById(BUTTON_ID);
  }

  /**
   * The main lockdown mode panelview.
   *
   * @returns {Element|null}
   */
  get #mainView() {
    return this.#getViewNode(PANEL_ID);
  }

  /**
   * The panelview listing the protections applied to the current page.
   *
   * @returns {Element|null}
   */
  get #detailsView() {
    return this.#getViewNode(DETAILS_PANEL_ID);
  }

  /**
   * Looks up a panelview by ID, including views held in the panel view cache.
   *
   * @param {string} id
   * @returns {Element|null}
   */
  #getViewNode(id) {
    return this.#window.PanelMultiView.getViewNode(this.#document, id);
  }

  /**
   * Describes the page in a browser the way SitePolicies enforcement sees it.
   *
   * @param {Element} browser
   * @returns {PageInfo}
   */
  static #getPageInfo(browser) {
    const principal = browser.contentPrincipal;
    let siteURI = null;
    if (principal?.isContentPrincipal || principal?.isNullPrincipal) {
      try {
        siteURI = Services.io.newURI(principal.siteOriginNoSuffix);
      } catch (e) {
        lazy.log.warn("Failed to get the site origin of the page: ", e);
      }
    }
    return {
      siteURI,
      documentURI: browser.currentURI,
      userContextId: principal?.userContextId ?? 0,
    };
  }

  /**
   * Checks one protection for a page, treating errors as not applied.
   *
   * @param {object} protection - An entry of SITE_PROTECTIONS.
   * @param {PageInfo} page
   * @returns {boolean}
   */
  static #isApplied(protection, page) {
    try {
      return protection.isApplied(page);
    } catch (e) {
      lazy.log.warn(`Failed to check ${protection.policy} for the page: `, e);
      return false;
    }
  }

  /**
   * Records the `atLoad` protections in effect for the page a browser has just
   * loaded.
   *
   * @param {Element} browser
   */
  #recordLoadTimeProtections(browser) {
    const page = SitePoliciesButton.#getPageInfo(browser);
    this.#loadTimeProtections.set(
      browser,
      new Set(
        SITE_PROTECTIONS.filter(
          protection =>
            protection.atLoad && SitePoliciesButton.#isApplied(protection, page)
        ).map(protection => protection.policy)
      )
    );
  }

  /**
   * Returns the protections in effect for the page in the selected tab: the
   * `atLoad` ones recorded when it loaded, and the rest from the current
   * policy.
   *
   * @returns {Array<{policy: string, l10nId: string}>}
   */
  #getAppliedProtections() {
    const browser = this.#gBrowser.selectedBrowser;
    const page = SitePoliciesButton.#getPageInfo(browser);
    const loadTime = this.#loadTimeProtections.get(browser);
    return SITE_PROTECTIONS.filter(protection =>
      protection.atLoad && loadTime
        ? loadTime.has(protection.policy)
        : SitePoliciesButton.#isApplied(protection, page)
    );
  }

  /**
   * Shows the button when at least one SitePolicies protection is in effect
   * for the page in the selected tab.
   */
  #update() {
    this.#button.hidden = !this.#getAppliedProtections().length;
  }

  /**
   * Shows how many protections apply to the current page on the row that
   * opens the details panel, hiding the row when there are none.
   */
  #updateDetailsCount() {
    const mainView = this.#mainView;
    const count = this.#getAppliedProtections().length;
    mainView.querySelector(`#${DETAILS_COUNT_ID}`).textContent =
      new Intl.NumberFormat(Services.locale.appLocalesAsBCP47).format(count);
    mainView.querySelector(`#${DETAILS_FOOTER_ID}`).hidden = !count;
  }

  /**
   * Fills the details panel with the protections applied to the current page.
   *
   * @param {CustomEvent} event - The ViewShowing event for the details panel.
   */
  #populateDetails(event) {
    const document = this.#document;
    const items = this.#getAppliedProtections().map(({ policy, l10nId }) => {
      const item = document.createElement("div");
      item.className = "lockdown-mode-protection";
      const name = document.createElement("div");
      name.className = "lockdown-mode-protection-name";
      name.textContent = policy;
      const description = document.createElement("div");
      description.className = "lockdown-mode-protection-description";
      document.l10n.setAttributes(description, l10nId);
      item.append(name, description);
      return item;
    });
    const list = this.#detailsView.querySelector(`#${DETAILS_LIST_ID}`);
    list.replaceChildren(...items);
    // Wait for translation so the panel measures the final height.
    event.detail.addBlocker(document.l10n.translateFragment(list));
  }

  /**
   * Removes all listeners owned by this instance.
   */
  uninit() {
    if (!this.#window) {
      return;
    }
    this.#button.removeEventListener("click", this.#onClick);
    this.#mainView.removeEventListener("ViewShowing", this.#onMainShowing);
    this.#document
      .getElementById(DETAILS_BUTTON_ID)
      .removeEventListener("command", this.#onDetailsCommand);
    this.#detailsView.removeEventListener(
      "ViewShowing",
      this.#onDetailsShowing
    );
    this.#gBrowser.removeTabsProgressListener(this.#tabsProgressListener);
    this.#gBrowser.tabContainer.removeEventListener("TabSelect", this);
    Services.obs.removeObserver(this.#onPolicyUpdates, POLICY_UPDATES_TOPIC);
  }
}

/**
 * Per-window lifecycle entry point for the SitePolicies button.
 */
export const SitePoliciesButtonHandler = {
  /**
   * @param {Window} window chrome window
   */
  init(window) {
    if (Services.felt.isFeltUI()) {
      return;
    }
    const button = new SitePoliciesButton(window);
    window.addEventListener("unload", () => button.uninit(), { once: true });
  },
};
