# The demo of the README. Run it with demo/record.sh.
#
# Each step waits for the screen that it expects: if the interface changes, the
# recording fails instead of showing something wrong. The Sleep lines leave time
# to read.

Output "/tmp/demo.gif"

Set Shell bash
Set FontFamily "JetBrains Mono"
Set FontSize 20
Set Columns 104
Set Rows 30
Set Padding 16
Set Margin 24
Set MarginFill "#1A2440"
Set BorderRadius 10
Set WindowBar Colorful
Set Framerate 20
Set TypingSpeed 55ms
Set CursorBlink false
# The colours of the "recoverpy" theme (recoverpy/ui/theme.py).
Set Theme { "name": "recoverpy", "background": "#0B1020", "foreground": "#E2E8F0", "cursor": "#22D3EE", "selection": "#1A2440", "black": "#1A2440", "red": "#F87171", "green": "#34D399", "yellow": "#FBBF24", "blue": "#818CF8", "magenta": "#F472B6", "cyan": "#22D3EE", "white": "#E2E8F0", "brightBlack": "#64748B", "brightRed": "#F87171", "brightGreen": "#34D399", "brightYellow": "#FBBF24", "brightBlue": "#A78BFA", "brightMagenta": "#F472B6", "brightCyan": "#22D3EE", "brightWhite": "#F8FAFC" }

Hide
Type "source /demo/prompt.sh" Enter
Wait+Line /❯/
Show

# 1. The file is gone.
Type@30ms "# wedding-speech.txt was deleted from this USB stick..." Enter
Sleep 700ms
Type "recoverpy --source usb-stick.img" Sleep 500ms Enter

# 2. Search a few words that it contained.
Wait+Screen /usb-stick.img/
Wait+Screen /Start search/
Sleep 1200ms
Type "the night we met"
Sleep 800ms
Ctrl+S
Wait+Screen@30s /Completed/
Sleep 1500ms

# 3. Look at the result that is the speech, not its draft.
Down
Sleep 900ms
Type "o"
Wait+Screen /Block content/
Sleep 1500ms

# 4. Keep it: this block and the next ones.
Type "a"
Wait+Screen /1 block selected/
Sleep 700ms
Right
Sleep 700ms
Type "a"
Wait+Screen /2 blocks selected/
Sleep 900ms

# 5. Save the exact bytes in another folder.
Type "s"
Wait+Screen /Save recovered data/
Sleep 900ms
Type "e"
Wait+Screen /Choose destination folder/
Wait+Screen /recovered/
Sleep 600ms
Down
Sleep 400ms
Enter
Wait+Screen /Selected folder: .*recovered/
Sleep 700ms
Tab 2
Enter
Wait+Screen /blocks selected/
Sleep 500ms
Shift+Tab
Shift+Tab
Down
Sleep 300ms
Space
Wait+Screen /Binary: the exact/
Sleep 700ms
Type "s"
Wait+Screen /Saved/
Sleep 1500ms
Enter
Sleep 300ms
Ctrl+Q
Wait+Line /❯/

# 6. The speech is back.
Type "cat recovered/*" Sleep 400ms Enter
Wait+Screen /umbrella still to come/
Sleep 4s
