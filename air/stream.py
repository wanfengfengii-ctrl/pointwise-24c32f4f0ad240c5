import base64
import binascii
import json
from contextlib import contextmanager
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from air.custody import audio_digest
from air.errors import PortUnavailable
from air.history import (
    fetch_deliveries, fetch_frame, read_close_snapshot, read_redaction_outcome, resolve_receipt,
)
from air.ledger import AirLedger
from air.playout import send_frame
from air.redaction import apply_redaction


ERROR_STATUS = {
    'invalid_request': 400, 'invalid_audio': 422,
    'incompatible_format': 422, 'partial_frame': 422, 'empty_material': 422,
    'invalid_rundown': 422, 'invalid_span': 422, 'span_out_of_bounds': 422,
    'rundown_too_long': 422, 'frame_out_of_bounds': 422, 'interval_out_of_bounds': 422,
    'material_not_found': 404, 'session_not_found': 404, 'frame_not_found': 404,
    'redaction_not_found': 404, 'report_not_found': 404, 'no_such_route': 404,
    'session_exists': 409, 'session_closed': 409, 'operation_conflict': 409,
    'frame_not_due': 409, 'frame_not_next': 409, 'source_unavailable': 503,
    'invalid_close_evidence': 503,
}


class JsonClient:
    def __init__(self, url: str, timeout: float = 15):
        self.url = url
        self.timeout = timeout

    def post(self, action: str, data: dict):
        request = Request(
            f'{self.url}/{action}', data=json.dumps(data).encode('utf-8'),
            headers={'Content-Type': 'application/json'}, method='POST',
        )
        try:
            with urlopen(request, timeout=self.timeout) as response:
                return json.load(response)['result']
        except HTTPError as error:
            with error:
                try:
                    code = json.load(error)['error']
                except (ValueError, TypeError, KeyError, OSError, HTTPException):
                    code = None
            if 400 <= error.code < 500 and isinstance(code, str) and code in ERROR_STATUS:
                raise ValueError(code) from error
            raise PortUnavailable(action) from error
        except (OSError, HTTPException, ValueError, KeyError, TypeError) as error:
            raise PortUnavailable(action) from error


class JsonService(ThreadingHTTPServer):
    def __init__(self, routes: dict, port: int = 0):
        self.routes = routes
        super().__init__(('127.0.0.1', port), JsonHandler)

    @property
    def url(self) -> str:
        return f'http://127.0.0.1:{self.server_port}'


class JsonHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def _read_object(self) -> dict:
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= 8 * 1024 * 1024:
                raise ValueError
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise ValueError
            return data
        except (ValueError, RecursionError) as error:
            raise ValueError('invalid_request') from error

    def do_POST(self):
        route = self.server.routes.get(self.path)
        if route is None:
            return self._reply(404, {'error': 'no_such_route'})
        try:
            result = route(self._read_object())
        except ValueError as error:
            code = str(error)
            if code not in ERROR_STATUS:
                raise
            return self._reply(ERROR_STATUS[code], {'error': code})
        except PortUnavailable:
            return self._reply(503, {'error': 'port_unavailable'})
        self._reply(200, {'result': result})

    def _reply(self, status: int, response: dict):
        payload = json.dumps(response, separators=(',', ':')).encode('utf-8')
        try:
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
        except (BrokenPipeError, ConnectionResetError):
            return


@contextmanager
def running(server):
    with server:
        worker = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
        worker.start()
        try:
            yield server
        finally:
            server.shutdown()
            worker.join()


class AirClient(JsonClient):
    def apply_redaction(self, session: str, operation: str, first: int, last: int) -> dict:
        return self.post('air_apply_redaction', {
            'session': session, 'operation': operation, 'first': first, 'last': last,
        })

    def read_redaction(self, session: str, operation: str) -> dict:
        return self.post('air_redaction_status', {'session': session, 'operation': operation})

    def read_close_snapshot(self, session: str) -> dict:
        return self.post('air_close_snapshot', {'session': session})


def text_field(data: dict, name: str) -> str:
    value = data.get(name)
    if (
        not isinstance(value, str) or not value.strip() or len(value) > 128
        or '\x00' in value or any(0xD800 <= ord(char) <= 0xDFFF for char in value)
    ):
        raise ValueError('invalid_request')
    return value


def integer_field(data: dict, name: str) -> int:
    value = data.get(name)
    if type(value) is not int or not -(2**63) <= value < 2**63:
        raise ValueError('invalid_request')
    return value


def positive_integer_field(data: dict, name: str) -> int:
    value = data.get(name)
    if type(value) is not int or not 1 <= value < 2**63:
        raise ValueError('invalid_request')
    return value


def optional_positive_integer(data: dict, name: str) -> int | None:
    if name not in data:
        return None
    return positive_integer_field(data, name)


def operation_fields(data: dict) -> tuple[str, str]:
    return text_field(data, 'session'), text_field(data, 'operation')


def decode_audio(value: str) -> bytes:
    if not isinstance(value, str):
        raise ValueError('invalid_audio')
    try:
        return base64.b64decode(value, validate=True)
    except (ValueError, binascii.Error) as error:
        raise ValueError('invalid_audio') from error


def serve_air(path, console: JsonClient, port: int = 0) -> JsonService:
    ledger = AirLedger(path)
    ledger.initialize()

    def offer(session, frame):
        return console.post('internal_candidate', {'session': session, 'frame': frame})

    def store_custody(session, frame, operation, played):
        return console.post('internal_custody', {
            'session': session, 'frame': frame, 'operation': operation,
            'kind': played['kind'], 'source': played['source'], 'audio_b64': played['audio_b64'],
        })

    def audio_lookup(session, frame, meta):
        try:
            stored = console.post('internal_audio', {'session': session, 'frame': frame})
        except ValueError as error:
            raise PortUnavailable('custody_audio') from error
        audio = stored.get('audio_b64') if isinstance(stored, dict) else None
        if not isinstance(audio, str) or audio_digest(audio) != meta.get('audio_sha256'):
            raise PortUnavailable('custody_audio')
        return audio

    def send(data):
        session, operation = operation_fields(data)
        return send_frame(
            ledger, session, operation, integer_field(data, 'frame'), offer, audio_lookup, store_custody,
        )

    def redact(data):
        session, operation = operation_fields(data)
        first, last = integer_field(data, 'first'), integer_field(data, 'last')
        program = console.post('internal_session', {'session': session})
        return apply_redaction(ledger, session, operation, first, last, program['frame_count'])

    def redaction_status(data):
        session, operation = operation_fields(data)
        with ledger.read_transaction() as db:
            outcome = read_redaction_outcome(db, session, operation)
            if outcome is None:
                raise ValueError('redaction_not_found')
            return outcome

    def receipt(data):
        session, frame = text_field(data, 'session'), integer_field(data, 'frame')
        with ledger.read_transaction() as db:
            found = fetch_frame(db, session, frame)
            if found is None:
                raise ValueError('frame_not_found')
            result = resolve_receipt(found[0], found[1], audio_lookup)
        return result

    def history(data):
        session = text_field(data, 'session')
        with ledger.read_transaction() as db:
            pairs = fetch_deliveries(db, session)
            receipts = [resolve_receipt(meta, audio, audio_lookup) for meta, audio in pairs]
        return receipts

    return JsonService({
        '/frame_send': send,
        '/frame_receipt': receipt,
        '/air_history': history,
        '/air_apply_redaction': redact,
        '/air_redaction_status': redaction_status,
        '/air_close_snapshot': lambda data: read_close_snapshot(
            ledger, text_field(data, 'session'), audio_lookup,
        ),
    }, port)
