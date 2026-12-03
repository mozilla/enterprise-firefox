/* Any copyright is dedicated to the Public Domain.
 * http://creativecommons.org/publicdomain/zero/1.0/ */

"use strict";

// Bug 2027006: a Felt browser applies the console policies the Felt UI passed
// to it instead of fetching them at startup, and falls back to fetching when
// nothing was passed.

const policiesSvc = Services.policies;
const policiesObs = policiesSvc.QueryInterface(Ci.nsIObserver);
const CONSOLE_POLICIES = { SecurityLogging: { Download: { Enabled: true } } };

function startAsFeltBrowser(startupPoliciesJson) {
  const realFelt = Services.felt;
  Object.defineProperty(Services, "felt", {
    configurable: true,
    value: {
      isFeltBrowser: () => true,
      takeStartupPolicies: () => startupPoliciesJson,
      performSignout() {},
    },
  });
  try {
    Services.obs.notifyObservers(null, "EnterprisePolicies:Reset");
    policiesObs.observe(null, "policies-startup", null);
  } finally {
    Object.defineProperty(Services, "felt", {
      configurable: true,
      value: realFelt,
    });
  }
}

add_task(async function test_uses_policies_passed_by_felt() {
  EnterprisePolicyTesting.remotePoliciesStub.resetHistory();
  EnterprisePolicyTesting.remotePoliciesStub.callsFake(() =>
    Promise.reject(new Error("The startup fetch must not run"))
  );

  startAsFeltBrowser(JSON.stringify({ policies: CONSOLE_POLICIES }));

  Assert.ok(
    EnterprisePolicyTesting.remotePoliciesStub.notCalled,
    "The console is not fetched at startup"
  );
  Assert.equal(
    policiesSvc.status,
    Ci.nsIEnterprisePolicies.ACTIVE,
    "The engine is ACTIVE with the passed policies"
  );
  Assert.deepEqual(
    policiesSvc.getActivePolicies(),
    CONSOLE_POLICIES,
    "The passed policies are applied"
  );

  EnterprisePolicyTesting.stubRemotePolicies({ policies: {} });
});

add_task(async function test_fetches_when_nothing_passed() {
  EnterprisePolicyTesting.stubRemotePolicies({
    policies: CONSOLE_POLICIES,
  });

  startAsFeltBrowser("");

  Assert.ok(
    EnterprisePolicyTesting.remotePoliciesStub.called,
    "The console is fetched at startup when Felt passed nothing"
  );
  Assert.deepEqual(
    policiesSvc.getActivePolicies(),
    CONSOLE_POLICIES,
    "The fetched policies are applied"
  );

  EnterprisePolicyTesting.stubRemotePolicies({ policies: {} });
});
