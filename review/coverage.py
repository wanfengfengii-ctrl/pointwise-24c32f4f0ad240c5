from dataclasses import dataclass

from review.evidence import CloseEvidence


@dataclass(frozen=True)
class CoverageSummary:
    planned: int
    delivered: int
    missing: list[int]

    @property
    def complete(self) -> bool:
        return not self.missing


def compare_coverage(evidence: CloseEvidence) -> CoverageSummary:
    plan = {beat.frame: beat.source for beat in evidence.plan}
    delivered = set()
    for receipt in evidence.deliveries:
        frame = receipt['frame']
        if (
            receipt['session'] != evidence.session or frame in delivered
            or frame not in plan or receipt['source'] != plan[frame]
        ):
            raise ValueError('invalid_close_evidence')
        delivered.add(frame)
    missing = [frame for frame in plan if frame not in delivered]
    return CoverageSummary(len(plan), len(delivered), missing)
