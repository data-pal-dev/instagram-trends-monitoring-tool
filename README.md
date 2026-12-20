# 📈Instagram Trends Monitoring Tool 📈

# What is this

An agent skill that checks public Instagram hashtags in bulk with the [Datapal API](https://datapal.dev),  pulls the top reels for each hashtag and prints a short daily brief:

- **No signals**:  nothing stands out today
- **Maybe signals**:  one or more hashtags are worth a look
- **Clear signal**: one or more hashtags clearly stand out

---

# The promt you give the agent

```text
monitor these instagram hashtags:
#memecoin
#memecoins
#crypto
#cryptotrading
#cryptoreels
#altcoins
#solana
#pumpfun
#fourmeme
#dexscreener
#dogecoin
#pepe
#bonk
#popcat
#fartcoin
```

That's all you say. The agent runs `scripts/instatrends.py track`, which makes one batched API call and prints today's brief.

# The daily report:

******************************************************************************************************************

## 1. Clear signal Hashtags:

- **#pepe** — total engagement 4,816,956 (12.6× the typical other hashtag, 381,498); 0 of 12 top reels posted in the last 48 hours.
  - Top reel: [@podcastresenhaesportiva · ☠️ PEPE: O ZAGUE…](https://www.instagram.com/reel/DaYLa3xxwFL/) — 3,608,383 engagement
- **#bonk** — total engagement 2,164,888 (5.7× the typical other hashtag, 381,498); 1 of 12 top reels posted in the last 48 hours.
  - Top reel: [@bonk_and_zuzu · Talking 😅😅😅🤣🤣🤣 #dreaminacp…](https://www.instagram.com/reel/DgDPIZHv48I/) — 1,297,286 engagement
- **#cryptotrading** — total engagement 2,117,050 (5.5× the typical other hashtag, 381,498); 0 of 12 top reels posted in the last 48 hours.
  - Top reel: [@wellcatsol · Well well well… 🐱 The cat has…](https://www.instagram.com/reel/DhGKRg5ToxX/) — 644,725 engagement
- **#popcat** — total engagement 2,042,397 (5.4× the typical other hashtag, 381,498); 0 of 12 top reels posted in the last 48 hours.
  - Top reel: [@haebokka_ · 유튜브에서 100만뷰 찍었던 3D펜으로 팝캣 만들기 릴…](https://www.instagram.com/reel/Cs9o3CXAreC/) — 683,367 engagement

## 2. 'Maybe signals' Hashtags:

- **#crypto** — total engagement 875,720 (2.3× the typical other hashtag, 381,498); 0 of 12 top reels posted in the last 48 hours.
  - Top reel: [@thomas_grind1 · POV: You found a time mach…](https://www.instagram.com/reel/DdZaqePMzKl/) — 264,118 engagement

## 3. All hashtags:

| Hashtag | Signal | Reels | Total engagement | Top reel | Top reel engagement |
|---|---|---:|---:|---|---:|
| [#pepe](https://www.instagram.com/explore/tags/pepe/) | Clear signal | 12 | 4,816,956 | [@podcastresenhaesportiva · ☠️ PEPE: O ZAGUE…](https://www.instagram.com/reel/DaYLa3xxwFL/) | 3,608,383 |
| [#bonk](https://www.instagram.com/explore/tags/bonk/) | Clear signal | 12 | 2,164,888 | [@bonk_and_zuzu · Talking 😅😅😅🤣🤣🤣 #dreaminacp…](https://www.instagram.com/reel/DgDPIZHv48I/) | 1,297,286 |
| [#cryptotrading](https://www.instagram.com/explore/tags/cryptotrading/) | Clear signal | 12 | 2,117,050 | [@wellcatsol · Well well well… 🐱 The cat has…](https://www.instagram.com/reel/DhGKRg5ToxX/) | 644,725 |
| [#popcat](https://www.instagram.com/explore/tags/popcat/) | Clear signal | 12 | 2,042,397 | [@haebokka_ · 유튜브에서 100만뷰 찍었던 3D펜으로 팝캣 만들기 릴…](https://www.instagram.com/reel/Cs9o3CXAreC/) | 683,367 |
| [#crypto](https://www.instagram.com/explore/tags/crypto/) | Maybe signals | 12 | 875,720 | [@thomas_grind1 · POV: You found a time mach…](https://www.instagram.com/reel/DdZaqePMzKl/) | 264,118 |
| [#memecoin](https://www.instagram.com/explore/tags/memecoin/) | No signals | 12 | 645,765 | [@nftworld · Back in November 2024, a 13-yea…](https://www.instagram.com/reel/DH5sWEuRAbE/) | 198,721 |
| [#memecoins](https://www.instagram.com/explore/tags/memecoins/) | No signals | 12 | 561,227 | [@nftworld · Back in November 2024, a 13-yea…](https://www.instagram.com/reel/DH5sWEuRAbE/) | 198,721 |
| [#pumpfun](https://www.instagram.com/explore/tags/pumpfun/) | No signals | 12 | 381,498 | [@nftworld · Back in November 2024, a 13-yea…](https://www.instagram.com/reel/DH5sWEuRAbE/) | 198,721 |
| [#dogecoin](https://www.instagram.com/explore/tags/dogecoin/) | No signals | 12 | 149,645 | [@gpstephan · How The DogeCoin Millionaire (…](https://www.instagram.com/reel/DNoQdEcSUu4/) | 53,017 |
| [#fartcoin](https://www.instagram.com/explore/tags/fartcoin/) | No signals | 12 | 114,574 | [@mr_leveragex · Buy or Skip 🤔](https://www.instagram.com/reel/DSP0jiQk608/) | 64,364 |
| [#altcoins](https://www.instagram.com/explore/tags/altcoins/) | No signals | 12 | 91,909 | [@jessetrutkowski · Why I'm watching Anthrop…](https://www.instagram.com/reel/DgnXBa_SwV7/) | 45,427 |
| [#solana](https://www.instagram.com/explore/tags/solana/) | No signals | 12 | 55,949 | [@nikomercuris · This is just my read on it,…](https://www.instagram.com/reel/DesBKXeJtEb/) | 32,579 |
| [#dexscreener](https://www.instagram.com/explore/tags/dexscreener/) | No signals | 12 | 38,075 | [@salehlfarhan · عطى الـAI ٥٠ دولار وقال له:…](https://www.instagram.com/reel/Dd_7UYQz2kG/) | 7,840 |
| [#fourmeme](https://www.instagram.com/explore/tags/fourmeme/) | No signals | 12 | 664 | [@four.meme_kr · 업그레이드 버튼 눌렀더니… 👀💚 10% → 40%…](https://www.instagram.com/reel/DgEoaZhhao7/) | 163 |
| [#cryptoreels](https://www.instagram.com/explore/tags/cryptoreels/) | No signals | 0 | 0 | no reels | — |

Captured from a live Datapal API run on 2026-12-20 — full file: [`examples/sample-reports/daily-brief.md`](examples/sample-reports/daily-brief.md):

**Instagram Daily Brief — 2026-12-20**

Engagement = likes + comments + shares. Each hashtag's top 12 reels are ranked by engagement. A hashtag gets 2 points when its total engagement is at least 2.5× the typical other hashtag (1 point at 1.75×) and 1 point when at least half of its top reels were posted in the last 48 hours. 2+ points = Clear signal; 1 point = Maybe signals; 0 = No signals.

### How the status is picked (in plain words)

For each hashtag, the tool looks at its top 12 reels ranked by engagement (likes + comments + shares) and gives points:

- **2 points** if its total engagement is at least 2.5× the typical other hashtag (the median of the rest of the list)
- **1 point** if it is at least 1.75×
- **1 point** if at least half of its top reels were posted in the last 48 hours

Then, for each hashtag:

- 2+ points = **Clear signal**
- 1 point = **Maybe signals**
- 0 points = **No signals**

## The call behind it

For the whole list, the tracker makes **one batched** `POST`:

### `POST /v1/instagram/hashtags/reels`

```http
POST https://api.datapal.dev/v1/instagram/hashtags/reels
Authorization: Bearer $DATAPAL_API_KEY
Content-Type: application/json

[
  {"hashtag": "memecoin"},
  {"hashtag": "memecoins"},
  {"hashtag": "crypto"},
  {"hashtag": "cryptotrading"},
  {"hashtag": "cryptoreels"},
  {"hashtag": "altcoins"},
  {"hashtag": "solana"},
  {"hashtag": "pumpfun"},
  {"hashtag": "fourmeme"},
  {"hashtag": "dexscreener"}
    ......
]
```

Returns one item per input:

```json
{
  "status": "completed",
  "batch_id": "…",
  "items": [
    {
      "input": {"hashtag": "memecoin"},
      "data": {
        "reels": [{"position":0},{"position":1},{"position":2},{"position":3},{"position":4},{"position":5},{"position":6}]
      }
    },
    {
      "input": {"hashtag": "memecoins"},
      "data": {
        "reels": [{"position":0},{"position":1},{"position":2},{"position":3},{"position":4},{"position":5},{"position":6}]
      }
    },
    {
      "input": {"hashtag": "crypto"},
      "data": {
        "reels": [{"position":0},{"position":1},{"position":2},{"position":3},{"position":4},{"position":5},{"position":6}]
      }
    },
    {
      "input": {"hashtag": "cryptotrading"},
      "data": {
        "reels": [{"position":0},{"position":1},{"position":2},{"position":3},{"position":4},{"position":5},{"position":6}]
      }
    }
    ......
  ]
}
```

Hashtags are sent in batches of up to 25.

## Setup

```bash
export DATAPAL_API_KEY=...   # create one at https://datapal.dev/dashboard/keys

python3 scripts/instatrends.py track \
  examples/hashtags.txt
```

- Python 3.9+ only, no `pip install`.
- Accepts `tag`, `#tag`, Instagram hashtag URLs (`https://www.instagram.com/explore/tags/<tag>/`), a list file (see [`examples/hashtags.txt`](examples/hashtags.txt)), or `-` for stdin.
- Nothing is saved to disk. The brief is printed to stdout.
- `--dry-run` previews the hashtags and the batch call without a key or network.
- `--api-url` or `DATAPAL_API_URL` overrides the API base URL (default `https://api.datapal.dev`).
- The API key is read from `DATAPAL_API_KEY` only and is never printed to output or error messages.
- Hashtags are matched as letters, numbers and underscores (`#memecoin` or `memecoin`), and duplicates are dropped.

## Using it as a skill

Copy this folder into your agent's skills directory so it can load [`SKILL.md`](SKILL.md). The skill tells the agent how to parse the prompt, run the tracker, and summarize the daily brief.

## Files

- [`SKILL.md`](SKILL.md) — agent instructions
- [`scripts/instatrends.py`](scripts/instatrends.py) — tracker and brief renderer
- [`examples/hashtags.txt`](examples/hashtags.txt) — the 15 hashtags
- [`examples/prompt-15-hashtags.txt`](examples/prompt-15-hashtags.txt) — the prompt above
- [`examples/sample-reports/daily-brief.md`](examples/sample-reports/daily-brief.md) — captured live brief
- [`tests/test_instatrends.py`](tests/test_instatrends.py) — offline tests (`python3 -m unittest discover -s tests`)

## Contributing 🎯

Contributions are welcome: bug reports, ideas and pull requests.

1. Open an issue first for anything bigger than a small fix, so we can agree on the approach.
2. Fork the repo and create a branch from `main`.
3. Keep it dependency-free (Python 3.9+ standard library only).
4. Add or update tests in [`tests/test_instatrends.py`](tests/test_instatrends.py) and make sure they pass offline:
   ```bash
          python3 -m unittest discover -s tests
   ```
5. Open a pull request describing what changed and why.
