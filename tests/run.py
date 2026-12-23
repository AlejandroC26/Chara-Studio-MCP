"""Pruebas contra CharaStudio abierto: python tests/run.py [nombre]. Trabajan en una escena nueva y guardan antes una copia de la actual."""
import json, math, os, sys, tempfile, time
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="charamcp_"))
os.environ["SCENES_DIR"], os.environ["EXPORT_DIR"] = str(TMP / "scenes"), str(TMP / "images")
(TMP / "images").mkdir()
sys.path.insert(0, str(Path(__file__).parent.parent))
import animation as an
import server as s

J = json.loads
A, B = "female/MyChara/Alice.png", "female/MyChara/Emma.png"
SIT = "~ UFO DOAXVV/[Sitting on the floor]/2020_0102_2152_42_075.dat"


def dump(id): return next(o for o in s.call("dump")["objects"] if o["id"] == id)
def bones(id): return {k: v["bone_position"] for k, v in s.call("rig", id=id)["ik"].items()}
def far(a, b): return max(math.dist(a[k], b[k]) for k in a)


def fails(f, *a, **k):
    try: f(*a, **k)
    except s.ToolError: return
    raise AssertionError(f"debía fallar: {f.__name__}{a}{k}")


def flat(v, p=""):
    items = v.items() if isinstance(v, dict) else enumerate(v) if isinstance(v, (list, tuple)) else None
    return {p: v} if items is None else {k: x for i, y in items for k, x in flat(y, f"{p}/{i}").items()}


def same(a, b, eps=0.002):
    a, b = flat(a), flat(b)
    bad = [k for k in a.keys() | b.keys() if a.get(k) != b.get(k) and not
           (isinstance(a.get(k), (int, float)) and isinstance(b.get(k), (int, float)) and abs(a[k] - b[k]) <= eps)]
    assert not bad, [(k, a.get(k), b.get(k)) for k in bad[:5]]


def setup():
    """Monta la escena una vez; entre pruebas basta con deshacer, que es mucho más rápido que recargar tarjetas."""
    if setup.ids:
        try:
            s.set_expression(setup.ids[0], "neutral")  # garantiza al menos un paso que deshacer
            while J(s.undo(1))["remaining"] > setup.steps: pass
        except s.ToolError: pass  # una prueba anterior reabrió la escena y vació el historial
        return setup.ids
    s.open_studio_scene()
    a = J(s.add_character(A, position=[-.25, 0, 0]))["id"]
    b = J(s.add_character(B, position=[.25, 0, 0]))["id"]
    s.load_pose(a, SIT); s.load_pose(b, SIT)
    setup.ids, setup.steps = (a, b), 4
    return a, b


setup.ids = None


def test_contacto(a, b):
    r = J(s.reach(b, "left_hand", target_id=a, body_part="right_shoulder", side="above"))
    assert r["reachable"] and r["miss_distance"] < .01, r
    s.set_transform(a, position=[-.28, 0, 0])
    assert all(c["off_by"] < .02 for c in J(s.refresh_contacts()))
    fails(s.reach, b, "left_hand", target_id=9999, side="above")


def test_deshacer(a, b):
    before = s.call("scene"), bones(a), bones(b)
    n = 0
    for f in (lambda: s.set_expression(a, "sad"), lambda: s.set_hand(a, "left", "fist"), lambda: s.add_light("point", position=[0, 2, 1]),
              lambda: s.set_map(24, position=[0, 0, -1.4]), lambda: s.look_at(b, target_id=a), lambda: s.set_transform(b, position=[1, 0, 0])):
        f(); n += 1
    s.undo(n)
    same(before, (s.call("scene"), bones(a), bones(b)))


def test_escena_guardada(a, b):
    s.reach(b, "left_hand", target_id=a, body_part="right_shoulder", side="above")
    p = bones(a), bones(b)
    s.save_scene("t", tags=["x"])
    fails(s.save_scene, "t")
    ids = J(s.apply_scene("t", move=[4, 0, 0], yaw=90))["ids"]
    assert far(p[0], bones(ids["char1"])) < .01 and far(p[1], bones(ids["char2"])) < .01
    s.undo()
    assert len(s.call("scene")["objects"]) == 2
    fails(s.apply_scene, "../t"); fails(s.apply_scene, "nada")


def test_exportar(a, b):
    s.set_camera(target=[0, .8, 0], rotation=[5, 180, 0], distance=3)
    from PIL import Image
    x, y = (J(s.export_image("cg/t/scene_01", transparent=True)) for _ in range(2))
    assert x["file"].endswith("cg t_scene_01_010.webp") and y["file"].endswith("_020.webp")
    im = Image.open(x["file"])
    assert im.mode == "RGBA" and im.size == (1920, 1080) and im.getpixel((3, 3))[3] == 0 and im.getchannel("A").getextrema()[1] == 255
    fails(s.export_image, "../x")


def reopen():
    f = Path(s.call("save_studio_scene"))
    try: s.open_studio_scene(f.name, backup=False)
    finally: f.unlink()
    time.sleep(1)


def test_reabrir_torso(a, b):
    s.set_fk(a, [s.FkTarget(bone="cf_j_spine02", rotation=[12, 0, 0])], relative=True)
    p = bones(a); reopen()
    q = bones(a)
    assert far(p, q) < .005, {k: round(math.dist(p[k], q[k]), 4) for k in p if math.dist(p[k], q[k]) > .002}


def test_animacion(a, b):
    s.set_fk(a, [s.FkTarget(bone="cf_j_spine02", rotation=[2, 0, 0])], relative=True)
    g, d = s.call("guides", id=a), dump(a)["fk"]
    t = [an.track("guideObjectRot", [(0, d[n]), (1, [d[n][0], d[n][1] + 15, d[n][2]]), (2, d[n])], a, g["fk"][n], n) for n in ("cf_j_head", "cf_j_spine02")]
    s.call("tl_load", xml=an.document(t, 2))

    def poses():
        out = []
        for x in (0, .4, 1, 1.7): s.call("tl_seek", time=x); out.append((bones(a), dump(a)["fk"]["cf_j_head"]))
        return out
    p = poses()
    assert abs(p[2][1][1] - p[0][1][1] - 15) < .5
    reopen()
    q = poses()
    assert max(far(x[0], y[0]) for x, y in zip(p, q)) < .005
    folder = TMP / "v"; folder.mkdir()
    assert s.call("record", dir=str(folder), fps=30, frames=5, prewarm=2, start=0, width=640, height=360) == 5
    assert len(list(folder.glob("*.png"))) == 5
    s.call("tl_clear", alias="mcp:")
    assert [x["alias"] for x in s.call("tl_info")["tracks"]] == ["mcp:torso"]
    fails(s.call, "tl_load", xml=an.document([an.track("guideObjectRot", [(0, [0, 0, 0])], a, "no/existe")], 2))


if __name__ == "__main__":
    bad = 0
    for name, f in [(k, v) for k, v in list(globals().items()) if k.startswith("test_") and (len(sys.argv) < 2 or sys.argv[1] in k)]:
        t = time.time()
        ids = setup()
        try: f(*ids); print("ok   ", name, round(time.time() - t, 1), "s", flush=True)
        except Exception as e: bad += 1; print("FALLA", name, type(e).__name__, str(e)[:500], flush=True)
    sys.exit(bad)
