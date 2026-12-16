# Zara Greece back-in-stock monitor

Watches [Zara Greece](https://www.zara.com/gr/en/) and sends a Telegram message when

- an item on your wishlist can be bought again in **your size**
- a product is added to a **New** section you follow

The [dashboard](#dashboard) shows what you track and when things get restocked.

## How it runs

GitHub's servers are asked to check Zara every 5 minutes. **Your computer can be off.**

- Each run opens normal Chrome on a virtual screen, as Zara refuses headless Chrome.
- What was already seen and sent is saved on the `monitor-state` branch. Don't delete it.
- 5 minutes is GitHub's minimum, not a promise: scheduled runs often start late and some are
  skipped. Something that restocks and sells out between two checks will be missed.

## Using it with Telegram

You add items by messaging the bot, and it messages you when they are back. Setup is steps
1-4 below; after that everything happens in the chat.

| Send | What happens |
| --- | --- |
| `<link> XS` | Adds that item and colour in size XS |
| `/add <link> XS,S` | Adds it in two sizes |
| `/add 5536/027/712 M` | Adds by code (712 is the colour) |
| `/add 5536/027 M color Ecru` | Adds by code and colour name |
| `/add 5536/027 any` | Any size, in any colour |
| `/list` | Shows the wishlist, with a remove command to tap under each item |
| `/remove 5536/027/712` | Removes the item |
| `/remove 5536/027/712 M` | Removes only size M |
| `/new` | Shows the New sections, to tap on or off |
| `/new woman man` | Follows new products in those sections (`/new all` for every one) |
| `/new off woman` | Stops following one (`/new off` for every one) |
| `/help` | Shows examples |

- **Answers are not instant.** The bot reads messages each time the monitor runs. For an
  immediate answer, use **Actions > Monitor > Run workflow**.
- **It only obeys the chat in `TELEGRAM_CHAT_ID`.** In a group, every member can use it.
- **In a group, always start with a command**, as bots don't see normal group messages. If
  the group has other bots, write `/add@your_bot_username`.
- **Give this project its own bot.** Two programs reading one bot steal each other's messages.
- What you add is public, like the rest of the wishlist. Other message text is never saved.

### 1. Create the bot

1. In Telegram, open [@BotFather](https://t.me/BotFather) and send `/newbot`.
2. Choose a name, then a username ending in `bot`.
3. Copy the token it gives you. Treat it as a password: never put it in a file in this repository.

Already have a bot? Send `/token` to see its token, or `/revoke` to replace one that leaked.

### 2. Choose where the alerts arrive

- **Only you:** open your bot and press **Start**.
- **A group:** add the bot to the group, then send `/start@your_bot_username` there.
  Everyone in the group gets the alerts.

### 3. Find the chat ID

1. Right after step 2, open this in a browser, with your token in place of `<TOKEN>`:

       https://api.telegram.org/bot<TOKEN>/getUpdates

   If the result is empty, the monitor has already read your message: send a new one and
   reload right away.

2. Copy the number after `"chat":{"id":`. A group's ID is negative, so include the minus sign.

The address contains your token, so don't share it or a screenshot of it.

### 4. Give both values to GitHub

In **Settings > Secrets and variables > Actions > New repository secret**, add:

| Name | Value |
| --- | --- |
| `TELEGRAM_BOT_TOKEN` | the token from step 1 |
| `TELEGRAM_CHAT_ID` | the number from step 3 |

### 5. Check that it works

Send the bot a link and a size, like `/add <link> XS`. On the monitor's next run you
should receive a ✅ and then:

    👀 Watching HIGH NECK KNIT JUMPER for size L
    Ecru / L: out of stock
    https://www.zara.com/gr/en/-p05536027.html?v1=620348433

When that size returns, you receive this. Tap the link to buy:

    🛍️ BACK IN STOCK: HIGH NECK KNIT JUMPER
    Ecru, size L
    https://www.zara.com/gr/en/-p05536027.html?v1=620348433

Turn on notifications for that chat, and don't mute it, to get them as a push.

### If no message arrives

Open the repository's **Actions** tab, then the latest **Monitor** run, then **Check Zara**.

| The log says | What to do |
| --- | --- |
| `Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID` | A secret is missing or misnamed |
| `Unauthorized` or `Not Found` | The token is wrong or was revoked |
| `chat not found` | The chat ID is wrong, or you haven't pressed Start |
| `bot was kicked` | Add the bot to the group again |
| `upgraded to a supergroup` | The group's ID changed. Repeat steps 3 and 4 |
| `The wishlist is empty` | Nothing to send yet: add an item |

## Your wishlist

The easiest way is [Telegram](#using-it-with-telegram). There are three others.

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
- Printed codes leave out the first digit (`1110/810` is product `11110810`). The monitor
  finds it. If two products share a code, it asks you for the link.
- Links from other countries are checked on the Greek site.

## New products

Send `/new` to the bot and tap a section, or list them in `wishlist.yaml`:

```yaml
new: [woman, man]
```

Sections: `woman`, `man`, `girl`, `boy`, `babygirl`, `babyboy`, `baby`, `beauty`, `home`, `homekids`.

- When you switch a section on, what is already there is saved silently. You get a 🆕 message
  only for products that appear afterwards, with price and link.
- To watch one for a size, copy its link into `/add <link> XS`.
- Each product is announced once per section. A new colour of a product that was already
  there is not a new product, and neither is one that leaves and comes back.
- A big drop is sent as up to 3 messages per section, then a link to the rest.
- "First" means within one check of Zara publishing it on the website, plus a few minutes
  of Zara's caching. It can't see the app's early access or anything not yet published.

## Dashboard

<https://liork98.github.io/zara/> shows what you track (photo, price, every size), whether
the monitor is running, and on which days and hours restocks and new products appear.

- **Turn it on once:** Settings > Pages > Deploy from a branch > `main`, folder `/docs`.
  Without that, open `docs/index.html` in a browser: it shows the same live data.
- **Statistics start on the day the dashboard was added.** Zara publishes no restock history.
- A restock is only known to be between two checks. It counts towards a weekday if those
  were at most 3 hours apart, and towards an hour if at most 1 hour. Times are Athens time.
- Restocks are learned from the products you track, in all their sizes, so they describe
  those products and not all of Zara.
- It's public, like the repository. GitHub can delay its data by about 5 minutes.

## Planning an order under the tax-free limit

The dashboard's **Plan your next order** adds up what you want to buy against Israel's
exemption of $75 of goods, without shipping and without Greek VAT:

    highest total with VAT, in € = $75 × 1.24 ÷ (dollars per euro × 1.01)

- 1.24 removes the 24% Greek VAT. 1.01 is a margin for the exchange rate, which is fixed
  only when the parcel clears customs. Your own cap (€84 by default) applies if it is lower.
- The rate comes from the European Central Bank. Without a current rate it doesn't show green.
- Tracked products follow Zara's current price for the chosen size. Others are typed in.
- All values can be changed under **Limit settings**. The plan is saved only in that browser,
  so it isn't public and doesn't sync between your phone and computer.
- The VAT only comes off if the value declared to customs excludes it. It isn't tax advice.

## Messages

| Message | Meaning |
| --- | --- |
| 👀 Watching | The item was found. Shows its current stock |
| 🛍️ BACK IN STOCK | Your size became available. Sent once per restock |
| 🛍️ Available now | It was already available when you added it |
| ⚠️ Can't find | Not on Zara Greece, or not in that colour. Keeps looking |
| ⚠️ Refusing / failing | Six checks in a row hit a block or an outage. Keeps retrying, less often if blocked |
| ⚠️ Run failed | The workflow broke. Sent once per series of failures. The link opens its log |
| 🆕 New in | Products appeared in a section you follow |
| 🛑 New pages changed | Only new-product alerts stop. The wishlist continues |
| 🛑 Website changed | Confirmed three times. **All monitoring stops** |

After a 🛑, fix `zara_monitor/zara.py`, push, then run **Actions > Monitor > Run workflow**
with **resume** checked.

## Settings

The schedule is the `cron` line in `.github/workflows/monitor.yml` (5 minutes is the minimum).
To check more often on your own computer instead:

    export TELEGRAM_BOT_TOKEN=... TELEGRAM_CHAT_ID=...
    .venv/bin/python main.py run --interval 120

## Because this repository is public

- Anyone can read the code, the wishlist, the alert history and the Actions logs. The two
  secrets stay hidden. Only people with write access can change the wishlist.
- **Never attach a self-hosted runner**: strangers could run code on that computer.
- GitHub turns off schedules in public repositories after 60 days without activity. If alerts
  go quiet, open **Actions > Monitor** and click **Enable workflow**.
- GitHub's [Actions terms](https://docs.github.com/en/site-policy/github-terms/github-terms-for-additional-products-and-features#actions)
  are written for building and testing software and forbid disproportionate load, so GitHub
  could restrict a monitor like this. That is why each check is a short run and not an endless job.
- If you make it private again, change the cron to hourly (`17 * * * *`), or the free
  minutes will run out within days.

## Development

    python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
    .venv/bin/python -m unittest
    node --test tests/budget.test.js    # the order planner's arithmetic
    .venv/bin/python main.py run --once --dry-run    # real site, no Telegram, no saved state
