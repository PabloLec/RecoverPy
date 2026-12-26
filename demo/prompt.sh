# Shell of the demo: a short prompt, nothing from the machine that records.
PS1='\[\e[36m\]❯\[\e[0m\] '
unset PROMPT_COMMAND HISTFILE
cd "$HOME"
clear

# The same command as anyone types, with a mouse that the tape can move.
recoverpy() { /opt/mouse/bin/python /demo/mouse/run.py /app/.venv/bin/recoverpy "$@"; }
