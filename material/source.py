from dataclasses import dataclass

from material.frames import silence_frame
from material.library import MaterialLibrary


@dataclass(frozen=True)
class SourceFrame:
    kind: str
    samples: bytes
    source: dict | None


def read_source_frame(library: MaterialLibrary, clip: str, revision: int, offset: int) -> SourceFrame:
    samples = library.read_frame(clip, revision, offset)
    return SourceFrame('original', samples, {'clip': clip, 'revision': revision, 'offset': offset})


def make_empty_frame() -> SourceFrame:
    return SourceFrame('empty', silence_frame(), None)
