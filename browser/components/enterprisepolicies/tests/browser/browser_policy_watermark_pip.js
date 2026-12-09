/* Any copyright is dedicated to the Public Domain.
 * http://creativecommons.org/publicdomain/zero/1.0/ */
"use strict";

const PIP_PAGE_URL =
  "http://mochi.test:8888/browser/browser/components/enterprisepolicies/tests/browser/policy_watermark_pip.html";

const MATCHING_POLICY = {
  policies: {
    Watermark: {
      Match: ["*://mochi.test/*policy_watermark_pip*"],
      Copy: "CONFIDENTIAL",
    },
  },
};

const NON_MATCHING_POLICY = {
  policies: {
    Watermark: {
      Match: ["*://nomatch.example.com/*"],
      Copy: "CONFIDENTIAL",
    },
  },
};

async function openPip(browser) {
  let domWindowOpened = BrowserTestUtils.domWindowOpenedAndLoaded(null);
  await SpecialPowers.spawn(browser, [], async () => {
    let video = content.document.getElementById("video");
    content.windowUtils.dispatchEventToChromeOnly(
      video,
      new content.CustomEvent("MozTogglePictureInPicture", { bubbles: true })
    );
    await ContentTaskUtils.waitForCondition(
      () => video.isCloningElementVisually,
      "Video is being cloned visually"
    );
  });
  return domWindowOpened;
}

async function closePip(pipWin) {
  let closed = BrowserTestUtils.domWindowClosed(pipWin);
  pipWin.close();
  await closed;
}

function pipBrowser(pipWin) {
  return pipWin.document.getElementById("browser");
}

function isPipShowingWatermark(pipWin) {
  return SpecialPowers.spawn(pipBrowser(pipWin), [], async () => {
    let actor = content.windowGlobalChild.getExistingActor("WatermarkPolicy");
    return actor?.isShowingWatermark ?? false;
  });
}

add_task(async function test_pip_watermark_shown_for_matching_parent() {
  await setupPolicyEngineWithJson(MATCHING_POLICY);

  await BrowserTestUtils.withNewTab(
    { gBrowser, url: PIP_PAGE_URL },
    async browser => {
      let pipWin = await openPip(browser);
      await TestUtils.waitForCondition(
        () => isPipShowingWatermark(pipWin),
        "Watermark is drawn in the Picture-in-Picture player"
      );
      await closePip(pipWin);
    }
  );

  await setupPolicyEngineWithJson("");
});

function pipHasReceivedConfig(pipWin) {
  return SpecialPowers.spawn(pipBrowser(pipWin), [], async () => {
    let actor = content.windowGlobalChild.getExistingActor("WatermarkPolicy");
    return actor?.hasReceivedConfig ?? false;
  });
}

add_task(async function test_pip_watermark_not_shown_for_non_matching_parent() {
  await setupPolicyEngineWithJson(NON_MATCHING_POLICY);

  await BrowserTestUtils.withNewTab(
    { gBrowser, url: PIP_PAGE_URL },
    async browser => {
      let pipWin = await openPip(browser);
      await TestUtils.waitForCondition(
        () => pipHasReceivedConfig(pipWin),
        "Player actor received its configuration"
      );
      ok(
        !(await isPipShowingWatermark(pipWin)),
        "Watermark is not drawn for a non-matching parent"
      );
      await closePip(pipWin);
    }
  );

  await setupPolicyEngineWithJson("");
});
