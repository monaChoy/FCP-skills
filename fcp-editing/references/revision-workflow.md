# 录屏剪辑、抽帧与版本复检

## 按时间查片段或对照字幕

在技能目录用 `PYTHONPATH=scripts python3 -B`，只取需要的模板。时间用有理秒，区间左闭右开。

### 对照标题和 SRT

```python
from fractions import Fraction
from inspect_fcpxml import read_xml, subtitle_diff

root = read_xml("candidate.fcpxmld")  # 或 .fcpxml
diff = list(subtitle_diff(root, "candidate.srt", lane=2, frame=Fraction(1, 30),
                          start=106, end=153))
print(len(diff), diff[:3])  # 一致时 0 []，差异列 SRT 位置、XML 行和字幕行
```

用当前层和一帧时长。整片省略 start、end，样段填工程区间，截取后归零。按正文对齐（忽略换行），重句参考起点，再比起止时间。保留 SRT 分条，跨剪口同文碎片允许最多 1 毫秒接缝。None 表示缺少对应行。

一致仍可能闪字或跨页。找仅一两帧的整句回看（示例 30 fps），别据此自动删字。

```python
from check_export import read_srt
for i, (a, b, text) in enumerate(read_srt("candidate.srt"), 1):
    if round((b-a)*30) <= 2:
        print(i, float(a), text)
```

### 定位画面与素材

```python
from fractions import Fraction
from inspect_fcpxml import read_xml, timeline, media_time, time_value, title_text

root = read_xml("candidate.fcpxml")
at = Fraction("137")
for a, b, node, parent in timeline(root):
    if a <= at < b:  # 查区间用 a < 结束 and b > 开始
        print(a, b, node.tag, node.get("lane"), title_text(node) or node.get("name"))
        if node.tag == "asset-clip":
            asset = root.find("./resources/asset[@id='%s']" % node.get("ref"))
            pos = media_time(node, at-a) - time_value(asset, "start")
            print(asset.get("uid"), float(pos))  # 原媒体文件的归零秒数
```

单项目从工程起点归零，只查主故事情节和直接连接的标题、片段、视频与音频。时间重叠不保证可见或可听。变速只算映射点和明确线性区间，实际落帧回 FCP 核对。抽源文件时扣掉素材起始时码，别套用标题偏移。

重导后 ref 可能换号，跨版对 UID 与原媒体路径。资源表可含未用素材，按实际引用确认缺失影响，别依赖临时目录里的外链。

```python
from inspect_fcpxml import media_files, read_xml
root = read_xml("candidate.fcpxml")
missing = [(ref, p) for ref, p in media_files(root).items() if not p or not p.is_file()]
print(len(missing), missing[:3])  # None 表示未给本地原片路径
```

## 批量抽帧

先看拼图定位，再看对应原图。时点从视频文件零点起算。

```bash
python3 scripts/sample_frames.py candidate.mp4 review-v3 \
    --at 5 27.2 --range 14 17 0.5 --range 23 26 0.25
# OK: 20 frames, 2 sheets, index: review-v3/index.tsv
```

需要 ffmpeg，输出新目录。index.tsv 记录拼图页、格、请求秒数和原图路径。重复时点合并，帧间请求取附近帧，逐帧判断用原视频时码。

## 查工程和比版本

```bash
python3 scripts/inspect_fcpxml.py baseline.fcpxml --limit 12
python3 scripts/inspect_fcpxml.py candidate.fcpxmld --lane 10 --text '关键字幕'
python3 scripts/inspect_fcpxml.py baseline.fcpxml \
    --compare candidate.fcpxmld --path-contains '/sequence[0]/' --limit 8
```

依次查主线、标题存储范围（用于[换字](timeline-editing.md#局部换字)）和 XML 差异。用相同导出范围与设置，资源排序变化也会产生差异。节点数变化只报告所在层级。

画面修订要保留字幕和声音时，比较同参数下对应音轨的解码摘要：

```bash
cmp baseline.srt candidate.srt
ffmpeg -v error -xerror -i baseline.mp4 -map 0:a -c:a pcm_s32le -f streamhash -
ffmpeg -v error -xerror -i candidate.mp4 -map 0:a -c:a pcm_s32le -f streamhash -
```

波纹位移后按对应内容重算两版抽帧时点。

## 换口播与局部复检

录屏保留入口点击、反馈和结果。换口播按时间戳转写找到疑点，截取剪口直接听校，保留换气和非目标音轨。标题和 SRT 共用确认后的源录音到成片时码。改动造成后续位移时复查受影响区间。

ASR 疑似重句先听原声，别据此删字。静音阈值按底噪调，时间以各自输入文件为准。

```bash
ffmpeg -hide_banner -nostdin -i narration.wav -map 0:a:0 \
    -af silencedetect=noise=-35dB:d=0.35 -f null - 2>&1 | rg 'silence_(start|end):'
ffmpeg -hide_banner -loglevel error -nostdin -n -ss 72.5 -i candidate.mp4 \
    -t 4 -map 0:a:0 -c:a pcm_s16le audition.wav
```
