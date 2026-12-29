"""Replace the text of exactly one title in a single-project FCPXML export.

The target title is identified by lane, exact current text, and the time
range it occupies (its own offset and offset+duration as stored in the
XML). Anything other than one unambiguous match is refused: a missing or
mismatched target, several matching titles, rich text with multiple runs,
an unsupported FCPXML version or input shape, or an existing output file.

Supported input: a flat .fcpxml file (not an .fcpxmld bundle), FCPXML
version 1.14, exactly one library containing exactly one event with
exactly one project directly inside it. The event and the library are
left completely untouched (names and uids); only the project is written
under a new name with its uid removed, so FCP imports the output as a new
project version next to the original inside the same event. The visible
title label (the name attribute) is synced with the new text. A post-write
self-check re-reads the output and proves that nothing outside the
authorized changes (project version identity, target title text, visible
label) differs from the source.
"""
import argparse
import sys
from fractions import Fraction
from pathlib import Path
import xml.etree.ElementTree as ET

XML_HEADER = b'<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n'
SUPPORTED_FCPXML_VERSIONS = ("1.14",)


def fail(message):
    print(f"error: {message}", file=sys.stderr)
    sys.exit(1)


def parse_time(value):
    text = value.strip()
    if text.endswith("s"):
        text = text[:-1]
    try:
        parsed = Fraction(text)
    except (ValueError, ZeroDivisionError):
        raise argparse.ArgumentTypeError(f"invalid FCPXML time: {value!r} (use forms like 0s, 5s, 47/2s)")
    if parsed < 0:
        raise argparse.ArgumentTypeError(f"time must not be negative: {value!r}")
    return parsed


def format_time(value):
    if value.denominator == 1:
        return f"{value.numerator}s"
    return f"{value.numerator}/{value.denominator}s"


def title_text(title):
    return "".join(
        "".join(style.itertext())
        for style in title.findall("./text/text-style")
    )


def title_range(title):
    try:
        offset = Fraction(title.get("offset", "").rstrip("s"))
        duration = Fraction(title.get("duration", "").rstrip("s"))
    except (ValueError, ZeroDivisionError):
        return None
    return offset, offset + duration


def element_path(root, target):
    parent_of = {child: parent for parent in root.iter() for child in parent}
    parts = []
    current = target
    while current is not None:
        parent = parent_of.get(current)
        if parent is None:
            parts.append(current.tag)
            break
        index = [c for c in list(parent) if c.tag == current.tag].index(current)
        parts.append(f"{current.tag}[{index}]")
        current = parent
    return "/" + "/".join(reversed(parts))


def collect_diffs(source_root, output_root):
    diffs = []

    def walk(a, b, path):
        if a.tag != b.tag:
            diffs.append(("tag", path, a.tag, b.tag))
            return
        for key in set(a.attrib) | set(b.attrib):
            if a.attrib.get(key) != b.attrib.get(key):
                diffs.append(("attrib", path, key, a.attrib.get(key), b.attrib.get(key)))
        if (a.text or "") != (b.text or ""):
            diffs.append(("text", path, a.text or "", b.text or ""))
        if (a.tail or "") != (b.tail or ""):
            diffs.append(("tail", path, a.tail or "", b.tail or ""))
        children_a, children_b = list(a), list(b)
        if len(children_a) != len(children_b):
            diffs.append(("children", path, len(children_a), len(children_b)))
            return
        counts = {}
        for child_a, child_b in zip(children_a, children_b):
            index = counts.get(child_a.tag, 0)
            counts[child_a.tag] = index + 1
            walk(child_a, child_b, f"{path}/{child_a.tag}[{index}]")

    walk(source_root, output_root, "/" + source_root.tag)
    return diffs


def build_parser():
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("source", type=Path, help="source FCPXML (read-only)")
    parser.add_argument("output", type=Path, help="new FCPXML to create (must not exist)")
    parser.add_argument("--project", required=True,
                        help="new project name for the output; the event is left untouched")
    parser.add_argument("--lane", required=True, help="lane of the target title")
    parser.add_argument("--old", required=True, help="exact current text of the target title")
    parser.add_argument("--new", required=True, help="replacement text")
    parser.add_argument("--start", required=True, type=parse_time,
                        help="title offset as stored in the XML, e.g. 0s or 47/2s")
    parser.add_argument("--end", required=True, type=parse_time,
                        help="offset + duration as stored in the XML")
    return parser


def main():
    args = build_parser().parse_args()
    if not args.old:
        fail("--old must not be empty")
    if not args.new.strip():
        fail("--new must not be empty")
    if args.new == args.old:
        fail("--new must differ from --old")
    if args.end <= args.start:
        fail(f"--end ({format_time(args.end)}) must be greater than --start ({format_time(args.start)})")

    if args.source.is_dir() or args.source.suffix.lower() == ".fcpxmld":
        fail(f"{args.source} is an .fcpxmld bundle; this script only accepts a flat .fcpxml file. "
             "In FCP select the project and use File > Export XML, choosing the flat .fcpxml format.")
    try:
        source_root = ET.parse(args.source).getroot()
    except ET.ParseError as exc:
        fail(f"cannot parse {args.source} as XML ({exc}); export a flat .fcpxml from FCP "
             "(File > Export XML) and pass that file")
    except OSError as exc:
        fail(f"cannot read {args.source}: {exc}")

    if source_root.tag != "fcpxml":
        fail(f"{args.source} is not an FCPXML document (root <{source_root.tag}>); "
             "expected a flat .fcpxml export from FCP")
    version = source_root.get("version")
    supported = ", ".join(SUPPORTED_FCPXML_VERSIONS)
    if version is None:
        fail(f"{args.source} has no fcpxml version attribute; this build supports version {supported}. "
             "Re-export from FCP (File > Export XML) and pass that file")
    if version not in SUPPORTED_FCPXML_VERSIONS:
        fail(f"unsupported FCPXML version {version!r} in {args.source}; supported: {supported}. "
             "In FCP use File > Export XML and pick a supported FCPXML version, "
             "or extend SUPPORTED_FCPXML_VERSIONS after verifying that shape")

    libraries = source_root.findall("./library")
    if not libraries:
        fail(f"{args.source} has no <library>; export the library (or a project inside it) "
             "from FCP via File > Export XML as a flat .fcpxml")
    if len(libraries) > 1:
        fail(f"{args.source} has {len(libraries)} <library> elements; export one library at a time")
    library = libraries[0]

    events = library.findall("./event")
    if not events:
        fail(f"{args.source} has no <event> inside <library>; in FCP select the event "
             "(or a project inside it) before File > Export XML")
    if len(events) > 1:
        names = ", ".join(event.get("name", "?") for event in events)
        fail(f"{args.source} has {len(events)} events ({names}); export one event at a time")
    event = events[0]

    projects = source_root.findall(".//project")
    if not projects:
        fail(f"{args.source} has no project inside event {event.get('name')!r}; "
             "in FCP select the project before File > Export XML")
    if len(projects) > 1:
        fail(f"{args.source} has {len(projects)} projects; export a single project so "
             "the target title cannot be confused across projects")
    project = projects[0]
    if project not in list(event):
        fail(f"the project is not directly inside the event (found at "
             f"{element_path(source_root, project)}); move it into the event in FCP "
             "or export the project itself")

    if not args.project.strip() or args.project == project.get("name"):
        fail(f"--project must be a new name, distinct from the existing project name "
             f"{project.get('name')!r}")

    same_text = [
        title for title in project.findall(".//title")
        if title.get("lane") == args.lane and title_text(title) == args.old
    ]
    if not same_text:
        fail(f"no title with that exact text on lane {args.lane} in {args.source}")

    exact = []
    occupied = []
    for title in same_text:
        bounds = title_range(title)
        if bounds is None:
            continue
        occupied.append(bounds)
        if bounds == (args.start, args.end):
            exact.append(title)
    if not exact:
        ranges = ", ".join(
            f"{format_time(start)}-{format_time(end)}" for start, end in occupied
        )
        fail(
            f"text found on lane {args.lane} but no title occupies "
            f"{format_time(args.start)}-{format_time(args.end)} in {args.source}; "
            f"that text occupies: {ranges}"
        )
    if len(exact) > 1:
        fail(
            f"ambiguous: {len(exact)} titles on lane {args.lane} occupy "
            f"{format_time(args.start)}-{format_time(args.end)} with that text in {args.source}; "
            "refusing to patch multiple titles"
        )
    title = exact[0]

    styles = title.findall("./text/text-style")
    if len(styles) != 1 or len(list(styles[0])):
        fail(
            f"matched title uses multiple text runs "
            f"(lane {args.lane}, {format_time(args.start)}-{format_time(args.end)}); "
            "patch it in FCP instead"
        )

    name = title.get("name")
    if name is None:
        new_name = args.new
    elif args.old in name:
        new_name = name.replace(args.old, args.new)
    else:
        fail(f"title name {name!r} does not contain the old text; cannot sync the visible label")

    target_path = element_path(source_root, title)
    style_path = element_path(source_root, styles[0])
    project_path = element_path(source_root, project)
    had_project_uid = project.get("uid") is not None

    styles[0].text = args.new
    title.set("name", new_name)
    project.set("name", args.project)
    project.attrib.pop("uid", None)

    payload = XML_HEADER + ET.tostring(source_root, encoding="utf-8")
    try:
        with args.output.open("xb") as handle:
            handle.write(payload)
    except FileExistsError:
        fail(f"output already exists: {args.output}")
    except OSError as exc:
        fail(f"cannot write {args.output}: {exc}")

    try:
        output_root = ET.parse(args.output).getroot()
    except (OSError, ET.ParseError) as exc:
        args.output.unlink(missing_ok=True)
        fail(f"self-check cannot re-parse {args.output}: {exc}")

    diffs = collect_diffs(ET.parse(args.source).getroot(), output_root)

    def authorized(diff):
        if diff[0] == "attrib":
            _, path, key, _, new_value = diff
            if path == project_path and (key == "name" or (key == "uid" and new_value is None)):
                return True
            if path == target_path and key == "name":
                return True
        if diff[0] == "text":
            _, path, old_value, new_value = diff
            if path == style_path and old_value == args.old and new_value == args.new:
                return True
        return False

    unauthorized = [diff for diff in diffs if not authorized(diff)]
    expected = {
        ("attrib", project_path, "name"),
        ("attrib", target_path, "name"),
        ("text", style_path),
    }
    if had_project_uid:
        expected.add(("attrib", project_path, "uid"))
    present = {
        (diff[0], diff[1], diff[2]) if diff[0] == "attrib" else (diff[0], diff[1])
        for diff in diffs
    }
    missing = expected - present
    if unauthorized or missing:
        args.output.unlink(missing_ok=True)
        details = "; ".join(str(diff) for diff in unauthorized[:5])
        if missing:
            details = (details + "; " if details else "") + f"missing authorized changes: {sorted(missing)}"
        fail(f"self-check failed; removed {args.output}. {details}")

    print(
        f"OK: {args.output} — replaced 1 title on lane {args.lane} at "
        f"{format_time(args.start)}-{format_time(args.end)}; label synced to {new_name!r}; "
        f"project saved as new version {args.project!r} (project uid cleared for re-import; "
        f"event and library untouched); self-check passed "
        f"({len(diffs)} authorized changes, nothing else modified)"
    )


if __name__ == "__main__":
    main()
