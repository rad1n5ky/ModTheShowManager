"""Layout records: how a texture pack tells the game what a texture of one size looks like.

Every pack ends its table with a block of layouts, one per texture size in it, and each texture names the layouts of
its chunks by hash. A texture that changes size needs its new layouts in there, under the hash the game works out
itself (XXH64 of the mip records, seed 0xba5701).

The record format and the hash are from Fastball Mod Manager (github.com/987G/fastball-mod-manager), MIT License,
Copyright (c) 2026 987G. Permission is hereby granted, free of charge, to any person obtaining a copy of this software
and associated documentation files (the "Software"), to deal in the Software without restriction, including without
limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software,
and to permit persons to whom the Software is furnished to do so, subject to the following conditions: The above
copyright notice and this permission notice shall be included in all copies or substantial portions of the Software.
THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE
WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR
COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR
OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
"""
import struct

SEED = 0xba5701


def body(w, h, mips, bpb, bs):
    """A layout record after its hash. bpb: bytes per block, bs: pixels per block side."""
    out, offset = bytearray(struct.pack('<8xI12x', mips)), 0
    for m in range(mips):
        mw, mh = max(1, w >> m), max(1, h >> m)
        size = -(-mw // bs) * -(-mh // bs) * bpb
        out += struct.pack('<IIHHHHHHIII', offset, mw * mh * bpb // (bs * bs), mw, mh, 1, 1, -(-mw // 4), -(-mh // 4),
                           size, 1, 0)
        offset += size
    return bytes(out)


def name(record):
    """The 8 bytes the game files a layout under."""
    return struct.pack('<Q', xxh64(record[0x18:], SEED))


def records(block):
    """({record after its hash: hash}, bytes used) of a pack's layout block, or None when it is not one."""
    if len(block) < 0x10:
        return None
    out, pos = {}, 0x10
    for _ in range(struct.unpack_from('<I', block, 0)[0]):
        if pos + 0x20 > len(block):
            return None
        end = pos + 0x20 + 0x20 * struct.unpack_from('<I', block, pos + 16)[0]
        if end > len(block):
            return None
        out[bytes(block[pos + 8:end])] = bytes(block[pos:pos + 8])
        pos = end
    return out, pos


_M = (1 << 64) - 1
P1 = 0x9E3779B185EBCA87
P2 = 0xC2B2AE3D27D4EB4F
P3 = 0x165667B19E3779F9
P4 = 0x85EBCA77C2B2AE63
P5 = 0x27D4EB2F165667C5


def _rotl(x, r):
    return ((x << r) | (x >> (64 - r))) & _M


def _round(acc, lane):
    return (_rotl((acc + lane * P2) & _M, 31) * P1) & _M


def _merge(h, acc):
    return ((h ^ _round(0, acc)) * P1 + P4) & _M


def xxh64(data, seed=0):
    """XXH64 of data with seed, as an int."""
    data = bytes(data)
    n, i, seed = len(data), 0, seed & _M
    if n >= 32:
        v = [(seed + P1 + P2) & _M, (seed + P2) & _M, seed, (seed - P1) & _M]
        while i + 32 <= n:
            lanes = struct.unpack_from("<4Q", data, i)
            v = [_round(a, b) for a, b in zip(v, lanes)]
            i += 32
        h = (_rotl(v[0], 1) + _rotl(v[1], 7) + _rotl(v[2], 12) + _rotl(v[3], 18)) & _M
        for acc in v:
            h = _merge(h, acc)
    else:
        h = (seed + P5) & _M
    h = (h + n) & _M
    while i + 8 <= n:
        h ^= _round(0, struct.unpack_from("<Q", data, i)[0])
        h = (_rotl(h, 27) * P1 + P4) & _M
        i += 8
    if i + 4 <= n:
        h ^= (struct.unpack_from("<I", data, i)[0] * P1) & _M
        h = (_rotl(h, 23) * P2 + P3) & _M
        i += 4
    while i < n:
        h ^= (data[i] * P5) & _M
        h = (_rotl(h, 11) * P1) & _M
        i += 1
    h ^= h >> 33
    h = (h * P2) & _M
    h ^= h >> 29
    h = (h * P3) & _M
    return h ^ (h >> 32)
