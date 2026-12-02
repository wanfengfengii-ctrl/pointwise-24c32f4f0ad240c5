import base64
import sqlite3

from material.library import MaterialLibrary
from material.source import make_empty_frame, read_source_frame
from schedule.session import SessionStore
from schedule.timing import BeatClock


class DispatchQueue:
    def __init__(self, db: sqlite3.Connection):
        self.db = db

    def initialize(self) -> None:
        self.db.execute('''
            CREATE TABLE IF NOT EXISTS dispatched (
                session TEXT PRIMARY KEY REFERENCES sessions(session),
                cursor INTEGER NOT NULL CHECK (cursor >= 1)
            )
        ''')

    def read_cursor(self, session: str) -> int:
        row = self.db.execute('SELECT cursor FROM dispatched WHERE session = ?', (session,)).fetchone()
        return 0 if row is None else row[0]

    def offer_frame(self, session: str, frame: int, now_ns: int) -> dict:
        sessions = SessionStore(self.db)
        program = sessions.get_session(session)
        beat = sessions.get_beat(session, frame)
        clock = BeatClock(program.opened_ns)
        cursor = self.read_cursor(session)
        if frame > cursor:
            if program.report_id is not None:
                raise ValueError('session_closed')
            if not clock.is_due(frame, now_ns):
                raise ValueError('frame_not_due')
            if frame != cursor + 1:
                raise ValueError('frame_not_next')
        if beat.source is None:
            candidate = make_empty_frame()
        else:
            candidate = read_source_frame(MaterialLibrary(self.db), beat.clip, beat.revision, beat.offset)
        if frame > cursor:
            self.db.execute('''
                INSERT INTO dispatched (session, cursor) VALUES (?, ?)
                ON CONFLICT(session) DO UPDATE SET cursor = excluded.cursor
            ''', (session, frame))
        return {
            'session': session,
            'frame': frame,
            'elapsed_beats': max(cursor, clock.elapsed_beats(now_ns)),
            'kind': candidate.kind,
            'source': candidate.source,
            'audio_b64': base64.b64encode(candidate.samples).decode('ascii'),
            'hot_frames': program.hot_frames,
        }
