"""Física de pelo, ropa y accesorios con KKPE: comportamientos y viento con ráfagas que cierran en bucle."""
import math
import random

# Valores absolutos de DynamicBone. El pelo de fábrica: damping .2, elasticity .2, stiffness .1, inertia .7.
# elasticity: cuánto tira hacia su forma; stiffness: cuánto la conserva; inertia: cuánto sigue al cuerpo sin balancearse.
FEELS = {
    "floaty": dict(damping=.12, elasticity=.04, stiffness=.03, inertia=.3),  # ligero: se queda flotando y tarda en volver
    "soft": dict(damping=.2, elasticity=.09, stiffness=.06, inertia=.5),
    "wet": dict(damping=.45, elasticity=.05, stiffness=.03, inertia=.75, gravity=(0, -.003, 0)),  # pesa y cae pegado
    "stiff": dict(damping=.3, elasticity=.45, stiffness=.6, inertia=.9),  # apenas se despeina
    "frozen": dict(weight=0),  # sin física: la forma original del peinado o la prenda
}
FULL = .008  # fuerza por cuadro con strength=1: unos 25 cm en una melena de 55
KINDS = {"hair": 1.0, "clothes": .8, "accessory": .25, "item": 1.0}  # un pendiente corto gira entero con muy poco


# Colisionadores que ya trae cada cuerpo pero que ningún mechón usa de fábrica (los pone el plugin KK_Colliders).
OWN = {"hair": ("arm02", "forearm02", "hand"), "accessory": ("arm02", "forearm02", "hand"), "clothes": ("thigh01", "thigh02"), "item": ()}
# De otro personaje: tronco, cabeza, brazos y muslos.
OTHERS = ("spine", "bust", "shoulder", "arm", "hand", "head", "neck", "berry", "waist", "siri", "thigh")


def reachable(strand: dict, own: dict, others: dict[int, dict], id: int, touch: set[str]) -> list[str]:
    """Colisionadores con los que podría chocar un mechón y que aún no tiene."""
    out = []
    if strand["kind"] in OWN and ("self" in touch):
        out += [f"{id}|{p}" for p, c in own.items() if c["name"].startswith("KK_Colliders_") and any(c["name"].split("_s_")[-1].startswith(b) for b in OWN[strand["kind"]])]
    if "floor" in touch and strand["kind"] != "accessory":
        out += [f"{id}|{p}" for p, c in own.items() if c["name"] == "KK_Colliders_cf_j_root"]
    if "others" in touch:
        for other, cols in others.items():
            for p, c in cols.items():
                size = c["scale"] * max(c["radius"], c["height"] / 2)
                if c["active"] and not c["inside"] and size < 1 and any(b in c["name"] for b in OTHERS) \
                        and math.dist(c["world"], strand["root"]) < strand["length"] + size + .05:
                    out.append(f"{other}|{p}")
    return out


def sunk(points: list) -> float:
    """Centímetros que se hunde un mechón: la suma de sus puntos bajo la piel o la ropa, sin contar la raíz ni roces de 2 mm.

    La ropa solo cuenta pegada al cuerpo (4 cm): el borde de una tela suelta tiene la cara de dentro a la vista y daría falsos hundimientos.
    """
    def depth(skin, cloth):
        inside = skin if skin and skin > 0 else 0
        return max(inside, cloth) if cloth and 0 < cloth < .04 and skin is not None and skin > -.04 else inside
    return sum(max(0, depth(skin, cloth) * 100 - .2) for _, skin, cloth in points[1:])


def direction(way: str, yaw: float) -> tuple[float, float, float]:
    """Hacia dónde sopla, visto en la imagen, en ejes del mundo. yaw: giro de la cámara."""
    a = math.radians(yaw)
    right, away = (math.cos(a), 0, -math.sin(a)), (math.sin(a), 0, math.cos(a))
    return {"right": right, "left": tuple(-v for v in right), "away": away, "toward": tuple(-v for v in away), "up": (0.0, 1.0, 0.0)}[way]


def force(strand: dict, way, strength: float) -> list[float]:
    return [v * strength * FULL * KINDS[strand["kind"]] for v in way]


def gusts(strand: dict, way, strength: float, gust: float, duration: float, seed: int, step: float = .25) -> list[tuple]:
    """Claves de fuerza en bucle exacto. Las ráfagas son comunes a la escena y llegan antes a quien está a barlovento."""
    rng = random.Random(seed)
    base = max(1, round(duration / 3.2))
    waves = [(base, .55, rng.random()), (base * 2 + 1, .3, rng.random()), (base * 3 + 1, .15, rng.random())]
    late = sum(p * v for p, v in zip(strand["tip"], way)) / 2.5  # la ráfaga cruza la escena a 2,5 m/s
    own = random.Random(f"{seed}{strand['path']}").random() * .15  # cada mechón, un poco a su aire
    n = max(4, round(duration / step))
    keys = []
    for i in range(n + 1):
        t = i % n / n * duration
        wave = sum(a * math.sin(2 * math.pi * (k * (t - late - own) / duration + ph)) for k, a, ph in waves)
        keys.append((round(i / n * duration, 4), force(strand, way, strength * max(0, 1 + gust * wave))))
    return keys
