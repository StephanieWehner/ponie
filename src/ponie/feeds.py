"""Read podcast feeds and fetch episodes into the local library."""

from __future__ import annotations

import sys
from datetime import datetime, timezone

import feedparser
import requests

from .library import Library

UA = "ponie/0.1 (podcast archiver; +https://github.com/StephanieWehner/ponie)"
MAX_BYTES = 200 * 1024 * 1024


def _seconds(entry, data: bytes | None = None) -> float:
    raw = entry.get("itunes_duration") or ""
    if raw:
        try:
            parts = [float(p) for p in str(raw).split(":")]
            secs = 0.0
            for p in parts:
                secs = secs * 60 + p
            if secs > 0:
                return secs
        except ValueError:
            pass
    if data:
        try:
            import io
            from mutagen import File as MutagenFile

            m = MutagenFile(io.BytesIO(data))
            if m is not None and m.info and m.info.length:
                return float(m.info.length)
        except Exception:
            pass
    return 0.0


def _published(entry) -> str:
    for attr in ("published_parsed", "updated_parsed"):
        t = entry.get(attr)
        if t:
            return datetime(*t[:6], tzinfo=timezone.utc).date().isoformat()
    return datetime.now(timezone.utc).date().isoformat()


def _audio_url(entry) -> str | None:
    for link in entry.get("links", []):
        if link.get("rel") == "enclosure" and "audio" in (link.get("type") or ""):
            return link.get("href")
    for enc in entry.get("enclosures", []) or []:
        if "audio" in (enc.get("type") or ""):
            return enc.get("href")
    return None


def candidates(show: str, cfg: dict) -> list[dict]:
    """Episodes from the feed that pass the configured filters, newest first."""
    parsed = feedparser.parse(cfg["url"], agent=UA)
    if parsed.bozo and not parsed.entries:
        raise RuntimeError(f"feed {show} did not parse: {parsed.bozo_exception}")

    lo = int(cfg.get("min_sec", 0))
    hi = int(cfg.get("max_sec", 5400))
    exclude = [x.lower() for x in cfg.get("exclude", [])]

    out = []
    for e in parsed.entries:
        title = (e.get("title") or "").strip()
        if not title:
            continue
        if any(x in title.lower() for x in exclude):
            continue
        url = _audio_url(e)
        if not url:
            continue
        secs = _seconds(e)
        if secs and not (lo <= secs <= hi):
            continue
        # secs == 0 means the feed did not say. It is checked again against the
        # same bounds once the file is downloaded and can be measured, because
        # an unbounded episode on a bedtime Tonie is the thing these limits
        # exist to prevent.
        out.append(
            {
                "title": title,
                "published": _published(e),
                "url": url,
                "seconds": secs,
                "guid": e.get("id") or e.get("guid") or "",
                "summary": (e.get("summary") or "")[:400],
            }
        )

    order = str(cfg.get("sorting", "newest")).lower()
    out.sort(key=lambda c: c["published"], reverse=(order != "oldest"))
    if order == "random":
        import random

        random.shuffle(out)
    return out


def fetch(lib: Library, show: str, cand: dict, cfg: dict | None = None) -> str | None:
    """Download into the library if not already held. Returns the episode key.

    `cfg` is the show's entry from podcasts.toml. When the feed gave no
    duration the bounds cannot be applied before downloading, so they are
    applied here instead, against the measured length.
    """
    key = lib.key_for(show, cand["title"], cand["published"])
    if lib.has(key):
        return key

    try:
        r = requests.get(cand["url"], headers={"User-Agent": UA}, timeout=180, stream=True)
        r.raise_for_status()
        chunks, total = [], 0
        for chunk in r.iter_content(65536):
            total += len(chunk)
            if total > MAX_BYTES:
                print(f"  {cand['title']}: over {MAX_BYTES//1024//1024}MB, skipped", file=sys.stderr)
                return None
            chunks.append(chunk)
        data = b"".join(chunks)
    except Exception as e:
        print(f"  could not fetch {cand['title']}: {e}", file=sys.stderr)
        return None

    secs = cand["seconds"] or _seconds({}, data)
    if cfg and secs:
        lo = int(cfg.get("min_sec", 0))
        hi = int(cfg.get("max_sec", 5400))
        if not (lo <= secs <= hi):
            print(
                f"  {cand['title']}: {secs/60:.0f} min, outside "
                f"{lo/60:.0f}-{hi/60:.0f} min for {show}. The feed did not "
                "declare a duration. Not archived.",
                file=sys.stderr,
            )
            return None

    ep = lib.add(
        show=show, title=cand["title"], published=cand["published"],
        source_url=cand["url"], data=data, seconds=secs, guid=cand["guid"],
    )
    return ep.key
