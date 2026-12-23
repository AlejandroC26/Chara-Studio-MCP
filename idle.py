"""Movimiento de alguien que está quieto pero vivo. Cada componente usa huesos propios y pocas claves, para poder retocarlo."""
import math
import random

# respiración (segundos por ciclo, amplitud), balanceo, cabeza, mirada, parpadeos por minuto
MOODS = {
    "calm": (4.0, 1.0, 1.0, 1.0, 1.0, 15), "happy": (3.4, 1.0, 1.3, 1.5, 1.1, 17), "nervous": (2.3, .8, .8, 1.2, 1.9, 28),
    "tired": (4.8, 1.4, 1.1, .7, .5, 10), "sad": (4.6, 1.1, .6, .6, .6, 11), "angry": (2.8, 1.3, .5, .6, .6, 9),
    "shy": (3.4, .9, .9, 1.1, 1.6, 22), "asleep": (5.0, 1.5, 0, 0, 0, 0),
}


def segment(p: list, a: list, b: list) -> float:
    """Distancia de un punto a un segmento."""
    d = [y - x for x, y in zip(a, b)]
    u = max(0, min(1, sum((q - x) * e for q, x, e in zip(p, a, d)) / (sum(e * e for e in d) or 1)))
    return math.dist(p, [x + e * u for x, e in zip(a, d)])


def resting(bones: dict, side: str) -> str | None:
    """Hueso propio en el que ya se apoya la mano, o None si está en el aire o cuelga."""
    o = "R" if side == "L" else "L"
    hand, hips, chest, head = bones[f"cf_j_hand_{side}"], bones["cf_j_hips"], bones["cf_j_spine03"], bones["cf_j_head"]
    if math.dist(hand, [head[0], head[1] + .06, head[2]]) < .16: return "cf_j_head"
    if segment(hand, bones[f"cf_j_forearm01_{o}"], bones[f"cf_j_hand_{o}"]) < .09: return "cf_j_spine03"
    elbow = bones[f"cf_j_forearm01_{side}"]
    if hand[1] < hips[1] and elbow[1] - hand[1] > .85 * math.dist(elbow, hand): return None  # brazo colgando
    if segment(hand, hips, chest) < .22:
        return "cf_j_waist01" if math.dist(hand, hips) < math.dist(hand, chest) else "cf_j_spine03"
    for s in "LR":
        knee = bones[f"cf_j_leg01_{s}"]
        # De pie, una mano junto al muslo suele colgar; sentado, descansa.
        if hips[1] - knee[1] < .25 and segment(hand, hips, knee) < .16: return f"cf_j_thigh00_{s}"
    return None


def spread(rng: random.Random, duration: float, count: int, jitter: float = .3) -> list[float]:
    """Instantes repartidos por el ciclo, sin ritmo exacto."""
    gap, start = duration / count, rng.uniform(0, duration)
    return sorted((start + (i + rng.uniform(-jitter, jitter)) * gap) % duration for i in range(count))


def value_at(keys: list[tuple], time: float, duration: float) -> list[float]:
    """Valor de una pista cíclica con curvas suaves."""
    after = next((i for i, k in enumerate(keys) if k[0] > time), 0)
    (t0, a), (t1, b) = keys[after - 1], keys[after]
    span = (t1 - t0) % duration or duration
    u = ((time - t0) % duration) / span
    return [x + (y - x) * (3 * u * u - 2 * u**3) for x, y in zip(a, b)]


def holds(times: list[float], values: list, move: float, duration: float) -> list[tuple]:
    """Va a cada valor en move segundos y se queda hasta el siguiente instante."""
    out = []
    for i, t in enumerate(times):
        gap = (t - times[i - 1]) % duration or duration
        out += [((t - min(move, gap * .6)) % duration, values[i - 1]), (t, values[i])]
    return tidy(out)


def tidy(keys: list[tuple]) -> list[tuple]:
    out = []
    for t, v in sorted((round(t, 3), v) for t, v in keys):
        if not out or t - out[-1][0] > .015: out.append((t, v))
    return out


def generate(state: dict, mood: str, duration: float, intensity: float, rng: random.Random, busy: set[str], standing: bool) -> dict:
    """Pistas {nombre: [(tiempo, desplazamiento)]}. busy: manos con contacto."""
    period, breath, sway, head, gaze, blinks = MOODS[mood]
    breath, sway, head, gaze = (x * intensity for x in (breath, sway, head, gaze))
    out: dict[str, list] = {}
    cycles = max(1, round(duration / period))
    size, start = duration / cycles, rng.uniform(0, duration)
    power = [breath * rng.uniform(.88, 1.12) for _ in range(cycles)]

    def breathe(peak: list[float], lag: float) -> list[tuple]:
        keys = []
        for c, p in enumerate(power):
            t = start + c * size + lag
            keys += [(t % duration, [0, 0, 0]), ((t + size * .4) % duration, [x * p for x in peak]), ((t + size * .9) % duration, [0, 0, 0])]
        return tidy(keys)
    # El pecho empuja, los hombros suben un poco después y el cuello compensa para no cabecear.
    out["cf_j_spine02"] = breathe([-2.3, 0, 0], 0)
    out["cf_j_neck"] = breathe([1.8, 0, 0], .08)
    out["cf_j_shoulder_L"], out["cf_j_shoulder_R"] = breathe([0, 0, -3], .12), breathe([0, 0, 3], .12)

    if sway:
        count = max(2, 2 * round(duration / 5.5))  # par: alterna de lado y cierra
        times = spread(rng, duration, count, .15)
        sides = [(1 if i % 2 else -1) * rng.uniform(.7, 1.1) * sway for i in range(count)]
        out["cf_j_spine01"] = [(t, [.4 * abs(s), .9 * s, -.7 * s]) for t, s in zip(times, sides)]
        if standing:
            out["body"] = [((t - .15) % duration, [.011 * s, -.002 * abs(s), .002 * s]) for t, s in zip(times, sides)]
            out["body"].sort()
    turns = None
    if head:
        times = spread(rng, duration, max(2, round(duration / 2.1)))
        values = [[rng.uniform(-1.6, 2.2) * head, rng.uniform(-3.2, 3.2) * head, rng.uniform(-1.6, 1.6) * head] for _ in times]
        turns = out["cf_j_head"] = holds(times, values, .75, duration)
    if gaze and state["eyes_look"] == 4:
        reach = math.dist(state["eyes_target"], [0, 0, 0])
        times = spread(rng, duration, max(3, round(duration / 1.3 * min(1.4, .6 + .4 * gaze))), .38)
        far = reach * math.tan(math.radians(2.6)) * gaze
        # Casi la mitad de las veces la mirada vuelve a lo que estaba viendo.
        jumps = [[0, 0, 0] if rng.random() < .45 else [rng.uniform(-far, far), rng.uniform(-far, far) * .5, 0] for _ in times]
        eyes = holds(times, jumps, .06, duration)
        if turns:
            # El objetivo cuelga de la cabeza: se corrige su giro para no perder a quien mira.
            both = sorted({t for t, _ in eyes} | {t for t, _ in turns})
            fixed = []
            for t in both:
                e, h = value_at(eyes, t, duration), value_at(turns, t, duration)
                fixed.append((t, [e[0] - reach * math.tan(math.radians(h[1])), e[1] + reach * math.tan(math.radians(h[0])), 0]))
            eyes = tidy(fixed)
        out["eyes"] = eyes
    opened = state["face"]["eyes_open"]
    if blinks and opened > .3:
        times, keys = spread(rng, duration, max(1, round(duration * blinks / 60)), .36), []
        for t in times:
            keys += [(t % duration, 0), ((t + .07) % duration, -opened), ((t + .11) % duration, -opened), ((t + .25) % duration, 0)]
        out["eyes_open"] = tidy([(t, [v]) for t, v in keys])
    for side in "LR":
        if f"{'left' if side == 'L' else 'right'}_hand" in busy or f"cf_j_index01_{side}" not in state["raw_fk"] or not head:
            continue
        when, amount = rng.uniform(0, duration), rng.uniform(3, 6) * intensity
        for i, f in enumerate(rng.sample(("index", "middle", "ring"), 2)):
            t = when + i * .12
            out[f"cf_j_{f}01_{side}"] = tidy([(t % duration, [0, 0, 0]), ((t + .5) % duration, [0, 0, amount]), ((t + 1.4) % duration, [0, 0, 0])])
    return out
