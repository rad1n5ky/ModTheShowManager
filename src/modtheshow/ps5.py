"""The PS5 version of the game, as FastballX installs it.

    <FastballX>/FastballX.exe
    <FastballX>/game/mlb26.exe
    <FastballX>/game/app0/                  the game's files. Its data folders are links (junctions) to the player's copy.
    <FastballX>/mods, <FastballX>/mod-backup      the manager's, as on a Switch install

NOTHING HERE MAY WRITE THROUGH A LINK: behind it is the player's only copy of the game. To change a file, each link on
the way to it is opened: a real folder takes its place, holding links to the sub-folders and hard links to the files (no
extra space). The file itself then becomes a copy of its own. Restore puts the stock file and the links back.

Inside the manager a file keeps its Switch name, NSW/UI/..., so the pages and mods work with both versions; path() turns
that into PS5/UI/... on disk.
"""
import json
import os
import re
import shutil
import subprocess

from .game import Game, write_json

OPENING, CLOSING = '.mts-opening', '.mts-closing'


def is_ps5_folder(path):
    app0 = os.path.join(path, 'game', 'app0')
    return os.path.isdir(app0) and any(os.path.isfile(p) for p in (os.path.join(path, 'FastballX.exe'),
                                                                   os.path.join(path, 'game', 'mlb26.exe')))


# ---- links
def is_link(path):
    return os.path.islink(path) or os.path.isjunction(path)


def make_link(target, link):
    if os.name == 'nt':
        import _winapi
        _winapi.CreateJunction(target, link)
    else:
        os.symlink(target, link)


def drop(path):
    """Take one name away: a link (never what is behind it), a file, or an empty folder."""
    if os.path.isjunction(path):
        os.rmdir(path)
    elif os.path.islink(path):
        os.unlink(path)
    elif os.path.isdir(path):
        os.rmdir(path)
    else:
        try:
            os.unlink(path)
        except PermissionError:           # read-only: Windows won't remove it. Its other names and its data stay
            os.chmod(path, 0o666)
            os.unlink(path)


def drop_folder(path):
    """Delete a folder of links and files made here. What is behind a link is never looked at."""
    if is_link(path) or not os.path.isdir(path):
        drop(path)
        return
    for name in os.listdir(path):
        drop_folder(os.path.join(path, name))
    os.rmdir(path)


def _twin(src, dst):
    """A second name for a file, or a copy when the two places are on different disks."""
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def _same(a, b):
    try:
        if os.path.samefile(a, b):
            return True
        if os.path.getsize(a) != os.path.getsize(b):
            return False
        import filecmp
        return filecmp.cmp(a, b, shallow=False)
    except OSError:
        return False


class PS5Game(Game):
    ps5 = True
    title = 'MLB The Show 26 (PS5)'
    process = 'mlb26.exe'

    def __init__(self, root):
        super().__init__(root)
        self.romfs = os.path.join(root, 'game', 'app0')
        self.tsv = os.path.join(self.romfs, 'FILELIST_PS5.BIN')
        self.exe = os.path.join(root, 'FastballX.exe')
        self.links = os.path.join(root, 'game', 'modtheshow-links.json')
        self.news = os.path.join(root, 'game', 'modtheshow-added.json')
        self.recover()

    # ---- names
    def disk_rel(self, rel):
        rel = rel.strip('/\\').replace('\\', '/')
        return 'PS5/' + rel[4:] if rel[:4].upper() == 'NSW/' else rel

    def path(self, rel):
        return os.path.join(self.romfs, *self.disk_rel(rel).split('/'))

    def index(self):
        entries = [(self._inside(n), s) for n, s, _, _ in self._list()]
        if not entries:
            for dp, dn, fs in os.walk(self.romfs, followlinks=True):
                for f in fs:
                    full = os.path.join(dp, f)
                    entries.append((self._inside(os.path.relpath(full, self.romfs)), os.path.getsize(full)))
        return self._build(entries)

    @staticmethod
    def _inside(name):
        name = name.replace('\\', '/').strip('/').upper()
        if name.startswith('APP0/'):
            name = name[5:]
        return 'NSW/' + name[4:] if name.startswith('PS5/') else name

    def _list(self):
        """[(name, size, start, end of the size's digits)] of the game's own file list: a count and the longest name,
        then a name and a size for each file, all ending in a zero byte."""
        try:
            with open(self.tsv, 'rb') as f:
                d = f.read()
        except OSError:
            return []
        parts = [(m.start(), m.end() - 1) for m in re.finditer(rb'[^\0]*\0', d)]
        out = []
        for (a, b), (c, e) in zip(parts[2::2], parts[3::2]):
            size = d[c:e]
            if not size.isdigit():
                return []
            out.append((d[a:b].lstrip(b'\r\n').decode('utf-8', 'replace'), int(size), c, e))
        return out

    # ---- opening and closing links
    def _opened(self):
        try:
            with open(self.links, encoding='utf-8') as f:
                return dict(json.load(f)['folders'])
        except (OSError, ValueError, KeyError, TypeError):
            return {}

    def _note(self, folders):
        if folders:
            write_json(self.links, {'about': 'Folders Mod the Show Manager opened, and the folder each one links to. '
                                             'Restore Original Game puts the links back.', 'folders': folders})
        elif os.path.exists(self.links):
            os.remove(self.links)

    def recover(self):
        """Put right what an interrupted change left: a folder is either the link or the opened one, never missing."""
        for rel in list(self._opened()):
            p = os.path.join(self.romfs, *rel.split('/'))
            if '/' in rel and self._linked(rel.rsplit('/', 1)[0]):
                continue                             # below a link: the player's own folder
            for tail in (OPENING, CLOSING):
                t = p + tail
                if os.path.lexists(t):
                    if os.path.lexists(p):
                        drop_folder(t)
                    else:
                        os.rename(t, p)

    def _guard(self, path):
        """Refuse a path that leads out of FastballX's own folder."""
        p = path
        while os.path.normcase(p) != os.path.normcase(self.romfs):
            if is_link(p):
                raise PermissionError(f'{p} is a link to your own copy of the game, so it was not changed.')
            up = os.path.dirname(p)
            if up == p:
                raise PermissionError(f'{path} is not in the game folder.')
            p = up

    def _linked(self, rel):
        """Whether a link is still on the way to the file, so that it is the player's own."""
        p = self.romfs
        for part in self.disk_rel(rel).split('/'):
            p = os.path.join(p, part)
            if is_link(p):
                return True
        return False

    def _change(self, path):
        """Every rename and removal of an opened folder asks here first: its parent must be FastballX's own."""
        self._guard(os.path.dirname(path))
        return path

    def _open(self, rel):
        parts = self.disk_rel(rel).split('/')[:-1]
        for i in range(1, len(parts) + 1):
            here = '/'.join(parts[:i])
            p = os.path.join(self.romfs, *parts[:i])
            if not is_link(p):
                continue
            target = os.path.realpath(p)
            tmp = self._change(p) + OPENING
            folders = self._opened()
            folders[here] = target
            self._note(folders)
            if os.path.lexists(tmp):
                drop_folder(tmp)
            os.mkdir(tmp)
            try:
                with os.scandir(target) as found:
                    for e in list(found):
                        dst = os.path.join(tmp, e.name)
                        if e.is_dir():
                            make_link(os.path.realpath(e.path), dst)
                        else:
                            _twin(e.path, dst)
            except BaseException:
                drop_folder(tmp)
                folders.pop(here)
                self._note(folders)
                raise
            drop(self._change(p))
            os.rename(tmp, p)

    def _untouched(self, p, target):
        """Whether an opened folder holds just what the player's own does."""
        try:
            mine, theirs = set(os.listdir(p)), set(os.listdir(target))
        except OSError:
            return False
        if mine != theirs:
            return False
        for name in mine:
            a, b = os.path.join(p, name), os.path.join(target, name)
            if is_link(a):
                if os.path.normcase(os.path.realpath(a)) != os.path.normcase(os.path.realpath(b)):
                    return False
            elif os.path.isdir(a) or not _same(a, b):
                return False
        return True

    def close_links(self):
        """Put the links back, deepest first. Returns the folders left open, because another tool changed something."""
        folders = self._opened()
        for rel in sorted(folders, key=lambda r: -r.count('/')):
            p, target = os.path.join(self.romfs, *rel.split('/')), folders[rel]
            if not self._linked(rel) and os.path.lexists(p):       # else FastballX put a link back itself
                if not self._untouched(p, target):
                    continue
                old = self._change(p) + CLOSING
                if os.path.lexists(old):
                    drop_folder(old)
                os.rename(p, old)
                try:
                    make_link(target, p)
                except BaseException:
                    os.rename(old, p)
                    raise
                drop_folder(old)
            folders.pop(rel)
            self._note(folders)
        return sorted(folders)

    # ---- changing files
    def _saved(self, rel):
        return os.path.join(self.backup, *rel.split('/'))

    def back_up(self, rel):
        """Called before a file is written: afterwards it is a copy of its own that can be written to."""
        b, p = self._saved(rel), self.path(rel)
        if os.path.exists(b):
            if self._linked(rel) or (os.path.exists(p) and os.path.samefile(b, p)):
                drop(b)                             # the stock file is in place: start again
            elif os.path.exists(p):
                return
            else:                                   # cut off between the two steps below
                os.rename(b, p)
        self._open(rel)
        self._guard(p)
        os.makedirs(os.path.dirname(b), exist_ok=True)
        tmp = p + '.mts-new'
        try:
            with open(p, 'rb') as src, open(tmp, 'wb') as dst:     # not copy2: a read-only mark stays behind
                shutil.copyfileobj(src, dst, 1 << 20)
            _twin(p, b)
            drop(p)
        except BaseException:                       # in use, or the disk is full: as it was
            for x in (tmp, b):
                if os.path.exists(x) and os.path.exists(p):
                    drop(x)
            raise
        os.rename(tmp, p)
        self._own(p)

    def _own(self, path):
        """Refuse to write to a file that shares its data with the player's copy."""
        self._guard(path)
        if os.path.exists(path) and os.stat(path).st_nlink > 1:
            raise PermissionError(f'{path} is still shared with your own copy of the game, so it was not changed.')

    def put(self, src, rel):
        self._own(self.path(rel))
        with open(src, 'rb') as s, open(self.path(rel), 'wb') as d:
            shutil.copyfileobj(s, d, 1 << 20)

    def put_back(self, rel):
        b, p = self._saved(rel), self.path(rel)
        if not self._linked(rel):                  # behind a link the stock file is already there
            self._guard(p)
            if os.path.lexists(p):
                drop(self._change(p))
            try:
                os.rename(b, p)
            except OSError:
                shutil.copy2(b, p)
        if os.path.lexists(b):
            drop(b)

    def fix_sizes(self, rels):
        """The game's file list keeps every file's size. FastballX's app0 has its own copy of it."""
        want = {}
        for r in rels:
            if os.path.exists(self.path(r)):
                want[r.strip('/').upper()] = os.path.getsize(self.path(r))
        edits = [(a, b, str(want[n]).encode()) for name, size, a, b in self._list()
                 if (n := self._inside(name)) in want and want[n] != size]
        if not edits or is_link(self.tsv):
            return
        with open(self.tsv, 'rb') as f:
            d = f.read()
        for a, b, text in reversed(edits):
            d = d[:a] + text + d[b:]
        tmp = self.tsv + '.mts-new'
        with open(tmp, 'wb') as f:
            f.write(d)
        drop(self.tsv)
        os.rename(tmp, self.tsv)

    # ---- files the game doesn't have
    # The PS5 game finds its files through its list, so a new file works once it has a line there (seen in the game).
    def _added(self):
        try:
            with open(self.news, encoding='utf-8') as f:
                d = json.load(f)
            return list(d['files']), list(d['folders'])
        except (OSError, ValueError, KeyError, TypeError):
            return [], []

    def add(self, src, rel):
        rel = rel.strip('/').upper()
        parts = self.disk_rel(rel).split('/')
        top = os.path.join(self.romfs, *parts[:2 if parts[0].upper() == 'PS5' else 1])
        if len(parts) < 3 or not os.path.isdir(top) or not self._list():
            return False
        self._open(rel)
        p = self.path(rel)
        folders, d = [], os.path.dirname(p)
        while not os.path.isdir(d):
            folders.append(os.path.relpath(d, self.romfs).replace(os.sep, '/'))
            d = os.path.dirname(d)
        self._guard(d)
        files, known = self._added()
        write_json(self.news, {'files': sorted({*files, rel}), 'folders': known + folders})
        os.makedirs(os.path.dirname(p), exist_ok=True)
        self.put(src, rel)
        self._line(rel, os.path.getsize(p))
        return True

    def remove_added(self):
        files, folders = self._added()
        for rel in files:
            if not self._linked(rel):
                p = self.path(rel)
                if os.path.lexists(p):
                    drop(self._change(p))
            self._line(rel, None)
        for d in sorted(folders, key=lambda d: -d.count('/')):
            p = os.path.join(self.romfs, *d.split('/'))
            if os.path.isdir(p) and not is_link(p) and not self._linked(self._inside(d)) and not os.listdir(p):
                os.rmdir(p)
        if os.path.exists(self.news):
            os.remove(self.news)
        return files

    def _line(self, rel, size):
        """Add a file's line to the game's list, or take it out (size None). Every other line stays as it is."""
        if is_link(self.tsv):
            raise PermissionError('The game\'s file list is a link to your own copy, so it was not changed.')
        with open(self.tsv, 'rb') as f:
            d = f.read()
        head = re.match(rb'(\d+)\0([^\0]*)\0', d)
        if not head:
            raise ValueError('The game\'s file list isn\'t laid out as expected.')
        rows = re.findall(rb'[^\0]*\0\d+\0\r?\n?', d[head.end():])
        if head.end() + sum(map(len, rows)) != len(d) or not rows:
            raise ValueError('The game\'s file list isn\'t laid out as expected.')
        # a row may open with the line end of the one before it
        first, n = rows[0].split(b'\0')[0].lstrip(b'\r\n'), len(rows)
        name = self.disk_rel(rel).encode()
        if first[:1] == b'/':
            name = b'/' + name
        have = [r.split(b'\0')[0].lstrip(b'\r\n').upper() for r in rows]
        if size is None:
            rows = [r for r, h in zip(rows, have) if h != name.upper()]
        elif name.upper() not in have:
            at = next((i for i, h in enumerate(have) if h > name.upper()), len(rows))
            rows.insert(at, name + b'\0' + str(size).encode() + b'\0' + rows[0].split(b'\0', 2)[2])
        if len(rows) == n:
            return
        longest = head.group(2)
        if size is not None and longest.isdigit():
            longest = str(max(int(longest), len(name))).encode()
        elif size is not None and len(name) > len(longest):
            longest = name
        elif size is None and longest.upper() == name.upper():
            longest = max((r.split(b'\0')[0].lstrip(b'\r\n') for r in rows), key=len)
        tmp = self.tsv + '.mts-new'
        with open(tmp, 'wb') as f:
            f.write(str(int(head.group(1)) + len(rows) - n).encode() + b'\0' + longest + b'\0' + b''.join(rows))
        drop(self.tsv)
        os.rename(tmp, self.tsv)

    def fits(self, rel, src):
        """Why a mod's whole file can't go into this version of the game, or ''."""
        try:
            with open(src, 'rb') as f:
                head = f.read(8)
        except OSError:
            return ''
        if head[:7] == b'TX12NSW':
            return 'is a Switch texture pack. The PS5 game needs its own; PNGs can be saved into a PS5 mod instead'
        try:
            with open(self.path(rel), 'rb') as f:
                stock = f.read(8)
        except OSError:
            return ''
        if stock[:7] == b'TX12PS5' and head[:7] != b'TX12PS5':
            return 'is not a PS5 texture pack'
        return ''

    # ---- playing
    def launch(self, env=None):
        subprocess.Popen([self.exe], cwd=self.root,
                         creationflags=getattr(subprocess, 'DETACHED_PROCESS', 0) if os.name == 'nt' else 0)
