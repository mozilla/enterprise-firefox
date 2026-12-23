/* Any copyright is dedicated to the Public Domain.
 * http://creativecommons.org/publicdomain/zero/1.0/ */

"use strict";

const BLOCKED_URL = "about:profiles";

add_task(async function test_legacy_page_has_short_description() {
  await SpecialPowers.pushPrefEnv({
    set: [["security.certerrors.felt-privacy-v1", false]],
  });

  await BrowserTestUtils.withNewTab(
    { gBrowser, url: "about:blank" },
    async browser => {
      BrowserTestUtils.startLoadingURIString(browser, BLOCKED_URL);
      await BrowserTestUtils.browserLoaded(browser, false, BLOCKED_URL, true);
      await SpecialPowers.spawn(browser, [], async function () {
        const doc = content.document;
        Assert.ok(
          doc.documentURI.startsWith(
            "about:neterror?e=blockedByPolicyEnterprise"
          ),
          "Should be showing the blockedByPolicyEnterprise error page"
        );

        const shortDesc = await ContentTaskUtils.waitForCondition(
          () => doc.querySelector("#errorShortDesc > span"),
          "Wait for the short description"
        );
        Assert.equal(
          shortDesc.dataset.l10nId,
          "fp-neterror-blocked-by-policy-intro",
          "Correct short description is set"
        );
        await ContentTaskUtils.waitForCondition(
          () => shortDesc.textContent,
          "Wait for the short description to be localized"
        );
      });
    }
  );
});
