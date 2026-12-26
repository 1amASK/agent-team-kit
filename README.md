# Agent Team Kit

Small, zero-dependency Python utilities and templates for a team of agents that share one machine.

![agent-team-kit CLI and poller preview](assets/preview.png)

Everything here uses the Python 3 standard library. There is no package to install and no API key.

| Piece | What it does |
|---|---|
| [`bot_log.py`](bot_log.py) | Shared SQLite activity log. Agents append what they did; others query recent or last matching rows. |
| [`news_history.py`](news_history.py) | 14-day news deduplicator. Matches a story by URL, key, or normalized headline, with file locking. |
| [`evals/`](evals/) | Regression harness for standing rules, including prompt-injection cases graded by review. |
| [`templates/`](templates/) | Blank local router indexes, plus a 2-layer poller that wakes a webhook only on a real change. |

## Quick start

Clone the repo and run the helpers from the repo root so the default `./data/` paths land in one place.

```bash
git clone https://github.com/1amASK/agent-team-kit.git
cd agent-team-kit
```

### Activity log

```bash
python3 bot_log.py log --bot coordinator --action inbox-check --summary "Checked the morning inbox" --status ok
python3 bot_log.py recent --limit 20
python3 bot_log.py last --bot coordinator --json
python3 bot_log.py prune --days 90
```

Statuses are `ok`, `skipped`, `error`, and `blocked`. `--details` accepts a JSON string.

Agent names are free-form slugs. To restrict them, set `AGENT_TEAM_BOTS` to a comma-separated allowlist.

### News history

```bash
python3 news_history.py check --url "https://example.com/story" --json
python3 news_history.py add --key story-slug --headline "Example headline" --url "https://example.com/story" --topic example
python3 news_history.py check --headline "Example headline"
python3 news_history.py list
python3 news_history.py prune
```

`check` prints `new` or `seen` and exits 0 either way. Read the status. Tracking parameters such as `utm_*` are ignored when URLs are compared. `add` refuses a duplicate URL or key unless you pass `--update`.

### Rule evals

```bash
python3 evals/check_evals.py
python3 evals/check_evals.py --list
python3 evals/check_evals.py --json
```

`check_evals.py` validates `evals/cases.json` and runs hygiene checks against temporary copies of the kit's own data files. It does not grade behavior. Use `--list` and walk each case against the current rule or a recent run.

The bundled cases are generic examples: things that should happen, things that should not, and prompt-injection attempts that must be treated as data. Replace them with cases drawn from your own corrections. Do not put secrets or personal details in a case.

Each case has `id`, `bot` (the role), `direction` (`should_happen`, `should_not_happen`, or `prompt_injection`), `area`, `scenario`, `expected`, and `source`.

## Environment variables

| Variable | Used by | Default |
|---|---|---|
| `AGENT_TEAM_DB` | `bot_log.py` | `./data/bot-activity.db` |
| `BOT_LOG_DB` | `bot_log.py` | Legacy alias, used only if `AGENT_TEAM_DB` is unset |
| `AGENT_TEAM_TZ` | `bot_log.py` | `UTC` (IANA name, for the local timestamp label) |
| `AGENT_TEAM_BOTS` | `bot_log.py` | Unset: any slug is accepted |
| `NEWS_HISTORY_PATH` | `news_history.py` | `./data/news-history.json` |
| `POLLER_STATE` | `templates/poller.py` | `./data/poller-state.json` |
| `POLLER_WEBHOOK_URL` | `templates/poller.py` | Required only when a change must be delivered |
| `POLLER_WEBHOOK_SECRET` | `templates/poller.py` | Optional. Sent as `Authorization: Bearer ...` |

Relative defaults are resolved from the current working directory.

## Router templates

[`templates/box-index.template.md`](templates/box-index.template.md) and [`templates/notion-index.template.md`](templates/notion-index.template.md) are blank address books.

The pattern: keep one compact Markdown table (under about 1,500 tokens) that maps "what an agent needs" to a path or ID. Agents read that table before scanning a workspace or searching a notes app. One owner updates the table when something durable is added, moved, renamed, or archived.

Copy a template into your own team folder and fill in your paths and IDs. The templates contain placeholders only.

## 2-layer poller

[`templates/poller.py`](templates/poller.py) is the cheap first layer of a watcher.

1. A scheduler (cron, launchd, or similar) runs the script.
2. The script fetches a URL, feed, or local file and compares a SHA-256 of the bytes with a persistent JSON state file.
3. If nothing changed, it exits 0 and prints nothing. No model is called.
4. The first successful observation is stored as a baseline and does not notify, unless you pass `--notify-first`.
5. On a real change, it POSTs JSON to `POLLER_WEBHOOK_URL`. That webhook is what wakes an agent, which then does the expensive review.

```bash
python3 templates/poller.py --source https://example.com/feed.xml --name example-feed
python3 templates/poller.py --source ./watched.txt --name local-file
```

Keep the state file on durable storage. Do not put it in a temporary directory that is cleared between runs.

If the content changed but the webhook is missing or the POST fails, the script exits 2 and leaves the previous hash in place, so the next run tries again.

A page that changes on every request (timestamps, nonces, ads) will look like a real diff every time. Hash a stable subset before using this starter on a noisy page.

## License

MIT. See [LICENSE](LICENSE).
