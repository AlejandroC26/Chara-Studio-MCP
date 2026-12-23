"""Gestos, habla y cálculo de brazos. Los puntos van en metros en los ejes del personaje: +x su derecha, +y arriba, +z al frente."""
import math
import re

from animation import multiply


# --- vectores y giros ---
def add(a, b, k=1.0): return [x + y * k for x, y in zip(a, b)]
def sub(a, b): return [x - y for x, y in zip(a, b)]
def dot(a, b): return sum(x * y for x, y in zip(a, b))
def cross(a, b): return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]
def lerp(a, b, u): return [x + (y - x) * u for x, y in zip(a, b)]
def inverse(q): return (-q[0], -q[1], -q[2], q[3])
def smooth(u): return 3 * u * u - 2 * u**3


def unit(v):
    n = math.hypot(*v)
    return [x / n for x in v] if n > 1e-9 else list(v)


def turn(q, v):
    t = [2 * x for x in cross(q[:3], v)]
    return [a + q[3] * b + c for a, b, c in zip(v, t, cross(q[:3], t))]


def spin(axis, degrees):
    s = math.sin(math.radians(degrees) / 2)
    return (*[x * s for x in unit(axis)], math.cos(math.radians(degrees) / 2))


def slerp(a, b, u):
    d = sum(x * y for x, y in zip(a, b))
    if d < 0: b, d = [-x for x in b], -d
    if d > .9995: return tuple(unit(lerp(a, b, u)))
    w = math.acos(d)
    return tuple((x * math.sin((1 - u) * w) + y * math.sin(u * w)) / math.sin(w) for x, y in zip(a, b))


def frame(fingers, palm):
    """Giro que lleva z a los dedos e y a la palma."""
    z = unit(fingers); y = unit(add(palm, z, -dot(palm, z))); x = cross(y, z)
    m = ((x[0], y[0], z[0]), (x[1], y[1], z[1]), (x[2], y[2], z[2]))
    tr = m[0][0] + m[1][1] + m[2][2]
    if tr > 0:
        s = 2 * math.sqrt(tr + 1)
        return ((m[2][1] - m[1][2]) / s, (m[0][2] - m[2][0]) / s, (m[1][0] - m[0][1]) / s, s / 4)
    i = max(range(3), key=lambda k: m[k][k]); j, k = (i + 1) % 3, (i + 2) % 3
    s = 2 * math.sqrt(max(1e-12, 1 + m[i][i] - m[j][j] - m[k][k]))
    q = [0.0] * 4
    q[i], q[j], q[k], q[3] = s / 4, (m[j][i] + m[i][j]) / s, (m[k][i] + m[i][k]) / s, (m[k][j] - m[j][k]) / s
    return tuple(q)


# --- brazo ---
def arm(full: dict, side: str) -> dict:
    """Brazo tal como está en ese instante."""
    s, ik = side[0].upper(), full["ik"]
    shoulder, elbow, (wrist, rot) = ik[f"cf_j_arm00_{s}"][0], ik[f"cf_j_forearm01_{s}"][0], ik[f"cf_j_hand_{s}"]
    return {"shoulder": shoulder, "elbow": elbow, "wrist": wrist, "rot": rot, "fingers": full["hands"][side][0], "palm": full["hands"][side][1],
            "upper": math.dist(shoulder, elbow), "lower": math.dist(elbow, wrist), "x": 1 if side == "right" else -1}


def hinge(a: dict, wrist, hint) -> tuple[list, list, float]:
    """Muñeca al alcance, codo hacia hint y cuánto faltó para llegar."""
    way, reach = sub(wrist, a["shoulder"]), a["upper"] + a["lower"]
    # Un brazo que ya colgaba más estirado conserva su largo: recortarlo daría un tirón al empezar.
    top = max(reach * .985, min(reach * .9998, math.dist(a["shoulder"], a["wrist"])) if "wrist" in a else 0)
    full = math.hypot(*way); d = min(max(full, abs(a["upper"] - a["lower"]) + .01), top)
    way = unit(way)
    along = (a["upper"]**2 - a["lower"]**2 + d * d) / (2 * d)
    out = math.sqrt(max(0, a["upper"]**2 - along**2))
    pole = sub(hint, a["shoulder"]); pole = unit(add(pole, way, -dot(pole, way)))
    return add(a["shoulder"], way, d), add(add(a["shoulder"], way, along), pole, out), max(0, full - top)


def move_arm(keys: list, times: list[float], fulls: list[dict], side: str) -> tuple[dict, float]:
    """keys: [(tiempo, función(brazo, cuerpo) -> {wrist, fingers, palm} o None para la postura que ya tenía)].
    Devuelve las pistas de muñeca, giro y codo, y cuánto faltó para llegar."""
    out, miss = {"wrist": [], "rot": [], "elbow": []}, 0.0

    def place(goal, a, full):
        p = goal and goal(a, full)
        if not p: return a["wrist"], a["rot"], a["elbow"]
        rot = multiply(multiply(frame(p["fingers"], p["palm"]), inverse(frame(a["fingers"], a["palm"]))), a["rot"])
        rot = slerp(a["rot"], rot, p.get("twist", 1))
        elbow = hinge(a, p["wrist"], add(a["shoulder"], [.5 * a["x"], -1, -.3]))[1]
        return p["wrist"], rot, elbow
    for t, full in zip(times, fulls):
        a = arm(full, side)
        i = max(0, min(len(keys) - 2, sum(k[0] <= t for k in keys) - 1))
        (t0, g0), (t1, g1) = keys[i][:2], keys[i + 1][:2]
        u = smooth(max(0, min(1, (t - t0) / (t1 - t0))))
        if g0 is None and (u == 0 or g1 is None) or g1 is None and u == 1:
            wrist, rot, elbow = a["wrist"], a["rot"], a["elbow"]
        else:
            (w0, r0, e0), (w1, r1, e1) = place(g0, a, full), place(g1, a, full)
            # La muñeca no va en línea recta: describe un arco hacia fuera, y la mano gira un poco después.
            bow = math.sin(math.pi * u) * math.dist(w0, w1) * .12
            goal = add(add(lerp(w0, w1, u), [a["x"], 0, .6], bow * .7), [0, 1, 0], bow * .3)
            wrist, elbow, off = hinge(a, goal, lerp(e0, e1, u))
            rot, miss = slerp(r0, r1, u ** 1.25), max(miss, off)
        out["wrist"].append((t, wrist)); out["rot"].append((t, rot)); out["elbow"].append((t, elbow))
    return out, miss


# --- biblioteca ---
# Cuerpo: {hueso: [(fracción del gesto, giro)]}. x inclina hacia delante, y gira, z ladea. El cuello arranca antes que la cabeza.
def beats(axis: int, start: float, end: float, swings: list[float]) -> list[tuple]:
    step = (end - start) / (len(swings) + 1)
    return [(start, [0, 0, 0])] + [(start + step * (i + 1), [v if k == axis else 0 for k in range(3)]) for i, v in enumerate(swings)] + [(end, [0, 0, 0])]


def pulse(peak: list[float], a=0.0, b=.35, c=.65, d=1.0) -> list[tuple]:
    return [(a, [0, 0, 0]), (b, peak), (c, peak), (d, [0, 0, 0])]


SHRUG = {"cf_j_shoulder_L": pulse([0, 0, -13], .05, .35, .6), "cf_j_shoulder_R": pulse([0, 0, 13], .05, .35, .6)}
BODY = {
    "nod": (1.5, {"cf_j_neck": beats(0, 0, .92, [6, -1, 4, -.5]), "cf_j_head": beats(0, .04, 1, [9, -2, 6, -1])}),
    "shake": (1.7, {"cf_j_neck": beats(1, 0, .94, [-6, 7, -5]), "cf_j_head": beats(1, .04, 1, [-11, 12, -8, 2])}),
    "tilt": (2.4, {"cf_j_neck": pulse([0, 0, 5], 0, .28, .72), "cf_j_head": pulse([1, 2, 9], .04, .34, .7)}),
    "shrug": (1.8, SHRUG | {"cf_j_spine02": pulse([-2, 0, 0], 0, .35, .6), "cf_j_head": pulse([-2, 0, 7], .08, .4, .62)}),
    "bow": (2.8, {"cf_j_spine01": pulse([15, 0, 0], .02, .4, .58), "cf_j_spine02": pulse([10, 0, 0], .05, .42, .6), "cf_j_neck": pulse([7, 0, 0], .08, .45, .62)}),
    "laugh": (2.2, {"cf_j_spine02": beats(0, 0, 1, [4, 1.5, 4.5, 1.5, 4, 1, 2]), "cf_j_neck": beats(0, .03, .97, [-5, -3, -5, -3, -3]),
                    "cf_j_shoulder_L": beats(2, .02, .95, [-5, -1.5, -5, -1.5, -4]), "cf_j_shoulder_R": beats(2, .02, .95, [5, 1.5, 5, 1.5, 4])}),
    "sigh": (3.0, {"cf_j_spine02": [(0, [0, 0, 0]), (.35, [-5, 0, 0]), (.68, [3, 0, 0]), (1, [0, 0, 0])], "cf_j_head": [(.05, [0, 0, 0]), (.38, [-4, 0, 0]), (.7, [7, 0, 0]), (1, [0, 0, 0])],
                   "cf_j_shoulder_L": [(.03, [0, 0, 0]), (.37, [0, 0, -7]), (.66, [0, 0, 3]), (1, [0, 0, 0])], "cf_j_shoulder_R": [(.03, [0, 0, 0]), (.37, [0, 0, 7]), (.66, [0, 0, -3]), (1, [0, 0, 0])]}),
    "look_away": (2.6, {"cf_j_neck": pulse([2, 10, 0], .06, .3, .72), "cf_j_head": pulse([3, 14, 3], .08, .34, .7)}),
}


def point_at(goal):
    def f(a, full):
        way = unit(sub(goal, a["shoulder"]))
        return {"wrist": add(a["shoulder"], way, (a["upper"] + a["lower"]) * .88), "fingers": way, "palm": [-.45 * a["x"], -1, 0]}
    return f


def wave_at(lean):
    def f(a, full):
        r, x = a["upper"] + a["lower"], a["x"]
        base = add(a["shoulder"], [x * .30 * r, (.06 + .36 * a.get("lift", 1)) * r, .42 * r])
        return {"wrist": add(base, [x * lean * .05, -abs(lean) * .01, 0]), "fingers": [x * (.12 + lean * .38), 1, .05], "palm": [-.15 * x, 0, 1]}
    return f


def chin(a, full):
    at, fwd, up = full["head"]
    fingers = unit(add(add([-.55 * a["x"], 0, 0], up, .8), fwd, -.15))
    tip = add(add(at, fwd, .085), up, -.005)  # los nudillos quedan justo bajo la barbilla
    return {"wrist": add(add(tip, fingers, -.085), fwd, .035), "fingers": fingers, "palm": [-f for f in fwd]}


def open_hand(lift):
    def f(a, full):
        r, x = a["upper"] + a["lower"], a["x"]
        return {"wrist": add(a["shoulder"], [x * (.22 + .10 * lift) * r, (-.44 + .12 * lift) * r, (.64 + .05 * lift) * r]),
                "fingers": [-.25 * x + .3 * x * lift, .15 + .2 * lift, 1], "palm": [-.55 * x, .8, 0]}
    return f


def loosen(a, full):  # encogerse de hombros: codos junto al cuerpo y manos abiertas a los lados
    r, x = a["upper"] + a["lower"], a["x"]
    return {"wrist": add(a["shoulder"], [x * .40 * r, -.50 * r, .44 * r]), "fingers": [.75 * x, .1, .65], "palm": [.1 * x, 1, .25], "twist": .85}


LEAD = {"right": {"cf_j_shoulder_R": pulse([0, 0, 6], 0, .25, .75, .97), "cf_j_spine01": pulse([0, -2.5, 1], 0, .28, .74)},
        "left": {"cf_j_shoulder_L": pulse([0, 0, -6], 0, .25, .75, .97), "cf_j_spine01": pulse([0, 2.5, -1], 0, .28, .74)}}
# Brazo: duración, claves (fracción, postura), forma de la mano (fracción de entrada y de salida)
ARMS = {
    "wave": (2.8, [(0, None), (.24, wave_at(-.3)), (.36, wave_at(1)), (.47, wave_at(-.8)), (.58, wave_at(1)), (.69, wave_at(-.3)), (1, None)], "open"),
    "think": (4.0, [(0, None), (.22, chin), (.8, chin), (1, None)], "relaxed"),
    "explain": (3.2, [(0, None), (.2, open_hand(0)), (.34, open_hand(1)), (.5, open_hand(.1)), (.64, open_hand(.9)), (.78, open_hand(.3)), (1, None)], "open"),
}
NAMES = ("nod", "shake", "tilt", "shrug", "bow", "laugh", "sigh", "look_away", "wave", "think", "explain", "point", "touch", "drink")


# --- habla ---
VOWELS = {"a": .85, "á": .9, "e": .6, "é": .65, "o": .65, "ó": .7, "i": .38, "í": .42, "u": .32, "ú": .36, "ü": .3, "y": .35}


def speech(text: str, rate: float) -> tuple[list[tuple], list[float]]:
    """Apertura de boca desde 0 s y momentos de énfasis. rate: sílabas por segundo."""
    keys, stress, t = [(0.0, 0.0)], [], .05
    for piece in re.findall(r"[^\W\d_]+|\d+|[.!?…]+|[,;:—–]", text.lower()):
        if not piece[0].isalnum():
            keys += [(t, 0), (t + (.42 if piece[0] in ".!?…" else .22), 0)]; t = keys[-1][0]
            continue
        groups = re.findall(r"([^aeiouáéíóúüy]*)([aeiouáéíóúüy]+)", piece) or [("", "e")] * max(1, len(piece))
        if len(groups) > 1 or len(piece) > 4: stress.append(t + (len(groups) - 1.5) / rate)
        for before, vowel in groups:
            span = (1 + .25 * (len(vowel) > 1)) / rate
            shut = 0 if any(c in before for c in "mbpv") else .14 if before else .3
            keys += [(t, shut), (t + span * .5, max(VOWELS[c] for c in vowel))]; t += span
        keys.append((t, .12))
    keys.append((t + .08, 0))
    clean = []
    for time, v in keys:
        if not clean or time > clean[-1][0] + .02: clean.append((time, v))
        elif clean: clean[-1] = (clean[-1][0], min(clean[-1][1], v))
    return clean, stress


def envelope(samples, rate: int, step: float = 1 / 30) -> tuple[list[tuple], list[float]]:
    """Apertura de boca a partir del volumen de la voz."""
    n = max(1, int(rate * step))
    rms = [math.sqrt(sum(x * x for x in samples[i:i + n]) / len(samples[i:i + n])) for i in range(0, len(samples), n)]
    loud = sorted(rms)[int(len(rms) * .95)] or 1
    floor, out, last = loud * .06, [], 0.0
    for i, r in enumerate(rms):
        goal = 0 if r < floor else min(1, r / loud) ** .6 * .85
        last += (goal - last) * (.75 if goal > last else .5)  # abre rápido, cierra algo más lento
        out.append((i * step, last if last > .03 else 0.0))
    stress = [i * step for i in range(3, len(rms) - 3) if rms[i] == max(rms[max(0, i - 12):i + 13]) and rms[i] > loud * .7]
    return out + [(len(rms) * step, 0.0)], stress


def value_at(keys: list[tuple], t: float):
    """Valor con curvas suaves; constante fuera de las claves."""
    if t <= keys[0][0]: return keys[0][1]
    if t >= keys[-1][0]: return keys[-1][1]
    i = sum(k[0] <= t for k in keys) - 1
    (t0, a), (t1, b) = keys[i], keys[i + 1]
    u = smooth((t - t0) / (t1 - t0))
    return lerp(a, b, u) if isinstance(a, (list, tuple)) else a + (b - a) * u
