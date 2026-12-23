// #name CharaStudio MCP bridge
// #proc_filter CharaStudio
// #desc Puente local (127.0.0.1) entre CharaStudio y el servidor MCP
//
// Lo carga BepInEx ScriptLoader desde <Koikatsu>/scripts. Solo C# 3 / .NET 3.5.
// Protocolo: una linea "token \t comando \t clave=valor&clave=valor" (valores con
// percent-encoding) -> una linea JSON {"ok":true,"result":...} o {"ok":false,"error":"..."}.
using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Reflection;
using System.Text;
using System.Threading;
using Studio;
using System.Xml;
using UnityEngine;
using Args = System.Collections.Generic.Dictionary<string, string>;
using Obj = System.Collections.Generic.Dictionary<string, object>;

public static class CharaStudioMcp
{
    static GameObject host;

    public static void Main()
    {
        // La carpeta scripts tambien la lee el juego principal: ahi no hacemos nada.
        if (!Process.GetCurrentProcess().ProcessName.ToLowerInvariant().StartsWith("charastudio")) return;
        host = new GameObject("CharaStudioMcpBridge");
        UnityEngine.Object.DontDestroyOnLoad(host);
        host.AddComponent<CharaStudioMcpBridge>();
    }

    public static void Unload()
    {
        if (host != null) UnityEngine.Object.DestroyImmediate(host);
        host = null;
    }
}

public class CharaStudioMcpBridge : MonoBehaviour
{
    class Job
    {
        public string Cmd;
        public Args Args;
        public string Response;
        public volatile bool Cancelled;
        public readonly ManualResetEvent Done = new ManualResetEvent(false);
    }

    const int JobTimeoutMs = 120000;
    const int BodyGroups = 1 | 2 | 4 | 8 | 16; // Body, piernas y brazos comparten el interruptor FK "Body"

    readonly Queue<Job> jobs = new Queue<Job>();
    readonly HashSet<ObjectCtrlInfo> created = new HashSet<ObjectCtrlInfo>();
    TcpListener listener;
    volatile bool running;
    string token, root, endpointFile;
    List<Obj> itemCache;

    void Awake()
    {
        root = Path.GetDirectoryName(Path.GetFullPath(Application.dataPath));
        endpointFile = Path.Combine(root, "BepInEx/config/CharaStudioMcp.endpoint");
        token = Guid.NewGuid().ToString("N");
        listener = new TcpListener(IPAddress.Loopback, 0);
        listener.Start();
        running = true;
        File.WriteAllText(endpointFile, ((IPEndPoint)listener.LocalEndpoint).Port + "\n" + token);
        Thread t = new Thread(AcceptLoop);
        t.IsBackground = true;
        t.Start();
        UnityEngine.Debug.Log("[CharaStudioMcp] escuchando en 127.0.0.1:" + ((IPEndPoint)listener.LocalEndpoint).Port);
    }

    void OnDestroy()
    {
        running = false;
        Unhook(null);
        if (listener != null) listener.Stop();
        try { File.Delete(endpointFile); } catch (IOException) { }
    }

    // ---------------------------------------------------------------- red

    void AcceptLoop()
    {
        while (running)
        {
            try
            {
                TcpClient c = listener.AcceptTcpClient();
                Thread t = new Thread(delegate() { Serve(c); });
                t.IsBackground = true;
                t.Start();
            }
            catch (Exception) { if (running) Thread.Sleep(100); }
        }
    }

    void Serve(TcpClient client)
    {
        try
        {
            client.ReceiveTimeout = 10000;
            using (NetworkStream s = client.GetStream())
            {
                StreamReader reader = new StreamReader(s, new UTF8Encoding(false));
                string line = reader.ReadLine();
                byte[] data = new UTF8Encoding(false).GetBytes(Dispatch(line) + "\n");
                s.Write(data, 0, data.Length);
                s.Flush();
            }
        }
        catch (Exception) { /* cliente desconectado */ }
        finally { client.Close(); }
    }

    string Dispatch(string line)
    {
        string[] parts = (line ?? "").Split('\t');
        if (parts.Length != 3 || parts[0] != token) return Fail("no autorizado");
        Job job = new Job();
        job.Cmd = parts[1];
        job.Args = new Args();
        foreach (string pair in parts[2].Split('&'))
        {
            int eq = pair.IndexOf('=');
            if (eq > 0) job.Args[pair.Substring(0, eq)] = Uri.UnescapeDataString(pair.Substring(eq + 1));
        }
        lock (jobs) jobs.Enqueue(job);
        if (job.Done.WaitOne(job.Cmd == "record" ? 900000 : JobTimeoutMs, false)) return job.Response;
        job.Cancelled = true;
        return Fail("CharaStudio no respondio a tiempo (puede estar cargando)");
    }

    void Update()
    {
        if (Time.frameCount % 30 == 0 && Singleton<Studio.Studio>.IsInstance()) { Tl.HookBodies(); Copies.Refresh(); Pe.Relink(); }
        Pe.SettleAll();
        Job job = null;
        lock (jobs) if (jobs.Count > 0) job = jobs.Dequeue();
        if (job == null || job.Cancelled) return;
        if (job.Cmd == "capture") { StartCoroutine(Capture(job)); return; }
        if (job.Cmd == "tl_sample") { StartCoroutine(Sample(job)); return; }
        if (job.Cmd == "record") { StartCoroutine(Record(job)); return; }
        if (job.Cmd == "screenshot") { StartCoroutine(Screenshot(job)); return; }
        if (job.Cmd == "capture_views") { StartCoroutine(CaptureViews(job)); return; }
        StartCoroutine(RunJob(job));
    }

    // Al final del cuadro los huesos ya estan donde se ven.
    IEnumerator RunJob(Job job)
    {
        yield return new WaitForEndOfFrame();
        Work after = null;
        Finish(job, delegate
        {
            object res = Run(job.Cmd, job.Args);
            after = res as Work;
            return after == null ? res : null;
        }, delegate { return after == null; });
        if (after != null) StartCoroutine(FinishLater(job, after));
    }

    // Los comandos que miden su resultado esperan a que FK e IK se hayan aplicado.
    static IEnumerator FinishLater(Job job, Work after)
    {
        for (int i = 0; i < 8; i++) yield return new WaitForEndOfFrame(); // las medidas de BonemodX tardan unos 6 en asentarse
        while (Singleton<Map>.IsInstance() && Singleton<Map>.Instance.isLoading && !job.Cancelled) yield return null;
        if (nextMap != -1)
        {
            for (int i = 0; i < 300 && (i < 5 || AnyDead()); i++) yield return new WaitForEndOfFrame();
            St.AddMap(nextMap, true, true, true);
            nextMap = -1;
            yield return null;
            while (Singleton<Map>.Instance.isLoading && !job.Cancelled) yield return null;
        }
        if (Singleton<Studio.Studio>.IsInstance() && Singleton<Map>.IsInstance() && MapKey() != settledMap)
        {
            for (int i = 0; i < 4; i++) yield return new WaitForEndOfFrame(); // ObjectMap empieza a separar las piezas un cuadro despues
            while (MapBusy() && !job.Cancelled) yield return null;
            settledMap = MapKey();
        }
        while (openDone != null && !openDone() && !job.Cancelled) yield return null;
        openDone = null;
        for (int i = 0; i < 300 && AnyDead(); i++) yield return null; // al quitar un mapa sus objetos tardan en irse
        Finish(job, after);
    }

    delegate object Work();

    delegate bool Check();

    static void Finish(Job job, Work work) { Finish(job, work, delegate { return true; }); }

    static void Finish(Job job, Work work, Check done)
    {
        try
        {
            Obj ok = new Obj();
            ok["ok"] = true;
            ok["result"] = work();
            if (!done()) return;
            job.Response = Json(ok);
        }
        catch (Exception e)
        {
            if (!(e is ArgumentException)) UnityEngine.Debug.LogException(e);
            job.Response = Fail(e is ArgumentException ? e.Message : e.GetType().Name + ": " + e.Message);
        }
        job.Done.Set();
    }

    static string Fail(string msg)
    {
        Obj o = new Obj();
        o["ok"] = false;
        o["error"] = msg;
        return Json(o);
    }

    // ---------------------------------------------------------------- comandos

    static Studio.Studio St { get { return Singleton<Studio.Studio>.Instance; } }

    static void RequireReady()
    {
        if (!Singleton<Studio.Studio>.IsInstance() || !Singleton<Info>.IsInstance() || !Singleton<Info>.Instance.isLoadList)
            throw new ArgumentException("CharaStudio todavia esta cargando");
    }

    static readonly string[] Mutating = { "add_character", "add_item", "transform", "remove", "load_pose", "set_ik",
        "set_fk", "posture", "plant", "reach", "look_at", "place_relative", "sit_on", "refresh_contacts",
        "face", "mix_face", "thaw_face", "set_shapes", "set_bones", "set_physics", "set_links", "set_joints", "hand", "attach", "detach", "drop", "effects", "set_clothes", "add_light", "set_light", "set_map", "apply_scene", "tl_load", "tl_clear", "animate_ready", "map_edit", "map_copy" };

    object Run(string cmd, Args a)
    {
        RequireReady();
        if (Array.IndexOf(Mutating, cmd) < 0 || Flag(a, "continued")) return Execute(cmd, a);
        Snapshot s = new Snapshot(a.ContainsKey("label") ? a["label"] : cmd);
        object res = Execute(cmd, a); // si falla no se guarda nada en el historial
        history.Add(s);
        if (history.Count > MaxHistory) history.RemoveAt(0);
        if (res is Work) return res;
        Work settled = delegate { return res; };
        return settled;
    }

    object Execute(string cmd, Args a)
    {
        switch (cmd)
        {
            case "scene": return Scene();
            case "find_files": return FindFiles(a);
            case "add_character": return AddCharacter(a);
            case "find_items": return FindItems(a);
            case "add_item": return AddItem(a);
            case "transform": return SetTransform(a);
            case "remove": return Remove(a);
            case "load_pose": return LoadPose(a);
            case "rig": return Rig(GetChar(a));
            case "set_ik": return SetIk(a);
            case "set_fk": return SetFk(a);
            case "posture": return Posture(a);
            case "drop": return Drop(a);
            case "effects": return Effects(a);
            case "get_effects": return ReadEffects();
            case "filters": return Filters();
            case "shot": return Shot(a);
            case "set_clothes": return SetClothes(a);
            case "plant": return Plant(a);
            case "reach": return Reach(a);
            case "look_at": return LookAt(a);
            case "place_relative": return PlaceRelative(a);
            case "sit_on": return SitOn(a);
            case "refresh_contacts": return RefreshContacts();
            case "check": return CheckScene(a);
            case "has_skirt": return HasSkirt(GetChar(a));
            case "skirt": return SkirtMesh(GetChar(a));
            case "skin": return Skin(a);
            case "surface": return Surface(a);
            case "below": return Below(a);
            case "fit_contact": return FitContact(a);
            case "soles":
            {
                OCIChar who = GetChar(a);
                Work read = delegate { return new object[] { SoleMesh(who, "_L"), SoleMesh(who, "_R") }; };
                return read;
            }
            case "exposed": return Exposed(a);
            case "face": return SetFace(a);
            case "shapes": return Pe.Shapes(GetObj(a));
            case "physics": return Pe.Physics(a);
            case "colliders": return Pe.Colliders(a);
            case "strand_depth": return Pe.StrandDepth(a);
            case "set_links": return Pe.SetLinks(a);
            case "links": return Pe.Links(GetObj(a));
            case "set_physics": return Pe.SetPhysics(a);
            case "set_joints": return Pe.SetJoints(a);
            case "mix_face": return Pe.Mix(a);
            case "thaw_face": return Pe.Thaw(GetChar(a));
            case "set_shapes": return Pe.SetShapes(a);
            case "face_bones": return Pe.Bones(a);
            case "set_bones": return Pe.SetBones(a);
            case "bone_locals": return Pe.Locals(a);
            case "hand": return SetHand(a);
            case "options": return Options(a);
            case "attach": return Attach(a);
            case "detach": return Detach(a);
            case "add_light": return AddLight(a);
            case "set_light": return SetLight(a);
            case "set_map": return SetMap(a);
            case "map_parts": { Work read = delegate { return ListParts(a); }; if (Flag(a, "view")) return read; return read(); } // la camara tarda unos cuadros en colocarse
            case "map_pick": { Work read = delegate { return PickParts(a); }; return read; }
            case "map_edit": return EditPart(a);
            case "map_copy": return CopyPart(a);
            case "apply_scene": return "ok"; // solo crea el punto de deshacer; el servidor manda el resto con "continued"
            case "dump": return Dump(a);
            case "pose_state": return PoseState(a);
            case "add_contact": return AddContact(a);
            case "item_colors": return ItemColors(a);
            case "save_studio_scene": return SaveStudioScene();
            case "render": return Render(a);
            case "guides": return Guides(GetChar(a));
            case "mods": return Mods(a);
            case "tl_load": return Tl.Load(Str(a, "xml"));
            case "tl_info": return Tl.Describe();
            case "tl_seek": return Tl.SeekTo(Num(Str(a, "time")));
            case "tl_play": Tl.Call(Flag(a, "on") ? "Play" : "Pause"); return "ok";
            case "tl_clear": return Tl.Clear(Str(a, "alias"), a.ContainsKey("id") ? Int(a, "id") : -1);
            case "joints": return Joints(GetChar(a));
            case "look_front":
            {
                // Mirar al frente equivale a un objetivo lejano justo delante de la cabeza.
                OCIChar c = GetChar(a);
                c.ChangeLookEyesPtn(4, false);
                c.lookAtInfo.targetInfo.changeAmount.pos = new Vector3(0f, 0.1f, 1.5f);
                return "ok";
            }
            case "pin": return Pin(a);
            case "full": { OCIChar who = GetChar(a); EnableBoth(who); Work read = delegate { return Full(who); }; return read; }
            case "hand_shape": return HandShape(a);
            case "bounds":
            {
                ObjectCtrlInfo what;
                if (!St.dicObjectCtrl.TryGetValue(Int(a, "id"), out what)) throw new ArgumentException("no existe ese id");
                Bounds box;
                if (!WorldBounds(what, out box)) throw new ArgumentException("ese objeto no tiene volumen visible");
                Obj size = new Obj();
                size["center"] = box.center;
                size["size"] = box.size;
                return size;
            }
            case "animate_ready": return AnimateReady(a);
            case "open_scene": return OpenScene(a);
            case "undo": return Undo(a);
            case "camera": return SetCamera(a);
            case "camera_slots": return CameraSlots(a);
        }
        throw new ArgumentException("comando desconocido: " + cmd);
    }

    static GameObject Body(ObjectCtrlInfo o)
    {
        return o is OCIItem ? ((OCIItem)o).objectItem : o is OCILight ? ((OCILight)o).objectLight
            : o is OCIFolder ? ((OCIFolder)o).objectItem : o.guideObject != null ? o.guideObject.gameObject : null;
    }

    static bool Dead(ObjectCtrlInfo o) { return Body(o) == null; }

    static bool AnyDead()
    {
        foreach (KeyValuePair<int, ObjectCtrlInfo> kv in St.dicObjectCtrl) if (Dead(kv.Value)) return true;
        return false;
    }

    // El plugin ObjectMap mete cada pieza del mapa (cientos) en la lista de objetos. No siempre cuelgan de mapRoot,
    // pero nunca estan registradas en la escena, que solo guarda los objetos de primer nivel.
    static bool MapPart(ObjectCtrlInfo o)
    {
        if (!(o is OCIItem || o is OCIFolder || o is OCILight) || o.treeNodeObject == null) return false;
        TreeNodeObject n = o.treeNodeObject;
        while (n.parent != null) n = n.parent;
        ObjectCtrlInfo top;
        return St.dicInfo.TryGetValue(n, out top) && !St.sceneInfo.dicObject.ContainsKey(top.objectInfo.dicKey);
    }

    // Objetos propios de la escena, sin piezas del mapa ni restos a medio borrar.
    static List<KeyValuePair<int, ObjectCtrlInfo>> Objects()
    {
        List<KeyValuePair<int, ObjectCtrlInfo>> l = new List<KeyValuePair<int, ObjectCtrlInfo>>();
        foreach (KeyValuePair<int, ObjectCtrlInfo> kv in St.dicObjectCtrl)
            if (!Dead(kv.Value) && !MapPart(kv.Value)) l.Add(kv);
        return l;
    }

    object Scene()
    {
        List<object> objs = new List<object>();
        foreach (KeyValuePair<int, ObjectCtrlInfo> kv in Objects()) objs.Add(Describe(kv.Key, kv.Value));
        Obj r = new Obj();
        r["objects"] = objs;
        r["map"] = St.sceneInfo.map;
        r["camera"] = CameraState();
        return r;
    }

    static Obj Describe(int id, ObjectCtrlInfo o)
    {
        string[] kinds = { "character", "item", "light", "folder", "route", "camera" };
        Obj d = new Obj();
        d["id"] = id;
        d["kind"] = o.kind >= 0 && o.kind < kinds.Length ? kinds[o.kind] : o.kind.ToString();
        d["name"] = o.treeNodeObject != null ? o.treeNodeObject.textName : "";
        d["position"] = o.objectInfo.changeAmount.pos;
        d["rotation"] = o.objectInfo.changeAmount.rot;
        d["scale"] = o.objectInfo.changeAmount.scale;
        d["visible"] = o.treeNodeObject == null || o.treeNodeObject.visible;
        if (o.parentInfo != null) d["parent"] = o.parentInfo.objectInfo.dicKey;
        OCIChar c = o as OCIChar;
        Bounds b;
        if ((o is OCIItem || Copies.Is(o)) && WorldBounds(o, out b))
        {
            d["bounds_center"] = b.center;
            d["bounds_size"] = b.size;
        }
        OCILight li = o as OCILight;
        if (li != null)
        {
            Color q = li.lightInfo.color;
            d["light"] = li.lightType.ToString();
            d["color"] = new Vector3(q.r, q.g, q.b);
            d["intensity"] = li.lightInfo.intensity;
            d["range"] = li.lightInfo.range;
            d["spot_angle"] = li.lightInfo.spotAngle;
        }
        if (c != null)
        {
            d["pose_mode"] = Mode(c);
            d["sex"] = c.sex == 0 ? "male" : "female";
        }
        return d;
    }

    static string Mode(OCIChar c)
    {
        OICharInfo i = c.oiCharInfo;
        return i.enableIK && i.enableFK ? "FK+IK" : i.enableIK ? "IK" : i.enableFK ? "FK" : "animation";
    }

    string BaseDir(string kind)
    {
        if (kind == "character") return Path.Combine(root, "UserData/chara");
        if (kind == "pose") return Path.Combine(root, "UserData/studio/pose");
        throw new ArgumentException("kind debe ser character o pose");
    }

    // Solo se abren archivos dentro de la carpeta esperada.
    string ResolveFile(string kind, string rel)
    {
        string dir = Path.GetFullPath(BaseDir(kind)) + Path.DirectorySeparatorChar;
        string full = Path.GetFullPath(Path.Combine(dir, rel));
        if (!full.StartsWith(dir, StringComparison.OrdinalIgnoreCase) || !File.Exists(full))
            throw new ArgumentException("no existe ese archivo: " + rel);
        return full;
    }

    object FindFiles(Args a)
    {
        string kind = Str(a, "kind");
        string dir = Path.GetFullPath(BaseDir(kind));
        List<object> all = new List<object>();
        foreach (string f in Directory.GetFiles(dir, kind == "pose" ? "*.dat" : "*.png", SearchOption.AllDirectories))
        {
            string rel = f.Substring(dir.Length + 1).Replace('\\', '/');
            string label = "/" + rel;
            if (kind == "pose")
            {
                // El nombre visible de la pose va dentro del archivo.
                try { label = label + " " + PauseCtrl.LoadName(f); } catch (Exception) { }
            }
            if (!Matches(label, a)) continue;
            Obj o = new Obj();
            o["path"] = rel;
            if (label.Length > rel.Length + 1) o["name"] = label.Substring(rel.Length + 2);
            all.Add(o);
        }
        return Page(all, a);
    }

    object AddCharacter(Args a)
    {
        string rel = Str(a, "path");
        string full = ResolveFile("character", rel);
        bool male = rel.Replace('\\', '/').StartsWith("male/", StringComparison.OrdinalIgnoreCase);
        Obj d = (Obj)Added(a, delegate { if (male) St.AddMale(full); else St.AddFemale(full); });
        cards[St.dicObjectCtrl[(int)d["id"]]] = rel.Replace('\\', '/');
        return d;
    }

    object AddItem(Args a)
    {
        int g = Int(a, "group"), c = Int(a, "category"), n = Int(a, "no");
        Dictionary<int, Dictionary<int, Dictionary<int, Info.ItemLoadInfo>>> d = Singleton<Info>.Instance.dicItemLoadInfo;
        if (!d.ContainsKey(g) || !d[g].ContainsKey(c) || !d[g][c].ContainsKey(n))
            throw new ArgumentException("el item " + g + "/" + c + "/" + n + " no existe; busca uno con find_items (los numeros de los mods cambian al reiniciar CharaStudio)");
        return Added(a, delegate { St.AddItem(g, c, n); });
    }

    object Added(Args a, Action add)
    {
        HashSet<int> before = new HashSet<int>(St.dicObjectCtrl.Keys);
        add();
        foreach (KeyValuePair<int, ObjectCtrlInfo> kv in new Dictionary<int, ObjectCtrlInfo>(St.dicObjectCtrl))
        {
            if (before.Contains(kv.Key)) continue;
            created.Add(kv.Value);
            ApplyTransform(kv.Value, a);
            return Describe(kv.Key, kv.Value);
        }
        throw new ArgumentException("CharaStudio no agrego el objeto (revisa output_log.txt)");
    }

    object FindItems(Args a)
    {
        if (itemCache == null) itemCache = BuildItems();
        List<object> hits = new List<object>();
        foreach (Obj o in itemCache)
            if (Matches(o["name"] + " " + o["folder"], a)) hits.Add(o);
        return Page(hits, a);
    }

    static List<Obj> BuildItems()
    {
        Info info = Singleton<Info>.Instance;
        List<Obj> list = new List<Obj>();
        foreach (KeyValuePair<int, Dictionary<int, Dictionary<int, Info.ItemLoadInfo>>> g in info.dicItemLoadInfo)
            foreach (KeyValuePair<int, Dictionary<int, Info.ItemLoadInfo>> c in g.Value)
            {
                Info.GroupInfo gi;
                string folder = "";
                if (info.dicItemGroupCategory.TryGetValue(g.Key, out gi))
                {
                    string cat;
                    folder = Translate(gi.name) + "/" + (gi.dicCategory.TryGetValue(c.Key, out cat) ? Translate(cat) : "");
                }
                foreach (KeyValuePair<int, Info.ItemLoadInfo> n in c.Value)
                {
                    Obj o = new Obj();
                    o["group"] = g.Key;
                    o["category"] = c.Key;
                    o["no"] = n.Key;
                    o["name"] = Translate(n.Value.name);
                    o["folder"] = folder;
                    list.Add(o);
                }
            }
        return list;
    }

    object SetTransform(Args a)
    {
        ObjectCtrlInfo o = GetObj(a);
        ApplyTransform(o, a);
        return Describe(Int(a, "id"), o);
    }

    static void ApplyTransform(ObjectCtrlInfo o, Args a)
    {
        ChangeAmount ca = o.objectInfo.changeAmount;
        if (a.ContainsKey("position")) ca.pos = Vec(a["position"]);
        if (a.ContainsKey("rotation")) ca.rot = Vec(a["rotation"]);
        if (a.ContainsKey("scale")) ca.scale = Vec(a["scale"]);
    }

    object Remove(Args a)
    {
        ObjectCtrlInfo o = GetObj(a);
        if (!created.Contains(o) && !Copies.Is(o))
            throw new ArgumentException("solo se pueden quitar objetos agregados por el MCP en esta sesion");
        if (HasChildren(o)) throw new ArgumentException("el objeto lleva otros sujetos; usa antes detach o quitalos");
        Delete(o);
        return "ok";
    }

    static bool HasChildren(ObjectCtrlInfo o)
    {
        foreach (KeyValuePair<int, ObjectCtrlInfo> kv in St.dicObjectCtrl) if (kv.Value.parentInfo == o) return true;
        return false;
    }

    void Delete(ObjectCtrlInfo o)
    {
        // Igual que el boton Borrar: seleccionar primero evita dejar un nodo muerto en la seleccion.
        St.treeNodeCtrl.SelectSingle(o.treeNodeObject, false);
        St.treeNodeCtrl.DeleteNode();
        Singleton<UndoRedoManager>.Instance.Clear();
        created.Remove(o);
    }

    static bool Alive(ObjectCtrlInfo o)
    {
        ObjectCtrlInfo now;
        return St.dicObjectCtrl.TryGetValue(o.objectInfo.dicKey, out now) && now == o; // los id se reutilizan
    }

    // ---------------------------------------------------------------- deshacer

    const int MaxHistory = 30;
    readonly List<Snapshot> history = new List<Snapshot>();

    class Snapshot
    {
        public readonly string Label;
        public readonly List<ObjectCtrlInfo> Objects = new List<ObjectCtrlInfo>();
        readonly List<Action> restore = new List<Action>();
        readonly List<Contact> savedContacts = new List<Contact>(contacts);
        readonly Obj effects = ReadEffects();
        readonly int map = St.sceneInfo.map;
        readonly string tracks = Tl.Export();
        readonly float time = Tl.Now;
        readonly Vector3 mapPos = St.sceneInfo.caMap.pos, mapRot = St.sceneInfo.caMap.rot;
        readonly List<PartState> parts = PartStates();

        public Snapshot(string label)
        {
            Label = label;
            foreach (KeyValuePair<int, ObjectCtrlInfo> kv in CharaStudioMcpBridge.Objects())
            {
                ObjectCtrlInfo o = kv.Value;
                Objects.Add(o);
                Action change = Save(o.objectInfo.changeAmount, true);
                TreeNodeObject parent = o.treeNodeObject.parent;
                bool shown = o.treeNodeObject.visible, copy = Copies.Is(o);
                Action light = o is OCILight ? SaveLight((OCILight)o) : null;
                Action pose = o is OCIChar ? SavePose((OCIChar)o) : o is OCIItem ? Pe.Save(o) : null;
                restore.Add(delegate
                {
                    if (!Alive(o)) return;
                    if (o.treeNodeObject.parent != parent) St.treeNodeCtrl.SetParent(o.treeNodeObject, parent);
                    change();
                    if (copy && o.treeNodeObject.visible != shown) o.treeNodeObject.visible = shown;
                    if (light != null) light();
                    if (pose != null) pose();
                });
            }
        }

        public void Restore()
        {
            foreach (Action a in restore) a();
            if (St.sceneInfo.map == map) RestoreParts(parts);
            if (St.sceneInfo.map != map) ChangeMap(map);
            if (Json(ReadEffects()) != Json(effects)) WriteEffects(effects);
            contacts.Clear();
            foreach (Contact k in savedContacts) if (k.Valid) contacts.Add(k);
            Tl.Restore(tracks, time);
        }

        // Cargar un mapa lo devuelve al origen, asi que se recoloca cuando ya termino.
        public void PlaceMap()
        {
            St.sceneInfo.caMap.pos = mapPos;
            St.sceneInfo.caMap.rot = mapRot;
            RestoreParts(parts); // tras recargar un mapa, sus piezas vuelven a estar como venian
            Copies.Refresh();
        }

        static Action Save(ChangeAmount ca, bool all)
        {
            Vector3 pos = ca.pos, rot = ca.rot, scale = ca.scale;
            return delegate
            {
                if (ca.pos != pos) ca.pos = pos;
                if (ca.rot != rot) ca.rot = rot;
                if (all && ca.scale != scale) ca.scale = scale;
            };
        }

        static Action SaveLight(OCILight o)
        {
            OILightInfo i = o.lightInfo;
            Color color = i.color;
            float intensity = i.intensity, range = i.range, angle = i.spotAngle;
            bool shadow = i.shadow;
            return delegate
            {
                o.SetColor(color);
                o.SetIntensity(intensity, true);
                o.SetRange(range, true);
                o.SetSpotAngle(angle, true);
                o.SetShadow(shadow, true);
            };
        }

        static Action SaveFace(OCIChar c)
        {
            ChaControl h = c.charInfo;
            ChaFileStatus f = c.charFileStatus;
            int brow = f.eyebrowPtn, eyes = f.eyesPtn, mouth = f.mouthPtn;
            float eyesOpen = f.eyesOpenMax, mouthOpen = c.oiCharInfo.mouthOpen, blush = f.hohoAkaRate;
            bool blink = f.eyesBlink;
            byte tears = f.tearsLv;
            int left = c.oiCharInfo.handPtn[0], right = c.oiCharInfo.handPtn[1];
            return delegate
            {
                if (f.eyebrowPtn != brow) h.ChangeEyebrowPtn(brow, false);
                if (f.eyesPtn != eyes) h.ChangeEyesPtn(eyes, false);
                if (f.mouthPtn != mouth) h.ChangeMouthPtn(mouth, false);
                if (f.eyesOpenMax != eyesOpen) c.ChangeEyesOpen(eyesOpen);
                if (c.oiCharInfo.mouthOpen != mouthOpen) c.ChangeMouthOpen(mouthOpen);
                if (f.hohoAkaRate != blush) c.SetHohoAkaRate(blush);
                if (f.tearsLv != tears) c.SetTearsLv(tears);
                if (f.eyesBlink != blink) c.ChangeBlink(blink);
                if (c.oiCharInfo.handPtn[0] != left) c.ChangeHandAnime(0, left);
                if (c.oiCharInfo.handPtn[1] != right) c.ChangeHandAnime(1, right);
            };
        }

        static Action SaveClothes(OCIChar c)
        {
            Obj was = Clothes(c);
            Args a = new Args();
            foreach (KeyValuePair<string, object> kv in was)
            {
                List<object> l = kv.Value as List<object>;
                a[kv.Key] = l == null ? kv.Value.ToString() : string.Join(",", l.ConvertAll<string>(delegate(object x) { return x.ToString(); }).ToArray());
            }
            string before = Json(was);
            return delegate { if (Json(Clothes(c)) != before) ApplyClothes(c, a); };
        }

        static Action SavePose(OCIChar c)
        {
            Action face = SaveFace(c), clothes = SaveClothes(c), detail = Pe.Save(c), mix = Pe.SaveLive(c);
            OICharInfo info = c.oiCharInfo;
            bool fk = info.enableFK, ik = info.enableIK;
            bool[] aFk = (bool[])info.activeFK.Clone(), aIk = (bool[])info.activeIK.Clone(), expr = (bool[])info.expression.Clone();
            int g = info.animeInfo.group, cat = info.animeInfo.category, no = info.animeInfo.no;
            float speed = c.animeSpeed, when = c.charAnimeCtrl.animator.GetCurrentAnimatorStateInfo(0).normalizedTime;
            int eyes = c.charFileStatus.eyesLookPtn;
            List<Action> values = new List<Action>();
            foreach (OCIChar.BoneInfo b in c.listBones) values.Add(Save(b.boneInfo.changeAmount, false));
            foreach (OCIChar.IKInfo i in c.listIKTarget) values.Add(Save(i.targetInfo.changeAmount, false));
            values.Add(Save(c.lookAtInfo.targetInfo.changeAmount, false));
            return delegate
            {
                Unhook(c);
                // Congelada, tambien importa el instante: decide la altura de la cadera.
                if (info.animeInfo.group != g || info.animeInfo.category != cat || info.animeInfo.no != no ||
                    speed == 0f && c.charAnimeCtrl.animator.GetCurrentAnimatorStateInfo(0).normalizedTime != when) c.LoadAnime(g, cat, no, when % 1f);
                for (int i = 0; i < expr.Length; i++) if (info.expression[i] != expr[i]) c.EnableExpressionCategory(i, expr[i]);
                if (fk && ik) EnableBoth(c);
                else
                {
                    if (info.enableIK && !ik) c.ActiveKinematicMode(OICharInfo.KinematicMode.IK, false, true);
                    if (info.enableFK && !fk) c.ActiveKinematicMode(OICharInfo.KinematicMode.FK, false, true);
                }
                aFk.CopyTo(info.activeFK, 0);
                aIk.CopyTo(info.activeIK, 0);
                if (fk && ik)
                {
                    for (int i = 0; i < aFk.Length; i++) SetFkGroup(c, FKCtrl.parts[i], aFk[i]);
                    for (int i = 0; i < aIk.Length; i++) SetIkGroup(c, i, aIk[i]);
                }
                else if (fk) c.ActiveKinematicMode(OICharInfo.KinematicMode.FK, true, true);
                else if (ik) c.ActiveKinematicMode(OICharInfo.KinematicMode.IK, true, true);
                foreach (Action a in values) a();
                c.animeSpeed = speed;
                face();
                clothes();
                mix();
                detail();
                if (c.charFileStatus.eyesLookPtn != eyes) c.ChangeLookEyesPtn(eyes, false);
            };
        }
    }

    object Undo(Args a)
    {
        int steps = Int(a, "steps");
        if (steps < 1) throw new ArgumentException("steps debe ser 1 o mas");
        if (history.Count == 0) throw new ArgumentException("no hay cambios del MCP para deshacer");
        steps = Math.Min(steps, history.Count);
        int first = history.Count - steps;
        List<object> undone = new List<object>(), notes = new List<object>();
        for (int i = history.Count - 1; i >= first; i--)
        {
            undone.Add(history[i].Label);
            if (history[i].Label == "remove") notes.Add("un objeto quitado con remove_object no se puede recuperar");
        }
        Snapshot s = history[first];
        history.RemoveRange(first, steps);
        s.Restore();
        List<ObjectCtrlInfo> extra = new List<ObjectCtrlInfo>();
        foreach (ObjectCtrlInfo o in created) if (!s.Objects.Contains(o) && Alive(o)) extra.Add(o);
        for (bool again = true; again; )
        {
            again = false;
            foreach (ObjectCtrlInfo o in extra.ToArray())
            {
                if (HasChildren(o)) continue; // primero los hijos
                Delete(o);
                extra.Remove(o);
                again = true;
            }
        }
        foreach (ObjectCtrlInfo o in extra) notes.Add("no se quito " + o.treeNodeObject.textName + ": lleva otros objetos sujetos");
        Obj r = new Obj();
        r["undone"] = undone;
        r["remaining"] = history.Count;
        if (notes.Count > 0) r["notes"] = notes;
        Work after = delegate { s.PlaceMap(); return r; };
        return after;
    }

    // ---------------------------------------------------------------- contactos

    // Recuerda donde debe estar una mano o pie respecto a lo que toca.
    class Contact
    {
        public OCIChar Char;
        public string Limb;
        public int Group;
        public ObjectCtrlInfo Target; // null = punto fijo del mundo
        public Transform Anchor;
        public Vector3 Wrist;
        public Quaternion Rot;

        public bool Valid { get { return Alive(Char) && (Target == null || (Alive(Target) && Anchor != null)); } }
        public Vector3 WorldWrist { get { return Anchor != null ? Anchor.TransformPoint(Wrist) : Wrist; } }
        public Quaternion WorldRot { get { return Anchor != null ? Anchor.rotation * Rot : Rot; } }
    }

    static readonly List<Contact> contacts = new List<Contact>();

    static void DropContact(OCIChar c, int group)
    {
        contacts.RemoveAll(delegate(Contact k) { return k.Char == c && (group == 0 || k.Group == group); });
    }

    static List<object> ContactReport()
    {
        contacts.RemoveAll(delegate(Contact k) { return !k.Valid; });
        List<object> l = new List<object>();
        foreach (Contact k in contacts)
        {
            Obj o = new Obj();
            o["id"] = k.Char.objectInfo.dicKey;
            o["limb"] = k.Limb;
            if (k.Target != null) o["target_id"] = k.Target.objectInfo.dicKey;
            o["off_by"] = Vector3.Distance(Bone(k.Char, EndBone(k.Limb)).position, k.WorldWrist);
            l.Add(o);
        }
        return l;
    }

    static string EndBone(string limb)
    {
        return (limb.EndsWith("hand") ? "cf_j_hand" : "cf_j_leg03") + (limb.StartsWith("left") ? "_L" : "_R");
    }

    static object RefreshContacts()
    {
        ContactReport();
        if (contacts.Count == 0) throw new ArgumentException("no hay contactos recordados; se crean con reach");
        foreach (Contact k in contacts)
        {
            // Si ya esta en su sitio no se toca: recolocarlo cambiaria el codo.
            if (Vector3.Distance(Bone(k.Char, EndBone(k.Limb)).position, k.WorldWrist) < 0.002f) continue;
            EnableBoth(k.Char);
            UseIk(k.Char, (OIBoneInfo.BoneGroup)k.Group);
            OCIChar.IKInfo ik = Ik(k.Char, EndBone(k.Limb));
            if (k.Limb.EndsWith("hand")) SetWorldRot(ik.guideObject, ik.targetInfo.changeAmount, k.WorldRot);
            bool arm = k.Limb.EndsWith("hand");
            Vector3 start = Bone(k.Char, (arm ? "cf_j_arm00" : "cf_j_thigh00") + (k.Limb.StartsWith("left") ? "_L" : "_R")).position;
            PlaceLimb(k.Char, k.Limb, k.WorldWrist, start, k.WorldRot);
        }
        Work after = delegate { return ContactReport(); };
        return after;
    }

    // Lleva muneca o tobillo a un punto y orienta codo (abajo y afuera) o rodilla (al frente).
    static void PlaceLimb(OCIChar c, string limb, Vector3 wrist)
    {
        string s = limb.StartsWith("left") ? "_L" : "_R";
        Transform end = Bone(c, EndBone(limb));
        PlaceLimb(c, limb, wrist, Bone(c, (limb.EndsWith("hand") ? "cf_j_arm00" : "cf_j_thigh00") + s).position, end.rotation);
    }

    // start: hombro o cadera donde va a quedar (puede moverse en este mismo comando).
    static void PlaceLimb(OCIChar c, string limb, Vector3 wrist, Vector3 start, Quaternion endRot)
    {
        bool hand = limb.EndsWith("hand");
        string s = limb.StartsWith("left") ? "_L" : "_R";
        Transform body = c.guideObject.transformTarget;
        OCIChar.IKInfo end = Ik(c, EndBone(limb)), mid = Ik(c, (hand ? "cf_j_forearm01" : "cf_j_leg01") + s);
        SetWorldPos(end.guideObject, end.targetInfo.changeAmount, wrist);
        SetWorldPos(mid.guideObject, mid.targetInfo.changeAmount,
            hand ? Elbow(c, s, start, wrist, endRot) : (start + wrist) * 0.5f + body.forward * 0.2f);
    }

    // De todas las posiciones posibles del codo elige la mas comoda: abajo y afuera, con la muneca poco doblada
    // y poco girada, y sin meterse en el torso.
    static Vector3 Elbow(OCIChar c, string s, Vector3 start, Vector3 wrist, Quaternion handRot)
    {
        Transform hand = Bone(c, "cf_j_hand" + s), fore = Bone(c, "cf_j_forearm01" + s), arm = Bone(c, "cf_j_arm00" + s);
        Transform chest = Bone(c, "cf_j_spine03"), waist = Bone(c, "cf_j_waist01");
        float k = c.guideObject.transformTarget.lossyScale.y, side = s == "_R" ? 1f : -1f;
        float l1 = Vector3.Distance(arm.position, fore.position), l2 = Vector3.Distance(fore.position, hand.position);
        Vector3 line = wrist - start;
        float d = Mathf.Clamp(line.magnitude, Mathf.Abs(l1 - l2) + 0.01f, (l1 + l2) * 0.999f);
        line.Normalize();
        float along = (l1 * l1 - l2 * l2 + d * d) / (2f * d);
        float radius = Mathf.Sqrt(Mathf.Max(0f, l1 * l1 - along * along));
        Quaternion turn = handRot * Quaternion.Inverse(hand.rotation);
        Vector3 fingers = turn * (Bone(c, "cf_j_middle01" + s).position - hand.position), palm = turn * PalmNormal(c, s);
        Vector3 easy = Vector3.ProjectOnPlane(Vector3.down * 0.8f + chest.right * side * 0.45f - chest.forward * 0.3f, line);
        if (easy.magnitude < 0.05f) easy = Vector3.ProjectOnPlane(chest.right * side, line);
        easy.Normalize();
        Vector3 best = Vector3.zero;
        float lowest = float.MaxValue;
        for (int deg = -120; deg <= 120; deg += 8)
        {
            Vector3 e = start + line * along + Quaternion.AngleAxis(deg, line) * easy * radius;
            Vector3 upper = (e - start).normalized, lower = (wrist - e).normalized;
            float cost = Mathf.Abs(deg) * 0.5f + Mathf.Max(0f, Vector3.Angle(lower, fingers) - 35f) * 1.5f;
            // Con el pulgar arriba la palma mira al centro del cuerpo; desde ahi el antebrazo gira unos 70 grados.
            Vector3 inward = Vector3.Cross(upper, lower) * side;
            if (inward.magnitude > 0.1f)
                cost += Mathf.Max(0f, Vector3.Angle(Vector3.ProjectOnPlane(palm, lower), inward) - 70f);
            if (SegmentDistance(e, e, waist.position, chest.position) < 0.13f * k) cost += 100f;
            if (cost < lowest) { lowest = cost; best = e; }
        }
        return best;
    }

    static bool Held(OCIChar c, int group)
    {
        foreach (Contact k in contacts) if (k.Char == c && k.Group == group) return true;
        return false;
    }

    static Quaternion Half(Quaternion q) { return Quaternion.Slerp(Quaternion.identity, q, 0.5f); }

    // Giros en ejes del mundo sobre la postura actual. La columna reparte el suyo en dos huesos y la cabeza en cuello
    // y cabeza. Los pies no se mueven; las manos con contacto tampoco, y las libres acompanan al torso.
    class Torso
    {
        readonly OCIChar c;
        readonly Dictionary<string, Quaternion> rot = new Dictionary<string, Quaternion>(), up = new Dictionary<string, Quaternion>();
        readonly Dictionary<string, Vector3> pos = new Dictionary<string, Vector3>();
        readonly Dictionary<string, Vector3> local = new Dictionary<string, Vector3>();
        public Quaternion Hips = Quaternion.identity, Spine = Quaternion.identity, Head = Quaternion.identity;
        public Quaternion? HeadWorld;
        public Vector3 Shift, Shrug; // Shrug: x sube hombros, y los adelanta (grados)

        // Lee todo antes de EnableBoth, que deja los huesos un momento en su postura neutra.
        public Torso(OCIChar chara)
        {
            c = chara;
            foreach (KeyValuePair<string, OCIChar.BoneInfo> kv in FkBones(c))
            {
                if (((int)kv.Value.boneGroup & (BodyGroups | (int)OIBoneInfo.BoneGroup.Neck)) == 0) continue;
                Transform b = kv.Value.guideObject.transformTarget;
                rot[kv.Key] = b.rotation;
                up[kv.Key] = b.parent.rotation;
                pos[kv.Key] = b.position;
                local[kv.Key] = b.localEulerAngles;
            }
        }

        public Quaternion All { get { return Spine * Hips; } }

        Vector3 At(Vector3 p) // donde queda un punto del pecho
        {
            Vector3 h = pos["cf_j_hips"], a = pos["cf_j_spine01"], b = pos["cf_j_spine02"];
            return h + Shift + Hips * (a - h) + Half(Spine) * Hips * (b - a) + All * (p - b);
        }

        public Vector3 Shoulder(string s) { return At(Bone(c, "cf_j_arm00" + s).position); }

        static void Set(Dictionary<string, OCIChar.BoneInfo> map, string bone, Quaternion parent, Quaternion world)
        {
            map[bone].boneInfo.changeAmount.rot = (Quaternion.Inverse(parent) * world).eulerAngles;
        }

        public void Apply(int keepArm)
        {
            Dictionary<string, OCIChar.BoneInfo> map = FkBones(c);
            Dictionary<string, Vector3> ends = new Dictionary<string, Vector3>();
            foreach (string s in new string[] { "_L", "_R" })
            {
                ends["cf_j_arm00" + s] = Shoulder(s);
                ends["cf_j_thigh00" + s] = pos["cf_j_hips"] + Shift + Hips * (Bone(c, "cf_j_thigh00" + s).position - pos["cf_j_hips"]);
            }
            ends["cf_j_hips"] = Bone(c, "cf_j_hips").position + Shift;
            bool wasBoth = c.oiCharInfo.enableFK && c.oiCharInfo.enableIK;
            EnableBoth(c);
            UseFk(c, OIBoneInfo.BoneGroup.Neck);
            foreach (int g in new int[] { 8, 16 })
            {
                if (Held(c, g) || g == keepArm) continue;
                ReleaseIk(c, g);
                foreach (KeyValuePair<string, Vector3> kv in local)
                    if (((int)map[kv.Key].boneGroup & g) != 0) map[kv.Key].boneInfo.changeAmount.rot = kv.Value;
            }
            Quaternion half = Half(Spine) * Hips, all = All;
            Set(map, "cf_j_hips", up["cf_j_hips"], Hips * rot["cf_j_hips"]);
            Set(map, "cf_j_spine01", Hips * up["cf_j_spine01"], half * rot["cf_j_spine01"]);
            Set(map, "cf_j_spine02", half * up["cf_j_spine02"], all * rot["cf_j_spine02"]);
            Quaternion head = HeadWorld.HasValue ? HeadWorld.Value * Quaternion.Inverse(all * rot["cf_j_head"]) : Head, h = Half(head);
            Set(map, "cf_j_neck", all * up["cf_j_neck"], h * all * rot["cf_j_neck"]);
            Set(map, "cf_j_head", h * all * up["cf_j_head"], head * all * rot["cf_j_head"]);
            foreach (OCIChar.IKInfo i in c.listIKTarget)
                if (ends.ContainsKey(i.boneObject.name)) SetWorldPos(i.guideObject, i.targetInfo.changeAmount, ends[i.boneObject.name]);
            if (Shrug == Vector3.zero) return;
            Transform chest = Bone(c, "cf_j_spine03");
            foreach (string s in new string[] { "_L", "_R" })
            {
                if (Held(c, s == "_L" ? 8 : 16) && IkOn(c, (OIBoneInfo.BoneGroup)8)) continue;
                float side = s == "_R" ? 1f : -1f;
                Quaternion q = Quaternion.AngleAxis(Shrug.x * side, all * chest.forward) * Quaternion.AngleAxis(-Shrug.y * side, all * chest.up);
                string sh = "cf_j_shoulder" + s, arm = "cf_j_arm00" + s;
                Set(map, sh, all * up[sh], q * all * rot[sh]);
                Set(map, arm, q * all * up[arm], all * rot[arm]); // el brazo conserva su direccion
            }
        }
    }

    // Apoya en el suelo los pies que floten o se hundan, sin mover la cadera.
    static object Plant(Args a)
    {
        OCIChar c = GetChar(a);
        float floor = a.ContainsKey("floor") ? Num(a["floor"]) : c.guideObject.transformTarget.position.y, k = c.guideObject.transformTarget.lossyScale.y;
        Transform body = c.guideObject.transformTarget;
        Dictionary<string, Vector3> feet = new Dictionary<string, Vector3>(), knees = new Dictionary<string, Vector3>();
        foreach (string s in new string[] { "_L", "_R" })
        {
            Vector3 hip = Bone(c, "cf_j_thigh00" + s).position, knee = Bone(c, "cf_j_leg01" + s).position, foot = Bone(c, "cf_j_leg03" + s).position;
            float off = SoleAt(c, s, k) - floor, l1 = Vector3.Distance(hip, knee), l2 = Vector3.Distance(knee, foot);
            if (Mathf.Abs(off) < 0.01f || Mathf.Abs(off) > 0.25f * k) continue; // un pie muy alto esta asi a proposito
            Vector3 to = foot - Vector3.up * off, flat = Vector3.ProjectOnPlane(to - hip, Vector3.up);
            float drop = hip.y - to.y, reach = (l1 + l2) * 0.97f;
            if (drop >= reach) continue;
            float far = Mathf.Sqrt(reach * reach - drop * drop);
            if (flat.magnitude > far) to = new Vector3(hip.x, to.y, hip.z) + flat.normalized * far;
            feet[s] = to;
            // La rodilla sigue apuntando hacia donde apuntaba.
            Vector3 line = (to - hip).normalized, bend = Vector3.ProjectOnPlane(knee - hip, line);
            float d = Vector3.Distance(hip, to), along = (l1 * l1 - l2 * l2 + d * d) / (2f * d);
            if (bend.magnitude < 0.02f) bend = Vector3.ProjectOnPlane(body.forward, line);
            knees[s] = hip + line * along + bend.normalized * Mathf.Sqrt(Mathf.Max(0f, l1 * l1 - along * along));
        }
        if (feet.Count == 0) return "ok";
        EnableBoth(c);
        foreach (KeyValuePair<string, Vector3> f in feet)
        {
            OCIChar.IKInfo end = Ik(c, "cf_j_leg03" + f.Key), mid = Ik(c, "cf_j_leg01" + f.Key);
            UseIk(c, end.boneGroup);
            SetWorldPos(end.guideObject, end.targetInfo.changeAmount, f.Value);
            SetWorldPos(mid.guideObject, mid.targetInfo.changeAmount, knees[f.Key]);
        }
        return "ok";
    }

    // weight: -1 pierna izquierda, 1 derecha. chest y head: x adelante, y hacia su derecha, z ladeo a su derecha.
    static object Posture(Args a)
    {
        OCIChar c = GetChar(a);
        Transform body = c.guideObject.transformTarget, pelvis = Bone(c, "cf_j_hips");
        Vector3 fwd = Vector3.ProjectOnPlane(pelvis.forward, body.up).normalized, right = Vector3.Cross(body.up, fwd);
        float w = a.ContainsKey("weight") ? Num(a["weight"]) : 0f;
        Vector3 chest = a.ContainsKey("chest") ? Vec(a["chest"]) : Vector3.zero, head = a.ContainsKey("head") ? Vec(a["head"]) : Vector3.zero;
        Torso t = new Torso(c);
        // Al cargar una pierna la cadera sube por ese lado y el pecho se ladea al contrario para equilibrar.
        t.Shift = (right * w * 0.045f - body.up * Mathf.Abs(w) * 0.012f) * body.lossyScale.y;
        t.Hips = Quaternion.AngleAxis(w * 5f, fwd);
        t.Spine = Quaternion.AngleAxis(-w * 7f - chest.z, fwd) * Quaternion.AngleAxis(chest.y, body.up) * Quaternion.AngleAxis(chest.x, right);
        Transform skull = Bone(c, "cf_j_head");
        Quaternion level = Quaternion.AngleAxis(-w * 2f, fwd) * Quaternion.Inverse(t.All); // la cabeza compensa lo que hace el torso
        t.Head = Quaternion.AngleAxis(-head.z, skull.forward) * Quaternion.AngleAxis(head.y, body.up) * Quaternion.AngleAxis(head.x, skull.right)
            * Quaternion.Slerp(Quaternion.identity, level, 0.7f);
        if (a.ContainsKey("shoulders")) t.Shrug = Vec(a["shoulders"]);
        t.Apply(0);
        return "ok";
    }

    class Part
    {
        public string Name;
        public Vector3 A, B;
        public float R;
    }

    static List<Part> Parts(OCIChar c)
    {
        Dictionary<string, Transform> t = new Dictionary<string, Transform>();
        foreach (Transform x in c.charInfo.GetComponentsInChildren<Transform>(true)) if (!t.ContainsKey(x.name)) t[x.name] = x;
        float k = c.guideObject.transformTarget.lossyScale.y;
        List<Part> l = new List<Part>();
        Transform head = t["cf_j_head"];
        AddPart(l, "head", head.position + head.up * 0.06f * k, head.position + head.up * 0.14f * k, 0.08f * k);
        AddPart(l, "torso", t["cf_j_waist01"].position, t["cf_j_spine03"].position, 0.075f * k);
        foreach (string side in new string[] { "left", "right" })
        {
            string s = side == "left" ? "_L" : "_R";
            Vector3 hand = t["cf_j_hand" + s].position, mid = t["cf_j_middle01" + s].position;
            AddPart(l, side + "_upper_arm", t["cf_j_arm00" + s].position, t["cf_j_forearm01" + s].position, 0.035f * k);
            AddPart(l, side + "_forearm", t["cf_j_forearm01" + s].position, hand, 0.03f * k);
            AddPart(l, side + "_hand", hand, hand + (mid - hand) * 1.5f, 0.02f * k);
            AddPart(l, side + "_thigh", t["cf_j_thigh00" + s].position, t["cf_j_leg01" + s].position, 0.06f * k);
            AddPart(l, side + "_shin", t["cf_j_leg01" + s].position, t["cf_j_leg03" + s].position, 0.045f * k);
        }
        return l;
    }

    static void AddPart(List<Part> l, string name, Vector3 a, Vector3 b, float r)
    {
        Part p = new Part();
        p.Name = name; p.A = a; p.B = b; p.R = r;
        l.Add(p);
    }

    static float SegmentDistance(Vector3 p1, Vector3 q1, Vector3 p2, Vector3 q2)
    {
        Vector3 d1 = q1 - p1, d2 = q2 - p2, r = p1 - p2;
        float a = Mathf.Max(Vector3.Dot(d1, d1), 1e-9f), e = Mathf.Max(Vector3.Dot(d2, d2), 1e-9f);
        float f = Vector3.Dot(d2, r), c = Vector3.Dot(d1, r), b = Vector3.Dot(d1, d2), den = a * e - b * b;
        float s = den > 1e-9f ? Mathf.Clamp01((b * f - c * e) / den) : 0f;
        float u = (b * s + f) / e;
        if (u < 0f) { u = 0f; s = Mathf.Clamp01(-c / a); }
        else if (u > 1f) { u = 1f; s = Mathf.Clamp01((b - c) / a); }
        return Vector3.Distance(p1 + d1 * s, p2 + d2 * u);
    }

    // Pares del mismo cuerpo que no deberian tocarse.
    static bool SelfPair(string a, string b)
    {
        if (a == "left_shin" || a == "left_forearm") { if (b == a.Replace("left", "right")) return true; }
        bool arm = a.EndsWith("hand") || a.EndsWith("forearm");
        if (!arm) return false;
        return b == "torso" || b == "head" || b.EndsWith("thigh");
    }

    static bool Touching(OCIChar c, string part, ObjectCtrlInfo target)
    {
        foreach (Contact k in contacts)
        {
            if (k.Char != c || k.Target != target) continue;
            string side = k.Limb.Substring(0, k.Limb.IndexOf('_'));
            if (part == side + (k.Limb.EndsWith("hand") ? "_hand" : "_shin")) return true;
        }
        return false;
    }

    static Obj Issue(string type, int id, string detail)
    {
        Obj o = new Obj();
        o["type"] = type;
        o["id"] = id;
        o["detail"] = detail;
        return o;
    }

    static string Cm(float m) { return (m * 100f).ToString("0.#", CultureInfo.InvariantCulture) + " cm"; }

    static object CheckScene(Args a)
    {
        const float Tolerance = 0.015f;
        Stopwatch clock = Stopwatch.StartNew();
        List<object> issues = new List<object>(), feet = new List<object>(), skipped = new List<object>();
        List<object> held = ContactReport();
        List<OCIChar> chars = new List<OCIChar>();
        List<OCIItem> items = new List<OCIItem>();
        List<List<Part>> bodies = new List<List<Part>>();
        foreach (KeyValuePair<int, ObjectCtrlInfo> kv in St.dicObjectCtrl)
        {
            if (Dead(kv.Value) || (kv.Value.treeNodeObject != null && !kv.Value.treeNodeObject.visible)) continue;
            if (kv.Value is OCIChar) { chars.Add((OCIChar)kv.Value); bodies.Add(Parts((OCIChar)kv.Value)); }
            else if (kv.Value is OCIItem) items.Add((OCIItem)kv.Value);
        }
        foreach (object h in held)
        {
            Obj o = (Obj)h;
            if ((float)o["off_by"] > 0.02f)
                issues.Add(Issue("contact_lost", (int)o["id"], o["limb"] + " esta a " + Cm((float)o["off_by"]) + " de su contacto"));
        }
        for (int i = 0; i < chars.Count; i++)
        {
            int id = chars[i].objectInfo.dicKey;
            foreach (Part p in bodies[i])
            {
                foreach (Part q in bodies[i])
                {
                    if (p == q || !SelfPair(p.Name, q.Name)) continue;
                    // Una mano apoyada a proposito en el propio cuerpo no es un choque (ni su antebrazo).
                    if (Touching(chars[i], p.Name.Replace("forearm", "hand"), chars[i])) continue;
                    if (q.Name.EndsWith("thigh") && Resting(bodies[i], p.Name, q)) continue;
                    float depth = p.R + q.R - SegmentDistance(p.A, p.B, q.A, q.B);
                    if (depth > (p.Name.EndsWith("shin") ? 0.025f : Tolerance)) issues.Add(Issue("self_overlap", id, p.Name + " entra " + Cm(depth) + " en su propio " + q.Name));
                }
                for (int j = i + 1; j < chars.Count; j++)
                    foreach (Part q in bodies[j])
                    {
                        if (Touching(chars[i], p.Name, chars[j]) || Touching(chars[j], q.Name, chars[i])) continue;
                        float depth = p.R + q.R - SegmentDistance(p.A, p.B, q.A, q.B);
                        if (depth <= Tolerance) continue;
                        Obj o = Issue("character_overlap", id, p.Name + " entra " + Cm(depth) + " en " + q.Name);
                        o["other_id"] = chars[j].objectInfo.dicKey;
                        issues.Add(o);
                    }
            }
            CheckJoints(chars[i], id, issues);
            CheckNatural(chars[i], id, issues);
            if (a.ContainsKey("floor")) feet.Add(CheckFeet(chars[i], id, Num(a["floor"]), issues));
        }
        bool complete = true;
        foreach (OCIItem item in items)
        {
            if (!MapPart(item) && Unreadable(item)) skipped.Add(item.objectInfo.dicKey);
            for (int i = 0; i < chars.Count; i++)
            {
                if (item.parentInfo == chars[i]) continue; // lo lleva puesto o en la mano
                List<string> hits = new List<string>();
                foreach (Part p in bodies[i])
                {
                    if (clock.ElapsedMilliseconds > 8000) { complete = false; break; }
                    if (Touching(chars[i], p.Name, item)) continue;
                    float len = Vector3.Distance(p.A, p.B), dist;
                    if (len > 0.001f && RayObject(item, p.A, (p.B - p.A) / len, len, out dist)) hits.Add(p.Name);
                }
                if (hits.Count == 0) continue;
                Obj o = Issue("item_overlap", chars[i].objectInfo.dicKey, string.Join(", ", hits.ToArray()) + " atraviesa " + item.treeNodeObject.textName);
                o["other_id"] = item.objectInfo.dicKey;
                issues.Add(o);
            }
        }
        Obj r = new Obj();
        r["issues"] = issues;
        r["contacts"] = held;
        if (feet.Count > 0) r["feet"] = feet;
        if (skipped.Count > 0) r["items_not_checked"] = skipped;
        r["complete"] = complete;
        return r;
    }

    static bool Unreadable(OCIItem item)
    {
        foreach (Renderer r in Renderers(item))
        {
            MeshFilter mf = r.GetComponent<MeshFilter>();
            if (mf != null && mf.sharedMesh != null && !mf.sharedMesh.isReadable) return true;
        }
        return false;
    }

    // Mano apoyada en el propio muslo: el antebrazo roza la pierna y es normal.
    static bool Resting(List<Part> body, string arm, Part thigh)
    {
        foreach (Part h in body)
            if (h.Name == arm.Replace("forearm", "hand"))
                return SegmentDistance(h.A, h.B, thigh.A, thigh.B) < h.R + thigh.R + 0.05f;
        return false;
    }

    // Hay algo justo detras, delante o al lado del pecho o la cadera en que recostarse.
    static bool Leaning(OCIChar c, Transform chest, float k)
    {
        Transform hips = Bone(c, "cf_j_hips");
        foreach (KeyValuePair<int, ObjectCtrlInfo> kv in St.dicObjectCtrl)
        {
            if (!(kv.Value is OCIItem) || Dead(kv.Value) || ((OCIItem)kv.Value).parentInfo == c) continue;
            float dist;
            foreach (Transform b in new Transform[] { chest, hips })
                foreach (Vector3 d in new Vector3[] { -b.forward, b.forward, b.right, -b.right })
                    if (RayObject(kv.Value, b.position, d, 0.25f * k, out dist)) return true;
        }
        return false;
    }

    static Vector3 Mirror(Transform chest, Vector3 p)
    {
        Vector3 l = Quaternion.Inverse(chest.rotation) * (p - chest.position);
        l.x = -l.x;
        return chest.position + chest.rotation * l;
    }

    static void CheckNatural(OCIChar c, int id, List<object> issues)
    {
        float k = c.guideObject.transformTarget.lossyScale.y;
        Transform chest = Bone(c, "cf_j_spine03"), head = Bone(c, "cf_j_head");
        bool same = true, held = false;
        foreach (string b in new string[] { "cf_j_forearm01", "cf_j_hand", "cf_j_leg01", "cf_j_leg03" })
            if (Vector3.Distance(Mirror(chest, Bone(c, b + "_L").position), Bone(c, b + "_R").position) > 0.03f * k) same = false;
        if (same) issues.Add(Issue("stiff", id, "postura demasiado simetrica"));
        foreach (Contact t in contacts)
        {
            if (t.Char != c) continue;
            held = true;
            if (!t.Limb.EndsWith("hand")) continue;
            string s = t.Limb.StartsWith("left") ? "_L" : "_R";
            Vector3 e = Bone(c, "cf_j_forearm01" + s).position;
            if (Vector3.Angle(e - Bone(c, "cf_j_arm00" + s).position, Bone(c, "cf_j_hand" + s).position - e) < 8f)
                issues.Add(Issue("stiff", id, t.Limb + ": codo completamente estirado"));
        }
        Vector3 hip = HipCenter(c), l = Bone(c, "cf_j_leg03_L").position, r = Bone(c, "cf_j_leg03_R").position;
        float low = Mathf.Min(l.y, r.y);
        if (!held && hip.y - low > 0.7f * k)
        {
            Vector3 mass = hip * 0.5f + chest.position * 0.4f + head.position * 0.1f;
            mass.y = low;
            // Solo cuenta el pie que toca el suelo.
            Vector3 toe = Vector3.ProjectOnPlane(c.guideObject.transformTarget.forward, Vector3.up) * 0.05f * k;
            Vector3 p = l.y - low < 0.08f * k ? l : r, q = r.y - low < 0.08f * k ? r : l;
            p.y = q.y = low;
            float off = SegmentDistance(mass, mass, p + toe, q + toe);
            if (off > 0.13f * k && !Leaning(c, chest, k)) issues.Add(Issue("balance", id, "peso a " + Cm(off) + " de los pies: se caeria sin apoyo"));
        }
        float fall = Vector3.Angle(chest.position - hip, Vector3.up);
        if (fall > 45f && hip.y - low > 0.25f * k)
            issues.Add(Issue("torso", id, "tronco volcado " + fall.ToString("0") + " grados: si no es a proposito, revisa cf_j_hips"));
        if (c.charFileStatus.eyesLookPtn == 4)
        {
            float turn = Vector3.Angle(head.forward, c.lookAtInfo.guideObject.transformTarget.position - Face(c));
            if (turn > 40f) issues.Add(Issue("gaze", id, "ojos forzados " + turn.ToString("0") + " grados respecto a la cabeza"));
        }
    }

    static void CheckJoints(OCIChar c, int id, List<object> issues)
    {
        foreach (string side in new string[] { "left", "right" })
        {
            string s = side == "left" ? "_L" : "_R";
            Transform arm = Bone(c, "cf_j_arm00" + s), fore = Bone(c, "cf_j_forearm01" + s), hand = Bone(c, "cf_j_hand" + s);
            Transform thigh = Bone(c, "cf_j_thigh00" + s), shin = Bone(c, "cf_j_leg01" + s), foot = Bone(c, "cf_j_leg03" + s);
            // En reposo el antebrazo dobla hacia +Z del brazo y la pantorrilla hacia -Z del muslo.
            float elbow = Vector3.Dot(arm.forward, (hand.position - fore.position).normalized);
            float knee = Vector3.Dot(thigh.forward, (foot.position - shin.position).normalized);
            if (elbow < -0.25f) issues.Add(Issue("joint", id, side + "_elbow doblado al reves"));
            if (knee > 0.25f) issues.Add(Issue("joint", id, side + "_knee doblada al reves"));
            float wrist = Vector3.Angle(hand.position - fore.position, Bone(c, "cf_j_middle01" + s).position - hand.position);
            if (wrist > 85f) issues.Add(Issue("joint", id, side + "_hand: muneca doblada " + wrist.ToString("0") + " grados"));
        }
    }

    static Obj CheckFeet(OCIChar c, int id, float floor, List<object> issues)
    {
        float k = c.guideObject.transformTarget.lossyScale.y;
        float l = SoleAt(c, "_L", k) - floor, r = SoleAt(c, "_R", k) - floor, low = Mathf.Min(l, r);
        Vector3 hip = Bone(c, "cf_j_thigh00_L").position, knee = Bone(c, "cf_j_leg01_L").position;
        bool upright = (hip.y - knee.y) > 0.7f * Vector3.Distance(hip, knee);
        if (low < -0.03f) issues.Add(Issue("feet", id, "un pie esta " + Cm(-low) + " bajo el suelo"));
        else if (low > 0.04f) issues.Add(Issue("feet", id, (upright ? "de pie pero flotando a " : "pies sin apoyar, a ") + Cm(low) + " del suelo"));
        Obj o = new Obj();
        o["id"] = id;
        o["left_height"] = l;
        o["right_height"] = r;
        return o;
    }

    // Punto mas bajo del pie tal como se ve, con su zapato. Sin malla legible, NaN.
    static float SoleMesh(OCIChar c, string s)
    {
        Transform foot = Bone(c, "cf_j_leg03" + s);
        float low = float.PositiveInfinity;
        foreach (Renderer r in Renderers(c))
        {
            SkinnedMeshRenderer sk = r as SkinnedMeshRenderer;
            if (sk == null || sk.sharedMesh == null || InHair(r.transform) || r.bounds.min.y > foot.position.y) continue;
            Transform[] bones = sk.bones;
            bool[] mine = new bool[bones.Length];
            bool any = false;
            for (int i = 0; i < mine.Length; i++) if (bones[i] != null && bones[i].IsChildOf(foot)) any = mine[i] = true;
            if (!any) continue;
            BoneWeight[] w = sk.sharedMesh.boneWeights;
            Mesh mesh = new Mesh();
            sk.BakeMesh(mesh);
            Matrix4x4 m = Matrix4x4.TRS(r.transform.position, r.transform.rotation, Vector3.one);
            Vector3[] v = mesh.vertices;
            for (int i = 0; i < v.Length && i < w.Length; i++)
                if (mine[w[i].boneIndex0]) low = Mathf.Min(low, m.MultiplyPoint3x4(v[i]).y);
            DestroyImmediate(mesh);
        }
        return float.IsInfinity(low) ? float.NaN : low;
    }

    static float SoleAt(OCIChar c, string s, float k)
    {
        float y = SoleMesh(c, s);
        return float.IsNaN(y) ? Sole(c, s, k) : y;
    }

    static float Sole(OCIChar c, string s, float k)
    {
        return Mathf.Min(Bone(c, "cf_j_leg03" + s).position.y - 0.08f * k, Bone(c, "cf_j_toes" + s).position.y - 0.02f * k);
    }

    // ---------------------------------------------------------------- poses

    object LoadPose(Args a)
    {
        OCIChar c = GetChar(a);
        string full = ResolveFile("pose", Str(a, "path"));
        Unhook(c);
        DropContact(c, 0);
        // Si la pose usa la animacion de un mod que falta, el Studio conserva la anterior y la cadera
        // dependeria de la pose previa: se parte siempre de la misma.
        c.LoadAnime(0, 0, 0, 0f);
        if (!PauseCtrl.Load(c, full)) throw new ArgumentException("CharaStudio no pudo leer esa pose");
        c.animeSpeed = 0f; // la animacion de base seguia moviendo cadera y piernas varios centimetros
        // Muchas poses fijan la falda con valores de otro cuerpo; asi vuelve a caer con su fisica.
        SetFkGroup(c, OIBoneInfo.BoneGroup.Skirt, false);
        return Describe(Int(a, "id"), c);
    }

    static object Rig(OCIChar c)
    {
        Transform baseT = c.guideObject.transformTarget;
        Obj ik = new Obj();
        foreach (OCIChar.IKInfo i in c.listIKTarget)
        {
            Obj o = new Obj();
            o["target_position"] = i.targetInfo.changeAmount.pos;
            if (i.guideObject.enableRot) o["target_rotation"] = i.targetInfo.changeAmount.rot;
            o["bone_position"] = baseT.InverseTransformPoint(i.boneObject.position);
            ik[i.boneObject.name] = o;
        }
        Obj fk = new Obj();
        foreach (KeyValuePair<string, OCIChar.BoneInfo> kv in FkBones(c))
        {
            Obj o = new Obj();
            o["rotation"] = kv.Value.boneInfo.changeAmount.rot;
            o["group"] = ((int)kv.Value.boneGroup & BodyGroups) != 0 ? "Body" : kv.Value.boneGroup.ToString();
            fk[kv.Key] = o;
        }
        Obj r = new Obj();
        r["pose_mode"] = Mode(c);
        r["ik"] = ik;
        r["fk"] = fk;
        return r;
    }

    // targets: "hueso:px,py,pz[:rx,ry,rz]" separados por ';'. Posicion vacia = no tocar.
    object SetIk(Args a)
    {
        OCIChar c = GetChar(a);
        bool rel = Flag(a, "relative");
        Dictionary<string, OCIChar.IKInfo> map = new Dictionary<string, OCIChar.IKInfo>();
        foreach (OCIChar.IKInfo i in c.listIKTarget) map[i.boneObject.name] = i;
        List<string[]> targets = ParseTargets(Str(a, "targets"), map.Keys);

        EnableBoth(c);
        foreach (string[] t in targets)
        {
            UseIk(c, map[t[0]].boneGroup);
            if (map[t[0]].guideObject.enableRot) DropContact(c, (int)map[t[0]].boneGroup); // mano o pie recolocados a mano
        }
        foreach (string[] t in targets)
        {
            OCIChar.IKInfo i = map[t[0]];
            ChangeAmount ca = i.targetInfo.changeAmount;
            if (t[1] != "") ca.pos = rel ? ca.pos + Vec(t[1]) : Vec(t[1]);
            if (t.Length > 2 && t[2] != "")
            {
                if (!i.guideObject.enableRot) throw new ArgumentException(t[0] + " no admite rotacion");
                ca.rot = rel ? ca.rot + Vec(t[2]) : Vec(t[2]);
            }
        }
        Work after = delegate
        {
            // Un objetivo que el hueso no alcanza tira de la cadera y el torso.
            Transform root = c.guideObject.transformTarget;
            Obj far = new Obj();
            foreach (OCIChar.IKInfo i in c.listIKTarget)
            {
                bool asked = i.boneObject.name == "cf_j_hips";
                foreach (string[] t in targets) if (t[0] == i.boneObject.name && t[1] != "") asked = true;
                float off = Vector3.Distance(root.InverseTransformPoint(i.boneObject.position), i.targetInfo.changeAmount.pos);
                if (asked && off > 0.03f && IkOn(c, i.boneGroup)) far[i.boneObject.name] = off;
            }
            Obj r = new Obj();
            r["ok"] = far.Count == 0;
            if (far.Count > 0) r["off_target"] = far;
            return r;
        };
        return after;
    }

    // Huesos FK utiles para posar; deja fuera los genitales y el pecho.
    static Dictionary<string, OCIChar.BoneInfo> FkBones(OCIChar c)
    {
        Dictionary<string, OCIChar.BoneInfo> map = new Dictionary<string, OCIChar.BoneInfo>();
        foreach (OCIChar.BoneInfo b in c.listBones)
        {
            Info.BoneInfo bi;
            if (!Singleton<Info>.Instance.dicBoneInfo.TryGetValue(b.boneID, out bi)) continue;
            if (b.boneGroup == OIBoneInfo.BoneGroup.Breast || bi.bone.StartsWith("cm_J_dan")) continue;
            map[bi.bone] = b;
        }
        return map;
    }

    // targets: "hueso:rx,ry,rz" separados por ';'
    object SetFk(Args a)
    {
        OCIChar c = GetChar(a);
        bool rel = Flag(a, "relative");
        Dictionary<string, OCIChar.BoneInfo> map = FkBones(c);
        List<string[]> targets = ParseTargets(Str(a, "targets"), map.Keys);

        EnableBoth(c);
        foreach (string[] t in targets)
        {
            int g = (int)map[t[0]].boneGroup;
            if ((g & BodyGroups) == 0) { UseFk(c, (OIBoneInfo.BoneGroup)g); continue; }
            // Una extremidad girada con FK deja de seguir su objetivo IK hasta el proximo set_ik o reach.
            // El torso arrastra los brazos, asi que tambien los suelta.
            int limb = g & BodyGroups & ~1;
            ReleaseIk(c, limb != 0 ? limb : 1 | 8 | 16);
        }
        foreach (string[] t in targets)
        {
            ChangeAmount ca = map[t[0]].boneInfo.changeAmount;
            ca.rot = rel ? ca.rot + Vec(t[1]) : Vec(t[1]);
        }
        return "ok";
    }

    // ---------------------------------------------------------------- FK + IK

    static MethodInfo enableFkIk;

    // CharaStudio aplica el FK del cuerpo despues del IK y lo pisa. Por eso el FK "Body" queda apagado
    // y este enganche escribe sus rotaciones justo antes de que el IK resuelva.
    class BodyFk
    {
        public OCIChar Char;
        readonly List<OCIChar.BoneInfo> bones = new List<OCIChar.BoneInfo>();
        // Donde pondria el FK hombros y muslos, en el espacio de sus objetivos IK: sirve para que acompanen al torso.
        readonly OCIChar.IKInfo hips;
        public readonly OCIChar.IKInfo[] Joints = new OCIChar.IKInfo[4];
        public readonly Vector3[] Fk = new Vector3[4];

        public BodyFk(OCIChar c)
        {
            Char = c;
            hips = Ik(c, "cf_j_hips");
            for (int i = 0; i < 4; i++) Joints[i] = Ik(c, JointBones[i]);
            foreach (KeyValuePair<string, OCIChar.BoneInfo> kv in FkBones(c))
                if (((int)kv.Value.boneGroup & BodyGroups) != 0) bones.Add(kv.Value);
            c.finalIK.solver.OnPreUpdate += Apply;
        }

        public void Remove() { if (Char.finalIK != null) Char.finalIK.solver.OnPreUpdate -= Apply; }

        void Apply()
        {
            if (!Char.oiCharInfo.enableFK || !Char.oiCharInfo.enableIK) return;
            foreach (OCIChar.BoneInfo b in bones)
                b.guideObject.transformTarget.localRotation = Quaternion.Euler(b.boneInfo.changeAmount.rot);
            // Con la cadera ya en su sitio el solucionador no tiene que arrastrarla, y el torso no se dobla por el camino.
            if (IkOn(Char, hips.boneGroup)) hips.boneObject.position = hips.guideObject.transformTarget.position;
            for (int i = 0; i < 4; i++) Fk[i] = Joints[i].guideObject.transformTarget.parent.InverseTransformPoint(Joints[i].boneObject.position);
        }
    }

    static readonly string[] JointBones = { "cf_j_arm00_L", "cf_j_arm00_R", "cf_j_thigh00_L", "cf_j_thigh00_R" };

    // Para cada articulacion con IK activo: posicion segun FK y objetivo actual; ademas el objetivo de la cadera.
    static Obj Joints(OCIChar c)
    {
        Obj o = new Obj();
        foreach (BodyFk h in hooks)
        {
            if (h.Char != c) continue;
            for (int i = 0; i < 4; i++)
                if (IkOn(c, h.Joints[i].boneGroup)) o[JointBones[i]] = new object[] { h.Fk[i], h.Joints[i].targetInfo.changeAmount.pos };
            o["hips"] = Ik(c, "cf_j_hips").targetInfo.changeAmount.pos;
        }
        return o;
    }

    static readonly List<BodyFk> hooks = new List<BodyFk>();

    static void Unhook(OCIChar c)
    {
        if (c != null) Tl.Mark(c, false);
        for (int i = hooks.Count - 1; i >= 0; i--)
        {
            if (c != null && hooks[i].Char != c && hooks[i].Char.finalIK != null) continue;
            hooks[i].Remove();
            hooks.RemoveAt(i);
        }
    }

    // Activa FK e IK juntos (plugin KK_FKIK) partiendo de la postura visible.
    static void EnableBoth(OCIChar c)
    {
        OICharInfo info = c.oiCharInfo;
        bool hooked = false;
        foreach (BodyFk h in hooks) if (h.Char == c) hooked = true;
        bool both = info.enableFK && info.enableIK;
        if (hooked && both) return;
        if (enableFkIk == null)
        {
            foreach (Assembly asm in AppDomain.CurrentDomain.GetAssemblies())
            {
                if (asm.GetName().Name != "KK_FKIK") continue;
                enableFkIk = asm.GetType("KK_Plugins.FKIK").GetMethod("EnableFKIK", new Type[] { typeof(OCIChar) });
            }
            if (enableFkIk == null) throw new ArgumentException("falta el plugin KK_FKIK");
        }
        if (!info.enableIK) foreach (OCIChar.IKInfo i in c.listIKTarget) CopyIk(i);
        c.fkCtrl.CopyBone((OIBoneInfo.BoneGroup)(BodyGroups | (int)OIBoneInfo.BoneGroup.Neck));
        if (!hooked)
        {
            Unhook(c);
            hooks.Add(new BodyFk(c));
            Tl.Mark(c, true);
        }
        if (both)
        {
            SetFkGroup(c, OIBoneInfo.BoneGroup.Body, false);
            return;
        }
        c.animeSpeed = 0f;
        enableFkIk.Invoke(null, new object[] { c });
        SetFkGroup(c, OIBoneInfo.BoneGroup.Body, false);
        SetFkGroup(c, OIBoneInfo.BoneGroup.Neck, true);
        for (int i = 0; i < 5; i++) SetIkGroup(c, i, true);
    }

    // Con force=true CharaStudio aplica el cambio pero no lo guarda; aqui se hacen las dos cosas.
    static void SetFkGroup(OCIChar c, OIBoneInfo.BoneGroup g, bool on)
    {
        c.oiCharInfo.activeFK[Array.IndexOf(FKCtrl.parts, g)] = on;
        c.ActiveFK(g, on, true);
    }

    static void SetIkGroup(OCIChar c, int index, bool on)
    {
        c.oiCharInfo.activeIK[index] = on;
        c.ActiveIK((OIBoneInfo.BoneGroup)(1 << index), on, true);
    }

    static void CopyIk(OCIChar.IKInfo i)
    {
        i.CopyBone();
        if (i.guideObject.enableRot) i.CopyBoneRotation();
    }

    static void UseFk(OCIChar c, OIBoneInfo.BoneGroup g)
    {
        int idx = Array.IndexOf(FKCtrl.parts, g);
        if (idx >= 0 && c.oiCharInfo.activeFK[idx]) return;
        c.fkCtrl.CopyBone(g);
        SetFkGroup(c, g, true);
    }

    static void ReleaseIk(OCIChar c, int groups)
    {
        // Los brazos en IK tiran de la columna: al soltarlos se conserva tambien esa curva.
        bool pulled = false;
        for (int n = 3; n < 5; n++) if ((groups & (1 << n)) != 0 && IkOn(c, (OIBoneInfo.BoneGroup)(1 << n))) pulled = true;
        if (pulled)
            foreach (KeyValuePair<string, OCIChar.BoneInfo> kv in FkBones(c))
                if (((int)kv.Value.boneGroup & BodyGroups) == 1) kv.Value.boneInfo.changeAmount.rot = kv.Value.guideObject.transformTarget.localEulerAngles;
        for (int n = 0; n < 5; n++)
        {
            int g = 1 << n;
            if ((groups & g) == 0 || !IkOn(c, (OIBoneInfo.BoneGroup)g)) continue;
            foreach (KeyValuePair<string, OCIChar.BoneInfo> kv in FkBones(c))
            {
                int own = (int)kv.Value.boneGroup & BodyGroups & ~1;
                if ((own != 0 ? own : 1) == g)
                    kv.Value.boneInfo.changeAmount.rot = kv.Value.guideObject.transformTarget.localEulerAngles;
            }
            SetIkGroup(c, n, false);
            DropContact(c, g);
        }
    }

    static bool IkOn(OCIChar c, OIBoneInfo.BoneGroup g)
    {
        for (int i = 0; i < 5; i++) if (1 << i == (int)g) return c.oiCharInfo.enableIK && c.oiCharInfo.activeIK[i];
        return false;
    }

    static void UseIk(OCIChar c, OIBoneInfo.BoneGroup g)
    {
        if (IkOn(c, g)) return;
        foreach (OCIChar.IKInfo i in c.listIKTarget) if (i.boneGroup == g) CopyIk(i);
        for (int i = 0; i < 5; i++) if (1 << i == (int)g) SetIkGroup(c, i, true);
    }

    // ---------------------------------------------------------------- interaccion

    static Transform Bone(OCIChar c, string name)
    {
        foreach (Transform t in c.charInfo.GetComponentsInChildren<Transform>(true)) if (t.name == name) return t;
        throw new ArgumentException("hueso desconocido: " + name);
    }

    static Vector3 Face(OCIChar c)
    {
        Transform h = Bone(c, "cf_j_head");
        return h.position + h.up * 0.1f;
    }

    // Punto del mundo: "point", o "target_id" con "target_bone" si es un personaje.
    static Vector3 TargetPoint(Args a, out ObjectCtrlInfo obj)
    {
        obj = null;
        Vector3 off = a.ContainsKey("offset") ? Vec(a["offset"]) : Vector3.zero;
        if (a.ContainsKey("point")) return Vec(a["point"]) + off;
        if (!St.dicObjectCtrl.TryGetValue(Int(a, "target_id"), out obj)) throw new ArgumentException("no existe target_id");
        OCIChar c = obj as OCIChar;
        if (c != null)
        {
            string bone = a.ContainsKey("target_bone") ? a["target_bone"] : "face";
            return (bone == "face" ? Face(c) : Bone(c, bone).position) + off;
        }
        Bounds b;
        return (WorldBounds(obj, out b) ? b.center : obj.guideObject.transformTarget.position) + off;
    }

    static void SetWorldPos(GuideObject g, ChangeAmount ca, Vector3 w)
    {
        Transform p = g.transformTarget.parent;
        ca.pos = p != null ? p.InverseTransformPoint(w) : w;
    }

    static void SetWorldRot(GuideObject g, ChangeAmount ca, Quaternion w)
    {
        Transform p = g.transformTarget.parent;
        ca.rot = (p != null ? Quaternion.Inverse(p.rotation) * w : w).eulerAngles;
    }

    static OCIChar.IKInfo Ik(OCIChar c, string bone)
    {
        foreach (OCIChar.IKInfo i in c.listIKTarget) if (i.boneObject.name == bone) return i;
        throw new ArgumentException("sin objetivo IK: " + bone);
    }

    // Direccion en la que avanza la mano hasta tocar.
    static Vector3 Approach(string side, Transform target, Vector3 from, Vector3 to)
    {
        switch (side)
        {
            case "above": return Vector3.down;
            case "below": return Vector3.up;
            case "front": return -target.forward;
            case "back": return target.forward;
            case "left": return target.right;
            case "right": return -target.right;
        }
        return (to - from).normalized;
    }

    static object Reach(Args a)
    {
        OCIChar c = GetChar(a);
        string[] limb = Str(a, "limb").Split('_'); // left_hand, right_foot...
        string s = limb[0] == "left" ? "_L" : "_R";
        bool hand = limb[1] == "hand";
        ObjectCtrlInfo obj;
        Vector3 goal = TargetPoint(a, out obj);
        Transform body = c.guideObject.transformTarget;
        Transform rootBone = Bone(c, (hand ? "cf_j_arm00" : "cf_j_thigh00") + s);
        Transform midBone = Bone(c, (hand ? "cf_j_forearm01" : "cf_j_leg01") + s);
        Transform end = Bone(c, (hand ? "cf_j_hand" : "cf_j_leg03") + s);
        Vector3 d = Approach(a.ContainsKey("side") ? a["side"] : "auto",
            obj != null ? obj.guideObject.transformTarget : body, rootBone.position, goal);

        float dist = 0f;
        // En un personaje el rayo sale de cerca para no chocar antes con la cabeza o un brazo.
        Bounds box;
        float back = obj is OCIItem && WorldBounds(obj, out box) ? box.size.magnitude : 0.14f;
        bool surface = obj != null && RayObject(obj, goal - d * back, d, obj is OCIItem ? back * 2f : back + 0.1f, out dist);
        Vector3 contact = surface ? goal + d * (dist - back) : goal;
        contact -= d * (a.ContainsKey("gap") ? Num(a["gap"]) : 0f);

        OCIChar.IKInfo endIk = Ik(c, end.name);
        Vector3 wrist = contact - d * 0.08f; // tobillo sobre la suela
        Quaternion handRot = end.rotation;
        float length = Vector3.Distance(rootBone.position, midBone.position) + Vector3.Distance(midBone.position, end.position);
        if (hand)
        {
            Transform middle = Bone(c, "cf_j_middle01" + s);
            Vector3 fingers = middle.position - end.position;
            Vector3 palm = PalmNormal(c, s);
            Vector3 want = a.ContainsKey("fingers") ? Vec(a["fingers"]) : contact - rootBone.position;
            want = Vector3.ProjectOnPlane(want, d);
            if (want.magnitude < 0.02f) want = Vector3.ProjectOnPlane(Vector3.up, d);
            if (want.magnitude < 0.02f) want = Vector3.ProjectOnPlane(body.forward, d);
            want.Normalize();
            Quaternion turn = Quaternion.LookRotation(want, -d) * Quaternion.Inverse(Quaternion.LookRotation(fingers, -palm));
            handRot = turn * end.rotation;
            wrist = contact - d * 0.02f - want * fingers.magnitude * 0.7f;
        }
        string limbName = a["limb"];
        Vector3 start = rootBone.position;
        float lean = 0f;
        Torso t = new Torso(c);
        Vector3 pivot = Bone(c, "cf_j_spine01").position;
        if (hand && Flag(a, "body"))
        {
            // Con el brazo casi estirado el cuerpo acompana: se inclina lo justo, hasta 28 grados.
            Vector3 axis = Vector3.Cross(start - pivot, wrist - pivot).normalized;
            while (lean < 28f && Vector3.Distance(t.Shoulder(s), wrist) > length * 0.86f)
            {
                lean += 1f;
                t.Spine = Quaternion.AngleAxis(lean, axis);
            }
            t.Head = Quaternion.AngleAxis(-lean * 0.5f, axis);
        }
        DropContact(c, (int)endIk.boneGroup);
        if (lean > 0f)
        {
            start = t.Shoulder(s);
            t.Apply((int)endIk.boneGroup);
        }
        else EnableBoth(c);
        UseIk(c, endIk.boneGroup);
        if (hand)
        {
            OCIChar.IKInfo sh = Ik(c, rootBone.name);
            SetWorldPos(sh.guideObject, sh.targetInfo.changeAmount, start);
            SetWorldRot(endIk.guideObject, endIk.targetInfo.changeAmount, handRot);
        }
        PlaceLimb(c, limbName, wrist, start, handRot);

        Contact k = new Contact();
        k.Char = c;
        k.Limb = limbName;
        k.Group = (int)endIk.boneGroup;
        k.Target = obj;
        if (obj is OCIChar)
        {
            string bone = a.ContainsKey("target_bone") ? a["target_bone"] : "face";
            k.Anchor = Bone((OCIChar)obj, bone == "face" ? "cf_j_head" : bone);
        }
        else if (obj != null) k.Anchor = obj.guideObject.transformTarget;
        k.Wrist = k.Anchor != null ? k.Anchor.InverseTransformPoint(wrist) : wrist;
        k.Rot = k.Anchor != null ? Quaternion.Inverse(k.Anchor.rotation) * handRot : handRot;
        contacts.Add(k);

        float need = Vector3.Distance(start, wrist);
        Work after = delegate
        {
            Obj r = new Obj();
            r["contact"] = contact;
            r["surface_found"] = surface;
            r["miss_distance"] = Vector3.Distance(end.position, wrist);
            r["limb_length"] = length;
            r["needed_length"] = need;
            r["reachable"] = need <= length;
            if (lean > 0f) r["body_lean"] = lean;
            return r;
        };
        return after;
    }

    static object LookAt(Args a)
    {
        OCIChar c = GetChar(a);
        ObjectCtrlInfo obj;
        Vector3 goal = TargetPoint(a, out obj);
        if (Flag(a, "head"))
        {
            Transform chest = Bone(c, "cf_j_spine03");
            Vector3 dir = goal - Face(c);
            Torso t = new Torso(c);
            // Mas alla de unos 30 grados el torso gira tambien; la cabeza cubre casi todo el resto y los ojos rematan.
            Vector3 flat = Vector3.ProjectOnPlane(dir, chest.up);
            float yaw = Vector3.Angle(chest.forward, flat) * Mathf.Sign(Vector3.Dot(chest.right, flat));
            if (Flag(a, "body") && Mathf.Abs(yaw) > 30f)
                t.Spine = Quaternion.AngleAxis(Mathf.Sign(yaw) * Mathf.Min((Mathf.Abs(yaw) - 30f) * 0.5f, 25f), chest.up);
            Vector3 front = t.Spine * chest.forward;
            Vector3 aim = Vector3.RotateTowards(front, dir, Mathf.Min(65f, Vector3.Angle(front, dir) * 0.88f) * Mathf.Deg2Rad, 0f);
            float tilt = a.ContainsKey("tilt") ? Num(a["tilt"]) : 0f;
            t.HeadWorld = Quaternion.LookRotation(aim, t.Spine * chest.up) * Quaternion.Euler(0f, 0f, -tilt);
            t.Apply(0);
        }
        if (Flag(a, "eyes"))
        {
            c.ChangeLookEyesPtn(4, false);
            SetWorldPos(c.lookAtInfo.guideObject, c.lookAtInfo.targetInfo.changeAmount, goal);
        }
        Work after = delegate
        {
            Obj r = new Obj();
            r["head_angle_off"] = Vector3.Angle(Bone(c, "cf_j_head").forward, goal - Face(c));
            return r;
        };
        return after;
    }

    static object PlaceRelative(Args a)
    {
        ObjectCtrlInfo o = GetObj(a), anchor;
        if (!St.dicObjectCtrl.TryGetValue(Int(a, "anchor_id"), out anchor)) throw new ArgumentException("no existe anchor_id");
        if (o == anchor) throw new ArgumentException("id y anchor_id son el mismo objeto");
        Transform t = anchor.guideObject.transformTarget;
        float yaw = t.eulerAngles.y;
        Vector3 dir = Quaternion.Euler(0f, yaw + Num(Str(a, "angle")), 0f) * Vector3.forward;
        Vector3 pos = t.position + dir * Num(Str(a, "distance"));
        string facing = Str(a, "facing");
        Quaternion rot = facing == "toward" ? Quaternion.LookRotation(-dir)
            : facing == "away" ? Quaternion.LookRotation(dir) : Quaternion.Euler(0f, yaw, 0f);
        SetWorldPos(o.guideObject, o.objectInfo.changeAmount, pos);
        SetWorldRot(o.guideObject, o.objectInfo.changeAmount, rot);
        return Describe(Int(a, "id"), o);
    }

    static object SitOn(Args a)
    {
        OCIChar c = GetChar(a);
        ObjectCtrlInfo seat;
        Bounds b;
        if (!St.dicObjectCtrl.TryGetValue(Int(a, "seat_id"), out seat)) throw new ArgumentException("no existe seat_id");
        if (!WorldBounds(seat, out b)) throw new ArgumentException("ese objeto no tiene geometria");
        Quaternion rot = Quaternion.Euler(0f, seat.guideObject.transformTarget.eulerAngles.y + Num(Str(a, "yaw")), 0f);
        Vector3 spot = b.center + rot * Vector3.forward * Num(Str(a, "forward"));
        float dist, height;
        bool surface = false;
        if (a.ContainsKey("height")) height = Num(a["height"]);
        else if (surface = RayObject(seat, new Vector3(spot.x, b.max.y + 0.1f, spot.z), Vector3.down, b.size.y + 0.2f, out dist))
            height = b.max.y + 0.1f - dist;
        else throw new ArgumentException("no se pudo leer la malla del asiento; indica height (altura del asiento)");

        Transform t = c.guideObject.transformTarget;
        SetWorldRot(c.guideObject, c.objectInfo.changeAmount, rot);
        t.rotation = rot;
        // El punto de apoyo queda unos 9 cm bajo la articulacion de los muslos.
        Vector3 hip = (Bone(c, "cf_j_thigh00_L").position + Bone(c, "cf_j_thigh00_R").position) * 0.5f;
        Vector3 move = new Vector3(spot.x, height + 0.09f, spot.z) - hip;
        SetWorldPos(c.guideObject, c.objectInfo.changeAmount, t.position + move);
        Obj r = Describe(Int(a, "id"), c);
        r["seat_height"] = height;
        r["surface_found"] = surface;
        return r;
    }

    // ---------------------------------------------------------------- falda

    // Solo sirve el FK de falda si la malla usa esos huesos; algunas de mods llevan los suyos.
    static bool HasSkirt(OCIChar c)
    {
        for (int n = 0; n < 2; n++) // prenda superior (vestidos) e inferior
        {
            GameObject g = c.charInfo.objClothes[n];
            if (g == null) continue;
            foreach (SkinnedMeshRenderer m in g.GetComponentsInChildren<SkinnedMeshRenderer>(false))
                foreach (Transform b in m.bones) if (b != null && b.name.Contains("_sk_")) return true;
        }
        return false;
    }

    // Huesos de la falda (cf_j_sk_TIRA_FILA) y su malla tal como se ve, en el mundo. Solo la tela que cuelga; owner: hueso que mas pesa en cada vertice.
    static object SkirtMesh(OCIChar c)
    {
        Work after = delegate
        {
            List<Transform> bones = new List<Transform>();
            foreach (Transform t in c.charInfo.objBodyBone.GetComponentsInChildren<Transform>(true)) if (t.name.StartsWith("cf_j_sk_")) bones.Add(t);
            List<object> bl = new List<object>(), verts = new List<object>(), owner = new List<object>();
            foreach (Transform t in bones)
            {
                Obj o = new Obj();
                o["name"] = t.name; o["local"] = Quat(t.localRotation); o["rotation"] = Quat(t.rotation); o["position"] = t.position;
                bl.Add(o);
            }
            for (int n = 0; n < 2; n++)
            {
                GameObject g = c.charInfo.objClothes[n];
                if (g == null) continue;
                foreach (SkinnedMeshRenderer m in g.GetComponentsInChildren<SkinnedMeshRenderer>(false))
                {
                    if (m.sharedMesh == null || !m.enabled) continue;
                    int[] own = new int[m.bones.Length];
                    bool any = false;
                    for (int i = 0; i < own.Length; i++) { own[i] = m.bones[i] == null ? -1 : bones.IndexOf(m.bones[i]); any |= own[i] >= 0; }
                    if (!any) continue;
                    BoneWeight[] w = m.sharedMesh.boneWeights;
                    Mesh mesh = new Mesh();
                    m.BakeMesh(mesh);
                    Matrix4x4 x = Matrix4x4.TRS(m.transform.position, m.transform.rotation, Vector3.one);
                    Vector3[] v = mesh.vertices;
                    for (int i = 0; i < v.Length && i < w.Length; i++) if (own[w[i].boneIndex0] >= 0) { verts.Add(x.MultiplyPoint3x4(v[i])); owner.Add(own[w[i].boneIndex0]); }
                    DestroyImmediate(mesh);
                }
            }
            Obj r = new Obj();
            r["bones"] = bl; r["verts"] = verts; r["owner"] = owner;
            return r;
        };
        return after;
    }

    // Que parte de la ropa interior inferior se ve desde la camara: se pinta de negro y de blanco y se comparan los dos cuadros.
    static object Exposed(Args a)
    {
        List<object> found = new List<object>();
        Shader shader = Shader.Find("Unlit/Color");
        if (shader == null) shader = Shader.Find("Hidden/Internal-Colored");
        if (shader == null) return found;
        Camera cam = St.cameraCtrl.mainCmaera;
        RenderTexture oldTarget = cam.targetTexture, oldActive = RenderTexture.active;
        int oldMask = cam.cullingMask;
        float aspect = a.ContainsKey("aspect") ? Num(a["aspect"]) : 16f / 9f;
        int w = 640, h = Mathf.Clamp(Mathf.RoundToInt(w / aspect), 64, 1280);
        Texture2D tex = new Texture2D(w, h, TextureFormat.RGB24, false);
        Material paint = new Material(shader);
        List<MonoBehaviour> effects = new List<MonoBehaviour>();
        foreach (MonoBehaviour m in cam.GetComponents<MonoBehaviour>())
            if (m != null && m.enabled && m.GetType().GetMethod("OnRenderImage",
                BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic) != null) effects.Add(m);
        try
        {
            foreach (MonoBehaviour m in effects) m.enabled = false;
            cam.cullingMask = oldMask & ~LayerMask.GetMask("Studio/Col", "Studio/Select");
            foreach (KeyValuePair<int, ObjectCtrlInfo> kv in St.dicObjectCtrl)
            {
                OCIChar c = kv.Value as OCIChar;
                if (c == null || Dead(c) || !c.treeNodeObject.visible || (a.ContainsKey("id") && Int(a, "id") != kv.Key)) continue;
                GameObject[] worn = c.charInfo.objClothes;
                if (worn[3] == null || (worn[0] == null && worn[1] == null)) continue; // sin ropa encima (banador) no es un descuido
                List<Renderer> rends = new List<Renderer>();
                List<Material[]> old = new List<Material[]>();
                foreach (Renderer x in worn[3].GetComponentsInChildren<Renderer>(false))
                    if (x.enabled) { rends.Add(x); old.Add(x.sharedMaterials); }
                if (rends.Count == 0) continue;
                Color32[] dark, light;
                try
                {
                    foreach (Renderer x in rends)
                    {
                        Material[] all = new Material[x.sharedMaterials.Length];
                        for (int i = 0; i < all.Length; i++) all[i] = paint;
                        x.sharedMaterials = all;
                    }
                    paint.SetColor("_Color", Color.black);
                    Shoot(cam, tex);
                    dark = tex.GetPixels32();
                    paint.SetColor("_Color", Color.white);
                    Shoot(cam, tex);
                    light = tex.GetPixels32();
                }
                finally { for (int i = 0; i < rends.Count; i++) rends[i].sharedMaterials = old[i]; }
                int count = 0;
                float sx = 0f, sy = 0f;
                for (int i = 0; i < dark.Length; i++)
                    if (light[i].g - dark[i].g > 100) { count++; sx += i % w; sy += i / w; }
                if (count < 8) continue;
                Obj o = new Obj();
                o["id"] = kv.Key;
                o["pixels"] = count;
                o["x"] = sx / count / w;
                o["y"] = 1f - sy / count / h;
                found.Add(o);
            }
        }
        finally
        {
            foreach (MonoBehaviour m in effects) m.enabled = true;
            cam.targetTexture = oldTarget;
            cam.cullingMask = oldMask;
            RenderTexture.active = oldActive;
            Destroy(tex);
            Destroy(paint);
        }
        return found;
    }

    // ---------------------------------------------------------------- cara y manos

    static int Pattern(Args a, string key, FBSBase ctrl)
    {
        int n = Int(a, key), max = ctrl.GetMaxPtn();
        if (n < 0 || n >= max) throw new ArgumentException(key + " debe estar entre 0 y " + (max - 1));
        return n;
    }

    static float Rate(Args a, string key) { return Mathf.Clamp01(Num(a[key])); }

    static object SetFace(Args a)
    {
        OCIChar c = GetChar(a);
        ChaControl h = c.charInfo;
        int brow = a.ContainsKey("eyebrows") ? Pattern(a, "eyebrows", h.eyebrowCtrl) : -1;
        int eyes = a.ContainsKey("eyes") ? Pattern(a, "eyes", h.eyesCtrl) : -1;
        int mouth = a.ContainsKey("mouth") ? Pattern(a, "mouth", h.mouthCtrl) : -1;
        List<string> again = Pe.Release(c, a);
        if (brow >= 0) h.ChangeEyebrowPtn(brow, false);
        if (eyes >= 0) h.ChangeEyesPtn(eyes, false);
        if (mouth >= 0) h.ChangeMouthPtn(mouth, false);
        if (a.ContainsKey("eyes_open")) c.ChangeEyesOpen(Rate(a, "eyes_open"));
        if (a.ContainsKey("mouth_open")) c.ChangeMouthOpen(Rate(a, "mouth_open"));
        if (a.ContainsKey("blush")) c.SetHohoAkaRate(Rate(a, "blush"));
        if (a.ContainsKey("tears")) c.SetTearsLv((byte)Mathf.Clamp(Int(a, "tears"), 0, 3));
        if (a.ContainsKey("blink")) c.ChangeBlink(Flag(a, "blink"));
        ChaFileStatus f = c.charFileStatus;
        Obj r = new Obj();
        r["eyebrows"] = f.eyebrowPtn;
        r["eyes"] = f.eyesPtn;
        r["mouth"] = f.mouthPtn;
        r["eyes_open"] = f.eyesOpenMax;
        r["mouth_open"] = c.oiCharInfo.mouthOpen;
        r["blush"] = f.hohoAkaRate;
        r["tears"] = (int)f.tearsLv;
        r["blink"] = f.eyesBlink;
        if (again.Count == 0) return r;
        Work after = delegate { Pe.FreezeAll(c, again); return r; };
        return after;
    }

    static object SetHand(Args a)
    {
        OCIChar c = GetChar(a);
        int lr = Str(a, "side") == "left" ? 0 : 1, no = Int(a, "pattern");
        if (no != 0 && !Singleton<Info>.Instance.dicHandAnime[lr].ContainsKey(no))
            throw new ArgumentException("esa pose de mano no existe");
        // Los dedos en FK taparian la pose de mano.
        OIBoneInfo.BoneGroup g = lr == 0 ? OIBoneInfo.BoneGroup.LeftHand : OIBoneInfo.BoneGroup.RightHand;
        if (c.oiCharInfo.activeFK[Array.IndexOf(FKCtrl.parts, g)]) SetFkGroup(c, g, false);
        c.ChangeHandAnime(lr, no);
        return "ok";
    }

    static object Options(Args a)
    {
        Info info = Singleton<Info>.Instance;
        List<object> l = new List<object>();
        switch (Str(a, "kind"))
        {
            case "maps":
                foreach (KeyValuePair<int, Info.MapLoadInfo> kv in info.dicMapLoadInfo) Option(l, kv.Key, kv.Value.name, null, a);
                break;
            case "lights":
                foreach (KeyValuePair<int, Info.LightLoadInfo> kv in info.dicLightLoadInfo) Option(l, kv.Key, kv.Value.name, kv.Value.target.ToString(), a);
                break;
            default: throw new ArgumentException("kind desconocido");
        }
        return Page(l, a);
    }

    static void Option(List<object> l, int id, string name, string key, Args a)
    {
        name = Translate(name);
        if (!Matches(name + " " + key, a)) return;
        Obj o = new Obj();
        o["id"] = id;
        o["name"] = name;
        if (key != null) o["key"] = key;
        l.Add(o);
    }

    // ---------------------------------------------------------------- objetos sujetos

    static object Attach(Args a)
    {
        ObjectCtrlInfo o = GetObj(a), parent;
        if (o is OCIChar) throw new ArgumentException("los personajes no se sujetan; usa place_relative");
        if (!St.dicObjectCtrl.TryGetValue(Int(a, "parent_id"), out parent)) throw new ArgumentException("no existe parent_id");
        for (ObjectCtrlInfo x = parent; x != null; x = x.parentInfo)
            if (x == o) throw new ArgumentException("no se puede sujetar un objeto a si mismo");
        TreeNodeObject node = parent.treeNodeObject;
        OCIChar c = parent as OCIChar;
        if (c != null)
        {
            string key = Str(a, "point");
            node = null;
            foreach (KeyValuePair<TreeNodeObject, int> kv in c.dicAccessoryPoint)
            {
                Info.AccessoryPointInfo pi;
                if (Singleton<Info>.Instance.dicAccessoryPointInfo.TryGetValue(kv.Value, out pi) && pi.key == key) node = kv.Key;
            }
            if (node == null) throw new ArgumentException("punto de sujecion desconocido: " + key);
        }
        St.treeNodeCtrl.SetParent(o.treeNodeObject, node);
        if (o.parentInfo != parent) throw new ArgumentException("CharaStudio no permitio sujetarlo ahi");
        ChangeAmount ca = o.objectInfo.changeAmount;
        if (!Flag(a, "keep_place"))
        {
            ca.pos = Vector3.zero;
            ca.rot = Vector3.zero;
        }
        ApplyTransform(o, a);
        string point = a.ContainsKey("point") ? a["point"] : "";
        if (Flag(a, "upright"))
        {
            if (c == null || !point.StartsWith("a_n_hand")) throw new ArgumentException("upright solo sirve con left_hand o right_hand");
            Transform t = o.guideObject.transformTarget;
            Vector3 extra = a.ContainsKey("rotation") ? Vec(a["rotation"]) : Vector3.zero;
            Quaternion world = Quaternion.Euler(0f, c.guideObject.transformTarget.eulerAngles.y, 0f) * Quaternion.Euler(extra);
            SetWorldRot(o.guideObject, ca, world);
            t.rotation = world;
            Bounds b;
            Vector3 center = WorldBounds(o, out b) ? b.center : t.position;
            Vector3 shift = GripCenter(c, point.Substring(point.Length - 2)) - center;
            if (a.ContainsKey("position")) shift += c.guideObject.transformTarget.rotation * Vec(a["position"]);
            SetWorldPos(o.guideObject, ca, t.position + shift);
        }
        int id = Int(a, "id");
        Work after = delegate { return Describe(id, o); };
        return after;
    }

    // Centro del hueco que forman la palma y los dedos cerrados.
    static Vector3 GripCenter(OCIChar c, string s)
    {
        Vector3 hand = Bone(c, "cf_j_hand" + s).position;
        Vector3 fingers = Bone(c, "cf_j_middle01" + s).position - hand;
        return hand + fingers * 1.1f + PalmNormal(c, s) * 0.035f;
    }

    static Vector3 PalmNormal(OCIChar c, string s)
    {
        Vector3 fingers = Bone(c, "cf_j_middle01" + s).position - Bone(c, "cf_j_hand" + s).position;
        Vector3 across = Bone(c, "cf_j_index01" + s).position - Bone(c, "cf_j_little01" + s).position;
        return Vector3.Cross(fingers, across).normalized * (s == "_R" ? 1f : -1f);
    }

    static object Detach(Args a)
    {
        ObjectCtrlInfo o = GetObj(a);
        if (o.parentInfo == null) throw new ArgumentException("ese objeto no esta sujeto a nada");
        St.treeNodeCtrl.SetParent(o.treeNodeObject, null);
        int id = Int(a, "id");
        Work after = delegate { return Describe(id, o); };
        return after;
    }

    // ---------------------------------------------------------------- luces y mapas

    object AddLight(Args a)
    {
        int no = Int(a, "no");
        if (!Singleton<Info>.Instance.dicLightLoadInfo.ContainsKey(no)) throw new ArgumentException("ese tipo de luz no existe");
        if (!Studio.Studio.IsLightCheck()) throw new ArgumentException("CharaStudio no admite mas luces en esta escena");
        Obj d = (Obj)Added(a, delegate { St.AddLight(no); });
        return ApplyLight((OCILight)St.dicObjectCtrl[(int)d["id"]], a);
    }

    static readonly string[] EffectFields = { "aceNo", "aceBlend", "enableAOE", "aoeColor", "aoeRadius", "enableBloom", "bloomIntensity",
        "bloomBlur", "bloomThreshold", "enableDepth", "depthFocalSize", "depthAperture", "enableVignette", "enableFog", "fogColor",
        "fogHeight", "fogStartDistance", "enableSunShafts", "sunThresholdColor", "sunColor", "enableShadow", "faceNormal", "faceShadow",
        "lineColorG", "ambientShadow", "lineWidthG", "rampG", "ambientShadowG" };

    static FieldInfo Field(Type type, string name)
    {
        return type.GetField(name, BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic);
    }

    // Efectos de la escena y luz de camara (key_*), que en el Studio sigue a la camara.
    static Obj ReadEffects()
    {
        Obj o = new Obj();
        foreach (string n in EffectFields)
        {
            object v = Field(typeof(SceneInfo), n).GetValue(St.sceneInfo);
            if (v is Color) { Color c = (Color)v; v = new Vector3(c.r, c.g, c.b); }
            o[n] = v;
        }
        CameraLightCtrl.LightInfo l = St.sceneInfo.charaLight;
        o["key_color"] = new Vector3(l.color.r, l.color.g, l.color.b);
        o["key_intensity"] = l.intensity;
        o["key_rotation"] = new Vector3(l.rot[0], l.rot[1], 0f);
        o["key_shadow"] = l.shadow;
        o["grade"] = Grade.Read();
        o["time"] = St.sceneInfo.sunLightType; // 0 dia, 1 tarde, 2 noche; solo en mapas que lo traen
        return o;
    }

    // Correccion de color de toda la imagen: exposicion contraste saturacion r g b. La fuente de verdad es una carpeta
    // del Studio llamada "mcp:color ...": se guarda con la escena y borrarla quita el efecto.
    static class Grade
    {
        const string Prefix = "mcp:color ";
        static Texture2D lut;
        const string LutName = "mcp:lut";
        static string shown = "";

        static OCIFolder Folder()
        {
            foreach (KeyValuePair<int, ObjectCtrlInfo> kv in St.dicObjectCtrl)
                if (kv.Value is OCIFolder && kv.Value.treeNodeObject != null && ((OCIFolder)kv.Value).name.StartsWith(Prefix)) return (OCIFolder)kv.Value;
            return null;
        }

        public static string Read()
        {
            OCIFolder f = Folder();
            return f == null ? "" : f.name.Substring(Prefix.Length);
        }

        public static void Write(string value)
        {
            OCIFolder f = Folder();
            if (value == "") { if (f != null) St.treeNodeCtrl.DeleteNode(f.treeNodeObject); return; }
            string[] parts = value.Split(' ');
            if (parts.Length != 6) throw new ArgumentException("grade: exposicion contraste saturacion r g b");
            foreach (string s in parts) Num(s);
            if (f == null) f = AddObjectFolder.Add();
            f.name = Prefix + value;
        }

        static AmplifyColorEffect Effect()
        {
            return (AmplifyColorEffect)Field(typeof(SystemButtonCtrl), "amplifyColorEffect").GetValue(St.systemButtonCtrl);
        }

        // Cada pocos cuadros (force = false) basta comparar el nombre de la carpeta.
        public static void Apply(bool force)
        {
            string want = Read();
            AmplifyColorEffect e = Effect();
            if (e == null) return;
            bool mine = e.LutTexture != null && e.LutTexture.name == LutName;
            if (!force && want == shown && mine == (want != "")) return;
            if (mine) St.systemButtonCtrl.SetACE(St.sceneInfo.aceNo); // vuelve al filtro de la escena
            shown = want;
            e.BlendAmount = St.sceneInfo.aceBlend;
            if (want == "" || e.LutTexture == null) return;
            Build(want, e.LutTexture);
            e.LutTexture = lut;
            e.BlendAmount = 0f;
        }

        // Corrige los colores que produce el filtro activo, asi se conserva su aspecto.
        static void Build(string value, Texture filter)
        {
            string[] p = value.Split(' ');
            float ex = Num(p[0]), contrast = Num(p[1]), sat = Num(p[2]);
            float[] tint = { Num(p[3]), Num(p[4]), Num(p[5]) };
            RenderTexture rt = RenderTexture.GetTemporary(filter.width, filter.height, 0, RenderTextureFormat.ARGB32, RenderTextureReadWrite.Linear), old = RenderTexture.active;
            Graphics.Blit(filter, rt);
            RenderTexture.active = rt;
            if (lut != null) Destroy(lut);
            lut = new Texture2D(filter.width, filter.height, TextureFormat.RGB24, false, true);
            lut.name = LutName;
            lut.wrapMode = TextureWrapMode.Clamp;
            lut.filterMode = filter.filterMode;
            lut.anisoLevel = 0;
            lut.ReadPixels(new Rect(0, 0, filter.width, filter.height), 0, 0);
            RenderTexture.active = old;
            RenderTexture.ReleaseTemporary(rt);
            Color[] px = lut.GetPixels();
            float pivot = 0.5f * Mathf.Min(ex, 1f);
            for (int n = 0; n < px.Length; n++)
            {
                float[] c = { px[n].r * ex * tint[0], px[n].g * ex * tint[1], px[n].b * ex * tint[2] };
                float grey = c[0] * 0.3f + c[1] * 0.59f + c[2] * 0.11f;
                for (int i = 0; i < 3; i++)
                {
                    float v = grey + (c[i] - grey) * sat;
                    // El contraste se apaga hacia el negro para no hundir las sombras.
                    c[i] = Mathf.Clamp01(v + (v - pivot) * (contrast - 1f) * Mathf.Clamp01(v / pivot));
                }
                px[n] = new Color(c[0], c[1], c[2]);
            }
            lut.SetPixels(px);
            lut.Apply();
        }
    }

    static void SetTime(int time)
    {
        St.sceneInfo.sunLightType = time;
        Studio.Map m = Singleton<Studio.Map>.Instance;
        if (m.isSunLightInfo) m.sunType = (SunLightInfo.Info.Type)time;
    }

    static void WriteEffects(Obj values)
    {
        SceneInfo info = St.sceneInfo;
        CameraLightCtrl.LightInfo l = info.charaLight;
        foreach (KeyValuePair<string, object> kv in values)
        {
            object v = kv.Value;
            if (kv.Key == "key_color") { Vector3 c = (Vector3)v; l.color = new Color(c.x, c.y, c.z); }
            else if (kv.Key == "key_intensity") l.intensity = (float)v;
            else if (kv.Key == "key_rotation") { Vector3 e = (Vector3)v; l.rot[0] = e.x; l.rot[1] = e.y; }
            else if (kv.Key == "key_shadow") l.shadow = (bool)v;
            else if (kv.Key == "time") SetTime((int)v);
            else if (kv.Key == "grade") Grade.Write((string)v);
            else
            {
                FieldInfo f = Field(typeof(SceneInfo), kv.Key);
                if (f.FieldType == typeof(Color)) { Vector3 c = (Vector3)v; v = new Color(c.x, c.y, c.z, ((Color)f.GetValue(info)).a); }
                f.SetValue(info, v);
            }
        }
        if (values.ContainsKey("aceNo")) St.systemButtonCtrl.SetACE(info.aceNo); // carga la tabla de color
        St.systemButtonCtrl.UpdateInfo();
        Grade.Apply(true);
        ((CameraLightCtrl)Field(typeof(Studio.Studio), "m_CameraLightCtrl").GetValue(St)).Reflect();
    }

    // Deja caer un item sobre lo que haya debajo (otro item o el mapa hecho de items); si no hay nada, al suelo Y = 0.
    static object Drop(Args a)
    {
        ObjectCtrlInfo o = GetObj(a);
        Bounds b;
        if (!(o is OCIItem || Copies.Is(o)) || !WorldBounds(o, out b)) throw new ArgumentException("ese objeto no es un item con geometria");
        float from = a.ContainsKey("from_height") ? Num(a["from_height"]) : b.max.y + 0.05f, best = float.MaxValue;
        string on = null;
        Vector3 start = new Vector3(b.center.x, from, b.center.z);
        foreach (KeyValuePair<int, ObjectCtrlInfo> kv in St.dicObjectCtrl)
        {
            float dist;
            if (kv.Value == o || !(kv.Value is OCIItem || Copies.Is(kv.Value)) || Dead(kv.Value) || !kv.Value.treeNodeObject.visible) continue;
            if (RayObject(kv.Value, start, Vector3.down, from + 0.5f, out dist) && dist < best) { best = dist; on = kv.Value.treeNodeObject.textName; }
        }
        float height = on != null ? from - best : 0f;
        Vector3 p = o.guideObject.transformTarget.position;
        SetWorldPos(o.guideObject, o.objectInfo.changeAmount, new Vector3(p.x, p.y + height - b.min.y, p.z));
        Obj r = new Obj();
        r["on"] = on;
        r["height"] = height;
        r["size"] = b.size;
        return r;
    }

    static object Filters()
    {
        Obj o = new Obj();
        object dic = null;
        foreach (string n in new string[] { "dicFilterLoadInfo", "<dicFilterLoadInfo>k__BackingField" })
            if (dic == null && Field(typeof(Info), n) != null) dic = Field(typeof(Info), n).GetValue(Singleton<Info>.Instance);
        if (dic == null) throw new ArgumentException("no se encontro la lista de filtros");
        foreach (System.Collections.DictionaryEntry e in (System.Collections.IDictionary)dic)
            o[e.Key.ToString()] = ((Info.LoadCommonInfo)e.Value).name;
        return o;
    }

    // Donde cae cada personaje en el cuadro (0..1, y hacia arriba) y que le tapa la cara.
    static object Shot(Args a)
    {
        Camera cam = Camera.main;
        float oldAspect = cam.aspect;
        cam.aspect = a.ContainsKey("aspect") ? Num(a["aspect"]) : 16f / 9f;
        List<object> l = new List<object>();
        List<OCIChar> chars = new List<OCIChar>();
        foreach (KeyValuePair<int, ObjectCtrlInfo> kv in St.dicObjectCtrl)
            if (kv.Value is OCIChar && !Dead(kv.Value) && kv.Value.treeNodeObject.visible) chars.Add((OCIChar)kv.Value);
        foreach (OCIChar c in chars)
        {
            float k = c.guideObject.transformTarget.lossyScale.y;
            Transform head = Bone(c, "cf_j_head");
            Vector3 face = Face(c), eye = cam.transform.position;
            Obj o = new Obj();
            o["id"] = c.objectInfo.dicKey;
            Obj world = new Obj(), view = new Obj();
            world["top"] = head.position + head.up * 0.24f * k;
            world["face"] = face;
            world["chin"] = head.position + head.up * 0.01f * k;
            world["chest"] = Bone(c, "cf_j_spine03").position;
            world["hips"] = HipCenter(c);
            foreach (string s in new string[] { "_L", "_R" })
            {
                world["shoulder" + s] = Bone(c, "cf_j_arm00" + s).position;
                world["elbow" + s] = Bone(c, "cf_j_forearm01" + s).position;
                world["hand" + s] = Bone(c, "cf_j_middle01" + s).position;
                world["knee" + s] = Bone(c, "cf_j_leg01" + s).position;
                world["foot" + s] = Bone(c, "cf_j_leg03" + s).position + Vector3.down * 0.08f * k;
            }
            foreach (KeyValuePair<string, object> kv in world) view[kv.Key] = cam.WorldToViewportPoint((Vector3)kv.Value);
            o["world"] = world;
            o["view"] = view;
            o["forward"] = head.forward;
            o["up"] = head.up;
            o["eyes"] = c.charFileStatus.eyesPtn;
            if (c.charFileStatus.eyesLookPtn == 4)
                o["eyes_angle"] = Vector3.Angle(c.lookAtInfo.guideObject.transformTarget.position - face, eye - face);
            else if (c.charFileStatus.eyesLookPtn == 1) o["eyes_angle"] = 0f;
            o["body_forward"] = Vector3.ProjectOnPlane(Bone(c, "cf_j_spine03").forward, Vector3.up).normalized;
            o["face_angle"] = Vector3.Angle(head.forward, eye - face);
            Vector3 to = face - eye;
            float len = to.magnitude - 0.13f * k, dist;
            List<object> blocked = new List<object>();
            if (len > 0.01f)
            {
                foreach (KeyValuePair<int, ObjectCtrlInfo> kv in St.dicObjectCtrl)
                    if (kv.Value is OCIItem && !Dead(kv.Value) && kv.Value.treeNodeObject.visible && RayObject(kv.Value, eye, to.normalized, len, out dist))
                        blocked.Add(kv.Value.treeNodeObject.textName);
                foreach (OCIChar other in chars)
                {
                    if (other == c) continue;
                    foreach (Part p in Parts(other))
                        if (SegmentDistance(eye, eye + to.normalized * len, p.A, p.B) < p.R) { blocked.Add(other.treeNodeObject.textName + ": " + p.Name); break; }
                }
            }
            o["face_blocked_by"] = blocked;
            l.Add(o);
        }
        cam.aspect = oldAspect;
        cam.ResetAspect();
        return l;
    }

    // Ropa: conjunto (0-6), estado de cada prenda (0 puesta, 1-2 a medias, 3 quitada), zapatos y accesorios visibles.
    static Obj Clothes(OCIChar c)
    {
        ChaFileStatus f = c.charFileStatus;
        Obj o = new Obj();
        List<object> parts = new List<object>(), acc = new List<object>();
        foreach (byte b in f.clothesState) parts.Add((int)b);
        foreach (bool b in f.showAccessory) acc.Add(b ? 1 : 0);
        o["outfit"] = f.coordinateType;
        o["shoes"] = (int)f.shoesType;
        o["parts"] = parts;
        o["accessories"] = acc;
        return o;
    }

    // Sideloader renumera los objetos de mods en cada arranque: solo GUID + Slot los identifican siempre.
    // locals=1,2 -> su identidad; guid + slot -> su numero de ahora.
    static object Mods(Args a)
    {
        List<object> found = new List<object>();
        Type type = null;
        foreach (System.Reflection.Assembly asm in AppDomain.CurrentDomain.GetAssemblies())
            if (asm.GetName().Name == "Sideloader") type = asm.GetType("Sideloader.AutoResolver.UniversalAutoResolver");
        if (type == null) return found;
        const System.Reflection.BindingFlags Any = System.Reflection.BindingFlags.Static | System.Reflection.BindingFlags.Public | System.Reflection.BindingFlags.NonPublic;
        IEnumerable infos = null;
        System.Reflection.PropertyInfo prop = type.GetProperty("LoadedStudioResolutionInfos", Any);
        if (prop != null) infos = prop.GetValue(null, null) as IEnumerable;
        if (infos == null)
        {
            System.Reflection.FieldInfo field = type.GetField("LoadedStudioResolutionInfo", Any);
            if (field != null) infos = field.GetValue(null) as IEnumerable;
        }
        if (infos == null) return found;
        List<string> locals = new List<string>((a.ContainsKey("locals") ? Str(a, "locals") : "").Split(','));
        string guid = a.ContainsKey("guid") ? Str(a, "guid") : null, slot = a.ContainsKey("slot") ? Str(a, "slot") : null;
        string[] names = { "GUID", "Slot", "LocalSlot", "ResolveItem", "Group", "Category", "Name" };
        foreach (object info in infos)
        {
            Type t = info.GetType();
            Obj o = new Obj();
            foreach (string n in names)
            {
                System.Reflection.PropertyInfo p = t.GetProperty(n);
                object v = p == null ? null : p.GetValue(info, null);
                o[n.ToLowerInvariant()] = v is bool || v is int || v == null ? v : v.ToString();
            }
            if (guid == null ? locals.Contains(Convert.ToString(o["localslot"])) : (string)o["guid"] == guid && Convert.ToString(o["slot"]) == slot) found.Add(o);
        }
        return found;
    }

    static object SetClothes(Args a)
    {
        OCIChar c = GetChar(a);
        ApplyClothes(c, a);
        return "ok";
    }

    static void ApplyClothes(OCIChar c, Args a)
    {
        ChaFileStatus f = c.charFileStatus;
        if (a.ContainsKey("outfit") && Int(a, "outfit") != f.coordinateType)
            c.SetCoordinateInfo((ChaFileDefine.CoordinateType)Int(a, "outfit"), false);
        if (a.ContainsKey("shoes") && Int(a, "shoes") != f.shoesType) c.SetShoesType(Int(a, "shoes"));
        if (a.ContainsKey("parts"))
        {
            string[] p = a["parts"].Split(',');
            for (int i = 0; i < p.Length && i < f.clothesState.Length; i++)
                if (f.clothesState[i] != (int)Num(p[i])) c.SetClothesState(i, (byte)Num(p[i]));
        }
        if (a.ContainsKey("accessories"))
        {
            string[] p = a["accessories"].Split(',');
            for (int i = 0; i < p.Length && i < f.showAccessory.Length; i++)
                if (f.showAccessory[i] != (p[i][0] == '1')) c.ShowAccessory(i, p[i][0] == '1');
        }
    }

    static object Effects(Args a)
    {
        Obj now = ReadEffects(), change = new Obj();
        foreach (KeyValuePair<string, string> kv in a)
        {
            if (kv.Key == "continued") continue;
            if (!now.ContainsKey(kv.Key)) throw new ArgumentException("efecto desconocido: " + kv.Key);
            object was = now[kv.Key];
            if (was is bool) change[kv.Key] = kv.Value == "1";
            else if (was is int) change[kv.Key] = (int)Num(kv.Value);
            else if (was is float) change[kv.Key] = Num(kv.Value);
            else if (was is string) change[kv.Key] = kv.Value;
            else change[kv.Key] = Vec(kv.Value);
        }
        WriteEffects(change);
        Work after = delegate
        {
            Obj r = ReadEffects();
            r["map_has_time"] = Singleton<Studio.Map>.Instance.isSunLightInfo;
            return r;
        };
        return after;
    }

    static object SetLight(Args a)
    {
        OCILight l = GetObj(a) as OCILight;
        if (l == null) throw new ArgumentException("ese objeto no es una luz");
        ApplyTransform(l, a);
        return ApplyLight(l, a);
    }

    static object ApplyLight(OCILight l, Args a)
    {
        if (a.ContainsKey("color")) { Vector3 v = Vec(a["color"]); l.SetColor(new Color(v.x, v.y, v.z)); }
        if (a.ContainsKey("intensity")) l.SetIntensity(Num(a["intensity"]), false);
        if (a.ContainsKey("range")) l.SetRange(Num(a["range"]), false);
        if (a.ContainsKey("spot_angle")) l.SetSpotAngle(Num(a["spot_angle"]), false);
        if (a.ContainsKey("shadow")) l.SetShadow(Flag(a, "shadow"), false);
        return Describe(l.objectInfo.dicKey, l);
    }

    static int nextMap = -1;

    // De un mapa a otro se pasa por "sin mapa": ObjectMap repite identificadores entre mapas, KKPE no registra las piezas
    // nuevas y al guardar la escena falla y pierde lo suyo (huesos editados de los personajes incluidos).
    static void ChangeMap(int no)
    {
        if (no != -1 && St.sceneInfo.map != -1) nextMap = no;
        St.AddMap(nextMap != -1 ? -1 : no, true, true, true);
    }

    static object SetMap(Args a)
    {
        int no = Int(a, "no");
        if (no != -1 && !Singleton<Info>.Instance.dicMapLoadInfo.ContainsKey(no)) throw new ArgumentException("ese mapa no existe");
        if (St.sceneInfo.map != no) ChangeMap(no);
        Work after = delegate
        {
            ChangeAmount ca = St.sceneInfo.caMap;
            if (a.ContainsKey("position")) ca.pos = Vec(a["position"]);
            if (a.ContainsKey("rotation")) ca.rot = Vec(a["rotation"]);
            Obj r = new Obj();
            r["map"] = St.sceneInfo.map;
            r["position"] = ca.pos;
            r["rotation"] = ca.rot;
            return r;
        };
        return after;
    }

    // ---------------------------------------------------------------- piezas del mapa

    // ObjectMap convierte cada pieza del mapa en carpeta, item o luz, y guarda con la escena las que se muevan u oculten.
    static int settledMap;

    static int MapKey()
    {
        GameObject root = Singleton<Map>.IsInstance() ? Singleton<Map>.Instance.mapRoot : null;
        return root != null ? root.GetInstanceID() : 0;
    }

    static bool MapBusy()
    {
        // ObjectMap apaga el espacio de trabajo mientras separa las piezas.
        return Singleton<Map>.Instance.isLoading || !((Transform)Field(typeof(GuideObjectManager), "transformWorkplace").GetValue(Singleton<GuideObjectManager>.Instance)).gameObject.activeSelf;
    }

    static List<ObjectCtrlInfo> MapParts()
    {
        List<ObjectCtrlInfo> l = new List<ObjectCtrlInfo>();
        foreach (KeyValuePair<int, ObjectCtrlInfo> kv in St.dicObjectCtrl) if (MapPart(kv.Value) && !Dead(kv.Value)) l.Add(kv.Value);
        return l;
    }

    // Igual que los identificadores de ObjectMap: nombre[posicion entre hermanos]/...
    static string PartPath(Transform t)
    {
        string s = "";
        for (; t != null; t = t.parent) s = t.name + "[" + t.GetSiblingIndex() + "]" + (s == "" ? "" : "/" + s);
        return s;
    }

    static ObjectCtrlInfo FindPart(string path)
    {
        foreach (ObjectCtrlInfo o in MapParts()) if (path.EndsWith("]") && PartPath(Body(o).transform) == path) return o;
        return null;
    }

    static IDictionary originals;

    // Como venia la pieza en el mapa: posicion, giro y escala locales, y si se veia.
    static bool Original(Transform t, out Vector3[] at, out bool visible)
    {
        at = null;
        visible = true;
        if (originals == null)
            foreach (Assembly asm in AppDomain.CurrentDomain.GetAssemblies())
            {
                Type type = asm.GetType("Core.ObjectMap.ObjectMap", false);
                FieldInfo f = type == null ? null : type.GetField("OriginalProperties", BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic);
                if (f != null) originals = f.GetValue(null) as IDictionary;
            }
        if (originals == null || t == null || !originals.Contains(t)) return false;
        object p = originals[t];
        at = (Vector3[])p.GetType().GetProperty("OriginalTransform").GetValue(p, null);
        visible = (bool)p.GetType().GetProperty("Visible").GetValue(p, null);
        return true;
    }

    class PartState
    {
        public int Id;
        public string Name;
        public Vector3 Pos, Rot, Scale;
        public bool Visible;
    }

    static List<PartState> PartStates()
    {
        List<PartState> l = new List<PartState>();
        foreach (ObjectCtrlInfo o in MapParts())
        {
            PartState s = new PartState();
            s.Id = o.objectInfo.dicKey; // sale de la ruta de la pieza: es el mismo al recargar el mapa
            s.Name = Body(o).name;
            s.Pos = o.objectInfo.changeAmount.pos;
            s.Rot = o.objectInfo.changeAmount.rot;
            s.Scale = o.objectInfo.changeAmount.scale;
            s.Visible = o.treeNodeObject.visible;
            l.Add(s);
        }
        return l;
    }

    static void RestoreParts(List<PartState> l)
    {
        foreach (PartState s in l)
        {
            ObjectCtrlInfo o;
            if (!St.dicObjectCtrl.TryGetValue(s.Id, out o) || Dead(o) || Body(o).name != s.Name || !MapPart(o)) continue;
            ChangeAmount ca = o.objectInfo.changeAmount;
            if (ca.pos != s.Pos) ca.pos = s.Pos;
            if (ca.rot != s.Rot) ca.rot = s.Rot;
            if (ca.scale != s.Scale) ca.scale = s.Scale;
            if (o.treeNodeObject.visible != s.Visible) o.treeNodeObject.visible = s.Visible;
        }
        HideAgain();
    }

    static List<object> MapEdits()
    {
        List<object> l = new List<object>();
        foreach (ObjectCtrlInfo o in MapParts())
        {
            Vector3[] was;
            bool shown;
            Transform t = Body(o).transform;
            ChangeAmount ca = o.objectInfo.changeAmount;
            if (!Original(t, out was, out shown)) continue;
            if ((was[0] - ca.pos).magnitude < 0.001f && Quaternion.Angle(Quaternion.Euler(was[1]), Quaternion.Euler(ca.rot)) < 0.1f
                && (was[2] - ca.scale).magnitude < 0.001f && shown == o.treeNodeObject.visible) continue;
            Obj d = new Obj();
            d["path"] = PartPath(t);
            d["position"] = ca.pos;
            d["rotation"] = ca.rot;
            d["scale"] = ca.scale;
            d["visible"] = o.treeNodeObject.visible;
            l.Add(d);
        }
        return l;
    }

    // Volumen de una pieza con todo lo que lleva dentro; si esta oculta, el que tendria.
    static bool PartBounds(GameObject go, out Bounds b)
    {
        b = new Bounds();
        bool any = false;
        for (int pass = 0; pass < 2 && !any; pass++)
            foreach (Renderer r in go.GetComponentsInChildren<Renderer>(pass == 1))
            {
                if (!(r is MeshRenderer || r is SkinnedMeshRenderer) || (pass == 0 && !r.enabled)) continue;
                if (any) b.Encapsulate(r.bounds); else b = r.bounds;
                any = true;
            }
        return any;
    }

    // Las mallas que Unity fundio con otras al crear el mapa se dibujan siempre en el mismo sitio.
    static bool Fused(GameObject go)
    {
        foreach (Renderer r in go.GetComponentsInChildren<Renderer>(true)) if (r.isPartOfStaticBatch) return true;
        return false;
    }

    // ObjectMap no rellena parentInfo: el padre sale del arbol del Studio.
    static ObjectCtrlInfo PartParent(ObjectCtrlInfo o)
    {
        ObjectCtrlInfo up = null;
        if (o.treeNodeObject.parent != null) St.dicInfo.TryGetValue(o.treeNodeObject.parent, out up);
        return up;
    }

    static List<ObjectCtrlInfo> PartsInside(ObjectCtrlInfo o)
    {
        List<ObjectCtrlInfo> l = new List<ObjectCtrlInfo>();
        Transform top = Body(o).transform;
        if (MapPart(o)) foreach (ObjectCtrlInfo x in MapParts()) if (x != o && Body(x).transform.IsChildOf(top)) l.Add(x);
        return l;
    }

    // Mostrar una pieza enciende tambien las mallas de las hijas que estaban ocultas por su cuenta.
    static void HideAgain()
    {
        foreach (ObjectCtrlInfo o in MapParts())
            if (o is OCIItem && !o.treeNodeObject.visible) foreach (Renderer r in Body(o).GetComponentsInChildren<Renderer>(true)) r.enabled = false;
    }

    static Obj DescribePart(ObjectCtrlInfo o)
    {
        GameObject go = Body(o);
        Obj d = new Obj();
        d["id"] = o.objectInfo.dicKey;
        d["name"] = go.name;
        d["kind"] = o is OCIFolder ? Copies.Is(o) ? "copy" : "group" : o is OCILight ? "light" : "mesh";
        ObjectCtrlInfo up = PartParent(o);
        if (up != null) d["parent"] = up.objectInfo.dicKey;
        Bounds b;
        if (PartBounds(go, out b))
        {
            d["base"] = new Vector3(b.center.x, b.min.y, b.center.z);
            d["size"] = b.size;
        }
        else d["base"] = go.transform.position;
        bool shown = true;
        for (TreeNodeObject n = o.treeNodeObject; n != null; n = n.parent) shown &= n.visible; // tambien la oculta su carpeta
        d["visible"] = shown;
        if (Fused(go)) d["fused"] = true;
        return d;
    }

    static void NeedParts()
    {
        if (St.sceneInfo.map == -1) throw new ArgumentException("no hay ningun mapa cargado; usa find_maps y set_map");
        if (MapParts().Count == 0) throw new ArgumentException("este mapa no se ha separado en piezas: falta el plugin ObjectMap o supera su limite (Object Limit en org.krypto5863.ObjectMap.cfg)");
    }

    static object ListParts(Args a)
    {
        NeedParts();
        List<ObjectCtrlInfo> all = MapParts();
        foreach (KeyValuePair<int, ObjectCtrlInfo> kv in Objects()) if (Copies.Is(kv.Value)) all.Add(kv.Value);
        Dictionary<int, float[]> seen = null;
        if (Flag(a, "view"))
        {
            seen = new Dictionary<int, float[]>();
            const int w = 640, h = 360;
            int[] ids = IdPass(w, h, null);
            for (int i = 0; i < ids.Length; i++)
            {
                if (ids[i] < 0) continue;
                float[] s;
                if (!seen.TryGetValue(ids[i], out s)) seen[ids[i]] = s = new float[3];
                s[0]++; s[1] += i % w; s[2] += i / w;
            }
            // Un punto suyo de verdad: el pixel mas cercano a su centro.
            Dictionary<int, float[]> best = new Dictionary<int, float[]>();
            for (int i = 0; i < ids.Length; i++)
            {
                if (ids[i] < 0) continue;
                float[] s = seen[ids[i]], k;
                float x = i % w, y = i / w, dx = x - s[1] / s[0], dy = y - s[2] / s[0], far = dx * dx + dy * dy;
                if (!best.TryGetValue(ids[i], out k)) best[ids[i]] = k = new float[] { float.MaxValue, 0f, 0f };
                if (far < k[0]) { k[0] = far; k[1] = x; k[2] = y; }
            }
            foreach (KeyValuePair<int, float[]> kv in best)
            {
                float[] s = seen[kv.Key];
                s[0] = s[0] / (w * h); s[1] = (kv.Value[1] + 0.5f) / w; s[2] = 1f - (kv.Value[2] + 0.5f) / h;
            }
        }
        List<object> l = new List<object>();
        foreach (ObjectCtrlInfo o in all)
        {
            float[] s = null;
            if (seen != null && !seen.TryGetValue(o.objectInfo.dicKey, out s)) continue;
            Obj d = DescribePart(o);
            string en = Translate(Body(o).name);
            if (en != Body(o).name) d["translated"] = en;
            if (s != null) { d["seen"] = s[0]; d["x"] = s[1]; d["y"] = s[2]; }
            l.Add(d);
        }
        return l;
    }

    // Que objeto hay en cada pixel de la vista (-1 = nada o algo ajeno a la escena): pinta cada uno de un color propio.
    // Asi sirve tambien con las mallas que no se dejan leer. skip: ids que se apartan para ver lo de detras.
    static int[] IdPass(int w, int h, HashSet<int> skip)
    {
        Shader shader = Shader.Find("Unlit/Color");
        if (shader == null) throw new ArgumentException("falta el shader Unlit/Color");
        Dictionary<Transform, int> owner = new Dictionary<Transform, int>();
        foreach (KeyValuePair<int, ObjectCtrlInfo> kv in St.dicObjectCtrl)
        {
            if (Dead(kv.Value)) continue;
            OCIChar c = kv.Value as OCIChar;
            owner[c != null ? c.charInfo.transform : Body(kv.Value).transform] = kv.Key;
        }
        List<int> ids = new List<int>();
        Dictionary<int, Material> paint = new Dictionary<int, Material>();
        List<Renderer> painted = new List<Renderer>(), off = new List<Renderer>();
        List<Material[]> old = new List<Material[]>();
        List<MonoBehaviour> effects = new List<MonoBehaviour>();
        Camera cam = St.cameraCtrl.mainCmaera;
        RenderTexture oldTarget = cam.targetTexture, oldActive = RenderTexture.active;
        CameraClearFlags oldFlags = cam.clearFlags;
        Color oldBack = cam.backgroundColor;
        int oldMask = cam.cullingMask, oldAa = QualitySettings.antiAliasing;
        bool fog = RenderSettings.fog, hdr = cam.allowHDR;
        RenderTexture rt = RenderTexture.GetTemporary(w, h, 24, RenderTextureFormat.ARGB32, RenderTextureReadWrite.Linear, 1);
        Texture2D tex = new Texture2D(w, h, TextureFormat.RGB24, false);
        Material none = new Material(shader);
        none.color = Color.black;
        try
        {
            foreach (MonoBehaviour m in cam.GetComponents<MonoBehaviour>())
                for (Type type = m != null && m.enabled ? m.GetType() : null; type != null; type = type.BaseType) // el filtro de color lo hereda como privado
                    if (type.GetMethod("OnRenderImage", BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic) != null) { m.enabled = false; effects.Add(m); break; }
            foreach (Renderer r in UnityEngine.Object.FindObjectsOfType<Renderer>())
            {
                if (!r.enabled) continue;
                int id = -1;
                for (Transform t = r.transform; t != null; t = t.parent) if (owner.TryGetValue(t, out id)) break; else id = -1;
                if (!(r is MeshRenderer || r is SkinnedMeshRenderer) || (skip != null && skip.Contains(id))) { r.enabled = false; off.Add(r); continue; }
                Material use = none;
                if (id >= 0 && !paint.TryGetValue(id, out use))
                {
                    ids.Add(id);
                    int n = ids.Count; // 0 es "nada"; saltos de 8 por canal para que el redondeo no confunda
                    use = new Material(shader);
                    use.color = new Color((n & 31) * 8 / 255f, (n >> 5 & 31) * 8 / 255f, (n >> 10 & 31) * 8 / 255f).gamma; // el Studio trabaja en espacio lineal
                    paint[id] = use;
                }
                Material[] was = r.sharedMaterials, now = new Material[was.Length];
                for (int i = 0; i < now.Length; i++) now[i] = use;
                painted.Add(r);
                old.Add(was);
                r.sharedMaterials = now;
            }
            RenderSettings.fog = cam.allowHDR = false;
            QualitySettings.antiAliasing = 0;
            cam.cullingMask = oldMask & ~LayerMask.GetMask("Studio/Col", "Studio/Select");
            cam.clearFlags = CameraClearFlags.SolidColor;
            cam.backgroundColor = Color.black;
            cam.targetTexture = rt;
            cam.Render();
            RenderTexture.active = rt;
            tex.ReadPixels(new Rect(0, 0, w, h), 0, 0);
            Color32[] px = tex.GetPixels32();
            int[] res = new int[px.Length];
            for (int i = 0; i < px.Length; i++)
            {
                int n = (px[i].r + 4) / 8 | (px[i].g + 4) / 8 << 5 | (px[i].b + 4) / 8 << 10;
                res[i] = n > 0 && n <= ids.Count ? ids[n - 1] : -1;
            }
            return res;
        }
        finally
        {
            for (int i = 0; i < painted.Count; i++) painted[i].sharedMaterials = old[i];
            foreach (Renderer r in off) r.enabled = true;
            foreach (MonoBehaviour m in effects) m.enabled = true;
            RenderSettings.fog = fog; cam.allowHDR = hdr;
            QualitySettings.antiAliasing = oldAa;
            cam.cullingMask = oldMask;
            cam.clearFlags = oldFlags;
            cam.backgroundColor = oldBack;
            cam.targetTexture = oldTarget;
            RenderTexture.active = oldActive;
            RenderTexture.ReleaseTemporary(rt);
            foreach (KeyValuePair<int, Material> kv in paint) DestroyImmediate(kv.Value);
            DestroyImmediate(none);
            DestroyImmediate(tex);
        }
    }

    // Que hay en unos puntos de la imagen (0..1, y hacia abajo), y que queda detras.
    static object PickParts(Args a)
    {
        const int w = 960, h = 540;
        List<object> res = new List<object>();
        Camera cam = St.cameraCtrl.mainCmaera;
        foreach (string s in Str(a, "points").Split(';'))
        {
            string[] xy = s.Split(',');
            float x = Num(xy[0]), y = 1f - Num(xy[1]);
            int at = Mathf.Clamp((int)(x * w), 0, w - 1) + Mathf.Clamp((int)(y * h), 0, h - 1) * w;
            HashSet<int> skip = new HashSet<int>();
            List<object> hits = new List<object>();
            float up = Mathf.Tan(cam.fieldOfView * Mathf.Deg2Rad / 2f);
            Vector3 dir = cam.transform.TransformDirection(new Vector3((2f * x - 1f) * up * w / h, (2f * y - 1f) * up, 1f).normalized);
            for (int layer = 0; layer < 3; layer++)
            {
                int id = IdPass(w, h, skip)[at];
                if (id < 0) break;
                skip.Add(id);
                ObjectCtrlInfo o = St.dicObjectCtrl[id];
                Obj d = MapPart(o) || Copies.Is(o) ? DescribePart(o) : Describe(id, o);
                float dist;
                if (RayObject(o, cam.transform.position, dir, 1000f, out dist)) d["point"] = cam.transform.position + dir * dist;
                List<object> groups = new List<object>();
                for (ObjectCtrlInfo p = PartParent(o); p != null; p = PartParent(p)) groups.Add(DescribePart(p));
                if (groups.Count > 0) d["inside"] = groups;
                hits.Add(d);
            }
            res.Add(hits);
        }
        return res;
    }

    static object EditPart(Args a)
    {
        ObjectCtrlInfo o = a.ContainsKey("path") ? FindPart(a["path"]) : GetObj(a);
        if (o == null) throw new ArgumentException("el mapa ya no tiene la pieza " + a["path"]);
        if (!MapPart(o) && !Copies.Is(o)) throw new ArgumentException("el objeto " + o.objectInfo.dicKey + " no es una pieza del mapa; usa set_transform");
        ChangeAmount ca = o.objectInfo.changeAmount;
        GameObject go = Body(o);
        if (Flag(a, "raw")) // valores de save_scene
        {
            ca.pos = Vec(Str(a, "position"));
            ca.rot = Vec(Str(a, "rotation"));
            ca.scale = Vec(Str(a, "scale"));
        }
        else
        {
            Vector3[] was;
            bool shown;
            if (Flag(a, "reset"))
            {
                if (!Original(go.transform, out was, out shown)) throw new ArgumentException("no se sabe como venia la pieza " + o.objectInfo.dicKey + (Copies.Is(o) ? ": es una copia, quitala con remove_object" : ""));
                List<ObjectCtrlInfo> all = PartsInside(o);
                all.Insert(0, o);
                foreach (ObjectCtrlInfo x in all)
                {
                    if (!Original(Body(x).transform, out was, out shown)) continue;
                    ChangeAmount xa = x.objectInfo.changeAmount;
                    xa.pos = was[0]; xa.rot = was[1]; xa.scale = was[2];
                    if (x.treeNodeObject.visible != shown) x.treeNodeObject.visible = shown;
                }
            }
            if (a.ContainsKey("position") || a.ContainsKey("move") || a.ContainsKey("turn") || a.ContainsKey("size"))
            {
                if (Fused(go)) throw new ArgumentException("la malla de " + o.objectInfo.dicKey + " (" + go.name + ") esta fundida con otras del mapa: no se puede mover ni copiar, solo ocultar");
                // Gira y escala sobre el centro de su base: muchas piezas tienen el origen en otra parte.
                Transform t = o.guideObject.transformTarget;
                Bounds b;
                Vector3 pivot = PartBounds(go, out b) ? new Vector3(b.center.x, b.min.y, b.center.z) : t.position, arm = t.position - pivot;
                Vector3 to = a.ContainsKey("position") ? Vec(a["position"]) : pivot;
                if (a.ContainsKey("move")) to += Vec(a["move"]);
                Quaternion turn = Quaternion.Euler(0f, a.ContainsKey("turn") ? Num(a["turn"]) : 0f, 0f), rot = turn * t.rotation;
                float k = a.ContainsKey("size") ? Num(a["size"]) : 1f;
                SetWorldRot(o.guideObject, ca, rot);
                ca.scale = ca.scale * k;
                if (k != 1f) foreach (ObjectCtrlInfo x in PartsInside(o)) x.objectInfo.changeAmount.scale *= k; // el Studio impone a cada pieza su escala total
                SetWorldPos(o.guideObject, ca, to + turn * arm * k);
            }
        }
        if (a.ContainsKey("visible")) o.treeNodeObject.visible = Flag(a, "visible");
        HideAgain();
        Copies.Refresh();
        Work after = delegate { return DescribePart(o); };
        return after;
    }

    object CopyPart(Args a)
    {
        ObjectCtrlInfo o = a.ContainsKey("path") ? FindPart(a["path"]) : GetObj(a);
        if (o == null) throw new ArgumentException("el mapa ya no tiene la pieza " + a["path"]);
        if (!MapPart(o) && !Copies.Is(o)) throw new ArgumentException("el objeto " + o.objectInfo.dicKey + " no es una pieza del mapa");
        if (o is OCILight) throw new ArgumentException("las luces del mapa no se copian; usa add_light");
        GameObject go = Body(o);
        Bounds b;
        if (!PartBounds(go, out b)) throw new ArgumentException("esa pieza no tiene malla que copiar");
        if (Fused(go)) throw new ArgumentException("la malla de " + go.name + " esta fundida con otras del mapa: no se puede copiar");
        Vector3 at, turn, size;
        string path;
        if (Copies.Is(o))
        {
            path = Copies.Source(o);
            at = o.guideObject.transformTarget.position; turn = o.objectInfo.changeAmount.rot; size = o.objectInfo.changeAmount.scale;
        }
        else
        {
            path = PartPath(go.transform);
            at = new Vector3(b.center.x, b.min.y, b.center.z);
            Quaternion rot;
            Copies.Change(o, out rot, out size);
            turn = rot.eulerAngles;
        }
        OCIFolder f = null;
        Added(new Args(), delegate { f = AddObjectFolder.Add(); f.name = Copies.Prefix + path; });
        ChangeAmount ca = f.objectInfo.changeAmount;
        ca.pos = a.ContainsKey("position") ? Vec(a["position"]) : at;
        ca.rot = a.ContainsKey("rotation") ? Vec(a["rotation"]) : turn;
        ca.scale = a.ContainsKey("scale") ? Vec(a["scale"]) : size;
        Copies.Refresh();
        Work after = delegate { return DescribePart(f); };
        return after;
    }

    // Copias de piezas del mapa. Cada una es una carpeta del Studio llamada "mcp:copia <ruta de la pieza>", que se guarda con la
    // escena; este plugin la rellena al abrirla. Sin el plugin, o con otro mapa, la carpeta queda vacia.
    static class Copies
    {
        public const string Prefix = "mcp:copia ";
        const string Child = "mcp:copia";
        static readonly Dictionary<OCIFolder, int> filled = new Dictionary<OCIFolder, int>(); // con que mapa se relleno

        public static bool Is(ObjectCtrlInfo o)
        {
            OCIFolder f = o as OCIFolder;
            return f != null && f.treeNodeObject != null && f.name != null && f.name.StartsWith(Prefix);
        }

        public static string Source(ObjectCtrlInfo o) { return ((OCIFolder)o).name.Substring(Prefix.Length); }

        public static List<object> List()
        {
            List<object> l = new List<object>();
            foreach (KeyValuePair<int, ObjectCtrlInfo> kv in Objects())
            {
                if (!Is(kv.Value)) continue;
                Obj d = new Obj();
                d["path"] = Source(kv.Value);
                d["position"] = kv.Value.guideObject.transformTarget.position;
                d["rotation"] = kv.Value.guideObject.transformTarget.eulerAngles;
                d["scale"] = kv.Value.objectInfo.changeAmount.scale;
                d["visible"] = kv.Value.treeNodeObject.visible;
                l.Add(d);
            }
            return l;
        }

        // Cuanto se ha girado y escalado una pieza respecto a como venia en el mapa.
        public static void Change(ObjectCtrlInfo o, out Quaternion rot, out Vector3 scale)
        {
            Transform t = Body(o).transform;
            Vector3[] was;
            bool shown;
            rot = Quaternion.identity;
            scale = Vector3.one;
            if (!Original(t, out was, out shown)) return;
            Quaternion up = t.parent != null ? t.parent.rotation : Quaternion.identity;
            rot = t.rotation * Quaternion.Inverse(up * Quaternion.Euler(was[1]));
            Vector3 s = o.objectInfo.changeAmount.scale;
            for (int i = 0; i < 3; i++) if (Mathf.Abs(was[2][i]) > 1e-5f) scale[i] = s[i] / was[2][i];
        }

        public static void Refresh()
        {
            try
            {
                List<OCIFolder> l = new List<OCIFolder>();
                foreach (KeyValuePair<int, ObjectCtrlInfo> kv in St.dicObjectCtrl) if (Is(kv.Value) && !Dead(kv.Value)) l.Add((OCIFolder)kv.Value);
                if (l.Count == 0) { filled.Clear(); return; }
                if (MapBusy()) return;
                int key = MapKey();
                foreach (OCIFolder f in l)
                {
                    int with;
                    Transform had = f.objectItem.transform.Find(Child);
                    if (!filled.TryGetValue(f, out with) || with != key)
                    {
                        if (had != null) DestroyImmediate(had.gameObject);
                        filled[f] = key;
                        had = Fill(f);
                    }
                    if (had == null) continue;
                    bool show = true;
                    for (TreeNodeObject n = f.treeNodeObject; n != null; n = n.parent) show &= n.visible;
                    if (had.gameObject.activeSelf != show) had.gameObject.SetActive(show);
                }
            }
            catch (Exception e) { UnityEngine.Debug.LogException(e); }
        }

        static Transform Fill(OCIFolder f)
        {
            ObjectCtrlInfo o = FindPart(Source(f));
            if (o == null) return null;
            GameObject from = Body(o);
            Quaternion rot;
            Vector3 scale, size = from.transform.lossyScale;
            Change(o, out rot, out scale);
            for (int i = 0; i < 3; i++) size[i] /= scale[i];
            rot = Quaternion.Inverse(rot) * from.transform.rotation; // como venia, aunque la pieza se haya girado
            // Dentro de algo apagado los componentes no arrancan, y da tiempo a quitar los que KKPE cuelga de cada objeto del Studio.
            GameObject off = new GameObject("mcp:tmp");
            off.SetActive(false);
            GameObject go = (GameObject)Instantiate(from, off.transform);
            foreach (MonoBehaviour m in go.GetComponentsInChildren<MonoBehaviour>(true))
                if (m != null && (m.GetType().Namespace ?? "").StartsWith("HSPE")) DestroyImmediate(m);
            go.name = Child;
            go.SetActive(true);
            go.transform.SetParent(null, false);
            DestroyImmediate(off);
            go.transform.position = Vector3.zero;
            go.transform.rotation = rot;
            go.transform.localScale = size;
            Renderer[] a = from.GetComponentsInChildren<Renderer>(true), b = go.GetComponentsInChildren<Renderer>(true);
            for (int i = 0; i < a.Length && i < b.Length; i++)
            {
                Vector3[] was;
                bool shown;
                if (Original(a[i].transform, out was, out shown)) b[i].enabled = shown; // la pieza puede estar oculta
                b[i].lightmapIndex = a[i].lightmapIndex;
                b[i].lightmapScaleOffset = a[i].lightmapScaleOffset;
            }
            Bounds box;
            Vector3 foot = PartBounds(go, out box) ? new Vector3(box.center.x, box.min.y, box.center.z) : Vector3.zero;
            go.transform.SetParent(f.objectItem.transform, false);
            go.transform.localPosition = -foot;
            go.transform.localRotation = rot;
            go.transform.localScale = size;
            return go.transform;
        }
    }

    // ---------------------------------------------------------------- escenas en archivo

    static readonly Dictionary<ObjectCtrlInfo, string> cards = new Dictionary<ObjectCtrlInfo, string>();

    static Vector3 HipCenter(OCIChar c)
    {
        return (Bone(c, "cf_j_thigh00_L").position + Bone(c, "cf_j_thigh00_R").position) * 0.5f;
    }

    static float LowAnkle(OCIChar c)
    {
        return Mathf.Min(Bone(c, "cf_j_leg03_L").position.y, Bone(c, "cf_j_leg03_R").position.y);
    }

    static object Dump(Args a)
    {
        List<object> l = new List<object>();
        foreach (KeyValuePair<int, ObjectCtrlInfo> kv in Objects())
        {
            ObjectCtrlInfo o = kv.Value;
            Obj d = Describe(kv.Key, o);
            Transform t = o.guideObject.transformTarget;
            d["world_position"] = t.position;
            d["world_rotation"] = t.eulerAngles;
            OCIItem item = o as OCIItem;
            OCILight light = o as OCILight;
            OCIChar c = o as OCIChar;
            OCIChar holder = o.parentInfo as OCIChar;
            int point;
            Info.AccessoryPointInfo pi;
            if (holder != null && o.treeNodeObject.parent != null && holder.dicAccessoryPoint.TryGetValue(o.treeNodeObject.parent, out point)
                && Singleton<Info>.Instance.dicAccessoryPointInfo.TryGetValue(point, out pi)) d["point"] = pi.key;
            if (item != null)
            {
                d["item"] = new object[] { item.itemInfo.group, item.itemInfo.category, item.itemInfo.no };
                List<object> colors = new List<object>();
                for (int i = 0; i < 3 && i < item.itemInfo.color.Length; i++)
                {
                    Color q = item.itemInfo.color[i];
                    colors.Add(new Vector3(q.r, q.g, q.b));
                }
                d["colors"] = colors;
            }
            if (light != null)
            {
                d["light_no"] = light.lightInfo.no;
                d["shadow"] = light.lightInfo.shadow;
            }
            if (c != null) DumpChar(c, d);
            if (c != null || item != null) Pe.Dump(o, d);
            l.Add(d);
        }
        List<object> links = new List<object>();
        ContactReport(); // descarta los que ya no valen
        foreach (Contact k in contacts)
        {
            Obj d = new Obj();
            d["id"] = k.Char.objectInfo.dicKey;
            d["limb"] = k.Limb;
            Transform anchor = k.Anchor;
            if (k.Target != null) d["target_id"] = k.Target.objectInfo.dicKey;
            else anchor = k.Char.guideObject.transformTarget; // un punto fijo viaja con el propio personaje
            if (k.Target is OCIChar) d["bone"] = anchor.name;
            d["wrist"] = anchor.InverseTransformPoint(k.WorldWrist);
            d["rotation"] = (Quaternion.Inverse(anchor.rotation) * k.WorldRot).eulerAngles;
            links.Add(d);
        }
        Obj r = new Obj();
        r["objects"] = l;
        r["contacts"] = links;
        r["map"] = St.sceneInfo.map;
        r["map_position"] = St.sceneInfo.caMap.pos;
        r["map_rotation"] = St.sceneInfo.caMap.rot;
        r["map_edits"] = MapEdits();
        r["map_copies"] = Copies.List();
        r["camera"] = CameraState();
        return r;
    }

    static void DumpChar(OCIChar c, Obj d)
    {
        string card;
        if (cards.TryGetValue(c, out card)) d["card"] = card;
        d["card_name"] = c.oiCharInfo.charFile.charaFileName ?? "";
        OICharInfo info = c.oiCharInfo;
        d["clothes"] = Clothes(c);
        d["anime"] = new object[] { info.animeInfo.group, info.animeInfo.category, info.animeInfo.no };
        d["anime_time"] = c.charAnimeCtrl.animator.GetCurrentAnimatorStateInfo(0).normalizedTime;
        if (info.enableFK || info.enableIK)
        {
            // Postura realmente visible, venga de FK, IK o animacion: sirve para cuerpos de otra talla.
            Obj fk = new Obj();
            foreach (KeyValuePair<string, OCIChar.BoneInfo> kv in FkBones(c))
            {
                OIBoneInfo.BoneGroup g = kv.Value.boneGroup;
                bool finger = g == OIBoneInfo.BoneGroup.LeftHand || g == OIBoneInfo.BoneGroup.RightHand;
                if (finger ? !(info.enableFK && info.activeFK[Array.IndexOf(FKCtrl.parts, g)])
                    : ((int)g & BodyGroups) == 0 && g != OIBoneInfo.BoneGroup.Neck) continue;
                fk[kv.Key] = kv.Value.guideObject.transformTarget.localEulerAngles;
            }
            d["fk"] = fk;
            // Valores exactos de los controles: solo valen para un cuerpo de la misma talla.
            Obj raw = new Obj(), ik = new Obj();
            foreach (KeyValuePair<string, OCIChar.BoneInfo> kv in FkBones(c))
                if (fk.ContainsKey(kv.Key)) raw[kv.Key] = kv.Value.boneInfo.changeAmount.rot;
            foreach (OCIChar.IKInfo i in c.listIKTarget)
                ik[i.boneObject.name] = new object[] { i.targetInfo.changeAmount.pos, i.targetInfo.changeAmount.rot };
            d["raw_fk"] = raw;
            d["raw_ik"] = ik;
            string on = "";
            foreach (bool b in info.activeIK) on += b ? "1" : "0";
            d["active_ik"] = info.enableIK ? on : "";
            d["size"] = Sizes(c);
            Transform root = c.guideObject.transformTarget;
            Vector3 hip = HipCenter(c), knee = Bone(c, "cf_j_leg01_L").position;
            d["hip"] = root.InverseTransformPoint(hip);
            d["ankle"] = (LowAnkle(c) - root.position.y) / root.lossyScale.y;
            d["upright"] = hip.y - knee.y > 0.7f * Vector3.Distance(hip, knee);
        }
        d["eyes_look"] = c.charFileStatus.eyesLookPtn;
        d["eyes_target"] = c.lookAtInfo.targetInfo.changeAmount.pos;
        Obj face = new Obj();
        ChaFileStatus f = c.charFileStatus;
        face["eyebrows"] = f.eyebrowPtn;
        face["eyes"] = f.eyesPtn;
        face["mouth"] = f.mouthPtn;
        face["eyes_open"] = f.eyesOpenMax;
        face["mouth_open"] = info.mouthOpen;
        face["blush"] = f.hohoAkaRate;
        face["tears"] = (int)f.tearsLv;
        face["blink"] = f.eyesBlink;
        d["face"] = face;
        d["mix"] = Pe.Mixes(c);
        d["hands"] = new object[] { info.handPtn[0], info.handPtn[1] };
    }

    // Aplica una postura guardada: primero como FK puro y, ya visible, la convierte a FK+IK.
    static List<object> Sizes(OCIChar c)
    {
        string[] b = { "cf_j_arm00_L", "cf_j_forearm01_L", "cf_j_hand_L", "cf_j_thigh00_L", "cf_j_leg01_L", "cf_j_leg03_L" };
        List<object> l = new List<object>();
        for (int i = 0; i < b.Length - 1; i++)
            if (i != 2) l.Add(Vector3.Distance(Bone(c, b[i]).position, Bone(c, b[i + 1]).position) / c.guideObject.transformTarget.lossyScale.y);
        return l;
    }

    static bool SameSize(OCIChar c, string saved)
    {
        string[] s = saved.Split(',');
        List<object> now = Sizes(c);
        for (int i = 0; i < now.Count; i++) if (Mathf.Abs((float)now[i] - Num(s[i])) > 0.001f) return false;
        return true;
    }

    static object PoseState(Args a)
    {
        OCIChar c = GetChar(a);
        Vector3 anime = Vec(Str(a, "anime"));
        List<string[]> targets = null;
        Dictionary<string, OCIChar.BoneInfo> map = FkBones(c);
        if (a.ContainsKey("targets")) targets = ParseTargets(a["targets"], null);
        // Los hombres no tienen todos los huesos de los pies: se omite lo que falte.
        if (targets != null) targets.RemoveAll(delegate(string[] t) { return !map.ContainsKey(t[0]); });
        Unhook(c);
        DropContact(c, 0);
        c.LoadAnime((int)anime.x, (int)anime.y, (int)anime.z, Num(Str(a, "anime_time")) % 1f);
        if (c.oiCharInfo.enableIK) c.ActiveKinematicMode(OICharInfo.KinematicMode.IK, false, true);
        if (c.oiCharInfo.enableFK) c.ActiveKinematicMode(OICharInfo.KinematicMode.FK, false, true);
        int eyes = Int(a, "eyes_look");
        if (c.charFileStatus.eyesLookPtn != eyes) c.ChangeLookEyesPtn(eyes, false);
        c.lookAtInfo.targetInfo.changeAmount.pos = Vec(Str(a, "eyes_target"));
        if (targets == null)
        {
            c.animeSpeed = 1f;
            return "ok";
        }
        c.animeSpeed = 0f;
        for (int i = 0; i < FKCtrl.parts.Length; i++) c.oiCharInfo.activeFK[i] = false;
        foreach (string[] t in targets)
        {
            OCIChar.BoneInfo b = map[t[0]];
            b.boneInfo.changeAmount.rot = Vec(t[1]);
            OIBoneInfo.BoneGroup g = ((int)b.boneGroup & BodyGroups) != 0 ? OIBoneInfo.BoneGroup.Body : b.boneGroup;
            c.oiCharInfo.activeFK[Array.IndexOf(FKCtrl.parts, g)] = true;
        }
        c.ActiveKinematicMode(OICharInfo.KinematicMode.FK, true, true);
        Vector3 hip = Vec(Str(a, "hip"));
        float ankle = Num(Str(a, "ankle"));
        bool upright = Flag(a, "upright");
        Work after = delegate
        {
            Transform root = c.guideObject.transformTarget;
            Vector3 shift = root.TransformPoint(hip) - HipCenter(c);
            // De pie mandan los pies; sentado o agachado, la cadera.
            if (upright) shift.y = root.position.y + ankle * root.lossyScale.y - LowAnkle(c);
            if (a.ContainsKey("raw_fk") && SameSize(c, Str(a, "size")))
            {
                string active = a.ContainsKey("active_ik") ? a["active_ik"] : "";
                if (active != "") EnableBoth(c);
                foreach (string[] t in ParseTargets(a["raw_fk"], null))
                    if (map.ContainsKey(t[0])) map[t[0]].boneInfo.changeAmount.rot = Vec(t[1]);
                if (active == "") return "ok";
                foreach (string[] t in ParseTargets(a["raw_ik"], null))
                {
                    ChangeAmount ca = Ik(c, t[0]).targetInfo.changeAmount;
                    ca.pos = Vec(t[1]);
                    ca.rot = Vec(t[2]);
                }
                for (int i = 0; i < active.Length; i++) SetIkGroup(c, i, active[i] == '1');
                return "ok";
            }
            // Se leen antes: EnableBoth deja los huesos un momento en su postura neutra.
            List<Vector3> pos = new List<Vector3>();
            List<Quaternion> rot = new List<Quaternion>();
            foreach (OCIChar.IKInfo i in c.listIKTarget)
            {
                pos.Add(i.boneObject.position + shift);
                rot.Add(i.boneObject.rotation);
            }
            EnableBoth(c);
            for (int n = 0; n < pos.Count; n++)
            {
                OCIChar.IKInfo i = c.listIKTarget[n];
                SetWorldPos(i.guideObject, i.targetInfo.changeAmount, pos[n]);
                if (i.guideObject.enableRot) SetWorldRot(i.guideObject, i.targetInfo.changeAmount, rot[n]);
            }
            return "ok";
        };
        return after;
    }

    static object AddContact(Args a)
    {
        Contact k = new Contact();
        k.Char = GetChar(a);
        k.Limb = Str(a, "limb");
        k.Group = (int)Ik(k.Char, EndBone(k.Limb)).boneGroup;
        k.Anchor = k.Char.guideObject.transformTarget;
        if (a.ContainsKey("target_id"))
        {
            if (!St.dicObjectCtrl.TryGetValue(Int(a, "target_id"), out k.Target)) throw new ArgumentException("no existe target_id");
            k.Anchor = k.Target is OCIChar ? Bone((OCIChar)k.Target, Str(a, "bone")) : k.Target.guideObject.transformTarget;
        }
        else k.Target = k.Char;
        k.Wrist = Vec(Str(a, "wrist"));
        k.Rot = Quaternion.Euler(Vec(Str(a, "rotation")));
        DropContact(k.Char, k.Group);
        contacts.Add(k);
        return "ok";
    }

    static object ItemColors(Args a)
    {
        OCIItem item = GetObj(a) as OCIItem;
        if (item == null) throw new ArgumentException("no es un item");
        string[] c = Str(a, "colors").Split(';');
        for (int i = 0; i < c.Length && i < item.useColor.Length; i++)
        {
            Vector3 v = Vec(c[i]);
            if (item.useColor[i]) item.SetColor(new Color(v.x, v.y, v.z, item.itemInfo.color[i].a), i);
        }
        return "ok";
    }

    object SaveStudioScene()
    {
        string dir = Path.Combine(root, "UserData/studio/scene");
        HashSet<string> before = new HashSet<string>(Directory.GetFiles(dir, "*.png"));
        St.SaveScene();
        foreach (string f in Directory.GetFiles(dir, "*.png")) if (!before.Contains(f)) return Path.GetFullPath(f);
        throw new ArgumentException("CharaStudio no creo el archivo de escena");
    }

    // Imagen final: se dibuja al doble y se reduce en la GPU. Con "transparent" devuelve "color,opacidad".
    // El canal alfa del juego no sirve (materiales y efectos escriben cualquier cosa en el), asi que la opacidad
    // sale de comparar la misma toma, sin efectos, sobre negro y sobre blanco.
    static object Render(Args a)
    {
        int w = Mathf.Clamp(Int(a, "width"), 64, 2048), h = Mathf.Clamp(Int(a, "height"), 64, 2048);
        bool mask = Flag(a, "transparent");
        List<OCIChar> blinking = new List<OCIChar>(); // sin parpadeo, para no pillar los ojos a medio cerrar
        foreach (KeyValuePair<int, ObjectCtrlInfo> kv in St.dicObjectCtrl)
        {
            OCIChar c = kv.Value as OCIChar;
            if (c == null || !c.charFileStatus.eyesBlink) continue;
            c.ChangeBlink(false);
            blinking.Add(c);
        }
        Work after = delegate
        {
            Camera cam = St.cameraCtrl.mainCmaera;
            RenderTexture oldTarget = cam.targetTexture, oldActive = RenderTexture.active;
            int oldMask = cam.cullingMask;
            Color oldColor = cam.backgroundColor;
            CameraClearFlags oldFlags = cam.clearFlags;
            Texture2D tex = new Texture2D(w, h, TextureFormat.RGB24, false);
            try
            {
                cam.cullingMask = oldMask & ~LayerMask.GetMask("Studio/Col", "Studio/Select");
                if (mask)
                {
                    cam.clearFlags = CameraClearFlags.SolidColor;
                    cam.backgroundColor = Color.black;
                }
                Shoot(cam, tex);
                string color = Convert.ToBase64String(tex.EncodeToPNG());
                if (!mask) return color;

                ShootMask(cam, tex);
                return color + "," + Convert.ToBase64String(tex.EncodeToPNG());
            }
            finally
            {
                cam.targetTexture = oldTarget;
                cam.cullingMask = oldMask;
                cam.backgroundColor = oldColor;
                cam.clearFlags = oldFlags;
                foreach (OCIChar c in blinking) if (Alive(c)) c.ChangeBlink(true);
                RenderTexture.active = oldActive;
                Destroy(tex);
            }
        };
        return after;
    }

    // Deja en tex la opacidad: compara el mismo cuadro sobre negro y sobre blanco, sin efectos de imagen.
    static void ShootMask(Camera cam, Texture2D tex)
    {
        List<MonoBehaviour> effects = new List<MonoBehaviour>();
        foreach (MonoBehaviour m in cam.GetComponents<MonoBehaviour>())
            if (m != null && m.enabled && m.GetType().GetMethod("OnRenderImage",
                BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic) != null) effects.Add(m);
        try
        {
            foreach (MonoBehaviour m in effects) m.enabled = false;
            cam.backgroundColor = Color.black;
            Shoot(cam, tex);
            Color32[] o = tex.GetPixels32();
            cam.backgroundColor = Color.white;
            Shoot(cam, tex);
            Color32[] l = tex.GetPixels32();
            for (int i = 0; i < o.Length; i++)
            {
                byte v = (byte)(255 - Mathf.Clamp(l[i].g - o[i].g, 0, 255));
                o[i] = new Color32(v, v, v, 255);
            }
            tex.SetPixels32(o);
        }
        finally { foreach (MonoBehaviour m in effects) m.enabled = true; }
    }

    static void Shoot(Camera cam, Texture2D tex)
    {
        RenderTexture big = RenderTexture.GetTemporary(tex.width * 2, tex.height * 2, 24);
        RenderTexture small = RenderTexture.GetTemporary(tex.width, tex.height, 0);
        try
        {
            big.filterMode = FilterMode.Bilinear;
            cam.targetTexture = big;
            cam.Render();
            Graphics.Blit(big, small);
            RenderTexture.active = small;
            tex.ReadPixels(new Rect(0, 0, tex.width, tex.height), 0, 0);
            tex.Apply();
        }
        finally
        {
            cam.targetTexture = null;
            RenderTexture.active = null;
            RenderTexture.ReleaseTemporary(big);
            RenderTexture.ReleaseTemporary(small);
        }
    }

    // ---------------------------------------------------------------- Timeline

    // El plugin Timeline se usa por reflexion: sus pistas se leen y escriben con su propio XML.
    static class Tl
    {
        const BindingFlags All = BindingFlags.Instance | BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic;
        static Type type;

        static Type T
        {
            get
            {
                if (type == null)
                    foreach (Assembly a in AppDomain.CurrentDomain.GetAssemblies())
                        if (a.GetName().Name == "Timeline") type = a.GetType("Timeline.Timeline");
                if (type == null) throw new ArgumentException("falta el plugin Timeline");
                return type;
            }
        }

        static object Self { get { return T.GetField("_self", All).GetValue(null); } }

        static object Get(object o, string field) { return o.GetType().GetField(field, All).GetValue(o); }

        public static object Call(string name, params object[] args)
        {
            foreach (MethodInfo m in T.GetMethods(All))
            {
                ParameterInfo[] p = m.GetParameters();
                if (m.Name != name || p.Length != args.Length) continue;
                bool fits = true;
                for (int i = 0; i < p.Length; i++) if (args[i] != null && !p[i].ParameterType.IsInstanceOfType(args[i])) fits = false;
                if (fits) return m.Invoke(m.IsStatic ? null : Self, args);
            }
            throw new ArgumentException("esta version de Timeline no tiene " + name);
        }

        public static List<object> Tracks()
        {
            List<object> l = new List<object>();
            foreach (object o in (IEnumerable)Call("GetAllInterpolables", false)) l.Add(o);
            return l;
        }

        // El XML usa "objectId" (id de escena); Timeline espera la posicion en una lista.
        public static object Load(string xml)
        {
            XmlDocument doc = new XmlDocument();
            doc.LoadXml(xml);
            List<KeyValuePair<int, ObjectCtrlInfo>> objs = Objects();
            foreach (XmlNode n in doc.SelectNodes("//interpolable[@objectId]"))
            {
                int id = int.Parse(n.Attributes["objectId"].Value), at = -1;
                for (int i = 0; i < objs.Count; i++) if (objs[i].Key == id) at = i;
                if (at < 0) throw new ArgumentException("no existe el objeto " + id);
                XmlAttribute x = doc.CreateAttribute("objectIndex");
                x.Value = at.ToString();
                n.Attributes.Append(x);
            }
            XmlElement head = doc.DocumentElement;
            string[] fields = { "blockLength", "divisions" }; // la cuadricula de Timeline es del usuario
            foreach (string f in fields)
                head.SetAttribute(f, Convert.ToString(T.GetField("_" + f, All).GetValue(Self), CultureInfo.InvariantCulture));
            if (!head.HasAttribute("duration")) head.SetAttribute("duration", Duration.ToString("R", CultureInfo.InvariantCulture));
            head.SetAttribute("timeScale", Time.timeScale.ToString("R", CultureInfo.InvariantCulture));

            // Una pista del MCP sobre lo mismo se reemplaza; una del usuario no se toca.
            string backup = Export();
            XmlNodeList nodes = doc.SelectNodes("//interpolable");
            List<object> replaced = new List<object>();
            foreach (object o in Tracks())
                foreach (XmlNode n in nodes)
                {
                    if (!SameTarget(o, n)) continue;
                    if (!Mine(o)) throw new ArgumentException("ya tienes una pista propia en " + Name(o) + "; quitala o renombrala en Timeline para que el MCP la use");
                    replaced.Add(o);
                    break;
                }
            foreach (object o in replaced) Call("RemoveInterpolable", o);
            List<object> old = Tracks();
            Call("SceneLoad", head, objs);
            HookBodies();
            string error = null;
            int added = 0;
            foreach (object o in Tracks())
            {
                if (old.Contains(o)) continue;
                added++;
                // Timeline acepta huesos inexistentes y despues falla con ellos.
                if (((string)Get(o, "id")).StartsWith("guideObject") && !(Get(o, "parameter") is GuideObject)) error = "una pista apunta a un hueso que no existe";
            }
            if (error == null && added != nodes.Count) error = "Timeline acepto " + added + " de " + nodes.Count + " pistas";
            if (error != null)
            {
                foreach (object o in Tracks()) if (!old.Contains(o)) Call("RemoveInterpolable", o);
                Restore(backup, Now);
                throw new ArgumentException(error);
            }
            return Describe();
        }

        static bool Mine(object o)
        {
            string s = (string)Get(o, "alias");
            return s != null && s.StartsWith("mcp:");
        }

        static string Name(object o) { return (string)o.GetType().GetProperty("name", All).GetValue(o, null); }

        static string PathOf(object o)
        {
            object par = Get(o, "parameter");
            GuideObject g = par as GuideObject;
            ObjectCtrlInfo oci = (ObjectCtrlInfo)Get(o, "oci");
            if (oci != null && par != null && ((string)Get(o, "id")).StartsWith("bone")) // hueso de KKPE: (editor, transform)
            {
                FieldInfo f = par.GetType().GetField("value", All);
                Transform bone = f == null ? null : f.GetValue(par) as Transform;
                return bone == null ? null : PathFrom(oci.guideObject.transformTarget, bone);
            }
            if (oci != null && par != null && (string)Get(o, "id") == "lastBlendShape")
                return (string)par.GetType().BaseType.GetField("rendererPath", All).GetValue(par) + "|" + par.GetType().GetField("index", All).GetValue(par);
            if (oci != null && par != null && ((string)Get(o, "id")).StartsWith("dynamicBone")) return par.GetType().GetField("dynamicBoneRootPath", All).GetValue(par) as string;
            if (g == null || oci == null) return null;
            return g == oci.guideObject ? "" : PathFrom(oci.guideObject.transformTarget, g.transformTarget);
        }

        static bool SameTarget(object o, XmlNode n)
        {
            ObjectCtrlInfo oci = (ObjectCtrlInfo)Get(o, "oci");
            XmlAttribute id = n.Attributes["objectId"], path = n.Attributes["guideObjectPath"] ?? n.Attributes["parameter"];
            XmlAttribute mesh = n.Attributes["parameter1"];
            if ((string)Get(o, "id") != n.Attributes["id"].Value) return false;
            if ((oci == null) != (id == null) || oci != null && oci.objectInfo.dicKey != int.Parse(id.Value)) return false;
            if (mesh != null) return PathOf(o) == mesh.Value + "|" + n.Attributes["parameter2"].Value;
            return path == null || PathOf(o) == path.Value;
        }

        public static float Now { get { return Available ? (float)T.GetField("_playbackTime", All).GetValue(Self) : 0f; } }

        // Las pistas del MCP tal como estan ahora (con lo que el usuario les haya retocado), para poder deshacer.
        public static string Export()
        {
            if (!Available) return null;
            List<KeyValuePair<int, ObjectCtrlInfo>> objs = Objects();
            StringBuilder sb = new StringBuilder();
            using (StringWriter text = new StringWriter(sb, CultureInfo.InvariantCulture))
            {
                XmlTextWriter w = new XmlTextWriter(text);
                w.WriteStartElement("root");
                w.WriteAttributeString("duration", Duration.ToString("R", CultureInfo.InvariantCulture));
                foreach (object o in Tracks()) if (Mine(o)) Call("WriteInterpolable", o, w, objs);
                w.WriteEndElement();
            }
            XmlDocument doc = new XmlDocument();
            doc.LoadXml(sb.ToString());
            foreach (XmlElement n in doc.SelectNodes("//interpolable[@objectIndex]"))
            {
                int at = int.Parse(n.GetAttribute("objectIndex"));
                if (at < 0 || at >= objs.Count) continue;
                n.SetAttribute("objectId", objs[at].Key.ToString());
                n.RemoveAttribute("objectIndex");
            }
            return doc.OuterXml;
        }

        public static void Restore(string xml, float time)
        {
            if (xml == null || !Available || Export() == xml) return;
            foreach (object o in Tracks()) if (Mine(o)) Call("RemoveInterpolable", o);
            XmlDocument doc = new XmlDocument();
            doc.LoadXml(xml);
            foreach (XmlElement n in doc.SelectNodes("//interpolable[@objectId]"))
                if (!St.dicObjectCtrl.ContainsKey(int.Parse(n.GetAttribute("objectId")))) n.ParentNode.RemoveChild(n);
            float duration = Num(doc.DocumentElement.GetAttribute("duration"));
            if (doc.DocumentElement.HasChildNodes) Load(doc.OuterXml);
            T.GetField("_duration", All).SetValue(Self, duration);
            T.GetField("_playbackTime", All).SetValue(Self, time);
        }

        public static object Describe()
        {
            List<object> l = new List<object>();
            foreach (object o in Tracks())
            {
                Obj d = new Obj();
                object model = o;
                ObjectCtrlInfo oci = (ObjectCtrlInfo)Get(o, "oci");
                if (oci != null) d["object"] = oci.objectInfo.dicKey;
                d["type"] = Get(model, "id");
                d["name"] = o.GetType().GetProperty("name", All).GetValue(o, null);
                d["alias"] = Get(o, "alias");
                List<object> times = new List<object>();
                foreach (object k in ((IDictionary)Get(o, "keyframes")).Keys) times.Add(k);
                d["times"] = times;
                string path = PathOf(o);
                if (path != null) d["path"] = path;
                foreach (object k in ((IDictionary)Get(o, "keyframes")).Values)
                {
                    object v = Get(k, "value");
                    d["first"] = v is Quaternion ? Quat((Quaternion)v) : v;
                    break;
                }
                l.Add(d);
            }
            Obj r = new Obj();
            r["tracks"] = l;
            r["duration"] = Duration;
            r["time"] = T.GetField("_playbackTime", All).GetValue(Self);
            r["playing"] = T.GetField("_isPlaying", All).GetValue(Self);
            return r;
        }

        static bool Available
        {
            get
            {
                if (type == null && Array.Find(AppDomain.CurrentDomain.GetAssemblies(),
                    delegate(Assembly a) { return a.GetName().Name == "Timeline"; }) == null) return false;
                return Self != null;
            }
        }

        const string Marker = "mcp:torso";

        // Pista desactivada que se guarda con la escena: al reabrirla indica que el personaje necesita BodyFk.
        // Va en un dedo del pie porque ahi no choca con ninguna animacion.
        public static void Mark(OCIChar c, bool on)
        {
            if (!Available) return;
            object found = null;
            foreach (object o in Tracks()) if (Get(o, "oci") == c && (string)Get(o, "alias") == Marker) found = o;
            if (on == (found != null)) return;
            if (!on)
            {
                Call("RemoveInterpolable", found);
                return;
            }
            OCIChar.BoneInfo b = FkBones(c)["cf_j_toes_L"];
            Quaternion q = Quaternion.Euler(b.boneInfo.changeAmount.rot);
            Load(string.Format(CultureInfo.InvariantCulture, "<root><interpolable enabled=\"false\" owner=\"Timeline\" id=\"guideObjectRot\" "
                + "objectId=\"{0}\" guideObjectPath=\"{1}\" bgColorR=\"0.5\" bgColorG=\"0.5\" bgColorB=\"0.5\" alias=\"{2}\">"
                + "<keyframe time=\"0\" valueX=\"{3}\" valueY=\"{4}\" valueZ=\"{5}\" valueW=\"{6}\">"
                + "<curveKeyframe time=\"0\" value=\"0\" inTangent=\"0\" outTangent=\"0\" />"
                + "<curveKeyframe time=\"1\" value=\"1\" inTangent=\"0\" outTangent=\"0\" /></keyframe></interpolable></root>",
                c.objectInfo.dicKey, PathFrom(c.guideObject.transformTarget, b.guideObject.transformTarget), Marker, q.x, q.y, q.z, q.w));
        }

        // Las pistas del MCP en columna u hombros necesitan BodyFk, que no se guarda con la escena.
        public static void HookBodies()
        {
            Grade.Apply(false);
            if (!Available) return;
            foreach (object o in Tracks())
            {
                OCIChar c = Get(o, "oci") as OCIChar;
                string alias = (string)Get(o, "alias");
                if (c == null || alias == null || !alias.StartsWith("mcp:") || !c.oiCharInfo.enableFK || !c.oiCharInfo.enableIK) continue;
                bool hooked = false;
                foreach (BodyFk h in hooks) if (h.Char == c) hooked = true;
                if (hooked) continue;
                GuideObject g = Get(o, "parameter") as GuideObject;
                foreach (KeyValuePair<string, OCIChar.BoneInfo> kv in FkBones(c))
                    if (g != null && kv.Value.guideObject == g && ((int)kv.Value.boneGroup & BodyGroups) != 0) hooked = true;
                if (hooked) hooks.Add(new BodyFk(c));
            }
        }

        public static float Duration { get { return (float)T.GetField("_duration", All).GetValue(Self); } }

        public static void Seek(float time) { Call("Seek", time); Call("Interpolate", true); Call("Interpolate", false); }

        public static object SeekTo(float time)
        {
            Seek(time);
            Work after = delegate { return "ok"; };
            return after;
        }

        // Borra solo las pistas cuyo alias empieza asi; las del usuario no se tocan.
        public static object Clear(string alias, int id)
        {
            int n = 0;
            foreach (object o in Tracks())
            {
                string s = (string)Get(o, "alias");
                ObjectCtrlInfo oci = (ObjectCtrlInfo)Get(o, "oci");
                if (s == null || !s.StartsWith("mcp:") || !s.StartsWith(alias) || s == Marker) continue;
                if (id >= 0 && (oci == null || oci.objectInfo.dicKey != id)) continue;
                Call("RemoveInterpolable", o);
                n++;
            }
            return n;
        }
    }

    // ---------------------------------------------------------------- KKPE

    // Blend shapes y huesos del modo avanzado de KKPE, por reflexion. KKPE los reaplica en cada cuadro y los guarda con la escena.
    static class Pe
    {
        const BindingFlags All = BindingFlags.Instance | BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic;
        static Type type;

        static Component Controller(ObjectCtrlInfo c)
        {
            if (type == null)
                foreach (Assembly a in AppDomain.CurrentDomain.GetAssemblies())
                    if (a.GetName().Name == "KKPE") type = a.GetType("HSPE.PoseController");
            return type == null ? null : c.guideObject.transformTarget.GetComponent(type);
        }

        static Component Need(ObjectCtrlInfo c)
        {
            Component k = Controller(c);
            if (k == null) throw new ArgumentException(type == null ? "falta el plugin KKPE" : "KKPE no actua sobre ese objeto o aun no lo ha preparado; repite en un momento");
            return k;
        }

        // KKPE deja apagado su editor en los items hasta que se usa; encendido, se guarda asi con la escena.
        static Component Wake(ObjectCtrlInfo c)
        {
            Component k = Need(c);
            ((Behaviour)k).enabled = true;
            return k;
        }

        static object Get(object o, string field)
        {
            for (Type t = o.GetType(); t != null; t = t.BaseType)
            {
                FieldInfo f = t.GetField(field, All | BindingFlags.DeclaredOnly);
                if (f != null) return f.GetValue(o);
            }
            throw new ArgumentException("esta version de KKPE no tiene " + field);
        }

        static object Call(object o, string name, params object[] args)
        {
            foreach (MethodInfo m in o.GetType().GetMethods(All))
            {
                ParameterInfo[] p = m.GetParameters();
                if (m.Name != name || p.Length != args.Length) continue;
                bool fits = true;
                for (int i = 0; i < p.Length; i++) if (args[i] != null && !p[i].ParameterType.IsInstanceOfType(args[i])) fits = false;
                if (fits) return m.Invoke(o, args);
            }
            throw new ArgumentException("esta version de KKPE no tiene " + name);
        }

        // Mallas con blend shapes, por nombre. La ropa puede repetir nombres: gana la primera.
        static Dictionary<string, object> Meshes(Component k)
        {
            Dictionary<string, object> d = new Dictionary<string, object>();
            foreach (object r in ((IDictionary)Get(Get(k, "_blendShapesEditor"), "_blendRenderers")).Values)
            {
                SkinnedMeshRenderer s = (SkinnedMeshRenderer)Get(r, "_renderer");
                if (s != null && !d.ContainsKey(s.name)) d[s.name] = r;
            }
            return d;
        }

        static Obj Edited(object mesh)
        {
            Obj o = new Obj();
            foreach (DictionaryEntry e in (IDictionary)Get(mesh, "_dirtyBlends")) o[(string)e.Key] = Get(e.Value, "weight");
            return o;
        }

        public static object Shapes(ObjectCtrlInfo c)
        {
            Component k = Need(c);
            Obj res = new Obj();
            foreach (KeyValuePair<string, object> kv in Meshes(k))
            {
                SkinnedMeshRenderer s = (SkinnedMeshRenderer)Get(kv.Value, "_renderer");
                Obj now = new Obj(), d = new Obj();
                List<object> names = new List<object>();
                for (int i = 0; i < s.sharedMesh.blendShapeCount; i++)
                {
                    string n = s.sharedMesh.GetBlendShapeName(i);
                    names.Add(n);
                    if (s.GetBlendShapeWeight(i) != 0f) now[n] = s.GetBlendShapeWeight(i);
                }
                d["names"] = names;
                d["active"] = now;
                d["edited"] = Edited(kv.Value);
                d["path"] = PathFrom(c.guideObject.transformTarget, s.transform);
                res[kv.Key] = d;
            }
            return res;
        }

        static void SetShape(Component k, object mesh, string name, float weight, bool link)
        {
            List<string> names = (List<string>)Get(mesh, "_blendNames");
            int at = names.IndexOf(name);
            if (at < 0) throw new ArgumentException("no existe el blend shape " + name + " en " + ((SkinnedMeshRenderer)Get(mesh, "_renderer")).name);
            Call(mesh, "SetBlendShapeWeight", name, weight);
            // Pestanas, dientes y lengua acompanan a la cara, como en la ventana de KKPE.
            if (link && (bool)Get(Get(k, "_blendShapesEditor"), "_linkEyesComponents")) Call(mesh, "ApplyLink", weight, at, false);
        }

        // values: malla|nombre|peso;...  reset quita antes todos los cambios de la malla indicada, o de todas con "*".
        public static object SetShapes(Args a)
        {
            ObjectCtrlInfo c = GetObj(a);
            Component k = Wake(c);
            Dictionary<string, object> meshes = Meshes(k);
            List<string[]> values = new List<string[]>();
            if (a.ContainsKey("values"))
                foreach (string s in a["values"].Split(';'))
                {
                    string[] v = s.Split('|');
                    if (v.Length != 3) throw new ArgumentException("valor de blend shape mal escrito: " + s);
                    if (!meshes.ContainsKey(v[0]) || !((List<string>)Get(meshes[v[0]], "_blendNames")).Contains(v[1]))
                    {
                        if (Flag(a, "skip")) continue; // otra cabeza, al repartir una escena de nuevo
                        throw new ArgumentException("no existe el blend shape " + v[1] + " en " + v[0]);
                    }
                    values.Add(v);
                }
            if (a.ContainsKey("reset"))
                foreach (KeyValuePair<string, object> kv in meshes)
                    if (a["reset"] == "*" || a["reset"] == kv.Key)
                        foreach (KeyValuePair<string, object> e in Edited(kv.Value)) Call(kv.Value, "NonDirty", e.Key);
            foreach (string[] v in values) SetShape(k, meshes[v[0]], v[1], Num(v[2]), !Flag(a, "exact"));
            Work after = delegate
            {
                Obj r = new Obj();
                foreach (KeyValuePair<string, object> kv in Meshes(k))
                {
                    Obj e = Edited(kv.Value);
                    if (e.Count > 0) r[kv.Key] = e;
                }
                return r;
            };
            return after;
        }

        // ------------------------------------------------ mezcla de patrones de la cara

        static readonly string[] Parts = { "eyebrows", "eyes", "mouth" };

        static FBSBase Ctrl(OCIChar c, string part)
        {
            ChaControl h = c.charInfo;
            if (part == "eyebrows") return h.eyebrowCtrl;
            if (part == "eyes") return h.eyesCtrl;
            return h.mouthCtrl;
        }

        static readonly FieldInfo nowFace = typeof(FBSBase).GetField("dictNowFace", All);

        static Dictionary<int, float> Live(FBSBase f) { return new Dictionary<int, float>((Dictionary<int, float>)nowFace.GetValue(f)); }

        // Mallas de KKPE que mueve esa parte de la cara, con los patrones de cada una.
        static List<KeyValuePair<FBSTargetInfo, object>> Targets(OCIChar c, string part)
        {
            List<KeyValuePair<FBSTargetInfo, object>> l = new List<KeyValuePair<FBSTargetInfo, object>>();
            Component k = Controller(c);
            if (k == null) return l;
            Dictionary<string, object> meshes = Meshes(k);
            foreach (FBSTargetInfo t in Ctrl(c, part).FBSTarget)
            {
                SkinnedMeshRenderer r = t.GetSkinnedMeshRenderer();
                foreach (KeyValuePair<string, object> kv in meshes)
                    if (r != null && (SkinnedMeshRenderer)Get(kv.Value, "_renderer") == r) l.Add(new KeyValuePair<FBSTargetInfo, object>(t, kv.Value));
            }
            return l;
        }

        static Mesh MeshOf(object m) { return ((SkinnedMeshRenderer)Get(m, "_renderer")).sharedMesh; }

        // Pesos de cada patron si lo fijado con KKPE es una mezcla nuestra; null si no hay nada fijo o son cambios sueltos.
        static Dictionary<int, float> Frozen(OCIChar c, string part)
        {
            foreach (KeyValuePair<FBSTargetInfo, object> t in Targets(c, part))
            {
                Obj e = Edited(t.Value);
                Mesh mesh = MeshOf(t.Value);
                Dictionary<string, int> opens = new Dictionary<string, int>(), closes = new Dictionary<string, int>();
                for (int i = 0; i < t.Key.PtnSet.Length; i++)
                {
                    string o = mesh.GetBlendShapeName(t.Key.PtnSet[i].Open), z = mesh.GetBlendShapeName(t.Key.PtnSet[i].Close);
                    if (o != z && !closes.ContainsKey(z)) closes[z] = i;
                    if (!opens.ContainsKey(o)) opens[o] = i;
                }
                Dictionary<int, float> mix = new Dictionary<int, float>();
                float total = 0f;
                foreach (KeyValuePair<string, object> kv in e)
                {
                    float w = (float)kv.Value / 100f;
                    if (!opens.ContainsKey(kv.Key) && !closes.ContainsKey(kv.Key)) continue;
                    total += w;
                    if (w > 0f && !closes.ContainsKey(kv.Key)) mix[opens[kv.Key]] = w;
                }
                if (Mathf.Abs(total - 1f) > 0.01f) continue;
                // La forma cerrada la comparten varios patrones: se reparte entre los que esten algo abiertos, o es del primero.
                foreach (KeyValuePair<string, int> z in closes)
                {
                    if (!e.ContainsKey(z.Key) || (float)e[z.Key] <= 0f) continue;
                    List<int> mine = new List<int>();
                    float open = 0f;
                    foreach (KeyValuePair<int, float> kv in mix)
                    {
                        FBSTargetInfo.CloseOpen p = t.Key.PtnSet[kv.Key];
                        if (p.Open != p.Close && mesh.GetBlendShapeName(p.Close) == z.Key) { mine.Add(kv.Key); open += kv.Value; }
                    }
                    if (mine.Count == 0) mix[z.Value] = (float)e[z.Key] / 100f;
                    else foreach (int i in mine) mix[i] += (float)e[z.Key] / 100f * mix[i] / open;
                }
                return mix;
            }
            return null;
        }

        static bool ClearPart(OCIChar c, string part)
        {
            bool any = false;
            foreach (KeyValuePair<FBSTargetInfo, object> t in Targets(c, part))
            {
                Obj e = Edited(t.Value);
                Mesh mesh = MeshOf(t.Value);
                foreach (FBSTargetInfo.CloseOpen p in t.Key.PtnSet)
                    foreach (int i in new int[] { p.Close, p.Open })
                        if (e.Remove(mesh.GetBlendShapeName(i))) { Call(t.Value, "NonDirty", mesh.GetBlendShapeName(i)); any = true; }
            }
            return any;
        }

        // Copia a KKPE los pesos que el juego esta aplicando ahora, para que la mezcla se guarde con la escena.
        static void Freeze(OCIChar c, string part)
        {
            Dictionary<int, float> mix = Live(Ctrl(c, part));
            foreach (KeyValuePair<FBSTargetInfo, object> t in Targets(c, part))
            {
                Mesh mesh = MeshOf(t.Value);
                SkinnedMeshRenderer r = (SkinnedMeshRenderer)Get(t.Value, "_renderer");
                Dictionary<string, float> now = new Dictionary<string, float>();
                foreach (KeyValuePair<int, float> kv in mix)
                    if (kv.Key < t.Key.PtnSet.Length)
                        foreach (int i in new int[] { t.Key.PtnSet[kv.Key].Close, t.Key.PtnSet[kv.Key].Open }) now[mesh.GetBlendShapeName(i)] = r.GetBlendShapeWeight(i);
                foreach (KeyValuePair<string, float> kv in now) Call(t.Value, "SetBlendShapeWeight", kv.Key, kv.Value);
            }
        }

        static void SetLive(OCIChar c, string part, Dictionary<int, float> mix)
        {
            int top = -1;
            foreach (KeyValuePair<int, float> kv in mix) if (top < 0 || kv.Value > mix[top]) top = kv.Key;
            if (part == "eyebrows") c.charInfo.ChangeEyebrowPtn(top, false);
            else if (part == "eyes") c.charInfo.ChangeEyesPtn(top, false);
            else c.charInfo.ChangeMouthPtn(top, false);
            if (mix.Count > 1) Ctrl(c, part).ChangeFace(mix, false);
        }

        // eyebrows, eyes, mouth: patron,peso;patron,peso... con pesos que suman 1. live: sin fijar, para que parpadee y hable.
        public static object Mix(Args a)
        {
            OCIChar c = GetChar(a);
            bool live = Flag(a, "live");
            if (!live) Need(c);
            List<string> parts = new List<string>();
            foreach (string part in Parts)
            {
                if (!a.ContainsKey(part)) continue;
                Dictionary<int, float> mix = new Dictionary<int, float>();
                foreach (string s in a[part].Split(';'))
                {
                    string[] v = s.Split(',');
                    int n = int.Parse(v[0]);
                    if (n < 0 || n >= Ctrl(c, part).GetMaxPtn()) throw new ArgumentException("esta cabeza no tiene el patron " + n + " de " + part);
                    mix[n] = Num(v[1]);
                }
                ClearPart(c, part);
                SetLive(c, part, mix);
                if (mix.Count > 1) parts.Add(part);
            }
            Work after = delegate
            {
                if (!live) foreach (string part in parts) Freeze(c, part);
                return Mixes(c);
            };
            return after;
        }

        // Suelta lo fijado con una mezcla para poder animarla. Devuelve las partes que siguen fijas por cambios hechos a mano.
        public static object Thaw(OCIChar c)
        {
            List<object> stuck = new List<object>();
            foreach (string part in Parts)
            {
                Dictionary<int, float> mix = Frozen(c, part);
                if (mix != null) { ClearPart(c, part); SetLive(c, part, mix); }
                else foreach (KeyValuePair<FBSTargetInfo, object> t in Targets(c, part))
                {
                    Obj e = Edited(t.Value);
                    Mesh mesh = MeshOf(t.Value);
                    bool hit = false;
                    foreach (FBSTargetInfo.CloseOpen p in t.Key.PtnSet) hit |= e.ContainsKey(mesh.GetBlendShapeName(p.Close)) || e.ContainsKey(mesh.GetBlendShapeName(p.Open));
                    if (hit) { stuck.Add(part); break; }
                }
            }
            Work after = delegate { return stuck; };
            return after;
        }

        public static Obj Mixes(OCIChar c)
        {
            Obj r = new Obj();
            foreach (string part in Parts)
            {
                Dictionary<int, float> mix = Frozen(c, part);
                bool frozen = mix != null;
                if (!frozen) mix = Live(Ctrl(c, part));
                if (mix.Count < 2) continue;
                Obj d = new Obj(), w = new Obj();
                foreach (KeyValuePair<int, float> kv in mix) w[kv.Key.ToString()] = kv.Value;
                d["weights"] = w;
                d["frozen"] = frozen;
                r[part] = d;
            }
            return r;
        }

        // Cambiar el patron quita su mezcla; cambiar solo la apertura la conserva. Devuelve lo que hay que volver a fijar.
        public static List<string> Release(OCIChar c, Args a)
        {
            List<string> again = new List<string>();
            foreach (string part in Parts)
            {
                if (a.ContainsKey(part)) { ClearPart(c, part); continue; }
                if (!(part == "eyes" && a.ContainsKey("eyes_open") || part == "mouth" && a.ContainsKey("mouth_open"))) continue;
                Dictionary<int, float> mix = Frozen(c, part);
                if (mix == null) continue;
                ClearPart(c, part);
                SetLive(c, part, mix);
                again.Add(part);
            }
            return again;
        }

        public static void FreezeAll(OCIChar c, List<string> parts) { foreach (string p in parts) Freeze(c, p); }

        // El juego no guarda la mezcla en el estado del personaje, asi que deshacer la repone aparte.
        public static Action SaveLive(OCIChar c)
        {
            List<Dictionary<int, float>> was = new List<Dictionary<int, float>>();
            foreach (string part in Parts) was.Add(Live(Ctrl(c, part)));
            return delegate
            {
                for (int i = 0; i < Parts.Length; i++)
                {
                    Dictionary<int, float> now = Live(Ctrl(c, Parts[i]));
                    bool same = now.Count == was[i].Count;
                    foreach (KeyValuePair<int, float> kv in was[i]) same &= now.ContainsKey(kv.Key) && now[kv.Key] == kv.Value;
                    if (!same) Ctrl(c, Parts[i]).ChangeFace(new Dictionary<int, float>(was[i]), false);
                }
            };
        }

        // ------------------------------------------------ huesos

        static IDictionary Dirty(Component k) { return (IDictionary)Get(Get(k, "_bonesEditor"), "_dirtyBones"); }

        // null si KKPE no guarda ese dato. (El compilador de ScriptLoader falla con una version generica.)
        static object Value(object data, string field)
        {
            object e = Get(data, field);
            if (!(bool)e.GetType().GetProperty("hasValue", All).GetValue(e, null)) return null;
            return e.GetType().GetProperty("value", All).GetValue(e, null);
        }

        // Como estaba el hueso antes de tocarlo con KKPE.
        static void Original(Component k, Transform t, out Vector3 pos, out Quaternion rot, out Vector3 scale)
        {
            pos = t.localPosition; rot = t.localRotation; scale = t.localScale;
            IDictionary dirty = Dirty(k);
            if (!dirty.Contains(t.gameObject)) return;
            object d = dirty[t.gameObject];
            object p = Value(d, "originalPosition"), r = Value(d, "originalRotation"), s = Value(d, "originalScale");
            if (p != null) pos = (Vector3)p;
            if (r != null) rot = (Quaternion)r;
            if (s != null) scale = (Vector3)s;
        }

        static Transform Find(ObjectCtrlInfo c, string name)
        {
            Transform root = c.guideObject.transformTarget, t = name.IndexOf('/') >= 0 ? root.Find(name) : null;
            if (t != null || name.IndexOf('/') >= 0) return t;
            foreach (Transform x in root.GetComponentsInChildren<Transform>(true)) if (x.name == name) return x;
            return null;
        }

        // En un item no hay cabeza: todo se mide desde su raiz.
        static Transform Head(ObjectCtrlInfo c) { return c is OCIChar ? Bone((OCIChar)c, "cf_j_head") : c.guideObject.transformTarget; }

        // Ejes en que se expresan los cambios: los de la cabeza en la cara, los del padre en el resto.
        static Quaternion Axes(ObjectCtrlInfo c, Transform t) { return t.IsChildOf(Head(c)) ? Head(c).rotation : t.parent.rotation; }

        public static object Bones(Args a)
        {
            ObjectCtrlInfo c = GetObj(a);
            Component k = Need(c);
            string query = a.ContainsKey("query") ? a["query"].ToLowerInvariant() : "";
            Transform root = !a.ContainsKey("under") ? Head(c) : a["under"] == "*" ? c.guideObject.transformTarget : Find(c, a["under"]);
            if (root == null) throw new ArgumentException("no existe el hueso " + a["under"]);
            List<object> l = new List<object>();
            foreach (Transform t in root.GetComponentsInChildren<Transform>(true))
            {
                if (t.name.ToLowerInvariant().IndexOf(query) < 0) continue;
                Obj d = new Obj();
                d["name"] = t.name;
                d["parent"] = t.parent.name;
                d["path"] = t == c.guideObject.transformTarget ? "" : PathFrom(c.guideObject.transformTarget, t);
                Vector3 at = Quaternion.Inverse(Head(c).rotation) * (t.position - Head(c).position);
                d["at"] = at * 1000f;
                l.Add(d);
            }
            Obj r = new Obj();
            r["bones"] = l;
            r["edited"] = Edits(c);
            return r;
        }

        // Cambios respecto al original, en los ejes locales del hueso: valen para otra cara.
        public static Obj Edits(ObjectCtrlInfo c)
        {
            Obj res = new Obj();
            Component k = Controller(c);
            if (k == null) return res;
            foreach (DictionaryEntry e in Dirty(k))
            {
                GameObject go = e.Key as GameObject;
                if (go == null) continue;
                Vector3 pos, scale; Quaternion rot;
                Original(k, go.transform, out pos, out rot, out scale);
                Obj d = new Obj();
                object p = Value(e.Value, "position"), q = Value(e.Value, "rotation"), v = Value(e.Value, "scale");
                if (p != null) d["position"] = (Vector3)p - pos;
                if (q != null) d["rotation"] = (Quaternion.Inverse(rot) * (Quaternion)q).eulerAngles;
                if (v != null) d["scale"] = new Vector3(Ratio(((Vector3)v).x, scale.x), Ratio(((Vector3)v).y, scale.y), Ratio(((Vector3)v).z, scale.z));
                if (d.Count > 0) res[PathFrom(c.guideObject.transformTarget, go.transform)] = d;
            }
            return res;
        }

        static float Ratio(float a, float b) { return b == 0f ? 1f : a / b; }

        public static Obj ShapeEdits(ObjectCtrlInfo c)
        {
            Obj res = new Obj();
            Component k = Controller(c);
            if (k == null) return res;
            foreach (KeyValuePair<string, object> kv in Meshes(k))
            {
                Obj e = Edited(kv.Value);
                if (e.Count > 0) res[kv.Key] = e;
            }
            return res;
        }

        static void ResetBone(Component k, Transform t)
        {
            object ed = Get(k, "_bonesEditor");
            Call(ed, "ResetBonePos", t, null, false, 0);
            Call(ed, "ResetBoneRot", t, null, false, 0);
            Call(ed, "ResetBoneScale", t, null, false, 0);
        }

        // targets: hueso:mover:girar:escalar;... con "" en lo que no cambia. Sin raw, mm y grados en los ejes de Axes.
        // Siempre respecto al original, asi que repetir no acumula.
        public static object SetBones(Args a)
        {
            ObjectCtrlInfo c = GetObj(a);
            Component k = Wake(c);
            object ed = Get(k, "_bonesEditor");
            bool raw = Flag(a, "raw");
            List<KeyValuePair<Transform, string[]>> todo = new List<KeyValuePair<Transform, string[]>>();
            HashSet<Transform> posed = new HashSet<Transform>();
            if (c is OCIChar) foreach (KeyValuePair<string, OCIChar.BoneInfo> kv in FkBones((OCIChar)c)) posed.Add(kv.Value.guideObject.transformTarget);
            if (a.ContainsKey("targets"))
                foreach (string s in a["targets"].Split(';'))
                {
                    string[] p = s.Split(':');
                    if (p.Length != 4) throw new ArgumentException("cambio de hueso mal escrito: " + s);
                    Transform t = Find(c, p[0]);
                    if (t == null && raw) continue; // otro cuerpo u otra ropa
                    if (t == null) throw new ArgumentException("no existe el hueso " + p[0]);
                    if (!raw && p[2] != "" && posed.Contains(t)) throw new ArgumentException(p[0] + " es un hueso de la postura: giralo con set_fk");
                    todo.Add(new KeyValuePair<Transform, string[]>(t, p));
                }
            if (a.ContainsKey("reset"))
            {
                List<Transform> back = new List<Transform>();
                if (a["reset"] == "*") { foreach (object g in Dirty(k).Keys) if (g as GameObject != null) back.Add(((GameObject)g).transform); }
                else if (a["reset"] == "face") { foreach (object g in Dirty(k).Keys) if (g as GameObject != null && ((GameObject)g).transform.IsChildOf(Head(c))) back.Add(((GameObject)g).transform); }
                else foreach (string n in a["reset"].Split(','))
                {
                    Transform t = Find(c, n);
                    if (t == null) throw new ArgumentException("no existe el hueso " + n);
                    back.Add(t);
                }
                foreach (Transform t in back) ResetBone(k, t);
            }
            // Primero se calcula todo: mover un hueso cambiaria los ejes de sus hijos.
            List<Action> set = new List<Action>();
            foreach (KeyValuePair<Transform, string[]> kv in todo)
            {
                Transform t = kv.Key;
                Vector3 pos, scale; Quaternion rot;
                Original(k, t, out pos, out rot, out scale);
                Quaternion axes = Axes(c, t), parent = t.parent.rotation;
                if (kv.Value[1] != "")
                {
                    Vector3 v = Vec(kv.Value[1]);
                    Vector3 to = pos + (raw ? v : t.parent.InverseTransformVector(axes * v * 0.001f * c.guideObject.transformTarget.lossyScale.y));
                    set.Add(delegate { Call(ed, "SetBonePosition", t, to); });
                }
                if (kv.Value[2] != "")
                {
                    Quaternion q = Quaternion.Euler(Vec(kv.Value[2]));
                    Quaternion to = raw ? rot * q : Quaternion.Inverse(parent) * axes * q * Quaternion.Inverse(axes) * parent * rot;
                    set.Add(delegate { Call(ed, "SetBoneRotation", t, to); });
                }
                if (kv.Value[3] != "")
                {
                    Vector3 to = Vector3.Scale(scale, Vec(kv.Value[3]));
                    set.Add(delegate { Call(ed, "SetBoneScale", t, to); });
                }
            }
            foreach (Action s in set) s();
            Work after = delegate { return Edits(c); };
            return after;
        }

        // Valores locales absolutos, los que usan las pistas de Timeline.
        public static object Locals(Args a)
        {
            ObjectCtrlInfo c = GetObj(a);
            Obj r = new Obj();
            foreach (string n in Str(a, "bones").Split(','))
            {
                Transform t = Find(c, n);
                if (t == null) throw new ArgumentException("no existe el hueso " + n);
                Obj d = new Obj();
                d["path"] = PathFrom(c.guideObject.transformTarget, t);
                d["position"] = t.localPosition;
                d["rotation"] = Quat(t.localRotation);
                d["scale"] = t.localScale;
                r[n] = d;
            }
            return r;
        }

        public static Action Save(ObjectCtrlInfo c)
        {
            if (Controller(c) == null) return delegate { };
            Obj shapes = ShapeEdits(c), physics = PhysicsEdits(c), joints = Joints(c);
            Obj links = Links(c);
            string physicsBefore = Json(physics), jointsBefore = Json(joints), linksBefore = Json(links);
            bool awake = ((Behaviour)Controller(c)).enabled;
            Settle(c, true); // si aun quedaba un undo a medias, lo guardado tiene que ser lo definitivo
            Action settle = awake ? SaveParticles(c) : delegate { };
            string before = Json(shapes), bonesBefore = Json(Edits(c));
            List<KeyValuePair<GameObject, object[]>> bones = new List<KeyValuePair<GameObject, object[]>>();
            foreach (DictionaryEntry e in Dirty(Controller(c)))
            {
                object[] v = new object[] { Value(e.Value, "position"), Value(e.Value, "rotation"), Value(e.Value, "scale") };
                bones.Add(new KeyValuePair<GameObject, object[]>((GameObject)e.Key, v));
            }
            Action undo = delegate
            {
                Component k = Controller(c);
                if (k == null) return;
                if (Json(Joints(c)) != jointsBefore) foreach (KeyValuePair<string, object> kv in joints) Joint(k, kv.Key).SetValue(k, kv.Value, null);
                bool linked = Json(Links(c)) != linksBefore;
                if (linked)
                {
                    Unlink(c);
                    SetLinks(c, Flat(links), true, true);
                    settle();
                }
                if (Json(PhysicsEdits(c)) != physicsBefore)
                {
                    ResetPhysics(k, null);
                    foreach (KeyValuePair<string, object> kv in physics)
                        foreach (KeyValuePair<string, object> v in (Obj)kv.Value) SetPhysic(k, Dyns(k)[kv.Key], v.Key, v.Value);
                    settle();
                }
                if (Json(ShapeEdits(c)) != before)
                    foreach (KeyValuePair<string, object> kv in Meshes(k))
                    {
                        Obj was = shapes.ContainsKey(kv.Key) ? (Obj)shapes[kv.Key] : new Obj();
                        foreach (KeyValuePair<string, object> e in Edited(kv.Value)) if (!was.ContainsKey(e.Key)) Call(kv.Value, "NonDirty", e.Key);
                        foreach (KeyValuePair<string, object> e in was) Call(kv.Value, "SetBlendShapeWeight", e.Key, (float)e.Value);
                    }
                if (Json(Edits(c)) == bonesBefore) return;
                object ed = Get(k, "_bonesEditor");
                List<Transform> now = new List<Transform>();
                foreach (object g in Dirty(k).Keys) if (g as GameObject != null) now.Add(((GameObject)g).transform);
                foreach (Transform t in now) ResetBone(k, t);
                foreach (KeyValuePair<GameObject, object[]> kv in bones)
                {
                    if (kv.Key == null) continue;
                    if (kv.Value[0] != null) Call(ed, "SetBonePosition", kv.Key.transform, kv.Value[0]);
                    if (kv.Value[1] != null) Call(ed, "SetBoneRotation", kv.Key.transform, kv.Value[1]);
                    if (kv.Value[2] != null) Call(ed, "SetBoneScale", kv.Key.transform, kv.Value[2]);
                }
            };
            return delegate
            {
                undo();
                Component k = Controller(c);
                if (k != null && ((Behaviour)k).enabled != awake) ((Behaviour)k).enabled = awake;
                late[c] = new KeyValuePair<int, Action>(Time.frameCount + 7, settle);
            };
        }
    
        // ------------------------------------------------ fisica de pelo, ropa y accesorios

        // Nombre propio, nombre en KKPE, campo de DynamicBone.
        static readonly string[][] Props = {
            new string[] { "force", "Force", "m_Force" }, new string[] { "gravity", "Gravity", "m_Gravity" },
            new string[] { "damping", "Damping", "m_Damping" }, new string[] { "elasticity", "Elasticity", "m_Elasticity" },
            new string[] { "stiffness", "Stiffness", "m_Stiffness" }, new string[] { "inertia", "Inertia", "m_Inert" },
            new string[] { "radius", "Radius", "m_Radius" }, new string[] { "weight", "Weight", null }, new string[] { "enabled", "Enabled", null } };

        static object Read(DynamicBone d, string name)
        {
            if (name == "weight") return d.GetWeight();
            if (name == "enabled") return d.enabled;
            foreach (string[] p in Props) if (p[0] == name) return typeof(DynamicBone).GetField(p[2], All).GetValue(d);
            throw new ArgumentException("la fisica no tiene " + name);
        }

        // Que mueve esa fisica. La del propio cuerpo no se toca.
        static string KindOf(Component k, DynamicBone d)
        {
            if (d.GetComponentInParent<ChaCustomHairComponent>() != null) return "hair";
            string path = PathFrom(k.transform, d.transform);
            if (path.IndexOf("ct_hair") >= 0) return "hair";
            if (path.IndexOf("ct_clothes") >= 0 || path.IndexOf("ct_top") >= 0) return "clothes";
            if (path.IndexOf("ca_slot") >= 0) return "accessory";
            return k.GetComponentInChildren<ChaControl>() == null ? "item" : null;
        }

        static Dictionary<string, DynamicBone> Dyns(Component k)
        {
            Dictionary<string, DynamicBone> l = new Dictionary<string, DynamicBone>();
            if (!((Behaviour)k).enabled) Call(Get(k, "_dynamicBonesEditor"), "RefreshDynamicBoneList");
            foreach (object x in (IEnumerable)Get(Get(k, "_dynamicBonesEditor"), "_dynamicBones"))
            {
                DynamicBone d = x as DynamicBone;
                if (d != null && d.m_Root != null && KindOf(k, d) != null) l[PathFrom(k.transform, d.m_Root)] = d;
            }
            return l;
        }

        // El plugin Performancer congela los mechones quietos y no se entera de que cambian el radio, la rigidez o los colisionadores.
        static void Rouse(DynamicBone d)
        {
            foreach (Assembly a in AppDomain.CurrentDomain.GetAssemblies())
            {
                if (!a.GetName().Name.StartsWith("Performancer")) continue;
                Type hooks = a.GetType("Performancer.HookPatch+Hooks");
                FieldInfo f = hooks == null ? null : hooks.GetField("dicDynBonesToUpdate", All);
                IDictionary frames = f == null ? null : f.GetValue(null) as IDictionary;
                if (frames != null) frames[d] = 90;
            }
        }

        static void SetPhysic(Component k, DynamicBone d, string name, object v)
        {
            Rouse(d);
            object ed = Get(k, "_dynamicBonesEditor");
            foreach (string[] p in Props)
                if (p[0] == name)
                {
                    if (p[2] == null || v is Vector3) Call(ed, "SetDynamicBone" + p[1], d, v);
                    else
                    {
                        Action stay = Grab(d, false);
                        Call(ed, "SetDynamicBone" + p[1], d, v, true);
                        stay();
                    }
                    return;
                }
            throw new ArgumentException("la fisica no tiene " + name);
        }

        static void ResetPhysics(Component k, HashSet<string> only)
        {
            object ed = Get(k, "_dynamicBonesEditor");
            foreach (KeyValuePair<string, DynamicBone> kv in Dyns(k))
                if ((only == null || only.Contains(kv.Key)) && (bool)Call(ed, "IsDynamicBoneDirty", kv.Value))
                {
                    Rouse(kv.Value);
                    Action stay = Grab(kv.Value, false);
                    Call(ed, "SetDynamicBoneNotDirty", kv.Value);
                    Call(ed, "UpdateDynamicBone", kv.Value);
                    stay();
                }
        }

        static readonly string[] Tuning = { "m_Damping", "m_Elasticity", "m_Stiffness", "m_Inert", "m_Radius" };

        // KKPE rehace la cadena al cambiar un valor, y un mechon o una tira de falda puede caer al otro lado de un hombro o una pierna.
        // Devuelve como dejarla donde estaba; tuning: tambien con los parametros de entonces.
        static Action Grab(DynamicBone d, bool tuning)
        {
            FieldInfo list = typeof(DynamicBone).GetField("m_Particles", All);
            List<object[]> was = new List<object[]>();
            FieldInfo[] fields = null;
            foreach (object p in (IList)list.GetValue(d))
            {
                if (fields == null) fields = p.GetType().GetFields(All);
                object[] v = new object[fields.Length];
                for (int i = 0; i < v.Length; i++) v[i] = fields[i].GetValue(p);
                was.Add(v);
            }
            List<FieldInfo> own = new List<FieldInfo>();
            foreach (string n in new string[] { "m_LocalGravity", "m_ObjectMove", "m_ObjectPrevPosition", "m_BoneTotalLength", "m_ObjectScale" }) own.Add(typeof(DynamicBone).GetField(n, All));
            object[] whole = new object[own.Count];
            for (int i = 0; i < whole.Length; i++) whole[i] = own[i].GetValue(d);
            return delegate
            {
                if (d == null) return;
                IList now = (IList)list.GetValue(d);
                if (now.Count != was.Count) return;
                for (int k = 0; k < now.Count; k++)
                    for (int i = 0; i < fields.Length; i++)
                        if (tuning || Array.IndexOf(Tuning, fields[i].Name) < 0) fields[i].SetValue(now[k], was[k][i]);
                for (int i = 0; i < whole.Length; i++) own[i].SetValue(d, whole[i]);
            };
        }

        // Al deshacer, el cuerpo tarda unos cuadros en recolocarse y ese tiron sacude el pelo: se deja como estaba cuando ya esta quieto.
        static readonly Dictionary<ObjectCtrlInfo, KeyValuePair<int, Action>> late = new Dictionary<ObjectCtrlInfo, KeyValuePair<int, Action>>();

        static void Settle(ObjectCtrlInfo c, bool now)
        {
            KeyValuePair<int, Action> e;
            if (!late.TryGetValue(c, out e) || !now && Time.frameCount < e.Key) return;
            late.Remove(c);
            if (!Dead(c)) e.Value();
        }

        public static void SettleAll()
        {
            if (late.Count == 0) return;
            foreach (ObjectCtrlInfo c in new List<ObjectCtrlInfo>(late.Keys)) Settle(c, false);
        }

        static Action SaveParticles(ObjectCtrlInfo c)
        {
            List<Action> back = new List<Action>();
            foreach (KeyValuePair<string, DynamicBone> kv in Dyns(Controller(c))) back.Add(Grab(kv.Value, true));
            return delegate { foreach (Action a in back) a(); };
        }

        public static Obj PhysicsEdits(ObjectCtrlInfo c)
        {
            Obj res = new Obj();
            Component k = Controller(c);
            if (k == null) return res;
            IDictionary dirty = (IDictionary)Get(Get(k, "_dynamicBonesEditor"), "_dirtyDynamicBones");
            if (dirty.Count == 0) return res;
            foreach (KeyValuePair<string, DynamicBone> kv in Dyns(k))
            {
                if (!dirty.Contains(kv.Value)) continue;
                Obj d = new Obj();
                foreach (string[] p in Props) if (Value(dirty[kv.Value], "original" + (p[1] == "Inertia" ? "Inert" : p[1])) != null) d[p[0]] = Read(kv.Value, p[0]);
                if (d.Count > 0) res[kv.Key] = d;
            }
            return res;
        }

        public static object Physics(Args a)
        {
            ObjectCtrlInfo c = GetObj(a);
            Component k = Need(c);
            Obj edits = PhysicsEdits(c), res = new Obj();
            foreach (KeyValuePair<string, DynamicBone> kv in Dyns(k))
            {
                DynamicBone b = kv.Value;
                Obj d = new Obj();
                foreach (string[] p in Props) d[p[0]] = Read(b, p[0]);
                d["bone"] = b.m_Root.name;
                d["active"] = b.isActiveAndEnabled;
                int n = 0;
                float length = 0f;
                Transform t = b.m_Root;
                for (; t.childCount > 0; t = t.GetChild(0)) { n++; length += Vector3.Distance(t.position, t.GetChild(0).position); }
                d["links"] = n;
                d["length"] = length;
                d["kind"] = KindOf(k, b);
                d["tip"] = t.position;
                d["root"] = b.m_Root.position;
                d["colliders"] = b.m_Colliders == null ? 0 : b.m_Colliders.Count;
                if (edits.ContainsKey(kv.Key)) d["edited"] = edits[kv.Key];
                res[kv.Key] = d;
            }
            return res;
        }

        // targets: ruta|propiedad|valor;...  reset: rutas separadas por ; o "*".
        public static object SetPhysics(Args a)
        {
            ObjectCtrlInfo c = GetObj(a);
            Component k = Wake(c);
            Dictionary<string, DynamicBone> all = Dyns(k);
            if (a.ContainsKey("reset")) ResetPhysics(k, a["reset"] == "*" ? null : new HashSet<string>(a["reset"].Split(';')));
            if (a.ContainsKey("targets"))
                foreach (string s in a["targets"].Split(';'))
                {
                    string[] v = s.Split('|');
                    if (v.Length != 3) throw new ArgumentException("fisica mal escrita: " + s);
                    if (!all.ContainsKey(v[0]))
                    {
                        if (Flag(a, "skip")) continue; // otro peinado u otra ropa
                        throw new ArgumentException("no hay fisica en " + v[0]);
                    }
                    object x = v[1] == "force" || v[1] == "gravity" ? (object)Vec(v[2]) : v[1] == "enabled" ? (object)(v[2] == "1") : Num(v[2]);
                    SetPhysic(k, all[v[0]], v[1], x);
                }
            Work after = delegate { return PhysicsEdits(c); };
            return after;
        }

        // ------------------------------------------------ colisionadores

        static Dictionary<string, DynamicBoneCollider> Cols(Component k)
        {
            Dictionary<string, DynamicBoneCollider> l = new Dictionary<string, DynamicBoneCollider>();
            foreach (DynamicBoneCollider d in k.GetComponentsInChildren<DynamicBoneCollider>(true)) l[PathFrom(k.transform, d.transform)] = d;
            return l;
        }

        public static object Colliders(Args a)
        {
            Component k = Need(GetObj(a));
            Obj res = new Obj();
            Dictionary<string, DynamicBone> dyns = Dyns(k);
            foreach (KeyValuePair<string, DynamicBoneCollider> kv in Cols(k))
            {
                DynamicBoneCollider b = kv.Value;
                Obj d = new Obj();
                d["name"] = b.name;
                d["bone"] = b.transform.parent.name;
                d["center"] = b.m_Center;
                d["world"] = b.transform.TransformPoint(b.m_Center);
                d["axis"] = b.transform.TransformDirection(b.m_Direction == DynamicBoneCollider.Direction.X ? Vector3.right : b.m_Direction == DynamicBoneCollider.Direction.Y ? Vector3.up : Vector3.forward);
                d["scale"] = Mathf.Abs(b.transform.lossyScale.z);
                d["radius"] = b.m_Radius;
                d["height"] = b.m_Height;
                d["direction"] = b.m_Direction.ToString();
                d["inside"] = b.m_Bound == DynamicBoneCollider.Bound.Inside;
                d["active"] = b.isActiveAndEnabled;
                int hair = 0, other = 0;
                foreach (KeyValuePair<string, DynamicBone> s in dyns)
                    if (s.Value.m_Colliders != null && s.Value.m_Colliders.Contains(b)) { if (KindOf(k, s.Value) == "hair") hair++; else other++; }
                d["hair"] = hair;
                d["other"] = other;
                res[kv.Key] = d;
            }
            return res;
        }

        // KKPE guarda en cada colisionador con que mechones choca, tambien los de otros personajes.
        // mechon -> ["id|colisionador", ...], solo los que no vienen de fabrica.
        public static Obj Links(ObjectCtrlInfo c)
        {
            Obj res = new Obj();
            Component k = Controller(c);
            if (k == null) return res;
            Dictionary<string, DynamicBone> dyns = Dyns(k);
            foreach (KeyValuePair<int, ObjectCtrlInfo> kv in St.dicObjectCtrl)
            {
                Component owner = kv.Value is OCIChar || kv.Value == c ? Controller(kv.Value) : null;
                if (owner == null) continue;
                foreach (DictionaryEntry e in (IDictionary)Get(Get(owner, "_collidersEditor"), "_dirtyColliders"))
                {
                    DynamicBoneCollider b = e.Key as DynamicBoneCollider;
                    IDictionary by = b == null ? null : (IDictionary)Get(e.Value, "allDynamicBones");
                    if (by == null || !by.Contains(k)) continue;
                    IDictionary mine = (IDictionary)by[k];
                    foreach (KeyValuePair<string, DynamicBone> d in dyns)
                    {
                        if (!mine.Contains(d.Value) || !d.Value.m_Colliders.Contains(b)) continue;
                        if (!res.ContainsKey(d.Key)) res[d.Key] = new List<object>();
                        ((List<object>)res[d.Key]).Add(kv.Key + "|" + PathFrom(owner.transform, b.transform));
                    }
                }
            }
            return res;
        }

        static void Link(Component k, DynamicBone d, Component owner, DynamicBoneCollider b, bool on)
        {
            object ed = Get(owner, "_collidersEditor");
            Rouse(d);
            if (on)
            {
                if (d.m_Colliders == null) d.m_Colliders = new List<DynamicBoneCollider>();
                if (!d.m_Colliders.Contains(b)) Call(ed, "SetIgnoreDynamicBone", b, k, d, false);
                return;
            }
            IDictionary dirty = (IDictionary)Get(ed, "_dirtyColliders");
            if (!dirty.Contains(b)) return;
            IDictionary by = (IDictionary)Get(dirty[b], "allDynamicBones");
            if (!by.Contains(k) || !((IDictionary)by[k]).Contains(d)) return;
            ((IDictionary)by[k]).Remove(d);
            d.m_Colliders.Remove(b);
            if (((IDictionary)by[k]).Count > 0) return;
            by.Remove(k);
            bool edited = false;
            foreach (string n in new string[] { "originalCenter", "originalDirection", "originalBound", "originalRadius", "originalHeight" }) edited |= Value(dirty[b], n) != null;
            if (by.Count == 0 && !edited) dirty.Remove(b);
        }

        // list: mechon>id|colisionador
        static void SetLinks(ObjectCtrlInfo c, IEnumerable<string> list, bool on, bool skip)
        {
            Component k = Controller(c);
            Dictionary<string, DynamicBone> dyns = Dyns(k);
            Dictionary<string, Component> owners = new Dictionary<string, Component>();
            Dictionary<string, Dictionary<string, DynamicBoneCollider>> cols = new Dictionary<string, Dictionary<string, DynamicBoneCollider>>();
            foreach (string s in list)
            {
                int cut = s.IndexOf('>'), bar = s.IndexOf('|', cut + 1);
                if (cut < 0 || bar < 0) throw new ArgumentException("choque mal escrito: " + s);
                string strand = s.Substring(0, cut), id = s.Substring(cut + 1, bar - cut - 1), path = s.Substring(bar + 1);
                if (!cols.ContainsKey(id))
                {
                    ObjectCtrlInfo o;
                    owners[id] = St.dicObjectCtrl.TryGetValue(int.Parse(id), out o) ? Controller(o) : null;
                    cols[id] = owners[id] == null ? new Dictionary<string, DynamicBoneCollider>() : Cols(owners[id]);
                }
                if (dyns.ContainsKey(strand) && cols[id].ContainsKey(path)) Link(k, dyns[strand], owners[id], cols[id][path], on);
                else if (!skip) throw new ArgumentException("no existe " + s);
            }
        }

        static List<string> Flat(Obj links)
        {
            List<string> l = new List<string>();
            foreach (KeyValuePair<string, object> kv in links) foreach (object x in (List<object>)kv.Value) l.Add(kv.Key + ">" + x);
            return l;
        }

        // on, off: mechon>id|colisionador;...  off = "*": todo lo anadido.
        public static object SetLinks(Args a)
        {
            ObjectCtrlInfo c = GetObj(a);
            Wake(c);
            if (a.ContainsKey("off"))
            {
                if (a["off"] == "*") Unlink(c);
                else SetLinks(c, a["off"].Split(';'), false, true);
            }
            if (a.ContainsKey("on")) SetLinks(c, a["on"].Split(';'), true, Flag(a, "skip"));
            if (Flag(a, "wake")) foreach (KeyValuePair<string, DynamicBone> kv in Dyns(Controller(c))) Rouse(kv.Value);
            if (a.ContainsKey("rest")) // sueltan lo que los tenga enganchados y vuelven a caer desde su forma
                foreach (string s in a["rest"].Split(';'))
                {
                    DynamicBone d;
                    if (!Dyns(Controller(c)).TryGetValue(s, out d) || !d.enabled) continue;
                    d.enabled = false;
                    d.enabled = true;
                    Rouse(d);
                }
            Work after = delegate { return Links(c); };
            return after;
        }

        static Dictionary<int, int> ages; // controladores ya vistos y cuantas veces

        // KKPE guarda estos choques en cada personaje, pero al abrir la escena busca los mechones antes de que existan y los pierde: se reponen aqui.
        public static void Relink()
        {
            bool first = ages == null; // lo que ya estaba al cargar el plugin no se toca
            if (first) ages = new Dictionary<int, int>();
            Dictionary<string, OCIChar> fresh = new Dictionary<string, OCIChar>();
            bool due = false;
            foreach (KeyValuePair<int, ObjectCtrlInfo> kv in St.dicObjectCtrl)
            {
                OCIChar c = kv.Value as OCIChar;
                Component k = c == null || Dead(c) ? null : Controller(c);
                if (k == null) continue;
                int age, id = k.GetInstanceID();
                ages.TryGetValue(id, out age);
                if (first) age = 99;
                else if (age < 99) age++;
                ages[id] = age;
                int old = (int)Get(k, "_oldInstanceId");
                if (age > 8 || old == 0) continue;
                fresh[old.ToString(CultureInfo.InvariantCulture)] = c;
                due |= age == 2 || age == 4 || age == 8;
            }
            if (!due) return;
            Dictionary<string, Dictionary<string, DynamicBone>> strands = new Dictionary<string, Dictionary<string, DynamicBone>>();
            foreach (KeyValuePair<string, OCIChar> kv in fresh)
            {
                string xml = CardXml(kv.Value);
                if (xml == null) continue;
                XmlDocument doc = new XmlDocument();
                doc.LoadXml(xml);
                Component owner = Controller(kv.Value);
                foreach (XmlNode n in doc.SelectNodes("//collider/dynamicBoneData[@enabled='true']"))
                {
                    string user = n.Attributes["poseControllerId"].Value;
                    if (!fresh.ContainsKey(user)) continue;
                    Component k = Controller(fresh[user]);
                    Transform at = owner.transform.Find(n.ParentNode.Attributes["name"].Value);
                    DynamicBoneCollider b = at == null ? null : at.GetComponent<DynamicBoneCollider>();
                    if (!strands.ContainsKey(user)) strands[user] = Dyns(k);
                    DynamicBone d;
                    if (b != null && strands[user].TryGetValue(n.Attributes["root"].Value, out d)) Link(k, d, owner, b, true);
                }
            }
        }

        static string CardXml(OCIChar c)
        {
            foreach (Assembly a in AppDomain.CurrentDomain.GetAssemblies())
            {
                Type store = a.GetType("ExtensibleSaveFormat.ExtendedSave");
                if (store == null) continue;
                foreach (MethodInfo m in store.GetMethods(BindingFlags.Static | BindingFlags.Public))
                {
                    ParameterInfo[] p = m.GetParameters();
                    if (m.Name != "GetExtendedDataById" || p.Length != 2 || !p[0].ParameterType.IsInstanceOfType(c.charInfo.chaFile)) continue;
                    object data = m.Invoke(null, new object[] { c.charInfo.chaFile, "kkpe" });
                    IDictionary values = data == null ? null : (IDictionary)Get(data, "data");
                    return values != null && values.Contains("characterInfo") ? (string)values["characterInfo"] : null;
                }
            }
            return null;
        }

        static void Unlink(ObjectCtrlInfo c)
        {
            SetLinks(c, Flat(Links(c)), false, true);
        }

        // Cuanto queda cada punto de cada mechon por debajo de la piel o de la ropa (metros; negativo: fuera), segun el vertice mas cercano y su normal.
        public static object StrandDepth(Args a)
        {
            OCIChar c = GetChar(a);
            Component k = Need(c);
            Work after = delegate
            {
                List<Vector3>[] vs = { new List<Vector3>(), new List<Vector3>() }, ns = { new List<Vector3>(), new List<Vector3>() };
                Bounds zone = new Bounds();
                bool any = false;
                foreach (KeyValuePair<string, DynamicBone> kv in Dyns(k))
                    for (Transform t = kv.Value.m_Root; t != null; t = t.childCount > 0 ? t.GetChild(0) : null)
                        if (any) zone.Encapsulate(t.position); else { zone = new Bounds(t.position, Vector3.zero); any = true; }
                zone.Expand(0.1f);
                List<SkinnedMeshRenderer> all = new List<SkinnedMeshRenderer>(); // tambien los demas personajes que alcance
                foreach (KeyValuePair<int, ObjectCtrlInfo> kv in St.dicObjectCtrl)
                    if (kv.Value is OCIChar && !Dead(kv.Value)) all.AddRange(((OCIChar)kv.Value).charInfo.gameObject.GetComponentsInChildren<SkinnedMeshRenderer>(false));
                foreach (SkinnedMeshRenderer sk in all)
                {
                    if (!any || !sk.enabled || sk.sharedMesh == null || InHair(sk.transform)) continue;
                    bool skin = BodySkin(sk);
                    string n = sk.name.ToLowerInvariant();
                    if (!skin && (n.StartsWith("cf_o_") || n.StartsWith("o_tang") || n.StartsWith("cf_ohi"))) continue;
                    BoneWeight[] w = sk.sharedMesh.boneWeights;
                    Transform[] bones = sk.bones;
                    Mesh mesh = new Mesh();
                    sk.BakeMesh(mesh);
                    Matrix4x4 m = Matrix4x4.TRS(sk.transform.position, sk.transform.rotation, Vector3.one);
                    Vector3[] v = mesh.vertices, nn = mesh.normals;
                    DestroyImmediate(mesh);
                    for (int i = 0; i < v.Length && i < nn.Length; i++)
                    {
                        if (!skin && i < w.Length && bones[w[i].boneIndex0] != null && bones[w[i].boneIndex0].name.Contains("_sk_")) continue;
                        Vector3 at = m.MultiplyPoint3x4(v[i]);
                        if (!zone.Contains(at)) continue;
                        vs[skin ? 0 : 1].Add(at);
                        ns[skin ? 0 : 1].Add(m.MultiplyVector(nn[i]));
                    }
                }
                Obj res = new Obj();
                foreach (KeyValuePair<string, DynamicBone> kv in Dyns(k))
                {
                    List<object> pts = new List<object>();
                    for (Transform t = kv.Value.m_Root; t != null; t = t.childCount > 0 ? t.GetChild(0) : null)
                    {
                        Vector3 p = t.position;
                        object[] row = new object[] { p, null, null };
                        for (int layer = 0; layer < 2; layer++)
                        {
                            float best = 0.08f * 0.08f;
                            int at = -1;
                            List<Vector3> v = vs[layer];
                            for (int i = 0; i < v.Count; i++)
                            {
                                float x = v[i].x - p.x, y = v[i].y - p.y, z = v[i].z - p.z, q = x * x + y * y + z * z;
                                if (q < best) { best = q; at = i; }
                            }
                            if (at < 0) continue;
                            float under = Vector3.Dot(ns[layer][at], v[at] - p);
                            // de verdad debajo: la superficie mas cercana queda casi en la direccion de su normal
                            row[layer + 1] = under > 0f && under < 0.7f * Mathf.Sqrt(best) ? 0f : under;
                        }
                        pts.Add(row);
                    }
                    res[kv.Key] = pts;
                }
                return res;
            };
            return after;
        }

        // ------------------------------------------------ correccion de articulaciones

        static readonly string[] JointNames = { "crotch", "leftFoot", "rightFoot" };

        static PropertyInfo Joint(Component k, string name) { return k.GetType().GetProperty(name + "JointCorrection", All); }

        public static Obj Joints(ObjectCtrlInfo c)
        {
            Obj r = new Obj();
            Component k = c is OCIChar ? Controller(c) : null;
            if (k != null) foreach (string n in JointNames) if (Joint(k, n) != null) r[n] = Joint(k, n).GetValue(k, null);
            return r;
        }

        public static object SetJoints(Args a)
        {
            OCIChar c = GetChar(a);
            Component k = Need(c);
            foreach (string n in JointNames)
                if (a.ContainsKey(n))
                {
                    if (Joint(k, n) == null) throw new ArgumentException("esta version de KKPE no corrige " + n);
                    Joint(k, n).SetValue(k, Flag(a, n), null);
                }
            Work after = delegate { return Joints(c); };
            return after;
        }

        public static void Dump(ObjectCtrlInfo c, Obj d)
        {
            d["shapes"] = ShapeEdits(c);
            d["bone_edits"] = Edits(c);
            d["physics"] = PhysicsEdits(c);
            d["links"] = Links(c);
            if (c is OCIChar) d["joints"] = Joints(c);
        }
    }

    // Ruta que Timeline usa para identificar cada hueso FK y objetivo IK.
    static object Guides(OCIChar c)
    {
        Obj fk = new Obj(), ik = new Obj();
        Transform root = c.guideObject.transformTarget;
        foreach (KeyValuePair<string, OCIChar.BoneInfo> kv in FkBones(c)) fk[kv.Key] = PathFrom(root, kv.Value.guideObject.transformTarget);
        foreach (OCIChar.IKInfo i in c.listIKTarget) ik[i.boneObject.name] = PathFrom(root, i.guideObject.transformTarget);
        Obj r = new Obj();
        r["fk"] = fk;
        r["ik"] = ik;
        Transform eyes = c.lookAtInfo.guideObject.transformTarget;
        if (eyes.IsChildOf(root)) r["eyes"] = PathFrom(root, eyes);
        return r;
    }

    static string PathFrom(Transform root, Transform t)
    {
        string s = t.name;
        for (t = t.parent; t != null && t != root; t = t.parent) s = t.name + "/" + s;
        return s;
    }

    static object[] Quat(Quaternion q) { return new object[] { q.x, q.y, q.z, q.w }; }

    // Deja listos los controles que se van a animar, sin cambiar la postura. bones: huesos FK y ik: objetivos IK.
    static object AnimateReady(Args a)
    {
        // Recien activados FK e IK los huesos aun no estan resueltos: soltar un brazo ahi copiaria la postura en T.
        bool hooked = false;
        foreach (BodyFk h in hooks) if (h.Char == GetChar(a)) hooked = true;
        if (hooked) return AnimateNow(a);
        EnableBoth(GetChar(a));
        Work later = delegate
        {
            AnimateNow(a);
            return "ok";
        };
        return later;
    }

    static object AnimateNow(Args a)
    {
        OCIChar c = GetChar(a);
        Dictionary<string, OCIChar.BoneInfo> map = FkBones(c);
        EnableBoth(c);
        bool torso = false;
        int asked = 0;
        foreach (string n in a.ContainsKey("ik") ? a["ik"].Split(',') : new string[0])
        {
            OIBoneInfo.BoneGroup g = Ik(c, n).boneGroup;
            UseIk(c, g);
            asked |= (int)g;
            torso |= g == OIBoneInfo.BoneGroup.Body;
        }
        foreach (string n in a.ContainsKey("bones") ? a["bones"].Split(',') : new string[0])
        {
            if (!map.ContainsKey(n)) throw new ArgumentException("hueso FK desconocido: " + n);
            int g = (int)map[n].boneGroup;
            if ((g & BodyGroups) == 0) UseFk(c, (OIBoneInfo.BoneGroup)g);
            else if (n.StartsWith("cf_j_shoulder")) torso = true; // la clavicula no suelta la mano apoyada
            else if ((g & BodyGroups & ~1) != 0) ReleaseIk(c, g & BodyGroups & ~1);
            else torso = true;
        }
        torso |= Flag(a, "torso");
        // Un brazo sin contacto acompana al torso; con IK se quedaria clavado en el aire.
        if (torso)
        {
            int free = (8 | 16) & ~asked;
            foreach (Contact k in contacts) if (k.Char == c) free &= ~k.Group;
            if (free != 0) ReleaseIk(c, free);
        }
        Work after = delegate { return "ok"; };
        return after;
    }

    // Estado completo ya resuelto: giros locales y, en el espacio de los objetivos IK, donde esta de verdad cada articulacion.
    static Obj Full(OCIChar c)
    {
        Obj r = new Obj(), fk = new Obj(), seen = new Obj(), ik = new Obj(), hands = new Obj();
        OICharInfo info = c.oiCharInfo;
        foreach (KeyValuePair<string, OCIChar.BoneInfo> kv in FkBones(c))
        {
            int g = (int)kv.Value.boneGroup;
            bool body = (g & BodyGroups) != 0, limb = (g & BodyGroups & ~1) != 0;
            if (!body && g != (int)OIBoneInfo.BoneGroup.Neck && g != (int)OIBoneInfo.BoneGroup.LeftHand && g != (int)OIBoneInfo.BoneGroup.RightHand) continue;
            bool own = body ? info.enableFK && !(limb && IkOn(c, (OIBoneInfo.BoneGroup)(g & BodyGroups & ~1)))
                : info.enableFK && info.activeFK[Array.IndexOf(FKCtrl.parts, kv.Value.boneGroup)];
            seen[kv.Key] = Quat(kv.Value.guideObject.transformTarget.localRotation); // con IK el solucionador tambien dobla la columna
            fk[kv.Key] = Quat(own ? Quaternion.Euler(kv.Value.boneInfo.changeAmount.rot) : kv.Value.guideObject.transformTarget.localRotation);
        }
        Transform space = null;
        foreach (OCIChar.IKInfo i in c.listIKTarget)
        {
            space = i.guideObject.transformTarget.parent;
            string n = i.boneObject.name;
            bool held = n == "cf_j_hips" && IkOn(c, i.boneGroup);
            ik[n] = new object[] { held ? i.targetInfo.changeAmount.pos : space.InverseTransformPoint(i.boneObject.position),
                Quat(Quaternion.Inverse(space.rotation) * i.boneObject.rotation) };
        }
        foreach (string s in new string[] { "_L", "_R" })
        {
            Vector3 fingers = Bone(c, "cf_j_middle01" + s).position - Bone(c, "cf_j_hand" + s).position;
            hands[s == "_L" ? "left" : "right"] = new object[] { space.InverseTransformDirection(fingers.normalized), space.InverseTransformDirection(PalmNormal(c, s)) };
        }
        Transform head = Bone(c, "cf_j_head"), chest = Bone(c, "cf_j_spine03");
        r["ribs"] = Quat(Bone(c, "cf_j_spine03").localRotation); // sin control FK: depende de la animacion base
        r["fk"] = fk;
        r["seen"] = seen;
        r["ik"] = ik;
        r["hands"] = hands;
        r["head"] = new object[] { space.InverseTransformPoint(head.position), space.InverseTransformDirection(head.forward), space.InverseTransformDirection(head.up) };
        r["chest"] = new object[] { space.InverseTransformPoint(chest.position), space.InverseTransformDirection(chest.forward), space.InverseTransformDirection(chest.up) };
        r["space"] = new object[] { space.position, Quat(space.rotation), space.lossyScale };
        r["eyes"] = c.lookAtInfo.targetInfo.changeAmount.pos;
        r["eyes_open"] = c.charFileStatus.eyesOpenMax;
        r["mouth_open"] = info.mouthOpen;
        return r;
    }

    // Giros de los dedos en una pose de mano, para poder llegar a ella poco a poco. Deja la mano como estaba.
    static object HandShape(Args a)
    {
        OCIChar c = GetChar(a);
        int lr = Str(a, "side") == "left" ? 0 : 1, old = c.oiCharInfo.handPtn[lr];
        OIBoneInfo.BoneGroup g = lr == 0 ? OIBoneInfo.BoneGroup.LeftHand : OIBoneInfo.BoneGroup.RightHand;
        bool fk = c.oiCharInfo.activeFK[Array.IndexOf(FKCtrl.parts, g)];
        Dictionary<string, Vector3> keep = new Dictionary<string, Vector3>();
        foreach (KeyValuePair<string, OCIChar.BoneInfo> kv in FkBones(c)) if (kv.Value.boneGroup == g) keep[kv.Key] = kv.Value.boneInfo.changeAmount.rot;
        if (fk) SetFkGroup(c, g, false);
        c.ChangeHandAnime(lr, Int(a, "pattern"));
        Work after = delegate
        {
            Obj r = new Obj();
            Dictionary<string, OCIChar.BoneInfo> map = FkBones(c);
            foreach (KeyValuePair<string, Vector3> kv in keep) r[kv.Key] = Quat(map[kv.Key].guideObject.transformTarget.localRotation);
            c.ChangeHandAnime(lr, old);
            if (fk)
            {
                SetFkGroup(c, g, true);
                foreach (KeyValuePair<string, Vector3> kv in keep) map[kv.Key].boneInfo.changeAmount.rot = kv.Value;
            }
            return r;
        };
        return after;
    }

    // Fija la mano donde esta ahora, respecto a otro hueso del mismo cuerpo, sin cambiar la postura.
    static object Pin(Args a)
    {
        OCIChar c = GetChar(a);
        Transform hand = Bone(c, EndBone(Str(a, "limb"))), anchor = Bone(c, Str(a, "bone"));
        Contact k = new Contact();
        k.Char = c;
        k.Limb = Str(a, "limb");
        k.Target = c;
        k.Anchor = anchor;
        k.Wrist = anchor.InverseTransformPoint(hand.position);
        EnableBoth(c);
        OCIChar.IKInfo ik = Ik(c, EndBone(k.Limb));
        k.Group = (int)ik.boneGroup;
        UseIk(c, ik.boneGroup);
        k.Rot = Quaternion.Inverse(anchor.rotation) * ik.guideObject.transformTarget.rotation;
        DropContact(c, k.Group);
        contacts.Add(k);
        Work after = delegate { return "ok"; };
        return after;
    }

    static readonly string[] Traced = { "cf_j_hips", "cf_j_spine03", "cf_j_head", "cf_j_hand_L", "cf_j_hand_R", "cf_j_forearm01_L",
        "cf_j_forearm01_R", "cf_j_leg01_L", "cf_j_leg01_R", "cf_j_leg03_L", "cf_j_leg03_R" };

    // Recorre instantes de la animacion y anota huesos y contactos. fix: "id:extremidad" que deben seguir a su contacto;
    // de esas devuelve ademas los valores de sus controles.
    IEnumerator Sample(Job job)
    {
        List<float> times = new List<float>();
        List<object> result = new List<object>();
        List<string> fix = new List<string>();
        Dictionary<OCIChar, Transform[]> bones = new Dictionary<OCIChar, Transform[]>();
        float back = 0f;
        Exception error = null;
        bool ok = false;
        Finish(job, delegate
        {
            RequireReady();
            foreach (string s in Str(job.Args, "times").Split(',')) times.Add(Num(s));
            if (times.Count > 600) throw new ArgumentException("demasiados instantes");
            if (job.Args.ContainsKey("fix")) fix.AddRange(job.Args["fix"].Split(','));
            Tl.Call("Pause");
            back = Tl.Now;
            foreach (KeyValuePair<int, ObjectCtrlInfo> kv in Objects())
            {
                OCIChar c = kv.Value as OCIChar;
                if (c != null) bones[c] = Array.ConvertAll<string, Transform>(Traced, delegate(string n) { return Bone(c, n); });
            }
            ok = true;
            return null;
        }, delegate { return false; });
        if (!ok) yield break;
        // Solo se miden huesos: sin dibujar la escena ni esperar a la pantalla va mucho mas rapido.
        Camera view = St.cameraCtrl.mainCmaera;
        int oldSync = QualitySettings.vSyncCount, oldRate = Application.targetFrameRate;
        bool wasOn = view.enabled;
        view.enabled = false;
        QualitySettings.vSyncCount = 0;
        Application.targetFrameRate = -1;
        foreach (float time in times)
        {
            if (job.Cancelled || error != null) break;
            for (int pass = 0; pass < (fix.Count > 0 ? 4 : 1) && error == null; pass++)
            {
                try
                {
                    if (pass == 0) Tl.Seek(time);
                    else foreach (Contact k in contacts) if (k.Valid && fix.Contains(k.Char.objectInfo.dicKey + ":" + k.Limb)) Follow(k);
                }
                catch (Exception e) { error = e; }
                yield return new WaitForEndOfFrame();
                if (pass == 0) yield return new WaitForEndOfFrame();
            }
            if (error != null) break;
            Obj o = new Obj(), chars = new Obj();
            foreach (KeyValuePair<OCIChar, Transform[]> kv in bones)
            {
                if (job.Args.ContainsKey("joints") && Int(job.Args, "joints") == kv.Key.objectInfo.dicKey) o["joints"] = Joints(kv.Key);
                if (job.Args.ContainsKey("full") && Int(job.Args, "full") == kv.Key.objectInfo.dicKey) o["full"] = Full(kv.Key);
                chars[kv.Key.objectInfo.dicKey.ToString()] = Array.ConvertAll<Transform, object>(kv.Value, delegate(Transform t) { return t.position; });
            }
            List<object> held = new List<object>();
            foreach (Contact k in contacts)
            {
                if (!k.Valid) continue;
                Obj h = new Obj();
                h["id"] = k.Char.objectInfo.dicKey;
                h["limb"] = k.Limb;
                h["off_by"] = Vector3.Distance(Bone(k.Char, EndBone(k.Limb)).position, k.WorldWrist);
                if (fix.Contains(h["id"] + ":" + k.Limb))
                {
                    OCIChar.IKInfo end = Ik(k.Char, EndBone(k.Limb)), mid = Ik(k.Char, MidBone(k.Limb));
                    h["end"] = end.targetInfo.changeAmount.pos;
                    h["mid"] = mid.targetInfo.changeAmount.pos;
                    h["rot"] = Quat(Quaternion.Euler(end.targetInfo.changeAmount.rot));
                }
                held.Add(h);
            }
            o["time"] = time;
            o["bones"] = chars;
            o["contacts"] = held;
            result.Add(o);
        }
        view.enabled = wasOn;
        QualitySettings.vSyncCount = oldSync;
        Application.targetFrameRate = oldRate;
        Finish(job, delegate
        {
            Tl.Seek(back);
            if (error != null) throw error;
            Obj r = new Obj();
            r["names"] = Traced;
            r["samples"] = result;
            return r;
        });
    }

    static string MidBone(string limb)
    {
        return (limb.EndsWith("hand") ? "cf_j_forearm01" : "cf_j_leg01") + (limb.StartsWith("left") ? "_L" : "_R");
    }

    // Corrige lo que falta para el contacto; el codo acompana la mitad y asi no salta entre instantes.
    static void Follow(Contact k)
    {
        OCIChar.IKInfo end = Ik(k.Char, EndBone(k.Limb)), mid = Ik(k.Char, MidBone(k.Limb));
        Vector3 bone = Bone(k.Char, EndBone(k.Limb)).position, goal = end.guideObject.transformTarget.position;
        // Si el brazo no llega, seguir sumando alejaria el objetivo sin fin.
        Vector3 miss = Vector3.Distance(bone, goal) < 0.03f ? k.WorldWrist - bone : k.WorldWrist - goal;
        SetWorldPos(end.guideObject, end.targetInfo.changeAmount, end.guideObject.transformTarget.position + miss);
        SetWorldPos(mid.guideObject, mid.targetInfo.changeAmount, mid.guideObject.transformTarget.position + miss * 0.5f);
        SetWorldRot(end.guideObject, end.targetInfo.changeAmount, k.WorldRot);
    }

    // Graba la animacion cuadro a cuadro con reloj fijo, para que pelo y ropa se muevan igual en cada toma.
    IEnumerator Record(Job job)
    {
        string dir = null;
        int fps = 30, frames = 0, first = 0, w = 0, h = 0;
        float start = 0f;
        Texture2D tex = null;
        bool ok = false, mask = Flag(job.Args, "transparent"), hold = Flag(job.Args, "hold");
        List<OCIChar> blinking = new List<OCIChar>(); // el parpadeo al azar romperia el bucle
        Finish(job, delegate
        {
            RequireReady();
            dir = Str(job.Args, "dir");
            if (!Directory.Exists(dir)) throw new ArgumentException("no existe la carpeta de cuadros");
            fps = Mathf.Clamp(Int(job.Args, "fps"), 5, 60);
            frames = Mathf.Clamp(Int(job.Args, "frames"), 1, 1800);
            first = -Mathf.Clamp(Int(job.Args, "prewarm"), 0, 1800);
            start = Num(Str(job.Args, "start"));
            w = Mathf.Clamp(Int(job.Args, "width"), 64, 1920);
            h = Mathf.Clamp(Int(job.Args, "height"), 64, 1920);
            Tl.Call("Pause");
            tex = new Texture2D(w, h, TextureFormat.RGB24, false);
            foreach (KeyValuePair<int, ObjectCtrlInfo> kv in Objects())
            {
                OCIChar c = kv.Value as OCIChar;
                if (c == null || !c.charFileStatus.eyesBlink) continue;
                c.ChangeBlink(false);
                blinking.Add(c);
            }
            ok = true;
            return null;
        }, delegate { return false; });
        if (!ok) yield break;

        Camera cam = St.cameraCtrl.mainCmaera;
        int oldRate = Time.captureFramerate;
        Exception error = null;
        float duration = Tl.Duration;
        Time.captureFramerate = fps;
        for (int i = first; i < frames && error == null && !job.Cancelled; i++)
        {
            yield return null;
            // Un clip que no es ciclico espera quieto en su primer instante; el ultimo cuadro no debe dar la vuelta.
            try { Tl.Seek(hold ? Mathf.Clamp(start + (float)i / fps, 0f, duration) : Mathf.Repeat(start + (float)i / fps, duration)); }
            catch (Exception e) { error = e; break; }
            if (i < 0) continue;
            yield return new WaitForEndOfFrame();
            int oldMask = cam.cullingMask;
            RenderTexture oldTarget = cam.targetTexture;
            Color oldColor = cam.backgroundColor;
            CameraClearFlags oldFlags = cam.clearFlags;
            try
            {
                cam.cullingMask = oldMask & ~LayerMask.GetMask("Studio/Col", "Studio/Select");
                if (mask)
                {
                    cam.clearFlags = CameraClearFlags.SolidColor;
                    cam.backgroundColor = Color.black;
                }
                Shoot(cam, tex);
                File.WriteAllBytes(Path.Combine(dir, "f" + i.ToString("0000") + ".png"), tex.EncodeToPNG());
                if (mask)
                {
                    ShootMask(cam, tex);
                    File.WriteAllBytes(Path.Combine(dir, "m" + i.ToString("0000") + ".png"), tex.EncodeToPNG());
                }
            }
            catch (Exception e) { error = e; }
            finally
            {
                cam.cullingMask = oldMask;
                cam.targetTexture = oldTarget;
                cam.backgroundColor = oldColor;
                cam.clearFlags = oldFlags;
            }
        }
        Time.captureFramerate = oldRate;
        foreach (OCIChar c in blinking) if (Alive(c)) c.ChangeBlink(true);
        Destroy(tex);
        Finish(job, delegate
        {
            if (error != null) throw error;
            return frames;
        });
    }

    // Reemplaza la escena abierta; el servidor guarda antes una copia.
    object OpenScene(Args a)
    {
        bool blank = !a.ContainsKey("path"); // sin ruta: escena nueva
        string dir = Path.GetFullPath(Path.Combine(root, "UserData/studio/scene")) + Path.DirectorySeparatorChar;
        string full = blank ? dir : Path.GetFullPath(Path.Combine(dir, a["path"]));
        if (!blank && (!full.StartsWith(dir, StringComparison.OrdinalIgnoreCase) || !File.Exists(full)))
            throw new ArgumentException("no existe esa escena");
        Unhook(null);
        contacts.Clear();
        history.Clear();
        created.Clear();
        cards.Clear();
        bool done = false;
        StartCoroutine(Loading(full, delegate { done = true; }));
        Work after = delegate { return Scene(); };
        openDone = delegate { return done; };
        return after;
    }

    static Check openDone;

    IEnumerator Loading(string full, Action done)
    {
        if (full.EndsWith(Path.DirectorySeparatorChar.ToString())) St.InitScene(false);
        else yield return StartCoroutine(St.LoadSceneCoroutine(full));
        for (int i = 0; i < 90; i++) yield return null; // los plugins (Timeline entre ellos) cargan lo suyo despues
        done();
    }

    // ---------------------------------------------------------------- geometria

    static IEnumerable<Renderer> Renderers(ObjectCtrlInfo o)
    {
        OCIItem item = o as OCIItem;
        OCIChar c = o as OCIChar;
        bool copy = Copies.Is(o); // carpeta con la copia de una pieza del mapa dentro
        GameObject go = item != null ? item.objectItem : c != null ? c.charInfo.gameObject : copy ? ((OCIFolder)o).objectItem : null;
        if (go == null) yield break;
        bool part = MapPart(o); // una pieza de mapa puede contener a las demas: solo cuenta lo suyo
        foreach (Renderer r in part ? go.GetComponents<Renderer>() : go.GetComponentsInChildren<Renderer>())
            if (r.enabled && (r is SkinnedMeshRenderer || ((item != null || copy) && r is MeshRenderer))) yield return r;
    }

    static bool WorldBounds(ObjectCtrlInfo o, out Bounds b)
    {
        b = new Bounds();
        bool any = false;
        foreach (Renderer r in Renderers(o))
        {
            if (any) b.Encapsulate(r.bounds); else b = r.bounds;
            any = true;
        }
        return any;
    }

    // Primer choque de un rayo con la malla visible (ya deformada por la pose).
    static bool RayObject(ObjectCtrlInfo o, Vector3 from, Vector3 dir, float max, out float dist)
    {
        dist = max;
        bool hit = false;
        foreach (Renderer r in Renderers(o))
        {
            Bounds rb = r.bounds;
            rb.Expand(0.1f);
            float unused;
            if (!rb.Contains(from) && !(rb.IntersectRay(new Ray(from, dir), out unused) && unused <= max)) continue;
            SkinnedMeshRenderer sk = r as SkinnedMeshRenderer;
            Mesh mesh;
            Matrix4x4 m;
            if (sk != null)
            {
                if (InHair(r.transform)) continue;
                mesh = new Mesh();
                sk.BakeMesh(mesh);
                m = Matrix4x4.TRS(r.transform.position, r.transform.rotation, Vector3.one);
            }
            else
            {
                MeshFilter mf = r.GetComponent<MeshFilter>();
                if (mf == null || mf.sharedMesh == null || !mf.sharedMesh.isReadable) continue;
                mesh = mf.sharedMesh;
                m = r.transform.localToWorldMatrix;
            }
            Matrix4x4 inv = m.inverse;
            Vector3 lo = inv.MultiplyPoint3x4(from), ld = inv.MultiplyVector(dir); // sin normalizar: t sigue en unidades del mundo
            Vector3[] v = mesh.vertices;
            int[] tri = mesh.triangles;
            for (int i = 0; i + 2 < tri.Length; i += 3)
            {
                Vector3 p0 = v[tri[i]], e1 = v[tri[i + 1]] - p0, e2 = v[tri[i + 2]] - p0;
                Vector3 h = Vector3.Cross(ld, e2);
                float det = Vector3.Dot(e1, h);
                if (det > -1e-12f && det < 1e-12f) continue;
                Vector3 s = lo - p0;
                float u = Vector3.Dot(s, h) / det;
                if (u < 0f || u > 1f) continue;
                Vector3 q = Vector3.Cross(s, e1);
                float w = Vector3.Dot(ld, q) / det;
                if (w < 0f || u + w > 1f) continue;
                float d = Vector3.Dot(e2, q) / det;
                if (d >= 0f && d < dist) { dist = d; hit = true; }
            }
            if (sk != null) DestroyImmediate(mesh);
        }
        return hit;
    }

    // Piel desnuda (sin pelo ni ropa) que mueve un hueso y sus hijos, tal como esta ahora, en el mundo.
    // joints: en que tramo cae cada vertice (indice en bones). tris: solo los triangulos con sus tres vertices dentro.
    static object Skin(Args a)
    {
        OCIChar c = GetChar(a);
        Transform root = Bone(c, Str(a, "bone"));
        EnableBoth(c);
        Work after = delegate
        {
            List<object> names = new List<object>(), pos = new List<object>(), rot = new List<object>();
            Dictionary<Transform, int> joint = new Dictionary<Transform, int>();
            foreach (Transform t in root.GetComponentsInChildren<Transform>(true))
            {
                if (t != root && !t.name.StartsWith("cf_j_")) continue;
                joint[t] = names.Count;
                names.Add(t.name);
                pos.Add(t.position);
                rot.Add(new object[] { t.rotation.x, t.rotation.y, t.rotation.z, t.rotation.w });
            }
            List<object> verts = new List<object>(), owner = new List<object>(), tris = new List<object>(), used = new List<object>();
            foreach (SkinnedMeshRenderer sk in c.charInfo.gameObject.GetComponentsInChildren<SkinnedMeshRenderer>(false))
            {
                if (!sk.enabled || sk.sharedMesh == null) continue;
                if (!BodySkin(sk)) continue;
                BoneWeight[] w = sk.sharedMesh.boneWeights;
                Transform[] bones = sk.bones;
                int[] own = new int[bones.Length];
                for (int i = 0; i < own.Length; i++)
                {
                    own[i] = -1;
                    for (Transform t = bones[i]; t != null; t = t.parent) if (joint.TryGetValue(t, out own[i])) break; else own[i] = -1;
                }
                Mesh mesh = new Mesh();
                sk.BakeMesh(mesh);
                Matrix4x4 m = Matrix4x4.TRS(sk.transform.position, sk.transform.rotation, Vector3.one);
                Vector3[] v = mesh.vertices;
                int[] tri = mesh.triangles, map = new int[v.Length];
                for (int i = 0; i < v.Length; i++)
                {
                    int o = i < w.Length ? own[w[i].boneIndex0] : -1;
                    map[i] = o < 0 ? -1 : verts.Count;
                    if (o < 0) continue;
                    verts.Add(m.MultiplyPoint3x4(v[i]));
                    owner.Add(o);
                }
                for (int i = 0; i + 2 < tri.Length; i += 3)
                    if (map[tri[i]] >= 0 && map[tri[i + 1]] >= 0 && map[tri[i + 2]] >= 0)
                        for (int k = 0; k < 3; k++) tris.Add(map[tri[i + k]]);
                DestroyImmediate(mesh);
                used.Add(sk.name);
            }
            Obj r = new Obj();
            r["bones"] = names; r["positions"] = pos; r["rotations"] = rot;
            r["verts"] = verts; r["joints"] = owner; r["tris"] = tris; r["meshes"] = used;
            return r;
        };
        return after;
    }

    // Superficie de un personaje o item alrededor de un punto. layer: "skin" (cuerpo) o "clothes" (lo que lleva encima, sin pelo ni falda suelta).
    // skip: hueso cuyo trozo no cuenta (la propia mano). Los triangulos grandes se parten para que haya vertices cerca del punto.
    static object Surface(Args a)
    {
        ObjectCtrlInfo o = GetObj(a);
        OCIChar c = o as OCIChar;
        Vector3 center = Vec(Str(a, "center"));
        float radius = Num(Str(a, "radius"));
        bool clothes = Str(a, "layer") == "clothes";
        Transform skip = c != null && a.ContainsKey("skip") ? Bone(c, a["skip"]) : null;
        List<object> verts = new List<object>();
        bool readable = true;
        foreach (Renderer r in Renderers(o))
        {
            Bounds rb = r.bounds;
            rb.Expand(0.1f);
            if (rb.SqrDistance(center) > radius * radius) continue;
            SkinnedMeshRenderer sk = r as SkinnedMeshRenderer;
            Mesh mesh;
            Matrix4x4 m;
            bool[] off = null;
            if (sk != null)
            {
                if (sk.sharedMesh == null) continue;
                if (c != null)
                {
                    if (InHair(r.transform) || clothes == BodySkin(sk)) continue;
                    string rn = sk.name.ToLowerInvariant();
                    if (!BodySkin(sk) && (rn.StartsWith("cf_o_") || rn.StartsWith("o_tang") || rn.StartsWith("cf_ohi"))) continue; // ojos, pestanas, dientes
                    BoneWeight[] w = sk.sharedMesh.boneWeights;
                    Transform[] bones = sk.bones;
                    bool[] bad = new bool[bones.Length];
                    for (int i = 0; i < bad.Length; i++)
                        bad[i] = bones[i] == null || bones[i].name.Contains("_sk_") || (skip != null && bones[i].IsChildOf(skip));
                    off = new bool[sk.sharedMesh.vertexCount];
                    for (int i = 0; i < off.Length && i < w.Length; i++) off[i] = bad[w[i].boneIndex0];
                }
                mesh = new Mesh();
                sk.BakeMesh(mesh);
                m = Matrix4x4.TRS(r.transform.position, r.transform.rotation, Vector3.one);
            }
            else
            {
                MeshFilter mf = r.GetComponent<MeshFilter>();
                if (mf == null || mf.sharedMesh == null) continue;
                if (!mf.sharedMesh.isReadable) { readable = false; continue; }
                mesh = mf.sharedMesh;
                m = r.transform.localToWorldMatrix;
            }
            Vector3[] v = mesh.vertices;
            int[] tri = mesh.triangles;
            if (sk != null) DestroyImmediate(mesh);
            for (int i = 0; i < v.Length; i++) v[i] = m.MultiplyPoint3x4(v[i]);
            bool mirrored = m.determinant < 0f; // una escala negativa da la vuelta a las caras
            for (int i = 0; i + 2 < tri.Length && verts.Count < 90000; i += 3)
            {
                if (off != null && (off[tri[i]] || off[tri[i + 1]] || off[tri[i + 2]])) continue;
                Split(v[tri[i]], v[tri[mirrored ? i + 2 : i + 1]], v[tri[mirrored ? i + 1 : i + 2]], center, radius, 0, verts);
            }
        }
        Obj res = new Obj();
        res["points"] = verts;
        res["readable"] = readable;
        return res;
    }

    static bool BodySkin(SkinnedMeshRenderer sk)
    {
        string n = sk.name.ToLowerInvariant();
        return n.StartsWith("o_body") || n.StartsWith("cf_o_face");
    }

    static void Split(Vector3 a, Vector3 b, Vector3 c, Vector3 center, float radius, int depth, List<object> to)
    {
        Bounds box = new Bounds(a, Vector3.zero);
        box.Encapsulate(b);
        box.Encapsulate(c);
        if (box.SqrDistance(center) > radius * radius) return;
        float ab = (a - b).sqrMagnitude, bc = (b - c).sqrMagnitude, ca = (c - a).sqrMagnitude, max = Mathf.Max(ab, Mathf.Max(bc, ca));
        if (max < 0.025f * 0.025f || depth > 22) { to.Add(a); to.Add(b); to.Add(c); return; }
        Vector3 m;
        if (max == ab) { m = (a + b) * 0.5f; Split(a, m, c, center, radius, depth + 1, to); Split(m, b, c, center, radius, depth + 1, to); }
        else if (max == bc) { m = (b + c) * 0.5f; Split(a, b, m, center, radius, depth + 1, to); Split(a, m, c, center, radius, depth + 1, to); }
        else { m = (c + a) * 0.5f; Split(a, b, m, center, radius, depth + 1, to); Split(m, b, c, center, radius, depth + 1, to); }
    }

    // Altura del primer item que hay bajo cada punto (se busca desde up metros por encima), o null.
    static object Below(Args a)
    {
        float up = Num(Str(a, "up")), max = Num(Str(a, "max")) + up;
        List<object> l = new List<object>();
        List<ObjectCtrlInfo> items = new List<ObjectCtrlInfo>();
        foreach (KeyValuePair<int, ObjectCtrlInfo> kv in St.dicObjectCtrl)
            if (kv.Value is OCIItem && !Dead(kv.Value) && kv.Value.treeNodeObject.visible && !(((OCIItem)kv.Value).parentInfo is OCIChar)) items.Add(kv.Value);
        foreach (string s in Str(a, "points").Split(';'))
        {
            Vector3 p = Vec(s) + Vector3.up * up;
            float best = max, d;
            int id = -1;
            foreach (ObjectCtrlInfo o in items) if (RayObject(o, p, Vector3.down, best, out d)) { best = d; id = o.objectInfo.dicKey; }
            if (id < 0) { l.Add(null); continue; }
            Obj r = new Obj();
            r["id"] = id;
            r["y"] = p.y - best;
            l.Add(r);
        }
        return l;
    }

    // Corrige un contacto de reach con la muneca y el giro ya ajustados a la superficie; refresh_contacts lo repetira asi.
    static object FitContact(Args a)
    {
        OCIChar c = GetChar(a);
        string limb = Str(a, "limb");
        Vector3 wrist = Vec(Str(a, "wrist"));
        string[] q = Str(a, "rotation").Split(',');
        Quaternion rot = new Quaternion(Num(q[0]), Num(q[1]), Num(q[2]), Num(q[3]));
        foreach (Contact k in contacts)
        {
            if (k.Char != c || k.Limb != limb) continue;
            k.Wrist = k.Anchor != null ? k.Anchor.InverseTransformPoint(wrist) : wrist;
            k.Rot = k.Anchor != null ? Quaternion.Inverse(k.Anchor.rotation) * rot : rot;
        }
        string s = limb.StartsWith("left") ? "_L" : "_R";
        OCIChar.IKInfo end = Ik(c, "cf_j_hand" + s);
        SetWorldRot(end.guideObject, end.targetInfo.changeAmount, rot);
        PlaceLimb(c, limb, wrist, Bone(c, "cf_j_arm00" + s).position, rot);
        Work after = delegate { return "ok"; };
        return after;
    }

    static bool InHair(Transform t)
    {
        for (; t != null; t = t.parent) if (t.name.StartsWith("ct_hair")) return true;
        return false;
    }

    static List<string[]> ParseTargets(string s, ICollection<string> valid)
    {
        List<string[]> r = new List<string[]>();
        foreach (string part in s.Split(';'))
        {
            string[] t = part.Split(':');
            if (t.Length < 2) throw new ArgumentException("objetivo mal formado: " + part);
            if (valid != null && !valid.Contains(t[0])) throw new ArgumentException("hueso desconocido: " + t[0]);
            for (int i = 1; i < t.Length; i++) if (t[i] != "") Vec(t[i]); // valida todo antes de aplicar nada
            r.Add(t);
        }
        return r;
    }

    // ---------------------------------------------------------------- camara

    static Obj CameraState() { return CameraState(St.cameraCtrl.Export()); }

    static Obj CameraState(Studio.CameraControl.CameraData d)
    {
        Obj o = new Obj();
        o["target"] = d.pos;
        o["rotation"] = d.rotate;
        o["distance"] = -d.distance.z;
        o["fov"] = d.parse;
        return o;
    }

    static object SetCamera(Args a)
    {
        Studio.CameraControl.CameraData d = St.cameraCtrl.Export();
        if (a.ContainsKey("slot"))
        {
            Studio.CameraControl.CameraData kept = Slot(Int(a, "slot"));
            if (!SlotUsed(kept)) throw new ArgumentException("la camara " + Int(a, "slot") + " esta vacia");
            d.Copy(kept);
        }
        if (a.ContainsKey("target")) d.pos = Vec(a["target"]);
        if (a.ContainsKey("rotation")) d.rotate = Vec(a["rotation"]);
        if (a.ContainsKey("distance")) d.distance = new Vector3(0f, 0f, -Num(a["distance"]));
        if (a.ContainsKey("fov")) d.parse = Num(a["fov"]);
        St.cameraCtrl.Import(d);
        return CameraState();
    }

    // Las diez camaras de los botones de CharaStudio: van dentro del archivo de escena.
    static Studio.CameraControl.CameraData Slot(int n)
    {
        if (n < 1 || n > St.sceneInfo.cameraData.Length) throw new ArgumentException("la camara va de 1 a " + St.sceneInfo.cameraData.Length);
        return St.sceneInfo.cameraData[n - 1];
    }

    static bool SameView(Studio.CameraControl.CameraData x, Studio.CameraControl.CameraData y)
    {
        return Vector3.Distance(x.pos, y.pos) < .002f && Vector3.Distance(x.distance, y.distance) < .002f
            && Quaternion.Angle(Quaternion.Euler(x.rotate), Quaternion.Euler(y.rotate)) < .1f && Mathf.Abs(x.parse - y.parse) < .05f;
    }

    // Sin usar, una camara esta a cero o en la vista inicial del Studio.
    static bool SlotUsed(Studio.CameraControl.CameraData d)
    {
        return d != null && d.parse > 0f && !SameView(d, St.cameraCtrl.ExportResetData());
    }

    // save: guarda la vista actual en esa camara. Devuelve las que estan en uso; current: es la vista de ahora.
    static object CameraSlots(Args a)
    {
        Studio.CameraControl.CameraData now = St.cameraCtrl.Export();
        if (a.ContainsKey("save")) { Slot(Int(a, "save")); St.sceneInfo.cameraData[Int(a, "save") - 1] = now; }
        List<object> r = new List<object>();
        for (int i = 1; i <= St.sceneInfo.cameraData.Length; i++)
        {
            Studio.CameraControl.CameraData d = Slot(i);
            if (!SlotUsed(d)) continue;
            Obj o = CameraState(d);
            o["slot"] = i;
            o["current"] = SameView(d, now);
            r.Add(o);
        }
        return r;
    }

    IEnumerator Capture(Job job)
    {
        // Dos cuadros para que IK, FK y camara ya esten aplicados.
        yield return null;
        yield return new WaitForEndOfFrame();
        Finish(job, delegate
        {
            RequireReady();
            int w = Mathf.Clamp(Int(job.Args, "width"), 64, 1920);
            int h = Mathf.Clamp(Int(job.Args, "height"), 64, 1920);
            Camera cam = St.cameraCtrl.mainCmaera;
            RenderTexture rt = RenderTexture.GetTemporary(w, h, 24);
            RenderTexture oldTarget = cam.targetTexture, oldActive = RenderTexture.active;
            int oldMask = cam.cullingMask;
            Color oldBack = cam.backgroundColor;
            Texture2D tex = new Texture2D(w, h, TextureFormat.RGB24, false);
            try
            {
                cam.cullingMask = oldMask & ~LayerMask.GetMask("Studio/Col", "Studio/Select");
                if (job.Args.ContainsKey("background"))
                {
                    Vector3 v = Vec(job.Args["background"]);
                    cam.backgroundColor = new Color(v.x, v.y, v.z);
                }
                cam.targetTexture = rt;
                cam.Render();
                RenderTexture.active = rt;
                tex.ReadPixels(new Rect(0, 0, w, h), 0, 0);
                tex.Apply();
                return Convert.ToBase64String(tex.EncodeToJPG(88));
            }
            finally
            {
                cam.targetTexture = oldTarget;
                cam.cullingMask = oldMask;
                cam.backgroundColor = oldBack;
                RenderTexture.active = oldActive;
                RenderTexture.ReleaseTemporary(rt);
                Destroy(tex);
            }
        });
    }

    // La captura de F11: el mismo metodo del plugin Screencap, con los ajustes que tenga el usuario.
    IEnumerator Screenshot(Job job)
    {
        const BindingFlags all = BindingFlags.Instance | BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic;
        MonoBehaviour owner = null;
        MethodInfo take = null;
        string dir = null, file = null, error = null;
        Dictionary<string, DateTime> before = new Dictionary<string, DateTime>();
        try
        {
            RequireReady();
            Type type = null;
            foreach (Assembly a in AppDomain.CurrentDomain.GetAssemblies()) if (a.GetName().Name == "Screencap") type = a.GetType("Screencap.ScreenshotManager");
            if (type != null)
            {
                owner = FindObjectOfType(type) as MonoBehaviour;
                take = type.GetMethod("TakeRenderScreenshot", all);
                PropertyInfo where = type.GetProperty("ScreenshotDir", all);
                if (where != null) dir = (string)where.GetValue(null, null);
            }
            if (owner == null || take == null || dir == null) error = "falta el plugin Screencap (BepisPlugins), que es el de F11, o es una version distinta";
            else if (Directory.Exists(dir)) foreach (string f in Directory.GetFiles(dir)) before[f] = File.GetLastWriteTime(f);
        }
        catch (Exception e) { error = e.Message; }
        if (error == null)
        {
            yield return owner.StartCoroutine((IEnumerator)take.Invoke(owner, new object[] { false }));
            long size = -1;
            for (float t = 0f; t < 20f; t += 0.2f) // el archivo puede acabar de escribirse, o de renombrarse, un poco despues
            {
                yield return new WaitForSecondsRealtime(0.2f);
                string found = null;
                if (Directory.Exists(dir))
                    foreach (string f in Directory.GetFiles(dir, "*.*"))
                        if ((f.EndsWith(".png") || f.EndsWith(".jpg")) && (!before.ContainsKey(f) || before[f] != File.GetLastWriteTime(f))) found = f;
                long now = found == null ? -1 : new FileInfo(found).Length;
                if (now > 0 && now == size && found == file) break;
                file = found;
                size = now;
            }
            if (file == null) error = "Screencap no ha guardado ninguna imagen en " + dir;
        }
        Finish(job, delegate
        {
            if (error != null) throw new ArgumentException(error);
            return file;
        });
    }

    // Hoja de 2x2: frente, lado, atras y arriba, encuadrando a los personajes o a "focus".
    IEnumerator CaptureViews(Job job)
    {
        yield return null;
        yield return new WaitForEndOfFrame();
        Finish(job, delegate
        {
            RequireReady();
            Args a = job.Args;
            int n = Mathf.Clamp(Int(a, "size"), 128, 960);
            Vector3 focus;
            float radius;
            if (a.ContainsKey("focus")) { focus = Vec(a["focus"]); radius = 0.6f; }
            else
            {
                bool any = false;
                Bounds b = new Bounds();
                foreach (KeyValuePair<int, ObjectCtrlInfo> kv in St.dicObjectCtrl) // .Values rompe el compilador de ScriptLoader
                {
                    OCIChar c = kv.Value as OCIChar;
                    if (c == null) continue;
                    foreach (string bone in new string[] { "cf_j_head", "cf_j_hand_L", "cf_j_hand_R", "cf_j_leg03_L", "cf_j_leg03_R" })
                    {
                        Vector3 p = Bone(c, bone).position;
                        if (any) b.Encapsulate(p); else b = new Bounds(p, Vector3.zero);
                        any = true;
                    }
                }
                if (!any) throw new ArgumentException("no hay personajes; indica focus");
                focus = b.center;
                radius = b.extents.magnitude + 0.2f;
            }
            if (a.ContainsKey("radius")) radius = Mathf.Max(0.05f, Num(a["radius"]));
            float yaw = Num(Str(a, "yaw"));
            Camera cam = St.cameraCtrl.mainCmaera;
            float dist = radius / Mathf.Sin(cam.fieldOfView * 0.5f * Mathf.Deg2Rad);
            Quaternion[] views = {
                Quaternion.Euler(5f, yaw + 180f, 0f), Quaternion.Euler(5f, yaw - 90f, 0f),
                Quaternion.Euler(5f, yaw, 0f), Quaternion.Euler(89f, yaw + 180f, 0f) };
            Vector3 oldPos = cam.transform.position;
            Quaternion oldRot = cam.transform.rotation;
            RenderTexture rt = RenderTexture.GetTemporary(n, n, 24);
            RenderTexture oldTarget = cam.targetTexture, oldActive = RenderTexture.active;
            int oldMask = cam.cullingMask;
            Texture2D tex = new Texture2D(n * 2, n * 2, TextureFormat.RGB24, false);
            try
            {
                cam.cullingMask = oldMask & ~LayerMask.GetMask("Studio/Col", "Studio/Select");
                cam.targetTexture = rt;
                for (int i = 0; i < 4; i++)
                {
                    cam.transform.rotation = views[i];
                    cam.transform.position = focus - views[i] * Vector3.forward * dist;
                    cam.Render();
                    RenderTexture.active = rt;
                    tex.ReadPixels(new Rect(0, 0, n, n), (i % 2) * n, (1 - i / 2) * n);
                }
                tex.Apply();
                return Convert.ToBase64String(tex.EncodeToJPG(88));
            }
            finally
            {
                cam.transform.position = oldPos;
                cam.transform.rotation = oldRot;
                cam.targetTexture = oldTarget;
                cam.cullingMask = oldMask;
                RenderTexture.active = oldActive;
                RenderTexture.ReleaseTemporary(rt);
                Destroy(tex);
            }
        });
    }

    // ---------------------------------------------------------------- utilidades

    static ObjectCtrlInfo GetObj(Args a)
    {
        ObjectCtrlInfo o;
        if (!St.dicObjectCtrl.TryGetValue(Int(a, "id"), out o)) throw new ArgumentException("no hay objeto con id " + a["id"]);
        return o;
    }

    static OCIChar GetChar(Args a)
    {
        OCIChar c = GetObj(a) as OCIChar;
        if (c == null) throw new ArgumentException("el objeto " + a["id"] + " no es un personaje");
        return c;
    }

    static bool Matches(string text, Args a)
    {
        string q;
        if (!a.TryGetValue("query", out q)) return true;
        foreach (string word in q.Split(new char[] { ' ' }, StringSplitOptions.RemoveEmptyEntries))
            if (text.IndexOf(word, StringComparison.OrdinalIgnoreCase) < 0) return false;
        return true;
    }

    static object Page(List<object> all, Args a)
    {
        int off = Mathf.Clamp(Int(a, "offset"), 0, all.Count);
        int lim = Mathf.Clamp(Int(a, "limit"), 1, 200);
        Obj r = new Obj();
        r["total"] = all.Count;
        r["results"] = all.GetRange(off, Math.Min(lim, all.Count - off));
        return r;
    }

    static object translator;
    static MethodInfo tryTranslate;
    static bool translatorLooked;

    // Usa las traducciones ya instaladas de XUnity.AutoTranslator, si existen.
    static string Translate(string s)
    {
        if (string.IsNullOrEmpty(s)) return "";
        try
        {
            if (!translatorLooked)
            {
                translatorLooked = true;
                Type t = Type.GetType("XUnity.AutoTranslator.Plugin.Core.AutoTranslator, XUnity.AutoTranslator.Plugin.Core");
                if (t != null)
                {
                    translator = t.GetProperty("Default").GetValue(null, null);
                    Type itf = t.Assembly.GetType("XUnity.AutoTranslator.Plugin.Core.ITranslator");
                    tryTranslate = itf.GetMethod("TryTranslate", new Type[] { typeof(string), typeof(string).MakeByRefType() });
                }
            }
            if (tryTranslate == null) return s;
            object[] p = { s, null };
            return (bool)tryTranslate.Invoke(translator, p) && p[1] != null ? (string)p[1] : s;
        }
        catch (Exception) { return s; }
    }

    static string Str(Args a, string k)
    {
        string v;
        if (!a.TryGetValue(k, out v) || v == "") throw new ArgumentException("falta el parametro " + k);
        return v;
    }

    static bool Flag(Args a, string k) { return a.ContainsKey(k) && a[k] == "1"; }

    static int Int(Args a, string k)
    {
        int v;
        if (!int.TryParse(Str(a, k), NumberStyles.Integer, CultureInfo.InvariantCulture, out v))
            throw new ArgumentException(k + " debe ser entero");
        return v;
    }

    static float Num(string s)
    {
        float v;
        if (!float.TryParse(s, NumberStyles.Float, CultureInfo.InvariantCulture, out v) || float.IsNaN(v) || float.IsInfinity(v))
            throw new ArgumentException("numero invalido: " + s);
        return v;
    }

    static Vector3 Vec(string s)
    {
        string[] p = s.Split(',');
        if (p.Length != 3) throw new ArgumentException("se esperaban 3 numeros: " + s);
        return new Vector3(Num(p[0]), Num(p[1]), Num(p[2]));
    }

    static string Json(object v)
    {
        StringBuilder sb = new StringBuilder();
        Write(sb, v);
        return sb.ToString();
    }

    static void Write(StringBuilder sb, object v)
    {
        if (v == null) sb.Append("null");
        else if (v is string) WriteString(sb, (string)v);
        else if (v is bool) sb.Append((bool)v ? "true" : "false");
        else if (v is int) sb.Append(((int)v).ToString(CultureInfo.InvariantCulture));
        else if (v is float)
        {
            float f = (float)v;
            sb.Append(float.IsNaN(f) || float.IsInfinity(f) ? "null" : Math.Round(f, 4).ToString("0.####", CultureInfo.InvariantCulture));
        }
        else if (v is Vector3)
        {
            Vector3 p = (Vector3)v;
            Write(sb, new object[] { p.x, p.y, p.z });
        }
        else if (v is Obj)
        {
            sb.Append('{');
            bool first = true;
            foreach (KeyValuePair<string, object> kv in (Obj)v)
            {
                if (!first) sb.Append(',');
                first = false;
                WriteString(sb, kv.Key);
                sb.Append(':');
                Write(sb, kv.Value);
            }
            sb.Append('}');
        }
        else if (v is IEnumerable)
        {
            sb.Append('[');
            bool first = true;
            foreach (object o in (IEnumerable)v)
            {
                if (!first) sb.Append(',');
                first = false;
                Write(sb, o);
            }
            sb.Append(']');
        }
        else WriteString(sb, v.ToString());
    }

    static void WriteString(StringBuilder sb, string s)
    {
        sb.Append('"');
        foreach (char c in s)
        {
            if (c == '"' || c == '\\') sb.Append('\\').Append(c);
            else if (c < 32 || c == '\u2028' || c == '\u2029') sb.Append("\\u").Append(((int)c).ToString("x4"));
            else sb.Append(c);
        }
        sb.Append('"');
    }
}
