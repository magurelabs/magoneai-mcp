# ADR 0001: Let Outlook message tools skip a message that no longer exists

- **Status:** Proposed
- **Date:** 2026-12-08
- **Connector:** `outlook_email`
- **Review requested from:** @akram-magure

## Context

A workflow gets told about a new message, then calls Outlook tools with that
message's id (`get_email`, `set_email_categories`, `mark_emails`,
`reply_email`). Between the notification and the call, the message can
disappear. Mail protection can quarantine it, a rule can move or delete it, or
a person can delete it. Microsoft Graph answers the next call with a 404 for
that message.

Today each of those tools turns the 404 into `{"success": false, "error":
"Failed to ..."}`. For an agent that is reasonable. For a **workflow** it is
costly, for three reasons:

1. A workflow tool step that returns `success: false` fails the step, and the
   whole run with it. The step has no continue-on-error option.
2. A condition step cannot catch that failure, because it only runs after a
   step that completed. There is no error branch to route to.
3. The failure is not worth failing for. The message is gone, there is
   nothing left to read, tag or answer, and a retry will never succeed. The
   run ends as "failed" although nothing was lost and nobody needs to act.

The result is noise: failed runs that hide real failures, and downstream steps
that never run for messages that were otherwise processed. In one day of a
production deployment, four runs failed this way.

A second problem sits next to the first. A workflow that tries to avoid the
failure by checking that the message exists first has no good tool for it.
`get_email_bodies` reads only the signed-in user's own mailbox and ignores a
shared mailbox, so for a message in a shared mailbox it reports "not found"
for a message that is really there. A check built on it would silently skip
real mail.

## Decision

Add an opt-in boolean `skip_if_missing` (default `false`) to `get_email`,
`set_email_categories`, `mark_emails` and `reply_email`.

When it is `true` and Graph reports that **the message itself** is not found,
the tool returns success with an explicit marker instead of an error:

```json
{"success": true, "skipped": "message_not_found", "email_id": "<the id>"}
```

Rules:

- **Opt-in, default off.** Existing callers, saved agent configurations and
  the pinned output schemas behave exactly as before. The new parameter is
  additive.
- **Only a missing message counts.** Graph's item-not-found error is skipped.
  A missing or misspelled mailbox, a permission failure, a malformed id and
  every other 404 keep failing as they do today. Otherwise a misconfigured
  mailbox would look like a harmless skip and stay hidden.
- **The marker is explicit.** `skipped` is a new field that only appears on a
  skip. A caller that sets the flag is expected to check it. Nothing is
  reported as done that was not done: `reply_email` returns no message id and
  no sent confirmation when it skips.
- **No retry, no write.** A skip makes no further Graph call.

`get_email_bodies` is not changed by this ADR. Whether it should accept a
`mailbox` argument is a separate, smaller question, listed below.

## Consequences

**Good**

- A workflow can route on `skipped` and end the run as completed, with an
  audit note, instead of failing.
- No change for any caller that does not set the flag.
- The check and the action are one call, so there is no window between "does
  it exist" and "use it".

**Costs**

- Four tools gain a parameter, so their schemas move. Per CONTRIBUTING, the
  golden schema baseline is updated in its own commit and the change is
  recorded under `Changed` in the changelog.
- A caller that sets the flag and forgets to check `skipped` can treat a skip
  as a normal result. The tool descriptions will say so plainly.
- The skip only covers a message that is already gone. A message that
  vanishes between two calls in the same run is still a failure on the second
  call, unless that call also sets the flag.

## Alternatives considered

1. **Always skip on item-not-found (no flag).** Smaller change, but it alters
   the contract for every caller and the pinned v1 output schemas, and an
   agent that relies on the error would stop seeing it.
2. **Pre-check with a separate existence tool, route on the result.** Needs a
   mailbox-aware existence check that does not exist yet, leaves a race
   between the check and the action, and doubles the Graph calls.
3. **Leave it to the platform** (add an error branch or continue-on-error to
   tool steps). The right long-term answer for the general case, but it is a
   platform change, not a connector change, and it does not make a missing
   message any more worth failing for.

## Open questions for review

1. Is `skipped: "message_not_found"` the right shape, or should the marker
   follow an existing convention in another connector?
2. Should `mark_emails` skip per id and report which ids were missing, since
   it takes a list?
3. Should `get_email_bodies` accept `mailbox`, so a shared-mailbox caller can
   use it as a check? It is independent of this decision.
4. Do any other connectors have the same "the object is gone, retrying will
   never help" case worth handling the same way?

## Implementation sketch

One helper next to `graph_failure` in `_shared/microsoft_graph.py` turns a
Graph item-not-found into the skip result. Each of the four tools adds the
flag and calls the helper in its existing `except`. Tests cover: the flag off
(unchanged error), the flag on with a missing message (skip), the flag on with
a missing mailbox (still an error), and `reply_email` sending nothing.

This ADR is the proposal only. No code changes are included.
