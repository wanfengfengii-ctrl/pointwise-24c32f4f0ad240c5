from dataclasses import dataclass


@dataclass(frozen=True)
class FrameFormat:
    rate_hz: int = 8000
    channels: int = 1
    sample_bytes: int = 2
    samples_per_frame: int = 160

    @property
    def frame_bytes(self) -> int:
        return self.channels * self.sample_bytes * self.samples_per_frame


STATION_FORMAT = FrameFormat()


def count_frames(samples: bytes, fmt: FrameFormat = STATION_FORMAT) -> int:
    frames, remainder = divmod(len(samples), fmt.frame_bytes)
    if remainder:
        raise ValueError('partial_frame')
    if frames == 0:
        raise ValueError('empty_material')
    return frames


def slice_frame(offset: int, fmt: FrameFormat = STATION_FORMAT) -> slice:
    if type(offset) is not int or offset < 0:
        raise ValueError('invalid_span')
    start = offset * fmt.frame_bytes
    return slice(start, start + fmt.frame_bytes)


def silence_frame(fmt: FrameFormat = STATION_FORMAT) -> bytes:
    return bytes(fmt.frame_bytes)
