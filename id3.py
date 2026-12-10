# ---------------------------------------------------------------- ID3 (mp3)
def _decode(enc: int, raw: bytes) -> str:
    codec = {0: "latin-1", 1: "utf-16", 2: "utf-16-be", 3: "utf-8"}.get(enc, "latin-1")
    try:
        s = raw.decode(codec)
    except UnicodeDecodeError:
        s = raw.decode("latin-1", "replace")
    return s.replace("\x00", "").strip()


def _synchsafe(b: bytes) -> int:
    return (b[0] << 21) | (b[1] << 14) | (b[2] << 7) | b[3]


def parse_id3(head: bytes, tail: bytes = b"") -> dict:
    """Достаёт title/artist/album/genre из ID3v2 (начало файла) и ID3v1 (конец файла).
    Читает только метаданные; звук не обрабатывается и не сохраняется."""
    out: dict = {}
    if head[:3] == b"ID3" and len(head) >= 10:
        ver = head[3]
        end = min(len(head), 10 + _synchsafe(head[6:10]))
        pos = 10
        names = {b"TIT2": "title", b"TPE1": "artist", b"TALB": "album", b"TCON": "genre"}
        while pos + 10 <= end:
            fid = head[pos:pos + 4]
            if not fid.strip(b"\x00"):
                break
            fsz = _synchsafe(head[pos + 4:pos + 8]) if ver == 4 else int.from_bytes(head[pos + 4:pos + 8], "big")
            if fsz <= 0:
                break
            body = head[pos + 10:pos + 10 + fsz]
            if fid in names and body:
                out[names[fid]] = _decode(body[0], body[1:])
            pos += 10 + fsz
    if len(tail) >= 128 and tail[-128:-125] == b"TAG":
        t = tail[-128:]
        for key, sl in (("title", slice(3, 33)), ("artist", slice(33, 63)), ("album", slice(63, 93))):
            val = t[sl].split(b"\x00")[0].decode("latin-1", "replace").strip()
            if val:
                out.setdefault(key, val)
    return {k: v[:120] for k, v in out.items() if v}

