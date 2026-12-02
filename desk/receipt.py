from dataclasses import asdict, dataclass

from desk.orders import DeskOrder, DeskOrderStore
from schedule.session import console_transaction


@dataclass(frozen=True)
class DeskReceipt:
    state: str
    session: str
    operation: str
    first: int
    last: int
    frames: list[dict]


def make_receipt(order: DeskOrder, outcome: dict | None) -> DeskReceipt | None:
    if not isinstance(outcome, dict):
        return None
    keys = ('session', 'operation', 'first', 'last')
    if tuple(outcome.get(key) for key in keys) != (order.session, order.operation, order.first, order.last):
        return None
    if type(outcome['first']) is not int or type(outcome['last']) is not int:
        return None
    frames = outcome.get('frames')
    if not isinstance(frames, list) or len(frames) != order.last - order.first + 1:
        return None
    classifications = ('sent_original', 'sent_silence', 'must_silence')
    rows = []
    for frame, row in enumerate(frames, order.first):
        if not isinstance(row, dict) or type(row.get('frame')) is not int or row['frame'] != frame:
            return None
        if row.get('classification') not in classifications:
            return None
        rows.append({'frame': frame, 'classification': row['classification']})
    return DeskReceipt('confirmed', order.session, order.operation, order.first, order.last, rows)


def finish_order(path, order: DeskOrder, outcome: dict | None) -> dict:
    receipt = make_receipt(order, outcome)
    if receipt is None:
        return order.result()
    with console_transaction(path, write=True) as db:
        return DeskOrderStore(db).confirm_order(order, asdict(receipt))
