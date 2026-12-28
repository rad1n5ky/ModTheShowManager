"""How the PS5 game lays out the pictures in its texture packs (TX12PS5).

The header and the entry table are the Switch game's (texlib.py). What differs:
  - pictures are stored as they are, not compressed;
  - a level is cut into 256-byte tiles, tile after tile and row after row, padded to whole tiles;
  - a chunk holds its levels SMALLEST FIRST, so the largest one is at its end;
  - the last chunk is usually a small copy (first level 0, one level), the same bytes as the largest level of that size.

Inside a tile the blocks (pixels, for uncompressed pictures) follow the PS5 chip's "256 byte standard" order. ORDER gives
it as the coordinate bits that make up a block's number in the tile, lowest first.
"""
import numpy as np

TILE = 256
# bytes per block -> (blocks across a tile, blocks down, bits of the number)
ORDER = {16: (4, 4, ('y0', 'y1', 'x0', 'x1')),
         8: (8, 4, ('x0', 'y0', 'y1', 'x1', 'x2')),
         4: (8, 8, ('x0', 'x1', 'y0', 'y1', 'y2', 'x2'))}
_AT = {}


def _numbers(bpb):
    """For each block of a tile, row by row, its number in the tile."""
    if bpb not in _AT:
        tw, th, bits = ORDER[bpb]
        y, x = np.mgrid[0:th, 0:tw]
        n = np.zeros((th, tw), np.int64)
        for i, (axis, k) in enumerate(bits):
            n |= (((x if axis == 'x' else y) >> int(k)) & 1) << i
        _AT[bpb] = n.ravel()
    return _AT[bpb]


def level_size(wb, hb, bpb):
    tw, th, _ = ORDER[bpb]
    return -(-wb // tw) * -(-hb // th) * TILE


def tile(linear, wb, hb, bpb):
    tw, th, _ = ORDER[bpb]
    nx, ny = -(-wb // tw), -(-hb // th)
    a = np.zeros((ny * th, nx * tw, bpb), np.uint8)
    a[:hb, :wb] = np.frombuffer(linear, np.uint8).reshape(hb, wb, bpb)
    a = a.reshape(ny, th, nx, tw, bpb).transpose(0, 2, 1, 3, 4).reshape(ny * nx, th * tw, bpb)
    out = np.empty_like(a)
    out[:, _numbers(bpb)] = a
    return out.tobytes()


def untile(data, wb, hb, bpb):
    tw, th, _ = ORDER[bpb]
    nx, ny = -(-wb // tw), -(-hb // th)
    a = np.frombuffer(data, np.uint8, nx * ny * TILE).reshape(ny * nx, th * tw, bpb)[:, _numbers(bpb)]
    a = a.reshape(ny, nx, th, tw, bpb).transpose(0, 2, 1, 3, 4).reshape(ny * th, nx * tw, bpb)
    return a[:hb, :wb].tobytes()


def plan(e, bpb, bs):
    """Where every level of an entry lies: [(level, width, height, offset in the entry's data, size)], the small copy
    last as level None. None when the entry is laid out in a way that is not known."""
    if bpb not in ORDER:
        return None
    sizes = []
    for m in range(e['mips']):
        w, h = max(1, e['w'] >> m), max(1, e['h'] >> m)
        sizes.append((w, h, level_size(-(-w // bs), -(-h // bs), bpb)))
    out, copies, seen = [], [], 0
    for c in e['recs']:
        if c['method'] or c['psize'] != c['usize']:
            return None                                  # packed: never seen in the PS5 game
        if c['slot'] and not c['start'] and c['count'] == 1:
            same = next((s for s in sizes if s[2] == c['usize']), None)
            if same is None:
                return None
            copies.append((None, *same[:2], c['rel'], c['usize']))
            continue
        if c['start'] != seen:
            return None
        seen += c['count']
        at = c['rel']
        for m in reversed(range(c['start'], min(seen, len(sizes)))):
            out.append((m, *sizes[m][:2], at, sizes[m][2]))
            at += sizes[m][2]
        if at - c['rel'] != c['usize']:
            return None
    return out + copies if seen == e['mips'] else None


def level(part, e, m):
    """The bytes of one level, blocks in rows. part(offset, size) reads from the pack."""
    _, w, h, at, size = next(p for p in e['plan'] if p[0] == m)
    bpb, bs = e['bpb'], e['bs']
    return untile(part(e['offset'] + at, size), -(-w // bs), -(-h // bs), bpb)


def write(d, e, encode):
    """Write every level in its place. encode(width, height) gives a level's blocks in rows."""
    done = {}
    for m, w, h, at, size in e['plan']:
        if (w, h) not in done:
            done[w, h] = tile(encode(w, h), -(-w // e['bs']), -(-h // e['bs']), e['bpb'])
        data = done[w, h]
        if len(data) != size:
            raise ValueError(f"{e['name']}: the level {w}x{h} came out as {len(data)} bytes, not {size}")
        d[e['offset'] + at:e['offset'] + at + size] = data
