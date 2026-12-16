# Zara Greece back-in-stock monitor

Watches a wishlist on [Zara Greece](https://www.zara.com/gr/en/) and sends a Telegram message
when **your size** can be bought again.

## How it runs

GitHub Actions starts the monitor **on your Mac** (a "self-hosted runner"), using your repository secrets.

- Zara refuses headless Chrome and plain scripts, so this uses normal Chrome, in a minimized window.
- Checking around the clock would use up GitHub's free hosted minutes in under two days.
- Checks only happen while the Mac is on, awake, online and logged in.

Keep the repository **private**: on a public one, others could get code to run on your Mac.

## Setup (once)

1. Create an empty private repository called `zara` at <https://github.com/new>, then run:

       git push -u origin main

   If GitHub rejects the workflow files, your saved token lacks the `workflow` permission.
2. In **Settings > Secrets and variables > Actions**, add these repository secrets:
   - `TELEGRAM_BOT_TOKEN`: from @BotFather
   - `TELEGRAM_CHAT_ID`: a group's ID is negative. The bot must be a member of the group.
3. In **Settings > Actions > Runners > New self-hosted runner > macOS**, follow the commands
   in a folder outside this project. Instead of the final `./run.sh`, run:

       ./svc.sh install && ./svc.sh start

4. Add your first item (below). Telegram confirms it once it has been checked.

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
| ⚠️ Refusing / failing | A block or an outage. Retries, and is not treated as a site change |
| 🛑 Website changed | Confirmed three times. **All monitoring stops** |

After a 🛑, fix `zara_monitor/zara.py`, push, then run **Actions > Monitor > Run workflow**
with **resume** checked.

## Settings

- The interval is 300 seconds. To change it, create the Actions variable `CHECK_INTERVAL_SECONDS`
  (minimum 30). Shorter intervals make a block by Zara more likely.
- Zara's own servers may cache a page for some minutes, so very short intervals may not be faster.

## Development

    python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
    .venv/bin/python -m unittest
    .venv/bin/python main.py run --once --dry-run    # real site, no Telegram, no saved state
