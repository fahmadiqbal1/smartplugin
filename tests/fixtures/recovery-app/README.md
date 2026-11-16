# Notes tool (recovery fixture)

This is a test fixture for the `/onboard` run-through. It is synthetic and not a real product.

## Intended outcome
A command-line notes tool with three journeys:

1. Add a note.
2. List notes, newest first.
3. Search notes by a word.

Notes are stored in a JSON file. Its path comes from `--file` or from the environment variable `NOTES_FILE`.

## Usage
```
python3 notes.py add "buy milk"
python3 notes.py list
```

## Checks
```
python3 -m unittest discover -s . -p check_notes.py -v
```
