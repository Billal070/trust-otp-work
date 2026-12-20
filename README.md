# Trust OTP — Virtual Number & OTP Earning Bot (Phase 1 + Phase 2 Admin Panel)

A production-ready Telegram bot that gives users virtual numbers from the
**Lamix SMS API**, forwards incoming OTPs to a Telegram group and to the user
holding the number, credits a BDT reward for every earning OTP, and lets users
withdraw via bKash, Nagad or Binance.

Phase 1 delivers the **core architecture + user bot**. Phase 2 adds the
**Admin Panel Bot** (`app/admin_bot/`) and a **unified single-process runner**
(`app/main.py`) that starts both bots, the OTP poller, the number sync worker
and the health server inside one Railway service.

---

## Features

- **Persistent reply keyboard** (no 2FA / Bulk buttons):
  - Row 1: `🎯 Get Number`
  - Row 2: `📊 Live Traffic` | `💰 Balance`
  - Row 3: `🏆 Leaderboard` | `🔴 Support`
- **Get Number flow**: service → country grid (custom flag labels, two
  columns) → atomic batch allocation of `numbers_per_allocation` numbers
  (1–10). Allocation is permanent: previous numbers are never released and
  each number belongs to exactly one user. Allocated numbers are shown as one-tap
  `copy_text` buttons (`🇧🇩 +8801496610532`) with `🌐 COUNTRY`,
  `📩 VIEW OTP` (OTP group URL or a clean "not configured" alert) and
  `🔄 CHANGE NUMBER`.
- **Live Traffic**: last 10 OTPs (numbers masked, OTP codes hidden) + active
  ranges with availability, `🔄 Refresh` / `🔙 Back`.
- **Balance & Withdraw**: totals, withdraw FSM (bKash / Nagad / Binance →
  account → amount), validation against minimum and balance, atomic balance
  deduction, pending request, admin notification card, withdrawal history.
- **Leaderboard**: weekly Top-5 Rich Message table with medals, own rank,
  `🔄 Refresh` / `🔙 Back`.
- **Force Join gate**: dynamic channel/group membership verification with a
  Premium RichMessage card, per-channel join buttons and a Verify callback;
  managed under Admin `⚙️ Settings -> 🔔 Force Join`.
- **User wallet dashboard**: RichMessage table with balance, per-method saved
  wallets (`user_wallets`, persistent across method disable/enable), brand
  icons for bKash/Binance/Rocket/Nagad, Set Wallet FSM and withdraw history.
- **Referral system**: `/start ref_<id>` invite links, a `⭐ Refer` dashboard,
  one-time `+2.00৳` bonus after the referred user receives 10 OTPs, and a 5%
  lifetime commission on every approved withdrawal by the referred user.
- **Support**: user message → ticket + admin card with `💬 Reply` button
  (`support_reply:{ticket_id}:{user_id}`) → admin reply FSM → delivered to the
  user, ticket marked `replied` only after a successful send.
- **OTP poller**: polls `GET /api/v1/messages` every ~4 s with an overlapping
  UTC window, ignores non-earning statuses, regex-extracts OTP codes, forwards
  HTML cards to `OTP_GROUP_ID` and the locking user, and credits rewards
  atomically with PostgreSQL-level deduplication.
- **OTP card formats**: user inbox cards show the country label, service,
  number, OTP and earned BDT with a one-tap copy OTP button; group cards show
  the flag/ISO code, service icon, masked `+{cc}XXXX{last4}` number, the full
  SMS in a copyable `<pre><code class="language-copy">` block, copy buttons and
  a styled `GET NUMBER` link.
- **🧪 Audit (admin)**: end-to-end OTP test tool with editable number, OTP/SMS,
  target user, country/service and a real BDT credit toggle; sends the inbox
  and/or group cards through the user bot and reports exact delivery plus the
  target's new balance.
- **Number sync**: periodic `GET /api/v1/ranges` + cursor-paginated
  `GET /api/v1/numbers`; graceful Extended API 403 fallback to local numbers.
- **Lamix client**: Bearer header auth, per-endpoint 1 req/s and 40 req/min
  rate limiting, 429 retry with `Retry-After` / `retryAfterSeconds`, typed
  error taxonomy.
- **Production plumbing**: auto-run Alembic migrations on startup, default
  settings seeding, `/health` HTTP server for Railway, graceful shutdown.
- **Admin Panel Bot (Phase 2)** — runs in the same process when
  `ADMIN_BOT_TOKEN` is configured; otherwise the user bot keeps running
  normally with a clear startup warning.
  - Strict `AdminOnlyMiddleware`: only numeric IDs in `ADMIN_IDS` can use any
    command, button or callback. Unauthorized updates are rejected before a
    DB session is opened.
  - Persistent menu: `📊 Dashboard` | `📱 Numbers & Sync`, `💸 Withdraws` |
    `👥 Users`, `⚙️ Settings` | `📢 Broadcast`, `💬 Support Tickets`.
  - **Dashboard**: live PostgreSQL summary (users, banned users, number
    stock by status, today's / all-time OTPs, total BDT credited, pending
    withdraws count + total, last Lamix sync status) with `🔄 Refresh`.
  - **Numbers & Sync**: last sync time/result/error, active number source
    (`cdrs` / `generated`), forced `🔄 Sync Now` (bypasses interval and
    cooldown), source toggle, `📤 Upload Numbers` FSM (service → range name →
    paste or `.txt` file; bulk upsert `available`, skip duplicates, preserve
    used numbers), `📋 Ranges & Stock` with per-range service assignment
    (unassigned ranges stay hidden from users) and confirmed range deletion
    that preserves used numbers.
  - **Withdraws**: summary hub with pending/paid/rejected tabs, user/ID
    search, detail card with trust snapshot and copy buttons, quick approve,
    approve with TrxID, reject with preset/custom reason, pause/resume toggle
    and payment-method management. Processing is atomic and only while
    `pending`; rejection refunds `amount_bdt`; the user is notified via the
    user bot.
  - **Support Tickets**: instant forward of user tickets with `💬 Reply`;
    admin reply FSM delivered to the user via the user bot; ticket marked
    `replied` only after delivery.
  - **Users**: search by Telegram ID or `@username`; card with balance,
    OTP totals, ban status and used numbers; atomic add/cut balance
    (clamped at 0), ban/unban toggle, force release number.
  - **Settings**: edit reward, minimum withdraw, services, numbers per
    allocation (1–10), welcome message, OTP group ID and OTP group link,
    `credit_on_pending`, maintenance mode; all take effect immediately.
  - **Ranges & Stock → ✏️ Edit Label**: set or reset the custom flag/country
    label per range, saved instantly to `range_display_labels`.
  - **Broadcast**: text or photo preview → send to all non-banned users via
    the user bot at ~20 messages/sec, handling blocked/failed chats and
    reporting a `Sent` / `Blocked` / `Failed` summary.
  - **Cross-bot bridge**: new withdrawals and support tickets from the user
    bot are delivered to admins via the admin bot (with the action buttons),
    falling back to the user bot when no admin bot is configured; admin
    actions notify users through the user bot.

---

## Architecture

```
.
├── app/
│   ├── config.py                  # Pydantic Settings (.env)
│   ├── logging_config.py
│   ├── utils.py                   # time / HTML / money helpers
│   ├── db/
│   │   ├── models.py              # users, bot_settings, numbers, otp_logs,
│   │   │                          # withdraw_requests, support_tickets
│   │   ├── session.py             # async engine + AsyncSessionLocal
│   │   ├── migrate.py             # programmatic Alembic upgrade on boot
│   │   └── repositories/          # SQLAlchemy 2 async queries
│   ├── services/
│   │   ├── lamix_client.py        # httpx client + EndpointRateLimiter
│   │   ├── number_sync.py         # ranges/numbers sync + local fallback
│   │   ├── otp_formatting.py      # OTP extraction + Telegram HTML cards
│   │   ├── otp_poller.py          # background polling / forwarding / crediting
│   │   └── settings_service.py    # typed bot_settings access
│   ├── main.py                    # unified runner: migrations, health, workers,
│   │                              # user bot + optional admin bot polling
│   ├── user_bot/
│   │   ├── main.py                # Phase 1 user-bot-only entrypoint (kept)
│   │   ├── handlers/              # menu, numbers, traffic, balance,
│   │   │                          # leaderboard, support, fallback
│   │   ├── keyboards/             # persistent reply + inline keyboards
│   │   ├── middlewares/access.py  # user upsert, ban/maintenance guard
│   │   ├── views.py               # all screen/card HTML builders
│   │   ├── notifications.py       # admin fan-out helper (admin-bot aware)
│   │   ├── health.py              # tiny /health server on $PORT
│   │   └── ...
│   └── admin_bot/
│       ├── main.py                # admin dispatcher + commands + polling kwargs
│       ├── constants.py           # menu labels / callback prefixes
│       ├── states.py              # FSM states for all admin forms
│       ├── middlewares.py         # AdminOnlyMiddleware (ADMIN_IDS guard)
│       ├── actions.py             # withdraw processing + safe user notify
│       ├── broadcast.py           # paced broadcast with error handling
│       ├── views.py               # HTML builders for admin screens/cards
│       ├── keyboards/             # reply + inline keyboards
│       └── handlers/              # menu, dashboard, numbers_sync, withdraws,
│                                  # support, users, settings, broadcast, fallback
├── alembic/                       # env.py + versions/0001_initial_schema.py
├── tests/                         # offline unit tests (no external services)
├── Procfile                       # web: python -m app.main
├── requirements.txt
├── requirements-dev.txt
├── .env.example
└── README.md
```

### Standing rule: every button must be styled

Telegram Bot API 9.4 supports button colors via `style`. **Every button added
to either bot in the future MUST declare an explicit `style`: `primary`,
`success` or `danger`.** Use the shared helpers in `app/button_styles.py`
(`styled_inline_btn` / `styled_reply_btn`) instead of constructing bare
`InlineKeyboardButton` / `KeyboardButton` objects. The admin test suite walks
every keyboard builder and fails if any button has `style=None`.

The main reply keyboards set `is_persistent=False` so clients show the
hide/show keyboard toggle.

### Telegram Premium custom emojis

`app/emojis.py` loads the registry generated from `premium_emojis.txt`
(`app/premium_emoji_data.py`) and normalizes optional `\ufe0f` variation
selectors. An aiogram request middleware injects `<tg-emoji>` tags into
outgoing HTML `SendMessage` / `EditMessageText` requests only (callback alerts
are never touched, and `<code>`/`<pre>` blocks stay plain). Styled buttons move
a leading mapped emoji into `icon_custom_emoji_id`. Set
`PREMIUM_EMOJIS_ENABLED=false` to disable message injection.

Stack: Python 3.11+, aiogram 3 (async), PostgreSQL, SQLAlchemy 2 async +
asyncpg, Alembic, httpx, Pydantic Settings. Deployed as a single Railway web
process (`python -m app.main`): the health server, OTP poller, number sync,
user bot polling and (when configured) admin bot polling all run in that one
process. Shared notification/service helpers cross the bot bridge so withdraw
and support alerts go to admins through the admin bot and admin actions reach
users through the user bot.

---

## Environment variables

Copy `.env.example` to `.env` for local development.

| Variable | Required | Default | Description |
| --- | --- | --- | --- |
| `USER_BOT_TOKEN` | yes | — | Token from @BotFather for the user bot. |
| `ADMIN_BOT_TOKEN` | no | — | Token from @BotFather for the admin panel bot. When empty/unset, admin polling is disabled with a warning and the user bot runs normally. |
| `ADMIN_IDS` | recommended | — | Comma/space separated numeric Telegram IDs allowed to use the admin bot and to receive withdraw + support alerts. |
| `OTP_GROUP_ID` | recommended | — | Group/channel ID (negative, e.g. `-100...`) for OTP cards. Add the bot to the group (admin recommended). |
| `DATABASE_URL` | yes | — | PostgreSQL URL. `postgres://` and `postgresql://` are converted to `postgresql+asyncpg://` automatically. |
| `LAMIX_API_BASE_URL` | no | `https://panel.lamix.org` | Lamix panel base URL. |
| `LAMIX_API_TOKEN` | yes | — | Lamix REST API token (sent as `Authorization: Bearer ...`). |
| `OTP_POLL_INTERVAL_SECONDS` | no | `4` | Poll interval (1–300 s). |
| `OTP_POLL_INITIAL_LOOKBACK_SECONDS` | no | `60` | First poll window size. |
| `OTP_POLL_OVERLAP_SECONDS` | no | `15` | Overlap between consecutive poll windows. |
| `NUMBER_SYNC_INTERVAL_SECONDS` | no | `900` | Number/range sync interval (min 60 s). |
| `PREMIUM_EMOJIS_ENABLED` | no | `true` | Inject Telegram Premium custom emojis into outgoing HTML messages and styled buttons. |
| `LOG_LEVEL` | no | `INFO` | Python log level. |
| `PORT` | Railway sets it | unset | When set, starts the `/health` HTTP listener on `0.0.0.0:$PORT`. |

---

## Local setup

Requirements: Python 3.11+ and a PostgreSQL database.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env   # fill in real values
python -m app.main
```

On startup the unified process (`app/main.py`):

1. Runs `alembic upgrade head` (with connection retries) and seeds the default
   `bot_settings` rows (never overwriting existing values).
2. Creates the user bot and, if `ADMIN_BOT_TOKEN` is configured, the admin
   bot (a warning is logged and the user bot continues if it is missing/invalid).
3. Starts the number sync and OTP poller background tasks and the `/health`
   server if `PORT` is set.
4. Long-polls the user bot and (when configured) the admin bot concurrently,
   injecting the shared services so the bots can notify each other, until
   stopped. Shutdown cancels workers, closes bot sessions and disposes the DB
   engine cleanly.

Useful commands:

```powershell
# Apply / inspect migrations manually
alembic upgrade head
alembic current
alembic history

# Preview SQL without a database
alembic upgrade head --sql
```

---

## Deploying to Railway (from GitHub)

1. **Push this project to a GitHub repository** (make sure `.env` is not
   committed; only `.env.example` is tracked).
2. In **Railway → New Project → Deploy from GitHub repo**, pick the repository.
   Railway detects Python via `requirements.txt` and uses the `Procfile`:
   `web: python -m app.main`.
3. Add a **PostgreSQL** database to the project (Railway → Add Service →
   Database). In the **bot service's** Variables (Raw Editor) add:
   - `DATABASE_URL` = `${{Postgres.DATABASE_URL}}` (replace `Postgres` with
     your database service's name, or copy its internal `DATABASE_URL`).
     Both `postgres://` and `postgresql://` are accepted and normalised to
     `postgresql+asyncpg://` for the app engine and Alembic.
   - A database attached to the project is **not** automatically injected into
     the bot service. If `DATABASE_URL` is missing from the bot service's
     variables, startup fails with
     `ValidationError: database_url Field required`.
4. Add the remaining variables from the table above: `USER_BOT_TOKEN`,
   `LAMIX_API_TOKEN`, `OTP_GROUP_ID`, `ADMIN_IDS`, optionally
   `ADMIN_BOT_TOKEN` (for the admin panel bot; the user bot still runs
   without it), and optionally `LAMIX_API_BASE_URL`, `LOG_LEVEL`, poll tuning.
5. **Networking → Generate Domain** (or set health check path `/health`).
   Railway injects `PORT`; the bot answers `GET /` and `GET /health` with
   `200 {"status":"ok"}`, so the web service passes Railway's health check
   while Telegram long polling runs in the background.
6. Deploy. The first boot runs the Alembic migration automatically and seeds
   the default settings. Watch the deploy logs for:
   `Applying database migrations...` and `Starting user bot @...`.
7. **Telegram setup**:
   - Add the user bot to your `OTP_GROUP_ID` group (as an admin or with
     permission to send messages) so OTP cards can be posted.
   - Press `/start` in the user bot to create your user row.
   - If `ADMIN_BOT_TOKEN` is set, press `/start` in the **admin bot** from each
     admin account (IDs listed in `ADMIN_IDS`); Telegram only lets bots message
     users who have started them, so withdraw/support alerts with action
     buttons reach admins through the admin bot. Without an admin bot token,
     alerts fall back to the user bot's plain cards.

No separate release command is needed: migrations run programmatically before
the bot starts, and are safe to re-run (Alembic revision tracking).

> If the Railway web health check expects a specific port/domain, keep the
> generated domain and `/health` path. Do not set `PORT` manually on Railway.

---

## Bot usage

- `/start` — welcome message + persistent reply keyboard + inline
  `✅ Select Service` quick-start.
- `/cancel` — cancels any active withdraw/support/admin-reply state and
  returns to the main menu.
- **Get Number**: `✅ Select Service` → pick service → pick range (shows
  available count) → numbers are atomically assigned (`SKIP LOCKED`) and
  permanently deducted from available stock; earlier assignments are kept.
  Actions: `🌐 COUNTRY`, `📩 VIEW OTP`, `🔄 CHANGE NUMBER`.
- **Live Traffic**: recent OTP activity with masked numbers and hidden codes,
  plus available ranges overview; `🔄 Refresh` and `🔙 Back`.
- **Balance**: wallet totals, `💸 Withdraw` and `🧾 Withdraw History`.
  Withdraw validates minimum amount and available balance; bKash/Nagad
  accounts accept `01[3-9]XXXXXXXX` numbers in `01...`, `+880...`, `880...`
  or `1...` form (spaces/dashes stripped) and are normalised to `01XXXXXXXXX`;
  Binance accepts a Pay email or 5–40 char alphanumeric Pay ID. The request
  deducts the balance atomically in one transaction, creates a `pending` row,
  and sends a card with an inline button to `ADMIN_IDS`.
- **Leaderboard**: top 10 by `total_otps` / `total_earned_bdt` with
  🥇🥈🥉 medals, own rank and stats; `🔄 Refresh` and `🔙 Back`.
- **Support**: describe the issue → ticket created → all admins receive the
  ticket with `💬 Reply` (`adm_support_reply:{ticket_id}:{user_id}` when the
  admin bot is configured, otherwise `support_reply:{ticket_id}:{user_id}`
  through the user bot). An admin clicks Reply, sends the reply text, and it
  is delivered to the user. The ticket is marked `replied` only if Telegram
  accepted the delivery; if the user blocked the bot, the admin is told and
  the ticket stays open.

### Admin Panel Bot (Phase 2)

Only Telegram IDs in `ADMIN_IDS` can use the admin bot; every command, reply
keyboard button and callback is guarded by `AdminOnlyMiddleware`.

- `/start` — admin main menu; `/cancel` — clears any FSM and returns to menu.
- **📊 Dashboard** — live totals and pending withdraw summary, `🔄 Refresh`.
- **📱 Numbers & Sync** — last sync time/result/error and active
  `lamix_number_source`; `🔄 Sync Now` forces `number_sync.sync_once(force=True)`
  and reports the exact result/error; `🔀 Source: cdrs / generated` toggles
  and offers an immediate re-sync; `📤 Upload Numbers` picks a service (or
  `🌐 All Services (Generic)`), asks for a range name, then accepts pasted
  numbers or a `.txt` document (bulk upsert `available`, duplicates skipped,
  used numbers preserved); `📋 Ranges & Stock` lists ranges with
  available/used/inactive counts and offers confirmed `🗑️ Delete Range`
  (removes unused numbers only).
- **💸 Withdraws** — all pending requests as cards with `✅ Approve`
  (`wd_approve:{id}`) and `❌ Reject & Refund` (`wd_reject:{id}`). Processing
  is atomic and only succeeds while the request is still `pending`; reject
  refunds `amount_bdt`; the admin card is updated and the user notified via
  the user bot.
- **💬 Support Tickets** — open/unreplied tickets with `💬 Reply`; admin reply
  FSM delivers the answer to the user via the user bot and marks the ticket
  `replied`.
- **👥 Users** — search by Telegram ID or `@username`; card with name, ID,
  username, balance, total OTPs, total earned, ban status and currently
  locked number; `➕ Add Balance` / `➖ Cut Balance` (atomic, cut clamped at 0,
  user notified), `🚫 Ban` / `✅ Unban`, `🔓 Release Number`.
- **⚙️ Settings** — edit `OTP Reward (BDT)`, `Min Withdraw (BDT)`, manage
  `enabled_services`, `Welcome Message`, `OTP Group ID`, toggle
  `Credit on Pending` and `Maintenance Mode`; changes apply immediately.
- **📢 Broadcast** — send text or photo with formatting → preview → send via
  the user bot to all non-banned users at ~20 messages/sec, with a
  `Sent` / `Blocked` / `Failed` summary.

---

## Dynamic settings (`bot_settings`)

All keys are read fresh per update and per poll cycle (no restart needed to
change them via SQL or a future admin bot):

| Key | Default | Meaning |
| --- | --- | --- |
| `otp_reward_bdt` | `2.00` | Reward credited per earning OTP. |
| `min_withdraw_bdt` | `50.00` | Minimum withdrawal amount. |
| `welcome_message` | built-in HTML | Supports `{full_name}`, `{otp_reward_bdt}`, `{min_withdraw_bdt}` placeholders. |
| `otp_group_id` | `""` | When non-empty, overrides `OTP_GROUP_ID` env for group forwarding. |
| `maintenance_mode` | `false` | `true` blocks non-admin users; admins bypass. |
| `credit_on_pending` | `true` | See OTP credit semantics below. |
| `enabled_services` | `["Facebook", "WhatsApp", "Telegram"]` | JSON list; order defines `svc:{index}` callback mapping. |
| `lamix_number_source` | `cdrs` | Number sync source: `cdrs` (default) or `generated` (`/numbers?source=`); toggled from the admin Numbers & Sync screen. |
| `numbers_per_allocation` | `3` | How many numbers are assigned per request (1–10). Assignments are permanent; previous batches are never released. |
| `otp_group_url` | `""` | URL opened by the user bot's `📩 VIEW OTP` button (e.g. `https://t.me/your_otp_group`). Empty renders a callback with a "not configured" alert. |
| `range_display_labels` | `{}` | JSON object mapping raw `range_name` → custom country button label (e.g. `{"BD Robi": "🇧🇩 Bangladesh"}`). Leading flags are reused on allocated number buttons. |
| `range_service_map` | `{}` | JSON object mapping each `range_name` → one service. Unassigned ranges have `service_name = NULL` and are hidden from users. Edited per range in the admin panel. |
| `range_otp_rates` | `{}` | JSON object mapping each `range_name` → BDT reward per OTP (2 decimals). Missing/zero means strict `0.00` credit. Historical OTP logs keep the amount credited at the time. |
| `number_cooldown_seconds` | `10` | Per-user cooldown between number allocations (0–3600, `0` disables). Editable in Admin Settings. |
| `withdraws_paused` | `false` | When `true`, the User Bot blocks new withdrawal requests (checked again inside the write transaction). |
| `withdraw_methods` | bKash/Nagad/Binance enabled | JSON list of `{"name": str, "enabled": bool}`. The User Bot renders only enabled methods; the Admin Bot can add/toggle/delete them. |

Money values are stored as text, parsed to `Decimal`, quantized to 4 places
and validated; invalid values log a warning and fall back to defaults.
Database money columns use `Numeric(12, 4)`.

---

## OTP poller behaviour

- Each cycle calls `GET /api/v1/messages` with `from` / `to` UTC bounds and
  `limit=1000`. The first cycle uses the lookback window
  (`OTP_POLL_INITIAL_LOOKBACK_SECONDS`); later cycles start at
  `previous_window_end - overlap`.
- Records are processed oldest-first. Statuses other than `pending` and
  `cleared` — including `inactive`, `cli_blocked`, `cli_limit`, `range_limit`,
  `number_daily`, `number_weekly` — are ignored.
- Deduplication is enforced by the unique constraint
  `(msisdn, cli, api_time, content)` with `ON CONFLICT DO NOTHING`.
- For every **new** OTP:
  1. A formatted card is posted to the OTP group (`otp_group_id`).
  2. If the number is currently locked by a user, the user receives an HTML
     card with the OTP in `<code>` and the exact credit line:
     `💰 আপনার অ্যাকাউন্টে {reward_bdt} BDT অ্যাড করা হয়েছে!`
  3. Delivery flags are persisted (`forwarded_to_group`, `forwarded_to_user`).
- **Crediting semantics** (`credit_on_pending`):
  - `true` (default): `pending` OTPs credit immediately on first sight; the
    user card shows the pending status badge and the credit line.
  - `false`: `pending` OTPs are forwarded with a "will be credited when
    cleared" note and **no** credit. When the same record later appears as
    `cleared`, the existing row is updated, the reward is credited once, and
    the user receives a short credit notification. The group card is not
    reposted for the same OTP.
- The poll window only advances after the entire batch succeeds; a DB failure
  retries the same overlapping window and dedup prevents double credits.
- Rewards, `total_otps`, `total_earned_bdt`, and `credited_at` are updated in
  one transaction with `SELECT ... FOR UPDATE` on the user row.

---

## Lamix API behaviour & local fallback

- Auth: `Authorization: Bearer <LAMIX_API_TOKEN>` (never placed in query
  strings or logs).
- Rate limiter: per-endpoint sliding/timestamp limiter enforcing **1 request
  per second** and **40 requests per minute**, plus cooldown support.
- `429`: reads `Retry-After` (seconds or HTTP date) and `retryAfterSeconds`
  from the JSON body, waits, and retries up to a bounded number of attempts;
  on exhaustion raises `LamixRateLimitError` and the poller waits the
  server-provided retry time.
- `403 module_disabled` / `extended_api_disabled` on `/numbers` or `/ranges`
  is mapped to `LamixExtendedAPIDisabledError`. Number sync logs **one** clean
  warning, pauses for a 1-hour cooldown (automatic retry afterwards), and the
  bot keeps serving numbers already stored in the local `numbers` table.
- `401` raises `LamixAuthError`; network/JSON/payload problems map to typed
  `LamixTransportError` / `LamixInvalidResponseError` / `LamixAPIError`.
- `GET /api/v1/numbers` pagination passes `nextCursor` of a page as `after`
  of the next page and guards against repeated cursors.

### Seeding local numbers when Extended API is disabled

Synced numbers are inserted with `service_name = NULL` (shared pool visible to
every enabled service) and their Lamix `range_id`. For a local fallback, insert
rows directly; `range_id` can stay `NULL` (the bot derives a stable local range
key `n:<crc32(range_name)>`), and `service_name` can be `NULL` (all services)
or a specific enabled service name to restrict visibility:

```sql
INSERT INTO numbers (msisdn, range_name, range_id, service_name, status)
VALUES
    ('447700900123', 'UK Mobile 4477', NULL, NULL, 'available'),
    ('447700900124', 'UK Mobile 4477', NULL, 'WhatsApp', 'available')
ON CONFLICT (msisdn) DO NOTHING;
```

If the Extended API is enabled later, the sync upsert refreshes
`range_name`, `range_id`, and `status` of existing rows while preserving
`service_name` and never releasing an active `locked` row.

---

## Database schema

- `users`: `telegram_id` (BigInteger PK), `username`, `full_name`,
  `balance_bdt`, `total_otps`, `total_earned_bdt`, `is_banned`,
  `created_at`; check constraint `balance_bdt >= 0`.
- `bot_settings`: `key` PK, `value`, `updated_at`.
- `numbers`: `msisdn` unique, `range_name`, `range_id`, `service_name`,
  `status` (`available`/`locked`/`inactive`), `locked_by_user_id` FK,
  `locked_at`.
- `otp_logs`: message + extracted OTP fields, `api_status`, `user_id`,
  `reward_bdt`, `credited_at`, `forwarded_to_group`, `forwarded_to_user`;
  unique `(msisdn, cli, api_time, content)`.
- `withdraw_requests`: `user_id`, `method` (any admin-configured name),
  `account_info`, `amount_bdt > 0`, `status`
  (`pending`/`approved`/`rejected`), `created_at`, `processed_at`,
  `admin_note` (TrxID/note), `reject_reason`.
- `support_tickets`: `user_id`, message ids, `message_text`, `status`
  (`open`/`replied`), `created_at`.

---

## Tests

The test suite is fully offline: aiogram updates, Lamix HTTP responses, and
database repositories are replaced by fakes / `httpx.MockTransport`, so no
Telegram, Lamix, or PostgreSQL connection is needed.

```powershell
pip install -r requirements-dev.txt
pytest
```

Coverage areas:

- `tests/test_utils_and_formatting.py` — parsing/formatting/masking/escaping,
  OTP extraction, group/user/credit cards (exact Bangla credit line).
- `tests/test_settings_service.py` — defaults, validation, boolean/JSON/money
  parsing, `ADMIN_IDS` parsing.
- `tests/test_lamix_client.py` — headers/params, 429 retries, 403 Extended
  API detection, 401, pagination + cursor guard, malformed payloads,
  transport errors, endpoint rate limiter (1/s & 40/min cooldown).
- `tests/test_number_sync.py` — mapping, transaction, Extended API cooldown
  warning, error tolerance, local data preserved on DB failure.
- `tests/test_otp_poller.py` — sliding window/overlap, ordering, non-earning
  statuses, forwarding, credit semantics (`credit_on_pending` true/false),
  pending→cleared transition, duplicates, blocked users, backoff/429 loop.
- `tests/test_ui_and_views.py` — reply keyboard layout, all inline keyboards
  (≤ 64-byte callback data, every sub-menu has `🔙 Back`), screen builders,
  Live Traffic privacy masking, leaderboard medals/rank, withdraw/support
  cards.
- `tests/test_notifications_and_middleware.py` — admin fan-out, flood retry,
  middleware injection, ban/maintenance guards, admin bypass, bot skip.
- `tests/test_handlers.py` — callback parsing, withdraw account
  normalisation + FSM validation/atomic request flow, support user + admin
  reply flows, error handler.
- `tests/test_number_flow_and_menu.py` — service→range→number allocation,
  local fallback range keys, stale callbacks, change/release number,
  persistent menu handlers, `/start`.
- `tests/test_transactions.py` — real SQLAlchemy `AsyncSession` (in-memory
  SQLite via `aiosqlite`) regression tests reproducing handler read-then-write
  sequences (`get_available_ranges` → `request_number`, `cb_select_range`,
  `cb_change_number`, withdraw read → `create_withdraw_request`) and
  `atomic()` commit/rollback semantics.
- `tests/test_admin_bot.py` — admin middleware auth (message + callback,
  session injection/cleanup), exact menu layout and callback safety,
  dashboard live stats, forced sync / source toggle, number upload via text
  and `.txt` (duplicates/locked preservation), range stock + delete, withdraw
  approve/reject/refund/double-processing, support list/reply via user bot,
  user search/balance/ban/release, all settings updates, broadcast preview/
  pacing/errors, and cross-bot routing vs. fallback.
- `tests/test_number_batch_allocation.py` — real-SQLite batch allocation
  (`count=N`, permanent batches, partial/empty stock, service-specific
  preference).
- `tests/test_unified_runner.py` — `app.main` startup with/without
  `ADMIN_BOT_TOKEN`, invalid admin token handling, shared workers, both
  dispatchers polled with injected bot/service kwargs, cleanup, `Procfile`
  and `.env.example` checks.

---

## Phase 2 architecture notes

- The Admin Panel Bot lives in `app/admin_bot/` in this repository and runs
  inside the same Railway service/process as the User Bot (`app/main.py`),
  sharing the PostgreSQL database, service layer, Lamix rate limiter, and
  background workers. No extra Railway service, Redis, or worker process is
  required.
- Cross-bot bridge: `user_bot` handlers receive an optional `admin_bot`
  keyword from polling and pass it to shared notification helpers; withdraw
  and support alerts are sent through `admin_bot` with admin-panel callback
  buttons when available, otherwise they fall back to the user bot's Phase 1
  plain cards. Admin handlers receive `user_bot` and use it for all user
  notifications, so users receive replies, balance changes and withdraw
  updates from the bot they already started.
- Data changes performed by admin actions go through shared repository
  helpers (e.g. `withdraw_repo.process_withdraw_request`,
  `number_repo.upload_numbers`, `stats_repo.get_dashboard_stats`) using
  `atomic(session)` transactions. Forced syncs reuse the same
  `NumberSyncService` instance as the background worker, and the source is
  read from `bot_settings` on every sync.

---

## Operational notes

- FSM state is stored in aiogram `MemoryStorage`; a restart/redeploy clears
  in-progress withdraw/support/admin dialogs (no money is lost — only
  unfinished form input). Use Redis storage if multi-instance deployments are
  needed.
- Lamix rate limiting is in-process. Run a single bot worker process (the
  provided `Procfile` does this) so the poller, number sync, and 1/s / 40/min
  budgets are enforced globally.
- `app/main.py` logs warnings when `ADMIN_IDS` or `OTP_GROUP_ID` are missing
  and when `ADMIN_BOT_TOKEN` is not configured (admin bot disabled, user bot
  continues normally), so misconfiguration is visible in Railway logs.
- `app/user_bot/main.py` remains available as a Phase 1 user-bot-only
  entrypoint for debugging; production uses `python -m app.main`.
