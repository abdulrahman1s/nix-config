{ lib, python3Packages, ffmpeg-headless, poppler-utils, catdoc, git, espeak-ng }:

# The index and search service behind the Vicinae "Semantic File Search"
# extension. The embedding model runs in llama.cpp's llama-server, which the
# service starts on demand; its path and the weights come from the settings
# file (modules/semantic-search.nix), not from this package.
python3Packages.buildPythonApplication {
  pname = "semsearch";
  version = "0.1.0";
  pyproject = true;

  src = ./src;

  build-system = [ python3Packages.setuptools ];
  dependencies = with python3Packages; [ numpy pillow pillow-heif striprtf ];

  # Readers the service runs as subprocesses: ffmpeg/ffprobe (sound, video),
  # pdftotext/pdftoppm/pdfinfo (PDFs), catdoc/catppt/xls2csv (legacy Office),
  # git (what a repository ignores). espeak-ng only makes the speech fixtures
  # of `semsearch selftest`.
  makeWrapperArgs = [
    "--prefix" "PATH" ":" (lib.makeBinPath [ ffmpeg-headless poppler-utils catdoc git ])
    "--suffix" "PATH" ":" (lib.makeBinPath [ espeak-ng ])
  ];

  # The unit tests use a stand-in for the model; the model itself is exercised
  # by `semsearch selftest` on the running system.
  nativeCheckInputs = [ python3Packages.unittestCheckHook git ];
  unittestFlags = [ "-s" "tests" "-t" "." ];

  meta = {
    description = "Local multimodal semantic file search service on EmbeddingGemma 2";
    license = lib.licenses.mit;
    mainProgram = "semsearch";
    platforms = lib.platforms.linux;
  };
}
