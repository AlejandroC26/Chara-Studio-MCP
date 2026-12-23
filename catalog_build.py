"""Captura y mide las poses no sexuales. Reanudable: python catalog_build.py [segundos]"""
import base64, io, json, re, sys, time
from pathlib import Path
from PIL import Image
import server as s

OUT = Path(__file__).parent / "catalog"
RAW, THUMBS = OUT / "raw.json", OUT / "thumbs"
# De las carpetas mixtas solo entra lo que se nombra; de las demás, todo (luego se revisa a la vista).
FOLDERS = {
    "~ UFO DOAXVV/[Crouching]": "", "~ UFO DOAXVV/[Girl sitting]": "", "~ UFO DOAXVV/[Kneeling]": "",
    "~ UFO DOAXVV/[Lying aside]": "", "~ UFO DOAXVV/[Sitting on the floor]": "", "~ UFO DOAXVV/[Sitting sideways]": "",
    "~ UFO DOAXVV/[Standing]": "", "~ UFO DOAXVV/[lie down]": "", "~AnteKorama/Combat": "", "~AnteKorama/Cute": "",
    "~AnteKorama/Katana Poses": "", "~AnteKorama/Wall Poses": "", "~Angerous": "", "~Shoe": "", "~Youth": "",
    "~Vible/vible lie": "", "~Vible/vible sitting": "", "~Vible/vible standing v0.4": "",
    "~Duck/Beauty": r"Beauty Pose|S (AraAra|Beautiful|Hnnng|ILoveYou|ImDaBest|Strutters|Thatsright|Tickle)$|LD (Ohohoho|Zion)",
    "~Duck/Bent Over": r"Casual", "~Duck/Combat": "",
    "~Duck/Meme": r"^(?!Dong|StepOn)", "~Duck/Prone": r"Relaxing|Lounging",
    "~Duck/Sitting": r"Crouch|LD Princess|Selfie|SD (Balled|OnThePhone|Proudy|ShortSweet|Waddup|Whispered)|X ",
    "~Duck/Standing": r"P 1$|S (Embar|GlassesAdjust|Hairbrush|MovieStar|Prayer|PushWall|Selfie)|ST (142|90|96)|STX|StretchUp|X (Committee|FloppyEars|Slammin|Twin)",
    "~Duck/v11 Kyle/Lying Down": r"Beachlove|Bedm|LetsStudy|Lounger",
    "~Duck/v11 Kyle/Sits": r"^(?!Gripper|PetalPlay)",
    "~Duck/v11 Kyle/Stands": r"^(?!AfterS1|Bullythe|CumDumpy|NiceArm|Bath|HotSpring)",
    "~Duck/v12": r"Yawn|Bumble|Cupholder|Darling|Icebreaker|Killer|MonoSit|Natural|Persian|Reversal|Rise|Serve|Sit |Slider|Special|Wine|^y$",
}


def poses():
    root = s.KOIKATSU_DIR / "UserData/studio/pose"
    seen = set()
    for folder, pattern in FOLDERS.items():
        for f in sorted((root / folder).iterdir()):
            name = f.name.split(".dat")[0].removesuffix(".png")
            if f.is_file() and re.search(pattern, name) and (folder, name) not in seen:
                seen.add((folder, name))
                yield f"{folder}/{f.name}"


def main(limit: float):
    THUMBS.mkdir(parents=True, exist_ok=True)
    raw = json.loads(RAW.read_text(encoding="utf-8")) if RAW.exists() else {}
    todo = [p for p in poses() if p not in raw]
    scene = s.call("scene")
    chars = [o["id"] for o in scene["objects"]]
    if len(chars) != 1 or scene["map"] != -1 or "Asmon" not in scene["objects"][0]["name"]:
        s.open_studio_scene()
        chars = [s.call("add_character", path="male/Koikatu_M_20260929223022423_Asmon V.png")["id"]]
        print("personaje:", s.call("scene")["objects"][0]["name"])
    a, end = chars[0], time.time() + limit
    for n, path in enumerate(todo):
        if time.time() > end:
            break
        number = len(raw)
        try:
            s.call("load_pose", id=a, path=path)
            ik = {k: v["bone_position"] for k, v in s.call("rig", id=a)["ik"].items()}
        except s.ToolError as e:
            raw[path] = {"error": str(e)}
            continue
        lo, hi = ([f(v[i] for v in ik.values()) for i in range(3)] for f in (min, max))
        hi[1] += .28
        middle = [(x + y) / 2 for x, y in zip(lo, hi)]
        size = max(hi[1] - lo[1], hi[0] - lo[0], hi[2] - lo[2], .9)
        tile = Image.new("RGB", (240, 160))
        for i, yaw in enumerate((180, 225)):
            s.call("camera", target=middle, rotation=[6, yaw, 0], distance=size * 2.95, fov=23)
            tile.paste(Image.open(io.BytesIO(base64.b64decode(s.call("capture", width=240, height=320, background=[.82, .85, .9])))).resize((120, 160)), (i * 120, 0))
        tile.save(THUMBS / f"{number:04d}.jpg", quality=85)
        raw[path] = {"n": number, "bones": ik, "issues": [i["detail"] for i in s.call("check")["issues"]]}
        if n % 25 == 24:
            RAW.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    RAW.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    print(len(raw), "hechas;", sum("error" in v for v in raw.values()), "con error; faltan", len([p for p in poses() if p not in raw]))


if __name__ == "__main__":
    main(float(sys.argv[1]) if len(sys.argv) > 1 else 1e9)
