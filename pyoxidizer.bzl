# pyoxidizer.bzl configuration for FPDB-3
# See https://pyoxidizer.readthedocs.io/ for documentation.

def make_dist():
    # 20240909 is the only python-build-standalone release PyOxidizer 0.24 can
    # embed CPython 3.11 from (#457):
    # - it is the first to ship deepfreeze.o in the "full" archives
    #   (astral-sh/python-build-standalone#311). Earlier 3.11 archives,
    #   20240713 included, fail to link on undefined _Py_Deepfreeze_* symbols,
    #   which is why the builds were held at 3.10;
    # - it is the last whose PYTHON.json is format v7. From 20241016 on the
    #   archives are v8, which PyOxidizer 0.24 refuses to read.
    # 3.12 cannot come from it either: its archives still name Hacl_Hash_SHA2
    # as a library to link (fixed upstream in #312, a v8 release only).
    # PyOxidizer is unmaintained, so this pin is final for as long as we use it.
    # No Windows target: that 3.11 archive's PYTHON.json names OpenSSL 1.1 DLLs
    # it does not contain (astral-sh/python-build-standalone#473), and Windows
    # ships PyInstaller, its supported build, alone.
    distributions = {
        "aarch64-apple-darwin": [
            "https://github.com/astral-sh/python-build-standalone/releases/download/20240909/cpython-3.11.10%2B20240909-aarch64-apple-darwin-pgo%2Blto-full.tar.zst",
            "d06300d9037a1db98dfd1b4d29d1e465f2436fa988771635855d875878adcd01",
        ],
        "x86_64-unknown-linux-gnu": [
            "https://github.com/astral-sh/python-build-standalone/releases/download/20240909/cpython-3.11.10%2B20240909-x86_64-unknown-linux-gnu-pgo-full.tar.zst",
            "5243224914268384cadf99e745885a35f3eee5c1a3841777b9da91a6b808e4fd",
        ],
    }
    if BUILD_TARGET_TRIPLE not in distributions:
        fail("unsupported PyOxidizer build target: " + BUILD_TARGET_TRIPLE)

    distribution = distributions[BUILD_TARGET_TRIPLE]
    return PythonDistribution(
        url=distribution[0],
        sha256=distribution[1],
    )

def has_prefix(value, prefix):
    return value[:len(prefix)] == prefix

def has_suffix(value, suffix):
    return len(value) >= len(suffix) and value[len(value) - len(suffix):] == suffix

def is_wheel_library_payload(path):
    """Whether a plain file is a wheel's bundled shared-library directory.

    delvewheel (Windows) and auditwheel (Linux) move a wheel's shared libraries
    into a top-level "<package>.libs" directory beside the package. It is not a
    Python package, so classification recognises nothing in it and drops the
    whole thing -- and numpy's extension modules then cannot find
    libscipy_openblas at import time:

        ImportError: DLL load failed while importing _multiarray_umath

    which is the application failing to start at all, since pandas imports
    numpy. Only these directories are taken from the file scanner; anything
    else it emits is already handled as a classified resource, and keeping both
    would put a second copy of the whole payload in the bundle.
    """
    parts = path.replace("\\", "/").split("/")
    # Any component, not just the first: the scanner may report a path rooted
    # at the directory pip installed into rather than at site-packages. The
    # name must be longer than the suffix, which keeps the hidden ".libs"
    # directory older wheels put *inside* a package out of this -- that one is
    # a package resource and is already classified, and taking it here as well
    # would add a second copy of it.
    for index in range(len(parts) - 1):
        part = parts[index]
        if len(part) > len(".libs") and has_suffix(part, ".libs"):
            return True
        if len(part) > len(".dylibs") and has_suffix(part, ".dylibs"):
            return True
    return False

def keep_pip_resource(resource):
    if type(resource) == "File":
        return is_wheel_library_payload(resource.path)
    name = resource.name
    if has_prefix(name, "PySide6.scripts."):
        return False
    if has_prefix(name, "PySide6.support."):
        return False
    return True

def make_exe(dist):
    poker_eval_wheel_platforms = {
        "aarch64-apple-darwin": "macosx_11_0_arm64",
        "x86_64-unknown-linux-gnu": "manylinux_2_17_x86_64.manylinux2014_x86_64",
    }
    poker_eval_wheel = (
        CWD
        + "/build/poker-eval-wheel/pypoker_eval-1.3.6-cp311-cp311-"
        + poker_eval_wheel_platforms[BUILD_TARGET_TRIPLE]
        + ".whl"
    )
    policy = dist.make_python_packaging_policy()
    # Classify Python files/resources so PyOxidizer can embed what it supports,
    # while falling back to filesystem resources for the legacy .pyw launcher.
    policy.set_resource_handling_mode("classify")
    policy.resources_location = "filesystem-relative:lib"
    policy.resources_location_fallback = None
    # Classification alone cannot see a wheel's bundled shared libraries, which
    # live in a top-level "<package>.libs" directory rather than inside the
    # package. Let the scanner emit plain files as well, and take only those
    # directories from it (see keep_pip_resource / is_wheel_library_payload).
    policy.allow_files = True
    policy.file_scanner_emit_files = True

    config = dist.make_python_interpreter_config()
    config.filesystem_importer = True
    config.oxidized_importer = False
    config.module_search_paths = [
        "$ORIGIN/lib",
        "$ORIGIN",
        "$ORIGIN/fpdb_3_legacy",
        # macOS .app layout: only the launcher may live in Contents/MacOS
        # (codesign refuses to seal a bundle whose MacOS directory holds
        # non-code), so the payload sits in Contents/Resources next to it.
        "$ORIGIN/../Resources/lib",
        "$ORIGIN/../Resources",
        "$ORIGIN/../Resources/fpdb_3_legacy",
    ]
    config.run_command = "\n".join([
        "import os",
        "import runpy",
        "import sys",
        "sys.frozen = 'pyoxidizer'",
        # A signed .app must stay byte-for-byte immutable after launch. The
        # embedded interpreter does not reliably honour PYTHONDONTWRITEBYTECODE,
        # so enforce this before any filesystem module is imported.
        "sys.dont_write_bytecode = True",
        "root = os.path.dirname(sys.executable)",
        "bundle_resources = os.path.join(os.path.dirname(root), 'Resources')",
        "if os.path.isdir(os.path.join(bundle_resources, 'fpdb_3_legacy')):",
        "    root = bundle_resources",
        "legacy_dir = os.path.join(root, 'fpdb_3_legacy')",
        "sys.path.insert(0, root)",
        "sys.path.insert(0, legacy_dir)",
        # The packaged libraries come first, and on Windows that is not a
        # preference: ".pyw" is an importable source suffix there, so with the
        # legacy directory ahead of them "import fpdb" resolves to
        # fpdb_3_legacy/fpdb.pyw -- the GUI script -- instead of the fpdb
        # package. WinTables then dies on "No module named
        # 'fpdb.infrastructure'; 'fpdb' is not a package", which is the HUD
        # failing to start when auto-import launches it, and importing that
        # script for its trouble runs the GUI's module-level code.
        "lib_dir = os.path.join(root, 'lib')",
        "if os.path.isdir(lib_dir):",
        "    sys.path.insert(0, lib_dir)",
        "os.chdir(root)",
        # A multiprocessing worker (the bulk import's equity workers, #443) is
        # this binary started with --multiprocessing-fork; run it, never the GUI.
        "from fpdb_3_legacy.subprocess_launch import dispatch_multiprocessing",
        "dispatch_multiprocessing()",
        "if len(sys.argv) > 1 and sys.argv[1] == '--hud':",
        "    sys.argv.pop(1)",
        "    runpy.run_path(os.path.join(legacy_dir, 'HUD_main.pyw'), run_name='__main__')",
        "else:",
        # Helper processes cannot use "python -m" here: this binary is their
        # interpreter. dispatch_run_module is the shared --run-module escape
        # hatch; using it (rather than inlining runpy) keeps the line-buffering
        # the capture log tail depends on identical to the PyInstaller path.
        "    from fpdb_3_legacy.subprocess_launch import dispatch_run_module",
        "    if not dispatch_run_module():",
        "        runpy.run_path(os.path.join(legacy_dir, 'fpdb.pyw'), run_name='__main__')",
    ])
    
    exe = dist.to_python_executable(
        name="fpdb",
        packaging_policy=policy,
        config=config,
    )
    
    # Read resources from python packages and include them
    pip_resources = []
    pip_install_commands = [
        [["-r", CWD + "/pyoxidizer-requirements.txt"], {}],
        [
            ["--no-deps", poker_eval_wheel],
            {},
        ],
    ]
    for command in pip_install_commands:
        for resource in exe.pip_install(command[0], extra_envs=command[1]):
            if keep_pip_resource(resource):
                pip_resources.append(resource)
    exe.add_python_resources(pip_resources)
    # Same filter: the scanner now emits plain files, and the source tree's own
    # non-Python files are already installed by make_install below. Adding them
    # here as well would put two copies of each in the bundle.
    exe.add_python_resources([
        resource
        for resource in exe.read_package_root(path=CWD, packages=["fpdb_3_legacy", "fpdb"])
        if keep_pip_resource(resource)
    ])
    
    # Add external files/assets
    # Note: assets like gfx, locale, fonts might need to be copied relative to the executable at runtime
    return exe

def make_embedded_resources(exe):
    return exe.to_embedded_resources()

def make_install(exe):
    files = FileManifest()
    files.add_python_resource(".", exe)
    files.add_manifest(glob(
        include=[
            CWD + "/fpdb_3_legacy/**/*.py",
            CWD + "/fpdb_3_legacy/**/*.pyw",
            CWD + "/fpdb_3_legacy/**/*.c",
            CWD + "/fpdb_3_legacy/**/*.toml",
            CWD + "/fpdb_3_legacy/**/*.xml",
            CWD + "/fpdb_3_legacy/**/*.sql",
            # The bundled stat and filter definitions (#306) live in
            # fpdb_3_legacy/analytics_definitions.d/*.json: without them the
            # registry is empty and every shipped stat disappears.
            CWD + "/fpdb_3_legacy/**/*.json",
            CWD + "/fpdb_3_legacy/**/*.md",
            CWD + "/fpdb_3_legacy/**/*.sh",
            CWD + "/gfx/**/*.png",
            CWD + "/gfx/**/*.svg",
            CWD + "/gfx/**/*.jpg",
            CWD + "/gfx/**/*.ico",
            CWD + "/gfx/**/*.icns",
            CWD + "/gfx/**/*.eps",
            # A replayer skin declares its table in skin.json, and its README carries its credit and licence (#1354).
            CWD + "/gfx/replay-skins/**/*.json",
            CWD + "/gfx/replay-skins/**/*.md",
            # A generated card pack carries its version, credit and licence in its manifest (#1191).
            CWD + "/gfx/cards/**/generated-manifest.json",
            CWD + "/icons/**/*.png",
            CWD + "/icons/**/*.svg",
            CWD + "/icons/**/*.jpg",
            CWD + "/icons/**/*.ico",
            CWD + "/icons/**/*.icns",
            CWD + "/fonts/**/*.ttf",
            CWD + "/locale/**/*.po",
            CWD + "/locale/**/*.mo",
            CWD + "/HUD_config.xml",
            CWD + "/HUD_config.xml.example",
        ],
        exclude=[
            "**/__pycache__/**",
            "**/*.pyc",
            "**/.DS_Store",
        ],
        strip_prefix=CWD + "/",
    ))
    # The offline help bundle (#1128): tools/build_help_manifest.py stages the
    # manifest and exactly the guides it lists into build/help/ before
    # packaging. This maps that staging directory to help/ in the installed
    # tree, so the resolver finds help/manifest.json beside the payload. When
    # the tool has not run there is nothing to match and the glob is empty --
    # the build keeps the online-only behaviour it had before.
    files.add_manifest(glob(
        include=[
            CWD + "/build/help/**",
        ],
        exclude=[
            "**/__pycache__/**",
            "**/.DS_Store",
        ],
        strip_prefix=CWD + "/build/",
    ))
    files.add_file(
        FileContent(path=CWD + "/HUD_config.xml.example"),
        path="pyfpdb/HUD_config.xml.example",
    )
    files.add_file(
        FileContent(path=CWD + "/HUD_config.xml.example"),
        path="HUD_config.xml.example",
    )
    return files

register_target("dist", make_dist)
register_target("exe", make_exe, depends=["dist"])
register_target("resources", make_embedded_resources, depends=["exe"], default_build_script=True)
register_target("install", make_install, depends=["exe"], default=True)
resolve_targets()
