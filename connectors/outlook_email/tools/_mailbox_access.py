"""Whose identity a shared-mailbox call runs as.

A tool given `mailbox` reaches another mailbox at Graph's `/users/{mailbox}`.
The connection's `shared_mailbox_access` setting (header
`X-Shared-Mailbox-Access`) decides with whose token:

- `app_only` (also when the header is absent): the app's own client-credentials
  token, so the app's application permission decides what it can reach. This is
  how every connection worked before the setting existed.
- `delegated`: the signed-in user's own token, so Exchange applies that user's
  rights on the mailbox (Full Access to read, Send As or Send on Behalf to
  send). It needs the delegated permissions `Mail.ReadWrite.Shared` and
  `Mail.Send.Shared` consented for the app.

There is no fallback from one to the other: a call that fails in one mode is
reported, never retried as the other identity. `allowed_mailboxes` is checked
in both modes before any Graph call.
"""

from typing import Dict, Optional

from .._shared.microsoft_graph import GraphAuthError

ACCESS_APP_ONLY = "app_only"
ACCESS_DELEGATED = "delegated"
SHARED_MAILBOX_ACCESS_MODES = (ACCESS_APP_ONLY, ACCESS_DELEGATED)

SHARED_READ_SCOPES = ("mail.readwrite.shared", "mail.read.shared")


class MailboxAccessError(GraphAuthError):
    """A shared-mailbox failure the caller can act on, with a stable `code`.

    A GraphAuthError, so `graph_failure` keeps its message instead of hiding it
    behind a bare "Failed to ..."."""

    code = "shared_mailbox_error"


class InvalidMailboxAccessMode(MailboxAccessError):
    code = "invalid_shared_mailbox_access"


class SharedPermissionNotGranted(MailboxAccessError):
    code = "shared_permission_not_granted"


class SharedMailboxAccessDenied(MailboxAccessError):
    code = "shared_mailbox_access_denied"


class AppOnlyRequired(MailboxAccessError):
    code = "app_only_required"


def shared_mailbox_access(credentials: Dict[str, str]) -> str:
    """The connection's mode. Absent or empty means app-only, as before."""
    raw = (credentials.get("shared_mailbox_access") or "").strip().lower()
    if not raw:
        return ACCESS_APP_ONLY
    if raw not in SHARED_MAILBOX_ACCESS_MODES:
        raise InvalidMailboxAccessMode(
            "X-Shared-Mailbox-Access must be 'delegated' or 'app_only'"
        )
    return raw


def require_app_only(credentials: Dict[str, str], action: str) -> None:
    """Refuse an app-only-only tool on a connection set to delegated access.

    A delegated connection never borrows the app's own token, even for a tool
    that has no delegated form."""
    if shared_mailbox_access(credentials) == ACCESS_DELEGATED:
        raise AppOnlyRequired(
            f"{action} needs app-only access; this connection uses the "
            "signed-in user's access (X-Shared-Mailbox-Access: delegated)"
        )


def granted_scopes(scope: Optional[str]) -> set:
    """The token response's space-separated `scope`, as bare lower-case names.

    Microsoft may return each scope as a full resource URI
    (`https://graph.microsoft.com/Mail.Read`) or bare (`Mail.Read`)."""
    return {item.rsplit("/", 1)[-1].lower() for item in (scope or "").split() if item}


def denied_error(mailbox: str, scope: Optional[str]) -> MailboxAccessError:
    """The error for a 403 on a delegated shared-mailbox call.

    A token that carries no shared-mail permission at all means consent is
    missing, which no Exchange permission can fix. Otherwise Exchange refused
    this user on this mailbox. A response with no `scope` cannot tell the two
    apart, so the message names both."""
    granted = granted_scopes(scope)
    if scope is not None and not granted.intersection(SHARED_READ_SCOPES):
        return SharedPermissionNotGranted(
            "The app has not been granted the delegated permission "
            "Mail.ReadWrite.Shared (and Mail.Send.Shared to send) for this "
            "account. An administrator can grant consent, or the user can "
            "reconnect and accept it."
        )
    if scope is None:
        return SharedMailboxAccessDenied(
            f"Access to {mailbox} was denied. The signed-in account needs Full "
            f"Access on {mailbox} (Send As or Send on Behalf to send from it), "
            "and the app needs Mail.ReadWrite.Shared and Mail.Send.Shared."
        )
    return SharedMailboxAccessDenied(
        f"Access to {mailbox} was denied. The signed-in account needs Full "
        f"Access on {mailbox}, and Send As or Send on Behalf to send from it."
    )
