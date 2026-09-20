"""Generate a real, valid MP3 of a given duration.

Silent audio, but genuine MPEG-1 Layer III frames, so mutagen and anything else
that reads duration sees what it expects. Used so the tests exercise the same
duration path as production instead of stubbing it out.
"""
# MPEG-1 Layer III, 128 kbps, 44100 Hz, stereo. 1152 samples per frame.
_HEADER = b"\xff\xfb\x90\x00"
_FRAME_SAMPLES = 1152
_RATE = 44100
_FRAME_BYTES = 144 * 128000 // _RATE          # 417


def mp3_bytes(seconds: float) -> bytes:
    frames = max(1, round(seconds * _RATE / _FRAME_SAMPLES))
    return (_HEADER + b"\x00" * (_FRAME_BYTES - len(_HEADER))) * frames
