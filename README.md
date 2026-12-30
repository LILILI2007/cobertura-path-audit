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

## Read the result

* Exit 0 means every class matched exactly one path. Multiple classes
  can share a file. This does not establish correct coverage numbers,
  source identity, or any particular CI service's import behavior.
* Exit 1 means at least one class is unmatched, ambiguous, outside the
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
