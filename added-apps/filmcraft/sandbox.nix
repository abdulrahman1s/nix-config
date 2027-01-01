# What app.json cannot say; Nixbox joins the two.
{ ... }:

{
  icon = ./icon.svg;
  wmClass = "ai.storyteller.filmcraft";
  # Vicinae launches from $HOME; dir mode would try to bind the whole home.
  pathBinding = "file";
  disableMangoHud = true;
}
