"""Extract visible text from the current slide list of a PowerPoint 97–2003 file."""
from struct import unpack_from

import olefile


def records(data, offset=0):
    """Iterate bounded MS-PPT record headers and payloads without copying containers."""
    while offset < len(data):
        flags, kind, length = unpack_from("<HHI", data, offset)
        offset += 8
        if length > len(data) - offset:
            raise ValueError("Truncated PowerPoint record")
        yield kind, flags, data[offset:offset + length]
        offset += length


def payload_at(data, offset, *expected):
    kind, _, payload = next(records(data, offset))
    if kind not in expected:
        raise ValueError("Invalid PowerPoint record reference")
    return payload


def persist_directory(data, edit):
    # Follow UserEditAtom records newest first. An incremental save can reference
    # unchanged slides from earlier edits. Only the newest offset for each ID applies.
    offsets = {}
    while edit:
        user_edit = payload_at(data, edit, 4085)
        previous, directory = unpack_from("<II", user_edit, 8)
        if not previous < directory < edit:
            raise ValueError("Invalid PowerPoint edit chain")
        entries = payload_at(data, directory, 6001, 6002)
        if directory + 8 + len(entries) > edit:
            raise ValueError("Overlapping PowerPoint records")
        pos = 0
        while pos < len(entries):
            entry, = unpack_from("<I", entries, pos)
            pos += 4
            start, count = entry & 0xFFFFF, entry >> 20
            for key in range(start, start + count):
                offset, = unpack_from("<I", entries, pos)
                offsets.setdefault(key, offset)
                pos += 4
        edit = previous
    return offsets


def text_atom(kind, payload):
    # TextBytesAtom stores the low byte of each Unicode character.
    encoding = "utf-16-le" if kind == 4000 else "latin-1"
    text = bytes(payload).decode(encoding).replace("\x00", "")
    return "\n".join(text.strip().splitlines())


def shape_text(data, depth=0):
    if depth > 32:
        raise ValueError("Too many nested PowerPoint groups")
    for kind, flags, payload in records(data):
        if kind in (4000, 4008):
            yield text_atom(kind, payload)
        elif kind == 0xF00D or (kind in (1036, 0xF002, 0xF003, 0xF004) and flags & 15 == 15):
            # Drawing, group, shape and client textbox containers only.
            yield from shape_text(payload, depth + 1)


def extract_ppt_text(file):
    file.seek(0)
    with olefile.OleFileIO(file) as deck:
        current = deck.openstream("Current User").read(20)
        token, edit = unpack_from("<II", current, 12)
        if token != 0xE391C05F:
            raise ValueError("Encrypted or unsupported PowerPoint file")
        data = memoryview(deck.openstream("PowerPoint Document").read())

    offsets = persist_directory(data, edit)
    document = payload_at(data, offsets[1], 1000)
    # SlideListWithText instance zero lists slides. Other instances are masters or notes.
    listing = next(body for kind, flags, body in records(document) if kind == 4080 and flags >> 4 == 0)
    slides = []
    seen = set()
    for kind, _, payload in records(listing):
        if kind == 1011:  # SlidePersistAtom
            key, = unpack_from("<I", payload)
            offset = offsets[key]
            if offset in seen:
                raise ValueError("Duplicate slide reference")
            seen.add(offset)
            slides.append((offset, []))
        elif kind in (4000, 4008):
            slides[-1][1].append(text_atom(kind, payload))

    result = []
    for number, (offset, lines) in enumerate(slides, 1):
        lines.extend(shape_text(payload_at(data, offset, 1006)))
        result.append({"slide_number": number, "text": "\n".join(filter(None, lines))})
    return result
