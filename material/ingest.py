from dataclasses import asdict

from material.frames import STATION_FORMAT, count_frames
from material.library import ClipRevision, MaterialLibrary


def validate_samples(format_fields: dict, samples: bytes) -> int:
    expected = asdict(STATION_FORMAT)
    if (
        not isinstance(format_fields, dict)
        or format_fields.keys() != expected.keys()
        or any(type(format_fields[name]) is not int for name in expected)
        or format_fields != expected
    ):
        raise ValueError('incompatible_format')
    return count_frames(samples)


def add_material(
    library: MaterialLibrary, clip: str, format_fields: dict, samples: bytes
) -> ClipRevision:
    frames = validate_samples(format_fields, samples)
    return library.store_revision(clip, samples, frames)
