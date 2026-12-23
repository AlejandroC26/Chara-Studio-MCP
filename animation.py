"""Pistas de Timeline: construye el XML que el plugin Timeline sabe leer."""
import math
from xml.sax.saxutils import quoteattr

ALIAS = "mcp:"  # marca las pistas del MCP para no tocar nunca las del usuario
SMOOTH = ((0, 0, 0, 0), (1, 1, 0, 0))  # tiempo, valor, tangente de entrada y de salida
LINEAR = ((0, 0, 0, 1), (1, 1, 1, 0))
STEP = ((0, 0, 0, 0), (1, 0, 0, 0))
# Cómo se llega de una clave a la siguiente. overshoot se pasa un poco y vuelve (rebote leve); anticipate toma impulso.
EASES = {
    "smooth": SMOOTH, "linear": LINEAR, "step": STEP,
    "ease_in": ((0, 0, 0, 0), (1, 1, 2, 0)), "ease_out": ((0, 0, 0, 2), (1, 1, 0, 0)),
    "overshoot": ((0, 0, 0, 0), (.65, 1.06, 0, 0), (1, 1, 0, 0)),
    "anticipate": ((0, 0, 0, 0), (.25, -.06, 0, 0), (1, 1, 0, 0)),
}


def quaternion(euler) -> tuple[float, float, float, float]:
    """Unity gira en orden Z, X, Y."""
    (sx, cx), (sy, cy), (sz, cz) = ((math.sin(math.radians(a) / 2), math.cos(math.radians(a) / 2)) for a in euler)
    return (cy * sx * cz + sy * cx * sz, sy * cx * cz - cy * sx * sz,
            cy * cx * sz - sy * sx * cz, cy * cx * cz + sy * sx * sz)


def multiply(a, b) -> tuple[float, float, float, float]:
    (ax, ay, az, aw), (bx, by, bz, bw) = a, b
    return (aw * bx + ax * bw + ay * bz - az * by, aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw, aw * bw - ax * bx - ay * by - az * bz)


def flow(keys: list[tuple], loop: bool, step: float = .1) -> list[tuple]:
    """Pasa por todas las claves sin detenerse en ninguna (Catmull-Rom). keys: [(tiempo, vector)]."""
    n, span = len(keys), keys[-1][0] - keys[0][0]

    def key(i):
        if 0 <= i < n: return keys[i]
        if loop: return (keys[i % (n - 1)][0] + (span if i >= n else -span), keys[i % (n - 1)][1])
        return keys[0] if i < 0 else keys[-1]
    out = []
    for i in range(n - 1):
        (t0, a), (t1, b), (t2, c), (t3, d) = (key(i + j) for j in (-1, 0, 1, 2))
        dt, count = t2 - t1, max(1, round((t2 - t1) / step))
        for s in range(count):
            u = s / count
            h = (2 * u**3 - 3 * u**2 + 1, u**3 - 2 * u**2 + u, 3 * u**2 - 2 * u**3, u**3 - u**2)
            out.append((t1 + u * dt, [h[0] * q + h[1] * dt * (r - p) / ((t2 - t0) or 1) + h[2] * r + h[3] * dt * (s_ - q) / ((t3 - t1) or 1)
                                      for p, q, r, s_ in zip(a, b, c, d)]))
    return out + [keys[-1]]


def wrap(keys: list[tuple], duration: float) -> tuple[list[tuple], list]:
    """Cierra un ciclo cuyas claves no caen en 0: parte la curva suave que cruza la costura en dos mitades exactas.
    Devuelve las claves, con una en 0 y otra en duration, y la curva de cada una."""
    (tl, a), (tf, b) = keys[-1], keys[0]
    if tf < 1e-4:
        return keys + [(duration, b)], [SMOOTH] * (len(keys) + 1)
    span = tf + duration - tl
    u = (duration - tl) / span
    if u < 1e-4:
        return [(0.0, a), *keys], [SMOOTH] * (len(keys) + 1)
    s, slope = 3 * u * u - 2 * u**3, 6 * u - 6 * u * u
    mid = [x + (y - x) * s for x, y in zip(a, b)]
    before = ((0, 0, 0, 0), (1, 1, slope * u / max(s, 1e-6), 0))
    after = ((0, 0, 0, slope * (1 - u) / max(1 - s, 1e-6)), (1, 1, 0, 0))
    return [(0.0, mid), *keys, (duration, mid)], [after, *[SMOOTH] * (len(keys) - 1), before, SMOOTH]


def simplify(keys: list[tuple], tolerance: float) -> list[tuple]:
    """Quita las claves que una línea recta ya explica (Ramer-Douglas-Peucker en el tiempo)."""
    if len(keys) < 3:
        return keys
    (t0, a), (t1, b) = keys[0], keys[-1]
    worst, at = 0.0, 0
    for i, (t, v) in enumerate(keys[1:-1], 1):
        u = (t - t0) / (t1 - t0)
        d = math.dist(v, [x + (y - x) * u for x, y in zip(a, b)])
        if d > worst: worst, at = d, i
    if worst <= tolerance:
        return [keys[0], keys[-1]]
    return simplify(keys[:at + 1], tolerance)[:-1] + simplify(keys[at:], tolerance)


def track(kind: str, keys: list[tuple], obj: int | None = None, path: str | None = None, alias: str = "",
          curve=SMOOTH, owner: str = "Timeline") -> str:
    """keys: [(tiempo, valor)]; el valor es un número, un vector [x,y,z] o, en pistas de giro, Euler o cuaternión.
    Cada clave puede traer su propia curva como tercer valor."""
    head = f'<interpolable enabled="true" owner="{owner}" id="{kind}"'
    if obj is not None:
        head += f' objectId="{obj}"'
    if kind == "lastBlendShape":  # path: (malla, número de forma)
        head += f' parameter1={quoteattr(path[0])} parameter2="{path[1]}"'
    elif path is not None:
        head += f" {'guideObjectPath' if owner == 'Timeline' else 'parameter'}={quoteattr(path)}"
    out = [head + f' bgColorR="0.6" bgColorG="0.85" bgColorB="1" alias={quoteattr(ALIAS + alias)}>']
    last = None
    for time, value, *own in sorted(keys, key=lambda k: k[0]):
        if kind.endswith("Rot"):
            q = tuple(value) if len(value) == 4 else quaternion(value)
            if last and sum(a * b for a, b in zip(q, last)) < 0:
                q = tuple(-a for a in q)  # camino corto
            last = q
            attrs = " ".join(f'value{a}="{v:.7g}"' for a, v in zip("XYZW", q))
        elif isinstance(value, (list, tuple)):
            attrs = " ".join(f'value{a}="{v:.7g}"' for a, v in zip("XYZ", value))
        else:
            attrs = f'value="{str(value).lower() if isinstance(value, bool) else format(value, ".7g")}"'
        points = "".join(f'<curveKeyframe time="{t}" value="{v}" inTangent="{i}" outTangent="{o}" />' for t, v, i, o in (own[0] if own else curve))
        out.append(f'<keyframe time="{time:.7g}" {attrs}>{points}</keyframe>')
    return "".join(out) + "</interpolable>"


def document(tracks: list[str], duration: float) -> str:
    return f'<root duration="{duration:g}">{"".join(tracks)}</root>'


def seam(samples: list[dict]) -> float:
    """Distancia máxima, en metros, entre el primer y el último instante."""
    a, b = samples[0]["bones"], samples[-1]["bones"]
    return max((math.dist(p, q) for c in a for p, q in zip(a[c], b[c])), default=0)


def review(names: list[str], samples: list[dict], loop: bool, ignore: set[str] = frozenset()) -> list[dict]:
    """Defectos del movimiento. samples: instantes a paso constante, de Sample en el plugin."""
    issues, n = [], len(samples)
    step = samples[1]["time"] - samples[0]["time"]
    if loop and seam(samples) > .004:
        issues.append({"type": "loop_open", "detail": f"el último cuadro no coincide con el primero ({seam(samples) * 100:.1f} cm)"})
    for c in samples[0]["bones"]:
        for b, name in enumerate(names):
            p = [s["bones"][c][b] for s in samples]
            v = [[(y - x) / step for x, y in zip(p[i], p[i + 1])] for i in range(n - 1)]
            pairs = [(i, v[i - 1], v[i]) for i in range(1, n - 1)] + ([(0, v[-1], v[0])] if loop else [])
            jumps = {i: math.dist(a, z) for i, a, z in pairs}
            around = lambda i: [jumps[k] for k in ((i - 2) % (n - 1), (i + 2) % (n - 1)) if k in jumps] if loop else [jumps.get(i - 2, 0), jumps.get(i + 2, 0)]
            # Cuenta si destaca sobre los cuadros vecinos, o si es enorme de por sí.
            sudden = {i: j for i, j in jumps.items() if j > 1 or j > 2 * sum(around(i)) / max(1, len(around(i)))}
            i, jump = max(sudden.items(), key=lambda x: x[1], default=(0, 0))
            # Un gesto rápido y suave cambia de velocidad poco a poco; un salto lo hace en un solo paso.
            if jump > .5:
                issues.append({"type": "jerk", "id": int(c), "time": round(samples[i]["time"], 2), "detail": f"{name} cambia de velocidad de golpe ({jump:.1f} m/s)"})
            if name.startswith("cf_j_leg03"):
                low, slide, when = min(q[1] for q in p), 0.0, 0
                for i in range(n - 1):
                    if max(p[i][1], p[i + 1][1]) < low + .012:
                        d = math.hypot(p[i + 1][0] - p[i][0], p[i + 1][2] - p[i][2])
                        slide += d
                        when = when or (samples[i]["time"] if d > .001 else 0)
                if slide > .012:
                    issues.append({"type": "foot_slide", "id": int(c), "time": round(when, 2), "detail": f"{name} patina {slide * 100:.1f} cm apoyado"})
    worst: dict[tuple, tuple] = {}
    for s in samples:
        for k in s["contacts"]:
            key = (k["id"], k["limb"])
            if f"{k['id']}:{k['limb']}" not in ignore and k["off_by"] > worst.get(key, (.005, 0))[0]:
                worst[key] = (k["off_by"], s["time"])
    for (id, limb), (off, time) in worst.items():
        issues.append({"type": "contact_slip", "id": id, "time": round(time, 2), "detail": f"{limb} se separa {off * 1000:.0f} mm de su contacto; usa bake_contacts"})
    return issues
