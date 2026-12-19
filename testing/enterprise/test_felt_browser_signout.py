#!/usr/bin/env python3
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

import os
import sys
import time
import uuid

sys.path.append(os.path.dirname(__file__))

from base_test import Environment
from felt_tests import FeltTests
from marionette_driver import errors


class BaseBrowserSignout(FeltTests):
    def get_private_cookies(self):
        self._driver.set_context("chrome")
        private_cookies = self._driver.execute_script(
            """
            const { FeltCommon } = ChromeUtils.importESModule("chrome://felt/content/FeltCommon.sys.mjs");
            console.debug(`Checking private cookies for browsing ID: ${FeltCommon.PRIVATE_BROWSING_ID}`);
            return Services.cookies.getCookiesWithOriginAttributes(
              JSON.stringify({
                privateBrowsingId: FeltCommon.PRIVATE_BROWSING_ID,
              })
            );
            """,
        )
        self._driver.set_context("content")
        return private_cookies

    def _do_signout(self):
        self.assert_user_signed_in(env=Environment.FIREFOX)
        # Cache email for later use in prefilled email input field assertion
        user = self.get_logged_in_user_info(env=Environment.FIREFOX)
        self._signed_in_email = user["email"]

        self._accept_signout_dialog()

        # This is not true but it will make sure the harness does not try to
        # cleanup the browser and we can then make sure that our self-closing
        # is correct.
        self._manually_closed_child = True

        # Set new cookie on server side
        self.cookie_name.value = str(uuid.uuid1()).split("-")[0]
        self.cookie_value.value = str(uuid.uuid4()).split("-")[4]

        # Verify felt authentication window reloaded
        self.await_felt_auth_window()
        self.force_window()
        self.await_signout_settled()

        # Verify no user signed in in Felt
        self.assert_user_signed_out(env=Environment.FELT)

        # Verify no cookies from the previous sign in session
        cookies = self.get_private_cookies()
        assert len(cookies) == 0, f"No private cookies, found {len(cookies)}"

    def await_signout_settled(self):
        """Wait until the sign-in window has finished tearing down the
        previous session, which may outlast the browser."""
        self._driver.set_context("chrome")
        try:
            self._longwait.until(
                lambda _: self._driver.execute_script(
                    """
                    const { FeltCommon } = ChromeUtils.importESModule(
                        "chrome://felt/content/FeltCommon.sys.mjs"
                    );
                    return FeltCommon.pendingSignOut === null;
                    """
                )
            )
        finally:
            self._driver.set_context("content")

    def _accept_signout_dialog(self):
        """Sign out through the enterprise panel's signout dialog.

        Returns the time.monotonic() value taken just before the confirmation
        click, as the round trips that follow can wait for the browser to exit.
        """
        self._child_driver.set_context("chrome")

        self._logger.info("Clicking enterprise badge to open enterprise panel")
        self.get_elem_child("#enterprise-badge-toolbar-button").click()

        # Making sure we get to handle the Signout dialog
        assert (
            self._child_driver.session_capabilities.get("unhandledPromptBehavior")
            == "ignore"
        ), "Driver should not auto-handle prompt"

        self._logger.info("Clicking signout button in enterprise panel")
        self.get_elem_child(".panelUI-enterprise__sign-out-btn").click()

        self._logger.info("Waiting for the custom signout dialog to open")
        self._child_wait.until(
            lambda _: self._child_driver.execute_script(
                """
                try {
                    const dialog = document.getElementById('window-modal-dialog');
                    return (dialog?.open && dialog.querySelector(".dialogFrame")
                        ?.contentDocument
                        ?.getElementById("enterpriseCloseDialog")
                        ?.getButton('accept') !== null);
                } catch (e) {
                    return false;
                }
                """
            )
        )

        self._logger.info(
            "Signing out the user by clicking the Signout button in the custom signout dialog"
        )
        confirmed_at = time.monotonic()
        self._child_driver.execute_script(
            """
            document.getElementById("window-modal-dialog")
                .querySelector(".dialogFrame")
                .contentDocument
                .getElementById("enterpriseCloseDialog")
                .getButton("accept")
                .click();
            """
        )

        try:
            self._child_driver.set_context("content")
        except (
            errors.InvalidSessionIdException,
            errors.NoSuchWindowException,
            errors.TimeoutException,
            OSError,
        ):
            # The child browser quits immediately after the signout dialog is
            # accepted, so the connection may already be closed by the time we
            # reset its context. _child_driver is not used after this point.
            pass

        return confirmed_at

    def run_perform_signout(self):
        self.connect_child_browser(
            capabilities={
                # Do not auto-handle prompts.
                "unhandledPromptBehavior": "ignore"
            }
        )
        self._do_signout()

    def run_prefilled_email_submit(self):
        self._driver.set_context("chrome")
        email = self.get_elem("#felt-form__email").get_property("value")
        assert email == self._signed_in_email, (
            "Expected email to be pre-filled after signout"
        )

        self._logger.info("Submitting prefilled email by clicking")
        btn = self.get_elem("#felt-form__sign-in-btn")
        btn.click()

        self._driver.set_context("content")

    def run_load_sso(self):
        self.force_window()
        self.run_wait_until_sso_loaded()

    def run_perform_sso_auth(self):
        self.force_window()
        self.run_felt_perform_sso_auth()
        # We will be restarting again
        self._manually_closed_child = False

    def run_new_browser(self):
        self.connect_child_browser()

    def run_new_browser_new_tab(self):
        self.open_tab_child(f"http://localhost:{self.sso_port}/sso_page")

        expected_cookie = list(
            filter(
                lambda x: (
                    x["name"] == self.cookie_name.value
                    and x["value"] == self.cookie_value.value
                ),
                self._child_driver.get_cookies(),
            )
        )

        assert len(expected_cookie) == 1, (
            f"Cookie {self.cookie_name} was properly set on Firefox started by FELT, found {expected_cookie}"
        )


class BrowserSignout(BaseBrowserSignout):
    def test_browser_signout(self):
        super().run_felt_base()
        self.run_perform_signout()
        self.run_prefilled_email_submit()
        self.run_load_sso()
        self.run_perform_sso_auth()
        self.run_new_browser()
        self.run_new_browser_new_tab()
