"""回归测试：不需要显卡、不连任何机器和平台、不调出图。用 ffmpeg 生成一段测试视频，跑通拆片 → 分段校验 → 各种生成方式 → 拼片 → 节点图。
在本 skill 目录下跑：python3 -m pytest tests
"""
import json, os, shutil, subprocess, sys, time
from pathlib import Path
import pytest

S = Path(__file__).resolve().parent.parent / "scripts"
pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="没有 ffmpeg")


def run(proj, script, *args, ok=True, extra_env=None):
    env = {**os.environ, "VIDEO_REMAKE_CONFIG": str(proj / "user_config.json"), "VIDEO_REMAKE_ALLOW_LOW_DISK": "1"}
    if extra_env:
        env.update(extra_env)
    r = subprocess.run([sys.executable, str(S / script), *args], cwd=proj, capture_output=True, text=True, env=env)
    if ok: assert r.returncode == 0, r.stdout + r.stderr
    return r


@pytest.fixture()
def proj(tmp_path):
    p = tmp_path / "proj"; (p / "src").mkdir(parents=True)
    src = p / "src/clip.mp4"      # 12 秒、30fps、带声音的测试片
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=12",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=12", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(src)], check=True)
    (p / "project.json").write_text(json.dumps({"title": "t", "source": str(src), "source_rights": "own", "size": [320, 192], "job": "vr_test", "engine": "h3"}))
    (p / "world.json").write_text(json.dumps({"setting": "a test world", "style": "test style", "purge": "nothing",
                                              "hero": {"was": "the ball", "now": "a red kite"},
                                              "cast": {"kite": {"kind": "prop", "label": "风筝", "name": "the kite", "desc": "A red kite."}}}))
    (p / "plan.json").write_text(json.dumps({
        "segments": [{"id": "A", "start": 0, "len": 124, "desc": "d1", "cam": "c1"}, {"id": "B", "start": 123, "len": 141, "desc": "d2"}],
        "keys": [{"f": 0, "edit": "e0", "cast": ["kite"]}, {"f": 60, "anchor": True, "edit": "e60"}, {"f": 123, "edit": "e123"}, {"f": 263, "edit": "e263"}]}))
    (p / "user_config.json").write_text(json.dumps({"h3": {"host": "local", "comfy_root": "/nonexistent/ComfyUI", "ports": [8188]}}))
    return p


def test_prep_and_keys(proj):
    out = run(proj, "prep.py", "ref").stdout
    assert "288 帧" in out and "有音轨" in out          # 12 秒 × 24fps
    assert (proj / "ref/ref.mp4").exists() and (proj / "ref/audio.wav").exists() and (proj / "qc/overview.jpg").exists()
    run(proj, "prep.py", "keys")
    assert sorted(f.name for f in (proj / "keys/src").glob("*.png")) == ["f0000.png", "f0060.png", "f0123.png", "f0263.png"]
    from PIL import Image
    assert Image.open(proj / "keys/src/f0000.png").size == (320, 192)


@pytest.mark.parametrize("bad, msg", [
    ({"len": 120}, "17k+5"),                 # 帧数不在 H3 的格子上
    ({"start": 130}, "共用一张关键帧"),        # 一镜到底时两段没有共用帧
])
def test_plan_is_validated(proj, bad, msg):
    D = json.loads((proj / "plan.json").read_text()); D["segments"][1].update(bad)
    (proj / "plan.json").write_text(json.dumps(D))
    r = run(proj, "gen.py", "print", ok=False)
    assert r.returncode != 0 and msg in r.stderr + r.stdout


def test_missing_boundary_key(proj):
    run(proj, "prep.py", "ref")
    D = json.loads((proj / "plan.json").read_text()); D["keys"] = [k for k in D["keys"] if k["f"] != 123]
    (proj / "plan.json").write_text(json.dumps(D))
    r = run(proj, "prep.py", "keys", ok=False)
    assert r.returncode != 0 and "123" in r.stderr + r.stdout


def test_source_rights_required(proj):
    P = json.loads((proj / "project.json").read_text()); P["source_rights"] = "whatever"
    (proj / "project.json").write_text(json.dumps(P))
    r = run(proj, "prep.py", "ref", ok=False)
    assert r.returncode != 0 and "source_rights" in r.stderr + r.stdout


def test_pad_and_crop_round_trip(proj, tmp_path):
    sys.path.insert(0, str(S))
    os.chdir(proj)
    import importlib, common; importlib.reload(common)
    from PIL import Image
    src = tmp_path / "a.png"; Image.new("RGB", (1024, 768), (10, 200, 30)).save(src)
    pad = tmp_path / "p.png"; common.pad_to_canvas(src, pad, 1024, 768)
    w, h = Image.open(pad).size
    assert abs(w / h - 1.5) < 0.01                       # 4:3 补成 3:2
    out = tmp_path / "o.png"; Image.open(pad).resize((1536, 1024)).save(out); common.crop_from_canvas(out, 1024, 768)
    assert Image.open(out).size == (1024, 768)
    pad2 = tmp_path / "p2.png"; common.pad_to_canvas(src, pad2, 1152, 640)      # 16:9 → 上下补
    w, h = Image.open(pad2).size
    assert abs(w / h - 1.5) < 0.01 and w == 1152


def test_key_prompt_and_print(proj):
    run(proj, "prep.py", "ref"); run(proj, "prep.py", "keys")
    out = run(proj, "art.py", "keys", "--dry", "--only", "0").stdout
    assert "EDIT the first attached image" in out and "a red kite" in out and "design sheet of the kite" in out
    out = run(proj, "gen.py", "print").stdout
    assert "段 A" in out and "锚点 [60]" in out and "<Picture 2>" in out and "还没有关键帧" in out


def test_workflow_graph(proj):
    run(proj, "prep.py", "ref"); run(proj, "prep.py", "keys")
    code = ("import sys, json; sys.argv=['gen_h3.py']; sys.path.insert(0, %r); import gen_h3 as gen, h3_client as h3; c=h3.conf(); t=gen.tasks(set())[0]\n"
            "g=gen.workflow(c, t, 8); k={**t, 'keep_scene': True}; g2=gen.workflow(c, k, 8); n={**t, 'control': False}; g3=gen.workflow(c, n, 20)\n"
            "print(json.dumps([sorted({v['class_type'] for v in x.values()}) for x in (g, g2, g3)]))") % str(S)
    env = {**os.environ, "VIDEO_REMAKE_CONFIG": str(proj / "user_config.json")}
    r = subprocess.run([sys.executable, "-c", code], cwd=proj, capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr
    a, b, c = json.loads(r.stdout.strip().splitlines()[-1])
    for need in ("MiniMaxH3ImageToVideo", "MiniMaxH3AddGuide", "MiniMaxH3FunControlNetApply", "MiniMaxH3TurboSampler", "ModelPatchLoader"):
        assert need in a
    assert "ImageToMask" in b and "GrowMask" in b and "ImageToMask" not in a          # 只换人时才接遮罩
    assert "MiniMaxH3FunControlNetApply" not in c and "KSampler" in c and "MiniMaxH3TurboSampler" not in c


def test_cut_compare_board(proj):
    run(proj, "prep.py", "ref"); run(proj, "prep.py", "keys")
    (proj / "gen").mkdir(); (proj / "keys/new").mkdir(parents=True)
    for f in (proj / "keys/src").glob("*.png"): shutil.copy(f, proj / "keys/new" / f.name)
    for sid, a, n in (("A", 0, 124), ("B", 123, 141)):          # 用原片切片冒充生成结果（带一条静音轨）
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(proj / "ref/ref.mp4"), "-f", "lavfi", "-i", "anullsrc=r=32000:cl=stereo",
                        "-vf", f"select='between(n\\,{a}\\,{a + n - 1})',setpts=N/24/TB", "-frames:v", str(n), "-r", "24",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(proj / f"gen/{sid}.mp4")], check=True)
    out = run(proj, "finish.py", "cut").stdout
    assert "264 帧" in out and "声音：source" in out            # 124 + 141 − 1（共用帧只留一次）
    run(proj, "finish.py", "cut", "--audio", "gen"); run(proj, "finish.py", "cut", "--audio", "mix")
    run(proj, "finish.py", "seams"); run(proj, "finish.py", "strip", "--step", "48"); run(proj, "finish.py", "compare")
    assert (proj / "qc/seams.jpg").exists() and (proj / "out/t_对照_左右.mp4").exists() and list((proj / "qc").glob("result_*.jpg"))
    (proj / "ctrl").mkdir(); shutil.copy(proj / "ref/ref.mp4", proj / "ctrl/depth.mp4")      # 有白模、生成时也用了它：三联
    run(proj, "finish.py", "compare"); assert (proj / "out/t_对照.mp4").exists()
    out = run(proj, "board.py").stdout
    html = (proj / "board.html").read_text()
    assert "board.html" in out and '"id": "seg_A"' in html and "keys/new/f0060.png" in html and "out/t.mp4" in html


def test_cancelled_segment_blocks_cut(proj):
    run(proj, "prep.py", "ref")
    r = run(proj, "finish.py", "cut", ok=False)
    assert r.returncode != 0 and "还没生成" in r.stderr + r.stdout


# ---------------- 生成方式不绑定平台 ----------------
def frames(path):
    t = subprocess.run(["ffmpeg", "-i", str(path), "-map", "0:v:0", "-f", "null", "-"], capture_output=True, text=True).stderr
    return int(__import__("re").findall(r"frame=\s*(\d+)", t)[-1])


def clip(path, secs, fps=25, hold=0.0):
    """冒充平台生成的片段：secs 秒，结尾再停住 hold 秒"""
    path.parent.mkdir(parents=True, exist_ok=True)
    vf = ["-vf", f"tpad=stop_mode=clone:stop_duration={hold}"] if hold else []
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=size=320x192:rate={fps}:duration={secs}", *vf,
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)], check=True)


def use(proj, engine, config=None):
    """换一种生成方式：段长不用落在 H3 的格子上"""
    P = json.loads((proj / "project.json").read_text()); P.pop("engine", None)
    if engine: P["engine"] = engine
    (proj / "project.json").write_text(json.dumps(P))
    (proj / "plan.json").write_text(json.dumps({
        "segments": [{"id": "A", "start": 0, "len": 73, "desc": "d1", "cam": "c1"}, {"id": "B", "start": 72, "len": 49, "desc": "d2", "rest": "end"}],
        "keys": [{"f": 0, "edit": "e0", "cast": ["kite"]}, {"f": 40, "anchor": True, "edit": "e40"}, {"f": 72, "edit": "e72", "recompose": True}, {"f": 120, "edit": "e120"}]}))
    (proj / "user_config.json").write_text(json.dumps(config or {}))
    run(proj, "prep.py", "ref"); run(proj, "prep.py", "keys")
    (proj / "keys/new").mkdir(parents=True, exist_ok=True)
    for f in (proj / "keys/src").glob("*.png"): shutil.copy(f, proj / "keys/new" / f.name)


def test_engine_is_users_choice(proj):
    use(proj, None)
    r = run(proj, "gen.py", "print", ok=False)
    assert r.returncode != 0 and "还没定用什么生成视频" in r.stderr and "manual" in r.stderr
    use(proj, None, {"default_engine": "manual"})
    assert "manual" in run(proj, "gen.py", "which").stdout
    use(proj, "manual"); P = json.loads((proj / "project.json").read_text())
    (proj / "project.json").write_text(json.dumps({**P, "engine": "nope"}))
    assert "nope" in run(proj, "gen.py", "print", ok=False).stderr
    (proj / "project.json").write_text(json.dumps(P))  # 没配任何机器也不报错
    out = run(proj, "doctor.py").stdout
    assert "manual" in out and "这个工程用的" in out


def test_manual_pack_round_trip(proj):
    use(proj, "manual")
    out = run(proj, "gen.py", "run").stdout
    pack = proj / "gen/pack/A"
    assert "还差 2 段" in out and (pack / "first.png").exists() and (pack / "last.png").exists() and (pack / "anchor_f0040.png").exists()
    assert "begins exactly on the first-frame image" in (pack / "prompt.txt").read_text() and "3.00 秒" in (pack / "说明.txt").read_text()
    assert "does not slow down" in (pack / "prompt.txt").read_text()                   # 后面还有段：结尾不要停
    assert "does not slow down" not in (proj / "gen/pack/B/prompt.txt").read_text()    # 最后一段、又写了 rest
    clip(pack / "from_some_platform.mp4", 5, hold=0.4); clip(proj / "gen/pack/B/x.mov", 4)
    out = run(proj, "gen.py", "run").stdout
    assert "各段都齐了" in out and "去掉结尾停住的" in out
    assert frames(proj / "gen/A.mp4") == 73 and frames(proj / "gen/B.mp4") == 49
    assert "已有" in run(proj, "gen.py", "run").stdout
    from PIL import Image                               # 关键帧重做过：旧片子不算数，包重写
    Image.new("RGB", (320, 192), (200, 30, 30)).save(proj / "keys/new/f0072.png")
    out = run(proj, "gen.py", "run").stdout
    assert "包已重写" in out and "还差 2 段" in out and not (proj / "gen/A.mp4").exists() and list((proj / "gen/_old").glob("A_raw_*.mp4"))
    run(proj, "finish.py", "cut", ok=False)


def test_command_engine(proj):
    cmd = "ffmpeg -v error -y -f lavfi -i testsrc2=size=320x192:rate=25:duration={seconds} -pix_fmt yuv420p {out}"
    use(proj, "fake", {"engines": {"fake": {"command": cmd, "durations": [4, 8], "jobs": 2}}})
    out = run(proj, "gen.py", "print").stdout
    assert "生成 4 秒" in out and "用不上" in out            # 只吃首尾帧：段内锚点要提醒
    out = run(proj, "gen.py", "run").stdout
    assert "要生成 2 段" in out and frames(proj / "gen/A.mp4") == 73 and frames(proj / "gen/B.mp4") == 49 and (proj / "gen/log/A.log").exists()
    assert "要生成" not in run(proj, "gen.py", "run").stdout                        # 做过的不重做
    run(proj, "finish.py", "cut"); out = run(proj, "finish.py", "compare", "--labels", "原片,新版").stdout
    assert (proj / "out/t_对照_左右_标注.mp4").exists()                                # 没用白模当控制：只放左右两屏
    assert "--labels 要 2 个" in run(proj, "finish.py", "compare", "--labels", "a,b,c", ok=False).stderr
    run(proj, "board.py"); html = (proj / "board.html").read_text()
    assert '"id": "ctrl_A"' not in html and "对照_左右_标注.mp4" in html and "fake" in html
    use(proj, "broken", {"engines": {"broken": {"command": "false {out}"}}})
    r = run(proj, "gen.py", "run", "--redo", "A", ok=False)
    assert r.returncode != 0 and "✗ A" in r.stdout


def test_configure_engine(proj):
    (proj / "user_config.json").write_text("{}")
    run(proj, "configure.py", "--engine", "mine", "--command", "tool --first {first} --out {out}", "--durations", "5,10", "--jobs", "3")
    run(proj, "configure.py", "--default-engine", "mine")
    c = json.loads((proj / "user_config.json").read_text())
    assert c["engines"]["mine"]["durations"] == [5, 10] and c["default_engine"] == "mine" and "h3" not in c
    assert "{out}" in run(proj, "configure.py", "--engine", "bad", "--command", "tool", ok=False).stderr
    assert run(proj, "configure.py", "--engine", "h3", "--command", "tool {out}", ok=False).returncode != 0


def test_segs_units(proj):
    use(proj, "manual"); clip(proj / "held.mp4", 3, hold=0.4)
    code = ("import sys, json; sys.path.insert(0, %r); import segs\n"
            "S=[{'id':'a'},{'id':'b','rest':'both'},{'id':'c','cut':True},{'id':'d'}]\n"
            "print(json.dumps([segs.pick([4,5],3.6), segs.pick([4,5],7), segs.pick([5,10],5.1), segs.tail_hold('held.mp4'), segs.tail_hold('nope.mp4'),"
            " [bool(segs.flow_of(i,S)) for i in range(4)]]))") % str(S)
    env = {**os.environ, "VIDEO_REMAKE_CONFIG": str(proj / "user_config.json")}
    r = subprocess.run([sys.executable, "-c", code], cwd=proj, capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr
    p1, p2, p3, hold, none, flow = json.loads(r.stdout.strip().splitlines()[-1])
    assert (p1, p2, p3) == (4, 5, 5) and 72 <= hold <= 76 and none is None            # 3 秒 × 25fps：第 74 帧之后是停住的
    assert flow == [True, False, True, True]                                         # b 写了 rest、后面又是硬切：不加；c 是硬切进来的，但它后面还接着 d


def test_recompose_prompt(proj):
    use(proj, "manual")
    out = run(proj, "art.py", "keys", "--dry", "--only", "72").stdout
    assert "Create a NEW frame" in out and "e72" in out


# ---------------- 增强层：禁词、磁盘门禁、MCP 导出回收、比例校验、静音/不覆盖、Colab H3 ----------------
def test_forbidden_atmosphere_words_guard(proj):
    use(proj, "manual")
    W = json.loads((proj / "world.json").read_text())
    W["setting"] = "morning room with golden sunbeam and light haze"
    (proj / "world.json").write_text(json.dumps(W))
    r1 = run(proj, "art.py", "export", ok=False)
    assert r1.returncode != 0 and "sunbeam" in r1.stderr and "haze" in r1.stderr
    r2 = run(proj, "gen.py", "print", ok=False)
    assert r2.returncode != 0 and "sunbeam" in r2.stderr
    # 本地 h3 路径同样受控（不依赖 segs）
    P = json.loads((proj / "project.json").read_text()); P["engine"] = "h3"
    (proj / "project.json").write_text(json.dumps(P))
    (proj / "plan.json").write_text(json.dumps({
        "segments": [{"id": "A", "start": 0, "len": 124, "desc": "soft mist over window"}],
        "keys": [{"f": 0, "edit": "e0"}, {"f": 123, "edit": "e123"}]}))
    r3 = run(proj, "gen.py", "print", ok=False)
    assert r3.returncode != 0 and "mist" in r3.stderr
    # 显式否定词放行（no haze / 无雾气）
    W["setting"] = "clean bright bedroom, no haze, no floating particles, 无雾气"
    (proj / "world.json").write_text(json.dumps(W))
    (proj / "plan.json").write_text(json.dumps({
        "segments": [{"id": "A", "start": 0, "len": 124, "desc": "clean air, no mist"}],
        "keys": [{"f": 0, "edit": "e0"}, {"f": 123, "edit": "e123"}]}))
    run(proj, "gen.py", "print")


def test_disk_space_guard(proj):
    r = run(proj, "prep.py", "ref", ok=False, extra_env={"VIDEO_REMAKE_ALLOW_LOW_DISK": "0", "VIDEO_REMAKE_MIN_DISK_GB": "999999"})
    assert r.returncode != 0 and "磁盘可用空间不足" in r.stderr


def test_art_export_and_ingest_native_aspect(proj):
    use(proj, "manual")
    for p in (proj / "keys/new").glob("*.png"): p.unlink()
    out = run(proj, "art.py", "export").stdout
    assert "qc/art_tasks.json" in out and "垫边 关" in out
    tasks = json.loads((proj / "qc/art_tasks.json").read_text())["tasks"]
    key_tasks = [t for t in tasks if t["kind"] == "key"]
    assert len(key_tasks) == 4 and all(t["padded"] is False for t in key_tasks)
    assert all("mirrored padding" not in t["prompt"] for t in key_tasks)
    from PIL import Image
    # 故意喂入错误方向（竖图 192x320 进横屏 320x192 工程）必须被拦
    (proj / "keys/raw").mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (192, 320), (80, 120, 160)).save(proj / "keys/raw/f0000.png")
    bad = run(proj, "art.py", "ingest", "--only", "0", ok=False)
    assert bad.returncode != 0 and "比例错配" in bad.stderr
    # 换成正确比例 640x384（与 320x192 同比例）应成功回收到 keys/new/
    for k in key_tasks:
        Image.new("RGB", (640, 384), (40, 180, 90)).save(k["raw_out"])
    out2 = run(proj, "art.py", "ingest").stdout
    assert "已回收 4 张关键帧" in out2 and Image.open(proj / "keys/new/f0000.png").size == (320, 192)


def test_manual_manifest_routes_stale_and_ratio_guard(proj):
    use(proj, "manual")
    jout = run(proj, "gen.py", "print", "--json").stdout
    items = json.loads(jout)
    assert len(items) == 2 and items[0]["aspect_ratio"] == "16:9"
    run(proj, "gen.py", "run")
    manifest = json.loads((proj / "gen/pack/manifest.json").read_text())
    routes = json.loads((proj / "gen/pack/routes.json").read_text())
    assert len(manifest["segments"]) == 2 and "A" in routes and routes["A"]["backend"] == "unassigned"
    # 模拟晚到的旧片（mtime 早于 pack 创建时间）应被忽略
    stale_vid = proj / "gen/pack/A/late_old.mp4"
    clip(stale_vid, 4)
    old_ts = time.time() - 3600
    os.utime(stale_vid, (old_ts, old_ts))
    assert "还差 2 段" in run(proj, "gen.py", "run").stdout
    # 模拟横竖屏错配（竖屏 192x320 喂给 320x192 工程）应报错
    wrong_ratio = proj / "gen/pack/A/wrong.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=192x320:rate=25:duration=4",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(wrong_ratio)], check=True)
    r_bad = run(proj, "gen.py", "run", ok=False)
    assert r_bad.returncode != 0 and "比例错配" in r_bad.stderr
    wrong_ratio.unlink()
    # 放入匹配 sig 的正确比例视频
    sig_a = manifest["segments"][0]["sig"]
    sig_b = manifest["segments"][1]["sig"]
    clip(proj / f"gen/pack/A/result_{sig_a}.mp4", 4, hold=0.3)
    clip(proj / f"gen/pack/B/result_{sig_b}.mp4", 3)
    assert "各段都齐了" in run(proj, "gen.py", "run").stdout


def test_finish_silent_missing_audio_and_versioning(proj):
    use(proj, "manual")
    P = json.loads((proj / "project.json").read_text())
    P["profile"] = "curtain-tiktok"
    (proj / "project.json").write_text(json.dumps(P))
    # 两段都无音轨（模拟部分 MCP/Veo 输出）
    clip(proj / "gen/A.mp4", 73 / 24, fps=24)
    clip(proj / "gen/B.mp4", 49 / 24, fps=24)
    # 1. profile=curtain-tiktok 默认出 silent（无音轨），且干净 air 描述生效
    pout = run(proj, "gen.py", "print").stdout
    assert "The air is perfectly clean" in pout
    out1 = run(proj, "finish.py", "cut").stdout
    assert "声音：silent" in out1 and (proj / "out/t.mp4").exists()
    # 校验确实没有音轨
    info = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(proj / "out/t.mp4")], capture_output=True, text=True).stderr
    assert "Audio:" not in info
    # 2. 再次 cut（--audio gen，面对无音轨输入段用 anullsrc 兜底不崩，且自动写 t_v2.mp4 不覆盖 t.mp4）
    out2 = run(proj, "finish.py", "cut", "--audio", "gen").stdout
    assert "out/t_v2.mp4" in out2 and (proj / "out/t.mp4").exists() and (proj / "out/t_v2.mp4").exists()
    info2 = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(proj / "out/t_v2.mp4")], capture_output=True, text=True).stderr
    assert "Audio:" in info2


def test_colab_h3_batch_gate_and_partial_fail(proj, tmp_path):
    # 造一个可控的伪 h3_colab_run.py（支持 --dry-run，实跑时第 1 次故意只产第 1 段并返回退出码 0 模拟 partial_done）
    runner = tmp_path / "fake_h3_colab_run.py"
    flag_file = tmp_path / "run_count.txt"
    runner.write_text(f"""#!/usr/bin/env python3
import json, subprocess, sys
from pathlib import Path
args = sys.argv[1:]
batch = Path(args[args.index('--batch') + 1])
out_dir = Path(args[args.index('--out-dir') + 1])
if '--dry-run' in args:
    data = json.loads(batch.read_text())
    print('DRY_OK jobs=' + str(len(data['jobs'])))
    sys.exit(0)
out_dir.mkdir(parents=True, exist_ok=True)
n = int(Path({str(flag_file)!r}).read_text()) + 1 if Path({str(flag_file)!r}).exists() else 1
Path({str(flag_file)!r}).write_text(str(n))
jobs = json.loads(batch.read_text())['jobs']
limit = 1 if n == 1 else len(jobs)
for j in jobs[:limit]:
    dst = out_dir / (j['stem'] + '_flf2v_v1.mp4')
    secs = max(1.0, j['frames'] / 24.0)
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi',
                    '-i', f"testsrc2=size={{j['width']}}x{{j['height']}}:rate=24:duration={{secs:.3f}}",
                    '-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(dst)], check=True)
sys.exit(0)
""", encoding="utf-8")
    use(proj, "colab-h3", {"colab_h3": {"runner_path": str(runner), "gpu": "A100"}})
    assert "不吃控制视频，不吃段内锚点" in run(proj, "gen.py", "which").stdout
    pjson = json.loads(run(proj, "gen.py", "print", "--json").stdout)
    assert pjson["total_segments"] == 2 and pjson["segments"][0]["gen_frames"] == 73  # 73 = 17*4+5
    assert "<Picture 1>" in pjson["segments"][0]["prompt"]
    # 1. 不带 --confirm-boot 必须拦截（退出码 2）
    r_gate = run(proj, "gen.py", "run", ok=False)
    assert r_gate.returncode == 2 and "--confirm-boot" in r_gate.stdout
    # 2. --dry-run 放行并调用 runner 预检
    assert "DRY_OK jobs=2" in run(proj, "gen.py", "run", "--dry-run").stdout
    # 3. 第 1 次实跑模拟 partial_done（runner 退出 0 但缺段 B）：适配器必须返回非 0，且段 A 已安全落袋
    r_part = run(proj, "gen.py", "run", "--confirm-boot", ok=False)
    assert r_part.returncode == 1 and "缺失/失败：['B']" in r_part.stdout and (proj / "gen/A.mp4").exists()
    # 4. 重跑只补跑缺的段 B（batch 清单里只有 1 条）并全部完成
    out_ok = run(proj, "gen.py", "run", "--confirm-boot").stdout
    assert "已有（sig 一致）" in out_ok and (proj / "gen/B.mp4").exists()
    assert frames(proj / "gen/A.mp4") == 73 and frames(proj / "gen/B.mp4") == 49
    batch_after = json.loads((proj / "gen/colab_h3_batch.json").read_text())
    assert len(batch_after["jobs"]) == 1 and batch_after["jobs"][0]["stem"].startswith("B_")


def test_product_scene_lock_chain_ref_and_audit_sheet(proj):
    use(proj, "manual")
    from PIL import Image
    (proj / "refs").mkdir(exist_ok=True)
    Image.new("RGB", (200, 200), (20, 40, 80)).save(proj / "refs/prod.jpg")
    W = json.loads((proj / "world.json").read_text())
    W["product_lock"] = {
        "name": "Navy Cairn plaid velvet curtain",
        "structure": "Back Tab 6 pleats",
        "hardware": "Brushed brass spherical finial",
        "forbid": "bunched rod-pocket gathering",
        "refs": ["refs/prod.jpg"],
    }
    W["scene_lock"] = {
        "lighting": "Bright clean 5200K daylight",
        "decor": "Framed linen artwork on right wall",
    }
    (proj / "world.json").write_text(json.dumps(W))
    D = json.loads((proj / "plan.json").read_text())
    D["keys"][1]["chain_ref"] = [0]
    D["keys"][2]["no_scene_decor"] = True
    (proj / "plan.json").write_text(json.dumps(D))
    for p in (proj / "keys/new").glob("*.png"): p.unlink()
    run(proj, "art.py", "export")
    tasks = json.loads((proj / "qc/art_tasks.json").read_text())["tasks"]
    kt = {t["id"]: t for t in tasks if t["kind"] == "key"}
    k1_id = f"f{D['keys'][1]['f']:04d}"
    k2_id = f"f{D['keys'][2]['f']:04d}"
    assert "PRODUCT CONSISTENCY LOCK" in kt["f0000"]["prompt"] and "bunched rod-pocket gathering" in kt["f0000"]["prompt"]
    assert "SCENE & DECOR CONSISTENCY LOCK" in kt["f0000"]["prompt"]
    assert "SCENE & DECOR CONSISTENCY LOCK" not in kt[k2_id]["prompt"]
    assert any(r.endswith("refs/prod.jpg") for r in kt["f0000"]["reference_images"])
    assert any(r.endswith("f0000.png") for r in kt[k1_id]["reference_images"])
    # 禁词扫描必须覆盖 product_lock / scene_lock
    W["scene_lock"]["lighting"] = "golden sunbeam haze"
    (proj / "world.json").write_text(json.dumps(W))
    bad = run(proj, "art.py", "export", ok=False)
    assert bad.returncode != 0 and "sunbeam" in bad.stderr
    W["scene_lock"]["lighting"] = "Bright clean 5200K daylight"
    (proj / "world.json").write_text(json.dumps(W))
    # 回收入图后自动生成商品巡检板 qc/product_audit.jpg，且 segs 提示词带紧凑商品锁且无双句号
    (proj / "keys/raw").mkdir(parents=True, exist_ok=True)
    for t in kt.values():
        Image.new("RGB", (640, 384), (30, 50, 90)).save(t["raw_out"])
    out_ing = run(proj, "art.py", "ingest").stdout
    assert "qc/product_audit.jpg" in out_ing and (proj / "qc/product_audit.jpg").exists()
    pout = run(proj, "gen.py", "print").stdout
    assert "Maintain exact product consistency" in pout and ".." not in pout


def test_local_clay_and_has_person_leak_guard(proj, tmp_path):
    use(proj, "manual")
    W = json.loads((proj / "world.json").read_text()); W["people"] = "clay"
    (proj / "world.json").write_text(json.dumps(W))
    D = json.loads((proj / "plan.json").read_text()); D["keys"][0]["has_person"] = True
    (proj / "plan.json").write_text(json.dumps(D))
    for p in (proj / "keys/new").glob("*.png"): p.unlink()
    # 1. 无灰模时 export 必须硬拦截，绝不静默外传原片真人
    r_blk = run(proj, "art.py", "export", ok=False)
    assert r_blk.returncode != 0 and "防止原片真人外传" in r_blk.stderr
    # 2. 桩 depth_engine：先模拟漏检（全黑输出），control.py local-clay 必须报错拦截
    fake_eng = tmp_path / "fake_depth_engine.py"
    mode_file = tmp_path / "mode.txt"
    fake_eng.write_text(f"""#!/usr/bin/env python3
import subprocess, sys
from pathlib import Path
out = sys.argv[2]
is_p = '--person-only' in sys.argv
mode = Path({str(mode_file)!r}).read_text().strip()
color = 'black' if (is_p and mode == 'miss') else ('white' if is_p else 'gray')
subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', f'color=c={{color}}:s=320x192:r=24:d=0.1',
                '-c:v', 'libx264', '-pix_fmt', 'yuv420p', out], check=True)
""", encoding="utf-8")
    fake_eng.chmod(0o755)
    mode_file.write_text("miss")
    r_miss = run(proj, "control.py", "local-clay", "--engine", str(fake_eng), ok=False)
    assert r_miss.returncode != 0 and "漏检阻断" in r_miss.stderr
    # 3. 模拟正常检出：生成 keys/clay/f0000.png + qc/local_clay_audit.jpg，随后 art.py export 放行且指向灰模
    mode_file.write_text("hit")
    r_ok = run(proj, "control.py", "local-clay", "--engine", str(fake_eng)).stdout
    assert "keys/clay/f0000.png" in r_ok and (proj / "qc/local_clay_audit.jpg").exists()
    run(proj, "art.py", "export")
    tasks = json.loads((proj / "qc/art_tasks.json").read_text())["tasks"]
    t0 = next(t for t in tasks if t["id"] == "f0000")
    assert t0["clay"] is True and t0["source_image"].endswith("keys/clay/f0000.png")


def test_short_trim_align_and_cut_check_and_916_compare(proj):
    use(proj, "manual")
    P = json.loads((proj / "project.json").read_text())
    P["durations"] = [3, 4, 6]
    P["size"] = [192, 320]
    P["out_size"] = [216, 384]  # 轻微比例舍入差：192/320=0.6 vs 216/384=0.5625，测试 compare hstack 不炸
    (proj / "project.json").write_text(json.dumps(P))
    # 重建竖屏 ref.mp4
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=192x320:rate=24:duration=4",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(proj / "ref/ref.mp4")], check=True)
    D = {
        "segments": [
            {"id": "A", "start": 0, "len": 24, "align": "trim", "trim_anchor": "center", "desc": "short trim"},
            {"id": "B", "start": 24, "len": 48, "cut": True, "desc": "second cut"},
        ],
        "keys": [{"f": 0, "edit": "e0"}, {"f": 23, "edit": "e23"}, {"f": 24, "edit": "e24"}, {"f": 71, "edit": "e71"}],
    }
    (proj / "plan.json").write_text(json.dumps(D))
    from PIL import Image
    for f in (0, 23, 24, 71):
        Image.new("RGB", (192, 320), (40, 80, 120)).save(proj / f"keys/new/f{f:04d}.png")
    run(proj, "gen.py", "run")
    manifest = json.loads((proj / "gen/pack/manifest.json").read_text())
    assert manifest["segments"][0]["duration"] == 3 and manifest["segments"][0]["align"] == "trim"
    # 放回 3s 竖屏片：A 应走 1.00× 原速裁切（精确 24 帧、裁掉多余 48 帧）
    for seg in manifest["segments"]:
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=216x384:rate=24:duration=3",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", seg["recommended_output"]], check=True)
    out = run(proj, "gen.py", "run").stdout
    assert "1.00× 原速裁切 center" in out and frames(proj / "gen/A.mp4") == 24 and frames(proj / "gen/B.mp4") == 48
    run(proj, "finish.py", "cut")
    assert "qc/cut_check.jpg" in run(proj, "finish.py", "cut-check").stdout and (proj / "qc/cut_check.jpg").exists()
    out_cmp = run(proj, "finish.py", "compare", "--labels", "原片,新版").stdout
    assert "对照_左右_标注.mp4" in out_cmp
