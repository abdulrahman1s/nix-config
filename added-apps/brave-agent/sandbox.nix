# For agents (chrome-devtools MCP): remote debugging is on, so it runs as the
# desktop user with a profile of its own, without the user's logins.
{ pkgs, presets, ... }:

import ../brave-origin/brave.nix { inherit pkgs presets; } {
  name = "brave-agent";
  configDir = "BraveSoftware/Brave-Agent";
  integrations = false;
  extraBraveArgs = [
    "--remote-debugging-port=0" # a free port, written to DevToolsActivePort
    "--password-store=basic" # no access to the login keyring
  ];
}
