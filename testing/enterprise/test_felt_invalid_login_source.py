#!/usr/bin/env python3
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

import os
import sys

sys.path.append(os.path.dirname(__file__))

from felt_tests import FeltTests


class FeltInvalidLoginSource(FeltTests):
    def test_felt_invalid_login_source(self):
        # The console callback page carries a non-string one-time token.
        # FeltWindowParent rejects it and sends FeltParent:FirefoxLaunchFailure
        # with errorType "invalidLoginSource". This happens while the Felt
        # window is still shown, before any transition to background.
        self.callback_bogus_token.value = 1
        # Not expect_new_felt_auth_window(): Felt reloads the same window with the error.
        self.run_felt_base()
        # The token is rejected, so no browser is ever spawned.
        self._manually_closed_child = True

        self._driver.set_context("chrome")
        error_msg = self.get_elem(".felt-error-invalid-login-source")

        self.callback_bogus_token.value = 0
        assert error_msg.is_displayed(), "invalidLoginSource error is shown"
