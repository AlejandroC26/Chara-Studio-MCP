"""Servidor MCP (stdio) para CharaStudio. Habla con plugin/CharaStudioMcp.cs."""

import base64
import io
import json
import math
import re
import os
import random
import shutil
import socket
import subprocess
import tempfile
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import quote

from mcp.server.mcpserver import Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from PIL import Image as Picture, ImageChops, ImageDraw, ImageMath, ImageStat
from pydantic import BaseModel, Field

import animation as an
import idle
import looks
import poses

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
        "rotaciones en grados, distancias en metros. Orden para escenas con varios personajes: "
        "1) load_pose, 2) place_relative o sit_on, 3) reach para los contactos, 4) look_at, "
        "5) set_expression, set_hand y attach para los detalles, 6) check_scene y capture_views para revisar y corregir; undo si algo empeora, 7) add_props para dar vida al fondo, frame_shot para encuadrar y, al final, apply_look para la luz. Para un bucle vivo: add_idle, check_motion y export_video. Para animar a mano: add_keys, bake_contacts si hay contactos, check_motion y capture_motion. Flujo para poses: busca una pose guardada parecida, cárgala, "
        "ajústala con set_ik (manos, pies, cuerpo) o set_fk (rotación de huesos) y revisa cada "
        "cambio con capture. Usa get_rig para conocer los nombres de los huesos y sus valores."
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


def dump(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


@mcp.tool()
def list_scene() -> str:
    """Lista los objetos de la escena (id, tipo, nombre, transformación) y el estado de la cámara."""
    return dump(call("scene"))


@mcp.tool()
def find_files(kind: Literal["character", "pose"], query: str = "", offset: int = 0, limit: int = 40) -> str:
    """Busca tarjetas de personaje o poses guardadas por palabras de su ruta (y nombre, en poses).

    Los personajes están en /female/ y /male/; usa esas barras para filtrar por sexo.
    """
    return dump(call("find_files", kind=kind, query=query or None, offset=offset, limit=limit))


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

    yaw: giro del conjunto; su frente (+Z) es el lado de quien los usa. Todo se deshace con un undo. Los fondos con objetos
    dan vida: para conjuntos propios usa save_scene(ids=...) y apply_scene(move=..., yaw=...).
    """
    out, (r, _, f) = [], looks.axes(0, yaw)
    for group, category, no, x, z, turn, size in looks.PROPS[name]:
        where = looks.add(looks.add(center, r, x * spread), f, z * spread)
        id = call("add_item", group=group, category=category, no=no, position=where, rotation=[0, yaw + turn, 0],
                  scale=[size] * 3, continued=bool(out))["id"]
        done = call("drop", id=id, from_height=center[1] + .02, continued=True)
        out.append({"id": id, "on": done["on"], "size": done["size"]})
    return dump(out)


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
    gesture: Literal[*poses.GESTURES] | None = None, offset: int = 0, limit: Annotated[int, Field(ge=1, le=24)] = 12,
):
    """Busca en el catálogo revisado de poses y devuelve una hoja de miniaturas (frente y tres cuartos) con sus datos.

    query admite palabras en español ("de pie brazos cruzados molesta"). Úsalo antes que find_files: elige mirando
    la imagen y pasa el path a load_pose o blend_pose. needs="pared": se cae sin una pared detrás o delante.
    """
    found = poses.search(query, posture, mood, gesture)
    page = found[offset:offset + limit]
    info = dump({"total": len(found), "poses": page})
    return [Image(data=poses.sheet(page), format="jpeg"), info] if page else info


@mcp.tool()
def blend_pose(
    id: int, base: str, arms: str | None = None, left_arm: str | None = None, right_arm: str | None = None,
    torso: str | None = None,
) -> str:
    """Combina poses: piernas y cadera de base, y brazos (con manos) o torso (columna y cabeza) de otras.

    Todos son path de find_poses. Mejor si las poses tienen el torso parecido; si no, usa la misma en torso y arms.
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

    relative=True suma los valores a los actuales.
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
    gap: float = 0.0, offset: Vec3 | None = None, fingers: Vec3 | None = None, body: bool = True,
) -> str:
    """Lleva una mano o pie hasta tocar a otro personaje, un ítem o un punto del mundo.

    side: lado del objetivo que se toca (respecto a su frente); la palma queda mirando a la superficie.
    gap: separación en metros. offset: desplaza el punto, en ejes del mundo. fingers: dirección de los dedos.
    body: si el brazo queda casi estirado, el torso se inclina para ayudar (body_lean, en grados).
    Coloca primero a los personajes: si luego se mueven, usa refresh_contacts.
    Si reachable es false, acércalos; miss_distance es cuánto faltó para llegar.
    """
    return dump(call("reach", id=id, limb=limb, side=side, gap=gap, fingers=fingers, body=body,
                     **goal(target_id, body_part, point, offset)))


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

    La boca clenched_teeth, shout, laugh, etc. solo se nota con mouth_open mayor que 0.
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
    return looks.warnings(chars, ids) + ["fondo casi vacío: acerca la cámara, cambia el ángulo o añade objetos"] * looks.empty_background(small, chars)


@mcp.tool()
def check_scene(floor: float | None = 0.0) -> str:
    """Busca problemas: cuerpos que se atraviesan, huesos que cruzan ítems, contactos perdidos, codos,
    rodillas o muñecas forzados, falta de equilibrio, rigidez, ojos forzados y pies que flotan o se hunden (floor es la altura del suelo; null lo omite).

    Los cuerpos se aproximan con cápsulas: no ve ropa, pelo ni dedos. Confirma con capture_views.
    framing: defectos del encuadre actual (cabezas cortadas, caras tapadas o de espaldas).
    """
    found = call("check", floor=floor)
    found["framing"] = framing(call("shot"))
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
    distance: float | None = None, fov: float | None = None,
) -> str:
    """Mueve la cámara: gira alrededor de target a cierta distancia. Devuelve el estado resultante."""
    return dump(call("camera", target=target, rotation=rotation, distance=distance, fov=fov))


@mcp.tool()
def frame_shot(
    kind: Literal[*looks.SHOTS], subject_id: int, other_id: int | None = None, angle: float | None = None,
    pitch: float | None = None, fov: Annotated[float, Field(ge=10, le=60)] = 23, tightness: Annotated[float, Field(ge=.5, le=2)] = 1.0,
    blur_background: bool = False, options: bool = False,
):
    """Encuadra a un personaje: calcula distancia, aire sobre la cabeza y espacio hacia donde mira. Avisa de defectos.

    other_id: segundo personaje en dos_personajes; quien mira en sobre_hombro y primera_persona.
    angle: grados alrededor del sujeto (0 = de frente, positivo a su izquierda). Sin angle prueba varios y elige el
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
def capture(
    width: Annotated[int, Field(ge=64, le=1920)] = 960,
    height: Annotated[int, Field(ge=64, le=1920)] = 720,
) -> Image:
    """Captura lo que ve la cámara, sin interfaz ni guías."""
    return Image(data=base64.b64decode(call("capture", width=width, height=height)), format="jpeg")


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
    Guarda personajes, ropa visible, poses, contactos, caras, manos, ítems, luces, efectos, mapa y cámara. No guarda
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
                    "raw_fk", "raw_ik", "active_ik", "size", "clothes")
        elif o["kind"] == "item":
            keys = ("item", "colors")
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
        scene |= {k: state[k] for k in ("map", "map_position", "map_rotation", "camera")}
        scene["effects"] = call("get_effects")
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

    call("apply_scene")  # punto de deshacer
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
        links = [c for c in scene["contacts"] if c["char"] in ids and (c["target"] is None or c["target"] in ids)]
        for c in links:
            call("add_contact", continued=True, id=ids[c["char"]], target_id=ids.get(c["target"]), limb=c["limb"],
                 bone=c.get("bone"), wrist=c["wrist"], rotation=c["rotation"])
        off = json.loads(refresh(first_continued=True)) if links else []
        if not characters_only and "map" in scene:
            map_pos, map_rot = place(scene["map_position"], scene["map_rotation"], origin, yaw, to)
            call("set_map", continued=True, no=scene["map"], position=map_pos, rotation=map_rot)
            cam = scene["camera"]
            target, rot = place(cam["target"], cam["rotation"], origin, yaw, to)
            call("camera", target=target, rotation=rot, distance=cam["distance"], fov=cam["fov"])
            if "effects" in scene:
                call("effects", continued=True, **scene["effects"])
    except ToolError as e:
        call("undo", steps=1)
        raise ToolError(f"No se aplicó la escena y se deshizo lo hecho: {e}")
    return dump({"ids": ids, "contacts_off": [c for c in off if c["off_by"] > 0.02]})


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
        for side, pattern in zip(("left", "right"), o["hands"]):
            if pattern:
                call("hand", continued=True, id=id, side=side, pattern=pattern)
        return id
    if o["kind"] == "item":
        group, category, no = o["item"]
        id = call("add_item", continued=True, group=group, category=category, no=no)["id"]
        call("item_colors", continued=True, id=id, colors=";".join(vec(c) for c in o["colors"]))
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
    call("apply_scene")  # punto de deshacer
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
    base, have = rest.get((id, "joints")) or rows[0][1], targets()
    paths, out = call("guides", id=id)["ik"], []
    for bone in (b for b in base if b != "hips" and b in rows[0][1]):
        fk0, target0 = base[bone]
        keys = [(time, [t + (a - b) + (h - h0) for t, a, b, h, h0 in zip(target0, now[bone][0], fk0, now["hips"], base["hips"])]) for time, now in rows]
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
    call("apply_scene")  # punto de deshacer
    try:
        for n, id in enumerate(ids):
            call("face", continued=True, id=id, blink=False)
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
    return dump({"seed": seed, "duration": duration, "tracks": len(mine(timeline())), **({"pinned": pinned} if pinned else {}), **({"contacts": slip} if slip else {})})


idle_tracks: set[tuple] = set()  # pistas de add_idle: las únicas que add_idle puede reemplazar


def on_feet(o: dict) -> bool:
    """De pie de verdad: la cadera está bien por encima de los tobillos."""
    return o["hip"][1] - o["ankle"] > .6


@mcp.tool()
def bake_contacts() -> str:
    """Hace que manos y pies con contacto (reach) sigan a su apoyo durante toda la animación, con claves en Timeline.

    Úsalo después de add_keys, y otra vez si cambias el movimiento. Omite las extremidades con claves propias.
    max_slip_mm: lo máximo que se separa una mano de su apoyo. out_of_reach: no llegan aunque se corrija; acerca a los
    personajes, repite reach con body=True o reduce el movimiento.
    """
    call("apply_scene")  # punto de deshacer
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
    for i in range(7):
        call("tl_seek", time=length * i / 7)
        found = {(x["type"], x["id"], x.get("other_id"), re.sub(r"[\d.,]+ cm", "", x["detail"])): x for x in call("check")["issues"] if x["type"].endswith("overlap")}
        before = found.keys() if before is None else before
        for k, x in found.items():
            if k not in before: seen.setdefault(k, x | {"time": round(length * i / 7, 2)})
    call("tl_seek", time=0)
    slip = [c["off_by"] for s in data["samples"] for c in s["contacts"] if f"{c['id']}:{c['limb']}" not in moved_limbs(info)]
    return dump({"issues": issues + list(seen.values()), "max_slip_mm": round(max(slip) * 1000, 1) if slip else None,
                 "loop_gap_mm": round(an.seam(data["samples"]) * 1000, 1)})


@mcp.tool()
def save_studio_scene() -> str:
    """Guarda la escena completa como archivo propio de CharaStudio (siempre uno nuevo, en UserData/studio/scene)."""
    return call("save_studio_scene")


def open_studio_scene(path: str | None = None, backup: bool = True) -> dict:
    """Abre una escena de CharaStudio (o una nueva, sin path) guardando antes una copia de la actual. Uso interno."""
    if backup and call("scene")["objects"]:
        saved = Path(call("save_studio_scene"))
        folder = saved.parent / "_mcp_copias"
        folder.mkdir(exist_ok=True)
        saved.rename(folder / saved.name)
    return call("open_scene", path=path)


def ffmpeg(*args: str) -> None:
    exe = shutil.which("ffmpeg")
    if not exe:
        raise ToolError("Falta ffmpeg en el PATH.")
    done = subprocess.run([exe, "-v", "error", "-n", *args], capture_output=True, text=True, stdin=subprocess.DEVNULL)
    if done.returncode:
        raise ToolError(f"ffmpeg falló: {done.stderr[-400:]}")


def difference(a: Path, b: Path) -> float:
    x, y = (Picture.open(p).convert("RGB").resize((480, 270)) for p in (a, b))
    return sum(ImageStat.Stat(ImageChops.difference(x, y)).mean) / 3


@mcp.tool()
def export_video(
    name: str, to_game: bool = False, loop: bool = True, transparent: bool = False,
    width: Annotated[int, Field(ge=320, le=1920)] = 1920, height: Annotated[int, Field(ge=180, le=1080)] = 1080,
    mbps: Annotated[float, Field(ge=1, le=30)] = 8,
) -> str:
    """Graba la animación como WebM (VP8, 30 fps, sin sonido), en el formato del juego. Nunca sobrescribe.

    name: ruta sin extensión, por ejemplo "day03/scene_02/scene_02_04". Va a la carpeta videos/ del proyecto; solo con
    to_game=True va a game/video, y eso hazlo únicamente si el usuario lo pide.
    loop: hace correr antes el pelo y la ropa para que el bucle cierre y, si aún salta, funde los últimos cuadros.
    seam compara el salto final con el movimiento normal entre cuadros: cerca de 1 no se nota.
    transparent: para sprites; quita antes el mapa con set_map(-1). El vídeo sale al doble de ancho, con la máscara a la derecha.
    Devuelve la línea Movie(...) para pegar en el .rpy. Tarda más o menos medio minuto por cada 100 cuadros.
    """
    base = (VIDEO_DIR if to_game else DRAFTS).resolve()
    if not re.fullmatch(r"[\w-]+(/[\w-]+)*", name):
        raise ToolError("name solo admite letras, números, guiones y / para carpetas.")
    if to_game and not base.is_dir():
        raise ToolError(f"No existe la carpeta de vídeos del juego: {base}")
    out = base / f"{name}.webm"
    if out.exists():
        raise ToolError(f"Ya existe {out}; usa otro nombre.")
    if width % 2 or height % 2:
        raise ToolError("width y height deben ser pares.")
    info, fps = timeline(), 30
    if not info["tracks"]:
        raise ToolError("No hay animación que grabar.")
    count = round(info["duration"] * fps)
    lead = min(12, count // 4) if loop else 0
    if count + lead > 1800:
        raise ToolError("Máximo 60 segundos.")
    with tempfile.TemporaryDirectory(prefix="charamcp_") as tmp:
        folder = Path(tmp)
        # Los cuadros previos al 0 sirven para fundir la costura: llevan justo al primero.
        call("record", dir=tmp, fps=fps, frames=count + lead, prewarm=max(90, count) if loop else 60, start=-lead / fps, width=width,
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
        if transparent and Picture.open(at(lead, "m")).convert("L").getextrema()[0] > 250:
            raise ToolError("No hay fondo que quitar: la imagen está llena (¿hay un mapa cargado?).")
        out.parent.mkdir(parents=True, exist_ok=True)
        source = ["-framerate", str(fps), "-start_number", str(lead), "-i", str(folder / "f%04d.png")]
        if transparent:
            source += ["-framerate", str(fps), "-start_number", str(lead), "-i", str(folder / "m%04d.png"), "-filter_complex", "hstack"]
        ffmpeg(*source, "-frames:v", str(count), "-c:v", "libvpx", "-b:v", f"{mbps}M", "-crf", "8", "-quality", "good", "-cpu-used", "2",
               "-pix_fmt", "yuv420p", "-an", str(out))
    stem = name.replace("/", "_")
    movie = f'image movie {stem} = Movie(play="video/{name}.webm", channel="movie", loop={loop}, size=({width}, {height})'
    movie += ", side_mask=True)" if transparent else ', start_image=Solid("#000000"))'
    return dump({"file": str(out), "seconds": count / fps, "mb": round(out.stat().st_size / 1e6, 1),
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
