"""只靠首帧 + 尾帧生成的那几种方式（manual、自己接的命令、opendesign）共用的部分：
每段要什么（首帧、尾帧、提示词、生成几秒）→ 拿回来的片段变速对齐到这一段在原片里的长度。和具体平台无关。"""
import hashlib, subprocess, sys
from pathlib import Path
from common import ROOT, FPS, plan, project, keyname, flag, only, ffmpeg, probe, check_forbidden_prompts, product_lock_text

CAM_DEFAULT = "The camera move is smooth and continuous."
CLEAN_AIR = "The air is perfectly clean and crystal clear with absolutely nothing floating."
FAST, SLOW = 2.5, 0.5        # 生成的片段比原片这一段长这么多倍 / 短到这个比例时，变速后动作会显得急 / 拖


def key_file(f, W, H, world):
    """这一帧交给视频模型的图。优先级：keys/user > keys/raw 的原始分辨率（出图模型给的比工程尺寸大，裁成同样的构图）> keys/new。
    keys/new 被手改过（和 keys/raw 裁出来的对不上）时用 keys/new。"""
    n = keyname(f)
    u = ROOT / f"keys/user/{n}.png"
    if u.exists(): return u
    new, raw = ROOT / f"keys/new/{n}.png", ROOT / f"keys/raw/{n}.png"
    if not new.exists(): return None
    if not raw.exists() or world.get("keep_scene"): return new
    out = ROOT / f"gen/frames/{n}.jpg"
    if out.exists() and out.stat().st_mtime >= max(raw.stat().st_mtime, new.stat().st_mtime): return out
    import numpy as np
    from PIL import Image
    im = Image.open(raw).convert("RGB"); w, h = im.size
    if W / H < w / h: nw = round(h * W / H); im = im.crop(((w - nw) // 2, 0, (w - nw) // 2 + nw, h))
    else: nh = round(w * H / W); im = im.crop((0, (h - nh) // 2, w, (h - nh) // 2 + nh))
    if im.width < W: return new
    small = lambda x: np.asarray(x.convert("L").resize((96, 72), Image.BILINEAR), dtype=np.float32)
    if np.abs(small(im) - small(Image.open(new))).mean() > 4: return new
    out.parent.mkdir(parents=True, exist_ok=True); im.save(out, quality=95)
    return out


def style_of(s, world):
    stl = s.get("style")
    return world.get("styles", {}).get(stl, stl) if stl else world["style"]


def flow_of(i, segs):
    """接缝处的运动要连得上：这一段的前后还有别的段时，告诉模型开头已经在动、结尾不要停。
    段上写 "rest": "start" / "end" / "both" 表示原片在那一头本来就是静止的（主体被接住、镜头停下）。"""
    s = segs[i]; rest = s.get("rest", "")
    out = []
    if i > 0 and not s.get("cut") and rest not in ("start", "both"):
        out.append("This is the middle of a longer shot: in the very first frame the camera and the action are already moving at full speed; there is no start from rest and no acceleration.")
    if i < len(segs) - 1 and not segs[i + 1].get("cut") and rest not in ("end", "both"):
        out.append("The motion carries straight through the last frame at the same speed: the camera does not slow down, ease out or settle at the end, because the shot continues after it.")
    return " ".join(out)


def prompt_for(s, world, flow="", profile=None):
    clean = f" {CLEAN_AIR}" if (profile == "curtain-tiktok" or world.get("clean_air")) else ""
    pl = "" if s.get("no_product") else product_lock_text(world, compact=True)
    pl_txt = f" {pl}" if pl else ""
    style = style_of(s, world).rstrip(". ")
    return (f"{style}. One continuous unbroken shot with no cuts. The video begins exactly on the first-frame image and ends exactly on the last-frame image. "
            f"{s.get('cam', CAM_DEFAULT)} {s.get('desc', '')}{pl_txt} {flow}{clean} "
            "People, costumes, props and buildings keep the look they have in the first and last frames. Nobody speaks. "
            "No subtitles, captions, logos, watermarks or on-screen text of any kind appear. "
            f"Sound: {s.get('sound', world.get('sound', 'natural ambience that fits the scene'))} No music.").replace("  ", " ")


def pick(values, want):
    """不短于 want 秒的最短时长；都不够长就用最长的"""
    vs = sorted(values); ok = [v for v in vs if v >= want - 0.25]
    return ok[0] if ok else vs[-1]


def tasks(E, W, H, world, names=(), durations=None, max_refs=0):
    """每段一个任务。durations：这种生成方式只出固定的几档时长时给出来（秒），没有就按这一段在原片里的长度要。"""
    D = plan(); check_forbidden_prompts(world=world, plan_data=D); P = project(); profile = P.get("profile")
    want = only() | set(names); out = []
    by_f = {k["f"]: k for k in D["keys"]}; segs = D["segments"]
    for i, s in enumerate(segs):
        if want and s["id"] not in want: continue
        a, b = s["start"], s["start"] + s["len"] - 1
        fa, fb = key_file(a, W, H, world), key_file(b, W, H, world)
        if not fa or not fb: sys.exit(f"段 {s['id']} 缺首帧或尾帧的关键帧（f{a} / f{b}）：plan.json 的 keys 里要有，并跑过 art.py keys")
        secs = (s["len"] - 1) / FPS
        refs = []
        if flag("--refs") and max_refs > 0:
            for cid in dict.fromkeys(by_f.get(a, {}).get("cast", []) + by_f.get(b, {}).get("cast", [])):
                p = ROOT / f"cast/{cid}.png"
                if p.exists(): refs.append(p)
            refs = refs[:max_refs]
        ctrl = ROOT / f"ctrl/{s['id']}.mp4"
        align = s.get("align", "retime")
        next_is_cut = (i < len(segs) - 1 and bool(segs[i + 1].get("cut")))
        out.append({"id": s["id"], "len": s["len"], "secs": secs, "first": fa, "last": fb, "refs": refs,
                    "anchors": sorted(k["f"] for k in D["keys"] if k.get("anchor") and a < k["f"] < b), "start": a,
                    "control": ctrl if ctrl.exists() else None,
                    "align": align, "trim_anchor": s.get("trim_anchor", "start"),
                    "prompt": prompt_for(s, world, flow_of(i, segs), profile=profile),
                    "keep_tail": bool(E.get("control")) or align == "trim" or next_is_cut or s.get("rest") in ("end", "both") or i == len(segs) - 1,
                    "duration": pick(durations, secs) if durations else round(secs, 2)})
    if not out: sys.exit("没有要跑的段（--only 写的段名对吗）")
    return out


def notes(t, E):
    """这一段要提醒的事 → [str]"""
    out = []
    if t["anchors"] and not E.get("anchors") and E["type"] != "manual":
        out.append(f"段内锚点 {['f%d' % f for f in t['anchors']]} 用不上：这种生成方式只吃首帧和尾帧。要钉住它，就在那一帧把这一段拆成两段")
    sp = t["duration"] / t["secs"]
    if sp > FAST and t.get("align") != "trim":
        out.append(f"要生成 {t['duration']} 秒、再压成 {t['secs']:.2f} 秒（{sp:.1f} 倍速），动作会显得急：可改写 \"align\": \"trim\"（1×正常物理速度裁切），或与相邻段合并")
    if sp < SLOW: out.append(f"这一段在原片里有 {t['secs']:.2f} 秒，最长只能生成 {t['duration']} 秒，拉长后会变慢动作：把这一段拆开")
    return out


def sig_of(t, *extra):
    h = hashlib.sha1()
    for x in (*extra, t["prompt"], str(t["duration"]), *(hashlib.sha1(Path(p).read_bytes()).hexdigest() for p in (t["first"], t["last"], *t["refs"]))): h.update(str(x).encode())
    return h.hexdigest()[:16]


def tail_hold(raw):
    """视频模型常常提前几帧就到了尾帧，然后停在那儿不动（实测有的模型每段结尾 6–8 帧几乎静止）。接起来每个接缝都会顿一下。
    → 返回"真正到达尾帧"的那一帧的序号：它后面那些不动的帧不要。读不出来就返回 None。"""
    import numpy as np
    w, h = 96, 72
    buf = subprocess.run(["ffmpeg", "-v", "error", "-i", str(raw), "-vf", f"scale={w}:{h},format=gray", "-f", "rawvideo", "-"], capture_output=True).stdout
    A = np.frombuffer(buf[:len(buf) // (w * h) * (w * h)], dtype=np.uint8).astype(np.float32).reshape(-1, h * w)
    if len(A) == 0: return None
    if len(A) < 12: return len(A) - 1
    d = np.abs(A[1:] - A[:-1]).mean(axis=1); tol = max(1.5, 0.2 * float(np.median(d)))
    far = np.abs(A - A[-1]).mean(axis=1)                         # 每一帧和最后一帧差多少
    e = len(A) - 1
    while e > len(A) // 2 and far[e - 1] < tol: e -= 1           # 退到"和尾帧几乎一样"的最早一帧：从它开始画面就没再动
    return e


def retime(raw, out, n, keep_tail=False, target_size=None, align="retime", trim_anchor="start"):
    """拿回来的片段（随便多长、随便什么帧率）→ 这一段在原片里的长度：n 帧、24fps。
    - align="retime"（默认）：第一帧和最后一帧对齐，整段线性变速；结尾停住不动的那几帧先去掉（keep_tail 时不去）。
    - align="trim"：适合 <2s 的短镜头（如 1.29s 原片由 3s 模型生成），不强行 2× 快进，以 1.0× 正常物理速度转 24fps 后按 trim_anchor（start/center/end）截取 n 帧。
    → (变速倍数, 去掉/裁掉的帧数)"""
    i = probe(raw)
    if target_size:
        tw, th = target_size
        src_r, dst_r = i["w"] / i["h"], tw / th
        if abs(src_r - dst_r) / dst_r > 0.20:
            sys.exit(f"片段比例错配：{Path(raw).name} 为 {i['w']}x{i['h']}（{src_r:.2f}），与工程目标 {tw}x{th}（{dst_r:.2f}）不符，"
                     "直接拼片会被拉扁/拉长，请按正确横竖屏重新生成。")
    raw_24_frames = int(i["duration"] * FPS)
    if align == "trim" and raw_24_frames >= n:
        excess = raw_24_frames - n
        start_f = 0 if trim_anchor == "start" else (excess // 2 if trim_anchor == "center" else excess)
        vf = f"fps={FPS},trim=start_frame={start_f}:end_frame={start_f + n},setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop_duration=0.2"
        args = ["-i", raw, "-vf", vf, "-frames:v", str(n)]
        if i["audio"]:
            args += ["-af", f"atrim=start={start_f / FPS:.4f}:end={(start_f + n) / FPS:.4f},asetpts=PTS-STARTPTS", "-c:a", "aac", "-b:a", "192k"]
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        ffmpeg(*args, "-c:v", "libx264", "-crf", "14", "-pix_fmt", "yuv420p", out)
        return 1.0, excess
    last = max(1, round(i["duration"] * i["fps"]) - 1)
    hold = None if keep_tail else tail_hold(raw)
    e = last if hold is None else max(1, min(last, hold))
    k = ((n - 1) / FPS) / (e / i["fps"])
    vf = f"trim=end_frame={e + 1},setpts=(PTS-STARTPTS)*{k:.6f},fps={FPS}:eof_action=pass,tpad=stop_mode=clone:stop_duration=1"
    args = ["-i", raw, "-vf", vf, "-frames:v", str(n)]
    if i["audio"]:
        sp, chain = 1 / k, []
        while sp > 2.0: chain.append("atempo=2.0"); sp /= 2
        while sp < 0.5: chain.append("atempo=0.5"); sp *= 2
        chain.append(f"atempo={sp:.6f}")
        args += ["-af", ",".join(chain), "-t", f"{n / FPS:.4f}", "-c:a", "aac", "-b:a", "192k"]
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    ffmpeg(*args, "-c:v", "libx264", "-crf", "14", "-pix_fmt", "yuv420p", out)
    return 1 / k, last - e


def show(T, E):
    for t in T:
        print(f"=== 段 {t['id']}：原片 {t['secs']:.2f} 秒（{t['len']} 帧）→ 生成 {t['duration']} 秒" + (f"，约 {t['duration'] / t['secs']:.2f} 倍速" if abs(t['duration'] / t['secs'] - 1) > 0.02 else "") +
              f"\n首帧 {t['first'].relative_to(ROOT)}  尾帧 {t['last'].relative_to(ROOT)}" + (f"  参考 {[p.name for p in t['refs']]}" if t["refs"] else "") +
              (f"  控制视频 {t['control'].relative_to(ROOT)}" if t["control"] and (E.get("control") or E["type"] == "manual") else ""))
        for m in notes(t, E): print(f"  ⚠ {m}")
        print(f"{t['prompt']}\n")
