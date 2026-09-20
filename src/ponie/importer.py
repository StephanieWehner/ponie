#!/usr/bin/env python3
"""Bring audio you already have into the library.

Drop files into `inbox/` and run this. They become library episodes exactly like
podcast episodes, which means `tonies_restore.py` can put them on a Tonie, they
survive a rolling window, and they are recorded in `library/index.json`.

This is how the mp3s you already have stop existing in only one place. Once
imported they are also protected from the rolling window: a sync will never
roll one off the back of a Tonie, because it cannot be fetched again.

    inbox/hoerspiele/rotkaeppchen.mp3   ->  show "hoerspiele"
    inbox/lied.mp3                      ->  show "own"

Nothing is deleted, ever. Files are copied into the library and the original is
moved to `inbox/_imported/` so you can see what has been dealt with. Use --move
if you would rather not keep two copies.

    library_import.py                  dry run, says what it found
    library_import.py --apply          import
    library_import.py --apply --move   import without leaving the original
    library_import.py --apply --convert   transcode non-mp3 via ffmpeg first
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from . import paths
from .library import Library, slug

DONE_NAME = "_imported"   # subfolder of the inbox holding dealt-with originals

AUDIO = {".mp3", ".m4a", ".m4b", ".aac", ".ogg", ".oga", ".opus", ".wav", ".flac", ".wma"}
# The Tonie cloud is picky. mp3 is the safe bet; the rest may be rejected on
# upload, which is why --convert exists.
SAFE = {".mp3"}


def have_ffmpeg() -> bool:
    return shutil.which("ffmpeg") is not None


def probe(path: Path) -> tuple[str, float, str]:
    """Return (title, seconds, published). Tags first, filename as fallback."""
    title, seconds, published = "", 0.0, ""
    try:
        from mutagen import File as MutagenFile

        m = MutagenFile(path, easy=True)
        if m is not None:
            if m.info and getattr(m.info, "length", 0):
                seconds = float(m.info.length)
            tags = getattr(m, "tags", None) or {}
            for key in ("title", "TIT2"):
                v = tags.get(key)
                if v:
                    title = str(v[0] if isinstance(v, list) else v).strip()
                    break
            for key in ("date", "originaldate", "year"):
                v = tags.get(key)
                if v:
                    published = str(v[0] if isinstance(v, list) else v).strip()[:10]
                    break
    except Exception:
        pass

    if not title:
        title = path.stem.replace("_", " ").replace("-", " ").strip()
        title = " ".join(title.split())
        # Only fix a wholly lowercase filename, and only the first letter.
        # Title-casing every word mangles German ("Der Wolf Und Die Sieben").
        if title and title == title.lower():
            title = title[0].upper() + title[1:]
    if not published or len(published) < 4:
        published = datetime.fromtimestamp(
            path.stat().st_mtime, tz=timezone.utc
        ).date().isoformat()
    if len(published) == 4:
        published = f"{published}-01-01"
    return title, seconds, published


def convert_file(path: Path) -> Path | None:
    out = Path(tempfile.mkdtemp()) / (path.stem + ".mp3")
    try:
        subprocess.run(
            ["ffmpeg", "-nostdin", "-loglevel", "error", "-y",
             "-i", str(path), "-codec:a", "libmp3lame", "-q:a", "4", str(out)],
            check=True, timeout=900,
        )
        return out if out.exists() and out.stat().st_size else None
    except Exception as e:
        print(f"  conversion failed: {e}", file=sys.stderr)
        return None


def find_files(root: Path, skip: Path | None = None) -> list[Path]:
    if not root.exists():
        return []
    return sorted(
        p for p in root.rglob("*")
        if p.is_file() and p.suffix.lower() in AUDIO
        and not (skip is not None and skip in p.parents)
    )


def show_for(path: Path, root: Path, default: str) -> str:
    rel = path.relative_to(root)
    return slug(rel.parts[0]) if len(rel.parts) > 1 else default


def import_files(root: Path, *, apply: bool, convert: bool = False,
                 favourite: bool = True, note: str = "", default_show: str = "own",
                 skip: Path | None = None, finish=None) -> tuple[int, int, int]:
    """Import every audio file under `root` into the library.

    Returns (found, imported, duplicates). The library keeps exactly one copy
    of any audio content: a file whose bytes are already indexed is reported
    and skipped, whatever it is called or where it lies. A subfolder name
    becomes the collection; loose files go to `default_show`.

    `finish(path, digest)` is called after each successful import to deal with
    the original; None leaves it exactly where it is.
    """
    files = find_files(root, skip=skip)
    archive = Library()
    imported = dupes = 0
    seen_sha: set[str] = set()      # so the dry run flags in-run duplicates too

    for path in files:
        show = show_for(path, root, default_show)
        title, seconds, published = probe(path)
        ext = path.suffix.lower()
        size_mb = path.stat().st_size / 1024 / 1024
        mins = seconds / 60 if seconds else 0

        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        dupe = archive.by_sha(digest)
        if dupe or digest in seen_sha:
            where = dupe.key if dupe else "another file in this run"
            print(f"- {path.name}: same content as {where}, skipped")
            dupes += 1
            continue
        seen_sha.add(digest)

        flag = "" if ext in SAFE else "  [not mp3, may be rejected on upload]"
        print(f"- {show}/{title}  ({mins:.0f} min, {size_mb:.0f} MB){flag}")

        if not apply:
            continue

        src, tmpdir = path, None
        if ext not in SAFE and convert:
            if not have_ffmpeg():
                print("  ffmpeg not installed, importing as-is", file=sys.stderr)
            else:
                converted = convert_file(path)
                if converted:
                    src, tmpdir = converted, converted.parent
                    ext = ".mp3"
                    print("  converted to mp3")

        ep = archive.add(
            show=show, title=title, published=published,
            source_url=f"file://{path.name}", data=src.read_bytes(),
            seconds=seconds, origin="import",
            favourite=favourite, note=note, suffix=ext,
        )
        imported += 1

        if tmpdir:
            shutil.rmtree(tmpdir, ignore_errors=True)
        if finish is not None:
            finish(path, digest)
        print(f"  -> {ep.key}")

    if apply:
        archive.save()
    return len(files), imported, dupes


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default=None,
                    help="config+data directory (default: XDG; or set TONIE_HOME)")
    ap.add_argument("--apply", action="store_true", help="actually import. Default is a dry run.")
    ap.add_argument("--move", action="store_true", help="do not keep the original in inbox/_imported")
    ap.add_argument("--convert", action="store_true", help="transcode non-mp3 to mp3 with ffmpeg")
    ap.add_argument("--no-favourite", action="store_true",
                    help="do not mark imports as favourites (they are by default)")
    ap.add_argument("--note", default="", help="note recorded against everything in this run")
    args = ap.parse_args()
    paths.configure(args.data_dir)

    inbox = paths.INBOX_DIR
    done = inbox / DONE_NAME
    inbox.mkdir(parents=True, exist_ok=True)

    def finish(path: Path, digest: str) -> None:
        if args.move:
            path.unlink()
        else:
            dest = done / path.relative_to(inbox)
            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.exists():
                dest = dest.with_name(f"{dest.stem}-{digest[:8]}{dest.suffix}")
            shutil.move(str(path), str(dest))

    found, imported, skipped = import_files(
        inbox, apply=args.apply, convert=args.convert,
        favourite=not args.no_favourite, note=args.note,
        skip=done, finish=finish,
    )
    if not found:
        print(f"nothing to import. Drop audio into {inbox}/ and run this again.")
        print("A subfolder name becomes the collection name; loose files go to 'own'.")
        return 0

    if args.apply:
        archive = Library()
        mb = archive.disk_bytes() / 1024 / 1024
        print(f"\nimported {imported}, skipped {skipped}. "
              f"Archive now {len(archive.episodes)} episodes, {mb:.0f} MB.")
        if not args.move:
            print(f"Originals moved to {done}/ - delete them yourself when happy.")
        print("\nPut one on a Tonie with:")
        print("  ponie upload <collection or key> --tonie <tonie>")
    else:
        print(f"\n{found} file(s) found. Dry run: nothing imported.")
        print("Re-run with --apply.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
