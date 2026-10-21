#!/usr/bin/env python3
"""The build maker: turns a reference Kodi profile into a public build zip and its catalog entry.

    python tools/make_build.py --profile ~/.kodi --build main --version 2.0.0 --kodi 21 --name "VagVal Main" --scrub

Run it from the root of the repo.vagval checkout: --out, --catalog and --keepmap default to paths below it.

It writes <out>/<build>-<version>.zip, prints the settings the build carries, and adds the build to the catalog
(replacing an entry with the same id and version), with the free space an install needs (min_free_mb: the zip and
two unpacked copies of it, plus 50 MB). With --publish it then creates the GitHub release that holds the
zip and commits the catalog. It never pushes.

Exit codes: 0 ok; 2 filled logins found and --scrub was not given, or settings that look like logins the keepmap
does not list (a token in an addon's settings.xml, an smb://user:pass@ address, a MySQL library in
advancedsettings.xml) and --allow-suspect was not given; 3 anything else that went wrong (a bad option, an unusable
profile, keepmap or catalog, a failed release).

This is a thin command line over vagval.core, which holds the rules. Python 3.8 or newer.
"""

import argparse
import os
import re
import subprocess
import sys
from typing import List, NoReturn, Optional

_LIB = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "matrix",
    "plugin.program.vagval",
    "resources",
    "lib",
)
if _LIB not in sys.path:
    sys.path.insert(0, _LIB)

from vagval.core.catalog import (  # noqa: E402
    BuildEntry,
    CatalogError,
    parse_catalog,
    release_url,
    upsert_entry,
)
from vagval.core.fs import LocalFS  # noqa: E402
from vagval.core.keepmap import KeepmapError, load_keepmap  # noqa: E402
from vagval.core.package import PackageError, PackageMeta, PackageReport, build_package  # noqa: E402
from vagval.core.space import catalog_min_free_mb, unpacked_size  # noqa: E402
from vagval.core.versions import kodi_range_for_major  # noqa: E402

EXIT_OK = 0
EXIT_CREDENTIALS = 2
EXIT_PROBLEM = 3

GITHUB_REPO = "vagvalas/repo.vagval"
KODI_MAJORS = (20, 21, 22)

# fullmatch is used with both, so a trailing newline cannot slip through.
_BUILD_ID = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
_VERSION = re.compile(r"[0-9]+(\.[0-9]+){0,3}")


class _UsageError(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        # argparse would exit with 2, which here means "credentials found"; a usage error is a plain problem.
        raise _UsageError(message)


def _parser() -> argparse.ArgumentParser:
    p = _Parser(
        prog="make_build.py",
        description="Package a Kodi profile as a build zip and add it to the build catalog.",
    )
    p.add_argument("--profile", required=True, help="the reference Kodi profile folder (Kodi's home)")
    p.add_argument("--build", required=True, metavar="ID", help="build id, e.g. main")
    p.add_argument("--version", required=True, help="build version, e.g. 2.0.0")
    p.add_argument("--kodi", required=True, type=int, choices=KODI_MAJORS, help="Kodi major release it is for")
    p.add_argument("--name", required=True, help="display name")
    p.add_argument("--description", default="")
    p.add_argument("--builder", default="vagvalas")
    p.add_argument("--preview", default="", help="URL of a preview image")
    p.add_argument("--changelog", default="")
    p.add_argument("--out", default="dist", help="folder for the zip (default: %(default)s)")
    p.add_argument("--catalog", default="builds/builds.json", help="catalog file (default: %(default)s)")
    p.add_argument("--keepmap", default="builds/keepmap.json", help="keepmap file (default: %(default)s)")
    p.add_argument("--scrub", action="store_true", help="strip filled logins instead of refusing to build")
    p.add_argument(
        "--allow-suspect",
        action="store_true",
        help="ship settings that only look like logins as they are (check them in the profile first)",
    )
    p.add_argument("--publish", action="store_true", help="create the GitHub release and commit the catalog")
    return p


def _option_problems(args: argparse.Namespace) -> List[str]:
    problems = []
    if not _BUILD_ID.fullmatch(args.build):
        problems.append(
            "--build %r is not allowed: use lower-case letters, digits, '.', '_' and '-', start with a letter or "
            "digit, at most 64 characters" % args.build
        )
    if not _VERSION.fullmatch(args.version):
        problems.append(
            "--version %r is not allowed: use one to four numbers separated by dots, like 2.0.0" % args.version
        )
    for option in ("name", "builder"):  # the catalog rejects its own entry when either is blank
        if not getattr(args, option).strip():
            problems.append("--%s must not be blank" % option)
    return problems


def _fail(*lines: str) -> int:
    for line in lines:
        print(line, file=sys.stderr)
    return EXIT_PROBLEM


def _read_catalog(fs: LocalFS, path: str) -> Optional[bytes]:
    """The catalog's bytes, None when there is no catalog yet. Raises CatalogError when it is unusable."""
    if not fs.exists(path):
        return None
    try:
        data = fs.read_bytes(path)
    except OSError as exc:
        raise CatalogError("cannot read %s: %s" % (path, exc))
    _entries, errors = parse_catalog(data)  # CatalogError for a document that is not a catalog at all
    if errors:
        raise CatalogError("existing catalog has invalid content, refusing to overwrite: " + "; ".join(errors))
    return data


def _write_catalog(path: str, data: bytes) -> None:
    """Replace the catalog in one step, so an interrupted run never leaves half a file."""
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    part = path + ".part"
    try:
        with open(part, "wb") as fh:
            fh.write(data)
        os.replace(part, path)
    finally:
        if os.path.exists(part):
            os.remove(part)


def _run(args: List[str]) -> None:
    subprocess.run(args, check=True)


def _release(zip_path: str, build: str, version: str, name: str, changelog: str) -> None:
    _run(
        [
            "gh", "release", "create", "build-%s-%s" % (build, version), zip_path,
            "--repo", GITHUB_REPO,
            "--title", "%s %s" % (name, version),
            "--notes", changelog,
        ]
    )


def _commit(catalog_path: str, build: str, version: str) -> None:
    _run(["git", "add", catalog_path])
    # "--" and the path commit only the catalog, whatever else is staged.
    _run(["git", "commit", "-m", "build: %s %s" % (build, version), "--", catalog_path])


def _report(report: PackageReport) -> None:
    print("Wrote %s (%d bytes, sha256 %s)" % (report.zip_path, report.size, report.sha256))
    if report.scrubbed:
        print("Logins removed from this build:")
        for item in report.scrubbed:
            print("  " + item)
    if report.suspects:
        print("Shipped as they are (--allow-suspect):")
        for item in report.suspects:
            print("  " + item)
    for item in report.skipped:
        print("Warning: left out %s" % item)
    print("Settings carried by this build:")
    if report.overlay:
        for setting_id, value in sorted(report.overlay.items()):
            print("%s = %s" % (setting_id, value))
    else:
        print("  (none)")


def main(argv: Optional[List[str]] = None) -> int:
    parser = _parser()
    try:
        args = parser.parse_args(argv)
    except _UsageError as exc:
        return _fail(parser.format_usage().rstrip(), "make_build.py: error: %s" % exc)

    problems = _option_problems(args)
    if problems:
        return _fail(*problems)

    fs = LocalFS()
    if not fs.isdir(args.profile):
        return _fail("--profile %s is not a folder" % args.profile)
    try:
        km = load_keepmap(fs.read_bytes(args.keepmap))
    except (OSError, KeepmapError) as exc:
        return _fail("cannot use the keepmap %s: %s" % (args.keepmap, exc))
    try:
        # Checked before packaging, so a catalog that cannot be updated leaves no zip behind.
        existing = _read_catalog(fs, args.catalog)
    except CatalogError as exc:
        return _fail("cannot use the catalog %s: %s" % (args.catalog, exc))

    kodi_min, kodi_max = kodi_range_for_major(args.kodi)
    meta = PackageMeta(
        kind="build", id=args.build, version=args.version, kodi_min=kodi_min, kodi_max=kodi_max, name=args.name
    )
    zip_path = os.path.join(args.out, "%s-%s.zip" % (args.build, args.version))
    try:
        report = build_package(
            fs, args.profile, zip_path, meta, km, scrub=args.scrub, allow_suspect=args.allow_suspect
        )
    except PackageError as exc:
        if exc.credentials and exc.suspect:
            print("These look like logins that the keepmap does not list; a public build must not carry logins:",
                  file=sys.stderr)  # fmt: skip
            for item in exc.problems:  # "addon:setting" or "file: reason", never the value
                print("  " + item, file=sys.stderr)
            print(
                "--scrub only blanks the logins the keepmap lists. Check each one above in the profile: clear the real\n"
                "logins there (or add them to the keepmap), then run again; --allow-suspect ships the rest as they are.",
                file=sys.stderr,
            )
            return EXIT_CREDENTIALS
        if exc.credentials:
            print("Filled logins found in the profile; a public build must not carry them:", file=sys.stderr)
            for item in exc.problems:
                print("  " + item, file=sys.stderr)
            print("Run again with --scrub to strip them from the build (your profile is not changed).", file=sys.stderr)
            return EXIT_CREDENTIALS
        return _fail("Packaging failed:", *["  " + problem for problem in exc.problems])

    _report(report)
    unpacked = unpacked_size(report.zip_path)
    if unpacked is None:  # build_package has just checked this zip
        return _fail("cannot read the zip %s back" % report.zip_path)
    min_free_mb = catalog_min_free_mb(report.size, unpacked)
    print("Free space an install needs: %d MB" % min_free_mb)

    entry = BuildEntry(
        id=args.build,
        builder=args.builder,
        name=args.name,
        version=args.version,
        kodi_min=kodi_min,
        kodi_max=kodi_max,
        url=release_url(args.build, args.version),
        size=report.size,
        sha256=report.sha256,
        skin=report.manifest.skin,
        description=args.description,
        preview=args.preview,
        changelog=args.changelog,
        min_free_mb=min_free_mb,
    )
    try:
        catalog = upsert_entry(existing, entry)
    except CatalogError as exc:
        return _fail("cannot update the catalog %s: %s" % (args.catalog, exc))

    if args.publish:
        # The release comes first: a catalog entry must never point at a release that does not exist.
        try:
            _release(report.zip_path, args.build, args.version, args.name, args.changelog)
        except (subprocess.CalledProcessError, OSError) as exc:
            return _fail(
                "gh release create failed: %s" % exc,
                "The zip is at %s; the catalog was not changed. Fix the problem and run again." % report.zip_path,
            )
    try:
        _write_catalog(args.catalog, catalog)
    except OSError as exc:
        return _fail("cannot write the catalog %s: %s" % (args.catalog, exc))
    print("Catalog updated: %s" % args.catalog)

    if args.publish:
        try:
            _commit(args.catalog, args.build, args.version)
        except (subprocess.CalledProcessError, OSError) as exc:
            return _fail(
                "git failed: %s" % exc,
                "The release exists and %s is updated, but not committed." % args.catalog,
            )
        print("Release build-%s-%s created and the catalog committed. Nothing was pushed." % (args.build, args.version))
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
