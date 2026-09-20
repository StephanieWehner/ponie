#!/usr/bin/env python3
"""Read every Creative Tonie and record what is on it. Read only.

Writes a human-readable overview to digest/tonies-current.md and a dated
machine-readable snapshot to digest/tonies-snapshot-<date>.json.

The snapshot matters. The Tonie cloud offers no undo and keeps no history, so
this file is the only record of what a Tonie held before it changed. For pinned
Tonies carrying audio you recorded yourself it is the only record that will
ever exist.

Run it before filling in tonies.toml, since that is where the ids come
from. `ponie sync --apply` writes its own snapshot before it touches
anything, so a sync is always preceded by one.
"""

from __future__ import annotations

import os
import sys
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

from . import paths
from . import register as lib


def fetch():
    try:
        from tonie_api.api import TonieAPI
    except ImportError:
        print("tonie-api not installed", file=sys.stderr)
        raise SystemExit(2)
    try:
        user, pwd = os.environ["TONIE_USER"], os.environ["TONIE_PASS"]
    except KeyError as e:
        print(f"missing {e} in .env", file=sys.stderr)
        raise SystemExit(2)
    return TonieAPI(user, pwd).get_all_creative_tonies()


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default=None,
                    help="config+data directory (default: XDG; or set TONIE_HOME)")
    args = ap.parse_args()
    paths.configure(args.data_dir)
    load_dotenv(paths.ENV)

    tonies = fetch()
    register = {t.id: t for t in lib.load_register()}
    now = datetime.now()

    paths.DIGEST_DIR.mkdir(parents=True, exist_ok=True)

    snap_path = lib.write_snapshot(tonies, paths.DIGEST_DIR)

    lines = [
        "# Creative Tonies, right now",
        f"_read {now:%Y-%m-%d %H:%M}. Snapshot: `{snap_path.name}`_",
        "",
    ]

    unregistered = []
    for t in tonies:
        entry = register.get(t.id)
        if entry is None:
            mode, note = "NOT IN REGISTER", "treated as pinned until you say otherwise"
            unregistered.append(t)
        else:
            mode, note = entry.mode, entry.note
        mins = int(t.secondsPresent // 60)
        free = int(t.secondsRemaining // 60)
        lines += [
            f"## {t.name}",
            f"- id: `{t.id}`",
            f"- mode: **{mode}**" + (f" - {note}" if note else ""),
            f"- holds: {t.chaptersPresent} chapters, {mins} min ({free} min free)",
            f"- last changed: {t.lastUpdate:%Y-%m-%d} " if t.lastUpdate else "- last changed: unknown",
            "",
        ]
        if t.chapters:
            lines.append("| # | title | min |")
            lines.append("|---|---|---|")
            for i, c in enumerate(t.chapters, 1):
                lines.append(f"| {i} | {c.title} | {c.seconds/60:.0f} |")
        else:
            lines.append("_empty_")
        lines.append("")

    if unregistered:
        lines += [
            "---",
            "",
            "## Not in the register",
            "",
            "These exist in your Tonie cloud but are not listed in "
            "`tonies.toml`, so nothing will ever write to them. Add them "
            "if you want them managed, or leave them and they stay untouched.",
            "",
        ]
        lines += [f"- {t.name} `{t.id}`" for t in unregistered]

    out = paths.DIGEST_DIR / "tonies-current.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    print(f"{len(tonies)} tonies -> {out}")
    print(f"snapshot -> {snap_path}")
    if unregistered:
        print(f"{len(unregistered)} not in the register (they stay untouched)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
