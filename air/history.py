import json

from air.errors import PortUnavailable

META_FIELDS = ('session', 'operation', 'frame', 'kind', 'source')


def make_receipt(meta: dict, audio_b64: str) -> dict:
    receipt = {key: meta.get(key) for key in META_FIELDS}
    receipt['audio_b64'] = audio_b64
    return receipt


def split_hot_audio(stored: str) -> tuple[dict, str | None]:
    meta = json.loads(stored)
    audio = meta.pop('audio_b64', None)
    return meta, audio


def fetch_frame(db, session: str, frame: int) -> tuple[dict, str | None] | None:
    row = db.execute(
        'SELECT receipt FROM deliveries WHERE session = ? AND frame = ?', (session, frame)
    ).fetchone()
    return None if row is None else split_hot_audio(row[0])


def fetch_deliveries(db, session: str, first: int = 1, last: int = 2**63 - 1) -> list[tuple[dict, str | None]]:
    rows = db.execute('''
        SELECT receipt FROM deliveries WHERE session = ? AND frame BETWEEN ? AND ? ORDER BY frame
    ''', (session, first, last)).fetchall()
    return [split_hot_audio(row[0]) for row in rows]


def read_delivery_metas(db, session: str, first: int = 1, last: int = 2**63 - 1) -> list[dict]:
    return [meta for meta, _ in fetch_deliveries(db, session, first, last)]


def resolve_receipt(meta: dict, audio: str | None, audio_lookup) -> dict:
    if audio is None:
        audio = audio_lookup(meta['session'], meta['frame'], meta)
    if audio is None:
        raise PortUnavailable('custody_audio')
    return make_receipt(meta, audio)


def read_redaction_outcome(db, session: str, operation: str) -> dict | None:
    row = db.execute(
        'SELECT outcome FROM redactions WHERE session = ? AND operation = ?', (session, operation)
    ).fetchone()
    return None if row is None else json.loads(row[0])


def read_close_snapshot(ledger, session: str, audio_lookup) -> dict:
    with ledger.read_transaction() as db:
        pairs = fetch_deliveries(db, session)
        outcomes = db.execute(
            'SELECT outcome FROM redactions WHERE session = ? ORDER BY operation', (session,)
        ).fetchall()
        redactions = [json.loads(row[0]) for row in outcomes]
    deliveries = [resolve_receipt(meta, audio, audio_lookup) for meta, audio in pairs]
    return {'session': session, 'deliveries': deliveries, 'redactions': redactions}
