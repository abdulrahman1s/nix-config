{ pkgs, username, ... }:

# Local multimodal semantic file search. Vicinae is the only interface (the
# "semantic-search" extension in modules/vicinae.nix); this module runs what is
# behind it: a user service holding the index, which starts llama.cpp with
# Google's EmbeddingGemma 2 when it needs vectors and stops it when idle.
# Nothing leaves the machine: the service has no network at all.
let
  # Searched as documents, PDFs, pictures, recordings and videos.
  documentFolders = [ "Documents" "Pictures" "Downloads" "Books" "Inbox" ];
  # Searched as source code, with "code:" in front of the query.
  codeFolders = [ "projects" ];

  weights = pkgs.addedApps.embeddinggemma-2;
  semsearch = pkgs.addedApps.semsearch;
  semsearchOpen = pkgs.addedApps.semsearch-open;
  # The Vulkan build comes from the binary cache and runs on any GPU; the
  # query encoder uses the same binary on the CPU.
  llama = pkgs.llama-cpp-vulkan;

  settings = pkgs.writeText "semsearch-config.json" (builtins.toJSON {
    model = "${weights.model}";
    mmproj = "${weights.mmproj}";
    model_id = weights.id;
    llama_server = "${llama}/bin/llama-server";
    roots = map (folder: "~/${folder}") documentFolders;
    code_roots = map (folder: "~/${folder}") codeFolders;
    device = "gpu"; # for indexing; "cpu" works without a GPU, far slower for pictures, sound and video
    index_workers = 4;
    cpu_threads = 4;
    query_idle_seconds = 300; # then the query encoder exits and the vectors leave memory
  });
in
{
  users.users.${username}.packages = [ semsearch semsearchOpen ];

  # For `semsearch selftest` and for reading the settings by hand; the service
  # itself is started with the store path.
  environment.etc."semsearch/config.json".source = settings;

  systemd.user.services.semsearch = {
    description = "Semantic file search (index and query service)";
    wantedBy = [ "default.target" ];
    unitConfig = {
      ConditionUser = username;
      # Home is rolled back at boot: without its persisted mount the index
      # would be rebuilt after every restart. Fail loudly instead.
      AssertPathIsMountPoint = "%h/.local/state/semsearch";
    };
    serviceConfig = {
      ExecStart = "${semsearch}/bin/semsearch daemon --config ${settings}";
      Restart = "on-failure";
      RestartSec = 5;

      # The socket the extension talks to: $XDG_RUNTIME_DIR/semsearch/daemon.sock
      RuntimeDirectory = "semsearch";
      RuntimeDirectoryMode = "0700";
      # ~/.local/state/semsearch: the index (persisted, system/impermanence.nix)
      StateDirectory = "semsearch";
      StateDirectoryMode = "0700";
      # ~/.cache/semsearch: preview pictures (disposable)
      CacheDirectory = "semsearch";
      CacheDirectoryMode = "0700";
      Environment = [
        # Compiled Vulkan shaders live with the index: without them the first
        # indexing pass after every boot spends most of a minute compiling.
        "__GL_SHADER_DISK_CACHE_PATH=%S/semsearch/shader-cache"
        "XDG_CACHE_HOME=%C/semsearch"
      ];
      UMask = "0077";

      # The service sees the chosen folders read-only, its own three
      # directories, and nothing else of the home: no dotfiles, no keys, no
      # session sockets. Other disks and the persistent volume are hidden too.
      ProtectHome = "tmpfs";
      BindReadOnlyPaths = map (folder: "-%h/${folder}") (documentFolders ++ codeFolders);
      InaccessiblePaths = [ "-/persist" "-/var" "-/mnt" "-/media" "-/srv" "-/boot" ];
      ProtectSystem = "strict";
      PrivateTmp = true;
      # No network namespace beyond loopback: file contents cannot leave.
      PrivateNetwork = true;
      RestrictAddressFamilies = "AF_UNIX";
      NoNewPrivileges = true;
      CapabilityBoundingSet = "";
      RestrictNamespaces = true;
      RestrictSUIDSGID = true;
      RestrictRealtime = true;
      LockPersonality = true;
      ProtectKernelTunables = true;
      ProtectKernelModules = true;
      ProtectKernelLogs = true;
      ProtectControlGroups = true;
      ProtectClock = true;
      ProtectHostname = true;
      SystemCallArchitectures = "native";
      SystemCallFilter = "@system-service";
      # PrivateDevices stays off: the GPU nodes are needed for indexing.

      # Indexing is background work.
      MemoryHigh = "3G";
      MemoryMax = "4G";
      CPUWeight = 20;
      Nice = 10;
      IOSchedulingClass = "idle";
    };
  };

  # New, changed, moved and deleted files are picked up by a periodic pass; a
  # pass that finds nothing costs a directory walk. The extension can start one
  # at any time, and the service never runs two at once.
  systemd.user.services.semsearch-scan = {
    description = "Semantic file search: look for changed files";
    unitConfig.ConditionUser = username;
    requires = [ "semsearch.service" ];
    after = [ "semsearch.service" ];
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "${semsearch}/bin/semsearch index";
    };
  };
  systemd.user.timers.semsearch-scan = {
    description = "Semantic file search: periodic scan";
    wantedBy = [ "timers.target" ];
    unitConfig.ConditionUser = username;
    timerConfig = {
      OnStartupSec = "2min";
      OnUnitInactiveSec = "20min";
    };
  };
}
