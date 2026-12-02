from dataclasses import asdict, dataclass

from desk.orders import DeskOrder, DeskOrderStore
from desk.receipt import make_receipt
from schedule.rundown import PlannedBeat
from schedule.session import SessionStore


@dataclass(frozen=True)
class CloseEvidence:
    session: str
    plan: list[PlannedBeat]
    deliveries: list[dict]
    orders: list[dict]


def bind_order_outcomes(orders: list[DeskOrder], outcomes: list[dict]) -> list[dict]:
    by_identity = {(row['session'], row['operation']): row for row in outcomes}
    bound = []
    for order in orders:
        outcome = by_identity.get((order.session, order.operation))
        receipt = make_receipt(order, outcome)
        if receipt is None:
            bound.append({
                'state': 'pending', 'session': order.session, 'operation': order.operation,
                'first': order.first, 'last': order.last,
            })
        else:
            bound.append(asdict(receipt))
    return bound


def collect_close_evidence(db, session: str, air_snapshot: dict) -> CloseEvidence:
    if air_snapshot.get('session') != session:
        raise ValueError('invalid_close_evidence')
    beats = SessionStore(db).list_beats(session)
    orders = DeskOrderStore(db).list_session_orders(session)
    return CloseEvidence(session, beats, air_snapshot['deliveries'], bind_order_outcomes(orders, air_snapshot['redactions']))
