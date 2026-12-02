# Replacing and debugging shared libraries

These instructions apply to the earlier DEB that bundled its Python runtime.
The lightweight DEB uses a user-owned virtual environment for those libraries.

The DEB uses dynamic libraries in `usr/lib/kurocapture/python`. Recipients may
modify LGPL-covered libraries and reverse engineer the combined work to debug
those modifications. The package uses ordinary ELF shared libraries. It has no
signature gate for runtime files. The distributed hashes identify the original
binary and are supplied for verification.

Work in a user-owned, extracted copy. This leaves the installed build and its
configuration available for comparison:

```bash
archive=$(realpath 'dist/kurocapture_0.1.6~beta1_amd64.deb')
test_tree=$(mktemp -d)
dpkg-deb -x "$archive" "$test_tree"
private="$test_tree/usr/lib/kurocapture/python"
notices="$test_tree/usr/share/doc/kurocapture"
less "$notices/native-components.tsv"
mkdir -m 700 "$test_tree/run"
export XDG_RUNTIME_DIR="$test_tree/run"
export XDG_CONFIG_HOME="$test_tree/config" XDG_STATE_HOME="$test_tree/state"
export XDG_DATA_HOME="$test_tree/data" XDG_CACHE_HOME="$test_tree/cache"
unset PYTHONPATH LD_LIBRARY_PATH QT_PLUGIN_PATH QT_QPA_PLATFORM_PLUGIN_PATH
```

In that test tree, install your ABI-compatible rebuild at the corresponding
paths shown in the inventory. Qt libraries are under `$private/PySide6/Qt/lib`,
with plugins under `$private/PySide6/Qt/plugins`. PySide6 modules and Shiboken6
are in their respective package directories. Preserve the matching Qt, plugin
and binding ABI when rebuilding these together.

The dynamically linked OpenCV FFmpeg libraries are in
`$private/opencv_python_headless.libs`. Use the filenames and `DT_NEEDED`
entries recorded for this wheel. Auditwheel uses hashed filenames and SONAMEs,
so preserve those identities in compatible replacement libraries, or rebuild
the OpenCV wheel against your changed FFmpeg and update its dependency paths
together. Qt and OpenCV load their private libraries through their built-in
ELF search paths. Use `readelf -d` and `ldd` to confirm that the replacement
is selected and that its transitive dependencies resolve.

```bash
"$test_tree/usr/bin/kurocapture" --version
"$test_tree/usr/bin/kurocapture" --foreground show
# In a terminal with the same test XDG environment:
"$test_tree/usr/bin/kurocapture" quit
```

Debug with the symbols from your rebuilt libraries. A replacement changes
`runtime-files.sha256` verification by design. Keep the original archive
to restore its payload. The [source inventory](SOURCE_OFFER.md) records the
upstream projects, build information and remaining corresponding-source work.
