---
name: instagram-trends-monitoring-tool
description: >-
  Check Instagram hashtags in bulk with the Datapal API. Each run prints a
  short daily brief with one plain status (No signals, Maybe signals or Clear
  signal), based on the total engagement on every hashtag's top 12 reels and
  how many of those reels were posted in the last 48 hours. Use when the user
  asks to monitor, check or get daily updates on public Instagram hashtags or
  Reels trends.
---

# Instagram Trends Monitoring Tool

Give the agent Instagram hashtags. Each run pulls the top reels for each hashtag and prints a short daily brief with one plain status:

- **No signals** — nothing stands out today
- **Maybe signals** — one or more hashtags are worth a look
- **Clear signal** — one or more hashtags clearly stand out

Python 3.9+ standard library only. No HTML scraping; it uses the Datapal API. The tool is stateless: it writes no files and keeps no history.

## Setup

- `DATAPAL_API_KEY` must be exported in the shell. If it is missing, ask the user to export it (create one at https://datapal.dev/dashboard/keys). Never ask for the key in chat, and never print or log it.
- `DATAPAL_API_URL` overrides the API base URL (default `https://api.datapal.dev`).

## Workflow

1. **Parse the hashtags** from the user's message. Keep their order. Accept `tag`, `#tag`, Instagram hashtag URLs (`https://www.instagram.com/explore/tags/<tag>/`), or a list file. Strip prose and punctuation; [`examples/hashtags.txt`](examples/hashtags.txt) holds the 15-hashtag demo list.
2. **Run the tracker** with `$SKILL_DIR` set to this skill's folder:
   ```bash
   python3 "$SKILL_DIR/scripts/instatrends.py" track #memecoin #memecoins #crypto ... 
   ```
   Or pass a list file: `python3 "$SKILL_DIR/scripts/instatrends.py" track examples/hashtags.txt`.
   Use `--dry-run` to preview the hashtags and the batch call without a key or network.
3. **Read stdout and reply briefly**:
   - Start with the overall status: **No signals**, **Maybe signals** or **Clear signal**.
   - For Clear signal and Maybe signals, mention those hashtags, their total engagement and their top reel.
   - Mention any hashtags that failed (`error (not_found)`) or returned `no reels`.
   - Do not paste the whole raw output.
4. **Daily use:** run the same command whenever the user wants a fresh brief. The script does not schedule itself; offer a daily reminder, cron entry, or GitHub Actions workflow if the user wants automation.

## What it calls

One batched call to the Datapal API for the whole list:

1. `POST /v1/instagram/hashtags/reels` with `[{"hashtag": "memecoin", "pages": 1}, ...]` — reels per hashtag

Hashtags are sent in batches of up to 25. If a batch is still running, it polls `GET /v1/batches/{batch_id}`. It never re-sends a POST.

## How signals work (plain words)

For each hashtag, the top 12 reels are ranked by engagement = likes + comments + shares. Points are simple:

- 2 points if total engagement is at least 2.5× the typical other hashtag (the median of the rest of the list)
- 1 point if it is at least 1.75×
- 1 point if at least half of its top reels were posted in the last 48 hours

Then 2+ points = **Clear signal**, 1 point = **Maybe signals**, 0 points = **No signals**. The brief shows the strongest status on the list.

## The brief

- **Status line** — overall status plus a one-line summary.
- **Clear signal** — hashtags that clearly stand out (or `None today.`).
- **Maybe signals** — hashtags worth a look (or `None today.`).
- **All hashtags** — table: `Hashtag | Signal | Reels | Total engagement | Top reel | Top reel engagement`.
- **Failures** — any hashtags the API could not find (`error (not_found)`), at the end.

The brief is printed to stdout. No files are written.

## Errors

| Symptom | What to do |
|---|---|
| Missing `DATAPAL_API_KEY` (exit 2) | Ask the user to export it in their shell. Never ask for the key in chat. |
| `unauthorized` (exit 1) | Key is invalid for that API URL. Ask the user to check it. Do not retry automatically. |
| `rate_limited`, `insufficient_credits`, `service_unavailable`, `request_failed` (exit 1) | Top-level API failure; no brief was printed. Retry later or check plan/credits. |
| Network error or `poll_timeout` (exit 1) | Check connectivity and retry later. On `poll_timeout`, do NOT re-POST the batch; poll `GET /v1/batches/{batch_id}` instead. |
| Hashtag shows `error (not_found)` | No reels at the API for that hashtag. Other hashtags still appear; confirm the tag with the user and update the list. |
| `no hashtags were tracked` or `no reels were returned` (exit 1) | The brief is still printed but nothing was usable. Check the tag names or retry later. |
| Invalid hashtag or missing list file (exit 2) | Fix the listed input; check stderr. |

## Files

- `scripts/instatrends.py` — the tracker and brief renderer.
- `examples/hashtags.txt`, `examples/prompt-15-hashtags.txt` — 15-hashtag demo list and prompt.
- `examples/sample-reports/daily-brief.md` — captured live brief.
- `README.md` — prompt, example brief and the API call.
- `tests/test_instatrends.py` — offline tests (`python3 -m unittest discover -s tests`).
