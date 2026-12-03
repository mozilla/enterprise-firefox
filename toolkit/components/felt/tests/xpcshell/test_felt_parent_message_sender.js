/* Any copyright is dedicated to the Public Domain.
 * http://creativecommons.org/publicdomain/zero/1.0/ */

"use strict";

// FeltParent:* messages are sent by parent-process code through the
// Services.cpmm loopback. Felt must ignore the same messages when a content
// process sends them.
//
// Likewise the FeltProcess actor is parent process only: a content process
// must not be able to reach FeltProcessParent, it has to go through
// FeltWindowParent (see test_felt_window_parent_sender.js).

const { Felt } = ChromeUtils.importESModule(
  "moz-src:///toolkit/components/felt/Felt.sys.mjs"
);
const { XPCShellContentUtils } = ChromeUtils.importESModule(
  "resource://testing-common/XPCShellContentUtils.sys.mjs"
);
const { FeltProcessParent } = ChromeUtils.importESModule(
  "chrome://felt/content/FeltProcessParent.sys.mjs"
);
const { sinon } = ChromeUtils.importESModule(
  "resource://testing-common/Sinon.sys.mjs"
);
const { TestUtils } = ChromeUtils.importESModule(
  "resource://testing-common/TestUtils.sys.mjs"
);

XPCShellContentUtils.init(this);

const MESSAGE = "FeltParent:ForceFeltFocus";

let gFelt;

add_setup(function () {
  gFelt = new Felt();
  gFelt._win = { focus: sinon.spy() };
  gFelt.addFeltMessageListeners();
  registerCleanupFunction(() => gFelt.removeFeltMessageListeners());
});

// Resolves once ppmm has dispatched the next MESSAGE, by which point the
// Felt listener registered before this one has already handled it.
function waitForDispatch() {
  return new Promise(resolve => {
    let listener = {
      receiveMessage(message) {
        Services.ppmm.removeMessageListener(MESSAGE, listener);
        resolve(message.target.isInProcess);
      },
    };
    Services.ppmm.addMessageListener(MESSAGE, listener);
  });
}

add_task(async function test_content_process_message_ignored() {
  gFelt._win.focus.resetHistory();
  let page = await XPCShellContentUtils.loadContentPage("about:blank", {
    remote: true,
  });

  let dispatched = waitForDispatch();
  await page.spawn([MESSAGE], name => {
    Services.cpmm.sendAsyncMessage(name, {});
  });
  ok(!(await dispatched), "Message came from a content process");
  ok(gFelt._win.focus.notCalled, "Felt ignored the content process message");

  await page.close();
});

add_task(async function test_parent_process_message_handled() {
  gFelt._win.focus.resetHistory();

  let dispatched = waitForDispatch();
  Services.cpmm.sendAsyncMessage(MESSAGE, {});
  ok(await dispatched, "Message came through the in-process loopback");
  ok(gFelt._win.focus.calledOnce, "Felt handled the parent process message");
});

// Mirrors JSPROCESSACTORS.FeltProcess in ActorManagerParent.sys.mjs, which is
// only registered when running as the Felt UI.
function registerFeltProcessActor() {
  ChromeUtils.registerProcessActor("FeltProcess", {
    parent: {
      esModuleURI: "chrome://felt/content/FeltProcessParent.sys.mjs",
    },
    includeParent: true,
    remoteTypes: ["parent"],
  });
  registerCleanupFunction(() =>
    ChromeUtils.unregisterProcessActor("FeltProcess")
  );
}

add_task(async function test_content_process_cannot_reach_felt_process() {
  registerFeltProcessActor();
  let receiveMessage = sinon.stub(
    FeltProcessParent.prototype,
    "receiveMessage"
  );
  registerCleanupFunction(() => receiveMessage.restore());

  let page = await XPCShellContentUtils.loadContentPage("about:blank", {
    remote: true,
  });
  let result = await page.spawn([], () => {
    try {
      ChromeUtils.domProcessChild
        .getActor("FeltProcess")
        .sendAsyncMessage("FeltChild:StartFirefox", {
          one_time_token: "bogus",
          isUnlock: true,
        });
      return { sent: true };
    } catch (e) {
      return { sent: false, name: e.name };
    }
  });
  ok(!result.sent, "Content process cannot get the FeltProcess actor");
  equal(result.name, "NotSupportedError", "getActor() refused the remote type");
  await page.close();

  // The parent process itself still reaches FeltProcessParent.
  ChromeUtils.domProcessChild
    .getActor("FeltProcess")
    .sendAsyncMessage("FeltChild:StartFirefox", {});
  await TestUtils.waitForCondition(
    () => receiveMessage.called,
    "Parent process message reached FeltProcessParent"
  );
  equal(receiveMessage.callCount, 1, "Only one message was received");
  equal(
    receiveMessage.firstCall.args[0].name,
    "FeltChild:StartFirefox",
    "The received message is the parent process one"
  );
});
