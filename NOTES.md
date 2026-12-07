# 踩坑记录（NOTES.md）

<!-- 新记录插在这一行下面 -->

## 2026-12-07 v2/v3 实片验收：本机 depth_engine、短镜 trim 与侧身左右手歧义

- **问题描述**：
  1. 整条 16s 多镜头片直接喂本机 `/Applications/深度视频转换器.app`（`depth_engine --quality fast`）时，中间微距段把远景深度全局归一化压黑，且贴暗帘人物帧 `f0169` 漏检 `0%`；
  2. `segs.py` 新增 `align="trim", trim_anchor="end"` 裁切短镜时，`round(duration * 24)` 多算 1 帧导致 `E1` 少最后 1 帧（32 帧而非 33 帧）；
  3. 侧身安装段（B2）提示词仅写解剖词 `with her left hand`，视频模型混淆前景/背景手，导致前景右手凭空做拧装手势。
- **原因分析**：
  1. `depth_engine` 为跨帧时间一致对整片做全局深度归一化，远景+微距混跑会压黑远景；`--quality fast`（640/512）分辨率不足以检出小体量贴暗背景人物；
  2. 3.04s 视频实含 72 帧而非 73 帧，`start_f = 73 - 33 = 40` 后仅剩 32 帧；
  3. 视频模型对侧身遮挡人物的 `left/right hand` 易误把动作分配给前景最显眼的手。
- **解决方案**：
  1. 新增 `control.py local-clay --quality hd` 仅对含人帧逐帧独立跑高清深度+人像抠图并加 `<0.5%` 漏检硬阻断，5/5 帧全部一次命中；
  2. `segs.py` 改用 `int(duration * FPS)` 并加 `tpad=stop_mode=clone:stop_duration=0.2`，v3 重切精确 `387/387` 帧且 3 处接缝像素级无缝；
  3. 侧身动作提示词改为画面空间方位词（`foreground hand closest to the camera stays completely still` + `ONLY her far background hand closest to the left wall twists the finial`），B2 v2 慢放复验彻底消除右手误动。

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
