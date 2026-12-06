# 踩坑记录（NOTES.md）

<!-- 新记录插在这一行下面 -->

## 2026-12-06 9:16 竖屏实片验证：finish.py compare 高度舍入失配

- **问题描述**：TikTok 9:16 实片工程配置 `size: [640, 1152]`（32 倍数）与 `out_size: [1080, 1920]` 时，执行 `finish.py compare` 报 `Input 1 height 1706 does not match input 0 height 1728`，`hstack` 滤镜初始化失败并留下 0 字节空文件。
- **原因分析**：`640/1152`（0.5556）与 `1080/1920`（0.5625）存在 1.2% 宽高比舍入差，`do_compare()` 原先对 `ref.mp4` 和 `out` 成片均使用 `scale={pw}:-2` 自动推算高度，导致左屏 1728px 与右屏 1706px 不一致。
- **解决方案**：在 `finish.py` 的 `do_compare()` 中按成片输出比例预计算统一偶数高度 `ph = round(pw * OH / OW / 2) * 2`，将 `ref`、深度图与成片全部显式 `scale={pw}:{ph}:flags=lanczos` 后再 `hstack`，实片验证产出 `1920×1706` 对照视频通过，22 项回归测试全绿。

## 2026-12-06 video-remake 二改会审与落地踩坑

- **问题描述**：
  1. 初版架构误把本机 Colab MiniMax H3 当成带深度白模与段内锚点的完整 H3，并计划对其传 `keep_tail=True`；
  2. 新建目录放进 `~/.config/magpie/library/skills/video-remake` 后直接跑 `magpie library skill agents` 报 `no skill called video-remake`；
  3. 仅在 `segs.py` 加粉尘/光束禁词门禁会漏掉 `art.py` 与 `gen_h3.py`，且未豁免 `no haze` 等显式否定词会误杀洁净空气模板。
- **原因分析**：
  1. 本机 Colab 调度脚本 `h3_colab_run.py` 仅包含 `t2v/i2v/flf2v` 工作流，没有 `MiniMaxH3FunControlNetApply` / `MiniMaxH3AddGuide` 节点，且单段失败返回 `partial_done` 时进程退出码仍为 `0`；
  2. Magpie CLI 需要先由 `magpie library sync` 把新目录写进 `library.json`，之后 `magpie library skill agents` 才能认到该技能名；
  3. `art.py` 和 `gen_h3.py` 均只 `import common`，不经过 `segs.py`。
- **解决方案**：
  1. 在 `common.py` 将 `colab-h3` 标为 `control=False, anchors=False`，`gen_colab_h3.py` 强制 `--confirm-boot` 门禁、按段 `stem` 逐一核验产片与比例、除末段/`rest=end` 外统一 `keep_tail=False` 自动裁除段尾停顿帧；
  2. 同步新 Skill 进 Magpie 库时先 `magpie library sync`，再跑 `magpie library skill agents <name> ...` + 二次 `sync`；
  3. 全通道禁词（含前置否定词豁免）与 20 GiB 磁盘门禁统一下沉到 `common.py`，由 `art.py` / `segs.py` / `gen_h3.py` / `gen_colab_h3.py` / `prep.py` / `doctor.py` 共享，并以 22 项离线回归 + 变异反证测试锁定。
