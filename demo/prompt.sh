# Shell of the demo: a short prompt, nothing from the machine that records.
PS1='\[\e[90m\]\w\[\e[0m\] \[\e[36m\]❯\[\e[0m\] '
unset PROMPT_COMMAND HISTFILE
cd /data/shop
clear

# The project is on the hard disk of the demo, which is not mounted: a file
# deleted from the folder is deleted from the filesystem of this disk as well.
rm() {
    command rm "$1" && debugfs -w -R "rm /shop/$1" /tmp/hard-disk.img >/dev/null 2>&1
}

# The command that anyone types, on the computer of the demo (computer.py) and
# with a mouse that the tape can move (mouse/run.py).
recoverpy() {
    /opt/mouse/bin/python /demo/mouse/run.py \
        /app/.venv/bin/python /demo/computer.py /tmp/hard-disk.img "$@"
}
