import json
import sqlite3
from dataclasses import dataclass


@dataclass(frozen=True)
class DeskOrder:
    session: str
    operation: str
    first: int
    last: int
    receipt: dict | None

    def result(self) -> dict:
        if self.receipt is not None:
            return self.receipt
        return {
            'state': 'pending', 'session': self.session, 'operation': self.operation,
            'first': self.first, 'last': self.last,
        }


class DeskOrderStore:
    def __init__(self, db: sqlite3.Connection):
        self.db = db

    def initialize(self) -> None:
        self.db.execute('''
            CREATE TABLE IF NOT EXISTS desk_orders (
                session TEXT NOT NULL REFERENCES sessions(session),
                operation TEXT NOT NULL,
                first INTEGER NOT NULL,
                last INTEGER NOT NULL CHECK (last >= first),
                receipt TEXT,
                PRIMARY KEY (session, operation)
            )
        ''')

    @staticmethod
    def _from_row(row) -> DeskOrder:
        receipt = None if row['receipt'] is None else json.loads(row['receipt'])
        return DeskOrder(row['session'], row['operation'], row['first'], row['last'], receipt)

    def register_order(self, session: str, operation: str, first: int, last: int) -> DeskOrder:
        order = self.find_order(session, operation)
        if order is not None:
            if (order.first, order.last) != (first, last):
                raise ValueError('operation_conflict')
            return order
        self.db.execute('INSERT INTO desk_orders (session, operation, first, last) VALUES (?, ?, ?, ?)', (
            session, operation, first, last,
        ))
        return DeskOrder(session, operation, first, last, None)

    def find_order(self, session: str, operation: str) -> DeskOrder | None:
        row = self.db.execute(
            'SELECT * FROM desk_orders WHERE session = ? AND operation = ?', (session, operation)
        ).fetchone()
        return None if row is None else self._from_row(row)

    def confirm_order(self, order: DeskOrder, receipt: dict) -> dict:
        self.db.execute('''
            UPDATE desk_orders SET receipt = ?
            WHERE session = ? AND operation = ? AND receipt IS NULL
        ''', (json.dumps(receipt), order.session, order.operation))
        current = self.find_order(order.session, order.operation)
        if current is None:
            raise ValueError('redaction_not_found')
        return current.result()

    def list_session_orders(self, session: str) -> list[DeskOrder]:
        rows = self.db.execute('SELECT * FROM desk_orders WHERE session = ? ORDER BY operation', (session,))
        return [self._from_row(row) for row in rows]
