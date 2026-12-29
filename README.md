# FCP Skills

给 AI 编程助手使用的 Final Cut Pro 中文剪辑技能，也可以直接当作一组命令行工具使用。目前包含一个技能 [fcp-editing](fcp-editing/SKILL.md)。

例如，你收到一条反馈「第 12 秒的标题写错了」。可以先从 FCPXML 查出对应标题和图层，另存一份只改这一条的工程，再比较两版 XML，最后抽帧看改字后的画面。查询和文件检查可以独立运行，原生标题渲染、导入和导出需要在 Mac 上用 Final Cut Pro 完成。

## 选择用法

| 你要做的事 | 使用的工具 | 结果 |
| --- | --- | --- |
| 查项目、定位标题、比较两个版本 | [inspect_fcpxml.py](fcp-editing/scripts/inspect_fcpxml.py) | 项目与片段信息、标题的层和存储时间、XML 差异 |
| 精确替换一条标题 | [patch_titles.py](fcp-editing/scripts/patch_titles.py) | 新的 FCPXML 文件及回读自检结果 |
| 核对成片和外挂字幕 | [check_export.py](fcp-editing/scripts/check_export.py) | 画幅、平均帧率、像素宽高比、时长上限及 SRT 问题 |
| 查看剪口前后、排查遮挡 | [sample_frames.py](fcp-editing/scripts/sample_frames.py) | 原尺寸 JPEG、每页 16 格的拼图和时点索引 |

### 作为 Agent Skill 使用

将仓库中的整个 `fcp-editing/` 放入客户端的技能目录，保留 `SKILL.md`、`references/` 和 `scripts/` 的相对位置。以使用 `~/.agents/skills/` 的客户端为例，在目标目录还没有同名技能时运行以下命令。

```bash
git clone https://github.com/monaChoy/FCP-skills.git
cd FCP-skills
mkdir -p ~/.agents/skills
test ! -e ~/.agents/skills/fcp-editing && cp -R fcp-editing ~/.agents/skills/
```

让客户端重新加载技能后，可以这样提问。

> 使用 fcp-editing 比较 baseline.fcpxml 和 candidate.fcpxml。重点看标题、剪口和音轨有没有变化，按时间列出需要回看的地方。只读检查。

> 使用 fcp-editing 检查 candidate.mp4 和 candidate.srt。交付要求是 1920×1080、25 fps、方形像素、最长 3 分钟。完整解码，再抽查第 12 秒前后各一秒，列出还需要人工确认的内容。

操作 FCP 窗口还需要客户端具备电脑控制能力和相应的 macOS 权限。先[确认资源库、事件和工作副本](fcp-editing/references/preflight-and-protection.md)，原工程与素材保持只读。

### 直接运行脚本

在仓库根目录执行 `cd fcp-editing`。以下示例都从这个目录运行，文件名请换成自己的路径。脚本使用 Python 3 标准库。成片检查需要 `ffprobe`，完整解码和抽帧需要 `ffmpeg`。单独查询或修改 XML 无需 FFmpeg。

#### 1. 定位标题并另存修改

```bash
python3 scripts/inspect_fcpxml.py baseline.fcpxml --text '保存设定'
```

查询支持 `.fcpxml` 文件和 `.fcpxmld` 包。假设输出显示目标位于第 2 层，存储区间为 10s 到 15s，且完整原文为「保存设定」，就可以这样改字。

```bash
python3 scripts/patch_titles.py baseline.fcpxml revised.fcpxml \
  --project '教程修订版' --lane 2 --start 10s --end 15s \
  --old '保存设定' --new '保存设置'
python3 scripts/inspect_fcpxml.py baseline.fcpxml --compare revised.fcpxml
```

**时间参数取查询输出的 stored 区间。** 连接在片段上的标题可能使用父片段的时间坐标，不能直接填播放器秒数。

写入仅支持扁平 FCPXML 1.14 文件，要求单库、单事件、单项目及唯一匹配的单段文本。输出路径必须尚不存在。成功时显示 `replaced 1 title` 和 `self-check passed`。回读会检查项目名称与 UID、目标正文和可见标签以外的内容是否保持一致。导回独立测试库后，还要核对媒体链接和原生标题显示。

#### 2. 检查导出视频

```bash
python3 scripts/check_export.py candidate.mp4 --width 1920 --height 1080 \
  --fps 25/1 --sar 1:1 --max-seconds 180 --srt candidate.srt --decode
```

通过时输出以 `OK:` 开头的规格摘要，失败时列出具体差异。没有外挂字幕可省略 `--srt candidate.srt`。如需逐条比对文案，追加 `--expected lines.json`，文件内容为按字幕顺序排列的 JSON 字符串数组，例如 `["打开设置", "保存设置"]`。

时长参数只限制上限。SRT 检查涵盖格式、顺序、重叠和越界。要核对工程标题与字幕的起止时间，请用[字幕对照示例](fcp-editing/references/revision-workflow.md#按时间查片段或对照字幕)。

#### 3. 抽查改动区间

```bash
python3 scripts/sample_frames.py candidate.mp4 review-01 --range 11 13 0.25
```

从第 11 秒起每隔 0.25 秒抽一帧，到第 13 秒前结束，共 8 帧。先看 `review-01/sheet-001.jpg`，再按 `index.tsv` 找到对应原图。每次使用新目录。检查字幕是否跨页、操作反馈是否完整以及声音是否同步，仍需正常速度播放。

## 工作流程

- [时间线修改](fcp-editing/references/timeline-editing.md)涵盖局部换字、裁切取景和变速后的检查。
- [录屏修订与版本复检](fcp-editing/references/revision-workflow.md)提供按时间查片段、对照 SRT、比对音轨和换口播的示例。
- [导入、导出与成片检查](fcp-editing/references/import-export.md)说明如何验证短样、选择导出范围和检查交付文件。
- [交接与清理](fcp-editing/references/handoff-and-cleanup.md)说明如何记录基线、修改范围和待验内容。

## 反馈与许可

报告问题时请附上命令、预期结果、实际输出及相关版本号。请用脱敏的最小示例复现，移除真实媒体路径、客户名称和私人素材。

本仓库的代码和文档按 [MIT 许可证](LICENSE) 发布。
