"""Which recipient domains a send may reach.

Whoever runs the connector sets the policy, per request, in two headers:

    X-Recipient-Domain-Allowlist: example.com, *.partner.example
    X-Recipient-Domain-Blocklist: gmail.com

A recipient is refused when its domain is on the blocked list, or when an
allowed list is set and the domain is not on it. `example.com` matches that
domain only; `*.example.com` matches its subdomains, not `example.com` itself.
With neither header set there is no policy and every send behaves as before.

The check runs on the FINAL recipients of a send, which are not always the
arguments: a reply-all takes the thread's recipients, and `send_draft` sends
whatever the draft holds. Callers pass the Graph message they are about to
send (or the draft they are about to send), never the raw arguments.

A malformed header refuses every send rather than being ignored: a policy that
silently does nothing is worse than no send at all. Each label must be letters,
digits and inner hyphens once IDNA-encoded, so a URL, a port or a path is
malformed rather than an entry that matches no address (in the blocked list
that would block nothing).

Under a credentials file, a list the file sets wins over the header, and a
header fills only a list the file leaves unset. The keys are deliberately not
target keys (`magone_mcp_core.credentials.is_target_key` drops those from a
header once the file holds a secret): an empty list here means any domain, so
dropping a header's list would widen the connection, not narrow it.

An address with no domain (an Exchange X500 address on a thread) is refused
under any policy, since no list can say whether it is allowed.
"""

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from email.utils import parseaddr
from typing import Any

RECIPIENT_POLICY_HEADERS = ["X-Recipient-Domain-Allowlist", "X-Recipient-Domain-Blocklist"]

ALLOWED_KEY = "recipient_domain_allowlist"
BLOCKED_KEY = "recipient_domain_blocklist"

RECIPIENT_FIELDS = ("toRecipients", "ccRecipients", "bccRecipients")

# The `$select` a draft is read with before it is sent.
DRAFT_RECIPIENTS_SELECT = "$select=" + ",".join(RECIPIENT_FIELDS)

MAX_DOMAIN_LENGTH = 253
# One DNS label, after IDNA encoding (RFC 1035 letters-digits-hyphen, 63 max).
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
WILDCARD_PREFIX = "*."


class RecipientPolicyRefused(ValueError):
    """A send refused by the recipient policy, or by a malformed one. Nothing
    was sent. The message is safe to show: it names the domain, never the
    policy's lists."""


@dataclass(frozen=True)
class RecipientPolicy:
    allowed: frozenset[str]
    blocked: frozenset[str]


def normalize_domain(raw: str) -> str | None:
    """Lowercase, IDNA-encoded, no trailing dot. None when it is not a domain."""
    domain = raw.strip().lower().rstrip(".")
    if not domain or "@" in domain or any(ch.isspace() for ch in domain):
        return None
    try:
        domain = domain.encode("idna").decode("ascii")
    except UnicodeError:
        return None
    if len(domain) > MAX_DOMAIN_LENGTH or "." not in domain:
        return None
    labels = domain.split(".")
    if not all(_LABEL.fullmatch(label) for label in labels) or labels[-1].isdigit():
        return None
    return domain


def _normalize_entry(raw: str) -> str | None:
    """A policy entry: a domain, or `*.` and a domain."""
    entry = raw.strip()
    if entry.startswith(WILDCARD_PREFIX):
        domain = normalize_domain(entry[len(WILDCARD_PREFIX) :])
        return WILDCARD_PREFIX + domain if domain else None
    if "*" in entry:
        return None
    return normalize_domain(entry)


def _parse_list(raw: str | None, header: str) -> frozenset[str]:
    entries = set()
    for part in (raw or "").split(","):
        if not part.strip():
            continue
        entry = _normalize_entry(part)
        if entry is None:
            raise RecipientPolicyRefused(
                f"The recipient policy is malformed: {header} has an invalid entry"
            )
        entries.add(entry)
    return frozenset(entries)


def policy_from(credentials: Mapping[str, Any]) -> RecipientPolicy | None:
    """The policy this request carries, or None when it carries none."""
    allowed = _parse_list(credentials.get(ALLOWED_KEY), RECIPIENT_POLICY_HEADERS[0])
    blocked = _parse_list(credentials.get(BLOCKED_KEY), RECIPIENT_POLICY_HEADERS[1])
    if not allowed and not blocked:
        return None
    return RecipientPolicy(allowed=allowed, blocked=blocked)


def _matches(domain: str, entries: Iterable[str]) -> bool:
    for entry in entries:
        if entry.startswith(WILDCARD_PREFIX):
            if domain.endswith("." + entry[len(WILDCARD_PREFIX) :]):
                return True
        elif domain == entry:
            return True
    return False


def domain_of(address: str) -> str | None:
    """The domain of an address, read the way a mail client reads it, so a
    display name such as `"a@good.example" <b@evil.example>` yields `evil.example`."""
    _, addr_spec = parseaddr(address or "")
    local, sep, domain = addr_spec.rpartition("@")
    if not sep or not local:
        return None
    return normalize_domain(domain)


def recipient_addresses(message: Mapping[str, Any]) -> list[str]:
    """Every address in a Graph message's To, Cc and Bcc."""
    addresses = []
    for field in RECIPIENT_FIELDS:
        for recipient in message.get(field) or []:
            email = (recipient or {}).get("emailAddress") or {}
            addresses.append(str(email.get("address") or ""))
    return addresses


def check_addresses(policy: RecipientPolicy, addresses: Iterable[str]) -> None:
    """Raise RecipientPolicyRefused on the first address the policy refuses."""
    for address in addresses:
        domain = domain_of(address)
        if domain is None:
            raise RecipientPolicyRefused(
                "A recipient address has no readable domain, so the recipient policy "
                "cannot allow it"
            )
        if _matches(domain, policy.blocked):
            raise RecipientPolicyRefused(
                f"Recipient domain '{domain}' is blocked by the recipient policy"
            )
        if policy.allowed and not _matches(domain, policy.allowed):
            raise RecipientPolicyRefused(
                f"Recipient domain '{domain}' is not allowed by the recipient policy"
            )


def enforce_recipient_policy(credentials: Mapping[str, Any], message: Mapping[str, Any]) -> None:
    """Refuse `message` (a Graph message about to be sent) if the request's
    policy does not allow every one of its recipients. No policy: no-op."""
    policy = policy_from(credentials)
    if policy is not None:
        check_addresses(policy, recipient_addresses(message))


def has_recipient_policy(credentials: Mapping[str, Any]) -> bool:
    """Whether the request carries a policy, malformed or not. Lets a caller
    skip the extra Graph read a draft check needs when there is none."""
    return bool(
        str(credentials.get(ALLOWED_KEY) or "").strip()
        or str(credentials.get(BLOCKED_KEY) or "").strip()
    )


def final_draft_recipients(created: Mapping[str, Any], patch: Mapping[str, Any]) -> dict[str, Any]:
    """The recipients a draft holds after `patch` is applied to `created`.

    A Graph PATCH replaces a recipient collection wholesale, so each field is
    the patch's when the patch sets it, else what the draft was created with.
    """
    return {
        field: patch[field] if field in patch else created.get(field) or []
        for field in RECIPIENT_FIELDS
    }
