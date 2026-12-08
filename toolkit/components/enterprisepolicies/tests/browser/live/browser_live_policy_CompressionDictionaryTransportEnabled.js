/* Any copyright is dedicated to the Public Domain.
 * http://creativecommons.org/publicdomain/zero/1.0/ */

"use strict";

const ENABLE_PREF = "network.http.dictionaries.enable";
const BUILT_IN_ROOT_PREF = "network.http.dictionaries.require_built_in_root";

function checkPref(prefName, locked, value) {
  Assert.equal(
    Services.prefs.prefIsLocked(prefName),
    locked,
    `${prefName} is ${locked ? "locked" : "unlocked"}`
  );
  Assert.strictEqual(
    Services.prefs.getBoolPref(prefName),
    value,
    `${prefName} is ${value}`
  );
}

add_setup(async function () {
  await EnterprisePolicyTesting.setupEngineWithRemotePolicies(
    { policies: {} },
    null
  );
  checkPref(ENABLE_PREF, false, true);
  checkPref(BUILT_IN_ROOT_PREF, false, true);
});

add_task(async function test_enabled_live_removal() {
  info("Applying CompressionDictionaryTransportEnabled: true");
  await waitForLivePolicyUpdate({
    CompressionDictionaryTransportEnabled: true,
  });

  checkPref(ENABLE_PREF, true, true);
  checkPref(BUILT_IN_ROOT_PREF, true, false);

  info("Removing CompressionDictionaryTransportEnabled");
  await waitForLivePolicyUpdate({});

  checkPref(ENABLE_PREF, false, true);
  checkPref(BUILT_IN_ROOT_PREF, false, true);
});

// Disabling never sets the built-in root pref, so it must stay unlocked.
add_task(async function test_disabled_live_removal() {
  info("Applying CompressionDictionaryTransportEnabled: false");
  await waitForLivePolicyUpdate({
    CompressionDictionaryTransportEnabled: false,
  });

  checkPref(ENABLE_PREF, true, false);
  checkPref(BUILT_IN_ROOT_PREF, false, true);

  info("Removing CompressionDictionaryTransportEnabled");
  await waitForLivePolicyUpdate({});

  checkPref(ENABLE_PREF, false, true);
  checkPref(BUILT_IN_ROOT_PREF, false, true);
});

add_task(async function test_live_update_true_to_false() {
  await waitForLivePolicyUpdate({
    CompressionDictionaryTransportEnabled: true,
  });
  checkPref(ENABLE_PREF, true, true);
  checkPref(BUILT_IN_ROOT_PREF, true, false);

  info("Live-updating CompressionDictionaryTransportEnabled to false");
  await waitForLivePolicyUpdate({
    CompressionDictionaryTransportEnabled: false,
  });
  checkPref(ENABLE_PREF, true, false);
  checkPref(BUILT_IN_ROOT_PREF, false, true);

  await waitForLivePolicyUpdate({});
  checkPref(ENABLE_PREF, false, true);
  checkPref(BUILT_IN_ROOT_PREF, false, true);
});
