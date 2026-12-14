/* Any copyright is dedicated to the Public Domain.
 * http://creativecommons.org/publicdomain/zero/1.0/ */

"use strict";

const { EnterpriseStorageManager } = ChromeUtils.importESModule(
  "moz-src:///services/fxaccounts/EnterpriseAccountsStorage.sys.mjs"
);
const { ConsoleClient } = ChromeUtils.importESModule(
  "moz-src:///toolkit/components/enterprise/modules/ConsoleClient.sys.mjs"
);
const {
  FXA_PWDMGR_PLAINTEXT_FIELDS,
  FXA_PWDMGR_REAUTH_ALLOWLIST,
  FXA_PWDMGR_SECURE_FIELDS,
} = ChromeUtils.importESModule(
  "resource://gre/modules/FxAccountsCommon.sys.mjs"
);

function makeAccountData() {
  return {
    uid: "uid",
    email: "someone@somewhere.com",
    verified: true,
    sessionToken: "session-token",
    scopedKeys: { sync: "key" },
  };
}

async function makeStorage(accountData) {
  const sandbox = sinon.createSandbox();
  sandbox.stub(ConsoleClient, "getFxAccountData").resolves(accountData);
  const sm = new EnterpriseStorageManager();
  sm.initialize();
  await sm.getAccountData();
  sandbox.restore();
  return sm;
}

function dropCredentialsUpdate() {
  const updateData = {};
  for (const field of [
    ...FXA_PWDMGR_PLAINTEXT_FIELDS,
    ...FXA_PWDMGR_SECURE_FIELDS,
  ]) {
    if (!FXA_PWDMGR_REAUTH_ALLOWLIST.has(field)) {
      updateData[field] = null;
    }
  }
  return updateData;
}

add_task(async function test_update_known_fields() {
  const sm = await makeStorage(makeAccountData());
  await sm.updateAccountData({ email: "new@somewhere.com" });
  Assert.equal((await sm.getAccountData(["email"])).email, "new@somewhere.com");

  await sm.updateAccountData({ sessionToken: null, scopedKeys: null });
  const selected = await sm.getAccountData(["sessionToken", "scopedKeys"]);
  Assert.strictEqual(selected.sessionToken, undefined);
  Assert.strictEqual(selected.scopedKeys, undefined);
});

add_task(async function test_update_rejects_unknown_field() {
  const sm = await makeStorage(makeAccountData());
  await Assert.rejects(
    sm.updateAccountData({ email: "other@somewhere.com", foo: "bar" }),
    /unexpected field 'foo'/,
    "Unknown fields are rejected"
  );
  const data = await sm.getAccountData();
  Assert.equal(data.email, "someone@somewhere.com", "Update wasn't applied");
  Assert.ok(!("foo" in data));
});

add_task(async function test_update_null_unknown_field() {
  const sm = await makeStorage({ ...makeAccountData(), kSync: "legacy" });
  await sm.updateAccountData({ kSync: null });
  const data = await sm.getAccountData();
  Assert.ok(!("kSync" in data), "Deprecated field was deleted");
  Assert.equal(data.sessionToken, "session-token");
});

add_task(async function test_update_rejects_proto_field() {
  const sm = await makeStorage(makeAccountData());
  const update = JSON.parse(
    '{"__proto__": {"sessionToken": "other-token", "scopedKeys": {"sync": "other-key"}}}'
  );
  await Assert.rejects(
    sm.updateAccountData(update),
    /unexpected field '__proto__'/,
    "__proto__ is rejected"
  );

  await sm.updateAccountData(dropCredentialsUpdate());
  const selected = await sm.getAccountData(["sessionToken", "scopedKeys"]);
  Assert.strictEqual(selected.sessionToken, undefined);
  Assert.strictEqual(selected.scopedKeys, undefined);
});

add_task(async function test_drop_credentials() {
  const sm = await makeStorage(makeAccountData());
  await sm.updateAccountData(dropCredentialsUpdate());

  Assert.deepEqual(await sm.getAccountData(), {
    uid: "uid",
    email: "someone@somewhere.com",
    verified: true,
  });
  const selected = await sm.getAccountData(["sessionToken", "scopedKeys"]);
  Assert.strictEqual(selected.sessionToken, undefined);
  Assert.strictEqual(selected.scopedKeys, undefined);
});
