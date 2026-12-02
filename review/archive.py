import json
import sqlite3


class ReviewArchive:
    def __init__(self, db: sqlite3.Connection):
        self.db = db

    def initialize(self) -> None:
        self.db.execute('''
            CREATE TABLE IF NOT EXISTS reports (
                report_id TEXT PRIMARY KEY,
                session TEXT NOT NULL UNIQUE REFERENCES sessions(session),
                report TEXT NOT NULL
            )
        ''')

    def store_report(self, report: dict) -> None:
        self.db.execute('INSERT INTO reports (report_id, session, report) VALUES (?, ?, ?)', (
            report['report_id'], report['session'], json.dumps(report),
        ))

    def find_by_session(self, session: str) -> dict | None:
        row = self.db.execute('SELECT report FROM reports WHERE session = ?', (session,)).fetchone()
        return None if row is None else json.loads(row[0])

    def get_report(self, report_id: str) -> dict:
        row = self.db.execute('SELECT report FROM reports WHERE report_id = ?', (report_id,)).fetchone()
        if row is None:
            raise ValueError('report_not_found')
        return json.loads(row[0])

    def list_reports(self) -> list[str]:
        return [row[0] for row in self.db.execute('SELECT report_id FROM reports ORDER BY report_id')]
