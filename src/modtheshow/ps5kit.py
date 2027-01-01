"""The player of the PS5 game (On a Player).

The PS5 game has its own jersey and pants models (G6...), whose textures come from UNIFORMS25. The cap, the helmet and
the lettering's file names are the older ones. On the jersey the front, the back and both sleeves share jersey-color,
and the chest lettering is a texture of its own, chestdecal-color, laid over the front.

Where it lies is `decalInfo` of the uniform in MLBUNIS.JSON: "x,y,width,height" in pixels of the old game's jersey front,
2048 pixels wide. CHEST gives the spot on that old front for a point on the player's chest: a third-degree fit made
from the old jersey model, on average 4 of those pixels (0.4% of the lettering's width) off.
"""
import json

import numpy as np

UNIS = 'FRONTEND/UNIFORMS/MLBUNIS.JSON'
JERSEY = 'NSW/CHARACTERS/MASTERFILES/CLOTH/JERSEY/G6JERSEY_BUFF.MOD'
PARTS = [
    JERSEY,
    'NSW/CHARACTERS/MASTERFILES/CLOTH/PANTS/G6PANTS_LONG.MOD',
    'PS4/CHARACTERS/ACCESSORIES/SHOES/SHOES_NIKE_ALPHAHUARACHEELITE4.PS4',
    'PS4/CHARACTERS/ACCESSORIES/SHOES/SHOES_ADIDAS_ADIZEROEDGEPLUS.PS4',
    'PS4/CHARACTERS/MASTERFILES/CAPCURVED.PS4',
    'PS4/CHARACTERS/MASTERFILES/CAP.PS4',
]
HELMET = 'PS4/CHARACTERS/MASTERFILES/HELMETNEW.PS4'
USUAL_RECT = (341, 453, 1365, 682)
CHEST = np.array([
    [1024.408, 1010.987], [4.362, -738.955], [3.748, -48.585], [-14.492, 23.480], [833.954, 1.467],
    [-145.756, 0.090], [80.373, -2.116], [-0.449, 10.784], [23.051, -20.597], [77.297, -3.375]])


def folders(folder):
    """(where a uniform's jersey and pants are, where its cap is), from either of the two."""
    head, _, tail = folder.partition('/UNIFORMS25/')
    if not tail:
        head, _, tail = folder.partition('/UNIFORMS/')
    return f'{head}/UNIFORMS25/{tail}', f'{head}/UNIFORMS/{tail}'


def packs(game, folder):
    """The packs that dress the player in this uniform. A jersey or pants from the older folder doesn't fit the model."""
    new, old = folders(folder)
    fs = game.file_set()
    out = [f'{new}/{n}' for n in ('UNIFORM.TEX', 'PANTS.TEX')] + [f'{old}/{n}' for n in ('CAPHELMET.TEX', 'DECALS.TEX')]
    return [p for p in out if p in fs]


def chest_rect(path, folder):
    """The lettering's rectangle for a uniform folder, from the uniform list at `path`."""
    league, team, slot = folder.split('/')[-3:]
    try:
        with open(path, encoding='utf-8-sig') as f:
            rows = json.load(f)['uniforms']
        for e in rows:
            if e['uniform_path'].upper() == f'{league}/{team}' and e['assetname'].upper() == slot:
                rect = tuple(float(v) for v in e['decalInfo'].split(','))
                if len(rect) == 4 and rect[2] > 0 and rect[3] > 0:
                    return rect
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return USUAL_RECT


def chest_uv(pos, rect):
    """Coordinates in chestdecal for points on the jersey's front: 0 to 1 inside the lettering's rectangle."""
    x, y = np.asarray(pos[:, 0], float) / .8, (np.asarray(pos[:, 1], float) - 1.2) / .7
    terms = np.stack([x ** a * y ** b for a in range(4) for b in range(4 - a)], 1)
    return ((terms @ CHEST - rect[:2]) / rect[2:]).astype(np.float32)


def split_front(pos, tris):
    """(triangles on the chest side, all others)."""
    front = ((pos[:, 2] > 0) & (np.abs(pos[:, 0]) < .8))[tris].all(1)
    return tris[front], tris[~front]


def fit_pants(pos):
    """The game moves the cloth clear of what is under and over it. Here the pants stand still, so they are drawn a
    little slimmer under the jersey and a little wider over the shoes, or one would poke through the other."""
    p = np.array(pos, np.float32)
    y = p[:, 1]
    tuck = 1 - .1 * np.clip((y - .02) / .12, 0, 1)
    p[:, 0] *= tuck
    p[:, 2] = (p[:, 2] + .06) * tuck - .06
    flare = .14 * np.clip((-2.55 - y) / .3, 0, 1)
    leg = np.where(p[:, 0] > 0, .47, -.47)
    p[:, 0] += (p[:, 0] - leg) * flare
    p[:, 2] += (p[:, 2] + .17) * flare
    return p
