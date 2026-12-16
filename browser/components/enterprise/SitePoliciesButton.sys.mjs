/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at http://mozilla.org/MPL/2.0/. */

const lazy = {};

ChromeUtils.defineESModuleGetters(lazy, {
  ContextualIdentityService:
    "moz-src:///toolkit/components/contextualidentity/ContextualIdentityService.sys.mjs",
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
 * The state SitePolicies enforcement leaves on the page in a browser.
 *
 * @typedef {object} PageInfo
 * @property {nsIURI|null} siteURI - The site origin of the page's principal,
 *   which HTTPS-Only enforcement checks. Null for non-content pages.
 * @property {string|null} remoteType - The remote type of the page's content
 *   process, which records whether JIT was disabled for it.
 * @property {boolean} serviceWorkersDisabled - Whether service workers were
 *   disabled for the page when it loaded.
 * @property {number} userContextId - The container the page is loaded in.
 */

/**
 * The SitePolicies protections that can be listed in the details panel, in
 * display order. Each one reads what enforcement applied to the page, except
 * HTTPS-Only, which is checked on every request and so follows the current
 * policy.
 *
 * @type {Array<{policy: string, l10nId: string, isApplied: function(PageInfo): boolean}>}
 */
export const SITE_PROTECTIONS = [
  {
    policy: "HttpsOnly",
    l10nId: "lockdown-mode-protection-https-only",
    isApplied: page =>
      !!page.siteURI &&
      !Services.policies.isAllowedForURI("http", page.siteURI),
  },
  {
    policy: "DisableServiceWorkers",
    l10nId: "lockdown-mode-protection-disable-service-workers",
    isApplied: page => page.serviceWorkersDisabled,
  },
  {
    policy: "Container",
    l10nId: "lockdown-mode-protection-container",
    // Policy containers aren't public, and tabs stay isolated after removal.
    isApplied: page =>
      page.userContextId != 0 &&
      !lazy.ContextualIdentityService.getPublicIdentityFromId(
        page.userContextId
      ),
  },
  {
    policy: "DisableJit",
    l10nId: "lockdown-mode-protection-disable-jit",
    isApplied: page =>
      !!page.remoteType &&
      (page.remoteType.endsWith("^disableJit=1") ||
        page.remoteType.endsWith("&disableJit=1")),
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
        if (browser == this.#gBrowser.selectedBrowser) {
          this.#update();
        }
      },
    };
    window.gBrowser.addTabsProgressListener(this.#tabsProgressListener);
    window.gBrowser.tabContainer.addEventListener("TabSelect", this);

    this.#onPolicyUpdates = () => this.#onPolicyUpdatesApplied();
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
   * Reads the SitePolicies enforcement state of the page in a browser.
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
      remoteType: browser.remoteType,
      serviceWorkersDisabled:
        !!browser.browsingContext?.serviceWorkersDisabledByPolicy,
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
   * Returns the protections in effect for the page in the selected tab.
   *
   * @returns {Array<{policy: string, l10nId: string}>}
   */
  #getAppliedProtections() {
    const page = SitePoliciesButton.#getPageInfo(
      this.#gBrowser.selectedBrowser
    );
    return SITE_PROTECTIONS.filter(protection =>
      SitePoliciesButton.#isApplied(protection, page)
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
    // Added on show so the nav arrow icon isn't loaded at startup.
    mainView
      .querySelector(`#${DETAILS_BUTTON_ID}`)
      .classList.add("subviewbutton-nav");
    const count = this.#getAppliedProtections().length;
    mainView.querySelector(`#${DETAILS_COUNT_ID}`).textContent =
      new Intl.NumberFormat(Services.locale.appLocalesAsBCP47).format(count);
    mainView.querySelector(`#${DETAILS_FOOTER_ID}`).hidden = !count;
  }

  /**
   * Refreshes the button, and the panel if it is open, after a live policy
   * update. Only HTTPS-Only can change for a page that is already loaded.
   */
  #onPolicyUpdatesApplied() {
    this.#update();
    const panel = this.#mainView.closest("panel");
    if (panel?.state != "open") {
      return;
    }
    if (this.#button.hidden) {
      this.#window.PanelMultiView.hidePopup(panel);
      return;
    }
    this.#updateDetailsCount();
    if (this.#detailsView.closest("panel") == panel) {
      this.#renderDetails();
    }
  }

  /**
   * Fills the details panel with the protections applied to the current page.
   *
   * @param {CustomEvent} event - The ViewShowing event for the details panel.
   */
  #populateDetails(event) {
    const list = this.#renderDetails();
    // Wait for translation so the panel measures the final height.
    event.detail.addBlocker(this.#document.l10n.translateFragment(list));
  }

  /**
   * Builds the list of protections applied to the current page.
   *
   * @returns {Element} The list element.
   */
  #renderDetails() {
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
    return list;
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
