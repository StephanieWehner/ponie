"""An isolated world for the Tonie scripts: a real RSS server, a fake cloud,
and a temporary library. Nothing here touches the real filesystem or network.
"""

from __future__ import annotations

import contextlib
import http.server
import shutil
import tempfile
import threading
from email.utils import format_datetime
from datetime import datetime, timezone, timedelta
from pathlib import Path

from ponie import paths
from ponie import sync as tonies_sync
from mkmp3 import mp3_bytes


class _Handler(http.server.BaseHTTPRequestHandler):
    shows: dict = {}

    def log_message(self, *a):        # keep the test output clean
        pass

    def do_GET(self):
        path = self.path.lstrip("/")
        if path.endswith(".xml"):
            body = _rss(path[:-4], self.shows[path[:-4]]).encode("utf-8")
            ctype = "application/rss+xml"
        elif path.endswith(".mp3"):
            show, idx = path[:-4].rsplit("-", 1)
            body = mp3_bytes(self.shows[show][int(idx)][1])
            ctype = "audio/mpeg"
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _rss(show: str, episodes: list[tuple[str, float]]) -> str:
    items = []
    base = datetime(2026, 8, 20, tzinfo=timezone.utc)
    for i, (title, secs) in enumerate(episodes):
        when = base + timedelta(days=i)
        items.append(f"""
    <item>
      <title>{title}</title>
      <guid>{show}-{i}</guid>
      <pubDate>{format_datetime(when)}</pubDate>
      <itunes:duration>{int(secs)}</itunes:duration>
      <enclosure url="{_Handler.base_url}/{show}-{i}.mp3" type="audio/mpeg" length="1"/>
    </item>""")
    return f"""<?xml version="1.0"?>
<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd">
  <channel><title>{show}</title>{''.join(items)}
  </channel>
</rss>"""


@contextlib.contextmanager
def world(shows: dict, register: str, podcasts: str = None):
    """shows: {feed_key: [(title, seconds), ...]}, newest LAST."""
    tmp = Path(tempfile.mkdtemp(prefix="tonietest-"))
    _Handler.shows = shows

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    _Handler.base_url = f"http://127.0.0.1:{srv.server_port}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    if podcasts is None:
        podcasts = "\n".join(
            f'[{k}]\nurl = "{_Handler.base_url}/{k}.xml"\nmin_sec = 0\nmax_sec = 5400\n'
            for k in shows
        )

    # config + data both live flat under tmp (paths.configure with a home set).
    (tmp / "tonies.toml").write_text(register, encoding="utf-8")
    (tmp / "podcasts.toml").write_text(podcasts, encoding="utf-8")

    paths.configure(tmp)
    try:
        yield tmp, _Handler.base_url
    finally:
        paths.configure()          # back to the real XDG defaults
        srv.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)


def set_feed(show: str, episodes: list[tuple[str, float]]):
    """Change what a feed publishes mid-test, as time passing would."""
    _Handler.shows[show] = episodes


def run_sync(api, argv):
    """Drive ponie sync's main() against a fake cloud. Returns the log text.

    main() re-resolves paths from --data-dir, so pass the world's temp dir back
    in to keep it pointed at the same isolated config+library."""
    import io, sys
    from contextlib import redirect_stdout

    argv = ["--data-dir", str(paths.DATA_DIR)] + argv
    saved_argv, saved_client = sys.argv, tonies_sync.api_client
    sys.argv = ["ponie-sync"] + argv
    tonies_sync.api_client = lambda: api
    buf = io.StringIO()
    try:
        with redirect_stdout(buf):
            tonies_sync.main()
    finally:
        sys.argv, tonies_sync.api_client = saved_argv, saved_client
    return buf.getvalue()


def seed_archive(show: str, episodes: list[tuple[str, float]], base_day: int = 1):
    """Put episodes straight into the archive, as if an earlier run had
    fetched them. Used to set up a Tonie whose contents are restorable."""
    from ponie.library import Library
    lib = Library()
    for i, (title, secs) in enumerate(episodes):
        lib.add(
            show=show, title=title, published=f"2026-08-{base_day + i:02d}",
            source_url="http://test/x.mp3", data=mp3_bytes(secs), seconds=secs,
        )
    lib.save()
    return lib


def seed_import(show: str, episodes: list[tuple[str, float]]):
    """Put your own mp3s into the archive, the way library_import.py does."""
    from ponie.library import Library
    lib = Library()
    for i, (title, secs) in enumerate(episodes):
        lib.add(
            show=show, title=title, published=f"2026-01-{i + 1:02d}",
            source_url=f"file://{title}.mp3", data=mp3_bytes(secs), seconds=secs,
            origin="import", favourite=True,
        )
    lib.save()
    return lib
