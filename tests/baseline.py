"""Monta las tres escenas de comparación (retrato, mesa, pared) tal como las hace el MCP hoy y las guarda como base_*.
Uso: python tests/baseline.py <carpeta de imágenes>"""
import base64, json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))
import server as s

J, OUT = json.loads, Path(sys.argv[1])
OUT.mkdir(parents=True, exist_ok=True)
C = {n: f"female/MyChara/{n}.png" for n in ("Alice", "Emma", "Camille", "Eleanor")} | {"Asmon": "male/Koikatu_M_20260929223022423_Asmon V.png"}
P = "~Duck/Standing/", "~AnteKorama/Wall Poses/[Ante][Wall] "
SIT = "~ UFO DOAXVV/[Sitting on the floor]/2020_0102_2152_42_075.dat"


def char(n, **k): return J(s.add_character(C[n], **k))["id"]


def item(q, **k):
    i = J(s.find_items(q))["results"][0]
    return J(s.add_item(i["group"], i["category"], i["no"], **k))["id"]


def done(name, text):
    s.save_scene(f"base_{name}", text, ["base"], overwrite=True)
    (OUT / f"{name}.png").write_bytes(base64.b64decode(s.call("render", width=1280, height=720)))
    print(name, [i["detail"] for i in J(s.check_scene())["issues"]], flush=True)


s.open_studio_scene()
a = char("Eleanor")
s.load_pose(a, P[0] + "X Committee.dat"); s.set_expression(a, "smile"); s.look_at(a, point=[0, 1.45, 1.6])
s.set_map(24); s.set_camera(target=[0, 1.35, 0], rotation=[2, 180, 0], distance=1.6)
done("retrato", "Retrato de una persona mirando a cámara")

s.open_studio_scene(backup=False)
t = item("Small Wooden Dining Table", position=[0, 0, .75])
a, b = char("Alice"), char("Asmon")
for c, x in ((a, -.35), (b, .35)):
    q = item("Modern Dining Chair", position=[x, 0, 0]); s.load_pose(c, SIT); s.sit_on(c, q, forward=.03)
s.look_at(a, target_id=b); s.look_at(b, target_id=a); s.set_expression(a, "happy"); s.set_expression(b, "smile")
s.set_map(24, position=[0, 0, -1.4]); s.set_camera(target=[0, .95, .1], rotation=[6, 200, 0], distance=3)
done("mesa", "Dos personas sentadas conversando")

s.open_studio_scene(backup=False)
a, b = char("Emma"), char("Asmon", position=[.75, 0, .35], rotation=[0, -70, 0])
s.load_pose(a, P[1] + "Casual.dat"); s.load_pose(b, P[0] + "X Committee.dat")
s.look_at(a, target_id=b); s.look_at(b, target_id=a); s.set_expression(a, "smile")
s.set_map(24); s.set_camera(target=[.3, 1, 0], rotation=[5, 200, 0], distance=4)
done("pared", "De pie, una persona apoyada en la pared y otra hablándole")
