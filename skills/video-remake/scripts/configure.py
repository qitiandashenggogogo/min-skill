#!/usr/bin/env python3
"""写用户配置 ~/.config/video-remake/config.json（权限 600）。机器地址、密钥文件的位置、自己接的平台都在这里，不进工程、不进仓库。
只改传了的项，其余保留。

  python3 configure.py --show
  python3 configure.py --default-engine manual                                       # 工程没写 engine 时用哪一种生成视频

接一个平台或本地模型（名字自己起，工程里写 "engine": "<名字>"）：
  python3 configure.py --engine myapi --command 'python3 /path/to/myapi.py --first {first} --last {last} --prompt-file {prompt_file} --seconds {seconds} --out {out}'
                       [--durations 5,10] [--jobs 2] [--env-file ~/.config/video-remake/myapi.env]
  python3 configure.py --engine myapi --remove
  占位符和约定见 references/engines.md。

自己部署的 ComfyUI（engine = h3 用它生成；别的生成方式也用它做深度白模和抠人）：
  python3 configure.py --host my-gpu --comfy-root /path/to/ComfyUI --ports 8188,8190
  python3 configure.py --host local  --comfy-root /path/to/ComfyUI --ports 8188      # ComfyUI 就在这台机器上
  python3 configure.py --host lan-alias,vpn-alias ...                                # 多个 ssh 别名依次试
  python3 configure.py --comfy-host 10.0.0.5                                         # ComfyUI 没绑 127.0.0.1 时，它在那台机器上监听的地址
  python3 configure.py --start-command 'GPU={gpu} PORT={port} DYNVRAM={dynvram} COMFY=/path/to/ComfyUI bash /path/to/start_comfy.sh'

  python3 configure.py --od-env-file ~/.config/video-remake/opendesign.env           # engine = opendesign：密钥文件在哪（里面一行 OPENDESIGN_API_KEY=...）
  python3 configure.py --image-provider codex|mcp|command                            # 出图通道：codex（默认）/ mcp（art.py export+ingest）/ command（自定义脚本）
  python3 configure.py --image-model <模型名> [--image-extra-args "-c model_provider=magpie"]
  python3 configure.py --image-command 'python3 /path/to/img.py --prompt-file {prompt_file} --out {out}' [--image-env-file ~/.config/video-remake/img.env]

Colab MiniMax H3 批量调度（engine = colab-h3，纯首尾帧 FLF2V，一次开机跑整批）：
  python3 configure.py --colab-runner /path/to/h3_colab_run.py --colab-gpu A100 --colab-fallback A100,L4 [--colab-steps 8] [--colab-auto-web true|false]

注意：密钥绝不写进 config.json（--show 会打印配置），一律放在 chmod 600 的 --env-file 里。
"""
import argparse, json, os, re, shlex, sys
from common import config, config_path, BUILTIN_ENGINES, IMAGE_PROVIDERS

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
for a in ("--host", "--comfy-root", "--comfy-host", "--ports", "--start-command",
          "--image-provider", "--image-model", "--image-command", "--image-env-file", "--image-extra-args",
          "--od-env-file", "--colab-runner", "--colab-gpu", "--colab-fallback", "--colab-steps", "--colab-variant", "--colab-auto-web",
          "--default-engine", "--engine", "--command", "--durations", "--jobs", "--env-file"): ap.add_argument(a)
ap.add_argument("--colab-no-drive-cache", action="store_true")
ap.add_argument("--show", action="store_true"); ap.add_argument("--remove", action="store_true")
a = ap.parse_args()
c = config(); h = c.get("h3", {}); im = c.get("image", {}); ch = c.get("colab_h3", {})
if a.host: h["host"] = a.host.split(",") if "," in a.host else a.host
if a.comfy_root: h["comfy_root"] = a.comfy_root
if a.comfy_host: h["comfy_host"] = a.comfy_host
if a.ports: h["ports"] = [int(p) for p in a.ports.split(",")]
if a.start_command: h["start_command"] = a.start_command
if a.image_provider:
    if a.image_provider not in IMAGE_PROVIDERS:
        sys.exit(f"--image-provider 只能是 {' / '.join(IMAGE_PROVIDERS)}")
    im["provider"] = a.image_provider
if a.image_model: im["model"] = a.image_model
if a.image_command: im["command"] = a.image_command
if a.image_env_file: im["env_file"] = a.image_env_file
if a.image_extra_args is not None: im["extra_args"] = shlex.split(a.image_extra_args)
if a.colab_runner: ch["runner_path"] = a.colab_runner
if a.colab_gpu: ch["gpu"] = a.colab_gpu
if a.colab_fallback: ch["web_gpu_fallback"] = a.colab_fallback
if a.colab_steps: ch["turbo_steps"] = int(a.colab_steps)
if a.colab_variant: ch["variant"] = a.colab_variant
if a.colab_auto_web is not None: ch["auto_web"] = a.colab_auto_web.lower() in ("1", "true", "yes", "on")
if a.colab_no_drive_cache: ch["no_drive_cache"] = True
if h: c["h3"] = h
if im: c["image"] = im
if ch: c["colab_h3"] = ch
if a.od_env_file: c.setdefault("opendesign", {})["env_file"] = a.od_env_file
if a.engine:
    if a.engine in BUILTIN_ENGINES or not re.fullmatch(r"[A-Za-z0-9_-]+", a.engine):
        sys.exit(f"--engine 的名字用字母、数字、下划线、连字符，且不能是自带的 {' / '.join(BUILTIN_ENGINES)}")
    es = c.setdefault("engines", {})
    if a.remove: es.pop(a.engine, None)
    else:
        e = es.setdefault(a.engine, {})
        if a.command: e["command"] = a.command
        if a.durations: e["durations"] = [float(x) if "." in x else int(x) for x in a.durations.split(",")]
        if a.jobs: e["jobs"] = int(a.jobs)
        if a.env_file: e["env_file"] = a.env_file
        if not e.get("command"): sys.exit(f"第一次配 {a.engine} 要带 --command '...'")
        if "{out}" not in e["command"]: sys.exit("--command 里要有 {out}：生成的片子写到哪")
    if not es: c.pop("engines")
elif a.command or a.durations or a.jobs or a.env_file or a.remove:
    sys.exit("--command / --durations / --jobs / --env-file / --remove 要和 --engine <名字> 一起用")
if a.default_engine:
    if a.default_engine not in BUILTIN_ENGINES and a.default_engine not in c.get("engines", {}):
        sys.exit(f"--default-engine {a.default_engine}：自带的有 {' / '.join(BUILTIN_ENGINES)}，自己接的要先 --engine {a.default_engine} --command '...'")
    c["default_engine"] = a.default_engine
p = config_path()
if not a.show:
    p.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f: json.dump(c, f, ensure_ascii=False, indent=1)
    os.chmod(p, 0o600)
    print(f"已写入 {p}")
def _redact(obj):
    if isinstance(obj, dict):
        return {k: ("<REDACTED>" if re.search(r"key|token|secret|password|cookie", k, re.I) and "file" not in k.lower() else _redact(v))
                for k, v in obj.items()}
    if isinstance(obj, list): return [_redact(x) for x in obj]
    return obj


print(json.dumps(_redact(c), ensure_ascii=False, indent=1))
