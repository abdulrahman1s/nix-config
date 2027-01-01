#include <X11/Xlib.h>
#include <X11/extensions/XShm.h>

/* The host X server cannot attach SysV segments in the sandbox's IPC namespace.
 * Report XShm as unavailable so Cairo uses its ordinary X11 rendering path. */
Bool XShmQueryExtension(Display *display)
{
    (void) display;
    return False;
}

Bool XShmQueryVersion(Display *display, int *major, int *minor, Bool *pixmaps)
{
    (void) display;
    (void) major;
    (void) minor;
    (void) pixmaps;
    return False;
}
