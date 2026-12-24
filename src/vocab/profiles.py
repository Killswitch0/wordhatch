"""Follow the profile that is open in Anki. Nothing here writes to Anki or switches its profile."""

from threading import Lock

from . import storage, sync
from .anki import AnkiReadError


class ProfileWatch:
    def __init__(self, database, reader, anki_lock):
        self.database, self.reader, self.anki_lock = database, reader, anki_lock
        self.asking = Lock()
        self.open = None      # The profile Anki named last.
        self.problem = None   # Why the last question got no answer.

    def state(self, binding):
        if self.problem:
            return "offline"
        if self.open is None:
            return "unknown"
        return "connected" if binding and binding["profile"] == self.open else "other"

    def check(self):
        """Ask Anki once and use the saved setup of a known profile. True means that Anki needs a fresh read."""
        if not self.asking.acquire(blocking=False):
            return False  # Anki is still thinking about the last question.
        try:
            with storage.connection(self.database) as db:
                before = self.state(sync.get_binding(db))
            try:
                self.open, self.problem = self.reader.active_profile(), None
            except AnkiReadError as exc:
                self.problem = str(exc)
                return False
            with storage.connection(self.database) as db:
                binding = sync.get_binding(db)
                known = self.open in sync.saved_profiles(db)
            if not binding:
                return False
            if binding["profile"] == self.open:
                return before in ("offline", "other")
            if not known or not self.anki_lock.acquire(blocking=False):
                return False  # Unknown, or an export or a read is running. Both check the profile themselves.
            try:
                return sync.activate(self.database, self.open) is not None
            except ValueError:
                return False
            finally:
                self.anki_lock.release()
        finally:
            self.asking.release()
