from dataclasses import asdict

from air.stream import AirClient, PortUnavailable
from review.archive import ReviewArchive
from review.coverage import compare_coverage
from review.evidence import collect_close_evidence
from review.reconcile import reconcile_frames
from schedule.session import SessionStore, console_transaction


def close_session(path, air: AirClient, session: str) -> dict:
    with console_transaction(path) as db:
        SessionStore(db).get_session(session)
        existing = ReviewArchive(db).find_by_session(session)
        if existing is not None:
            return existing
    try:
        snapshot = air.read_close_snapshot(session)
    except PortUnavailable:
        return {'state': 'incomplete', 'session': session, 'reason': 'air_unavailable'}

    with console_transaction(path, write=True) as db:
        archive = ReviewArchive(db)
        existing = archive.find_by_session(session)
        if existing is not None:
            return existing
        evidence = collect_close_evidence(db, session, snapshot)
        coverage = compare_coverage(evidence)
        if not coverage.complete:
            return {'state': 'incomplete', 'session': session, 'coverage': asdict(coverage)}
        report = {
            'state': 'closed',
            'session': session,
            'report_id': f'review-{session}',
            'coverage': asdict(coverage),
            'rows': [asdict(row) for row in reconcile_frames(evidence)],
            'orders': evidence.orders,
        }
        archive.store_report(report)
        SessionStore(db).mark_closed(session, report['report_id'])
        return report
