#!/usr/bin/env python3
"""Tests for the Tonie sync, run against a fake cloud and a real RSS server.

These exist because the failure this system is designed to prevent - losing
audio that has no other copy - is not something you want to discover on a real
Tonie. Run them before touching the ponie package:

    python tests/test_tonies.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))            # tests/  (harness, fake_cloud, mkmp3)
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))   # src/  (the ponie package)

from fake_cloud import FakeTonieAPI
from harness import run_sync, seed_archive, seed_import, world

FAILURES = []


def check(name, cond, detail=""):
    print(f"  {'PASS' if cond else 'FAIL'}  {name}")
    if not cond:
        FAILURES.append(f"{name}: {detail}")
        if detail:
            print(f"        {detail}")


def reg(mode="auto", max_minutes=60, feeds='["news"]', tid="t1"):
    return (f'[[tonie]]\nid = "{tid}"\nname = "Drache"\nmode = "{mode}"\n'
            f'feeds = {feeds}\nmax_minutes = {max_minutes}\n')


def news(n, secs=900, prefix="Folge"):
    return {"news": [(f"{prefix} {i}", secs) for i in range(1, n + 1)]}


# ---------------------------------------------------------------------------

def test_dry_run_shows_a_plan():
    print("\ndry run on an empty Tonie shows what it would do")
    with world(news(6), reg()):
        api = FakeTonieAPI({"t1": ("Drache", [])})
        out = run_sync(api, [])
        check("proposes a plan", "would add 3" in out, out)
        check("does not also say 'nothing new'", "nothing new" not in out, out)
        check("names the episodes", out.count("  - add:") == 3, out)
        check("writes nothing to the cloud", api.calls == [], api.calls)


def test_apply_to_empty_tonie():
    print("\napply to an empty Tonie, newest first")
    with world(news(6), reg()):
        api = FakeTonieAPI({"t1": ("Drache", [])})
        run_sync(api, ["--apply"])
        check("newest episode plays first",
              api.titles("t1") == ["Folge 6", "Folge 5", "Folge 4"], api.titles("t1"))
        check("within the 60 min budget", api.seconds("t1") <= 3600, api.seconds("t1"))


def test_rolling_window():
    print("\nsecond run rolls the oldest off the back")
    with world(news(6, secs=900), reg(max_minutes=60)) as (tmp, _):
        seed_archive("news", [("Folge 1", 900), ("Folge 2", 900),
                              ("Folge 3", 900), ("Folge 4", 900)])
        api = FakeTonieAPI({"t1": ("Drache", [("Folge 1", 900), ("Folge 2", 900),
                                              ("Folge 3", 900), ("Folge 4", 900)])})
        out = run_sync(api, ["--apply"])
        titles = api.titles("t1")
        check("adds the two new ones", titles[:2] == ["Folge 6", "Folge 5"], titles)
        check("keeps newest-first throughout",
              titles == ["Folge 6", "Folge 5", "Folge 4", "Folge 3"], titles)
        check("stays inside the budget", api.seconds("t1") <= 3600, api.seconds("t1"))
        check("says what it dropped", "dropped: Folge 1" in out, out)


def test_unknown_chapter_is_never_dropped():
    print("\na chapter the archive does not hold is never removed")
    with world(news(6, secs=900), reg(max_minutes=60)):
        # Put on the Tonie from the Tonie app, or before any of this existed.
        # We have no copy, so removing it would destroy it.
        seed_archive("news", [("Folge 1", 900), ("Folge 2", 900), ("Folge 3", 900)])
        api = FakeTonieAPI({"t1": ("Drache", [("Ritterburg Hoerspiel", 900), ("Folge 1", 900),
                                              ("Folge 2", 900), ("Folge 3", 900)])})
        out = run_sync(api, ["--apply"])
        check("still there", "Ritterburg Hoerspiel" in api.titles("t1"), api.titles("t1"))
        check("says why it stayed",
              "stays put: Ritterburg Hoerspiel (not in the archive)" in out, out)
        check("never sent an empty list",
              all(c[0] != "sort" or c[2] for c in api.calls), api.calls)


def test_imported_mp3_is_never_rolled_off():
    print("\nan mp3 you imported yourself is never rolled off the back")
    with world(news(6, secs=900), reg(max_minutes=60)):
        seed_archive("news", [("Folge 1", 900), ("Folge 2", 900), ("Folge 3", 900)])
        seed_import("own", [("Benjamin Bluemchen 42", 900)])
        api = FakeTonieAPI({"t1": ("Drache", [("Benjamin Bluemchen 42", 900), ("Folge 1", 900),
                                              ("Folge 2", 900), ("Folge 3", 900)])})
        out = run_sync(api, ["--apply"])
        check("still there", "Benjamin Bluemchen 42" in api.titles("t1"), api.titles("t1"))
        check("says why it stayed",
              "stays put: Benjamin Bluemchen 42 (your own file, not from a feed)" in out, out)


def test_more_new_than_fits():
    print("\nmore new episodes than the Tonie can hold")
    with world(news(8, secs=900), reg(max_minutes=60)):
        seed_archive("news", [("Alt A", 900), ("Alt B", 900), ("Alt C", 900), ("Alt D", 900)])
        api = FakeTonieAPI({"t1": ("Drache", [("Alt A", 900), ("Alt B", 900),
                                              ("Alt C", 900), ("Alt D", 900)])})
        out = run_sync(api, ["--apply", "--max-new", "8"])
        check("never wiped", ("sort", "t1", []) not in api.calls, api.calls)
        check("respects max_minutes", api.seconds("t1") <= 3600,
              f"{api.seconds('t1')/60:.0f} min on a 60 min Tonie")
        check("reports what did not fit", "no room for:" in out, out)
        check("did not fail", "FAILED" not in out, out)


def test_dry_run_matches_apply():
    print("\nthe dry run predicts what apply actually does")
    def adds(text):
        return sorted(l.split(": ", 1)[1] for l in text.splitlines()
                      if l.strip().startswith(("- add:", "- added:")))
    with world(news(6, secs=900), reg(max_minutes=60)):
        seed_archive("news", [("Alt A", 900), ("Alt B", 900)])
        api = FakeTonieAPI({"t1": ("Drache", [("Alt A", 900), ("Alt B", 900)])})
        dry = run_sync(api, [])
    with world(news(6, secs=900), reg(max_minutes=60)):
        seed_archive("news", [("Alt A", 900), ("Alt B", 900)])
        api2 = FakeTonieAPI({"t1": ("Drache", [("Alt A", 900), ("Alt B", 900)])})
        wet = run_sync(api2, ["--apply"])
    check("same episodes added", adds(dry) == adds(wet), f"dry={adds(dry)} apply={adds(wet)}")


def test_pinned_is_untouchable():
    print("\na pinned Tonie is never written to")
    with world(news(6), reg(mode="pinned")):
        api = FakeTonieAPI({"t1": ("Drache", [("Oma erzaehlt", 900)])})
        out = run_sync(api, ["--apply"])
        check("no cloud writes", api.calls == [], api.calls)
        check("listed as left alone", "pinned" in out, out)
    print("  and a typo'd mode falls back to pinned")
    with world(news(6), reg(mode="atuo")):
        api = FakeTonieAPI({"t1": ("Drache", [("Oma erzaehlt", 900)])})
        run_sync(api, ["--apply"])
        check("no cloud writes on a typo", api.calls == [], api.calls)


def test_unattended_skips_ask():
    print("\nthe unattended cron only touches mode=auto")
    with world(news(6), reg(mode="ask")):
        api = FakeTonieAPI({"t1": ("Drache", [])})
        run_sync(api, ["--apply", "--unattended"])
        check("'ask' left alone unattended", api.calls == [], api.calls)
    with world(news(6), reg(mode="ask")):
        api = FakeTonieAPI({"t1": ("Drache", [])})
        run_sync(api, ["--apply"])
        check("'ask' writes when run by hand", api.calls != [], api.calls)


def test_upload_failure_restores():
    print("\nan upload that fails after room was made puts the content back")
    with world(news(6, secs=900), reg(max_minutes=45)):
        seed_archive("news", [("Alt A", 900), ("Alt B", 900), ("Alt C", 900)])
        api = FakeTonieAPI({"t1": ("Drache", [("Alt A", 900), ("Alt B", 900), ("Alt C", 900)])},
                           max_seconds=2700)
        api.fail_titles = {'Folge 6', 'Folge 5', 'Folge 4'}
        out = run_sync(api, ["--apply"])
        check("reports the failure", "FAILED" in out, out)
        check("nothing was lost", set(api.titles("t1")) == {"Alt A", "Alt B", "Alt C"},
              api.titles("t1"))
        check("says it put them back", "were put back" in out, out)


def test_duplicate_titles_deduped():
    print("\nthe same title in two feeds is only taken once")
    shows = {"news": [("Gleiche Folge", 600)], "other": [("Gleiche Folge", 600)]}
    with world(shows, reg(feeds='["news", "other"]', max_minutes=60)):
        api = FakeTonieAPI({"t1": ("Drache", [])})
        run_sync(api, ["--apply"])
        check("added once", api.titles("t1") == ["Gleiche Folge"], api.titles("t1"))


def test_rolled_off_episode_is_not_readded():
    print("\nan episode that rolled off a tonie is never put back by a sync")
    with world(news(6, secs=900), reg(max_minutes=60)):
        # Folge 1 and 2 were on the Tonie once and rolled off; the feed still
        # carries them. Only 5 and 6 are genuinely new.
        arch = seed_archive("news", [("Folge 1", 900), ("Folge 2", 900),
                                     ("Folge 3", 900), ("Folge 4", 900)])
        for key in list(arch.episodes):
            arch.note_used(key, "t1")
        arch.save()
        api = FakeTonieAPI({"t1": ("Drache", [("Folge 3", 900), ("Folge 4", 900)])})
        out = run_sync(api, ["--apply"])
        titles = api.titles("t1")
        check("the genuinely new ones went on", titles[:2] == ["Folge 6", "Folge 5"], titles)
        check("expunged ones stayed expunged",
              "Folge 1" not in titles and "Folge 2" not in titles, titles)
        check("not even proposed", "add: Folge 1" not in out and "add: Folge 2" not in out, out)


def test_transcoding_tonie_is_skipped():
    print("\na tonie the cloud is still transcoding is skipped, not planned on")
    with world(news(6), reg()):
        api = FakeTonieAPI({"t1": ("Drache", [("Folge 1", 900)])})
        st = api._state["t1"]
        st["chapters"][0] = st["chapters"][0].model_copy(update={"transcoding": True})
        out = run_sync(api, ["--apply"])
        check("nothing written", api.calls == [], api.calls)
        check("says why", "still processing" in out, out)


def test_attach_detach_manage_mode():
    print("\nattach sets a tonie to auto; detaching the last show pins it")
    import io
    import types
    from contextlib import redirect_stdout

    from ponie import cli as tonie
    from ponie import register as tonies_lib
    with world(news(3), reg(mode="pinned", feeds="[]")):
        with redirect_stdout(io.StringIO()):
            tonie.do_attach("news", "t1")
        t = tonies_lib.load_register()[0]
        check("show tied", t.feeds == ["news"], t.feeds)
        check("mode now auto", t.mode == "auto", t.mode)
        with redirect_stdout(io.StringIO()):
            tonie.cmd_detach(types.SimpleNamespace(podcast="news", tonie="t1"))
        t = tonies_lib.load_register()[0]
        check("show untied", t.feeds == [], t.feeds)
        check("mode back to pinned", t.mode == "pinned", t.mode)
    print("  and attach upgrades ask to auto too")
    with world(news(3), reg(mode="ask", feeds="[]")):
        with redirect_stdout(io.StringIO()):
            tonie.do_attach("news", "t1")
        t = tonies_lib.load_register()[0]
        check("ask becomes auto", t.mode == "auto", t.mode)


def test_second_sync_still_drops_the_oldest():
    print("\nafter a first write, later syncs still drop the oldest, not the newest")
    # Regression: age used to be inferred from list position, assuming the
    # cloud stores oldest-first - but our own writes store newest-first, so
    # from the second write on, every run read the list backwards and rolled
    # the NEWEST episode off (it did, on the real tonies, 2026-09-04).
    from harness import set_feed
    with world(news(4, secs=900), reg(max_minutes=60)):
        api = FakeTonieAPI({"t1": ("Drache", [])})
        run_sync(api, ["--apply", "--max-new", "8"])   # Folge 4,3,2,1: full
        set_feed("news", news(6, secs=900)["news"])    # two new appear
        out = run_sync(api, ["--apply"])
        titles = api.titles("t1")
        check("newest-first play order",
              titles == ["Folge 6", "Folge 5", "Folge 4", "Folge 3"], titles)
        check("the oldest fell off",
              "dropped: Folge 1" in out and "dropped: Folge 2" in out, out)
        check("the newest did not", "dropped: Folge 4" not in out, out)


def test_backlog_beyond_max_new_is_not_lost():
    print("\na backlog bigger than max-new is caught up, never barred forever")
    with world(news(6, secs=60), reg(max_minutes=90)):
        # Folge 1 has been on the tonie; 2-6 accumulated while the machine
        # was off. max-new 3 per run must not let the high-water mark jump
        # past 2 and 3 and bar them for good.
        arch = seed_archive("news", [("Folge 1", 60)], base_day=20)
        for key in list(arch.episodes):
            arch.note_used(key, "t1")
        arch.save()
        api = FakeTonieAPI({"t1": ("Drache", [("Folge 1", 60)])})
        run_sync(api, ["--apply"])
        run_sync(api, ["--apply"])
        check("everything caught up, in order",
              api.titles("t1") == ["Folge 6", "Folge 5", "Folge 4",
                                   "Folge 3", "Folge 2", "Folge 1"],
              api.titles("t1"))


def test_sync_only_moves_forward():
    print("\nthe window only moves forward: older unplayed episodes are not new")
    with world(news(6, secs=900), reg(max_minutes=60)):
        # Folge 6 has been on the tonie. 1-5 never were, but they are older
        # than what it has already heard, so nothing counts as new.
        arch = seed_archive("news", [("Folge 6", 900)], base_day=25)
        for key in list(arch.episodes):
            arch.note_used(key, "t1")
        arch.save()
        api = FakeTonieAPI({"t1": ("Drache", [("Folge 6", 900)])})
        out = run_sync(api, ["--apply"])
        check("nothing new", "nothing new" in out, out)
        check("tonie untouched", api.titles("t1") == ["Folge 6"], api.titles("t1"))


def test_tonie_without_feeds_left_alone():
    print("\na writable tonie with no podcast tied to it is left alone")
    with world(news(6), reg(feeds="[]")):
        api = FakeTonieAPI({"t1": ("Drache", [("Oma erzaehlt", 900)])})
        out = run_sync(api, ["--apply"])
        check("no cloud writes", api.calls == [], api.calls)
        check("says why", "no podcast tied to it" in out, out)


def test_sync_restricted_to_one_tonie():
    print("\n--only syncs that tonie and no other")
    two = reg(tid="t1") + "\n" + reg(tid="t2")
    with world(news(6), two):
        api = FakeTonieAPI({"t1": ("Drache", []), "t2": ("Baer", [])})
        run_sync(api, ["--apply", "--only", "t2"])
        check("the other stays empty", api.titles("t1") == [], api.titles("t1"))
        check("the one asked for is synced",
              api.titles("t2") == ["Folge 6", "Folge 5", "Folge 4"], api.titles("t2"))


def test_import_folder_keeps_one_copy():
    print("\nimporting a folder keeps exactly one copy of each file")
    import io
    from contextlib import redirect_stdout

    from ponie import importer as library_import
    from ponie.library import Library
    from mkmp3 import mp3_bytes
    with world({}, reg(feeds="[]")) as (tmp, _):
        src = tmp / "music" / "maerchen"
        src.mkdir(parents=True)
        (src / "01-rotkaeppchen.mp3").write_bytes(mp3_bytes(300))
        (src / "01-rotkaeppchen (Kopie).mp3").write_bytes(mp3_bytes(300))  # same bytes
        (src / "02-wolf.mp3").write_bytes(mp3_bytes(400))
        with redirect_stdout(io.StringIO()):
            found, imported, dupes = library_import.import_files(
                tmp / "music", apply=True, default_show="own")
        check("duplicate content imported once", (imported, dupes) == (2, 1),
              (found, imported, dupes))
        check("originals untouched", len(list(src.iterdir())) == 3,
              sorted(p.name for p in src.iterdir()))
        with redirect_stdout(io.StringIO()):
            found, imported, dupes = library_import.import_files(
                tmp / "music", apply=True, default_show="own")
        check("second run is a no-op", (imported, dupes) == (0, 3),
              (found, imported, dupes))
        got = Library()
        check("collection named after the subfolder",
              {e.show for e in got.episodes.values()} == {"maerchen"},
              {e.show for e in got.episodes.values()})
        check("imports are favourites",
              all(e.favourite and e.origin == "import" for e in got.episodes.values()),
              [(e.key, e.favourite, e.origin) for e in got.episodes.values()])


def test_upload_collection():
    print("\nupload a whole collection to a tonie, in order, after what is there")
    import io
    import types
    from contextlib import redirect_stdout

    from ponie import cli as tonie
    with world({}, reg(feeds="[]", mode="ask")):
        seed_import("maerchen", [("Rotkaeppchen", 300), ("Wolf und Geisslein", 400)])
        api = FakeTonieAPI({"t1": ("Drache", [("Oma erzaehlt", 900)])})
        saved, tonie.api_client = tonie.api_client, lambda: api
        try:
            with redirect_stdout(io.StringIO()) as buf:
                rc = tonie.cmd_upload(types.SimpleNamespace(
                    what=["maerchen"], tonie="t1", apply=True))
        finally:
            tonie.api_client = saved
        check("existing chapter kept, tracks appended in order",
              api.titles("t1") == ["Oma erzaehlt", "Rotkaeppchen", "Wolf und Geisslein"],
              api.titles("t1"))
        check("exits 0", rc == 0, (rc, buf.getvalue()))

    print("  and upload refuses a pinned tonie")
    with world({}, reg(feeds="[]", mode="pinned")):
        seed_import("maerchen", [("Rotkaeppchen", 300)])
        api = FakeTonieAPI({"t1": ("Drache", [])})
        saved, tonie.api_client = tonie.api_client, lambda: api
        try:
            refused = False
            with redirect_stdout(io.StringIO()):
                try:
                    tonie.cmd_upload(types.SimpleNamespace(
                        what=["maerchen"], tonie="t1", apply=True))
                except SystemExit:
                    refused = True
        finally:
            tonie.api_client = saved
        check("refused, nothing written", refused and api.calls == [], api.calls)


def test_wipe():
    print("\nwipe removes what the library holds, and only that")
    import io
    import types
    from contextlib import redirect_stdout

    from ponie import cli as tonie

    def run_wipe(api, **kw):
        saved, tonie.api_client = tonie.api_client, lambda: api
        try:
            with redirect_stdout(io.StringIO()) as buf:
                rc = tonie.cmd_wipe(types.SimpleNamespace(tonie="t1", **kw))
        finally:
            tonie.api_client = saved
        return rc, buf.getvalue()

    with world({}, reg(mode="ask", feeds="[]")):
        seed_archive("news", [("Folge 1", 900), ("Folge 2", 900)])
        api = FakeTonieAPI({"t1": ("Drache", [("Oma erzaehlt", 900),
                                              ("Folge 1", 900), ("Folge 2", 900)])})
        rc, out = run_wipe(api, apply=False)
        check("dry run writes nothing", api.calls == [], api.calls)
        check("dry run names what it must keep", "KEEP:   Oma erzaehlt" in out, out)
        rc, out = run_wipe(api, apply=True)
        check("only the unarchived chapter survives",
              api.titles("t1") == ["Oma erzaehlt"], api.titles("t1"))
        from ponie.library import Library
        got = Library()
        wiped = [e for e in got.episodes.values() if "t1" in e.used_on]
        check("wiped counts as heard", len(wiped) == 2,
              [(e.key, e.used_on) for e in got.episodes.values()])

    print("  and a fully archived tonie ends up empty")
    with world({}, reg(mode="ask", feeds="[]")):
        seed_archive("news", [("Folge 1", 900)])
        api = FakeTonieAPI({"t1": ("Drache", [("Folge 1", 900)])})
        rc, out = run_wipe(api, apply=True)
        check("empty", api.titles("t1") == [], api.titles("t1"))

    print("  and a write the cloud refuses is reported, not claimed")
    with world({}, reg(mode="ask", feeds="[]")):
        seed_archive("news", [("Folge 1", 900), ("Folge 2", 900)])

        class RefusingCloud(FakeTonieAPI):
            # The real tonie_api on an HTTP error: logs it, returns normally.
            def sort_chapter_of_tonie(self, creative_tonie, sort_list):
                self.calls.append(("sort", creative_tonie.id,
                                   [c.title for c in sort_list]))

        api = RefusingCloud({"t1": ("Drache", [("Folge 1", 900),
                                               ("Folge 2", 900)])})
        saved, tonie.api_client = tonie.api_client, lambda: api
        try:
            with redirect_stdout(io.StringIO()) as buf:
                import contextlib
                with contextlib.redirect_stderr(buf):
                    rc = tonie.cmd_wipe(types.SimpleNamespace(tonie="t1",
                                                              apply=True))
        finally:
            tonie.api_client = saved
        out = buf.getvalue()
        check("exits non-zero", rc == 1, rc)
        check("says the cloud did not take it",
              "did not take the change" in out, out)
        check("does not claim it removed them", "removed 2" not in out, out)
        from ponie.library import Library
        marked = [e.key for e in Library().episodes.values() if "t1" in e.used_on]
        check("not marked as heard", marked == [], marked)

    print("  and wipe refuses a pinned tonie")
    with world({}, reg(mode="pinned", feeds="[]")):
        seed_archive("news", [("Folge 1", 900)])
        api = FakeTonieAPI({"t1": ("Drache", [("Folge 1", 900)])})
        refused = False
        try:
            run_wipe(api, apply=True)
        except SystemExit:
            refused = True
        check("refused, nothing written", refused and api.calls == [], api.calls)


def test_untagged_overlong_episode_rejected():
    print("\nan overlong episode with no declared duration is refused")
    podcasts = None  # built by the harness with max_sec 5400; override below
    with world({"news": [("Riesenspezial", 2400)]}, reg(max_minutes=60)) as (tmp, base):
        (tmp / "podcasts.toml").write_text(
            f'[news]\nurl = "{base}/news.xml"\nmin_sec = 180\nmax_sec = 1200\n',
            encoding="utf-8")
        api = FakeTonieAPI({"t1": ("Drache", [])})
        run_sync(api, ["--apply"])
        check("40 min episode kept off a 20 min cap", api.titles("t1") == [], api.titles("t1"))


if __name__ == "__main__":
    for fn in [v for k, v in sorted(globals().items()) if k.startswith("test_")]:
        fn()
    print()
    if FAILURES:
        print(f"{len(FAILURES)} FAILED")
        for f in FAILURES:
            print(f"  - {f}")
        sys.exit(1)
    print("all green")
