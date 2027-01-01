{ pkgs, username, ... }:
let
  steamUpdates = pkgs.addedApps.steam-updates;
in
{
  # `steam-updates` opens a list of installed games to allow or deny updates.
  # Its deny list and each game's real install state are kept in
  # ~/.local/state/steam-updates (persisted in system/impermanence.nix).
  users.users.${username}.packages = [ steamUpdates ];

  # Steam caches newer builds while it runs. When it closes, rewrite denied games'
  # manifests to the newest build so they still look current at the next start,
  # and warn when Steam finds an update for a denied game mid-session.
  systemd.user.services.steam-updates-watch = {
    description = "Keep Steam games with denied updates looking up to date";
    after = [ "graphical-session.target" ];
    partOf = [ "graphical-session.target" ];
    wantedBy = [ "graphical-session.target" ];
    serviceConfig = {
      ExecStart = "${steamUpdates}/bin/steam-updates watch";
      Restart = "on-failure";
      RestartSec = 10;
    };
  };
}
