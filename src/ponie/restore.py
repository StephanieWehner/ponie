#!/usr/bin/env python3
"""Put an archived episode back onto a Tonie, or make it a favourite.

The point of keeping the archive: an episode that rolled off the green Tonie in
March can go back on in October, or onto a Tonie you then mark pinned so nothing
ever removes it again.

    tonies_restore.py --list                     what is in the archive
    tonies_restore.py --search dinosaur          find something
    tonies_restore.py --favourite <key>          mark it, never auto-pruned
    tonies_restore.py --tonie <id> --add <key>   put it back (dry run)
    tonies_restore.py --tonie <id> --add <key> --apply

Restoring respects the register exactly as syncing does: a pinned Tonie is
refused. Change the register if you mean it.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

from . import paths
from . import register as lib
from .library import Library


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default=None,
                    help="config+data directory (default: XDG; or set TONIE_HOME)")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--search", default=None)
    ap.add_argument("--show", default=None, help="list one show only")
    ap.add_argument("--favourite", default=None, metavar="KEY")
    ap.add_argument("--unfavourite", default=None, metavar="KEY")
    ap.add_argument("--tonie", default=None, metavar="ID")
    ap.add_argument("--add", action="append", default=[], metavar="KEY")
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()
    paths.configure(args.data_dir)
    load_dotenv(paths.ENV)

    archive = Library()

    if args.favourite or args.unfavourite:
        key = args.favourite or args.unfavourite
        ep = archive.get(key)
        if not ep:
            print(f"no episode {key!r} in the archive", file=sys.stderr)
            return 1
        ep.favourite = bool(args.favourite)
        archive.save()
        print(f"{'marked' if ep.favourite else 'unmarked'} favourite: {ep.title}")
        return 0

    if args.list or args.search or args.show:
        if args.search:
            eps = archive.search(args.search)
        elif args.show:
            eps = archive.for_show(args.show)
        else:
            eps = sorted(archive.episodes.values(), key=lambda e: e.published, reverse=True)
        if not eps:
            print("nothing matching in the archive")
            return 0
        for e in eps:
            star = "*" if e.favourite else " "
            used = f"  (was on {len(e.used_on)})" if e.used_on else ""
            print(f"{star} {e.published}  {e.minutes:5.0f}m  {e.key}{used}")
            print(f"    {e.title}")
        mb = archive.disk_bytes() / 1024 / 1024
        print(f"\n{len(archive.episodes)} episodes, {mb:.0f} MB")
        return 0

    if not (args.tonie and args.add):
        ap.print_help()
        return 1

    register = lib.load_register()
    allowed = lib.writable_ids(register, unattended=False)
    entry = next((t for t in register if t.id == args.tonie), None)
    label = entry.name if entry and entry.name else args.tonie

    if args.tonie not in allowed:
        why = "it is not in tonies.toml" if entry is None else f"its mode is {entry.mode!r}"
        print(f"refusing to write to {label}: {why}.", file=sys.stderr)
        if entry and entry.note:
            print(f"note in the register: {entry.note}", file=sys.stderr)
        print("Edit the register if you really mean to.", file=sys.stderr)
        return 3

    chosen = []
    for key in args.add:
        ep = archive.get(key)
        if not ep:
            print(f"no episode {key!r} in the archive", file=sys.stderr)
            return 1
        if not ep.file.exists():
            print(f"{key}: indexed but the file is missing at {ep.path}", file=sys.stderr)
            return 1
        chosen.append(ep)

    total = sum(e.minutes for e in chosen)
    print(f"{'Adding' if args.apply else 'Would add'} to {label}:")
    for e in chosen:
        print(f"  {e.title} ({e.minutes:.0f} min)")
    print(f"  total {total:.0f} min")

    if not args.apply:
        print("\nDry run. Re-run with --apply.")
        return 0

    from tonie_api.api import TonieAPI

    try:
        api = TonieAPI(os.environ["TONIE_USER"], os.environ["TONIE_PASS"])
    except KeyError as e:
        print(f"missing {e} in .env", file=sys.stderr)
        return 2

    live = next((x for x in api.get_all_creative_tonies() if x.id == args.tonie), None)
    if live is None:
        print(f"{args.tonie} not found in your Tonie cloud", file=sys.stderr)
        return 1

    free = live.secondsRemaining / 60
    if total > free:
        print(f"\nnot enough room: needs {total:.0f} min, {free:.0f} min free.", file=sys.stderr)
        print("Sync that Tonie first, or pick fewer episodes.", file=sys.stderr)
        return 4

    # Seconds are not the only limit. A Tonie also has a chapter cap, and
    # hitting it mid-way would leave half the restore done.
    try:
        max_chapters = lib.cloud_limits(api)[0]
    except Exception:
        max_chapters = 99
    if len(live.chapters) + len(chosen) > max_chapters:
        print(
            f"\nnot enough chapter slots: {len(live.chapters)} used of "
            f"{max_chapters}, restoring {len(chosen)} more.",
            file=sys.stderr,
        )
        print("Sync that Tonie first, or pick fewer episodes.", file=sys.stderr)
        return 4

    if entry and total + live.secondsPresent / 60 > entry.max_minutes:
        print(
            f"\nnote: this takes {label} to "
            f"{(total + live.secondsPresent / 60):.0f} min, past the "
            f"{entry.max_minutes} min set in the register. The next sync will "
            "roll the oldest off to get back under it."
        )

    for e in chosen:
        lib.assert_writable(args.tonie, allowed)
        api.upload_file_to_tonie(live, e.file, e.title)
        archive.note_used(e.key, args.tonie)
    archive.save()
    print(f"\nadded {len(chosen)} to {label}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
