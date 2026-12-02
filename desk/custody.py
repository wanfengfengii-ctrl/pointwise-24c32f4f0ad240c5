import hashlib
import json
import sqlite3

KINDS = ('original', 'empty', 'redacted')


def audio_digest(audio_b64: str) -> str:
    return hashlib.sha256(audio_b64.encode('ascii')).hexdigest()


class DeskCustody:
    def __init__(self, db: sqlite3.Connection):
        self.db = db

    def initialize(self) -> None:
        self.db.execute('''
            CREATE TABLE IF NOT EXISTS custody (
                session TEXT NOT NULL,
                frame INTEGER NOT NULL CHECK (frame >= 1),
                operation TEXT NOT NULL,
                kind TEXT NOT NULL,
                source TEXT,
                audio_b64 TEXT NOT NULL,
                audio_sha256 TEXT NOT NULL,
                PRIMARY KEY (session, frame)
            )
        ''')

    def store(self, session: str, frame: int, operation: str, kind: str, source, audio_b64: str) -> dict:
        digest = audio_digest(audio_b64)
        self.db.execute('''
            INSERT INTO custody (session, frame, operation, kind, source, audio_b64, audio_sha256)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(session, frame) DO UPDATE SET
                operation = excluded.operation, kind = excluded.kind, source = excluded.source,
                audio_b64 = excluded.audio_b64, audio_sha256 = excluded.audio_sha256
        ''', (session, frame, operation, kind, None if source is None else json.dumps(source),
              audio_b64, digest))
        return self.read(session, frame)

    def read(self, session: str, frame: int) -> dict | None:
        row = self.db.execute(
            'SELECT session, frame, operation, kind, source, audio_b64, audio_sha256 '
            'FROM custody WHERE session = ? AND frame = ?',
            (session, frame),
        ).fetchone()
        if row is None:
            return None
        return {
            'session': row['session'], 'frame': row['frame'], 'operation': row['operation'],
            'kind': row['kind'], 'source': None if row['source'] is None else json.loads(row['source']),
            'audio_b64': row['audio_b64'], 'audio_sha256': row['audio_sha256'],
        }

    def list_session(self, session: str) -> list[dict]:
        rows = self.db.execute(
            'SELECT frame FROM custody WHERE session = ? ORDER BY frame', (session,)
        ).fetchall()
        return [self.read(session, row['frame']) for row in rows]
