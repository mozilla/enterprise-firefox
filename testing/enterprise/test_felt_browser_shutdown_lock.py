#!/usr/bin/env python3
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

import os
import sys

sys.path.append(os.path.dirname(__file__))

from base_test import Environment
from felt_tests import FeltKeyStoreStub, FeltTests

PREF_LOCKING_SHUTDOWN = "enterprise.locking.shutdown"
PREF_PROMPT_ON_SIGNOUT = "enterprise.prompt_on_signout"


class BrowserShutdownLock(FeltKeyStoreStub, FeltTests):
    """Verify the lock-vs-signout decision when closing a FELT browser.

    The distinguishing signal is whether a server signout is posted (a lock
    must not sign out) and whether an encrypted resume token is persisted by
    FELT. Both are asserted here, with and without the confirmation prompt.
    """

    def _trigger_browser_closure(self):
        """Fire quit-application-requested, which BrowserGlue routes to the
        enterprise lock/signout flow for a FELT browser."""
        self._child_driver.set_context("chrome")
        self._manually_closed_child = True
        self._child_driver.execute_script(
            """
            let cancelQuit = Cc["@mozilla.org/supports-PRBool;1"]
                .createInstance(Ci.nsISupportsPRBool);
            Services.obs.notifyObservers(cancelQuit, "quit-application-requested", null);
            // The enterprise flow cancels this quit and drives shutdown itself;
            // only quit here if nothing claimed it.
            if (!cancelQuit.data) {
                Services.startup.quit(Ci.nsIAppStartup.eAttemptQuit);
            }
            """
        )

    def _wait_for_close_dialog(self):
        self._child_wait.until(
            lambda _: self._child_driver.execute_script(
                """
                try {
                    const dialog = document.getElementById('window-modal-dialog');
                    return !!(dialog?.open && dialog.querySelector(".dialogFrame")
                        ?.contentDocument
                        ?.getElementById("enterpriseCloseDialog")
                        ?.getButton('accept'));
                } catch (e) {
                    return false;
                }
                """
            )
        )

    def _assert_close_dialog_content(
        self, expected_message, expected_reauth, expected_accept
    ):
        self._wait_for_close_dialog()
        # Fluent sets the accept label asynchronously, after the dialog loads.
        self._child_wait.until(
            lambda _: self._child_driver.execute_script(
                """
                return document.getElementById('window-modal-dialog')
                    .querySelector('.dialogFrame').contentDocument
                    .getElementById('enterpriseCloseDialog')
                    .getButton('accept').label === arguments[0];
                """,
                script_args=[expected_accept],
            ),
            message=f"Accept button label never became {expected_accept!r}",
        )
        content = self._child_driver.execute_script(
            """
            const doc = document.getElementById('window-modal-dialog')
                .querySelector('.dialogFrame').contentDocument;
            return {
                title: doc.getElementById('infoTitle').textContent,
                message: doc.getElementById('infoBody').textContent,
                reauth: doc.getElementById('infoReauth').textContent,
            };
            """
        )
        assert content["title"] == "Close Firefox Enterprise?", (
            f"Unexpected dialog title: {content['title']!r}"
        )
        assert content["message"] == expected_message, (
            f"Unexpected dialog message: {content['message']!r}"
        )
        assert content["reauth"] == expected_reauth, (
            f"Unexpected dialog reauth: {content['reauth']!r}"
        )

    def _accept_close_dialog(self):
        self._wait_for_close_dialog()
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

    def _begin_close_test(self, *, locking_enabled, prompt_enabled):
        """Sign in, set the locking/prompt prefs, and assert no signout yet.

        Returns the child browser pid for _settle_after_child_exit."""
        self._prepare_felt_keystore()
        browser_pid = self._start_signed_in()
        self._set_locking_pref(PREF_LOCKING_SHUTDOWN, locking_enabled)
        self._child_driver.set_pref(PREF_PROMPT_ON_SIGNOUT, prompt_enabled)
        assert self.signout_count.value == 0, "No signout should have been posted yet"
        return browser_pid

    def _assert_locked(self):
        """Assert the close locked the session: no signout, resume token kept."""
        self._await_felt_locking_token(
            True, "Locking must persist an encrypted resume token"
        )
        assert self.signout_count.value == 0, (
            f"Locking must not post a signout, got {self.signout_count.value}"
        )

    def _assert_signed_out(self):
        """Assert the close signed out: exactly one signout, no token left behind."""
        assert self.signout_count.value == 1, (
            f"Expected exactly 1 signout request, got {self.signout_count.value}"
        )
        self._await_felt_locking_token(
            False, "Signing out must not leave a resume token behind"
        )
        self.assert_user_signed_out(env=Environment.FELT)

    def test_shutdown_lock_persists_session_without_signout(self):
        """Locking enabled, prompt disabled: closing locks (no signout, token kept)."""
        browser_pid = self._begin_close_test(locking_enabled=True, prompt_enabled=False)

        self._trigger_browser_closure()
        self._settle_after_child_exit(browser_pid)

        self._assert_locked()

    def test_shutdown_signout_when_locking_disabled(self):
        """Locking disabled, prompt disabled: closing signs out (no token kept)."""
        browser_pid = self._begin_close_test(
            locking_enabled=False, prompt_enabled=False
        )

        self._trigger_browser_closure()
        self._settle_after_child_exit(browser_pid)

        self._assert_signed_out()

    def test_prompt_lock_dialog_accept_locks(self):
        """Locking enabled, prompt enabled: dialog shows lock wording; accept locks."""
        browser_pid = self._begin_close_test(locking_enabled=True, prompt_enabled=True)

        self._trigger_browser_closure()
        self._assert_close_dialog_content(
            expected_message="Your session will be locked.",
            expected_reauth="You can resume your session after authenticating on this device.",
            expected_accept="Close and lock",
        )
        self._accept_close_dialog()
        self._settle_after_child_exit(browser_pid)

        self._assert_locked()

    def test_prompt_signout_dialog_accept_signs_out(self):
        """Locking disabled, prompt enabled: dialog shows signout wording; accept signs out."""
        browser_pid = self._begin_close_test(locking_enabled=False, prompt_enabled=True)

        self._trigger_browser_closure()
        self._assert_close_dialog_content(
            expected_message="You’re about to sign out of Firefox Enterprise and end your session.",
            expected_reauth="To use Firefox Enterprise again, you’ll need to reauthenticate through your organization’s SSO provider.",
            expected_accept="Close and sign out",
        )
        self._accept_close_dialog()
        self._settle_after_child_exit(browser_pid)

        self._assert_signed_out()
