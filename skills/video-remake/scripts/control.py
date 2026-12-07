#!/usr/bin/env python3
"""深度白模和抠人：要一台装了 Depth Anything 3 和 SAM3 的 ComfyUI（configure.py --host ...；不需要 H3 模型）。
控制视频：原片 → 深度图视频（"白模"：只留形体和运动，不带原片的颜色、材质、脸）。在工程根目录跑。

  python3 control.py depth [--res 756]      在 ComfyUI 机器上用 Depth Anything 3 把 ref/ref.mp4 整段转成深度 → ctrl/depth.mp4
  python3 control.py people [--what person:16] 在 ComfyUI 机器上用 SAM3 把人抠出来 → ctrl/people.mp4（白 = 人）。关键帧重绘前把人换成灰模用，也给"只换人"模式当遮罩
  python3 control.py local-clay [--only 2,32] [--quality hd|fast] [--device auto|mps|cpu] [--engine /path/to/depth_engine]
                                            免 ComfyUI！调用本机深度引擎（如 /Applications/深度视频转换器.app）对含人关键帧逐帧出高精灰模 → keys/clay/fNNNN.png + qc/local_clay_audit.jpg（自动拦截漏检）
  python3 control.py split                  按 plan.json 切成每段一个 → ctrl/<段>.mp4，并出检验图 qc/control.jpg（上原片、下白模）
  python3 control.py preview                原片 | 白模 左右对照视频 → qc/control_preview.mp4

人物不想被原片的发型、衣服轮廓框住时，在 plan.json 的段里写 "control_strength" 调低，或 "control_end" 让控制只管前半程去噪。
"""
import os, subprocess, sys, time
from pathlib import Path
from common import ROOT, FPS, project, size, plan, keyname, ffmpeg, probe, sheet, opt, flag, only, config
import h3_client as h3

DEFAULT_LOCAL_DEPTH_ENGINE = "/Applications/深度视频转换器.app/Contents/Resources/depth_engine/depth_engine"

P = project(); W, H = size(P)
JOB = P.get("job") or "vr_" + __import__("hashlib").sha1(str(ROOT).encode()).hexdigest()[:10]
REF = ROOT / "ref/ref.mp4"; DEPTH = ROOT / "ctrl/depth.mp4"


def depth_graph(res):
    m = h3.conf()["models"]
    return {
        "1": {"class_type": "LoadVideo", "inputs": {"file": f"{JOB}/ref.mp4"}},
        "2": {"class_type": "GetVideoComponents", "inputs": {"video": ["1", 0]}},
        "3": {"class_type": "LoadDA3Model", "inputs": {"model_name": m["depth"], "weight_dtype": "default"}},
        "4": {"class_type": "DA3Inference", "inputs": {"da3_model": ["3", 0], "image": ["2", 0], "resolution": res, "resize_method": "lower_bound_resize", "mode": "mono"}},
        "5": {"class_type": "DA3Render", "inputs": {"da3_geometry": ["4", 0], "output": "depth", "output.normalization": "v2_style", "output.apply_sky_clip": False}},
        "6": {"class_type": "CreateVideo", "inputs": {"images": ["5", 0], "fps": float(FPS)}},
        "7": {"class_type": "SaveVideo", "inputs": {"video": ["6", 0], "filename_prefix": f"{JOB}/depth", "format": "mp4", "format.codec": "h264", "codec": "h264"}},
    }


def do_depth():
    if not REF.exists(): sys.exit("先跑 prep.py ref")
    (ROOT / "ctrl").mkdir(exist_ok=True)
    ports = h3.start_servers(1); port = ports[0]; c = h3.comfy()
    h3.rsh(f"mkdir -p {c}/input/{JOB}"); h3.put(REF, f"{c}/input/{JOB}/ref.mp4")
    pid = h3.submit(port, depth_graph(int(opt("--res", "756"))), JOB)
    print(f"已入队（:{port}），整段 {round(probe(REF)['duration'] * FPS)} 帧转深度…", flush=True)
    hist = h3.wait(port, pid, every=8, tick=lambda t: print(f"  … {t:.0f}s", flush=True) if int(t) % 60 < 8 else None)
    if not hist: sys.exit(1)
    files = h3.outputs_of(hist)
    if not files: sys.exit("跑完了但没有输出文件")
    h3.get(f"{c}/output/{files[-1]}", DEPTH)
    # 统一成 ref 的尺寸和帧数
    tmp = ROOT / "ctrl/_depth_raw.mp4"; DEPTH.rename(tmp)
    ffmpeg("-i", tmp, "-vf", f"fps={FPS},scale={W}:{H}:flags=bicubic,format=gray", "-c:v", "libx264", "-crf", "12", "-pix_fmt", "yuv420p", "-an", DEPTH); tmp.unlink()
    print(f"✓ ctrl/depth.mp4（{round(probe(DEPTH)['duration'] * FPS)} 帧）。接着跑 control.py split")


def people_graph(what):
    m = h3.conf()["models"]
    return {
        "1": {"class_type": "LoadVideo", "inputs": {"file": f"{JOB}/ref.mp4"}},
        "2": {"class_type": "GetVideoComponents", "inputs": {"video": ["1", 0]}},
        "3": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": m["sam3"]}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["3", 1], "text": what}},
        "5": {"class_type": "SAM3_Detect", "inputs": {"model": ["3", 0], "image": ["2", 0], "conditioning": ["4", 0], "threshold": 0.5, "refine_iterations": 2, "individual_masks": False}},
        "6": {"class_type": "GrowMask", "inputs": {"mask": ["5", 0], "expand": 6, "tapered_corners": True}},
        "7": {"class_type": "MaskToImage", "inputs": {"mask": ["6", 0]}},
        "8": {"class_type": "CreateVideo", "inputs": {"images": ["7", 0], "fps": float(FPS)}},
        "9": {"class_type": "SaveVideo", "inputs": {"video": ["8", 0], "filename_prefix": f"{JOB}/people", "format": "mp4", "format.codec": "h264", "codec": "h264"}},
    }


def do_people():
    if not REF.exists(): sys.exit("先跑 prep.py ref")
    (ROOT / "ctrl").mkdir(exist_ok=True); what = opt("--what", "person:16")       # SAM3 的写法：词:最多找几个，逗号隔开多个词（"person:16, dog:2"）
    port = int(opt("--port", "0")) or h3.start_servers(1)[0]; c = h3.comfy()
    h3.rsh(f"mkdir -p {c}/input/{JOB}"); h3.put(REF, f"{c}/input/{JOB}/ref.mp4")
    pid = h3.submit(port, people_graph(what), JOB)
    print(f"已入队（:{port}），整段抠「{what}」…", flush=True)
    hist = h3.wait(port, pid, every=8, tick=lambda t: print(f"  … {t:.0f}s", flush=True) if int(t) % 60 < 8 else None)
    if not hist: sys.exit(1)
    files = h3.outputs_of(hist)
    if not files: sys.exit("跑完了但没有输出文件")
    tmp = ROOT / "ctrl/_people_raw.mp4"; out = ROOT / "ctrl/people.mp4"; h3.get(f"{c}/output/{files[-1]}", tmp)
    ffmpeg("-i", tmp, "-vf", f"fps={FPS},scale={W}:{H}:flags=bicubic,format=gray", "-c:v", "libx264", "-crf", "12", "-pix_fmt", "yuv420p", "-an", out); tmp.unlink()
    print(f"✓ ctrl/people.mp4（{round(probe(out)['duration'] * FPS)} 帧）。art.py keys 会自动把关键帧里的人换成灰模再重绘")


def do_split():
    if not DEPTH.exists(): sys.exit("先跑 control.py depth")
    D = plan(); rows = []
    for s in D["segments"]:
        a, n = s["start"], s["len"]; o = ROOT / f"ctrl/{s['id']}.mp4"
        ffmpeg("-i", DEPTH, "-vf", f"select='between(n\\,{a}\\,{a + n - 1})',setpts=N/{FPS}/TB", "-frames:v", str(n), "-r", str(FPS),
               "-c:v", "libx264", "-crf", "12", "-pix_fmt", "yuv420p", "-an", o)
        got = round(probe(o)["duration"] * FPS)
        extra = ""
        if (ROOT / "ctrl/people.mp4").exists():      # "场景不动、只换人"时用：人物遮罩 + 原片这一段
            for src, name in ((ROOT / "ctrl/people.mp4", "mask"), (REF, "src")):
                ffmpeg("-i", src, "-vf", f"select='between(n\\,{a}\\,{a + n - 1})',setpts=N/{FPS}/TB", "-frames:v", str(n), "-r", str(FPS),
                       "-c:v", "libx264", "-crf", "12", "-pix_fmt", "yuv420p", "-an", ROOT / f"ctrl/{s['id']}_{name}.mp4")
            extra = " + 遮罩、原片段"
        print(f"  ctrl/{s['id']}.mp4：帧 {a}–{a + n - 1}（{got} 帧）{extra}" + ("" if got == n else f"  ⚠ 应该是 {n} 帧"))
    ks = sorted({k["f"] for k in D["keys"]}); (ROOT / "qc/tmp").mkdir(parents=True, exist_ok=True)
    for f in ks:
        ffmpeg("-i", DEPTH, "-vf", f"select=eq(n\\,{f})", "-frames:v", "1", ROOT / f"qc/tmp/d_{keyname(f)}.png")
    for i in range(0, len(ks), 6):
        rows.append([(ROOT / f"keys/src/{keyname(f)}.png", f"原片 f{f}") for f in ks[i:i + 6]])
        rows.append([(ROOT / f"qc/tmp/d_{keyname(f)}.png", "白模（深度）") for f in ks[i:i + 6]])
    sheet(rows, ROOT / "qc/control.jpg", 384, "控制视频检验：上 = 原片，下 = 白模。白模里只有形体和远近，没有颜色、材质和脸")
    print("检验图：qc/control.jpg")


def _resolve_local_depth_engine():
    cand = opt("--engine", "") or os.environ.get("VIDEO_REMAKE_DEPTH_ENGINE") or config().get("local_depth_engine") or DEFAULT_LOCAL_DEPTH_ENGINE
    p = Path(cand).expanduser()
    if not p.exists():
        sys.exit(f"找不到本机深度引擎：{p}（可用 --engine 或环境变量 VIDEO_REMAKE_DEPTH_ENGINE 指定）")
    return p


def do_local_clay():
    """免 ComfyUI 本机离线灰模：逐帧用 depth_engine --quality hd --person-only + 全深度合成 keys/clay/fNNNN.png。
    按单帧独立推理避免跨镜头深度压黑；强制检查人像遮罩占比 ≥ min_mask_pct（默认 0.5%），漏检直接阻断。"""
    import numpy as np
    from PIL import Image, ImageFilter

    eng = _resolve_local_depth_engine()
    quality = opt("--quality", "hd")
    device = opt("--device", "auto")
    min_pct = float(opt("--min-mask-pct", "0.5"))
    redo = flag("--redo")
    D = plan(); O = only()
    ks = [k for k in D["keys"] if (not O and k.get("has_person")) or (O and (str(k["f"]) in O or keyname(k["f"]) in O))]
    if not ks:
        sys.exit("没有需要做本机灰模的关键帧（请在 plan.json 含真人的关键帧标 \"has_person\": true，或用 --only 2,32 指定帧号）")

    clay_dir = ROOT / "keys/clay"; tmp_dir = ROOT / "qc/local_clay_tmp"
    clay_dir.mkdir(parents=True, exist_ok=True); tmp_dir.mkdir(parents=True, exist_ok=True)
    rows_src, rows_msk, rows_clay = [], [], []
    for k in ks:
        f = k["f"]; n = keyname(f)
        sp = ROOT / f"keys/src/{n}.png"
        if not sp.exists():
            sys.exit(f"缺少原帧 {sp.relative_to(ROOT)}（先跑 prep.py keys）")
        out_clay = clay_dir / f"{n}.png"; out_mask = clay_dir / f"{n}_mask.png"
        if out_clay.exists() and out_mask.exists() and not redo:
            print(f"  = {n} 已有灰模", flush=True)
            rows_src.append((sp, f"原片 {n}")); rows_msk.append((out_mask, f"遮罩 {n}")); rows_clay.append((out_clay, f"灰模 {n}"))
            continue
        clip_1f = tmp_dir / f"{n}_1f.mp4"
        pdep_vid = tmp_dir / f"{n}_pdep.mp4"; dep_vid = tmp_dir / f"{n}_dep.mp4"
        pdep_png = tmp_dir / f"{n}_pdep.png"; dep_png = tmp_dir / f"{n}_dep.png"
        ffmpeg("-loop", "1", "-i", sp, "-t", "0.1", "-r", str(FPS), "-c:v", "libx264", "-crf", "12", "-pix_fmt", "yuv420p", clip_1f)
        for dst, extra in ((pdep_vid, ["--person-only"]), (dep_vid, [])):
            r = subprocess.run([str(eng), str(clip_1f), str(dst), *extra, "--quality", quality, "--device", device], capture_output=True, text=True)
            if r.returncode != 0 or not dst.exists():
                sys.exit(f"本机深度引擎失败（{n}）：{(r.stderr or r.stdout).strip()[-400:]}")
        ffmpeg("-i", pdep_vid, "-vf", "select=eq(n\\,0)", "-frames:v", "1", pdep_png)
        ffmpeg("-i", dep_vid, "-vf", "select=eq(n\\,0)", "-frames:v", "1", dep_png)

        src = Image.open(sp).convert("RGB").resize((W, H))
        pdep = np.asarray(Image.open(pdep_png).convert("L").resize((W, H)))
        raw_pct = float((pdep > 12).mean() * 100.0)
        if raw_pct < min_pct:
            sys.exit(f"本机灰模漏检阻断：{n} 人像遮罩仅 {raw_pct:.2f}%（阈值 {min_pct:.2f}%，quality={quality}）。"
                     f"请改用 --quality hd 重试，或检查该帧是否确实含人；绝不静默跳过以免原片真人外传。")
        m_raw = (pdep > 12).astype(np.uint8) * 255
        mask = Image.fromarray(m_raw, "L").filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.GaussianBlur(1.5))
        mask.save(out_mask)
        dep = np.asarray(Image.open(dep_png).convert("L").resize((W, H)).filter(ImageFilter.GaussianBlur(2)), np.float32) / 255.0
        m = np.asarray(mask, np.float32) / 255.0
        inside = m > 0.5
        r_blur = float(np.clip(0.022 * np.sqrt(inside.sum()), 3, 14))
        g = np.asarray(src.convert("L").filter(ImageFilter.GaussianBlur(r_blur)), np.float32) / 255.0
        lo, hi = np.percentile(g[inside], [2, 98]); g = np.clip((g - lo) / max(hi - lo, 0.05), 0, 1)
        lo, hi = np.percentile(dep[inside], [2, 98]); d = np.clip((dep - lo) / max(hi - lo, 0.02), 0, 1)
        gy, gx = np.gradient(d); k_rel = 18.0
        nx, ny, nz = -gx * k_rel, -gy * k_rel, np.ones_like(d); ln = np.sqrt(nx * nx + ny * ny + nz * nz)
        relief = np.clip((nx * -0.45 + ny * -0.55 + nz * 0.70) / ln, 0, 1)
        shade = 0.34 + 0.50 * g + 0.14 * relief
        clay = np.stack([shade * 232, shade * 229, shade * 222], -1)
        soft = np.asarray(mask.filter(ImageFilter.GaussianBlur(1.5)), np.float32)[..., None] / 255.0
        soft = np.where(m[..., None] > 0.5, np.maximum(soft, 0.999), soft)
        comp = (np.asarray(src, np.float32) * (1 - soft) + clay * soft).clip(0, 255).astype(np.uint8)
        Image.fromarray(comp).save(out_clay)
        print(f"  ✓ {n} → keys/clay/{n}.png（人像占比 {raw_pct:.2f}%，quality={quality}）", flush=True)
        rows_src.append((sp, f"原片 {n}")); rows_msk.append((out_mask, f"遮罩 {raw_pct:.1f}%")); rows_clay.append((out_clay, f"灰模 {n}"))

    sheet([rows_src, rows_msk, rows_clay], ROOT / "qc/local_clay_audit.jpg", 360, f"本机离线灰模检验（quality={quality}）：核验已彻底抹除人脸且轮廓准确")
    print("检验图：qc/local_clay_audit.jpg")


def do_preview():
    o = ROOT / "qc/control_preview.mp4"
    ffmpeg("-i", REF, "-i", DEPTH, "-filter_complex", "[0:v][1:v]hstack=inputs=2,scale=iw/2:ih/2", "-c:v", "libx264", "-crf", "20", "-pix_fmt", "yuv420p", o)
    print("qc/control_preview.mp4")


if __name__ == "__main__":
    {"depth": do_depth, "people": do_people, "local-clay": do_local_clay, "split": do_split, "preview": do_preview}.get(sys.argv[1] if len(sys.argv) > 1 else "", lambda: sys.exit(__doc__))()
