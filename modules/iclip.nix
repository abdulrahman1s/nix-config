# The clipboard shared with the iPhone. The program, its module and how the key is
# protected are in https://github.com/abdulrahman1s/iclip (checkout ~/projects/iclip).
# Pair with `iclip-setup`.
{ username, lanAddress, lanInterface, ... }:

{
  services.iclip = {
    enable = true;
    user = username;
    interface = lanInterface;
    networks = [ "${lanAddress}/24" ];
  };

  environment.persistence."/persist".directories = [
    { directory = "/var/lib/iclip"; user = "root"; group = "iclip"; mode = "0750"; }
  ];

  # It was called iphone-clipboard until 2026-12-31: keep the pairing. Remove after
  # the first start with the new name.
  system.activationScripts.iclipRenamePersist = {
    deps = [ "users" "groups" ];
    text = ''
      old=/persist/var/lib/iphone-clipboard
      new=/persist/var/lib/iclip
      if [ -e "$old/pairing.cred" ] && [ ! -e "$new/pairing.cred" ]; then
        mkdir -p "$new"
        mv "$old/pairing.cred" "$new/pairing.cred"
        chown root:iclip "$new"
        chmod 0750 "$new"
        echo "iclip: moved the pairing from $old"
      fi
    '';
  };
  system.activationScripts.createPersistentStorageDirs.deps = [ "iclipRenamePersist" ];
}
