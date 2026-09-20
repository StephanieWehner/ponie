"""A faithful fake of the Tonie cloud, so the sync logic can be tested without
credentials and without risking a real Tonie.

Modelled on the real tonie_api (v0.1.2) semantics, which are what the sync code
has to be correct against:

  * ``get_all_creative_tonies()`` returns fresh objects each call. Mutating one
    does not change the cloud.
  * ``upload_file_to_tonie()`` APPENDS a chapter to the end of the list.
  * ``sort_chapter_of_tonie(tonie, list)`` SETS the chapter list wholesale.
    Chapters left out of the list are deleted. This is what makes a subset
    PATCH a removal, and it is the sharpest edge in the whole system.
  * The chapter list is the play order: index 0 plays first.
  * The real cloud enforces maxChapters and maxSeconds. Exceeding either is an
    error, not a silent truncation.
"""

from __future__ import annotations

from datetime import datetime, timezone

from tonie_api.models import Chapter, Config, CreativeTonie


class CloudError(RuntimeError):
    """What the real cloud does when you ask for something impossible."""


class FakeTonieAPI:
    def __init__(self, tonies, max_chapters=99, max_seconds=5400):
        # tonies: {id: (name, [(title, seconds), ...])}
        self._state = {}
        for tid, (name, chapters) in tonies.items():
            self._state[tid] = {
                "name": name,
                "chapters": [
                    Chapter(id=f"{tid}-ch{i}", title=t, file=f"file-{tid}-{i}",
                            seconds=float(s), transcoding=False)
                    for i, (t, s) in enumerate(chapters)
                ],
            }
        self.max_chapters = max_chapters
        self.max_seconds = max_seconds
        self.calls = []          # every mutating call, in order
        self._next_id = 1000
        self.fail_titles = set()       # uploads of these titles raise, to test recovery
        self._uploads = 0

    # -- helpers used by tests ------------------------------------------

    def titles(self, tid):
        """Play order, first chapter first."""
        return [c.title for c in self._state[tid]["chapters"]]

    def seconds(self, tid):
        return sum(c.seconds for c in self._state[tid]["chapters"])

    # -- the API surface the sync code uses -----------------------------

    def get_config(self):
        return Config(
            locales=["de"], unicodeLocales=["de"], maxChapters=self.max_chapters,
            maxSeconds=self.max_seconds, maxBytes=200 * 1024 * 1024,
            accepts=["audio/mpeg"], stageWarning=False, paypalClientId="",
            ssoEnabled=False,
        )

    def get_all_creative_tonies(self):
        out = []
        for tid, st in self._state.items():
            present = sum(c.seconds for c in st["chapters"])
            out.append(
                CreativeTonie(
                    id=tid, householdId="hh1", name=st["name"], imageUrl="",
                    secondsRemaining=float(self.max_seconds - present),
                    secondsPresent=float(present),
                    chaptersRemaining=self.max_chapters - len(st["chapters"]),
                    chaptersPresent=len(st["chapters"]),
                    transcoding=False,
                    lastUpdate=datetime.now(timezone.utc),
                    # fresh copies: the caller must not be able to mutate us
                    chapters=[c.model_copy() for c in st["chapters"]],
                )
            )
        return out

    def upload_file_to_tonie(self, creative_tonie, file, title):
        st = self._state[creative_tonie.id]
        self.calls.append(("upload", creative_tonie.id, title))
        self._uploads += 1
        if title in self.fail_titles:
            raise CloudError(f"upload of {title!r} failed (simulated)")

        from mutagen.mp3 import MP3
        try:
            secs = float(MP3(str(file)).info.length)
        except Exception:
            secs = 900.0

        if len(st["chapters"]) + 1 > self.max_chapters:
            raise CloudError(f"too many chapters on {creative_tonie.id}")
        if sum(c.seconds for c in st["chapters"]) + secs > self.max_seconds:
            raise CloudError(f"not enough room on {creative_tonie.id}")

        self._next_id += 1
        st["chapters"].append(
            Chapter(id=f"new-{self._next_id}", title=title,
                    file=f"file-new-{self._next_id}", seconds=secs,
                    transcoding=False)
        )

    def sort_chapter_of_tonie(self, creative_tonie, sort_list):
        st = self._state[creative_tonie.id]
        self.calls.append(("sort", creative_tonie.id, [c.title for c in sort_list]))

        known = {c.id: c for c in st["chapters"]}
        wanted = [c.id for c in sort_list]
        unknown = [i for i in wanted if i not in known]
        if unknown:
            raise CloudError(f"unknown chapter ids: {unknown}")
        if len(set(wanted)) != len(wanted):
            raise CloudError("duplicate chapter ids in sort list")
        # The list is set wholesale. Anything left out is gone.
        st["chapters"] = [known[i] for i in wanted]
