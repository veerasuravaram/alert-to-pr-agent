"""Tells one running program about another. The system drops a lock when its program ends."""

import fcntl
from pathlib import Path


def hold(path: Path, shared: bool = False):
    """Take a lock and keep it while the returned file is open. None if another program has it."""
    file = open(path, "a")
    try:
        fcntl.flock(file, (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | fcntl.LOCK_NB)
    except BlockingIOError:
        file.close()
        return None
    return file
