# The PC's mouse cursor, drawn again from its originals. The pictures of the theme end at
# 48 pixels, which is tiny on the MacBook's screen: niri asks for three times the size set
# in niri.kdl, and shows a smaller picture smaller.
{ stdenvNoCC, fetchFromGitHub, librsvg, xcursorgen }:
stdenvNoCC.mkDerivation {
  name = "we10xos-cursors-hidpi";
  src = fetchFromGitHub {
    owner = "yeyushengfan258";
    repo = "We10XOS-cursors";
    rev = "b971891cc016ba780af791ac9872a15406695ad8";
    hash = "sha256-dy6gA2jZa0pxwXDnc3ckxWd01k2UG0EWG8hoeU5T28Y=";
  };
  nativeBuildInputs = [ librsvg xcursorgen ];
  buildPhase = ''
    cd src
    for size in 24 36 48 72 84 96 120 144; do
      mkdir -p png/$size
      for svg in svg/*.svg; do
        name=$(basename "$svg" .svg)
        echo "rsvg-convert -w $((size * 4 / 3)) -h $((size * 4 / 3)) $svg -o png/$size/$name.png"
      done
    done | xargs -P "$NIX_BUILD_CORES" -I{} sh -c '{}'
    theme=$out/share/icons/We10XOS-cursors-hidpi
    mkdir -p $theme/cursors
    for config in config/*.cursor; do
      # The lines of size 24, once for every size, with the hot spot moved along.
      awk '$1 == 24 { line[n++] = $0 }
        END { split("24 36 48 72 84 96 120 144", sizes)
          for (s = 1; s <= 8; s++) for (i = 0; i < n; i++) {
            split(line[i], f); z = sizes[s]; sub(/^x1\//, "", f[4])
            print z, int(f[2] * z / 24), int(f[3] * z / 24), "png/" z "/" f[4], f[5] } }' \
        "$config" > scaled.cursor
      xcursorgen scaled.cursor "$theme/cursors/$(basename "$config" .cursor)"
    done
    cd $theme/cursors
    while read -r alias target; do
      [ -e "$alias" ] || ln -s "$target" "$alias"
    done < $OLDPWD/cursorList
    printf '[Icon Theme]\nName=We10XOS Cursors HiDPI\n' > ../index.theme
  '';
  dontInstall = true;
}
