#!/usr/bin/env python3
"""The Tonie command line. Small verbs, each usable and testable on its own.

    ponie list                       every Creative Tonie: contents, mode, room
    ponie show <tonie>                chapters on one Tonie
    ponie name <tonie> <newname>      your name for a Tonie (register only)
    ponie known                      podcasts whose feed url is on file
    ponie podcasts                   the show library, and which Tonie uses what
    ponie add-podcast <podcast>      save a known show; --url adds a new one
    ponie attach <podcast> --tonie X tie a saved show to a Tonie
    ponie detach <podcast> --tonie X untie it
    ponie sync [TONIE]               newest episodes onto every Tonie with a
                                        podcast tied; oldest roll off the back
    ponie import <folder>            your own mp3s into the local library
    ponie library [term]             what the local library holds
    ponie upload <what> --tonie X    an episode or a whole collection onto a
                                        Tonie, by hand
    ponie wipe <tonie>               empty it - of everything the library
                                        can put back, and only that

Podcasts are named by their key in the library (ponie podcasts), Tonies
by your name for them, a unique piece of it, or an id prefix (ponie list).

The full guide is the project README.

A <tonie> is an id, a unique id prefix, or a case-insensitive piece of the
name or looks_like from the register.

`list` and `show` read the Tonie cloud and need TONIE_USER/TONIE_PASS in .env.
`podcasts`, `attach` and `detach` work entirely on your local config files, so
they can be tried with no network at all. `add-podcast` fetches the feed once,
through the same filter code the sync uses, to prove it parses before it is
saved.

Exactly three verbs can write to the Tonie cloud - sync, upload and wipe -
and all of them show their full plan as a dry run first; nothing is written
without --apply. All obey the register: a pinned Tonie is never written, a
Tonie with no podcast tied is never synced. And none of them ever removes a
chapter whose audio the library does not hold - wipe included: a chapter
that exists nowhere else stays, named, until you remove it in the Tonie app
yourself. attach and detach keep the register's mode in
step with what they mean: tying a show to a Tonie sets it to "auto" (the
daily 17:00 job keeps it topped up), untying its last show pins it again.
"ask" - report first, write only on your explicit go - is set by hand in
tonies.toml when that is what you want. The only state
files these verbs change are podcasts.toml and the mode and feeds lines
of tonies.toml. The previous version is kept as .bak beside each, and
every edit is re-parsed and checked before it counts.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
from datetime import date
from pathlib import Path

from dotenv import load_dotenv

from . import paths
from . import register as lib


def die(msg: str) -> "NoReturn":
    print(f"error: {msg}", file=sys.stderr)
    raise SystemExit(1)


# -- the cloud (read only) ---------------------------------------------------

def api_client():
    from tonie_api.api import TonieAPI

    try:
        user, pwd = os.environ["TONIE_USER"], os.environ["TONIE_PASS"]
    except KeyError as e:
        die(f"missing {e} in .env. Run ponie login first.")
    try:
        return TonieAPI(user, pwd)
    except ValueError:
        die("login failed. Run ponie login, it says what is wrong.")


# -- finding a tonie by human reference --------------------------------------

def resolve(which: str, register: list, cloud=None) -> str:
    """Turn what a person types into exactly one Tonie id, or die saying why.

    Matches the register first (name, looks_like, id, id prefix), then the
    cloud list if one was fetched. Ambiguity is an error, not a guess.
    """
    w = which.strip().lower()
    pool: dict[str, str] = {}          # id -> label
    for t in register:
        pool[t.id] = f"{t.name or '?'} ({t.looks_like or 'looks_like not set'})"
    for t in cloud or []:
        pool.setdefault(t.id, t.name)

    def label(tid):
        return f"{tid}  {pool[tid]}"

    exact = [tid for tid in pool if tid.lower() == w]
    if exact:
        return exact[0]
    hits = {tid for tid in pool if tid.lower().startswith(w)}
    for t in register:
        if w in t.name.lower() or (t.looks_like and w in t.looks_like.lower()):
            hits.add(t.id)
    for t in cloud or []:
        if w in t.name.lower():
            hits.add(t.id)
    if len(hits) == 1:
        return hits.pop()
    if not hits:
        die(f"nothing matches {which!r}. Known:\n  " + "\n  ".join(label(t) for t in pool))
    die(f"{which!r} is ambiguous:\n  " + "\n  ".join(sorted(label(t) for t in hits)))


# -- careful edits of the state files ----------------------------------------

def rewrite(path: Path, text: str, verify) -> None:
    """Replace a state file, keep the old version as .bak, and undo the write
    if the result does not parse back to what was intended."""
    bak = path.with_suffix(path.suffix + ".bak")
    shutil.copy2(path, bak)
    path.write_text(text, encoding="utf-8")
    try:
        verify()
    except BaseException:
        shutil.copy2(bak, path)
        print(f"edit failed verification, {path.name} restored from backup",
              file=sys.stderr)
        raise
    print(f"  (previous version kept as {bak.name})")


def edit_block(tonie_id: str, field: str, rendered: str, verify) -> None:
    """Rewrite exactly one `field = ...` line of one [[tonie]] block, leaving
    every other line, including comments, untouched. Inserts the line after
    the id if the block does not have it yet."""
    lines = lib.REGISTER.read_text(encoding="utf-8").splitlines(keepends=True)

    found = id_line = field_line = None
    start = None
    for i, line in enumerate(lines + ["[["]):        # sentinel closes the last block
        if line.strip().startswith("[["):
            if start is not None and id_line is not None:
                found = start
                break
            start, id_line, field_line = i, None, None
            continue
        if start is None:
            continue
        if re.match(r'\s*id\s*=\s*"%s"' % re.escape(tonie_id), line):
            id_line = i
        if re.match(r"\s*%s\s*=" % re.escape(field), line) and id_line is not None:
            field_line = i
    if found is None:
        die(f"tonie {tonie_id} is not in tonies.toml. Run "
            "ponie list and add it there first.")

    if field_line is not None:
        lines[field_line] = rendered
    else:
        lines.insert(id_line + 1, rendered)

    rewrite(lib.REGISTER, "".join(lines), verify)


def set_feeds(tonie_id: str, new_feeds: list[str]) -> None:
    def check():
        got = next((t for t in lib.load_register() if t.id == tonie_id), None)
        assert got is not None and got.feeds == new_feeds, "feeds did not round-trip"

    rendered = "feeds = [" + ", ".join(json.dumps(f) for f in new_feeds) + "]\n"
    edit_block(tonie_id, "feeds", rendered, check)


def set_mode(tonie_id: str, mode: str) -> None:
    """attach and detach keep the mode in step with intent: tying a show to
    a Tonie sets it to "auto" (the daily job keeps it topped up), and untying
    the last show pins it again. "ask" - report first, write only on your go -
    is set by hand when wanted."""
    assert mode in {"pinned", "ask", "auto"}, f"unknown mode {mode!r}"

    def check():
        got = next((t for t in lib.load_register() if t.id == tonie_id), None)
        assert got is not None and got.mode == mode, "mode did not round-trip"

    edit_block(tonie_id, "mode", f'mode = "{mode}"\n', check)


# -- verbs -------------------------------------------------------------------

def cmd_list(args) -> int:
    register = lib.load_register()
    by_id = {t.id: t for t in register}
    tonies = api_client().get_all_creative_tonies()

    def sort_key(t):
        r = by_id.get(t.id)
        order = {"auto": 0, "ask": 1, "pinned": 2}
        return (order.get(r.mode, 3) if r else 3, t.name)

    print(f"{len(tonies)} creative tonies. Writable means a sync may touch it;")
    print("nothing does until you run `ponie sync` yourself.\n")
    for t in sorted(tonies, key=sort_key):
        r = by_id.get(t.id)
        mode = r.mode if r else "not in register"
        writable = "writable" if r and not r.pinned else "never written to"
        feeds = ", ".join(r.feeds) if r and r.feeds else "-"
        who = r.looks_like if r and r.looks_like and r.looks_like != "?" else t.name
        print(f"{who}   [{mode}, {writable}]")
        print(f"    {t.chaptersPresent} chapters, {t.secondsPresent/60:.0f} min used, "
              f"{t.secondsRemaining/60:.0f} min free   feeds: {feeds}")
        print(f"    id {t.id}" + (f"   {r.note}" if r and r.note else ""))
        print()
    unmanaged = [t for t in tonies if t.id not in by_id]
    if unmanaged:
        print(f"{len(unmanaged)} of these are not in tonies.toml and are "
              "treated as pinned.")
    return 0


def cmd_show(args) -> int:
    register = lib.load_register()
    tonies = api_client().get_all_creative_tonies()
    tid = resolve(args.tonie, register, tonies)
    t = next(x for x in tonies if x.id == tid)
    r = next((x for x in register if x.id == tid), None)

    print(f"{t.name}   id {t.id}")
    print(f"mode: {r.mode if r else 'not in register (treated as pinned)'}"
          + (f"   {r.note}" if r and r.note else ""))
    if r and r.feeds:
        print(f"feeds: {', '.join(r.feeds)}")
    print(f"{t.chaptersPresent} chapters, {t.secondsPresent/60:.0f} min used, "
          f"{t.secondsRemaining/60:.0f} min free"
          + (f", last changed {t.lastUpdate:%Y-%m-%d}" if t.lastUpdate else ""))
    print()
    if not t.chapters:
        print("  (empty)")
    for i, c in enumerate(t.chapters, 1):
        print(f"  {i:2}. {c.title}  ({c.seconds/60:.0f} min)")
    return 0


def cmd_podcasts(args) -> int:
    shows = lib.load_library()
    register = lib.load_register()
    if not shows:
        print("no podcasts saved yet. Add one:\n"
              "  ponie add-podcast <key> --url <rss url>")
        return 0
    for key, cfg in shows.items():
        used_by = [t for t in register if key in t.feeds]
        print(f"{key}   {cfg.get('name', '')}")
        print(f"    {cfg.get('url', 'NO URL')}")
        lo, hi = cfg.get("min_sec"), cfg.get("max_sec")
        if lo or hi:
            print(f"    keeps episodes of {int(lo or 0)//60}-{int(hi or 5400)//60} min"
                  + (f", excludes {cfg['exclude']}" if cfg.get("exclude") else ""))
        if used_by:
            for t in used_by:
                state = "syncs" if not t.pinned else "tied, but the tonie is pinned"
                print(f"    -> {t.looks_like or t.name or t.id} ({state})")
        else:
            print("    -> tied to no tonie yet. ponie attach "
                  f"{key} --tonie <tonie>")
        print()
    return 0


def resolve_known(query: str) -> tuple[str, dict]:
    """One entry from known_podcasts.toml, by key, key piece or name piece."""
    known = {k: v for k, v in lib.load_known().items() if isinstance(v, dict)}
    if not known:
        die("no --url given and known_podcasts.toml is empty. Give the "
            "feed url once, or put the show in that file.")
    q = query.strip().lower()
    if q in known:
        return q, known[q]
    hits = {k for k in known if q in k}
    for k, cfg in known.items():
        if q in str(cfg.get("name", "")).lower():
            hits.add(k)
    if len(hits) == 1:
        k = hits.pop()
        return k, known[k]
    if not hits:
        die(f"{query!r} is not among the known podcasts (ponie known lists "
            "them). For a new show, give --url; or put it in "
            "known_podcasts.toml first.")
    die(f"{query!r} matches several known podcasts: " + ", ".join(sorted(hits)))


def cmd_known(args) -> int:
    known = {k: v for k, v in lib.load_known().items() if isinstance(v, dict)}
    saved = lib.load_library()
    if not known:
        print("known_podcasts.toml is empty. Entries look like:\n"
              '  [my-show]\n  name = "My Show"\n  url = "https://.../feed.xml"')
        return 0
    print("Known podcasts. Save one with  ponie add-podcast <key> "
          "[--tonie <tonie>]\n")
    for k, cfg in known.items():
        tail = "   [in the library]" if k in saved else ""
        print(f"{k}   {cfg.get('name', '')}{tail}")
        if cfg.get("note"):
            print(f"    {cfg['note']}")
        print(f"    {cfg.get('url', 'NO URL')}")
        print()
    return 0


def cmd_add_podcast(args) -> int:
    key = args.podcast.strip().lower()
    url, known_name = args.url, None
    if not url:
        key, entry = resolve_known(key)
        url = entry.get("url") or die(f"known podcast {key!r} has no url")
        known_name = entry.get("name")
        print(f"{args.podcast!r} -> known podcast [{key}] {known_name!r}")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", key):
        die(f"{key!r} is not a usable key. Lowercase letters, digits and dashes.")
    shows = lib.load_library()
    if key in shows:
        die(f"{key!r} is already in podcasts.toml. To put it on a tonie:\n"
            f"  ponie attach {key} --tonie <tonie>")

    cfg = {"url": url}
    if args.min_sec:
        cfg["min_sec"] = args.min_sec
    if args.max_sec:
        cfg["max_sec"] = args.max_sec

    print(f"checking {url} ...")
    import feedparser

    from . import feeds
    try:
        cands = feeds.candidates(key, cfg)
    except Exception as e:
        die(f"that feed does not work: {e}. Nothing saved.")
    if not cands:
        die("the feed parses but yields no playable episodes (no audio, or "
            "everything filtered out). Nothing saved.")
    name = (args.name or known_name
            or (feedparser.parse(url).feed.get("title") or key).strip())
    print(f"  ok: {name!r}, {len(cands)} usable episodes. Newest:")
    for c in cands[:3]:
        mins = f"{c['seconds']/60:.0f} min" if c["seconds"] else "length unknown"
        print(f"    {c['published']}  {c['title']}  ({mins})")

    section = [f"\n[{key}]", f'url = "{url}"', f"name = {json.dumps(name)}"]
    if args.min_sec:
        section.append(f"min_sec = {args.min_sec}")
    if args.max_sec:
        section.append(f"max_sec = {args.max_sec}")
    section.append(f'note = "added by ponie {date.today()}, '
                   f'{len(cands)} usable episodes then. Edit freely."')
    old = lib.LIBRARY.read_text(encoding="utf-8")
    text = old + ("" if old.endswith("\n") else "\n") + "\n".join(section) + "\n"

    def check():
        got = lib.load_library().get(key)
        assert got and got.get("url") == url, "show did not round-trip"

    rewrite(lib.LIBRARY, text, check)
    print(f"saved as [{key}] in podcasts.toml")

    if args.tonie:
        return do_attach(key, args.tonie)
    print(f"tie it to a tonie with:  ponie attach {key} --tonie <tonie>")
    return 0


def do_attach(key: str, which: str) -> int:
    register = lib.load_register()
    if key not in lib.load_library():
        die(f"{key!r} is not in podcasts.toml. Save it first with add-podcast.")
    tid = resolve(which, register)
    t = next(x for x in register if x.id == tid)
    who = t.looks_like or t.name or tid
    if key in t.feeds:
        print(f"{key} is already tied to {who}. Nothing to do.")
        return 0
    set_feeds(tid, t.feeds + [key])
    print(f"tied {key} to {who}.")
    if t.mode != "auto":
        set_mode(tid, "auto")
        print(f"{who} is now mode \"auto\": the daily 17:00 sync keeps it "
              "topped up without asking. Untying its last show pins it "
              "again; for report-first syncing set mode = \"ask\" in "
              "tonies.toml by hand.")
    print("See what the next sync will do (writes nothing):\n"
          f"  ponie sync {t.looks_like or tid}")
    return 0


def cmd_attach(args) -> int:
    return do_attach(args.podcast.strip().lower(), args.tonie)


def cmd_name(args) -> int:
    new = args.newname.strip()
    if not new:
        die("the new name is empty")
    register = lib.load_register()
    tid = resolve(args.tonie, register)
    t = next(x for x in register if x.id == tid)
    old = t.looks_like or "(none)"

    def check():
        got = next((x for x in lib.load_register() if x.id == tid), None)
        assert got is not None and got.looks_like == new, "name did not round-trip"

    edit_block(tid, "looks_like", f"looks_like = {json.dumps(new)}\n", check)
    print(f"{old} -> {new}  (id {tid})")
    print("This is your name for it, in the register. The name in the Tonie "
          "cloud and app stays as it was; this tool does not write there.")
    return 0


def cmd_detach(args) -> int:
    key = args.podcast.strip().lower()
    register = lib.load_register()
    tid = resolve(args.tonie, register)
    t = next(x for x in register if x.id == tid)
    who = t.looks_like or t.name or tid
    if key not in t.feeds:
        print(f"{key} was not tied to {who}. Nothing to do.")
        return 0
    remaining = [f for f in t.feeds if f != key]
    set_feeds(tid, remaining)
    print(f"untied {key} from {who}. Episodes already on it stay where they are.")
    if not remaining and not t.pinned:
        set_mode(tid, "pinned")
        print("No show is tied to it any more, so its mode is back to "
              "\"pinned\": nothing writes to it until you attach one again.")
    return 0


def cmd_sync(args) -> int:
    from . import sync as tonies_sync

    only = None
    if args.tonie:
        register = lib.load_register()
        tid = resolve(args.tonie, register)
        t = next(x for x in register if x.id == tid)
        who = t.looks_like or t.name or tid
        if t.pinned:
            die(f"{who} is pinned; the sync may not touch it. Changing that "
                "is a hand edit in tonies.toml, on purpose.")
        if not t.feeds:
            die(f"no podcast is tied to {who}, so there is nothing to sync "
                f"it with. Tie one first:\n"
                f"  ponie attach <podcast> --tonie {args.tonie}")
        only = {tid}
    rc = tonies_sync.run(apply=args.apply, unattended=args.unattended,
                         only=only, max_new=args.max_new)
    if not args.apply:
        print("\nDry run: nothing was written. Re-run with --apply to do "
              "exactly this.")
    return rc


def cmd_import(args) -> int:
    from .library import slug
    from .importer import import_files

    folder = Path(args.folder).expanduser()
    if not folder.is_dir():
        die(f"{folder} is not a folder")
    default_show = slug(args.collection) if args.collection else slug(folder.name)

    found, imported, dupes = import_files(
        folder, apply=args.apply, convert=args.convert,
        favourite=not args.no_favourite,
        note=args.note or f"imported from {folder}",
        default_show=default_show,
    )
    if not found:
        print(f"no audio files under {folder}")
        return 0
    if args.apply:
        print(f"\nimported {imported}, skipped {dupes} whose content the "
              "library already holds.")
        print("Your originals were not touched; the library keeps its own "
              "copy, so they may be deleted.")
        print("Put something on a tonie:  ponie upload "
              f"{default_show} --tonie <tonie>")
    else:
        print(f"\n{found} file(s). Dry run: nothing imported. "
              "Re-run with --apply.")
    return 0


def cmd_library(args) -> int:
    from .library import Library

    archive = Library()
    if args.term:
        eps = archive.search(args.term)
    else:
        eps = list(archive.episodes.values())
    if not eps:
        if args.term:
            print(f"nothing in the library matches {args.term!r}")
        else:
            print("the library is empty. Fill it with ponie import "
                  "<folder>, or by syncing a podcast.")
        return 0

    by_show: dict[str, list] = {}
    for e in eps:
        by_show.setdefault(e.show, []).append(e)
    for show in sorted(by_show):
        print(show)
        for e in sorted(by_show[show], key=lambda e: (e.published, e.key)):
            star = "*" if e.favourite else " "
            own = "  [yours]" if e.origin == "import" else ""
            used = f"  (on {len(e.used_on)} tonie(s))" if e.used_on else ""
            print(f"  {star} {e.published}  {e.minutes:3.0f}m  {e.title}{own}{used}")
        print()
    mb = archive.disk_bytes() / 1024 / 1024
    print(f"{len(eps)} episodes, {mb:.0f} MB. * = favourite, never rolled off "
          "a tonie.")
    return 0


def cmd_upload(args) -> int:
    from .library import Library

    archive = Library()
    if not archive.episodes:
        die("the library is empty. ponie import <folder> brings your own "
            "audio in; add-podcast + sync fills it from feeds.")
    register = lib.load_register()
    tid = resolve(args.tonie, register)
    entry = next((t for t in register if t.id == tid), None)
    who = (entry.looks_like or entry.name or tid) if entry else tid
    allowed = lib.writable_ids(register, unattended=False)
    if tid not in allowed:
        why = ("it is not in tonies.toml" if entry is None
               else f"its mode is {entry.mode!r}")
        die(f"refusing to write to {who}: {why}. The register is edited only "
            "by hand, on purpose.")

    shows: dict[str, list] = {}
    for e in archive.episodes.values():
        shows.setdefault(e.show, []).append(e)

    chosen = []
    for q in args.what:
        ql = q.strip().lower()
        if ql in shows:
            eps = sorted(shows[ql], key=lambda e: (e.published, e.key))
            print(f"{q!r} is the whole {ql!r} collection: {len(eps)} piece(s)")
            chosen += eps
            continue
        ep = archive.get(q)
        if ep is None:
            hits = archive.search(q)
            if not hits:
                die(f"nothing in the library matches {q!r}. "
                    "ponie library shows what is there.")
            if len(hits) > 1:
                die(f"{q!r} matches several pieces:\n  "
                    + "\n  ".join(e.key for e in sorted(hits, key=lambda e: e.key))
                    + "\nGive the key, or the collection name for all of it.")
            ep = hits[0]
        chosen.append(ep)

    seen: set[str] = set()
    chosen = [e for e in chosen if not (e.key in seen or seen.add(e.key))]
    missing = [e.key for e in chosen if not e.file.exists()]
    if missing:
        die("indexed but the audio file is missing: " + ", ".join(missing))

    total = sum(e.minutes for e in chosen)
    print(f"{'Uploading' if args.apply else 'Would upload'} to {who}, in this "
          "order, after what is already on it:")
    for e in chosen:
        print(f"  {e.title}  ({e.minutes:.0f} min)")
    print(f"  total {total:.0f} min, {len(chosen)} chapter(s)")
    if not args.apply:
        print("\nDry run: nothing was written. Re-run with --apply to do "
              "exactly this.")
        return 0

    api = api_client()
    live = next((x for x in api.get_all_creative_tonies() if x.id == tid), None)
    if live is None:
        die(f"{who} is not in your Tonie cloud")

    from .library import norm_title
    on_tonie = {norm_title(c.title) for c in live.chapters}
    already = [e for e in chosen if norm_title(e.title) in on_tonie]
    chosen = [e for e in chosen if norm_title(e.title) not in on_tonie]
    for e in already:
        print(f"  already on it, skipped: {e.title}")
    if not chosen:
        print("everything is already on it. Nothing to do.")
        return 0

    total = sum(e.minutes for e in chosen)
    free = live.secondsRemaining / 60
    if total > free:
        die(f"not enough room: needs {total:.0f} min, {free:.0f} min free. "
            f"ponie sync {args.tonie} can roll old episodes off, or pick "
            "fewer pieces.")
    try:
        max_chapters = lib.cloud_limits(api)[0]
    except Exception:
        max_chapters = 99
    if len(live.chapters) + len(chosen) > max_chapters:
        die(f"not enough chapter slots: {len(live.chapters)} used of "
            f"{max_chapters}, uploading {len(chosen)} more.")
    if entry and live.secondsPresent / 60 + total > entry.max_minutes:
        print(f"note: this takes {who} to "
              f"{live.secondsPresent / 60 + total:.0f} min, past the "
              f"{entry.max_minutes} min set in the register. The next sync "
              "will roll the oldest feed episodes off to get back under it.")

    done = 0
    for e in chosen:
        lib.assert_writable(tid, allowed)
        try:
            api.upload_file_to_tonie(live, e.file, e.title)
        except Exception as exc:
            archive.save()
            die(f"upload of {e.title!r} failed after {done} of {len(chosen)} "
                f"went up: {lib.describe_error(exc)}")
        archive.note_used(e.key, tid)
        done += 1
        print(f"  up: {e.title}")
    archive.save()
    print(f"\nadded {len(chosen)} to {who}. ponie show {args.tonie} shows "
          "the result.")
    return 0


def cmd_wipe(args) -> int:
    """Empty a Tonie - of everything the library can put back, and only that.

    The Tonie cloud has no undo: a removed chapter whose audio we do not hold
    is destroyed. So wipe removes exactly the chapters whose audio is in the
    library, names anything it must leave, and never touches a chapter that
    exists nowhere else. Removing those is a Tonie-app decision, by hand.
    """
    from .library import Library

    archive = Library()
    register = lib.load_register()
    tid = resolve(args.tonie, register)
    entry = next((t for t in register if t.id == tid), None)
    who = (entry.looks_like or entry.name or tid) if entry else tid
    allowed = lib.writable_ids(register, unattended=False)
    if tid not in allowed:
        why = ("it is not in tonies.toml" if entry is None
               else f"its mode is {entry.mode!r}")
        die(f"refusing to touch {who}: {why}. The register is edited only "
            "by hand, on purpose.")

    api = api_client()
    live = next((x for x in api.get_all_creative_tonies() if x.id == tid), None)
    if live is None:
        die(f"{who} is not in your Tonie cloud")
    if getattr(live, "transcoding", False) or any(
            getattr(c, "transcoding", False) for c in live.chapters):
        die(f"the Tonie cloud is still processing a recent change to {who}; "
            "try again in a few minutes")
    if not live.chapters:
        print(f"{who} is already empty.")
        return 0

    removable = [c for c in live.chapters if archive.held_by_title(c.title)]
    kept = [c for c in live.chapters if not archive.held_by_title(c.title)]

    print(f"{'Wiping' if args.apply else 'Would wipe'} {who}:")
    for c in removable:
        print(f"  remove: {c.title}  ({c.seconds / 60:.0f} min)  "
              "[in the library, can be put back]")
    for c in kept:
        print(f"  KEEP:   {c.title}  ({c.seconds / 60:.0f} min)  "
              "[NOT in the library - removing it would destroy the only "
              "copy, so this tool will not. The Tonie app can, by hand.]")
    if not removable:
        print("\nnothing to do: none of these chapters are in the library.")
        return 0

    if not args.apply:
        print("\nDry run: nothing was written. Re-run with --apply to do "
              "exactly this.")
        return 0

    lib.assert_writable(tid, allowed)
    lib.assert_restorable(removable, archive)
    snap = lib.write_snapshot([live], paths.DIGEST_DIR, tag="prewipe")
    print(f"  (state before this recorded in digest/{snap.name})")
    api.sort_chapter_of_tonie(live, kept)

    # tonie_api swallows a refused write: it logs the HTTP error and returns
    # as if all went well. So what was removed is read back from the cloud,
    # never assumed from having asked.
    after = next((x for x in api.get_all_creative_tonies() if x.id == tid), None)
    if after is None:
        die(f"{who} could not be read back after the write, so whether the "
            f"wipe took is unknown. Check with: ponie show {args.tonie}")
    still_there = {c.id for c in after.chapters}
    gone = [c for c in removable if c.id not in still_there]
    stuck = [c for c in removable if c.id in still_there]

    # Wiped counts as heard: the sync must not refill the tonie with what
    # was just removed, and upload can always put it back. Only what really
    # went: an episode still on the tonie has not been taken off it.
    for c in gone:
        ep = archive.held_by_title(c.title)
        if ep:
            archive.note_used(ep.key, tid)
    archive.save()

    if stuck:
        print(f"\nThe Tonie cloud did not take the change: {len(stuck)} of "
              f"{len(removable)} chapter(s) are still on {who}"
              + (f" ({len(gone)} did go)" if gone else "") + ".",
              file=sys.stderr)
        print("Nothing is lost - those still there are untouched. Try again "
              "in a few minutes; if it keeps failing, `ponie show "
              f"{args.tonie}` shows what is on it.", file=sys.stderr)
        return 1

    print(f"\nremoved {len(gone)}; {who} now holds {len(after.chapters)} "
          "chapter(s).")
    print("A sync will not put these episodes back on its own; "
          "ponie upload does, any time.")
    if entry and entry.feeds:
        print(f"If {who} is to hold an album now, untie its podcast(s) so the "
              "sync leaves it alone:\n  ponie detach "
              f"{entry.feeds[0]} --tonie {args.tonie}")
    return 0


# -- init & login ------------------------------------------------------------

_TMPL_TONIES = """\
# ponie register - one [[tonie]] block per Creative Tonie.
#
# mode:
#   "pinned"  never written (the safe default; use it for hand-loaded tonies)
#   "ask"     reported, but only written on an explicit command
#   "auto"    kept in sync daily (set automatically by `ponie attach`)
#
# Run `ponie list` to see your tonies and their ids, then add a block each.

# [[tonie]]
# id = "PUT-THE-TONIE-ID-HERE"     # from `ponie list`
# name = "Bird"                    # your name for it
# looks_like = "the blue bird"     # an extra hint, optional
# mode = "pinned"
# feeds = []                       # e.g. ["maus"] once you add a podcast
# max_minutes = 90                 # roll the oldest off to stay under this
# note = ""
"""

_TMPL_PODCASTS = """\
# ponie show library - one [<key>] table per podcast.
# The easy way to add one:  ponie add-podcast <key> --url <feed-url>

# [maus]
# url = "https://example.com/feed.xml"
# name = "Die Sendung mit der Maus"
# min_sec = 60         # skip episodes shorter than this
# max_sec = 1800       # skip episodes longer than this
# sorting = "newest"   # newest | oldest | random
# exclude = []         # skip episodes whose title contains any of these words
"""

_TMPL_KNOWN = """\
# A simple name -> feed-URL phone-book. Nothing here is active until you run
# `ponie add-podcast <name>`, which copies the entry into podcasts.toml.

# [maus]
# url = "https://example.com/feed.xml"
"""


def cmd_init(args) -> int:
    """Create the config + data directories and drop in starter files."""
    stubs = {"tonies.toml": _TMPL_TONIES,
             "podcasts.toml": _TMPL_PODCASTS,
             "known_podcasts.toml": _TMPL_KNOWN}
    paths.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    for d in (paths.LIBRARY_ROOT, paths.DIGEST_DIR, paths.LOGS_DIR, paths.INBOX_DIR):
        d.mkdir(parents=True, exist_ok=True)

    created = []
    for name, target in paths.config_files().items():
        if target.exists():
            continue
        if name == ".env":
            target.write_text('TONIE_USER=""\nTONIE_PASS=""\n', encoding="utf-8")
            try:
                target.chmod(0o600)
            except OSError:
                pass
        else:
            target.write_text(stubs[name], encoding="utf-8")
        created.append(target)

    print(f"config:  {paths.CONFIG_DIR}")
    print(f"data:    {paths.DATA_DIR}")
    if created:
        print("created:")
        for c in created:
            print(f"  {c}")
    else:
        print("everything was already in place.")
    print(f"\nNext:\n  1. put your Tonies login in {paths.ENV}")
    print("  2. run `ponie login` to check it")
    print("  3. run `ponie list` to see your tonies")
    return 0


def cmd_login(args) -> int:
    """Check the Tonies credentials in .env actually work."""
    from . import login
    return login.diagnose()


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--data-dir", default=None,
                    help="config+data directory (default: XDG dirs; or set "
                         "TONIE_HOME). Goes before the command: "
                         "ponie --data-dir DIR sync")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init", help="create the config + data dirs and starter files")
    sub.add_parser("login", help="check your Tonies credentials work")

    sub.add_parser("list", help="every creative tonie: contents, mode, room")
    p = sub.add_parser("show", help="chapters on one tonie")
    p.add_argument("tonie", help="which tonie: your name for it, a unique "
                                 "piece of that, or an id prefix")
    p = sub.add_parser("name", help="your name for a tonie, in the register")
    p.add_argument("tonie", help="the tonie to rename, by current name or id prefix")
    p.add_argument("newname", help="your new name for it")
    sub.add_parser("known", help="podcasts whose feed url is on file")
    sub.add_parser("podcasts", help="the show library and who uses what")
    TONIE_HELP = ("which tonie: your name for it, a unique piece of that, "
                  "or an id prefix. ponie list shows them.")
    p = sub.add_parser("add-podcast", help="verify a feed and save it")
    p.add_argument("podcast",
                   help="a podcast from 'ponie known' (key or piece of the "
                        "name), or a new short handle together with --url")
    p.add_argument("--url", help="the feed url; taken from known_podcasts.toml if omitted")
    p.add_argument("--name", help="display name; taken from the feed if absent")
    p.add_argument("--min-sec", type=int, help="skip episodes shorter than this")
    p.add_argument("--max-sec", type=int, help="skip episodes longer than this")
    p.add_argument("--tonie", metavar="TONIE", help="also tie it to this tonie. " + TONIE_HELP)
    p = sub.add_parser("attach", help="tie a saved show to a tonie")
    p.add_argument("podcast",
                   help="a show from the library, as 'ponie podcasts' "
                        "lists them, e.g. maus")
    p.add_argument("--tonie", metavar="TONIE", required=True, help=TONIE_HELP)
    p = sub.add_parser("detach", help="untie a show from a tonie")
    p.add_argument("podcast",
                   help="a show tied to that tonie, as 'ponie podcasts' "
                        "lists them")
    p.add_argument("--tonie", metavar="TONIE", required=True, help=TONIE_HELP)
    p = sub.add_parser(
        "sync",
        help="newest episodes onto every tonie with a podcast tied (dry run)")
    p.add_argument("tonie", nargs="?", default=None,
                   help="just this tonie. " + TONIE_HELP)
    p.add_argument("--apply", action="store_true",
                   help="actually write to the Tonie cloud. Default is a dry "
                        "run that prints the exact plan.")
    p.add_argument("--unattended", action="store_true",
                   help="cron mode: only touch mode=auto tonies (pinned and "
                        "'ask' tonies are left alone)")
    p.add_argument("--max-new", type=int, default=3,
                   help="new episodes per podcast per run")
    p = sub.add_parser("import",
                       help="bring a folder of your own audio into the library")
    p.add_argument("folder",
                   help="folder with mp3s. A subfolder name becomes the "
                        "collection; loose files go to the folder's own name.")
    p.add_argument("--collection",
                   help="collection name for loose files, instead of the "
                        "folder's name")
    p.add_argument("--apply", action="store_true",
                   help="actually import. Default is a dry run.")
    p.add_argument("--convert", action="store_true",
                   help="transcode non-mp3 to mp3 with ffmpeg")
    p.add_argument("--no-favourite", action="store_true",
                   help="let a later sync roll these off a tonie (imports are "
                        "protected by default)")
    p.add_argument("--note", default="",
                   help="note recorded against everything in this run")
    p = sub.add_parser("library", help="what the local library holds")
    p.add_argument("term", nargs="?", default=None,
                   help="a word from a title, collection or key")
    p = sub.add_parser("upload",
                       help="put library audio onto a tonie yourself")
    p.add_argument("what", nargs="+",
                   help="episode keys, search terms, or a collection name "
                        "for the whole of it (ponie library lists them)")
    p.add_argument("--tonie", metavar="TONIE", required=True, help=TONIE_HELP)
    p.add_argument("--apply", action="store_true",
                   help="actually write to the Tonie cloud. Default is a dry "
                        "run that prints the exact plan.")
    p = sub.add_parser("wipe",
                       help="empty a tonie of everything the library can put "
                            "back (chapters with no library copy stay)")
    p.add_argument("tonie", help=TONIE_HELP)
    p.add_argument("--apply", action="store_true",
                   help="actually write to the Tonie cloud. Default is a dry "
                        "run that prints the exact plan.")

    if len(sys.argv) == 1:
        ap.print_help()
        return 0
    args = ap.parse_args()
    paths.configure(args.data_dir)
    load_dotenv(paths.ENV)
    return {
        "init": cmd_init, "login": cmd_login,
        "list": cmd_list, "show": cmd_show, "name": cmd_name,
        "known": cmd_known, "podcasts": cmd_podcasts,
        "add-podcast": cmd_add_podcast, "attach": cmd_attach,
        "detach": cmd_detach, "sync": cmd_sync, "import": cmd_import,
        "library": cmd_library, "upload": cmd_upload, "wipe": cmd_wipe,
    }[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
