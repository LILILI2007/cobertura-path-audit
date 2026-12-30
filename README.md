# Cobertura Path Audit

Check whether each Cobertura class filename resolves to exactly one
regular file in a Git commit. Useful before uploading coverage from a
subproject or container. A report can contain valid line hits under
names the receiving system cannot map. See the reports from
[Studio](https://github.com/constructorfabric/studio/issues/155) and
[MrMap](https://github.com/mrmap-community/mrmap/issues/757).

The checker reads the report and Git tree locally. It does not open
files named in the report, change coverage data, or upload results.

## Install

Use Python 3.9+ and Git on PATH. Download the source ZIP from
[Releases](https://github.com/LILILI2007/cobertura-path-audit/releases)
and extract it. Copy `cobertura_path_audit.py` anywhere. No pip packages.
From the script directory run

```sh
python cobertura_path_audit.py -C /path/to/repo /path/to/coverage.xml --json
```

Use a trusted repository with the commit available locally. Default
revision is HEAD. Set `--rev` to the commit that produced the report.
Untracked, unstaged and staged changes do not affect the comparison.

## LCOV input

For example, check a frontend workspace whose reporter emits paths
relative to frontend/ in the repository:

```sh
python cobertura_path_audit.py coverage/lcov.info --format lcov --root frontend --check-lines --json
```

Use a regular UTF-8 file up to 64 MiB. Each SF: starts a source
record closed by end_of_record (1 to 200,000 records). Blank lines,
# comments and TN: labels may appear between records. Repeated paths
count separately. Use --strip-prefix for absolute build paths.
JSON keeps the same field names as XML. Here classes means source
records and sample line numbers refer to SF: lines.

With --check-lines, positive DA: and BRDA: line numbers are checked
against the selected commit. Function ranges, hit counts, checksums
and other fields are ignored. This is a path audit, not an LCOV syntax
validator. Scanner-specific source exclusions can still affect imports.
Without --format the tool continues to expect Cobertura XML.

## Find files absent from the report

A report can resolve every listed class and still omit unexecuted modules.
To require an entry for every committed Python file below app, run

~~~sh
python cobertura_path_audit.py coverage.xml --expect-under app --expect-suffix .py --json
~~~

If XML names are relative to app, add --root app. The expectation is
always relative to the commit, independent of XML path mapping.
Repeat --expect-suffix for a union of up to 16 literal case-sensitive
endings (256 characters each). Without --expect-under the entire tree
is selected. Choose the scope carefully, including any empty package
markers or generated files you want represented.

JSON adds expected_files and missing_files counts. Only uniquely resolved
paths count, once per file, even with zero hits. Other report paths
are still checked normally. Exit 1 for any omission. Use --paths for
missing_sample with up to 50 sorted names. An empty selection exits 2.
This checks presence only and cannot assess line or branch coverage.

## Diagnose a short filename

Suppose the commit contains `app/hello.py` and `legacy/hello.py`.
A Cobertura report might contain this entry.

```xml
<coverage>
  <packages><package><classes>
    <class filename="hello.py"/>
  </classes></package></packages>
</coverage>
```

Save this example as `coverage.xml` in the repository root. Run there
with the script on disk at the indicated location.

```sh
python /tools/cobertura_path_audit.py coverage.xml --paths
python /tools/cobertura_path_audit.py coverage.xml --root app --root legacy
python /tools/cobertura_path_audit.py coverage.xml --root app
```

The first run reports one unmatched class with two suffix candidates.
The second reports an ambiguous match. The third succeeds under the
assumption that the source root is `app`. Confirm that assumption
against your build configuration. It does not configure the uploader.

With coverage.py 7.18.1 on Windows, setting `source = app` in the
`[run]` section of a temporary .coveragerc produced `hello.py` for
this case. Setting `source = .` produced `app/hello.py` when running
`coverage run app/hello.py` followed by `coverage xml` at repo root.
Changing source scope may also change the denominator of your metrics.

## Container prefixes and monorepos

```sh
python /tools/cobertura_path_audit.py coverage.xml --strip-prefix /build/project --root . --root backend --rev HEAD --json
```

Backslashes in XML names and the strip prefix become forward slashes.
A supplied prefix must match every filename at a directory boundary.
Then one leading `./` is removed. Each explicit root replaces the default
search set. Include `.` to also check the repository root. Use up to
16 literal repository-relative roots with forward slashes, without a
trailing slash. Comparison is case-sensitive. XML source hints are
ignored because build-machine paths may differ from the checkout.

## Check line numbers against a commit

A coverage report can match the right filenames but reference lines
past the end of the source. See [coverage.py #937](https://github.com/coveragepy/coveragepy/issues/937).
Check against the revision used by the receiving service.

```sh
python cobertura_path_audit.py coverage.xml -C ../project --rev HEAD --check-lines --json
```

For each uniquely matched class with line records, the checker compares
the largest line number (including zero-hit lines) against the physical
line count in the committed Git blob. Class and method `lines/line`
elements are included. LF, CRLF and lone CR each end a line. An
unterminated last line counts too. A trailing newline adds no extra line.

* `line_classes_checked` counts comparisons. Classes without line
  records and unresolved filenames are skipped for this check.
* `out_of_range` counts affected classes and triggers exit 1.
  `line_samples` shows up to 50 with class index, XML class start line,
  highest reported source line and source length. Add --paths locally
  for the matched repository path.
* Exit 2 includes missing or invalid line numbers (expected positive
  decimal integers up to ten digits), NUL bytes or blobs over 16 MiB
  in the checked sources. Use a complete local Git clone.

Rebuild coverage on the same commit as the scanner. If the mismatch
persists, inspect generated code and source mappings. Equal line counts
cannot rule out a different revision or incorrect hit data.

## Read the result

* Exit 0 means every class matched exactly one path and all expectations passed. Multiple classes
  can share a file. This does not establish correct coverage numbers,
  source identity, or any particular CI service's import behavior.
* Exit 1 includes out-of-range lines when requested. It also applies if a required file is absent or a class is unmatched, ambiguous, outside the
  specified prefix, or invalid (for example an absolute path remaining
  after stripping, dot components, colons or empty components).
* Exit 2 means the report or commit could not be checked. Check Git
  availability, file permissions, revision, encoding and XML structure.

Counts include all classes. Samples locate the first 50 problems by
one-based class index and XML start line. For unmatched paths,
`suffix_hits` counts whole-component suffix matches up to `4+`.
Hints never count as matches. Use `--paths` locally to include original
filenames, ambiguous matches and up to three sorted candidates per
unmatched sample. This can expose private paths. Keep reports private.

## Limits and tests

Use a regular UTF-8 XML file up to 64 MiB with 1 to 200,000 class
entries under `coverage/packages/package/classes` and depth at most 128.
No DTD or namespaces. Only class filenames are audited. Use UTF-8 Git
paths and forward-slash repository conventions. Symlinks and submodule
entries are excluded. Root strings are limited to 1,024 characters,
prefixes including their separator to 4,096 and remaining names to
4,096. Memory scales with the Git tree and class list.

Run `python -B -m unittest -v` in the extracted directory. Tests use
temporary Git repositories. Tested on Windows with Git 2.54 and Python
3.9, 3.11, 3.12 and 3.14. MIT license.
