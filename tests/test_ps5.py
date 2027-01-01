"""The PS5 version (FastballX): texture packs, and above all that the player's own copy is never changed."""
import hashlib
import os
import struct
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))
import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402

from modtheshow import catalog, game as G, mods as M, ps5, ps5tex, texlib  # noqa: E402

QUIET = dict(log=lambda *_: None)


def _pack(entries, magic=b'TX12PS5\0', seed=1):
    """A pack the way the PS5 game stores one: [(name, w, h, format, split into chunks)]."""
    rng = np.random.default_rng(seed)
    d = bytearray(0x20 + len(entries) * texlib.ENTRY + 0x10)
    d[:8] = magic
    struct.pack_into('<I', d, 8, 12)
    struct.pack_into('<I', d, 0x14, len(entries))
    for i, (name, w, h, fmt, split) in enumerate(entries):
        o = 0x20 + i * texlib.ENTRY
        _, bpb, bs, _ = texlib.FORMATS[fmt]
        mips = max(w, h).bit_length()
        sizes = [ps5tex.level_size(-(-max(1, w >> m) // bs), -(-max(1, h >> m) // bs), bpb) for m in range(mips)]
        chunks = [(0, 1), (1, 1), (2, mips - 2)] if split else [(0, mips)]
        d[o + 0x10:o + 0x10 + len(name)] = name.encode()
        while len(d) % 256:
            d.append(0)
        off = len(d)
        struct.pack_into('<IHHHHI', d, o + 0x60, sum(sizes), w, h, 1, 1, mips)
        struct.pack_into('<I', d, o + 0x134, off)
        struct.pack_into('<IH', d, o + 0x138, 0x100, fmt)
        k = 0
        for start, count in chunks:
            n = sum(sizes[start:start + count])
            struct.pack_into('<5I', d, o + 0xD0 + k * 0x14, n, n, len(d) - off, 0, start << 8 | count << 16)
            d += rng.integers(0, 256, n, np.uint8).tobytes()
            k += 1
        if split:                                                       # the small copy
            struct.pack_into('<5I', d, o + 0xD0 + k * 0x14, sizes[3], sizes[3], len(d) - off, 0, 1 << 16)
            d += bytes(sizes[3])
    return bytes(d)


def _write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'wb') as f:
        f.write(data)


def _read(path):
    with open(path, 'rb') as f:
        return f.read()


KIT = 'UNIFORMS/AL/SEA/TB4H/'


def _install():
    """A player's copy and a FastballX install that links to it."""
    root = tempfile.mkdtemp()
    mine, fx = os.path.join(root, 'dump'), os.path.join(root, 'FastballX')
    logo = _pack([('logo2_sea', 64, 64, 0x16, False), ('logo2_nyy', 64, 64, 0x16, False)])
    files = {'PS5/' + KIT + 'UNIFORM.TEX': _pack([('jersey-color', 256, 128, 0x07, True)], seed=2),
             'PS5/' + KIT + 'CAPHELMET.TEX': _pack([('cap-color', 128, 128, 0x0D, True)], seed=3),
             'PS5/UNIFORMS25/AL/SEA/TB4H/UNIFORM.TEX': _pack([('jersey-color', 256, 128, 0x07, True)], seed=4),
             'PS5/UNIFORMS/AL/NYY/HOME/CAPHELMET.TEX': _pack([('cap-color', 128, 128, 0x0D, True)], seed=5),
             'PS5/UI/ART/TEXTURES/LOGO2.TEX': logo, 'PS5/UI/ART/TEXTURES/LOGO3.TEX': logo,
             'PS5/AUDIO/ONE.BNK': b'sound', 'FRONTEND/STATS/OTHER.BIN': b'stats' * 9, 'FRONTEND/A.TXT': b'text'}
    for rel, data in files.items():
        _write(os.path.join(mine, *rel.split('/')), data)
    names = sorted(files)
    text = f'{len(names)}\0{max(names, key=len)}\0' + ''.join(f'{n}\0{len(files[n])}\0\r' for n in names)
    _write(os.path.join(mine, 'FILELIST_PS5.BIN'), text.encode())
    app0 = os.path.join(fx, 'game', 'app0')
    os.makedirs(os.path.join(app0, 'PS5'))
    _write(os.path.join(app0, 'FILELIST_PS5.BIN'), text.encode())
    _write(os.path.join(fx, 'FastballX.exe'), b'exe')
    _write(os.path.join(fx, 'game', 'mlb26.exe'), b'exe')
    for top in ('FRONTEND', 'PS5/UNIFORMS', 'PS5/UNIFORMS25', 'PS5/UI', 'PS5/AUDIO'):
        ps5.make_link(os.path.join(mine, *top.split('/')), os.path.join(app0, *top.split('/')))
    return mine, fx


def _tree(root):
    """Everything below a folder: links by where they lead, files by content."""
    out = {}
    for name in sorted(os.listdir(root)):
        p = os.path.join(root, name)
        if ps5.is_link(p):
            out[name] = 'link ' + os.path.realpath(p)
        elif os.path.isdir(p):
            out[name] = _tree(p)
        else:
            out[name] = hashlib.md5(_read(p)).hexdigest()
    return out


def _png(folder, name, size, colour=(0, 92, 170, 255)):
    os.makedirs(folder, exist_ok=True)
    Image.new('RGBA', size, colour).save(os.path.join(folder, name + '.png'))


def _open(fx):
    g = G.open_install(fx)
    g.index()
    return g, M.Library(g)


def test_tile_order():
    # block numbers in a tile, by hand: the 16-byte order goes down, down, across, across
    assert ps5tex._numbers(16).reshape(4, 4).tolist() == [[0, 4, 8, 12], [1, 5, 9, 13], [2, 6, 10, 14], [3, 7, 11, 15]]
    assert ps5tex._numbers(8).reshape(4, 8)[0].tolist() == [0, 1, 8, 9, 16, 17, 24, 25]
    assert [int(ps5tex._numbers(4)[i]) for i in range(8)] == [(i // 4) * 32 + i % 4 for i in range(8)]
    for bpb in (16, 8, 4):
        for wb, hb in ((1, 1), (5, 3), (480, 270), (64, 7)):
            raw = np.random.default_rng(wb).integers(0, 256, wb * hb * bpb, np.uint8).tobytes()
            t = ps5tex.tile(raw, wb, hb, bpb)
            assert len(t) == ps5tex.level_size(wb, hb, bpb) and ps5tex.untile(t, wb, hb, bpb) == raw
    assert ps5tex.level_size(480, 270, 16) == 0x1FE000                # the game's own 1920x1080 pictures


def test_replace_keeps_the_pack_and_every_level():
    d = tempfile.mkdtemp()
    p = os.path.join(d, 'A.TEX')
    _write(p, _pack([('one', 256, 128, 0x07, True), ('two', 128, 128, 0x0D, True), ('three', 64, 64, 0x02, False)]))
    stock = _read(p)
    t = texlib.Tex(p)
    assert t.ps5 and all(t.simple(e) for e in t.entries) and not t.can_grow(t.entries[0], (512, 256))
    ramp = np.zeros((128, 256, 4), np.uint8)
    ramp[..., 0], ramp[..., 1], ramp[..., 2], ramp[..., 3] = np.arange(256), np.arange(128)[:, None] * 2, 90, 0
    t.replace(t.entries[0], Image.fromarray(ramp))
    out = os.path.join(d, 'B.TEX')
    t.save(out)
    new = _read(out)
    head = 0x20 + 3 * texlib.ENTRY
    assert len(new) == len(stock) and new[:head] == stock[:head]
    a, b = t.entries[0]['offset'], t.entries[1]['offset']
    assert new[b:] == stock[b:] and new[a:b] != stock[a:b]            # only that texture
    lazy = texlib.Tex(out, readonly=True)
    assert len(lazy.d) < 2000 and lazy.image(lazy.entries[0]).size == (256, 128)
    import texture2ddecoder
    e = lazy.entries[0]
    for m, w, h, at, size in e['plan']:                               # every level is the picture, colour kept
        bw, bh = -(-w // 4), -(-h // 4)
        lin = ps5tex.untile(new[a + at:a + at + size], bw, bh, 16)
        px = np.frombuffer(texture2ddecoder.decode_bc3(lin, bw * 4, bh * 4), np.uint8).reshape(bh * 4, bw * 4, 4)[:h, :w]
        assert px[..., 3].max() == 0 and abs(int(px[..., 0].mean()) - 90) < 6, m
        assert abs(int(px[..., 2].mean()) - 127) < 12, (m, px[..., 2].mean())
        if w >= 32:
            assert px[:, -1, 2].mean() - px[:, 0, 2].mean() > 180, m
    # smallest first: the last chunk of levels ends with its largest
    rest = [q for q in e['plan'] if q[0] is not None and q[0] >= 2]
    assert [q[0] for q in sorted(rest, key=lambda q: q[3])] == list(range(e['mips'] - 1, 1, -1))
    copy = e['plan'][-1]
    twin = next(q for q in e['plan'] if q[4] == copy[4])
    assert copy[0] is None and new[a + copy[3]:a + copy[3] + copy[4]] == new[a + twin[3]:a + twin[3] + twin[4]]


def test_install_is_found_and_named_like_the_switch_one():
    mine, fx = _install()
    assert G.is_game_folder(fx) and G.pick_folder(os.path.join(fx, 'game')) == fx and not G.is_game_folder(mine)
    g, _ = _open(fx)
    assert g.ps5 and 'NSW/' + KIT + 'CAPHELMET.TEX' in g.files and 'FRONTEND/STATS/OTHER.BIN' in g.files
    assert _read(g.path('NSW/AUDIO/ONE.BNK')) == b'sound'
    [(slot, _, packs)] = catalog.uniforms(g, 'AL', 'SEA')
    assert packs == ['NSW/' + KIT + 'CAPHELMET.TEX', 'NSW/UNIFORMS25/AL/SEA/TB4H/UNIFORM.TEX']


def test_apply_and_restore_never_touch_the_players_copy():
    mine, fx = _install()
    os.chmod(os.path.join(mine, *('PS5/' + KIT + 'CAPHELMET.TEX').split('/')), 0o444)
    own, app0 = _tree(mine), os.path.join(fx, 'game', 'app0')
    stock = _tree(app0)
    g, lib = _open(fx)
    m = lib.create('Kit')
    _png(os.path.join(m.path, 'textures', 'PS5', *KIT.split('/'), 'CAPHELMET.TEX'), 'cap-color', (64, 64))   # half size
    _png(os.path.join(m.path, 'textures', 'NSW', 'UI', 'ART', 'TEXTURES', 'LOGO2.TEX'), 'logo2_sea', (64, 64))
    _write(os.path.join(m.path, 'romfs', 'FRONTEND', 'STATS', 'OTHER.BIN'), b'longer than it was' * 9)
    for _ in range(2):                                                # a second time over the first
        changed, problems = lib.apply(**QUIET)
        assert not problems and len(changed) == 3, problems
        assert _tree(mine) == own
        cap = texlib.Tex(g.path('NSW/' + KIT + 'CAPHELMET.TEX'))
        assert cap.image(cap.entries[0]).getpixel((9, 9))[2] > 150
        logo = texlib.Tex(g.path('NSW/UI/ART/TEXTURES/LOGO2.TEX'))
        assert logo.image(logo.entries[0]).getpixel((9, 9))[2] > 150
        assert _read(g.path('FRONTEND/STATS/OTHER.BIN')) == b'longer than it was' * 9
        assert {n: s for n, s, _, _ in g._list()}['FRONTEND/STATS/OTHER.BIN'] == 162
        assert ps5.is_link(os.path.join(app0, 'PS5', 'AUDIO')) and ps5.is_link(
            os.path.join(app0, 'PS5', 'UNIFORMS', 'AL', 'NYY'))       # neighbours stay links
    assert not lib.pending()
    lib.restore(**QUIET)
    assert _tree(app0) == stock and _tree(mine) == own
    assert not os.path.exists(g.links) and not lib._backed_up()


def test_wrong_version_is_refused():
    mine, fx = _install()
    own = _tree(mine)
    g, lib = _open(fx)
    m = lib.create('Switch kit')
    _write(os.path.join(m.path, 'romfs', 'NSW', *KIT.split('/'), 'CAPHELMET.TEX'), b'TX12NSW\0' + bytes(400))
    _png(os.path.join(m.path, 'textures', 'NSW', *KIT.split('/'), 'UNIFORM.TEX'), 'jersey-color', (256, 128))
    _png(os.path.join(m.path, 'textures', 'NSW', 'UI', 'ART', 'TEXTURES', 'LOGO2.TEX'), 'logo2_sea', (64, 32))
    changed, problems = lib.apply(**QUIET)
    text = '\n'.join(problems)
    assert 'Switch texture pack' in text and 'UNIFORMS25' in text and 'expects 64x64' in text and _tree(mine) == own
    assert 'NSW/' + KIT + 'CAPHELMET.TEX' not in changed
    lib.restore(**QUIET)
    assert _tree(mine) == own


def test_other_tools_and_interruptions():
    mine, fx = _install()
    own, app0 = _tree(mine), os.path.join(fx, 'game', 'app0')
    stock = _tree(app0)
    g, lib = _open(fx)
    m = lib.create('Logos')
    _png(os.path.join(m.path, 'textures', 'NSW', 'UI', 'ART', 'TEXTURES', 'LOGO2.TEX'), 'logo2_sea', (64, 64))
    lib.apply(**QUIET)
    other = g.path('NSW/UI/ART/TEXTURES/LOGO3.TEX')                   # another tool replaces a file in an opened folder
    os.unlink(other)
    _write(other, b'theirs')
    lib.restore(**QUIET)
    assert _read(other) == b'theirs' and _tree(mine) == own and not ps5.is_link(os.path.dirname(other))
    os.unlink(other)
    ps5._twin(os.path.join(mine, 'PS5', 'UI', 'ART', 'TEXTURES', 'LOGO3.TEX'), other)
    lib.restore(**QUIET)
    assert _tree(app0) == stock

    # cut off at every rename and removal in turn: the next start and apply or restore put it right
    names, real = ('rename', 'unlink', 'link'), {n: getattr(os, n) for n in ('rename', 'unlink', 'link')}
    for stop in range(1, 40):
        n = [0]

        def cut(f):
            def run(*a, **k):
                n[0] += 1
                if n[0] == stop:
                    raise KeyboardInterrupt
                return f(*a, **k)
            return run
        for k in names:
            setattr(os, k, cut(real[k]))
        try:
            lib.apply(**QUIET)
            lib.restore(**QUIET)
            ended = True
        except KeyboardInterrupt:
            ended = False
        finally:
            for k in names:
                setattr(os, k, real[k])
        assert _tree(mine) == own, stop
        g, lib = _open(fx)
        _, problems = lib.apply(**QUIET)
        assert not problems and _tree(mine) == own, (stop, problems)
        lib.restore(**QUIET)
        assert _tree(app0) == stock and _tree(mine) == own, stop
        if ended:
            break
    assert ended and stop > 6

    # FastballX put its links back while mods were in: nothing may be written behind them
    lib.apply(**QUIET)
    ui = os.path.join(app0, 'PS5', 'UI')
    ps5.drop_folder(ui)
    ps5.make_link(os.path.join(mine, 'PS5', 'UI'), ui)
    lib.restore(**QUIET)
    assert _tree(mine) == own and _tree(app0) == stock
    try:
        g.put(__file__, 'NSW/UI/ART/TEXTURES/LOGO2.TEX')
        raise AssertionError('wrote behind a link')
    except PermissionError:
        assert _tree(mine) == own



def test_new_files_get_a_line_in_the_list():
    mine, fx = _install()
    own, app0 = _tree(mine), os.path.join(fx, 'game', 'app0')
    stock = _tree(app0)
    g, lib = _open(fx)
    m = lib.create('Board')
    new = os.path.join(m.path, 'romfs', 'PS5', 'STADIUMS', 'OLD_SEA')
    _write(os.path.join(m.path, 'romfs', 'PS5', 'UI', 'ART', 'TEXTURES', 'A_VERY_LONG_NAME_FOR_A_NEW_PACK_OF_PICTURES.LANG_EN'), b'words')
    _write(os.path.join(m.path, 'romfs', 'PS5', 'UI', 'NEWFOLDER', 'DEEP', 'ZZ.SCR'), b'script')
    _write(os.path.join(new, 'EFFECTS.SCR'), b'no such folder in this install')
    for _ in range(2):
        changed, problems = lib.apply(**QUIET)
        assert len(changed) == 2 and len(problems) == 1 and 'EFFECTS.SCR is not a game file' in problems[0], problems
        rows = [(n, s) for n, s, _, _ in g._list()]
        assert len(rows) == 11 and rows == sorted(rows) and ('PS5/UI/NEWFOLDER/DEEP/ZZ.SCR', 6) in rows
        head = _read(g.tsv).split(b'\0')[:2]
        assert head[0] == b'11' and head[1].endswith(b'PICTURES.LANG_EN')
        assert _read(g.path('NSW/UI/NEWFOLDER/DEEP/ZZ.SCR')) == b'script' and _tree(mine) == own
    assert not lib.pending()
    lib.restore(**QUIET)
    assert _tree(app0) == stock and _tree(mine) == own and not os.path.exists(g.news)
    lib.apply(**QUIET)                                                # FastballX links the folder again in between
    ui = os.path.join(app0, 'PS5', 'UI')
    ps5.drop_folder(ui)
    ps5.make_link(os.path.join(mine, 'PS5', 'UI'), ui)
    lib.restore(**QUIET)
    assert _tree(app0) == stock and _tree(mine) == own


def test_player():
    """On a Player: which packs dress the player, and where the chest lettering goes."""
    from modtheshow import modellib, ps5kit
    from modtheshow.texfind import TextureFinder
    a, b = 'NSW/UNIFORMS25/AL/SEA/TB4H', 'NSW/UNIFORMS/AL/SEA/TB4H'
    assert ps5kit.folders(a) == ps5kit.folders(b) == (a, b)
    assert modellib.gpu_path('PS4/X/CAP.PS4') == 'PS4/X/CAP.0.PS4' and modellib.gpu_path('NSW/X/A.MOD') == 'NSW/X/A.0.MOD'

    class Game:
        ps5 = True
        files = [f'{a}/UNIFORM.TEX', f'{a}/PANTS.TEX', f'{b}/UNIFORM.TEX', f'{b}/PANTS.TEX', f'{b}/CAPHELMET.TEX',
                 'NSW/CHARACTERS/ACCESSORIES/SHOES/SHOES_X.TEX']
        original = staticmethod(lambda rel: rel)

        def file_set(self):
            return set(self.files)
    f = TextureFinder(Game())
    for folder in (a, b):                       # the older jersey and pants never dress the PS5 player
        f.uniform_folder = folder
        assert f.candidates(ps5kit.JERSEY, 'jersey-color')[:3] == [f'{a}/UNIFORM.TEX', f'{a}/PANTS.TEX', f'{b}/CAPHELMET.TEX']
    assert 'NSW/CHARACTERS/ACCESSORIES/SHOES/SHOES_X.TEX' in f.candidates('PS4/CHARACTERS/ACCESSORIES/SHOES/SHOES_X.PS4', 'x')

    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, 'MLBUNIS.JSON')
        _write(p, b'{"uniforms": [{"uniform_path": "AL/SEA", "assetname": "tb4h", "decalInfo": "359,481,1331,665"}]}')
        rect = ps5kit.chest_rect(p, a)
        assert rect == (359, 481, 1331, 665)
        assert ps5kit.chest_rect(p, 'NSW/UNIFORMS/AL/SEA/HOME') == ps5kit.USUAL_RECT
        assert ps5kit.chest_rect(os.path.join(d, 'none'), a) == ps5kit.USUAL_RECT
    pos = np.array([[0, 1.35, .4], [-.3, 1.35, .4], [.3, 1.35, .4], [0, 1.6, .4], [0, .5, .4]], np.float32)
    uv = ps5kit.chest_uv(pos, rect)
    assert abs(uv[0, 0] - .5) < .01 and uv[1, 0] < .5 < uv[2, 0]          # centred, and not mirrored
    assert uv[3, 1] < uv[0, 1] < 1 < uv[4, 1]                              # higher up is higher in the picture
    front, rest = ps5kit.split_front(np.array([[0, 1, .3], [.1, 1, .3], [0, 1.1, .3], [0, 1, -.3]]), np.array([[0, 1, 2], [0, 1, 3]]))
    assert front.tolist() == [[0, 1, 2]] and rest.tolist() == [[0, 1, 3]]


if __name__ == '__main__':
    for name, f in list(globals().items()):
        if name.startswith('test_'):
            f()
            print('  ', name)
    print('ok')
