# 录屏剪辑、抽帧与版本复检

## 按时间查片段或对照字幕

在技能目录用 `PYTHONPATH=scripts python3 -B` 运行以下片段，按需取用。路径、秒数、层号和一帧时长换成当前工程值。

```python
from fractions import Fraction
from inspect_fcpxml import read_xml, timeline, media_time, title_text, subtitle_diff

root = read_xml("candidate.fcpxmld")  # 也可传 .fcpxml
assets = {a.get("id"): a for a in root.findall("./resources/asset")}
at = Fraction("137")
for a, b, node, parent in timeline(root):
    if a <= at < b:
        print(a, b, node.tag, node.get("lane"), node.get("name"), title_text(node))
        if node.tag == "asset-clip":
            asset = assets[node.get("ref")]
            print(asset.get("uid"), asset.get("name"), media_time(node, at - a))
```

单项目，按项目起点归零，区间左闭右开。返回主故事情节和直接连接的标题、片段、视频与音频，未展开嵌套故事情节或复合片段。命中表示时间重叠，实际可见性、声音与变速下的落帧回 FCP 核对。跨版本按素材 UID 和媒体路径核实，ref 仅在本文件内使用。`media_time` 只算无变速、精确映射点或明确线性区间。

```python
# 沿用上面的导入和 root。整片省略 start、end，样段用工程区间。
diff = list(subtitle_diff(root, "candidate.srt", lane=2, frame=Fraction(1, 30),
                          start=106, end=153))
print(len(diff), diff[:3])  # 一致时 0 []，否则列序号、标题区间和 SRT 区间（含正文）
```

单层标题按范围截取并归零，合并首尾相接的同文片段。按顺序比正文（忽略换行）和起止时间（允许一帧）。增删可能使后续序号错位，先看第一处。文字时序一致仍要看页面是否已切换。

## 批量抽帧

指定时点和多个区间可合在一次调用。先看分页拼图定位，只加载有问题的原尺寸 JPEG。时点按当前视频文件从零起算，也可用于长录屏初筛。

```bash
python3 scripts/sample_frames.py candidate.mp4 review-v3 \
    --at 5 27.2 --range 14 17 0.5 --range 23 26 0.25
# OK: 20 frames, 2 sheets, index: review-v3/index.tsv
```

需要 `ffmpeg`。输入原样保留，输出新目录内含 `sheet-001.jpg` 等 4×4 拼图、`frames/` 单帧和 `index.tsv`。索引记录页、格（从左到右、从上到下）、请求秒数和帧路径。区间为左闭右开，重复时点自动合并。请求落在帧间时按 FFmpeg 寻址取附近帧，逐帧判断用原视频时码。抽帧结果按实际覆盖范围记录。

## 查工程和比版本

```bash
python3 scripts/inspect_fcpxml.py baseline.fcpxml --limit 12
python3 scripts/inspect_fcpxml.py candidate.fcpxmld --lane 10 --text '关键字幕'
python3 scripts/inspect_fcpxml.py baseline.fcpxml \
    --compare candidate.fcpxmld --path-contains '/sequence[0]/' --limit 8
```

首条列项目、事件、序列时长和主故事情节片段的引用、位置、源起点、时长及有无变速。第二条列匹配标题的原文、lane、XML 存储范围和父片段。存储范围可用于 [局部换字](timeline-editing.md#局部换字) 的精确参数。第三条先报整个 XML 的差异数量和类别，再列路径匹配的条目。长值只显示摘要。去掉 `--path-contains` 可查看其他差异。节点数量变化只报告所在层级，导出选项或资源排序变化也可能产生差异。版本比较优先使用同一导出范围和设置。

成片规格、字幕时序和解码复用 [check_export.py](import-export.md#检查已有成片)。局部画面修订需要保护音轨或 SRT 时，可分别对两版运行下列比对。两版对应音轨的解码参数需一致，按输出的轨道顺序比较摘要。

```bash
cmp baseline.srt candidate.srt
ffmpeg -v error -xerror -i baseline.mp4 -map 0:a -c:a pcm_s32le -f streamhash -
ffmpeg -v error -xerror -i candidate.mp4 -map 0:a -c:a pcm_s32le -f streamhash -
```

需定位变动字幕时用 `diff -u baseline.srt candidate.srt`，只读涉及的 cue。抽查未改画面时对两版用同一时点清单；如果改动造成波纹位移，先把基线和候选片的比较时点对应起来。

## 换口播与局部复检

录屏保留入口点击、反馈和结果。换口播按时间戳转写找到疑点，截取剪口直接听校，保留换气和非目标音轨。标题和 SRT 共用确认后的源录音到成片时码。改动造成后续位移时复查受影响区间。

没有现成的静音区记录时，用 FFmpeg 先找候选剪口。阈值和时长按录音底噪与停顿调整，疑似剪口再截短片试听。时间以各自输入文件为准。

```bash
ffmpeg -hide_banner -nostdin -i narration.wav -map 0:a:0 \
    -af silencedetect=noise=-35dB:d=0.35 -f null - 2>&1 | rg 'silence_(start|end):'
ffmpeg -hide_banner -loglevel error -nostdin -n -ss 72.5 -i candidate.mp4 \
    -t 4 -map 0:a:0 -c:a pcm_s16le audition.wav
```
