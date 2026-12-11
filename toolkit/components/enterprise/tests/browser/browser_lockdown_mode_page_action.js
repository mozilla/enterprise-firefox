/* Any copyright is dedicated to the Public Domain.
 * http://creativecommons.org/publicdomain/zero/1.0/ */

"use strict";

const { EnterprisePolicyTesting } = ChromeUtils.importESModule(
  "resource://testing-common/EnterprisePolicyTesting.sys.mjs"
);
const { SITE_PROTECTIONS } = ChromeUtils.importESModule(
  "moz-src:///browser/components/enterprise/SitePoliciesButton.sys.mjs"
);
const { schema } = ChromeUtils.importESModule(
  "resource:///modules/policies/schema.sys.mjs"
);

const LOCKED_URL = "https://example.com/";
const UNLOCKED_URL = "https://example.org/";

const SITE_POLICIES = {
  policies: {
    SitePolicies: [
      {
        Match: ["*.example.com"],
        Policies: { DisableJit: true },
      },
    ],
  },
};

function getLockdownUrlbarButton(win = window) {
  return win.document.getElementById("lockdown-mode-button");
}

async function setupWithSitePolicies() {
  await EnterprisePolicyTesting.setupPolicyEngineWithJson(SITE_POLICIES);
}

add_setup(async function () {
  // The enterprise build ships a distribution/policies.json that takes
  // priority over the alternatePath set by setupPolicyEngineWithJson.
  // Setting perUserDir redirects policy lookup to XREUserRunTimeDir where
  // no policies.json exists, enabling alternatePath to work.
  Services.prefs.setBoolPref("toolkit.policies.perUserDir", true);
  await EnterprisePolicyTesting.setupPolicyEngineWithJson({ policies: {} });
});

registerCleanupFunction(async () => {
  await EnterprisePolicyTesting.setupPolicyEngineWithJson({ policies: {} });
  Services.prefs.clearUserPref("toolkit.policies.perUserDir");
});

add_task(async function test_button_hidden_without_site_policies() {
  await EnterprisePolicyTesting.setupPolicyEngineWithJson({ policies: {} });

  await BrowserTestUtils.withNewTab(LOCKED_URL, async () => {
    Assert.ok(
      getLockdownUrlbarButton().hidden,
      "Lockdown mode button should be hidden without SitePolicies"
    );
  });
});

add_task(async function test_button_visible_with_site_policies() {
  await setupWithSitePolicies();

  await BrowserTestUtils.withNewTab(LOCKED_URL, async () => {
    Assert.ok(
      !getLockdownUrlbarButton().hidden,
      "Lockdown mode button should be visible with SitePolicies on a locked-down page"
    );
  });
});

add_task(async function test_button_hidden_on_non_locked_down_page() {
  await setupWithSitePolicies();

  await BrowserTestUtils.withNewTab(UNLOCKED_URL, async () => {
    Assert.ok(
      getLockdownUrlbarButton().hidden,
      "Urlbar button should be hidden on a page without lockdown policy"
    );
  });
});

add_task(async function test_button_toggles_with_navigation() {
  await setupWithSitePolicies();

  await BrowserTestUtils.withNewTab(LOCKED_URL, async browser => {
    Assert.ok(
      !getLockdownUrlbarButton().hidden,
      "Urlbar button should be visible on a locked-down page"
    );

    let locationChange = BrowserTestUtils.waitForLocationChange(
      gBrowser,
      UNLOCKED_URL
    );
    BrowserTestUtils.startLoadingURIString(browser, UNLOCKED_URL);
    await locationChange;

    Assert.ok(
      getLockdownUrlbarButton().hidden,
      "Urlbar button should be hidden after navigating to a non-locked-down page"
    );

    locationChange = BrowserTestUtils.waitForLocationChange(
      gBrowser,
      LOCKED_URL
    );
    BrowserTestUtils.startLoadingURIString(browser, LOCKED_URL);
    await locationChange;

    Assert.ok(
      !getLockdownUrlbarButton().hidden,
      "Urlbar button should reappear after navigating back to a locked-down page"
    );
  });
});

add_task(async function test_button_hidden_when_switching_to_non_locked_tab() {
  await setupWithSitePolicies();

  let lockedTab = await BrowserTestUtils.openNewForegroundTab(
    gBrowser,
    LOCKED_URL
  );
  Assert.ok(
    !getLockdownUrlbarButton().hidden,
    "Urlbar button should be visible on a locked-down page"
  );

  let unlockedTab = await BrowserTestUtils.openNewForegroundTab(
    gBrowser,
    UNLOCKED_URL
  );
  Assert.ok(
    getLockdownUrlbarButton().hidden,
    "Urlbar button should be hidden after switching to a non-locked-down tab"
  );

  await BrowserTestUtils.switchTab(gBrowser, lockedTab);
  Assert.ok(
    !getLockdownUrlbarButton().hidden,
    "Urlbar button should be visible after switching back to locked-down tab"
  );

  BrowserTestUtils.removeTab(lockedTab);
  BrowserTestUtils.removeTab(unlockedTab);
});

add_task(async function test_button_position() {
  await setupWithSitePolicies();

  await BrowserTestUtils.withNewTab(LOCKED_URL, async () => {
    const urlbarButton = getLockdownUrlbarButton();
    Assert.ok(!urlbarButton.hidden, "Urlbar button should be visible");

    Assert.equal(
      urlbarButton.parentElement.id,
      "enterprise-urlbar-actions",
      "Urlbar button should be inside the enterprise urlbar actions container"
    );

    const enterpriseActions = document.getElementById(
      "enterprise-urlbar-actions"
    );
    Assert.equal(
      enterpriseActions.parentElement.id,
      "page-action-buttons",
      "Enterprise urlbar actions container should be inside page-action-buttons"
    );
    Assert.ok(
      enterpriseActions.compareDocumentPosition(
        document.getElementById("share-button")
      ) & Node.DOCUMENT_POSITION_FOLLOWING,
      "Enterprise urlbar actions container should be positioned before the share button"
    );
  });
});

add_task(async function test_subview_content() {
  await setupWithSitePolicies();

  await BrowserTestUtils.withNewTab(LOCKED_URL, async () => {
    const urlbarButton = getLockdownUrlbarButton();
    Assert.ok(!urlbarButton.hidden, "Urlbar button should be visible");

    // showSubView creates the temp panel synchronously before opening it.
    EventUtils.synthesizeMouseAtCenter(urlbarButton, {});

    let tempPanel = document.getElementById("customizationui-widget-panel");
    await BrowserTestUtils.waitForEvent(tempPanel, "popupshown");

    let subview = tempPanel.querySelector("#panelUI-lockdown-mode");
    Assert.notEqual(subview, null, "Lockdown mode subview should be present");

    Assert.ok(
      subview
        .querySelector("#lockdown-mode-details-button")
        .classList.contains("subviewbutton-nav"),
      "The details row should be a nav button once the panel is shown"
    );

    Assert.notEqual(
      subview.querySelector("[data-l10n-id='lockdown-mode-popup-header']"),
      null,
      "Subview should contain the header element"
    );

    Assert.notEqual(
      subview.querySelector("[data-l10n-id='lockdown-mode-popup-message']"),
      null,
      "Subview should contain the message element"
    );

    let panelHidden = BrowserTestUtils.waitForEvent(tempPanel, "popuphidden");
    PanelMultiView.hidePopup(tempPanel);
    await panelHidden;
  });
});

async function openMainView(win = window) {
  EventUtils.synthesizeMouseAtCenter(getLockdownUrlbarButton(win), {}, win);
  let tempPanel = win.document.getElementById("customizationui-widget-panel");
  await BrowserTestUtils.waitForEvent(tempPanel, "popupshown");
  return tempPanel;
}

async function openDetailsSubview(win = window) {
  let tempPanel = await openMainView(win);

  let detailsView = win.document.getElementById(
    "panelUI-lockdown-mode-details"
  );
  let viewShown = BrowserTestUtils.waitForEvent(detailsView, "ViewShown");
  tempPanel.querySelector("#lockdown-mode-details-button").click();
  await viewShown;

  return { tempPanel, detailsView };
}

async function closePanel(tempPanel) {
  let panelHidden = BrowserTestUtils.waitForEvent(tempPanel, "popuphidden");
  tempPanel.documentGlobal.PanelMultiView.hidePopup(tempPanel);
  await panelHidden;
}

function getListedPolicies(detailsView) {
  return Array.from(
    detailsView.querySelectorAll(".lockdown-mode-protection-name"),
    node => node.textContent
  );
}

add_task(async function test_details_subview_lists_applied_protections() {
  await EnterprisePolicyTesting.setupPolicyEngineWithJson({
    policies: {
      SitePolicies: [
        {
          Match: ["*.example.com"],
          Policies: { DisableJit: true, DisableServiceWorkers: true },
        },
        {
          Match: ["*.example.com"],
          Policies: { DisableJit: false, HttpsOnly: true },
        },
        {
          Match: ["*.example.org"],
          Policies: { HttpsOnly: false },
        },
      ],
    },
  });

  await BrowserTestUtils.withNewTab(LOCKED_URL, async () => {
    let { tempPanel, detailsView } = await openDetailsSubview();

    Assert.equal(
      tempPanel.querySelector("#lockdown-mode-details-count").textContent,
      "3",
      "The details row should show how many protections apply"
    );
    Assert.ok(
      detailsView.querySelector(".panel-header .subviewbutton-back"),
      "Details subview should have a back button"
    );
    Assert.deepEqual(
      getListedPolicies(detailsView),
      ["HttpsOnly", "DisableServiceWorkers", "DisableJit"],
      "Only the protections applied to the site should be listed, in order"
    );
    Assert.deepEqual(
      Array.from(
        detailsView.querySelectorAll(".lockdown-mode-protection-description"),
        node => node.dataset.l10nId
      ),
      [
        "lockdown-mode-protection-https-only",
        "lockdown-mode-protection-disable-service-workers",
        "lockdown-mode-protection-disable-jit",
      ],
      "Each protection should have its description"
    );
    Assert.ok(
      Array.from(
        detailsView.querySelectorAll(".lockdown-mode-protection-description")
      ).every(node => node.textContent),
      "Descriptions should be translated before the view is shown"
    );

    let mainView = document.getElementById("panelUI-lockdown-mode");
    let mainShown = BrowserTestUtils.waitForEvent(mainView, "ViewShown");
    detailsView.querySelector(".subviewbutton-back").click();
    await mainShown;
    Assert.ok(true, "Back button should return to the main view");

    await closePanel(tempPanel);
  });
});

add_task(async function test_details_subview_updates_per_site() {
  await EnterprisePolicyTesting.setupPolicyEngineWithJson({
    policies: {
      SitePolicies: [
        { Match: ["*.example.com"], Policies: { DisableJit: true } },
        { Match: ["*.example.org"], Policies: { HttpsOnly: true } },
      ],
    },
  });

  await BrowserTestUtils.withNewTab(LOCKED_URL, async () => {
    let { tempPanel, detailsView } = await openDetailsSubview();
    Assert.deepEqual(getListedPolicies(detailsView), ["DisableJit"]);
    await closePanel(tempPanel);
  });

  await BrowserTestUtils.withNewTab(UNLOCKED_URL, async () => {
    let { tempPanel, detailsView } = await openDetailsSubview();
    Assert.deepEqual(getListedPolicies(detailsView), ["HttpsOnly"]);
    await closePanel(tempPanel);
  });
});

add_task(async function test_every_site_policy_is_listed() {
  const sitePolicyNames = Object.keys(
    schema.properties.SitePolicies.items.properties.Policies.properties
  );
  Assert.deepEqual(
    SITE_PROTECTIONS.map(({ policy }) => policy).sort(),
    sitePolicyNames.sort(),
    "Every SitePolicies policy in the schema should have a listed protection"
  );
});

add_task(async function test_button_hidden_when_no_protections_applied() {
  await EnterprisePolicyTesting.setupPolicyEngineWithJson({
    policies: {
      SitePolicies: [
        {
          Match: ["*.example.com"],
          Policies: { DisableJit: false, HttpsOnly: false },
        },
        { Match: ["*.example.com"], Policies: { DisableJit: true } },
        {
          Match: ["*.example.org"],
          Policies: { DisableJit: false, DisableServiceWorkers: true },
        },
      ],
    },
  });

  await BrowserTestUtils.withNewTab(LOCKED_URL, async () => {
    Assert.ok(
      getLockdownUrlbarButton().hidden,
      "The button should be hidden when every matching protection is turned off"
    );
  });

  await BrowserTestUtils.withNewTab(UNLOCKED_URL, async () => {
    Assert.ok(
      !getLockdownUrlbarButton().hidden,
      "The button should be shown when at least one protection is applied"
    );
    let { tempPanel, detailsView } = await openDetailsSubview();
    Assert.equal(
      tempPanel.querySelector("#lockdown-mode-details-count").textContent,
      "1",
      "The count should not include protections that are turned off"
    );
    Assert.deepEqual(
      getListedPolicies(detailsView),
      ["DisableServiceWorkers"],
      "Only the protection that is turned on should be listed"
    );
    await closePanel(tempPanel);
  });
});

add_task(async function test_container_listed_only_when_tab_uses_it() {
  await EnterprisePolicyTesting.setupPolicyEngineWithJson({
    policies: {
      SitePolicies: [
        {
          Match: ["*.example.com"],
          Policies: { DisableJit: true, Container: { id: "lockdown-test" } },
        },
      ],
    },
  });
  const userContextId = Services.policies.getContainerForURI(
    Services.io.newURI(LOCKED_URL)
  );
  Assert.notEqual(userContextId, 0, "The policy should create a container");

  let tab = BrowserTestUtils.addTab(gBrowser, LOCKED_URL, { userContextId });
  gBrowser.selectedTab = tab;
  await BrowserTestUtils.browserLoaded(tab.linkedBrowser);
  let { tempPanel, detailsView } = await openDetailsSubview();
  Assert.deepEqual(
    getListedPolicies(detailsView),
    ["Container", "DisableJit"],
    "Container should be listed for a tab in the policy container"
  );
  await closePanel(tempPanel);
  BrowserTestUtils.removeTab(tab);

  // Private windows never switch containers, so the page stays outside it.
  let privateWin = await BrowserTestUtils.openNewBrowserWindow({
    private: true,
  });
  BrowserTestUtils.startLoadingURIString(
    privateWin.gBrowser.selectedBrowser,
    LOCKED_URL
  );
  await BrowserTestUtils.browserLoaded(privateWin.gBrowser.selectedBrowser);
  ({ tempPanel, detailsView } = await openDetailsSubview(privateWin));
  Assert.deepEqual(
    getListedPolicies(detailsView),
    ["DisableJit"],
    "Container should not be listed for a page outside the policy container"
  );
  await closePanel(tempPanel);
  await BrowserTestUtils.closeWindow(privateWin);
});

add_task(async function test_button_hidden_when_container_not_used() {
  await EnterprisePolicyTesting.setupPolicyEngineWithJson({
    policies: {
      SitePolicies: [
        {
          Match: ["*.example.com"],
          Policies: { Container: { id: "lockdown-test" } },
        },
      ],
    },
  });

  let privateWin = await BrowserTestUtils.openNewBrowserWindow({
    private: true,
  });
  BrowserTestUtils.startLoadingURIString(
    privateWin.gBrowser.selectedBrowser,
    LOCKED_URL
  );
  await BrowserTestUtils.browserLoaded(privateWin.gBrowser.selectedBrowser);
  Assert.ok(
    getLockdownUrlbarButton(privateWin).hidden,
    "The button should be hidden when the only protection is an unused container"
  );
  await BrowserTestUtils.closeWindow(privateWin);
});

function notifyPolicyUpdatesApplied() {
  Services.obs.notifyObservers(null, "EnterprisePolicies:PolicyUpdatesApplied");
}

add_task(async function test_view_source_uses_the_site_origin() {
  await EnterprisePolicyTesting.setupPolicyEngineWithJson({
    policies: {
      SitePolicies: [
        {
          Match: ["*.example.com"],
          Policies: { DisableJit: true, DisableServiceWorkers: true },
        },
      ],
    },
  });

  await BrowserTestUtils.withNewTab(`view-source:${LOCKED_URL}`, async () => {
    Assert.ok(
      !getLockdownUrlbarButton().hidden,
      "The button should be shown on view-source of a site with protections"
    );
    let { tempPanel, detailsView } = await openDetailsSubview();
    Assert.deepEqual(
      getListedPolicies(detailsView),
      ["DisableJit"],
      "JIT is checked against the site origin, service workers against the document"
    );
    await closePanel(tempPanel);
  });
});

add_task(async function test_load_time_protections_survive_policy_updates() {
  await EnterprisePolicyTesting.setupPolicyEngineWithJson({
    policies: {
      SitePolicies: [
        { Match: ["*.example.com"], Policies: { DisableJit: true } },
      ],
    },
  });
  let oldTab = await BrowserTestUtils.openNewForegroundTab(
    gBrowser,
    LOCKED_URL
  );

  await EnterprisePolicyTesting.setupPolicyEngineWithJson({
    policies: {
      SitePolicies: [
        { Match: ["*.example.com"], Policies: { HttpsOnly: true } },
      ],
    },
  });
  notifyPolicyUpdatesApplied();

  let { tempPanel, detailsView } = await openDetailsSubview();
  Assert.deepEqual(
    getListedPolicies(detailsView),
    ["HttpsOnly", "DisableJit"],
    "A page keeps the JIT setting it loaded with and picks up HTTPS-Only live"
  );
  await closePanel(tempPanel);

  let newTab = await BrowserTestUtils.openNewForegroundTab(
    gBrowser,
    LOCKED_URL
  );
  ({ tempPanel, detailsView } = await openDetailsSubview());
  Assert.deepEqual(
    getListedPolicies(detailsView),
    ["HttpsOnly"],
    "A page loaded after the update only has the new protections"
  );
  await closePanel(tempPanel);

  await BrowserTestUtils.switchTab(gBrowser, oldTab);
  ({ tempPanel, detailsView } = await openDetailsSubview());
  Assert.deepEqual(
    getListedPolicies(detailsView),
    ["HttpsOnly", "DisableJit"],
    "Switching back shows the protections of the page in that tab"
  );
  await closePanel(tempPanel);

  BrowserTestUtils.removeTab(newTab);
  BrowserTestUtils.removeTab(oldTab);
});

add_task(async function test_button_follows_live_policy_updates() {
  await EnterprisePolicyTesting.setupPolicyEngineWithJson({ policies: {} });
  await BrowserTestUtils.withNewTab(LOCKED_URL, async () => {
    Assert.ok(getLockdownUrlbarButton().hidden, "No protections yet");

    await EnterprisePolicyTesting.setupPolicyEngineWithJson({
      policies: {
        SitePolicies: [
          { Match: ["*.example.com"], Policies: { DisableJit: true } },
        ],
      },
    });
    notifyPolicyUpdatesApplied();
    Assert.ok(
      getLockdownUrlbarButton().hidden,
      "JIT is only disabled for pages loaded after the update"
    );

    await EnterprisePolicyTesting.setupPolicyEngineWithJson({
      policies: {
        SitePolicies: [
          { Match: ["*.example.com"], Policies: { HttpsOnly: true } },
        ],
      },
    });
    notifyPolicyUpdatesApplied();
    Assert.ok(
      !getLockdownUrlbarButton().hidden,
      "HTTPS-Only applies to the current page as soon as the policy updates"
    );
  });
});

add_task(async function test_container_listed_after_policy_removal() {
  // Keep containers enabled once the policy is gone, so the tab stays open.
  await SpecialPowers.pushPrefEnv({
    set: [["privacy.userContext.enabled", true]],
  });
  await EnterprisePolicyTesting.setupPolicyEngineWithJson({
    policies: {
      SitePolicies: [
        {
          Match: ["*.example.com"],
          Policies: { Container: { id: "lockdown-test" } },
        },
      ],
    },
  });
  const userContextId = Services.policies.getContainerForURI(
    Services.io.newURI(LOCKED_URL)
  );
  let tab = BrowserTestUtils.addTab(gBrowser, LOCKED_URL, { userContextId });
  gBrowser.selectedTab = tab;
  await BrowserTestUtils.browserLoaded(tab.linkedBrowser);

  await EnterprisePolicyTesting.setupPolicyEngineWithJson({ policies: {} });
  notifyPolicyUpdatesApplied();

  Assert.ok(tab.isConnected, "The tab in the removed container stays open");
  Assert.ok(
    !getLockdownUrlbarButton().hidden,
    "The button stays while the tab is still isolated"
  );
  let { tempPanel, detailsView } = await openDetailsSubview();
  Assert.deepEqual(
    getListedPolicies(detailsView),
    ["Container"],
    "The tab is still in its own container after the policy is removed"
  );
  await closePanel(tempPanel);
  BrowserTestUtils.removeTab(tab);
  await SpecialPowers.popPrefEnv();
});

add_task(async function test_user_container_is_not_a_protection() {
  await SpecialPowers.pushPrefEnv({
    set: [["privacy.userContext.enabled", true]],
  });
  await EnterprisePolicyTesting.setupPolicyEngineWithJson({
    policies: {
      SitePolicies: [
        { Match: ["*.example.com"], Policies: { DisableJit: true } },
      ],
    },
  });
  let tab = BrowserTestUtils.addTab(gBrowser, LOCKED_URL, {
    userContextId: 1,
  });
  gBrowser.selectedTab = tab;
  await BrowserTestUtils.browserLoaded(tab.linkedBrowser);

  let { tempPanel, detailsView } = await openDetailsSubview();
  Assert.deepEqual(
    getListedPolicies(detailsView),
    ["DisableJit"],
    "A user-visible container is not listed as a protection"
  );
  await closePanel(tempPanel);
  BrowserTestUtils.removeTab(tab);
  await SpecialPowers.popPrefEnv();
});

add_task(async function test_open_panel_follows_live_policy_updates() {
  await EnterprisePolicyTesting.setupPolicyEngineWithJson({
    policies: {
      SitePolicies: [
        {
          Match: ["*.example.com"],
          Policies: { DisableJit: true, HttpsOnly: true },
        },
      ],
    },
  });

  await BrowserTestUtils.withNewTab(LOCKED_URL, async () => {
    let { tempPanel, detailsView } = await openDetailsSubview();
    let count = tempPanel.querySelector("#lockdown-mode-details-count");
    Assert.deepEqual(getListedPolicies(detailsView), [
      "HttpsOnly",
      "DisableJit",
    ]);
    Assert.equal(count.textContent, "2", "Both protections are counted");

    await EnterprisePolicyTesting.setupPolicyEngineWithJson({
      policies: {
        SitePolicies: [
          { Match: ["*.example.com"], Policies: { DisableJit: true } },
        ],
      },
    });
    notifyPolicyUpdatesApplied();

    Assert.equal(tempPanel.state, "open", "The panel should stay open");
    Assert.deepEqual(
      getListedPolicies(detailsView),
      ["DisableJit"],
      "The open list should drop HTTPS-Only once the policy removes it"
    );
    Assert.equal(count.textContent, "1", "The count should follow the update");
    await closePanel(tempPanel);
  });
});

add_task(async function test_open_panel_closes_when_nothing_applies() {
  await EnterprisePolicyTesting.setupPolicyEngineWithJson({
    policies: {
      SitePolicies: [
        { Match: ["*.example.com"], Policies: { HttpsOnly: true } },
      ],
    },
  });

  await BrowserTestUtils.withNewTab(LOCKED_URL, async () => {
    let tempPanel = await openMainView();
    let panelHidden = BrowserTestUtils.waitForEvent(tempPanel, "popuphidden");
    await EnterprisePolicyTesting.setupPolicyEngineWithJson({ policies: {} });
    notifyPolicyUpdatesApplied();
    await panelHidden;
    Assert.ok(
      getLockdownUrlbarButton().hidden,
      "The button and panel should go away once no protection applies"
    );
  });
});

add_task(async function test_bfcache_restore_keeps_load_time_protections() {
  await EnterprisePolicyTesting.setupPolicyEngineWithJson({
    policies: {
      SitePolicies: [
        { Match: ["*.example.com"], Policies: { DisableJit: true } },
      ],
    },
  });

  await BrowserTestUtils.withNewTab(LOCKED_URL, async browser => {
    await EnterprisePolicyTesting.setupPolicyEngineWithJson({ policies: {} });
    notifyPolicyUpdatesApplied();

    BrowserTestUtils.startLoadingURIString(browser, UNLOCKED_URL);
    await BrowserTestUtils.browserLoaded(browser, false, UNLOCKED_URL);

    let restored = BrowserTestUtils.waitForContentEvent(
      browser,
      "pageshow",
      true,
      event => event.persisted,
      true
    );
    browser.goBack();
    await restored;

    Assert.ok(
      !getLockdownUrlbarButton().hidden,
      "The button should still be shown for a page restored from the cache"
    );
    let { tempPanel, detailsView } = await openDetailsSubview();
    Assert.deepEqual(
      getListedPolicies(detailsView),
      ["DisableJit"],
      "The restored page keeps the JIT setting it loaded with"
    );
    await closePanel(tempPanel);
  });
});

add_task(async function test_moved_tab_keeps_load_time_protections() {
  await EnterprisePolicyTesting.setupPolicyEngineWithJson({
    policies: {
      SitePolicies: [
        { Match: ["*.example.com"], Policies: { DisableJit: true } },
      ],
    },
  });
  let tab = await BrowserTestUtils.openNewForegroundTab(gBrowser, LOCKED_URL);

  await EnterprisePolicyTesting.setupPolicyEngineWithJson({ policies: {} });
  notifyPolicyUpdatesApplied();

  let delayedStartup = TestUtils.topicObserved(
    "browser-delayed-startup-finished"
  );
  let newWin = gBrowser.replaceTabWithWindow(tab);
  await delayedStartup;
  await TestUtils.waitForCondition(
    () => !getLockdownUrlbarButton(newWin).hidden,
    "Waiting for the button in the new window"
  );

  let { tempPanel, detailsView } = await openDetailsSubview(newWin);
  Assert.deepEqual(
    getListedPolicies(detailsView),
    ["DisableJit"],
    "A tab moved to another window keeps the JIT setting it loaded with"
  );
  await closePanel(tempPanel);
  await BrowserTestUtils.closeWindow(newWin);
});

add_task(async function test_panel_closes_on_navigation() {
  await setupWithSitePolicies();

  await BrowserTestUtils.withNewTab(LOCKED_URL, async browser => {
    let tempPanel = await openMainView();
    let panelHidden = BrowserTestUtils.waitForEvent(tempPanel, "popuphidden");
    BrowserTestUtils.startLoadingURIString(browser, UNLOCKED_URL);
    await panelHidden;
    Assert.ok(true, "The panel should close when the page navigates");
  });
});
