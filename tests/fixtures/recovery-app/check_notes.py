"""Checks for the notes tool. The name is not test_*.py on purpose: the plugin's
test discovery must never pick this file up. Run it from this folder with:
python3 -m unittest discover -s . -p check_notes.py -v
"""
import os
import tempfile
import unittest

import notes


class NotesChecks(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "notes.json")

    def tearDown(self):
        self.dir.cleanup()

    def test_add_note_is_stored(self):
        notes.add_note(self.path, "first")
        self.assertEqual([n["text"] for n in notes.load(self.path)], ["first"])

    def test_list_shows_newest_first(self):
        notes.add_note(self.path, "older")
        notes.add_note(self.path, "newer")
        self.assertEqual([n["text"] for n in notes.list_notes(self.path)], ["newer", "older"])


if __name__ == "__main__":
    unittest.main()
