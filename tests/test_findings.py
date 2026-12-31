"""Sound archives with bases, models with 32-bit triangles, and head sizes."""
import os
import struct
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))
import numpy as np  # noqa: E402

from modtheshow import audio, headsize, modellib  # noqa: E402


def _archive(way, count=70):
    """A small archive: a sound every third record is a pause, every fifth is left out."""
    d = tempfile.mkdtemp()
    kinds = [0x100 if i % 3 == 2 else 0 if i % 5 == 4 else 0x200 for i in range(count)]
    data, at, starts = bytearray(b'SKEX'.ljust(2048, b'\0')), 1, {}
    for i, k in enumerate(kinds):
        if k == 0x200:
            starts[i] = at * 2048
            data += b'XVAG'.ljust(2048 * (1 + i % 3), b'\1')
            at = len(data) // 2048
    bases = [min([starts[i] // 2048 for i in starts if i // 22 == g] or [0]) for g in range(-(-count // 22))]
    t = bytearray(0x64)
    t[:4] = b'STBL'
    struct.pack_into('<I', t, 8, count)
    struct.pack_into('<H', t, 0x18, 2048)
    for i, k in enumerate(kinds):
        v = 250 if k == 0x100 else 0
        if k == 0x200:
            v = starts[i] // 2048 - {'start': 0, 'after': 1, 'base': bases[i // 22], 'walk': -7}[way]
        t += struct.pack('<IH', v, k)
    t += bytes(4 * count + 12)
    if way == 'base':
        t += struct.pack(f'<{len(bases)}I', *bases)
    for ext, b in (('.SKX', data), ('.TBL', t)):
        with open(os.path.join(d, 'MUSIC' + ext), 'wb') as f:
            f.write(b)
    return os.path.join(d, 'MUSIC.SKX'), starts, count


def test_sound_archives():
    for way in ('start', 'after', 'base', 'walk'):
        path, starts, count = _archive(way)
        assert audio.skx_table(path) == [(i, starts.get(i)) for i in range(count)], way


def test_wide_triangles():
    m = modellib.Model.__new__(modellib.Model)
    wide, small = np.array([0, 70000, 5], '<u4').tobytes(), np.array([1, 2, 3], '<u2').tobytes()
    m.g, m.ebos, m.ebo_types = wide + small, [(0, 3), (12, 3)], ['<u4', '<u2']
    assert m.indices(0).tolist() == [0, 70000, 5] and m.indices(1).tolist() == [1, 2, 3]


def test_head_sizes():
    assert headsize.size_of(127) == 0 and headsize.size_of(255) == 0.4 and headsize.size_of(0) == -0.25
    assert headsize.stored(255, True) == 255 and headsize.stored(255, False) == 184
    d = tempfile.mkdtemp()
    src, dst = os.path.join(d, 'a'), os.path.join(d, 'b')
    rows = bytearray(76 * 3)
    for i, n in enumerate((8742, 394, 7)):
        struct.pack_into('<f', rows, i * 76 + 24, 0.02)
        struct.pack_into('<H', rows, i * 76 + 72, n)
    with open(src, 'wb') as f:
        f.write(rows)
    assert headsize.write(src, dst, 255, {394}) == 1
    with open(dst, 'rb') as f:
        new = f.read()
    assert [round(struct.unpack_from('<f', new, i * 76 + 24)[0], 2) for i in range(3)] == [0.02, 0.4, 0.02]
    assert sum(a != b for a, b in zip(rows, new)) <= 4 and headsize.write(src, dst, 255) == 3
    with open(src, 'ab') as f:
        f.write(b'x')
    assert headsize.write(src, dst, 255) == 0


if __name__ == '__main__':
    for name, f in list(globals().items()):
        if name.startswith('test_'):
            f()
            print('  ', name)
    print('ok')
