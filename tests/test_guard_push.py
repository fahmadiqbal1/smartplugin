"""Unit tests for the pure parts of hooks/guard-push.py (the repository-level behaviour is covered by
tests/test-guard-repos.sh). These run on every platform, so the Windows-only path handling is checked everywhere."""
import importlib.util
import os
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("guard_push", os.path.join(HERE, "..", "hooks", "guard-push.py"))
gp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gp)


class MsysPaths(unittest.TestCase):
    def test_drive_paths_become_native(self):
        self.assertEqual(gp.msys_to_drive("/c/Users/x/repo"), "C:/Users/x/repo")
        self.assertEqual(gp.msys_to_drive("/d"), "D:/")
        self.assertEqual(gp.msys_to_drive("/d/"), "D:/")

    def test_other_paths_are_left_alone(self):
        for p in ("/tmp/x", "/usr/bin/git", "relative/path", "C:/already/native", "/cc/x"):
            self.assertEqual(gp.msys_to_drive(p), p)


class Tokens(unittest.TestCase):
    def words(self, cmd):
        return [w for sep, w in gp.segments(gp.tokenize(cmd)) if sep is None]

    def test_separators_split_commands(self):
        self.assertEqual(self.words("cd a && git status; git log | tail -1"),
                         [["cd", "a"], ["git", "status"], ["git", "log"], ["tail", "-1"]])

    def test_redirections_are_not_arguments(self):
        self.assertEqual(self.words("git push origin HEAD 2>&1 | tail -3")[0], ["git", "push", "origin", "HEAD"])

    def test_close_paren_with_separator_is_seen(self):
        seps = [sep for sep, _ in gp.segments(gp.tokenize("(cd a; true); git status"))]
        self.assertEqual(seps.count("("), 1)
        self.assertEqual(seps.count(")"), 1)

    def test_heredoc_body_is_not_a_command(self):
        cmd = "git commit -F - <<'EOF'\nmessage with git push in it\nEOF"
        self.assertEqual(gp.strip_heredocs(cmd).strip(), "git commit -F - <<'EOF'")

    def test_output_has_plain_newlines(self):
        # say() must not use print(): on Windows that writes \r\n and breaks the JSON the hook builds
        import inspect
        self.assertIn("sys.stdout.buffer.write", inspect.getsource(gp.say))


if __name__ == "__main__":
    unittest.main()
