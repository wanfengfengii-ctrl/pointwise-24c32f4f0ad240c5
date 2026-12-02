import json
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass

from material.library import MaterialLibrary
from schedule.rundown import PlannedBeat, compile_rundown


@contextmanager
def console_transaction(path, *, write=False):
    with closing(sqlite3.connect(path, timeout=5, isolation_level=None)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys = ON')
        db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
        with db:
            yield db


@dataclass(frozen=True)
class Session:
    session: str
    opened_ns: int
    frame_count: int
    spans: list[dict]
    report_id: str | None
    hot_frames: int | None = None

    def to_json(self) -> dict:
        return {
            'session': self.session,
            'opened_ns': self.opened_ns,
            'frame_count': self.frame_count,
            'spans': self.spans,
            'state': 'open' if self.report_id is None else 'closed',
            'report_id': self.report_id,
        }


class SessionStore:
    def __init__(self, db: sqlite3.Connection):
        self.db = db

    def initialize(self) -> None:
        self.db.execute('''
            CREATE TABLE IF NOT EXISTS sessions (
                session TEXT PRIMARY KEY,
                opened_ns INTEGER NOT NULL,
                frame_count INTEGER NOT NULL,
                spans TEXT NOT NULL,
                report_id TEXT UNIQUE
            )
        ''')
        columns = {row[1] for row in self.db.execute('PRAGMA table_info(sessions)')}
        if 'hot_frames' not in columns:
            self.db.execute('ALTER TABLE sessions ADD COLUMN hot_frames INTEGER')
        self.db.execute('''
            CREATE TABLE IF NOT EXISTS planned_beats (
                session TEXT NOT NULL REFERENCES sessions(session),
                frame INTEGER NOT NULL,
                clip TEXT,
                revision INTEGER,
                offset INTEGER,
                PRIMARY KEY (session, frame),
                FOREIGN KEY (clip, revision) REFERENCES materials(clip, revision)
            )
        ''')

    def open_session(self, session: str, rundown: list, opened_ns: int, hot_frames: int | None = None) -> dict:
        exists = self.db.execute('SELECT 1 FROM sessions WHERE session = ?', (session,)).fetchone()
        if exists:
            raise ValueError('session_exists')
        frozen = compile_rundown(MaterialLibrary(self.db), rundown)
        self.db.execute(
            'INSERT INTO sessions (session, opened_ns, frame_count, spans, hot_frames) VALUES (?, ?, ?, ?, ?)',
            (session, opened_ns, len(frozen.beats), json.dumps(frozen.spans), hot_frames),
        )
        self.db.executemany(
            'INSERT INTO planned_beats (session, frame, clip, revision, offset) VALUES (?, ?, ?, ?, ?)',
            ((session, beat.frame, beat.clip, beat.revision, beat.offset) for beat in frozen.beats),
        )
        result = self.get_session(session).to_json()
        result['beats'] = [beat.to_json() for beat in frozen.beats]
        return result

    def get_session(self, session: str) -> Session:
        row = self.db.execute(
            'SELECT session, opened_ns, frame_count, spans, report_id, hot_frames '
            'FROM sessions WHERE session = ?',
            (session,),
        ).fetchone()
        if row is None:
            raise ValueError('session_not_found')
        return Session(
            row['session'], row['opened_ns'], row['frame_count'], json.loads(row['spans']),
            row['report_id'], row['hot_frames'],
        )

    def get_beat(self, session: str, frame: int) -> PlannedBeat:
        row = self.db.execute(
            'SELECT frame, clip, revision, offset FROM planned_beats WHERE session = ? AND frame = ?',
            (session, frame),
        ).fetchone()
        if row is None:
            raise ValueError('frame_out_of_bounds')
        return PlannedBeat(*row)

    def list_beats(self, session: str) -> list[PlannedBeat]:
        rows = self.db.execute(
            'SELECT frame, clip, revision, offset FROM planned_beats WHERE session = ? ORDER BY frame',
            (session,),
        )
        return [PlannedBeat(*row) for row in rows]

    def mark_closed(self, session: str, report_id: str) -> None:
        updated = self.db.execute(
            'UPDATE sessions SET report_id = ? WHERE session = ? AND report_id IS NULL',
            (report_id, session),
        )
        if updated.rowcount != 1:
            raise ValueError('session_closed')
