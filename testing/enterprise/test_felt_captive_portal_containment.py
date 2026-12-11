#!/usr/bin/env python3
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

sys.path.append(os.path.dirname(__file__))

from felt_tests import FeltTests

BANNER = ".felt-browser-error-captive-portal"
# No console message marks a blocked link, so wait this long for any window or
# request it would have produced.
SETTLE_SECONDS = 2

# The button fills the page so a click at the portal browser's center lands on
# it and carries user activation, which keeps the popup blocker out of the way.
PORTAL_PAGE = """<!DOCTYPE html>
<meta charset="utf-8">
<title>ready</title>
<button id="open" style="position: fixed; inset: 0">open</button>
<script>
  document.getElementById("open").addEventListener("click", () => {
    try {
      const w = window.open("/portal?target", "_blank", "%s");
      document.title = w ? "opened" : "blocked";
    } catch (e) {
      document.title = e.name == "InvalidAccessError" ? "blocked" : e.name;
    }
  });
</script>
"""

DOWNLOAD_LINK_PAGE = """<!DOCTYPE html>
<meta charset="utf-8">
<title>ready</title>
<a href="/file.bin" download="file.bin"
   style="position: fixed; inset: 0; display: block">download</a>
"""

ATTACHMENT_NAVIGATION_PAGE = """<!DOCTYPE html>
<meta charset="utf-8">
<title>ready</title>
<button id="go" style="position: fixed; inset: 0">go</button>
<script>
  document.getElementById("go").addEventListener("click", () => {
    location.href = "/attachment";
  });
</script>
"""


# Each link fills a third of the page so a click lands on it by position.
LINKS_PAGE = """<!DOCTYPE html>
<meta charset="utf-8">
<title>ready</title>
<style>
  a { position: fixed; left: 0; right: 0; height: 33%; display: block; }
</style>
<a id="blank" href="/blank_target" target="_blank" style="top: 0">blank</a>
<a id="shift" href="/shift_target" style="top: 33%">shift</a>
<a id="accel" href="/accel_target" style="top: 66%">accel</a>
<script>
  addEventListener("click", e => (document.title = "clicked:" + e.target.id), true);
</script>
"""


class _PortalHandler(BaseHTTPRequestHandler):
    requested = []

    def _reply(self, body, content_type, extra_headers=()):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for name, value in extra_headers:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urlparse(self.path)
        _PortalHandler.requested.append(url.path)
        if url.path == "/redirect":
            # A different site, so the portal changes process again before the
            # click.
            port = self.server.server_address[1]
            self.send_response(302)
            self.send_header("Location", f"http://localhost:{port}/links")
            self.send_header("Content-Length", "0")
            self.end_headers()
        elif url.path == "/links":
            self._reply(LINKS_PAGE.encode(), "text/html; charset=utf-8")
        elif url.path.endswith("_target"):
            self._reply(
                b"<!DOCTYPE html><title>navigated</title>", "text/html; charset=utf-8"
            )
        elif url.path == "/download_link":
            self._reply(DOWNLOAD_LINK_PAGE.encode(), "text/html; charset=utf-8")
        elif url.path == "/attachment_navigation":
            self._reply(ATTACHMENT_NAVIGATION_PAGE.encode(), "text/html; charset=utf-8")
        elif url.path == "/file.bin":
            self._reply(b"portal file", "application/octet-stream")
        elif url.path == "/attachment":
            self._reply(
                b"portal attachment",
                "text/plain",
                [("Content-Disposition", 'attachment; filename="attachment.txt"')],
            )
        else:
            features = parse_qs(url.query).get("features", [""])[0]
            self._reply((PORTAL_PAGE % features).encode(), "text/html; charset=utf-8")

    def log_message(self, *args):
        pass


class FeltCaptivePortalContainment(FeltTests):
    """
    Network content in the captive-portal pane cannot open another window or
    start a download. In the FELT UI process that window would be a full
    browser.xhtml window running no enterprise policies.
    """

    def setup(self):
        super().setup()
        self._portal_server = ThreadingHTTPServer(("127.0.0.1", 0), _PortalHandler)
        threading.Thread(target=self._portal_server.serve_forever, daemon=True).start()
        self._portal_port = self._portal_server.server_address[1]
        _PortalHandler.requested = []

    def teardown(self):
        self._manually_closed_child = True
        self._portal_server.shutdown()
        self._portal_server.server_close()
        super().teardown()

    def _notify(self, topic):
        self._driver.set_context("chrome")
        self._driver.execute_script(
            "Services.obs.notifyObservers(null, arguments[0]);", [topic]
        )

    def _portal_title(self):
        self._driver.set_context("chrome")
        return self.find_elem("#portal-browser").get_property("contentTitle")

    def _click_portal_content(self, y_fraction=0.5, modifier=None):
        self._driver.execute_script(
            """
            const [yFraction, modifier] = arguments;
            const { AppConstants } = ChromeUtils.importESModule(
              "resource://gre/modules/AppConstants.sys.mjs"
            );
            const accel =
              AppConstants.platform == "macosx"
                ? Ci.nsIDOMWindowUtils.MODIFIER_META
                : Ci.nsIDOMWindowUtils.MODIFIER_CONTROL;
            const modifiers = {
              shift: Ci.nsIDOMWindowUtils.MODIFIER_SHIFT,
              accel,
            }[modifier] ?? 0;
            const browser = document.getElementById("portal-browser");
            const rect = browser.getBoundingClientRect();
            const x = rect.left + rect.width / 2;
            const y = rect.top + rect.height * yFraction;
            const data = { button: 0, clickCount: 1, modifiers };
            window.synthesizeMouseEvent("mousedown", x, y, data);
            window.synthesizeMouseEvent("mouseup", x, y, data);
            """,
            [y_fraction, modifier],
        )

    def _url(self, path):
        return f"http://127.0.0.1:{self._portal_port}{path}"

    def _open_portal(self, path):
        self.set_string_pref("captivedetect.canonicalURL", self._url(path))
        self._notify("captive-portal-login")
        self._wait.until(
            lambda _: self.find_elem(BANNER).is_displayed(),
            message="Portal banner appears",
        )
        self.find_elem_by_id("felt-open-network-login").click()
        self._wait.until(
            lambda _: self._portal_title() == "ready",
            message="The portal page loads in the portal pane",
        )

    def _download_blocked_logged(self, url):
        return self._driver.execute_script(
            """
            return Services.console
              .getMessageArray()
              .some(
                m =>
                  m instanceof Ci.nsIScriptError &&
                  m.category == "Security" &&
                  m.errorMessage.includes(arguments[0])
              );
            """,
            [url],
        )

    def _download_count(self):
        return self._driver.execute_async_script(
            """
            const resolve = arguments[arguments.length - 1];
            const { Downloads } = ChromeUtils.importESModule(
              "resource://gre/modules/Downloads.sys.mjs"
            );
            Downloads.getList(Downloads.ALL)
              .then(list => list.getAll())
              .then(all => resolve(all.length));
            """
        )

    def _assert_download_blocked(self, page, target):
        self._open_portal(page)
        self._click_portal_content()
        # The sandbox logs this as it cancels the download, before any download
        # is created, so once it's logged nothing more is coming.
        self._wait.until(
            lambda _: self._download_blocked_logged(self._url(target)),
            message="The portal's download is blocked by the sandbox",
        )
        assert self._download_count() == 0, "No download is created"
        assert len(self._driver.chrome_window_handles) == 1, (
            "No window is opened beyond the FELT window"
        )

        self._notify("captive-portal-login-success")
        self._driver.set_context("content")

    def _assert_link_click_contained(self, link_id, y_fraction, modifier=None):
        self._open_portal("/redirect")
        assert "localhost" in self.find_elem("#felt-portal-notice-text").get_property(
            "textContent"
        ), "The portal moved to another site before the click"

        self._click_portal_content(y_fraction, modifier)
        self._wait.until(
            lambda _: self._portal_title() != "ready",
            message="The click reaches the portal's link",
        )
        # A modified click may follow the link inside the pane, which is fine.
        assert self._portal_title() in (f"clicked:{link_id}", "navigated"), (
            f"The click landed on {link_id}: {self._portal_title()}"
        )
        time.sleep(SETTLE_SECONDS)
        assert len(self._driver.chrome_window_handles) == 1, (
            "No window is opened beyond the FELT window"
        )

        self._notify("captive-portal-login-success")
        self._driver.set_context("content")

    def _assert_window_open_blocked(self, features):
        self._open_portal(f"/portal?features={features}")

        self._click_portal_content()
        self._wait.until(
            lambda _: self._portal_title() == "blocked",
            message="window.open() from the portal is refused",
        )
        assert len(self._driver.chrome_window_handles) == 1, (
            "No window is opened beyond the FELT window"
        )

        self._notify("captive-portal-login-success")
        self._driver.set_context("content")

    def test_plain_window_open_is_blocked(self):
        self._assert_window_open_blocked("")

    def test_featured_window_open_is_blocked(self):
        self._assert_window_open_blocked("width=500,height=400")

    def test_target_blank_link_is_blocked(self):
        self._assert_link_click_contained("blank", 1 / 6)
        assert "/blank_target" not in _PortalHandler.requested, (
            "The sandbox blocks the target=_blank navigation outright"
        )

    def test_shift_click_opens_no_window(self):
        self._assert_link_click_contained("shift", 1 / 2, "shift")

    def test_accel_click_opens_no_window(self):
        self._assert_link_click_contained("accel", 5 / 6, "accel")

    def test_download_link_is_blocked(self):
        self._assert_download_blocked("/download_link", "/file.bin")

    def test_attachment_navigation_is_blocked(self):
        self._assert_download_blocked("/attachment_navigation", "/attachment")
