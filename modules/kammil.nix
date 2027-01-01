# AI autocomplete at the caret in every app; the model runs on this machine.
# Settings and the model download are in its window (`kammil-app`).
#
# Native exception: it is the session's input method. That needs the
# compositor's own socket for virtual input and its popup, and niri's IPC for the
# focused app, all of which the sandbox withholds.
{
  services.kammil.enable = true;
}
