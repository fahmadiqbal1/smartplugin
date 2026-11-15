"""Unit tests for the pure parts of hooks/guard-push.py (the repository-level behaviour is covered by
tests/test-guard-repos.sh). These run on every platform, so the Windows-only path handling is checked everywhere."""
import importlib.util
import inspect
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
        return [w for kind, w, _ in gp.segments(gp.tokenize(cmd)) if kind is None]

    def test_separators_split_commands(self):
        self.assertEqual(self.words("cd a && git status; git log | tail -1"),
                         [["cd", "a"], ["git", "status"], ["git", "log"], ["tail", "-1"]])

    def test_the_operator_that_ended_a_command_is_reported(self):
        self.assertEqual([t for _, _, t in gp.segments(gp.tokenize("a | b; c && d &"))], ["|", ";", "&&", "&"])

    def test_redirections_are_not_arguments(self):
        self.assertEqual(self.words("git push origin HEAD 2>&1 | tail -3")[0], ["git", "push", "origin", "HEAD"])

    def test_close_paren_with_separator_is_seen(self):
        kinds = [k for k, _, _ in gp.segments(gp.tokenize("(cd a; true); git status"))]
        self.assertEqual(kinds.count("("), 1)
        self.assertEqual(kinds.count(")"), 1)

    def test_output_has_plain_newlines(self):
        # say() must not use print(): on Windows that writes \r\n and breaks the JSON the hook builds
        self.assertIn("sys.stdout.buffer.write", inspect.getsource(gp.say))


class Comments(unittest.TestCase):
    def test_a_comment_is_removed_so_it_cannot_hide_or_fake_an_option(self):
        self.assertEqual(gp.strip_comments("git push origin HEAD # --dry-run").strip(), "git push origin HEAD")

    def test_a_hash_inside_quotes_or_a_word_is_not_a_comment(self):
        for s in ("echo 'a # b'", 'echo "a # b"', "echo a#b", "echo $#", "git push origin 'x#y'"):
            self.assertEqual(gp.strip_comments(s), s)

    def test_the_line_after_a_comment_survives(self):
        self.assertEqual(gp.strip_comments("# note\ngit status"), "\ngit status")


class Substitutions(unittest.TestCase):
    def test_found_in_double_quotes_and_backticks_but_not_single_quotes(self):
        self.assertEqual(gp.command_substitutions('echo "$(git status)"'), ["git status"])
        self.assertEqual(gp.command_substitutions("echo `git status`"), ["git status"])
        self.assertEqual(gp.command_substitutions("echo '$(git status)'"), [])

    def test_nested_parentheses_are_balanced(self):
        self.assertEqual(gp.command_substitutions("echo $(a $(b) c)"), ["a $(b) c"])

    def test_unquoted_heredoc_bodies_run_substitutions_but_quoted_ones_do_not(self):
        text, extras = gp.strip_heredocs("cat <<EOF\nhello $(git status)\nEOF")
        self.assertEqual((text.strip(), extras), ("cat <<EOF", ["git status"]))
        text, extras = gp.strip_heredocs("cat <<'EOF'\nhello $(git status)\nEOF")
        self.assertEqual((text.strip(), extras), ("cat <<'EOF'", []))

    def test_an_apostrophe_in_an_unquoted_heredoc_body_does_not_hide_a_substitution(self):
        _, extras = gp.strip_heredocs("cat <<EOF\ndon't forget $(git status)\nEOF")
        self.assertEqual(extras, ["git status"])


if __name__ == "__main__":
    unittest.main()
