"""Where ponie keeps your files.

Two kinds of location, deliberately separate:

* **config** - small, hand-editable: ``tonies.toml``, ``podcasts.toml``,
  ``known_podcasts.toml`` and the ``.env`` with your credentials.
* **data** - large, generated: the downloaded audio ``library/``, pre-write
  ``digest/`` snapshots and reports, and ``logs/``.

By default these follow the XDG base-directory spec:

    config -> ~/.config/ponie/
    data   -> ~/.local/share/ponie/

Override with either, in order of precedence:

    1. ``--data-dir PATH`` on any command  (or ``configure(data_dir=...)``)
    2. the ``TONIE_HOME`` environment variable

When one of those is given, EVERYTHING lives flat under that single directory
(``PATH/tonies.toml``, ``PATH/library/`` ...) - the simplest thing for a
self-contained checkout or a cron job. Every path below is recomputed by
``configure()``; nothing is bound to the location of this source file, so an
installed package writes to your home, never next to its own code.
"""

from __future__ import annotations

import os
from pathlib import Path

APP = "ponie"

# These are (re)assigned by configure(); the call at import gives sensible
# defaults so `from ponie import paths` works before main() runs. Consumers
# must read `paths.REGISTER` (etc.) at call time, never bind the value at
# import, so a later configure() (a --data-dir run, or a test) is honoured.
CONFIG_DIR: Path
DATA_DIR: Path
REGISTER: Path        # tonies.toml   - the register / write-gate
PODCASTS: Path        # podcasts.toml - the saved show library
KNOWN: Path           # known_podcasts.toml - name -> feed phone-book
ENV: Path             # .env - TONIE_USER / TONIE_PASS
LIBRARY_ROOT: Path    # library/ - the downloaded audio archive
INDEX: Path           # library/index.json
DIGEST_DIR: Path      # digest/ - reports and pre-write snapshots
LOGS_DIR: Path        # logs/
INBOX_DIR: Path       # inbox/ - drop folder for `import`


def _xdg(var: str, *fallback: str) -> Path:
    val = os.environ.get(var)
    base = Path(val) if val else Path.home().joinpath(*fallback)
    return base / APP


def configure(data_dir: str | os.PathLike | None = None) -> None:
    """Resolve every path. Precedence: explicit ``data_dir`` > ``TONIE_HOME``
    env > XDG defaults. A single given home holds config and data flat."""
    global CONFIG_DIR, DATA_DIR, REGISTER, PODCASTS, KNOWN, ENV
    global LIBRARY_ROOT, INDEX, DIGEST_DIR, LOGS_DIR, INBOX_DIR

    home = data_dir or os.environ.get("TONIE_HOME")
    if home:
        root = Path(home).expanduser()
        CONFIG_DIR = DATA_DIR = root
    else:
        CONFIG_DIR = _xdg("XDG_CONFIG_HOME", ".config")
        DATA_DIR = _xdg("XDG_DATA_HOME", ".local", "share")

    REGISTER = CONFIG_DIR / "tonies.toml"
    PODCASTS = CONFIG_DIR / "podcasts.toml"
    KNOWN = CONFIG_DIR / "known_podcasts.toml"
    ENV = CONFIG_DIR / ".env"

    LIBRARY_ROOT = DATA_DIR / "library"
    INDEX = LIBRARY_ROOT / "index.json"
    DIGEST_DIR = DATA_DIR / "digest"
    LOGS_DIR = DATA_DIR / "logs"
    INBOX_DIR = DATA_DIR / "inbox"


def config_files() -> dict[str, Path]:
    """The four config locations, for `ponie init` and diagnostics."""
    return {"tonies.toml": REGISTER, "podcasts.toml": PODCASTS,
            "known_podcasts.toml": KNOWN, ".env": ENV}


# Bind defaults at import.
configure()
