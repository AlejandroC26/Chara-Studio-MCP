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
