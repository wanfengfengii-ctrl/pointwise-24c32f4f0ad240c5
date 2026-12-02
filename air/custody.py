import hashlib

KINDS = ('original', 'empty', 'redacted')


def audio_digest(audio_b64: str) -> str:
    return hashlib.sha256(audio_b64.encode('ascii')).hexdigest()
