import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from xml.sax.saxutils import quoteattr

import cobertura_path_audit as audit


def xml(*names):
    entries = "\n".join("<class filename=" + quoteattr(name) + "/>" for name in names)
    return ("<coverage><packages><package><classes>\n" + entries +
            "</classes></package></packages></coverage>").encode()


class Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.report = self.root / "PRIVATE.xml"
        self.env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        self.env.update(HOME=tmp.name, XDG_CONFIG_HOME=tmp.name)
        self.git("init", "-q", "--template=")
        for path in ("a/tool.py", "b/tool.py", "a/汉 & a.py", "main.py"):
            file = self.repo / path
            file.parent.mkdir(exist_ok=True)
            file.touch()
        self.commit()

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.repo, env=self.env, capture_output=True, check=True)

    def commit(self):
        self.git("add", "-f", ".")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                 "-c", "commit.gpgsign=false", "commit", "-qm", "fixture")

    def run_cli(self, code, data, *flags):
        self.report.write_bytes(data)
        proc = subprocess.run([sys.executable, "-I", audit.__file__, "-C", self.repo,
                               self.report, "--json", *flags], env=self.env, capture_output=True)
        self.assertEqual(code, proc.returncode, proc.stderr)
        self.assertEqual(self.report.read_bytes(), data)
        self.assertNotIn(b"PRIVATE", proc.stdout + proc.stderr)
        if code == 2:
            self.assertFalse(proc.stdout)
        else:
            return json.loads(proc.stdout)

    def test_incomplete_scope(self):
        result = self.run_cli(1, xml("main.py", "main.py"), "--expect-suffix", ".py")
        self.assertEqual((result["expected_files"], result["missing_files"]), (4, 3))
        self.assertNotIn("tool.py", json.dumps(result))
        self.assertNotIn("missing_sample", result)

    def test_scope_independent_of_root(self):
        flags = ("--expect-under", "a", "--expect-suffix", ".py", "--root", "a")
        result = self.run_cli(1, xml("tool.py"), *flags, "--paths")
        self.assertEqual(result["missing_sample"], ["a/汉 & a.py"])
        self.run_cli(0, xml("tool.py", "汉 & a.py"), *flags)

    def test_ambiguous_excluded(self):
        result = self.run_cli(1, xml("tool.py"), "--root", "a", "--root", "b",
                              "--expect-suffix", "tool.py", "--expect-suffix", "main.py")
        self.assertEqual(result["missing_files"], 3)

    def test_no_vacuous_success(self):
        for flags in [("--expect-under", "a"), ("--expect-suffix", ".cs"),
                      ("--expect-suffix", ""), ("--expect-suffix", "a/tool.py"),
                      ("--expect-under", "../a", "--expect-suffix", ".py")]:
            self.run_cli(2, xml("main.py"), *flags)

    def test_normalization_and_repeat(self):
        result = self.run_cli(0, xml("a\\tool.py", "./a/汉 & a.py", "a/tool.py"))
        self.assertEqual(result["counts"]["matched"], 3)

    def test_prefix(self):
        self.run_cli(0, xml(r"C:\runner\a\tool.py"), "--strip-prefix", "C:/runner/")
        result = self.run_cli(1, xml("/app2/a/tool.py"), "--strip-prefix", "/app")
        self.assertEqual(result["counts"]["outside_prefix"], 1)

    def test_ambiguous_roots(self):
        data = xml("tool.py")
        self.run_cli(0, data, "--root", "a", "--root", "a")
        result = self.run_cli(1, data, "--root", "a", "--root", "b", "--paths")
        self.assertEqual(result["counts"]["ambiguous"], 1)
        self.assertEqual(result["samples"][0]["matches"], ["a/tool.py", "b/tool.py"])

    def test_hints(self):
        result = self.run_cli(1, xml("tool.py", "汉 & a.py", "ool.py"), "--paths")
        self.assertEqual([x["suffix_hits"] for x in result["samples"]], [2, 1, 0])
        self.assertEqual(result["samples"][1]["line"], 3)
        self.assertEqual(result["samples"][1]["candidates"], ["a/汉 & a.py"])

    def test_no_disclosure(self):
        result = self.run_cli(1, xml("PRIVATE", "tool.py", "../PRIVATE"))
        self.assertNotIn("tool.py", str(result))
        self.assertNotIn("candidates", str(result))

    def test_invalid(self):
        result = self.run_cli(1, xml("", "  ", "a/../main.py", "/main.py", "C:/main.py", "a//tool.py"))
        self.assertEqual(result["counts"]["invalid"], 6)

    def test_revision(self):
        data = xml("other.py")
        (self.repo / "other.py").touch()
        self.run_cli(1, data)
        self.commit()
        self.run_cli(0, data)
        self.run_cli(1, data, "--rev", "HEAD^")
        (self.repo / "other.py").unlink()
        self.run_cli(0, data)

    def test_errors(self):
        self.run_cli(2, xml("main.py"), "--rev", "unknown")
        self.run_cli(2, xml("main.py"), "--root", "../a")
        self.run_cli(2, xml("main.py"), "--strip-prefix", "/")

    def test_bad_xml(self):
        for data in (b"<PRIVATE", b"<coverage/>", b"<coverage><class/></coverage>",
                     b"<!DOCTYPE coverage>" + xml("main.py"),
                     xml("main.py").replace(b"<coverage>", b'<coverage xmlns="PRIVATE">'),
                     xml("main.py").replace(b"main", b"\xff"), xml("main.py") + b"\0"):
            self.run_cli(2, data)

    def test_bounds(self):
        result = self.run_cli(1, xml(*["missing"] * 51))
        self.assertEqual(result["counts"]["unmatched"], 51)
        self.assertEqual(len(result["samples"]), 50)
        result = audit.analyze([(1, "item")], {str(i) + "/item" for i in range(8)}, [""], "", True)
        self.assertEqual(result["samples"][0]["suffix_hits"], "4+")
        self.assertEqual(len(result["samples"][0]["candidates"]), 3)


if __name__ == "__main__":
    unittest.main()
