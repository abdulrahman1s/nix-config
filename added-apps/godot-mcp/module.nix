{ config, pkgs, username, ... }:

let
  # A native MCP server; the Godot it starts is the sandboxed one.
  godotMcp = pkgs.addedApps.godot-mcp.override { godot = config.system.build.addedApps.godot.installed; };
in
{
  # A stable path for agents' MCP registrations across package updates.
  hjem.users.${username}.files.".local/bin/godot-mcp".source = "${godotMcp}/bin/godot-mcp";
}
