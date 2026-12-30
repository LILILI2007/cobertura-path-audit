"""Compare Cobertura or LCOV source paths with regular files in a Git commit."""
import argparse
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
from xml.parsers import expat


def git_runner(repo):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_NO_LAZY_FETCH="1", GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0")

    def git(*args, data=b""):
        result = subprocess.run(["git", "-C", repo, "--no-replace-objects", *args],
                                capture_output=True, input=data, env=env)
        if result.returncode or result.stderr:
            raise ValueError
        return result.stdout

    return git


def tree(repo, revision, blobs=None):
    git = git_runner(repo)
    oid = git("rev-parse", "--verify", "--end-of-options", revision + "^{commit}").strip()
    entries = git("ls-tree", "--full-tree", "-rzl" if blobs is not None else "-rz", oid.decode("ascii"))
    files = set()
    for entry in entries.split(b"\0"):
        if entry:
            meta, path = entry.split(b"\t", 1)
            if meta.split()[0] in (b"100644", b"100755"):
                name = path.decode("utf-8")
                files.add(name)
                if blobs is not None:
                    _, _, blob, size = meta.split()
                    blobs[name] = (blob, int(size))
    return files


def physical_lines(repo, objects):
    """Read each distinct object once, bounded by bytes and batch count."""
    git = git_runner(repo)
    lengths = {}

    def consume(group):
        raw = git("cat-file", "--batch", data=b"".join(oid + b"\n" for oid, _ in group))
        offset = 0
        for oid, size in group:
            header = oid + b" blob " + str(size).encode() + b"\n"
            if not raw.startswith(header, offset):
                raise ValueError
            offset += len(header)
            data = raw[offset:offset + size]
            offset += size
            if raw[offset:offset + 1] != b"\n" or b"\0" in data:
                raise ValueError
            offset += 1
            breaks = data.count(b"\n") + data.count(b"\r") - data.count(b"\r\n")
            lengths[oid] = breaks + int(bool(data) and not data.endswith((b"\n", b"\r")))
        if offset != len(raw):
            raise ValueError

    batch = []
    total = 0
    limit = 16 * 1024 * 1024
    for oid, size in sorted(objects):
        if not 0 <= size <= limit:
            raise ValueError
        if total + size > limit or len(batch) >= 512:
            consume(batch)
            batch = []
            total = 0
        batch.append((oid, size))
        total += size
    if batch:
        consume(batch)
    return lengths


def check_lines(repo, blobs, selections, paths):
    lengths = physical_lines(repo, {blobs[name] for _, _, name, _ in selections})
    samples = []
    count = 0
    for index, line, name, maximum in selections:
        length = lengths[blobs[name][0]]
        if maximum > length:
            count += 1
            if len(samples) < 50:
                row = dict(index=index, line=line, highest_line=maximum, source_lines=length)
                if paths:
                    row["path"] = name
                samples.append(row)
    return dict(line_classes_checked=len(selections), out_of_range=count, line_samples=samples)


def check_report(report):
    info = report.lstat()
    limit = 64 * 1024 * 1024
    if (not stat.S_ISREG(info.st_mode) or info.st_size > limit
            or getattr(info, "st_file_attributes", 0) & 1024):
        raise ValueError
    return limit


def read_lcov(report, maxima=None):
    limit = check_report(report)
    records = []
    active = False
    with report.open("rb") as stream:
        for number, raw in enumerate(stream, 1):
            limit -= len(raw)
            if limit < 0 or b"\0" in raw:
                raise ValueError
            line = raw.decode("utf-8").removesuffix("\n").removesuffix("\r")
            if number == 1:
                line = line.removeprefix("\ufeff")
            if "\r" in line:
                raise ValueError
            if line.startswith("SF:"):
                if active or len(records) >= 200000:
                    raise ValueError
                records.append((number, line[3:]))
                active = True
                if maxima is not None:
                    maxima.append(0)
            elif line == "end_of_record":
                if not active:
                    raise ValueError
                active = False
            elif line.startswith(("DA:", "BRDA:")):
                if not active:
                    raise ValueError
                if maxima is not None:
                    value, comma, _ = line.partition(":")[2].partition(",")
                    if not (comma and 1 <= len(value) <= 10 and value.isascii()
                            and value.isdecimal() and int(value)):
                        raise ValueError
                    maxima[-1] = max(maxima[-1], int(value))
            elif not active and line and not line.startswith(("TN:", "#")):
                raise ValueError
    if active or not records:
        raise ValueError
    return records


def read_classes(report, maxima=None):
    limit = check_report(report)
    parser = expat.ParserCreate("UTF-8")
    stack = []

    def reject(*args):
        raise ValueError

    def declaration(version, encoding, standalone):
        if encoding and encoding.lower() not in ("utf8", "utf-8"):
            raise ValueError

    classes = []

    def start(tag, attrs):
        if len(stack) >= 128 or ":" in tag or any(k == "xmlns" or ":" in k for k in attrs):
            raise ValueError
        if not stack and tag != "coverage":
            raise ValueError
        if tag == "class":
            if stack != ["coverage", "packages", "package", "classes"] or len(classes) >= 200000:
                raise ValueError
            classes.append((parser.CurrentLineNumber, attrs.get("filename", "")))
            if maxima is not None:
                maxima.append(0)
        if (maxima is not None and tag == "line" and stack[:5] ==
                ["coverage", "packages", "package", "classes", "class"]
                and stack[5:] in (["lines"], ["methods", "method", "lines"])):
            value = attrs.get("number", "")
            if not (1 <= len(value) <= 10 and value.isascii() and value.isdecimal() and int(value)):
                raise ValueError
            maxima[-1] = max(maxima[-1], int(value))
        stack.append(tag)

    parser.XmlDeclHandler = declaration
    parser.StartDoctypeDeclHandler = reject
    parser.StartElementHandler = start
    parser.EndElementHandler = lambda tag: stack.pop()
    total = 0
    with report.open("rb") as stream:
        for chunk in iter(lambda: stream.read(262144), b""):
            total += len(chunk)
            if total > limit or b"\0" in chunk:
                raise ValueError
            parser.Parse(chunk, False)
    parser.Parse(b"", True)
    if not classes:
        raise ValueError
    return classes


def relative(name):
    return (bool(name.strip()) and ":" not in name and "\\" not in name
            and all(part not in ("", ".", "..") for part in name.split("/")))


def analyze(classes, files, roots, strip, paths, expected=None, maxima=None, selections=None):
    missing = set() if expected is None else expected.copy()
    counts = dict(matched=0, ambiguous=0, unmatched=0, outside_prefix=0, invalid=0)
    samples = []
    for number, (line, raw) in enumerate(classes, 1):
        name = raw.replace("\\", "/")
        matches = []
        if strip and not name.startswith(strip):
            state = "outside_prefix"
        else:
            name = name[len(strip):].removeprefix("./")
            if not relative(name) or len(name) > 4096:
                state = "invalid"
            else:
                matches = [root + name for root in roots if root + name in files]
                state = "unmatched" if not matches else "matched" if len(matches) == 1 else "ambiguous"
        if state == "matched":
            missing.discard(matches[0])
            if maxima is not None and maxima[number - 1]:
                selections.append((number, line, matches[0], maxima[number - 1]))
        counts[state] += 1
        if state != "matched" and len(samples) < 50:
            item = dict(index=number, line=line, state=state)
            if paths:
                item["filename"] = raw
                if matches:
                    item["matches"] = matches
            if state == "unmatched":
                item["_suffix"] = name
            samples.append(item)

    # Suffix evidence is advisory only. Never treat a guess as a match.
    hints = {s["_suffix"]: [] for s in samples if "_suffix" in s}
    if hints:
        for path in sorted(files):
            suffix = path
            while suffix:
                if suffix in hints and len(hints[suffix]) < 4:
                    hints[suffix].append(path)
                suffix = suffix.partition("/")[2]
    for item in samples:
        if "_suffix" in item:
            matches = hints[item.pop("_suffix")]
            item["suffix_hits"] = "4+" if len(matches) == 4 else len(matches)
            if paths:
                item["candidates"] = matches[:3]
    result = dict(classes=len(classes), counts=counts, samples=samples)
    if expected is not None:
        result.update(expected_files=len(expected), missing_files=len(missing))
        if paths:
            result["missing_sample"] = sorted(missing)[:50]
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("report", type=Path)
    parser.add_argument("--format", choices=("cobertura", "lcov"), default="cobertura")
    parser.add_argument("-C", default=".", dest="repo", help="Git repository")
    parser.add_argument("--rev", default="HEAD", help="commit to inspect (default HEAD)")
    parser.add_argument("--root", action="append", help="repository-relative directory, repeatable")
    parser.add_argument("--strip-prefix", help="require and remove this directory prefix")
    parser.add_argument("--expect-under", metavar="DIR",
                        help="require matching commit files in this subtree, default .")
    parser.add_argument("--expect-suffix", action="append", metavar="SUFFIX",
                        help="require files ending in this literal suffix, repeatable")
    parser.add_argument("--check-lines", action="store_true",
                        help="compare reported line numbers with matching Git blobs")
    parser.add_argument("--paths", action="store_true", help="include potentially private filenames")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    scope = args.expect_under
    if scope is not None and (not args.expect_suffix or
                              (scope != "." and (not relative(scope) or len(scope) > 1024))):
        parser.error("--expect-under requires a repository directory or . and --expect-suffix")
    suffixes = tuple(args.expect_suffix or ())
    if len(suffixes) > 16 or any(not relative(s) or "/" in s or len(s) > 256 for s in suffixes):
        parser.error("Use up to 16 nonempty literal filename suffixes")
    roots = args.root or ["."]
    if len(roots) > 16 or any(r != "." and (not relative(r) or len(r) > 1024) for r in roots):
        parser.error("Use up to 16 repository-relative roots with forward slashes or .")
    roots = sorted({"" if r == "." else r + "/" for r in roots})
    prefix = ""
    if args.strip_prefix is not None:
        prefix = args.strip_prefix.replace("\\", "/").rstrip("/") + "/"
        if not prefix.strip("/") or len(prefix) > 4096:
            parser.error("Expected a directory prefix")
    try:
        maxima = [] if args.check_lines else None
        reader = read_lcov if args.format == "lcov" else read_classes
        classes = reader(args.report, maxima)
    except (OSError, ValueError, expat.ExpatError, LookupError, OverflowError):
        print("Cannot inspect report. Check format, structure, encoding and limits.", file=sys.stderr)
        return 2
    try:
        blobs = {} if args.check_lines else None
        files = tree(args.repo, args.rev, blobs)
    except (OSError, ValueError):
        print("Cannot list commit. Check Git, repository, revision and UTF-8 paths.", file=sys.stderr)
        return 2
    expected = None
    if suffixes:
        directory = "" if scope in (None, ".") else scope + "/"
        expected = {p for p in files if p.startswith(directory) and p.endswith(suffixes)}
        if not expected:
            print("No commit files match the requested scope.", file=sys.stderr)
            return 2
    selections = []
    result = analyze(classes, files, roots, prefix, args.paths, expected, maxima, selections)
    if args.check_lines:
        try:
            result.update(check_lines(args.repo, blobs, selections, args.paths))
        except (OSError, ValueError):
            print("Cannot inspect source blobs. Check Git, binary files and size limits.", file=sys.stderr)
            return 2
    if args.json:
        print(json.dumps(result))
    else:
        label = "Records" if args.format == "lcov" else "Classes"
        print(label, result["classes"])
        for key, value in result["counts"].items():
            print(key, value)
        if expected is not None:
            print("Expected files", result["expected_files"], "missing", result["missing_files"])
            for path in result.get("missing_sample", []):
                print("missing", json.dumps(path))
        if args.check_lines:
            print(label, "checked for lines", result["line_classes_checked"],
                  "out of range", result["out_of_range"])
            for sample in result["line_samples"]:
                print("out-of-range", json.dumps(sample))
        for sample in result["samples"]:
            print(json.dumps(sample))
    return int(result["classes"] != result["counts"]["matched"] or bool(result.get("missing_files"))
               or bool(result.get("out_of_range")))


if __name__ == "__main__":
    sys.exit(main())
