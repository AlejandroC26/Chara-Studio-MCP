"""Servidor MCP (stdio) para CharaStudio. Habla con plugin/CharaStudioMcp.cs."""

import base64
import io
import json
import math
import re
import os
import random
import array
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import quote

from mcp.server.mcpserver import Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from PIL import Image as Picture, ImageChops, ImageDraw, ImageFont, ImageMath, ImageStat
from pydantic import BaseModel, Field

import animation as an
import contact
import faces
import physics
import gestures as ge
import idle
import looks
import poses
import reference
import skirt

KOIKATSU_DIR = Path(os.environ.get("KOIKATSU_DIR", r"D:\Juegos\Koikatsu"))
ENDPOINT = KOIKATSU_DIR / "BepInEx" / "config" / "CharaStudioMcp.endpoint"
SCENES = Path(os.environ.get("SCENES_DIR", Path(__file__).parent / "scenes"))
VIDEO_DIR = Path(os.environ.get("VIDEO_DIR", r"D:\Juegos\Proyectos\Wired Dreams\game\video"))
DRAFTS = Path(os.environ.get("DRAFTS_DIR", Path(__file__).parent / "videos"))
EXPORT_DIR = Path(os.environ.get("EXPORT_DIR", r"D:\Juegos\Proyectos\Wired Dreams\game\images"))

Vec3 = Annotated[list[float], Field(min_length=3, max_length=3, description="[x, y, z]")]
Rate = Annotated[float, Field(ge=0, le=1)] | None
Color = Annotated[list[float], Field(min_length=3, max_length=3, description="[r, g, b] de 0 a 1")] | None

mcp = MCPServer(
    "charastudio",
    instructions=(
        "Controla la escena abierta en CharaStudio (Koikatsu). Ejes de Unity: Y arriba, "
        "rotaciones en grados, distancias en metros.\n"
        "ESCENA: 0) list_scene; si hay algo del usuario, no lo quites: new_scene guarda copia, pero avisa antes. "
        "1) add_character y find_poses → load_pose o blend_pose, 2) place_relative o sit_on, 3) relax_pose, "
        "4) reach para los contactos, 5) look_at, 6) set_expression (detail_face para matices y mezclas), set_hand y attach, 7) add_props y set_map, 8) frame_shot para encuadrar y, "
        "después, apply_look para la luz, 9) check_scene y capture_views; mira siempre la imagen y usa undo si algo empeora. 10) con el encuadre final puesto, save_studio_scene: deja la cámara original en la cámara 1.\n"
        "COPIAR UNA REFERENCIA: antes de tocar nada escribe una ficha por personaje: posición (x, y de la cara en la imagen, de 0 a 1), "
        "inclinación del tronco, qué pierna cruza y hacia dónde apuntan rodillas y pies, dónde está cada mano, giro y ladeo de la cabeza, y adónde "
        "van los ojos. No des por hecho que miran a cámara. Orden: cámara → align_to_image → piernas y torso (find_poses con legs) → contactos → miradas → "
        "ropa (drape_skirt), fondo y luz. Marca las articulaciones en compare_reference(marks) y, tras cada paso, repítelo: corrige primero swapped, luego bones y joints, hasta que la nota no suba; check_scene sin avisos no significa que "
        "se parezca. Si una pose base no encaja, cámbiala antes de retocar brazos. Mano en la mejilla: rest_cheek, no reach. Un contacto se juzga con medidas y desde dos ángulos, no con una foto de frente.\n"
        "MAPA: set_map → find_map_parts (resumen) y find_map_parts(in_view=True) o pick_map_parts para saber qué pieza es cada cosa → "
        "edit_map_parts (mover, girar, escalar, ocultar) y copy_map_part. Son piezas del mapa, no ítems: no salen en list_scene.\n"
        "BUCLE: escena lista → add_idle por personaje → set_wind(animate=True) si hay aire → check_motion → export_video.\n"
        "KKPE: set_wind y set_physics (pelo, colgantes, ropa suelta), fix_clipping si el pelo atraviesa manos, cuerpo u otro personaje, fix_joints si la cadera o el tobillo se deforman, get_kkpe_rig → set_kkpe_rig o "
        "animate_kkpe_rig para cualquier hueso o blend shape, también de ítems.\n"
        "GESTO O DIÁLOGO: con el bucle ya exportado y sin quitar add_idle → animate_face → add_speech y add_gesture → check_motion y "
        "capture_motion → export_video(loop=False, after=bucle, before=bucle).\n"
        "CAMBIO DE POSTURA: en cada postura, add_idle, mark_posture, export_video y clear_tracks; al final transition(id, a, b) y "
        "export_video(loop=False, after=bucle_a, before=bucle_b). No muevas la cámara entre medias.\n"
        "A MANO: add_keys, bake_contacts si hay contactos, check_motion. Huesos: get_rig, set_ik (manos, pies, cuerpo), set_fk (giros).\n"
        "Prueba los vídeos a 960x540 antes de grabar a 1080p, que tarda uno o dos minutos."
    ),
)


BODY_PARTS = {
    "face": "face", "head": "cf_j_head", "neck": "cf_j_neck", "upper_back": "cf_j_spine03", "waist": "cf_j_waist01",
    **{f"{side}_{part}": f"cf_j_{bone}_{side[0].upper()}"
       for side in ("left", "right")
       for part, bone in {"shoulder": "arm00", "elbow": "forearm01", "hand": "hand", "knee": "leg01", "foot": "leg03"}.items()},
}
BodyPart = Literal[
    "face", "head", "neck", "upper_back", "waist",
    "left_shoulder", "left_elbow", "left_hand", "left_knee", "left_foot",
    "right_shoulder", "right_elbow", "right_hand", "right_knee", "right_foot",
]


# Números internos de CharaStudio, identificados con capturas.
EYEBROWS = {"neutral": 0, "angry": 1, "sad": 2, "flat": 3, "furious": 9, "worried": 13, "raised": 14,
            "left_raised": 15, "right_raised": 16}
EYES = {"neutral": 0, "closed": 1, "happy_closed": 3, "wink_left": 5, "wink_right": 6, "narrowed": 7,
        "sleepy": 12, "surprised": 17, "blank": 22, "dizzy": 23, "sparkling": 24, "hearts": 26}
MOUTHS = {"neutral": 0, "smile": 1, "grin": 2, "displeased": 8, "surprised": 10, "shout": 11, "clenched_teeth": 12,
          "small": 16, "round": 17, "wide_open": 22, "laugh": 39}
HANDS = {"animation": 0, "fist": 1, "peace": 2, "spread": 3, "grip_tight": 4, "grip": 5, "grip_loose": 6,
         "relaxed": 8, "pinch": 10, "point": 14, "finger_gun": 15, "thumbs_up": 16, "ok": 17, "cupped": 18,
         "two_fingers": 19, "claw": 20, "open": 21}


def face(brows="neutral", eyes="neutral", mouth="neutral", eyes_open=1.0, mouth_open=0.0, blush=0.0, tears=0) -> dict:
    return dict(eyebrows=brows, eyes=eyes, mouth=mouth, eyes_open=eyes_open, mouth_open=mouth_open, blush=blush, tears=tears)


EXPRESSIONS = {
    "neutral": face(),
    "smile": face(mouth="smile"),
    "happy": face("raised", mouth="grin", mouth_open=0.6, blush=0.2),
    "laughing": face("raised", "happy_closed", "laugh", mouth_open=0.9, blush=0.3),
    "sad": face("sad", mouth="displeased", eyes_open=0.75),
    "crying": face("sad", mouth="clenched_teeth", eyes_open=0.6, mouth_open=0.5, blush=0.4, tears=2),
    "worried": face("worried", mouth="small", mouth_open=0.2),
    "angry": face("angry", "narrowed", "displeased"),
    "furious": face("furious", mouth="shout", mouth_open=0.9),
    "surprised": face("raised", "surprised", "surprised", mouth_open=0.7),
    "scared": face("worried", "surprised", "clenched_teeth", mouth_open=0.6),
    "embarrassed": face("worried", mouth="small", eyes_open=0.8, mouth_open=0.3, blush=0.9),
    "serious": face("flat", mouth="neutral", eyes_open=0.9),
    "skeptical": face("left_raised", "narrowed", "displeased"),
    "smug": face("angry", "narrowed", "smile"),
    "sleepy": face("raised", "sleepy", "small", mouth_open=0.2),
    "asleep": face(eyes="closed"),
    "wink": face("raised", "wink_left", "smile"),
}

ATTACH_POINTS = {
    "right_hand": "a_n_hand_R", "left_hand": "a_n_hand_L", "right_wrist": "a_n_wrist_R", "left_wrist": "a_n_wrist_L",
    "right_shoulder": "a_n_shoulder_R", "left_shoulder": "a_n_shoulder_L", "back": "a_n_back", "neck": "a_n_neck",
    "mouth": "a_n_mouth", "head_top": "a_n_headtop", "face": "a_n_megane", "waist_left": "a_n_waist_L",
    "waist_right": "a_n_waist_R", "waist_back": "a_n_waist_b",
}


class IkTarget(BaseModel):
    bone: str = Field(description="Nombre del hueso en la sección ik de get_rig")
    position: Vec3 | None = Field(None, description="Posición local al personaje")
    rotation: Vec3 | None = Field(None, description="Grados; solo donde get_rig da target_rotation")


class FkTarget(BaseModel):
    bone: str = Field(description="Nombre del hueso en la sección fk de get_rig")
    rotation: Vec3 = Field(description="Rotación local en grados")


def vec(v: list[float]) -> str:
    return ",".join(f"{x:.5f}" for x in v)


def call(cmd: str, **args):
    """Envía un comando al plugin; los argumentos None se omiten."""
    try:
        port, token = ENDPOINT.read_text().split()
    except (OSError, ValueError):
        raise ToolError("CharaStudio no está abierto o el plugin no cargó. Abre CharaStudio e inténtalo de nuevo.")
    pairs = []
    for k, v in args.items():
        if v is None:
            continue
        if isinstance(v, bool):
            v = int(v)
        elif isinstance(v, list):
            v = vec(v)
        pairs.append(f"{k}={quote(str(v), safe='')}")
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=5) as s:
            s.settimeout(910 if cmd == "record" else 130)
            s.sendall(f"{token}\t{cmd}\t{'&'.join(pairs)}\n".encode())
            with s.makefile("rb") as f:
                line = f.readline()
    except OSError as e:
        raise ToolError(f"No se pudo hablar con CharaStudio: {e}")
    if not line:
        raise ToolError("CharaStudio cerró la conexión sin responder.")
    reply = json.loads(line)
    if not reply["ok"]:
        raise ToolError(reply["error"])
    return reply["result"]


# Sideloader renumera los ítems y mapas de mods en cada arranque: al guardar se anota su identidad (guid + slot) y al cargar se busca su número de ahora.
MODS = 100_000_000


def mod_numbers(value) -> set[int]:
    if isinstance(value, (list, tuple)): return set().union(*map(mod_numbers, value))
    if isinstance(value, dict): return mod_numbers(list(value.values()))
    return {value} if type(value) is int and value >= MODS else set()


def mod_identity(numbers: set[int]) -> dict[str, dict]:
    out = {}
    for m in call("mods", locals=",".join(map(str, numbers))) if numbers else []:
        same = [x["localslot"] for x in call("mods", guid=m["guid"], slot=m["slot"])]
        out[str(m["localslot"])] = {"guid": m["guid"], "slot": m["slot"], "nth": same.index(m["localslot"]), "mod": m["name"]}
    return out


def mod_number(who: dict) -> int | None:
    same = call("mods", guid=who["guid"], slot=who["slot"])
    return same[who.get("nth", 0)]["localslot"] if len(same) > who.get("nth", 0) else None


def renumber(value, table: dict[int, int]):
    if isinstance(value, list): return [renumber(v, table) for v in value]
    if isinstance(value, dict): return {k: renumber(v, table) for k, v in value.items()}
    return table.get(value, value) if type(value) is int else value


def dump(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


@mcp.tool()
def list_scene() -> str:
    """Lista los objetos de la escena (id, tipo, nombre, transformación) y el estado de la cámara."""
    return dump(call("scene"))


@mcp.tool()
def find_files(kind: Literal["character", "pose"], query: str = "", offset: int = 0, limit: int = 40) -> str:
    """Busca tarjetas de personaje o poses guardadas por palabras de su ruta o de su nombre.

    Los personajes están en /female/ y /male/; usa esas barras para filtrar por sexo. name es el nombre dentro del juego: si varias
    tarjetas coinciden, elige por él o pregunta. La primera búsqueda de personajes tarda unos segundos.
    """
    if kind == "pose":
        return dump(call("find_files", kind=kind, query=query or None, offset=offset, limit=limit))
    words = query.lower().split()
    hits = [{"path": p, "name": n} for p, n in card_names().items() if all(w in f"/{p} {n}".lower() for w in words)]
    return dump({"total": len(hits), "results": hits[offset:offset + limit]})


def card_names() -> dict[str, str]:
    """Nombre de cada tarjeta, leído del PNG y guardado para no repetirlo."""
    base, store = KOIKATSU_DIR / "UserData" / "chara", Path(__file__).parent / "catalog" / "cards.json"
    known = json.loads(store.read_text(encoding="utf-8")) if store.is_file() else {}

    def read(path: Path):
        rel, stamp = path.relative_to(base).as_posix(), int(path.stat().st_mtime)
        if known.get(rel, [None])[0] == stamp: return rel, known[rel]
        data, name = path.read_bytes(), []
        for key in (b"\xa8lastname", b"\xa9firstname"):
            at = data.find(key) + len(key)
            if at >= len(key) and at < len(data) - 1:
                size, skip = (data[at] & 31, 1) if data[at] >> 5 == 5 else (data[at + 1], 2)
                name.append(data[at + skip:at + skip + size].decode("utf-8", "replace").strip())
        return rel, [stamp, " ".join(filter(None, name))]
    with ThreadPoolExecutor(8) as pool:
        found = dict(sorted(pool.map(read, (p for sex in ("female", "male") for p in (base / sex).rglob("*.png")))))
    if found != known:
        store.write_text(json.dumps(found, ensure_ascii=False), encoding="utf-8")
    return {k: v[1] for k, v in found.items()}


@mcp.tool()
def add_character(path: str, position: Vec3 | None = None, rotation: Vec3 | None = None) -> str:
    """Agrega un personaje. path viene de find_files(kind="character"). Puede tardar varios segundos."""
    return dump(call("add_character", path=path, position=position, rotation=rotation))


@mcp.tool()
def find_items(query: str, offset: int = 0, limit: int = 40) -> str:
    """Busca ítems del Studio (incluidos los de mods) por nombre o carpeta. Prueba en inglés y japonés."""
    return dump(call("find_items", query=query or None, offset=offset, limit=limit))


@mcp.tool()
def add_item(
    group: int, category: int, no: int,
    position: Vec3 | None = None, rotation: Vec3 | None = None, scale: Vec3 | None = None,
) -> str:
    """Agrega un ítem usando group, category y no tal como los devuelve find_items."""
    return dump(call("add_item", group=group, category=category, no=no,
                     position=position, rotation=rotation, scale=scale))


@mcp.tool()
def drop_item(id: int, from_height: float | None = None) -> str:
    """Apoya un ítem sobre lo que tenga debajo (mesa, estante, suelo). from_height: altura desde la que cae, si está hundido."""
    return dump(call("drop", id=id, from_height=from_height))


@mcp.tool()
def add_props(
    name: Literal[*looks.PROPS], center: Vec3, yaw: float = 0.0, spread: Annotated[float, Field(ge=.5, le=2)] = 1.0,
) -> str:
    """Viste una superficie con objetos cotidianos, apoyados sobre lo que haya bajo center (pon Y algo por encima).

    yaw: giro del conjunto; su frente (+Z) es el lado de quien los usa. En cafe_para_dos las personas están a los lados (±X):
    si se sientan enfrentadas a lo largo de Z, usa yaw=90. missing: piezas de mods que no tienes. Todo se deshace con un undo.
    Los fondos con objetos dan vida: para conjuntos propios usa save_scene(ids=...) y apply_scene(move=..., yaw=...).
    """
    (r, _, f), pieces, missing = looks.axes(0, yaw), [], []
    for group, category, no, *spot in looks.PROPS[name]:
        number = mod_number(no) if isinstance(no, dict) else no
        if number is None: missing.append(no["mod"])
        else: pieces.append((group, category, number, *spot))

    def work():
        out = []
        for group, category, no, x, z, turn, size in pieces:
            where = looks.add(looks.add(center, r, x * spread), f, z * spread)
            id = call("add_item", group=group, category=category, no=no, position=where, rotation=[0, yaw + turn, 0],
                      scale=[size] * 3, continued=True)["id"]
            done = call("drop", id=id, from_height=center[1] + .02, continued=True)
            out.append({"id": id, "on": done["on"], "size": done["size"]})
        return out
    out = once(work, "add_props", seek=False)
    return dump({"items": out, "missing": sorted(set(missing))} if missing else out)


@mcp.tool()
def set_transform(
    id: int, position: Vec3 | None = None, rotation: Vec3 | None = None, scale: Vec3 | None = None,
) -> str:
    """Mueve, rota o escala un objeto. Lo que no se indique queda igual."""
    return dump(call("transform", id=id, position=position, rotation=rotation, scale=scale))


@mcp.tool()
def remove_object(id: int) -> str:
    """Quita un objeto, solo si lo agregó este MCP desde que se cargó el plugin."""
    return dump(call("remove", id=id))


@mcp.tool()
def load_pose(id: int, path: str) -> str:
    """Aplica a un personaje una pose guardada. path viene de find_files(kind="pose")."""
    return dump(call("load_pose", id=id, path=path))


@mcp.tool()
def find_poses(
    query: str = "", posture: Literal[*poses.POSTURES] | None = None, mood: Literal[*poses.MOODS] | None = None,
    gesture: Literal[*poses.GESTURES] | None = None, legs: Literal[*poses.LEGS] | None = None,
    offset: int = 0, limit: Annotated[int, Field(ge=1, le=24)] = 12,
):
    """Busca en el catálogo revisado de poses y devuelve una hoja de miniaturas (frente y tres cuartos) con sus datos.

    query admite palabras en español ("de pie brazos cruzados molesta"). Úsalo antes que find_files: elige mirando
    la imagen y pasa el path a load_pose o blend_pose. legs: qué pierna va encima, o hacia qué lado SUYO apuntan las rodillas
    (de frente a la cámara, su derecha es la izquierda de la imagen). needs="pared": se cae sin una pared detrás o delante.
    """
    found = poses.search(query, posture, mood, gesture, legs)
    page = found[offset:offset + limit]
    info = dump({"total": len(found), "poses": page})
    return [Image(data=poses.sheet(page), format="jpeg"), info] if page else info


@mcp.tool()
def blend_pose(
    id: int, base: str, arms: str | None = None, left_arm: str | None = None, right_arm: str | None = None,
    torso: str | None = None,
) -> str:
    """Combina poses: piernas y cadera de base, y brazos (con manos) o torso (columna y cabeza) de otras.

    Suelta contactos y falda y rehace el torso: úsalo antes de reach, look_at y drape_skirt. Todos son path de find_poses. Mejor si las poses tienen el torso parecido; si no, usa la misma en torso y arms.
    """
    parts = {}
    sources = {"torso": torso, "left": left_arm or arms, "right": right_arm or arms}
    first = True
    for path in dict.fromkeys(p for p in sources.values() if p):
        call("load_pose", id=id, path=path, continued=not first)
        first = False
        fk = next(o for o in call("dump")["objects"] if o["id"] == id)["fk"]
        for part, source in sources.items():
            if source != path:
                continue
            parts |= poses.arm_bones(fk, part) if part != "torso" else {
                k: v for k, v in fk.items() if k in ("cf_j_spine01", "cf_j_spine02", "cf_j_neck", "cf_j_head")}
    if not parts:
        raise ToolError("Indica al menos arms, left_arm, right_arm o torso.")
    call("load_pose", id=id, path=base, continued=True)
    return dump(call("set_fk", id=id, continued=True, targets=";".join(f"{b}:{vec(v)}" for b, v in parts.items())))


@mcp.tool()
def relax_pose(
    id: int, attitude: Literal[*poses.ATTITUDES] = "relaxed", intensity: Annotated[float, Field(ge=0, le=2)] = 1.0,
    weight: Annotated[float, Field(ge=-1, le=1)] = 0.0, hands: bool = True, seed: int = 1,
) -> str:
    """Quita rigidez: actitud en columna, hombros y cabeza, peso en una pierna y dedos en reposo, con leve asimetría.

    weight: -1 carga la pierna izquierda, 1 la derecha (solo de pie). Los pies y las manos con contacto no se mueven.
    Es acumulativo: úsalo una vez, después de la pose y ANTES de reach y look_at. seed cambia la variación.
    hands=False conserva los dedos (para poses con un gesto de manos o que sostienen algo).
    """
    rng = random.Random(f"{seed}-{id}")
    a = poses.ATTITUDES[attitude]
    noise = {"chest": [1, 2, 1.5], "head": [1.5, 2.5, 2], "shoulders": [1, 1]}
    values = {k: [x * intensity + rng.uniform(-n, n) for x, n in zip(a.get(k, [0] * 3), noise[k])] for k in noise}
    call("posture", id=id, weight=weight, chest=values["chest"], head=values["head"], shoulders=values["shoulders"] + [0])
    if weight:
        call("plant", id=id, continued=True)
    if hands:
        fingers = poses.relaxed_fingers("left", rng) | poses.relaxed_fingers("right", rng)
        call("set_fk", id=id, continued=True, targets=";".join(f"{b}:{vec(v)}" for b, v in fingers.items()))
    return "ok"


@mcp.tool()
def get_rig(id: int, include_fingers_and_hair: bool = False) -> str:
    """Huesos de un personaje: objetivos IK (posición local) y huesos FK (rotación local)."""
    rig = call("rig", id=id)
    if not include_fingers_and_hair:
        hidden = {"Hair", "Skirt", "RightHand", "LeftHand"}
        rig["fk"] = {k: v for k, v in rig["fk"].items() if v["group"] not in hidden}
    return dump(rig)


@mcp.tool()
def set_ik(id: int, targets: list[IkTarget], relative: bool = False) -> str:
    """Mueve manos, pies, codos, rodillas o cuerpo con IK. Congela la animación.

    relative=True suma los valores a los actuales. off_target: huesos a más de 3 cm de su objetivo, en metros. Corrígelo: un objetivo
    inalcanzable arrastra la cadera y tumba el torso.
    """
    parts = []
    for t in targets:
        if t.position is None and t.rotation is None:
            raise ToolError(f"{t.bone}: indica position o rotation")
        parts.append(f"{t.bone}:{vec(t.position) if t.position else ''}:{vec(t.rotation) if t.rotation else ''}")
    return dump(call("set_ik", id=id, targets=";".join(parts), relative=relative))


@mcp.tool()
def set_fk(id: int, targets: list[FkTarget], relative: bool = False) -> str:
    """Rota huesos con FK. relative=True suma a los valores actuales.

    Una extremidad girada con FK deja de seguir su objetivo IK hasta el próximo set_ik o reach.
    Doblar natural: codo izquierdo Y positivo, codo derecho Y negativo, rodilla X positivo. Al revés, el IK
    corrige el doblez pero la muñeca queda torcida.
    Primera falange (index01…little01) recta: [0, 0, 0] en la izquierda y [0, 180, 180] en la derecha; cerrar suma a Z. Con otro giro se retuerce.
    Girar el torso (spine, waist, hips) suelta también los dos brazos: usa después refresh_contacts o repite reach.
    """
    return dump(call("set_fk", id=id, relative=relative,
                     targets=";".join(f"{t.bone}:{vec(t.rotation)}" for t in targets)))


def goal(target_id: int | None, body_part: str | None, point: list[float] | None, offset: list[float] | None) -> dict:
    if (target_id is None) == (point is None):
        raise ToolError("Indica target_id o point, uno de los dos.")
    return dict(target_id=target_id, target_bone=body_part and BODY_PARTS[body_part], point=point, offset=offset)


@mcp.tool()
def place_relative(
    id: int, anchor_id: int, distance: float = 1.0, angle: float = 0.0,
    facing: Literal["toward", "away", "same"] = "toward",
) -> str:
    """Coloca un objeto o personaje respecto a otro. angle: 0 = delante del ancla, 90 = a su derecha, 180 = detrás.

    distance en metros. facing: mirando hacia el ancla, en contra, o igual que ella.
    """
    return dump(call("place_relative", id=id, anchor_id=anchor_id, distance=distance, angle=angle, facing=facing))


@mcp.tool()
def sit_on(
    id: int, seat_id: int, forward: float = 0.0, yaw: float = 0.0, height: float | None = None,
    floor: float | None = 0.0,
) -> str:
    """Apoya la cadera de un personaje en un asiento y los pies en el suelo. Carga ANTES una pose sentada (find_poses).

    forward: metros hacia el frente desde el centro del asiento. yaw: giro respecto al ítem.
    Si el ítem está girado (un bloque usado de banco), el personaje hereda ese giro: corrígelo con yaw.
    height: altura del asiento, solo si no se puede leer su malla. floor: altura del suelo; null deja los pies igual.
    """
    done = call("sit_on", id=id, seat_id=seat_id, forward=forward, yaw=yaw, height=height)
    if floor is not None:
        call("plant", id=id, floor=floor, continued=True)
    return dump(done)


@mcp.tool()
def reach(
    id: int, limb: Literal["left_hand", "right_hand", "left_foot", "right_foot"],
    target_id: int | None = None, body_part: BodyPart | None = None, point: Vec3 | None = None,
    side: Literal["auto", "above", "below", "front", "back", "left", "right"] = "auto",
    gap: float = 0.0, offset: Vec3 | None = None, fingers: Vec3 | None = None, body: bool = True, fit: bool = True,
) -> str:
    """Lleva una mano o pie hasta tocar a otro personaje, un ítem o un punto del mundo.

    side: lado del objetivo que se toca (respecto a su frente); la palma queda mirando a la superficie.
    gap: separación en metros. offset: desplaza el punto, en ejes del mundo. fingers: dirección de los dedos.
    body: si el brazo queda casi estirado, el torso se inclina para ayudar (body_lean, en grados).
    fit: una mano sobre target_id se ajusta después a su piel, ropa o malla real y cierra los dedos hasta tocar, sin atravesar. No uses
    set_hand luego: los volvería a abrir. gaps_mm: distancia final de cada zona. Ponlo en False para un puño o un gesto propio de dedos.
    Coloca primero a los personajes: si luego se mueven, usa refresh_contacts.
    El pelo cuenta como superficie. Para apoyar la mejilla en la mano usa rest_cheek.
    Un brazo en alto queda torcido y fino si se fuerza: tómalo de una pose con blend_pose(left_arm=...) y retócalo con set_fk.
    Si reachable es false, acércalos; miss_distance es cuánto faltó para llegar.
    """
    ask = dict(id=id, limb=limb, side=side, gap=gap, fingers=fingers, body=body, **goal(target_id, body_part, point, offset))
    if not (fit and limb.endswith("hand") and target_id is not None and not gap):
        return dump(call("reach", **ask))

    def work():
        done = call("reach", continued=True, **ask)
        if not done["reachable"] or done["miss_distance"] > .03: return done
        s = "L" if limb == "left_hand" else "R"
        surface = around(target_id, done["contact"], .17, f"cf_j_arm00_{s}" if target_id == id else None)
        if surface is None: return done
        state = want = None
        for rounds in (400, 150):  # la segunda pasada corrige lo que la piel real difiere del modelo
            hand = contact.Hand(call("skin", id=id, bone=f"cf_j_hand_{s}"), s)
            want = want or (hand.pos[0], *contact.axes(hand, hand.rot[0]))
            state = contact.rest(hand, surface, surface, *want, rounds=rounds, curl=(12, 18, 12), start=state)
            pos, rot, curl = state
            call("fit_contact", id=id, limb=limb, wrist=vec(pos), rotation=vec(contact.quaternion(rot)), continued=True)
            bend_fingers(id, s, curl)
        gaps = skin_gaps(id, s, surface)
        done["gaps_mm"] = {k: round(v * 1000, 1) for k, v in gaps.items()}
        if text := contact.verdict(gaps, .01): done["problem"] = text
        return done
    return dump(once(work, "reach", seek=False))


def bend_fingers(id: int, side: str, curl: dict[str, list[float]]) -> None:
    x, y, z = contact.base(side)
    call("set_fk", id=id, continued=True, targets=";".join(
        f"cf_j_{f}0{k + 1}_{side}:{vec([0, 0, v] if k else [x, y, z + v])}" for f in contact.FINGERS for k, v in enumerate(curl[f])))


@mcp.tool()
def rest_cheek(id: int, side: Literal["left", "right"] = "left") -> str:
    """Apoya la mejilla del personaje en su propia mano, midiendo la piel: palma y dedos tocan sin atravesar la cara.

    Coloca antes torso y cabeza (look_at con tilt de 10 a 20 hacia esa mano) y repítelo si luego los cambias. Sustituye a reach + set_hand en este gesto.
    gaps_mm: distancia de cada zona a la piel (negativo: se hunde). Tarda unos segundos. No tiene en cuenta el pelo.
    """
    s = side[0].upper()

    def work():
        call("reach", id=id, limb=f"{side}_hand", point=person(id)["world"]["chin"], side=side, body=False, continued=True)
        neck, state = call("skin", id=id, bone="cf_j_neck"), None
        surface, face = contact.Surface(neck), contact.Surface(neck, only="cf_j_head")
        head = contact.matrix(neck["rotations"][neck["bones"].index("cf_j_head")])
        me = person(id)
        start = contact.cheek(head, tuple(me["world"]["chin"]), s)
        root = next(o for o in call("dump")["objects"] if o["id"] == id)
        turn, origin, size = contact.matrix(an.quaternion(root["rotation"])), root["position"], root["scale"][1]
        local = lambda p: [x / size for x in contact.apply(contact.flip(turn), contact.sub(p, origin))]
        for rounds in (600, 200):  # la segunda pasada corrige lo que la piel real difiere del modelo
            hand = contact.Hand(call("skin", id=id, bone=f"cf_j_hand_{s}"), s)
            state = contact.rest(hand, surface, face, **start, rounds=rounds, start=state)
            pos, rot, curl = state
            elbow = contact.add(pos, contact.apply(turn, (.09 if side == "right" else -.09, -.3, .02)))
            spin = contact.euler(contact.mul(contact.flip(turn), rot))
            call("set_ik", id=id, continued=True, targets=f"cf_j_hand_{s}:{vec(local(pos))}:{vec(spin)};cf_j_forearm01_{s}:{vec(local(elbow))}:")
            bend_fingers(id, s, curl)
        gaps, whole = skin_gaps(id, s, face), skin_gaps(id, s, surface)
        return {k: min(v, whole[k]) if whole[k] < 0 else v for k, v in gaps.items()}  # apoyarse, en la cara; hundirse, también en el cuello
    gaps = once(work, "rest_cheek", seek=False)
    return dump({"gaps_mm": {k: round(v * 1000, 1) for k, v in gaps.items()}, "problem": contact.verdict(gaps)})


def person(id: int) -> dict:
    return next((c for c in call("shot") if c["id"] == id), None) or fail("Ese personaje no está visible.")


def fail(text: str):
    raise ToolError(text)


def skin_gaps(id: int, side: str, surface: contact.Surface) -> dict[str, float]:
    """Distancia real, en metros, de cada zona de la mano a esa piel."""
    skin = call("skin", id=id, bone=f"cf_j_hand_{side}")
    hand = contact.Hand(skin, side)
    return contact.measure([(hand.part[j], "", v) for v, j in zip(skin["verts"], skin["joints"])], surface)


def around(id: int, center: list[float], radius: float = .16, skip: str | None = None) -> contact.Layers | None:
    """Superficie visible de un objeto cerca de un punto (cuerpo y ropa, o la malla del ítem). None si no se puede leer."""
    kinds = ("skin", "clothes") if any(c["id"] == id for c in call("shot")) else ("item",)
    found = [call("surface", id=id, center=center, radius=radius, layer=k, skip=skip) for k in kinds]
    if not all(f["readable"] for f in found): return None
    made = [contact.Surface(f, cloth=k == "clothes") for k, f in zip(kinds, found)]
    if len(made) > 1: contact.outer(made[1], made[0])
    layers = contact.Layers(*made)
    return layers if layers.all else None


def measured(found: dict, chars: list[dict], floor: float | None) -> None:
    """Cambia lo que check estima con cápsulas por lo medido en la piel, y añade manos y asiento."""
    bodies, by_id = {}, {c["id"]: c for c in chars}

    def body(id: int) -> contact.Body:
        if id not in bodies: bodies[id] = contact.Body(call("skin", id=id, bone="cf_j_hips"))
        return bodies[id]

    issues = []
    for i in found["issues"]:
        m = i["type"] in ("self_overlap", "character_overlap") and re.match(r"(\w+) entra .* en (?:su propio )?(\w+)$", i["detail"])
        if m and i["id"] in by_id and i.get("other_id", i["id"]) in by_id:
            deep = contact.overlap(body(i["id"]), m[1], body(i.get("other_id", i["id"])), m[2])
            if deep < .005: continue  # solo se tocan
            i["detail"] = f"{m[1]} se hunde {deep * 100:.1f} cm en {'su propio ' if i['type'] == 'self_overlap' else ''}{m[2]}"
        issues.append(i)

    hands = []
    for c in chars:
        for s, side in (("L", "left"), ("R", "right")):
            at, limb = c["world"][f"hand_{s}"], f"{side}_hand"
            if bad := contact.Hand(call("skin", id=c["id"], bone=f"cf_j_hand_{s}"), s).twisted():
                issues.append({"type": "twisted_fingers", "id": c["id"], "detail": f"{limb}: {', '.join(bad)} del revés; repite reach o usa set_hand"})
            held = next((k for k in found["contacts"] if k["id"] == c["id"] and k["limb"] == limb), None)
            face = math.dist(at, c["world"]["face"]) < .2 and (not held or held.get("target_id") == c["id"])
            if face: near = c["id"]
            elif held: near = held.get("target_id")
            else:  # sin contacto declarado: ¿descansa sobre otra persona?
                others = [o["id"] for o in chars if o is not c and math.dist(at, o["world"]["chest"]) < .7]
                near = min(others, key=lambda o: body(o).without().exact(at), default=None)
                if near is not None and body(near).without().exact(at) > .045: near = None
            if near is None: continue
            surface = contact.Surface(call("skin", id=near, bone="cf_j_neck")) if face else around(near, at, skip=f"cf_j_arm00_{s}" if near == c["id"] else None)
            if surface is None: continue
            gaps = skin_gaps(c["id"], s, surface)
            text = contact.verdict(gaps, .004 if face else .01)
            if text and (face or held or "hunde" in text):
                o = {"type": "hand_contact", "id": c["id"], "detail": f"{limb}: {text}"}
                issues.append(o if near == c["id"] else o | {"other_id": near})
            hands.append({"id": c["id"], "hand": side, "on": near, "palm_mm": round(gaps["palm"] * 1000), "nearest_finger_mm": round(min(gaps[f] for f in contact.FINGERS) * 1000)})

    seats = []
    for c in chars:
        w = c["world"]
        if w["hips"][1] - max(w["knee_L"][1], w["knee_R"][1]) > .25: continue  # de pie
        low = body(c["id"]).seat()
        under = call("below", points=";".join(vec(p) for p in low), up=.12, max=.25)
        gaps = [(p[1] - u["y"], u["id"]) for p, u in zip(low, under) if u]
        if floor is not None: gaps += [(p[1] - floor, None) for p, u in zip(low, under) if not u and p[1] - floor < .25]
        if not gaps: continue
        gap, on = min(gaps, key=lambda g: g[0])
        seats.append({"id": c["id"], "on": on if on is not None else "suelo", "gap_mm": round(gap * 1000)})
        if gap > .012: issues.append({"type": "seat", "id": c["id"], "detail": f"no llega a apoyarse: queda a {gap * 100:.1f} cm del asiento"})
        if gap < -.045: issues.append({"type": "seat", "id": c["id"], "detail": f"se hunde {-gap * 100:.1f} cm en el asiento"})
    found["issues"] = issues
    if hands: found["hands"] = hands
    if seats: found["seats"] = seats


@mcp.tool()
def look_at(
    id: int, target_id: int | None = None, body_part: BodyPart | None = None, point: Vec3 | None = None,
    head: bool = True, eyes: bool = True, body: bool = True, tilt: float = 0.0,
) -> str:
    """Dirige la mirada a un personaje, ítem o punto del mundo, repartida entre ojos, cabeza y torso.

    body: el torso gira un poco si el objetivo está a más de 30° del pecho. tilt: ladea la cabeza a su derecha, en
    grados; de 4 a 8 da curiosidad o ternura. Para que se vea la cara en una conversación: primero head a un punto
    entre el otro y la cámara (eyes=False), y luego los ojos al otro (head=False). head_angle_off alto (>40) indica que debe girarse el personaje entero.
    """
    return dump(call("look_at", id=id, head=head, eyes=eyes, body=body, tilt=tilt, **goal(target_id, body_part, point, None)))


@mcp.tool()
def set_expression(
    id: int, expression: Literal[*EXPRESSIONS] | None = None,
    eyebrows: Literal[*EYEBROWS] | None = None, eyes: Literal[*EYES] | None = None, mouth: Literal[*MOUTHS] | None = None,
    eyes_open: Rate = None, mouth_open: Rate = None, blush: Rate = None,
    tears: Annotated[int, Field(ge=0, le=3)] | None = None, blink: bool | None = None,
) -> str:
    """Cambia la cara: parte de expression (si se da) y ajusta encima lo demás. Lo omitido queda igual.

    La boca clenched_teeth, shout, laugh, etc. solo se nota con mouth_open mayor que 0. Para mezclas y matices, detail_face.
    expression quita los matices de detail_face; cambiar solo ojos, cejas o boca quita la mezcla de esa parte.
    """
    values = dict(EXPRESSIONS[expression]) if expression else {}
    values |= {k: v for k, v in dict(eyebrows=eyebrows, eyes=eyes, mouth=mouth, eyes_open=eyes_open,
                                     mouth_open=mouth_open, blush=blush, tears=tears, blink=blink).items() if v is not None}
    if not values:
        raise ToolError("Indica expression o algún ajuste.")
    for key, table in (("eyebrows", EYEBROWS), ("eyes", EYES), ("mouth", MOUTHS)):
        if key in values:
            values[key] = table[values[key]]
    call("face", id=id, **values)
    if expression and (now := managed(id)):
        call("set_bones", continued=True, id=id, reset=",".join(now))
    return "ok"


def managed(id: int) -> list[str]:
    """Huesos de los controles de detail_face que ahora están cambiados."""
    return [b for b in (path.rsplit("/", 1)[-1] for path in character(id).get("bone_edits", {})) if b in faces.BONES]


Weights = dict[str, Annotated[float, Field(ge=0, le=1)]]
Adjust = dict[Literal[*faces.SLIDERS], Annotated[float, Field(ge=-1.5, le=1.5)]]


def shares(part: str, table: dict[str, int], weights: dict[str, float]) -> str:
    """Pesos que suman 1: si no llegan, el resto es neutral; si se pasan, se reparten."""
    if unknown := set(weights) - set(table):
        raise ToolError(f"{part} no tiene: {', '.join(sorted(unknown))}. Opciones: {', '.join(table)}")
    mix = {table[k]: v for k, v in weights.items() if v > 0}
    total = sum(mix.values())
    if total < 1: mix[table["neutral"]] = mix.get(table["neutral"], 0) + 1 - total
    return ";".join(f"{n},{v / max(total, 1):.4f}" for n, v in mix.items() if v > 1e-4)


@mcp.tool()
def detail_face(
    id: int, nuance: Literal[*faces.NUANCES] | None = None,
    eyes: Weights | None = None, eyebrows: Weights | None = None, mouth: Weights | None = None,
    eyes_open: Rate = None, mouth_open: Rate = None, blush: Rate = None, tears: Annotated[int, Field(ge=0, le=3)] | None = None,
    adjust: Adjust | None = None, live: bool = False,
) -> str:
    """Expresión detallada: mezcla varias a la vez y afina cejas, párpados, iris y labios, cada lado por separado (con KKPE).

    nuance: matiz ya hecho; lo demás lo cambia encima. eyes, eyebrows y mouth: pesos con los nombres de set_expression, p. ej.
    eyebrows={"sad": .6, "angry": .3}; lo que falte hasta 1 es neutral. Lo omitido queda igual.
    adjust: controles de -1 a 1, solos o con _left / _right (lados del personaje): brow_height, brow_inner, brow_outer, brow_together,
    upper_lid (+ abre), lower_lid (+ entorna), iris_size, mouth_corner (+ sonríe), mouth_width; y upper_lip, lower_lip (+ sube),
    mouth_shift (+ a su izquierda), mouth_tilt. Cada llamada con adjust sustituye a los anteriores; {} los quita. ±0.3 a 0.6 es natural.
    La mezcla queda fija y se guarda con la escena. live=True la deja viva para que parpadee y hable, pero se pierde al reabrir;
    add_idle y add_speech la sueltan solos. Mira el resultado con frame_shot de primer plano. Un solo undo.
    """
    base = dict(faces.NUANCES[nuance]) if nuance else {}
    given = dict(eyes=eyes, eyebrows=eyebrows, mouth=mouth, eyes_open=eyes_open, mouth_open=mouth_open, blush=blush, tears=tears)
    if nuance: base = {"eyes": {}, "eyebrows": {}, "mouth": {}, "eyes_open": 1.0, "mouth_open": 0.0, "blush": 0.0, "tears": 0, "adjust": {}} | base
    want = base | {k: v for k, v in given.items() if v is not None}
    if nuance and adjust: want["adjust"] = base["adjust"] | adjust
    elif adjust is not None: want["adjust"] = adjust
    if not want:
        raise ToolError("Indica nuance o algún ajuste.")
    mixes = {k: shares(k, table, want[k]) for k, table in (("eyes", EYES), ("eyebrows", EYEBROWS), ("mouth", MOUTHS)) if k in want}
    values = {k: want[k] for k in ("eyes_open", "mouth_open", "blush", "tears") if k in want}

    def work():
        # Fijar los ojos a medio parpadeo los dejaría entornados.
        if "eyes" in mixes and not live: values["blink"] = False
        if values: call("face", continued=True, id=id, **values)
        if mixes: call("mix_face", continued=True, id=id, live=live, **mixes)
        if "adjust" in want:
            old = managed(id)
            if old or want["adjust"]:
                call("set_bones", continued=True, id=id, reset=",".join(old) or None, targets=faces.targets(want["adjust"]) or None)
    once(work, seek=False)
    return "ok"


PRIVATE = re.compile(r"_(ana|kokan|dan|bnip|bust|siri|vagina)|sexface|vagina", re.I)


def rig_meshes(id: int) -> dict[str, dict]:
    """Mallas con blend shapes que se pueden tocar: en un personaje, cara, pelo, ropa y accesorios."""
    person = "face" in thing(id)
    return {m: d for m, d in call("shapes", id=id).items() if not person or re.search("/cf_j_head/|ct_|ca_slot", d["path"])}


def thing(id: int) -> dict:
    """Un personaje o ítem de la escena."""
    o = next((o for o in call("dump")["objects"] if o["id"] == id), None)
    if not o or o["kind"] not in ("character", "item"):
        raise ToolError(f"{id} no es un personaje ni un ítem de la escena.")
    return o


@mcp.tool()
def get_kkpe_rig(id: int, query: str = "", part: Literal["face", "accessories", "clothes", "body"] = "face") -> str:
    """Blend shapes y huesos de un personaje o de un ÍTEM para set_kkpe_rig y animate_kkpe_rig, y los cambios ya hechos con KKPE.

    part (solo personajes): qué huesos listar; el pelo suele estar en accessories. En un ítem salen todos. query filtra por nombre ("mayuge", "Mouth").
    Mallas de la cara: cf_O_face (ojos eye_face.*, boca kuti_face.*), cf_O_mayuge (cejas), cf_O_eyeline (pestañas), cf_O_tooth, o_tang (lengua)...
    _op es la forma con el ojo o la boca abiertos y _cl cerrados. at: posición en mm desde la base de la cabeza, o desde el origen del ítem.
    """
    o, word = thing(id), query.lower()
    person = "face" in o
    shapes = {m: {"active": d["active"], "names": [n for n in d["names"] if (word in n.lower() or word in m.lower()) and not PRIVATE.search(n)]}
              for m, d in rig_meshes(id).items()}
    found = call("face_bones", id=id, query=query, **({} if part == "face" else {"under": "*"}))["bones"]
    where = {"face": lambda b: b["name"].lower().startswith("cf_j_") and "ca_slot" not in b["path"], "accessories": lambda b: "ca_slot" in b["path"] or "ct_hair" in b["path"],
             "clothes": lambda b: "ct_clothes" in b["path"] or "_sk_" in b["name"], "body": lambda b: b["name"].startswith("cf_") and "ca_slot" not in b["path"]}[part]
    found = [b for b in found if b["path"] and not PRIVATE.search(b["name"]) and (not person or where(b))]
    long = person and part in ("accessories", "clothes") or len({b["name"] for b in found}) < len(found)  # nombres repetidos: hace falta la ruta
    return dump({"shapes": {m: d for m, d in shapes.items() if d["names"]}, "edited": {k: o[k] for k in ("shapes", "bone_edits") if o.get(k)},
                 "bones": [{"name": b["path"] if long else b["name"], "at": b["at"]} for b in found[:120]],
                 **({"note": f"{len(found) - 120} huesos más: filtra con query"} if len(found) > 120 else {})})


class ShapeValue(BaseModel):
    mesh: str = Field(description="Malla de get_kkpe_rig, p. ej. cf_O_face")
    name: str
    weight: Annotated[float, Field(ge=-100, le=200)] = Field(description="100 es la forma completa")


class BoneChange(BaseModel):
    bone: str = Field(description="Nombre de get_kkpe_rig, o su ruta si hay repetidos")
    move: Vec3 | None = Field(None, description="Milímetros. En la cara y el pelo: [+ a su derecha, + arriba, + adelante]; en lo demás, ejes del hueso padre")
    turn: Vec3 | None = Field(None, description="Grados sobre esos mismos ejes")
    scale: Vec3 | None = Field(None, description="Multiplica el tamaño original")


def bone_text(bones: list[BoneChange]) -> str | None:
    text = lambda v: vec(v) if v else ""
    return ";".join(f"{b.bone}:{text(b.move)}:{text(b.turn)}:{text(b.scale)}" for b in bones) or None


def check_rig(id: int, shapes: list[ShapeValue], bones: list[BoneChange]) -> dict[str, dict]:
    known = rig_meshes(id)
    if wrong := {v.mesh for v in shapes} - set(known):
        raise ToolError(f"No están esas mallas: {', '.join(sorted(wrong))}; mira get_kkpe_rig.")
    if wrong := [v.name for v in shapes if v.name not in known[v.mesh]["names"] or PRIVATE.search(v.name)] + [b.bone for b in bones if PRIVATE.search(b.bone)]:
        raise ToolError(f"No se puede cambiar: {', '.join(wrong)}; mira get_kkpe_rig.")
    return known


@mcp.tool()
def set_kkpe_rig(id: int, shapes: list[ShapeValue] = [], bones: list[BoneChange] = [], reset: bool = False) -> str:
    """Modo avanzado de KKPE en un personaje o un ÍTEM: fija blend shapes y mueve, gira o escala cualquier hueso (peinado, ropa, piezas de un ítem).

    Para la cara prueba antes detail_face; para la postura, set_fk. Los huesos se miden desde su estado original, así que repetir no acumula.
    Un hueso con física (list_physics) vuelve a su sitio: congélalo antes con set_physics(feel="frozen").
    Un blend shape fijado manda sobre la expresión y el parpadeo y se SUMA a las formas activas: para sustituir una, pon también la activa a 0.
    reset=True quita antes todos los blend shapes y huesos cambiados con KKPE, también a mano. Se guarda con la escena.
    """
    if not (shapes or bones or reset):
        raise ToolError("Indica shapes, bones o reset.")
    known, edited = check_rig(id, shapes, bones), thing(id)

    def work():
        if reset:
            for mesh in set(known) & set(edited["shapes"]): call("set_shapes", continued=True, id=id, reset=mesh)
        if shapes: call("set_shapes", continued=True, id=id, values=";".join(f"{v.mesh}|{v.name}|{v.weight:g}" for v in shapes))
        if bones or reset: call("set_bones", continued=True, id=id, reset="*" if reset else None, targets=bone_text(bones))
    once(work, seek=False)
    now = thing(id)
    return dump({"shapes": now["shapes"], "bones": now["bone_edits"]})


class RigKey(BaseModel):
    time: Annotated[float, Field(ge=0)]
    shapes: list[ShapeValue] = []
    bones: list[BoneChange] = []


@mcp.tool()
def animate_kkpe_rig(id: int, keys: Annotated[list[RigKey], Field(min_length=1)], duration: Annotated[float, Field(gt=0, le=600)] | None = None,
                     loop: bool = True, ease: Literal[*an.EASES] = "smooth") -> str:
    """Anima huesos y blend shapes de un personaje o un ÍTEM: abrir una tapa, girar una rueda, mover una oreja o una cola, una mueca concreta.

    Cada clave dice cómo está lo que menciona en ese instante, medido desde su estado original; un cambio vacío (solo bone) es el original.
    loop añade al final la primera clave. Un giro mayor de 180° necesita claves intermedias. duration: por defecto la de la animación que haya.
    No sirve para lo que mueven la física, add_keys o las expresiones. Pistas mcp:rig ...; clear_tracks(name="rig") las quita. Un solo undo.
    """
    keys = sorted(keys, key=lambda k: k.time)
    known = check_rig(id, [v for k in keys for v in k.shapes], [b for k in keys for b in k.bones])
    state, end = thing(id), max(k.time for k in keys)
    if end == 0 and not loop: raise ToolError("Hace falta alguna clave después del instante 0; para algo fijo usa set_kkpe_rig.")
    length = max(duration or 0, timeline()["duration"]) if mine(timeline()) else duration or end + .5
    if end > length: raise ToolError(f"La última clave cae después del final ({length:g} s).")
    used = sorted({b.bone for k in keys for b in k.bones})

    def work():
        out, names = [], ",".join(used)
        if used:
            poses = []
            for k in keys:
                if not k.bones: continue
                call("set_bones", continued=True, id=id, reset=names, targets=bone_text(k.bones))
                poses.append((k, call("bone_locals", id=id, bones=names)))
            call("set_bones", continued=True, id=id, reset="*", raw=True, targets=raw_bones(state["bone_edits"]) or None)
            for bone in used:
                for kind, what in (("bonePos", "position"), ("boneRot", "rotation"), ("boneScale", "scale")):
                    values = [(k.time, p[bone][what]) for k, p in poses if any(b.bone == bone for b in k.bones)]
                    if not still(values, 1e-6) or len(values) == 1 and any(getattr(b, {"position": "move", "rotation": "turn"}.get(what, what)) for k in keys for b in k.bones if b.bone == bone):
                        out.append(rig_track(kind, values, id, poses[0][1][bone]["path"], bone.rsplit("/", 1)[-1], loop, length, ease))
        for mesh, name in sorted({(v.mesh, v.name) for k in keys for v in k.shapes}):
            values = [(k.time, v.weight) for k in keys for v in k.shapes if (v.mesh, v.name) == (mesh, name)]
            out.append(rig_track("lastBlendShape", values, id, (known[mesh]["path"], known[mesh]["names"].index(name)), name, loop, length, ease))
        if not out: raise ToolError("Nada cambia entre las claves.")
        call("tl_load", continued=True, xml=an.document(out, length))
        return len(out)
    made = once(work)
    call("tl_seek", time=0)
    return dump({"tracks": made, "duration": length})


def rig_track(kind, values, id, path, name, loop, length, ease) -> str:
    if loop and values[-1][0] < length: values = values + [(length, values[0][1])]
    return an.track(kind, values, id, path, f"rig {name}", an.EASES[ease], owner="KKPE")


# --- física ---
Kind = Literal["hair", "clothes", "accessory", "item"]


def moving(id: int, kinds: list[str] | None, names: list[str] | None = None) -> dict[str, dict]:
    """Mechones, telas y colgantes con física, por ruta."""
    all_ = {p: d | {"path": p} for p, d in call("physics", id=id).items()}
    out = {p: d for p, d in all_.items() if (kinds is None or d["kind"] in kinds) and (names is None or d["bone"] in names or p in names)}
    if names and (lost := [n for n in names if not any(n in (p, d["bone"]) for p, d in out.items())]):
        raise ToolError(f"No tienen física: {', '.join(lost)}. Opciones: {', '.join(sorted({d['bone'] for d in all_.values()}))}")
    return out


@mcp.tool()
def list_physics(id: int) -> str:
    """Mechones, telas y colgantes con física de un personaje o ítem: nombre, tipo, largo en cm y lo cambiado con set_physics o set_wind.

    active=false: está apagada; en la falda es lo normal mientras drape_skirt o el FK la colocan.
    """
    thing(id)
    return dump([{"strand": d["bone"], "path": p, "kind": d["kind"], "cm": round(d["length"] * 100), "active": d["active"], **({"edited": d["edited"]} if "edited" in d else {})}
                 for p, d in moving(id, None).items()])


@mcp.tool()
def set_physics(
    ids: list[int] | None = None, feel: Literal["normal", *physics.FEELS] | None = None, parts: list[Kind] | None = None, strands: list[str] | None = None,
    damping: Rate = None, elasticity: Rate = None, stiffness: Rate = None, inertia: Rate = None, weight: Rate = None, radius: Annotated[float, Field(ge=0, le=.2)] | None = None,
    pull: Vec3 | None = None,
) -> str:
    """Cómo se mueve el pelo, la ropa suelta y los colgantes (física de KKPE). ids: null = todos los personajes.

    feel: normal (de fábrica), floaty (ligero, casi bajo el agua), soft, wet (pesado y caído), stiff (apenas se mueve), frozen (sin física: la forma original del peinado o la prenda).
    parts: por defecto pelo, ropa y accesorios. strands: solo esos, de list_physics. Lo demás afina encima: damping frena, elasticity tira hacia su forma,
    stiffness la conserva, inertia sigue al cuerpo sin balancearse, weight mezcla con la forma fija, radius separa del cuerpo (m) y
    pull es una tracción constante hacia [x, y, z] del mundo; 0.003 ya se nota. Para viento, set_wind. Se guarda con la escena. Un solo undo.
    """
    own = {k: v for k, v in dict(damping=damping, elasticity=elasticity, stiffness=stiffness, inertia=inertia, weight=weight, radius=radius, gravity=pull).items() if v is not None}
    if not feel and not own: raise ToolError("Indica feel o algún valor.")
    values = physics.FEELS.get(feel, {}) | own
    ids = everyone(ids)

    def work():
        done = {}
        for id in ids:
            chosen = moving(id, parts, strands)
            if not chosen: continue
            if feel:  # parte de los valores de fábrica, pero sin parar el viento
                call("set_physics", continued=True, id=id, reset=";".join(chosen))
            wind = {p: {"force": d["edited"]["force"]} for p, d in chosen.items() if feel and "force" in d.get("edited", {})}
            if text := physics_text({p: values | wind.get(p, {}) for p in chosen}): call("set_physics", continued=True, id=id, targets=text)
            done[id] = {"strands": len(chosen), **({"off": n} if (n := sum(not d["active"] for d in chosen.values())) else {})}
        if not done: raise ToolError("No hay nada con física ahí.")
        return done
    return dump(once(work, seek=False))


@mcp.tool()
def fix_clipping(
    ids: list[int] | None = None, parts: list[Kind] | None = None, touch: list[Literal["self", "others", "floor"]] = ["self", "others"],
    thicken: bool = True, reset: bool = False,
) -> str:
    """Evita que el pelo, los colgantes y la ropa suelta atraviesen el cuerpo, con los colisionadores de KKPE. ids: null = todos los personajes.

    touch: self = que choquen con sus propias manos, brazos y muslos (de fábrica no lo hacen); others = con los personajes que tengan al alcance; floor = con el suelo
    bajo sus pies, para melenas o faldas que llegan abajo. thicken: separa del cuerpo los mechones que sigan hundidos, midiendo cada uno.
    Úsalo con la postura y la ropa ya puestas, también antes de animar: después el pelo sigue chocando solo. Lo que empeora se deja como estaba.
    sunk_cm: cuánto se hunden, sumando los puntos de todos los mechones, antes y después. left: los que siguen hundidos y por qué; retócalos con set_physics(strands, radius) o
    set_kkpe_rig. Una falda colocada con FK no tiene física (still): usa drape_skirt. reset: quita todo lo que puso. Se guarda con la escena. Un solo undo.
    """
    ids = everyone(ids)
    people = [o["id"] for o in call("dump")["objects"] if o["kind"] == "character"]

    def thick(id, sizes): call("set_physics", continued=True, id=id, targets=physics_text({p: {"radius": r} for p, r in sizes.items()}))

    def clean(id, found):
        call("set_links", continued=True, id=id, off="*")
        if old := {p: d["edited"] for p, d in found.items() if "radius" in d.get("edited", {})}:
            call("set_physics", continued=True, id=id, reset=";".join(old))
            if keep := physics_text({p: {k: v for k, v in e.items() if k != "radius"} for p, e in old.items()}): call("set_physics", continued=True, id=id, targets=keep)

    def work():
        live, still, cols = {}, {}, {i: call("colliders", id=i) for i in people}
        for id in ids:
            found = moving(id, parts)
            if reset: clean(id, found)
            live[id] = {p: d for p, d in found.items() if d["active"]}
            still[id] = len(found) - len(live[id])
        if reset: return {"reset": ids}
        depth = lambda who=ids: {id: {p: physics.sunk(v) for p, v in call("strand_depth", id=id).items() if p in live[id]} for id in who if live[id]}
        ids[:] = [id for id in ids if live[id]]
        if not ids: raise ToolError("Ahí no hay pelo, ropa ni colgantes con la física encendida.")
        for id in ids: call("set_links", continued=True, id=id, wake=True)  # Performancer puede tenerlos congelados a medio caer
        time.sleep(1.2)
        first = depth()
        added = {id: {} for id in ids}
        for id in ids:
            for p, d in live[id].items():
                if new := physics.reachable(d, cols[id], {i: c for i, c in cols.items() if i != id}, id, set(touch)): added[id][p] = new
            if on := ";".join(f"{p}>{c}" for p, l in added[id].items() for c in l): call("set_links", continued=True, id=id, on=on)
        time.sleep(1.2)
        now = best = depth()
        for id in ids:  # un colisionador puede empujar un mechón hacia dentro de otra parte
            worse = [p for p in added[id] if now[id][p] > first[id][p] + .5]
            if off := ";".join(f"{p}>{c}" for p in worse for c in added[id].pop(p)):
                call("set_links", continued=True, id=id, off=off)
                time.sleep(.8)
                best |= depth([id])
        sizes = {id: {p: d["radius"] for p, d in live[id].items()} for id in ids}
        for _ in range(3 if thicken else 0):
            tried = {id: {p: min(.06, sizes[id][p] + max(.004, min(.02, v / 100))) for p, v in best[id].items() if v > .3 and sizes[id][p] < .06} for id in ids}
            tried = {id: t for id, t in tried.items() if t}
            if not tried: break
            for id, t in tried.items(): thick(id, t)
            time.sleep(1)
            now = depth(list(tried))
            for id, t in tried.items():
                back = {p: sizes[id][p] for p in t if now[id][p] > best[id][p] * .85}
                if back: thick(id, back)
                sizes[id] |= {p: r for p, r in t.items() if p not in back}
            time.sleep(.6)
            best |= depth(list(tried))
        # Un mechón puede tardar en resbalar hacia donde no debe: lo que acabe peor que al principio vuelve a como estaba.
        time.sleep(.8)
        best, slow = depth(), False
        for id in ids:
            if worse := [p for p in live[id] if best[id][p] > first[id][p] + .5 and (p in added[id] or sizes[id][p] != live[id][p]["radius"])]:
                slow = True
                if off := ";".join(f"{p}>{c}" for p in worse for c in added[id].pop(p, [])): call("set_links", continued=True, id=id, off=off)
                if back := {p: live[id][p]["radius"] for p in worse if sizes[id][p] != live[id][p]["radius"]}: thick(id, back); sizes[id] |= back
                call("set_links", continued=True, id=id, rest=";".join(worse))
        if slow:
            time.sleep(1)
            best = depth()
        total = lambda t: round(sum(t.values()), 1)
        return {"characters": {id: {
            "sunk_cm": [total(first[id]), total(best[id])], "linked": len(added[id]),
            "thicker": sum(sizes[id][p] != d["radius"] for p, d in live[id].items()), **({"still": still[id]} if still[id] else {}),
            **({"left": {live[id][p]["bone"]: round(v, 1) for p, v in best[id].items() if v > .5}} if any(v > .5 for v in best[id].values()) else {}),
        } for id in ids}}
    return dump(once(work, seek=False))


def everyone(ids: list[int] | None) -> list[int]:
    if ids is None: ids = [o["id"] for o in call("dump")["objects"] if o["kind"] == "character"]
    for id in ids: thing(id)
    if not ids: raise ToolError("No hay personajes en la escena.")
    return ids


@mcp.tool()
def set_wind(
    strength: Annotated[float, Field(ge=0, le=2)], toward: Literal["left", "right", "away", "toward", "up"] = "right", ids: list[int] | None = None,
    gusts: Rate = .6, animate: bool = False, duration: Annotated[float, Field(ge=2, le=60)] | None = None, seed: int = 1,
) -> str:
    """Viento sobre el pelo, los colgantes y la ropa con física, con KKPE. ids: null = todos los personajes; también sirve un ítem con física.

    strength: 0.15 brisa, 0.4 viento, 1 vendaval; 0 lo quita. toward: hacia dónde sopla visto en la imagen actual (toward = hacia la cámara).
    animate=False: viento constante, para una imagen fija. animate=True: ráfagas (gusts) en Timeline que cierran con el bucle y recorren la escena de un personaje
    a otro; se pone con add_idle ya hecho o solo, usa la duración que haya y sale en export_video. Las faldas colocadas con FK no se mueven (still).
    Pistas mcp:viento ...; repetirlo sustituye al anterior. Un solo undo.
    """
    ids, info = everyone(ids), timeline()
    way = physics.direction(toward, call("scene")["camera"]["rotation"][1])

    def work():
        done, tracks = {}, []
        length = info["duration"] if [t for t in mine(info) if not t["alias"].startswith("mcp:viento ")] else duration or (info["duration"] if mine(info) else 6.0)
        for id in ids:
            call("tl_clear", continued=True, alias="mcp:viento ", id=id)
            found = moving(id, None)
            if old := {p: d["edited"] for p, d in found.items() if "force" in d.get("edited", {})}:
                call("set_physics", continued=True, id=id, reset=";".join(old))
                if keep := physics_text({p: {k: v for k, v in e.items() if k != "force"} for p, e in old.items()}): call("set_physics", continued=True, id=id, targets=keep)
            live = {p: d for p, d in found.items() if d["active"]}
            if strength and live:
                call("set_physics", continued=True, id=id, targets=physics_text({p: {"force": physics.force(d, way, strength)} for p, d in live.items()}))
                if animate:
                    # Los mechones largos llevan ráfagas; en los cortos no se notaría.
                    for d in sorted(live.values(), key=lambda d: -d["length"])[:24]:
                        tracks.append(an.track("dynamicBoneForce", physics.gusts(d, way, strength, gusts or 0, length, seed), id, d["path"], f"viento {d['bone']}", an.LINEAR, owner="KKPE"))
            done[id] = {"moved": len(live) if strength else 0, **({"still": n} if (n := len(found) - len(live)) else {})}
        if tracks: call("tl_load", continued=True, xml=an.document(tracks, length))
        return {"characters": done, **({"tracks": len(tracks), "duration": length} if tracks else {})}
    out = once(work, seek=animate)
    if animate: call("tl_seek", time=0)
    return dump(out)


@mcp.tool()
def fix_joints(ids: list[int] | None = None, hips: bool = True, feet: bool = True) -> str:
    """Corrige con KKPE la deformación de caderas y tobillos en piernas muy dobladas, cruzadas o pies muy girados. ids: null = todos los personajes.

    False lo desactiva. No cambia la postura, solo cómo se dobla la malla; compara con capture. Se guarda con la escena. Un solo undo.
    """
    ids = everyone(ids)
    def work():
        for id in ids: call("set_joints", continued=True, id=id, crotch=hips, leftFoot=feet, rightFoot=feet)
    once(work, seek=False)
    return "ok"


@mcp.tool()
def set_hand(id: int, side: Literal["left", "right"], pose: Literal[*HANDS]) -> str:
    """Pose de los dedos. Para sujetar algo: grip_tight (lápiz), grip (mango), grip_loose (vaso), pinch (papel)."""
    return dump(call("hand", id=id, side=side, pattern=HANDS[pose]))


@mcp.tool()
def attach(
    id: int, parent_id: int, point: Literal[*ATTACH_POINTS] | None = None, keep_place: bool = False,
    upright: bool = False, position: Vec3 | None = None, rotation: Vec3 | None = None, scale: Vec3 | None = None,
) -> str:
    """Sujeta un ítem o luz a un personaje (con point) o a otro ítem o carpeta, para que se mueva con él.

    position y rotation pasan a ser locales al punto de sujeción (por defecto, cero). keep_place=True lo deja
    donde está. Para un objeto en la mano: coloca la mano con reach, luego set_hand y attach con upright=True, que lo
    centra en el agarre y lo deja vertical; ahí position y rotation son ajustes en ejes del personaje.
    """
    return dump(call("attach", id=id, parent_id=parent_id, point=point and ATTACH_POINTS[point], keep_place=keep_place,
                     upright=upright, position=position, rotation=rotation, scale=scale))


@mcp.tool()
def detach(id: int) -> str:
    """Suelta un objeto sujeto y lo deja donde está."""
    return dump(call("detach", id=id))


@mcp.tool()
def add_light(
    kind: Literal["directional", "point", "spot"], position: Vec3 | None = None, rotation: Vec3 | None = None,
    color: Color = None, intensity: float | None = None, range: float | None = None,
    spot_angle: float | None = None, shadow: bool | None = None,
) -> str:
    """Agrega una luz. CharaStudio limita cuántas admite. rotation orienta directional y spot."""
    return dump(call("add_light", no={"directional": 0, "point": 1, "spot": 2}[kind], position=position, rotation=rotation,
                     color=color, intensity=intensity, range=range, spot_angle=spot_angle, shadow=shadow))


@mcp.tool()
def set_light(
    id: int, position: Vec3 | None = None, rotation: Vec3 | None = None, color: Color = None,
    intensity: float | None = None, range: float | None = None, spot_angle: float | None = None, shadow: bool | None = None,
) -> str:
    """Ajusta una luz existente. Lo que no se indique queda igual."""
    return dump(call("set_light", id=id, position=position, rotation=rotation, color=color, intensity=intensity,
                     range=range, spot_angle=spot_angle, shadow=shadow))


@mcp.tool()
def set_effects(
    filter_no: int | None = None, filter_strength: Annotated[float, Field(ge=0, le=1)] | None = None,
    grade: list[float] | None = None, time: Literal["day", "evening", "night"] | None = None, bloom: bool | None = None,
    bloom_intensity: float | None = None, bloom_threshold: float | None = None, depth_of_field: bool | None = None,
    focal_size: float | None = None, aperture: float | None = None, vignette: bool | None = None,
    occlusion: bool | None = None, occlusion_color: Color = None, fog: bool | None = None, fog_color: Color = None,
    fog_height: float | None = None, fog_start: float | None = None, sun_shafts: bool | None = None,
    line_width: float | None = None, line_darkness: float | None = None, shadow_color: Color = None,
    shadow_density: float | None = None, key_color: Color = None, key_intensity: float | None = None,
    key_rotation: Vec3 | None = None, key_shadow: bool | None = None,
) -> str:
    """Ajusta efectos y la luz principal (key_*, que sigue a la cámara; key_rotation = altura y lado). Devuelve todos.

    Sin argumentos solo los lee. Para un resultado completo usa apply_look y afina con esto. filter_no: de list_filters.
    grade: corrección de toda la imagen [exposición, contraste, saturación, r, g, b]; [] la quita, y sustituye al filtro.
    En el Studio es la carpeta "mcp:color ...": necesita este plugin para verse. time: solo cambia mapas que lo admiten.
    El desenfoque enfoca el target de la cámara; frame_shot lo pone en la cara.
    """
    names = dict(aceNo=filter_no, aceBlend=None if filter_strength is None else 1 - filter_strength,
                 grade=looks.grade(grade) if grade is not None else None,
                 time=None if time is None else ("day", "evening", "night").index(time), enableBloom=bloom, bloomIntensity=bloom_intensity,
                 bloomThreshold=bloom_threshold, enableDepth=depth_of_field, depthFocalSize=focal_size, depthAperture=aperture,
                 enableVignette=vignette, enableAOE=occlusion, aoeColor=occlusion_color, enableFog=fog, fogColor=fog_color,
                 fogHeight=fog_height, fogStartDistance=fog_start, enableSunShafts=sun_shafts, lineWidthG=line_width,
                 lineColorG=line_darkness, ambientShadow=shadow_color, ambientShadowG=shadow_density, key_color=key_color,
                 key_intensity=key_intensity, key_rotation=key_rotation, key_shadow=key_shadow)
    if grade and len(grade) != 6:
        raise ToolError("grade lleva 6 números, o ninguno para quitarla.")
    changes = {k: v for k, v in names.items() if v is not None}
    return dump(call("effects", **changes) if changes else call("get_effects"))


@mcp.tool()
def list_filters() -> str:
    """Filtros de color disponibles (número y nombre) para set_effects."""
    return dump(call("filters"))


look_lights: dict[int, list] = {}  # id -> posición: si no coincide, ese id ya es de otro objeto


@mcp.tool()
def apply_look(
    name: Literal[*looks.LOOKS], subject_id: int | None = None, strength: Annotated[float, Field(ge=0, le=1)] = 1.0,
    side: Literal["auto", "left", "right"] = "auto", dust: bool = False,
) -> str:
    """Aplica un estilo completo de luz y acabado. Encuadra ANTES (frame_shot): las luces se colocan según la cámara.

    side: lado del cuadro por el que entra la luz principal. strength: fuerza de la corrección de color y las luces extra.
    dust: motas de luz flotando alrededor del sujeto; sutil, va bien a contraluz y de noche.
    Repetirlo reemplaza el estilo anterior. Todo se deshace con un solo undo.
    """
    look, scene = looks.LOOKS[name], call("scene")
    cam, chars = scene["camera"], call("shot")
    if not chars:
        raise ToolError("No hay personajes a los que iluminar.")
    subject = next((c for c in chars if c["id"] == subject_id), None) if subject_id is not None else chars[0]
    if subject is None:
        raise ToolError("subject_id no es un personaje visible.")
    pitch, lateral = look["key"]
    flip = side != "auto" and (lateral > 0) != (side == "right")
    fx = looks.BASE | look["fx"]
    call("effects", **fx, grade=looks.grade(look.get("grade"), strength), key_rotation=[pitch, -lateral if flip else lateral, 0])
    here = {o["id"]: o["world_position"] for o in call("dump")["objects"]}
    for old, at in look_lights.items():
        if old in here and math.dist(here[old], at) < .001:
            call("remove", id=old, continued=True)
    look_lights.clear()
    yaw = cam["rotation"][1]
    for kind, around, up, away, color, intensity, reach_ in look["lights"]:
        _, _, f = looks.axes(up, yaw + (around if flip else -around))
        where = looks.add(subject["world"]["face"], f, -away)
        id = call("add_light", continued=True, no={"directional": 0, "point": 1, "spot": 2}[kind], position=where,
                  rotation=[up, yaw + (around if flip else -around), 0], color=color, intensity=intensity * strength,
                  range=reach_, shadow=False)["id"]
        look_lights[id] = where
    if dust:
        where = looks.add(subject["world"]["chest"], looks.axes(0, yaw)[2], .15)
        group, category, no = looks.DUST
        look_lights[call("add_item", continued=True, group=group, category=category, no=no, position=where)["id"]] = where
    return dump({"look": name, "added": list(look_lights)})


@mcp.tool()
def set_clothes(
    id: int, outfit: Annotated[int, Field(ge=0, le=6)] | None = None, indoor_shoes: bool | None = None,
    accessories: dict[int, bool] = {},
) -> str:
    """Cambia el conjunto de la tarjeta (0 a 6), el calzado (interior o exterior) y muestra u oculta accesorios por ranura."""
    now = next((o for o in call("dump")["objects"] if o["id"] == id and o["kind"] == "character"), None)
    if now is None:
        raise ToolError("Ese id no es un personaje.")
    slots = now["clothes"]["accessories"]
    for slot, on in accessories.items():
        if not 0 <= slot < len(slots):
            raise ToolError(f"No existe la ranura {slot}.")
        slots[slot] = int(on)
    return dump(call("set_clothes", id=id, outfit=outfit, shoes=None if indoor_shoes is None else int(not indoor_shoes),
                     accessories=",".join(map(str, slots)) if accessories else None))


@mcp.tool()
def find_maps(query: str = "", offset: int = 0, limit: int = 40) -> str:
    """Busca mapas (escenarios) por nombre, incluidos los de mods."""
    return dump(call("options", kind="maps", query=query or None, offset=offset, limit=limit))


@mcp.tool()
def set_map(map_id: int, position: Vec3 | None = None, rotation: Vec3 | None = None) -> str:
    """Carga un mapa de find_maps (-1 lo quita). position y rotation mueven el mapa, no a los personajes."""
    return dump(call("set_map", no=map_id, position=position, rotation=rotation))


def no_digits(name: str) -> str:
    return re.sub(r"[\s_.(\[]*\d+[)\]]*$", "", name) or name


@mcp.tool()
def find_map_parts(
    query: str = "", in_view: bool = False, near: Vec3 | None = None, radius: Annotated[float, Field(gt=0)] = 5.0,
    min_size: float = 0.0, offset: int = 0, limit: Annotated[int, Field(ge=1, le=100)] = 30,
):
    """Piezas del mapa cargado (árboles, muros, bancos...). Sin argumentos, un resumen: cada nombre, cuántas hay y sus tamaños.

    Los nombres internos dicen poco (ki = árbol, kusa = hierba, isu = banco) o nada: usa in_view=True, que devuelve la vista de la cámara
    con un número (label) sobre cada pieza, de la que más ocupa a la que menos (seen: parte de la imagen). near y radius: las que tocan esa esfera.
    base: centro de su base en el mundo. min_size: su lado mayor, en metros. visible=false: está oculta.
    kind: mesh (malla suelta), group (carpeta con varias piezas; editarla las cambia todas), light, copy (hecha con copy_map_part).
    group: la pieza que la contiene, con cuántas mallas lleva dentro (meshes): un árbol puede ser un tronco con las hojas dentro.
    Para cambiar el árbol entero edita la de fuera.
    fused: fundida con otras; solo se puede ocultar. Para saber qué es algo concreto de la imagen usa pick_map_parts.
    """
    every = call("map_parts", view=in_view)
    by_id = {p["id"]: p for p in (call("map_parts") if in_view else every)}
    inside: dict[int, int] = {}
    for p in by_id.values():
        up = p.get("parent") if p["kind"] == "mesh" else None
        while up in by_id:
            inside[up] = inside.get(up, 0) + 1
            up = by_id[up].get("parent")

    def fits(p):
        size = p.get("size", [0, 0, 0])
        if not all(w in f"{p['name']} {p.get('translated', '')}".lower() for w in query.lower().split()) or max(size) < min_size: return False
        if near is None: return True
        gap = [max(abs(near[k] - p["base"][k] - (size[1] / 2 if k == 1 else 0)) - size[k] / 2, 0) for k in range(3)]
        return math.hypot(*gap) <= radius

    if not query and not in_view and near is None and not min_size:
        names: dict[str, list] = {}
        for p in every:
            if p["kind"] != "group": names.setdefault(no_digits(p["name"]), []).append(p)
        rows = [{"name": n, **({"translated": no_digits(l[0]["translated"])} if "translated" in l[0] else {}), "count": len(l),
                 "largest": [round(x, 1) for x in max((p.get("size", [0, 0, 0]) for p in l), key=max)],
                 "ids": [p["id"] for p in l[:3]]} for n, l in names.items()]
        rows.sort(key=lambda x: -max(x["largest"]))
        return dump({"meshes": sum(p["kind"] == "mesh" for p in every), "names": len(rows), "results": rows[offset:offset + limit]})
    found = [p for p in every if fits(p)]
    found.sort(key=lambda p: -p["seen"] if in_view else math.dist(near, p["base"]) if near else -max(p.get("size", [0])))
    page = found[offset:offset + limit]
    out = []
    for n, p in enumerate(page, offset + 1):
        up = by_id.get(p.get("parent"))
        out.append(({"label": n} if in_view else {}) | {k: [round(x, 2) for x in v] if isinstance(v, list) else round(v, 3) if isinstance(v, float) else v for k, v in p.items() if k != "parent"}
                   | ({"meshes": inside[p["id"]]} if p["id"] in inside else {})
                   | ({"group": {"id": up["id"], "name": up["name"], "meshes": inside.get(up["id"], 0)}} if up else {}))
    text = dump({"total": len(found), "results": out})
    if not in_view: return text
    img = Picture.open(io.BytesIO(base64.b64decode(call("capture", width=1280, height=720)))).convert("RGB")
    draw, font, taken = ImageDraw.Draw(img), ImageFont.load_default(15), []
    for n, p in enumerate(page, offset + 1):
        x, y = p["x"] * 1280, p["y"] * 720
        box = draw.textbbox((x, y), str(n), font=font, anchor="mm")
        while any(box[0] < t[2] and t[0] < box[2] and box[1] < t[3] and t[1] < box[3] for t in taken):  # sin tapar otra etiqueta
            y += 6
            box = draw.textbbox((x, y), str(n), font=font, anchor="mm")
        shift = max(4 - box[0], 0) - max(box[2] - 1276, 0)
        box = [box[0] - 3 + shift, box[1] - 2, box[2] + 3 + shift, box[3] + 2]
        taken.append(box)
        draw.rectangle(box, fill=(0, 0, 0))
        draw.text((x + shift, y), str(n), font=font, fill=(255, 230, 90), anchor="mm")
    data = io.BytesIO()
    img.save(data, "JPEG", quality=88)
    return [Image(data=data.getvalue(), format="jpeg"), text]


@mcp.tool()
def pick_map_parts(points: Annotated[list[Annotated[list[float], Field(min_length=2, max_length=2)]], Field(min_length=1, max_length=8)]) -> str:
    """Dice qué hay en unos puntos [x, y] de la imagen de capture (de 0 a 1, y hacia abajo).

    Por cada punto, hasta tres objetos, del más cercano al más lejano: sirve para mirar a través de cristales, hojas o niebla. inside: las carpetas que lo
    contienen, de dentro afuera. point: sitio exacto del mundo que se ve ahí (si la malla se deja leer), útil para colocar cosas.
    """
    return dump(call("map_pick", points=";".join(f"{x:.4f},{y:.4f}" for x, y in points)))


@mcp.tool()
def edit_map_parts(
    ids: Annotated[list[int], Field(min_length=1)], move: Vec3 | None = None, position: Vec3 | None = None, turn: float | None = None,
    size: Annotated[float, Field(gt=0, le=100)] | None = None, visible: bool | None = None, reset: bool = False,
) -> str:
    """Mueve, gira, escala u oculta piezas del mapa o copias. Todo se deshace con un solo undo y se guarda con la escena.

    move: desplazamiento en metros, en ejes del mundo. position: dónde queda el centro de su base (solo con un id). turn: grados alrededor de su eje vertical.
    size: factor sobre su tamaño de ahora (1.5 = la mitad más grande). Giro y tamaño se aplican a cada pieza sobre su propia base.
    visible=False la oculta; las piezas del mapa no se pueden borrar. reset=True las devuelve, con lo que contengan, a como venían en el mapa (y luego aplica lo demás).
    Una pieza arrastra las que lleva dentro (group, o un tronco con sus hojas): no pases a la vez las dos. Los personajes y objetos apoyados encima no se mueven con ellas.
    """
    if position is not None and len(ids) > 1:
        raise ToolError("position solo admite un id; para varios usa move.")
    if not reset and all(v is None for v in (move, position, turn, size, visible)):
        raise ToolError("Indica qué cambiar: move, position, turn, size, visible o reset.")
    return dump(once(lambda: [call("map_edit", continued=True, id=i, move=move, position=position, turn=turn, size=size, visible=visible,
                                   reset=reset or None) for i in dict.fromkeys(ids)], "edit_map_parts", seek=False))


class Spot(BaseModel):
    position: Vec3 = Field(description="Centro de la base de la copia, en el mundo")
    turn: float = Field(0, description="Grados alrededor de su eje vertical, sobre el giro del original")
    size: float = Field(1, gt=0, le=100, description="Factor sobre el tamaño del original")


@mcp.tool()
def copy_map_part(id: int, places: Annotated[list[Spot], Field(min_length=1, max_length=40)], on_ground: bool = True) -> str:
    """Duplica una pieza del mapa (o una carpeta entera, o una copia) en uno o varios sitios. Un solo undo las quita todas.

    on_ground: ajusta la altura al suelo o superficie que haya bajo cada sitio, desde un metro por encima; ground=false si no encontró ninguna
    legible y se quedó en la altura pedida. Varía turn y size para que no parezcan clones. Las copias se editan con edit_map_parts o set_transform y se quitan con
    remove_object. En el Studio son carpetas "mcp:copia ...": necesitan este plugin y el mismo mapa para verse; no las renombres.
    """
    def work():
        out = []
        for p in places:
            below = call("below", points=vec(p.position), up=1, max=30)[0] if on_ground else None
            new = call("map_copy", continued=True, id=id)["id"]
            at = [p.position[0], below["y"] if below else p.position[1], p.position[2]]
            done = call("map_edit", continued=True, id=new, position=at, turn=p.turn, size=p.size)
            out.append({k: done[k] for k in ("id", "base", "size")} | ({"ground": bool(below)} if on_ground else {}))
        return out
    return dump(once(work, "copy_map_part", seek=False))


@mcp.tool()
def refresh_contacts() -> str:
    """Repite los contactos creados con reach tras mover personajes, torsos o ítems. off_by: lo que falta, en metros."""
    return refresh()


def refresh(first_continued: bool = False) -> str:
    best = call("refresh_contacts", continued=first_continued)
    for _ in range(3):  # contactos mutuos: cada pasada acerca a los dos
        if max(c["off_by"] for c in best) < 0.005:
            break
        best = call("refresh_contacts", continued=True)
    return dump(best)


def framing(chars: list[dict], ids: list[int] | None = None) -> list[str]:
    small = Picture.open(io.BytesIO(base64.b64decode(call("capture", width=320, height=180)))).convert("L")
    shown = [f"{e['id']}: se ve la ropa interior (x={e['x']:.2f}, y={e['y']:.2f}); usa drape_skirt o cambia piernas o encuadre"
             for e in call("exposed") if not ids or e["id"] in ids]
    return looks.warnings(chars, ids) + shown + ["fondo casi vacío: acerca la cámara, cambia el ángulo o añade objetos"] * looks.empty_background(small, chars)


@mcp.tool()
def check_scene(floor: float | None = 0.0) -> str:
    """Busca problemas: cuerpos que se atraviesan, huesos que cruzan ítems, contactos perdidos, codos,
    rodillas o muñecas forzados, falta de equilibrio, rigidez, ojos forzados y pies que flotan o se hunden (floor es la altura del suelo; null lo omite).

    Choques entre cuerpos, manos, asiento y suelas se miden en la piel y el calzado; los cruces con ítems usan solo el eje de cada hueso.
    No ve pelo ni falda. Confirma con capture_views.
    twisted_fingers: dedos girados sobre su eje; rompen los guantes y los nudillos. Corrígelo siempre.
    hands: manos apoyadas en alguien y su distancia (0 toca, negativo se hunde). hand_contact: se hunde, o se queda a punto de tocar; si es a propósito, ignóralo.
    seats: distancia de nalgas y muslos al asiento; hasta -30 mm es normal.
    framing: defectos del encuadre actual (cabezas cortadas, caras tapadas o de espaldas, ropa interior visible).
    animated: personajes con pistas del MCP; su pose cambia al reproducir o exportar vídeo. Para una imagen fija, clear_tracks(id).
    gaze: adónde miran cara y ojos de cada uno, en términos de la imagen; compáralo con lo que se pidió.
    """
    found = call("check", floor=floor)
    chars = call("shot")
    measured(found, chars, floor)
    found["framing"] = framing(chars)
    found["gaze"] = {c["id"]: reference.gaze(c, call("camera")) for c in chars}
    moving = {t.get("object") for t in mine(timeline()) if t["alias"] != "mcp:torso"} & {c["id"] for c in chars}
    if moving: found["animated"] = sorted(moving)
    if len(chars) > 2 and all(g["eyes"] == "a cámara" for g in found["gaze"].values()):
        found["framing"].append("todos miran a cámara: confirma que es lo que se quiere")
    return dump(found)


@mcp.tool()
def undo(steps: Annotated[int, Field(ge=1, le=30)] = 1) -> str:
    """Deshace los últimos cambios hechos con este MCP (hasta 30) y quita lo que agregaron.

    Vuelve la escena al estado previo, así que también revierte lo que se haya movido a mano desde entonces.
    No recupera objetos quitados ni cambia la cámara.
    """
    return dump(call("undo", steps=steps))


@mcp.tool()
def capture_views(
    focus: Vec3 | None = None, radius: float | None = None, yaw: float = 0.0,
    size: Annotated[int, Field(ge=128, le=960)] = 512,
) -> Image:
    """Cuatro vistas en una imagen: frente y lado +X arriba; atrás y cenital abajo. No mueve la cámara.

    Sin focus encuadra a todos los personajes. Para revisar un contacto usa focus y un radius de 0.2 a 0.4.
    yaw gira las cuatro vistas (0 = "frente" es ver a quien mira hacia +Z).
    """
    data = call("capture_views", focus=focus, radius=radius, yaw=yaw, size=size)
    return Image(data=base64.b64decode(data), format="jpeg")


@mcp.tool()
def set_camera(
    target: Vec3 | None = None, rotation: Vec3 | None = None,
    distance: float | None = None, fov: float | None = None, slot: Annotated[int, Field(ge=1, le=10)] | None = None,
) -> str:
    """Mueve la cámara: gira alrededor de target a cierta distancia. Devuelve el estado resultante.

    slot: vuelve a una cámara guardada con la escena; la 1 suele ser la original.
    """
    return dump(call("camera", target=target, rotation=rotation, distance=distance, fov=fov, slot=slot))


@mcp.tool()
def frame_shot(
    kind: Literal[*looks.SHOTS], subject_id: int, other_id: int | None = None, angle: float | None = None,
    pitch: float | None = None, fov: Annotated[float, Field(ge=10, le=60)] = 23, tightness: Annotated[float, Field(ge=.5, le=2)] = 1.0,
    blur_background: bool = False, options: bool = False,
):
    """Encuadra a un personaje: calcula distancia, aire sobre la cabeza y espacio hacia donde mira. Avisa de defectos.

    other_id: segundo personaje en dos_personajes; quien mira en sobre_hombro y primera_persona.
    angle: grados alrededor del sujeto (0 = de frente, positivo a su izquierda); en dos_personajes, 0 = de lado a la pareja, por
    donde abren el cuerpo, y 90 queda detrás de uno. Sin angle prueba varios y elige el
    mejor (caras visibles y sin tapar). options=True devuelve además una hoja con las 6 mejores tomas para comparar.
    tightness > 1 acerca. blur_background desenfoca el fondo, con el foco en la cara.
    """
    chars = {c["id"]: c for c in call("shot")}
    ids = [subject_id] + ([other_id] if other_id is not None else [])
    if any(i not in chars for i in ids):
        raise ToolError("subject_id y other_id deben ser personajes visibles.")
    if other_id is None and kind in ("dos_personajes", "sobre_hombro", "primera_persona"):
        raise ToolError(f"{kind} necesita other_id.")
    me, other = chars[subject_id], chars.get(other_id)
    face, seen, tries = me["world"]["face"], ids, []
    if kind in ("sobre_hombro", "primera_persona"):
        seen = [subject_id]
        eye = other["world"]["face"]
        gap = looks.add(face, eye, -1)
        yaw = looks.yaw_of(gap)
        flat = math.hypot(gap[0], gap[2])
        for side in ((1, -1) if kind == "sobre_hombro" else (0,)):
            r, u, f = looks.axes(0, yaw)
            # Detrás y a un lado de la cabeza de quien mira, o en sus ojos.
            at = looks.add(looks.add(looks.add(eye, f, -.7), r, .42 * side), u, .1) if side else looks.add(eye, f, .1)
            to = looks.add(looks.add(face, r, -.12 * side), [0, 1, 0], -.12)
            d = looks.add(to, at, -1)
            dist = math.sqrt(looks.dot(d, d))
            tries.append({"target": to, "rotation": [math.degrees(math.asin(-d[1] / dist)), looks.yaw_of(d), 0], "distance": dist,
                          "fov": max(fov, 30) if side else max(fov, min(50, math.degrees(2 * math.atan(.42 / flat))))})
    else:
        if other and kind == "dos_personajes":
            # De lado a la línea que los une, por el lado al que abren el cuerpo.
            line = looks.yaw_of(looks.add(other["world"]["face"], face, -1))
            open_ = looks.add(me["body_forward"], other["body_forward"])
            front = min((line + 90, line - 90), key=lambda y: -looks.dot(looks.axes(0, y)[2], open_))
        else:
            front = looks.yaw_of(me["forward"]) * .5 + looks.yaw_of(me["body_forward"]) * .5
            if abs(looks.yaw_of(me["forward"]) - looks.yaw_of(me["body_forward"])) > 180:
                front += 180
        pts = [p for i in ids for p in looks.points(chars[i], kind)]
        middle = [sum(chars[i]["world"]["face"][k] for i in ids) / len(ids) for k in range(3)]
        for a in ([angle] if angle is not None else (0, 20, -20, 38, -38, 55, -55)):
            for p in ([pitch] if pitch is not None else (3, 9)):
                shot = looks.fit(pts, middle, me["forward"] if len(ids) == 1 else None, p, front + 180 + a, fov, 16 / 9)
                shot["distance"] /= tightness
                tries.append(shot)
    ranked = []
    for shot in tries:
        call("camera", **shot)
        info = call("shot")
        ranked.append((looks.score(info, seen), shot, info))
    ranked.sort(key=lambda x: -x[0])
    sheet = None
    if options:
        page = Picture.new("RGB", (1440, 540 if len(ranked) > 3 else 270))
        for i, (_, shot, _) in enumerate(ranked[:6]):
            call("camera", **shot)
            page.paste(Picture.open(io.BytesIO(base64.b64decode(call("capture", width=480, height=270)))), (i % 3 * 480, i // 3 * 270))
        data = io.BytesIO()
        page.save(data, "JPEG", quality=88)
        sheet = Image(data=data.getvalue(), format="jpeg")
    _, shot, info = ranked[0]
    call("camera", **shot)
    if blur_background != call("get_effects")["enableDepth"]:
        call("effects", enableDepth=blur_background, depthFocalSize=.3, depthAperture=.6)
    text = dump({"camera": shot, "warnings": framing(info, seen),
                 **({"options": [{k: s[k] for k in ("target", "rotation", "distance", "fov")} for _, s, _ in ranked[:6]]} if options else {})})
    return [sheet, text] if sheet else text


@mcp.tool()
def screenshot(name: str | None = None, preview: bool = True) -> list:
    """La captura nativa de F11 (plugin Screencap): imagen a tamaño completo, guardada en UserData/cap. Úsala cuando el usuario pida una captura para él.

    Respeta los ajustes de su ventana Shift+F11: resolución, suavizado, transparencia y formato. name: nombre del archivo sin extensión, por defecto el
    de siempre, con la fecha; nunca sobrescribe. preview: devuelve también la imagen reducida. Para revisar mientras montas usa capture, que es más
    rápida y no deja archivos; para las imágenes del juego, export_image.
    """
    if name is not None and not re.fullmatch(r"\w[\w .-]{0,99}(?<![ .])", name):
        raise ToolError("name solo puede tener letras, números, espacios, puntos, guiones y guiones bajos.")
    if name and (used := list((KOIKATSU_DIR / "UserData" / "cap").glob(f"{name}.*"))):
        raise ToolError(f"Ya existe {used[0].name}; usa otro nombre.")
    file = Path(call("screenshot"))
    if name:
        out = file.with_name(name + file.suffix)
        if out.exists(): raise ToolError(f"Ya existe {out.name}; la captura ha quedado como {file.name}.")
        file = file.rename(out)
    data = io.BytesIO()
    with Picture.open(file) as img:
        size = list(img.size)
        if preview:
            img = img.convert("RGB")
            img.thumbnail((960, 960))
            img.save(data, "JPEG", quality=88)
    text = dump({"file": str(file), "size": size, "kb": file.stat().st_size // 1024})
    return [Image(data=data.getvalue(), format="jpeg"), text] if preview else [text]


@mcp.tool()
def capture(
    width: Annotated[int, Field(ge=64, le=1920)] = 960,
    height: Annotated[int, Field(ge=64, le=1920)] = 540,
) -> Image:
    """Captura lo que ve la cámara, sin interfaz ni guías, en el 16:9 de los vídeos. El desenfoque se ve más fuerte cuanto más pequeña es la imagen."""
    return Image(data=base64.b64decode(call("capture", width=width, height=height)), format="jpeg")


class PoseMarks(BaseModel):
    id: int
    at: dict[Literal[*reference.JOINTS], list[float]] = Field(description="Articulación → [x, y] en la referencia, de 0 a 1, y hacia abajo. "
        "L y R son SU izquierda y derecha, no las de la imagen. face es el entrecejo, hand los nudillos, foot la suela bajo el tobillo, hips el centro de la cadera")


@mcp.tool()
def compare_reference(
    path: str | None = None, focus: Annotated[list[float], Field(min_length=4, max_length=4)] | None = None,
    marks: list[PoseMarks] | None = None,
):
    """Pone la imagen de referencia junto a la captura actual, con la misma cuadrícula (0.1 por línea), y mide a cada personaje.

    path: ruta completa de la referencia (png, jpg o webp). Si solo está pegada en el chat, omítelo y compara con la que ves, o pide el archivo.
    focus: [x0, y0, x1, y1] de 0 a 1, para ampliar la misma zona en las dos. Origen arriba a la izquierda.
    cast va de izquierda a derecha de la imagen, con todo descrito como se ve: posición de cara y manos, tronco, piernas, cabeza y ojos. Contrástalo
    dato a dato con la ficha de la referencia.
    marks: dónde está cada articulación en la referencia, por personaje. Da likeness: nota de 0 a 100 y, de mayor a menor, qué segmento está mal girado y
    qué articulación fuera de sitio, con move para pasarlo tal cual a set_ik(relative=True). Marca solo lo que se ve o se deduce bien, amplía con
    focus para afinar y comprueba en la imagen que las líneas caen sobre el dibujo. Se recuerdan para esa ruta: después basta con repetir path.
    La nota no juzga profundidad, manos ni expresión.
    """
    ref = None
    if path:
        try: ref = Picture.open(path).convert("RGB")
        except OSError: raise ToolError(f"No se pudo abrir la imagen: {path}")
    if focus and not (0 <= focus[0] < focus[2] <= 1 and 0 <= focus[1] < focus[3] <= 1):
        raise ToolError("focus debe ser [x0, y0, x1, y1], de 0 a 1 y con x0<x1, y0<y1.")
    ratio = min(3, max(1 / 3, ref.width / ref.height)) if ref else 16 / 9
    w, h = (1600, round(1600 / ratio)) if ratio >= 1 else (round(1600 * ratio), 1600)
    now = Picture.open(io.BytesIO(base64.b64decode(call("capture", width=w, height=h)))).convert("RGB")
    chars = call("shot", aspect=ratio)
    camera = call("camera")
    out = {"aspect": round(ratio, 3), "cast": reference.cast(chars, camera)}
    key, lines = str(path or ""), None
    if marks is not None:
        if any(m.id not in {c["id"] for c in chars} for m in marks): raise ToolError("Todos los id de marks deben ser personajes visibles.")
        if any(len(p) != 2 or not all(-.5 <= v <= 1.5 for v in p) for m in marks for p in m.at.values()): raise ToolError("Cada marca es [x, y], de 0 a 1.")
        marked.setdefault(key, {}).update({m.id: m.at for m in marks})
    if known := {c["id"]: marked[key][c["id"]] for c in chars if c["id"] in marked.get(key, {})}:
        rows = {o["id"]: o for o in call("dump")["objects"] if o["id"] in known}
        found, lines = [], [[], []]
        for c in chars:
            if c["id"] not in known: continue
            r = reference.likeness(known[c["id"]], c, camera, ratio)
            turn = contact.flip(contact.matrix(an.quaternion(rows[c["id"]]["rotation"])))
            for j in r["joints"]:
                if "move" in j: j["move"] = [round(v / rows[c["id"]]["scale"][1], 3) for v in contact.apply(turn, j["move"])]
            found.append(r)
            lines[0].append(known[c["id"]])
            lines[1].append(reference.spots(c))
        out["likeness"] = {"score": round(sum(r["score"] for r in found) / len(found)), "each": found}
    return [Image(data=reference.sheet([ref, now] if ref else [now], focus or [0, 0, 1, 1], lines if ref else None), format="jpeg"), dump(out)]


marked: dict[str, dict[int, dict]] = {}  # marcas de cada referencia, por personaje


class ImageSpot(BaseModel):
    id: int
    x: Annotated[float, Field(ge=0, le=1)] = Field(description="Horizontal en la imagen: 0 izquierda, 1 derecha")
    y: Annotated[float, Field(ge=0, le=1)] | None = Field(None, description="Vertical: 0 arriba, 1 abajo. Omítela si está sentado o de pie sobre algo")
    part: Literal["face", "chest", "hips"] = "face"


@mcp.tool()
def align_to_image(spots: list[ImageSpot], aspect: Annotated[float, Field(ge=.33, le=3)] = 16 / 9) -> str:
    """Mueve personajes para que su cara, pecho o cadera caiga en un punto del encuadre actual, sin cambiar su distancia a la cámara.

    Sirve para repartir un grupo igual que en una referencia: fija antes la cámara y pasa las x medidas en la imagen.
    aspect: ancho/alto de la referencia. Después repite los contactos con refresh_contacts si había.
    """
    seen = {c["id"]: c for c in call("shot", aspect=aspect)}
    if any(s.id not in seen for s in spots): raise ToolError("Todos los id deben ser personajes visibles.")
    if len({s.id for s in spots}) < len(spots): raise ToolError("Indica cada personaje una sola vez.")
    camera = call("camera")
    if any(seen[s.id]["view"][s.part][2] <= 0 for s in spots): raise ToolError("Hay un personaje detrás de la cámara.")

    def work():
        where = {o["id"]: o["position"] for o in call("scene")["objects"]}
        for s in spots:
            move = reference.shift(seen[s.id]["view"][s.part], s.x, s.y, camera, aspect)
            call("transform", id=s.id, position=looks.add(where[s.id], move), continued=True)
        return {c["id"]: c for c in call("shot", aspect=aspect)}
    after = once(work, "align_to_image", seek=False)
    return dump([{"id": s.id, "x": round(after[s.id]["view"][s.part][0], 3), "y": round(1 - after[s.id]["view"][s.part][1], 3)} for s in spots])


@mcp.tool()
def drape_skirt(id: int, length: Literal["short", "long"] = "short", front: Annotated[float, Field(ge=0, le=100)] | None = None,
                bend: Annotated[float, Field(ge=0, le=60)] | None = None) -> str:
    """Coloca la falda de un personaje SENTADO sobre sus muslos, para que no se levante ni la atraviesen las piernas.

    short: hasta la rodilla o menos. long: pasa de las rodillas y cae por delante de las piernas (mejor con las rodillas juntas).
    Una larga se apoya en los muslos, dobla en la rodilla, se recoge hacia las piernas y abre cada costado solo si hace falta para tapar.
    front: grados que sube la parte de delante (en una larga, usa la forma fija antigua). bend: grados que cuelga el bajo de una corta. Sin ellos prueba varios y mide cada uno: tela por
    encima de los muslos y sin ropa interior a la vista desde la cámara actual.
    Los lados de una corta caen por la cadera hasta apoyarse en el muslo o el asiento, según la postura.
    sunk_mm: cuánto queda la tela por debajo de los muslos, de media, antes y después; por encima de 2 los muslos asoman a través de ella.
    loose_mm: hueco medio entre la tela y el muslo; sube con las piernas separadas, porque la tela queda tensa entre ellas.
    covered=False: no bastó; cambia piernas, encuadre o ropa. Úsalo al final, con piernas y cámara puestas: load_pose y blend_pose la sueltan.
    """
    if not call("has_skirt", id=id):
        raise ToolError("Lo que lleva no es una falda suelta (pantalón, falda ceñida…): va pegada al cuerpo y se deforma con los muslos. Si la piel o la "
                        "ropa interior la atraviesan, cruza o levanta menos las piernas.")

    def work():
        skin = call("skin", id=id, bone="cf_j_hips")
        top = skirt.thighs(skin)
        before, seen = skirt.sunk(call("skirt", id=id), top), []
        long = length == "long"

        def put(angles):
            call("set_fk", id=id, continued=True, targets=";".join(f"{k}:{vec(v)}" for k, v in angles.items()))
            return call("skirt", id=id)

        if long and front is None:
            fall, tries = skirt.Fall(skin, call("skirt", id=id)), []

            def score(angles):
                cloth = put(angles)
                uneven, wide, hang, bump = fall.hem(cloth)
                return 100 * sum(fall.touching(cloth).values()) + skirt.sunk(cloth, top)[0] / 4 + 100 * uneven + 30 * wide + 10 * hang + 100 * max(0, bump)
            for gather in (0, 11, 22):
                for middle in (.065, .08):
                    for lift in (0, .02, .035): tries.append((score(fall.long(gather, middle, lift)), gather, middle, lift))
            base = min(tries)[1:]
            for right in range(len(fall.TUCKS)):  # abre cada costado solo lo que haga falta para no destapar a nadie
                for left in range(len(fall.TUCKS)):
                    if max(right, left) > 1 and min(right, left) > 0: continue
                    much = score(fall.long(*base, right, left))
                    shown = sum(e["pixels"] for e in call("exposed"))
                    seen.append((shown, much + right + left, right, left))
            shown, _, right, left = min(seen)
            mean, _, loose = skirt.sunk(put(fall.long(*base, right, left)), top)
            return {"gather": base[0], "sides": [right, left], "sunk_mm": [round(before[0], 1), round(mean, 1)],
                    "loose_mm": [round(before[2]), round(loose)], "covered": not call("exposed", id=id)}

        def test(*shape):
            mean, worst, loose = skirt.sunk(put(poses.skirt(length, *shape)), top)
            # De todas, no solo la suya: una falda larga tapa también a quien tiene al lado.
            shown = sum(e["pixels"] for e in call("exposed"))
            # Lo primero es que no se vea ropa interior (si no hay forma, cuánta se ve pesa con lo demás); después que no asomen los muslos ni se infle la tela (una larga, que caiga).
            score = mean + worst / 20 + (.15 * shape[0] if long else loose / 10) + .02 * sum(shape[2:4]) + shown / 20
            seen.append((shown > 0, score, shape, shown))
        fronts = [front] if front is not None else range(60, 97, 4) if long else (46, 52, 58, 66, 76)
        bends = [bend] if bend is not None else [0] if long else [0, 12, 30]
        for f in fronts:
            for b in bends:
                for rise in [0] if long else [0, 24]: test(f, b, 0, 0, rise)
        f, b, _, _, rise = min(seen)[2]
        if not long:  # afina alrededor de la mejor
            for x, y, z in ((f - 3, b, rise), (f + 3, b, rise), (f, b - 6, rise), (f, b + 6, rise), (f, b, rise - 8), (f, b, rise + 8)):
                if (front is None or x == f) and (bend is None or y == b) and y >= 0: test(x, y, 0, 0, z)
            f, b, _, _, rise = min(seen)[2]
        for tilt in ((8, 0), (16, 0), (0, 8), (0, 16)): test(f, b, *tilt, rise)  # hacia la rodilla más alta
        _, _, shape, shown = min(seen)
        best = poses.skirt(length, *shape)
        cloth, sides = put(best), []
        if not long:  # una larga se abriría sobre los vecinos
            for angles, now, deep in skirt.Fall(skin, cloth).settle(best, put):
                sides.append((sum(e["pixels"] for e in call("exposed")), 50 * deep + skirt.sunk(now, top)[0], len(sides), angles))
            fine = [x[1:] for x in sides if x[0] <= shown]  # la caída de los lados no puede destapar nada
            cloth = put(min(fine)[-1] if fine else best)
        mean, _, loose = skirt.sunk(cloth, top)
        return {"front": shape[0], "bend": shape[1], "sunk_mm": [round(before[0], 1), round(mean, 1)],
                "loose_mm": [round(before[2]), round(loose)], "covered": not call("exposed", id=id)}
    return dump(once(work, "drape_skirt", seek=False))


def scene_file(name: str) -> Path:
    if not re.fullmatch(r"[\w-]{1,60}", name):
        raise ToolError("El nombre solo puede tener letras, números, guiones y guiones bajos.")
    return SCENES / f"{name}.json"


def find_card(char: dict) -> str | None:
    if char.get("card"):
        return char["card"]
    stem = Path(char["card_name"]).stem
    if not stem:
        return None
    hits = [f["path"] for f in call("find_files", kind="character", query=stem, offset=0, limit=200)["results"]]
    exact = [h for h in hits if Path(h).stem == stem]
    return exact[0] if len(exact) == 1 else None


@mcp.tool()
def save_scene(name: str, description: str = "", tags: list[str] = [], ids: list[int] | None = None,
               cards: dict[int, str] = {}, overwrite: bool = False) -> str:
    """Guarda la escena (o solo ids) en scenes/<name>.json, con miniatura, para repetirla o variarla con apply_scene.

    Sirve también como biblioteca de poses: guarda solo los personajes, por ejemplo tags=["pareja", "abrazo"].
    CharaStudio olvida la tarjeta de los personajes al reabrir una escena suya; si notes avisa de ello, repite con
    cards={id: "female/X.png"} (búscala con find_files).
    Con ids guarda solo esos objetos: sin mapa, cámara ni efectos.
    Guarda personajes, ropa visible, poses, contactos, caras, manos, ítems, luces, efectos, mapa (con sus piezas cambiadas y copias) y cámara. No guarda animación,
    carpetas ni animación de ítems: para eso usa save_studio_scene.
    """
    path = scene_file(name)
    if path.exists() and not overwrite:
        raise ToolError(f"Ya existe la escena {name}; usa otro nombre u overwrite=True.")
    state = call("dump")
    objects = [o for o in state["objects"] if o["kind"] in ("character", "item", "light") and (ids is None or o["id"] in ids)]
    if ids is not None and len(objects) != len(set(ids)):
        raise ToolError("Algún id no existe o no es un personaje, ítem o luz.")
    if not objects:
        raise ToolError("No hay nada que guardar.")
    valid = {i for i in cards if any(o["id"] == i and o["kind"] == "character" for o in objects)}
    if valid != set(cards):
        raise ToolError("cards tiene ids que no son personajes de lo que se guarda.")
    for card in cards.values():
        if card not in [f["path"] for f in call("find_files", kind="character", query=Path(card).stem, offset=0, limit=200)["results"]]:
            raise ToolError(f"No existe la tarjeta {card}.")
    alias, notes, counters = {}, [], {}
    for o in objects:
        prefix = {"character": "char", "item": "item", "light": "light"}[o["kind"]]
        counters[prefix] = counters.get(prefix, 0) + 1
        alias[o["id"]] = f"{prefix}{counters[prefix]}"
    out = []
    for o in objects:
        parent = alias.get(o.get("parent"))
        entry = {"alias": alias[o["id"]], "kind": o["kind"], "name": o["name"], "scale": o["scale"],
                 "position": o["position"] if parent else o["world_position"],
                 "rotation": o["rotation"] if parent else o["world_rotation"]}
        if parent:
            entry |= {"parent": parent, "point": o.get("point")}
        if o["kind"] == "character":
            entry["card"] = cards.get(o["id"]) or find_card(o)
            if not entry["card"]:
                notes.append(f"{entry['alias']} ({o['name']}): tarjeta no encontrada; indícala con cards y overwrite=True, o con cast al aplicar")
            keys = ("anime", "anime_time", "fk", "hip", "ankle", "upright", "eyes_look", "eyes_target", "face", "hands",
                    "raw_fk", "raw_ik", "active_ik", "size", "clothes", "shapes", "bone_edits", "physics", "joints")
            if o.get("links"):
                entry["links"] = {p: [f"{alias[int(i)]}|{c}" for i, c in (l.split("|") for l in links) if int(i) in alias] for p, links in o["links"].items()}
        elif o["kind"] == "item":
            keys = ("item", "colors", "shapes", "bone_edits", "physics")
        else:
            keys = ("light_no", "color", "intensity", "range", "spot_angle", "shadow")
        entry |= {k: o[k] for k in keys if k in o}
        out.append(entry)
    contacts = [
        {"char": alias[c["id"]], "target": alias.get(c.get("target_id")), **{k: c[k] for k in ("limb", "bone", "wrist", "rotation") if k in c}}
        for c in state["contacts"] if c["id"] in alias and ("target_id" not in c or c["target_id"] in alias)
    ]
    scene = {"version": 1, "name": name, "description": description, "tags": tags, "objects": out, "contacts": contacts}
    if ids is None:
        scene |= {k: state[k] for k in ("map", "map_position", "map_rotation", "map_edits", "map_copies", "camera")}
        scene["effects"] = call("get_effects")
    if mods := mod_identity(mod_numbers(scene)):
        scene["mods"] = mods
    SCENES.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(scene, ensure_ascii=False, indent=1), encoding="utf-8")
    path.with_suffix(".jpg").write_bytes(base64.b64decode(call("capture", width=640, height=360)))
    return dump({"file": str(path), "objects": [{k: o[k] for k in ("alias", "name")} for o in out], "notes": notes})


@mcp.tool()
def find_scenes(query: str = "") -> str:
    """Busca escenas y poses guardadas con save_scene por nombre, descripción o etiquetas."""
    found = []
    for f in sorted(SCENES.glob("*.json")):
        s = json.loads(f.read_text(encoding="utf-8"))
        text = " ".join([s["name"], s["description"], *s["tags"]]).lower()
        if all(w in text for w in query.lower().split()):
            found.append({"name": f.stem, "description": s["description"], "tags": s["tags"], "has_map": s.get("map", -1) != -1,
                          "characters": {o["alias"]: o["name"] for o in s["objects"] if o["kind"] == "character"},
                          "others": len([o for o in s["objects"] if o["kind"] != "character"])})
    return dump(found)


def place(position: list[float], rotation: list[float], origin: list[float], yaw: float, to: list[float]):
    """Gira un objeto raíz alrededor de origin en Y y lo lleva a to."""
    a = math.radians(yaw)
    x, y, z = (p - o for p, o in zip(position, origin))
    moved = [x * math.cos(a) + z * math.sin(a) + to[0], y + to[1], -x * math.sin(a) + z * math.cos(a) + to[2]]
    return moved, [rotation[0], rotation[1] + yaw, rotation[2]]  # Unity aplica Y al final: basta con sumarlo


@mcp.tool()
def apply_scene(
    name: str, cast: dict[str, int | str] = {}, characters_only: bool = False,
    move: Vec3 | None = None, yaw: float = 0.0, anchor_first: bool = False,
) -> str:
    """Recrea una escena de save_scene AÑADIÉNDOLA a la actual (no borra nada). Todo se deshace con un solo undo.

    cast cambia el reparto: {"char1": 12} usa el personaje ya presente con id 12; {"char2": "female/X.png"} otra tarjeta.
    characters_only: solo personajes y contactos entre ellos, para usarla como pose de grupo.
    anchor_first: char1 (que debe venir en cast con un id) se queda donde está y los demás se colocan a su alrededor.
    move y yaw desplazan y giran todo el conjunto. Con cuerpos de otra talla revisa luego con check_scene.
    """
    path = scene_file(name)
    if not path.exists():
        raise ToolError(f"No existe la escena {name}; mira find_scenes.")
    scene = json.loads(path.read_text(encoding="utf-8"))
    if mods := scene.pop("mods", None):
        table = {int(old): mod_number(who) for old, who in mods.items()}
        if lost := {mods[str(old)]["mod"] for old, now in table.items() if now is None}:
            raise ToolError(f"La escena usa mods que no están instalados: {', '.join(sorted(lost))}")
        scene = renumber(scene, table)
    objects = [o for o in scene["objects"] if o["kind"] == "character" or not characters_only]
    chars = {o["alias"]: o for o in objects if o["kind"] == "character"}
    if unknown := set(cast) - set(chars):
        raise ToolError(f"cast tiene alias que no están en la escena: {', '.join(sorted(unknown))}")
    if missing := [a for a, o in chars.items() if a not in cast and not o["card"]]:
        raise ToolError(f"Indica en cast una tarjeta o id para: {', '.join(missing)}")
    present = {o["id"]: o for o in call("dump")["objects"]}
    used = [v for v in cast.values() if isinstance(v, int)]
    if any(present.get(i, {}).get("kind") != "character" for i in used) or len(used) != len(set(used)):
        raise ToolError("Los id de cast deben ser personajes distintos presentes en la escena.")
    origin, to = [0, 0, 0], move or [0, 0, 0]
    if anchor_first:
        first = next(iter(chars.values()), None)
        if first is None or not isinstance(cast.get(first["alias"]), int):
            raise ToolError("anchor_first necesita que cast asigne un id al primer personaje.")
        now = present[cast[first["alias"]]]
        origin = first["position"]
        to = [a + b for a, b in zip(now["world_position"], to)]
        yaw += now["world_rotation"][1] - first["rotation"][1]

    call("apply_scene", label=sys._getframe().f_code.co_name)  # punto de deshacer
    ids: dict[str, int] = {}
    try:
        pending = list(objects)
        while pending:
            ready = [o for o in pending if not o.get("parent") or o["parent"] in ids]
            if not ready:
                raise ToolError("El archivo de escena tiene objetos con un padre inexistente.")
            for o in ready:
                pending.remove(o)
                ids[o["alias"]] = add_saved(o, ids, cast, origin, yaw, to)
        for o in objects:  # los choques entre personajes, con todos ya puestos
            on = [f"{p}>{ids[who]}|{c}" for p, l in o.get("links", {}).items() for who, c in (x.split("|") for x in l) if who in ids]
            if on: call("set_links", continued=True, id=ids[o["alias"]], on=";".join(on), skip=True)
        links = [c for c in scene["contacts"] if c["char"] in ids and (c["target"] is None or c["target"] in ids)]
        for c in links:
            call("add_contact", continued=True, id=ids[c["char"]], target_id=ids.get(c["target"]), limb=c["limb"],
                 bone=c.get("bone"), wrist=c["wrist"], rotation=c["rotation"])
        off = json.loads(refresh(first_continued=True)) if links else []
        if not characters_only and "map" in scene:
            map_pos, map_rot = place(scene["map_position"], scene["map_rotation"], origin, yaw, to)
            call("set_map", continued=True, no=scene["map"], position=map_pos, rotation=map_rot)
            for e in scene.get("map_edits", []):
                call("map_edit", continued=True, raw=1, **e)
            for c in scene.get("map_copies", []):
                at, rot = place(c["position"], c["rotation"], origin, yaw, to)
                new = call("map_copy", continued=True, path=c["path"], position=at, rotation=rot, scale=c["scale"])["id"]
                if not c["visible"]: call("map_edit", continued=True, id=new, visible=False)
            cam = scene["camera"]
            target, rot = place(cam["target"], cam["rotation"], origin, yaw, to)
            call("camera", target=target, rotation=rot, distance=cam["distance"], fov=cam["fov"])
            if "effects" in scene:
                call("effects", continued=True, **scene["effects"])
    except ToolError as e:
        call("undo", steps=1)
        raise ToolError(f"No se aplicó la escena y se deshizo lo hecho: {e}")
    return dump({"ids": ids, "contacts_off": [c for c in off if c["off_by"] > 0.02]})


def raw_bones(edits: dict[str, dict]) -> str:
    return ";".join(":".join([path, *(",".join(f"{x:.7g}" for x in e[k]) if k in e else "" for k in ("position", "rotation", "scale"))]) for path, e in edits.items())


def physics_text(edits: dict[str, dict]) -> str:
    text = lambda v: vec(v) if isinstance(v, (list, tuple)) else str(int(v)) if isinstance(v, bool) else f"{v:.6g}"
    return ";".join(f"{path}|{name}|{text(v)}" for path, e in edits.items() for name, v in e.items())


def add_kkpe(id: int, o: dict) -> None:
    """Repone los cambios de KKPE guardados; lo que no exista en este cuerpo, peinado o ropa se omite."""
    if values := ";".join(f"{m}|{n}|{w:g}" for m, table in o.get("shapes", {}).items() for n, w in table.items()):
        call("set_shapes", continued=True, id=id, values=values, exact=True, skip=True)
    if edits := o.get("bone_edits"):
        call("set_bones", continued=True, id=id, raw=True, targets=raw_bones(edits))
    if edits := o.get("physics"):
        call("set_physics", continued=True, id=id, targets=physics_text(edits), skip=True)
    if "joints" in o:
        call("set_joints", continued=True, id=id, **o["joints"])


def add_saved(o: dict, ids: dict, cast: dict, origin: list, yaw: float, to: list) -> int:
    where = dict(position=o["position"], rotation=o["rotation"])
    if not o.get("parent"):
        where["position"], where["rotation"] = place(o["position"], o["rotation"], origin, yaw, to)
    if o["kind"] == "character":
        who = cast.get(o["alias"], o["card"])
        id = who if isinstance(who, int) else call("add_character", continued=True, path=who)["id"]
        call("transform", continued=True, id=id, **where, scale=o["scale"])
        call("pose_state", continued=True, id=id, anime=o["anime"], anime_time=o["anime_time"], eyes_look=o["eyes_look"],
             eyes_target=o["eyes_target"], hip=o.get("hip"), ankle=o.get("ankle"), upright=o.get("upright"),
             targets=";".join(f"{b}:{vec(r)}" for b, r in o["fk"].items()) if "fk" in o else None,
             **({"raw_fk": ";".join(f"{b}:{vec(r)}" for b, r in o["raw_fk"].items()),
                 "raw_ik": ";".join(f"{b}:{vec(p)}:{vec(r)}" for b, (p, r) in o["raw_ik"].items()),
                 "active_ik": o["active_ik"], "size": vec(o["size"])} if "raw_fk" in o else {}))
        if "clothes" in o and not isinstance(who, int):
            c = o["clothes"]
            call("set_clothes", continued=True, id=id, outfit=c["outfit"], shoes=c["shoes"],
                 parts=",".join(map(str, c["parts"])), accessories=",".join(map(str, c["accessories"])))
        call("face", continued=True, id=id, **o["face"])
        add_kkpe(id, o)
        for side, pattern in zip(("left", "right"), o["hands"]):
            if pattern:
                call("hand", continued=True, id=id, side=side, pattern=pattern)
        return id
    if o["kind"] == "item":
        group, category, no = o["item"]
        id = call("add_item", continued=True, group=group, category=category, no=no)["id"]
        call("item_colors", continued=True, id=id, colors=";".join(vec(c) for c in o["colors"]))
        if any(o.get(k) for k in ("shapes", "bone_edits", "physics")):
            call("get_effects")  # deja pasar un momento: KKPE prepara el ítem recién puesto
            add_kkpe(id, o)
    else:
        id = call("add_light", continued=True, no=o["light_no"], color=o["color"], intensity=o["intensity"],
                  range=o["range"], spot_angle=o["spot_angle"], shadow=o["shadow"])["id"]
    if o.get("parent"):
        call("attach", continued=True, id=id, parent_id=ids[o["parent"]], point=o.get("point"), **where, scale=o["scale"])
    else:
        call("transform", continued=True, id=id, **where, scale=o["scale"])
    return id


# ------------------------------------------------------------------ animación

LIMBS = {f"{side}_{part}": f"cf_j_{bone}_{side[0].upper()}" for side in ("left", "right")
         for part, bone in (("hand", "hand"), ("elbow", "forearm01"), ("foot", "leg03"), ("knee", "leg01"))} | {"body": "cf_j_hips"}
VALUES = {"eyes_open": ("characterEyesOpen", "eyes_open"), "mouth_open": ("characterMouthOpen", "mouth_open")}
rest: dict[tuple, list] = {}  # valor de partida de cada pista del MCP, para que repetir add_keys no acumule


class MotionKey(BaseModel):
    time: Annotated[float, Field(ge=0, le=600)]
    value: list[float] | float = Field(description="[x, y, z], o un número en eyes_open, mouth_open y camera_fov")
    ease: Literal[*an.EASES] | None = Field(None, description="Cómo se va de esta clave a la siguiente, si difiere de la pista")


class MotionTrack(BaseModel):
    target: str = Field(description="Hueso FK de get_rig (gira), left_hand/right_foot/left_elbow/body... (IK), root, eyes (a dónde mira), eyes_open, mouth_open o camera_fov")
    keys: list[MotionKey] = Field(min_length=1)
    property: Literal["rotation", "position"] | None = Field(None, description="Por defecto, giro en huesos y posición en IK y root")
    ease: Literal[*an.EASES, "flow"] = Field("smooth", description="flow pasa por las claves sin detenerse")


def timeline() -> dict: return call("tl_info")


def mine(info: dict) -> list[dict]:
    own = [t for t in info["tracks"] if (t["alias"] or "").startswith("mcp:") and t["alias"] != "mcp:torso"]
    return sorted(own, key=lambda t: (t.get("object", -1), t["alias"], t["type"], t.get("path") or ""))


@mcp.tool()
def add_keys(id: int | None, tracks: list[MotionTrack], duration: Annotated[float, Field(gt=0, le=600)] | None = None,
             loop: bool = False, relative: bool = True) -> str:
    """Anima con fotogramas clave de Timeline (editables allí). La postura actual es el punto de partida.

    relative=True: cada valor se suma a la postura de partida; grados sobre los ejes del propio hueso, o metros en los ejes
    del personaje. Así [0,0,0] es "como está". Repetir una pista la reemplaza sin acumular. id=null solo para camera_fov.
    loop=True cierra el ciclo: añade al final de duration la clave inicial. Nunca toca pistas del usuario.
    Hombros y muslos acompañan solos al torso (pistas "sigue ..."). Los pies y manos con IK se quedan en su sitio aunque muevas body o la columna; los contactos con algo que se mueve
    necesitan después bake_contacts. Revisa con capture_motion y check_motion. Un solo undo.
    """
    call("apply_scene", label=sys._getframe().f_code.co_name)  # punto de deshacer
    try:
        return animate(id, tracks, duration, loop, relative)
    except (ToolError, KeyError) as e:
        call("undo", steps=1)
        raise e if isinstance(e, ToolError) else ToolError(f"Falta el dato {e} para animar eso.")


def animate(id: int | None, tracks: list[MotionTrack], duration: float | None, loop: bool, relative: bool = True) -> str:
    info = timeline()
    length = duration or max([info["duration"] if mine(info) else 0] + [k.time for t in tracks for k in t.keys]) or 4.0
    if any(k.time > length for t in tracks for k in t.keys):
        raise ToolError(f"Hay claves después de duration ({length:g} s).")
    state = next((o for o in call("dump")["objects"] if o["id"] == id), None)
    if id is not None and state is None:
        raise ToolError("No existe ese id.")
    person = state is not None and state["kind"] == "character"
    plan, bones, limbs = [], [], []
    for t in tracks:
        ik, prop = LIMBS.get(t.target), t.property
        if t.target == "camera_fov":
            plan.append((t, "cameraFOV", None, 1)); continue
        if state is None:
            raise ToolError(f"{t.target} necesita id.")
        if t.target == "root":
            plan.append((t, "guideObjectRot" if prop == "rotation" else "guideObjectPos", "", 3)); continue
        if not person:
            raise ToolError("Un ítem o una luz solo admite root.")
        if t.target in VALUES:
            plan.append((t, VALUES[t.target][0], None, 1)); continue
        if t.target == "eyes":
            if state["eyes_look"] != 4:
                raise ToolError("Para animar la mirada, fíjala antes en un punto con look_at.")
            plan.append((t, "guideObjectPos", "eyes", 3)); continue
        if ik:
            if prop == "rotation" and not t.target.endswith(("hand", "foot")):
                raise ToolError(f"{t.target} solo admite position.")
            limbs.append(ik)
        elif prop == "position":
            raise ToolError(f"{t.target} es un hueso FK: solo admite rotation.")
        else:
            bones.append(t.target)
        plan.append((t, "guideObjectPos" if ik and prop != "rotation" else "guideObjectRot", ("ik", ik) if ik else ("fk", t.target), 3))
    for t, _, _, size in plan:
        if any((len(k.value) if isinstance(k.value, list) else 1) != size for k in t.keys):
            raise ToolError(f"{t.target}: cada valor debe tener {size} número(s).")
        if len({k.time for k in t.keys}) != len(t.keys):
            raise ToolError(f"{t.target}: hay dos claves en el mismo instante.")
    if person:
        call("animate_ready", continued=True, id=id, bones=",".join(bones) or None, ik=",".join(limbs) or None)
        if not any(t.get("object") == id for t in mine(info)): rest[(id, "joints")] = call("joints", id=id)
        state = next(o for o in call("dump")["objects"] if o["id"] == id)
        guides = call("guides", id=id)
    existing = {(t.get("object"), t["type"], t.get("path")): t.get("first") for t in mine(info)}
    out = []
    for t, kind, where, _ in plan:
        path = where
        if isinstance(where, tuple):
            path = guides[where[0]].get(where[1])
            if path is None:
                raise ToolError(f"{t.target} no existe; mira get_rig.")
        if where == "eyes":
            path = guides["eyes"]
        spin, key = kind.endswith("Rot"), (id if state else None, kind, path)
        base = rest.get(key, existing[key]) if key in existing else None
        if base is None:
            if kind == "cameraFOV": base = call("scene")["camera"]["fov"]
            elif t.target in VALUES: base = state["face"][VALUES[t.target][1]]
            elif where == "eyes": base = state["eyes_target"]
            elif where == "": base = state["rotation" if spin else "position"]
            elif where[0] == "fk": base = state["raw_fk"][t.target]
            else: base = state["raw_ik"][where[1]][int(spin)]
        if spin and len(base) == 3:
            base = an.quaternion(base)
        rest[key] = base
        keys = sorted(t.keys, key=lambda k: k.time)
        points = [(k.time, k.value if isinstance(k.value, list) else [k.value]) for k in keys]
        eases = [k.ease or (t.ease if t.ease != "flow" else "linear") for k in keys]
        if loop:
            # El final repite el comienzo; si no hay clave en 0, ambos extremos son la primera.
            first = points[0]
            if first[0] > 0 and set(eases) == {"smooth"} and t.ease == "smooth" and len(points) > 1 and points[-1][0] < length:
                points, eases = an.wrap(points, length)
            elif first[0] > 0: points.insert(0, (0.0, first[1])); eases.insert(0, eases[0])
            if points[-1][0] < length - 1e-4 or points[-1][1] != points[0][1]:
                points = [p for p in points if p[0] < length - 1e-4]
                eases = eases[:len(points)] + [eases[0]]
                points.append((length, points[0][1]))
        if t.ease == "flow" and len(points) > 2:
            points = an.flow(points, loop)
            eases = ["linear"] * len(points)
        values = []
        for (time, v), ease in zip(points, eases):
            if spin: v = an.multiply(base, an.quaternion(v)) if relative else an.quaternion(v)
            elif relative: v = [a + b for a, b in zip(base if isinstance(base, list) else [base], v)]
            values.append((time, v if spin or len(v) == 3 else v[0], an.EASES[ease] if isinstance(ease, str) else ease))
        out.append(an.track(kind, values, id if kind != "cameraFOV" else None, path, t.target))
    result = call("tl_load", continued=True, xml=an.document(out, length))
    if person:
        follow_torso(id, length)
    call("tl_seek", time=0)
    return dump({"duration": result["duration"], "tracks": [brief(t) for t in mine(result)]})


TORSO = ("cf_j_shoulder_L", "cf_j_shoulder_R", "cf_j_hips", "cf_j_waist01", "cf_j_spine01", "cf_j_spine02", "body")


def still(keys: list, tolerance: float) -> bool: return all(math.dist(v, keys[0][1]) <= tolerance for _, v in keys)
def targets() -> set: return {(t.get("object"), t["type"], t.get("path")) for t in mine(timeline())}


def follow_torso(id: int, length: float) -> None:
    """Hombros y muslos tienen objetivos IK propios que clavarían el torso: se les dan claves para que lo acompañen."""
    if not any(t.get("object") == id and t["alias"][4:] in TORSO for t in mine(timeline())):
        return
    rows = [(s["time"], s["joints"]) for s in sample(min(600, max(3, round(length * 10) + 1)), joints=id)["samples"]]
    base, have = rows[0][1] | (rest.get((id, "joints")) or {}), targets()
    paths, out = call("guides", id=id)["ik"], []
    for bone in (b for b in base if b != "hips" and b in rows[0][1]):
        fk0, target0 = base[bone]
        keys = [(time, [t + a - b for t, a, b in zip(target0, now[bone][0], fk0)]) for time, now in rows]
        if still(keys, .0004) and (id, "guideObjectPos", paths[bone]) not in have:
            continue
        out.append(an.track("guideObjectPos", an.simplify(keys, .0004), id, paths[bone], f"sigue {bone}", an.LINEAR))
    if out:
        call("tl_load", continued=True, xml=an.document(out, length))


def brief(t: dict) -> dict:
    times = t["times"]
    return {"id": t.get("object"), "track": t["alias"][4:], "type": t["type"], "keys": len(times), "times": times if len(times) <= 12 else [times[0], times[-1]]}


@mcp.tool()
def list_tracks() -> str:
    """Pistas de Timeline de la escena: las del MCP, con sus claves, y solo los nombres de las del usuario."""
    info, own = timeline(), mine(timeline())
    return dump({"duration": info["duration"], "time": info["time"], "playing": info["playing"], "tracks": [brief(t) for t in own],
                 "user_tracks": [t["alias"] or t["name"] for t in info["tracks"] if not (t["alias"] or "").startswith("mcp:")]})


@mcp.tool()
def clear_tracks(id: int | None = None, name: str = "") -> str:
    """Quita pistas del MCP, nunca las del usuario. id: solo las de ese objeto; name: solo las que empiezan así ("contacto").

    Antes vuelve al instante 0, así que queda la postura del comienzo.
    """
    call("tl_seek", time=0)
    return dump({"removed": call("tl_clear", alias=f"mcp:{name}", id=id)})


@mcp.tool()
def preview(play: bool = True, time: Annotated[float, Field(ge=0)] | None = None) -> str:
    """Reproduce o pausa la animación en CharaStudio, para que la vea el usuario. time: salta antes a ese instante."""
    call("tl_play", on=False)
    if time is not None:
        call("tl_seek", time=time)
    if play:
        call("tl_play", on=True)
    return dump({"playing": play})


def sample(count: int, **args) -> dict:
    length = timeline()["duration"]
    times = [length * i / (count - 1) for i in range(count)]
    out = {"names": [], "samples": []}
    for i in range(0, count, 150):  # por partes, para no agotar el tiempo de una orden
        part = call("tl_sample", times=",".join(f"{t:.4f}" for t in times[i:i + 150]), **args)
        out = {"names": part["names"], "samples": out["samples"] + part["samples"]}
    return out


def moved_limbs(info: dict) -> set[str]:
    """Manos y pies con claves propias: esos se mueven a propósito y no siguen a su contacto."""
    return {f"{t['object']}:{t['alias'][4:]}" for t in mine(info) if t["alias"][4:] in LIMBS}


@mcp.tool()
def add_idle(
    ids: list[int] | None = None, mood: Literal[*idle.MOODS] = "calm", duration: Annotated[float, Field(ge=3, le=30)] = 6.0,
    intensity: Annotated[float, Field(ge=.2, le=2)] = 1.0, seed: int | None = None, camera_push: Annotated[float, Field(ge=-3, le=3)] = 0.0,
) -> str:
    """Da vida a una pose en un bucle sin costura: respiración, balanceo, parpadeo, mirada, cabeza y dedos.

    ids: null = todos los personajes, cada uno a su ritmo. Llámalo una vez por personaje para darles ánimos distintos.
    No reemplaza lo que hayas animado con add_keys, y usa la duración de esa animación si la hay. Repetirlo prueba otra
    variante (seed para repetir una). camera_push: grados de acercamiento lento que va y vuelve; 0.6 a 1.2 es sutil.
    Mantiene los contactos y fija las manos que ya descansan sobre el propio cuerpo (pinned). Después: check_motion, capture_motion y export_video. Un solo undo.
    """
    state = {o["id"]: o for o in call("dump")["objects"] if o["kind"] == "character"}
    ids = list(state) if ids is None else ids
    if not ids or any(i not in state for i in ids):
        raise ToolError("ids debe tener personajes de la escena.")
    info, seed = timeline(), random.randrange(10**6) if seed is None else seed
    made = [t for t in mine(info) if (t.get("object"), t["alias"][4:]) not in idle_tracks and not t["alias"][4:].startswith(("sigue ", "contacto "))]
    if mine(info):
        duration = info["duration"]
    call("tl_seek", time=0)
    call("apply_scene", label=sys._getframe().f_code.co_name)  # punto de deshacer
    try:
        stuck = []
        for n, id in enumerate(ids):
            call("face", continued=True, id=id, blink=False)
            if "eyes" in call("thaw_face", continued=True, id=id): stuck.append(id)
            if state[id]["eyes_look"] == 0 and mood != "asleep":  # mirar al frente: mismo aspecto, pero con un objetivo animable
                call("look_front", continued=True, id=id)
        fresh = {o["id"]: o for o in call("dump")["objects"]}
        touch = {(c["id"], c["limb"]) for c in call("dump")["contacts"]}
        trace, pinned = call("tl_sample", times="0"), []
        for id in ids:
            bones = dict(zip(trace["names"], trace["samples"][0]["bones"][str(id)]))
            for side in ("left", "right"):
                bone = idle.resting(bones, side[0].upper())
                if bone and (id, f"{side}_hand") not in touch | {(t.get("object"), t["alias"][4:]) for t in made}:
                    call("pin", continued=True, id=id, limb=f"{side}_hand", bone=bone)
                    pinned.append(f"{id}:{side}_hand")
        busy = {id: {c["limb"] for c in call("dump")["contacts"] if c["id"] == id} for id in ids}
        for n, id in enumerate(ids):
            own = {t["alias"][4:] for t in made if t.get("object") == id}
            standing = fresh[id].get("upright", False) and fresh[id].get("ankle", 1) < .25 and on_feet(fresh[id])
            parts = idle.generate(fresh[id], mood, duration, intensity, random.Random(f"{seed}/{n}/{id}"), busy[id], standing)
            tracks = [MotionTrack(target=k, keys=[MotionKey(time=t, value=v if len(v) == 3 else v[0]) for t, v in keys]) for k, keys in parts.items() if k not in own]
            animate(id, tracks, duration, True)
            idle_tracks.update((id, t.target) for t in tracks)
        if camera_push:
            animate(None, [MotionTrack(target="camera_fov", keys=[MotionKey(time=0, value=0), MotionKey(time=duration / 2, value=-camera_push)])], duration, True)
            idle_tracks.add((None, "camera_fov"))
        slip = json.loads(bake(follow=False)) if any(busy.values()) or call("dump")["contacts"] else None
    except (ToolError, KeyError) as e:
        call("undo", steps=1)
        raise e if isinstance(e, ToolError) else ToolError(f"Falta el dato {e} para animar eso.")
    return dump({"seed": seed, "duration": duration, "tracks": len(mine(timeline())), **({"pinned": pinned} if pinned else {}), **({"contacts": slip} if slip else {}),
                 **({"no_blink": stuck, "note": "tienen blend shapes de los ojos fijados a mano: no parpadean"} if stuck else {})})


idle_tracks: set[tuple] = set()  # pistas de add_idle: las únicas que add_idle puede reemplazar


def on_feet(o: dict) -> bool:
    """De pie de verdad: la cadera está bien por encima de los tobillos."""
    return o["hip"][1] - o["ankle"] > .6


def full(id: int, times: list[float]) -> list[dict]:
    """Estado resuelto del personaje en cada instante, con todo lo que ya esté animado."""
    out = []
    for i in range(0, len(times), 150):
        out += [s["full"] for s in call("tl_sample", times=",".join(f"{t:.4f}" for t in times[i:i + 150]), full=id)["samples"]]
    return out


def grid(length: float, step: float, extra: list[float] = ()) -> list[float]:
    n = min(500, max(2, round(length / step)))
    times = sorted({round(length * i / n, 4) for i in range(n + 1)} | {round(t, 4) for t in extra if 0 <= t <= length})
    return [t for i, t in enumerate(times) if i == 0 or t - times[i - 1] > .004]


def layer(id: int, offsets: dict[str, list[tuple]], length: float) -> None:
    """Suma giros (o el desplazamiento de eyes) encima de lo que ya se mueva; lo que estaba quieto recibe solo sus claves."""
    have = {t["alias"][4:] for t in mine(timeline()) if t.get("object") == id and t["type"] in ("guideObjectRot", "guideObjectPos")}
    fresh = [b for b in offsets if b not in have]
    if fresh:
        animate(id, [MotionTrack(target=b, keys=[MotionKey(time=t, value=v) for t, v in offsets[b]]) for b in fresh], length, False)
    old = [b for b in offsets if b in have]
    if old:
        times = grid(length, 1 / 15, [k[0] for b in old for k in offsets[b]])
        fulls, guides, out = full(id, times), call("guides", id=id), []
        for b in old:
            if b == "eyes":
                keys = [(t, ge.add(f["eyes"], ge.value_at(offsets[b], t))) for t, f in zip(times, fulls)]
                out.append(an.track("guideObjectPos", an.simplify(keys, .002), id, guides["eyes"], b, an.LINEAR))
            else:
                keys = [(t, an.multiply(f["fk"][b], an.quaternion(ge.value_at(offsets[b], t)))) for t, f in zip(times, fulls)]
                out.append(an.track("guideObjectRot", an.simplify(near(keys), .0012), id, guides["fk"][b], b, an.LINEAR))
        call("tl_load", continued=True, xml=an.document(out, length))
        if any(b in TORSO for b in old): follow_torso(id, length)


def near(keys: list[tuple]) -> list[tuple]:
    """Cuaterniones consecutivos por el camino corto."""
    out = [keys[0]]
    for t, q in keys[1:]:
        out.append((t, [-x for x in q] if sum(a * b for a, b in zip(q, out[-1][1])) < 0 else q))
    return out


def apart(p, q) -> float: return min(math.dist(p, q), math.dist(p, [-x for x in q]))


def clip_length(end: float) -> float:
    info = timeline()
    if not mine(info): return round(end + .3, 2)
    if end > info["duration"] + .01:
        raise ToolError(f"Acaba en {end:.1f} s y la animación dura {info['duration']:g} s: empieza antes, acórtalo o haz el bucle más largo.")
    return info["duration"]


def character(id: int) -> dict:
    o = next((o for o in call("dump")["objects"] if o["id"] == id and o["kind"] == "character"), None)
    if not o: raise ToolError("Ese id no es un personaje.")
    return o


def once(work, label: str | None = None, seek: bool = True):
    """Todo lo que haga work se deshace con un solo undo. seek=False si no anima: volver al instante 0 cambia la pose de quien tenga pistas."""
    if seek: call("tl_seek", time=0)
    call("apply_scene", label=label or sys._getframe(1).f_code.co_name)
    try:
        return work()
    except (ToolError, KeyError) as e:
        call("undo", steps=1)
        raise e if isinstance(e, ToolError) else ToolError(f"Falta el dato {e} para animar eso.")


shapes: dict[tuple, dict] = {}  # giros de los dedos de cada pose de mano


@mcp.tool()
def add_gesture(
    id: int, gesture: Literal[*ge.NAMES], time: Annotated[float, Field(ge=0)] = 0.5, duration: Annotated[float, Field(ge=.6, le=20)] | None = None,
    side: Literal["left", "right"] | None = None, intensity: Annotated[float, Field(ge=.2, le=2)] = 1.0,
    target_id: int | None = None, body_part: BodyPart | None = None, point: Vec3 | None = None,
) -> str:
    """Añade un gesto encima de lo que ya se mueva (add_idle, otro gesto) y vuelve a la postura que había.

    nod (asentir), shake (negar), tilt, shrug, bow, laugh, sigh, look_away; con el brazo de side: wave (saludar), think
    (mano a la barbilla), explain, point (señalar), touch (tocar y volver) y drink (coge la taza target_id, bebe y la deja).
    side: null = el brazo del lado del objetivo; en los demás, el derecho, o el que no tape la cara si se le ve de perfil.
    intensity: amplitud; en wave, también la altura de la mano. point y touch necesitan target_id (con body_part si es un personaje) o point. duration: por defecto la natural de cada uno.
    Orden: add_idle primero y los gestos después; si acaba antes que el bucle, el clip empalma con él. missed_cm: el brazo no llegó.
    La cara va aparte, con animate_face. Un solo undo.
    """
    state = character(id)
    natural = ge.BODY[gesture][0] if gesture in ge.BODY else ge.ARMS[gesture][0] if gesture in ge.ARMS else {"point": 2.6, "touch": 3.0, "drink": 5.0}[gesture]
    span = duration or natural
    length = clip_length(time + span)
    at = lambda u: round(time + u * span, 4)
    if gesture in ("point", "touch") and (target_id is None) == (point is None):
        raise ToolError(f"{gesture} necesita target_id o point.")
    if gesture == "drink":
        cup = next((o for o in call("dump")["objects"] if o["id"] == target_id and o["kind"] == "item"), None)
        if not cup: raise ToolError("drink necesita en target_id el vaso o la taza.")
        if cup.get("parent_id") is not None: raise ToolError("Ese vaso está sujeto a algo; suéltalo con detach.")
        if any(t.get("object") == target_id for t in mine(timeline())): raise ToolError("Ese vaso ya está animado.")

    if side is None:
        side = "right"
        if gesture in ("point", "touch", "drink"):  # la mano más cercana al vaso, o el hombro más cercano a lo demás
            to, ik = local(id, point or whereabouts(target_id, body_part)), call("full", id=id)["ik"]
            bone = "cf_j_hand" if gesture == "drink" else "cf_j_arm00"
            side = min(("right", "left"), key=lambda s: math.dist(ik[f"{bone}_{s[0].upper()}"][0], to))
        else:
            cam = call("scene")["camera"]
            eye = local(id, ge.add(cam["target"], ge.turn(an.quaternion(cam["rotation"]), [0, 0, -cam["distance"]])))
            if eye[0] > .45 * math.hypot(eye[0], eye[2]): side = "left"  # visto desde su derecha

    def work():
        offsets = {b: [(at(u), [x * intensity for x in v]) for u, v in keys] for b, keys in
                   (ge.BODY[gesture][1] if gesture in ge.BODY else ge.LEAD[side]).items()}
        if gesture == "look_away" and state["eyes_look"] == 4:
            far = math.hypot(*state["eyes_target"]) * math.tan(math.radians(17 * min(intensity, 1.3)))
            offsets["eyes"] = [(at(0), [0, 0, 0]), (at(.05), [far, -.25 * far, 0]), (at(.68), [far, -.25 * far, 0]), (at(.73), [0, 0, 0])]
        if gesture == "drink":
            offsets["cf_j_head"] = [(at(u), [v, 0, 0]) for u, v in ((.40, 0), (.50, -7), (.62, -9), (.74, 0))]
        layer(id, offsets, length)
        held = [c for c in call("dump")["contacts"] if c["id"] == id]
        if any(b in TORSO for b in offsets) and {f"{c['id']}:{c['limb']}" for c in held} - moved_limbs(timeline()):
            bake()
        if gesture == "shrug":
            free = [s for s in ("left", "right") if f"{s}_hand" not in {c["limb"] for c in held}]
            return {s: swing(id, s, [(at(0), None), (at(.38), ge.loosen), (at(.6), ge.loosen), (at(1), None)], None, length) for s in free}
        if gesture in ge.BODY:
            return {}
        if gesture == "drink":
            return {side: drink(id, side, cup, at, length)}
        shape = "relaxed"
        if gesture == "point":
            aim = local(id, point or whereabouts(target_id, body_part))
            keys, shape = [(at(0), None), (at(.24), ge.point_at(aim)), (at(.74), ge.point_at(aim)), (at(1), None)], "point"
        elif gesture == "touch":
            # Se resuelve el contacto de verdad, se anota el brazo y se deshace.
            info = json.loads(reach(id, f"{side}_hand", target_id, body_part, point))
            a = ge.arm(call("full", id=id), side)
            call("undo", steps=1)
            if not info["reachable"]: raise ToolError(f"No llega: faltan {100 * (info['needed_length'] - info['limb_length']):.0f} cm.")
            goal = lambda *_: {"wrist": a["wrist"], "fingers": a["fingers"], "palm": a["palm"]}
            back = lambda *_: {"wrist": ge.add(a["wrist"], a["palm"], -.05), "fingers": a["fingers"], "palm": a["palm"]}
            keys = [(at(0), None), (at(.24), back), (at(.32), goal), (at(.7), goal), (at(.78), back), (at(1), None)]
        else:
            _, poses, shape = ge.ARMS[gesture]
            lift = lambda g: g and (lambda a, body: g({**a, "lift": min(intensity, 1.3)}, body))
            keys = [(at(u), lift(g)) for u, g in poses]
        return {side: swing(id, side, keys, (shape, [at(.04), at(.24), at(.76), at(.96)]), length)}
    missed = once(work)
    call("tl_seek", time=0)
    far = {k: round(100 * v, 1) for k, v in missed.items() if v > .01}
    return dump({"gesture": gesture, "from": time, "to": round(time + span, 2), "duration": length, **({"missed_cm": far} if far else {})})


def local(id: int, world: list[float]) -> list[float]:
    """Punto del mundo en los ejes del personaje."""
    at, q, scale = call("full", id=id)["space"]
    return [x / s for x, s in zip(ge.turn(ge.inverse(q), ge.sub(world, at)), scale)]


def whereabouts(id: int, part: str | None) -> list[float]:
    o = next((o for o in call("dump")["objects"] if o["id"] == id), None)
    if not o: raise ToolError("No existe target_id.")
    if o["kind"] != "character": return call("bounds", id=id)["center"] if o["kind"] == "item" else o["world_position"]
    f = call("full", id=id)
    bone = BODY_PARTS[part] if part else "face"
    p = ge.add(f["head"][0], f["head"][2], .07) if bone in ("face", "cf_j_head") else f["ik"][bone][0] if bone in f["ik"] else f["chest"][0]
    at, q, scale = f["space"]
    return ge.add(at, ge.turn(q, [x * s for x, s in zip(p, scale)]))


def swing(id: int, side: str, keys: list, hand: tuple | None, length: float, watch=None) -> float:
    """Mueve un brazo por las posturas de keys partiendo de lo que ya haga, y los dedos hacia una forma."""
    times = grid(length, 1 / 10, [k[0] for k in keys] + [keys[0][0] + i / 24 for i in range(int(24 * (keys[-1][0] - keys[0][0])))])
    before = full(id, times)  # antes de tocar nada: así el brazo sigue acompañando al cuerpo fuera del gesto
    s = side[0].upper()
    fingers = [f"cf_j_{f}0{n}_{s}" for f in ("thumb", "index", "middle", "ring", "little") for n in (1, 2, 3)] if hand else []
    if (id, "joints") not in rest: rest[(id, "joints")] = call("joints", id=id)
    call("animate_ready", continued=True, id=id, ik=f"cf_j_hand_{s}", bones=",".join(fingers) or None)
    moved, miss = ge.move_arm(keys, times, before, side)
    if watch: watch(times, before, moved)
    paths, out = call("guides", id=id), []
    for name, kind, bone, alias, eps in (("wrist", "guideObjectPos", f"cf_j_hand_{s}", "hand", .0006), ("rot", "guideObjectRot", f"cf_j_hand_{s}", "hand", .002),
                                         ("elbow", "guideObjectPos", f"cf_j_forearm01_{s}", "elbow", .002)):
        track = near(moved[name]) if name == "rot" else moved[name]
        out.append(an.track(kind, an.simplify(track, eps), id, paths["ik"][bone], f"{side}_{alias}", an.LINEAR))
    if hand:
        name, (a, b, c, d) = hand
        shape = shapes.get((name, side)) or shapes.setdefault((name, side), call("hand_shape", id=id, side=side, pattern=HANDS[name]))
        for i, f in enumerate(fingers):
            lag = .025 * (i // 3)  # los dedos no se abren todos a la vez
            weight = [(a + lag, 0.0), (b + lag, 1.0), (c + lag, 1.0), (d + lag, 0.0)]
            track = [(t, ge.slerp(x["fk"][f], shape[f], ge.value_at(weight, t))) for t, x in zip(times, before)]
            if max(math.dist(q, track[0][1]) for _, q in near(track)) > .01:
                out.append(an.track("guideObjectRot", an.simplify(near(track), .004), id, paths["fk"][f], f, an.LINEAR))
    call("tl_load", continued=True, xml=an.document(out, length))
    follow_torso(id, length)
    return miss


def drink(id: int, side: str, cup: dict, at, length: float) -> float:
    """La mano coge el vaso por fuera, y desde ahí el vaso va rígido con la mano hasta que lo deja."""
    box, f = call("bounds", id=cup["id"]), call("full", id=id)
    center, tall, wide = local(id, box["center"]), box["size"][1], min(box["size"][0], box["size"][2]) / 2
    origin, facing, scale = f["space"]
    x = 1 if side == "right" else -1
    fwd = ge.unit([f["chest"][1][0], 0, f["chest"][1][2]])
    out = ge.unit(ge.add(ge.cross([0, 1, 0], fwd), fwd, -.35 * x))
    out = [v * x for v in out]
    palm, fingers = [-v for v in out], ge.unit(ge.add(ge.cross(out, [0, x, 0]), [0, -.12, 0]))
    if ge.dot(fingers, fwd) < 0: fingers = [-v for v in fingers]
    grab = {"wrist": ge.add(ge.add(ge.add(center, out, wide * .75 + .028), fingers, -.085), [0, 1, 0], .022), "fingers": fingers, "palm": palm}
    near_it = grab | {"wrist": ge.add(ge.add(grab["wrist"], out, .05), [0, 1, 0], .035)}
    across = ge.cross([0, 1, 0], fwd)

    def tipped(angle):
        def pose(a, body):
            head, look, up = body["head"]
            flat = ge.unit([look[0], 0, look[2]])
            yaw = math.degrees(math.atan2(flat[0], flat[2]) - math.atan2(fwd[0], fwd[2]))
            yaw = max(-50, min(50, (yaw + 180) % 360 - 180))
            tilt = an.multiply(ge.spin(ge.cross([0, 1, 0], flat), -angle), ge.spin([0, 1, 0], yaw))
            lip = ge.add(ge.add(head, look, MOUTH[0]), up, MOUTH[1])
            middle = ge.add(ge.add(lip, ge.turn(ge.spin(ge.cross([0, 1, 0], flat), -angle), flat), wide), ge.turn(tilt, [0, 1, 0]), -tall * .5)
            return {"wrist": ge.add(middle, ge.turn(tilt, ge.sub(grab["wrist"], center))), "fingers": ge.turn(tilt, fingers), "palm": ge.turn(tilt, palm)}
        return pose
    hold = lambda *_: grab
    up = lambda *_: grab | {"wrist": ge.add(grab["wrist"], [0, .05, 0])}
    keys = [(at(0), None), (at(.14), lambda *_: near_it), (at(.19), hold), (at(.24), hold), (at(.44), tipped(4)), (at(.52), tipped(32)), (at(.64), tipped(38)),
            (at(.70), tipped(4)), (at(.86), hold), (at(.89), hold), (at(.93), lambda *_: near_it), (at(1), None)]
    paths = {}

    def carry(times, fulls, moved):
        i = min(range(len(times)), key=lambda k: abs(times[k] - at(.24)))
        q0, p0 = moved["rot"][i][1], moved["wrist"][i][1]
        world = an.quaternion(cup["world_rotation"])
        pos, rot = [(0.0, cup["world_position"])], [(0.0, world)]
        for (t, p), (_, q) in zip(moved["wrist"], moved["rot"]):
            if not at(.24) <= t <= at(.86): continue
            step = an.multiply(q, ge.inverse(q0))
            home = local_from(f["space"], cup["world_position"])
            place = ge.add(p, ge.turn(step, ge.sub(home, p0)))
            pos.append((t, ge.add(origin, ge.turn(facing, [a * s for a, s in zip(place, scale)]))))
            rot.append((t, an.multiply(an.multiply(an.multiply(facing, step), ge.inverse(facing)), world)))
        pos.append((at(.86) + .001, cup["world_position"])); rot.append((at(.86) + .001, world))
        paths["xml"] = [an.track("guideObjectPos", an.simplify(pos, .0006), cup["id"], "", "root", an.LINEAR),
                        an.track("guideObjectRot", an.simplify(near(rot), .002), cup["id"], "", "root", an.LINEAR)]
    miss = swing(id, side, keys, ("cupped", [at(.08), at(.2), at(.88), at(.97)]), length, carry)
    call("tl_load", continued=True, xml=an.document(paths["xml"], length))
    sip = [(at(.36), 1.0), (at(.44), .1), (at(.68), .1), (at(.76), 1.0)]
    if character(id)["face"]["mouth_open"] > .05: rates(id, lambda t, eyes, mouth: (None, mouth * ge.value_at(sip, t)), length)
    return miss


MOUTH = (.088, -.018)  # de la base de la cabeza a los labios: hacia delante y hacia arriba; medido en la taza de prueba


def local_from(space: list, world: list[float]) -> list[float]:
    at, q, scale = space
    return [x / s for x, s in zip(ge.turn(ge.inverse(q), ge.sub(world, at)), scale)]


# --- cara y habla ---
class FaceKey(BaseModel):
    time: Annotated[float, Field(ge=0)]
    expression: Literal[*EXPRESSIONS]
    adjust: Adjust | None = Field(None, description="Controles finos de detail_face en ese momento; {} los quita, null los deja como estaban")


def rates(id: int, change, length: float) -> None:
    """Reescribe ojos y boca partiendo de lo que ya hacen. change(tiempo, ojos, boca) -> (ojos, boca)."""
    times = grid(length, 1 / 30)
    rows = [change(t, f["eyes_open"], f["mouth_open"]) for t, f in zip(times, full(id, times))]
    out = [an.track(VALUES[name][0], [(t, v[0]) for t, v in an.simplify([(t, [r[i]]) for t, r in zip(times, rows)], .012)], id, None, name, an.LINEAR)
           for i, name in enumerate(("eyes_open", "mouth_open")) if any(r[i] is not None for r in rows)]
    call("tl_load", continued=True, xml=an.document(out, length))


@mcp.tool()
def animate_face(id: int, keys: list[FaceKey], fade: Annotated[float, Field(ge=.1, le=2)] = .35, back: bool = True) -> str:
    """Cambia de expresión a lo largo de la animación, de forma gradual y con un parpadeo que tapa el cambio de ojos.

    Da todos los cambios en una llamada; para rehacerlos, deshaz antes con undo. Antes de la primera clave queda la cara actual, y con back=True
    vuelve a ella al final, para que el clip empalme con su bucle. Llámalo después de add_idle y antes de add_speech.
    adjust añade matices graduales (cejas, párpados, comisuras). El rubor, las lágrimas y las mezclas de detail_face no se animan.
    """
    state = character(id)
    face = state["face"]
    if state["mix"]:
        raise ToolError("La cara tiene una mezcla de detail_face, que no se puede animar: parte de set_expression y usa adjust en las claves.")
    keys = sorted(keys, key=lambda k: k.time)
    last = max(k.time for k in keys) + fade + (fade + .2 if back else 0)
    length = clip_length(last)
    now = {"eyebrows": face["eyebrows"], "eyes": face["eyes"], "mouth": face["mouth"], "eyes_open": face["eyes_open"], "mouth_open": face["mouth_open"]}
    table = dict(eyebrows=EYEBROWS, eyes=EYES, mouth=MOUTHS)
    steps = [(0.0, now)] + [(max(k.time, .02), {n: table[n][v] if n in table else v for n, v in EXPRESSIONS[k.expression].items() if n in now}) for k in keys]
    if back: steps.append((length - fade - .1, now))
    if any(b[0] - a[0] < fade + .1 for a, b in zip(steps[1:], steps[2:])):
        raise ToolError("Hay cambios de expresión demasiado juntos; sepáralos o baja fade.")
    if any(t.get("object") == id and t["type"] == "characterMouth" for t in mine(timeline())):
        raise ToolError("Ya hay expresiones animadas en ese personaje: deshaz o quítalas con clear_tracks y repite.")

    def ramp(name, t):
        value = now[name]
        for start, v in steps[1:]:
            value += (v[name] - value) * ge.smooth(max(0, min(1, (t - start) / fade)))
        return value
    blinks = [t + .09 for (_, a), (t, b) in zip(steps, steps[1:]) if a["eyes"] != b["eyes"] or a["eyes_open"] != b["eyes_open"]]

    def change(t, eyes, mouth):
        shut = max([0] + [1 - max(0, abs(t - b) - .025) / (.07 if t < b else .13) for b in blinks])
        eyes = eyes / (now["eyes_open"] or 1) * ramp("eyes_open", t) * (1 - max(0, min(1, shut)))
        return eyes, max(0, min(1, mouth - now["mouth_open"] + ramp("mouth_open", t)))

    def work():
        call("face", continued=True, id=id, blink=False)
        rates(id, change, length)
        out = [an.track(kind, [(round(t + .09, 3) if t else 0.0, v[n]) for t, v in steps], id, None, n, an.STEP)
               for n, kind in (("eyebrows", "characterEyebrows"), ("eyes", "characterEyes"), ("mouth", "characterMouth"))]
        call("tl_load", continued=True, xml=an.document(out + fine_tracks(id, state, keys, fade, length if back else None), length))
    once(work)
    call("tl_seek", time=0)
    return dump({"duration": length, "changes": len(steps) - 1})


def fine_tracks(id: int, state: dict, keys: list[FaceKey], fade: float, end: float | None) -> list[str]:
    """Pistas de KKPE para los controles finos: prueba cada estado en la cara, lee sus huesos y la deja como estaba."""
    if all(k.adjust is None for k in keys): return []
    mine_now = {p: e for p, e in state["bone_edits"].items() if p.rsplit("/", 1)[-1] in faces.BONES}
    used = sorted({t.split(":")[0] for k in keys if k.adjust for t in faces.targets(k.adjust).split(";")} | {p.rsplit("/", 1)[-1] for p in mine_now})
    if not used: return []
    names = ",".join(used)
    start = call("bone_locals", id=id, bones=names)
    poses, last = [(0.0, start)], start
    for k in keys:
        if k.adjust is not None:
            call("set_bones", continued=True, id=id, reset=names, targets=faces.targets(k.adjust) or None)
            last = call("bone_locals", id=id, bones=names)
        poses.append((k.time, last))
    call("set_bones", continued=True, id=id, reset=names, targets=raw_bones(mine_now) or None, raw=True)
    if end is not None: poses.append((end - fade - .1, start))
    out = []
    for bone in used:
        for kind, what in (("bonePos", "position"), ("boneRot", "rotation"), ("boneScale", "scale")):
            values = [(t, p[bone][what]) for t, p in poses]
            if still(values, 1e-6): continue
            track = [(0.0, values[0][1])]
            for (_, a), (t, b) in zip(values, values[1:]):
                if a != b: track += [(max(t, .02), a), (max(t, .02) + fade, b)]
            out.append(an.track(kind, track, id, start[bone]["path"], f"cara {bone}", owner="KKPE"))
    return out


@mcp.tool()
def add_speech(
    id: int, text: str | None = None, audio: str | None = None, time: Annotated[float, Field(ge=0)] = 0.3,
    rate: Annotated[float, Field(ge=3, le=9)] = 5.5, intensity: Annotated[float, Field(ge=.2, le=1.3)] = .8, beats: bool = True,
) -> str:
    """Mueve la boca al hablar. text: la frase, sílaba a sílaba y con pausas en la puntuación; audio: ruta de una voz grabada, sigue su volumen.

    rate: sílabas por segundo (5.5 normal, 4 lento, 7 rápido). beats: pequeños movimientos de cabeza en las palabras fuertes.
    Va después de add_idle y animate_face; se suma a lo que haya. until: cuándo termina.
    """
    if (text is None) == (audio is None): raise ToolError("Indica text o audio, uno de los dos.")
    character(id)
    if text is not None:
        keys, stress = ge.speech(text, rate)
    else:
        if not Path(audio).is_file(): raise ToolError("No existe ese audio.")
        done = subprocess.run([shutil.which("ffmpeg") or "ffmpeg", "-v", "error", "-i", audio, "-ac", "1", "-ar", "8000", "-f", "s16le", "-"], capture_output=True, stdin=subprocess.DEVNULL)
        if done.returncode or not done.stdout: raise ToolError("ffmpeg no pudo leer ese audio.")
        keys, stress = ge.envelope(array.array("h", done.stdout), 8000)
    end = keys[-1][0]
    if end < .2: raise ToolError("No hay nada que decir.")
    length = clip_length(time + end)

    def work():
        if "mouth" in call("thaw_face", continued=True, id=id):
            raise ToolError("La boca tiene blend shapes fijados a mano y no se movería: quítalos con set_kkpe_rig(reset=True) o en KKPE.")
        # Al hablar, la boca que ya estuviera abierta (una risa) deja sitio a las sílabas.
        calm = [(-.12, 1.0), (0.0, .25), (end, .25), (end + .2, 1.0)]
        rates(id, lambda t, eyes, mouth: (None, max(mouth * ge.value_at(calm, t - time), min(1, intensity * ge.value_at(keys, t - time)))), length)
        spaced = [s for i, s in enumerate(stress) if i == 0 or s - stress[i - 1] > .7] if beats else []
        if spaced:
            nod = [(0.0, [0, 0, 0])]
            for i, s in enumerate(spaced):
                for t, v in ((s - .18, [0, 0, 0]), (s + .06, [3.2 - i % 2, 1.4 * (-1) ** i, 0]), (s + .4, [0, 0, 0])):
                    if nod[-1][0] + .05 < time + t < length: nod.append((round(time + t, 3), v))
            layer(id, {"cf_j_neck": nod}, length)
    once(work)
    call("tl_seek", time=0)
    return dump({"until": round(time + end, 2), "duration": length})


# --- de una postura a otra ---
postures: dict[str, dict] = {}


@mcp.tool()
def mark_posture(id: int, name: str) -> str:
    """Recuerda la postura actual (cuerpo, manos, cara, mirada y sitio) para usarla en transition. Con un bucle puesto, anota su primer
    cuadro, y así la transición empalma con él. Solo dura mientras esté abierto el servidor."""
    call("tl_play", on=False); call("tl_seek", time=0)
    postures[name] = {"id": id, "full": call("full", id=id), "look": character(id)["eyes_look"], "face": character(id)["face"]}
    return dump({"marked": name})


@mcp.tool()
def transition(
    id: int, start: str, end: str | None = None, duration: Annotated[float, Field(ge=.5, le=8)] = 1.6,
    wait: Annotated[float, Field(ge=0, le=10)] = .3, settle: Annotated[float, Field(ge=.2, le=10)] = .7,
) -> str:
    """Pasa de una postura marcada con mark_posture a otra (end=null: la actual): ojos, cabeza, torso y por último brazos, con la cara cambiando a la vez y con pasos si los pies cambian.

    Pasos: postura A → mark_posture; montar la B con cualquier herramienta (también en otro sitio cercano) → mark_posture o end=null; transition.
    Para unir bucles, marca cada postura con su add_idle puesto y quita después esas pistas con clear_tracks(id).
    wait y settle: tiempo quieto antes y después. Durante el cambio las manos no siguen contactos. Se exporta con loop=False.
    """
    names = [start] + ([end] if end else [])
    if any(n not in postures or postures[n]["id"] != id for n in names):
        raise ToolError(f"Postura sin marcar para ese personaje. Hay: {', '.join(k for k, v in postures.items() if v['id'] == id) or 'ninguna'}.")
    if any(t.get("object") == id for t in mine(timeline())):
        raise ToolError("Ese personaje ya tiene animación; quítala con clear_tracks(id).")
    look, face = character(id)["eyes_look"], character(id)["face"]
    a = postures[start]["full"]
    others = mine(timeline())
    length = max(wait + duration + settle, timeline()["duration"] if others else 0)

    def work():
        # Todo se expresa en el sitio actual del personaje: así el cambio de lugar lo hacen cadera y pies.
        now = call("full", id=id)
        b = postures[end]["full"] if end else now
        A, B = moved(a, now), moved(b, now)
        walk = math.dist(A["ik"]["cf_j_hips"][0], B["ik"]["cf_j_hips"][0])
        if walk > 1.2: raise ToolError(f"Las posturas están a {walk:.1f} m; para eso haría falta caminar.")
        legs = ("cf_j_thigh", "cf_j_leg0")
        turning = {n: (A["fk"][n], B["fk"][n]) for n in B["fk"] if n in A["fk"] and not n.startswith(legs) and apart(A["fk"][n], B["fk"][n]) > .003}
        arms = [f"cf_j_{n}_{s}" for n in ("shoulder", "arm00", "forearm01", "hand") for s in "LR"]
        rest[(id, "joints")] = call("joints", id=id)
        call("animate_ready", continued=True, id=id, bones=",".join(n for n in {*turning, *arms} if not n.startswith(("cf_j_foot", "cf_j_toes"))), ik="cf_j_hips,cf_j_leg03_L,cf_j_leg03_R")
        rest[(id, "joints")] = {k: v for k, v in call("joints", id=id).items() if "arm" not in k}
        paths, out = call("guides", id=id), []
        rise = B["ik"]["cf_j_hips"][0][1] - A["ik"]["cf_j_hips"][0][1]
        lean = min(20, 60 * abs(rise)) if abs(rise) > .1 else 0

        def window(name: str) -> tuple[float, float, str]:
            late = .06 if name.endswith("_L") else 0  # los dos lados no van a la vez
            for keys, value in ((("head",), (.03, .55, "smooth")), (("neck",), (.0, .5, "smooth")), (("spine02",), (.12, .8, "settle")), (("shoulder",), (.14 + late, .84, "settle")),
                                (("arm00",), (.16 + late, .92, "settle")), (("forearm01",), (.2 + late, .97, "settle")), (("hand",), (.26 + late, 1.04, "settle"))):
                if any(f"cf_j_{k}" in name for k in keys): return value
            return (.34 + late, 1.06, "smooth") if any(f in name for f in ("thumb", "index", "middle", "ring", "little")) else (.08, .78, "smooth")
        when = lambda u: round(wait + u * duration, 4)
        curve = {"smooth": an.SMOOTH, "settle": ((0, 0, 0, 0), (.78, 1.025, .25, .25), (1, 1, 0, 0))}
        for n, (p, q) in turning.items():
            u0, u1, how = window(n)
            if lean and n in ("cf_j_spine01", "cf_j_waist01"):
                # Levantarse o sentarse pide echar el pecho adelante a mitad de camino.
                keys = [(when(u0 + (u1 - u0) * i / 14), an.multiply(ge.slerp(p, q, ge.smooth(i / 14)), an.quaternion([lean / 2 * math.sin(math.pi * i / 14), 0, 0]))) for i in range(15)]
                out.append(an.track("guideObjectRot", near(keys), id, paths["fk"][n], n, an.LINEAR))
            else:
                out.append(an.track("guideObjectRot", [(when(u0), p, curve[how]), (when(u1), q)], id, paths["fk"][n], n))

        def glide(bone, alias, u0, u1, lift=0.0):
            p, q = A["ik"][bone][0], B["ik"][bone][0]
            if math.dist(p, q) < .001 and not lift: 
                keys = [(0.0, p), (length, q)]
            else:
                keys = [(when(u0 + (u1 - u0) * i / 14), ge.add(ge.lerp(p, q, ge.smooth(i / 14)), [0, lift * math.sin(math.pi * i / 14)**1.3, 0])) for i in range(15)]
            out.append(an.track("guideObjectPos", keys, id, paths["ik"][bone], alias, an.LINEAR))
        steps = {s: math.dist(A["ik"][f"cf_j_leg03_{s}"][0], B["ik"][f"cf_j_leg03_{s}"][0]) for s in "LR"}
        glide("cf_j_hips", "body", .06, .84, -.012 if max(steps.values()) > .04 and not lean else 0)
        # Si un pie está en el aire (sentada, piernas cruzadas) bajan casi a la vez; si no, un paso detrás del otro.
        loose = any(abs(A["ik"][f"cf_j_leg03_{s}"][0][1] - B["ik"][f"cf_j_leg03_{s}"][0][1]) > .06 for s in "LR") or lean
        for s, side, span in (("R", "right", (.04, .56) if loose else (.08, .52)), ("L", "left", (.1, .64) if loose else (.44, .88))):
            lift = 0 if steps[s] <= .025 else .02 if loose else min(.09, .35 * steps[s])
            glide(f"cf_j_leg03_{s}", f"{side}_foot", *span, lift)
            glide(f"cf_j_leg01_{s}", f"{side}_knee", *span, lift * 1.6)
            p, q = A["ik"][f"cf_j_leg03_{s}"][1], B["ik"][f"cf_j_leg03_{s}"][1]
            out.append(an.track("guideObjectRot", [(when(span[0]), p), (when(span[1]), q)], id, paths["ik"][f"cf_j_leg03_{s}"], f"{side}_foot"))
        if look == 4 and postures[start]["look"] == 4 and math.dist(A["eyes"], B["eyes"]) > .01:
            out.append(an.track("guideObjectPos", [(when(0), A["eyes"]), (when(.09), B["eyes"])], id, paths["eyes"], "eyes"))
        # La cara cambia mientras gira la cabeza, con un parpadeo que tapa el salto de forma.
        f0, f1 = postures[start]["face"], postures[end]["face"] if end else face
        call("face", continued=True, id=id, blink=False)
        mid = when(.22)
        if any(f0[k] != f1[k] for k in ("eyebrows", "eyes", "mouth")):
            out += [an.track(kind, [(0.0, f0[k]), (mid, f1[k])], id, None, k, an.STEP)
                    for k, kind in (("eyebrows", "characterEyebrows"), ("eyes", "characterEyes"), ("mouth", "characterMouth")) if f0[k] != f1[k]]
        out.append(an.track("characterEyesOpen", [(mid - .09, a["eyes_open"]), (mid - .02, 0.0), (mid + .03, 0.0), (mid + .17, b["eyes_open"])], id, None, "eyes_open"))
        out.append(an.track("characterMouthOpen", [(mid - .15, a["mouth_open"]), (mid + .25, b["mouth_open"])], id, None, "mouth_open"))
        call("tl_load", continued=True, xml=an.document(out, length))
        follow_torso(id, length)
        return max(steps.values())
    step = once(work)
    call("tl_seek", time=0)
    return dump({"duration": length, "from": wait, "to": wait + duration, "step_cm": round(step * 100, 1)})


def moved(f: dict, now: dict) -> dict:
    """El mismo estado visto desde el sitio y la animación base que el personaje tiene ahora."""
    (p0, q0, s0), space = f["space"], now["space"]
    turn = an.multiply(ge.inverse(space[1]), q0)
    ik = {n: [local_from(space, ge.add(p0, ge.turn(q0, [a * b for a, b in zip(p, s0)]))), an.multiply(turn, r)] for n, (p, r) in f["ik"].items()}
    # La cadera cuelga de un hueso que cada animación base gira a su manera.
    above = an.multiply(now["ik"]["cf_j_hips"][1], ge.inverse(now["seen"]["cf_j_hips"]))
    ribs = an.multiply(ge.inverse(now["ribs"]), f["ribs"])
    return f | {"ik": ik, "fk": f["seen"] | {"cf_j_hips": an.multiply(ge.inverse(above), ik["cf_j_hips"][1])}
                | {n: an.multiply(ribs, f["seen"][n]) for n in ("cf_j_neck", "cf_j_shoulder_L", "cf_j_shoulder_R")}}


@mcp.tool()
def bake_contacts() -> str:
    """Hace que manos y pies con contacto (reach) sigan a su apoyo durante toda la animación, con claves en Timeline.

    Úsalo después de add_keys, y otra vez si cambias el movimiento. Omite las extremidades con claves propias.
    max_slip_mm: lo máximo que se separa una mano de su apoyo. out_of_reach: no llegan aunque se corrija; acerca a los
    personajes, repite reach con body=True o reduce el movimiento.
    """
    call("apply_scene", label=sys._getframe().f_code.co_name)  # punto de deshacer
    try:
        return bake()
    except ToolError:
        call("undo", steps=1)
        raise


def bake(follow: bool = True) -> str:
    info = timeline()
    own = moved_limbs(info)
    held = [f"{c['id']}:{c['limb']}" for c in call("dump")["contacts"]]
    fix = [h for h in held if h not in own]
    if not mine(info):
        raise ToolError("No hay animación; usa add_keys.")
    if not fix:
        raise ToolError("No hay contactos que seguir; se crean con reach.")
    length, step, last = info["duration"], .1, None
    if follow:
        for id in {t["object"] for t in mine(info) if t["alias"][4:] in TORSO}:
            follow_torso(id, length)
    while True:
        data = sample(max(3, round(length / step) + 1), fix=",".join(fix))["samples"]
        guides, out, have = {}, [], targets()
        for f in fix:
            id, limb = f.split(":")
            rows = [(s["time"], next(c for c in s["contacts"] if f"{c['id']}:{c['limb']}" == f)) for s in data]
            paths = guides.setdefault(id, call("guides", id=int(id))["ik"])
            side = limb.split("_")[0]
            part = (LIMBS[limb], LIMBS[f"{side}_{'elbow' if limb.endswith('hand') else 'knee'}"])
            for kind, field, bone, tolerance in (("guideObjectPos", "end", part[0], .0004), ("guideObjectPos", "mid", part[1], .002), ("guideObjectRot", "rot", part[0], .002)):
                keys, last = [], None
                for time, c in rows:
                    v = c[field]
                    if field == "rot" and last and sum(a * b for a, b in zip(v, last)) < 0: v = [-a for a in v]
                    last = v
                    keys.append((time, v))
                if still(keys, tolerance) and (int(id), kind, paths[bone]) not in have:
                    continue  # no se mueve: basta con el objetivo que ya tiene
                out.append(an.track(kind, an.simplify(keys, tolerance), int(id), paths[bone], f"contacto {limb}", an.LINEAR))
        if out:
            call("tl_load", continued=True, xml=an.document(out, length))
        # Se mide entre las claves, que es donde más se nota.
        check = sample(min(600, 2 * round(length / step) + 1))["samples"]
        off: dict[str, tuple] = {}
        for s in check:
            for c in s["contacts"]:
                name = f"{c['id']}:{c['limb']}"
                if name in fix: off[name] = max(off.get(name, (0, 0)), (c["off_by"], s["time"]))
        slip = max(v[0] for v in off.values())
        # Más claves solo ayudan si el error baja; si no, es que la extremidad no llega.
        if slip < .003 or step < .04 or last and slip > last * .7:
            break
        last, step = slip, step / 2
    call("tl_seek", time=0)
    return dump({"limbs": fix, "max_slip_mm": round(slip * 1000, 1), "keyed_every": step,
                 **({"out_of_reach": far} if (far := [{"limb": n, "time": round(t, 2), "mm": round(d * 1000)} for n, (d, t) in off.items() if d > .01]) else {})})


@mcp.tool()
def capture_motion(frames: Annotated[int, Field(ge=2, le=16)] = 8, start: float = 0.0, end: float | None = None,
                   width: Annotated[int, Field(ge=160, le=640)] = 400) -> Image:
    """Hoja con varios instantes de la animación desde la cámara actual, con su segundo, para juzgar el movimiento."""
    length = timeline()["duration"]
    end = length if end is None else min(end, length)
    if end <= start:
        raise ToolError("end debe ser mayor que start.")
    cols, height = 4 if frames > 6 else 3 if frames > 4 else 2, width * 9 // 16
    page = Picture.new("RGB", (cols * width, -(-frames // cols) * height))
    draw = ImageDraw.Draw(page)
    for i in range(frames):
        time = start + (end - start) * i / (frames - 1)
        call("tl_seek", time=time)
        at = (i % cols * width, i // cols * height)
        page.paste(Picture.open(io.BytesIO(base64.b64decode(call("capture", width=width, height=height)))), at)
        draw.text((at[0] + 5, at[1] + 3), f"{time:.2f} s", fill="white", stroke_width=2, stroke_fill="black")
    call("tl_seek", time=0)
    data = io.BytesIO()
    page.save(data, "JPEG", quality=88)
    return Image(data=data.getvalue(), format="jpeg")


@mcp.tool()
def check_motion(loop: bool = True) -> str:
    """Revisa toda la animación: tirones, pies que patinan, contactos que resbalan, choques nuevos y cierre del bucle.

    Los choques son los que no existían en el instante 0. No ve pelo ni ropa: mira también capture_motion.
    """
    info = timeline()
    length = info["duration"]
    if not mine(info):
        raise ToolError("No hay animación; usa add_keys.")
    data = sample(min(600, max(3, round(length * 30) + 1)))
    issues = an.review(data["names"], data["samples"], loop, moved_limbs(info))
    seen, before = {}, None
    steps = max(7, min(40, round(length * 4)))  # cada cuarto de segundo: un brazo cruza una mesa en menos de medio
    for i in range(steps):
        call("tl_seek", time=length * i / steps)
        found = {(x["type"], x["id"], x.get("other_id"), re.sub(r"[\d.,]+ cm", "", x["detail"])): x for x in call("check")["issues"] if x["type"].endswith("overlap")}
        before = found.keys() if before is None else before
        for k, x in found.items():
            if k not in before: seen.setdefault(k, x | {"time": round(length * i / steps, 2)})
    call("tl_seek", time=0)
    slip = [c["off_by"] for s in data["samples"] for c in s["contacts"] if f"{c['id']}:{c['limb']}" not in moved_limbs(info)]
    return dump({"issues": issues + list(seen.values()), "max_slip_mm": round(max(slip) * 1000, 1) if slip else None,
                 "loop_gap_mm": round(an.seam(data["samples"]) * 1000, 1)})


@mcp.tool()
def save_studio_scene(camera_slot: Annotated[int, Field(ge=1, le=10)] | None = None) -> str:
    """Guarda la escena completa como archivo propio de CharaStudio (siempre uno nuevo, en UserData/studio/scene).

    Con el encuadre final puesto: si la escena no tiene ninguna cámara guardada, la vista actual queda en la cámara 1 (botones 1 a 10 de
    CharaStudio), para que el usuario pueda volver a ella. No pisa las que ya haya: usa camera_slot si cambiaste el encuadre a propósito.
    camera.matches_view=False: la vista de ahora no es ninguna de las guardadas; el usuario pudo moverla. set_camera(slot=1) la recupera.
    """
    slots = call("camera_slots")
    if camera_slot or not slots: slots = call("camera_slots", save=camera_slot or 1)
    return dump({"file": call("save_studio_scene"), "camera": {"slots": [c["slot"] for c in slots], "matches_view": any(c["current"] for c in slots)}})


def open_studio_scene(path: str | None = None, backup: bool = True) -> dict:
    """Abre una escena de CharaStudio (o una nueva, sin path) guardando antes una copia de la actual. Uso interno."""
    if backup and call("scene")["objects"]:
        saved = Path(call("save_studio_scene"))
        folder = saved.parent / "_mcp_copias"
        folder.mkdir(exist_ok=True)
        saved.rename(folder / saved.name)
    return call("open_scene", path=path)


@mcp.tool()
def new_scene() -> str:
    """Empieza una escena vacía. Reemplaza la que hay en pantalla: avisa antes al usuario. Si tenía algo, guarda una copia
    en UserData/studio/scene/_mcp_copias y devuelve su ruta. No se puede deshacer con undo."""
    had = bool(call("scene")["objects"])
    open_studio_scene()
    copies = KOIKATSU_DIR / "UserData" / "studio" / "scene" / "_mcp_copias"
    return dump({"backup": str(max(copies.glob("*.png"), key=lambda p: p.stat().st_mtime)) if had else None})


def ffmpeg(*args: str) -> None:
    exe = shutil.which("ffmpeg")
    if not exe:
        raise ToolError("Falta ffmpeg en el PATH.")
    done = subprocess.run([exe, "-v", "error", "-n", *args[:-1], "-sws_flags", "accurate_rnd+full_chroma_int+full_chroma_inp", args[-1]], capture_output=True, text=True, stdin=subprocess.DEVNULL)
    if done.returncode:
        raise ToolError(f"ffmpeg falló: {done.stderr[-400:]}")


def difference(a: Path, b: Path) -> float:
    x, y = (Picture.open(p).convert("RGB").resize((480, 270)) for p in (a, b))
    return sum(ImageStat.Stat(ImageChops.difference(x, y)).mean) / 3


@mcp.tool()
def export_video(
    name: str, to_game: bool = False, loop: bool = True, transparent: bool = False,
    width: Annotated[int, Field(ge=320, le=1920)] = 1920, height: Annotated[int, Field(ge=180, le=1080)] = 1080,
    mbps: Annotated[float, Field(ge=1, le=30)] = 8, after: str | None = None, before: str | None = None, overwrite: bool = False,
) -> str:
    """Graba la animación como WebM (VP8, 30 fps, sin sonido), en el formato del juego.

    name: ruta sin extensión, por ejemplo "day03/scene_02/scene_02_04". Va a la carpeta videos/ del proyecto; solo con
    to_game=True va a game/video, y eso hazlo únicamente si el usuario lo pide.
    overwrite: rehacer una toma tuya de videos/; en el juego nunca se sobrescribe.
    loop: hace correr antes el pelo y la ropa para que el bucle cierre y, si aún salta, funde los últimos cuadros.
    seam compara el salto final con el movimiento normal entre cuadros: cerca de 1 no se nota.
    after y before: para un gesto o una transición (loop=False), nombres ya exportados del bucle que suena antes y del que sigue; funde
    con ellos los bordes y devuelve joins, el salto de cada empalme frente a lo que ya cambia el propio bucle, también al repetirse (cerca de 1 o menos: no se nota). Mismo tamaño y misma cámara.
    transparent: para sprites; quita antes el mapa con set_map(-1). El vídeo sale al doble de ancho, con la máscara a la derecha.
    Devuelve la línea Movie(...) para pegar en el .rpy; group evita el parpadeo en negro al pasar de un vídeo a otro de la misma carpeta. Tarda más o menos medio minuto por cada 100 cuadros.
    """
    base = (VIDEO_DIR if to_game else DRAFTS).resolve()
    if not re.fullmatch(r"[\w-]+(/[\w-]+)*", name):
        raise ToolError("name solo admite letras, números, guiones y / para carpetas.")
    if to_game and not base.is_dir():
        raise ToolError(f"No existe la carpeta de vídeos del juego: {base}")
    out = base / f"{name}.webm"
    if overwrite and to_game:
        raise ToolError("En la carpeta del juego nunca se sobrescribe; usa otro nombre.")
    if out.exists() and not overwrite:
        raise ToolError(f"Ya existe {out}; usa otro nombre u overwrite=True.")
    if width % 2 or height % 2:
        raise ToolError("width y height deben ser pares.")
    info, fps = timeline(), 30
    if not info["tracks"]:
        raise ToolError("No hay animación que grabar.")
    count = round(info["duration"] * fps)
    lead = min(12, count // 4) if loop else 0
    clips = {}
    if (after or before) and (loop or transparent):
        raise ToolError("after y before son para clips con loop=False y sin transparencia.")
    for role, other in (("after", after), ("before", before)):
        if other:
            clips[role] = base / f"{other}.webm"
            if not clips[role].is_file(): raise ToolError(f"No existe {clips[role]}.")
    if count + lead > 1800:
        raise ToolError("Máximo 60 segundos.")
    with tempfile.TemporaryDirectory(prefix="charamcp_") as tmp:
        folder = Path(tmp)
        cyclic = loop or an.seam(sample(2)["samples"]) < .003  # un gesto que vuelve a su sitio también llega con el pelo en marcha
        # Los cuadros previos al 0 sirven para fundir la costura: llevan justo al primero.
        call("record", dir=tmp, fps=fps, frames=count + lead, prewarm=max(90, count) if cyclic else 60, start=-lead / fps, hold=not cyclic, width=width,
             height=height, transparent=transparent)
        at = lambda i, kind="f": folder / f"{kind}{i:04d}.png"
        seam = None
        if loop:
            usual = sorted(difference(at(i), at(i + 1)) for i in range(lead, lead + count - 1, max(1, count // 12)))
            normal = max(usual[len(usual) // 2], .05)
            seam = difference(at(lead + count - 1), at(lead)) / normal
            blended = seam > 1.25  # por ejemplo, con partículas, que nunca se repiten igual
            if blended:
                for i in range(lead):
                    w = (i + 1) / (lead + 1)
                    for kind in "fm" if transparent else "f":
                        last = at(count + i, kind)
                        Picture.blend(Picture.open(last).convert("RGB"), Picture.open(at(i, kind)).convert("RGB"), 3 * w * w - 2 * w**3).save(last)
                seam = difference(at(lead + count - 1), at(lead)) / normal
        joins = {}
        for role, video in clips.items():
            # El bucle vecino marca cómo seguiría la imagen: sus primeros cuadros tras after, los últimos antes de before.
            sub = folder / role
            sub.mkdir()
            ffmpeg("-i", str(video), str(sub / "%04d.png"))
            frames = sorted(sub.glob("*.png"))
            if Picture.open(frames[0]).size != (width, height): raise ToolError(f"{video.name} tiene otro tamaño.")
            k = min(14 if cyclic else 5, count // 4, len(frames) // 2)  # en una transición el cuerpo espera quieto: un fundido largo se vería doble
            for i in range(k):
                own, other = (at(i), frames[i]) if role == "after" else (at(count - 1 - i), frames[-1 - i])
                Picture.blend(Picture.open(other).convert("RGB"), Picture.open(own).convert("RGB"), ge.smooth((i + 1) / (k + 1))).save(own)
            joins[role] = (frames[-1] if role == "after" else frames[0], max(difference(a, b) for a, b in [*zip(frames[:20], frames[1:20]), *([(frames[-1], frames[0])] if cyclic else [])]))
        if transparent and Picture.open(at(lead, "m")).convert("L").getextrema()[0] > 250:
            raise ToolError("No hay fondo que quitar: la imagen está llena (¿hay un mapa cargado?).")
        out.parent.mkdir(parents=True, exist_ok=True)
        source = ["-framerate", str(fps), "-start_number", str(lead), "-i", str(folder / "f%04d.png")]
        if transparent:
            source += ["-framerate", str(fps), "-start_number", str(lead), "-i", str(folder / "m%04d.png"), "-filter_complex", "hstack"]
        final = out
        out = folder / "final.webm"  # si algo falla, la toma anterior sigue ahí
        ffmpeg(*source, "-frames:v", str(count), "-c:v", "libvpx", "-b:v", f"{mbps}M", "-crf", "8", "-quality", "good", "-cpu-used", "2",
               "-pix_fmt", "yuv420p", "-an", str(out))
        for role, (touch, normal) in joins.items():  # se mide en el vídeo final, con su compresión
            edge = folder / f"{role}.png"
            ffmpeg("-i", str(out), "-vf", f"select=eq(n\\,{0 if role == 'after' else count - 1})", "-frames:v", "1", str(edge))
            joins[role] = round(difference(edge, touch) / max(normal, .1), 2)
        shutil.move(out, final)
        out = final
    stem = name.replace("/", "_")
    movie = f'image movie {stem} = Movie(play="video/{name}.webm", channel="movie", loop={loop}, size=({width}, {height})'
    movie += ", side_mask=True)" if transparent else f', group="{Path(name).parent.as_posix().replace("/", "_").strip(".") or stem}", start_image=Solid("#000000"))'
    if before:
        movie += f'\nimage {stem}_seguido:\n    "{stem}"\n    pause {count / fps - .03:.2f}\n    "{before.replace("/", "_")}"'
    return dump({"file": str(out), "seconds": count / fps, "mb": round(out.stat().st_size / 1e6, 1), **({"joins": joins} if joins else {}),
                 **({"seam": round(seam, 2), "blended": blended} if loop else {}), "renpy": movie})


@mcp.tool()
def export_image(
    folder: str, prefix: str | None = None, number: Annotated[int, Field(ge=0, le=9999)] | None = None,
    transparent: bool = False, width: int = 1920, height: int = 1080,
) -> str:
    """Exporta lo que ve la cámara como WebP a la carpeta de imágenes de Wired Dreams. Nunca sobrescribe.

    folder es relativo a game/images. Para "cg/day03/scene_02" el nombre sale solo, como en el juego:
    "cg day03_scene_02_010.webp", y number sigue de 10 en 10 desde el último. En otras carpetas indica prefix.
    transparent=True deja solo personajes y objetos sobre fondo transparente; quita antes el mapa con set_map(-1).
    """
    base = EXPORT_DIR.resolve()
    target = (base / folder).resolve()
    if not target.is_relative_to(base) or target == base:
        raise ToolError("folder debe ser una subcarpeta de game/images.")
    if not base.is_dir():
        raise ToolError(f"No existe la carpeta de imágenes: {base}")
    if not (64 <= width <= 2048 and 64 <= height <= 2048):
        raise ToolError("width y height deben estar entre 64 y 2048.")
    parts = target.relative_to(base).parts
    if prefix is None:
        if parts[0] != "cg" or len(parts) < 2:
            raise ToolError("Fuera de cg/ indica prefix.")
        prefix = "cg " + "_".join(parts[1:])
    if not re.fullmatch(r"[\w -]{1,80}", prefix):
        raise ToolError("prefix solo puede tener letras, números, espacios, guiones y guiones bajos.")
    if number is None:
        taken = [int(m[1]) for f in target.glob("*") if (m := re.fullmatch(re.escape(prefix) + r"_(\d+)", f.stem))]
        number = (max(taken) // 10 + 1) * 10 if taken else 10
    out = target / f"{prefix}_{number:03d}.webp"
    if list(target.glob(f"{out.stem}.*")):
        raise ToolError(f"Ya existe {out.name}; usa otro number.")
    shots = [Picture.open(io.BytesIO(base64.b64decode(b)))
             for b in call("render", width=width, height=height, transparent=transparent).split(",")]
    image = shots[0].convert("RGB")
    if transparent:
        mask = shots[1].convert("L")
        if mask.getextrema()[0] > 250:
            raise ToolError("No hay fondo que quitar: la imagen está llena (¿hay un mapa cargado?).")
        # El color viene mezclado con negro en los bordes; se deshace para no dejar un halo oscuro.
        image = Picture.merge("RGBA", [ImageMath.lambda_eval(
            lambda v: v["convert"](v["min"](v["c"] * 255 / v["max"](v["a"], 1), 255), "L"), c=c, a=mask) for c in image.split()] + [mask])
    target.mkdir(parents=True, exist_ok=True)
    with open(out, "xb") as f:
        image.save(f, "WEBP", quality=92, method=6)
    return dump({"file": str(out), "size": [width, height], "kb": out.stat().st_size // 1024})


if __name__ == "__main__":
    mcp.run()
