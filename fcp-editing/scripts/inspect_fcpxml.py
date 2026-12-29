"""Inspect project, clip and title metadata or summarize differences between FCPXML exports."""

import argparse
from collections import Counter
from difflib import SequenceMatcher
from fractions import Fraction
from itertools import zip_longest
from pathlib import Path
import reprlib
from urllib.parse import unquote, urlsplit
import xml.etree.ElementTree as ET

from check_export import read_srt
from patch_titles import collect_diffs, format_time, title_range, title_text


def read_xml(path):
    path = Path(path)
    if path.is_dir() and path.suffix == ".fcpxmld":
        path = path / "Info.fcpxml"
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError) as exc:
        raise ValueError(f"{path}: {exc}") from exc
    if root.tag != "fcpxml":
        raise ValueError(f"{path}: expected an fcpxml document")
    return root


def time_value(node, key):
    value = node.get("start", "0s") if key == "start" else node.attrib[key]
    return Fraction(value.rstrip("s"))


def media_files(root):
    """Map asset IDs to local original-media paths, or None when not given."""
    files = {}
    for asset in root.findall("./resources/asset"):
        rep = asset.find("media-rep[@kind='original-media']")
        url = urlsplit(rep.get("src", "") if rep is not None else "")
        local = url.scheme == "file" and url.netloc in ("", "localhost") and url.path
        files[asset.attrib["id"]] = Path(unquote(url.path)) if local else None
    return files


def timeline(root):
    """Yield project-relative (start, end, node, parent) for a spine and direct connections."""
    sequences = root.findall(".//project/sequence")
    if len(sequences) != 1:
        raise ValueError("select one project before querying its timeline")
    sequence = sequences[0]
    origin = Fraction(sequence.get("tcStart", "0s").rstrip("s"))
    for clip in sequence.find("spine"):
        start = time_value(clip, "offset") - origin
        end = start + time_value(clip, "duration")
        yield start, end, clip, None
        for child in clip:
            if child.tag in ("title", "asset-clip", "video", "audio"):
                pos = start + time_value(child, "offset") - time_value(clip, "start")
                yield pos, pos + time_value(child, "duration"), child, clip


def media_time(clip, elapsed):
    """Return media timecode. Subtract the asset start for a zero-based file position."""
    local = time_value(clip, "start") + elapsed
    if clip.find("timeMap") is None:
        return local
    points = clip.findall("timeMap/timept")
    for point in points:
        if time_value(point, "time") == local:
            return time_value(point, "value")
    for left, right in zip(points, points[1:]):
        a, b = time_value(left, "time"), time_value(right, "time")
        if a < local < b and left.get("interp") == right.get("interp") == "linear":
            x, y = time_value(left, "value"), time_value(right, "value")
            return x + (y - x) * (local - a) / (b - a)
    raise ValueError(f"{clip.get('name')}: verify media time at {local}s in FCP")


def subtitle_diff(root, srt, lane, frame, start=0, end=None):
    """Yield (SRT position, XML row, SRT cue); None marks a missing counterpart."""
    rows = []
    for a, b, node, _ in timeline(root):
        if node.tag != "title" or node.get("lane") != str(lane):
            continue
        a = max(a, start)
        if end is not None:
            b = min(b, end)
        if a < b:
            rows.append((a - start, b - start, title_text(node).replace("\n", "")))
    cues = read_srt(srt)
    # Keep explicit SRT splits between identical lines, but join titles split by edits.
    splits = [(right[0], right[2]) for left, right in zip(cues, cues[1:]) if left[2] == right[2]]
    seam = min(frame, Fraction(1, 1000))
    merged = []
    for a, b, text in sorted(rows):
        if (merged and merged[-1][2] == text and abs(merged[-1][1] - a) <= seam
                and not any(t == text and abs(cut - a) <= frame for cut, t in splits)):
            merged[-1] = (merged[-1][0], b, text)
        else:
            merged.append((a, b, text))

    # Wording anchors the comparison after edits. Repeated takes need a time tie-breaker.
    counts = Counter(t for _, _, t in merged) | Counter(t for _, _, t in cues)

    def keys(items):
        return [(t, round(a, 3) if counts[t] > 1 else None) for a, _, t in items]

    alignment = SequenceMatcher(None, keys(merged), keys(cues), autojunk=False)
    for _, i, j, k, m in alignment.get_opcodes():
        for index, (xml, cue) in enumerate(zip_longest(merged[i:j], cues[k:m]), k + 1):
            if (xml is None or cue is None or xml[2] != cue[2]
                    or max(abs(xml[0] - cue[0]), abs(xml[1] - cue[1])) > frame):
                yield index, xml, cue


def show_rows(rows, limit):
    for row in rows[:limit]:
        print(row)
    if len(rows) > limit:
        print(f"... {len(rows) - limit} more; narrow the filter or increase --limit")


def format_diff(diff):
    kind, path, *details = diff
    if kind == "attrib":
        key, *details = details
        path = f"{path}/@{key}"
    before, after = (repr(value) if not isinstance(value, str) or len(value) <= 120
                     else f"{reprlib.repr(value)} ({len(value)} chars)" for value in details)
    return f"{kind} {path}: {before} -> {after}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help=".fcpxml or .fcpxmld export")
    filters = parser.add_mutually_exclusive_group()
    filters.add_argument("--titles", action="store_true", help="show titles with their stored ranges")
    filters.add_argument("--compare", type=Path, help="compare against a later FCPXML export")
    parser.add_argument("--project", help="exact project name to inspect")
    parser.add_argument("--lane", help="show titles only on this lane")
    parser.add_argument("--text", help="show titles containing this exact substring")
    parser.add_argument("--path-contains", help="show only comparison details matching this XML path substring")
    parser.add_argument("--limit", type=int, default=20, help="maximum details to print")
    args = parser.parse_args()
    if args.limit < 1:
        parser.error("--limit must be positive")
    if args.compare and any(value is not None for value in (args.project, args.lane, args.text)):
        parser.error("--compare compares the whole export and cannot use project or title filters")
    if args.path_contains is not None and not args.compare:
        parser.error("--path-contains requires --compare")

    try:
        root = read_xml(args.source)
        if args.compare:
            diffs = collect_diffs(root, read_xml(args.compare))
            counts = Counter(diff[0] for diff in diffs)
            print(f"{len(diffs)} XML differences"
                  + (": " + ", ".join(f"{kind}={count}" for kind, count in sorted(counts.items()))
                     if counts else ""))
            if args.path_contains is not None:
                diffs = [diff for diff in diffs if args.path_contains in diff[1]]
                print(f"{len(diffs)} differences in matching paths")
            for diff in diffs[:args.limit]:
                print(format_diff(diff))
            if len(diffs) > args.limit:
                print(f"... {len(diffs) - args.limit} more; narrow --path-contains or increase --limit")
            return

        projects = [project for project in root.iter("project")
                    if args.project is None or project.get("name") == args.project]
        if not projects:
            raise ValueError(f"no matching project in {args.source}")
        parent_of = {child: parent for parent in root.iter() for child in parent}
        rows = []
        for project in projects:
            sequence = project.find("sequence")
            if sequence is None:
                continue
            parent = parent_of[project]
            while parent.tag not in ("event", "fcpxml"):
                parent = parent_of[parent]
            identity = (f"project={project.get('name')!r} event={parent.get('name')!r} "
                        f"duration={sequence.get('duration', '-')} "
                        f"tcStart={sequence.get('tcStart', '-')}")
            if args.titles or args.text is not None or args.lane is not None:
                prefix = f"{identity} | "
                for title in sequence.iter("title"):
                    lane = title.get("lane")
                    caption = title_text(title)
                    if args.lane is not None and lane != args.lane:
                        continue
                    if args.text is not None and args.text not in caption:
                        continue
                    bounds = title_range(title)
                    stored_range = "–".join(map(format_time, bounds)) if bounds else "-"
                    owner = parent_of[title]
                    rows.append(f"{prefix}lane={lane or '-'} stored={stored_range} "
                                f"parent={owner.tag}:{owner.get('name', '-')!r} "
                                f"parent_offset={owner.get('offset', '-')} "
                                f"parent_start={owner.get('start', '-')} | {caption!r}")
                    prefix = "  "
            else:
                rows.append(identity)
                for clip in sequence.findall("./spine/*"):
                    if clip.get("duration") is not None:
                        rows.append(f"  {clip.tag} {clip.get('name', '-')!r} "
                                    f"ref={clip.get('ref', '-')} offset={clip.get('offset', '-')} "
                                    f"start={clip.get('start', '-')} duration={clip.get('duration')} "
                                    f"retimed={'yes' if clip.find('timeMap') is not None else 'no'}")
        print(f"FCPXML {root.get('version', '-')} | {len(projects)} projects | {len(rows)} rows")
        show_rows(rows, args.limit)
    except ValueError as exc:
        parser.exit(1, f"error: {exc}\n")


if __name__ == "__main__":
    main()
