# Shell of the demo: a short prompt, nothing from the machine that records.
PS1='\[\e[36m\]❯\[\e[0m\] '
unset PROMPT_COMMAND HISTFILE
cd "$HOME"
clear

# The command that anyone types, on the computer of the demo (computer.py) and
# with a mouse that the tape can move (mouse/run.py).
recoverpy() {
    /opt/mouse/bin/python /demo/mouse/run.py \
        /app/.venv/bin/python /demo/computer.py /tmp/hard-disk.img "$@"
}
sudo() { "$@"; } # already root in the container
