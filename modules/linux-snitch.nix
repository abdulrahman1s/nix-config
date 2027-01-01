# Shows which programs connect to the internet, and can ask before they do. The program and
# its module are in https://github.com/abdulrahman1s/linux-snitch (checkout
# ~/projects/linux-snitch). The widget in the bar is in config/noctalia/config.toml.
#
# It starts with "silent allow": everything is recorded and nothing is blocked. That is
# changed in the window. Its encrypted DNS stays off, as dnsproxy does that here
# (system/dns.nix).
{ isMac, lib, username, ... }:

{
  services.linux-snitch = {
    enable = true;
    users = [ username ];
    transparent = true; # like the panels of the bar
  };
} // lib.optionalAttrs (!isMac) { # the Mac keeps its files anyway
  environment.persistence."/persist" = {
    # Rules and history.
    directories = [
      { directory = "/var/lib/linux-snitch"; user = "root"; group = "root"; mode = "0700"; }
    ];
    # The server of "Ask AI about it". Its key is in the keyring.
    users.${username}.directories = [ ".config/linux-snitch" ];
  };
}
