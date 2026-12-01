#!/usr/bin/env python3
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.append(os.path.dirname(__file__))

from felt_tests import FeltTests

BANNER = ".felt-browser-error-captive-portal"

# The portal starts on 127.0.0.1 and redirects to localhost, so the notice has
# to follow the navigation rather than keep the host it was opened with. The
# frame is on 127.0.0.1 again, so a notice that tracked subframes would flip
# back.
LANDING_PAGE = """<!DOCTYPE html>
<meta charset="utf-8">
<title>landing</title>
<script>
  addEventListener("message", e => {
    if (e.data == "frame-loaded") {
      document.title = "frame-loaded";
    }
  });
</script>
<iframe src="http://127.0.0.1:%d/frame"></iframe>
"""

FRAME_PAGE = b"""<!DOCTYPE html>
<meta charset="utf-8">
<script>parent.postMessage("frame-loaded", "*");</script>
"""


def _handler(port_holder):
    class Handler(BaseHTTPRequestHandler):
        def _reply(self, body):
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            port = port_holder[0]
            if self.path == "/portal":
                self.send_response(302)
                self.send_header("Location", f"http://localhost:{port}/landing")
                self.send_header("Content-Length", "0")
                self.end_headers()
            elif self.path == "/landing":
                self._reply((LANDING_PAGE % port).encode())
            else:
                self._reply(FRAME_PAGE)

        def log_message(self, *args):
            pass

    return Handler


class FeltCaptivePortalNotice(FeltTests):
    """
    The portal notice names the host of the portal's top-level page as it
    navigates, and ignores subframes.
    """

    def setup(self):
        super().setup()
        port_holder = [0]
        self._portal_server = ThreadingHTTPServer(
            ("127.0.0.1", 0), _handler(port_holder)
        )
        port_holder[0] = self._portal_server.server_address[1]
        threading.Thread(target=self._portal_server.serve_forever, daemon=True).start()
        self.set_string_pref(
            "captivedetect.canonicalURL", f"http://127.0.0.1:{port_holder[0]}/portal"
        )

    def teardown(self):
        self._manually_closed_child = True
        self._portal_server.shutdown()
        self._portal_server.server_close()
        super().teardown()

    def _notice_message(self):
        # Finish any pending translation so a stale value isn't read.
        return self._driver.execute_async_script(
            """
            const resolve = arguments[arguments.length - 1];
            const notice = document.getElementById("felt-portal-notice-text");
            document.l10n
              .translateElements([notice])
              .then(() => resolve(notice.textContent));
            """
        )

    def _portal_title(self):
        return self.find_elem("#portal-browser").get_property("contentTitle")

    def test_notice_follows_top_level_navigation_only(self):
        self._driver.set_context("chrome")
        self._driver.execute_script(
            "Services.obs.notifyObservers(null, 'captive-portal-login');"
        )
        self._wait.until(
            lambda _: self.find_elem(BANNER).is_displayed(),
            message="Portal banner appears",
        )
        self.find_elem_by_id("felt-open-network-login").click()

        self._wait.until(
            lambda _: self._portal_title() == "frame-loaded",
            message="The redirected portal page and its frame load",
        )
        message = self._notice_message()
        assert "localhost" in message and "127.0.0.1" not in message, (
            f"The notice names the redirected top-level host only: {message}"
        )
        self._driver.set_context("content")
