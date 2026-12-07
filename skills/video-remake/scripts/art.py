#!/usr/bin/env python3
"""美术：定妆图 + 关键帧重绘（支持 Codex CLI / MCP 导出回收 / 自定义命令）。在工程根目录跑。

  python3 art.py cast [--only emperor,arrow] [--jobs 3]     world.json 里每个角色/道具/场景出一张定妆图 → cast/<id>.png
  python3 art.py keys [--only 0,140] [--jobs 4] [--dry]      plan.json 里每个关键帧：原帧 → 新世界观的同构图帧 → keys/new/fNNNN.png
  python3 art.py export [--only ...] [--pad]                 导出 MCP 生图任务清单 qc/art_tasks.json（默认不垫 3:2 边，按工程原比例给 flow-mcp / pika / renoise）
  python3 art.py ingest [--only ...]                         把 MCP 落盘到 keys/raw/ 或 cast/ 的图校验比例、裁切/贴回背景并刷新检验拼图
  python3 art.py sheet                                       检验拼图 qc/cast.jpg、qc/keys.jpg（上原片、下新帧）

关键帧重绘的原则：机位、透视、每样东西的位置和轮廓都不动，只把"它是什么"换掉。这样原片的深度图还能贴住新画面。
已有结果不重做；要重做先删文件，或 --redo。
"""
import concurrent.futures as cf, hashlib, json, shutil, sys
from pathlib import Path
from PIL import Image, ImageOps
from common import (ROOT, load, plan, project, size, keyname, make_image, image_why, model_canvas,
                    pad_to_canvas, crop_from_canvas, sheet, opt, flag, only, ffmpeg,
                    aspect_ratio_label, check_forbidden_prompts, product_lock_text, scene_lock_text)

P = project(); W, H = size(P); WORLD = load("world.json")
CAST = WORLD.get("cast", {})
NO_TEXT = "No text, no captions, no logos, no watermarks, no borders."


def style_for(key=None):
    """整片一个画风；关键帧可以用 style 字段单独指定（穿越画风的片子每个关键帧一种）"""
    s = (key or {}).get("style")
    if s: return WORLD.get("styles", {}).get(s, s)
    return WORLD["style"]


def cast_prompt(cid, c):
    kind = c.get("kind", "character")
    if kind == "prop":
        return (f"Create a prop design sheet on a plain light-grey studio background: {c['desc']} "
                f"Show the same single prop in three views side by side: side view, three-quarter view, and seen from directly behind. "
                f"Visual style: {c.get('style') or WORLD['style']}. Consistent design in all three views. {NO_TEXT}")
    if kind == "set":
        return (f"Create a film set design sheet (场景定妆): {c['desc']} "
                f"Show the same set twice side by side: on the left a wide view from the front at eye level, as an approaching camera would see it, "
                f"on the right a three-quarter view from one side. Same architecture, furniture, colours and materials in both. There are no people in it. "
                f"Visual style: {c.get('style') or WORLD['style']}. {NO_TEXT}")
    return (f"Create a character costume-and-makeup test sheet (定妆照) on a plain light-grey studio background: {c['desc']} "
            f"This is a fictional character, not a real person. Show the same character twice side by side: on the left a waist-up portrait facing the camera, "
            f"on the right a full-body three-quarter view. Same face, hair, costume and props in both. "
            f"Visual style: {c.get('style') or WORLD['style']}. {NO_TEXT}")


def do_cast(cid):
    c = CAST[cid]; out = ROOT / f"cast/{cid}.png"
    if out.exists() and not flag("--redo"): return cid, "已有"
    canvas = (1536, 1024)
    ok = make_image([], cast_prompt(cid, c), out, ROOT / f"qc/log/cast_{cid}.log", canvas)
    return cid, "✓" if ok else "✗ " + image_why(ROOT / f"qc/log/cast_{cid}.log")


def key_refs(k):
    """收集这一帧应挂给生图模型的全部参考图路径（定妆 + 商品真图 + 场景图 + 前序定稿 chain_ref），自动去重。"""
    refs = []
    def add(p):
        p = Path(p)
        if not p.is_absolute(): p = ROOT / p
        s = str(p)
        if s not in refs: refs.append(s)
    for r in k.get("cast", []):
        if r in CAST: add(ROOT / f"cast/{r}.png")
    pl = WORLD.get("product_lock") or {}
    if pl and not k.get("no_product"):
        for r in (k.get("product_refs") if "product_refs" in k else pl.get("refs", [])):
            add(r)
    sl = WORLD.get("scene_lock") or {}
    if sl and not k.get("no_scene_decor"):
        for r in (k.get("scene_refs") if "scene_refs" in k else sl.get("refs", [])):
            add(r)
    for cf_num in k.get("chain_ref", []):
        cn = keyname(cf_num)
        raw_p, new_p = ROOT / f"keys/raw/{cn}.png", ROOT / f"keys/new/{cn}.png"
        add(raw_p if raw_p.exists() else new_p)
    return refs


def key_prompt(k, clay=False, padded=True):
    refs = [r for r in k.get("cast", []) if r in CAST]
    ref_txt = " ".join(f"Attached image {i + 2} is the design sheet of {CAST[r].get('name', r)}: wherever {CAST[r].get('name', r)} appears, "
                       f"match that design exactly (face, hair, costume, colours, materials)." for i, r in enumerate(refs))
    prod_txt = "" if k.get("no_product") else product_lock_text(WORLD)
    scene_txt = "" if k.get("no_scene_decor") else scene_lock_text(WORLD)
    chain_txt = (" Match exact colour temperature, wall tone, lighting, plaid scale, hardware and room decor from the attached prior approved keyframe reference(s)."
                 if k.get("chain_ref") else "")
    locks_txt = " ".join(x for x in (prod_txt, scene_txt) if x)
    if locks_txt: locks_txt += " "
    if k.get("recompose"):
        # 这一帧的动作在新世界里和原片不是一回事（甩飞镖 → 拉弓）：不锁构图，只借原帧的视线方向和光线，前景重新摆。
        # 白模贴不住这种帧，所以只适合放在段的首帧，或者不用控制视频的时候。
        return (
            "Create a NEW frame of a continuous video shot. The first attached image is the original frame at this moment: take from it only the direction the camera "
            "is looking, the horizon, the lens and the light. The foreground action is staged afresh as described below; do not copy the original foreground. "
            f"World: {WORLD['setting']} Visual style: {style_for(k)}. "
            + ("The pale grey clay statues in the first image only mark where the original people stood: ignore their poses, and no statue, clay or grey figure may remain. " if clay else "") +
            f"{locks_txt}Staging of this frame: {k['edit']} "
            f"{ref_txt}{chain_txt} "
            "Nothing from the original era may appear: " + WORLD.get("purge", "no modern objects") + ". "
            + ("Keep everything important away from the far left and right edges: they will be cropped off. " if padded else "") +
            f"{NO_TEXT}"
        ).replace("  ", " ")
    hero = WORLD.get("hero")
    hero_txt = (f"The object the camera is following ({hero['was']}) becomes {hero['now']} — at the same position, the same size on screen and the same direction of travel. "
                if hero and not k.get("no_hero") else "")
    pad_txt = "The thin strips at the very edges of the first image are mirrored padding: just continue the scene naturally there. " if padded else ""
    return (
        "EDIT the first attached image; do not create a new composition. It is one frame of a continuous video shot. "
        f"Re-imagine the whole frame in this world: {WORLD['setting']} "
        f"Visual style: {style_for(k)}. "
        "KEEP EXACTLY as in the first image: the camera position, lens, perspective lines and horizon; the position, size, pose, silhouette and "
        "facing direction of every person and every object; the depth layout (what is near, what is far); the direction of light; and any motion blur or speed streaks. "
        "Nothing moves, nothing is added in empty areas (unless explicitly requested by Scene & Decor Lock), nothing is removed — each thing stays where it is and turns into its counterpart in the new world. "
        f"{hero_txt}"
        f"{locks_txt}"
        f"{CLAY_TXT if clay else ''}"
        f"What changes in this frame: {k['edit']} "
        f"{ref_txt}{chain_txt} "
        "Everything from the original era must be gone: " + WORLD.get("purge", "no modern objects") + ". "
        f"{pad_txt}"
        f"{NO_TEXT}"
    ).replace("  ", " ")


def clay_frame(f, require=False):
    """原帧里的人 → 灰模（灰色雕像：只剩姿势和朝向，没有颜色，脸模糊到认不出）。
    优先使用已由本机 control.py local-clay 预生成的 keys/clay/fNNNN.png；否则使用 ctrl/people.mp4 + ctrl/depth.mp4 实时合成。
    当 require=True（标了 has_person 且 world.people=clay）却缺失灰模时硬拦截报错，绝不静默外传原片真人。"""
    n = keyname(f)
    pre = ROOT / f"keys/clay/{n}.png"
    if WORLD.get("people", "clay") == "clay" and pre.exists():
        return pre
    pm, dm = ROOT / "ctrl/people.mp4", ROOT / "ctrl/depth.mp4"
    if WORLD.get("people", "clay") != "clay":
        return None
    if not pm.exists() or not dm.exists():
        if require:
            sys.exit(f"关键帧 {n} 标了 has_person=true 且 world.people='clay'，但缺少灰模 {pre.relative_to(ROOT)}（也无 ctrl/people.mp4 + ctrl/depth.mp4）。"
                     f"为防止原片真人外传，已拦截：请先跑 control.py local-clay --only {f}（或 control.py people）。")
        return None
    import numpy as np
    from PIL import Image, ImageFilter
    t = ROOT / "keys/clay"; t.mkdir(parents=True, exist_ok=True)
    mp, dp = t / f"{n}_mask.png", t / f"{n}_depth.png"
    ffmpeg("-i", pm, "-vf", f"select=eq(n\\,{f})", "-frames:v", "1", mp); ffmpeg("-i", dm, "-vf", f"select=eq(n\\,{f})", "-frames:v", "1", dp)
    src = Image.open(ROOT / f"keys/src/{n}.png").convert("RGB").resize((W, H))
    mask = Image.open(mp).convert("L").resize((W, H)); m = np.asarray(mask, np.float32) / 255
    if m.mean() < 0.002:
        if require:
            sys.exit(f"关键帧 {n} 标了 has_person=true，但人物遮罩为空（{m.mean()*100:.2f}%）：疑似漏检，请先用 control.py local-clay --quality hd --only {f} 重生成灰模。")
        return None                      # 这一帧里没有人
    d = np.asarray(Image.open(dp).convert("L").resize((W, H)).filter(ImageFilter.GaussianBlur(2)), np.float32) / 255
    inside = m > 0.5
    # 灰色雕像：留下原片人物的明暗（看得出姿势、手、朝向），去掉颜色，再按人物大小模糊 —— 脸只剩一团影子，认不出是谁
    r = float(np.clip(0.022 * np.sqrt(inside.sum()), 3, 14))
    g = np.asarray(src.convert("L").filter(ImageFilter.GaussianBlur(r)), np.float32) / 255
    lo, hi = np.percentile(g[inside], [2, 98]); g = np.clip((g - lo) / max(hi - lo, 0.05), 0, 1)
    lo, hi = np.percentile(d[inside], [2, 98]); d = np.clip((d - lo) / max(hi - lo, 0.02), 0, 1)
    gy, gx = np.gradient(d); k = 18.0                      # 深度当高度场，加一点浮雕感
    nx, ny, nz = -gx * k, -gy * k, np.ones_like(d); ln = np.sqrt(nx * nx + ny * ny + nz * nz)
    relief = np.clip((nx * -0.45 + ny * -0.55 + nz * 0.70) / ln, 0, 1)
    shade = 0.34 + 0.50 * g + 0.14 * relief
    clay = np.stack([shade * 232, shade * 229, shade * 222], -1)
    soft = np.asarray(mask.filter(ImageFilter.GaussianBlur(1.5)), np.float32)[..., None] / 255
    soft = np.where(m[..., None] > 0.5, np.maximum(soft, 0.999), soft)
    out = np.asarray(src, np.float32) * (1 - soft) + clay * soft
    o = t / f"{n}.png"; Image.fromarray(out.clip(0, 255).astype("uint8")).save(o)
    return o


def paste_scene_back(f, out):
    """场景不动、只换人：重绘结果只留人物遮罩（放大一圈）里面的部分，外面贴回原帧，保证背景和原片一个像素不差"""
    from PIL import Image, ImageFilter
    mp = ROOT / f"keys/clay/{keyname(f)}_mask.png"
    if not mp.exists(): return
    g = int(WORLD.get("mask_grow", 24))
    m = Image.open(mp).convert("L").resize((W, H)).filter(ImageFilter.MaxFilter(2 * (g // 2) + 1)).filter(ImageFilter.MaxFilter(2 * (g // 2) + 1)).filter(ImageFilter.GaussianBlur(5))
    src = Image.open(ROOT / f"keys/src/{keyname(f)}.png").convert("RGB").resize((W, H))
    Image.composite(Image.open(out).convert("RGB"), src, m).save(out)


CLAY_TXT = ("Every person in the first image has been replaced by a pale grey clay statue with smoothed-out features: a placeholder that shows only the pose — "
            "where the body, head, arms, hands and fingers are and which way the person faces. It carries no identity, no colours and no costume to keep. "
            "Paint a complete new person of the new world over each statue, matching its pose exactly — the same head direction, the same arm and hand positions "
            "(an arm reaching toward the camera stays reaching toward the camera), the same size and place — with a newly invented face, hair and costume "
            "(or the design sheet's, where one is given for that person). No statue, clay or grey figure may remain anywhere. ")


def do_key(k):
    n = keyname(k["f"]); out = ROOT / f"keys/new/{n}.png"
    if out.exists() and not flag("--redo"): return n, "已有"
    src = ROOT / f"keys/src/{n}.png"
    if not src.exists(): return n, "✗ 没有原帧（先跑 prep.py keys）"
    clay = None if k.get("keep_people") else clay_frame(k["f"], require=bool(k.get("has_person")) and not k.get("recompose"))
    pad = ROOT / f"keys/pad/{n}.png"; pad_to_canvas(clay or src, pad, W, H)
    refs = [Path(r) for r in key_refs(k)]
    miss = [str(r.name) for r in refs if not r.exists()]
    if miss: return n, f"✗ 缺参考图 {miss}（先跑 art.py cast 或检查 product_lock/chain_ref）"
    raw = ROOT / f"keys/raw/{n}.png"
    ok = make_image([pad, *refs], key_prompt(k, bool(clay)), raw, ROOT / f"qc/log/key_{n}.log", model_canvas(W, H))
    if not ok: return n, "✗ " + image_why(ROOT / f"qc/log/key_{n}.log")
    out.parent.mkdir(parents=True, exist_ok=True); shutil.copy(raw, out); crop_from_canvas(out, W, H)
    if WORLD.get("keep_scene"): paste_scene_back(k["f"], out)
    return n, "✓"


def pool(fn, items, jobs):
    bad = 0
    with cf.ThreadPoolExecutor(jobs) as ex:
        for name, msg in ex.map(fn, items):
            print(f"  {name}: {msg}", flush=True); bad += msg.startswith("✗")
    return bad


def make_sheets():
    ids = [c for c in CAST if (ROOT / f"cast/{c}.png").exists()]
    if ids: sheet([[(ROOT / f"cast/{c}.png", CAST[c].get("label", c)) for c in ids[i:i + 3]] for i in range(0, len(ids), 3)], ROOT / "qc/cast.jpg", 640, "定妆图")
    ks = sorted(plan()["keys"], key=lambda k: k["f"]); rows = []
    for i in range(0, len(ks), 6):
        part = ks[i:i + 6]
        rows.append([(ROOT / f"keys/src/{keyname(k['f'])}.png", f"原片 f{k['f']} · {k['f'] / 24:.2f}s") for k in part])
        rows.append([(ROOT / f"keys/new/{keyname(k['f'])}.png", ("★ " if k.get("anchor") else "") + k.get("label", "")) for k in part])
    sheet(rows, ROOT / "qc/keys.jpg", 384, "关键帧：上 = 原片，下 = 重绘（★ = 段内锚点）")
    cl = [k for k in ks if (ROOT / f"keys/clay/{keyname(k['f'])}.png").exists()]
    if cl:
        rows = []
        for i in range(0, len(cl), 6):
            part = cl[i:i + 6]
            rows.append([(ROOT / f"keys/src/{keyname(k['f'])}.png", f"原片 f{k['f']}") for k in part])
            rows.append([(ROOT / f"keys/clay/{keyname(k['f'])}.png", "人换成灰模（出图模型看到的）") for k in part])
            rows.append([(ROOT / f"keys/new/{keyname(k['f'])}.png", "重绘") for k in part])
        sheet(rows, ROOT / "qc/people.jpg", 384, "人物灰模检验：出图模型只看到姿势，看不到原片的脸和衣服。逐张比一比重绘的姿势和原帧是否一致")
        print("人物灰模检验图：qc/people.jpg")
    pl = WORLD.get("product_lock") or {}
    if pl:
        pks = [k for k in ks if not k.get("no_product") and (ROOT / f"keys/new/{keyname(k['f'])}.png").exists()]
        if pks:
            prows = [[(ROOT / f"keys/new/{keyname(k['f'])}.png", f"f{k['f']} {k.get('label', '')}".strip()) for k in pks[i:i + 5]] for i in range(0, len(pks), 5)]
            pl_head = f"全片商品一致性巡检：{pl.get('name', '商品')} | 禁现：{pl.get('forbid', '旧结构')}"
            sheet(prows, ROOT / "qc/product_audit.jpg", 384, pl_head)
            print("商品一致性巡检板：qc/product_audit.jpg")
    print("检验图：qc/cast.jpg  qc/keys.jpg")


def do_export(O):
    """导出 MCP 生图任务清单 qc/art_tasks.json（默认不垫 3:2 边，按工程原比例出图给 flow-mcp / pika / renoise）。"""
    D = plan(); check_forbidden_prompts(world=WORLD, plan_data=D)
    use_pad = flag("--pad"); redo = flag("--redo"); ratio = aspect_ratio_label(W, H)
    tasks = []
    for cid, c in CAST.items():
        if O and cid not in O: continue
        out = ROOT / f"cast/{cid}.png"
        if out.exists() and not redo: continue
        prompt = cast_prompt(cid, c)
        tasks.append({"kind": "cast", "id": cid, "label": c.get("label", cid), "aspect_ratio": "16:9",
                      "width": 1536, "height": 1024, "padded": False, "source_image": None, "reference_images": [],
                      "prompt": prompt, "raw_out": str(out), "final_out": str(out),
                      "sig": hashlib.sha1(prompt.encode()).hexdigest()[:12]})
    for k in D["keys"]:
        n = keyname(k["f"])
        if O and str(k["f"]) not in O and n not in O: continue
        out = ROOT / f"keys/new/{n}.png"
        if out.exists() and not redo: continue
        src = ROOT / f"keys/src/{n}.png"
        if not src.exists(): sys.exit(f"缺少原帧 {src.relative_to(ROOT)}（先跑 prep.py keys）")
        clay = None if k.get("keep_people") else clay_frame(k["f"], require=bool(k.get("has_person")) and not k.get("recompose"))
        base = clay or src
        if use_pad:
            inp = ROOT / f"keys/pad/{n}.png"; pad_to_canvas(base, inp, W, H)
            cw, ch = model_canvas(W, H); ar = aspect_ratio_label(cw, ch)
        else:
            inp = base; cw, ch = W, H; ar = ratio
        refs = key_refs(k)
        prompt = key_prompt(k, bool(clay), padded=use_pad)
        tasks.append({"kind": "key", "id": n, "f": k["f"], "label": k.get("label", ""), "aspect_ratio": ar,
                      "width": cw, "height": ch, "padded": use_pad, "clay": bool(clay), "source_image": str(inp), "reference_images": refs,
                      "chain_ref": k.get("chain_ref", []),
                      "prompt": prompt, "raw_out": str(ROOT / f"keys/raw/{n}.png"), "final_out": str(out),
                      "sig": hashlib.sha1((prompt + str(inp) + "|".join(refs)).encode()).hexdigest()[:12]})
    out_json = ROOT / "qc/art_tasks.json"; out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps({"project_size": [W, H], "aspect_ratio": ratio, "padded": use_pad, "tasks": tasks}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已导出 {len(tasks)} 条出图任务 → {out_json.relative_to(ROOT)}（比例 {ratio}，垫边 {'开' if use_pad else '关'}）")


def _find_raw(stem_path):
    p = Path(stem_path)
    if p.exists(): return p
    for ext in (".png", ".jpg", ".jpeg", ".webp"):
        cand = p.with_suffix(ext)
        if cand.exists(): return cand
    return None


def do_ingest(O):
    """回收 MCP 落盘到 keys/raw/ 或 cast/ 的图片：校验比例、按需裁切并刷新检验拼图。"""
    D = plan(); manifest_p = ROOT / "qc/art_tasks.json"
    padded_map = {}
    if manifest_p.exists():
        m = json.loads(manifest_p.read_text(encoding="utf-8"))
        for t in m.get("tasks", []):
            padded_map[t["id"]] = bool(t.get("padded"))
    ingested, missing = 0, []
    for k in D["keys"]:
        n = keyname(k["f"])
        if O and str(k["f"]) not in O and n not in O: continue
        raw = _find_raw(ROOT / f"keys/raw/{n}.png")
        if not raw:
            if not (ROOT / f"keys/new/{n}.png").exists(): missing.append(n)
            continue
        out = ROOT / f"keys/new/{n}.png"; out.parent.mkdir(parents=True, exist_ok=True)
        im = Image.open(raw).convert("RGB"); rw, rh = im.size
        if padded_map.get(n):
            im.save(out); crop_from_canvas(out, W, H)
        else:
            if abs((rw / rh) - (W / H)) / (W / H) > 0.25:
                sys.exit(f"关键帧 {n} 比例错配：落盘图 {rw}x{rh}，工程目标 {W}x{H}（请按 {aspect_ratio_label(W, H)} 重新生成）")
            ImageOps.fit(im, (W, H), Image.LANCZOS).save(out)
        if WORLD.get("keep_scene"): paste_scene_back(k["f"], out)
        ingested += 1
        print(f"  ✓ {n} ← {raw.relative_to(ROOT)} ({rw}x{rh}) → {out.relative_to(ROOT)}")
    make_sheets()
    print(f"已回收 {ingested} 张关键帧" + (f"；尚缺 {missing}" if missing else "，全部就绪"))


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    O = only()
    if cmd == "cast":
        check_forbidden_prompts(world=WORLD)
        ids = [c for c in CAST if not O or c in O]
        bad = pool(do_cast, ids, int(opt("--jobs", "3"))); make_sheets(); sys.exit(1 if bad else 0)
    elif cmd == "keys":
        D = plan(); check_forbidden_prompts(world=WORLD, plan_data=D)
        ks = [k for k in D["keys"] if not O or str(k["f"]) in O]
        if flag("--dry"):
            for k in ks: print(f"--- f{k['f']}\n{key_prompt(k)}\n")
            sys.exit(0)
        bad = pool(do_key, ks, int(opt("--jobs", "4"))); make_sheets(); sys.exit(1 if bad else 0)
    elif cmd == "export": do_export(O)
    elif cmd == "ingest": do_ingest(O)
    elif cmd == "sheet": make_sheets()
    else: sys.exit(__doc__)
