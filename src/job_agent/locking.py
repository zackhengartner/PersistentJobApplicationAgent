import os
import sys
from contextlib import contextmanager
from pathlib import Path
from uuid import UUID


@contextmanager
def application_lock(database: Path, application_id: str):
    """One active browser worker per application, released by the OS on process exit."""
    identifier = str(UUID(application_id))
    database = database.resolve()
    directory = database.with_name(database.name + ".locks")
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / f"{identifier}.lock").open("a+b") as stream:
        stream.seek(0, os.SEEK_END)
        if stream.tell() == 0:
            stream.write(b"\0")
            stream.flush()
        stream.seek(0)
        if sys.platform == "win32":
            import msvcrt

            try:
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as error:
                raise ValueError("Another worker is using this application") from error
            try:
                yield
            finally:
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            try:
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise ValueError("Another worker is using this application") from error
            try:
                yield
            finally:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
