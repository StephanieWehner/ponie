"""The local episode archive.

Everything that ever goes onto a Tonie is downloaded here first and stays here.
Two reasons. The Tonie cloud is not a storage service and gives no way to get a
file back once a chapter is gone, so the archive is what makes an episode
resurrectable as a favourite months later. And a rolling window needs the audio
on hand, because an episode pushed off a Tonie can only come back if we still
have it.

Layout:

    library/
      <show>/
        2026-08-28--der-tag-der-dinosaurier.mp3
      index.json

The index is the record: what we have, where it came from, how long it is, and
which Tonies it has been on.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass, asdict, field, fields
from datetime import datetime, timezone
from pathlib import Path

from . import paths


def norm_title(text: str) -> str:
    """Titles as compared, everywhere. The cloud's copy of a title and ours
    must compare equal even if one side changes case, spacing or Unicode
    normal form along the way."""
    return unicodedata.normalize("NFC", text).strip().lower()


def slug(text: str, limit: int = 60) -> str:
    text = unicodedata.normalize("NFKD", text)
    text = text.encode("ascii", "ignore").decode()
    text = re.sub(r"[^\w\s-]", "", text).strip().lower()
    text = re.sub(r"[\s_-]+", "-", text)
    return text[:limit].strip("-") or "untitled"


@dataclass
class Episode:
    key: str                    # show/slug, stable identity
    show: str
    title: str
    published: str              # ISO date, best effort
    seconds: float
    path: str                   # relative to the data directory
    source_url: str
    guid: str = ""
    sha256: str = ""
    added: str = ""
    used_on: list[str] = field(default_factory=list)   # tonie ids it has been on
    favourite: bool = False     # never prune this one
    origin: str = "feed"        # "feed" or "import"
    note: str = ""

    @property
    def file(self) -> Path:
        return paths.DATA_DIR / self.path

    @property
    def minutes(self) -> float:
        return self.seconds / 60


class Library:
    def __init__(self) -> None:
        paths.LIBRARY_ROOT.mkdir(parents=True, exist_ok=True)
        self.episodes: dict[str, Episode] = {}
        if paths.INDEX.exists():
            raw = json.loads(paths.INDEX.read_text(encoding="utf-8"))
            known = {f.name for f in fields(Episode)}
            for k, v in raw.get("episodes", {}).items():
                # tolerate an index written by an older or newer version
                self.episodes[k] = Episode(**{a: b for a, b in v.items() if a in known})

    def save(self) -> None:
        paths.INDEX.parent.mkdir(parents=True, exist_ok=True)
        paths.INDEX.write_text(
            json.dumps(
                {
                    "updated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "episodes": {k: asdict(e) for k, e in self.episodes.items()},
                },
                indent=2,
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

    # -- lookup ------------------------------------------------------------

    def has(self, key: str) -> bool:
        return key in self.episodes and self.episodes[key].file.exists()

    def get(self, key: str) -> Episode | None:
        return self.episodes.get(key)

    def for_show(self, show: str) -> list[Episode]:
        return sorted(
            (e for e in self.episodes.values() if e.show == show),
            key=lambda e: e.published,
            reverse=True,
        )

    def held_by_title(self, title: str) -> Episode | None:
        """The archived episode matching a Tonie chapter title, if we hold the
        audio for it.

        This is what decides whether a chapter may be rolled off the back. A
        chapter we cannot re-upload is a chapter we must not remove: the Tonie
        cloud has no undo, so dropping it destroys the only copy. Home
        recordings and anything added through the Tonie app land here.
        """
        want = norm_title(title)
        for e in self.episodes.values():
            if norm_title(e.title) == want and e.file.exists():
                return e
        return None

    def previously_on(self, title: str, tonie_id: str) -> bool:
        """Whether an episode with this title has ever been on that Tonie.

        Rolled-off episodes stay in the index, and their feed usually still
        carries them, so without this check the rolling window would put
        back on the front what it just rolled off the back. Expunged is
        expunged: the episode stays in the library, and going back onto the
        Tonie is a deliberate act (tonie.py upload), never the sync's idea.
        """
        want = norm_title(title)
        return any(
            norm_title(e.title) == want and tonie_id in e.used_on
            for e in self.episodes.values()
        )

    def high_water(self, show: str, tonie_id: str) -> str:
        """Publish date of the newest episode of `show` ever on that Tonie,
        or "" if none was.

        The rolling window only moves forward. Without this, a Tonie whose
        recent episodes have all been heard would be topped up from the
        show's backlog, replacing newer content with older on every run even
        when the feed has published nothing. Older episodes stay reachable
        by hand (tonie.py upload); they are just never the sync's idea of
        new."""
        dates = [
            e.published for e in self.episodes.values()
            if e.show == show and tonie_id in e.used_on
        ]
        return max(dates, default="")

    def search(self, term: str) -> list[Episode]:
        t = term.lower()
        return [
            e for e in self.episodes.values()
            if t in e.title.lower() or t in e.show.lower() or t in e.key.lower()
        ]

    # -- writing -----------------------------------------------------------

    def key_for(self, show: str, title: str, published: str) -> str:
        return f"{show}/{published[:10]}--{slug(title)}"

    def add(
        self, *, show: str, title: str, published: str, source_url: str,
        data: bytes, seconds: float, guid: str = "", origin: str = "feed",
        favourite: bool = False, note: str = "", suffix: str = ".mp3",
    ) -> Episode:
        key = self.key_for(show, title, published)
        rel = Path("library") / show / f"{published[:10]}--{slug(title)}{suffix}"
        dest = paths.DATA_DIR / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)

        ep = Episode(
            key=key, show=show, title=title, published=published[:10],
            seconds=seconds, path=str(rel), source_url=source_url, guid=guid,
            sha256=hashlib.sha256(data).hexdigest(),
            added=datetime.now(timezone.utc).date().isoformat(),
            origin=origin, favourite=favourite, note=note,
        )
        self.episodes[key] = ep
        return ep

    def note_used(self, key: str, tonie_id: str) -> None:
        ep = self.episodes.get(key)
        if ep and tonie_id not in ep.used_on:
            ep.used_on.append(tonie_id)

    # -- housekeeping ------------------------------------------------------

    def disk_bytes(self) -> int:
        return sum(
            f.stat().st_size
            for f in paths.LIBRARY_ROOT.rglob("*")
            if f.is_file() and f.suffix.lower() != ".json"
        )

    def by_sha(self, digest: str) -> Episode | None:
        return next((e for e in self.episodes.values() if e.sha256 == digest), None)

    def prunable(self, show: str, keep: int, on_tonies: set[str] | None = None) -> list[Episode]:
        """Oldest episodes of a show beyond `keep`, excluding favourites,
        imports, and anything currently on a Tonie. Nothing is ever deleted
        automatically; this only reports candidates.

        `on_tonies` is the set of chapter titles currently on the Tonies, from
        a fresh inventory. Without it this cannot honour the last exclusion, so
        it refuses to guess and treats everything as protected.
        """
        if on_tonies is None:
            return []
        live = {t.strip().lower() for t in on_tonies}
        out = []
        for e in self.for_show(show)[keep:]:
            if e.favourite or e.origin == "import":
                continue          # imports are never re-downloadable
            if e.title.strip().lower() in live:
                continue          # still on a Tonie, deleting it breaks restore
            out.append(e)
        return out
