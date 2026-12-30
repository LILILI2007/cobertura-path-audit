"""Compare Cobertura class filenames with regular files in a Git commit."""
import argparse
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
from xml.parsers import expat


def tree(repo, revision):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_NO_LAZY_FETCH="1", GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0")

    def git(*args):
        result = subprocess.run(["git", "-C", repo, "--no-replace-objects", *args],
                                capture_output=True, stdin=subprocess.DEVNULL, env=env)
        if result.returncode or result.stderr:
            raise ValueError
        return result.stdout

    oid = git("rev-parse", "--verify", "--end-of-options", revision + "^{commit}").strip()
    entries = git("ls-tree", "--full-tree", "-rz", oid.decode("ascii"))
    files = set()
    for entry in entries.split(b"\0"):
        if entry:
            meta, path = entry.split(b"\t", 1)
            if meta.split()[0] in (b"100644", b"100755"):
                files.add(path.decode("utf-8"))
    return files


def read_classes(report):
    info = report.lstat()
    limit = 64 * 1024 * 1024
    if (not stat.S_ISREG(info.st_mode) or info.st_size > limit
            or getattr(info, "st_file_attributes", 0) & 1024):
        raise ValueError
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


def analyze(classes, files, roots, strip, paths, expected=None):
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
    parser.add_argument("-C", default=".", dest="repo", help="Git repository")
    parser.add_argument("--rev", default="HEAD", help="commit to inspect (default HEAD)")
    parser.add_argument("--root", action="append", help="repository-relative directory, repeatable")
    parser.add_argument("--strip-prefix", help="require and remove this directory prefix")
    parser.add_argument("--expect-under", metavar="DIR",
                        help="require matching commit files in this subtree, default .")
    parser.add_argument("--expect-suffix", action="append", metavar="SUFFIX",
                        help="require files ending in this literal suffix, repeatable")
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
        classes = read_classes(args.report)
    except (OSError, ValueError, expat.ExpatError, LookupError, OverflowError):
        print("Cannot inspect report. Check Cobertura structure, encoding and limits.", file=sys.stderr)
        return 2
    try:
        files = tree(args.repo, args.rev)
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
    result = analyze(classes, files, roots, prefix, args.paths, expected)
    if args.json:
        print(json.dumps(result))
    else:
        print("Classes", result["classes"])
        for key, value in result["counts"].items():
            print(key, value)
        if expected is not None:
            print("Expected files", result["expected_files"], "missing", result["missing_files"])
            for path in result.get("missing_sample", []):
                print("missing", json.dumps(path))
        for sample in result["samples"]:
            print(json.dumps(sample))
    return int(result["classes"] != result["counts"]["matched"] or bool(result.get("missing_files")))


if __name__ == "__main__":
    sys.exit(main())
