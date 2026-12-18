#!/usr/bin/env python3
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

import os
import sys

sys.path.append(os.path.dirname(__file__))

from felt_browser_starts import FeltStartsBrowser


class BrowserPrivateBrowsingAvailability(FeltStartsBrowser):
    def get_cookie_values(self, private):
        self._child_driver.set_context("chrome")
        try:
            return self._child_driver.execute_script(
                """
                const attrs = arguments[0] ? { privateBrowsingId: 1 } : {};
                return Services.cookies
                  .getCookiesFromHost("localhost", attrs)
                  .map(c => [c.name, c.value]);
                """,
                script_args=(private,),
            )
        finally:
            self._child_driver.set_context("content")

    def run_private_browsing_availability(self, policy_value, expect_autostart):
        self.policy_private_browsing_availability.value = policy_value
        self.run_felt_base()
        self.connect_child_browser()

        autostart = self.get_pref_child("browser.privatebrowsing.autostart", "Bool")
        assert autostart == expect_autostart, (
            f"Expected autostart {expect_autostart} with policy {policy_value}, got {autostart}"
        )

        expected = [self.cookie_name.value, self.cookie_value.value]
        in_private = expected in self.get_cookie_values(True)
        in_normal = expected in self.get_cookie_values(False)
        assert in_private == expect_autostart, (
            f"Cookie in private jar: {in_private}, expected {expect_autostart}"
        )
        assert in_normal != expect_autostart, (
            f"Cookie in non-private jar: {in_normal}, expected {not expect_autostart}"
        )

    def test_private_browsing_available(self):
        self.run_private_browsing_availability(0, False)

    def test_private_browsing_disabled(self):
        self.run_private_browsing_availability(1, False)

    def test_private_browsing_forced(self):
        self.run_private_browsing_availability(2, True)
