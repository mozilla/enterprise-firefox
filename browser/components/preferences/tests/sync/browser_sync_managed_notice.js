/* Any copyright is dedicated to the Public Domain.
 * http://creativecommons.org/publicdomain/zero/1.0/ */

"use strict";

const { UIState } = ChromeUtils.importESModule(
  "resource://services-sync/UIState.sys.mjs"
);

const CONSENT_PREFS = [
  "services.sync.engine.passwords",
  "services.sync.engine.creditcards",
];

function checkNotice(notice, expectedL10nId) {
  ok(notice && !notice.hidden, "The notice is visible");
  is(notice.getAttribute("data-l10n-id"), expectedL10nId, "Expected string");
}

add_task(async function test_pane() {
  await runSyncPaneTest({ status: UIState.STATUS_NOT_CONFIGURED }, doc => {
    checkNotice(doc.getElementById("syncManagedNotice"), "sync-managed-notice");
  });
});

add_task(async function test_dialog_locked_off() {
  CONSENT_PREFS.forEach(pref => Services.prefs.lockPref(pref));
  await openPreferencesViaOpenPreferencesAPI("paneSync", { leaveOpen: true });
  let dialog = await openAndLoadSubDialog(
    "chrome://browser/content/preferences/dialogs/syncChooseWhatToSync.xhtml",
    null,
    {}
  );
  try {
    checkNotice(
      dialog.document.getElementById("syncManagedNotice"),
      "sync-managed-notice-locked"
    );
  } finally {
    dialog.document.getElementById("syncChooseOptions").cancelDialog();
    BrowserTestUtils.removeTab(gBrowser.selectedTab);
    CONSENT_PREFS.forEach(pref => Services.prefs.unlockPref(pref));
  }
});
