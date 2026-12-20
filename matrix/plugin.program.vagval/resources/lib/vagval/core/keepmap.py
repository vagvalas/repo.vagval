"""The keepmap: which addon settings are logins, and how to find, scrub, save and restore them.

keepmap.json lists, per addon, where its logins live:
- "xml":  <setting id="..."> elements in userdata/addon_data/<id>/settings.xml (Seren and most addons)
- "db":   rows of a sqlite settings database (Fen, Fen Light)
- "file": whole files (YouTube's access_manager.json)

Two directions use it. The build maker and the package check use find_filled / scrub_* so no build zip carries
the owner's own logins. The installer uses collect_logins / restore_logins to carry a user's logins across an
install. Presets use without_logins (a layout never writes a login) and credential_problems (the preset maker
refuses one). Pure Python, no Kodi imports; Kodi-visible I/O goes through the FS passed in, sqlite files through
sqlite3 on a real path.
"""

import base64
import json
import os
import re
import shutil
import sqlite3
import tempfile
import xml.etree.ElementTree as ET
from contextlib import closing
from dataclasses import dataclass
from typing import Callable, Dict, Iterable, List, Mapping, Optional, Set, Tuple, Union

from .fs import FS
from .rules import is_safe_member

SCHEMA = 1
STORES = ("xml", "db", "file")

_DECLARATION = b'<?xml version="1.0" encoding="utf-8" standalone="yes"?>\n'
_SAFE_ADDON_ID = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]*\Z")
_SQL_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
# A setting id that names some kind of login (v2's build maker's patterns, plus api.key / api-key spellings and "pass"
# as a whole word: rd.pass, but not bypass or passthrough), and a value that is a switch or a number rather than one.
_SUSPECT_SETTING_ID = re.compile(
    r"token|secret|passw|api[._-]?key|auth|refresh|cookie|session|(^|[._-])pass($|[._-])", re.IGNORECASE
)
_NOT_A_LOGIN_VALUE = re.compile(r"(true|false|[+-]?\d+(\.\d+)?)\Z", re.IGNORECASE)


class KeepmapError(Exception):
    """keepmap.json is unusable, or a settings file/database a keepmap entry points at cannot be read."""


class StoreUnreadableError(KeepmapError):
    """A login store could not be read for a reason that is not its content (locked, cannot be opened, I/O).

    The logins may well be there, so callers must not treat this as "nothing to save". A database that opens but is
    laid out differently from what the keepmap says (another version of the addon: "no such table", "no such column")
    is a matter of content, so a plain KeepmapError.
    """


@dataclass(frozen=True)
class KeepEntry:
    addon_id: str
    store: str  # "xml", "db" or "file"
    settings: Tuple[str, ...] = ()  # setting ids (xml and db stores)
    files: Tuple[str, ...] = ()  # file names below the addon's data folder (file store)
    db: str = ""  # db store: database path below the addon's data folder
    table: str = ""
    key: str = ""  # column holding the setting id
    value: str = ""  # column holding the setting value
    default: str = ""  # column holding the setting's default value


KeepMap = Dict[str, KeepEntry]
# addon id -> {setting id -> value}; for a file store, {file name -> base64 of the file}.
SavedLogins = Dict[str, Dict[str, str]]
# A preset's setting values: text, or true/false (a skin switch). A true/false value is never a login.
PresetValues = Mapping[str, Union[str, bool]]


# ---- the data file ---------------------------------------------------------------------------------


def _is_relative_path(path: str) -> bool:
    return is_safe_member(path) and all(part not in ("", ".") for part in path.split("/"))


def _string_list(addon_id: str, raw: dict, field: str, *, paths: bool = False) -> Tuple[str, ...]:
    values = raw.get(field)
    if not isinstance(values, list) or not values:
        raise KeepmapError("%s: %r must be a non-empty list" % (addon_id, field))
    for item in values:
        if not isinstance(item, str) or not item.strip() or (paths and not _is_relative_path(item)):
            raise KeepmapError("%s: invalid %s entry %r" % (addon_id, field, item))
    return tuple(values)


def _parse_entry(addon_id: str, raw: object) -> KeepEntry:
    # Both the id and every path are joined into a folder on the device, and the table and column names go into
    # SQL, while the keepmap is a downloaded file: nothing in it may point outside the addon's own data folder.
    if not isinstance(addon_id, str) or not _SAFE_ADDON_ID.match(addon_id):
        raise KeepmapError("invalid addon id %r" % (addon_id,))
    if not isinstance(raw, dict):
        raise KeepmapError("%s: entry must be an object" % addon_id)
    store = raw.get("store")
    if store not in STORES:
        raise KeepmapError("%s: unknown store %r" % (addon_id, store))
    if store == "file":
        return KeepEntry(addon_id, "file", files=_string_list(addon_id, raw, "files", paths=True))
    settings = _string_list(addon_id, raw, "settings")
    if store == "xml":
        return KeepEntry(addon_id, "xml", settings=settings)
    db = raw.get("db")
    if not isinstance(db, str) or not _is_relative_path(db):
        raise KeepmapError("%s: invalid db path %r" % (addon_id, db))
    names = {}
    for field in ("table", "key", "value", "default"):
        name = raw.get(field)
        if not isinstance(name, str) or not _SQL_NAME.match(name):
            raise KeepmapError("%s: invalid %s name %r" % (addon_id, field, name))
        names[field] = name
    return KeepEntry(addon_id, "db", settings=settings, db=db, **names)


def load_keepmap(data: bytes) -> KeepMap:
    """Parse and validate keepmap.json bytes; raises KeepmapError naming the problem."""
    try:
        doc = json.loads(data.decode("utf-8-sig"))
    except ValueError as exc:  # includes UnicodeDecodeError and JSONDecodeError
        raise KeepmapError("keepmap is not valid JSON: %s" % exc)
    if not isinstance(doc, dict):
        raise KeepmapError("keepmap must be a JSON object")
    schema = doc.get("schema")
    if isinstance(schema, bool) or schema != SCHEMA:
        raise KeepmapError("unsupported keepmap schema %r (this wizard reads schema %d)" % (schema, SCHEMA))
    addons = doc.get("addons")
    if not isinstance(addons, dict):
        raise KeepmapError("'addons' must be an object")
    return {addon_id: _parse_entry(addon_id, raw) for addon_id, raw in addons.items()}


# ---- where things live -----------------------------------------------------------------------------


def _member(entry: KeepEntry, relative: str) -> str:
    """Zip member name (POSIX) of a file in the addon's data folder."""
    return "userdata/addon_data/%s/%s" % (entry.addon_id, relative)


def _path(home: str, entry: KeepEntry, relative: str) -> str:
    """Real path of a file in the addon's data folder under the Kodi home."""
    return os.path.join(home, "userdata", "addon_data", entry.addon_id, *relative.split("/"))


def settings_db_members(km: KeepMap) -> Set[str]:
    """Zip member names of the settings databases a build may carry (every other addon database is a cache)."""
    return {_member(entry, entry.db) for entry in km.values() if entry.store == "db"}


# ---- xml stores ------------------------------------------------------------------------------------


def _parse_xml(data: bytes, what: str) -> ET.Element:
    try:
        return ET.fromstring(data)
    except ET.ParseError as exc:
        raise KeepmapError("%s is not valid XML: %s" % (what, exc))


def _xml_value(setting: ET.Element) -> str:
    value = setting.get("value")
    return value if value is not None else (setting.text or "")


def _xml_filled(root: ET.Element, wanted: Iterable[str]) -> Dict[str, str]:
    """id -> value for the wanted settings that hold a value: not marked default="true", not blank."""
    wanted = set(wanted)
    found = {}  # type: Dict[str, str]
    for setting in root.iter("setting"):
        setting_id = setting.get("id")
        if setting_id in wanted and setting_id not in found and setting.get("default") != "true":
            value = _xml_value(setting)
            if value.strip():
                found[setting_id] = value
    return found


def _indent(element: ET.Element, level: int = 0) -> None:
    """One element per line. Only whitespace between elements changes, never a value."""
    pad = "\n" + "    " * level
    if len(element):
        if not (element.text or "").strip():
            element.text = pad + "    "
        for child in element:
            _indent(child, level + 1)
            if not (child.tail or "").strip():
                child.tail = pad + "    "
        if not (element[-1].tail or "").strip():
            element[-1].tail = pad
    if level == 0:
        element.tail = "\n"


def _serialize(root: ET.Element) -> bytes:
    _indent(root)
    return _DECLARATION + ET.tostring(root, encoding="unicode").encode("utf-8")


def scrub_settings_xml(data: bytes, setting_ids: Iterable[str]) -> bytes:
    """settings.xml with every listed <setting> element removed.

    Returns the input untouched when there is nothing to remove. Raises KeepmapError for unusable XML.
    """
    unwanted = set(setting_ids)
    root = _parse_xml(data, "settings.xml")
    parents = {child: parent for parent in root.iter() for child in parent}
    doomed = [s for s in root.iter("setting") if s.get("id") in unwanted and s in parents]
    if not doomed:
        return data
    for setting in doomed:
        parents[setting].remove(setting)
    return _serialize(root)


# ---- db stores -------------------------------------------------------------------------------------


def _quote(name: str) -> str:
    """A table or column name for SQL. load_keepmap has already checked it; a hand-built KeepEntry is checked here.

    Square brackets, not double quotes: SQLite reads a double-quoted name that is not a column as a string, so a
    database of another layout would give the column's name as a value instead of "no such column".
    """
    if not _SQL_NAME.match(name):
        raise KeepmapError("invalid SQL name %r" % (name,))
    return "[%s]" % name


def _is_corrupt_database(exc: sqlite3.Error) -> bool:
    """True when the file's own content is damaged ("file is not a database", "database disk image is malformed").

    Locked, cannot-open, disk-full and I/O errors are OperationalError (or another subclass), never this.
    """
    return type(exc) is sqlite3.DatabaseError and any(text in str(exc) for text in ("not a database", "malformed"))


def _is_other_layout(exc: sqlite3.Error) -> bool:
    """True when the database opened but has not the table or columns the keepmap names (another addon version)."""
    return isinstance(exc, sqlite3.OperationalError) and any(
        text in str(exc) for text in ("no such table", "no such column")
    )


def _has_table(conn: sqlite3.Connection, table: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone() is not None


def _db_filled(path: str, entry: KeepEntry) -> Dict[str, str]:
    """id -> value for the listed settings whose value is set and differs from the default column."""
    table, key, value, default = (_quote(n) for n in (entry.table, entry.key, entry.value, entry.default))
    marks = ",".join("?" * len(entry.settings))
    try:
        with closing(sqlite3.connect(path)) as conn:
            if not _has_table(conn, entry.table):
                return {}
            rows = conn.execute(
                "SELECT %s, %s, %s FROM %s WHERE %s IN (%s)" % (key, value, default, table, key, marks),
                list(entry.settings),
            ).fetchall()
    except sqlite3.Error as exc:
        message = "%s: cannot read the settings database: %s" % (entry.addon_id, exc)
        if _is_corrupt_database(exc) or _is_other_layout(exc):
            raise KeepmapError(message)
        raise StoreUnreadableError(message)  # locked, cannot be opened, I/O: the logins may still be in there
    return {
        setting_id: val if isinstance(val, str) else str(val)
        for setting_id, val, dflt in rows
        if val is not None and val != "" and val != dflt
    }


def _db_filled_from_bytes(data: bytes, entry: KeepEntry, tmp_dir: Optional[str]) -> Dict[str, str]:
    workdir = tempfile.mkdtemp(prefix="vagval-", dir=tmp_dir)
    try:
        path = os.path.join(workdir, "settings.db")
        with open(path, "wb") as fh:
            fh.write(data)
        return _db_filled(path, entry)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def scrub_settings_db(path: str, entry: KeepEntry) -> None:
    """Set every listed setting in the database at path back to its default column. Raises KeepmapError when that cannot be done.

    The old values are also wiped from the file itself: an UPDATE alone leaves a long value behind on freed
    pages, readable in the published zip.
    """
    if not os.path.isfile(path):  # sqlite would quietly create an empty database
        raise KeepmapError("%s: no settings database at %s" % (entry.addon_id, path))
    table, key, value, default = (_quote(n) for n in (entry.table, entry.key, entry.value, entry.default))
    marks = ",".join("?" * len(entry.settings))
    try:
        with closing(sqlite3.connect(path)) as conn:
            if _has_table(conn, entry.table):
                conn.execute("PRAGMA secure_delete = ON")  # zero freed content instead of leaving it in the file
                conn.execute(
                    "UPDATE %s SET %s = %s WHERE %s IN (%s)" % (table, value, default, key, marks), list(entry.settings)
                )
                conn.commit()
                conn.execute("VACUUM")  # rebuild the file without the freed pages
    except sqlite3.Error as exc:
        raise KeepmapError("%s: cannot scrub the settings database: %s" % (entry.addon_id, exc))


# ---- find ------------------------------------------------------------------------------------------


def _filled_in_member(entry: KeepEntry, relative: str, data: bytes, tmp_dir: Optional[str]) -> Set[str]:
    """Setting ids (file names for a file store) of one store file that hold a login."""
    if entry.store == "file":
        return {relative} if data else set()
    if entry.store == "xml":
        return set(_xml_filled(_parse_xml(data, "%s settings.xml" % entry.addon_id), entry.settings))
    return set(_db_filled_from_bytes(data, entry, tmp_dir))


def find_filled(
    names: List[str], read: Callable[[str], bytes], km: KeepMap, tmp_dir: Optional[str] = None
) -> List[str]:
    """The logins a set of files holds, as sorted "addon_id:setting" entries.

    names are relative POSIX member names (a zip's, or a profile's); read(name) returns a member's bytes. A
    login store whose file cannot be parsed raises KeepmapError instead of passing as empty: this is the check
    that keeps credentials out of a published build. Members match case-insensitively, as Windows and Android
    file systems do. tmp_dir is where a database member is copied to be opened (default: the system temp folder).
    """
    by_lower = {}  # type: Dict[str, List[str]]
    for name in names:
        by_lower.setdefault(name.lower(), []).append(name)
    found = set()  # type: Set[str]
    for entry in km.values():
        if entry.store == "xml":
            relatives = ["settings.xml"]
        elif entry.store == "db":
            relatives = [entry.db]
        else:
            relatives = list(entry.files)
        for relative in relatives:
            for member in by_lower.get(_member(entry, relative).lower(), ()):
                for setting in _filled_in_member(entry, relative, read(member), tmp_dir):
                    found.add("%s:%s" % (entry.addon_id, setting))
    return sorted(found)


# ---- collect ---------------------------------------------------------------------------------------


def _collect_entry(fs: FS, home: str, entry: KeepEntry, skipped: Optional[List[str]]) -> Dict[str, str]:
    if entry.store == "file":
        files = {}
        for name in entry.files:
            path = _path(home, entry, name)
            if fs.exists(path) and fs.size(path) > 0:
                data = fs.read_bytes(path)
                if data:
                    files[name] = base64.b64encode(data).decode("ascii")
        return files
    path = _path(home, entry, "settings.xml" if entry.store == "xml" else entry.db)
    if not fs.exists(path):
        return {}
    try:
        if entry.store == "xml":
            return _xml_filled(_parse_xml(fs.read_bytes(path), "settings.xml"), entry.settings)
        return _db_filled(path, entry)
    except StoreUnreadableError:
        raise  # the logins may still be there; the caller must not carry on to wipe them
    except KeepmapError as exc:
        # The content cannot be used, so there is nothing to save; unlike find_filled this must not stop an install.
        if skipped is not None:
            reason = str(exc)
            prefix = entry.addon_id + ": "
            skipped.append(prefix + (reason[len(prefix):] if reason.startswith(prefix) else reason))
        return {}


def collect_logins(fs: FS, home: str, km: KeepMap, skipped: Optional[List[str]] = None) -> SavedLogins:
    """The logins the device holds right now, to restore after an install; stores that hold none are left out.

    A store whose content cannot be used is skipped, only that addon's: unparseable XML, a file that is not a
    database or is malformed, or a database laid out differently from what the keepmap says (another version of
    the addon). Each one is appended to skipped, when given, as "<addon id>: <reason>". A store that cannot be read
    for any other reason raises, so the caller does not wipe logins it failed to read: StoreUnreadableError for a
    database that is locked or cannot be opened, OSError for an I/O error from fs.
    A db store is opened with sqlite3 at its real path, so home must be a real path when the keepmap has db entries.
    """
    saved = {}  # type: SavedLogins
    for entry in km.values():
        values = _collect_entry(fs, home, entry, skipped)
        if values:
            saved[entry.addon_id] = values
    return saved


# ---- restore ---------------------------------------------------------------------------------------


def merge_settings_xml(existing: Optional[bytes], values: Dict[str, str]) -> bytes:
    """An addon's settings.xml (existing; None when there is none) with each of values set: an existing
    <setting id> loses its default="true" mark and gets the value (in its value= attribute when it has one), a
    missing one is added. A corrupt or empty file is replaced by a new <settings version="2">, since Kodi would not
    read it either."""
    root = None  # type: Optional[ET.Element]
    if existing is not None:
        try:
            root = _parse_xml(existing, "settings.xml")
        except KeepmapError:
            root = None
    if root is None:
        root = ET.Element("settings", {"version": "2"})
    found = {}  # type: Dict[str, List[ET.Element]]
    for setting in root.iter("setting"):
        found.setdefault(setting.get("id", ""), []).append(setting)
    for setting_id, value in values.items():
        elements = found.get(setting_id)
        if not elements:
            ET.SubElement(root, "setting", {"id": setting_id}).text = value
            continue
        for setting in elements:
            setting.attrib.pop("default", None)
            if "value" in setting.attrib:
                setting.set("value", value)
            else:
                setting.text = value
    return _serialize(root)


def _restore_xml(fs: FS, home: str, entry: KeepEntry, items: Dict[str, str]) -> Dict[str, str]:
    path = _path(home, entry, "settings.xml")
    fs.write_bytes(path, merge_settings_xml(fs.read_bytes(path) if fs.exists(path) else None, items))
    return {}


def _restore_db(fs: FS, home: str, entry: KeepEntry, items: Dict[str, str]) -> Dict[str, str]:
    """Applies what it can; returns the settings still waiting for the addon to create its database or row."""
    path = _path(home, entry, entry.db)
    if not fs.exists(path):
        return dict(items)
    table, key, value = (_quote(n) for n in (entry.table, entry.key, entry.value))
    waiting = {}  # type: Dict[str, str]
    try:
        with closing(sqlite3.connect(path)) as conn:
            if not _has_table(conn, entry.table):
                return dict(items)
            for setting_id, setting_value in items.items():
                cursor = conn.execute(
                    "UPDATE %s SET %s = ? WHERE %s = ?" % (table, value, key), (setting_value, setting_id)
                )
                if cursor.rowcount == 0:  # the addon has not created this row yet
                    waiting[setting_id] = setting_value
            conn.commit()
    except sqlite3.Error:
        return dict(items)  # locked or damaged: nothing was committed, try again later
    return waiting


def _restore_files(fs: FS, home: str, entry: KeepEntry, items: Dict[str, str]) -> Dict[str, str]:
    for name, encoded in items.items():
        try:
            data = base64.b64decode(encoded.encode("ascii"), validate=True)
        except ValueError:  # not base64; no retry would ever fix it
            continue
        if data:
            fs.write_bytes(_path(home, entry, name), data)
    return {}


def restore_logins(fs: FS, home: str, saved: SavedLogins, km: KeepMap) -> SavedLogins:
    """Write saved logins back; returns what could not be applied yet (a db store whose database or row is not there).

    Only what the keepmap lists is applied: unknown addons, settings and files in saved are dropped, as are
    file values that are not valid base64. xml and file stores are always applied (the file is created); a corrupt
    settings.xml is replaced. saved is not modified. A db store needs home to be a real path (see collect_logins).
    """
    pending = {}  # type: SavedLogins
    for entry in km.values():
        listed = entry.files if entry.store == "file" else entry.settings
        values = saved.get(entry.addon_id)
        items = {k: v for k, v in values.items() if k in listed and isinstance(v, str)} if isinstance(values, dict) else {}
        if not items:
            continue
        if entry.store == "xml":
            waiting = _restore_xml(fs, home, entry, items)
        elif entry.store == "db":
            waiting = _restore_db(fs, home, entry, items)
        else:
            waiting = _restore_files(fs, home, entry, items)
        if waiting:
            pending[entry.addon_id] = waiting
    return pending


# ---- logins in a preset ----------------------------------------------------------------------------


def _listed(addon_id: str, km: KeepMap) -> Set[str]:
    entry = km.get(addon_id)
    return set(entry.settings) if entry is not None else set()


def _looks_like_a_login(setting_id: str, value: str) -> bool:
    """True when the id names some kind of login and the value is not true/false or a number (blank counts)."""
    return bool(_SUSPECT_SETTING_ID.search(setting_id)) and not _NOT_A_LOGIN_VALUE.match(value.strip())


def without_logins(addon_id: str, values: PresetValues, km: KeepMap) -> Dict[str, Union[str, bool]]:
    """values without what could be a login of that addon: what a preset may write into the addon's settings (a
    layout never overwrites or blanks a login). Skipped: every setting id the keepmap lists for the addon, and every
    id that names some kind of login (as credential_problems sees it) unless its value is true/false or a number,
    blank values included. A true/false (bool) value is never a login and always stays."""
    listed = _listed(addon_id, km)
    return {
        k: v for k, v in values.items()
        if isinstance(v, bool) or (k not in listed and not _looks_like_a_login(k, v))
    }  # fmt: skip


def credential_problems(addon_id: str, values: PresetValues, km: KeepMap) -> List[str]:
    """The settings of one addon in values that hold a login, as sorted "addon_id:setting" entries (never a value):
    every id the keepmap lists for the addon with a value that is not blank, and every id that names some kind of
    login (token, secret, passw, apikey / api_key / api.key / api-key, auth, refresh, cookie, session, or pass as a
    whole word between dots, dashes or underscores; any case) whose value is not blank, not true/false and not a
    number."""
    listed = _listed(addon_id, km)
    found = []  # type: List[str]
    for setting_id, value in values.items():
        if isinstance(value, bool) or not value.strip():
            continue
        if setting_id in listed or _looks_like_a_login(setting_id, value):
            found.append("%s:%s" % (addon_id, setting_id))
    return sorted(found)
