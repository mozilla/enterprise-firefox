/* Any copyright is dedicated to the Public Domain.
 * http://creativecommons.org/publicdomain/zero/1.0/ */

"use strict";

// FeltWindowParent only forwards FeltChild:StartFirefox to FeltProcess when it
// comes from the console origin loaded in the Felt SSO browser, and only with
// a one-time token. Anything else is rejected and reported to Felt as a
// FeltParent:FirefoxLaunchFailure with errorType "invalidLoginSource".

const { FeltWindowParent } = ChromeUtils.importESModule(
  "chrome://felt/content/FeltWindowParent.sys.mjs"
);
const { ConsoleClient, CONSOLE_ADDRESS_PREF } = ChromeUtils.importESModule(
  "moz-src:///toolkit/components/enterprise/modules/ConsoleClient.sys.mjs"
);
const { sinon } = ChromeUtils.importESModule(
  "resource://testing-common/Sinon.sys.mjs"
);

const CONSOLE = "https://console.example.com";
const FELT_WINDOW_URI = "chrome://felt/content/felt.xhtml";
const START_FIREFOX = "FeltChild:StartFirefox";
const LAUNCH_FAILURE = "FeltParent:FirefoxLaunchFailure";
const FLUSH = "FeltTest:Flush";

const VALID_DATA = {
  one_time_token: "one-time-token",
  user_id: "user-id",
  email: "user@example.com",
  posture: { edr_agents: [] },
};

let gFailures = [];
const gFailureListener = {
  receiveMessage(message) {
    gFailures.push({
      isInProcess: message.target.isInProcess,
      data: message.data,
    });
  },
};

add_setup(function () {
  Services.prefs.setStringPref(CONSOLE_ADDRESS_PREF, CONSOLE);
  ConsoleClient._consoleUriReadyPromise = null;
  Services.ppmm.addMessageListener(LAUNCH_FAILURE, gFailureListener);
  registerCleanupFunction(() => {
    Services.ppmm.removeMessageListener(LAUNCH_FAILURE, gFailureListener);
    Services.prefs.clearUserPref(CONSOLE_ADDRESS_PREF);
    ConsoleClient._consoleUriReadyPromise = null;
  });
});

function contentPrincipal(spec) {
  return Services.scriptSecurityManager.createContentPrincipal(
    Services.io.newURI(spec),
    {}
  );
}

// Builds a FeltWindowParent whose browsingContext and manager are faked, so
// the sender (embedder and principal) can be chosen by the test.
function makeActor({
  embedder = {
    id: "browser",
    ownerDocument: { documentURI: `${FELT_WINDOW_URI}?some=query` },
  },
  principal = contentPrincipal(`${CONSOLE}/sso/callback`),
} = {}) {
  const processActor = { receiveMessage: sinon.stub().resolves() };
  const actor = new FeltWindowParent();
  Object.defineProperty(actor, "browsingContext", {
    value: {
      top: {
        embedderElement: embedder,
        embedderWindowGlobal: {
          domProcess: {
            getActor(name) {
              equal(name, "FeltProcess", "Forwards to FeltProcess");
              return processActor;
            },
          },
        },
      },
    },
  });
  Object.defineProperty(actor, "manager", {
    value: { documentPrincipal: principal },
  });
  return { actor, processActor };
}

// Resolves once every message sent before it through the loopback has been
// dispatched.
function flushLoopback() {
  return new Promise(resolve => {
    const listener = {
      receiveMessage() {
        Services.ppmm.removeMessageListener(FLUSH, listener);
        resolve();
      },
    };
    Services.ppmm.addMessageListener(FLUSH, listener);
    Services.cpmm.sendAsyncMessage(FLUSH, {});
  });
}

async function deliver(actor, name, data) {
  gFailures = [];
  await actor.receiveMessage({ name, data });
  await flushLoopback();
  return gFailures;
}

async function checkRejected(actorOptions, name, data, description) {
  const { actor, processActor } = makeActor(actorOptions);
  const failures = await deliver(actor, name, data);
  ok(processActor.receiveMessage.notCalled, `${description}: not forwarded`);
  equal(failures.length, 1, `${description}: one launch failure reported`);
  ok(failures[0]?.isInProcess, `${description}: reported by the parent`);
  equal(
    failures[0]?.data?.errorType,
    "invalidLoginSource",
    `${description}: reported as invalidLoginSource`
  );
}

add_task(async function test_valid_message_forwarded() {
  const { actor, processActor } = makeActor();
  const failures = await deliver(actor, START_FIREFOX, {
    ...VALID_DATA,
    isUnlock: true,
    extra: "dropped",
  });
  equal(failures.length, 0, "No launch failure reported");
  ok(processActor.receiveMessage.calledOnce, "Forwarded to FeltProcess");
  deepEqual(
    processActor.receiveMessage.firstCall.args[0],
    { name: START_FIREFOX, data: VALID_DATA },
    "Only the login fields are forwarded, isUnlock is dropped"
  );
});

add_task(async function test_unexpected_message_name() {
  await checkRejected({}, "FeltChild:Bogus", VALID_DATA, "Unknown message");
});

add_task(async function test_bogus_payload() {
  const payloads = [
    [undefined, "No data"],
    [{}, "Empty data"],
    [{ ...VALID_DATA, one_time_token: undefined }, "No token"],
    [{ ...VALID_DATA, one_time_token: "" }, "Empty token"],
    [{ ...VALID_DATA, one_time_token: 42 }, "Number token"],
    [{ ...VALID_DATA, one_time_token: { token: "x" } }, "Object token"],
    [{ ...VALID_DATA, one_time_token: ["x"] }, "Array token"],
  ];
  for (const [data, description] of payloads) {
    await checkRejected({}, START_FIREFOX, data, description);
  }
});

add_task(async function test_bogus_origin() {
  const principals = [
    [contentPrincipal("https://evil.example.com/sso/callback"), "Other host"],
    [contentPrincipal("https://sub.console.example.com/"), "Subdomain"],
    [contentPrincipal("http://console.example.com/sso/callback"), "Plain http"],
    [contentPrincipal("https://console.example.com:8443/"), "Other port"],
    [Services.scriptSecurityManager.getSystemPrincipal(), "System principal"],
    [Services.scriptSecurityManager.createNullPrincipal({}), "Null principal"],
    [null, "No principal"],
  ];
  for (const [principal, description] of principals) {
    await checkRejected({ principal }, START_FIREFOX, VALID_DATA, description);
  }
});

add_task(async function test_bogus_embedder() {
  const embedders = [
    [null, "No embedder"],
    [
      {
        id: "not-browser",
        ownerDocument: { documentURI: FELT_WINDOW_URI },
      },
      "Other browser in the Felt window",
    ],
    [
      {
        id: "browser",
        ownerDocument: {
          documentURI: "chrome://browser/content/browser.xhtml",
        },
      },
      "SSO browser id in another window",
    ],
    [
      {
        id: "browser",
        ownerDocument: { documentURI: `${FELT_WINDOW_URI}.evil` },
      },
      "Lookalike Felt window URI",
    ],
  ];
  for (const [embedder, description] of embedders) {
    await checkRejected({ embedder }, START_FIREFOX, VALID_DATA, description);
  }
});
