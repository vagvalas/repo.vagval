#!/usr/bin/env python3
"""The build checker: the CI gate every published build passes, and a way to check a zip on your own disk.

    python tools/check_build.py --catalog builds/builds.json --keepmap builds/keepmap.json --download-dir "$RUNNER_TEMP"
    python tools/check_build.py --zip dist/main-2.0.0.zip

Run it from the root of the repo.vagval checkout: --keepmap defaults to a path below it.

With --catalog it downloads every build the catalog lists (HTTPS only, certificates verified) into --download-dir
(a temporary folder that is removed afterwards when the option is not given) and checks that the size and sha256
match the catalog and that the zip passes the package validator, including the catalog entry's id, version and
Kodi range matching the zip's build.json. Any problem with the catalog itself is a failure too, but the builds it
does list well enough are still checked. With --zip (repeatable) it validates local zips, no catalog needed; both
can be given in one run.

Each problem is printed as "FAIL <build id or zip>: <reason>"; a build or zip with no problem is printed as "OK ...".
Exit codes: 0 all ok; 1 any problem (including a bad command line).

This is a thin command line over vagval.core, which holds the rules. Python 3.8 or newer.
"""

import argparse
import contextlib
import os
import re
import shutil
import ssl
import sys
import tempfile
import urllib.parse
import urllib.request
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

from vagval import USER_AGENT  # noqa: E402
from vagval.core.catalog import BuildEntry, CatalogError, parse_catalog  # noqa: E402
from vagval.core.fs import LocalFS  # noqa: E402
from vagval.core.keepmap import KeepMap, KeepmapError, load_keepmap  # noqa: E402
from vagval.core.package import sha256_file  # noqa: E402
from vagval.core.validate import validate_package  # noqa: E402

EXIT_OK = 0
EXIT_PROBLEM = 1

# Seconds without a byte from the server before a download is given up (not a limit on the whole download).
TIMEOUT = 60
_CHUNK = 1024 * 1024


class _UsageError(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        # argparse would exit with 2; this tool has only 0 and 1.
        raise _UsageError(message)


def _parser() -> argparse.ArgumentParser:
    p = _Parser(prog="check_build.py", description="Check the published builds, or zips on disk, before they ship.")
    p.add_argument("--catalog", help="catalog file; every build in it is downloaded and checked")
    p.add_argument("--zip", action="append", default=[], metavar="PATH", help="a local zip to check (repeatable)")
    p.add_argument("--keepmap", default="builds/keepmap.json", help="keepmap file (default: %(default)s)")
    p.add_argument(
        "--download-dir", help="where --catalog downloads go (default: a temporary folder, removed afterwards)"
    )
    return p


def fetch_to(url: str, dest: str) -> None:
    """Download url to dest over HTTPS with certificate verification; dest only ever holds a complete download.

    Raises ValueError for a URL that is not https://, OSError (URLError, HTTPError, timeouts, TLS errors) otherwise.
    Tests replace this function, so nothing else in the tool touches the network.
    """
    if urllib.parse.urlsplit(url).scheme != "https":
        raise ValueError("only https:// downloads are allowed, not %r" % url)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    context = ssl.create_default_context()  # verifies the certificate chain and the host name
    part = dest + ".part"
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT, context=context) as response:
            with open(part, "wb") as out:
                shutil.copyfileobj(response, out, _CHUNK)
        os.replace(part, dest)
    finally:
        if os.path.exists(part):
            os.remove(part)


def _clean(text: object) -> str:
    """text on one line: a catalog or a zip can hold any text, and a line break would let it start a CI log line."""
    return re.sub(r"[\r\n]+", " ", str(text))


def _report(label: str, problems: List[str]) -> int:
    """Print the outcome for one build or zip; returns how many problems it had."""
    if not problems:
        print("OK %s" % _clean(label))
    for problem in problems:
        print("FAIL %s: %s" % (_clean(label), _clean(problem)))
    return len(problems)


def _download_name(index: int, entry: BuildEntry) -> str:
    """A file name for the download that stays in the download folder whatever the catalog's id looks like."""
    return "%03d-%s.zip" % (index, re.sub(r"[^A-Za-z0-9._-]", "_", "%s-%s" % (entry.id, entry.version)))


def _check_entry(index: int, entry: BuildEntry, km: KeepMap, download_dir: str) -> int:
    print("Checking %s %s" % (_clean(entry.id), _clean(entry.version)))
    dest = os.path.join(download_dir, _download_name(index, entry))
    try:
        fetch_to(entry.url, dest)
    except Exception as exc:  # whatever went wrong, it is this build's failure, not a crash of the whole gate
        return _report(entry.id, ["cannot download %s: %s" % (entry.url, exc)])

    problems = []  # type: List[str]
    try:
        size = os.path.getsize(dest)
        digest = sha256_file(dest)
    except OSError as exc:
        return _report(entry.id, ["cannot read the downloaded file: %s" % exc])
    if size != entry.size:
        problems.append("size is %d bytes, but the catalog says %d" % (size, entry.size))
    if digest != entry.sha256:
        problems.append("sha256 is %s, but the catalog says %s" % (digest, entry.sha256))
    # The content is checked even when the size or checksum is wrong: the owner should see every problem at once.
    problems.extend(validate_package(dest, km, entry)[1])
    return _report(entry.id, problems)


def _check_catalog(path: str, km: KeepMap, download_dir: Optional[str]) -> int:
    fs = LocalFS()
    try:
        data = fs.read_bytes(path)
    except OSError as exc:
        return _report("catalog", ["cannot read %s: %s" % (path, exc)])
    try:
        entries, errors = parse_catalog(data)
    except CatalogError as exc:
        return _report("catalog", [str(exc)])
    failures = len(errors)
    for error in errors:
        _report("catalog", [error])
    if not entries:
        return failures

    with contextlib.ExitStack() as stack:
        if download_dir is None:
            download_dir = stack.enter_context(tempfile.TemporaryDirectory(prefix="vagval-check-"))
        try:
            os.makedirs(download_dir, exist_ok=True)
        except OSError as exc:
            return failures + _report("catalog", ["cannot use the download folder %s: %s" % (download_dir, exc)])
        for index, entry in enumerate(entries):
            failures += _check_entry(index, entry, km, download_dir)
    return failures


def _check_zip(path: str, km: KeepMap) -> int:
    return _report(path, validate_package(path, km)[1])


def main(argv: Optional[List[str]] = None) -> int:
    parser = _parser()
    try:
        args = parser.parse_args(argv)
        if not args.catalog and not args.zip:
            raise _UsageError("give --catalog, --zip, or both")
    except _UsageError as exc:
        print(parser.format_usage().rstrip(), file=sys.stderr)
        print("check_build.py: error: %s" % exc, file=sys.stderr)
        return EXIT_PROBLEM

    try:
        km = load_keepmap(LocalFS().read_bytes(args.keepmap))
    except (OSError, KeepmapError) as exc:
        _report("keepmap", ["cannot use %s: %s" % (args.keepmap, exc)])
        return EXIT_PROBLEM  # nothing can be validated without it

    failures = 0
    if args.catalog:
        failures += _check_catalog(args.catalog, km, args.download_dir)
    for path in args.zip:
        failures += _check_zip(path, km)

    if failures:
        print("%d problem(s) found." % failures)
        return EXIT_PROBLEM
    print("All checks passed.")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
