/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/. */

use nserror::{
    nsresult, NS_ERROR_CONNECTION_REFUSED, NS_ERROR_FAILURE, NS_ERROR_NOT_CONNECTED, NS_OK,
};
use nsstring::nsString;
use std::cell::RefCell;
use std::ffi::{c_char, CStr, CString};
use std::sync::{atomic::AtomicBool, atomic::Ordering, Arc, Mutex};
use xpcom::interfaces::{nsIObserver, nsIObserverService, nsISupports};
use xpcom::RefPtr;

use log::{error, trace};

#[cfg(not(any(target_os = "linux", target_os = "windows")))]
use crate::components::peer_is_authorized;
use crate::message::{nsICookieWrapper, FeltMessage, FELT_IPC_VERSION};
use crate::utils::{self, Tokens, TOKENS};

/// Once set, IPC failures are expected because the managed app is quitting.
static MANAGED_APP_SHUTDOWN_REQUESTED: AtomicBool = AtomicBool::new(false);

pub fn is_managed_app_shutdown_requested() -> bool {
    MANAGED_APP_SHUTDOWN_REQUESTED.load(Ordering::Acquire)
}

#[cfg(not(test))]
fn request_browser_shutdown() {
    utils::notify_observers("felt-firefox-shutdown".to_string());
}

#[cfg(test)]
fn request_browser_shutdown() {
    tests::SHUTDOWN_REQUESTS.fetch_add(1, Ordering::AcqRel);
}

fn shutdown_browser_on_disconnect(tx: &Mutex<Option<ipc_channel::ipc::IpcSender<FeltMessage>>>) {
    let had_sender = tx.lock().expect("Could not lock sender").take().is_some();
    if !had_sender || is_managed_app_shutdown_requested() {
        return;
    }
    error!("FELT IPC connection lost, shutting down the browser");
    request_browser_shutdown();
}

fn handle_receive_event(
    event: Result<ipc_channel::ipc::IpcSelectionResult, std::io::Error>,
    client_id: u64,
    tx: &Mutex<Option<ipc_channel::ipc::IpcSender<FeltMessage>>>,
) -> Option<ipc_channel::ipc::IpcSelectionResult> {
    match event {
        Ok(ipc_channel::ipc::IpcSelectionResult::ChannelClosed(id)) => {
            trace!("FELT IPC channel closed: id={} client_id={}", id, client_id);
            if id == client_id {
                shutdown_browser_on_disconnect(tx);
            }
            None
        }
        Err(err) => {
            trace!("FELT IPC selection failed: {}", err);
            shutdown_browser_on_disconnect(tx);
            None
        }
        Ok(event) => Some(event),
    }
}

#[derive(Default)]
pub struct FeltIpcClient {
    tx: Arc<Mutex<Option<ipc_channel::ipc::IpcSender<FeltMessage>>>>,
    rx: Option<ipc_channel::ipc::IpcReceiver<FeltMessage>>,
}

#[derive(Debug)]
pub(crate) enum HandshakeError {
    #[cfg(not(any(target_os = "linux", target_os = "windows")))]
    Connect(std::io::Error),
    #[cfg(not(any(target_os = "linux", target_os = "windows")))]
    Refused { owner: Option<u32>, expected: u32 },
    Send(ipc_channel::IpcError),
    Receive(ipc_channel::IpcError),
    UnexpectedReply(FeltMessage),
}

impl std::fmt::Display for HandshakeError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            #[cfg(not(any(target_os = "linux", target_os = "windows")))]
            Self::Connect(err) => write!(f, "could not connect to the endpoint: {}", err),
            #[cfg(not(any(target_os = "linux", target_os = "windows")))]
            Self::Refused { owner, expected } => write!(
                f,
                "endpoint owned by pid {:?}, expected the felt process {}",
                owner, expected
            ),
            Self::Send(err) => write!(f, "could not send the browser's channel: {}", err),
            Self::Receive(err) => write!(f, "could not receive felt's reply: {}", err),
            Self::UnexpectedReply(msg) => write!(f, "unexpected first message {:?}", msg),
        }
    }
}

impl FeltIpcClient {
    /// macOS: connects to the felt endpoint named on the command line and
    /// completes the channel exchange. On `Err` nothing has been trusted and
    /// the caller must not continue; `Refused` means another process sits at
    /// felt's endpoint (see `receive_reply_from`).
    #[cfg(not(any(target_os = "linux", target_os = "windows")))]
    pub fn new(felt_server_name: String, felt_pid: u32) -> Result<Self, HandshakeError> {
        trace!("FeltIpcClient::new({})", felt_server_name);
        let tx0 = ipc_channel::ipc::IpcSender::connect(felt_server_name)
            .map_err(HandshakeError::Connect)?;
        trace!("FeltIpcClient::new() connected!");
        Self::bootstrap(tx0, |rx| Self::receive_reply_from(rx, felt_pid))
    }

    /// Linux: rebuilds the bootstrap sender from the fd inherited from felt,
    /// then completes the channel exchange. Only felt holds the other end, so
    /// there is no owner to verify.
    #[cfg(target_os = "linux")]
    pub fn new_from_fd(fd: std::os::unix::io::RawFd) -> Result<Self, HandshakeError> {
        trace!("FeltIpcClient::new_from_fd({})", fd);
        // SAFETY: fd is the inherited bootstrap sender endpoint produced by
        // FeltXPCOM::create_inherited_channel_fd, carrying IpcSender<FeltMessage>.
        let tx0: ipc_channel::ipc::IpcSender<ipc_channel::ipc::IpcSender<FeltMessage>> =
            unsafe { ipc_channel::ipc::IpcSender::from_raw_fd(fd) };
        Self::bootstrap(tx0, Self::receive_reply)
    }

    /// Windows: rebuilds the bootstrap sender from the pipe HANDLE inherited
    /// through the launcher, then completes the channel exchange. Only felt
    /// holds the other end, so there is no owner to verify.
    #[cfg(target_os = "windows")]
    pub fn new_from_handle(handle: usize) -> Result<Self, HandshakeError> {
        trace!("FeltIpcClient::new_from_handle({})", handle);
        // SAFETY: handle is the inherited bootstrap sender endpoint produced by
        // FeltXPCOM::create_inherited_channel_handle, carrying IpcSender<FeltMessage>.
        let tx0: ipc_channel::ipc::IpcSender<ipc_channel::ipc::IpcSender<FeltMessage>> = unsafe {
            ipc_channel::ipc::IpcSender::from_raw_handle(
                handle as std::os::windows::io::RawHandle,
            )
        };
        Self::bootstrap(tx0, Self::receive_reply)
    }

    // Shared exchange over the bootstrap channel: send our felt->firefox sender
    // to felt, then receive back, with `receive_reply`, the firefox->felt sender
    // it created.
    fn bootstrap(
        tx0: ipc_channel::ipc::IpcSender<ipc_channel::ipc::IpcSender<FeltMessage>>,
        receive_reply: impl FnOnce(
            &ipc_channel::ipc::IpcReceiver<FeltMessage>,
        ) -> Result<FeltMessage, HandshakeError>,
    ) -> Result<Self, HandshakeError> {
        let (tx_felt_to_firefox, rx_firefox_to_felt): (
            ipc_channel::ipc::IpcSender<FeltMessage>,
            ipc_channel::ipc::IpcReceiver<FeltMessage>,
        ) = ipc_channel::ipc::channel().unwrap();

        tx0.send(tx_felt_to_firefox).map_err(HandshakeError::Send)?;

        match receive_reply(&rx_firefox_to_felt)? {
            FeltMessage::ClientChannel(tx_firefox_to_felt) => {
                trace!("FeltIpcClient::bootstrap() rx_firefox_to_felt.recv() OK");
                Ok(Self {
                    tx: Arc::new(Mutex::new(Some(tx_firefox_to_felt))),
                    rx: Some(rx_firefox_to_felt),
                })
            }
            msg => Err(HandshakeError::UnexpectedReply(msg)),
        }
    }

    #[cfg(any(target_os = "linux", target_os = "windows"))]
    fn receive_reply(
        rx: &ipc_channel::ipc::IpcReceiver<FeltMessage>,
    ) -> Result<FeltMessage, HandshakeError> {
        rx.recv().map_err(HandshakeError::Receive)
    }

    /// Receives felt's reply to the browser's channel and verifies the
    /// endpoint. Any same-user process could have claimed the endpoint name
    /// given on the command line, and a Mach send right has no attestable
    /// owner, so the check is made on the reply: the kernel's audit trailer
    /// names the task that sent it, which must be `felt_pid`. Until then the
    /// browser has only handed out a send right to its own fresh receiver,
    /// which an impostor can do nothing with. Any other sender is logged and
    /// refused, and the connection attempt ends.
    #[cfg(not(any(target_os = "linux", target_os = "windows")))]
    fn receive_reply_from(
        rx: &ipc_channel::ipc::IpcReceiver<FeltMessage>,
        felt_pid: u32,
    ) -> Result<FeltMessage, HandshakeError> {
        match rx.recv_with_sender_pid() {
            Ok((msg, sender_pid)) if peer_is_authorized(sender_pid, felt_pid) => Ok(msg),
            Ok((_, sender_pid)) => {
                error!(
                    "FeltIpcClient::new() refused endpoint: reply sent by pid {:?}, expected felt pid {}",
                    sender_pid, felt_pid
                );
                Err(HandshakeError::Refused {
                    owner: sender_pid,
                    expected: felt_pid,
                })
            }
            Err(err) => Err(HandshakeError::Receive(err)),
        }
    }

    pub fn send_felt_ready(&self) {
        trace!("FeltIpcClient::send_felt_ready()");
        let msg = FeltMessage::FeltReady(std::process::id());
        if let Some(tx) = &*self.tx.lock().expect("Could not lock sender") {
            match tx.send(msg) {
                Ok(()) => trace!("FeltIpcClient::send_felt_ready() SENT"),
                Err(err) => trace!("FeltIpcClient::send_felt_ready() TX ERROR: {}", err),
            }
        }
    }

    pub fn notify_signout(&self) {
        trace!("FeltIpcClient::notify_signout()");
        let msg = FeltMessage::LogoutShutdown;
        if let Some(tx) = &*self.tx.lock().expect("Could not lock sender") {
            match tx.send(msg) {
                Ok(()) => trace!("FeltIpcClient::notify_signout() SENT"),
                Err(err) => trace!("FeltIpcClient::notify_signout() TX ERROR: {}", err),
            }
        }
    }

    pub fn request_update_check(&self) -> nsresult {
        trace!("FeltIpcClient::request_update_check()");
        match &*self.tx.lock().expect("Could not lock sender") {
            Some(tx) => match tx.send(FeltMessage::CheckForUpdates) {
                Ok(()) => NS_OK,
                Err(err) => {
                    trace!("FeltIpcClient::request_update_check() TX ERROR: {}", err);
                    NS_ERROR_CONNECTION_REFUSED
                }
            },
            None => NS_ERROR_NOT_CONNECTED,
        }
    }

    pub fn notify_crash_lock_intent(&self, lock_intent: bool) -> nsresult {
        trace!("FeltIpcClient::notify_crash_lock_intent({})", lock_intent);
        match &*self.tx.lock().expect("Could not lock sender") {
            Some(tx) => match tx.send(FeltMessage::CrashLockIntent(lock_intent)) {
                Ok(()) => NS_OK,
                Err(err) => {
                    trace!(
                        "FeltIpcClient::notify_crash_lock_intent() TX ERROR: {}",
                        err
                    );
                    NS_ERROR_CONNECTION_REFUSED
                }
            },
            None => NS_ERROR_NOT_CONNECTED,
        }
    }

    pub fn notify_refresh_tokens(&self) {
        trace!("FeltIpcClient::notify_refresh_tokens()");
        let msg = FeltMessage::RefreshTokens;
        if let Some(tx) = &*self.tx.lock().expect("Could not lock sender") {
            match tx.send(msg) {
                Ok(()) => trace!("FeltIpcClient::notify_refresh_tokens() SENT"),
                Err(err) => trace!("FeltIpcClient::notify_refresh_tokens() TX ERROR: {}", err),
            }
        }
    }

    pub fn report_version(&self) -> bool {
        trace!("FeltIpcClient::report_version()");
        let msg = FeltMessage::VersionProbe(FELT_IPC_VERSION);
        if let Some(tx) = &*self.tx.lock().expect("Could not lock sender") {
            match tx.send(msg) {
                Ok(()) => trace!("FeltIpcClient::report_version() SENT"),
                Err(err) => trace!("FeltIpcClient::report_version() TX ERROR: {}", err),
            }
        }

        if let Some(rx) = &self.rx {
            match rx.recv() {
                Ok(FeltMessage::VersionValidated(true)) => {
                    trace!("FeltIpcClient::report_version() VALIDATED");
                    true
                }
                Ok(FeltMessage::VersionValidated(false)) => {
                    trace!("FeltIpcClient::report_version() REJECTED");
                    false
                }
                Ok(_) => {
                    trace!("FeltIpcClient::report_version() UNEXPECTED MSG");
                    false
                }
                Err(err) => {
                    trace!("FeltIpcClient::report_version() RX ERROR: {}", err);
                    false
                }
            }
        } else {
            trace!("FeltIpcClient::report_version() RX MISSING?");
            false
        }
    }
}

pub struct FeltClientThread {
    ipc_client: RefCell<FeltIpcClient>,
    startup_ready: Arc<AtomicBool>,
}

impl FeltClientThread {
    #[cfg(not(any(target_os = "linux", target_os = "windows")))]
    pub fn new(felt_server_name: String, felt_pid: u32) -> Result<Self, ()> {
        trace!(
            "FeltClientThread::new(): connecting to {}",
            felt_server_name.clone()
        );
        Self::from_handshake(FeltIpcClient::new(felt_server_name, felt_pid))
    }

    #[cfg(target_os = "linux")]
    pub fn new_from_fd(fd: std::os::unix::io::RawFd) -> Result<Self, ()> {
        trace!("FeltClientThread::new_from_fd(): connecting via inherited fd {fd}");
        Self::from_handshake(FeltIpcClient::new_from_fd(fd))
    }

    #[cfg(target_os = "windows")]
    pub fn new_from_handle(handle: usize) -> Result<Self, ()> {
        trace!("FeltClientThread::new_from_handle(): connecting via inherited handle {handle}");
        Self::from_handshake(FeltIpcClient::new_from_handle(handle))
    }

    fn from_handshake(handshake: Result<FeltIpcClient, HandshakeError>) -> Result<Self, ()> {
        let felt_client = match handshake {
            Ok(client) => client,
            // Another process at felt's endpoint means something on the device
            // is impersonating felt, so abort instead of exiting like an
            // ordinary failure.
            #[cfg(not(any(target_os = "linux", target_os = "windows")))]
            Err(HandshakeError::Refused { owner, expected }) => panic!(
                "FELT endpoint owned by pid {:?}, expected the felt process {}",
                owner, expected
            ),
            Err(err) => {
                error!("FeltClientThread: FELT handshake failed: {}", err);
                return Err(());
            }
        };
        if felt_client.report_version() {
            Ok(Self {
                ipc_client: RefCell::new(felt_client),
                startup_ready: Arc::new(AtomicBool::new(false)),
            })
        } else {
            error!("FeltClientThread::from_handshake(): failure to report version");
            Err(())
        }
    }

    pub fn start_thread(&self) -> nserror::nsresult {
        trace!("FeltClientThread::start_thread()");
        trace!("FeltClientThread::start_thread(): creating thread");
        let Ok(thread) = moz_task::create_thread("felt_client") else {
            trace!("FeltClientThread::start_thread(): felt_client thread error");
            return NS_ERROR_FAILURE;
        };
        trace!("FeltClientThread::start_thread(): created thread");

        // Define an observer
        #[xpcom(implement(nsIObserver), nonatomic)]
        struct Observer {
            pending_cookies: Arc<Mutex<Vec<nsICookieWrapper>>>,
            profile_ready: Arc<AtomicBool>,
            thread_stop: ipc_channel::ipc::IpcSender<bool>,
            tx: Option<ipc_channel::ipc::IpcSender<FeltMessage>>,
        }

        impl Observer {
            #[allow(non_snake_case)]
            unsafe fn Observe(
                &self,
                _subject: *const nsISupports,
                topic: *const c_char,
                data: *const u16,
            ) -> nsresult {
                match unsafe { CStr::from_ptr(topic).to_str() } {
                    Ok("profile-after-change") => {
                        trace!("FeltClientThread::start_thread::observe() profile-after-change");
                        self.profile_ready.store(true, Ordering::Relaxed);
                        if let Ok(mut cookies) = self.pending_cookies.lock() {
                            if !cookies.is_empty() {
                                trace!("FeltClientThread::start_thread::observe(): Profile ready! Start cookies injection!");
                                cookies.drain(..).for_each(utils::inject_one_cookie);
                                trace!("FeltClientThread::start_thread::observe(): Profile ready! Finished cookies injection!");
                            }
                        }
                    }
                    Ok("xpcom-shutdown") => {
                        trace!("FeltClientThread::start_thread::observe() xpcom-shutdown");
                        MANAGED_APP_SHUTDOWN_REQUESTED.store(true, Ordering::Release);
                        if let Err(err) = self.thread_stop.send(true) {
                            trace!("FeltClientThread::start_thread::observe() xpcom-shutdown thread_stop.send() error: {}", err);
                        }
                    }
                    Ok("quit-application") => {
                        trace!("FeltClientThread::start_thread::observe() quit-application");
                        // notification is sent from https://searchfox.org/firefox-main/rev/856a307913c2b73765b4e88d32cf15ed05549cae/toolkit/components/startup/nsAppStartup.cpp#494
                        let len = unsafe {
                            let mut data_len = 0;
                            let mut ptr: *const u16 = data;
                            while !ptr.is_null() && *ptr != 0x0000 {
                                ptr = ptr.wrapping_offset(1);
                                data_len += 1;
                            }
                            data_len
                        };
                        trace!(
                            "FeltClientThread::start_thread::observe() quit-application: len={}",
                            len
                        );
                        let text = unsafe { std::slice::from_raw_parts(data, len) };
                        let obsData = nsString::from(text).to_string();
                        trace!(
                            "FeltClientThread::start_thread::observe() quit-application: data={}",
                            obsData
                        );

                        if let Some(ref tx) = self.tx {
                            match obsData.trim() {
                                "restart" => {
                                    trace!("FeltClientThread::start_thread::observe() quit-application: restart");
                                    let lock_intent =
                                        crate::RESTART_LOCK_INTENT.load(Ordering::Relaxed);
                                    if let Err(err) = tx.send(FeltMessage::Restarting(lock_intent)) {
                                        trace!("FeltClientThread::start_thread::observe() failed to send restart: {:?}", err);
                                    }
                                }
                                "shutdown" => {
                                    trace!("FeltClientThread::start_thread::observe() quit-application: shutdown");
                                    let lock_intent =
                                        crate::SHUTDOWN_LOCK_INTENT.load(Ordering::Relaxed);
                                    if let Err(err) = tx.send(FeltMessage::Exiting(lock_intent)) {
                                        trace!("FeltClientThread::start_thread::observe() failed to send shutdown: {:?}", err);
                                    }
                                }
                                _ => {
                                    trace!("FeltClientThread::start_thread::observe() quit-application: something else? Ignore");
                                }
                            }
                        }
                    }
                    Ok(topic) => {
                        trace!("FeltClientThread::start_thread::observe() topic: {}", topic);
                    }
                    Err(err) => {
                        trace!("FeltClientThread::start_thread::observe() err: {}", err);
                    }
                }
                NS_OK
            }
        }

        trace!("FeltClientThread::start_thread(): get observer service");
        let obssvc: RefPtr<nsIObserverService> = xpcom::components::Observer::service().unwrap();

        let profile_after_change = CString::new("profile-after-change").unwrap();
        let xpcom_shutdown = CString::new("xpcom-shutdown").unwrap();
        let quit_application = CString::new("quit-application").unwrap();

        let profile_ready = Arc::new(AtomicBool::new(false));

        let pending_cookies: Arc<Mutex<Vec<nsICookieWrapper>>> = Arc::new(Mutex::new(Vec::new()));

        // Clone tx for the observer to send messages directly
        let client = self.ipc_client.borrow_mut();
        let tx_for_observer = client.tx.lock().expect("Could not lock sender").clone();
        drop(client);

        let (tx_thread, rx_thread) = ipc_channel::ipc::channel::<bool>().unwrap();

        let observer = Observer::allocate(InitObserver {
            profile_ready: profile_ready.clone(),
            pending_cookies: pending_cookies.clone(),
            thread_stop: tx_thread,
            tx: tx_for_observer,
        });
        let mut rv = unsafe {
            obssvc.AddObserver(
                observer.coerce::<nsIObserver>(),
                profile_after_change.as_ptr(),
                false,
            )
        };
        assert!(rv.succeeded());

        rv = unsafe {
            obssvc.AddObserver(
                observer.coerce::<nsIObserver>(),
                xpcom_shutdown.as_ptr(),
                false,
            )
        };
        assert!(rv.succeeded());

        rv = unsafe {
            obssvc.AddObserver(
                observer.coerce::<nsIObserver>(),
                quit_application.as_ptr(),
                false,
            )
        };
        assert!(rv.succeeded());
        trace!("FeltClientThread::start_thread(): added observers");

        let barrier = self.startup_ready.clone();
        let profile_ready_internal = profile_ready.clone();

        // Clone the tx: one for the background thread to signal existing,
        // one for us to immediately notify Felt is ready (to receive URLs etc),
        // this works because ipc-channel::ipc::IpcSender is Send + Sync.
        // Take the rx, only needed in the receive thread (and it's not Sync).
        let mut client = self.ipc_client.borrow_mut();
        let rx_for_thread = client.rx.take();
        let tx_for_thread = client.tx.clone();
        drop(client);

        trace!("FeltClientThread::start_thread(): started thread: build runnable");
        let _ = moz_task::RunnableBuilder::new("felt_client::ipc_loop", move || {
            trace!("FeltClientThread::start_thread(): felt_client thread runnable");
            trace!("FeltClientThread::start_thread(): felt_client version OK");

            let mut rx_set = ipc_channel::ipc::IpcReceiverSet::new().unwrap();
            let rx_thread_id = rx_set.add(rx_thread).unwrap();
            let rx_client_id = rx_set.add(rx_for_thread.unwrap()).unwrap();

            'thread_loop: loop {
                let events = match rx_set.select() {
                    Ok(events) => events,
                    Err(err) => {
                        handle_receive_event(Err(err), rx_client_id, &tx_for_thread);
                        break;
                    }
                };

                for event in events.into_iter() {
                    let Some(event) = handle_receive_event(Ok(event), rx_client_id, &tx_for_thread) else {
                        break 'thread_loop;
                    };
                    match event {
                        ipc_channel::ipc::IpcSelectionResult::MessageReceived(id, data) if id == rx_client_id => {
                            match data.to() {
                                Ok(FeltMessage::Cookie(felt_cookie)) => {
                                    trace!("FeltClientThread::felt_client::ipc_loop(): received cookie: {:?}", felt_cookie.clone());
                                    if profile_ready_internal.load(Ordering::Relaxed) {
                                        utils::inject_one_cookie(felt_cookie);
                                    } else if let Ok(mut cookies) = pending_cookies.lock() {
                                        cookies.push(felt_cookie);
                                    }
                                },
                                Ok(FeltMessage::BoolPreference((name, value))) => {
                                    trace!("FeltClientThread::felt_client::ipc_loop(): BoolPreference({}, {})", name, value);
                                    utils::inject_bool_pref(name, value);
                                },
                                Ok(FeltMessage::StringPreference((name, value))) => {
                                    if name == "enterprise.console.address" {
                                        utils::set_console_url(value.clone());
                                    }
                                    trace!("FeltClientThread::felt_client::ipc_loop(): StringPreference({}, {})", name, value);
                                    utils::inject_string_pref(name, value);
                                },
                                Ok(FeltMessage::IntPreference((name, value))) => {
                                    trace!("FeltClientThread::felt_client::ipc_loop(): IntPreference({}, {})", name, value);
                                    utils::inject_int_pref(name, value);
                                },
                                Ok(FeltMessage::StartupReady) => {
                                    trace!("FeltClientThread::felt_client::ipc_loop(): StartupReady");
                                    let barrier = barrier.clone();
                                    // We spawn this onto the main thread to ensure that any other tasks spawned to the main thread
                                    // previously (e.g. setting preferences) are completed before we set the startup_ready flag.
                                    utils::do_main_thread("felt_notify_observers", async move {
                                        barrier.store(true, Ordering::Release);
                                    });
                                    trace!("FeltClientThread::felt_client::ipc_loop(): StartupReady: unblocking");
                                },
                                Ok(FeltMessage::RestartForced) => {
                                    trace!("FeltClientThread::felt_client::ipc_loop(): RestartForced");
                                    utils::notify_observers("felt-restart-forced".to_string());
                                },
                                Ok(FeltMessage::UpdateReady) => {
                                    trace!("FeltClientThread::felt_client::ipc_loop(): UpdateReady");
                                    utils::notify_observers("felt-update-ready".to_string());
                                },
                                Ok(FeltMessage::AccessToken((access_token, expires_at))) => {
                                    if let Ok(mut tokens) = TOKENS.write() {
                                        *tokens = Tokens { access_token, refresh_token: String::default(), expires_at };
                                        trace!("FeltClientThread::felt_client::ipc_loop(): access_token({})", tokens.access_token);
                                        utils::notify_observers("felt-firefox-access-token-refreshed".to_string());
                                    } else {
                                        trace!("FeltClientThread::felt_client::ipc_loop(): ERROR setting access token");
                                    }
                                }
                                Ok(FeltMessage::PrimarySecret(hex)) => {
                                    // Hand the console-supplied primarySecret straight to
                                    // its consumers; Felt keeps no copy.
                                    // Do NOT trace the value.
                                    utils::deliver_primary_secret(hex);
                                    trace!("FeltClientThread::felt_client::ipc_loop(): PrimarySecret delivered to storage");
                                }
                                Ok(FeltMessage::StartupPolicies(json)) => {
                                    trace!("FeltClientThread::felt_client::ipc_loop(): StartupPolicies({} bytes)", json.len());
                                    if let Ok(mut policies) = utils::STARTUP_POLICIES.lock() {
                                        *policies = Some(json);
                                    }
                                },
                                Ok(FeltMessage::Shutdown) => {
                                    trace!("FeltClientThread::felt_client::ipc_loop(): Shutdown");
                                    utils::notify_observers("felt-firefox-shutdown".to_string());
                                },
                                Ok(FeltMessage::OpenURL((url, disposition, focus_hint))) => {
                                    trace!(
                                        "FeltClientThread::felt_client::ipc_loop(): OpenURL({}, {}, {:?})",
                                        url,
                                        disposition,
                                        focus_hint
                                    );
                                    utils::open_url_in_firefox(url, disposition, focus_hint);
                                },
                                Ok(msg) => {
                                    trace!("FeltClientThread::felt_client::ipc_loop(): UNEXPECTED MSG {:?}", msg);
                                },
                                Err(serde_error) => {
				    trace!("FeltClientThread::felt_client::ipc_loop(): MESSAGE SERDE ERROR: {}", serde_error);
                                },
                            }
                        },

                        ipc_channel::ipc::IpcSelectionResult::MessageReceived(id, data) if id == rx_thread_id => {
                            trace!("FeltClientThread::felt_client::ipc_loop(): MessageReceived THREAD id={} rx_client_id={} rx_thread_id={}...", id, rx_client_id, rx_thread_id);
                            let msg: Result<bool, ipc_channel::SerDeError> = data.to();
                            match msg {
                                Ok(true) => {
                                    trace!("FeltClientThread::felt_client::ipc_loop(): TRUE on THREAD ... STOPPING");
                                    break 'thread_loop;
                                },
                                Ok(false) => {
                                    trace!("FeltClientThread::felt_client::ipc_loop(): FALSE on THREAD? ??...");
                                    panic!("Unexpected message received");
                                },
                                Err(err) => {
                                    trace!("FeltClientThread::felt_client::ipc_loop(): ERROR on THREAD? ??... {:?}", err);
                                    panic!("Unexpected error: {:?}", err);
                                }
                            }
                        },

                        ipc_channel::ipc::IpcSelectionResult::MessageReceived(id, _) => {
                            trace!("FeltClientThread::felt_client::ipc_loop(): MessageReceived OTHER id={} rx_client_id={} rx_thread_id={}...", id, rx_client_id, rx_thread_id);
                        },

                        ipc_channel::ipc::IpcSelectionResult::ChannelClosed(_) => unreachable!("ChannelClosed must be handled by handle_receive_event so the browser shuts down when FELT disconnects"),
                    }
                }
                trace!("FeltClientThread::felt_client::ipc_loop(): DONE");
            }
            trace!("FeltClientThread::felt_client::ipc_loop(): THREAD END");
        })
        .may_block(true)
        .dispatch(&thread);
        trace!("FeltClientThread::start_thread(): task dispatched");

        NS_OK
    }

    pub fn is_disconnected(&self) -> bool {
        self.ipc_client
            .borrow()
            .tx
            .lock()
            .expect("Could not lock sender")
            .is_none()
    }

    pub fn is_startup_complete(&self) -> bool {
        // Wait for the thread to start up.
        self.startup_ready.load(Ordering::Acquire)
    }

    pub fn send_felt_ready(&self) {
        trace!("FeltClientThread::send_felt_ready()");
        let client = self.ipc_client.borrow();
        client.send_felt_ready();
    }

    pub fn notify_signout(&self) {
        trace!("FeltClientThread::notify_signout()");
        let client = self.ipc_client.borrow();
        client.notify_signout();
    }

    pub fn request_update_check(&self) -> nsresult {
        trace!("FeltClientThread::request_update_check()");
        self.ipc_client.borrow().request_update_check()
    }

    pub fn notify_crash_lock_intent(&self, lock_intent: bool) -> nsresult {
        trace!("FeltClientThread::notify_crash_lock_intent({})", lock_intent);
        let client = self.ipc_client.borrow();
        client.notify_crash_lock_intent(lock_intent)
    }

    pub fn notify_refresh_tokens(&self) {
        trace!("FeltClientThread::refresh_tokens()");
        let client = self.ipc_client.borrow();
        client.notify_refresh_tokens();
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[cfg(not(any(target_os = "linux", target_os = "windows")))]
    use ipc_channel::ipc::{channel, IpcOneShotServer, IpcSender};
    #[cfg(not(any(target_os = "linux", target_os = "windows")))]
    use std::thread;
    use std::sync::atomic::AtomicUsize;
    use std::sync::MutexGuard;

    pub(super) static SHUTDOWN_REQUESTS: AtomicUsize = AtomicUsize::new(0);

    // The flag and counter are process-wide, so tests must not run concurrently.
    static TEST_LOCK: Mutex<()> = Mutex::new(());

    fn reset_shutdown_state() -> MutexGuard<'static, ()> {
        let guard = TEST_LOCK.lock().unwrap_or_else(|e| e.into_inner());
        MANAGED_APP_SHUTDOWN_REQUESTED.store(false, Ordering::Release);
        SHUTDOWN_REQUESTS.store(0, Ordering::Release);
        guard
    }

    fn connected_client() -> (FeltClientThread, ipc_channel::ipc::IpcReceiver<FeltMessage>) {
        let (tx, rx) = ipc_channel::ipc::channel().unwrap();
        (
            FeltClientThread {
                ipc_client: RefCell::new(FeltIpcClient {
                    tx: Arc::new(Mutex::new(Some(tx))),
                    rx: None,
                }),
                startup_ready: Arc::new(AtomicBool::new(false)),
            },
            rx,
        )
    }

    #[test]
    fn channel_closed_requests_shutdown_without_completing_startup() {
        let _guard = reset_shutdown_state();
        let (client, _rx) = connected_client();
        let (server_tx, client_rx) = ipc_channel::ipc::channel::<FeltMessage>().unwrap();
        let mut receivers = ipc_channel::ipc::IpcReceiverSet::new().unwrap();
        let client_id = receivers.add(client_rx).unwrap();
        drop(server_tx);

        let events = receivers.select().unwrap();
        assert_eq!(events.len(), 1);
        assert!(
            matches!(events[0], ipc_channel::ipc::IpcSelectionResult::ChannelClosed(id) if id == client_id)
        );
        for event in events {
            assert!(
                handle_receive_event(Ok(event), client_id, &client.ipc_client.borrow().tx)
                    .is_none()
            );
        }

        assert!(client.is_disconnected());
        assert!(!client.is_startup_complete());
        assert!(!is_managed_app_shutdown_requested());
        assert_eq!(SHUTDOWN_REQUESTS.load(Ordering::Acquire), 1);
        assert!(client.request_update_check() == NS_ERROR_NOT_CONNECTED);

        assert!(handle_receive_event(
            Ok(ipc_channel::ipc::IpcSelectionResult::ChannelClosed(
                client_id
            )),
            client_id,
            &client.ipc_client.borrow().tx,
        )
        .is_none());
        assert_eq!(SHUTDOWN_REQUESTS.load(Ordering::Acquire), 1);
    }

    #[test]
    fn channel_closed_during_normal_shutdown_requests_nothing() {
        let _guard = reset_shutdown_state();
        let (client, _rx) = connected_client();
        MANAGED_APP_SHUTDOWN_REQUESTED.store(true, Ordering::Release);

        assert!(!client.is_disconnected());
        assert!(!client.is_startup_complete());
        assert!(handle_receive_event(
            Ok(ipc_channel::ipc::IpcSelectionResult::ChannelClosed(1)),
            1,
            &client.ipc_client.borrow().tx,
        )
        .is_none());
        assert!(client.is_disconnected());
        assert_eq!(SHUTDOWN_REQUESTS.load(Ordering::Acquire), 0);
    }

    #[test]
    fn stop_channel_closed_does_not_request_shutdown() {
        let _guard = reset_shutdown_state();
        let (client, _rx) = connected_client();
        let (server_tx, client_rx) = ipc_channel::ipc::channel::<FeltMessage>().unwrap();
        let (stop_tx, stop_rx) = ipc_channel::ipc::channel::<bool>().unwrap();
        let mut receivers = ipc_channel::ipc::IpcReceiverSet::new().unwrap();
        let client_id = receivers.add(client_rx).unwrap();
        let stop_id = receivers.add(stop_rx).unwrap();
        drop(stop_tx);

        let events = receivers.select().unwrap();
        assert_eq!(events.len(), 1);
        assert!(
            matches!(events[0], ipc_channel::ipc::IpcSelectionResult::ChannelClosed(id) if id == stop_id)
        );
        for event in events {
            assert!(
                handle_receive_event(Ok(event), client_id, &client.ipc_client.borrow().tx)
                    .is_none()
            );
        }
        assert!(!client.is_disconnected());
        assert_eq!(SHUTDOWN_REQUESTS.load(Ordering::Acquire), 0);
        drop(server_tx);
    }

    #[test]
    fn selection_failure_requests_shutdown() {
        let _guard = reset_shutdown_state();
        let (client, _rx) = connected_client();
        assert!(handle_receive_event(
            Err(std::io::Error::other("selection failed")),
            1,
            &client.ipc_client.borrow().tx,
        )
        .is_none());
        assert!(client.is_disconnected());
        assert!(!client.is_startup_complete());
        assert_eq!(SHUTDOWN_REQUESTS.load(Ordering::Acquire), 1);
    }

    #[test]
    fn received_message_keeps_loop_running() {
        let _guard = reset_shutdown_state();
        let (client, _rx) = connected_client();
        let (tx, rx) = ipc_channel::ipc::channel::<FeltMessage>().unwrap();
        let mut receivers = ipc_channel::ipc::IpcReceiverSet::new().unwrap();
        let client_id = receivers.add(rx).unwrap();
        tx.send(FeltMessage::StartupReady).unwrap();

        let events = receivers.select().unwrap();
        assert_eq!(events.len(), 1);
        for event in events {
            let event =
                handle_receive_event(Ok(event), client_id, &client.ipc_client.borrow().tx).unwrap();
            let (id, message) = event.unwrap();
            assert_eq!(id, client_id);
            assert!(matches!(message.to().unwrap(), FeltMessage::StartupReady));
        }
        assert!(!client.is_disconnected());
        assert_eq!(SHUTDOWN_REQUESTS.load(Ordering::Acquire), 0);
    }

    #[test]
    fn send_failure_does_not_request_shutdown() {
        let _guard = reset_shutdown_state();
        let (client, rx) = connected_client();
        drop(rx);

        assert!(client.request_update_check() == NS_ERROR_CONNECTION_REFUSED);
        assert!(!client.is_disconnected());
        assert!(!is_managed_app_shutdown_requested());
        assert_eq!(SHUTDOWN_REQUESTS.load(Ordering::Acquire), 0);
    }

    #[test]
    fn missing_sender_does_not_request_shutdown() {
        let _guard = reset_shutdown_state();
        let client = FeltIpcClient::default();

        assert!(client.request_update_check() == NS_ERROR_NOT_CONNECTED);
        assert!(!is_managed_app_shutdown_requested());
        assert_eq!(SHUTDOWN_REQUESTS.load(Ordering::Acquire), 0);
    }

    #[test]
    fn channel_closed_without_sender_does_not_request_shutdown() {
        let _guard = reset_shutdown_state();
        let client = FeltIpcClient::default();

        assert!(handle_receive_event(
            Ok(ipc_channel::ipc::IpcSelectionResult::ChannelClosed(1)),
            1,
            &client.tx,
        )
        .is_none());
        assert!(client.tx.lock().unwrap().is_none());
        assert!(!is_managed_app_shutdown_requested());
        assert_eq!(SHUTDOWN_REQUESTS.load(Ordering::Acquire), 0);
    }

    #[test]
    fn selection_failure_without_sender_does_not_request_shutdown() {
        let _guard = reset_shutdown_state();
        let client = FeltIpcClient::default();

        assert!(handle_receive_event(
            Err(std::io::Error::other("selection failed")),
            1,
            &client.tx,
        )
        .is_none());
        assert!(client.tx.lock().unwrap().is_none());
        assert!(!is_managed_app_shutdown_requested());
        assert_eq!(SHUTDOWN_REQUESTS.load(Ordering::Acquire), 0);
    }

    #[test]
    fn successful_send_requests_nothing() {
        let _guard = reset_shutdown_state();
        let (client, rx) = connected_client();

        assert!(client.request_update_check() == NS_OK);
        assert!(matches!(rx.recv().unwrap(), FeltMessage::CheckForUpdates));
        assert!(!client.is_disconnected());
        assert!(!is_managed_app_shutdown_requested());
        assert_eq!(SHUTDOWN_REQUESTS.load(Ordering::Acquire), 0);
    }

    // Plays the endpoint the browser is told about: accepts the browser's
    // connection and answers with the channel the browser talks back on, as
    // FeltXPCOM::ipc_channel does. Reports whether it got to answer the browser.
    #[cfg(not(any(target_os = "linux", target_os = "windows")))]
    fn endpoint() -> (thread::JoinHandle<bool>, String) {
        let (server, name) = IpcOneShotServer::<IpcSender<FeltMessage>>::new().unwrap();
        let felt = thread::spawn(move || match server.accept() {
            Ok((_rx, tx)) => {
                let (tx_firefox_to_felt, _rx_felt) = channel::<FeltMessage>().unwrap();
                tx.send(FeltMessage::ClientChannel(tx_firefox_to_felt))
                    .is_ok()
            }
            Err(_) => false,
        });
        (felt, name)
    }

    // Bug 2073022: the browser must only complete the handshake with the felt
    // process that spawned it, whatever process the endpoint name resolves to.
    // Only macOS has a named endpoint; elsewhere the browser inherits its end.
    #[cfg(not(any(target_os = "linux", target_os = "windows")))]
    #[test]
    fn browser_connects_to_the_endpoint_of_the_expected_pid() {
        let (felt, name) = endpoint();
        let client = FeltIpcClient::new(name, std::process::id());
        assert!(felt.join().unwrap(), "felt answered the browser");
        let client = client.expect("the browser accepts felt's endpoint");
        assert!(client.tx.lock().unwrap().is_some() && client.rx.is_some());
    }

    #[cfg(not(any(target_os = "linux", target_os = "windows")))]
    #[test]
    fn browser_refuses_an_endpoint_of_another_pid() {
        let (impostor, name) = endpoint();
        let client = FeltIpcClient::new(name, std::process::id() + 1);
        let impostor_was_answered = impostor.join().unwrap();
        assert!(
            matches!(client, Err(HandshakeError::Refused { .. })),
            "the browser refuses the impostor"
        );
        // A Mach send right has no attestable owner, so the browser needs the
        // reply to decide.
        assert!(impostor_was_answered);
    }
}
