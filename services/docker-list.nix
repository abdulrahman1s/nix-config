# A read-only list of Docker containers for Noctalia's Containers plugin.
#
# Access to Docker's socket is root access, so the desktop user is not in the
# docker group. This publishes only what the panel shows. Commands and labels
# are left out because they can contain secrets.
# Read by config/noctalia/containers-readonly.
{ config, pkgs, username, ... }:

{
  systemd.services.docker-list = {
    description = "Publish a read-only list of Docker containers";
    # Follows Docker: bindsTo keeps a stopped Docker from being started again
    # through its socket, and stopping removes the list with its directory.
    # multi-user.target starts it on activation, when Docker already runs.
    wantedBy = [ "docker.service" "multi-user.target" ];
    bindsTo = [ "docker.service" ];
    after = [ "docker.service" ];
    path = [ config.virtualisation.docker.package pkgs.coreutils ];
    environment.DOCKER_CONFIG = "/var/empty";
    script = ''
      list=$RUNTIME_DIRECTORY/containers.jsonl
      format='{"ID":{{json .ID}},"Names":{{json .Names}},"Image":{{json .Image}},"State":{{json .State}},"Status":{{json .Status}},"Ports":{{json .Ports}}}'
      while true; do
        if timeout 10 docker ps --all --format "$format" > "$list.new"; then
          mv -f "$list.new" "$list"
        else
          # No list is better than an outdated one.
          rm -f "$list" "$list.new"
        fi
        sleep 5
      done
    '';
    serviceConfig = {
      Restart = "on-failure";
      RestartSec = 5;
      # Readable by the desktop user, not by separate-user apps such as Brave.
      Group = config.users.users.${username}.group;
      RuntimeDirectory = "docker-list";
      RuntimeDirectoryMode = "0750";
      UMask = "0027";
      # Root owns the socket, so no capability is needed to open it.
      CapabilityBoundingSet = "";
      NoNewPrivileges = true;
      PrivateNetwork = true;
      PrivateTmp = true;
      ProtectHome = true;
      ProtectSystem = "strict";
      RestrictAddressFamilies = [ "AF_UNIX" ];
    };
  };
}
