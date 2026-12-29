"""Check an export against delivery requirements without modifying the inputs.

Verifies container-reported dimensions, frame rate, sample aspect ratio and
duration against the requested spec (1920x1080, 30 fps, square pixels and a
300 s cap by default), optionally validates an SRT file (format, order,
overlap, export boundary, expected text) and optionally decodes the whole
file with ffmpeg. Every failure is one compact line on stderr, exit code 1.
"""
import argparse
from decimal import Decimal
from fractions import Fraction
import json
from pathlib import Path
import re
import subprocess


DEFAULT_WIDTH = 1920
DEFAULT_HEIGHT = 1080
DEFAULT_SAR = "1:1"
DEFAULT_FPS = "30/1"
DEFAULT_MAX_SECONDS = Decimal(300)


def millis(value):
    hours, minutes, seconds, fraction = map(int, re.split("[:,]", value))
    if minutes >= 60 or seconds >= 60:
        raise ValueError(f"invalid timestamp: {value}")
    return ((hours * 60 + minutes) * 60 + seconds) * 1000 + fraction


def read_srt(path):
    """Return ordered (start, end, text) cues in exact seconds."""
    path = Path(path)
    timestamp = r"([0-9]{2,}:[0-9]{2}:[0-9]{2},[0-9]{3})"
    cues, errors = [], []
    previous_end = 0
    blocks = re.split(r"\n\s*\n", path.read_text(encoding="utf-8-sig").strip())
    for index, block in enumerate(blocks, 1):
        lines = block.splitlines()
        match = re.fullmatch(timestamp + r"\s+-->\s+" + timestamp, lines[1]) if len(lines) >= 3 else None
        text = "".join(lines[2:])
        if not match or not lines[0].isdigit() or not text.strip():
            errors.append(f"{path.name}: invalid SRT cue {index}")
            continue
        try:
            start, end = map(millis, match.groups())
        except ValueError as exc:
            errors.append(f"{path.name}: cue {index}: {exc}")
            continue
        if start >= end:
            errors.append(f"{path.name}: cue {index} {lines[1]}: duration must be positive")
        elif start < previous_end:
            errors.append(f"{path.name}: cue {index} {lines[1]}: overlaps previous cue")
        previous_end = end
        cues.append((Fraction(start, 1000), Fraction(end, 1000), text))
    if errors:
        raise ValueError("\n".join(errors))
    return cues


def parse_ratio(text, label, fail):
    try:
        return Fraction(text.replace(":", "/"))
    except (ValueError, ZeroDivisionError):
        fail(f"{label}: invalid ratio {text!r} (use e.g. 1:1, 30/1, 30000/1001)")


def last_line(stderr):
    lines = [line.strip() for line in stderr.decode("utf-8", "replace").splitlines()]
    line = next((item for item in reversed(lines) if item), "unknown error")
    return re.sub(r"(\[[^\]]* @ 0x[0-9a-f]+\]\s*)+", "", line)


def seconds(value):
    return format(value.normalize(), "f")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("video", type=Path)
    parser.add_argument("--srt", type=Path)
    parser.add_argument("--expected", type=Path)
    parser.add_argument("--width", type=int, default=DEFAULT_WIDTH)
    parser.add_argument("--height", type=int, default=DEFAULT_HEIGHT)
    parser.add_argument("--sar", default=DEFAULT_SAR,
                        help="sample aspect ratio, e.g. 1:1 (default)")
    parser.add_argument("--fps", default=DEFAULT_FPS,
                        help="average frame rate, e.g. 30/1 (default)")
    parser.add_argument("--max-seconds", type=Decimal, default=DEFAULT_MAX_SECONDS)
    parser.add_argument("--decode", action="store_true",
                        help="decode the whole file with ffmpeg, not just probe it")
    args = parser.parse_args()
    if args.expected and not args.srt:
        parser.error("--expected requires --srt")
    fail = lambda message: parser.exit(1, message + "\n")
    expected_sar = parse_ratio(args.sar, "--sar", fail)
    expected_fps = parse_ratio(args.fps, "--fps", fail)
    if not args.video.is_file():
        fail(f"video not found: {args.video}")
    if args.srt and not args.srt.is_file():
        fail(f"srt not found: {args.srt}")
    try:
        result = json.loads(subprocess.check_output([
            "ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json",
            str(args.video.resolve()),
        ], stderr=subprocess.PIPE))
    except subprocess.CalledProcessError as exc:
        fail(f"ffprobe failed on {args.video.name}: {last_line(exc.stderr)}")
    stream = next((item for item in result["streams"]
                   if item["codec_type"] == "video"
                   and not item.get("disposition", {}).get("attached_pic")), None)
    if stream is None:
        fail(f"{args.video.name}: no main video stream")
    duration = Decimal(result["format"]["duration"])
    errors = []
    if (stream["width"], stream["height"]) != (args.width, args.height):
        errors.append(
            f"dimensions: expected {args.width}x{args.height}, "
            f"got {stream['width']}x{stream['height']}")
    actual_sar = stream.get("sample_aspect_ratio")
    normalized_sar = Fraction(1) if actual_sar in (None, "N/A") \
        else parse_ratio(actual_sar, "stream SAR", fail)
    if normalized_sar != expected_sar:
        errors.append(f"SAR: expected {args.sar}, got {actual_sar or 'N/A'}")
    if stream["avg_frame_rate"] == "0/0":
        errors.append("frame rate unavailable in stream")
    elif Fraction(stream["avg_frame_rate"]) != expected_fps:
        errors.append(
            f"frame rate: expected {args.fps}, got {stream['avg_frame_rate']}")
    if not 0 < duration <= args.max_seconds:
        errors.append(f"duration outside limit: {seconds(duration)}s (max {seconds(args.max_seconds)}s)")

    captions = []
    if args.srt:
        try:
            for index, (_, end, text) in enumerate(read_srt(args.srt), 1):
                if end * 1000 > duration * 1000 + Decimal("0.5"):
                    errors.append(f"{args.srt.name}: cue {index} overlap, reversed time or outside export")
                captions.append("".join(text.split()))
        except ValueError as exc:
            fail(str(exc))
        if args.expected:
            expected = json.loads(args.expected.read_text(encoding="utf-8"))
            if not isinstance(expected, list) or not all(isinstance(line, str) for line in expected):
                fail("--expected must be a JSON array of strings")
            if captions != ["".join(line.split()) for line in expected]:
                errors.append("subtitle text or order differs from expected")

    if errors:
        parser.exit(1, "\n".join(errors) + "\n")
    if args.decode:
        try:
            subprocess.run([
                "ffmpeg", "-v", "error", "-xerror", "-nostdin",
                "-i", str(args.video.resolve()),
                "-map", f"0:{stream['index']}", "-map", "0:a?", "-f", "null", "-",
            ], check=True, stderr=subprocess.PIPE)
        except subprocess.CalledProcessError as exc:
            fail(f"decode failed on {args.video.name}: {last_line(exc.stderr)}")
    print(f"OK: {stream['width']}x{stream['height']}, "
          f"{stream['avg_frame_rate']} fps, {seconds(duration)}s, {len(captions)} SRT cues")


if __name__ == "__main__":
    main()
