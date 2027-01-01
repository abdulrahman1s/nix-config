# The Dynamic Island at the notch. The program and its module are in
# https://github.com/abdulrahman1s/linux-island (checkout ~/projects/linux-island).
#
# It reads ~/.config/linux-island/config.toml, which its settings app changes, so there are no
# settings here. The keys are in config/niri/binds.kdl and hosts/macbook/niri.kdl.
{
  services.linux-island = {
    enable = true;
    # Locks before sleep, so also when the lid closes, and for `loginctl lock-session`. Only one
    # program can lock: that of noctalia has to be off, see hosts/macbook/default.nix.
    lockScreen.enable = true;
  };
}
