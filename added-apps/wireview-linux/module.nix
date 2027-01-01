{ pkgs, ... }:

{
  services.udev.packages = [ pkgs.addedApps.wireview-linux ];
}
