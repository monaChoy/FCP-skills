"""Extract requested frames and paginated contact sheets from a video."""

import argparse
import csv
from decimal import Decimal, InvalidOperation
from pathlib import Path
import subprocess
import tempfile


def seconds(value):
    try:
        timestamp = Decimal(value)
    except InvalidOperation:
        timestamp = Decimal("NaN")
    if not timestamp.is_finite() or timestamp < 0:
        raise argparse.ArgumentTypeError(f"expected nonnegative seconds, got {value!r}")
    return timestamp


def ffmpeg(*arguments):
    result = subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-xerror", "-nostdin", *arguments],
        capture_output=True, text=True,
    )
    if result.returncode:
        lines = result.stderr.strip().splitlines()
        raise RuntimeError(lines[-1] if lines else f"ffmpeg exited with {result.returncode}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", type=Path)
    parser.add_argument("output", type=Path, help="new evidence directory")
    parser.add_argument("--at", type=seconds, nargs="+", action="extend", default=[],
                        metavar="SECONDS", help="individual offsets from the start of the video")
    parser.add_argument("--range", type=seconds, nargs=3, action="append", default=[],
                        metavar=("START", "END", "STEP"), help="sample [START, END) at STEP seconds")
    args = parser.parse_args()

    timestamps = set(args.at)
    for start, end, step in args.range:
        if end <= start or step <= 0:
            parser.error("--range requires START < END and STEP > 0")
        while start < end:
            timestamps.add(start)
            next_timestamp = start + step
            if next_timestamp <= start:
                parser.error("--range step is too small for the given timestamps")
            start = next_timestamp
    if not timestamps:
        parser.error("specify --at or --range")
    if not args.video.is_file():
        parser.exit(1, f"error: video not found: {args.video}\n")
    if args.output.exists() or args.output.is_symlink():
        parser.exit(1, f"error: output already exists: {args.output}\n")

    try:
        # Build beside the destination. An invalid offset leaves no partial evidence there.
        with tempfile.TemporaryDirectory(dir=args.output.parent) as temporary:
            evidence = Path(temporary) / "evidence"
            frames = evidence / "frames"
            frames.mkdir(parents=True)
            with (evidence / "index.tsv").open("w", encoding="utf-8", newline="") as index:
                writer = csv.writer(index, delimiter="\t")
                writer.writerow(["sheet", "cell", "requested_seconds", "frame"])
                for number, timestamp in enumerate(sorted(timestamps), 1):
                    value = format(timestamp, "f")
                    frame = frames / f"{number:05d}.jpg"
                    try:
                        ffmpeg("-ss", value, "-i", str(args.video), "-map", "0:V:0",
                               "-frames:v", "1", "-q:v", "2", "-update", "1", str(frame))
                        if not frame.is_file():
                            raise RuntimeError("no frame at or after this offset")
                    except RuntimeError as exc:
                        raise RuntimeError(f"{value}s: {exc}") from exc
                    page, cell = divmod(number - 1, 16)
                    writer.writerow([f"sheet-{page + 1:03d}.jpg", cell + 1,
                                     value, frame.relative_to(evidence)])

            for page, first in enumerate(range(1, len(timestamps) + 1, 16), 1):
                cells = min(16, len(timestamps) - first + 1)
                ffmpeg("-start_number", str(first), "-i", str(frames / "%05d.jpg"),
                       "-vf", "scale=320:180:force_original_aspect_ratio=decrease:reset_sar=1,"
                              "pad=320:180:(ow-iw)/2:(oh-ih)/2,"
                              f"tile=4x4:nb_frames={cells}:padding=2:margin=2",
                       "-frames:v", "1", "-q:v", "2", "-update", "1",
                       str(evidence / f"sheet-{page:03d}.jpg"))

            # Reserve the requested directory exclusively before moving the evidence into it.
            args.output.mkdir()
            try:
                evidence.rename(args.output)
            except OSError:
                args.output.rmdir()
                raise
    except (OSError, RuntimeError) as exc:
        parser.exit(1, f"error: {exc}\n")

    print(f"OK: {len(timestamps)} frames, {(len(timestamps) + 15) // 16} sheets, "
          f"index: {args.output / 'index.tsv'}")


if __name__ == "__main__":
    main()
