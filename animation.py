"""Pistas de Timeline: construye el XML que el plugin Timeline sabe leer."""
import math
from xml.sax.saxutils import quoteattr

ALIAS = "mcp:"  # marca las pistas del MCP para no tocar nunca las del usuario
SMOOTH = ((0, 0, 0, 0), (1, 1, 0, 0))  # tiempo, valor, tangente de entrada y de salida
LINEAR = ((0, 0, 0, 1), (1, 1, 1, 0))
STEP = ((0, 0, 0, 0), (1, 0, 0, 0))


def quaternion(euler) -> tuple[float, float, float, float]:
    """Unity gira en orden Z, X, Y."""
    (sx, cx), (sy, cy), (sz, cz) = ((math.sin(math.radians(a) / 2), math.cos(math.radians(a) / 2)) for a in euler)
    return (cy * sx * cz + sy * cx * sz, sy * cx * cz - cy * sx * sz,
            cy * cx * sz - sy * sx * cz, cy * cx * cz + sy * sx * sz)


def track(kind: str, keys: list[tuple], obj: int | None = None, path: str | None = None, alias: str = "",
          curve=SMOOTH) -> str:
    """keys: [(tiempo, valor)]; el valor es un número, un vector [x,y,z] o, en pistas de giro, ángulos de Euler."""
    head = f'<interpolable enabled="true" owner="Timeline" id="{kind}"'
    if obj is not None:
        head += f' objectId="{obj}"'
    if path is not None:
        head += f" guideObjectPath={quoteattr(path)}"
    out = [head + f' bgColorR="0.6" bgColorG="0.85" bgColorB="1" alias={quoteattr(ALIAS + alias)}>']
    last = None
    for time, value in sorted(keys, key=lambda k: k[0]):
        if kind.endswith("Rot"):
            q = quaternion(value)
            if last and sum(a * b for a, b in zip(q, last)) < 0:
                q = tuple(-a for a in q)  # camino corto
            last = q
            attrs = " ".join(f'value{a}="{v:.7g}"' for a, v in zip("XYZW", q))
        elif isinstance(value, (list, tuple)):
            attrs = " ".join(f'value{a}="{v:.7g}"' for a, v in zip("XYZ", value))
        else:
            attrs = f'value="{str(value).lower() if isinstance(value, bool) else format(value, ".7g")}"'
        points = "".join(f'<curveKeyframe time="{t}" value="{v}" inTangent="{i}" outTangent="{o}" />' for t, v, i, o in curve)
        out.append(f'<keyframe time="{time:.7g}" {attrs}>{points}</keyframe>')
    return "".join(out) + "</interpolable>"


def document(tracks: list[str], duration: float) -> str:
    return f'<root version="1.6.0" duration="{duration:g}" blockLength="{duration:g}" divisions="10" timeScale="1">{"".join(tracks)}</root>'
