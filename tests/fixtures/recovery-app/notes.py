"""A tiny notes tool. Notes live in a JSON file: --file, else $NOTES_FILE."""
import argparse
import json
import os
import sys
import time


def store_path(arg):
    path = arg or os.environ.get("NOTES_FILE")
    if not path:
        sys.exit("give --file or set NOTES_FILE")
    return path


def load(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save(path, notes):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(notes, f, indent=2)


def add_note(path, text):
    notes = load(path)
    notes.append({"id": len(notes) + 1, "text": text, "created": time.time()})
    save(path, notes)
    return notes[-1]


def list_notes(path):
    return load(path)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="notes")
    parser.add_argument("--file", help="path of the notes file")
    sub = parser.add_subparsers(dest="command", required=True)
    add = sub.add_parser("add", help="add a note")
    add.add_argument("text")
    sub.add_parser("list", help="list notes")
    args = parser.parse_args(argv)
    path = store_path(args.file)
    if args.command == "add":
        note = add_note(path, args.text)
        print("added %d" % note["id"])
    elif args.command == "list":
        for note in list_notes(path):
            print("%d  %s" % (note["id"], note["text"]))


if __name__ == "__main__":
    main()
