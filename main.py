import argparse
import os
import signal
import sys
import time
from pathlib import Path

from zara_monitor import wishlist
from zara_monitor.browser import Browser
from zara_monitor.monitor import Monitor, notify_once
from zara_monitor.state import State
from zara_monitor.telegram import Console, Telegram

ROOT = Path(__file__).resolve().parent
MIN_INTERVAL = 30
FAIL_AGAIN_AFTER = 24 * 3600


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Zara Greece back-in-stock monitor")
    parser.add_argument("--wishlist", default=ROOT / "wishlist.yaml")
    commands = parser.add_subparsers(dest="command", required=True)

    add = commands.add_parser("add", help="add an item to the wishlist")
    add.add_argument("item", help="Zara link, or a code like 5536/027/712")
    add.add_argument("--size", required=True, help="XS, or XS,S, or any")
    add.add_argument("--color", default="", help="colour number or English name")

    remove = commands.add_parser("remove", help="remove an item, or some of its sizes")
    remove.add_argument("item")
    remove.add_argument("--size", default="")
    remove.add_argument("--color", default="")

    commands.add_parser("list", help="show the wishlist")

    run = commands.add_parser("run", help="start monitoring")
    run.add_argument("--interval", type=int, default=300, help="seconds between checks")
    run.add_argument("--duration", type=int, help="stop after this many seconds")
    run.add_argument("--once", action="store_true")
    run.add_argument("--resume", action="store_true", help="resume after a site-change stop")
    run.add_argument("--dry-run", action="store_true", help="print alerts and save no state")

    args = parser.parse_args(argv)
    if args.command == "run" and args.interval < MIN_INTERVAL:
        parser.error(f"--interval must be at least {MIN_INTERVAL} seconds")
    return args


def run_monitor(args):
    if args.dry_run:
        notifier, state = Console(), State()
    else:
        token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
        chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
        if not token or not chat_id:
            sys.exit("Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID (or use --dry-run).")
        notifier = Telegram(token, chat_id)
        state = State(Path.home() / ".zara-monitor" / "state.json")

    if args.resume:
        state.data["halted"] = None
        state.save()

    try:
        items, problems = wishlist.load(args.wishlist)
    except wishlist.WishlistError as error:
        notify_once(notifier, state, "wishlist", f"⚠️ The monitor can't read the wishlist.\n{error}")
        print(f"::error::{' '.join(str(error).split())}")
        report_delivery(notifier, state)
        return

    browser = Browser()
    monitor = Monitor(items, browser, notifier, state)
    if problems:
        monitor.notice("wishlist", "⚠️ Skipping invalid wishlist entries:\n" + "\n".join(problems))
    else:
        monitor.clear_notice("wishlist")
    if not items:
        print("The wishlist is empty, so there is nothing to monitor.")
        report_delivery(notifier, state)
        return

    # Let a stop signal reach the finally below, so Chrome doesn't stay open
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    try:
        monitor.run(args.interval, args.duration, args.once)
    except KeyboardInterrupt:
        print("Stopped.")
    finally:
        browser.close()
    if args.once:
        report_delivery(notifier, state)


def report_delivery(notifier, state):
    """Fail the workflow when Telegram is down, so GitHub emails you, but only once a day."""
    if not notifier.failed:
        if notifier.delivered and state.data.pop("telegram_failed_at", None):
            state.save()
        return
    message = "A Telegram message could not be delivered. Check both secrets."
    if time.time() - state.data.get("telegram_failed_at", 0) < FAIL_AGAIN_AFTER:
        print(f"::warning::{message}")
        return
    state.data["telegram_failed_at"] = time.time()
    state.save()
    sys.exit(message)


def main(argv=None):
    args = parse_args(argv)
    try:
        if args.command == "run":
            return run_monitor(args)
        if args.command == "add":
            wishlist.add(args.wishlist, args.item, args.size, args.color)
        elif args.command == "remove":
            wishlist.remove(args.wishlist, args.item, args.size, args.color)
        items, problems = wishlist.load(args.wishlist)
        for item in items:
            color = f"  color={item.color}" if item.color else ""
            print(f"{', '.join(item.sizes):10} {item.url}{color}")
        for problem in problems:
            print(problem)
        if not items:
            print("The wishlist is empty.")
    except wishlist.WishlistError as error:
        sys.exit(f"Error: {error}")


if __name__ == "__main__":
    main()
