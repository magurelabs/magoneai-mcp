# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).
How versions are chosen and published is described in [RELEASING.md](RELEASING.md).

Nothing has been released yet. Everything below describes the state of `main`
ahead of the first release.

## [Unreleased]

### Added

- `serper_dev` connector: 12 read-only tools over the Serper API with the caller's own
  key (`X-Serper-Api-Key`, or `SERPER_API_KEY`), one per Serper endpoint:
  `serper_search` (copied unchanged from `web_search`), `serper_images`,
  `serper_videos`, `serper_news`, `serper_places`, `serper_maps`,
  `serper_shopping`, `serper_scholar`, `serper_patents`, `serper_lens`,
  `serper_autocomplete` and `serper_scrape`. Each tool returns only its own
  results and the credits the call used, and each description says what it
  costs. The image URL for `serper_lens` and the page URL for `serper_scrape`
  must be public; a private or internal address is refused before anything is
  sent. A scraped page's text, Markdown, metadata and JSON-LD (the last two as
  JSON text) are each cut at 100,000 characters and marked untrusted. Blocked
  from publication until it has run end to end.
- `linkedin_ads` connector: 6 read-only tools over the LinkedIn Marketing API with the
  caller's own OAuth access token (`X-Linkedin-Ads-Access-Token`): `list_ad_accounts`,
  `get_ad_account`, `list_campaign_groups`, `list_campaigns`, `get_campaign` and
  `get_analytics` (reporting by account, campaign group, campaign or creative). The host
  is fixed. LinkedIn's query syntax wants `(`, `:` and `,` unescaped, so a query is built
  as a string from ids of digits, dates and fixed names only. It cannot create, edit or
  pause anything. Needs an app with the Advertising API product approved. Blocked from
  publication until it has run end to end.
- `microsoft_excel` connector: 6 read-only tools over the Excel part of Microsoft Graph
  with the same four delegated Microsoft headers as the other Microsoft connectors:
  `find_workbooks`, `list_worksheets`, `get_used_range`, `read_range`, `list_tables` and
  `get_table_rows`. It reads `.xlsx` workbooks in OneDrive and SharePoint, at most 5,000
  cells or 200 table rows a call, and cannot change a workbook. Ids, sheet and table
  names and A1 addresses are checked before they go into a path. Blocked from publication
  until it has run end to end.
- `magone-mcp-core`, a thin layer over the official MCP Python SDK (2.x) for
  building connectors:
  - Streamable HTTP transport at `/mcp`, stateless so a connector scales
    horizontally, with `GET /healthz` for probes.
  - Three deployment modes (`local`, `platform`, `hosted`). A server that
    would serve unauthenticated refuses to start, and `local` mode is held to
    loopback.
  - Optional OAuth resource-server mode through a token verifier, with
    audience and expiry validation and an RFC 9728 challenge; the inbound
    token is never forwarded upstream.
  - Per-call credentials: each tool declares the request headers it may
    receive, and receives only those, as a `credentials` dict.
  - Host and Origin allowlist for DNS-rebinding protection
    (`MCP_ALLOWED_HOSTS`, `MCP_ALLOWED_ORIGINS`) and a request body cap
    (`MCP_MAX_BODY_BYTES`).
  - An outbound budget per tool result (`MCP_MAX_RESULT_CHARS`) that says so
    in the result when it truncates.
  - A hard read-only mode (`MCP_READ_ONLY`) that filters `tools/list` and
    refuses non-read tools on `tools/call`.
  - Per-connection tool selection by name or permission group
    (`X-MCP-Enabled-Tools`, `X-MCP-Enabled-Groups`).
  - Secret redaction on every log path, argument logging by key only, and
    scrubbing of upstream error bodies.
  - A single SSRF check (`validate_url`) that decodes IPv4 addresses embedded
    in IPv6 literals.
  - Declared input and output schemas kept byte for byte, and text arguments
    that stay text.
  - A provenance marker for third-party text, and a content-handle interface
    (not yet used by any connector).
  - A public seam for relaying another MCP server's tools:
    `register_relayed_tool`/`unregister_relayed_tool`, the `before_list_tools`
    and `before_call_tool` hooks, `tool_names()` and `request_header(ctx, name)`.
    A relayed call is held to read-only mode, selection and the budget in
    `_run_relayed`, and every text item of its result is wrapped in the
    `<<<UNTRUSTED_CONTENT>>>` envelope (images and resources untouched), so a
    relaying connector reaches into no SDK internals and its upstream's text is
    marked like any other third-party text. `register_relayed_tool` refuses a
    name that is already a local tool and `unregister_relayed_tool` removes
    only relayed tools. `request_header` reads one routing header and returns
    None for any credential header (`Authorization`, `Cookie`,
    `Proxy-Authorization`, `X-Service-Token`, any name the log redaction treats
    as secret, and any header a tool declared in `credential_headers=`).
    `/healthz` counts the registered tools without running the before-list
    hooks, so a probe never waits on a relayed upstream. Used by the
    `playwright` connector; see [docs/architecture.md](docs/architecture.md).
- `magone_mcp_core.errors`: a shared vocabulary for why a call failed, so a
  host calling a tool on its own (paging a history, retrying on a schedule)
  can tell "wait and retry" from "stop" without parsing the message. The
  codes are `throttled`, `unavailable`, `network_error` and `timeout`
  (worth retrying, `RETRYABLE`) and `auth_expired`, `forbidden`,
  `not_found`, `invalid_argument` and `upstream_error`. `UpstreamError` is
  a `ValueError` that carries the code and the vendor's `Retry-After`, so
  existing `except ValueError` handlers keep working; `error_fields(exc)`
  keeps the code in a refusal a tool builds itself. An `UpstreamError` that
  escapes a tool, and a request that never got an answer
  (`httpx.TransportError`), now reach the caller as a refusal with
  `error_code` and, when the vendor sent one, `retry_after_seconds`. A
  transport failure's message is fixed, so the URL it was sending to is not
  echoed, and a request httpx could not send as built (no URL scheme, an
  illegal header, a proxy that refused it) is `upstream_error`, not a
  retryable `network_error`. Every other exception is still masked.
  The request helpers of `onedrive`, `outlook_calendar`, `google_drive`,
  `google_gmail` and `google_calendar` raise it, with their messages
  unchanged; Google's 403 with a `rateLimitExceeded` reason is reported as
  `throttled`.
- Connectors for third-party APIs under `connectors/`, each with its own
  tests and an optional dependency extra. [docs/TOOLS.md](docs/TOOLS.md) lists
  every tool, and `connectors/publication.json` records which connectors are
  ready to publish and why the others are not yet.
- `discord` connector: 14 tools over Discord's REST API (v10) with the
  caller's own bot token (`X-Discord-Bot-Token`): list the bot's servers,
  their channels and members, read a channel's messages, send a message,
  a reply, a direct message or a file, react, start a thread, pin, and edit
  or delete the bot's messages. Messages ping nobody unless asked, and never
  @everyone or a role. Blocked from publication until it has run end to end.
- `google_meet` connector: 9 tools over the Google Meet REST API (v2) with
  the caller's own Google OAuth credentials (`X-Google-*` headers, the same
  ones the other Google connectors take): create a meeting (a link only,
  nobody is invited), get a meeting by space name, meeting code or link, end
  its active conference, list conference records, list and get participants
  with their sessions, and read transcripts (with the spoken text and
  speaker names), recordings (as Google Drive links) and smart notes. Scopes
  `meetings.space.created` and `meetings.space.readonly`. Blocked from
  publication until it has run end to end.
- `keycloak` connector: 16 tools over the Keycloak Admin REST API as the
  service account of a confidential client in one realm (`X-Keycloak-Url`,
  `X-Keycloak-Realm`, `X-Keycloak-Client-Id`, `X-Keycloak-Client-Secret`):
  list and get users, their groups, realm roles and sessions; create, update,
  enable or disable a user; add and remove group memberships and realm roles;
  send an account-actions email; sign a user out; and delete a user. Group
  and role changes, and deleting a user, each have their own permission
  group. No tool sets or returns a password. A caller-sent server URL must be
  https and pass the SSRF check; `KEYCLOAK_URL` set by the operator may be
  private. Blocked from publication until it has run end to end.
- `linkedin` connector: 11 tools to post as a member or a company page, read a
  post's reactions and comments, and report on who engages with an
  organization's posts. Blocked from publication until it has run end to end.
- `onedrive` connector: 11 tools over the signed-in user's own OneDrive
  (`/me/drive`) through Microsoft Graph's delegated flow: list, get, upload
  (one file or up to 20 inline in one call, with resumable sessions above
  4 MB), download, delete, create folder, copy, move, share link and search.
  v1's "shared with me" listing is not ported: Microsoft has deprecated both
  `/me/drive/sharedWithMe` and `/me/drive/recent` with no successor. Credentials
  arrive per call as `X-Microsoft-*` headers; its own Graph scopes are
  `Files.ReadWrite`, `User.Read` and `offline_access`, and no other connector's
  scopes change. Blocked from publication until it has run end to end.
- `google_search_console` connector: 6 read-only tools over the caller's own
  Google Search Console: list and get properties, search analytics (clicks,
  impressions, CTR and position by query, page, country, device or date, with
  filters and paging), list and get sitemaps, and URL inspection. Credentials
  arrive per call as the same `X-Google-*` headers the other Google connectors
  take; its only scope is `webmasters.readonly`, so nothing here changes a site.
  Blocked from publication until it has run end to end.
- `constant_contact` connector: 7 read-only tools over the Constant Contact v3 API
  with the caller's own OAuth access token (`X-Constant-Contact-Access-Token`):
  `get_account_summary`, `list_contacts`, `get_contact`, `list_contact_lists`,
  `list_email_campaigns`, `get_campaign` and `get_campaign_summaries`. Paging
  carries only the cursor from the response's `next` link, never the link. A
  contact's phone numbers, addresses and notes come back only when asked for.
  Blocked from publication until it has run end to end.
- `fedex` connector: 3 read-only tools over the FedEx REST API with the caller's own
  Developer Portal keys (`X-Fedex-Client-Id`, `X-Fedex-Client-Secret`,
  `X-Fedex-Environment`, `X-Fedex-Account-Number`): `track_shipment`,
  `get_rate_quotes` and `validate_address`. The environment header picks one of
  two fixed FedEx hosts and is never a URL. It cannot create a shipment or label,
  so it cannot spend money. Request shapes follow FedEx's published OpenAPI
  documents. Blocked from publication until it has run against the sandbox.
- `sendgrid` connector: 5 tools over the SendGrid v3 API with the caller's own
  key (`X-Sendgrid-Api-Key`): `send_mail` (text, HTML or a dynamic template,
  at most 20 recipients, with a `dry_run` that uses SendGrid's sandbox), list
  and get templates, list suppressions (bounces, blocks, spam reports, invalid
  emails, unsubscribes) and global stats. Only `send_mail` writes, and
  `MCP_READ_ONLY=1` removes it. Blocked from publication until it has run end
  to end.
- `microsoft_todo` connector: 7 tools over the signed-in user's own Microsoft To Do
  (`/me/todo`) through Microsoft Graph's delegated flow: list task lists, list
  and get tasks, create, update, complete and delete a task. A tool's `list_id`
  also accepts `default` for the user's Tasks list. Credentials arrive per call
  as the same `X-Microsoft-*` headers the other Microsoft connectors take; its
  own Graph scope is `Tasks.ReadWrite` (`Tasks.Read` for the read tools).
  Blocked from publication until it has run end to end.
- `stability_ai` connector: 3 tools over the Stability AI REST API with the
  caller's own key (`X-Stability-Api-Key`): `generate_image` (Stable Image
  Ultra or Core), `remove_background` and `upscale_image` (the fast upscaler).
  Images come back as an MCP image content block with metadata in the
  structured output; input images are sent as base64. Blocked from publication
  until it has run end to end.
- `google_cloud_vision` connector: 5 read-only tools over the Google Cloud Vision
  API with the caller's own API key (`X-Google-Vision-Api-Key`): `extract_text`
  (OCR), `detect_labels`, `detect_objects`, `detect_safe_search` and
  `detect_faces` (where faces are and how likely each is to show an emotion; it
  does not identify anyone). An image is sent as base64 or as a `gs://` or
  `https://` URL that Google fetches. The key goes to Google in a header, never
  in the URL, and `redact.py` now recognises a Google API key (`AIza...`).
  Every call is billed to the caller's project by Google. Blocked from
  publication until it has run end to end.
- `youtube_data` connector: 5 read-only tools over the YouTube Data API v3 with the
  caller's own API key (`X-Youtube-Api-Key`): `search_youtube`, `get_videos`,
  `get_channel`, `list_playlist_items` and `list_comments`. Public data only; a
  key cannot upload, edit or comment. `search_youtube` costs 100 of the key's
  10,000 daily quota units a call and every other tool 1, and each description
  says so. Blocked from publication until it has run end to end.
- `recruitee` connector: 4 read-only tools over the Recruitee API with the caller's
  own personal API token (`X-Recruitee-Api-Token`): `list_offers`, `get_offer` (with
  its pipeline stages), `list_departments` and `search_candidates`. The company id
  is a tool argument that is checked to be digits and used only in the URL path;
  the host is fixed. Candidates' email addresses and phone numbers come back only
  when `include_contacts` asks for them. It cannot add, move, disqualify or delete
  anyone. Blocked from publication until it has run end to end.
- `reddit_ads` connector: 7 read-only tools over the Reddit Ads API v3 with the
  caller's own OAuth access token (`X-Reddit-Ads-Access-Token`, `adsread` scope):
  `get_me`, `list_businesses`, `list_ad_accounts`, `list_campaigns`,
  `list_ad_groups`, `list_ads` and `get_report` (a POST to Reddit's reporting
  endpoint that only reads; only spend is converted from millionths; CPC and eCPM pass through as Reddit sends them).
  Paging carries only the page token from Reddit's `next_url`, never the URL. It
  cannot create, edit, pause or delete anything. Blocked from publication until it
  has run end to end.
- `google_pagespeed` connector: 3 read-only tools over the PageSpeed Insights API
  v5 with the caller's own API key (`X-Pagespeed-Api-Key`): `run_pagespeed`
  (Lighthouse scores, lab timings and real-user Core Web Vitals for a public
  page), `get_failed_audits` (what to fix, biggest saving first) and
  `get_field_data` (Chrome UX Report data for a page and its site). Google loads
  the page, not this server, and a call takes 10 to 60 seconds. The key goes to
  Google in a header, never in the URL. Blocked from publication until it has run
  end to end.
- `clockify` connector: 7 read-only tools over the Clockify API with the caller's
  own API key (`X-Clockify-Api-Key`): `get_current_user`, `list_workspaces`,
  `list_projects`, `list_clients`, `list_tags`, `list_users` and
  `list_time_entries`. A `region` argument picks the global host or one of four
  fixed regional hosts; the host never comes from a header or caller text. It
  cannot start or stop a timer or change anything. Blocked from publication
  until it has run end to end.
- `playwright` connector: relays the browser tools of an operator-run Microsoft
  Playwright MCP server (one browser session per caller run, idle and per-caller
  limits, a reviewed allowlist with a checked-in schema snapshot), plus three
  own tools, `publish_artifact`, `list_artifacts` and `publish_test_report`,
  that return the browser's screenshots, recordings, traces and HTML/PDF/CSV
  test reports in the tool result as embedded resources. A file is scoped to
  the run whose own call reported writing it (Playwright's report lines only,
  never page text or a tool that echoes it, such as console messages) and wrote it during that call; a run this process has no
  record of (a restart, another replica) gets an explicit refusal, and an idle
  run's unfetched files are deleted. Relayed images are capped at
  `ARTIFACTS_MAX_BYTES` per result. The README's compose example keeps the
  browser on an internal network behind an egress proxy that refuses private
  and metadata addresses. Needs a single replica. Blocked from publication
  until the live checks in its README have been run against the browser
  container.
- `fathom` connector: 9 read-only tools over the Fathom Analytics API with the caller's own
  API token (`X-Fathom-Api-Token`): `list_sites`, `get_site`, `list_events`,
  `list_milestones`, `get_milestone`, `get_current_visitors`, `get_pageview_report`,
  `get_event_report` and `get_token_info`. This is Fathom Analytics (usefathom.com), not
  Fathom.ai. Report fields, groupings, operators and filters are checked against Fathom's
  documented lists before anything is sent, rows are cut to a bound, and redirects are never
  followed. The account endpoint is not offered because it returns the owner's email address.
  It cannot create, change or delete anything. Blocked from publication until it has run end
  to end.
- `hetzner_cloud` connector: 10 read-only tools over the Hetzner Cloud API with the caller's
  own project token (`X-Hetzner-Cloud-Token`): `list_servers`, `get_server`,
  `get_server_metrics`, `list_volumes`, `list_networks`, `list_firewalls`,
  `list_load_balancers`, `list_primary_ips`, `list_server_types` and `get_pricing`. Results
  are allowlisted: root passwords, user data, SSH keys and certificates are never returned,
  labels and metric series are bounded, and ids and label selectors are checked before they
  reach a URL. It cannot create, change, power off or delete anything. Blocked from
  publication until it has run end to end.
- `openfec` connector: 11 read-only tools over the Federal Election Commission's OpenFEC API
  with the caller's own api.data.gov key (`X-Openfec-Api-Key`, sent to OpenFEC as a header,
  never in the URL): `search_candidates`, `get_candidate`, `get_candidate_totals`,
  `list_candidate_committees`, `search_committees`, `get_committee`,
  `list_committee_reports`, `get_committee_totals`, `list_filings`,
  `list_election_candidates` and `list_election_dates`. Results are allowlisted: candidates'
  home addresses and committees' treasurer, custodian, agent and contact details are never
  returned, and the itemized receipts and disbursements that name individual donors and
  payees are not offered at all, only totals. It cannot create, change or delete anything.
  Blocked from publication until it has run end to end.
- `openfda` connector: 11 read-only tools over the FDA's openFDA API (`X-Openfda-Api-Key`,
  optional; sent as a header, never in the URL): `search_drug_labels`, `search_drug_ndc`,
  `search_drug_approvals`, `search_drug_shortages`, `search_drug_recalls`,
  `search_food_recalls`, `search_device_recalls`, `search_device_510k`, `search_device_pma`,
  `search_device_classifications` and `count_records`. The adverse-event endpoints (patient
  demographics and reporter details) are not offered, contact people and street addresses are
  not returned, label text is cut to a bound, and a search with no matches is an empty page.
  It cannot create, change or delete anything. Blocked from publication until it has run end
  to end.
- `companies_house` connector: 10 read-only tools over the Companies House Public Data API
  with the caller's own API key (`X-Companies-House-Api-Key`, sent as HTTP Basic): `search_companies`,
  `search_officers`, `get_company`, `get_registered_office_address`, `list_officers`,
  `get_officer_appointments`, `list_filing_history`, `list_charges`, `get_insolvency` and
  `list_persons_with_significant_control`. The register names real people, so home and service
  addresses, dates of birth, contact details and identity documents are never returned, and
  practitioner addresses are left out of insolvency cases. Company numbers and ids are checked
  before they reach a URL and redirects are never followed. It cannot file or change anything.
  Blocked from publication until it has run end to end.
- `scaleway` connector: 10 read-only tools over the Scaleway API with the caller's own secret
  key (`X-Scaleway-Secret-Key`): `list_projects`, `list_servers`, `get_server`, `list_volumes`,
  `list_ips`, `list_security_groups`, `list_security_group_rules`, `list_kubernetes_clusters`,
  `list_load_balancers` and `list_database_instances`. The zone or region is looked up in a
  fixed table, never used as text, so every call reaches the one fixed host. Encrypted admin
  passwords and user data are never returned, and kubeconfigs, database settings and credentials
  are not offered. It cannot create, change, reboot or delete anything. Blocked from publication
  until it has run end to end.
- `pingdom` connector: 11 read-only tools over the Pingdom API (3.1) with the caller's own
  API token (`X-Pingdom-Api-Token`): list checks and read one's settings, recent results,
  summary averages, performance, outages and hours-of-day figures; list analyses, probes,
  maintenance windows and the account's check credits. A check's URL, username, password and
  request headers are never returned, and alert contacts, the alert log and transaction checks
  are not offered. It cannot create, change, pause or delete anything. Blocked from publication
  until it has run end to end.
- `upcloud` connector: 11 read-only tools over the UpCloud API (1.3) with the caller's own
  API token (`X-Upcloud-Api-Token`): the account summary, servers and one server's detail and
  firewall rules, storage, networks, IP addresses, load balancers, managed databases, zones and
  plans. A server's root password and remote-access credentials, a database's connection URI
  and users, kubeconfigs, registry credentials and API tokens are never returned, and those
  endpoints are not offered. It cannot create, start, stop or delete anything. Blocked from
  publication until it has run end to end.
- `postmark` connector: 8 read-only tools over the Postmark API with the caller's own
  server token (`X-Postmark-Server-Token`): `get_server` (its API tokens and webhook
  URLs are left out), `list_message_streams`, `search_outbound_messages`,
  `get_outbound_message` (delivery events, never the body), `list_bounces`,
  `get_delivery_stats`, `get_outbound_stats` and `list_templates`. The host is fixed
  and every id that reaches a URL is checked first. Dates are passed through in
  Postmark's Eastern Time. It cannot send, delete or reactivate anything. Blocked from
  publication until it has run end to end.
- `mailgun` connector: 6 read-only tools over the Mailgun API with the caller's own
  private API key (`X-Mailgun-Api-Key`, sent as basic auth): `list_domains`,
  `get_domain` (with its DNS records; the SMTP login and password are left out),
  `list_events` (from the Logs API, not the deprecated v3 Events API), `list_bounces`,
  `list_complaints` and `list_unsubscribes`. The host
  comes from a fixed table for the `us` and `eu` regions; a domain name reaches the
  URL path only after a format check. Mailgun's paging links are never followed.
  It cannot send, import or delete anything. Blocked from publication until it has
  run end to end.
- `healthchecks` connector: 4 read-only tools over the Healthchecks.io API (v3) with the
  caller's own project API key (`X-Healthchecks-Api-Key`): list checks and read one's
  settings, list its status changes, and list the project's tags. Only a read-only key is
  accepted: a read-write key is refused because Healthchecks.io returns each check's ping URL
  to it, and a check's UUID, ping, update, pause and resume URLs and integrations are never
  returned. It cannot create, change, pause or delete anything, or send a ping. Blocked
  from publication until it has run end to end.
- `statuspage` connector: 11 read-only tools over the Atlassian Statuspage API (v1) with the
  caller's own API key (`X-Statuspage-Api-Key`): list pages, components, component groups,
  metrics, incidents, unresolved incidents and maintenances, and read one component, its
  uptime, or one incident with every update. Subscribers, page access users, organization
  users, a component's automation email and an incident's tenant ids are never returned. It
  cannot create, update or delete anything, or post an incident. Blocked from publication
  until it has run end to end.
- `statuscake` connector: 10 tools over the StatusCake API (v1) with the
  caller's own API key (`X-StatusCake-Api-Key`): list uptime checks and read
  one's settings, recent results, up and down periods and alerts; list SSL
  and page speed checks; and create, change (including pause and resume) and
  delete uptime checks. Blocked from publication until it has run end to end.
- `telegram` connector: 12 tools over the official Telegram Bot API with the
  caller's own bot token (`X-Telegram-Bot-Token`): send, edit, delete,
  forward and pin messages, send a file by link or by bytes, create a poll,
  get a chat, its administrators and member count, one member, and the
  updates the bot received recently (read without acknowledging them). The
  token travels in the Bot API's URL, so the connector keeps httpx's request
  log below INFO and never puts a URL in an error. Blocked from publication
  until it has run end to end.
- `server.json` registry manifests for every publishable connector, derived
  from the connector's own name and version.
- Each `server.json` names the connector's Docker Hub image,
  `docker.io/magureai/mcp-<name>:<version>`, as an `oci` package, so a
  registry entry can be installed. The publish workflow builds and pushes
  exactly that tag.
- `microsoft_teams`: three read-only tools that page through a complete
  history, one Microsoft Graph page per call, returning Graph's own
  `chatMessage` objects (HTML body, attachments, mentions, reactions, edit and
  delete times; deleted messages kept) and an opaque `next_cursor`.
  `list_chat_messages` and `list_channel_messages` take `created_after` /
  `created_before` and return a flat `messages` list. Channel messages cannot
  be filtered by date in Graph, so `list_channel_messages` walks the channel
  behind one cursor: pages of threads until a page has no activity since
  `created_after` (a thread whose replies did not all come inline counts as
  active, since its newest reply may not be among them), the rest of any long thread's replies, then the threads
  active since the first call again, so a thread that gained a reply while
  paging is not missed. A message can therefore come back twice; the later
  copy is the newer. `list_channel_message_replies` reads one thread's
  replies. Every Graph link a cursor carries is refused unless it names
  `graph.microsoft.com` and the same chat, channel or message as the call.
  Failures carry a stable `error_code` (`throttled` and `unavailable` with
  `retry_after_seconds`). No new Graph permissions are needed.
- [docs/writing-a-connector.md](docs/writing-a-connector.md) describes the
  shape a tool that pages through a whole history should follow (`cursor`,
  an array of items with an `id`, `next_cursor`, `complete`, `error_code`,
  `retry_after_seconds`), so a host can page any such tool the same way.
  `tests/test_paging_contract.py` holds every tool that takes `cursor` to
  it: read-only, and an output schema with `next_cursor` and an array.
- `outlook_email`: `set_email_categories` adds and removes Outlook categories
  on a message, in the signed-in user's mailbox or an allowed shared mailbox,
  and `get_email` returns a message's `categories`.
- `outlook_email`: a recipient domain policy. `send_email`, `reply_email`,
  `forward_email` and `send_draft` take `X-Recipient-Domain-Allowlist` and
  `X-Recipient-Domain-Blocklist` (comma-separated, `example.com` or
  `*.example.com`) and refuse a send to any recipient the policy does not
  allow, checked on the message's final To, Cc and Bcc (a reply-all's thread,
  a draft's own recipients). A malformed header refuses every send. Without
  either header nothing changes.
- `outlook_email`: shared mailboxes with the signed-in user's own access. The
  header `X-Shared-Mailbox-Access: delegated` sends every `mailbox` call to
  `/users/{mailbox}` with the user's token, so Exchange applies that user's
  rights (needs the delegated `Mail.ReadWrite.Shared` and `Mail.Send.Shared`);
  `app_only`, or no header, keeps the app's own token as before. Delegated
  refusals return `error_code` `shared_permission_not_granted` or
  `shared_mailbox_access_denied`, and are never retried as the app. A
  delegated `send_email` from a user with Send As but no Full Access sends from
  the user's own mailbox with `from` set. `watch_mailbox` and the subscription
  tools refuse a delegated connection.
- One Dockerfile that builds any connector as a non-root image, labelled with
  its MCP server name.
- CI gates, each runnable locally: golden tool schemas, boundary, tool
  contract, dependencies, compile, code health, credential headers,
  permission groups, publication, server manifests, tool reference, runner
  labels, port status, lint and format, the framework and connector test
  suites, and the official MCP conformance suite.
- A dry-run publishing workflow for PyPI, container images and the MCP
  Registry, whose publish jobs run only on manual dispatch inside a protected
  environment and have every push step disabled.
- Project documentation and community files: README, contributor guide,
  architecture overview, connector-writing guide, configuration reference,
  governance, maintainers, support, security policy, release process, Code of
  Conduct (Contributor Covenant 2.1), issue and pull request templates, and a
  DCO sign-off check.
- OpenSSF Scorecard and CodeQL analysis workflows, and Dependabot updates for
  GitHub Actions, Python dependencies and the container base image.
- A connector can declare its own request body cap with
  `ConnectorServer(max_body_bytes=...)`; `MCP_MAX_BODY_BYTES` still overrides
  it. `atlassian_jira` declares 70 MiB and `outlook_email` 75 MiB, so a call
  carrying several base64 attachments is no longer refused with `413`.

### Changed

- `outlook_email`: `create_draft`, `delete_email`, `get_email_bodies`,
  `get_email_thread`, `get_unread_count`, `list_drafts`, `list_email_headers`,
  `list_emails`, `list_folders`, `match_emails`, `move_email`, `search_emails`
  and `send_draft` take an optional `mailbox`, in either access mode, checked
  against `X-Allowed-Mailboxes`. In `search_emails`, `me` in the query then
  means that mailbox. A call without `mailbox` is unchanged. A Graph 403 is
  now its own error type (`GraphAccessDenied`) with the same message.
- `cloudflare_r2`, `outlook_email` and `surveymonkey` send the User-Agent
  `Mozilla/5.0 (compatible; magoneai-<server name>/<version>; +<repository URL>)`
  on their outbound
  requests, in place of three different hand-written strings, so the version
  in it follows the connector's.
- The default outbound budget (`MCP_MAX_RESULT_CHARS`) is 1,000,000
  characters instead of 100,000. Real results reach about 220,000 characters,
  and a tool with a declared output schema returns an oversized result as an
  error.
- `web_search`: pages are fetched with the User-Agent
  `Mozilla/5.0 (compatible; magoneai-web-search/<version>; +<repository URL>)`
  instead of a desktop
  Chrome string, on both the direct fetch and Crawl4AI. `scrape_url` with
  `return_full=true` checks the site's robots.txt first, per RFC 9309, and
  refuses a page it disallows; a single-page fetch does not.
- `microsoft_teams`: every tool now waits out Microsoft Graph throttling. A
  429 is retried after Graph's `Retry-After` (an exponential backoff when it
  sends none), up to three retries and 10 seconds of waiting, well inside the
  30 seconds hosts commonly give a tool call; a longer wait ends the call with
  Graph's `Retry-After` rather than retrying early. Reads also retry 503 and
  504. Writes do not, since a 504 can come back for a write Graph applied, and
  resending it could post a message twice. Before, a 429 failed the call
  immediately. Error messages are unchanged.
- `microsoft_teams`: every tool refuses a team, channel, chat or message id
  that holds whitespace, a control character, `?`, `#` or `\`, with
  `contains invalid characters`, before calling Graph. Before, such an id was
  sent: a trailing newline failed with a generic error, and a `#` or `?` cut
  the request path short, so a read of a chat's messages read the chat itself
  and came back empty. No Teams id contains these characters.
- `outlook_email`: `reply_email` takes an optional `mailbox`, so a reply to a
  message in an allowed shared mailbox is sent from that mailbox, with or
  without attachments. Existing properties are unchanged.
- `twitter_intel` is blocked from publication and carries no `server.json`. It
  calls twitterapi.io, an unofficial third-party provider not affiliated with
  X Corp, rather than the official X API. It still runs from a checkout, and
  whoever runs it is responsible for the terms of X and of twitterapi.io.
- `outlook_email`: `send_email` and `mark_emails` take an optional `mailbox`
  and act as that allowed shared mailbox (app-only). `reply_email` takes an
  optional `to` that replaces the default recipient while keeping the thread.
  `forward_email` takes optional `body`, `is_html`, `subject`, `cc`, `bcc`,
  `attachments`, `attachment_urls`, `attachment_filename`,
  `keep_original_attachments` and `mailbox`, and builds the forward as a draft
  (createForward) when any of them is given. All new properties are optional;
  a call that passes none of them behaves as before.
  A forward keeps the original message's files and inline images unless the
  caller supplies `attachments` or `attachment_urls`; inline images are never
  removed. `send_email` from a shared mailbox accepts attachments over 3MB.
- `outlook_email`: `reply_email` takes an optional `subject` that replaces the
  default `RE: <original>` while staying on the thread. `reply_email` and
  `forward_email` take an opt-in `skip_failed_attachments`: an `attachment_urls`
  file that cannot be fetched is left out and listed under
  `attachments_skipped` (name and reason, never the URL's query string), instead
  of failing the whole send. A single file over the per-file size limit counts
  as a failed file; only the combined size limit still fails the call. Off by
  default, so a send never silently loses a file unless asked. A forward drops
  the original message's files only when something was actually attached in
  their place, so a forward whose every URL failed keeps them.

### Fixed

- `web_search`: a page read through the Crawl4AI fallback is always plain text cut
  to `max_chars`. Newer Crawl4AI versions answer an object, which was returned
  whole.
- `outlook_email`: a file attached from a URL keeps its original name when the
  server names it with the extended `Content-Disposition: filename*=UTF-8''...`
  form (what a presigned S3 URL returns); it used to arrive named after the
  storage key.
  The charset the header names is used to decode it (ISO-8859-1 included), and
  an empty value no longer returns the charset as the file name.
- `outlook_email`: a failed attachment download no longer puts the URL, with its
  signature, in the error text; every URL in it is replaced by `<url>`.
- `outlook_email`: the plain-text form of an HTML email keeps paragraph gaps (a
  closing `</p>` ends with a blank line, nested closing `</div>`s count as one
  line break), so a reply no longer reads as one cramped block.
- `magone-mcp-core`: when `MCP_CREDENTIALS_PATH` supplies values, the file now
  wins over request headers. A header can no longer override a key the file
  sets, and once the file holds a secret it can no longer supply a host, port,
  URL, endpoint, connection string or allowlist, so a caller who sent only a
  host header could no longer make the server present the file's password
  there. Header-only deployments are unchanged. This reverses the previous
  rule that a header overrides the file.
- `atlassian_jira`: `addJiraIssueAttachment`'s description points callers at
  `attachments` again instead of inviting model-written base64.
- `atlassian_jira`: an attachment that arrives as an unresolved file reference
  is refused with a message that tells a direct caller to send the file's
  bytes inline, instead of naming only the platform that resolves references.
- `outlook_email`: an empty `mailbox` on `get_email`, `list_attachments`,
  `read_attachment` and `download_attachment` means the signed-in user's own
  mailbox, as an omitted one does, instead of being refused as invalid.
- `otp_verification`: codes come from the operating system's CSPRNG instead of
  SQL `RANDOM()`, are stored only as a salted hash, and are compared in
  constant time. Asking again while a code is live now issues a replacement
  (the old one stops working) instead of returning the stored one, and the raw
  identifier is no longer written to the log on lockout. Rows written before
  this change hold plaintext codes, never match, and expire on their own.
- `outlook_email`: `attachment_urls` on `send_email`, `create_draft` and
  `reply_email` now use the framework's SSRF check instead of a private copy
  that missed carrier-grade NAT, IPv6 site-local and IPv4-in-IPv6 forms, and
  the address actually connected to is checked as well as the name. Redirects
  are validated again at each hop. Added `magone_mcp_core.net.reject_blocked_peer`.

[Unreleased]: https://github.com/magurelabs/magoneai-mcp/commits/main
