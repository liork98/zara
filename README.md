# Zara Greece back-in-stock monitor

Watches a wishlist on [Zara Greece](https://www.zara.com/gr/en/) and sends a Telegram message
when **your size** can be bought again.

## How it runs

GitHub's servers check Zara every hour. **Your computer can be off.**

- Each run opens normal Chrome on a virtual screen, as Zara refuses headless Chrome.
- What was already seen and sent is saved on the `monitor-state` branch. Don't delete it.
- GitHub can start scheduled runs late, and occasionally skips one under heavy load.
- Something that restocks and sells out between two checks will be missed.

## Setup (once)

1. In **Settings > Secrets and variables > Actions**, add these repository secrets:
   - `TELEGRAM_BOT_TOKEN`: from @BotFather
   - `TELEGRAM_CHAT_ID`: a group's ID is negative. The bot must be a member of the group.
2. Add your first item (below). Telegram confirms it once it has been checked.

## Your wishlist

**On GitHub (works from a phone browser):** Actions > Wishlist > Run workflow.

| Field | Example |
| --- | --- |
| action | `add` or `remove` |
| item | a link, or `5536/027`, or `5536/027/712` (712 is the colour) |
| size | `XS`, or `XS,S`, or `any`. Leave empty on remove to remove every size |
| color | optional: `712` or `Ecru` (English name) |

**Or edit `wishlist.yaml`** on GitHub:

```yaml
items:
  - item: https://www.zara.com/gr/en/zip-up-knit-jumper-p05536027.html?v1=620348433
    sizes: [XS, S]
  - item: 5536/010/717
    sizes: [M]
```

**Or from the terminal**, then commit and push:

    .venv/bin/python main.py add "5536/027/712" --size XS
    .venv/bin/python main.py remove "5536/027/712"
    .venv/bin/python main.py list

Good to know:

- Sizes match exactly: `XS` never matches `S` or `XXS`. Others look like `38`, `6-7 years`
  or `ONE SIZE ONLY`.
- A link with `?v1=` watches that exact colour. A code without a colour watches all colours.
  Prefer links: Zara sometimes uses one code for two styles.
- Links from other countries are checked on the Greek site.

## Messages

| Message | Meaning |
| --- | --- |
| 👀 Watching | The item was found. Shows its current stock |
| 🛍️ BACK IN STOCK | Your size became available. Sent once per restock |
| 🛍️ Available now | It was already available when you added it |
| ⚠️ Can't find | Not on Zara Greece, or not in that colour. Keeps looking |
| ⚠️ Refusing / failing | Three checks in a row hit a block or an outage. Keeps retrying |
| ⚠️ Run failed | The workflow broke. The link opens its log |
| 🛑 Website changed | Confirmed three times. **All monitoring stops** |

After a 🛑, fix `zara_monitor/zara.py`, push, then run **Actions > Monitor > Run workflow**
with **resume** checked.

## Settings

The schedule is the `cron` line in `.github/workflows/monitor.yml`. A private repository gets
2,000 free minutes a month, shared with your other private repositories, and every run is
rounded up to whole minutes:

| Check every | Up to about 4 items | Up to about 14 items |
| --- | --- | --- |
| 60 minutes (default) | 750 min/month | 1,500 min/month |
| 30 minutes | 1,500 min/month | 3,000 (over the limit) |
| 15 minutes | 3,000 (over the limit) | 6,000 (over the limit) |

To check every few minutes on your own computer instead:

    export TELEGRAM_BOT_TOKEN=... TELEGRAM_CHAT_ID=...
    .venv/bin/python main.py run --interval 120

## Development

    python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
    .venv/bin/python -m unittest
    .venv/bin/python main.py run --once --dry-run    # real site, no Telegram, no saved state
