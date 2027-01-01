# What app.json cannot say; Nixbox joins the two.
{ ... }:

{
  configDir = "OrcaSlicer"; # not kept across reboots
  pathBinding = "dir";
}
