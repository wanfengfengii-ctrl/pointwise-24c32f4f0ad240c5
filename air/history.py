import json

from air.ledger import AirLedger


def read_frame_receipt(db, session: str, frame: int) -> dict | None:
    row = db.execute(
        'SELECT receipt FROM deliveries WHERE session = ? AND frame = ?', (session, frame)
    ).fetchone()
    return None if row is None else json.loads(row[0])


def read_delivered_frames(db, session: str, first: int = 1, last: int = 2**63 - 1) -> list[dict]:
    rows = db.execute('''
        SELECT receipt FROM deliveries WHERE session = ? AND frame BETWEEN ? AND ? ORDER BY frame
    ''', (session, first, last))
    return [json.loads(row[0]) for row in rows]


def read_redaction_outcome(db, session: str, operation: str) -> dict | None:
    row = db.execute(
        'SELECT outcome FROM redactions WHERE session = ? AND operation = ?', (session, operation)
    ).fetchone()
    return None if row is None else json.loads(row[0])


def read_close_snapshot(ledger: AirLedger, session: str) -> dict:
    with ledger.read_transaction() as db:
        deliveries = read_delivered_frames(db, session)
        outcomes = db.execute('SELECT outcome FROM redactions WHERE session = ? ORDER BY operation', (session,))
        return {'session': session, 'deliveries': deliveries, 'redactions': [json.loads(row[0]) for row in outcomes]}
