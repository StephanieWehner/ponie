#!/usr/bin/env python3
"""Roll new episodes onto the Creative Tonies the register allows.

Model: newest episode goes to the front, oldest fall off the back when the
Tonie is full. Nothing is wiped. Everything that goes on is archived locally
first, so an episode pushed off can be put back later.

How the rolling window works, and why it is safe:

The Tonie cloud sets a Tonie's chapter list wholesale, with one PATCH. The
library's "clear" is that same PATCH with an empty list, which is why its sync
wipes. Sending a subset instead removes only the chapters left out, and the
ones kept hold their existing file ids, so retained episodes are never
re-uploaded.

Two rules keep that from becoming a wipe:

  * A chapter is only ever removed if its audio is in the archive, so every
    removal can be undone with tonies_restore.py. Anything else - a home
    recording, something added from the Tonie app - is protected and stays,
    even if that means adding nothing this run.
  * New episodes are trimmed to what actually fits. The Tonie is never
    emptied to make room for more than it can hold.

Order of operations, chosen so there is no moment where the Tonie has lost
something and gained nothing:

  1. archive the new episodes locally
  2. if they fit alongside what is already there, upload first and let a
     single reorder do the removals
  3. only when there is genuinely no room, remove the oldest archived
     chapters first, and put them back if the upload then fails

Dry run unless --apply. Writes only to Tonies the register allows, and only
to those with a podcast tied to them: a Tonie with no feeds line is left
alone entirely, however its mode is set.
"""

from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from . import feeds
from . import paths
from . import register as lib
from .library import Episode, Library, norm_title

CHAPTER_HEADROOM = 1


def api_client():
    from tonie_api.api import TonieAPI

    try:
        return TonieAPI(os.environ["TONIE_USER"], os.environ["TONIE_PASS"])
    except KeyError as e:
        print(f"missing {e} in .env", file=sys.stderr)
        raise SystemExit(2)


@dataclass
class Proposed:
    """An episode we would like to add.

    On a dry run only the feed's word for the duration is available, which is
    often absent and occasionally wrong. On an apply it is measured from the
    downloaded file. `estimated` says which, so the dry run can be honest about
    what it does not know.
    """

    title: str
    seconds: float
    show: str
    published: str
    cand: dict | None = None
    episode: Episode | None = None
    estimated: bool = True

    @property
    def minutes(self) -> float:
        return self.seconds / 60


def plan(current, incoming, budget_seconds, max_chapters, is_droppable):
    """Work out the Tonie's next contents.

    `current` is what is on it now, newest first. `incoming` is what we would
    like to add, newest first. Returns (add, keep, drop, rejected, protected).

    Priority order: chapters we could not put back are kept whatever happens,
    then the new episodes newest first, then the existing ones newest first.
    Existing chapters that no longer fit fall off the back. New episodes that
    do not fit are reported rather than forced on, which is what stops a run
    from clearing a Tonie for more than it can hold.
    """
    protected = [c for c in current if not is_droppable(c)]
    droppable = [c for c in current if is_droppable(c)]

    cap = max(0, max_chapters - CHAPTER_HEADROOM)
    secs = sum(c.seconds for c in protected)
    slots = len(protected)

    add = []
    for e in incoming:
        if slots >= cap or secs + e.seconds > budget_seconds:
            continue
        add.append(e)
        secs += e.seconds
        slots += 1

    chosen = {id(e) for e in add}
    rejected = [e for e in incoming if id(e) not in chosen]

    kept = []
    for c in droppable:
        if slots >= cap or secs + c.seconds > budget_seconds:
            continue
        kept.append(c)
        secs += c.seconds
        slots += 1

    keep_ids = {c.id for c in kept} | {c.id for c in protected}
    keep = [c for c in current if c.id in keep_ids]      # newest-first preserved
    drop = [c for c in droppable if c.id not in keep_ids]
    return add, keep, drop, rejected, protected


def gather(tonie, library_cfg, on_tonie: set[str], max_new: int, log, label,
           archive):
    """Feed candidates for one Tonie, newest first, deduped against what is
    already on it, against what has already been on it, and against each
    other. An episode that rolled off the back stays off: it is in the
    library, and putting it back is tonie.py upload, not the next sync."""
    seen = set(on_tonie)
    out: list[Proposed] = []
    for key in tonie.feeds:
        show_cfg = library_cfg.get(key)
        if not show_cfg or not show_cfg.get("url"):
            log.append(f"- **{label}**: feed `{key}` not in podcasts.toml, skipped")
            continue
        try:
            cands = feeds.candidates(key, show_cfg)
        except Exception as e:
            log.append(f"- **{label}**: feed `{key}` failed - {e}")
            continue

        mark = archive.high_water(key, tonie.id)
        eligible = []
        for c in cands:                      # newest first
            norm = norm_title(c["title"])
            if norm in seen:
                continue
            if mark and c["published"] < mark:
                continue        # older than what this tonie has heard: not new
            if archive.previously_on(c["title"], tonie.id):
                continue        # was on it once and rolled off: expunged
            eligible.append(c)
        if mark and len(eligible) > max_new:
            # Catching up after a gap (machine off, feed publishing daily):
            # take the OLDEST eligible first. Taking the newest would raise
            # the high-water mark past the skipped middle episodes and bar
            # them forever; this way they stay eligible for the next run.
            chosen = eligible[-max_new:]
        else:
            chosen = eligible[:max_new]      # the normal case, and first fill
        for c in chosen:
            seen.add(norm_title(c["title"]))
            out.append(
                Proposed(
                    title=c["title"], seconds=c["seconds"], show=key,
                    published=c["published"], cand=c, estimated=True,
                )
            )

    out.sort(key=lambda p: p.published, reverse=True)
    return out


def realise(proposals, archive, show_cfgs, log, label):
    """Download what we intend to add, so the plan runs on true durations.

    Anything already in the archive is reused. Anything that fails to download,
    or that turns out to break the show's duration bounds once measured, is
    dropped here rather than uploaded.
    """
    out = []
    for p in proposals:
        key = archive.key_for(p.show, p.title, p.published)
        if not archive.has(key):
            key = feeds.fetch(archive, p.show, p.cand, show_cfgs.get(p.show)) or ""
            if not key:
                log.append(f"  - skipped **{p.title}**: could not be fetched")
                continue
        ep = archive.get(key)
        if ep is None:
            continue
        p.episode, p.seconds, p.estimated = ep, ep.seconds, False
        out.append(p)
    return out


def restore_dropped(api, tonie_id, chapters, archive):
    """Put back chapters we removed to make room, after the upload failed.

    Returns (restored, lost). A restore that fails must not mask the failure
    that caused it, so nothing raises out of here; the caller reports both.
    """
    back, lost = [], []
    for c in chapters:
        ep = archive.held_by_title(c.title)
        if ep is None:
            lost.append(c.title)
            continue
        try:
            api.upload_file_to_tonie(_fresh(api, tonie_id), ep.file, ep.title)
            back.append(c.title)
        except Exception:
            lost.append(c.title)
    return back, lost


def _fresh(api, tonie_id):
    live = next((x for x in api.get_all_creative_tonies() if x.id == tonie_id), None)
    if live is None:
        raise RuntimeError(f"tonie {tonie_id} vanished from the cloud mid-run")
    return live


def apply_to_tonie(api, tonie, live, add, keep, drop, archive, allowed, max_chapters, cloud_max):
    """Carry out one Tonie's plan. Returns the chapter list the cloud should
    now hold, newest first.

    Room is made one chapter at a time, immediately before the upload that
    needs it, and never more than that upload needs. Two things follow: the
    Tonie is never emptied, and a failure costs at most the one oldest chapter
    that had already been removed, which is put back from the archive.
    """
    lib.assert_writable(tonie.id, allowed)
    if drop:
        lib.assert_restorable(drop, archive)

    initial_ids = {c.id for c in live.chapters}
    to_drop = list(reversed(drop))          # oldest first: the order they fall off
    removed = []

    try:
        for e in add:
            live = _fresh(api, tonie.id)
            while (sum(c.seconds for c in live.chapters) + e.seconds > cloud_max
                   or len(live.chapters) + 1 > max_chapters):
                if not to_drop:
                    raise RuntimeError(
                        f"no room for {e.title!r} and nothing left that may be removed"
                    )
                victim = to_drop.pop(0)
                remaining = [c for c in live.chapters if c.id != victim.id]
                if not remaining:
                    raise RuntimeError(
                        "refusing to send an empty chapter list: that is the wipe operation"
                    )
                lib.assert_writable(tonie.id, allowed)
                lib.assert_restorable([victim], archive)
                api.sort_chapter_of_tonie(live, remaining)
                removed.append(victim)
                live = _fresh(api, tonie.id)

            lib.assert_writable(tonie.id, allowed)
            api.upload_file_to_tonie(live, e.episode.file, e.title)
            archive.note_used(e.episode.key, tonie.id)
    except Exception as exc:
        if not removed:
            raise
        back, lost = restore_dropped(api, tonie.id, removed, archive)
        if lost:
            raise RuntimeError(
                f"{exc}. Could NOT put back: {', '.join(lost)}. "
                f"They are in the archive: restore with "
                f"tonies_restore.py --tonie {tonie.id} --add <key> --apply"
            ) from exc
        raise RuntimeError(
            f"{exc}. The {len(back)} chapter(s) removed to make room were put back."
        ) from exc

    # Identify the uploaded chapters by the ids that were not there before,
    # rather than by title, which is not unique.
    live = _fresh(api, tonie.id)
    by_id = {c.id: c for c in live.chapters}
    fresh = [c for c in live.chapters if c.id not in initial_ids]

    ordered = list(fresh)                                 # newest, in upload order
    ordered += [by_id[c.id] for c in keep if c.id in by_id]
    # Anything the cloud still holds that the plan did not account for goes to
    # the back rather than off the end. Planned drops are excluded: those are
    # meant to go, and are in the archive.
    drop_ids = {c.id for c in drop}
    accounted = {c.id for c in ordered} | drop_ids
    ordered += [c for c in live.chapters if c.id not in accounted]

    lib.assert_writable(tonie.id, allowed)
    if not ordered and live.chapters:
        raise RuntimeError(
            "refusing to send an empty chapter list: that is the wipe operation"
        )
    api.sort_chapter_of_tonie(live, ordered)
    return ordered


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default=None,
                    help="config+data directory (default: XDG; or set TONIE_HOME)")
    ap.add_argument("--apply", action="store_true", help="actually write. Default is a dry run.")
    ap.add_argument("--unattended", action="store_true", help="cron mode: only mode=auto tonies")
    ap.add_argument("--only", default=None, help="restrict to one tonie id")
    ap.add_argument("--max-new", type=int, default=3, help="new episodes per feed per run")
    args = ap.parse_args()
    from dotenv import load_dotenv
    paths.configure(args.data_dir)
    load_dotenv(paths.ENV)
    return run(apply=args.apply, unattended=args.unattended,
               only={args.only} if args.only else None, max_new=args.max_new)


def run(*, apply: bool = False, unattended: bool = False,
        only: set[str] | None = None, max_new: int = 3) -> int:
    """The sync, callable without argv so tonie.py can drive it.

    `only` restricts to those tonie ids; None means every eligible one.
    Eligible = writable by the register AND has at least one podcast tied.
    """
    register = lib.load_register()
    library_cfg = lib.load_library()
    archive = Library()

    if not register:
        print("The register is empty. Run `ponie init`, then add your tonies to "
              "tonies.toml (`ponie list` shows their ids). Nothing to do.")
        return 0

    allowed = lib.writable_ids(register, unattended=unattended)
    # A tonie with no podcast tied to it is not a target, whatever its mode:
    # there is nothing to sync it with, so it is left alone entirely.
    targets = [t for t in register if t.id in allowed and t.feeds]
    if only is not None:
        targets = [t for t in targets if t.id in only]
        skipped = []
    else:
        target_ids = {t.id for t in targets}
        skipped = [t for t in register if t.id not in target_ids]

    now = datetime.now()
    log = ["# Tonie sync", f"_{now:%Y-%m-%d %H:%M}, {'APPLIED' if apply else 'dry run'}_", ""]

    if only is not None and not targets:
        log.append("- nothing to sync: that tonie is pinned, has no podcast "
                   "tied to it, or is not in the register")

    api = tonies = None
    max_chapters = cloud_max = 0
    if targets:
        api = api_client()
        all_tonies = api.get_all_creative_tonies()
        tonies = {t.id: t for t in all_tonies}
        max_chapters, cloud_max = lib.cloud_limits(api)
        if apply:
            snap = lib.write_snapshot(all_tonies, paths.DIGEST_DIR, tag="presync")
            log.append(f"_state before this run recorded in `{snap.name}`_")
            log.append("")

    for t in targets:
        label = t.looks_like or t.name or t.id
        live = tonies.get(t.id)
        if live is None:
            log.append(f"- **{label}**: not found in your Tonie cloud, skipped")
            continue
        if getattr(live, "transcoding", False) or any(
                getattr(c, "transcoding", False) for c in live.chapters):
            # While the cloud is still transcoding a recent change it reports
            # wrong durations and unsettled chapter lists (seen 2026-08-30:
            # fresh uploads showed 0 seconds and titles that matched nothing).
            # Any plan built on that picture would be wrong, so wait it out.
            log.append(f"- **{label}**: the Tonie cloud is still processing a "
                       "recent change to it, skipped - sync again in a few "
                       "minutes")
            continue

        # Position in the cloud's chapter list is play order, not age: hand
        # loads arrive in any order and our own writes put newest first, so
        # inferring chronology from position drops the wrong chapter (it did,
        # 2026-09-04: the newest rolled off instead of the oldest). Age comes
        # from the archive's publish dates. Chapters the archive does not
        # know go to the end - they are protected from dropping anyway.
        def _published(c):
            ep = archive.held_by_title(c.title)
            return ep.published if ep else None
        dated = [c for c in live.chapters if _published(c)]
        undated = [c for c in live.chapters if _published(c) is None]
        current = sorted(dated, key=_published, reverse=True) + undated
        on_tonie = {norm_title(c.title) for c in current}

        proposals = gather(t, library_cfg, on_tonie, max_new, log, label, archive)
        if apply:
            proposals = realise(proposals, archive, library_cfg, log, label)

        budget = min(t.max_minutes * 60, cloud_max)
        why_protected: dict[str, str] = {}

        def is_droppable(c):
            """A chapter may roll off the back only if putting it back is
            trivial and losing its place costs nothing."""
            if c.id in why_protected:
                return False
            ep = archive.held_by_title(c.title)
            if ep is None:
                why_protected[c.id] = "not in the archive"
                return False
            if ep.origin == "import":
                why_protected[c.id] = "your own file, not from a feed"
                return False
            if ep.favourite:
                why_protected[c.id] = "marked favourite"
                return False
            return True

        add, keep, drop, rejected, protected = plan(
            current, proposals, budget, max_chapters, is_droppable
        )

        if not add:
            if rejected:
                log.append(
                    f"- **{label}**: {len(rejected)} new episode(s) found, but none fit "
                    f"in {t.max_minutes} min"
                )
                for e in rejected:
                    log.append(f"  - no room: {e.title} ({e.minutes:.0f} min)")
                for c in protected:
                    log.append(f"  - kept: {c.title} ({why_protected[c.id]})")
            else:
                log.append(f"- **{label}**: nothing new")
            continue

        if not apply:
            hedge = " (feed durations, measured on apply)" if any(e.estimated for e in add) else ""
            log.append(
                f"- **{label}**: would add {len(add)}, keep {len(keep)}, "
                f"drop {len(drop)}{hedge}"
            )
            for e in add:
                log.append(f"  - add: {e.title} ({e.minutes:.0f} min)")
            for c in drop:
                log.append(f"  - drop: {c.title} (in the archive, can be put back)")
            for e in rejected:
                log.append(f"  - no room for: {e.title} ({e.minutes:.0f} min)")
            for c in protected:
                log.append(f"  - stays put: {c.title} ({why_protected[c.id]})")
            continue

        try:
            ordered = apply_to_tonie(
                api, t, live, add, keep, drop, archive, allowed, max_chapters, cloud_max
            )
            after = _fresh(api, t.id)
            got = [c.title for c in after.chapters]
            want = [c.title for c in ordered]
            if got != want:
                log.append(
                    f"- **{label}**: WROTE, but the result does not match the plan. "
                    f"Expected {len(want)} chapters, found {len(got)}. "
                    "Check digest/tonies-current.md."
                )
            else:
                log.append(
                    f"- **{label}**: added {len(add)}, dropped {len(drop)}, "
                    f"now {len(got)} chapters, {sum(c.seconds for c in after.chapters)/60:.0f} min"
                )
            for e in add:
                log.append(f"  - added: {e.title} ({e.minutes:.0f} min)")
            for c in drop:
                log.append(f"  - dropped: {c.title} (kept in the archive)")
            for e in rejected:
                log.append(f"  - no room for: {e.title} ({e.minutes:.0f} min)")
            for c in protected:
                log.append(f"  - stays put: {c.title} ({why_protected[c.id]})")

        except Exception as e:
            log.append(f"- **{label}**: FAILED - {lib.describe_error(e)}")
            log.append("  - check `ponie list` before the next run")

    if apply:
        archive.save()

    if skipped:
        log += ["", "## Left alone", ""]
        for t in skipped:
            if t.pinned:
                why = "pinned"
            elif t.id not in allowed:
                why = "mode is 'ask', needs your go-ahead"
            else:
                why = "no podcast tied to it"
            log.append(f"- {t.looks_like or t.name or t.id}: {why}"
                       + (f" - {t.note}" if t.note else ""))

    mb = archive.disk_bytes() / 1024 / 1024
    log += ["", f"_archive: {len(archive.episodes)} episodes, {mb:.0f} MB_"]

    # A dry run must not overwrite the record of the last real run.
    out_path = paths.DIGEST_DIR / ("tonies.md" if apply else "tonies-dryrun.md")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(log), encoding="utf-8")
    print("\n".join(log))
    return 0


if __name__ == "__main__":
    sys.exit(main())
