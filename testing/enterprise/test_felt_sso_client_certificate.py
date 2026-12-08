#!/usr/bin/env python3
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

import os
import sys
from multiprocessing import Process, Value

sys.path.append(os.path.dirname(__file__))

from base_test import Environment
from felt_tests import FeltTests, SsoHttpHandler, serve

# Generated with `./mach generate-test-certs` from the *spec files next to them.
CLIENT_AUTH_DIR = os.path.join(os.path.dirname(__file__), "client_auth")
CLIENT_CERT_CN = "felt-client-auth-test-client"
CLIENT_CERT_P12_PASSWORD = "password"


class FeltSsoClientCertificate(FeltTests):
    """SSO login where the identity provider authenticates the user with a TLS
    client certificate instead of a login/password form.

    The console redirects /sso/login to a TLS instance of the test SSO server,
    which requests a client certificate. Felt has to show the client
    authentication dialog and send the certificate the user picks. The
    certificate only exists in Felt's profile: the application spawned after
    login neither has nor needs it."""

    def setUp(self):
        super().setUp()
        self._tls_sso_port = Value("i", 0)
        self.tls_sso_httpd = Process(
            target=serve,
            args=(SsoHttpHandler,),
            kwargs=dict(
                sso_port=self._tls_sso_port,
                console_port=self._console_port,
                is_console=False,
                cookie_name=self.cookie_name,
                cookie_value=self.cookie_value,
                tls_dir=CLIENT_AUTH_DIR,
            ),
        )
        self.tls_sso_httpd.start()
        self.login_location.value = (
            f"https://localhost:{self.tls_sso_port}/sso_client_cert"
        )
        self._logger.info(f"Starting TLS SSO server: {self.tls_sso_port}")

    def tearDown(self):
        try:
            super().tearDown()
        finally:
            self._logger.info("Shutting down TLS SSO")
            self.tls_sso_httpd.terminate()
            self.tls_sso_httpd.join(timeout=5)
            if self.tls_sso_httpd.is_alive():
                self.tls_sso_httpd.kill()
                self.tls_sso_httpd.join(timeout=2)

    @property
    def tls_sso_port(self):
        return self._wait_for_port(self._tls_sso_port)

    def test_felt_sso_client_certificate_accepted(self):
        self.install_client_auth_certificates()
        self.run_felt_chrome_on_email_submit()
        self.answer_client_auth_dialog(accept=True)

        self.connect_child_browser()
        self.assert_user_signed_in(env=Environment.FIREFOX)
        self.assert_child_has_sso_cookie()
        self.assert_child_has_no_client_certificate()

    def test_felt_sso_client_certificate_declined(self):
        self.install_client_auth_certificates()
        self.run_felt_chrome_on_email_submit()
        self.answer_client_auth_dialog(accept=False)

        self._driver.set_context("content")
        self._wait.until(lambda mn: mn.get_url().endswith("/sso_client_cert"))
        assert self.get_elem("#client_cert_required"), (
            "SSO refuses the login without a client certificate"
        )
        # Login never completed, so nothing was spawned.
        self._manually_closed_child = True

    def install_client_auth_certificates(self):
        """Trusts the test CA (so the TLS SSO server certificate verifies) and
        imports the client certificate with its private key into Felt's
        certificate database."""
        with open(os.path.join(CLIENT_AUTH_DIR, "ca.pem")) as f:
            ca_b64 = "".join(line.strip() for line in f if not line.startswith("-----"))
        p12_path = os.path.join(CLIENT_AUTH_DIR, "client.p12")

        with self._driver.using_context(self._driver.CONTEXT_CHROME):
            rv = self._driver.execute_script(
                """
                const [caB64, p12Path, p12Password] = arguments;
                const certdb = Cc["@mozilla.org/security/x509certdb;1"].getService(
                  Ci.nsIX509CertDB
                );
                certdb.addCertFromBase64(caB64, "CT,,");
                const file = Cc["@mozilla.org/file/local;1"].createInstance(Ci.nsIFile);
                file.initWithPath(p12Path);
                return certdb.importPKCS12File(file, p12Password);
                """,
                script_args=(ca_b64, p12_path, CLIENT_CERT_P12_PASSWORD),
            )
        assert rv == 0, f"PKCS#12 import of {p12_path} failed with {rv}"
        self._logger.info("Installed client authentication certificates in Felt")

    def answer_client_auth_dialog(self, accept):
        """Waits for the client authentication dialog requested by the SSO page,
        picks the test client certificate and accepts or cancels the dialog.

        Felt's gDialogBox (toolkit/components/felt/content/window.js) opens the
        dialog as its own modal window."""
        self._driver.set_context("chrome")
        felt_handle = self._driver.current_chrome_window_handle

        def dialog_handle(_):
            others = [h for h in self._driver.chrome_window_handles if h != felt_handle]
            return others[0] if len(others) == 1 else None

        handle = self._longwait.until(dialog_handle)
        self._driver.switch_to_window(handle, focus=True)

        # The dialog is populated asynchronously, until "cert-dialog-loaded".
        def dialog_state(_):
            return self._driver.execute_script(
                """
                const nicknames = document.getElementById("nicknames");
                const site = document.getElementById("clientAuthSiteIdentification");
                if (!nicknames || !site || !nicknames.menupopup.children.length) {
                  return null;
                }
                return {
                  hostname: document.l10n.getAttributes(site).args?.hostname,
                  labels: [...nicknames.menupopup.children].map(i =>
                    i.getAttribute("label")
                  ),
                };
                """
            )

        state = self._wait.until(dialog_state)
        self._logger.info(f"Client authentication dialog: {state}")
        assert state["hostname"] == "localhost", (
            f"Dialog shown for unexpected host {state['hostname']}"
        )
        assert any(label.startswith(CLIENT_CERT_CN) for label in state["labels"]), (
            f"{CLIENT_CERT_CN} not offered in {state['labels']}"
        )

        self._driver.execute_script(
            """
            const [cn, accept] = arguments;
            const nicknames = document.getElementById("nicknames");
            nicknames.selectedItem = [...nicknames.menupopup.children].find(i =>
              i.getAttribute("label").startsWith(cn)
            );
            // Do not remember the decision.
            document.getElementById("rememberSetting").value = "0";
            const dialog = document.getElementById("certAuthAsk");
            // Closes this window: let the script return first.
            window.setTimeout(() =>
              accept ? dialog.acceptDialog() : dialog.cancelDialog()
            );
            """,
            script_args=(CLIENT_CERT_CN, accept),
        )

        self._wait.until(lambda _: handle not in self._driver.chrome_window_handles)
        self._driver.switch_to_window(felt_handle)
        self._logger.info(
            f"Client authentication dialog {'accepted' if accept else 'cancelled'}"
        )

    def assert_child_has_sso_cookie(self):
        """The cookie set by the certificate-authenticated SSO login made it to
        the spawned application."""
        with self._child_driver.using_context(self._child_driver.CONTEXT_CHROME):
            cookies = self._child_driver.execute_script(
                """
                return Services.cookies
                  .getCookiesFromHost("localhost", { privateBrowsingId: 0 })
                  .map(c => ({ name: c.name, value: c.value }));
                """
            )
        expected = {"name": self.cookie_name.value, "value": self.cookie_value.value}
        assert expected in cookies, f"SSO cookie {expected} not in {cookies}"

    def assert_child_has_no_client_certificate(self):
        with self._child_driver.using_context(self._child_driver.CONTEXT_CHROME):
            names = self._child_driver.execute_async_script(
                """
                const resolve = arguments[arguments.length - 1];
                Cc["@mozilla.org/security/x509certdb;1"]
                  .getService(Ci.nsIX509CertDB)
                  .getCerts()
                  .then(certs => resolve(certs.map(c => c.commonName)));
                """
            )
        assert CLIENT_CERT_CN not in names, (
            "The client certificate should only exist in Felt's profile"
        )
