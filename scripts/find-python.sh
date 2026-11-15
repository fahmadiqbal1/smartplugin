#!/usr/bin/env bash
# find-python.sh - source this file, then call `find_python`.
#   . "$here/find-python.sh"; find_python || { echo "$PYTHON_MISSING_MSG" >&2; exit 69; }
#   "${PYTHON[@]}" script.py
# Sets the array PYTHON to a working Python 3.9 or newer: python3, then python, then the Windows launcher "py -3".
# A candidate that is missing, is Python 2, or is the Microsoft Store stub fails the version check and is skipped.
# No shell aliases are involved: `command -v` in a script only sees real programs.
PYTHON_MISSING_MSG="Python 3.9 or newer is required, but none was found (looked for python3, python and py -3). Install it and try again."

find_python() {
  PYTHON=()
  local cand
  for cand in "python3" "python" "py -3"; do
    # shellcheck disable=SC2086  # word splitting is intended: "py -3" is a command plus an argument
    set -- $cand
    command -v "$1" >/dev/null 2>&1 || continue
    if "$@" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' >/dev/null 2>&1; then
      PYTHON=("$@")
      return 0
    fi
  done
  return 1
}
