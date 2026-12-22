# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

# Access Connector is an Enterprise feature name and must not be translated.
-enterprise-feature-access-connector = Access Connector
# Lockdown Mode is an Enterprise feature name and must not be translated.
-enterprise-feature-lockdown-mode = Lockdown Mode

# Shown in the About dialog on enterprise builds.
aboutdialog-managed-notice = Your browser is being managed by your organization.

# Shown in the About dialog on enterprise nightly builds.
warningdesc-version-enterprise-nightly = The { -brand-nightly-channel } release channel is experimental and may be unstable.

# Shown in the about:support "Application Basics" table on enterprise builds.
app-basics-device-id = Device ID

# Shown in the about:support "Security Software" section on enterprise builds.
# Endpoint Detection and Response is an industry term and must remain in English.
security-software-edr = Endpoint Detection and Response

# Shown in the about:support "Security Software" section on enterprise builds.
security-software-disk-encryption = Disk Encryption

# All relevant storage was checked and is encrypted: the operating-system volume,
# other mounted fixed volumes (storage areas on non-removable disks), and active
# Linux swap (disk space used to hold memory contents). Linux boot partitions
# mounted at /boot, /boot/efi, or /efi are excluded. This variant is used when
# the encryption technology name is unavailable.
security-software-disk-encryption-full = Enabled

# All relevant storage was checked and is encrypted, including the operating-system
# volume, other mounted fixed volumes, and active Linux swap. Linux boot
# partitions mounted at /boot, /boot/efi, or /efi are excluded.
# Variables:
#   $method (String): Encryption technology name: "BitLocker", "FileVault",
#   "dm-crypt", or "ZFS". Inserted unchanged; do not translate the name.
security-software-disk-encryption-full-with-method = Enabled ({ $method })

# The operating-system volume is encrypted and no unencrypted storage was found,
# but Firefox could not verify encryption for all relevant storage. "Inspection
# incomplete" describes an incomplete check, not encryption still in progress.
# This variant is used when the encryption technology name is unavailable.
security-software-disk-encryption-enabled = Enabled; inspection incomplete

# The operating-system volume is encrypted and no unencrypted storage was found,
# but Firefox could not verify encryption for all relevant storage. "Inspection
# incomplete" describes an incomplete check, not encryption still in progress.
# Variables:
#   $method (String): Encryption technology name: "BitLocker", "FileVault",
#   "dm-crypt", or "ZFS". Inserted unchanged; do not translate the name.
security-software-disk-encryption-enabled-with-method = Enabled ({ $method }); inspection incomplete

# The operating-system volume is encrypted, but another mounted fixed volume or
# active Linux swap is known to be unencrypted. "Partial" describes encryption
# coverage across storage areas, not the progress of an encryption operation.
# This variant is used when the encryption technology name is unavailable.
security-software-disk-encryption-partial = Partial; some storage areas are not encrypted

# The operating-system volume is encrypted, but another mounted fixed volume or
# active Linux swap is known to be unencrypted. "Partial" describes encryption
# coverage across storage areas, not the progress of an encryption operation.
# Variables:
#   $method (String): Encryption technology name: "BitLocker", "FileVault",
#   "dm-crypt", or "ZFS". Inserted unchanged; do not translate the name.
security-software-disk-encryption-partial-with-method = Partial ({ $method }); some storage areas are not encrypted

# The operating-system volume is not encrypted. Other storage may be encrypted.
security-software-disk-encryption-disabled = Disabled

# An inspected volume is being encrypted or decrypted. This describes an ongoing
# operation, unlike incomplete inspection or partial encryption coverage.
security-software-disk-encryption-in-progress = Encryption or decryption in progress

# Firefox could not determine whether the operating-system volume is encrypted.
# This does not mean that encryption is disabled.
security-software-disk-encryption-unknown = Unknown

# Shown in the about:support "Content Analysis (DLP)" section.
content-analysis-agent-path-does-not-apply = n/a
content-analysis-agent-builtin-version = Built-In Agent Version
content-analysis-agent-builtin-version-does-not-apply = n/a

enterprise-toolbar-button =
    .label = { -brand-short-name }
    .tooltiptext = { -brand-short-name }

enterprise-panel =
    .label = { -brand-short-name } panel
    .tooltiptext = { -brand-short-name } panel
enterprise-panel-alert = Some Activity Is Monitored
enterprise-panel-information = You’re signed into a company-managed browser. Certain browsing activity may be monitored by your company for security and compliance.
enterprise-panel-learn-more = Learn more
enterprise-panel-sign-out-btn =
    .label = Sign out…

enterprise-close-prompt-title = Close { -brand-short-name }?

# Variables:
#   $tabCount (Number): The number of tabs to be closed.
enterprise-close-prompt-title-with-tabcount-and-signout-warning =
    { $tabCount ->
        [one] Close { -brand-short-name } and { $tabCount } tab?
       *[other] Close { -brand-short-name } and { $tabCount } tabs?
    }

# Variables:
#   $tabCount (Number): The number of tabs to be closed.
enterprise-close-prompt-title-with-tabcount =
    { $tabCount ->
        [one] Close { $tabCount } tab?
       *[other] Close { $tabCount } tabs?
    }

enterprise-close-prompt-message = You’re about to sign out of { -brand-short-name } and end your session.

# Variables:
#   $tabCount (Number): The number of tabs to be closed.
enterprise-close-prompt-message-with-tabcount-and-signout-warning =
    { $tabCount ->
        [one] You’re about to sign out of { -brand-short-name } and close { $tabCount } tab.
       *[other] You’re about to sign out of { -brand-short-name } and close { $tabCount } tabs.
    }

enterprise-close-prompt-message-with-tabcount = Closing { -brand-short-name } will also sign you out.
enterprise-close-prompt-message-reauth = To use { -brand-short-name } again, you’ll need to reauthenticate through your organization’s SSO provider.
enterprise-close-prompt-checkbox-label = Warn me when closing { -brand-short-name } signs me out
enterprise-close-prompt-tabs-checkbox-label = Warn me when closing multiple tabs
enterprise-close-prompt-primary-btn-2 =
    .label = Close and sign out

# Shown instead of the sign-out variants when the session is locked (persisted)
# on close rather than signed out.
enterprise-close-prompt-message-lock = Your session will be locked.

# Variables:
#   $tabCount (Number): The number of tabs to be closed.
enterprise-close-prompt-message-with-tabcount-and-lock-warning =
    { $tabCount ->
        [one] Your session will be locked and { $tabCount } tab will close.
       *[other] Your session will be locked and { $tabCount } tabs will close.
    }

enterprise-close-prompt-message-with-tabcount-lock = Closing { -brand-short-name } will lock your session.
enterprise-close-prompt-message-lock-reauth = You can resume your session after authenticating on this device.
enterprise-close-prompt-checkbox-label-lock = Warn me when closing { -brand-short-name } locks my session
enterprise-close-prompt-primary-btn-lock-2 =
    .label = Close and lock

enterprise-quit-shortcut-prompt-title-with-tabs = Quit { -brand-short-name } or close current tab?
enterprise-quit-shortcut-prompt-title = Close window and quit { -brand-short-name }?
enterprise-quit-shortcut-prompt-message = Quitting will sign you out of your session. You’ll need to reauthenticate through your organization’s SSO provider.
enterprise-quit-shortcut-prompt-primary-btn-label = Quit and sign out

restart-forced-title = Restart { -brand-short-name }
restart-forced-heading = Restart to continue using { -brand-short-name }.
restart-forced-intro = Company policy requires that { -brand-short-name } be restarted.
window-restoration-info = Your windows and tabs will be quickly restored, except private ones.

restart-button-label = Restart { -brand-short-name }

# Variables:
#   $datetime (number) - Timestamp of the time the browser will be restarted at.
enterprise-relaunch-warning-message = <strong>Your administrator requires { -brand-short-name } to restart.</strong> It will restart at { DATETIME($datetime, dateStyle: "short", timeStyle: "short") }. Tabs will reopen.

# Variables:
#   $minutes (number) - How many minutes are left before the browser restarts.
enterprise-relaunch-imminent-message =
    { $minutes ->
        [one] <strong>{ -brand-short-name } will restart in { $minutes } minute.</strong> Save your work now. Tabs will reopen.
       *[other] <strong>{ -brand-short-name } will restart in { $minutes } minutes.</strong> Save your work now. Tabs will reopen.
    }

enterprise-relaunch-restart-now = Restart now

extension-firefox-enterprise-auto-name = { -brand-short-name } theme – auto
extension-firefox-enterprise-auto-description = Warm blush and apricot in light mode, deep violet and indigo in dark mode.

lockdown-mode-button =
    .aria-label = Viewing with restrictions
    .tooltiptext = Viewing with restrictions
lockdown-mode-popup-header = Viewing with restrictions applied
lockdown-mode-popup-message = You’re viewing this page with extra security protections applied by your organization. Some features may be limited to help reduce security risks.
lockdown-mode-details-label = { -enterprise-feature-lockdown-mode } protections
lockdown-mode-details-header =
    .title = { -enterprise-feature-lockdown-mode } protections

## Descriptions of the site protections applied by the organization. Each is
## shown beneath the name of the enterprise policy that enables it
## (HttpsOnly, DisableServiceWorkers, Container, DisableJit), which is not
## localized.

lockdown-mode-protection-https-only = Loads this site only over HTTPS; insecure pages won’t load.
lockdown-mode-protection-disable-service-workers = Stops background tasks, such as push notifications and offline use.
lockdown-mode-protection-container = Keeps this site’s cookies and logins separate from other tabs.
lockdown-mode-protection-disable-jit = Turns off JavaScript speed optimizations; complex sites may run slower.

##

access-connector-button =
    .aria-label = { -enterprise-feature-access-connector } enabled
    .tooltiptext = { -enterprise-feature-access-connector } enabled
access-connector-panel-header = { -enterprise-feature-access-connector } enabled
access-connector-panel-message = Connections to this site use additional authentication methods and are routed through a secure enterprise proxy.

access-connector-button-error =
    .aria-label = { -enterprise-feature-access-connector } unavailable
    .tooltiptext = { -enterprise-feature-access-connector } unavailable
access-connector-panel-header-error = { -enterprise-feature-access-connector } unavailable
access-connector-panel-message-error = The site is configured to use additional authentication methods and is routed through a secure enterprise proxy, but the { -enterprise-feature-access-connector } is currently unavailable. Try again later or contact your administrator if the issue continues.

blocked-by-policy-title-enterprise = Access to this site is restricted
neterror-blocked-by-policy-page-title-enterprise = Access to this site is restricted
neterror-blocked-by-policy-contact-admin = If you believe this is an error or need access for work purposes, please contact your IT administrator.

crashed-policy-auto-submit-title = Crash reports help us improve
crashed-policy-auto-submit-message = Your administrator has configured { -brand-short-name } to send crash reports automatically.

fp-neterror-access-connector-error-title = This website can’t be reached
fp-neterror-access-connector-error-description = Your organization routes this website through a secure connection service, but that service is currently unavailable.
fp-neterror-access-connector-error-contact-admin = Try again later, or contact your administrator if you need access.

# Labels the message an administrator wrote for the data protection rule that
# was matched, shown in the warn and block dialogs above that message.
contentanalysis-admin-message-label = Message from your administrator

# Shown in the about:preferences data collection section.
# Variant of data-collection (preferences.ftl) without the description.
data-collection-enterprise =
    .label = { -brand-short-name } data collection and use
    .searchkeywords = telemetry

# Shown in the about:preferences data collection section.
# Variant of data-collection-backlogged-crash-reports (preferences.ftl).
data-collection-backlogged-crash-reports-enterprise =
    .label = Automatically send crash reports
    .description = Crash reports help your organization diagnose and fix issues with the browser. Reports may include personal or sensitive data.
    .accesskey = c

# Title of the Terms of Use modal shown at first run.
# Variant of preonboarding-title (preonboarding.ftl).
preonboarding-enterprise-title = Welcome to { -brand-short-name }
# Subtitle of the Terms of Use modal shown at first run.
# Variant of preonboarding-subtitle (preonboarding.ftl), without the statement
# about sending data to Mozilla, since data collection is managed by the organization.
preonboarding-enterprise-subtitle = By continuing, you agree to the { -brand-product-name } Terms of Use and our Privacy Notice. Contact your administrator to learn more about your organization’s data policies.

# Written to the system clipboard in place of content that the user's data
# protection software flagged, until the user releases it from the data loss
# prevention panel (content-analysis-panel-title2 in browser.ftl) or it is
# superseded.
contentanalysis-clipboard-copy-warn-replacement = Your organization’s data protection software flagged this content. To use it anyway, open the DLP panel in { -brand-short-name } and choose Release.

## The content-analysis-indicator-local-copy-* strings are the tooltip (and
## accessible name) for the content analysis indicator while it has a dot
## because something the user copied is being kept inside the browser instead
## of on the system clipboard.
## Variables:
##   $agentName (String): The name of the DLP agent that is connected

# Shown while the DLP agent is checking the copy.
content-analysis-indicator-local-copy-pending-tooltip =
    .tooltiptext = Data Loss Prevention (DLP) by { $agentName } is checking what you copied. Click for more info.
# Shown when the DLP agent flagged the copy; the user can release it from the panel.
content-analysis-indicator-local-copy-warn-tooltip =
    .tooltiptext = Data Loss Prevention (DLP) by { $agentName } flagged what you copied. Click to review or release it.
# Shown when the DLP agent blocked the copy.
content-analysis-indicator-local-copy-blocked-tooltip =
    .tooltiptext = Data Loss Prevention (DLP) by { $agentName } blocked what you copied. Click for more info.

## The content-analysis-local-copy-* strings are for the entry in the content
## analysis (data loss prevention) panel about something the user copied to the
## clipboard that is being kept inside the browser (pasteable in the tab it was
## copied from) because the DLP software has not, or not yet, let it onto the
## system clipboard.

content-analysis-local-copy-status-pending = Checking what you copied. You can paste it in the tab you copied it from in the meantime.
content-analysis-local-copy-status-warn = Your organization only allows this content where it was copied from. To use it in another tab or another app, release it to your clipboard below.
content-analysis-local-copy-status-blocked = Your organization only allows this content where it was copied from. Pasting it into another tab or another app gives a message instead of the text.

##

# Shown in place of a text preview when the copied content has no plain text.
content-analysis-local-copy-formatted-content = Formatted content
# Variables:
#   $host (String): The host name of the page the content was copied from
content-analysis-local-copy-source = Copied from { $host }
# Puts the flagged copy on the system clipboard anyway.
content-analysis-local-copy-release-button =
    .label = Release

# Throwaway string to exercise the enterprise-l10n linter. Do not land.
enterprise-l10n-linter-test = This string must not land
