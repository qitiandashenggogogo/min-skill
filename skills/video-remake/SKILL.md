---
name: video-remake
description: 「videoRemake / 视频翻拍」：给一段有权使用的视频，聊几句，出另一个版本——镜头运动、节奏、每个节拍的时间点都照原片，内容整个换掉：换世界观（现代街头 → 古代皇宫、欧洲中世纪）、换画风（真人 → 动漫、水墨、黏土）、换完整角色（脸、身体、服装一起换）、穿越不同画风，或用于 TikTok / 电商窗帘多镜头二创翻拍。流程：拆原片 → 确认产品形态与节拍表 → 定妆图 → 逐张重绘关键帧（原片里的人先换成灰模）→ 按节拍分段、每段首尾钉在关键帧上逐段生成 → 变速对齐、拼片配声（含 TikTok 无口播 silent/foley 档）→ 节点图管理页。生图与生视频不绑定平台：支持 Codex CLI、MCP 编排（flow-mcp / pika / renoise）、Colab MiniMax H3 批处理（colab-h3）、本地 ComfyUI H3、自定义命令或手工包。触发：videoRemake、video-remake、「翻拍这个视频」「把这个视频改成古代 / 中世纪 / 动漫风」「照这个视频的运镜做一个…版本」「换成另一个世界观」「整个角色换掉」「穿越不同画风」「窗帘/TikTok 多镜头二创翻拍」，以及成片后按段返工。只换演员的脸用 copy-kakasi；≤15 秒单纯给窗帘换花型用 video-pattern-swap。不用于：把未同意的真人、未成年人、公众人物放进去；绕过平台下载限制。
---

# videoRemake：运镜和节奏照原片，内容整个换掉

`scripts/` 靠工程里的 3 个 json 驱动，命令一律在**工程根目录**跑：`S=<本 skill>/scripts; python3 $S/xxx.py ...`

## 入口快道分流（先判复杂度，别杀鸡用牛刀）
- **≤15 秒单纯窗帘换花型 / 保原视频运动换布料** → 直接转 `video-pattern-swap`（WAN 3.0 omni-video 一步到位），不走本 skill。
- **简单单主体整片二创** → 提示用户可评估 Pika `edit_video` 或 Renoise 模板整片直出。
- **多镜头 / 一镜到底 / 跨世界观 / 换完整角色 / 整片锁不住需要逐段钉关键帧** → 进入本 skill（进入后在工程内只调 Renoise 的上传/生成/下载工具，**禁止**调用 Renoise 的 `search_skills`、`load_skill`、`open_studio`，防止双头编排冲突）。

这个 skill 管的是**怎么做出来**：怎么拆原片、怎么定节拍、关键帧怎么画、段怎么切、接缝怎么对齐。**用哪个视频模型、哪个平台由用户定**，skill 不替用户选，也不绑定哪一家。

为什么对得上原片：每个节拍钉一张**照原帧重绘的关键帧**，相邻两段共用同一张，各段生成后对齐到它在原片里的帧数。视频模型能吃控制视频时，再加上**原片的深度图（白模）**，段内的动作也由原片驱动。

## 红线（开工前讲清楚）
- **磁盘空间先查**：`doctor.py`、`prep.py ref`、`gen.py run` 自动检查当前分区可用空间，`<20 GiB` 会阻断报警，请先清理或把工程目录建到外置盘。
- **电商 / 窗帘产品形态先确认，禁止猜**：涉及商品/窗帘翻拍时，出图写词前必须先复述产品结构（双开帘 vs 卷帘、Back Tab 穿杆 vs 打褶、褶数与运动方式），把审美词翻译成可验证的光比/色温/景深/构图参数，等用户确认再动手。
- **全通道禁词（防白烟雾废片）**：`common.py` 在 `art.py` 与全部 `gen_*.py` 入口统一拦截粉尘/光束/雾气词（`dust motes / floating particles / sunbeam / light rays / volumetric light / haze / mist / fog / smoke` 及中文同类词；显式否定如 `no haze` 放行）。`project.json` 设 `"profile": "curtain-tiktok"` 时自动追加洁净空气正向描述。
- **TikTok 运营红线**：口播与画面禁折扣/促销、禁小黄车/`tap the cart`；无口播/无独白片不配 BGM（`profile: "curtain-tiktok"` 或 `audio_policy: "silent"` 时 `finish.py cut` 默认输出无音轨 `-an`，也支持 `--audio foley_only`）。
- **交付物绝不覆盖**：`finish.py cut` 与 `compare` 默认自动递增 `_v2` / `_v3`，绝不覆盖旧成片。
- **原片要问来源**：`project.json` 的 `source_rights` 问过用户再写（`own` / `licensed` / `public-domain` / `study-only`）。`study-only` 要讲明：别人的作品没有授权，成片不要公开发布或商用，责任在用户。
- **新角色只能是**：AI 虚构角色、用户本人、本人明确同意的成年人。不做公众人物或"像某某"，不做未成年真人。用户给真人照片时先问是谁、有没有同意。
- **原片里的人不带进新片**：关键帧重绘前默认把人换成灰模（`control.py people`）。无 ComfyUI 做灰模时，不要把未同意的真人原帧直传外部平台，可改用 `"recompose": true` + 纯文字机位描述 + 自有定妆图。
- **外部平台上传 & 付费双重确认 Gate**：开跑前必须列清「几段、共多少秒、接收平台、预估积分/CU、是否含真人/未公开素材」，经用户明确批准后再上传和提交：
  - **Pika MCP**：先上传拿远端 URI，先不传 `max_credits` 拿报价等批准；首尾帧（`image_url` + `end_image_url`）与 `image_urls`/`video_urls` 互斥，绝不混传。
  - **Renoise MCP**：严格按 `upload_files` → `estimate_cost`（等批准）→ `create_tasks` → `wait_tasks` → `download_results`。
  - **Google Flow (`flow-mcp`)**：连续生成串行间隔 30–90 秒防风控；**遇到风控停下报告，绝不静默自动切付费通道**；视频提交一律用 `wait=false` + `flow_get_video_status` 异步轮询防 60s MCP 超时（当前账号若 `veo-3.1-fast` 报 `PUBLIC_ERROR_MODEL_ACCESS_DENIED`，直接用 `omni-1.2-flash` 喂首尾双关键帧参考，实测可无缝衔接）；`flow_generate_image` 带参考图偶发超宿主 60s MCP 客户端超时（后端 `flow-mcp` 默认 90s），可直调本机 `http://127.0.0.1:8765/mcp`（超时设 180s）；Veo 成片可按需用无损去水印工具（如 `gwt --veo`）处理后再对齐，勿裁边。
  - **Colab H3 (`colab-h3`)**：先 `gen.py run --dry-run` 预检，向用户报数获批后再传 `--confirm-boot` 一次性开机跑整批；结束后核实 `colab sessions` 清零。
- **凭据不进仓库与配置回显**：机器地址、调度脚本路径写进 `~/.config/video-remake/config.json`（权限 600）；API 密钥只放独立 `chmod 600` 的 `env_file`，不进 `config.json` 与仓库。
- **成片物理严审**：交付前必须原生看成片，并对人物/手部/布料物理交互段做慢放检查，不拿提示词文本当验收依据。

## 第 0 步：环境，以及"用什么生成图和视频"
`python3 $S/doctor.py`：查本机（ffmpeg、Pillow、numpy、磁盘可用空间 ≥20 GiB、出图通道、已配置的视频引擎）。

### 生图通道选择
- **MCP 通道（推荐：`flow-mcp` / `pika` / `renoise`）**：`configure.py --image-provider mcp`。跑 `python3 $S/art.py export` 导出 `qc/art_tasks.json`（**默认跳过 3:2 镜像垫边，直接按工程原比例出图**），由 Agent 调 `flow_generate_image` / `pika.create_image` / `pika.edit_image` / `renoise` 写到 `keys/raw/fNNNN.png` 或 `cast/<id>.png`，再跑 `python3 $S/art.py ingest` 校比例并刷新检验拼图。
- **Codex CLI（原版默认）**：`art.py cast` / `art.py keys` 直接调用（支持 `configure.py --image-extra-args "-c model_provider=magpie"`）。
- **自定义脚本**：`configure.py --image-provider command --image-command '...'`。

### 视频生成方式（要问用户，不要猜）
用户的回答对应到 `project.json` 的 `"engine"`：

| 用户说 | `engine` | 怎么跑 |
|---|---|---|
| "用 flow-mcp / pika / renoise MCP" 或 "网页手工生成" | `manual` | `gen.py run` 导出每段包 + `gen/pack/manifest.json` + 路由留痕 `gen/pack/routes.json`。Agent 按下表把每段分派给对应 MCP，成片放回 `gen/pack/<段>/result_<sig>.mp4`，再跑 `gen.py run` 自动校比例、去段尾停顿帧并对齐 24fps |
| "用 Colab 跑 MiniMax H3 整批出片" | `colab-h3` | 纯首尾帧 FLF2V 批处理引擎（**不吃白模、不吃段内锚点**）。`configure.py --colab-runner /path/to/h3_colab_run.py --colab-gpu A100 --colab-fallback A100,L4`。一次开机跑全部待跑段，逐段核验回传（不轻信 `partial_done` 退出码 0）。15 秒快切片默认优先 `flow-mcp`/`pika`，需 H3 长镜批量时用它 |
| "用某某平台的接口" / "本地命令行模型" | 自己起的名字 | `configure.py --engine <名字> --command '... {first} {last} {prompt_file} {seconds} {out}'`，细节见 `references/engines.md` |
| "用我自己部署的 ComfyUI H3" | `h3` | 自带适配：吃控制视频和段内锚点。`configure.py --host <ssh别名或local> --comfy-root <路径> --ports 8188`，部署见 `references/h3-setup.md` |
| "用 Open Design 的接口" | `opendesign` | 自带适配。密钥放 `OPENDESIGN_API_KEY` 或 `configure.py --od-env-file <文件>` |

### 多通道推荐分工（`manual` + MCP 混用时）
| 环节 | 优先通道 | 备选 | 说明 |
|---|---|---|---|
| 定妆图 / 角色三视图 | `flow_generate_image`（2K）或 `pika.character_creator` | `codex` / `renoise` | 写回 `cast/<id>.png` |
| 关键帧重绘 | `flow_generate_image`（原生比例） | `pika.edit_image` / `codex` / `renoise` | 写回 `keys/raw/fNNNN.png` 后跑 `art.py ingest` |
| 首尾帧视频段 | `flow_generate_video`（优先 `omni-1.2-flash` 3–15s 喂首尾双帧 + `wait=false`；有权限时可选 `veo-3.1-fast`） | `pika.create_video` / `renoise` | 显式传 `aspect_ratio`（如 `"9:16"`），严禁依赖默认 `16:9`；每段记录写入 `gen/pack/routes.json` |
| H3 长镜批量段 | `colab-h3`（整批 `--confirm-boot`） | 本地 `h3` | 审片返工攒齐多段再补跑，避免逐段开关机烧 CU |

定了以后 `python3 $S/gen.py which` 会说这种方式**吃不吃控制视频和段内锚点**——它决定第 3 步怎么分段。`doctor.py --engine <名字>` 细查这一种。

另一件要问的：**有没有一台装了 Depth Anything 3 和 SAM3 的 ComfyUI**（`configure.py --host ...`，和 `h3` 是同一份配置，不需要 H3 模型）。有：第 5 步能做深度白模、能把原片的人抠出来换灰模。没有：跳过第 5 步，`world.json` 写 `"people": "source"`——这时原片里的人会被出图模型看到，原片是没同意的真人就不要做（或改用 `"recompose": true`）。

## 工程目录
```
<工程>/
  project.json  world.json  plan.json     ← 格式见 references/config.md，模板在 examples/minimal/
  src/            原片
  ref/            ref.mp4（24fps、生成尺寸）  audio.wav
  cast/           定妆图 <id>.png
  keys/src/       关键帧的原帧      keys/clay/  人换成灰模后的帧（出图模型看到的）
  keys/new/       重绘的关键帧      keys/user/  用户自己做的帧（最高优先）
  ctrl/           depth.mp4（整段白模）  people.mp4（人物遮罩）  <段>.mp4
  gen/            <段>.mp4（对齐好的）  <段>_raw.mp4（平台给的原样）  pack/<段>/（manual 的包）  *state.json
  out/            成片、对照版        qc/  检验图
  board.html      节点图管理页
```

## 流程（5 个检查点，到了就停下来给用户看）

### 1. 拿原片、看懂它
用户给视频文件，放进 `src/`。写 `project.json`（`source`、`source_rights`、`size`、`engine`）。`size` 按原片比例选，32 的倍数，约 80 万像素：16:9 → 1152×640，4:3 → 1024×768，9:16 → 640×1152。
```
python3 $S/prep.py ref      # → ref/ref.mp4、qc/overview.jpg（每秒一格），并报硬切点
python3 $S/prep.py scan     # → qc/scan_*.jpg（每 6 帧一格，带帧号）
```
**自己把总览图看一遍**，写出原片的节拍表：每个节拍的时间、画面里有什么、镜头在干什么、被跟拍的主体是什么（一枚飞镖、一个人、一辆车）。

### 2. 定方向和节拍表
用户通常一句话（"改成古代射箭，射进皇宫到皇帝面前"）。你是导演兼美术：把每个节拍换成新世界观里**形状相近**的东西，给用户一张对照表。
- **形状对得上**是硬要求：圆的换圆的（泡泡 → 吹糖人的糖泡），长箱子换长箱子（公交车 → 大马车），窄巷换窄巷（小巷 → 宫墙夹道）。关键帧是照原帧的构图重绘的，形状差太多画面贴不住。
- **保留原片的趣味**：原片的梗（两指夹住飞镖、叼着棒棒糖看手机）换成新世界观里的对应物（两指夹箭、叼着糖葫芦看奏折），别丢掉。
- 那个时代没有的东西一样都不留（斑马线、路牌、眼镜）。写进 `world.json` 的 `purge`。
- 结尾场景和原片几何差太多（窄巷 → 大殿）时讲清取舍：贴原片动作，还是要大场面。要大场面的那几帧用 `"recompose": true`（见第 6 步）。

**▶ 检查点 1**：节拍对照表给用户看，确认了再往下。用户没意见的地方自己定，别一条条问。

### 3. 分段、选关键帧（`plan.json`）
两条通用的规矩：
- 一镜到底：相邻两段**共用一帧**（下一段 `start` = 上一段最后一帧），同一张关键帧既是上段尾帧又是下段首帧，接缝处画面是同一张图。分段点挑**画面干净**的帧（不在甩镜头的模糊里、主体清楚）。
- 原片有硬切：每个镜头一段，段上写 `"cut": true`。只翻拍原片中间的一截也行：第一段的 `start` 不必是 0。

怎么切，看 `gen.py which` 的结果：

**只吃首帧 + 尾帧**（大多数平台，`manual` 也按这个来）：两张关键帧之间的动作是模型自己编的。
- **一个节拍一张关键帧，一段只讲一件事**。30 秒的片子切 8–10 段。
- 每段不长于模型一次能生成的最长时长（很多是 5 秒或 10 秒）。模型只出固定几档时，脚本挑不短于这一段的最短档，生成后变速回原片的长度；**变速超过 2.5 倍动作会显得急**，`gen.py print` 会提醒，那一段和相邻的合并。
- 原片在这一段的开头 / 结尾本来就是静止的（主体被接住、镜头停下），段上写 `"rest": "start" | "end" | "both"`。不写的话脚本会告诉模型"开头已经在动、结尾不要停"，相邻两段的运动才连得上。
- 段内锚点（`"anchor": true`）用不上；要钉住的画面就在那里把段拆开。

**吃控制视频 + 段内锚点**（`h3`，或命令里带 `{control}` 的）：段内的动作照原片的白模走。
- 段可以长：一段 5–7 秒最稳。用 `h3` 时帧数必须是 17k+5（124、141、158、175、192…），5–15 秒。
- 每段再挑 1–2 个**段内锚点**：新东西第一次看清的那一帧（糖泡特写、马车内景、皇帝出场）。白模糊成一团的地方（车内透过玻璃、贴脸特写）一定要放。被跟拍的主体在画面里位置变化大的地方（刚出手、贴着镜头）也放一个。

然后写 `world.json`：`setting`（世界观）、`style`（画风）、`purge`、`hero`（被跟拍的主体 was → now）、`cast`（要保持一致的角色、道具、场景）。写法和例子见 `references/prompts.md`。
```
python3 $S/prep.py keys     # → keys/src/、qc/keys_src.jpg
```

### 4. 定妆
`world.json` 的 `cast` 里：出现在 2 张以上关键帧里的角色、贯穿全片的道具（`"kind": "prop"`）、要在几张关键帧里保持一致的场景（`"kind": "set"`：大殿、房间，出的是不带人的场景图），各出一张定妆图。只露一次面的路人不用。
```
python3 $S/art.py cast      # → cast/<id>.png、qc/cast.jpg
```
**▶ 检查点 2**：定妆图给用户看。这一步改最便宜，后面每张关键帧都照它画。

### 5. 白模和抠人（有 ComfyUI 机器时）
```
python3 $S/control.py depth     # 整段原片 → 深度（约 1–2 分钟）
python3 $S/control.py people    # 把人抠出来（SAM3，30 秒的片子约 10 分钟），给关键帧换灰模用
python3 $S/control.py split     # 按段切开 + qc/control.jpg
```
生成方式吃控制视频时，看 `qc/control.jpg`：哪些帧的白模是糊的，那里要有锚点。只吃首尾帧时，这一步只为了换灰模（`depth` + `people` 就够）。

### 6. 重绘关键帧
```
python3 $S/art.py keys --dry --only 84     # 先看一张的提示词
python3 $S/art.py keys --jobs 4            # → keys/new/、qc/keys.jpg、qc/people.jpg
```
每张关键帧的 `edit` 只写"这一帧里什么变成什么"，机位、构图、人的位置由模板锁死。人已经换成灰模，所以用**位置和姿势**指认（"左边捂着脸的那个人变成穿米色绸袍的夫人，姿势不变"），并**写明朝向**（面向镜头 / 背对镜头）。写法见 `references/prompts.md`。

新版的动作和原片不是一回事（原片甩飞镖、新版要拉满弓；原片窄巷、新版要大殿）时，那一帧写 `"recompose": true`：不锁构图，只借原帧的视线方向和光线，前景按 `edit` 重新摆。白模贴不住这种帧：只吃首尾帧的生成方式随便用；吃控制视频的只放在段的首帧。

**自己逐张检查** `qc/keys.jpg`，不合格的改 `edit` 重做（删掉 `keys/new/fNNNN.png` 再跑）：
- 原时代的东西有没有残留（斑马线、路牌、现代衣服）
- 被跟拍的主体在各帧里的画法是否一致（朝向、大小）
- 同一个角色、同一个场景在各帧里是不是同一个
- 构图有没有被改（人的位置、镜头高度）

**▶ 检查点 3**：`python3 $S/board.py --open`，用户在节点图上逐张看，写意见、点「导出意见」贴回来。用户想自己改某一帧，放进 `keys/user/fNNNN.png`。

### 7. 生成
每段的 `desc`（照原片写这一段发生了什么，换成新世界观的说法）、`cam`、`sound` 写进 `plan.json`，然后（不管用什么生成，命令都是这三条）：
```
python3 $S/gen.py print A                    # 提示词、用到的帧、要生成几秒、有没有要提醒的（不生成、不花钱）
python3 $S/gen.py run --only A               # 先做一段看效果
python3 $S/gen.py run                        # 全部
```
- **先做有人物大动作的那一段**（接住、转身、伸手），它最容易暴露关键帧的问题，早发现早重做关键帧。
- 开跑前把预计的时间或费用告诉用户。用后台方式跑；中途断了再跑一次 `run`，做过的不会重做。
- 关键帧或提示词改过的段会自动算成新任务。指定重做：`gen.py run --redo C`。
- `manual`：`run` 写出 `gen/pack/<段>/`，把包的位置和每段要几秒告诉用户；用户把片子放回包里后再跑一次 `run`。
- 各种方式自己的参数（`h3` 的控制强度、`--allow-busy`、`cancel`；`opendesign` 的 `models`）：`gen.py help`，细节在 `references/engines.md`。

### 8. 拼片
```
python3 $S/finish.py cut          # 默认配原片的声音；--audio gen 用视频模型生成的声音，--audio mix 叠加
python3 $S/finish.py seams        # qc/seams.jpg：接缝前后两帧
python3 $S/finish.py strip        # qc/result_*.jpg：成片和原片逐格对照
python3 $S/finish.py compare      # 对照版：用了白模控制的是 原片 | 白模 | 成片，没用的是 原片 | 成片
python3 $S/board.py --open
```
`compare --labels "原片,新版"` 给每一屏左上角打标记（发出去对比时用）；`--depth` / `--no-depth` 自己指定要不要中间那一屏。
**自己先看一遍** `qc/result_*.jpg` 和 `qc/seams.jpg` 再交给用户。
**▶ 检查点 4**：成片 + 对照版 + 节点图。按段收意见，只重做那几段：`gen.py run --redo C` → `finish.py cut` → `board.py`。
**▶ 检查点 5（汇报）**：哪些段返工过、已知瑕疵、用了多久或多少钱、文件在哪。

## 四种做法（同一套脚本，区别只在 world.json 和 plan.json）
| 用户要的 | 怎么配 |
|---|---|
| **换世界观**（古代、中世纪、赛博朋克） | `setting` 写新世界，每张关键帧的 `edit` 写对应物；人换灰模（默认） |
| **只换画风**（动漫、水墨、黏土，内容不变） | `setting` 写"和原片一样的场景和人物"，`style` 写新画风；`edit` 可以很短；`"people": "source"`（要保留原来的人物造型时） |
| **换完整角色**（场景不动，人整个换） | `"keep_scene": true`：只有人物遮罩里面重新生成，外面直接用原片。`setting` 写"场景和原片完全一样"，`cast` 里写新角色，`edit` 只写人怎么换。人手里的东西要一起换时，抠人时带上：`control.py people --what "person:16, phone:2"` |
| **穿越画风**（一路飞进不同的画里） | `world.json` 写 `styles: {ink: "...", manga: "..."}`，每张关键帧和每段各写 `"style": "ink"`。一段的首帧和尾帧画风不同，视频模型会在这一段里从一种画风变到另一种，正好是"飞进另一幅画" |

## 按意见返工
| 现象 | 改法 |
|---|---|
| 动作、节奏和原片对不上 | 只吃首尾帧时：这一段讲的事太多，在节拍处拆开、多钉一张关键帧。吃控制视频时：控制太弱就 `--strength 1.2`；看 `qc/control.jpg` 那一段白模是不是糊的，糊就加锚点 |
| 凭空多出人、多出东西 | `desc` 里写"只有…，没有别人"；吃控制视频时，控制被放松了（`control_end` < 1）就改回 1.0 |
| 被跟拍的主体变形（箭变成长杆、忽大忽小） | `hero.now` 写死视角、大小、长度（"about 80 cm, seen from behind, never a long pole"），段的 `cam` 里重复一遍；它位置变化大的地方加锚点；各关键帧里画法统一后重做 |
| 道具凭空变多（一颗糖葫芦变一串） | `desc` 里别写"拿出来 / 放回去"这种来回动作；写"一直在嘴里，没有别的…出现" |
| 新角色被原片的发型、衣服轮廓框住（用控制视频时）| 先看是不是真有问题（多数时候没有）。真有：这一段 `control_strength: 0.7`，不要动 `control_end` |
| 原时代的东西残留 | 改那张关键帧的 `edit`：写"完全去掉，这里是和周围一样的…"，比"变成…"管用 |
| 接缝跳 | 两段共用的关键帧不是同一张：检查 `plan.json` 的 start；或那张关键帧在运动模糊里，换一帧当分段点 |
| 接缝处顿一下（画面连着，运动停了一拍）| 模型在段尾提前到位、停住了。脚本会去掉停住的帧（`run` 会打印去掉几帧）；还顿就是模型在段尾减速了：看这一段该不该写 `rest`，`desc` 结尾写主体"还在往前"，别写"到达、停下" |
| 某一段动作又急又乱 | 变速太多（`gen.py print` 里的倍速）：这一段在原片里太短、模型最短也要出好几秒。和相邻的段合并 |
| 显存不够（自己的机器）| ComfyUI 用动态显存模式起（不要 `--disable-dynamic-vram`）；还不够就降 `size` |
| 人被画成背影、脸朝错方向 | 灰模上的脸只是一团影子，模型偶尔会猜错。那张关键帧的 `edit` 里写明朝向："seen from the front, facing the camera"、"her eyes look straight into the lens"、"seen from behind" |
| 主体被接住 / 拿在手里的那一帧，它还在"往前飞" | 那张关键帧写 `"no_hero": true`，在 `edit` 里写它现在怎么被拿着（"held perfectly horizontal between her raised index and middle fingers"）|
| 某一段快结束时人突然"跳"一下（姿势、朝向、景别变了） | （用控制视频时）这一段尾帧里人的姿势和原片那一帧不一样，模型中间照白模走、最后被钉回关键帧。对着 `qc/people.jpg` 比原帧和重绘：手臂伸向哪、身体往哪边倾、头多大。不一样就在 `edit` 里把姿势写死（"her right arm is stretched straight toward the camera, the hand large in the foreground at the left of her face, exactly as the statue's arm"），重做关键帧再重跑这一段和下一段 |
| 出图被服务方的审核拒绝（日志里有 moderation / safety）| **不改写提示词去绕**，也不换模型硬试。先想这一帧是否真的需要那样东西：锚点只是为了让人脸、姿势对上时，可以如实写成一张不含它的帧（`"no_hero": true`）。还不行就不要这张锚点，靠段的 `desc` 交代，并告诉用户哪一帧被拒了 |
| 路人的脸像原片的人 | 没跑 `control.py people`，或那张帧标了 `keep_people`；跑了再重做那张关键帧 |

每改一处都留在 json 里（字段本身就是记录）。

## 详细资料
- `references/config.md`：三个 json 的字段和例子。
- `references/prompts.md`：世界观、定妆、关键帧 `edit`、段 `desc` 的写法，四种做法各一个例子。
- `references/engines.md`：各种生成方式怎么用、各自的注意点，**怎么接一个新平台或本地模型**。
- `references/h3-setup.md`：自己部署 ComfyUI（H3、深度、抠人）要的模型、节点、显存、协议。
- `references/pitfalls.md`：实测踩过的坑，**开工前读一遍**。
