from dataclasses import dataclass

from review.evidence import CloseEvidence


@dataclass(frozen=True)
class ReviewRow:
    frame: int
    planned_kind: str
    actual_kind: str
    source: dict | None
    send_operation: str
    redactions: list[str]


def reconcile_frames(evidence: CloseEvidence) -> list[ReviewRow]:
    deliveries = {receipt['frame']: receipt for receipt in evidence.deliveries}
    by_position: dict[int, list[str]] = {}
    for order in evidence.orders:
        if order['state'] == 'confirmed':
            for row in order['frames']:
                by_position.setdefault(row['frame'], []).append(order['operation'])
    rows = []
    for beat in evidence.plan:
        actual = deliveries[beat.frame]
        rows.append(ReviewRow(
            beat.frame, 'empty' if beat.source is None else 'original', actual['kind'],
            beat.source, actual['operation'], by_position.get(beat.frame, []),
        ))
    return rows
