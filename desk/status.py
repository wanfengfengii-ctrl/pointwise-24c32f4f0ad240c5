from air.stream import AirClient
from desk.delivery import lookup_order_outcome
from desk.orders import DeskOrderStore
from desk.receipt import finish_order
from schedule.session import console_transaction


def get_redaction_status(path, air: AirClient, session: str, operation: str) -> dict:
    with console_transaction(path) as db:
        order = DeskOrderStore(db).find_order(session, operation)
    if order is None:
        raise ValueError('redaction_not_found')
    if order.receipt is not None:
        return order.result()
    return finish_order(path, order, lookup_order_outcome(air, order))
