from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# One name for the session cookie: auth sets it, the origin check (RADD-1547) looks for it.
SESSION_COOKIE_NAME = "radd_session"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="RADD_", env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://radd:radd@localhost:5455/radd"
    # Async engine pool (RADD-897): sized for one web replica + its background
    # loops; pre-ping trades a cheap SELECT 1 per checkout for never handing a
    # request a connection the database already dropped.
    db_pool_size: int = 5
    db_max_overflow: int = 10
    db_pool_pre_ping: bool = True
    # Plan every statement for the values it is run with (RADD-1545), instead of
    # letting PostgreSQL settle a prepared statement on one generic plan. See
    # radd/db.py for the 15 ms -> 400 ms case that set this.
    db_force_custom_plans: bool = True
    # How long /ready waits for the database before answering 503 (RADD-1534).
    readiness_timeout_seconds: float = 3.0
    # How long a request waits for a pooled connection before failing (RADD-1532).
    # With every connection busy, a queue is honest for a moment and a hang after it.
    db_pool_timeout_seconds: float = 30.0
    # A REQUEST's statements are cancelled after this long (RADD-1532), so one
    # pathological query cannot hold a connection — and a slot in a small pool —
    # indefinitely. Applied per request (`get_session`), not on the engine:
    # imports, backfills and the periodic loops run long statements on purpose.
    # 0 disables.
    db_statement_timeout_seconds: int = 30
    # Postgres kills an app session idle-in-transaction this long (RADD-845): a leak costs
    # one connection, not a wedged migration. 0 disables; app engine only.
    db_idle_tx_timeout_seconds: int = 600
    # Observability (radd/observability.py, RADD-1530).
    # text = uvicorn's lines, as before; json = one object per line with the request ID.
    log_format: str = "text"
    # /metrics in the Prometheus text format. Off by default: it names every route
    # and its traffic, which a public instance should not publish. With a token set,
    # scrapers must send `Authorization: Bearer <token>`.
    metrics_enabled: bool = False
    metrics_token: str = ""
    api_title: str = "Radd"
    api_prefix: str = "/api/v1"
    # Built SPA to serve at / (empty or missing dir = API-only). Default: the repo's web/dist.
    web_dist: str = ""
    # Shared persistent volume, identical on every web and worker process.
    plugins_dir: str = "var/plugins"
    # Live plugin lifecycle (RADD-1341/1372; kernel/admission.py, pluginmgr/live.py).
    # Every process polls desired state this often (one small query; discovery
    # only runs when something moved).
    plugin_reconcile_interval_seconds: float = 2.0
    # Each process writes its acknowledgement row and renews its lease this often.
    plugin_heartbeat_seconds: float = 5.0
    # Without a heartbeat for this long, a process refuses non-core plugin work.
    # MUST stay below plugin_process_stale_seconds: peers disregard a stale row
    # only because its process has already stopped admitting.
    plugin_lease_seconds: float = 25.0
    plugin_process_stale_seconds: float = 30.0
    # How long a toggle waits for the plugin's own requests/jobs/ticks before
    # reporting and retrying; never cancels them.
    plugin_drain_timeout_seconds: float = 30.0
    # A failed apply retries after the reconcile interval, doubling up to this.
    plugin_retry_max_seconds: float = 60.0
    # Acknowledgement rows of processes gone this long are deleted.
    plugin_process_retention_hours: int = 24

    # Auth (see radd/modules/auth)
    session_ttl_hours: int = 720
    auth_login_window_seconds: float = Field(default=300.0, gt=0)
    auth_login_account_attempts: int = Field(default=20, gt=0)
    auth_login_ip_attempts: int = Field(default=120, gt=0)
    auth_login_bucket_limit: int = Field(default=10000, gt=0)
    # Per-account write admission (RADD-1148): a sliding window over issue + comment
    # creation; admins and the automation actor are exempt. Per process, like the above.
    write_window_seconds: int = Field(default=3600, gt=0)
    item_creates_per_window: int = Field(default=30, gt=0)
    comments_per_window: int = Field(default=120, gt=0)
    write_throttle_bucket_limit: int = Field(default=10000, gt=0)
    auth_password_workers: int = Field(default=4, gt=0)
    # The session cookie's Secure flag. Left False it is still FORCED on whenever
    # `app_base_url` is https (`effective_cookie_secure`, RADD-1531): a deployment
    # that says it is served over TLS must not send its session cookie in clear
    # because one variable was forgotten.
    session_cookie_secure: bool = False
    # Security response headers (radd/security_headers.py, RADD-1531).
    # off | report (the browser logs violations and blocks nothing) | enforce.
    csp_mode: str = "report"
    # Who may frame the app: a CSP source list. "'none'" forbids all framing.
    frame_ancestors: str = "'none'"
    hsts_max_age_seconds: int = 15_552_000  # 180 days; sent only when app_base_url is https
    token_last_used_throttle_seconds: int = 60  # min interval between PAT last_used_at writes
    # Staleness bound for module-level snapshots (RADD-899) — capability pills,
    # login-page provider buttons, the default-storage-host mirror. A second web
    # replica converges within this window instead of "until restart".
    snapshot_ttl_seconds: float = 30.0

    # Event consumers (radd/modules/events/consumer.py, RADD-1538): a handler
    # that raises is retried after base, 2×base, 4×base … seconds (capped), and
    # the event is marked dead — kept, shown to an operator, replayable — after
    # this many attempts. Five attempts at a 30 s base span about 7.5 minutes:
    # longer than a mail server restart, shorter than anyone waits for a fix.
    event_consumer_max_attempts: int = Field(default=5, gt=0)
    event_consumer_retry_base_seconds: float = Field(default=30.0, gt=0)
    event_consumer_retry_max_seconds: float = Field(default=900.0, gt=0)

    # Worker split (spec 48): false = this process serves web only; the
    # background loops (webhooks/automations/notify/search/sla/mail)
    # stay dormant. Realtime + storage init always run (they serve the web tier).
    run_workers: bool = True
    # The task_backend socket provider that runs kernel TaskSpecs; "localloop" is built in.
    task_backend: str = "localloop"

    # Webhook dispatcher (see radd/modules/webhooks)
    webhook_poll_interval: float = 1.0
    webhook_timeout: float = 5.0
    # Seconds until the Nth retry after a failed attempt; exhausted -> dead-letter.
    webhook_retry_schedule: tuple[int, ...] = (5, 300, 1800, 7200, 18000, 36000)
    webhook_fanout_batch: int = 100
    webhook_attempt_batch: int = 20

    # Automations engine (see radd/modules/automations)
    automation_poll_interval: float = 1.0
    automation_batch: int = 100
    # Scheduled rules (spec 69): the scheduler loop's tick, the IANA timezone
    # daily/weekly times are interpreted in (one instance clock), and the cap on
    # items one scheduled run may act on (ordered by rank; truncation is logged).
    automation_scheduler_interval: float = 60.0
    scheduler_tz: str = "UTC"
    automation_schedule_max_items: int = 200
    # Graph run ceilings (spec 116), on nodes and on item actions. Hitting one is RECORDED
    # in the run report: a run that quietly did less reads like one with less to do.
    automation_graph_max_node_runs: int = 200
    # RADD-1315: a trigger opted in to other automations' changes fires only below this
    # chain depth, so two rules that feed each other stop instead of looping.
    automation_max_chain_depth: int = 3
    automation_graph_max_item_actions: int = 2000
    #: How long recorded runs are kept (RADD-1266). 0 keeps them forever.
    automation_run_retention_days: int = 30

    # --- scripts plugin (RADD-1269) — the managed interpreter and its runs ---
    #: Where the venv lives. A persistent volume in production (the chart mounts /data).
    scripts_dir: str = "var/scripts"
    #: Where a run's temporary directory is made; empty = the system temp dir.
    scripts_run_dir: str = ""
    scripts_uv_path: str = "uv"
    scripts_default_python: str = "3.12"
    #: The Radd SDK client installed into every venv: a wheel or source path, or
    #: a package name. Empty = the newest `radd_sdk` wheel in a wheelhouse, else
    #: the checkout's sdk/ when present, else the `radd-sdk` package.
    scripts_sdk_source: str = ""
    #: Wheelhouse dirs uv resolves from before any index (comma-separated; the image sets
    #: /app/wheels so the build needs no network); `<scripts_dir>/wheels` is always
    #: searched. The index URL is a Settings → Scripts row.
    scripts_find_links: str = ""
    #: The URL a script's `ctx.client` calls; empty = `app_base_url`. The chart sets the
    #: in-cluster service so a script never hairpins through the ingress.
    scripts_api_url: str = ""
    #: Ceiling on a node's timeout param, and the default when it names none.
    scripts_max_timeout_seconds: int = 300
    scripts_default_timeout_seconds: int = 60
    #: How long a uv invocation (venv, install) may take.
    scripts_tool_timeout_seconds: int = 600
    #: How many items a script is handed at once (the read models are wide).
    scripts_max_items: int = 50
    # Spec 119: wall clock ONE intake verdict may spend. It runs in the create transaction
    # holding the project's number lock, so it bounds how long other creations queue; keep
    # it under ai_timeout_seconds (a slow check leaves by its "can't check" port, RADD-1329).
    intake_validation_budget_seconds: float = 25.0

    # Event-cascade consumer (see radd/modules/events/cascade.py) — events read
    # per iteration when draining kernel-registered cascades.
    event_cascade_batch: int = 50
    # RADD-1452: how far back (in event ids) the trigger inspector looks for a real
    # ref of a subject type (`events.latest_ref`). The lookup has no payload index;
    # with the declaring event types and this window it is a bounded PK range scan
    # instead of a walk over the whole ledger per subject per inspector open.
    events_latest_ref_scan_rows: int = 50_000

    # Notifications (see radd/modules/notify)
    notify_poll_interval: float = 1.0
    notify_batch: int = 100
    # Email digests: one batched email per user per interval.
    notify_email_interval: float = 300.0
    notify_email_max_age_hours: int = 24
    # Per-event mail (RADD-968): the faster loop for immediate-email types; sent rows get
    # `emailed_at` so the digest skips them.
    notify_mail_poll_interval: float = 5.0
    notify_mail_batch: int = 100
    # RADD-1457: a row recorded undeliverable (no mail transport was live) is retried by the
    # next batch once a transport is registered, while it is younger than this; older rows
    # stay undeliverable, so a mail plugin re-enabled after a week flushes no backlog.
    notify_undeliverable_retry_hours: int = 24
    # Inbox notifications are deleted this many days after they were READ
    # (radd/modules/notify/retention.py, RADD-1570). Unread ones are never
    # deleted by age. 0 keeps everything.
    notify_read_retention_days: int = Field(default=90, ge=0)
    # How often the sweep runs, and the most it deletes in one statement: a
    # first run over years of history must not hold one long lock.
    notify_retention_interval: float = Field(default=3600.0, gt=0)
    notify_retention_batch: int = Field(default=5000, gt=0)
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_starttls: bool = True
    # Read from RADD_SMTP_FROM or RADD_SMTP_FROM_ADDRESS (docs always said the former).
    smtp_from_address: str = Field(
        default="Radd <radd@localhost>",
        validation_alias=AliasChoices(
            "RADD_SMTP_FROM", "RADD_SMTP_FROM_ADDRESS", "smtp_from_address"
        ),
    )
    # Absolute base URL used in outbound links (email digests, connectors).
    app_base_url: str = "http://localhost:8000"

    # Realtime WebSocket tail (see radd/modules/realtime)
    realtime_poll_interval: float = 0.5
    realtime_batch: int = 200
    realtime_session_refresh_seconds: float = Field(default=60.0, gt=0)
    realtime_send_timeout: float = Field(default=2.0, gt=0)
    realtime_send_concurrency: int = Field(default=32, gt=0)

    # Collaborative editing (see radd/modules/collab, spec 122). Rooms are
    # in-process: one API replica, or sticky routing of /api/v1/collab/*.
    collab_seed_grant_seconds: float = Field(default=20.0, gt=0)  # a seed grant nobody used lapses
    collab_persist_debounce_seconds: float = Field(default=1.0, gt=0)
    collab_room_idle_seconds: float = Field(default=60.0, gt=0)  # empty room → dropped from memory
    collab_frame_auth_seconds: float = Field(default=5.0, gt=0)  # session re-check cadence on inbound frames
    # Scalar cascade default (instance scope, owned by `pages`): a collab save
    # writes a page_versions row only when the last one is older than this.
    page_collab_version_window_seconds: int = 300

    # Search indexer (see radd/modules/search)
    search_poll_interval: float = 1.0
    search_batch: int = 200
    # Full-text search ranks only the NEWEST this-many matches (RADD-1533). A common
    # word matches a large share of the index, and ranking every match before the
    # LIMIT took 1.9 s at 501k items; ranking a window of the most recently updated
    # takes about 9 ms. A query with fewer matches than this is ranked in full.
    search_rank_candidates: int = 1000
    # RADD-1327/1452: a declared entity's search (kernel/entities.py) reads candidate
    # rows in batches of max(50, limit * this) before the read gate trims them — the
    # gate runs per row, so the scan is bounded, not the result.
    entity_search_scan_factor: int = 5

    # Attachments (see radd/modules/attachments). Storage backend: "filesystem"
    # (default; attachments_dir) or "s3" (any S3-compatible store — Garage, AWS).
    attachment_storage: str = "filesystem"
    attachments_dir: str = "var/attachments"
    # 5 GiB: wiki imports carry recordings (spec 117). Uploads spool to disk, so disk,
    # not RAM, is the limit.
    attachment_max_bytes: int = 5 * 1024 * 1024 * 1024
    # Files attached to an intake form that was never submitted (forms/staging.py,
    # RADD-1426): a staging area is reclaimed once its NEWEST file is this many days
    # old; the sweep looks this often.
    form_staging_retention_days: int = Field(default=7, gt=0)
    form_staging_sweep_interval_seconds: float = Field(default=3600.0, gt=0)

    # Spec 117: downloaded Confluence snapshots are working files on local disk (one rmtree
    # to delete), not object-store blobs; bytes reach storage when a run imports them.
    confluence_snapshot_dir: str = "var/confluence-snapshots"
    s3_endpoint: str = "localhost:9000"  # host:port (no scheme; s3_secure picks it)
    s3_access_key: str = ""
    s3_secret_key: str = ""
    s3_bucket: str = "radd-attachments"
    s3_secure: bool = False  # true behind TLS
    s3_presign_expiry_seconds: int = 300

    # SLA engine (see radd/modules/slas) — periodic timer evaluation.
    sla_check_interval: float = 60.0
    # RADD-1320: `sla.met` for a target met longer ago than this is not emitted
    # when its bookkeeping row is first created — a new policy evaluated over
    # old, long-answered items must not fire a burst of historical "met" events.
    sla_met_event_max_age_hours: int = 24

    # OIDC SSO (radd/modules/sso): SEED-ONLY since spec 110 — the first `sso_providers` row,
    # once, on a database with none; later edits do nothing. Empty issuer = seed nothing.
    oidc_issuer: str = ""
    oidc_client_id: str = ""
    oidc_client_secret: str = ""
    oidc_scopes: str = "openid email profile"
    oidc_auto_provision: bool = True
    # Domains allowed to CREATE accounts via the seeded provider; empty + auto-provision seeds "*".
    oidc_signup_domains: str = ""
    # Groups claim → instance admin, re-synced each login. Empty admin_groups = no role opinion
    # (spec 110), so a Google login cannot demote the AD admin it just linked to.
    oidc_group_claim: str = "groups"
    oidc_admin_groups: str = ""
    # Live tunable (not seed-only): per-request bound on the SSO HTTP round
    # trips (issuer discovery, the code→token exchange).
    sso_http_timeout_seconds: float = 10.0

    # LDAP/AD directory bind (see radd/modules/ldap). Empty url = disabled.
    # Direct bind: the user's own credentials authenticate the connection as
    # <username>@<user_domain> — no stored service/bind account.
    ldap_url: str = ""  # e.g. ldaps://ad.example.com:636
    ldap_user_domain: str = ""  # UPN suffix; also derives the default base DN
    ldap_base_dn: str = ""  # "" = derived (ad.example.com -> DC=ad,DC=example,DC=com)
    ldap_email_attribute: str = "mail"  # falls back to the UPN when absent
    ldap_name_attribute: str = "displayName"  # falls back to the username
    # Comma-separated group CNs whose members (nested membership counts, via
    # AD's transitive matching rule) become instance admins; everyone else
    # joins as member. Role re-synced on every login, as with OIDC.
    ldap_admin_groups: str = ""
    ldap_auto_provision: bool = True
    ldap_timeout_seconds: float = 5.0  # connect + receive bound per login
    # Optional SERVICE-ACCOUNT bind (spec 49) — only for BULK directory enumeration
    # (import_ad_users). Interactive login stays direct-bind (no stored account).
    # Empty bind_dn = enumeration disabled.
    ldap_bind_dn: str = ""  # e.g. CN=svc-radd,OU=Service Accounts,DC=ad,DC=example,DC=com
    ldap_bind_password: str = ""
    ldap_user_search_base: str = ""  # "" = base_dn(); narrow to an OU to scope the import
    ldap_user_filter: str = "(&(objectCategory=person)(objectClass=user)(mail=*))"
    ldap_page_size: int = 500  # AD caps a single search at ~1000; page through
    # Group reconcile loop (RADD-829); needs the bind account + run_workers.
    ldap_group_sync_seconds: float = 3600.0
    # Nesting walk depth cap: a deeper directory degrades to "incomplete" (fails CLOSED).
    group_nesting_max_depth: int = 10
    # Cap on the error list persisted per sync run in directory_sync_state —
    # the JSONB row is a status line, not a log (group + user sync loops).
    ldap_max_recorded_errors: int = 20
    # Directory page + user sync (spec 85): cascade DEFAULTS for instance SettingKeys; an
    # override written on Settings → Directory wins.
    ldap_group_search_base: str = ""  # "" = base_dn(); narrow to a groups OU
    ldap_user_sync_enabled: bool = False  # the automation switch (off = manual only)
    # Deactivate ldap-source users that vanish from the directory. OFF by
    # default so a transient AD outage can't lock people out.
    ldap_user_sync_deactivate_missing: bool = False
    ldap_user_sync_seconds: float = 3600.0  # ldap-usersync loop interval
    # Skip AD ACCOUNTDISABLE accounts in imports and sync. ON: most of a real directory is
    # leavers (a live one held ~2 disabled per active account).
    ldap_exclude_disabled: bool = True

    # RADD-1279: refuse a session to a password login with no second factor.
    # Seed/fallback only — Settings → Sign-in owns it (the `require_mfa` row).
    require_mfa: bool = False
    # How long the enrolment ticket a refused login receives stays usable.
    mfa_enrollment_ticket_minutes: int = 15
    # RADD-1295: the largest source image a profile-picture upload accepts
    # (it is stored as a 256px WebP, so this bounds decode work, not storage).
    avatar_max_upload_bytes: int = 8 * 1024 * 1024

    # Proxies allowed to speak X-Forwarded-For (comma-separated IPs/CIDRs, e.g.
    # your ingress/LB range). "" = the header is ignored and the socket peer is
    # the client IP. Storage CIDR routing rules (spec 102) depend on this being
    # right behind a proxy. See radd/clientip.py.
    trusted_proxies: str = ""

    # How many GETs one `POST /batch` may carry (radd/batch.py, RADD-1561).
    batch_max_requests: int = Field(default=30, gt=0)

    # Reuse authorization answers across requests while nothing has changed
    # (radd/authcache.py, RADD-1560): memberships, grants and role permissions
    # are cached per process and dropped the moment a database trigger moves the
    # epoch. `false` = every request resolves them from the database.
    auth_cache: bool = True
    auth_cache_max_entries: int = Field(default=20_000, gt=0)

    # Where a USER-SUPPLIED URL may make this server send a request (webhook
    # endpoints, automation HTTP actions; radd/outbound.py, RADD-1546). By
    # default only public addresses: loopback, private ranges and link-local
    # (cloud metadata) are refused. Comma-separated hostnames and CIDRs to allow
    # anyway, e.g. "chat.internal.example,10.20.0.0/16".
    outbound_allowed_hosts: str = ""
    # Browser requests that change something must come from this instance
    # (radd/origin_check.py, RADD-1547): the Origin of a cookie-authenticated
    # write, or of a WebSocket handshake, must be the request's own host,
    # `app_base_url`, or one of these (comma-separated origins, e.g.
    # "https://radd.example.com"). `false` turns the check off.
    origin_check: bool = True
    trusted_origins: str = ""

    # AI layer (radd/modules/ai). provider/base_url/api_key/model are SEED-ONLY (spec 101):
    # one provider row + chat role on first boot. max_tokens/timeouts stay live.
    ai_provider: str = ""  # "openai" (any OpenAI-compatible base_url) | "anthropic"
    ai_base_url: str = ""  # "" = the provider's default endpoint
    ai_api_key: str = ""
    ai_model: str = ""
    ai_max_tokens: int = 1024
    ai_timeout_seconds: float = 30.0
    ai_stream_timeout_seconds: float = 120.0  # editor-action SSE read timeout
    # RADD-1273: an Anthropic-shape provider's thinking budget when its row has reasoning
    # ON, added to max_tokens (the API requires it to fit inside). OpenAI shapes ignore it.
    ai_reasoning_budget_tokens: int = 1024
    # RADD-1275: image attachments a summary shows the vision model — count, source cap, width.
    ai_vision_max_images: int = 4
    ai_vision_max_image_bytes: int = 8_000_000
    ai_vision_image_width: int = 1024
    # Embedding indexer (spec 103): batch per /embeddings call, idle-poll interval (the
    # loop DRAINS full batches without sleeping), per-entity text cap.
    ai_embed_batch: int = 256
    ai_embedder_poll_interval: float = 3.0
    # The longest the embedder waits between reconcile sweeps that find nothing
    # (RADD-1550): each empty sweep doubles the wait from the poll interval up
    # to this. Events are embedded at once regardless; this only bounds how
    # long a row an event missed can wait.
    ai_embed_idle_sweep_max_seconds: float = Field(default=300.0, gt=0)
    ai_embed_max_chars: int = 8000
    # Budget for the semantic half of a hybrid search — past it, FTS-only.
    ai_search_timeout_seconds: float = 2.0
    # Text budget for one AI-classifier prompt (spec 116); size it to your model's context
    # (~40k chars ≈ 10k tokens). Spent on WHOLE items, never cut mid-sentence.
    ai_automation_context_chars: int = 40_000
    #: Items ONE per-item classifier node may classify per run — model round trips, so far
    #: below the action budget. Overflow takes the node's fallback port.
    ai_automation_max_classifications: int = 50
    #: Concurrent model calls for one per-item classifier node. The contexts are
    #: built first, on the walk's single session; only the provider calls overlap.
    ai_automation_classify_concurrency: int = 8
    # Where the built-in CPU embedding backend caches model weights (downloaded
    # from Hugging Face on first use; pre-seed on air-gapped deploys).
    ai_local_embed_cache: str = "var/models"

    # Per-feature AI toggles (spec 101) — env defaults for the Settings → AI
    # instance switches; a feature also needs its role's provider configured.
    ai_editor_actions: bool = True
    ai_semantic_search: bool = True
    ai_storage_routing: bool = True
    mail_signature_max_chars: int = 100_000
    mail_signature_regex_timeout_seconds: float = 0.02
    mail_signature_ai_timeout_seconds: float = 5
    ai_mail_signature: bool = False
    ai_mail_routing: bool = True
    ai_summarize: bool = True
    ai_nl_slq: bool = True
    # OFF by default: the rerank buys reasons + rescoring at the
    # price of a chat-model round trip on every similar-issues open.
    ai_similar_rerank: bool = False
    # Spec 119: kill switch for the ai.validate node (nothing runs until it is in a graph).
    ai_validation: bool = True
    # Spec 120: kill switch for the ai.generate node (same).
    ai_generation: bool = True
    # Deliver summaries / similar-reasons progressively (SSE) instead of
    # complete-then-show.
    ai_stream_responses: bool = True

    # Embedded MCP server (see radd/modules/mcp) — POST {api_prefix}/mcp.
    # Spec 114: above this many permitted projects, a tool's project parameter
    # degrades from an enum to a plain string — a 300-entry enum costs the agent
    # more context than the precision buys it.
    mcp_project_enum_max: int = 25
    #: The largest attachment the MCP tools carry inline (base64 in a JSON-RPC body), in
    #: either direction. Anything larger is told to use the multipart REST route instead.
    mcp_attachment_max_bytes: int = 25 * 1024 * 1024
    # RADD-740: how often the tools/list_changed stream re-checks the caller's
    # catalog, and how often it emits a keepalive comment so proxies do not drop
    # an idle connection. Seconds.
    mcp_catalog_poll_seconds: float = 15.0
    mcp_stream_keepalive_seconds: float = 25.0

    # Forgejo (radd/modules/forgejo): SEED-ONLY since spec 111 — one connection row on first start.
    forgejo_webhook_secret: str = ""
    forgejo_base_url: str = ""  # seed only: https://git.example.com
    # Backfill bounds (spec 111): how far back the API walk goes by default.
    forgejo_backfill_max_commits: int = 2000
    forgejo_api_page_size: int = 50
    # Per-request bound on Forgejo API calls (connection test + backfill walk).
    forgejo_http_timeout_seconds: float = 30.0

    # GitHub connector (see radd/modules/github, RADD-1129). Connections are rows;
    # these SEED one connection (+ one repository) on first startup, then are inert.
    github_webhook_secret: str = ""
    github_api_token: str = ""  # seed only: a read-only fine-grained token
    github_base_url: str = ""  # seed only: https://github.com (default) or a GHES host
    github_repo: str = ""  # seed only: owner/repo to register with the seeded connection
    github_backfill_max_commits: int = 2000
    github_backfill_max_comments: int = 2000  # per PR, issue + review comments (RADD-1261)
    github_api_page_size: int = 100  # GitHub's maximum
    github_http_timeout_seconds: float = 30.0

    # Jira import (radd/modules/jiraimport): SEED-ONLY since spec 100 — one connection row on
    # first start. Empty base URL = nothing to seed.
    jira_base_url: str = ""  # e.g. https://jira.example.com (no trailing /rest)
    # Two auth modes, both supported. A PAT (Bearer) takes precedence when set;
    # otherwise username + password is used (HTTP Basic — Jira DC accepts either).
    jira_pat: str = ""  # Jira DC personal access token — Bearer; read scope is enough
    jira_user: str = ""  # basic-auth username (used when jira_pat is empty)
    jira_password: str = ""  # basic-auth password
    jira_verify_ssl: bool = True  # internal CA / self-signed → set false
    jira_timeout_seconds: float = 30.0
    # Placeholder-email domain for Jira users with hidden emails (spec 88), so a later AD import
    # can adopt them. Empty = derived from the connection's host.
    jira_placeholder_email_domain: str = ""

    # Confluence import (spec 117): SEED-ONLY, like jira_*. Server/DC only.
    confluence_base_url: str = ""  # e.g. https://confluence.example.com
    confluence_pat: str = ""  # personal access token — Bearer; read scope is enough
    confluence_user: str = ""  # basic-auth username (used when the PAT is empty)
    confluence_password: str = ""
    confluence_verify_ssl: bool = True  # internal CA / self-signed → set false
    confluence_timeout_seconds: float = 30.0
    # Same contract as jira_placeholder_email_domain.
    confluence_placeholder_email_domain: str = ""


    # Alertmanager intake (RADD-1317): SEED-ONLY — the token + project key become
    # one receiver row, once, when the table is empty. Receivers are rows after.
    alertmanager_token: str = ""
    alertmanager_project_key: str = ""

    # Email-to-issue intake (see radd/modules/mailintake). Empty host = disabled.
    mail_imap_host: str = ""
    mail_imap_port: int = 993
    mail_imap_username: str = ""
    mail_imap_password: str = ""
    mail_imap_folder: str = "INBOX"
    mail_poll_seconds: float = 60.0
    mail_project_key: str = ""
    # Requester-loop defaults (Settings → Email overrides, RADD-1368). Both OFF: nothing
    # reaches a requester's mailbox unless switched on.
    mail_send_ack: bool = False
    mail_send_resolved: bool = False
    # The receipt's plain-text body. `{{key}}`/`{{title}}`/`{{link}}`/
    # `{{requester_name}}` substitute (`mailintake.service._render_ack_body`);
    # an unset OR blank override sends this wording.
    mail_ack_body: str = (
        "Your request has been received and is being tracked as {{key}}.\n"
        "\n"
        "We'll follow up by email. You can reply to this message to add details "
        "— replies are attached to the ticket automatically (keep [{{key}}] in "
        "the subject)."
    )
    mail_outbound_poll_seconds: float = 5.0
    # RADD-1048, Settings → Email overrides both. The copy of each inbound message kept as
    # it arrived is deleted once it is this many days old (0 keeps none); with the cleanup
    # off, every copy is kept for good.
    mail_raw_cleanup: bool = True
    mail_raw_retention_days: int = 30
    mail_raw_sweep_seconds: float = 3600.0
    # HTTPS ingest (RADD-953): the Cloudflare Email Worker's signing secret. EMPTY REJECTS ALL.
    email_ingest_secret: str = ""
    # The address mail is accepted for. Informational for now — it is what the
    # Reply-To on outbound carries, and what a source row will name (RADD-958).
    email_ingest_address: str = ""

    # CSAT (spec 65): `csat_enabled` is the cascade default; surveys are per-project OPT-IN.
    csat_enabled: bool = False
    csat_poll_seconds: float = 5.0
    csat_batch: int = 200  # events read per sender iteration

    # GitLab (radd/modules/gitlab): SEED-ONLY since RADD-1253 — one connection row on first start.
    gitlab_webhook_secret: str = ""  # seed only: the hook's "Secret token"
    gitlab_base_url: str = ""  # seed only: https://gitlab.example.com (default gitlab.com)
    gitlab_api_token: str = ""  # seed only: a read_api token (admin's = automatic author matching)
    gitlab_repo: str = ""  # seed only: group/project to register with the seeded connection
    gitlab_backfill_max_commits: int = 2000
    gitlab_api_page_size: int = 100  # GitLab's maximum
    gitlab_http_timeout_seconds: float = 30.0

    # Manual item ranking (see radd/modules/items) — gap between fractional rank
    # keys on create/rebalance; a wide gap allows many midpoint insertions.
    item_rank_step: float = 1024.0
    # A collapsed gap is repaired by respacing the rows after it (RADD-1539): this
    # many at first, four times as many while that stretch is still too tight,
    # up to the max — past which the whole order is renumbered, as it used to be
    # on every collapse.
    item_rank_respace_window: int = Field(default=64, gt=0)
    item_rank_respace_max: int = Field(default=4096, gt=0)

    # Bulk operations (spec 68) — max items per bulk-update/bulk-move request and
    # the id cap on GET /items/ids ("select all matching").
    bulk_max_items: int = 500
    # `PATCH /items` (RADD-1505), the roadmap's all-or-nothing Save: one patch per
    # item. Larger than the bulk cap because a plan verb (spread, bring children
    # in) drafts every loaded child of an epic and Save must take the draft whole
    # (RADD-1542); the client mirrors it as ROADMAP_SAVE_MAX_ITEMS.
    items_batch_patch_max: int = 2000

    # Time logging (see radd/modules/timelogging) — a working day/week, not calendar,
    # so Jira-style durations (`1d`, `2w`) convert to seconds consistently everywhere.
    timelog_hours_per_day: int = 8
    timelog_days_per_week: int = 5
    # Timesheet outlier flags: a workday logged outside these
    # bounds is highlighted on the per-person timesheet view.
    timesheet_day_min_hours: int = 6
    timesheet_day_max_hours: int = 10
    # The Team view's attention flags (RADD-1574), as percentages. A person is
    # flagged when what they logged over a period is under `low` or over `high`
    # percent of what the working days expect, or when they logged on fewer
    # than `days` percent of those days (a week booked in one go).
    timesheet_attention_low_percent: int = 75
    timesheet_attention_high_percent: int = 125
    timesheet_attention_days_percent: int = 75
    # The hour a working day starts (RADD-1577). With `timelog_hours_per_day` it
    # is the window a day's hours are expected in (09:00-17:00), which is what
    # part-day leave is subtracted from on the Team view.
    timesheet_work_day_start_hour: int = Field(default=9, ge=0, le=23)
    # What one timesheet request may ask for (RADD-1540). The sheet returns one
    # entry per time log, so an open-ended window is the whole table: a year for
    # everyone was 340k rows built as objects on the request path. A request past
    # either bound is refused with the reason, never silently truncated — a
    # timesheet that quietly drops hours is worse than one that says "narrow it".
    timesheet_max_range_days: int = Field(default=366, gt=0)
    timesheet_max_entries: int = Field(default=50_000, gt=0)
    # "My tickets" (RADD-1572): the issues a person is likely to log time on.
    # How far back their own time logs and actions count, how many of their
    # newest events are read to find the issues they touched, and how many
    # tickets the list returns. Open assigned issues count whatever their age.
    timelog_my_tickets_days: int = Field(default=14, gt=0)
    timelog_my_tickets_events: int = Field(default=300, gt=0)
    timelog_my_tickets_limit: int = Field(default=40, gt=0)
    # What does NOT count as working on an issue (RADD-1578). An event whose
    # recorded changes touch only these fields is planning, not work: triaging
    # thirty issues must not bury the two a person worked on. Field names are
    # the `changes` list's (items/changes.py).
    timelog_my_tickets_quiet_fields: list[str] = [
        "priority", "cycle", "release", "parent", "labels", "points",
        "start_date", "target_date", "flagged", "team", "reporter",
        "visibility", "archived",
    ]
    # Event types that are never work on an issue: following it is not doing it.
    timelog_my_tickets_quiet_events: list[str] = ["item.watched", "item.unwatched"]

    # The instance's working week (spec 35): comma-separated day names. Drives
    # work-week-only SLA timers and timesheet display (GET /instance exposes it).
    work_week_days: str = "mon,tue,wed,thu,fri"

    # Workflow transition enforcement (spec 61) — a TransitionMode value
    # (off | guards | strict), overridable per project via the
    # scalar-settings cascade. "off" keeps the feature fully optional.
    workflow_transition_mode: str = "off"

    # Story points (spec 70): the cascade default; per-project OPT-IN.
    estimation_points: bool = False
    # Spec 121: what a new issue is unless the filer says otherwise
    # (public | internal | restricted); the `item_default_visibility` scoped setting.
    item_default_visibility: str = "public"

    # Backups (spec 99, see radd/backup). The artifact is encrypted end-to-end;
    # the key lives on a DIFFERENT volume from the backups by default, so losing
    # one does not lose both. Generated on first use if absent.
    backup_dir: str = "/opt/radd/backups"
    backup_key_file: str = "/data/radd-backup.key"
    backup_encryption: bool = True
    # The database records which key it was encrypted with, and startup refuses a
    # missing or different key file (radd/backup/keyguard.py, RADD-1525). True is the
    # operator saying the recorded key is gone for good: the present key is adopted,
    # and whatever the old one encrypted stays unreadable.
    backup_key_adopt: bool = False
    backup_scheduler_interval: float = 60.0
    backup_pg_dump_path: str = "pg_dump"
    backup_pg_restore_path: str = "pg_restore"
    # Restore applies the archive through psql (RADD-1543); it ships with the client package.
    backup_psql_path: str = "psql"
    # pg_dump/pg_restore are runtime REQUIREMENTS: a startup pre-flight refuses
    # to boot without them. True downgrades that to a warning (dev boxes).
    backup_tools_optional: bool = False
    backup_compression: str = "gzip:6"  # pg_dump --compress: gzip|lz4|zstd[:level]
    backup_include_attachments_default: bool = True
    backup_retention_keep_last: int = 7
    backup_min_free_bytes: int = 1 << 30
    backup_timeout_seconds: float = 3600.0
    backup_max_upload_bytes: int = 0  # 0 = unlimited (free-space guard still applies)

    # Browser error reports (radd/modules/diagnostics, RADD-1528): one log line each.
    # The route is open before sign-in, so both its size and its rate are capped.
    client_error_reports_per_minute: int = 20
    client_error_max_chars: int = 8000

    # Ordered module assembly — the plugin system's root configuration.
    modules: tuple[str, ...] = (
        "radd.modules.events",
        "radd.modules.projects",
        "radd.modules.auth",
        "radd.modules.diagnostics",
        "radd.modules.capabilities",
        "radd.modules.pluginmgr",
        "radd.modules.settings",
        "radd.modules.groups",
        "radd.modules.teams",
        "radd.modules.access",
        "radd.modules.workflow",
        "radd.modules.labels",
        "radd.modules.fields",
        "radd.modules.cycles",
        "radd.modules.releases",
        "radd.modules.itemtypes",
        "radd.modules.screens",
        "radd.modules.linktypes",
        "radd.modules.items",
        "radd.modules.comments",
        "radd.modules.weblinks",
        "radd.modules.webhooks",
        "radd.modules.views",
        "radd.modules.reporting",
        "radd.modules.forms",
        "radd.modules.automations",
        "radd.modules.timelogging",
        # RADD-1258: vcs mirrors MR/PR time into worklogs, so it loads after timelogging.
        "radd.modules.vcs",
        "radd.modules.audit",
        "radd.modules.backup",
        "radd.modules.notify",
        "radd.modules.realtime",
        "radd.modules.search",
        "radd.modules.attachments",
        "radd.modules.avatars",  # RADD-1295: above attachments (the blob API)
        "radd.modules.canned",
        "radd.modules.slas",
        "radd.modules.gitlab",
        "radd.modules.sso",
        "radd.modules.ldap",
        "radd.modules.pages",
        "radd.modules.collab",
        "radd.modules.ai",
        "radd.modules.mcp",
        "radd.modules.forgejo",
        "radd.modules.github",
        "radd.modules.alertmanager",
        "radd.modules.mailintake",
        "radd.modules.csat",
        "radd.modules.approvals",
        "radd.modules.participants",
        "radd.modules.scripts",  # RADD-1269: core=False, disableable
        "radd.modules.dashboards",
        "radd.modules.jiraimport",
        "radd.modules.confluenceimport",
        "radd.modules.monitoring",
        "radd.modules.leave",
    )
    # Shipped but not bootstrapped: installed + enabled through the plugin manager
    # (docs/plugin-platform.md §10); boot also loads those ENABLED in `installed_plugins`.
    installable_plugins: tuple[str, ...] = ("radd.modules.milestones",)


    @property
    def effective_cookie_secure(self) -> bool:
        """The Secure flag every session cookie is set with (RADD-1531)."""
        return self.session_cookie_secure or self.app_base_url.startswith("https://")

settings = Settings()
