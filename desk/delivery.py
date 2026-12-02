from air.stream import AirClient, PortUnavailable
from desk.orders import DeskOrder


def deliver_order(air: AirClient, order: DeskOrder) -> dict | None:
    try:
        return air.apply_redaction(order.session, order.operation, order.first, order.last)
    except PortUnavailable:
        return None


def lookup_order_outcome(air: AirClient, order: DeskOrder) -> dict | None:
    try:
        return air.read_redaction(order.session, order.operation)
    except PortUnavailable:
        return None
    except ValueError as error:
        if str(error) == 'redaction_not_found':
            return None
        raise
