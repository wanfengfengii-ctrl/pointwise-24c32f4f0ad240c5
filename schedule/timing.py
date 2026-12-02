from dataclasses import dataclass

from material.frames import STATION_FORMAT


MAX_PROGRAM_FRAMES = 180_000


@dataclass(frozen=True)
class BeatClock:
    opened_ns: int

    def elapsed_beats(self, now_ns: int) -> int:
        elapsed_ns = max(0, now_ns - self.opened_ns)
        beat_denominator = STATION_FORMAT.samples_per_frame * 1_000_000_000
        return elapsed_ns * STATION_FORMAT.rate_hz // beat_denominator

    def is_due(self, frame: int, now_ns: int) -> bool:
        return 1 <= frame <= self.elapsed_beats(now_ns)
