{ isMac, lib, pkgs, username, fullName, email, ... }: {

  virtualisation.podman = {
    enable = !isMac;
    # dockerCompat = true;
    # dockerSocket.enable = true;
    defaultNetwork.settings.dns_enabled = true;
  };

  programs.git = {
    enable = true;
    config = {
      user.name = fullName;
      user.email = email;
      # Keep HTTP authentication in the terminal instead of falling back to SSH_ASKPASS.
      core.askPass = "";
    };
  };

  # An idle Gradle daemon otherwise keeps its memory, several GB, for 3 hours.
  hjem.users.${username}.files.".gradle/gradle.properties".text = ''
    org.gradle.daemon.idletimeout=600000
  '';

  programs.direnv = {
    enable = true;
    silent = true;
    loadInNixShell = true;
    direnvrcExtra = "";
    nix-direnv = {
      enable = true;
      package = pkgs.nix-direnv;
    };
  };

  environment.systemPackages = with pkgs; [
    devenv
  ];

  # Nested rootless containers (rootless podman running e.g.
  # `moby/buildkit:rootless`) need enough sub-UIDs to allocate a second
  # user namespace inside the outer one. The default 65536 only covers
  # the outer container's mapping; the inner rootlesskit then fails with
  # `newuidmap: write to uid_map failed: Operation not permitted`.
  # 1M leaves comfortable headroom for `podman --userns=auto:size=…`.
  users.users.${username} = {
    subUidRanges = [{ startUid = 100000; count = 1000000; }];
    subGidRanges = [{ startGid = 100000; count = 1000000; }];
    packages = with pkgs; [
      # Editors
      # Zed starts every installed Vulkan driver to look for GPUs. With only
      # NVIDIA's, its window is there 45 ms sooner; OpenGL stays as a fallback.
      # Language servers it finds on PATH start at once. For its own downloads it
      # first asks npm for a newer version, which takes up to 1.2 s every time.
      (symlinkJoin {
        name = "zed-editor-${zed-editor.version}";
        paths = [ zed-editor ];
        nativeBuildInputs = [ makeBinaryWrapper ];
        postBuild = ''
          wrapProgram $out/bin/zeditor \
            ${lib.optionalString (!isMac) "--set-default VK_DRIVER_FILES /run/opengl-driver/share/vulkan/icd.d/nvidia_icd.json"} \
            --suffix PATH : ${lib.makeBinPath [
              vtsls
              basedpyright
              tailwindcss-language-server
              yaml-language-server
              bash-language-server
              vscode-langservers-extracted # JSON and CSS
            ]}
        '';
        inherit (zed-editor) meta;
      })

      # Build tools
      gnumake
      git-lfs
      pkg-config
      stdenv.cc
      mold

      # Web development
      nodejs_24
      bun

      # Android development
      android-tools

      # Python development
      (python3.withPackages (pythonPackages: [ pythonPackages.pip ]))

      # Nix tooling
      nixpkgs-fmt
      nixd # Nix LSP with NixOS option completion
      nix-prefetch-github
      nvd

      # Other development tools
      onefetch
    ] ++ lib.optional (!isMac) lazydocker;
  };


}
