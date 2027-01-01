# What app.json cannot say; Nixbox joins the two.
{ ... }:

{
  icon = ./icon.svg;
  wmClass = "ai.storyteller.photocraft";
  # Vicinae launches from $HOME; dir mode would try to bind the whole home.
  pathBinding = "file";
  disableMangoHud = true;
  # Native Wayland file drops are unsupported by PhotoCraft; use XWayland.
  # PhotoCraft uses the file chooser and document portal for paths outside
  # its folders.
  extraPerms.bubblewrap.env = {
    GDK_BACKEND = "x11";
    QT_QPA_PLATFORM = "xcb";
  };
}
