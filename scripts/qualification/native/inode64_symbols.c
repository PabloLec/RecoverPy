/* Which libSystem symbols does the SDK bind for statfs calls on this arch?
   RecoverPy binds `fstatfs$INODE64` / `getfsstat$INODE64` on x86_64 and the
   plain names on arm64 (darwin/iokit.py); `nm -u` on this object proves it. */
#include <sys/mount.h>
int probe(int fd, struct statfs *a, struct statfs *b, int n) {
    return fstatfs(fd, a) + getfsstat(b, n, MNT_NOWAIT);
}
