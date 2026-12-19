#!/usr/bin/env python3
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

import json
import os
import sys
import threading
import time

sys.path.append(os.path.dirname(__file__))

from base_test import Environment
from felt_tests import FeltKeyStoreStub
from test_felt_browser_signout import BaseBrowserSignout

# Under the console signout timeout, so a browser that waits on the console
# fails.
BROWSER_EXIT_BUDGET_S = 8


class BrowserSignoutNetworkStall(FeltKeyStoreStub, BaseBrowserSignout):
    """Signing out from the enterprise panel closes the browser right away even
    when the console does not answer. The sign-in window then shows a signing
    out pane in place of the sign-in form until the previous session has been
    torn down."""

    def tearDown(self):
        # Release a stalled request so the console can serve teardown.
        self.signout_stall.value = 0
        super().tearDown()

    def _is_running(self, pid):
        import psutil

        try:
            return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
        except psutil.NoSuchProcess:
            return False

    def _sign_out_with_stalled_console(self):
        """Sign out from the enterprise panel against a console that does not
        answer, and return the signing out pane once FELT shows it."""
        browser_pid = self._child_driver.session_capabilities["moz:processID"]

        exited_at = []

        def record_exit():
            while self._is_running(browser_pid):
                time.sleep(0.1)
            exited_at.append(time.monotonic())

        # Accepting the dialog can block until the browser exits, so the exit
        # time is recorded from a thread rather than after it returns.
        watcher = threading.Thread(target=record_exit, daemon=True)
        watcher.start()

        self.signout_stall.value = 1
        signout_started = self._accept_signout_dialog()
        self._manually_closed_child = True

        watcher.join(
            timeout=max(0, signout_started + BROWSER_EXIT_BUDGET_S - time.monotonic())
        )
        assert exited_at and exited_at[0] - signout_started <= BROWSER_EXIT_BUDGET_S, (
            f"Browser did not exit within {BROWSER_EXIT_BUDGET_S}s of confirming "
            "signout; it must not wait on the console"
        )

        self.await_felt_auth_window()
        self.force_window()
        # FELT's own DOM is only reachable from chrome; content is the SSO browser.
        self._driver.set_context("chrome")
        try:
            return self.get_elem(".felt-signing-out-pane")
        finally:
            self._driver.set_context("content")

    def _stored_locking_token_emails(self, felt_json):
        """Read from the file, as FELT is not running to be scripted."""
        with open(felt_json) as stored:
            return set(json.loads(stored.read()).get("lockingTokens", {}))

    def test_browser_signout_network_stall(self):
        self.run_felt_base()
        self.connect_child_browser(capabilities={"unhandledPromptBehavior": "ignore"})
        self.assert_user_signed_in(env=Environment.FIREFOX)

        signing_out = self._sign_out_with_stalled_console()
        self._driver.set_context("chrome")
        self.maybe_save_screenshot(Environment.FELT, "signing_out_pane")
        assert not self.find_elem("#felt-form__email").is_displayed(), (
            "Sign-in must stay hidden until the previous session is torn down"
        )
        self._driver.set_context("content")
        assert self.signout_count.value == 0, (
            "Stalled signout should not have completed yet"
        )

        self.await_signout_settled()
        self._driver.set_context("chrome")
        assert not signing_out.is_displayed(), "Signing out pane should be removed"
        self.get_elem("#felt-form__email")
        self._driver.set_context("content")
        assert self.signout_count.value == 0, (
            "The timed out signout should never have reached the console"
        )
        self.assert_user_signed_out(env=Environment.FELT)

    def test_quit_during_stalled_signout_clears_credentials(self):
        self._prepare_felt_keystore()
        self.run_felt_base()
        self.connect_child_browser(capabilities={"unhandledPromptBehavior": "ignore"})
        self.assert_user_signed_in(env=Environment.FIREFOX)
        self._sign_out_with_stalled_console()

        # Stands in for the resume token of a session unlocked from a lock,
        # which the stalled signout has not cleared yet.
        self._driver.set_context("chrome")
        email, felt_json = self._driver.execute_async_script(
            """
            const callback = arguments[arguments.length - 1];
            const { FeltStorage } = ChromeUtils.importESModule(
                "moz-src:///toolkit/components/felt/FeltStorage.sys.mjs"
            );
            const email = FeltStorage.getLastSignedInUser();
            FeltStorage.setLockingToken(email, "resume-token", "user-id")
                .then(() => FeltStorage.flush())
                .then(() => callback([email, FeltStorage.FELT_FILE_PATH]));
            """
        )
        self._driver.set_context("content")
        assert email in self._stored_locking_token_emails(felt_json), (
            "The resume token should be stored before quitting"
        )

        self._driver.quit(in_app=True, clean=False)
        assert email not in self._stored_locking_token_emails(felt_json), (
            "Quitting during a signout must not leave the resume token behind"
        )
        self._driver.start_session(timeout=60)
