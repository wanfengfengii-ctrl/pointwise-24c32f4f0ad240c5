from air.stream import AirClient
from desk.delivery import deliver_order
from desk.orders import DeskOrderStore
from desk.receipt import finish_order
from schedule.session import SessionStore, console_transaction


def validate_order_interval(first: int, last: int, frame_count: int) -> None:
    if not 1 <= first <= last <= frame_count:
        raise ValueError('interval_out_of_bounds')


def submit_redaction(path, air: AirClient, session: str, operation: str, first: int, last: int) -> dict:
    with console_transaction(path, write=True) as db:
        orders = DeskOrderStore(db)
        if orders.find_order(session, operation) is None:
            program = SessionStore(db).get_session(session)
            validate_order_interval(first, last, program.frame_count)
            if program.report_id is not None:
                raise ValueError('session_closed')
        order = orders.register_order(session, operation, first, last)
    if order.receipt is not None:
        return order.result()
    return finish_order(path, order, deliver_order(air, order))
