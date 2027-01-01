{ pkgs, mpv }:

mpv.override { scripts = [ pkgs.addedApps.modern-glass ]; }
