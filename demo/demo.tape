# The demo of the README. Run it with demo/record.sh.
#
# Each step waits for the screen that it expects: if the interface changes, the
# recording fails instead of showing something wrong. The Sleep lines leave time
# to read. What is typed between « and » is a click on this text (demo/mouse).

Output "/tmp/demo.gif"

Set Shell bash
Set FontFamily "JetBrains Mono"
Set FontSize 20
Set Columns 104
Set Rows 34
Set Padding 16
Set Margin 24
Set MarginFill "#2C2622"
Set BorderRadius 10
Set WindowBar Colorful
Set Framerate 20
Set TypingSpeed 55ms
Set CursorBlink false
# The colours of the "recoverpy" theme (recoverpy/ui/theme.py).
Set Theme { "name": "recoverpy", "background": "#151210", "foreground": "#F3ECE6", "cursor": "#F79A5E", "selection": "#524840", "black": "#2C2622", "red": "#F2706A", "green": "#F79A5E", "yellow": "#E9CF74", "blue": "#ADA097", "magenta": "#F79A5E", "cyan": "#F79A5E", "white": "#F3ECE6", "brightBlack": "#85786F", "brightRed": "#F2706A", "brightGreen": "#F79A5E", "brightYellow": "#E9CF74", "brightBlue": "#ADA097", "brightMagenta": "#F79A5E", "brightCyan": "#F79A5E", "brightWhite": "#FFFFFF" }

Hide
Type "source /demo/prompt.sh" Enter
Wait+Line /❯/
Show

# 1. The file is gone.
Type@30ms "# I deleted wedding-speech.txt from my hard disk..." Enter
Sleep 700ms
Type "sudo recoverpy" Sleep 500ms Enter

# 2. Search a few words that it contained, on this disk.
Wait+Screen /sdb1/
Sleep 600ms
Type "the night we met"
Sleep 300ms
Type@1ms "«sda1»"
Sleep 900ms
Type@1ms "«Search  »"
Wait+Screen@30s /remember/
Sleep 2s

# 3. Look at the result that is the speech, not its draft. No need to wait for
# the end of the search: it goes on.
Type@1ms "«remember»"
Wait+Screen /WEDDING SPEECH/
Sleep 1500ms

# 4. Keep it: this block and the next one.
Type@1ms "«Select  »"
Wait+Screen /1 selected/
Sleep 500ms
Type@1ms "«Next  »"
Wait+Screen /raise your glasses/
Sleep 900ms
Type@1ms "«Select  »"
Wait+Screen /2 selected/
Sleep 500ms

# 5. Save the exact bytes in another folder.
Type@1ms "«Save  »"
Wait+Screen /2 blocks/
Sleep 500ms
Type@1ms "«Browse  »"
Wait+Screen /Use this folder/
Wait+Screen /▸ recovered/
Sleep 500ms
Type@1ms "«recovered»"
Wait+Screen /sam\/recovered/
Sleep 400ms
Type@1ms "«Use this folder»"
Wait+Screen /Exact bytes/
Sleep 400ms
Type@1ms "«Exact bytes»"
Sleep 1200ms
Type@1ms "«Save  »"
Wait+Screen /Saved/
Sleep 1200ms
Type@1ms "«OK»"
Sleep 900ms
Ctrl+Q
Wait+Line /❯/

# 6. The speech is back.
Type "cat recovered/*" Sleep 400ms Enter
Wait+Screen /umbrella still to come/
Sleep 4s
