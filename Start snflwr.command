#!/bin/bash
# Opens the window with the start button on a Mac, or starts snflwr.ai in the terminal
# when this Python has no windows (tkinter).

cd "$(dirname "$0")" || exit 1

if [ -x venv/bin/python3 ] && venv/bin/python3 -c "import tkinter" 2>/dev/null; then
    venv/bin/python3 launcher/app.py &
    disown
    exit 0
fi

exec bash start_snflwr.sh
