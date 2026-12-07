"""video-remake 公共部分：工程文件、ffmpeg、出图通道、禁词与磁盘门禁。脚本都在工程根目录跑。"""
import json, math, os, re, shlex, shutil, subprocess, sys
from pathlib import Path

try:
    from PIL import Image, ImageDraw, ImageFont, ImageOps
except ImportError:
    sys.exit("缺 Pillow：pip3 install -r <本 skill>/requirements.txt")

SKILL = Path(__file__).resolve().parent.parent
ROOT = Path.cwd()
FPS = 24                              # 工程里一律 24 帧/秒：原片先转成它，各段生成后也对齐到它
MIN_LEN, MAX_LEN = 124, 362           # 只在用本地 H3（带白模）时检查：训练区间（约 5–15 秒），帧数是 17k+5
MAX_IMAGES = 5                        # Codex 一次最多看 5 张图
MIN_DISK_GB = 20.0                    # 磁盘可用空间硬红线（GiB）
RIGHTS = {"own", "licensed", "public-domain", "study-only"}
OK_JOB = re.compile(r"^[A-Za-z0-9_-]+$")
IMAGE_PROVIDERS = ("codex", "mcp", "command")

# 禁词（粉尘/光束/雾气类词会在 Veo / 视频模型里出白烟雾瑕疵）；前置否定词（no haze / 无雾气）放行
_NEG_PREFIX = r"(?<!no\s)(?<!without\s)(?<!zero\s)(?<!无)(?<!不含)(?<!禁止)"
FORBIDDEN_ATMOSPHERE = [
    ("dust motes", re.compile(_NEG_PREFIX + r"\bdust\s+motes?\b", re.I)),
    ("floating particles", re.compile(_NEG_PREFIX + r"\bfloating\s+particles?\b", re.I)),
    ("sunbeam", re.compile(_NEG_PREFIX + r"\bsunbeams?\b", re.I)),
    ("light rays", re.compile(_NEG_PREFIX + r"\blight\s+rays?\b", re.I)),
    ("volumetric light", re.compile(_NEG_PREFIX + r"\bvolumetric\s+light(?:ing|s)?\b", re.I)),
    ("haze", re.compile(_NEG_PREFIX + r"\bhaz(?:e|y)\b", re.I)),
    ("mist", re.compile(_NEG_PREFIX + r"\bmist(?:y)?\b", re.I)),
    ("fog", re.compile(_NEG_PREFIX + r"\bfog(?:gy)?\b", re.I)),
    ("smoke", re.compile(_NEG_PREFIX + r"\bsmok(?:e|y)\b", re.I)),
    ("pollen", re.compile(_NEG_PREFIX + r"\bpollen\b", re.I)),
    ("尘埃/粉尘", re.compile(_NEG_PREFIX + r"(?:尘埃|粉尘|漂浮颗粒|飘浮颗粒)")),
    ("光柱/丁达尔", re.compile(_NEG_PREFIX + r"(?:光柱|丁达尔|体积光)")),
    ("雾气/烟雾", re.compile(_NEG_PREFIX + r"(?:雾气|薄雾|烟雾)")),
]


def find_forbidden_words(text):
    """扫描单段文本中的粉尘/光束/雾气禁词（忽略 no haze / 无雾气 等显式否定）。返回命中标签列表。"""
    if not text or not isinstance(text, str):
        return []
    hits = []
    for label, pat in FORBIDDEN_ATMOSPHERE:
        if pat.search(text):
            hits.append(label)
    return hits


def check_forbidden_prompts(world=None, plan_data=None, extra=None, allow=False):
    """全通道禁词门禁：同时覆盖 art.py（定妆/关键帧）、segs.py、gen_h3.py、gen_colab_h3.py。"""
    if allow or flag("--allow-atmosphere-words"):
        return
    P = load("project.json", need=False) or {}
    if P.get("allow_atmosphere_words"):
        return
    found = []
    def scan(where, val):
        h = find_forbidden_words(val)
        if h:
            found.append((where, h))
    if world:
        for k in ("setting", "style"):
            scan(f"world.{k}", world.get(k))
        for sk, sv in (world.get("styles") or {}).items():
            scan(f"world.styles.{sk}", sv)
        hero = world.get("hero") or {}
        scan("world.hero.now", hero.get("now"))
        pl = world.get("product_lock") or {}
        for pk in ("name", "structure", "pattern", "backing", "hardware", "notes"):
            scan(f"world.product_lock.{pk}", pl.get(pk))
        sl = world.get("scene_lock") or {}
        for sk in ("lighting", "decor", "notes"):
            scan(f"world.scene_lock.{sk}", sl.get(sk))
        for cid, c in (world.get("cast") or {}).items():
            scan(f"world.cast.{cid}.desc", c.get("desc"))
            scan(f"world.cast.{cid}.style", c.get("style"))
    if plan_data:
        for k in plan_data.get("keys") or []:
            scan(f"plan.keys[f{k.get('f')}].edit", k.get("edit"))
            scan(f"plan.keys[f{k.get('f')}].style", k.get("style"))
        for s in plan_data.get("segments") or []:
            for field in ("desc", "cam", "style"):
                scan(f"plan.segments[{s.get('id')}].{field}", s.get(field))
    for where, val in (extra or []):
        scan(where, val)
    if found:
        lines = ["发现视频/出图禁词（粉尘/光束/雾气类词容易出白烟雾废片），已阻断："]
        for where, h in found:
            lines.append(f"  - {where}: {', '.join(h)}")
        lines.append("请删掉上述词汇（或改写为洁净空气描述）；若创意上确需雾/烟效果，在 project.json 写 \"allow_atmosphere_words\": true 或传 --allow-atmosphere-words。")
        sys.exit("\n".join(lines))


def product_lock_text(world, compact=False):
    """把 world.json 的 product_lock 渲染成强制跨镜头一致的商品形态硬约束文本。"""
    pl = (world or {}).get("product_lock") or {}
    if not pl:
        return ""
    parts = []
    if pl.get("name"): parts.append(f"Product: {pl['name']}")
    if pl.get("structure"): parts.append(f"Header & structure: {pl['structure']}")
    if pl.get("pattern"): parts.append(f"Pattern & material: {pl['pattern']}")
    if not compact and pl.get("backing"): parts.append(f"Backing: {pl['backing']}")
    if pl.get("hardware"): parts.append(f"Hardware: {pl['hardware']}")
    if pl.get("notes"): parts.append(str(pl["notes"]))
    body = "; ".join(parts)
    forbid = pl.get("forbid")
    if compact:
        out = f"Maintain exact product consistency ({body})." if body else ""
        if forbid: out = (out + f" Strictly avoid {forbid}.").strip()
        return out
    out = f"PRODUCT CONSISTENCY LOCK (MUST MATCH IDENTICALLY ACROSS ALL SHOTS): {body}." if body else ""
    if forbid:
        out = (out + f" STRICTLY FORBIDDEN product errors (replace completely even if present in original frame): {forbid}.").strip()
    return out


def scene_lock_text(world):
    """把 world.json 的 scene_lock 渲染成跨镜头一致的场景软装与光影约束文本。"""
    sl = (world or {}).get("scene_lock") or {}
    if not sl:
        return ""
    parts = []
    if sl.get("lighting"): parts.append(f"Lighting & wall tone: {sl['lighting']}")
    if sl.get("decor"): parts.append(f"Consistent room decor: {sl['decor']}")
    if sl.get("notes"): parts.append(str(sl["notes"]))
    return f"SCENE & DECOR CONSISTENCY LOCK: {'; '.join(parts)}." if parts else ""


def check_disk_space(path=None, min_gb=None):
    """磁盘可用空间门禁：低于 20 GiB 时停下提醒清理或换外置盘（可通过 --allow-low-disk 或 VIDEO_REMAKE_ALLOW_LOW_DISK=1 放行）。"""
    if flag("--allow-low-disk") or os.environ.get("VIDEO_REMAKE_ALLOW_LOW_DISK") == "1":
        return
    limit = float(os.environ.get("VIDEO_REMAKE_MIN_DISK_GB", MIN_DISK_GB)) if min_gb is None else float(min_gb)
    target = Path(path or ROOT).resolve()
    while not target.exists() and target.parent != target:
        target = target.parent
    free_gb = shutil.disk_usage(target).free / (1024 ** 3)
    if free_gb < limit:
        sys.exit(f"磁盘可用空间不足：{target} 所在分区仅剩 {free_gb:.1f} GiB（红线 {limit:.0f} GiB）。"
                 "请先清理空间或把工程目录建到外置盘；确认强行继续可传 --allow-low-disk。")


def align_h3_frames(n):
    """MiniMax H3 24fps 时间网格硬约束：向上对齐到 17k + 5（如 22/39/56/73/90/107/124）。"""
    n = max(22, int(n))
    return n + (5 - n % 17) % 17


def aspect_ratio_label(W, H):
    """把工程宽高映射为 MCP / 平台常用比例枚举（16:9 / 9:16 / 4:3 / 3:4 / 1:1）。"""
    r = W / H
    choices = [("16:9", 16 / 9), ("9:16", 9 / 16), ("4:3", 4 / 3), ("3:4", 3 / 4), ("1:1", 1.0)]
    best, diff = min(((name, abs(r - val)) for name, val in choices), key=lambda x: x[1])
    if diff <= 0.12:
        return best
    g = math.gcd(W, H)
    return f"{W // g}:{H // g}"


def next_version_path(path):
    """绝不覆盖已有交付物：path 不存在时直接返回，否则按 _v2 / _v3 ... 递增。"""
    p = Path(path)
    if not p.exists():
        return p
    v = 2
    while True:
        cand = p.with_name(f"{p.stem}_v{v}{p.suffix}")
        if not cand.exists():
            return cand
        v += 1


def h3_prompt_for(s, world, fps=FPS):
    """MiniMax H3 专用首尾帧提示词格式（<Picture 1>/<Picture 2> + integrated_multimodal_description）。"""
    T = (s["len"] - 1) / fps
    stl = s.get("style")
    style = world.get("styles", {}).get(stl, stl) if stl else world["style"]
    cam = s.get("cam", "The camera move is fast, smooth and continuous.")
    sound = s.get("sound", world.get("sound", "Natural ambience that fits the scene."))
    keep_scene = s.get("keep_scene", world.get("keep_scene"))
    return (
        "For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced. "
        f"At {T:.2f} seconds into the target video, <Picture 2> (from [Shot 1]) is fully referenced.\n\n"
        f"integrated_multimodal_description: [Shot 1] {style}. One continuous unbroken shot with no cuts. "
        f"The video begins exactly from <Picture 1> and ends exactly on <Picture 2>. "
        f"{cam} {s.get('desc', '')} "
        "People, costumes, props and buildings keep the look they have in <Picture 1> and <Picture 2>. Nobody speaks. "
        + ("The location, background, light and every object stay exactly as they are; only the people are new. " if keep_scene else "") +
        "No subtitles, captions, logos, watermarks or on-screen text of any kind appear.\n\n"
        f"overall_soundscape: {sound}\n\nnon_diegetic_music: N/A"
    ).replace("  ", " ")


def config_path():
    return Path(os.environ.get("VIDEO_REMAKE_CONFIG") or Path.home() / ".config/video-remake/config.json")


def config():
    p = config_path()
    return json.loads(p.read_text()) if p.exists() else {}


def load(name, need=True):
    p = ROOT / name
    if not p.exists():
        if need: sys.exit(f"工程里没有 {name}（在工程根目录跑；格式见 references/config.md）")
        return None
    try: return json.loads(p.read_text())
    except ValueError as e: sys.exit(f"{name} 不是合法 JSON：{e}")


def project():
    P = load("project.json")
    if P.get("source_rights") not in RIGHTS:
        sys.exit(f"project.json 的 source_rights 要写 {' / '.join(sorted(RIGHTS))} 之一（问过用户再写）")
    return P


def size(P=None):
    W, H = (P or project()).get("size", [1024, 576])
    if W % 32 or H % 32: sys.exit(f"project.json 的 size {W}x{H} 要是 32 的倍数")
    return W, H


BUILTIN_ENGINES = ("h3", "colab-h3", "opendesign", "manual")


def engine(need=True):
    """用什么生成视频。skill 不绑定任何一家：project.json 的 engine（或用户配置的 default_engine）写名字。
      manual      什么平台都行（含 Agent 调 flow-mcp / pika / renoise MCP）：导出每段的包和 manifest.json，放回后自动对齐
      <自己起的名>  用户配置 engines.<名字>.command 里的一条命令（任何平台的接口、本地模型）
      colab-h3    批量调用本机 Colab MiniMax H3 调度器（纯首尾帧 FLF2V，不吃白模和锚点，一次开机跑整批）
      h3          自带的适配：用户自己部署的 MiniMax H3（ComfyUI），吃控制视频和段内锚点
      opendesign  自带的适配：Open Design 媒体接口上的视频模型
    → {"name", "type", "control"（吃不吃控制视频）, "anchors"（吃不吃段内锚点）, ...用户配置里的项}；还没定时 need=False 返回 None。"""
    c = config(); custom = c.get("engines", {})
    name = os.environ.get("VIDEO_REMAKE_ENGINE") or (load("project.json", need=False) or {}).get("engine") or c.get("default_engine")
    if not name:
        if not need: return None
        sys.exit("还没定用什么生成视频。问用户，然后写进 project.json 的 engine（或 configure.py --default-engine）：\n"
                 "  manual      什么平台都行（含 flow-mcp / pika / renoise MCP）：导出每段的包与 manifest.json，放回后对齐\n"
                 "  <名字>      你自己接的平台或本地模型：configure.py --engine <名字> --command '...'\n"
                 "  colab-h3    Colab MiniMax H3 批量调度（纯首尾帧 FLF2V，一次开机跑整批）\n"
                 "  h3          自己部署的 MiniMax H3（ComfyUI，带白模与段内锚点）\n"
                 "  opendesign  Open Design 媒体接口\n"
                 + (f"  已经配置过的：{', '.join(custom)}\n" if custom else "") + "细节见 references/engines.md")
    if name in custom:
        e = {"jobs": 1, **custom[name], "name": name, "type": "command"}
        if not e.get("command"): sys.exit(f"用户配置里 engines.{name} 没有 command（configure.py --engine {name} --command '...'）")
        e["control"] = "{control}" in e["command"]; e["anchors"] = False
    elif name == "colab-h3":
        e = {**c.get("colab_h3", {}), "name": "colab-h3", "type": "colab-h3", "control": False, "anchors": False}
    elif name in BUILTIN_ENGINES:
        e = {"name": name, "type": name, "control": name == "h3", "anchors": name == "h3"}
    else:
        sys.exit(f"project.json 的 engine 写的是 {name}：自带的有 {' / '.join(BUILTIN_ENGINES)}，"
                 f"用户配置里的有 {', '.join(custom) or '（还没有）'}。接别的平台：configure.py --engine {name} --command '...'")
    return e


def plan():
    """plan.json：segments（分段）+ keys（关键帧）。检查相邻两段共用一帧；段的长度按所用的生成方式检查。"""
    D = load("plan.json"); segs = D["segments"]
    h3 = (engine(need=False) or {}).get("type") == "h3"
    for i, s in enumerate(segs):
        L = s["len"]
        if h3 and ((L - 5) % 17 or not MIN_LEN <= L <= MAX_LEN):
            sys.exit(f"段 {s['id']} 的 len={L}：用 H3 时要是 17k+5，且在 {MIN_LEN}–{MAX_LEN} 之间（124、141、158、175、192…）")
        if L < 12:
            sys.exit(f"段 {s['id']} 的 len={L}：太短了，至少 12 帧（半秒）")
        if i and s["start"] != segs[i - 1]["start"] + segs[i - 1]["len"] - 1 and not s.get("cut"):
            sys.exit(f"段 {s['id']} 的 start={s['start']}：一镜到底时要等于上一段最后一帧（{segs[i-1]['start'] + segs[i-1]['len'] - 1}），"
                     "这样两段共用一张关键帧、接缝看不出来；原片这里本来就是硬切的话写 \"cut\": true")
    return D


def keyname(f): return f"f{int(f):04d}"


def run(args, **kw):
    r = subprocess.run([str(a) for a in args], capture_output=True, text=True, **kw)
    if r.returncode != 0: sys.exit(f"命令失败：{' '.join(str(a) for a in args)[:200]}\n{r.stderr.strip()[-800:]}")
    return r.stdout


def ffmpeg(*args): return run(["ffmpeg", "-v", "error", "-y", *args])


def probe(path):
    """不依赖 ffprobe：从 ffmpeg -i 的输出里读时长、尺寸、帧率"""
    t = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(path)], capture_output=True, text=True).stderr
    d = re.search(r"Duration: (\d+):(\d+):([\d.]+)", t); v = re.search(r"Video:.*? (\d{2,5})x(\d{2,5})[ ,].*?([\d.]+) fps", t)
    if not d or not v: sys.exit(f"读不出视频信息：{path}")
    return {"duration": int(d[1]) * 3600 + int(d[2]) * 60 + float(d[3]), "w": int(v[1]), "h": int(v[2]), "fps": float(v[3]),
            "audio": "Audio:" in t}


# ---------- 字体 / 拼图 ----------
FONTS = ["/System/Library/Fonts/Hiragino Sans GB.ttc", "/System/Library/Fonts/PingFang.ttc",
         "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
         "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc", "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc"]


def font(px):
    for f in FONTS:
        if Path(f).exists():
            try: return ImageFont.truetype(f, px)
            except OSError: pass
    return ImageFont.load_default()


def sheet(rows, out, cell_w=384, title=None):
    """rows: [[(图片路径或 None, 标签), ...], ...] → 一张检验拼图"""
    rows = [r for r in rows if r]
    if not rows: return
    first = next((Image.open(p) for r in rows for p, _ in r if p and Path(p).exists()), None)
    if first is None: return
    ch = round(cell_w * first.height / first.width); lab = 22; cols = max(len(r) for r in rows); top = 30 if title else 0
    S = Image.new("RGB", (cols * cell_w, top + len(rows) * (ch + lab)), (18, 18, 18)); d = ImageDraw.Draw(S); f = font(15)
    if title: d.text((8, 5), title, fill=(255, 220, 120), font=font(18))
    for y, r in enumerate(rows):
        for x, (p, t) in enumerate(r):
            if p and Path(p).exists():
                S.paste(ImageOps.fit(Image.open(p).convert("RGB"), (cell_w, ch), Image.LANCZOS), (x * cell_w, top + y * (ch + lab)))
            d.text((x * cell_w + 5, top + y * (ch + lab) + ch + 2), t, fill=(230, 230, 230), font=f)
    Path(out).parent.mkdir(parents=True, exist_ok=True); S.save(out, quality=88)


# ---------- 出图 ----------
def model_canvas(W, H):
    """图像模型稳定支持的画布：横 3:2、竖 2:3、方 1:1。挑离目标比例最近的"""
    a = W / H
    return (1536, 1024) if a > 1.2 else (1024, 1536) if a < 0.83 else (1024, 1024)


def pad_to_canvas(src, dst, W, H):
    """把一帧补成模型画布的比例（镜像补边），出图后再把补的边裁掉 —— 这样画面里每样东西的位置和原帧对得上，控制视频才贴得住"""
    cw, ch = model_canvas(W, H); im = Image.open(src).convert("RGB").resize((W, H), Image.LANCZOS)
    if W / H < cw / ch: nw, nh = round(H * cw / ch), H
    else: nw, nh = W, round(W * ch / cw)
    C = Image.new("RGB", (nw, nh)); x0, y0 = (nw - W) // 2, (nh - H) // 2
    C.paste(im, (x0, y0))
    if x0:
        C.paste(ImageOps.mirror(im).crop((W - x0, 0, W, H)), (0, 0)); C.paste(ImageOps.mirror(im).crop((0, 0, nw - W - x0, H)), (x0 + W, 0))
    if y0:
        C.paste(ImageOps.flip(im).crop((0, H - y0, W, H)), (0, 0)); C.paste(ImageOps.flip(im).crop((0, 0, W, nh - H - y0)), (0, y0 + H))
    Path(dst).parent.mkdir(parents=True, exist_ok=True); C.save(dst)


def crop_from_canvas(p, W, H):
    """出图结果（模型画布比例）→ 裁掉补边 → W×H"""
    im = Image.open(p).convert("RGB"); w, h = im.size
    if W / H < w / h: nw = round(h * W / H); im = im.crop(((w - nw) // 2, 0, (w - nw) // 2 + nw, h))
    else: nh = round(w * H / W); im = im.crop((0, (h - nh) // 2, w, (h - nh) // 2 + nh))
    im.resize((W, H), Image.LANCZOS).save(p)


def image_why(log):
    t = Path(log).read_text(errors="ignore") if Path(log).exists() else ""
    if "at capacity" in t: return "出图满载（Selected model is at capacity）：等一会儿再跑"
    if "num_last_images_to_include" in t: return "一次带的图超过 5 张"
    err = [l for l in t.splitlines() if "ERROR" in l or "error:" in l.lower()]
    return (err[-1] if err else t.strip().splitlines()[-1] if t.strip() else "没有输出")[:200]


def load_env_file(env_file=None):
    """从 env_file（chmod 600）读取 KEY=VALUE 注入子进程环境；不回显值。"""
    env = dict(os.environ)
    if env_file and Path(env_file).expanduser().exists():
        for m in re.finditer(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*['\"]?([^'\"\n]*)['\"]?\s*$",
                             Path(env_file).expanduser().read_text(encoding="utf-8"), re.M):
            env.setdefault(m[1], m[2])
    return env


def make_image(images, prompt, out, log, canvas):
    """出图（支持 codex / command / mcp）。images 为空 = 文生图；第一张是要改的图，后面是参考。
    out 写在工程目录里；旧文件先删，不会把上次的残留当成这次成功。"""
    conf = config().get("image", {}); prov = conf.get("provider", "codex")
    out = Path(out).resolve(); log = Path(log)
    out.parent.mkdir(parents=True, exist_ok=True); log.parent.mkdir(parents=True, exist_ok=True); out.unlink(missing_ok=True)
    if prov == "mcp":
        log.write_text("ERROR: 当前 image.provider=mcp，请用 art.py export 导出任务，由 Agent 调 flow-mcp / pika / renoise 出图后再跑 art.py ingest\n", encoding="utf-8")
        return False
    if prov == "command":
        cmd_tpl = conf.get("command", "")
        if not cmd_tpl:
            log.write_text("ERROR: image.provider=command 但未配置 image.command（configure.py --image-provider command --image-command '...'）\n", encoding="utf-8")
            return False
        pf = log.with_suffix(".prompt.txt"); pf.write_text(prompt, encoding="utf-8")
        v = {"prompt": prompt, "prompt_file": str(pf), "refs": ",".join(str(i) for i in images),
             "source": str(images[0]) if images else "", "width": str(canvas[0]), "height": str(canvas[1]), "out": str(out)}
        argv = [re.sub(r"\{(\w+)\}", lambda m: v[m[1]] if m[1] in v else m[0], a) for a in shlex.split(cmd_tpl)]
        env = load_env_file(conf.get("env_file"))
        with open(log, "w", encoding="utf-8") as lf:
            lf.write(f"[command] {argv[0]}\n[images] {[str(i) for i in images]}\n"); lf.flush()
            try:
                r = subprocess.run(argv, cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=lf, stderr=subprocess.STDOUT).returncode
            except OSError as e:
                lf.write(f"ERROR: 出图命令启动失败：{e}\n"); return False
        return r == 0 and out.exists() and out.stat().st_size > 0
    full = (f"{prompt}\n\nUse the image generation tool. Output size {canvas[0]}x{canvas[1]}. "
            f"Save the final image file as {out.relative_to(ROOT)} in the current directory (copy or move it there), then reply with just the path.")
    extra_args = list(conf.get("extra_args") or [])
    models = [conf.get("model", "")] + [m for m in conf.get("fallback_models", []) if m]
    for m in models:
        args = ["codex", "exec", "-s", "workspace-write", "--skip-git-repo-check"] + extra_args + (["-m", m] if m else [])
        for f in images[:MAX_IMAGES]: args += ["-i", str(f)]
        args.append("-")
        for _ in range(2):
            with open(log, "w", encoding="utf-8") as lf:
                lf.write(f"[prompt]\n{full}\n[images] {[str(i) for i in images]}\n"); lf.flush()
                try: subprocess.run(args, input=full, text=True, cwd=ROOT, stdout=lf, stderr=subprocess.STDOUT)
                except FileNotFoundError: lf.write("ERROR: 没装 codex CLI\n"); return False
            if out.exists(): return True
            if "at capacity" not in image_why(log): return False
    return False


def opt(name, default=None):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


def flag(name): return name in sys.argv


def only():
    return set(opt("--only", "").split(",")) - {""}
