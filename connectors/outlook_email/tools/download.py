"""File download helper with SSRF protection."""

import asyncio
import base64
import os
import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import unquote, urlparse

import httpx
from magone_mcp_core import SSRFBlocked, validate_url
from magone_mcp_core.net import reject_blocked_peer

from ._budget import AttachmentBudgetExceeded, SizeBudget
from ._constants import INLINE_ATTACHMENT_LIMIT, MAX_DOWNLOAD_SIZE

MAX_REDIRECTS = 5
# Ceiling on downloads in flight at once. Without it, MAX_ATTACHMENTS URLs at
# MAX_DOWNLOAD_SIZE each can all be resident before the combined-size check
# runs, and the server sets no uvicorn concurrency limit to bound that.
MAX_CONCURRENT_DOWNLOADS = 3
# Many hosts (Cloudflare-fronted CDNs, Wikimedia) reject requests whose
# User-Agent is missing or a scripting-library default (e.g. python-httpx),
# returning 403. The connector sends its own descriptive one instead, with a
# URL to read about it, which is what those hosts' policies ask a client for.
# It is `server.USER_AGENT`, read at call time because server.py imports this
# module.


def _sanitize_filename(filename: str) -> str:
    """Strip path components and non-safe characters; fall back to a default name."""
    filename = os.path.basename(filename)
    filename = re.sub(r"[^\w.\-]", "_", filename)
    return filename or "attachment"


def filename_from_disposition(header: str) -> Optional[str]:
    """The filename a Content-Disposition header names, or None.

    Reads RFC 6266's extended form first (`filename*=UTF-8''My%20file.png`, which is what S3
    returns for a presigned URL signed with ResponseContentDisposition), then the plain
    `filename="x"` / `filename=x` form. Reading only the plain form drops the original name
    of every file served the extended way, so it arrives named after its storage key."""
    if not header:
        return None
    ext = re.search(r"filename\*\s*=\s*([^;]+)", header, re.IGNORECASE)
    if ext:
        # charset'language'percent-encoded-value; the language part is usually empty. Split the
        # charset off BEFORE stripping quotes, so an empty value cannot return the charset as a name,
        # and decode with the charset the header names (UTF-8 when it names none or an unknown one).
        value, charset = ext.group(1).strip(), "utf-8"
        match = re.match(r"([^']*)'[^']*'(.*)$", value)
        if match:
            charset, value = match.group(1).strip() or "utf-8", match.group(2)
        value = value.strip().strip("\"'")
        try:
            name = unquote(value, encoding=charset, errors="replace").strip()
        except LookupError:
            name = unquote(value, errors="replace").strip()
        if name:
            return name
    plain = re.search(r'(?<![\w*])filename\s*=\s*("([^"]*)"|[^;]*)', header, re.IGNORECASE)
    if plain:
        name = (
            (plain.group(2) if plain.group(2) is not None else plain.group(1)).strip().strip("\"'")
        )
        if name:
            return name
    return None


def _check_url(url: str) -> None:
    """Refuse a URL that is not http(s) or that resolves to an internal address.

    The address decision is the framework's `validate_url`, the one SSRF check
    in this repository. Its two exception types become `ValueError`, which
    `gather_attachments` reports to the caller as a failed download.
    """
    try:
        validate_url(url)
    except SSRFBlocked as exc:
        raise ValueError(f"Access to internal addresses is not allowed: {exc}") from exc


async def download_file(url: str, budget: Optional[SizeBudget] = None) -> tuple[bytes, str, str]:
    """Download file from URL, return (content, filename, content_type).

    Retries once on a transient RemoteProtocolError (server dropped the
    connection without responding); GET is idempotent so the retry is safe.
    The first attempt's partial bytes are rewound off *budget* before the
    retry re-charges them.
    """
    mark = budget.mark() if budget else 0
    try:
        return await _fetch_file(url, budget)
    except httpx.RemoteProtocolError:
        if budget:
            budget.rewind(mark)
        return await _fetch_file(url, budget)


async def _fetch_file(url: str, budget: Optional[SizeBudget] = None) -> tuple[bytes, str, str]:
    """Single download attempt. Handles redirects manually, validating each hop
    before connecting and the address actually connected to once it is."""
    from ..server import USER_AGENT

    # Disable auto-follow - we check each redirect target for SSRF before following
    async with httpx.AsyncClient(
        timeout=60.0,
        follow_redirects=False,
        headers={"User-Agent": USER_AGENT},
    ) as client:
        current_url = url
        for _ in range(MAX_REDIRECTS):
            _check_url(current_url)
            # Use streaming to enforce size limit during download
            async with client.stream("GET", current_url) as response:
                # The client resolved the name again when it connected; judge
                # the address it really reached before reading anything or
                # following a redirect.
                try:
                    reject_blocked_peer(response)
                except SSRFBlocked as exc:
                    raise ValueError(f"Access to internal addresses is not allowed: {exc}") from exc
                if response.is_redirect:
                    next_url = str(response.next_request.url) if response.next_request else None
                    if not next_url:
                        raise ValueError("Redirect without Location header")
                    current_url = next_url
                    continue

                response.raise_for_status()

                # Stream body with size enforcement, against this file's own
                # ceiling and the call-wide budget shared with sibling
                # downloads, so an over-budget batch aborts mid-transfer
                # instead of after every byte is resident.
                chunks: list[bytes] = []
                total = 0
                async for chunk in response.aiter_bytes(8192):
                    total += len(chunk)
                    if total > MAX_DOWNLOAD_SIZE:
                        raise ValueError(
                            f"File exceeds {MAX_DOWNLOAD_SIZE // (1024 * 1024)}MB limit"
                        )
                    if budget:
                        budget.take(len(chunk))
                    chunks.append(chunk)
                content = b"".join(chunks)

                content_disposition = response.headers.get("content-disposition", "")
                filename = filename_from_disposition(content_disposition)

                if not filename:
                    # Use final URL (after redirects) for filename
                    path = urlparse(current_url).path
                    filename = os.path.basename(path) or "attachment"
                    if "?" in filename:
                        filename = filename.split("?")[0]

                filename = _sanitize_filename(filename)

                content_type = response.headers.get(
                    "content-type", "application/octet-stream"
                ).split(";")[0]
                return content, filename, content_type

        raise ValueError("Too many redirects")


def _url_label(url: str) -> str:
    """Host plus file name of a URL, for reporting. Never the query string: a presigned URL
    carries its signature there."""
    parsed = urlparse(url)
    return f"{parsed.hostname or 'unknown host'}/{os.path.basename(parsed.path) or '?'}"


def redact_urls(text: str) -> str:
    """Replace every http(s) URL in `text` with `<url>`. The pattern stops at a quote or whitespace,
    so the quote that closes a URL in httpx's error text stays in place."""
    return re.sub(r"https?://[^\s'\"]+", "<url>", text)


def _failure_reason(exc: BaseException) -> str:
    """Why a URL was skipped. httpx puts the whole request URL in its error text, and a
    presigned URL carries its signature in the query string, so every URL is redacted."""
    detail = redact_urls(str(exc)).strip()
    return f"{type(exc).__name__}: {detail}" if detail else type(exc).__name__


async def download_attachments(
    urls: List[str],
    custom_filename: Optional[str] = None,
    budget: Optional[SizeBudget] = None,
    skipped: Optional[List[Dict[str, str]]] = None,
) -> Tuple[List[Dict[str, str]], List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Download attachment URLs and split them by size.

    Files <= INLINE_ATTACHMENT_LIMIT come back ready to embed directly as Graph
    fileAttachment dicts. Larger files (up to MAX_DOWNLOAD_SIZE) come back as
    raw content for the caller to send through Graph's chunked upload-session
    API instead, since Graph can't take them base64-inlined in one request.

    *budget* is the caller's combined-size ceiling, shared with any pre-fetched
    base64 attachments in the same call.

    *skipped*: pass a list to opt in to partial delivery. A URL that cannot be fetched
    (network or TLS error, HTTP error, blocked address) is recorded there as
    {"name", "reason"} and left out, instead of failing the whole call. Without it, any
    failed URL raises as before. A single file over the per-file limit (MAX_DOWNLOAD_SIZE) is
    skippable too: it is a failure of that URL. Only the combined size budget is never skippable:
    crossing it still raises.

    Returns (inline_attachments, large_attachments, attachments_info).
    """
    inline_attachments: List[Dict[str, str]] = []
    large_attachments: List[Dict[str, Any]] = []
    attachments_info: List[Dict[str, Any]] = []

    semaphore = asyncio.Semaphore(MAX_CONCURRENT_DOWNLOADS)

    async def fetch(url: str) -> tuple[bytes, str, str]:
        async with semaphore:
            return await download_file(url, budget)

    # Downloads are independent - fan them out concurrently instead of paying
    # each URL's latency in sequence, capped by the semaphore above so peak
    # memory stays bounded. return_exceptions=True lets every task finish
    # (success or fail) before we raise, so a failure partway through doesn't
    # leave sibling downloads running unawaited in the background.
    results = await asyncio.gather(*(fetch(url) for url in urls), return_exceptions=True)
    fetched: List[Tuple[int, tuple]] = []
    for i, result in enumerate(results):
        if isinstance(result, BaseException):
            if (
                skipped is not None
                and isinstance(result, (ValueError, httpx.HTTPError))
                and not isinstance(result, AttachmentBudgetExceeded)
            ):
                skipped.append({"name": _url_label(urls[i]), "reason": _failure_reason(result)})
                continue
            raise result
        fetched.append((i, result))

    for i, (content, filename, content_type) in fetched:
        if i == 0 and custom_filename:
            filename = _sanitize_filename(custom_filename)

        if len(content) <= INLINE_ATTACHMENT_LIMIT:
            inline_attachments.append(
                {
                    "@odata.type": "#microsoft.graph.fileAttachment",
                    "name": filename,
                    "contentType": content_type,
                    "contentBytes": base64.b64encode(content).decode("utf-8"),
                }
            )
        else:
            large_attachments.append(
                {"filename": filename, "content": content, "content_type": content_type}
            )

        attachments_info.append(
            {"name": filename, "size_bytes": len(content), "content_type": content_type}
        )

    return inline_attachments, large_attachments, attachments_info
