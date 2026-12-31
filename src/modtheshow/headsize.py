"""Head sizes. The game takes a head's size from three places:

  scanned faces      PLAYERTUNE.BIN, 76 bytes a player: the head's size is the float at 24 (0.40 = 40% bigger), the
                     player's number the u16 at 72. The roster's HEAD_SCALE is ignored.
  scanned, not in    the roster's HEAD_SCALE, 0 to 255 for -0.9 to +0.9
  that file
  built faces        the roster's HEAD_SCALE, 0 to 255 for -0.05 to +0.05: the game can't make those much bigger
"""
import math
import os
import struct

TUNE = 'PS4/CHARACTERS/MASTERFILES/PLAYERTUNE.BIN'
ROW, HEAD, NUMBER = 76, 24, 72
BIGGEST, SMALLEST = 0.40, -0.25


def size_of(slider):
    """The share a slider of 0 to 255 (127 is normal) adds to a head."""
    return round((slider - 127) / 128 * BIGGEST if slider >= 127 else (127 - slider) / 127 * SMALLEST, 4)


def stored(slider, built):
    """The roster byte for it."""
    return slider if built else max(0, min(255, round((size_of(slider) + 0.9) / 1.8 * 255)))


def write(src, dst, slider, numbers=None):
    """A copy of PLAYERTUNE.BIN with that head size for these players (all without numbers). Returns how many changed,
    0 (and no file) when the file isn't laid out as expected."""
    with open(src, 'rb') as f:
        d = bytearray(f.read())
    if not d or len(d) % ROW:
        return 0
    rows = range(0, len(d), ROW)
    heads = [struct.unpack_from('<f', d, o + HEAD)[0] for o in rows]
    if not all(math.isfinite(h) and abs(h) <= 1 for h in heads):
        return 0
    n = 0
    for o in rows:
        if numbers is None or struct.unpack_from('<H', d, o + NUMBER)[0] in numbers:
            struct.pack_into('<f', d, o + HEAD, size_of(slider))
            n += 1
    if n:
        with open(dst, 'wb') as f:
            f.write(d)
    return n


def make(source, files, folder, slider, numbers=None):
    """[(game path, file to put there)] for a mod."""
    if TUNE not in files or not os.path.exists(source(TUNE)):
        return []
    p = os.path.join(folder, 'PLAYERTUNE.BIN')
    return [(TUNE, p)] if write(source(TUNE), p, slider, numbers) else []
