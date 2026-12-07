# 企业微信素材处理机器人

企业微信收件后先在本机识别任务、核对素材并选择模板。PhotoCraft 在本机排版和回读 PSD，Codex 负责需要判断的素材与成品目视复查，通过后由机器人归档并回传。

## PSD 模板

仓库包含 7 套可编辑 PSD。源稿位于 `模板文件`，机器人读取 `data/templates/<模板 ID>/template.psd` 和同目录的 `mapping.json`。两处沿用本地项目各自的版本，文件通过 Git LFS 下载。

| 用途 | 院区 | 源稿 | 运行模板 |
| --- | --- | --- | --- |
| 身高对比 | 高新 | [身高高新模板](模板文件/身高高新模板.psd) | [template.psd](data/templates/3315344bdff8495baa6ac58ce21c6381/template.psd) |
| 身高对比 | 郑州 | [郑州身高案例模板](模板文件/郑州身高案例模板.psd) | [template.psd](data/templates/ebde1c9a8c4b4d71b6fc9027ed03fd78/template.psd) |
| 身高对比 | 武侯 | [身高武侯模板](模板文件/身高武侯模板.psd) | [template.psd](data/templates/dacc0b09ed64402ca7e9e185ea53945f/template.psd) |
| 身高对比 | 西安 | [西安身高模板](模板文件/西安身高模板.psd) | [template.psd](data/templates/8160be1784c748a397bb3e7a6765a847/template.psd) |
| 身高对比 | 青羊 | [青羊-身高对比](模板文件/青羊-身高对比.psd) | [template.psd](data/templates/4187ab5bbc214956a3f0429c601b21e5/template.psd) |
| 科普封面 | 武侯 | [武侯-科普封面](模板文件/武侯-科普封面.psd) | [template.psd](data/templates/9f483687cde1433eb2fc1bbddae71b92/template.psd) |
| 科普封面 | 南昌、南宁 | [南昌科普视频封面](模板文件/南昌科普视频封面.psd) | [template.psd](data/templates/e126e0442a5e40738e20a6ff05a801f0/template.psd) |

## 在 Windows 上配置

安装 Python 3.12、Node.js、PhotoCraft CLI 和已登录的 Codex。项目使用 PhotoCraft 0.20.2。进入仓库根目录下载 PSD 并安装依赖。

```powershell
git lfs install
git lfs pull
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm ci --prefix scripts/wecom_bridge
```

1. 将 PhotoCraft 程序放在 `tools/photocraft-cli.exe`，或在本地 `data/settings.json` 的 `engine_path` 填写实际绝对路径。归档目录 `output_root` 默认为仓库的 `output`，可设为本机目录或有写权限的共享目录。
2. 如需原图隐私处理，将院区 PNG 放进 `本地素材/打码`。脚本读取 `武侯+高新.png`、`西安.png`、`青羊.png`、`郑州.png` 或 `打码通用.png`。也可在 `data/settings.json` 中设置 `privacy_assets_dir`。补充医生照片时可通过本机的 `本地素材/素材索引.md` 指定来源。
3. 运行 `.\.venv\Scripts\python.exe scripts/wecom_setup.py` 输入自己的 Bot ID 和 Secret。凭据使用当前 Windows 账号的 DPAPI 加密。
4. 运行 `.\.venv\Scripts\python.exe scripts/wecom_bind.py`，在目标群 @机器人 发送 `绑定朋友圈素材测试群`。如需群管理菜单，在生成的 `data/wecom_test_group.json` 中保留 `chatid`，并填写 `adminUserId` 为管理员在企微回调中的账号。
5. 运行 `.\.venv\Scripts\python.exe scripts/start_wecom_desktop.py` 启动机器人。凭据、群绑定、任务记录及成品保存在本机。

## 日常使用

继续使用原有桌面机器人入口，或运行 `scripts/start_wecom_desktop.py`。它会复用已运行实例并打开 Codex。机器人由 `scripts/wecom_worker.py` 单实例守护，凭据通过标准输入交给 Node，不进入命令行或日志。

新任务把文案和照片放在一条图文消息里并 @素材处理，也可引用含完整素材的消息后 @素材处理。修改时引用机器人带任务编号的回复。任务关联按发送人隔离。没有获得企业历史消息读取能力时，不能补齐此前未 @ 机器人的群消息。

查询进度可发送 `@素材处理 任务 a1b2c3d4检查` 或 `@素材处理 查询任务 a1b2c3d4进度`。查询直接回复该群任务的状态，不进入制作队列，也不改变后续修改所关联的任务；同群同事可查询进度，回复不包含素材、账号或文件路径。

支持武侯、高新、西安、郑州、青羊身高对比，武侯、南昌、南宁科普封面，以及原图隐私处理。所有 PSD 模板直接复用原文案中的数值和符号，例如「3个月长高3.3cm」「7.7岁」均按原文排版。标题去除其他标点，日期沿用原文，身高按实际数值计算。青羊增长文案的可用区域随 IP 人物位置更新。

### 群内管理菜单

在绑定群内使用已配置的管理员账号发送 **@素材处理 管理菜单**，即可打开带按钮的管理卡片。发送 **@素材处理 文字菜单** 可查看所有口令。机器人按当前绑定群和企微回调中的发送账号鉴权。普通成员仍可提交素材和查询进度。

| @素材处理 后发送 | 操作 |
| --- | --- |
| 机器人状态 | 查看连接、接单状态、当前任务和等待数 |
| 当前队列 / 最近任务 | 获取按顺序排列的任务编号，最近任务显示六项 |
| 暂停接单 / 恢复接单 | 控制新素材的接收，已接任务继续处理，重启后保留设置 |
| 检查任务 编号 | 查看指定任务的进度 |
| 取消任务 编号 | 取消准备、排队或制作中的任务，保留素材和已有文件 |
| 重试任务 编号 | 重试失败、超时、待补充或已取消的原任务，复用通过检查的成品并按原回执继续发送 |
| 补发成品 编号 | 向本群再发最近一次已确认交付的版本，按对应发送回执校验文件，本机清理后可从已校验的共享归档读取 |

编号可从机器人接单回复或任务列表中复制。补发已完成或回执待核查的任务会重新发送整套图片，并保留独立回执。尚未验收的成品用「重试任务」继续检查。

## 制作链条

- 全局最多 3 张图片并发下载，保持消息原图顺序。同一发送人的制作任务按入队顺序逐项执行，不同发送人默认同时制作 2 项。可用 `WECOM_JOB_CONCURRENCY` 设置为 1～3。每人最多 4 项，总计最多 20 项。
- 独立的新任务若明确要求原图隐私或身高对比但缺少照片，由本机提示补图。引用或修改任务先关联原素材。
- 新发纯文字封面在署名精确匹配、标题数量明确且能从原文选出强调词时，由本机直接批量渲染。模型只收到原文、按顺序的成品预览和对应 JPG 路径供逐张复查。预览最长边为 1440 像素，细节可查看原尺寸 JPG。不明确的多行文案或特殊要求进入封面制作流程。
- 有两张原图并按顺序标注的标准身高单，本机把院区、原文、日期、身高和照片配对写入任务的 `height-fields.json`。制作时只需目视定位并传入前后坐标。其他图文保留原始顺序和引用边界。
- 模型任务使用 gpt-6.1-terra 和 fast 请求，单次制作上限 12 分钟。首次本机封面复核用 `medium`，标准身高和常规纯文字封面用 `high`，复杂、引用及重试任务用 `xhigh`。可用 `WECOM_CODEX_EFFORT_OVERRIDE` 全局指定 `low`、`medium`、`high` 或 `xhigh`。
- `quick_height_case.py` 处理各院区身高图，保留共同厘米比例、脚底基线、头顶标注和照片提亮。正常 JPG 与可编辑 PSD 保留所有孩子的原貌，隐私 JPG 只给每个孩子的双眼打马赛克，包括合影中的其他孩子。群内可用「任务 编号」指明需要修改的身高案例。
- 当前引擎路径已对齐本机 PhotoCraft 0.20.2；头顶红线和身高文字整组变换一次，适配新版图层联动并保留 PSD 链接关系，避免重复移动造成失败重试。
- `quick_cover_case.py` 批量处理封面，同院区只暂存一次模板，每张使用独立 PhotoCraft 引擎。默认每批并行 2 张，可用 `--workers` 或 `COVER_RENDER_WORKERS` 调整，最多 3 张。
- `privacy_photos.py` 处理原图隐私，保持原图尺寸并校验复查报告。
- 当前新版 PhotoCraft 直接导出的 PSD 可用 Photoshop 打开，直接交付该 PSD，不增加转码步骤。PSD 回读用于检查文字、图层和画面一致性，不是格式转换。
- JPG 与 PSD 经过导出和回读检查，归档异步流式校验后再发送。发送结果不确定时保留回执，不盲目重复发送。
- `status.json` 记录实际处理分支和各阶段耗时。`run.json` 记录最近一次模型进程、提示字符数、附件数及 CLI 返回的输入、缓存输入和输出 token。缓存输入是输入总数的子集。未收到用量时不填估算值。

## 模板维护

原 PSD 位于 `模板文件`，运行副本和映射位于 `data/templates/<模板ID>`。`app` 目录现在仅包含机器人共用的本地排版、配置、PSD 元数据和模板库，不再提供网页服务。

更新青羊源模板后运行：

```powershell
.\.venv\Scripts\python.exe -X utf8 scripts\import_templates.py --template 青羊-身高对比
```

模板导入直接维护文件库，不需要网页或数据库。按 Photoshop 原始图层 ID 建立映射，源文件不改写，替换前保存上一版。其他模板可以通过 `--template` 选择；原四院区身高模板仍使用已保存的 PS 插件绑定配置。

南昌和南宁共用 `南昌科普视频封面.psd`。在 PSD 的 `zj` 组内用 `南昌｜姓名` 或 `南宁｜姓名` 命名医生照片图层，保存后以 `--template 南昌科普视频封面` 重新导入。制作时 `template` 填实际院区，`doctor` 填完整姓名。

## 本地数据

- `data/settings.json` 保存 `engine_path` 和 `output_root`，可选填 `privacy_assets_dir`。
- `data/wecom_robot.dpapi` 为机器人加密凭据，`wecom_test_group.json` 为群绑定。
- `data/wecom_jobs` 保存原始素材、文案、任务工作目录和新成品。
- 身高和封面任务完成成品校验、归档和发送后，本次新生成的工作目录可清理哈希与主模板一致的模板副本、试跑 PSD 和指定中间渲染图。自动清理前会再核对本机成品和共享 PSD。本轮失败、超时、取消或发送回执待核查时保留现场。
- `data/wecom_control` 保存模型工作目录以外的状态、关联和发送回执。
- `data/wecom_health.json` 记录连接状态、队列和当前 worker 代码哈希。
- `data/legacy_web_history/jobs.json` 是旧网页的历史任务与用量记录。旧原始素材保留在原路径，以免破坏机器人对旧素材的引用；网页数据库、账号凭据和 DeepSeek 密钥已移除。

需要保留工作模板调试时，在启动 worker 前设置 `$env:CLEANUP_WORK_TEMPLATE_ON_SUCCESS = 'false'`。移除此环境变量后，下次启动恢复默认清理行为。

历史任务可用 `python -X utf8 scripts/prune_archived_jobs.py --dry-run` 核对可释放空间。默认只统计完成满 7 天的任务，也可传 `--keep-days` 指定天数。人工确认统计后传 `--apply` 执行，只有共享 PSD 与本机副本大小、SHA-256 一致时才会清理本机副本。

下载日志出现 `DNS_FAKE_IP_198_18` 时，可检查本机代理的 Fake-IP 设置。确需使用此类代理时，设置 `ALLOW_WECOM_FAKE_IP=true` 仅允许企微官方媒体域名使用 Fake-IP。可用逗号分隔的 `WECOM_FAKE_IP_HOSTS` 进一步限制域名。

## 验证与环境

Python 3.12、Node.js 及本地 PhotoCraft CLI。Python 依赖见 `requirements.txt`；企微 Node 依赖见 `scripts/wecom_bridge/package.json`。当前虚拟环境无需重装或升级。

```powershell
.\.venv\Scripts\python.exe -m pytest -q
node --test tests/*.test.cjs
.\.venv\Scripts\python.exe -X utf8 scripts\wecom_worker.py --status
```

没有新建计划任务或公网部署。共享目录权限、机器人凭据和 Codex 登录继续沿用原配置。
