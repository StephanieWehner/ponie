"""Shared loading and safety rules for the Tonie scripts.

The one invariant this module exists to enforce: a Tonie is writable only if
the register says so explicitly. Missing, malformed, misspelled or absent all
resolve to pinned. There is no path where a parse problem becomes a write.
"""

from __future__ import annotations

import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from . import paths

WRITABLE_MODES = {"auto", "ask"}   # 'ask' still needs an explicit go
AUTO_MODES = {"auto"}              # only these are written unattended


def __getattr__(name: str):
    """Keep `register.REGISTER` / `.LIBRARY` / `.KNOWN` working and always
    reflecting the current --data-dir. The real locations live in `paths`."""
    lookup = {"REGISTER": "REGISTER", "LIBRARY": "PODCASTS", "KNOWN": "KNOWN"}
    if name in lookup:
        return getattr(paths, lookup[name])
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


@dataclass
class Tonie:
    id: str
    name: str = ""
    looks_like: str = ""
    mode: str = "pinned"
    feeds: list[str] = field(default_factory=list)
    max_minutes: int = 90
    note: str = ""

    @property
    def pinned(self) -> bool:
        return self.mode not in WRITABLE_MODES

    @property
    def auto(self) -> bool:
        return self.mode in AUTO_MODES


def _load(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        with path.open("rb") as fh:
            return tomllib.load(fh)
    except tomllib.TOMLDecodeError as e:
        # A broken register must never degrade into "no restrictions".
        print(f"FATAL: {path.name} does not parse: {e}", file=sys.stderr)
        print("Refusing to continue. Nothing was touched.", file=sys.stderr)
        raise SystemExit(2)


def load_register() -> list[Tonie]:
    raw = _load(paths.REGISTER)
    tonies = []
    for entry in raw.get("tonie", []):
        tid = str(entry.get("id", "")).strip()
        if not tid:
            print("WARN: register entry with no id, skipped", file=sys.stderr)
            continue
        mode = str(entry.get("mode", "pinned")).strip().lower()
        if mode not in {"pinned", "ask", "auto"}:
            print(
                f"WARN: tonie {tid} has unrecognised mode {mode!r}, "
                "treating as pinned",
                file=sys.stderr,
            )
            mode = "pinned"
        if "wipe" in entry:
            print(
                f"WARN: tonie {tid} sets 'wipe'. That setting no longer exists: "
                "syncing never wipes, it rolls the oldest off the back. "
                "Delete the line.",
                file=sys.stderr,
            )
        tonies.append(
            Tonie(
                id=tid,
                name=str(entry.get("name", "")),
                looks_like=str(entry.get("looks_like", "")),
                mode=mode,
                feeds=list(entry.get("feeds", [])),
                max_minutes=int(entry.get("max_minutes", 90)),
                note=str(entry.get("note", "")),
            )
        )
    return tonies


def load_library() -> dict:
    return _load(paths.PODCASTS)


def load_known() -> dict:
    return _load(paths.KNOWN)


def writable_ids(register: list[Tonie], unattended: bool) -> set[str]:
    """The allow-list. Built from the register only, never from the cloud."""
    if unattended:
        return {t.id for t in register if t.auto}
    return {t.id for t in register if not t.pinned}


def assert_writable(tonie_id: str, allowed: set[str]) -> None:
    """Last line of defence, checked immediately before every write."""
    if tonie_id not in allowed:
        raise RuntimeError(
            f"refusing to write to tonie {tonie_id}: not in the allow-list. "
            "This is the guard working, not a bug."
        )


def cloud_limits(api) -> tuple[int, int]:
    """maxChapters and maxSeconds from the cloud, read defensively.

    The library's get_config() validates the reply against a model stricter
    than the live API: fields the model requires have since been dropped from
    the service (paypalClientId, seen 2026-08-30), which turns a cosmetic API
    change into a crash. Only two values are actually needed, so read the raw
    reply and take those. The fake cloud in tests has no raw endpoint and its
    model always validates, so it keeps the typed path.
    """
    get_raw = getattr(api, "_get", None)
    if get_raw is None:
        cfg = api.get_config()
        return (cfg.maxChapters or 99, cfg.maxSeconds or 5400)
    raw = get_raw("config")
    return (int(raw.get("maxChapters") or 99), int(raw.get("maxSeconds") or 5400))


def write_snapshot(tonies, digest_dir: Path, tag: str = "") -> Path:
    """Record exactly what every Tonie holds, before anything is written.

    The Tonie cloud has no undo and no history. When a write goes wrong this
    file is the only description of what was there, so it is written before
    every apply, not just by the inventory script.
    """
    import json
    from datetime import datetime

    digest_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d")
    name = f"tonies-snapshot-{stamp}{'-' + tag if tag else ''}.json"
    path = digest_dir / name
    path.write_text(
        json.dumps(
            [
                {
                    "id": t.id,
                    "name": t.name,
                    "secondsPresent": t.secondsPresent,
                    "secondsRemaining": t.secondsRemaining,
                    "chaptersPresent": t.chaptersPresent,
                    "lastUpdate": t.lastUpdate.isoformat() if t.lastUpdate else None,
                    "chapters": [
                        {"id": c.id, "title": c.title, "seconds": c.seconds, "file": c.file}
                        for c in t.chapters
                    ],
                }
                for t in tonies
            ],
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return path


def describe_error(exc: BaseException) -> str:
    """An exception's message, with the HTTP response body if it has one.

    S3 and the Tonie cloud both put the actual reason in the body -
    '<Code>EntityTooLarge</Code>' says more than '400 Bad Request' - and
    requests' raise_for_status drops it. Seen 2026-08-30, when uploads
    failed with a bare 400 and nothing to go on.
    """
    resp = getattr(exc, "response", None)
    body = (getattr(resp, "text", "") or "").strip()
    return f"{exc} :: {body[:300]}" if body else str(exc)


def assert_restorable(chapters, archive) -> None:
    """Refuse to remove a chapter whose audio we do not hold.

    Removing a chapter from the Tonie cloud destroys it. That is acceptable
    only for something we can put back from the archive, so this is checked
    immediately before every removal, however the plan was arrived at.
    """
    orphans = [c.title for c in chapters if archive.held_by_title(c.title) is None]
    if orphans:
        raise RuntimeError(
            "refusing to remove chapters that are not in the archive: "
            + ", ".join(repr(o) for o in orphans)
            + ". They could not be put back. This is the guard working, not a bug."
        )
