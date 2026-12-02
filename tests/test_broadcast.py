import base64
import json
import struct
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Event

from air.stream import AirClient, ERROR_STATUS, JsonClient, PortUnavailable, running, serve_air
from desk.console import serve_console


FORMAT = {'rate_hz': 8000, 'channels': 1, 'sample_bytes': 2, 'samples_per_frame': 160}
BEAT_NS = 20_000_000


def pcm(values):
    return b''.join(struct.pack('<h', value) * 160 for value in values)


def encoded(raw):
    return base64.b64encode(raw).decode('ascii')


def scenario(case_id, inputs, expected, actual, downstream_expected, downstream_actual, paths, oracle):
    print('POINTWISE_SCENARIO ' + json.dumps({
        'case_id': case_id, 'input': inputs, 'expected': expected, 'actual': actual,
        'downstream_expected': downstream_expected, 'downstream_actual': downstream_actual,
        'code_paths': paths, 'oracle': oracle,
    }, ensure_ascii=False, separators=(',', ':')))


class HeldCandidate:
    def __init__(self, session, frame):
        self.session = session
        self.frame = frame
        self.reached = Event()
        self.release = Event()


class Relay(ThreadingHTTPServer):
    def __init__(self):
        super().__init__(('127.0.0.1', 0), RelayHandler)
        self.target = None
        self.dropped_sends = set()
        self.hold_candidate = None
        self.drop_redaction_reply = False
        self.block_redaction_status = False
        self.block_redaction_apply = False
        self.last_outcome = None

    @property
    def url(self):
        return f'http://127.0.0.1:{self.server_port}'

    def forward(self, action, data):
        if action == 'air_redaction_status' and self.block_redaction_status:
            return False, None
        if action == 'air_apply_redaction' and self.block_redaction_apply:
            return False, None
        value = self.target.post(action, data)
        if action == 'frame_send' and (data['session'], data['frame']) in self.dropped_sends:
            return False, None
        if action == 'air_apply_redaction':
            self.last_outcome = value
            if self.drop_redaction_reply:
                return False, None
        held = self.hold_candidate
        if action == 'internal_candidate' and held is not None:
            if (data['session'], data['frame']) == (held.session, held.frame):
                held.reached.set()
                if not held.release.wait(10):
                    raise RuntimeError('candidate gate was never released')
        return True, value


class RelayHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        try:
            reply, result = self.server.forward(self.path.removeprefix('/'), data)
        except ValueError as error:
            status, payload = ERROR_STATUS[str(error)], {'error': str(error)}
        except PortUnavailable:
            status, payload = 503, {'error': 'port_unavailable'}
        else:
            if not reply:
                self.close_connection = True
                return
            status, payload = 200, {'result': result}
        raw = json.dumps(payload).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class Radio:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.now = 0
        self.stack = None

    def start(self):
        with ExitStack() as stack:
            self.to_desk = stack.enter_context(running(Relay()))
            self.to_air = stack.enter_context(running(Relay()))
            desk = stack.enter_context(running(serve_console(
                self.directory / 'desk.sqlite', AirClient(self.to_air.url), lambda: self.now,
            )))
            air = stack.enter_context(running(serve_air(self.directory / 'air.sqlite', JsonClient(self.to_desk.url))))
            self.desk = self.to_desk.target = JsonClient(desk.url)
            self.air = self.to_air.target = JsonClient(air.url)
            self.air_relay = JsonClient(self.to_air.url)
            self.stack = stack.pop_all()

    def stop(self):
        if self.stack is not None:
            held = self.to_desk.hold_candidate
            if held is not None:
                held.release.set()
            self.stack.close()
            self.stack = None

    def restart(self):
        self.stop()
        self.start()

    def add(self, clip, values):
        return self.desk.post('material_add', {'clip': clip, 'format': FORMAT, 'audio_b64': encoded(pcm(values))})

    def open(self, rundown, session='show'):
        return self.desk.post('session_open', {'session': session, 'rundown': rundown})

    def open_pcm(self, values, *, empty=0):
        revision = self.add('voice', values)['revision']
        rundown = [{'clip': 'voice', 'revision': revision, 'offset': 0, 'count': len(values)}]
        if empty:
            rundown.append({'empty': empty})
        return self.open(rundown)

    def send(self, frame, operation=None, *, relay=False, session='show'):
        client = self.air_relay if relay else self.air
        return client.post('frame_send', {'session': session, 'operation': operation or f'send-{frame}', 'frame': frame})

    def redact(self, first, last, operation='quiet', session='show'):
        return self.desk.post('redaction_submit', {
            'session': session, 'operation': operation, 'first': first, 'last': last,
        })

    def status(self, operation='quiet', session='show'):
        return self.desk.post('redaction_status', {'session': session, 'operation': operation})

    def history(self, session='show'):
        return self.air.post('air_history', {'session': session})


class RadioCase:
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix='liuqiao-test-')
        self.addCleanup(directory.cleanup)
        self.radio = Radio(directory.name)
        self.addCleanup(self.radio.stop)
        self.radio.start()


class BroadcastTest(RadioCase, unittest.TestCase):
    def test_original_and_empty_beat(self):
        opening = self.radio.add('opening', [120])
        notice = self.radio.add('notice', [-80])
        self.radio.open([
            {'clip': 'opening', 'revision': opening['revision'], 'offset': 0, 'count': 1},
            {'clip': 'notice', 'revision': notice['revision'], 'offset': 0, 'count': 1},
            {'empty': 1},
        ])
        self.radio.now = 3 * BEAT_NS
        first = self.radio.send(1)
        second = self.radio.send(2)
        blank = self.radio.send(3)
        self.assertEqual(first['audio_b64'], encoded(b'\x78\x00' * 160))
        self.assertEqual(second['audio_b64'], encoded(b'\xb0\xff' * 160))
        self.assertEqual((blank['kind'], blank['source'], blank['audio_b64']), ('empty', None, encoded(bytes(320))))
        self.assertEqual(self.radio.send(1), first)
        self.assertEqual(self.radio.history(), [first, second, blank])
        after_empty = self.radio.redact(3, 3)
        self.assertEqual(after_empty['frames'], [{'frame': 3, 'classification': 'sent_silence'}])

    def test_future_frame(self):
        self.radio.open_pcm([1, 2])
        self.radio.now = 19_999_999
        with self.assertRaisesRegex(ValueError, '^frame_not_due$'):
            self.radio.send(1)
        self.assertEqual(self.radio.desk.post('dispatch_status', {'session': 'show'})['cursor'], 0)
        self.assertEqual(self.radio.history(), [])
        self.radio.now = 40_000_000
        with self.assertRaisesRegex(ValueError, '^frame_not_next$'):
            self.radio.send(2)
        self.assertEqual(self.radio.desk.post('dispatch_status', {'session': 'show'})['cursor'], 0)
        self.radio.now = 20_000_000
        self.assertEqual(self.radio.send(1)['frame'], 1)
        with self.assertRaisesRegex(ValueError, '^frame_not_due$'):
            self.radio.send(2)
        with self.assertRaisesRegex(ValueError, '^session_not_found$'):
            self.radio.send(1, session='unknown')
        self.assertEqual([row['frame'] for row in self.radio.history()], [1])

    def test_replay_new_operation(self):
        self.radio.open_pcm([1, 2])
        self.radio.now = 2 * BEAT_NS
        first = self.radio.send(1)
        self.assertEqual(self.radio.send(1, 'replay-1'), first)
        with self.assertRaisesRegex(ValueError, '^operation_conflict$'):
            self.radio.send(2, 'replay-1')
        self.assertEqual(self.radio.history(), [first])
        self.radio.restart()
        self.assertEqual(self.radio.send(1, 'replay-1'), first)
        self.assertEqual(self.radio.send(2)['frame'], 2)

    def start_long_program(self, sample_41):
        self.radio.open_pcm([7] * 40 + [sample_41, 42, 43])
        self.radio.now = 43 * BEAT_NS
        for frame in range(1, 41):
            self.radio.send(frame)

    def test_redaction_spans_sent_and_queued(self):
        self.start_long_program(41)
        self.radio.to_air.dropped_sends.add(('show', 41))
        with self.assertRaises(PortUnavailable):
            self.radio.send(41, relay=True)
        held = HeldCandidate('show', 42)
        self.radio.to_desk.hold_candidate = held
        with ThreadPoolExecutor(max_workers=1) as worker:
            late_send = worker.submit(self.radio.send, 42)
            try:
                self.assertTrue(held.reached.wait(5), 'candidate relay did not receive frame 42')
                self.assertEqual(self.radio.desk.post('dispatch_status', {'session': 'show'})['cursor'], 42)
                self.assertEqual([row['frame'] for row in self.radio.history()], list(range(1, 42)))
                order = self.radio.redact(41, 42)
            finally:
                held.release.set()
            late_send.result(timeout=10)
        self.radio.send(43)
        history = self.radio.history()
        window = history[40:]
        expected_order = [
            {'frame': 41, 'classification': 'sent_original'},
            {'frame': 42, 'classification': 'must_silence'},
        ]
        expected_air = [[41, 'original'], [42, 'redacted'], [43, 'original']]
        actual_air = [[row['frame'], row['kind']] for row in window]
        self.assertEqual(
            (order.get('state'), order.get('frames'), actual_air),
            ('confirmed', expected_order, expected_air),
            'REDACTION_BOUNDARY_MISMATCH',
        )
        self.assertEqual([row['frame'] for row in history], list(range(1, 44)))
        self.assertEqual([row['audio_b64'] for row in window], [encoded(pcm([41])), encoded(bytes(320)), encoded(pcm([43]))])
        self.assertEqual(self.radio.status(), order)
        self.assertEqual(self.radio.send(41), window[0])
        self.assertEqual(len(self.radio.history()), 43)
        scenario('V4', {'interval': [41, 42], 'lost_reply': 41, 'held_candidate': 42},
                 expected_order, order['frames'], expected_air, actual_air,
                 ['schedule/dispatch.py', 'air/playout.py', 'air/redaction.py', 'desk/intake.py'],
                 'The real relay observed completion of send 41 before hiding its reply, and kept candidate 42 from reaching its write until redaction returned.')

    def test_same_bytes_original(self):
        self.start_long_program(0)
        original = self.radio.send(41)
        self.assertEqual((original['kind'], original['audio_b64']), ('original', encoded(bytes(320))))
        receipt = self.radio.redact(41, 42)
        self.assertEqual(receipt['frames'], [
            {'frame': 41, 'classification': 'sent_original'}, {'frame': 42, 'classification': 'must_silence'},
        ])
        self.assertEqual(self.radio.send(42)['kind'], 'redacted')
        self.assertEqual(self.radio.send(43)['kind'], 'original')

    def test_already_silent(self):
        self.start_long_program(0)
        self.radio.redact(41, 41, 'previous-quiet')
        silent = self.radio.send(41)
        self.assertEqual((silent['kind'], silent['audio_b64']), ('redacted', encoded(bytes(320))))
        receipt = self.radio.redact(41, 42)
        self.assertEqual(receipt['frames'], [
            {'frame': 41, 'classification': 'sent_silence'}, {'frame': 42, 'classification': 'must_silence'},
        ])
        self.assertEqual(self.radio.send(42)['kind'], 'redacted')
        self.assertEqual(self.radio.send(43)['kind'], 'original')

    def test_lost_redaction_reply_reopens(self):
        self.radio.open_pcm([12, 23, 34])
        self.radio.now = 3 * BEAT_NS
        first = self.radio.send(1)
        self.radio.to_air.drop_redaction_reply = True
        self.radio.to_air.block_redaction_status = True
        pending = self.radio.redact(1, 2)
        original_outcome = self.radio.to_air.last_outcome
        self.assertEqual(pending['state'], 'pending')
        self.assertEqual(self.radio.status(), pending)
        self.assertEqual(self.radio.history(), [first])
        played = self.radio.send(2)
        self.assertEqual(played['kind'], 'redacted')
        self.assertEqual(self.radio.status(), pending)
        self.assertEqual(self.radio.history(), [first, played])
        self.radio.restart()
        confirmed = self.radio.status()
        expected = [
            {'frame': 1, 'classification': 'sent_original'}, {'frame': 2, 'classification': 'must_silence'},
        ]
        self.assertEqual(confirmed['state'], 'confirmed')
        self.assertEqual(confirmed['frames'], expected)
        self.assertEqual({key: value for key, value in confirmed.items() if key != 'state'}, original_outcome)
        self.assertEqual(self.radio.redact(1, 2), confirmed)
        with self.assertRaisesRegex(ValueError, '^operation_conflict$'):
            self.radio.redact(1, 3)
        self.assertEqual(self.radio.air.post('frame_receipt', {'session': 'show', 'frame': 1}), first)
        actual_count = len(self.radio.history())
        self.assertEqual(actual_count, 2)
        scenario('V5.snapshot_after_playout', {'lost_outcome': 'quiet', 'frame_sent_before_lookup': 2},
                 expected, confirmed['frames'], 2, actual_count,
                 ['air/history.py', 'desk/status.py', 'desk/receipt.py'],
                 'Only frame 1 had committed when the relay captured the original outcome. Querying could leave only the two explicitly sent frames.')

    def test_pending_before_apply_resumes_by_original_number(self):
        self.radio.open_pcm([10, 20])
        self.radio.now = 2 * BEAT_NS
        self.radio.to_air.block_redaction_apply = True
        pending = self.radio.redact(1, 2)
        self.assertEqual(pending['state'], 'pending')
        self.assertEqual(self.radio.status(), pending)
        self.assertEqual(self.radio.send(1)['kind'], 'original')
        self.radio.restart()
        self.assertEqual(self.radio.status(), pending)
        result = self.radio.redact(1, 2)
        self.assertEqual(result['frames'], [
            {'frame': 1, 'classification': 'sent_original'}, {'frame': 2, 'classification': 'must_silence'},
        ])
        self.assertEqual(self.radio.send(2)['kind'], 'redacted')

    def test_unknown_order(self):
        self.radio.open_pcm([1])
        with self.assertRaisesRegex(ValueError, '^redaction_not_found$'):
            self.radio.status('never-registered')
        self.assertEqual(self.radio.history(), [])

    def test_redaction_id_parameter_conflict(self):
        self.radio.open_pcm([1, 2, 3])
        original = self.radio.redact(1, 2)
        with self.assertRaisesRegex(ValueError, '^operation_conflict$'):
            self.radio.redact(2, 3)
        self.assertEqual(self.radio.redact(1, 2), original)
        self.assertEqual(self.radio.status(), original)
        with self.assertRaisesRegex(ValueError, '^operation_conflict$'):
            AirClient(self.radio.air.url).apply_redaction('show', 'quiet', 2, 3)
        self.assertEqual(AirClient(self.radio.air.url).read_redaction('show', 'quiet')['last'], 2)

    def test_redaction_out_of_bounds(self):
        self.radio.open_pcm([1, 2])
        for first, last in ((0, 1), (1, 3), (2, 1)):
            with self.subTest(first=first, last=last):
                with self.assertRaisesRegex(ValueError, '^interval_out_of_bounds$'):
                    self.radio.redact(first, last)
        with self.assertRaisesRegex(ValueError, '^redaction_not_found$'):
            self.radio.status()
        self.assertEqual(self.radio.redact(1, 2)['state'], 'confirmed')
