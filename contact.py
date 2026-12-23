"""Contacto entre la piel de una mano y otra superficie: medirlo y ajustar la mano hasta que se apoye sin atravesarla.

Trabaja con lo que devuelve el comando «skin» del plugin: vértices en el mundo, tramo de cada uno, triángulos y giros.
"""
import math
import random

FINGERS = ("index", "middle", "ring", "little")
FAR = 0.06  # más lejos que esto no hace falta afinar
REACH = 0.025  # un dedo que no llega a menos de esto se deja como está
SOFT = 0.0015  # lo que la mejilla cede sin que se note


def sub(a, b): return (a[0] - b[0], a[1] - b[1], a[2] - b[2])
def add(a, b): return (a[0] + b[0], a[1] + b[1], a[2] + b[2])
def dot(a, b): return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
def cross(a, b): return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])
def scale(a, k): return (a[0] * k, a[1] * k, a[2] * k)


def unit(a):
    n = math.sqrt(dot(a, a)) or 1.0
    return (a[0] / n, a[1] / n, a[2] / n)


def matrix(q):
    x, y, z, w = q
    n = math.sqrt(x * x + y * y + z * z + w * w)
    x, y, z, w = x / n, y / n, z / n, w / n
    return ((1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)),
            (2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)),
            (2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)))


def turn(axis, degrees):
    a, h = unit(axis), math.radians(degrees) / 2
    return matrix((*scale(a, math.sin(h)), math.cos(h)))


def mul(a, b): return tuple(tuple(sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)) for i in range(3))
def flip(a): return tuple(zip(*a))
def apply(m, v): return (dot(m[0], v), dot(m[1], v), dot(m[2], v))


def quaternion(m):
    w = math.sqrt(max(0.0, 1 + m[0][0] + m[1][1] + m[2][2])) / 2
    x, y, z = (math.copysign(math.sqrt(max(0.0, 1 + 2 * m[i][i] - m[0][0] - m[1][1] - m[2][2])) / 2, v)
               for i, v in enumerate((m[2][1] - m[1][2], m[0][2] - m[2][0], m[1][0] - m[0][1])))
    return [x, y, z, w]


def euler(m):
    """Matriz a ángulos de Unity (Y·X·Z), en grados."""
    return [math.degrees(v) for v in (math.asin(max(-1.0, min(1.0, -m[1][2]))), math.atan2(m[0][2], m[2][2]),
                                      math.atan2(m[1][0], m[1][1]))]


def nearest(p, a, b, c):
    """Punto del triángulo más próximo a p, y sus pesos."""
    ab, ac, ap = sub(b, a), sub(c, a), sub(p, a)
    d1, d2 = dot(ab, ap), dot(ac, ap)
    if d1 <= 0 and d2 <= 0: return a, (1, 0, 0)
    bp = sub(p, b)
    d3, d4 = dot(ab, bp), dot(ac, bp)
    if d3 >= 0 and d4 <= d3: return b, (0, 1, 0)
    vc = d1 * d4 - d3 * d2
    if vc <= 0 <= d1 and d3 <= 0:
        v = d1 / ((d1 - d3) or 1)
        return add(a, scale(ab, v)), (1 - v, v, 0)
    cp = sub(p, c)
    d5, d6 = dot(ab, cp), dot(ac, cp)
    if d6 >= 0 and d5 <= d6: return c, (0, 0, 1)
    vb = d5 * d2 - d1 * d6
    if vb <= 0 <= d2 and d6 <= 0:
        w = d2 / ((d2 - d6) or 1)
        return add(a, scale(ac, w)), (1 - w, 0, w)
    va = d3 * d6 - d5 * d4
    if va <= 0 and d4 >= d3 and d5 >= d6:
        w = (d4 - d3) / (((d4 - d3) + (d5 - d6)) or 1)
        return add(b, scale(sub(c, b), w)), (0, 1 - w, w)
    k = 1 / ((va + vb + vc) or 1)
    v, w = vb * k, vc * k
    return add(a, add(scale(ab, v), scale(ac, w))), (1 - v - w, v, w)


class Field:
    """Distancia rápida para muchas consultas en la misma zona."""

    def distance(self, p, step=0.004):
        """Interpolada sobre una rejilla que se llena según hace falta."""
        g = [x / step for x in p]
        b = [math.floor(x) for x in g]
        f = [x - y for x, y in zip(g, b)]
        out = 0.0
        for i in range(8):
            o = (i & 1, i >> 1 & 1, i >> 2)
            key = (b[0] + o[0], b[1] + o[1], b[2] + o[2])
            d = self.cache.get(key)
            if d is None:
                d = self.cache[key] = self.exact(scale(key, step))
            out += d * (f[0] if o[0] else 1 - f[0]) * (f[1] if o[1] else 1 - f[1]) * (f[2] if o[2] else 1 - f[2])
        return out


class Surface(Field):
    """Distancia con signo a una piel: positiva fuera, negativa dentro."""

    def __init__(self, skin, cell=0.012, only=None, cloth=False):
        """skin: lo que da el comando «skin», o «surface» (points: tríos de vértices). only: hueso o huesos con cuya piel quedarse.

        cloth: tela con bordes abiertos; más allá de un borde no hay «dentro».
        """
        if "points" in skin:
            seen = {}  # los tríos repiten vértices: juntarlos da normales suaves y seis veces menos puntos
            tris = [seen.setdefault((round(x, 4), round(y, 4), round(z, 4)), len(seen)) for x, y, z in skin["points"]]
            skin = {"verts": list(seen), "tris": tris}
        only, self.cloth = {only} if isinstance(only, str) else only, cloth
        self.v, self.cell = [tuple(p) for p in skin["verts"]], cell
        normals, tris, self.faces = [(0.0, 0.0, 0.0)] * len(self.v), skin["tris"], {}
        for i in range(0, len(tris), 3):
            a, b, c = tris[i:i + 3]
            n = cross(sub(self.v[b], self.v[a]), sub(self.v[c], self.v[a]))
            for k in (a, b, c):
                normals[k] = add(normals[k], n)
                self.faces.setdefault(k, []).append((a, b, c))
        self.n = [unit(n) for n in normals]
        # Prendas superpuestas (blusa y chaleco): cada pieza de tela suelta cuenta por su lado.
        self.piece = list(range(len(self.v))) if cloth else None
        if cloth:
            def root(i):
                while self.piece[i] != i:
                    self.piece[i] = self.piece[self.piece[i]]
                    i = self.piece[i]
                return i
            for i in range(0, len(tris), 3):
                a = root(tris[i])
                self.piece[root(tris[i + 1])] = a
                self.piece[root(tris[i + 2])] = a
            self.piece = [root(i) for i in range(len(self.v))]
        self.grid, self.cache = {}, {}
        for i, p in enumerate(self.v):
            if normals[i] != (0.0, 0.0, 0.0) and (only is None or skin["bones"][skin["joints"][i]] in only):
                self.grid.setdefault(tuple(int(x // cell) for x in p), []).append(i)
        # Casillas grandes con piel en ellas o en una vecina: descarta de un vistazo lo que está lejos.
        big = {tuple(x // 5 for x in g) for g in self.grid}
        self.wide = {(x + i, y + j, z + k) for x, y, z in big for i in (-1, 0, 1) for j in (-1, 0, 1) for k in (-1, 0, 1)}

    def exact(self, p):
        wide = 5 * self.cell
        if tuple(int(x // wide) for x in p) not in self.wide: return FAR
        base = tuple(int(x // self.cell) for x in p)
        near = []
        for r in (2, 5) if self.cloth else (1, 2, 5):
            for x in range(base[0] - r, base[0] + r + 1):
                for y in range(base[1] - r, base[1] + r + 1):
                    for z in range(base[2] - r, base[2] + r + 1):
                        for i in self.grid.get((x, y, z), ()):
                            d = sub(p, self.v[i])
                            near.append((dot(d, d), i))
            if near:
                break
        if not near:
            return FAR
        near.sort()
        if not self.cloth: return self._to_faces(p, [i for _, i in near[:3]])
        pieces = {}
        for _, i in near:
            some = pieces.setdefault(self.piece[i], [])
            if len(some) < 3: some.append(i)
        return min(self._to_faces(p, some) for some in pieces.values())

    def _to_faces(self, p, verts):
        best, sign = 1.0, 1.0
        for a, b, c in {f for i in verts for f in self.faces[i]}:
            q, (u, v, w) = nearest(p, self.v[a], self.v[b], self.v[c])
            d = sub(p, q)
            d2 = dot(d, d)
            if d2 < best:
                n = unit(add(add(scale(self.n[a], u), scale(self.n[b], v)), scale(self.n[c], w)))
                best, sign = d2, dot(d, n)
        away = math.sqrt(best)
        # Tela: más allá de un borde, o muy lejos por detrás, no se está «dentro».
        if self.cloth and sign < 0 and (away > 0.03 or -sign < 0.5 * away): sign = 1.0
        return math.copysign(min(away, FAR), sign)


def outer(cloth, skin):
    """Quita el forro: tela cuya cara mira hacia el cuerpo y que haría pasar por «dentro» lo que está fuera."""
    for key, inside in list(cloth.grid.items()):
        center = scale(add(key, (0.5, 0.5, 0.5)), cloth.cell)
        base = tuple(int(x // skin.cell) for x in center)
        n = (0.0, 0.0, 0.0)
        for r in (1, 3):
            for x in range(base[0] - r, base[0] + r + 1):
                for y in range(base[1] - r, base[1] + r + 1):
                    for z in range(base[2] - r, base[2] + r + 1):
                        for i in skin.grid.get((x, y, z), ()): n = add(n, skin.n[i])
            if n != (0.0, 0.0, 0.0): break
        else: continue
        keep = [i for i in inside if dot(cloth.n[i], n) > -0.2 * math.sqrt(dot(n, n))]
        if keep: cloth.grid[key] = keep
        else: del cloth.grid[key]
    return cloth


class Layers(Field):
    """Varias superficies a la vez (piel y ropa): cuenta la que quede más cerca o por encima."""

    def __init__(self, *surfaces):
        self.all, self.cache = [s for s in surfaces if s.grid], {}

    def exact(self, p):
        return min((s.exact(p) for s in self.all), default=FAR)


def depth(points, surface, limit=0.012):
    """Lo más que se hunden esos puntos en una piel cerrada (0 si no la tocan). Descarta deprisa los lejanos."""
    if not surface.grid: return 0.0
    lo = [min(v[k] for v in surface.v) - limit for k in range(3)]
    hi = [max(v[k] for v in surface.v) + limit for k in range(3)]
    return max((-surface.exact(p) for p in points if all(lo[k] <= p[k] <= hi[k] for k in range(3))), default=0.0)


def base(side):
    """Giro de reposo de la primera falange, en grados: los huesos de la mano derecha nacen dados la vuelta respecto a los de la izquierda."""
    return (0, 180, 180) if side == "R" else (0, 0, 0)


class Hand:
    """Mano articulada: posición y giro de la muñeca más la flexión de cada falange."""

    def __init__(self, skin, side):
        self.s = side
        self.names = skin["bones"]
        self.rot = [matrix(q) for q in skin["rotations"]]
        self.pos = [tuple(p) for p in skin["positions"]]
        at = {n: i for i, n in enumerate(self.names)}
        self.at = at
        self.chains = {f: [at[f"cf_j_{f}0{k}_{side}"] for k in (1, 2, 3)] for f in FINGERS}
        self.part = ["palm"] * len(self.names)
        for i, n in enumerate(self.names):
            for f in (*FINGERS, "thumb"):
                if f in n:
                    self.part[i] = f
        self.local = [(j, apply(flip(self.rot[j]), sub(tuple(v), self.pos[j]))) for v, j in zip(skin["verts"], skin["joints"])]
        self.rel = {}
        for f, chain in self.chains.items():
            parent = 0
            for j in chain:
                self.rel[j] = (parent, apply(flip(self.rot[parent]), sub(self.pos[j], self.pos[parent])))
                parent = j
        self.fixed = {j: (mul(flip(self.rot[0]), self.rot[j]), apply(flip(self.rot[0]), sub(self.pos[j], self.pos[0])))
                      for j in range(len(self.names)) if j not in self.rel}
        self.tip = {}  # el último hueso (04) va pegado a la falange 03
        for f, chain in self.chains.items():
            e = at.get(f"cf_j_{f}04_{side}")
            if e is not None:
                self.fixed.pop(e, None)
                self.tip[e] = (chain[2], mul(flip(self.rot[chain[2]]), self.rot[e]),
                               apply(flip(self.rot[chain[2]]), sub(self.pos[e], self.pos[chain[2]])))
        self.root = mul(turn((0, 1, 0), base(side)[1]), turn((0, 0, 1), base(side)[2]))

    def twisted(self):
        """Dedos girados sobre su propio eje, con la yema hacia el dorso: retuercen los nudillos y desgarran los guantes."""
        return [f for f, chain in self.chains.items() if mul(flip(self.root), mul(flip(self.rot[0]), self.rot[chain[0]]))[2][2] < 0]

    def pose(self, pos, rot, curl, every=1):
        R, P = {0: rot}, {0: pos}
        for j, (r, p) in self.fixed.items():
            if j:
                R[j], P[j] = mul(rot, r), add(pos, apply(rot, p))
        for f, chain in self.chains.items():
            for j, k in zip(chain, curl[f]):
                parent, p = self.rel[j]
                P[j] = add(P[parent], apply(R[parent], p))
                bend = turn((0, 0, 1), k)
                R[j] = mul(R[parent], bend if parent else mul(self.root, bend))
        for e, (parent, r, p) in self.tip.items():
            R[e], P[e] = mul(R[parent], r), add(P[parent], apply(R[parent], p))
        return [(self.part[j], self.names[j], add(P[j], apply(R[j], v))) for j, v in self.local[::every]]


def measure(verts, surface):
    """Por zona: distancia mínima a la piel (negativa: la atraviesa). verts: lo que devuelve Hand.pose."""
    out = {}
    for part, _, p in verts:
        d = surface.exact(p)
        if d < out.get(part, 1.0):
            out[part] = d
    return out


def axes(hand, rot):
    """Direcciones de los dedos y de la palma (hacia donde mira) con la mano girada así."""
    knuckles = [hand.rel[hand.chains[f][0]][1] for f in FINGERS]
    along = unit(scale(add(knuckles[1], knuckles[2]), 0.5))
    side = sub(knuckles[0], knuckles[3])
    palm = unit(cross(along, side) if hand.s == "R" else cross(side, along))
    return apply(rot, along), apply(rot, palm)


def rest(hand, surface, touch, wrist, fingers, palm, rounds=700, seed=1, curl=(22, 38, 22), start=None):
    """Busca la pose más parecida a la pedida que apoya palma y dedos en la piel sin atravesarla.

    wrist, fingers y palm: posición de la muñeca, dirección de los dedos y hacia dónde mira la palma, en el mundo.
    surface: lo que no se puede atravesar. touch: la parte de esa piel en la que debe apoyarse.
    start: resultado anterior que solo hay que afinar.
    """
    rnd = random.Random(seed)
    f0, n0 = axes(hand, hand.rot[0])
    want_f = unit(fingers)
    want_n = unit(sub(palm, scale(want_f, dot(palm, want_f))))
    frame = lambda f, n: flip((f, n, cross(f, n)))
    n0 = unit(sub(n0, scale(f0, dot(n0, f0))))
    rot = mul(mul(frame(want_f, want_n), flip(frame(f0, n0))), hand.rot[0])
    state = start or (tuple(wrist), rot, {f: list(curl) for f in FINGERS})
    # Algunas mallas no dan ningún vértice a la última falange: la punta es el último tramo que tenga.
    ends = {f: max(n[-4:-2] for n in {hand.names[j] for j, _ in hand.local} if f in n) for f in FINGERS}

    def cost(st, every=2):
        verts = hand.pose(*st, every=every)
        low, inside, palm_d = {}, 0.0, []
        for part, name, p in verts:
            d = surface.distance(p)
            if d < -SOFT:
                inside += ((d + SOFT) * 1000) ** 2
            if part in ends and name[-4:-2] != ends[part]:
                continue
            if touch is not surface: d = touch.distance(p)
            if d < low.get(part, 1.0):
                low[part] = d
            if part == "palm":
                palm_d.append(d)
        palm_d.sort()
        gap = lambda d: (min(REACH, max(0.0, d)) * 1000) ** 2
        total = 6.0 * inside + 3.0 * gap(sum(palm_d[:8]) / 8) + 0.5 * gap(low["thumb"])
        for f in FINGERS:
            total += gap(low[f])
        now_f, now_n = axes(hand, st[1])
        total += 500 * (2 - dot(now_f, want_f) - dot(now_n, want_n)) + 0.12 * (1000 * math.dist(st[0], wrist)) ** 2
        for a, b in zip(FINGERS, FINGERS[1:]):
            total += 0.1 * sum((x - y) ** 2 for x, y in zip(st[2][a], st[2][b]))
        for f in FINGERS:
            total += 0.03 * sum((x - y) ** 2 for x, y in zip(st[2][f], curl))
        return total

    best, first = cost(state), 0.25 if start else 1.0
    for i in range(rounds):
        if i == rounds * 3 // 4: best = cost(state, 1)  # el remate, con todos los puntos de la mano
        size = first * max(0.08, 1 - i / rounds)
        pos, rot, bend = state[0], state[1], {f: list(v) for f, v in state[2].items()}
        kind = rnd.random()
        if kind < 0.35:
            pos = add(pos, tuple(rnd.gauss(0, 0.008 * size) for _ in range(3)))
        elif kind < 0.65:
            rot = mul(turn([rnd.gauss(0, 1) for _ in range(3)], rnd.gauss(0, 9 * size)), rot)
        else:
            some = FINGERS if kind < 0.75 else (rnd.choice(FINGERS),)
            delta = [rnd.gauss(0, 12 * size) for _ in range(3)]
            for f in some:
                bend[f] = [max(-5.0, min(80.0, a + b)) for a, b in zip(bend[f], delta)]
        trial = (pos, rot, bend)
        c = cost(trial, 1 if i >= rounds * 3 // 4 else 2)
        if c < best:
            state, best = trial, c
    return state


# Mejilla en la mano izquierda, en ejes de la cabeza (X a su derecha, Y arriba, Z al frente); la derecha es el espejo.
CHEEK = {"wrist": (-0.055, -0.018, 0.080), "fingers": (-0.364, 0.686, -0.63), "palm": (0.912, 0.126, -0.39)}


def cheek(head_rot, chin, side):
    """Gesto de partida en el mundo para apoyar la mejilla en esa mano."""
    m = -1 if side == "R" else 1
    out = {k: apply(head_rot, (v[0] * m, v[1], v[2])) for k, v in CHEEK.items()}
    out["wrist"] = add(chin, out["wrist"])
    return out


def verdict(gaps, soft=0.004):
    """Frase para una mano que debería apoyarse, o None si está bien o ni se acerca. gaps en metros."""
    part = min(gaps, key=gaps.get)
    if gaps[part] < -soft:
        return f"{part} se hunde {-gaps[part] * 100:.1f} cm"
    fingers = [gaps[f] for f in FINGERS]
    if 0.003 < min(gaps.values()) < 0.03 or (min(gaps.values()) <= 0.003 and gaps["palm"] > 0.01 and min(fingers) > 0.003):
        return f"casi toca pero no se apoya: palma a {gaps['palm'] * 100:.1f} cm, dedos a {min(fingers) * 100:.1f} cm"
    return None


INNER = ("cf_j_kokan", "cf_j_ana", "cf_j_tang")  # pliegues interiores: su cara «de fuera» engaña al signo


def part_of(bone):
    """Parte del cuerpo, con los nombres de check_scene, a la que pertenece la piel de un hueso."""
    if bone.startswith(INNER): return None
    side = {"L": "left_", "R": "right_"}.get(bone[-1], "") if bone[-2:-1] == "_" else ""
    kinds = {"arm00": "upper_arm", "forearm": "forearm", "hand": "hand", "thigh": "thigh", "leg0": "shin", "foot": "foot", "toes": "foot"}
    for f in (*FINGERS, "thumb"): kinds[f] = "hand"
    for key, kind in kinds.items():
        if key in bone: return side + kind
    return "head" if bone in ("cf_j_head", "cf_j_neck") else "torso"


class Body:
    """Piel de todo un cuerpo repartida por partes."""

    def __init__(self, skin):
        self.skin = skin
        self.bone_part = {b: part_of(b) for b in skin["bones"]}
        self.points = {}
        for v, j in zip(skin["verts"], skin["joints"]):
            self.points.setdefault(self.bone_part[skin["bones"][j]], []).append(tuple(v))
        self.made = {}

    def without(self, *parts):
        """Superficie de todo menos esas partes."""
        if parts not in self.made:
            self.made[parts] = Surface(self.skin, only={b for b, p in self.bone_part.items() if p and p not in parts})
        return self.made[parts]

    def seat(self, cell=0.04):
        """Puntos más bajos de nalgas y muslos, uno por casilla vista desde arriba."""
        low = {}
        for v, j in zip(self.skin["verts"], self.skin["joints"]):
            b = self.skin["bones"][j]
            if "siri" in b or "thigh00" in b:
                key = (round(v[0] / cell), round(v[2] / cell))
                if key not in low or v[1] < low[key][1]: low[key] = tuple(v)
        return list(low.values())


ARM = ("hand", "forearm", "upper_arm")


def overlap(a, part_a, b, part_b):
    """Metros que se hunde una parte en la otra. a y b son Body; el mismo objeto para un cuerpo consigo mismo."""
    if a is b:
        side, _, kind = part_a.partition("_")
        limb = [f"{side}_{k}" for k in (ARM if kind in ARM else ("thigh", "shin", "foot"))]
        return depth(a.points.get(part_a, []), a.without(*limb))
    return max(depth(a.points.get(part_a, []), b.without()), depth(b.points.get(part_b, []), a.without()))
