import sqlite3
from dataclasses import dataclass

from material.frames import slice_frame


@dataclass(frozen=True)
class ClipRevision:
    clip: str
    revision: int
    frames: int


class MaterialLibrary:
    def __init__(self, db: sqlite3.Connection):
        self.db = db

    def initialize(self) -> None:
        self.db.execute('''
            CREATE TABLE IF NOT EXISTS materials (
                clip TEXT NOT NULL,
                revision INTEGER NOT NULL,
                frames INTEGER NOT NULL CHECK (frames > 0),
                samples BLOB NOT NULL,
                PRIMARY KEY (clip, revision)
            )
        ''')

    def store_revision(self, clip: str, samples: bytes, frames: int) -> ClipRevision:
        revision = self.db.execute(
            'SELECT COALESCE(MAX(revision), 0) + 1 FROM materials WHERE clip = ?', (clip,)
        ).fetchone()[0]
        self.db.execute(
            'INSERT INTO materials (clip, revision, frames, samples) VALUES (?, ?, ?, ?)',
            (clip, revision, frames, samples),
        )
        return ClipRevision(clip, revision, frames)

    def find_revision(self, clip: str, revision: int) -> ClipRevision | None:
        row = self.db.execute(
            'SELECT frames FROM materials WHERE clip = ? AND revision = ?', (clip, revision)
        ).fetchone()
        return None if row is None else ClipRevision(clip, revision, row[0])

    def read_frame(self, clip: str, revision: int, offset: int) -> bytes:
        window = slice_frame(offset)
        row = self.db.execute(
            '''SELECT substr(samples, ?, ?) FROM materials
               WHERE clip = ? AND revision = ? AND frames > ?''',
            (window.start + 1, window.stop - window.start, clip, revision, offset),
        ).fetchone()
        if row is None or len(row[0]) != window.stop - window.start:
            raise ValueError('source_unavailable')
        return row[0]
