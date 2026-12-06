#!/usr/bin/env python3
"""engine = colab-h3：通过本机 Colab MiniMax H3 批处理调度器（h3_colab_run.py --batch）一次开机批量生成全部待跑段。
一般不直接跑，用 gen.py（按 project.json 的 "engine": "colab-h3" 转过来）。在工程根目录跑。

定位说明（重要）：
  - 本机 Colab 方案仅运行纯首尾帧 FLF2V，不吃深度白模（control=False），也不吃段内锚点（anchors=False）。
  - 每次开机需加载 44GB 权重，因此把所有待跑段一次性打包成 gen/colab_h3_batch.json 整批提交，
    产出逐条回传至 gen/colab_raw/，全部收片后按 24fps 与目标帧数变速对齐（除末段或 rest=end 外自动裁除段尾停顿帧）。

用法：
  python3 gen.py print [A B] [--json]                     看每段对齐后的 17k+5 帧数、倍速与 H3 提示词（不开机、不扣 CU）
  python3 gen.py run --dry-run [--only A,B]               生成 batch 清单并调 runner --dry-run 校验环境与参数（不开机）
  python3 gen.py run --confirm-boot [--only A,B] [--redo C]  经用户确认后一次性开机跑完整批并逐段校验回收
  python3 gen.py run --retime                             不重新生成，只把已有 gen/<段>_raw.mp4 重新变速对齐
"""
import hashlib, json, os, shutil, subprocess, sys, time
from pathlib import Path
from common import (ROOT, FPS, project, size, plan, load, engine, keyname, opt, flag, only,
                    align_h3_frames, check_forbidden_prompts, check_disk_space, h3_prompt_for, probe)
import segs

P = project(); W, H = size(P); WORLD = load("world.json"); E = engine()
STATE = ROOT / "gen/colab_h3_state.json"
LOCK = ROOT / "gen/colab_h3.lock"
BATCH_JSON = ROOT / "gen/colab_h3_batch.json"
COLAB_RAW_DIR = ROOT / "gen/colab_raw"
SEED = int(P.get("seed", 20261201))


def load_state():
    return json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}


def save_state(st):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")


def retire(sid):
    old = ROOT / "gen/_old"; stamp = time.strftime("%m%d_%H%M%S")
    for p in (ROOT / f"gen/{sid}_raw.mp4", ROOT / f"gen/{sid}.mp4"):
        if p.exists():
            old.mkdir(parents=True, exist_ok=True)
            p.rename(old / f"{p.stem}_{stamp}.mp4")


def tasks(names=()):
    D = plan(); check_forbidden_prompts(world=WORLD, plan_data=D)
    want = only() | set(names); seg_list = D["segments"]; out = []
    for i, s in enumerate(seg_list):
        if want and s["id"] not in want: continue
        a, b = s["start"], s["start"] + s["len"] - 1
        fa, fb = segs.key_file(a, W, H, WORLD), segs.key_file(b, W, H, WORLD)
        if not fa or not fb:
            sys.exit(f"段 {s['id']} 缺首帧或尾帧的关键帧（f{a} / f{b}）：plan.json 的 keys 里要有，并跑过 art.py keys / ingest")
        gen_frames = align_h3_frames(s["len"])
        prompt = h3_prompt_for(s, WORLD, fps=FPS)
        sound = s.get("sound", WORLD.get("sound", "Natural ambience that fits the scene."))
        h = hashlib.sha1()
        for x in ("colab-h3", prompt, str(gen_frames), str(W), str(H),
                  hashlib.sha1(Path(fa).read_bytes()).hexdigest(),
                  hashlib.sha1(Path(fb).read_bytes()).hexdigest()):
            h.update(str(x).encode())
        sig = h.hexdigest()[:16]
        anchors = sorted(k["f"] for k in D["keys"] if k.get("anchor") and a < k["f"] < b)
        out.append({
            "id": s["id"], "start": a, "len": s["len"], "secs": (s["len"] - 1) / FPS,
            "gen_frames": gen_frames, "gen_secs": (gen_frames - 1) / FPS,
            "first": Path(fa).resolve(), "last": Path(fb).resolve(),
            "prompt": prompt, "sound": sound, "seed": SEED + i * 101,
            "sig": sig, "stem": f"{s['id']}_{sig[:8]}", "anchors": anchors,
            "keep_tail": s.get("rest") in ("end", "both") or i == len(seg_list) - 1,
        })
    if not out:
        sys.exit("没有要跑的段（--only 写的段名对吗）")
    return out


def notes_for(t):
    ns = []
    if t["anchors"]:
        ns.append(f"段内锚点 {['f%d' % f for f in t['anchors']]} 用不上：colab-h3 仅支持纯首尾帧 FLF2V，要钉住请在锚点处拆段")
    sp = t["gen_frames"] / max(1, t["len"])
    if sp > segs.FAST:
        ns.append(f"原段 {t['len']} 帧对齐到 H3 {t['gen_frames']} 帧（{sp:.1f} 倍速），动作会显得急：建议合并相邻段或改用 flow-mcp/pika")
    return ns


def do_print():
    T = tasks([a for a in sys.argv[2:] if not a.startswith("--")])
    if flag("--json"):
        out = [{**t, "first": str(t["first"]), "last": str(t["last"]), "notes": notes_for(t)} for t in T]
        print(json.dumps({"engine": "colab-h3", "control": False, "anchors": False,
                          "runner_path": E.get("runner_path", ""), "total_segments": len(T),
                          "total_gen_frames": sum(t["gen_frames"] for t in T), "segments": out},
                         ensure_ascii=False, indent=2))
        return
    print(f"colab-h3（纯首尾帧 FLF2V，不吃白模/锚点）：共 {len(T)} 段，合计生成 {sum(t['gen_frames'] for t in T)} 帧"
          f"（约 {sum(t['gen_secs'] for t in T):.1f} 秒 H3 画面）；runner={E.get('runner_path') or '未配置'}")
    for t in T:
        sp = t["gen_frames"] / max(1, t["len"])
        print(f"\n=== 段 {t['id']}：原片 {t['len']} 帧（{t['secs']:.2f}s）→ H3 对齐 {t['gen_frames']} 帧（{sp:.2f}x）  stem={t['stem']}")
        print(f"首帧 {t['first']}  尾帧 {t['last']}  裁尾={'保留' if t['keep_tail'] else '自动裁停顿帧'}")
        for m in notes_for(t):
            print(f"  ⚠ {m}")
        print(t["prompt"])


def _retime_one(t, st):
    raw, out = ROOT / f"gen/{t['id']}_raw.mp4", ROOT / f"gen/{t['id']}.mp4"
    sp, cut = segs.retime(raw, out, t["len"], keep_tail=t["keep_tail"], target_size=(W, H))
    st[t["id"]] = {"sig": t["sig"], "stem": t["stem"], "gen_frames": t["gen_frames"],
                   "speed": round(sp, 2), "at": time.strftime("%F %T")}
    save_state(st)
    print(f"  ✓ {t['id']} → gen/{t['id']}.mp4（{sp:.2f} 倍速" + (f"，去掉结尾停住的 {cut} 帧" if cut else "") + "）", flush=True)


def _find_colab_output(stem):
    if not COLAB_RAW_DIR.exists():
        return None
    cands = sorted(COLAB_RAW_DIR.glob(f"{stem}_flf2v_v*.mp4"), key=lambda p: p.stat().st_mtime)
    if not cands:
        cands = sorted(COLAB_RAW_DIR.glob(f"{stem}_flf2v.mp4"), key=lambda p: p.stat().st_mtime)
    return cands[-1] if cands else None


def _acquire_lock():
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(json.dumps({"pid": os.getpid(), "at": time.strftime("%F %T")}))
    except FileExistsError:
        info = LOCK.read_text(encoding="utf-8", errors="ignore").strip()
        sys.exit(f"检测到 colab-h3 批次锁 {LOCK.relative_to(ROOT)}（{info}）：已有任务在跑或上次异常退出。"
                 "请先用 colab sessions 核实云端无残留实例，再人工处理锁文件，严禁并发双开机烧 CU。")


def _release_lock():
    LOCK.unlink(missing_ok=True)


def do_run():
    check_disk_space()
    redo = set(opt("--redo", "").split(",")) - {""}
    T = tasks(redo); st = load_state(); todo = []
    for t in T:
        raw = ROOT / f"gen/{t['id']}_raw.mp4"
        rec = st.get(t["id"], {})
        if flag("--retime"):
            if not raw.exists(): sys.exit(f"段 {t['id']} 没有 {raw.relative_to(ROOT)}，无法 --retime")
            _retime_one(t, st); continue
        if raw.exists() and rec.get("sig") == t["sig"] and t["id"] not in redo:
            if not (ROOT / f"gen/{t['id']}.mp4").exists(): _retime_one(t, st)
            else: print(f"  = {t['id']} 已有（sig 一致）", flush=True)
        else:
            if raw.exists() or (ROOT / f"gen/{t['id']}.mp4").exists(): retire(t["id"])
            todo.append(t)
    if flag("--retime") or not todo:
        if not flag("--retime"): print("各段都齐了：finish.py cut")
        return

    for t in todo:
        for m in notes_for(t): print(f"  ⚠ 段 {t['id']}：{m}", flush=True)

    runner_str = E.get("runner_path") or os.environ.get("VIDEO_REMAKE_COLAB_RUNNER", "")
    if not runner_str:
        sys.exit("未配置 colab-h3 调度脚本：python3 configure.py --colab-runner /path/to/h3_colab_run.py")
    runner = Path(runner_str).expanduser().resolve()
    if not runner.is_file():
        sys.exit(f"colab-h3 调度脚本不存在：{runner}")

    jobs = []
    for t in todo:
        jobs.append({
            "mode": "flf2v", "stem": t["stem"], "prompt": t["prompt"],
            "first_frame": str(t["first"]), "last_frame": str(t["last"]),
            "width": W, "height": H, "frames": t["gen_frames"], "seed": t["seed"],
            "extra_fields": {"overall_soundscape": t["sound"], "non_diegetic_music": "N/A"},
        })
    BATCH_JSON.parent.mkdir(parents=True, exist_ok=True)
    BATCH_JSON.write_text(json.dumps({"jobs": jobs}, ensure_ascii=False, indent=2), encoding="utf-8")

    dry = flag("--dry-run")
    gpu = opt("--gpu") or E.get("gpu", "A100")
    steps = str(opt("--steps") or E.get("turbo_steps", 8))
    variant = opt("--variant") or E.get("variant", "fp8_scaled")
    cmd = [sys.executable, str(runner), "--batch", str(BATCH_JSON.resolve()),
           "--out-dir", str(COLAB_RAW_DIR.resolve()), "--mode", "flf2v",
           "--gpu", gpu, "--turbo-steps", steps, "--variant", variant]
    if E.get("auto_web", True) and not flag("--no-auto-web"):
        cmd.append("--auto-web")
        fb = E.get("web_gpu_fallback", "A100,L4")
        if fb: cmd += ["--web-gpu-fallback", str(fb)]
    if E.get("no_drive_cache"):
        cmd.append("--no-drive-cache")
    if dry:
        cmd.append("--dry-run")

    total_frames = sum(t["gen_frames"] for t in todo)
    if not dry and not flag("--confirm-boot"):
        print(f"已生成批处理清单 {BATCH_JSON.relative_to(ROOT)}：{len(todo)} 段，共 {total_frames} 帧，目标 GPU={gpu}（{steps} 步）。")
        print("为防误开机烧 CU，实跑前须先向用户报数并获同意，然后加 --confirm-boot 执行（可先跑 --dry-run 预检）。")
        sys.exit(2)

    COLAB_RAW_DIR.mkdir(parents=True, exist_ok=True)
    _acquire_lock()
    try:
        print(f"{'[DRY-RUN] ' if dry else ''}调用 Colab H3 整批调度：{len(todo)} 段 / {total_frames} 帧 → {COLAB_RAW_DIR.relative_to(ROOT)}", flush=True)
        r = subprocess.run(cmd, cwd=ROOT)
        if dry:
            sys.exit(r.returncode)
        # 绝不轻信退出码 0（runner 在 partial_done 时也会退出 0）：逐段核验产出、尺寸与比例
        ok_n, fail_ids = 0, []
        for t in todo:
            found = _find_colab_output(t["stem"])
            if not found or found.stat().st_size < 10000:
                print(f"  ✗ {t['id']} 未找到有效成片（期望 {t['stem']}_flf2v_v*.mp4）", flush=True)
                fail_ids.append(t["id"]); continue
            try:
                probe(found)
            except SystemExit:
                print(f"  ✗ {t['id']} 媒体校验失败：{found.name}", flush=True)
                fail_ids.append(t["id"]); continue
            raw_dst = ROOT / f"gen/{t['id']}_raw.mp4"
            tmp_dst = ROOT / f"gen/{t['id']}_raw.part.mp4"
            shutil.copy2(found, tmp_dst); tmp_dst.rename(raw_dst)
            _retime_one(t, st); ok_n += 1
        print(f"\nColab H3 批次核验完成：成功 {ok_n}/{len(todo)}" + (f"，缺失/失败：{fail_ids}" if fail_ids else ""))
        print("提醒：请复核 colab sessions 确认云端 GPU 实例已彻底清零（0.00/hr）。")
        if r.returncode != 0 or fail_ids:
            sys.exit(1)
    finally:
        _release_lock()


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "print": do_print()
    elif cmd == "run": do_run()
    else: sys.exit(__doc__)


if __name__ == "__main__":
    main()
