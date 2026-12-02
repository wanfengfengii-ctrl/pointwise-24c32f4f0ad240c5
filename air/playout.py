import base64
from dataclasses import asdict, dataclass

from air.history import read_frame_receipt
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


def send_frame(ledger: AirLedger, session: str, operation: str, frame: int, offer_frame) -> dict:
    with ledger.read_transaction() as db:
        ledger.check_send_operation(db, session, operation, frame)
        prior = read_frame_receipt(db, session, frame)
    candidate = None if prior is not None else offer_frame(session, frame)

    with ledger.write_transaction() as db:
        ledger.bind_send_operation(db, session, operation, frame)
        original_receipt = read_frame_receipt(db, session, frame)
        if original_receipt is not None:
            return original_receipt
        if frame != ledger.frontier(db, session) + 1:
            raise ValueError('frame_not_next')
        if frame > candidate['elapsed_beats']:
            raise ValueError('frame_not_due')
        kind = candidate['kind']
        audio = candidate['audio_b64']
        if kind == 'original' and ledger.is_protected(db, session, frame):
            kind = 'redacted'
            audio = base64.b64encode(silence_frame()).decode('ascii')
        result = asdict(PlaybackReceipt(session, operation, frame, kind, candidate['source'], audio))
        ledger.append_delivery(db, result)
        return result
