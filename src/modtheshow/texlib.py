"""Texture packs from MLB The Show 26: read, export to PNG, replace from PNG. This is the Switch game's TX12NSW; the PS5
game's TX12PS5 has the same table and its own picture layout (ps5tex.py).

File layout (little endian):
  0x00  char[8] "TX12NSW\\0"   0x08 u32 version (12)
  0x0C  u32 packed data size  0x10 u32 unpacked data size  0x14 u32 entry size (0x140)
  0x20  entries, 0x140 bytes each, then a lookup table, then the payloads
Entry:
  0x00  u64 hash  0x10 char[64] name  0x50 u8[16] hash  0xB0 preview descriptor (0xC0 size, 0xC4 u16 w, h)
  0x60  u32 unpacked size  0x64 u16 width  0x66 u16 height  0x68 u16 depth  0x6A u16 layers  0x6C u32 mip count
  0xD0  4 chunk records of 0x14 bytes: u32 unpacked size, u32 packed size, u32 offset from the payload start,
        u32 offset in the unpacked image, u8 ?, u8 first mip level, u8 level count, u8 ?
        Big textures split mip 0 / mip 1 / the rest; record 4 can hold a preview copy at most 32 pixels across.
  0x120 f32[4] average colour  0x130 u32 flags  0x134 u32 absolute payload offset  0x13C u16 pixel format
Each chunk: LZ4 block, Tegra X1 block-linear swizzle, one level after another.
"""
import hashlib
import math
import os
import struct

import lz4.block  # noqa: E402

from . import ps5tex, texlayout

try:
    import numpy as np
except ImportError:      # the plain-Python path below still works, just slower
    np = None

PACKS = (b'TX12NSW', b'TX12PS5')
ENTRY = 0x140
MAX_SIDE = 8192     # largest side a higher-resolution replacement may have
STRIP = 8   # block rows per decode/encode call: keeps native buffers small (big ones crash on Windows)

# pixel format -> (codec, bytes per block, block size in pixels, can import)
FORMATS = {
    0x16: ('bc7', 16, 4, True),
    0x07: ('bc3', 16, 4, True),
    0x0D: ('bc1', 8, 4, True),
    0x06: ('bc3', 16, 4, True),
    0x13: ('bc4', 8, 4, True),    # one channel (greyscale): barrel stamps, masks
    0x02: ('rgba', 4, 1, True),
    0x05: ('bc1', 8, 4, False),   # normal maps (UI)
    0x59: ('astc', 16, 6, False), # ASTC 6x6: stadium props, roughness and normal maps
}


def _div(a, b):
    return (a + b - 1) // b


class Tex:
    def __init__(self, path, readonly=False):
        """readonly maps the file instead of loading it, for looking at a few textures in a big pack. Call close(). A PS5
        pack is not mapped then (its pictures are stored unpacked, so packs are big, and a mapped file can't be
        replaced on Windows): the table is read here and each picture when it is asked for."""
        self.path = path
        self._f = None
        self._new = {}                                         # layouts to add: {record after its hash: hash}
        self._size = os.path.getsize(path)
        with open(path, 'rb') as f:
            head = f.read(0x20)
            self._lazy = readonly and head[:7] == b'TX12PS5'
            if self._lazy:
                self.d = head + f.read(min(struct.unpack_from('<I', head, 0x14)[0], 65536) * ENTRY)
        if self._lazy:
            pass
        elif readonly:
            import mmap
            self._f = open(path, 'rb')
            self.d = mmap.mmap(self._f.fileno(), 0, access=mmap.ACCESS_READ)
        else:
            self.d = bytearray(open(path, 'rb').read())
        if self.d[:7] not in PACKS:
            raise ValueError(f'{path}: not a texture pack of the game')
        self.ps5 = self.d[:7] == b'TX12PS5'
        self.entries = []
        o, first = 0x20, self._size
        count = struct.unpack_from('<I', self.d, 0x14)[0]      # what follows the last entry is not one
        while o + ENTRY <= first and len(self.entries) < count:
            e = self._entry(o)
            if not e['name'] or e['offset'] < o + ENTRY or e['offset'] >= self._size:
                break
            first = min(first, e['offset'])
            self.entries.append(e)
            o += ENTRY

    def _entry(self, o):
        d = self.d
        name = bytes(d[o + 0x10:o + 0x50]).split(b'\0')[0].decode('ascii', 'replace')
        _, w, h = struct.unpack_from('<IHH', d, o + 0x60)
        mips = struct.unpack_from('<I', d, o + 0x6C)[0] or 1
        usize, psize = struct.unpack_from('<II', d, o + 0xD0)
        flags, off = struct.unpack_from('<II', d, o + 0x130)
        fmt = struct.unpack_from('<H', d, o + 0x13C)[0]
        pw, ph = struct.unpack_from('<HH', d, o + 0xC4)   # preview descriptor (0xB0..0xCF), when there is one
        recs = []
        for i in range(4):
            u, p, r, x, fl = struct.unpack_from('<5I', d, o + 0xD0 + i * 0x14)
            if u:
                recs.append(dict(slot=i, usize=u, psize=p, rel=r, start=(fl >> 8) & 0xFF, count=(fl >> 16) & 0xFF,
                                 method=fl & 0xFF))
        e = dict(pos=o, name=name, w=w, h=h, mips=mips, fmt=fmt, usize=usize, psize=psize, flags=flags, offset=off,
                 recs=recs, preview=(pw, ph) if pw and ph else None)
        if self.ps5:
            _, e['bpb'], e['bs'], _ = FORMATS.get(fmt, (None, 0, 1, False))
            e['plan'] = ps5tex.plan(e, e['bpb'], e['bs'])
            if e['plan'] and max(p[3] + p[4] for p in e['plan']) + off > self._size:
                e['plan'] = None
            e['levels'] = e['plan'] and [p[4] for p in sorted((p for p in e['plan'] if p[0] is not None))]
            return e
        e['levels'] = levels(e)
        if e['levels'] is not None:
            for c in recs:
                c['plan'] = chunk_plan(e, c)
        return e

    def _part(self, at, size):
        if not self._lazy:
            return bytes(self.d[at:at + size])
        with open(self.path, 'rb') as f:
            f.seek(at)
            return f.read(size)

    def find(self, name):
        return [e for e in self.entries if e['name'].lower() == name.lower()]

    def close(self):
        if self._f:
            self.d.close()
            self._f.close()
            self._f = None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    def readable(self, e):
        return e['fmt'] in FORMATS and e['levels'] is not None

    def simple(self, e):
        """Entries this tool can rebuild: known format and every chunk understood."""
        return self.readable(e) and FORMATS[e['fmt']][3] and (self.ps5 or all(c.get('plan') for c in e['recs']))

    def raw(self, e):
        if self.d[e['pos'] + 0xE0] == STORED:                  # other tools store small chunks as they are
            return bytes(self.d[e['offset']:e['offset'] + e['usize']])
        return unpack(bytes(self.d[e['offset']:e['offset'] + e['psize']]), e['usize'])

    def image(self, e):
        """The full-size level as a PIL image."""
        from PIL import Image
        if not self.readable(e):
            raise ValueError(f"format {e['fmt']:#x} / layout not supported yet")
        codec, bpb, bs, _ = FORMATS[e['fmt']]
        wb, hb = _div(e['w'], bs), _div(e['h'], bs)
        lin = ps5tex.level(self._part, e, 0) if self.ps5 else deswizzle(self.raw(e)[:e['levels'][0]], wb, hb, bpb)
        if codec == 'rgba':
            return Image.frombytes('RGBA', (wb, hb), lin).crop((0, 0, e['w'], e['h']))
        import texture2ddecoder
        if codec == 'astc':
            dec = lambda data, w, h: texture2ddecoder.decode_astc(data, w, h, bs, bs)
        else:
            dec = getattr(texture2ddecoder, 'decode_' + codec)
        img = Image.new('RGBA', (wb * bs, hb * bs))
        row = wb * bpb
        for y in range(0, hb, STRIP):
            n = min(STRIP, hb - y)
            px = dec(lin[y * row:(y + n) * row], wb * bs, n * bs)
            img.paste(Image.frombytes('RGBA', (wb * bs, n * bs), px, 'raw', 'BGRA'), (0, y * bs))
        img = img.crop((0, 0, e['w'], e['h']))
        if codec == 'bc4':                      # one channel: show it as greyscale
            r = img.split()[0]
            img = Image.merge('RGBA', (r, r, r, Image.new('L', img.size, 255)))
        return img

    def can_grow(self, e, size):
        """True when size is the entry's size doubled one or more times (2x, 4x, 8x) and within the limit."""
        w, h = size
        if self.ps5:
            return False                        # PS5 textures keep their size; replace() resizes the picture
        if not self.simple(e) or w <= e['w'] or w % e['w'] or h % e['h'] or w // e['w'] != h // e['h']:
            return False
        k = w // e['w']
        return k in (2, 4, 8) and max(w, h) <= MAX_SIDE

    def grow(self, e, size):
        """Makes the entry a higher-resolution texture: more mip levels on top, laid out in chunks the way the
        game's own textures of that size are (every level of 64 KiB or more gets its own chunk, at most two, the
        rest share one). The small preview copy keeps its slot."""
        if not self.can_grow(e, size):
            raise ValueError(f"{e['name']}: {size[0]}x{size[1]} is not {e['w']}x{e['h']} doubled")
        d, o = self.d, e['pos']
        before = sum(c['usize'] for c in e['recs'])
        add = (size[0] // e['w']).bit_length() - 1
        preview = [c for c in e['recs'] if c['slot'] > 0 and c['start'] == 0]
        tops = {c['slot']: struct.unpack_from('<I', d, o + 0xD0 + c['slot'] * 0x14 + 0x10)[0] >> 24 for c in e['recs']}
        e['w'], e['h'], e['mips'] = size[0], size[1], e['mips'] + add
        _, bpb, bs, _ = FORMATS[e['fmt']]
        sizes = [level_size(_div(max(1, e['w'] >> m), bs), _div(max(1, e['h'] >> m), bs), bpb, _div(e['h'], bs))
                 for m in range(e['mips'])]
        chunks, i = [], 0
        while i < 2 and len(sizes) > i + 1 and sizes[i] >= 65536:
            chunks.append((i, 1))
            i += 1
        chunks.append((i, len(sizes) - i))
        free = [k for k in range(4) if k not in {c['slot'] for c in preview}]
        if len(chunks) > len(free):
            raise ValueError(f"{e['name']}: no room for another level in this texture's record")
        recs = []
        for k in range(4):                          # clear the data slots, then lay the new ones down
            if k in free:
                struct.pack_into('<5I', d, o + 0xD0 + k * 0x14, 0, 0, 0, 0, 0)
        for slot, (start, count) in zip(free, chunks):
            usize = sum(sizes[start:start + count])
            flags = (tops.get(slot, 0) << 24) | (count << 16) | (start << 8) | 1
            struct.pack_into('<5I', d, o + 0xD0 + slot * 0x14, usize, 0, 0, sum(sizes[:start]), flags)
            recs.append(dict(slot=slot, usize=usize, psize=0, rel=len(recs), start=start, count=count))
        for n, c in enumerate(preview):
            c['rel'] = len(recs) + n                # keeps its place after the data when the payload is written
        struct.pack_into('<IHH', d, o + 0x60, sum(sizes), e['w'], e['h'])
        struct.pack_into('<I', d, o + 0x6C, e['mips'])
        e['recs'] = sorted(recs + preview, key=lambda c: c['slot'])
        e['usize'] = e['recs'][0]['usize']
        e['levels'] = sizes
        for c in e['recs']:
            c['plan'] = chunk_plan(e, c)
        if not all(c.get('plan') for c in e['recs']):
            raise ValueError(f"{e['name']}: could not lay out the larger texture")
        total = struct.unpack_from('<I', d, 0x10)[0] + sum(c['usize'] for c in e['recs']) - before
        struct.pack_into('<I', d, 0x10, max(0, min(total, 0xFFFFFFFF)))
        e['grown'] = True

    def _block(self):
        """(start, end, records, bytes used) of the pack's layout block, or None when it has none to add to."""
        count, gap = struct.unpack_from('<II', self.d, 0x14)
        at = 0x30 + count * ENTRY
        if at + gap > min(x['offset'] for x in self.entries):
            return None
        found = texlayout.records(self.d[at:at + gap])
        return found and (at, at + gap, *found)

    def _describe(self, e, chunks):
        """Fill in the records of an entry that changed size: how many chunks it has and, for each, the texture from
        its first level down (a hash of the data, the layout, size, sides, levels). chunks: {first level: bytes}."""
        d, o = self.d, e['pos']
        _, bpb, bs, _ = FORMATS[e['fmt']]
        block = self._block()
        main = sorted((c for c in e['recs'] if c['start'] or not c['slot']), key=lambda c: c['start'])
        for c in main:
            m = c['start']
            w, h, mips = max(1, e['w'] >> m), max(1, e['h'] >> m), e['mips'] - m
            rec = texlayout.body(w, h, mips, bpb, bs)
            known = {**(block[2] if block else {}), **self._new}
            if rec not in known:
                known[rec] = self._new[rec] = texlayout.name(rec)
            data = b''.join(chunks[k['start']] for k in main if k['start'] >= m)
            struct.pack_into('<8s8sIHHHHI', d, o + 0x50 + c['slot'] * 0x20,
                             hashlib.md5(data, usedforsecurity=False).digest()[:8], known[rec], len(data), w, h, 1, 1,
                             mips)
        d[o + 0x140] = len(main)

    def _add_layouts(self):
        """Put the new layouts into the pack's layout block; the data moves along when the block has to grow."""
        new, self._new = self._new, {}
        block = self._block() if new else None
        if not block:
            return
        at, end, known, used = block
        add = b''.join(name + rec for rec, name in new.items())
        gap = max(end - at, used + len(add))
        shift = gap - (end - at)
        self.d[end:end] = bytes(shift)
        self.d[at + used:at + used + len(add)] = add
        struct.pack_into('<II', self.d, at, len(known) + len(new), gap)
        struct.pack_into('<I', self.d, 0x18, gap)
        if shift:
            for o in range(0x20, at - 0x10, ENTRY):
                off = struct.unpack_from('<I', self.d, o + 0x134)[0]
                if off >= end:
                    struct.pack_into('<I', self.d, o + 0x134, off + shift)
            for e in self.entries:
                e['offset'] += shift

    def replace(self, e, img):
        """Encode img, rebuild its mip levels, append the payload and point the entry at it. img is the entry's size,
        or that size doubled (2x, 4x, 8x) for a higher-resolution replacement."""
        from PIL import Image
        if not self.simple(e):
            raise ValueError(f"{e['name']}: format {e['fmt']:#x} cannot be imported yet")
        if self.ps5:
            self._replace_ps5(e, img)
            return
        if img.size != (e['w'], e['h']):
            if not self.can_grow(e, img.size):
                raise ValueError(f"{e['name']}: PNG is {img.size[0]}x{img.size[1]}, the game expects "
                                 f"{e['w']}x{e['h']} (or that doubled)")
            self.grow(e, img.size)
        img = img.convert('RGBA')
        packed, plain = [], {}
        for c in sorted(e['recs'], key=lambda c: c['rel']):
            out = bytearray()
            for i, ((mw, mh), size) in enumerate(c['plan']):
                lv = img if (mw, mh) == img.size else resize(img, (mw, mh))
                m = c['start'] + i                      # a level of the mip chain is laid out from mip 0's height
                chained = (mw, mh) == (max(1, e['w'] >> m), max(1, e['h'] >> m))
                data = encode_level(lv, e['fmt'], e['h'] if chained else None)
                out += data + bytes(size - len(data))
            out += bytes(c['usize'] - len(out))
            packed.append((c, pack(bytes(out))))
            if e.get('grown') and (c['start'] or not c['slot']):
                plain[c['start']] = bytes(out)
        while len(self.d) % 16:
            self.d.append(0)
        off = len(self.d)
        for c, data in packed:
            while (len(self.d) - off) % 16:
                self.d.append(0)
            c.update(rel=len(self.d) - off, psize=len(data))
            self.d += data
            rec = e['pos'] + 0xD0 + c['slot'] * 0x14
            struct.pack_into('<III', self.d, rec, c['usize'], c['psize'], c['rel'])
            self.d[rec + 0x10] = method(c['usize'])            # how the game is to unpack it, as pack() packed it
        struct.pack_into('<I', self.d, e['pos'] + 0x134, off)
        e.update(psize=e['recs'][0]['psize'], offset=off)
        if e.get('grown'):
            self._describe(e, plain)

    def _replace_ps5(self, e, img):
        """Every level in its place: the pack keeps its size. A picture made for the Switch game (or any with the same
        sides) is resized to what the PS5 game uses."""
        w, h = e['w'], e['h']
        if img.size[0] * h != img.size[1] * w:
            raise ValueError(f"{e['name']}: PNG is {img.size[0]}x{img.size[1]}, the PS5 game expects {w}x{h} "
                             '(or the same shape)')
        img = img.convert('RGBA')
        if img.size != (w, h):
            img = resize(img, (w, h))
        ps5tex.write(self.d, e, lambda mw, mh: linear_level(img if (mw, mh) == (w, h) else resize(img, (mw, mh)),
                                                            e['fmt']))

    def save(self, path):
        if self.ps5:
            with open(path, 'wb') as f:
                f.write(self.d)
            return
        self._add_layouts()
        # The header's data size counts from where the pack's data starts (after the table and the layout block),
        # not from the lowest texture still in use: replaced data stays where it was, ahead of the new.
        count, layouts = struct.unpack_from('<II', self.d, 0x14)
        start = 0x30 + count * ENTRY + layouts
        first = min(x['offset'] for x in self.entries)
        struct.pack_into('<I', self.d, 0x0C, len(self.d) - min(start, first))
        open(path, 'wb').write(self.d)


BLOCK = 0x80000      # big chunks are 512 KiB LZ4 blocks, each after a u32 of its packed size
SINGLE = 0x200000    # the largest chunk the game keeps as one block (4 MiB and up are in blocks)
STORED, LZ4, LZ4_BLOCKS = 0, 1, 10    # a chunk record's method (a number, not flags): as it is, one block, blocks


def method(usize):
    """The method number of a chunk that pack() packed."""
    return LZ4 if usize <= SINGLE else LZ4_BLOCKS


def unpack(data, usize):
    """A chunk's bytes: one LZ4 block, or for big chunks 512 KiB blocks in a row, each led by its packed size and
    allowed to reach back into the block before it."""
    try:
        return lz4.block.decompress(data, uncompressed_size=usize)
    except lz4.block.LZ4BlockError:
        if usize <= BLOCK:
            raise
    out, q = bytearray(), 0
    while len(out) < usize:
        n = struct.unpack_from('<I', data, q)[0]
        want = min(BLOCK, usize - len(out))
        out += lz4.block.decompress(data[q + 4:q + 4 + n], uncompressed_size=want,
                                    dict=bytes(out[-65536:]) if out else b'')
        q += 4 + n
    return bytes(out)


def pack(raw):
    """The other way round, using the same split as the game. Blocks are packed on their own, which reads the same."""
    def one(b):
        return lz4.block.compress(b, mode='high_compression', compression=12, store_size=False)
    if len(raw) <= SINGLE:
        return one(raw)
    out = bytearray()
    for i in range(0, len(raw), BLOCK):
        b = one(raw[i:i + BLOCK])
        out += struct.pack('<I', len(b)) + b
    return bytes(out) + bytes(4)                   # a size of 0 ends the blocks

def resize(img, size):
    """Resizes each channel on its own. Pillow's RGBA resize weights colour by alpha, which turns the colour of
    alpha-0 pixels black in every smaller mip level. Normal maps keep their data in pixels with alpha 0."""
    from PIL import Image
    return Image.merge('RGBA', [b.resize(size, Image.LANCZOS) for b in img.split()])

def encode_level(img, fmt, top_height=None):
    """One level, encoded and swizzled. top_height: the height in pixels of the texture's mip 0 when this is a
    smaller level."""
    _, bpb, bs, _ = FORMATS[fmt]
    return swizzle(linear_level(img, fmt), _div(img.size[0], bs), _div(img.size[1], bs), bpb,
                   top_height and _div(top_height, bs))


def linear_level(img, fmt):
    """One level, encoded, its blocks in rows."""
    from PIL import Image
    codec, bpb, bs, _ = FORMATS[fmt]
    w, h = img.size
    wb, hb = _div(w, bs), _div(h, bs)
    if (wb * bs, hb * bs) != (w, h):
        # the edge pixels fill the last blocks: black there would bleed into the smallest levels
        pad = Image.new('RGBA', (wb * bs, hb * bs))
        for x, y in ((0, 0), (w, 0), (0, h), (w, h)):
            part = img.crop((w - 1 if x else 0, h - 1 if y else 0, w, h))
            pad.paste(part.resize((wb * bs - w if x else w, hb * bs - h if y else h), Image.NEAREST)
                      if x < wb * bs and y < hb * bs and (x or y) else part, (x, y))
        img = pad
    if codec == 'bc4':                          # greyscale into the red channel
        g = img.convert('L')
        img = Image.merge('RGBA', (g, g, g, Image.new('L', img.size, 255)))
    if codec == 'rgba':
        lin = img.tobytes('raw', 'RGBA')
    else:
        import etcpak
        enc = getattr(etcpak, 'compress_' + codec)
        parts = []
        for y in range(0, hb, STRIP):
            n = min(STRIP, hb - y)
            parts.append(enc(img.crop((0, y * 4, wb * 4, (y + n) * 4)).tobytes('raw', 'RGBA'), wb * 4, n * 4))
        lin = b''.join(parts)
    return lin


# ---- Tegra X1 block linear: GOB = 64 bytes x 8 rows (512 bytes)
def block_height(h_blocks, top_blocks=None):
    """GOBs per block of a level, as in the tegra_swizzle crate. top_blocks: the height in blocks of the texture's
    mip 0 when this is a smaller level."""
    # NVN's choice for mip 0: based on 1.5x the height in blocks.
    h = h_blocks if top_blocks is None else top_blocks
    h += h // 2
    bh = next((b for b, need in ((16, 128), (8, 64), (4, 32), (2, 16)) if h >= need), 1)
    # A smaller level starts from mip 0's block height and halves while half a block still covers its rows.
    while bh > 1 and h_blocks <= (bh // 2) * 8:
        bh //= 2
    return bh


def level_size(w_blocks, h_blocks, bpb, top_blocks=None):
    bh = block_height(h_blocks, top_blocks)
    return _div(w_blocks * bpb, 64) * 64 * _div(h_blocks, 8 * bh) * 8 * bh


def levels(e):
    """Byte size of each stored level, or None when the layout is not understood."""
    if e['fmt'] not in FORMATS:
        return None
    _, bpb, bs, _ = FORMATS[e['fmt']]
    sizes = [level_size(_div(max(1, e['w'] >> m), bs), _div(max(1, e['h'] >> m), bs), bpb, _div(e['h'], bs))
             for m in range(e['mips'])]
    if sum(sizes) == e['usize']:
        return sizes
    if sizes[0] == e['usize']:
        return sizes[:1]
    return None


def chunk_plan(e, c):
    """[((width, height), byte size), ...] of the levels a chunk holds, or None when it is not understood."""
    _, bpb, bs, _ = FORMATS[e['fmt']]

    def lv(w, h, top=None):
        return (w, h), level_size(_div(w, bs), _div(h, bs), bpb, top and _div(top, bs))

    chain = [lv(max(1, e['w'] >> m), max(1, e['h'] >> m), e['h']) for m in range(e['mips'])]
    plan = chain[c['start']:c['start'] + c['count']]
    if len(plan) == c['count'] and sum(p[1] for p in plan) == c['usize']:
        return plan
    if c['slot'] > 0 and c['start'] == 0 and c['count'] == 1:     # preview copy
        sizes = [e['preview']] if e.get('preview') else []
        k = max(e['w'], e['h']) / 32
        if k >= 1:
            sizes.append((max(1, round(e['w'] / k)), max(1, round(e['h'] / k))))
        for w, h in sizes:
            p = lv(w, h)
            if p[1] == c['usize']:
                return [p]
    return None


def _addr(x, y, width_bytes, bh):
    gobs_x = _div(width_bytes, 64)
    base = (y // (8 * bh)) * 512 * bh * gobs_x + (x // 64) * 512 * bh + ((y % (8 * bh)) // 8) * 512
    xx, yy = x % 64, y % 8
    return base + (xx // 32) * 256 + (yy // 2) * 64 + ((xx % 32) // 16) * 32 + (yy % 2) * 16 + (xx % 16)


_MAPS = {}


def _index_map(w_blocks, h_blocks, bpb, top_blocks=None):
    """For every byte of the linear image, its offset in the swizzled one (numpy, cached per size)."""
    bh = block_height(h_blocks, top_blocks)
    key = (w_blocks, h_blocks, bpb, bh)
    m = _MAPS.get(key)
    if m is None:
        wb = w_blocks * bpb
        gobs_x = _div(wb, 64)
        y = np.arange(h_blocks, dtype=np.int64)[:, None]
        x = np.arange(wb, dtype=np.int64)[None, :]
        base = (y // (8 * bh)) * 512 * bh * gobs_x + (x // 64) * 512 * bh + ((y % (8 * bh)) // 8) * 512
        xx, yy = x % 64, y % 8
        m = (base + (xx // 32) * 256 + (yy // 2) * 64 + ((xx % 32) // 16) * 32 + (yy % 2) * 16 + (xx % 16)).ravel()
        if len(_MAPS) > 64:
            _MAPS.clear()
        _MAPS[key] = m
    return m


def deswizzle(data, w_blocks, h_blocks, bpb=16, top_blocks=None):
    if np is not None:
        src = np.frombuffer(data, dtype=np.uint8)
        need = level_size(w_blocks, h_blocks, bpb, top_blocks)
        if len(src) < need:
            src = np.concatenate([src, np.zeros(need - len(src), np.uint8)])
        return src[_index_map(w_blocks, h_blocks, bpb, top_blocks)].tobytes()
    wb, bh = w_blocks * bpb, block_height(h_blocks, top_blocks)
    step = math.gcd(16, wb)
    out = bytearray(wb * h_blocks)
    for y in range(h_blocks):
        for x in range(0, wb, step):
            a = _addr(x, y, wb, bh)
            out[y * wb + x:y * wb + x + step] = data[a:a + step]
    return bytes(out)


def swizzle(linear, w_blocks, h_blocks, bpb=16, top_blocks=None):
    if np is not None:
        out = np.zeros(level_size(w_blocks, h_blocks, bpb, top_blocks), np.uint8)
        out[_index_map(w_blocks, h_blocks, bpb, top_blocks)] = np.frombuffer(linear, dtype=np.uint8)
        return out.tobytes()
    wb, bh = w_blocks * bpb, block_height(h_blocks, top_blocks)
    step = math.gcd(16, wb)
    out = bytearray(level_size(w_blocks, h_blocks, bpb, top_blocks))
    for y in range(h_blocks):
        for x in range(0, wb, step):
            a = _addr(x, y, wb, bh)
            out[a:a + step] = linear[y * wb + x:y * wb + x + step]
    return bytes(out)


def names(path):
    """Texture names in a pack, reading only its entry table."""
    out = []
    with open(path, 'rb') as f:
        if f.read(0x20)[:7] not in PACKS:
            return out
        first, o = None, 0x20
        while first is None or o + ENTRY <= first:
            f.seek(o)
            e = f.read(ENTRY)
            if len(e) < ENTRY:
                break
            off = struct.unpack_from('<I', e, 0x134)[0]
            name = e[0x10:0x50].split(b'\0')[0].decode('ascii', 'replace')
            if not name or off < o + ENTRY:
                break
            first = off if first is None else min(first, off)
            out.append(name)
            o += ENTRY
    return out
