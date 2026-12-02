from dataclasses import dataclass

from material.library import MaterialLibrary


@dataclass(frozen=True)
class ClipSpan:
    clip: str
    revision: int
    offset: int
    count: int


def preview_span(
    library: MaterialLibrary, clip: str, revision: int, offset: int, count: int
) -> ClipSpan:
    if type(offset) is not int or offset < 0 or type(count) is not int or count < 1:
        raise ValueError('invalid_span')
    material = library.find_revision(clip, revision)
    if material is None:
        raise ValueError('material_not_found')
    if offset + count > material.frames:
        raise ValueError('span_out_of_bounds')
    return ClipSpan(material.clip, material.revision, offset, count)
