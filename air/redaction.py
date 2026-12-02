from dataclasses import asdict, dataclass

from air.history import read_delivered_frames, read_redaction_outcome
from air.ledger import AirLedger


@dataclass(frozen=True)
class RedactionOutcome:
    session: str
    operation: str
    first: int
    last: int
    frames: list[dict]


def classify_interval(deliveries: list[dict], first: int, last: int) -> list[dict]:
    delivered_kinds = {receipt['frame']: receipt['kind'] for receipt in deliveries}
    classified = []
    for frame in range(first, last + 1):
        kind = delivered_kinds.get(frame)
        if kind is None:
            classification = 'must_silence'
        elif kind == 'original':
            classification = 'sent_original'
        else:
            classification = 'sent_silence'
        classified.append({'frame': frame, 'classification': classification})
    return classified


def apply_redaction(
    ledger: AirLedger, session: str, operation: str, first: int, last: int, frame_count: int
) -> dict:
    with ledger.write_transaction() as db:
        existing = read_redaction_outcome(db, session, operation)
        if existing is not None:
            if (existing['first'], existing['last']) != (first, last):
                raise ValueError('operation_conflict')
            return existing
        if not 1 <= first <= last <= frame_count:
            raise ValueError('interval_out_of_bounds')
        deliveries = read_delivered_frames(db, session, first, last)
        outcome = asdict(RedactionOutcome(session, operation, first, last, classify_interval(deliveries, first, last)))
        ledger.record_redaction(db, outcome)
        return outcome
