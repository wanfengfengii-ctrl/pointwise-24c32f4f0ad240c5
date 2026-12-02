import json
import sqlite3
from contextlib import closing, contextmanager


class AirLedger:
    def __init__(self, path):
        self.path = path

    def initialize(self) -> None:
        with self.write_transaction() as db:
            db.execute('''
                CREATE TABLE IF NOT EXISTS deliveries (
                    session TEXT NOT NULL,
                    frame INTEGER NOT NULL CHECK (frame >= 1),
                    receipt TEXT NOT NULL,
                    PRIMARY KEY (session, frame)
                )
            ''')
            db.execute('''
                CREATE TABLE IF NOT EXISTS send_operations (
                    session TEXT NOT NULL,
                    operation TEXT NOT NULL,
                    frame INTEGER NOT NULL,
                    PRIMARY KEY (session, operation)
                )
            ''')
            db.execute('''
                CREATE TABLE IF NOT EXISTS redactions (
                    session TEXT NOT NULL,
                    operation TEXT NOT NULL,
                    first INTEGER NOT NULL,
                    last INTEGER NOT NULL CHECK (last >= first),
                    outcome TEXT NOT NULL,
                    PRIMARY KEY (session, operation)
                )
            ''')
            db.execute('CREATE INDEX IF NOT EXISTS air_intervals ON redactions (session, first, last)')

    @contextmanager
    def _transaction(self, begin: str):
        with closing(sqlite3.connect(self.path, timeout=5, isolation_level=None)) as db:
            db.execute(begin)
            with db:
                yield db

    def write_transaction(self):
        return self._transaction('BEGIN IMMEDIATE')

    def read_transaction(self):
        return self._transaction('BEGIN')

    def check_send_operation(self, db, session: str, operation: str, frame: int) -> None:
        row = db.execute(
            'SELECT frame FROM send_operations WHERE session = ? AND operation = ?', (session, operation)
        ).fetchone()
        if row is not None and row[0] != frame:
            raise ValueError('operation_conflict')

    def bind_send_operation(self, db, session: str, operation: str, frame: int) -> None:
        self.check_send_operation(db, session, operation, frame)
        db.execute('''
            INSERT INTO send_operations (session, operation, frame) VALUES (?, ?, ?)
            ON CONFLICT(session, operation) DO NOTHING
        ''', (session, operation, frame))

    def frontier(self, db, session: str) -> int:
        return db.execute(
            'SELECT COALESCE(MAX(frame), 0) FROM deliveries WHERE session = ?', (session,)
        ).fetchone()[0]

    def is_protected(self, db, session: str, frame: int) -> bool:
        return db.execute('''
            SELECT 1 FROM redactions WHERE session = ? AND first <= ? AND last >= ? LIMIT 1
        ''', (session, frame, frame)).fetchone() is not None

    def append_delivery(self, db, receipt: dict, audio_sha256: str, hot_frames: int | None) -> None:
        metadata = {key: receipt[key] for key in ('session', 'operation', 'frame', 'kind', 'source')}
        metadata['audio_sha256'] = audio_sha256
        metadata['audio_b64'] = receipt['audio_b64']
        db.execute('INSERT INTO deliveries (session, frame, receipt) VALUES (?, ?, ?)', (
            receipt['session'], receipt['frame'], json.dumps(metadata),
        ))
        if hot_frames is not None:
            self._trim_audio(db, receipt['session'], hot_frames)

    @staticmethod
    def _trim_audio(db, session: str, hot_frames: int) -> None:
        rows = db.execute('''
            SELECT frame FROM deliveries
            WHERE session = ? AND instr(receipt, '"audio_b64"') > 0 ORDER BY frame DESC
        ''', (session,)).fetchall()
        for (frame,) in rows[max(hot_frames, 0):]:
            metadata = json.loads(db.execute(
                'SELECT receipt FROM deliveries WHERE session = ? AND frame = ?', (session, frame)
            ).fetchone()[0])
            metadata.pop('audio_b64', None)
            db.execute(
                'UPDATE deliveries SET receipt = ? WHERE session = ? AND frame = ?',
                (json.dumps(metadata), session, frame),
            )

    def record_redaction(self, db, outcome: dict) -> None:
        db.execute('''
            INSERT INTO redactions (session, operation, first, last, outcome) VALUES (?, ?, ?, ?, ?)
        ''', (outcome['session'], outcome['operation'], outcome['first'], outcome['last'], json.dumps(outcome)))
