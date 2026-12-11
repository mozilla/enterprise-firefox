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

async function checkNotice(notice, expectedL10nId) {
  ok(notice && !notice.hidden, "The notice is visible");
  is(notice.getAttribute("data-l10n-id"), expectedL10nId, "Expected string");
  await TestUtils.waitForCondition(
    () => notice.heading,
    "The string is translated"
  );
}

add_task(async function test_pane() {
  await runSyncPaneTest({ status: UIState.STATUS_NOT_CONFIGURED }, doc =>
    checkNotice(doc.getElementById("syncManagedNotice"), "sync-managed-notice")
  );
});

async function checkDialog(expectedL10nId) {
  await openPreferencesViaOpenPreferencesAPI("paneSync", { leaveOpen: true });
  let dialog = await openAndLoadSubDialog(
    "chrome://browser/content/preferences/dialogs/syncChooseWhatToSync.xhtml",
    null,
    {}
  );
  let dialogEl = dialog.document.getElementById("syncChooseOptions");
  try {
    await checkNotice(
      dialog.document.getElementById("syncManagedNotice"),
      expectedL10nId
    );
    let { bottom } = dialogEl.getButton("accept").getBoundingClientRect();
    Assert.lessOrEqual(bottom, dialog.innerHeight, "Save button isn't clipped");
  } finally {
    dialogEl.cancelDialog();
    BrowserTestUtils.removeTab(gBrowser.selectedTab);
  }
}

add_task(async function test_dialog() {
  await checkDialog("sync-managed-notice");
});

add_task(async function test_dialog_locked_off() {
  CONSENT_PREFS.forEach(pref => Services.prefs.lockPref(pref));
  try {
    await checkDialog("sync-managed-notice-locked");
  } finally {
    CONSENT_PREFS.forEach(pref => Services.prefs.unlockPref(pref));
  }
});
