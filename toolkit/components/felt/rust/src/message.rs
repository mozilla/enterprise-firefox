/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/. */

use serde::{Deserialize, Serialize};
use std::str::FromStr;

#[allow(non_camel_case_types)]
#[derive(Debug, Serialize, Deserialize, Clone)]
pub struct nsICookieWrapper {
    pub name: String,
    pub value: String,
    pub domain: String,
    pub is_session: bool,
    pub expiration: i64,
    pub http_only: bool,
    pub path: String,
    pub same_site: i32,
    pub is_secure: bool,
}

impl nsICookieWrapper {
    pub fn new(
        name: String,
        value: String,
        domain: String,
        is_session: bool,
        expiration: i64,
        http_only: bool,
        path: String,
        same_site: i32,
        is_secure: bool,
    ) -> Self {
        nsICookieWrapper {
            name,
            value,
            domain,
            is_session,
            expiration,
            http_only,
            path,
            same_site,
            is_secure,
        }
    }
}

#[derive(Debug, Serialize, Deserialize)]
pub enum FeltMessage {
    VersionProbe(u32),
    VersionValidated(bool),
    ClientChannel(ipc_channel::ipc::IpcSender<FeltMessage>),
    Cookie(nsICookieWrapper),
    BoolPreference((String, bool)),
    StringPreference((String, String)),
    IntPreference((String, i32)),
    StartupReady,
    AccessToken((String, i64)),
    /// The console-supplied primarySecret (64-char hex string), shipped
    /// from the Felt UI process to the spawned browsing Firefox. Lockstore
    /// uses it as the password for the profile's Password KEKs:
    /// `lockstore::kek::password:profile` and the
    /// `lockstore::kek::password:sqlite` one that wraps every per-DB DEK.
    /// Must arrive BEFORE the KEK bring-up that precedes
    /// `profile-do-change`; sent
    /// unconditionally on the first IPC handshake, ahead of
    /// `AccessToken` / `Ready`.
    PrimarySecret(String),
    RefreshTokens {
        network_loss_enforced: bool,
    },
    TokenRefreshResult {
        access_token: String,
        expires_at: i64,
        error: String,
    },
    FeltReady(u32),
    OpenURL((String, i32, Option<FocusHint>)),
    RestartForced,
    Restarting(bool),
    LogoutShutdown(Option<SessionEndReason>),
    /// Sent by the browser (which owns the locking pref the Felt UI process
    /// cannot read) whenever `enterprise.locking.crash` is applied or
    /// changed, so a crash-abort can lock the session instead of discarding it.
    CrashLockIntent(bool),
    Exiting(bool, Option<SessionEndReason>),
    UpdateReady,
    Shutdown,
    CheckForUpdates,
    /// The console policy response (JSON) fetched by the Felt UI process, so
    /// the browser does not need to reach the console before local policies
    /// such as Proxy or SecurityDevices are applied. Sent ahead of `StartupReady`.
    StartupPolicies(String),
}

/// Why the session is ending, for an exit the user did not ask for. Crosses to
/// JS as the string from `as_str()`.
#[derive(Debug, Serialize, Deserialize, Clone, Copy, PartialEq, Eq)]
pub enum SessionEndReason {
    NetworkLoss,
}

impl SessionEndReason {
    pub fn as_str(&self) -> &'static str {
        match self {
            SessionEndReason::NetworkLoss => "networkLoss",
        }
    }
}

impl FromStr for SessionEndReason {
    type Err = ();

    fn from_str(s: &str) -> Result<Self, Self::Err> {
        match s {
            "networkLoss" => Ok(SessionEndReason::NetworkLoss),
            _ => Err(()),
        }
    }
}

#[derive(Debug, Serialize, Deserialize)]
pub enum FocusHint {
    StartupToken(String),
    Timestamp(u32),
}

pub const FELT_IPC_VERSION: u32 = 18;

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn session_end_reason_round_trips_through_its_js_string() {
        let reason = SessionEndReason::NetworkLoss;
        assert_eq!(reason.as_str().parse::<SessionEndReason>(), Ok(reason));
        assert_eq!("".parse::<SessionEndReason>(), Err(()));
        assert_eq!("NetworkLoss".parse::<SessionEndReason>(), Err(()));
    }
}
