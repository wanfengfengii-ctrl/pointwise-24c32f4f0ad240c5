import argparse
import base64
import json
import struct
import tempfile
import time
from contextlib import ExitStack, contextmanager
from dataclasses import asdict
from pathlib import Path
from threading import Event

from air.stream import (
    AirClient, JsonClient, JsonService, decode_audio, integer_field, operation_fields,
    optional_positive_integer, running, serve_air, text_field,
)
from desk.custody import KINDS, DeskCustody
from desk.intake import submit_redaction
from desk.orders import DeskOrderStore
from desk.status import get_redaction_status
from material.frames import STATION_FORMAT
from material.ingest import add_material
from material.library import MaterialLibrary
from review.archive import ReviewArchive
from review.close import close_session
from schedule.dispatch import DispatchQueue
from schedule.session import SessionStore, console_transaction


def initialize_console(path) -> None:
    with console_transaction(path, write=True) as db:
        MaterialLibrary(db).initialize()
        SessionStore(db).initialize()
        DispatchQueue(db).initialize()
        DeskOrderStore(db).initialize()
        DeskCustody(db).initialize()
        ReviewArchive(db).initialize()


def serve_console(path, air: AirClient, now=time.time_ns, port: int = 0) -> JsonService:
    initialize_console(path)

    def ingest(data):
        clip = text_field(data, 'clip')
        samples = decode_audio(data.get('audio_b64'))
        with console_transaction(path, write=True) as db:
            revision = add_material(MaterialLibrary(db), clip, data.get('format'), samples)
            return asdict(revision)

    def material_get(data):
        clip, revision = text_field(data, 'clip'), integer_field(data, 'revision')
        with console_transaction(path) as db:
            found = MaterialLibrary(db).find_revision(clip, revision)
            if found is None:
                raise ValueError('material_not_found')
            return asdict(found)

    def open_program(data):
        hot_frames = optional_positive_integer(data, 'hot_frames')
        with console_transaction(path, write=True) as db:
            return SessionStore(db).open_session(
                text_field(data, 'session'), data.get('rundown'), now(), hot_frames,
            )

    def program_info(data, *, include_beats=False):
        session = text_field(data, 'session')
        with console_transaction(path) as db:
            store = SessionStore(db)
            program = store.get_session(session).to_json()
            if include_beats:
                program['beats'] = [beat.to_json() for beat in store.list_beats(session)]
            return program

    def offer(data):
        session, frame = text_field(data, 'session'), integer_field(data, 'frame')
        with console_transaction(path, write=True) as db:
            return DispatchQueue(db).offer_frame(session, frame, now())

    def custody_store(data):
        session = text_field(data, 'session')
        frame = integer_field(data, 'frame')
        operation = text_field(data, 'operation')
        kind = data.get('kind')
        source = data.get('source')
        audio_b64 = data.get('audio_b64')
        if kind not in KINDS or not isinstance(audio_b64, str):
            raise ValueError('invalid_request')
        if source is not None and not isinstance(source, dict):
            raise ValueError('invalid_request')
        with console_transaction(path, write=True) as db:
            SessionStore(db).get_session(session)
            return DeskCustody(db).store(session, frame, operation, kind, source, audio_b64)

    def custody_audio(data):
        session, frame = text_field(data, 'session'), integer_field(data, 'frame')
        with console_transaction(path) as db:
            held = DeskCustody(db).read(session, frame)
            if held is None:
                raise ValueError('frame_not_found')
            return {'session': session, 'frame': frame, 'audio_b64': held['audio_b64'],
                    'audio_sha256': held['audio_sha256']}

    def dispatch_status(data):
        session = text_field(data, 'session')
        with console_transaction(path) as db:
            SessionStore(db).get_session(session)
            return {'session': session, 'cursor': DispatchQueue(db).read_cursor(session)}

    def redact(data):
        session, operation = operation_fields(data)
        return submit_redaction(path, air, session, operation, integer_field(data, 'first'), integer_field(data, 'last'))

    def redaction_status(data):
        session, operation = operation_fields(data)
        return get_redaction_status(path, air, session, operation)

    def report(data):
        with console_transaction(path) as db:
            return ReviewArchive(db).get_report(text_field(data, 'report_id'))

    def reports(data):
        with console_transaction(path) as db:
            return ReviewArchive(db).list_reports()

    return JsonService({
        '/material_add': ingest,
        '/material_get': material_get,
        '/session_open': open_program,
        '/session_get': lambda data: program_info(data, include_beats=True),
        '/internal_session': program_info,
        '/dispatch_status': dispatch_status,
        '/internal_candidate': offer,
        '/internal_custody': custody_store,
        '/internal_audio': custody_audio,
        '/redaction_submit': redact,
        '/redaction_status': redaction_status,
        '/session_close': lambda data: close_session(path, air, text_field(data, 'session')),
        '/review_get': report,
        '/review_list': reports,
    }, port)


@contextmanager
def station(desk_path, air_path, *, now=time.time_ns, desk_port=0, air_port=0):
    air_client = AirClient('')
    with ExitStack() as stack:
        console = stack.enter_context(running(serve_console(desk_path, air_client, now, desk_port)))
        console_client = JsonClient(console.url)
        air = stack.enter_context(running(serve_air(air_path, console_client, air_port)))
        air_client.url = air.url
        yield console_client, air_client


def run_demo() -> None:
    sample_path = Path(__file__).resolve().parents[1] / 'samples' / 'day.json'
    sample = json.loads(sample_path.read_text(encoding='utf-8'))
    session = sample['session']
    identity = {'session': session}
    now_ns = 0
    with tempfile.TemporaryDirectory(prefix='liuqiao-') as directory:
        root = Path(directory)
        with station(root / 'desk.sqlite', root / 'air.sqlite', now=lambda: now_ns) as (desk, air):
            revisions = {}
            for material in sample['materials']:
                clip = material['clip']
                pcm = b''.join(
                    struct.pack('<h', sample_value) * STATION_FORMAT.samples_per_frame
                    for sample_value in material['frame_samples']
                )
                revision = desk.post('material_add', {
                    'clip': clip, 'format': asdict(STATION_FORMAT),
                    'audio_b64': base64.b64encode(pcm).decode('ascii'),
                })
                revisions[clip] = revision['revision']
            rundown = [
                item if 'empty' in item else {**item, 'revision': revisions[item['clip']]}
                for item in sample['rundown']
            ]
            program = desk.post('session_open', {**identity, 'rundown': rundown})
            now_ns = program['opened_ns'] + 60_000_000
            air.post('frame_send', {**identity, 'operation': 'send-1', 'frame': 1})
            order = {**identity, 'operation': 'quiet-notice', 'first': 2, 'last': 2}
            desk.post('redaction_submit', order)
            for frame in (2, 3):
                air.post('frame_send', {**identity, 'operation': f'send-{frame}', 'frame': frame})
            receipt = desk.post('redaction_status', {**identity, 'operation': order['operation']})
            report = desk.post('session_close', identity)
            stored = desk.post('review_get', {'report_id': report['report_id']})
            kinds = [row['actual_kind'] for row in stored['rows']]
            if receipt['state'] != 'confirmed' or kinds != ['original', 'redacted', 'empty'] or stored != report:
                raise RuntimeError('demo_program_mismatch')
            print(json.dumps({'redaction': receipt, 'review': stored}, ensure_ascii=False, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(description='柳桥社区电台延时播出服务')
    modes = parser.add_subparsers(dest='mode', required=True)
    modes.add_parser('demo')
    live = modes.add_parser('serve')
    live.add_argument('--desk-db', required=True, type=Path)
    live.add_argument('--air-db', required=True, type=Path)
    live.add_argument('--desk-port', type=int, default=8765)
    live.add_argument('--air-port', type=int, default=8766)
    args = parser.parse_args()
    if args.mode == 'demo':
        run_demo()
        return
    if args.desk_db.resolve() == args.air_db.resolve():
        parser.error('desk and air require separate database files')
    with station(args.desk_db, args.air_db, desk_port=args.desk_port, air_port=args.air_port) as (desk, air):
        print(json.dumps({'console': desk.url, 'air': air.url}), flush=True)
        try:
            Event().wait()
        except KeyboardInterrupt:
            return


if __name__ == '__main__':
    main()
