#!/usr/bin/env python3
"""拼成片。在工程根目录跑。

  python3 finish.py cut [--audio source|gen|mix|silent|foley_only] [--tag t1] [--overwrite]
                                                                各段接起来（共用首帧只留一次）+ 配音轨 → out/<title>.mp4（已有则自动递增 _v2/_v3，绝不覆盖）
  python3 finish.py compare [--depth|--no-depth] [--labels "A,B"]  对照版（取最新一版成片）
  python3 finish.py seams                                       每个接缝前后两帧并排 → qc/seams.jpg（看接缝跳不跳）
  python3 finish.py cut-check                                   全片各镜头（含硬切段）首/中/尾帧商品与软装一致性巡检板 → qc/cut_check.jpg
  python3 finish.py strip [--step 12]                           成片每 N 帧一格，和原片上下对照 → qc/result_*.jpg

--audio：
  source     = 用原片的声音（默认，兼容原版；project.json 的 audio_policy 或 profile="curtain-tiktok" 可切换默认档）；
  silent     = 无音轨（-an），适合 TikTok 无口播零 BGM 成片（发布时在 App 内选商业音乐）；
  foley_only = 等价于 gen，仅保留视频模型生成的环境/动作拟音（缺音轨的段自动补静音防报错）；
  gen        = 用视频模型自己生成的声音；
  mix        = 原片与模型声音叠在一起。
"""
import re, sys
from pathlib import Path
from common import ROOT, FPS, project, size, plan, keyname, ffmpeg, probe, sheet, opt, flag, engine, next_version_path

P = project(); W, H = size(P); D = plan(); SEGS = D["segments"]
TAG = opt("--tag", "")
OW, OH = P.get("out_size", [W * 2 if W * 2 <= 1920 else W, H * 2 if W * 2 <= 1920 else H])
OUT = ROOT / "out"; TITLE = P.get("title", "remake")
T0 = SEGS[0]["start"]                 # 工程可以只翻拍原片中间的一截：对照、配音都从这一帧算起
BASE_FINAL = OUT / f"{TITLE}{'_' + TAG if TAG else ''}.mp4"


def latest_final():
    """找到最新一版成片（兼容 out/<title>.mp4 及 _v2/_v3 递增版本）。"""
    stem = BASE_FINAL.stem
    pat = re.compile(rf"^{re.escape(stem)}(?:_v(\d+))?$")
    cands = [p for p in OUT.glob(f"{stem}*.mp4") if pat.match(p.stem)] if OUT.exists() else []
    if not cands:
        return BASE_FINAL
    return max(cands, key=lambda p: (int(pat.match(p.stem).group(1) or 1), p.stat().st_mtime))


def seg_file(s):
    for name in ([f"{s['id']}_{TAG}"] if TAG else []) + [s["id"]]:
        p = ROOT / f"gen/{name}.mp4"
        if p.exists(): return p
    return None


def do_cut():
    files = [seg_file(s) for s in SEGS]
    miss = [s["id"] for s, f in zip(SEGS, files) if not f]
    if miss: sys.exit(f"这些段还没生成：{miss}（gen.py run）")
    OUT.mkdir(exist_ok=True)
    default_mode = P.get("audio_policy") or ("silent" if P.get("profile") == "curtain-tiktok" else "source")
    raw_mode = opt("--audio", default_mode)
    if raw_mode not in ("source", "gen", "mix", "silent", "foley_only"):
        sys.exit(f"不支持的 --audio 档位：{raw_mode}（可选 source / gen / mix / silent / foley_only）")
    mode = "gen" if raw_mode == "foley_only" else raw_mode
    src_audio = ROOT / "ref/audio.wav"
    if mode in ("source", "mix") and not src_audio.exists():
        print("原片没有音轨，改用 silent（无音轨）" if P.get("profile") == "curtain-tiktok" else "原片没有音轨，改用视频模型生成的声音")
        mode = "silent" if P.get("profile") == "curtain-tiktok" else "gen"
    args, fc, va, aa = [], [], [], []
    for i, (s, f) in enumerate(zip(SEGS, files)):
        args += ["-i", f]; skip = 1 if i and not s.get("cut") else 0     # 和上一段共用的首帧丢掉
        fc.append(f"[{i}:v]trim=start_frame={skip}:end_frame={s['len']},setpts=PTS-STARTPTS,scale={OW}:{OH}:flags=lanczos[v{i}]"); va.append(f"[v{i}]")
        if mode in ("gen", "mix"):
            dur = (s["len"] - skip) / FPS
            if probe(f)["audio"]:
                fc.append(f"[{i}:a]atrim=start={skip / FPS}:end={s['len'] / FPS},asetpts=PTS-STARTPTS,aresample=48000,aformat=channel_layouts=stereo[a{i}]")
            else:
                fc.append(f"anullsrc=r=48000:cl=stereo:d={dur:.4f}[a{i}]")
            aa.append(f"[a{i}]")
    fc.append(f"{''.join(va)}concat=n={len(va)}:v=1:a=0[v]")
    n = len(files); amap = []; acodec = []
    if mode == "silent":
        acodec = ["-an"]
    else:
        if mode != "source": fc.append(f"{''.join(aa)}concat=n={len(aa)}:v=0:a=1[ag]")
        if mode in ("source", "mix"): args += ["-ss", f"{T0 / FPS:.4f}", "-i", src_audio]
        if mode == "source": amap = ["-map", f"{n}:a"]
        elif mode == "gen": amap = ["-map", "[ag]"]
        else: fc.append(f"[{n}:a]volume=1.0[as];[ag]volume=0.5[ag2];[as][ag2]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.93[a]"); amap = ["-map", "[a]"]
        acodec = ["-c:a", "aac", "-b:a", "192k", "-shortest"]
    label = P.get("ai_label")
    meta = ["-metadata", f"comment={label}"] if label else []
    target = BASE_FINAL if flag("--overwrite") else next_version_path(BASE_FINAL)
    ffmpeg(*args, "-filter_complex", ";".join(fc), "-map", "[v]", *amap, "-r", str(FPS), "-c:v", "libx264", "-crf", "16", "-pix_fmt", "yuv420p",
           *acodec, *meta, target)
    i = probe(target); total = sum(s["len"] for s in SEGS) - sum(1 for k, s in enumerate(SEGS) if k and not s.get("cut"))
    print(f"✓ {target.relative_to(ROOT)}：{i['duration']:.2f} 秒（应为 {total} 帧 = {total / FPS:.2f} 秒），{i['w']}x{i['h']}，声音：{raw_mode}，{target.stat().st_size / 1e6:.1f} MB")


def do_compare():
    fin = latest_final()
    if not fin.exists(): sys.exit("先跑 finish.py cut")
    cutv = f"trim=start_frame={T0},setpts=PTS-STARTPTS,"
    used = bool((engine(need=False) or {}).get("control"))                      # 生成时白模有没有当控制用：没用的话放在中间会让人误会
    three = (ROOT / "ctrl/depth.mp4").exists() and (flag("--depth") or (used and not flag("--no-depth")))
    pw = 640 if three else 960
    ph = round(pw * OH / OW / 2) * 2
    ins = ["-i", ROOT / "ref/ref.mp4"]; parts = [f"[0:v]{cutv}scale={pw}:{ph}:flags=lanczos[a]"]; n = 2
    if three: ins += ["-i", ROOT / "ctrl/depth.mp4"]; parts.append(f"[1:v]{cutv}scale={pw}:{ph}:flags=lanczos[b]"); n = 3
    ins += ["-i", fin]; parts.append(f"[{n - 1}:v]scale={pw}:{ph}:flags=lanczos[c]")
    labels = [x.strip() for x in opt("--labels", "").split(",") if x.strip()]      # --labels "原片,成片"：每一屏左上角打一个标记
    if labels and len(labels) != n: sys.exit(f"--labels 要 {n} 个，用逗号隔开（现在是 {len(labels)} 个）")
    parts.append(("[a][b][c]" if n == 3 else "[a][c]") + f"hstack=inputs={n}[v{'0' if labels else ''}]")
    if labels:
        from PIL import Image, ImageDraw
        from common import font
        L = Image.new("RGBA", (pw * n, ph), (0, 0, 0, 0)); d = ImageDraw.Draw(L); f = font(round(pw / 24))
        for i, t in enumerate(labels):
            x0, y0, x1, y1 = d.textbbox((0, 0), t, font=f); px, py, m = round(pw / 60), round(pw / 100), round(pw / 40)
            d.rounded_rectangle((i * pw + m, m, i * pw + m + (x1 - x0) + 2 * px, m + (y1 - y0) + 2 * py), radius=py, fill=(0, 0, 0, 170))
            d.text((i * pw + m + px - x0, m + py - y0), t, font=f, fill=(255, 255, 255, 255))
        (ROOT / "qc/tmp").mkdir(parents=True, exist_ok=True); lp = ROOT / "qc/tmp/compare_labels.png"; L.save(lp)
        ins += ["-i", lp]; parts.append(f"[v0][{n}:v]overlay=0:0[v]")
    base_cmp = OUT / f"{TITLE}{'_' + TAG if TAG else ''}_对照{'' if three else '_左右'}{'_标注' if labels else ''}.mp4"
    o = base_cmp if flag("--overwrite") else next_version_path(base_cmp)
    amap = ["-map", f"{n - 1}:a?", "-c:a", "aac"] if probe(fin)["audio"] else ["-an"]
    ffmpeg(*ins, "-filter_complex", ";".join(parts), "-map", "[v]", *amap, "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p", "-shortest", o)
    print(f"✓ {o.relative_to(ROOT)}（左原片 · {'中白模 · ' if n == 3 else ''}右成片）")


def frame(video, n, out):
    ffmpeg("-i", video, "-vf", f"select=eq(n\\,{n})", "-frames:v", "1", out)


def do_seams():
    t = ROOT / "qc/tmp"; t.mkdir(parents=True, exist_ok=True); rows = []
    for a, b in zip(SEGS, SEGS[1:]):
        fa, fb = seg_file(a), seg_file(b)
        if not fa or not fb or b.get("cut"): continue
        row = []
        for tag, f, n in (("尾-1", fa, a["len"] - 2), ("尾", fa, a["len"] - 1), ("首", fb, 0), ("首+1", fb, 1)):
            o = t / f"seam_{a['id']}{b['id']}_{tag}.png"; frame(f, n, o); row.append((o, f"{a['id'] if '尾' in tag else b['id']} {tag}"))
        rows.append(row)
    sheet(rows, ROOT / "qc/seams.jpg", 384, "接缝检验：每行是一个接缝，中间两格应该几乎一样")
    print("qc/seams.jpg")


def do_cut_check():
    """跨镜头（含所有 cut:true 硬切镜）商品形态、挂法、五金杆头、色温与软装一致性巡检板 → qc/cut_check.jpg。"""
    t = ROOT / "qc/tmp"; t.mkdir(parents=True, exist_ok=True); rows = []
    for s in SEGS:
        f = seg_file(s)
        if not f: continue
        mid = max(0, s["len"] // 2); end = max(0, s["len"] - 1)
        row = []
        for tag, idx in (("首", 0), ("中", mid), ("尾", end)):
            o = t / f"cutchk_{s['id']}_{tag}.png"; frame(f, idx, o)
            row.append((o, f"段 {s['id']} {tag} (f{s['start'] + idx})"))
        rows.append(row)
    sheet(rows, ROOT / "qc/cut_check.jpg", 360, "跨镜头商品一致性巡检（含硬切段）：核查挂法、褶数、花型比例、五金杆头与软装连续性")
    print("qc/cut_check.jpg")


def do_strip():
    fin = latest_final()
    if not fin.exists(): sys.exit("先跑 finish.py cut")
    step = int(opt("--step", "12")); n = round(probe(fin)["duration"] * FPS); t = ROOT / "qc/tmp"; t.mkdir(parents=True, exist_ok=True)
    fr = list(range(0, n, step))
    for f in fr:
        frame(ROOT / "ref/ref.mp4", f + T0, t / f"s_{keyname(f)}.png"); frame(fin, f, t / f"r_{keyname(f)}.png")
    per = 8
    for j in range(0, len(fr), per * 3):
        rows = []
        for i in range(j, min(j + per * 3, len(fr)), per):
            rows.append([(t / f"s_{keyname(f)}.png", f"原片 f{f + T0} · {(f + T0) / FPS:.1f}s") for f in fr[i:i + per]])
            rows.append([(t / f"r_{keyname(f)}.png", "成片") for f in fr[i:i + per]])
        sheet(rows, ROOT / f"qc/result_{j // (per * 3):02d}.jpg", 288, f"成片检验（每 {step} 帧一格）：上原片、下成片")
    print("qc/result_*.jpg")


if __name__ == "__main__":
    {"cut": do_cut, "compare": do_compare, "seams": do_seams, "cut-check": do_cut_check, "strip": do_strip}.get(sys.argv[1] if len(sys.argv) > 1 else "", lambda: sys.exit(__doc__))()
