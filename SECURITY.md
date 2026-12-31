# Security

RecoverPy reads disks, often as an administrator, and shows data nobody vouches for. These
are security problems:

- anything written to the source;
- recovered data that reaches the terminal as a command, or a log, or an error;
- a save that goes elsewhere than the chosen folder, or replaces a file;
- code run with the rights of RecoverPy.

Please report them privately, by e-mail to pablolec@pm.me, rather than in an issue. The last
published version is the one that gets fixes.
