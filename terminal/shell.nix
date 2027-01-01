{ config, configuration, isMac, lib, pkgs, username, ... }:

let
  home = "/home/${username}";
  ghfsMountPath = "${home}/Github";
  ghfsMountArg = lib.escapeShellArg ghfsMountPath;

  # What these print for the shell depends only on their version, so it is
  # written once here instead of by four programs in every new shell.
  shellHooks = pkgs.runCommand "zsh-hooks" { } ''
    export HOME=$TMPDIR
    mkdir $out
    ${lib.getExe config.programs.atuin.package} init zsh ${lib.escapeShellArgs config.programs.atuin.flags} > $out/atuin.zsh
    ${lib.getExe config.programs.direnv.package} hook zsh > $out/direnv.zsh
    ${lib.getExe config.programs.qsh.package} init zsh > $out/qsh.zsh
    ${lib.getExe pkgs.zoxide} init --cmd cd zsh > $out/zoxide.zsh
    TERM=xterm-256color ${pkgs.coreutils}/bin/dircolors -b > $out/ls-colors.zsh
    for hook in $out/*; do ${lib.getExe pkgs.zsh} -n "$hook"; done
    # promptInit replaces these functions, and must follow a change in them.
    grep -qF 'id=$(ATUIN_SHELL=zsh atuin history start --hook -- "$1" 2>/dev/null)' $out/atuin.zsh
    grep -qF '(atuin history end --hook --exit $EXIT ''${duration:+--duration=$duration} -- $ATUIN_HISTORY_ID' $out/atuin.zsh
    grep -q '^_direnv_hook() {' $out/direnv.zsh
  '';

  # Everything a new shell reads, already parsed: zsh uses `file.zwc` in place of
  # `file`. Parsing took a third of the time until the prompt.
  zshFiles = pkgs.runCommand "zsh-files" { nativeBuildInputs = [ pkgs.zsh ]; } ''
    add() { mkdir -p "$out/$1"; cp -rL --no-preserve=mode "$2"/. "$out/$1"; }
    add functions ${pkgs.zsh}/share/zsh/${pkgs.zsh.version}/functions
    add functions ${pkgs.pure-prompt}/share/zsh/site-functions
    add hooks ${shellHooks}
    add vi-mode ${pkgs.zsh-vi-mode}/share/zsh-vi-mode
    add fzf ${pkgs.fzf}/share/fzf
    add fzf-tab ${pkgs.zsh-fzf-tab}/share/fzf-tab
    add history-search ${pkgs.zsh-history-substring-search}/share/zsh-history-substring-search
    add autosuggestions ${pkgs.zsh-autosuggestions}/share/zsh-autosuggestions
    add highlighting ${pkgs.zsh-syntax-highlighting}/share/zsh-syntax-highlighting
    add defer ${pkgs.zsh-defer}/share/zsh-defer
    find $out -type f \( -path "$out/functions/*" -o -name '*.zsh' \) ! -name '*.zwc' -print0 |
      xargs -0 -n 1 zsh -fc 'zcompile -- $1 || rm -f -- $1.zwc' zsh
    test -e $out/functions/compinit.zwc -a -e $out/vi-mode/zsh-vi-mode.zsh.zwc
  '';
in
{
  users.defaultUserShell = pkgs.zsh;

  programs.appimage = {
    enable = true;
    binfmt = true;
  };

  # Prevent zsh new-user wizard (all config is in /etc/zshrc via NixOS)
  system.userActivationScripts.zshrc.text = ''
    touch ~/.zshrc
  '';

  environment.sessionVariables = {
    EDITOR = "nvim";
    VISUAL = "nvim";
    NIXPKGS_ALLOW_UNFREE = "1";
    GEMINI_MODEL = "gemini-3.8-flash";
  };

  programs.qsh = {
    enable = true;
    enableZshIntegration = false; # shellHooks
    enableBashIntegration = true;
    enableFishIntegration = true;
    prebuilt = {
      enable = !isMac; # no release for ARM yet: built here
      version = "0.8.2";
      hash = "sha256-9I3Rs4nx19c60L1lhgtYa2Sru8d5U6MQa0eXP9Tsk2M=";
    };
  };

  programs.direnv.enableZshIntegration = false; # shellHooks

  programs.atuin = {
    enable = true;
    enableZshIntegration = false; # shellHooks
    flags = [
      "--disable-ai"
      "--disable-up-arrow"
    ];
    settings = {
      update_check = false;
      keymap_mode = "auto";
      enter_accept = false;
    };
  };

  programs.github-fs = {
    enable = true;
    autoMount = {
      enable = true;
      mountPath = ghfsMountPath;
      extraArgs = [
        "--log-level"
        "info"
      ];
    };

    prebuilt = {
      enable = true;
      version = "0.9.0";
      hash = if isMac then "sha256-ql8yk0I+BhxGOoQk03gzRYNhh295t10JwI6vmFkqYcs=" else "sha256-ZGDjRtRRxmH8HhfqdE5XTw25PZOOwrF2CER4K7fZj5Y=";
    };
  };

  # User services start for every user, also the one MinePanel's containers run
  # as, where it failed and started again every five seconds.
  systemd.user.services.ghfs.unitConfig.ConditionUser = username;
  systemd.user.services.ghfs.serviceConfig = {
    ExecStartPre = lib.mkForce [
      "-/run/wrappers/bin/fusermount3 -uz ${ghfsMountArg}"
      "${pkgs.coreutils}/bin/mkdir -p ${ghfsMountArg}"
    ];
    ExecStop = lib.mkForce "/run/wrappers/bin/fusermount3 -uz ${ghfsMountArg}";
  };

  # ~/.local/bin on PATH for all users
  environment.localBinInPath = true;

  # ── ZSH Configuration ─────────────────────────────────────
  programs.zsh = {
    enable = true;

    histSize = 100000;
    histFile = "$HOME/.zsh_history";
    setOptions = [
      "APPEND_HISTORY"
      "INC_APPEND_HISTORY"
      "SHARE_HISTORY"
      "EXTENDED_HISTORY"
      "HIST_IGNORE_ALL_DUPS" # de-dupe even if not consecutive
      "HIST_IGNORE_SPACE" # ` cmd` (leading space) → not saved. Great for secrets
      "HIST_REDUCE_BLANKS" # collapse runs of whitespace
      "HIST_VERIFY" # !! expansion shows you the command before running
      "HIST_FIND_NO_DUPS" # don't show dupes when searching
      # The file is a mount of its own (impermanence), which cannot be replaced by
      # a trimmed copy. So it never got trimmed.
      "NO_HIST_SAVE_BY_COPY"
      "AUTOCD"
      "EXTENDED_GLOB"
      "NOMATCH"
      "NOTIFY"
      "INTERACTIVE_COMMENTS" # # comment works in interactive shell (paste-friendly)
      "COMPLETE_IN_WORD" # tab-complete in the middle of a word
      "ALWAYS_TO_END" # cursor goes to end after completion
      "NO_BEEP"
    ];

    shellAliases = {
      # Vim-style exit
      ":q" = "exit";
      ":wq" = "exit";

      # why not lol. 
      "please" = "sudo";
      "plz" = "sudo";

      # Navigation
      "home" = "cd ~";
      "~" = "cd ~";
      ".." = "cd ..";
      "...." = "cd ../..";

      # Editor
      vim = "nvim";
      v = "nvim";
      code = "zeditor --existing";

      # Open image(s) in loupe
      see = "loupe";

      # Listing (eza — maintained exa fork)
      ls = "eza -la --icons --no-permissions --no-user --git --time-style=long-iso --sort=modified";
      # Agent sessions go through Happier (modules/happier.nix) so they show
      # up on the phone; extra flags are passed on to the agent. `command
      # codex` runs the bare CLI. `--yolo` tells Happier the session bypasses
      # permissions, instead of only telling the agent. `claude` and
      # `claudex` are functions in config/zsh/common.zsh.
      codex = "happier codex";
      codexx = "happier codex --yolo";

      tree = "eza --tree --icons";

      # File operations
      untar = "tar -xvf";
      sizeof = "du -sh";

      # Networking
      weather = "curl wttr.in/Egypt+Giza";

      download = "aria2c";
      dl = "aria2c";

      # System
      shh = "killall -KILL";

      json = "jnv";

      # NixOS management
      os = "just --justfile ${home}/system-conf/config/justfile";
      # `rebuild` applies config edits; `os upgrade` updates the system.
      # Keep evaluation/builds on the user's daemon connection; root's local
      # store path can crash in the automatic GC runtime-root scan.
      rebuild = "nixos-rebuild switch --sudo --flake '${home}/system-conf#${configuration}'";
      nixos-cleanup = "sudo nix-collect-garbage -d && sudo nix-store --gc";


      # Misc
      drag = "blobdrop";
      iphone = "mkdir -p ~/iPhone && ifuse ~/iPhone";
      conf = "cd ~/system-conf && code .";
      "$" = ""; # allows pasting commands with a leading $
      why = "witr"; # Command-line tool to find out why processes are running
    };

    enableCompletion = true;
    enableGlobalCompInit = false; # in interactiveShellInit
    # In interactiveShellInit, from zshFiles.
    autosuggestions.enable = false;
    syntaxHighlighting.enable = false;
    enableLsColors = false;

    # ── Prompt (Pure) ────────────────────────────────────────
    promptInit = ''
      # After zsh-autosuggestions, which atuin extends.
      source ${zshFiles}/hooks/direnv.zsh
      if [[ $options[zle] = on ]]; then source ${zshFiles}/hooks/atuin.zsh; fi
      source ${zshFiles}/hooks/qsh.zsh

      # direnv has nothing to do without an .envrc or .env here or above, unless
      # one is loaded and has to be unloaded. Starting it took 4 ms per prompt.
      functions -c _direnv_hook _direnv_hook_run
      _direnv_hook() {
        local dir=$PWD
        if (( ! $+DIRENV_DIR && ! $+DIRENV_DIFF && ! $+DIRENV_WATCHES )); then
          until [[ -e $dir/.envrc || -e $dir/.env ]]; do
            [[ $dir == / ]] && return
            dir=''${dir:h}
          done
        fi
        _direnv_hook_run
      }

      # Atuin's own hook waits for its database before each command, 9 ms. The ID
      # it waits for matters only to its pty-proxy, so without that the command
      # starts at once, and the end is recorded in the background too.
      if (( $+functions[_atuin_preexec] && ! $+ATUIN_PTY_PROXY_ACTIVE )); then
        _atuin_preexec() {
          [[ -n $__atuin_id_fd ]] && exec {__atuin_id_fd}<&-
          exec {__atuin_id_fd}< <(
            trap "" INT HUP QUIT TSTP
            ATUIN_SHELL=zsh exec atuin history start --hook -- "$1" </dev/null 2>/dev/null
          )
          __atuin_preexec_time=''${EPOCHREALTIME-}
        }
        _atuin_precmd() {
          local exit=$? now=''${EPOCHREALTIME-} duration
          [[ -n $__atuin_id_fd ]] || return 0
          printf -v duration %.0f $(((now - __atuin_preexec_time) * 1000000000))
          (( duration < 0 )) && duration=0
          (
            {
              trap "" INT HUP QUIT TSTP
              IFS= read -r id <&$__atuin_id_fd
              [[ -n $id ]] && exec atuin history end --hook --exit $exit --duration=$duration -- $id
            } </dev/null >/dev/null 2>&1 &
          )
          exec {__atuin_id_fd}<&-
          __atuin_id_fd=
        }
        typeset -g __atuin_id_fd=
      fi

      # Autoload prompt and URL magic functions all at once
      autoload -Uz promptinit url-quote-magic bracketed-paste-magic
      promptinit
      prompt pure
      # Bind URL escaping to typing and pasting
      zle -N self-insert url-quote-magic
      zle -N bracketed-paste bracketed-paste-magic

      # The slowest part of a new shell, 60 ms, is binding the keys of these two.
      # They do it right after the prompt is there; what is typed meanwhile waits.
      # Without MANUAL_REBIND suggestions would also bind again at every prompt.
      ZSH_AUTOSUGGEST_MANUAL_REBIND=1
      precmd_functions=(''${precmd_functions:#(zvm_init|_zsh_autosuggest_start)})
      source ${zshFiles}/defer/zsh-defer.plugin.zsh
      for plugin in $late_plugins; do zsh-defer -a source $plugin; done
      unset plugin late_plugins
      zsh-defer zvm_init
      zsh-defer _zsh_autosuggest_start

      # The shell is ready: back to normal priority (urgentZsh in ghostty.nix).
      if [[ -n $URGENT_ZSH ]]; then
        unset URGENT_ZSH
        zsh-defer ${pkgs.util-linux}/bin/chrt --other --reset-on-fork --pid 0 $$
      fi
    '';

    # ── Interactive Shell Init ───────────────────────────────
    interactiveShellInit = ''
      fpath=(${zshFiles}/functions $fpath)
      typeset -a late_plugins # loaded right after the first prompt, see promptInit

      # ── Completion ───────────────────────────────────────
      # The completions only change with the system, so there is one list for each
      # build, and the search for new or unsafe files (-C) can be left out.
      autoload -Uz compinit
      () {
        local system=/run/current-system
        local dump="''${XDG_CACHE_HOME:-$HOME/.cache}/zcompdump-''${system:A:t}"
        if [[ ! -e $dump ]]; then
          mkdir -p -- "''${dump:h}"
          rm -f -- "''${dump:h}"/zcompdump-*(N)
        fi
        compinit -C -d "$dump"
        [[ $dump.zwc -nt $dump ]] || zcompile -- "$dump"
      }

      # ── zsh-vi-mode ──────────────────────────────────────
      # Vim keybindings inside the prompt.
      #   Esc        → normal mode (h/j/k/l, w/b, dd, yy, p, ci", …)
      #   v          → open current line in $EDITOR (nvim)
      #   i / a / A  → back to insert mode
      # Note: rebinds the keymap on first prompt — custom bindkeys must
      # live in zvm_after_init() below to survive.
      source ${zshFiles}/vi-mode/zsh-vi-mode.plugin.zsh

      # ── fzf key bindings ─────────────────────────────────
      #   Ctrl-T   fuzzy file picker → inserts the path at the cursor
      #   Alt-C    fuzzy directory picker → cd into it
      source ${zshFiles}/fzf/key-bindings.zsh

      # ── fzf completion trigger ───────────────────────────
      # Type `**` then Tab after a command (e.g. `vim **<Tab>`) to fuzzy-pick
      # files, dirs, hostnames, env vars, kill targets, etc.
      late_plugins+=(${zshFiles}/fzf/completion.zsh)

      # ── fzf-tab ──────────────────────────────────────────
      # Replaces the default tab-completion menu with an fzf overlay.
      late_plugins+=(${zshFiles}/fzf-tab/fzf-tab.plugin.zsh)

      # ── zsh-history-substring-search ─────────────────────
      # Type any prefix (e.g. `git`) then ↑/↓ to walk only history entries
      # that contain that substring. Bindings live in zvm_after_init below.
      # Not in late_plugins: after zsh-syntax-highlighting it leaves out its hooks.
      source ${zshFiles}/history-search/zsh-history-substring-search.zsh

      # zsh-vi-mode rebuilds viins/vicmd keymaps on first prompt, wiping every
      # bindkey set before it. Re-install custom bindings here.
      function zvm_after_init() {
        # Re-source fzf so its widgets get re-bound in the fresh keymap.
        source ${zshFiles}/fzf/key-bindings.zsh
        bindkey -M emacs '^R' atuin-search
        bindkey -M viins '^R' atuin-search
        bindkey -M vicmd '^R' atuin-search

        # history-substring-search: bind BOTH escape sequences for ↑/↓.
        # CSI form (^[[A/B) is sent in normal mode; SS3 form (^[OA/B) is sent
        # when ZLE puts the terminal in application keypad mode — both happen
        # depending on terminal state.
        bindkey '^[[A' history-substring-search-up
        bindkey '^[[B' history-substring-search-down
        bindkey '^[OA' history-substring-search-up
        bindkey '^[OB' history-substring-search-down
        # Vi-cmd-mode (after Esc): k/j walk history with the same prefix match.
        bindkey -M vicmd 'k' history-substring-search-up
        bindkey -M vicmd 'j' history-substring-search-down
      }

      # ── Completion styling ───────────────────────────────
      zstyle ':completion:*' matcher-list "" "m:{a-zA-Z}={A-Za-z}" "r:|=*" "l:|=* r:|=*"
      zstyle ':completion:*' menu select
      zstyle ':completion:*' file-sort access
      zstyle ':completion:*:default' list-colors ''${(s.:.)LS_COLORS}
      zstyle ':completion:*' use-cache on
      zstyle ':completion:*' cache-path "${home}/.zcompcache"

      # ── Zoxide (smarter cd) ──────────────────────────────
      # Tracks dirs you visit; `cd <partial>` jumps to the highest-ranked
      # match. `cd /absolute/path` still behaves like normal cd.
      source ${zshFiles}/hooks/zoxide.zsh

      # ── Custom shell functions ───────────────────────────
      source ${home}/.config/zsh/common.zsh

      if [ -f "$HOME/.zsh_secrets" ]; then
        source "$HOME/.zsh_secrets"
      fi

      export PATH="${home}/.npm-global/bin:$PATH"
      
      # ── Ghostty terminal integration ─────────────────────
      if [[ -n $GHOSTTY_RESOURCES_DIR ]]; then
          typeset -g GHOSTTY_LAST_PWD_FILE="''${XDG_STATE_HOME:-$HOME/.local/state}/ghostty/last-pwd"

          if [[ $PWD == $HOME && -r $GHOSTTY_LAST_PWD_FILE ]]; then
            IFS= read -r ghostty_last_pwd < "$GHOSTTY_LAST_PWD_FILE"
            [[ -d $ghostty_last_pwd ]] && builtin cd -q -- "$ghostty_last_pwd" # -q: not a visit for zoxide
            unset ghostty_last_pwd
          fi

          zmodload -F zsh/files b:zf_mv # without starting a program
          function ghostty-save-pwd() {
            local state_dir="''${GHOSTTY_LAST_PWD_FILE:h}"
            local pending_file="$GHOSTTY_LAST_PWD_FILE.$$"

            [[ -d $state_dir ]] || mkdir -p -- "$state_dir"
            print -r -- "$PWD" > "$pending_file"
            zf_mv -f -- "$pending_file" "$GHOSTTY_LAST_PWD_FILE"
          }

          autoload -Uz add-zsh-hook
          add-zsh-hook chpwd ghostty-save-pwd
          ghostty-save-pwd

          source "$GHOSTTY_RESOURCES_DIR"/shell-integration/zsh/ghostty-integration
      fi

      # ── Suggestions and colors while typing ──────────────
      source ${zshFiles}/autosuggestions/zsh-autosuggestions.zsh
      export ZSH_AUTOSUGGEST_HIGHLIGHT_STYLE="fg=8"
      export ZSH_AUTOSUGGEST_STRATEGY=(history)
      source ${zshFiles}/highlighting/zsh-syntax-highlighting.zsh
      ZSH_HIGHLIGHT_HIGHLIGHTERS=(main)

      # Colors of file listings.
      [[ $TERM == dumb ]] || source ${zshFiles}/hooks/ls-colors.zsh
    '';
  };
}
