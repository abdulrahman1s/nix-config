# What app.json cannot say; Nixbox joins the two.
{ ... }:

{
  wmClass = "ai.storyteller.wordcraft";
  pathBinding = "file";
  disableMangoHud = true;
  # `x11` in app.json: winit supports file drag-and-drop on X11 only.
}
