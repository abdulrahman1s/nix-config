"""Steam's KeyValues formats: the text form of appmanifest_*.acf and
libraryfolders.vdf, and the binary form inside appcache/appinfo.vdf."""

import struct

# ── Text KeyValues ───────────────────────────────────────────

_ESCAPES = {"n": "\n", "t": "\t", "\\": "\\", '"': '"'}


def _tokens(text):
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c.isspace():
            i += 1
        elif c == "/" and text.startswith("//", i):
            i = text.find("\n", i)
            if i < 0:
                return
        elif c in "{}":
            yield c
            i += 1
        elif c == '"':
            i += 1
            out = []
            while i < n and text[i] != '"':
                if text[i] == "\\" and i + 1 < n:
                    out.append(_ESCAPES.get(text[i + 1], "\\" + text[i + 1]))
                    i += 2
                else:
                    out.append(text[i])
                    i += 1
            if i >= n:
                raise ValueError("unterminated string")
            i += 1
            yield ("str", "".join(out))
        else:
            start = i
            while i < n and not text[i].isspace() and text[i] not in '{}"':
                i += 1
            yield ("str", text[start:i])


def loads(text):
    """Parse text KeyValues into nested dicts, keeping key order."""
    stack = [{}]
    key = None
    for token in _tokens(text):
        if token == "{":
            if key is None:
                raise ValueError("block without a key")
            child = {}
            stack[-1][key] = child
            stack.append(child)
            key = None
        elif token == "}":
            if len(stack) == 1 or key is not None:
                raise ValueError("unbalanced block")
            stack.pop()
        elif key is None:
            key = token[1]
        else:
            stack[-1][key] = token[1]
            key = None
    if len(stack) != 1 or key is not None:
        raise ValueError("unexpected end of file")
    return stack[0]


def _quote(value):
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def dumps(data):
    """Serialize nested dicts the way Steam writes its .acf/.vdf files."""
    lines = []

    def emit(node, depth):
        indent = "\t" * depth
        for key, value in node.items():
            if isinstance(value, dict):
                lines.append(indent + _quote(key))
                lines.append(indent + "{")
                emit(value, depth + 1)
                lines.append(indent + "}")
            else:
                lines.append(f"{indent}{_quote(key)}\t\t{_quote(str(value))}")

    emit(data, 0)
    return "\n".join(lines) + "\n"


# ── Binary appinfo.vdf ───────────────────────────────────────

_MAGIC_V28 = 0x07564428
_MAGIC_V29 = 0x07564429  # keys are indexes into a string table at the end
# Each entry is appid and size, then (within size) info state, last-updated time,
# PICS token, text SHA-1, change number and binary SHA-1 before the KeyValues blob.
_ENTRY_HEADER = 4 + 4 + 8 + 20 + 4 + 20


def _cstring(blob, offset):
    end = blob.index(b"\0", offset)
    return blob[offset:end].decode("utf-8", "replace"), end + 1


def _binary_kv(blob, offset, keys):
    out = {}
    while True:
        kind = blob[offset]
        offset += 1
        if kind in (0x08, 0x0B):
            return out, offset
        if keys is None:
            key, offset = _cstring(blob, offset)
        else:
            key = keys[struct.unpack_from("<i", blob, offset)[0]]
            offset += 4
        if kind == 0x00:
            value, offset = _binary_kv(blob, offset, keys)
        elif kind == 0x01:
            value, offset = _cstring(blob, offset)
        elif kind in (0x02, 0x04, 0x06):
            value = struct.unpack_from("<i", blob, offset)[0]
            offset += 4
        elif kind == 0x03:
            value = struct.unpack_from("<f", blob, offset)[0]
            offset += 4
        elif kind == 0x07:
            value = struct.unpack_from("<Q", blob, offset)[0]
            offset += 8
        elif kind == 0x0A:
            value = struct.unpack_from("<q", blob, offset)[0]
            offset += 8
        else:
            raise ValueError(f"unknown binary KeyValues type {kind:#x} at {offset - 1}")
        out[key] = value


class AppInfo:
    """Steam's cache of app metadata. Only the apps asked for are decoded."""

    def __init__(self, path):
        with open(path, "rb") as f:
            self._blob = blob = f.read()
        magic = struct.unpack_from("<I", blob, 0)[0]
        if magic == _MAGIC_V29:
            table = struct.unpack_from("<q", blob, 8)[0]
            count = struct.unpack_from("<I", blob, table)[0]
            offset, self._keys = table + 4, []
            for _ in range(count):
                key, offset = _cstring(blob, offset)
                self._keys.append(key)
            offset = 16
        elif magic == _MAGIC_V28:
            self._keys, offset = None, 8
        else:
            raise ValueError(f"unsupported appinfo.vdf format {magic:#x}")

        self._index = {}
        while True:
            appid = struct.unpack_from("<I", blob, offset)[0]
            if appid == 0:
                break
            size = struct.unpack_from("<I", blob, offset + 4)[0]
            self._index[appid] = offset + 8
            offset += 8 + size

    def __contains__(self, appid):
        return int(appid) in self._index

    def get(self, appid):
        """The app's `appinfo` section, or None when Steam has not cached it."""
        start = self._index.get(int(appid))
        if start is None:
            return None
        data, _ = _binary_kv(self._blob, start + _ENTRY_HEADER, self._keys)
        return data.get("appinfo", data)
