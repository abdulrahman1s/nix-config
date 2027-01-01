# What app.json cannot say; Nixbox joins the two.
{ ... }:

{
  wmClass = "Anydesk";
  # Xwayland permits outgoing sessions; AnyDesk cannot share a niri desktop.
  extraPerms.bubblewrap.env = {
    # The niri session sets Wayland toolkit defaults; AnyDesk needs Xwayland.
    GDK_BACKEND = "x11";
    QT_QPA_PLATFORM = "xcb";
  };
}
