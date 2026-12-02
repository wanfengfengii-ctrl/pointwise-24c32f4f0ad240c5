import base64
from dataclasses import asdict, dataclass

from air.custody import audio_digest
from air.history import fetch_frame, resolve_receipt
from air.ledger import AirLedger
from material.frames import silence_frame


@dataclass(frozen=True)
class PlaybackReceipt:
    session: str
    operation: str
    frame: int
    kind: str
    source: dict | None
    audio_b64: str


def played_candidate(ledger: AirLedger, db, session: str, frame: int, candidate: dict) -> dict:
    kind, audio = candidate['kind'], candidate['audio_b64']
    if kind == 'original' and ledger.is_protected(db, session, frame):
        kind = 'redacted'
        audio = base64.b64encode(silence_frame()).decode('ascii')
    return {'kind': kind, 'source': candidate['source'], 'audio_b64': audio}


def send_frame(
    ledger: AirLedger, session: str, operation: str, frame: int,
    offer_frame, audio_lookup, custody,
) -> dict:
    """首送一帧。无法确认安全落存时抛 PortUnavailable，不写首执、不推进实送前沿。"""
    with ledger.read_transaction() as db:
        ledger.check_send_operation(db, session, operation, frame)

    with ledger.write_transaction() as db:
        existing = fetch_frame(db, session, frame)
        if existing is not None:
            ledger.bind_send_operation(db, session, operation, frame)
    if existing is not None:
        return resolve_receipt(existing[0], existing[1], audio_lookup)

    candidate = offer_frame(session, frame)
    hot_frames = candidate.get('hot_frames')
    while True:
        with ledger.read_transaction() as db:
            played = played_candidate(ledger, db, session, frame, candidate)
        if hot_frames is not None:
            custody(session, frame, operation, played)

        late = None
        with ledger.write_transaction() as db:
            ledger.bind_send_operation(db, session, operation, frame)
            found = fetch_frame(db, session, frame)
            if found is not None:
                late = found
            elif frame != ledger.frontier(db, session) + 1:
                raise ValueError('frame_not_next')
            elif frame > candidate['elapsed_beats']:
                raise ValueError('frame_not_due')
            elif played['kind'] == 'original' and ledger.is_protected(db, session, frame):
                pass
            else:
                result = asdict(PlaybackReceipt(
                    session, operation, frame, played['kind'], played['source'], played['audio_b64'],
                ))
                ledger.append_delivery(db, result, audio_digest(result['audio_b64']), hot_frames)
                return result
        if late is not None:
            return resolve_receipt(late[0], late[1], audio_lookup)
