"""Los tres bucles de muestra de la fase 6, sobre las escenas final_*. Uso: python tests/loops.py retrato,mesa,pared"""
import json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import server as s

J = json.loads
PLAN = {"retrato": (["happy"], .8), "mesa": (["happy", "calm"], .6), "pared": (["shy", "calm"], 0)}
for n in sys.argv[1].split(","):
    t, (moods, push) = time.time(), PLAN[n]
    s.open_studio_scene(backup=False)
    ids = J(s.apply_scene(f"final_{n}"))["ids"]
    for i, mood in enumerate(moods):
        r = s.add_idle([ids[f"char{i + 1}"]], mood, seed=11 + i, camera_push=push if i == 0 else 0)
    print(n, r, s.check_motion(), sep="\n", flush=True)
    print(s.export_video(f"fase6/{n}"), round(time.time() - t), "s", flush=True)
