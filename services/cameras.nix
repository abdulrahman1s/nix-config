{ pkgs, username, ... }:

# https://camera.test: the page for the two Tapo cameras (~/projects/my-camera).
#
# Nothing runs until somebody opens it. systemd holds the port, starts the container for the first request, and the
# server in it leaves after five minutes without one. The graphics card stays out of the container: the detector and
# the search model run here, one process for each connection from the container, and end with that connection.
#
# The image is built by image/build in the project, not by Nix. Podman's own storage is in the home that is rolled
# back at boot, so the image is loaded again from the file beside the project when it is missing.
let
  project = "%h/projects/my-camera";
  podman = "${pkgs.podman}/bin/podman";

  onlyUser = { ConditionUser = username; };

  socket = name: {
    description = "Cameras: ${name}";
    wantedBy = [ "sockets.target" ];
    unitConfig = onlyUser;
    socketConfig = {
      ListenStream = "%t/cameras/${name}.sock";
      Accept = true;
      SocketMode = "0600";
      DirectoryMode = "0700";
    };
  };

  # Talks over the connection as if it were stdin and stdout.
  helper = name: command: extra: {
    description = "Cameras: ${name}";
    unitConfig = { CollectMode = "inactive-or-failed"; };
    serviceConfig = {
      ExecStart = command;
      StandardInput = "socket";
      StandardOutput = "socket";
      StandardError = "journal";
      NoNewPrivileges = true;
    } // extra;
  };

  onGraphicsCard = {
    Nice = 10;
    Environment = [
      "LD_LIBRARY_PATH=/run/opengl-driver/lib:/run/current-system/sw/share/nix-ld/lib"
      "DISABLE_MANGOHUD=1"
      "MANGOHUD=0"
      "XDG_CACHE_HOME=%C/cameras"
      "__GL_SHADER_DISK_CACHE_PATH=%C/cameras"
    ];
    CacheDirectory = "cameras";
    # They look at pictures from the cameras, so nothing they do may leave this computer.
    PrivateNetwork = true;
    RestrictAddressFamilies = "AF_UNIX";
    ProtectSystem = "strict";
    ProtectHome = "read-only";
    PrivateTmp = true;
    LockPersonality = true;
    RestrictRealtime = true;
  };

  python = "${project}/.venv-detector/bin/python -I ${project}";
in
{
  systemd.user.sockets = {
    cameras = {
      description = "Cameras: the page";
      wantedBy = [ "sockets.target" ];
      unitConfig = onlyUser;
      socketConfig.ListenStream = "127.0.0.1:8080";
    };
    cameras-detector = socket "detector"; # live pictures
    cameras-scan = socket "scan"; # recordings
    cameras-searcher = socket "searcher"; # words
    cameras-alert = socket "alert"; # pop-ups
  };

  systemd.user.services = {
    cameras = {
      description = "Cameras: the page";
      # They stop and start together: a rebuild that changes the socket couldn't start it again beside a running page,
      # and a page started without the socket couldn't be reached.
      requires = [ "cameras.socket" ];
      partOf = [ "cameras.socket" ];
      unitConfig = onlyUser;
      serviceConfig = {
        Type = "notify";
        NotifyAccess = "all";
        Delegate = true;
        KillMode = "mixed";
        # Podman needs the setuid newuidmap for its user namespace.
        Environment = "PATH=/run/wrappers/bin:${pkgs.coreutils}/bin";
        ExecStartPre = pkgs.writeShellScript "cameras-prepare" ''
          cd "$HOME/projects/my-camera" || exit
          mkdir -p things web/.cache
          [ -e web/.alerts.json ] || touch web/.alerts.json
          ${podman} image exists localhost/cameras || ${podman} load -q -i image/cameras.tar
        '';
        ExecStart = pkgs.lib.concatStringsSep " " [
          "${podman} run --detach --rm --replace --name=cameras --pull=never"
          "--sdnotify=conmon --cgroups=split --log-driver=passthrough"
          "--network=pasta --read-only --cap-drop=all --security-opt=no-new-privileges --pids-limit=256"
          "--volume=/etc/localtime:/etc/localtime:ro"
          "--volume=${project}/credentials.env:/app/credentials.env:ro"
          "--volume=${project}/things:/app/things"
          "--volume=${project}/web/.cache:/app/web/.cache"
          "--volume=${project}/web/.alerts.json:/app/web/.alerts.json"
          "--volume=%t/cameras:/run/cameras"
          "localhost/cameras --name=camera.test --idle=5"
        ];
        ExecStop = "${podman} stop --ignore --time=10 cameras";
      };
    };

    "cameras-detector@" = helper "detector" "${python}/detector.py" onGraphicsCard;
    "cameras-scan@" = helper "scan" "${python}/detector.py --all" onGraphicsCard;
    "cameras-searcher@" = helper "searcher" "${python}/searcher.py ${project}/things/things.db" (onGraphicsCard // {
      ReadWritePaths = [ "${project}/things" "%t" ];
    });
    "cameras-alert@" = helper "alert" "${pkgs.python3}/bin/python3 ${project}/events.py show" {
      Environment = "PATH=${pkgs.libnotify}/bin PYTHONDONTWRITEBYTECODE=1";
    };
  };
}
