from dataclasses import dataclass

from material.library import MaterialLibrary
from material.preview import preview_span
from schedule.timing import MAX_PROGRAM_FRAMES


@dataclass(frozen=True)
class RundownEntry:
    count: int
    clip: str | None = None
    revision: int | None = None
    offset: int | None = None

    @classmethod
    def from_json(cls, item: dict) -> 'RundownEntry':
        if not isinstance(item, dict):
            raise ValueError('invalid_rundown')
        if item.keys() == {'empty'}:
            return cls(item['empty'])
        if item.keys() != {'clip', 'revision', 'offset', 'count'}:
            raise ValueError('invalid_rundown')
        clip, revision = item['clip'], item['revision']
        if (
            not isinstance(clip, str) or not clip.strip() or len(clip) > 128
            or '\x00' in clip or any(0xD800 <= ord(char) <= 0xDFFF for char in clip)
            or type(revision) is not int or not 1 <= revision < 2**63
        ):
            raise ValueError('invalid_rundown')
        return cls(item['count'], clip, revision, item['offset'])


@dataclass(frozen=True)
class PlannedBeat:
    frame: int
    clip: str | None
    revision: int | None
    offset: int | None

    @property
    def source(self) -> dict | None:
        if self.clip is None:
            return None
        return {'clip': self.clip, 'revision': self.revision, 'offset': self.offset}

    def to_json(self) -> dict:
        return {'frame': self.frame, 'source': self.source}


@dataclass(frozen=True)
class FrozenRundown:
    spans: list[dict]
    beats: list[PlannedBeat]


def compile_rundown(library: MaterialLibrary, entries: list) -> FrozenRundown:
    if not isinstance(entries, list) or not entries:
        raise ValueError('invalid_rundown')
    spans, beats = [], []
    for raw in entries:
        entry = RundownEntry.from_json(raw)
        if type(entry.count) is not int or entry.count < 1:
            raise ValueError('invalid_span')
        first = len(beats) + 1
        last = first + entry.count - 1
        if last > MAX_PROGRAM_FRAMES:
            raise ValueError('rundown_too_long')
        if entry.clip is None:
            segment = [PlannedBeat(frame, None, None, None) for frame in range(first, last + 1)]
        else:
            span = preview_span(library, entry.clip, entry.revision, entry.offset, entry.count)
            segment = [
                PlannedBeat(first + index, span.clip, span.revision, span.offset + index)
                for index in range(span.count)
            ]
        spans.append({'first': first, 'last': last, 'count': entry.count, 'source': segment[0].source})
        beats.extend(segment)
    return FrozenRundown(spans, beats)
