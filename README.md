# Docs AI Collaborator

Comment-thread assistant for **Google Docs**: if you @mention the bot in a comment, it will use Gemini to reply to you in the comment thread. It can see the full document and all other open comment threads. It can also search the web. It will not edit the document itself.

IMPORTANT: in whatever document you're working in, you must grant Comment or Edit access to the email address you've assigned to the bot (e.g., [hello@dwarkeshpatel.com](mailto:hello@dwarkeshpatel.com))

## Requirements

- **Python 3.12+**
- **Google Cloud** project with **Drive API** and **Docs API** enabled, OAuth consent configured, and a **Desktop** OAuth client (client secret JSON).
- **HTTPS URL** for the webhook in development (e.g. [ngrok](https://ngrok.com/)).

## Install

```bash
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
```

Copy `.env.example` to `.env` and `config.example.yaml` to `config.yaml`. Only the `.example` files are tracked; `.env` and `config.yaml` are ignored.

## First-time setup

Do these **in order** (make sure you use the same venv in every terminal: `source .venv/bin/activate`).

1. **Google Cloud** — Create a new project. Enable Drive and Docs APIs. Configure the OAuth consent screen. If the app is **External** and **Testing**, add the **bot** account email address under **Test users** (see [OAuth consent](#oauth-consent-and-test-users)). Create a **Desktop** OAuth client and download the client secret JSON. If you have more questions about which account to set up as the bot, see the Bot account section below
2. **Environment** — In `.env`, set `GEMINI_API_KEY` or `GOOGLE_API_KEY`, `SERPER_API_KEY` ([serper.dev](https://serper.dev)), and `GOOGLE_OAUTH_CLIENT_SECRETS` to the client secret JSON path
3. **Config** — In `config.yaml`, set `llm.`* and `webhook.listen_port` (often `8080`; ngrok must target this port)
4. **Public URL** — Start `ngrok http <listen_port>`, copy the **HTTPS origin only** into `webhook.public_base_url` in `config.yaml` (see [ngrok](#ngrok))
5. **Authorize** — Run `docs-ai-worker --mode authorize` and sign in using the Google profile that you want the **bot** to respond from (and that you added to your Google Cloud project as a test user)
6. **Run workers** — In two new terminals (with venv), run the following: `docs-ai-worker --mode webhook` and `docs-ai-worker --mode changes-worker`
7. **Register push** — Run `docs-ai-worker --mode bootstrap-watch`. When the public base URL changes (e.g. new ngrok URL), run `docs-ai-worker --mode bootstrap-watch --force-watch-renew`.
8. **Drive** — Share docs or folders with the bot; **@mention** the bot in comments.

In the future, once you have everything configured, you can start ngrok and then run `./scripts/dev-up.sh` to start all of these processes simultaneously. You can run `./scripts/dev-down.sh` to shut everything down.

## Bot account

Use a **dedicated** Google account for the assistant, OAuth as that user, and share content with **that** account. Write as your normal user; @mention the bot in comments. Using one account for both is confusing—avoid it for day-to-day use.

Leave `bot_email` and `bot_display_name` empty in `config.yaml` unless you need overrides. After OAuth, the app caches email (`.tokens/oauth-user-email.txt`) and display name (`.tokens/oauth-user-display-name.txt`) from `userinfo.email` / `userinfo.profile` for mention detection and self-reply avoidance. If Google returns no name, display name defaults to `AI Collaborator`. If you upgraded from an older release, delete the OAuth token and authorize again for new scopes.

## Configuration


| Area          | Notes                                                                                                                                                                                     |
| ------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Gemini**    | `GEMINI_API_KEY` or `GOOGLE_API_KEY` in `.env`; `llm.model`, `llm.thinking_level`, `llm.max_output_tokens`, `llm.api_base`, optional `llm.max_search_queries` / `llm.max_grounding_hits`. |
| **Serper**    | `SERPER_API_KEY` in `.env` — Google Search grounding ([Serper API](https://serper.dev)); external links come from those results only.                                                     |
| **Google**    | OAuth: `GOOGLE_OAUTH_CLIENT_SECRETS`; optional `GOOGLE_OAUTH_TOKEN_FILE`. Service account (advanced): `GOOGLE_SERVICE_ACCOUNT_FILE` — share docs with that identity.                      |
| **Discovery** | `discovery.`* (queue, optional `monitored_folder_id` / `folder_scope`); `discovery.max_parallel_thread_jobs`, wake signal settings.                                                       |
| **Webhook**   | `webhook.public_base_url`, `webhook.path`, `webhook.channel_token` (or `DRIVE_WEBHOOK_CHANNEL_TOKEN`). Callback URL is `{webhook.public_base_url}{webhook.path}`.                         |


Optional debugging: `runtime.llm_pipeline_trace` and `runtime.llm_pipeline_trace_dir`.

### OAuth consent and test users

Rules in [Google Cloud Console → OAuth consent](https://console.cloud.google.com/apis/credentials/consent) control **who may complete OAuth for your client**, not who can edit docs or @mention the bot.

If the consent screen is **External** and the app is still **Testing**, add every account that will run OAuth—including the **bot** account—under **Audience → Test users**. Otherwise consent fails with an “app is being tested” style error. Teammates who only comment or share docs do not need to be test users unless they run this app with your client ID. Published or **Internal** apps follow Google’s rules for your publishing status.

### ngrok

Google calls the webhook over **HTTPS**. Match `webhook.listen_port` in `config.yaml`, then:

```bash
ngrok http 8080   # use your listen_port
```

From ngrok’s **Forwarding** line, copy only the `https://…` origin (no path). Set `webhook.public_base_url` or `DRIVE_WEBHOOK_PUBLIC_BASE_URL` (env wins). Do not append `webhook.path`—the app combines them when registering. After **any** URL change, run `docs-ai-worker --mode bootstrap-watch --force-watch-renew`. On the free ngrok tier the URL often changes when ngrok restarts—update config and renew the watch. Keep `docs-ai-worker --mode webhook` running so the tunnel can reach `listen_port`. ngrok’s inspector (often `http://127.0.0.1:4040`) helps debug.

## Run

Entry point: `docs-ai-worker` (from `pip install -e .`). Use the same venv in each terminal.

### Long-running processes


| Mode           | Command                                | Role                                                                                                                       |
| -------------- | -------------------------------------- | -------------------------------------------------------------------------------------------------------------------------- |
| Webhook        | `docs-ai-worker --mode webhook`        | HTTP server on `webhook.listen_host` / `listen_port` (default `0.0.0.0:8080`); Drive posts here; work is queued in SQLite. |
| Changes worker | `docs-ai-worker --mode changes-worker` | Default for `docs-ai-worker` with no `--mode`. Drains the queue (sync + replies).                                          |


### One-shot commands


| Mode            | Command                                 | When                                                                                                        |
| --------------- | --------------------------------------- | ----------------------------------------------------------------------------------------------------------- |
| Authorize       | `docs-ai-worker --mode authorize`       | Browser OAuth only; exits after saving token and bot metadata.                                              |
| Bootstrap watch | `docs-ai-worker --mode bootstrap-watch` | Register or renew the Drive push channel; use `--force-watch-renew` when `webhook.public_base_url` changes. |
| Status          | `docs-ai-worker --mode status`          | JSON snapshot of queue health; debugging only.                                                              |


## Helper scripts

Optional bash scripts in `[scripts/](scripts/)` (`chmod +x scripts/*.sh` if needed). They do not start ngrok.


| Script             | Purpose                                                                                                                          |
| ------------------ | -------------------------------------------------------------------------------------------------------------------------------- |
| `dev-first-run.sh` | Creates `.venv` if needed, `pip install -e ".[dev]"`, `authorize`, checks public base URL, runs `dev-up.sh`.                     |
| `dev-up.sh`        | Background webhook + changes worker (logs under `.state/dev-run/logs/`), `bootstrap-watch --force-watch-renew`, prints `status`. |
| `dev-down.sh`      | Stops processes started by `dev-up.sh`.                                                                                          |


The app uses **two processes** by design: an HTTP webhook and a worker share SQLite; a script can supervise them but not merge them without code changes. OAuth and ngrok stay manual by default.

## Behavior

- Context uses **unresolved** threads only.
- Replies run when the bot is @mentioned (`mentionedEmailAddresses` and email substring checks).
- Duplicate replies are reduced via SQLite state (default `.state/worker_state.sqlite3`).
- Optional “Thinking…” ack: `runtime.send_ack_reply`; style guide: `runtime.style_guide_mode` (`disabled` / `voice` / `full`); thread diagnostics: `runtime.log_thread_diagnostics`. See `config.example.yaml` for details.

## License

MIT — see [LICENSE](LICENSE).
