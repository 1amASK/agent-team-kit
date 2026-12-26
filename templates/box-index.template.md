# Box index

Agents read this index before scanning the workspace or installing a tool.
Keep it compact (under about 1,500 tokens). List durable folders and installed
command-line tools only. Leave one-off scratch folders out.

One owner updates this file when a durable tool or active folder is added,
moved, renamed, or removed, and re-checks it on a regular review.

Last verified: YYYY-MM-DD

| What an agent needs | Path | Purpose | Owner |
|---|---|---|---|
| Team rules | `./team/operating-manual.md` | Roles, routing, and standing rules | coordinator |
| Local folder and tool router | `./team/box-index.md` | This file | coordinator |
| Workspace page router | `./team/notion-index.md` | Page, database, and view IDs | librarian |
| Shared activity log | `./data/bot-activity.db` | Append-only SQLite log written via `bot_log.py` | all |
| News history | `./data/news-history.json` | Stories already reported, kept 14 days | all |
| Rule regression checks | `./evals/check_evals.py` | Validates example cases and kit hygiene | coordinator |
| Example durable folder | `./projects/<name>/` | Replace with a real durable folder | owner |
| Example installed CLI | `./tools/<name>` | Replace with a real installed tool | all |
