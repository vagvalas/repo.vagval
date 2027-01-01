"""Read-only access to the bundled lists. No Kodi imports, so it can be tested anywhere."""
import sqlite3
import unicodedata
from pathlib import Path

DB = Path(__file__).resolve().parents[1] / "lists.db"
TITLE = ("t.imdb, t.title, t.year, t.kind, t.rating, t.votes, t.minutes, t.genres, t.directors, "
         "t.tmdb, t.title_el, t.plot, t.plot_el, t.poster, t.trailer")
SEARCH_LIMIT = 200
COMBINED_LIMIT = 1000
# a list is filed under a genre when this share of its titles has it ...
MAIN_GENRE = 0.6
# ... and is found by a combination when each of the genres has at least this share
IN_COMBINATION = 0.25


def search_key(text):
    return "".join(c for c in unicodedata.normalize("NFKD", text.casefold()) if not unicodedata.combining(c))


def _like(word):
    for char in "\\%_":
        word = word.replace(char, "\\" + char)
    return f"%{word}%"


class Store:
    def __init__(self, greek=False, path=DB):
        self.name = "name_el" if greek else "name"
        # immutable: the file ships with the add-on, so SQLite must not try to lock or write next to it
        self.db = sqlite3.connect(Path(path).as_uri() + "?mode=ro&immutable=1", uri=True)
        self.db.row_factory = sqlite3.Row
        self.db.create_function("fold", 1, search_key, deterministic=True)

    def _all(self, sql, *args):
        return [dict(row) for row in self.db.execute(sql, args)]

    def lists(self, genre=None):
        sql = f"SELECT id, {self.name} AS name, titles FROM lists"
        if genre:
            return self._all(f"{sql} WHERE id IN (SELECT list_id FROM genres WHERE genre = ? AND share >= {MAIN_GENRE}) "
                             f"ORDER BY fold({self.name})", genre)
        return self._all(f"{sql} ORDER BY fold({self.name})")

    def genres(self):
        return self._all(f"SELECT genre, count(*) AS lists FROM genres WHERE share >= {MAIN_GENRE} GROUP BY genre ORDER BY genre")

    def genres_to_combine(self):
        return [row["genre"] for row in self._all("SELECT genre FROM genre_names ORDER BY genre")]

    def lists_with(self, genres):
        """Lists that hold a fair share of every one of the genres, the best mix first."""
        marks = ",".join("?" * len(genres))
        return self._all(f"SELECT l.id, l.{self.name} AS name, l.titles FROM lists l JOIN genres g ON g.list_id = l.id "
                         f"WHERE g.genre IN ({marks}) AND g.share >= {IN_COMBINATION} GROUP BY l.id "
                         f"HAVING count(*) = {len(genres)} ORDER BY min(g.share) DESC", *genres)

    def titles_with(self, genres):
        """(titles, how many there are): from all lists, the most popular first."""
        where = " AND ".join("t.kind = 'show'" if g == "TV shows" else "', ' || t.genres || ', ' LIKE ?" for g in genres)
        values = [f"%, {g}, %" for g in genres if g != "TV shows"]
        total = self.db.execute(f"SELECT count(*) FROM titles t WHERE {where}", values).fetchone()[0]
        return self._all(f"SELECT {TITLE} FROM titles t WHERE {where} ORDER BY t.votes DESC LIMIT {COMBINED_LIMIT}",
                         *values), total

    def title(self, imdb):
        rows = self._all(f"SELECT {TITLE} FROM titles t WHERE t.imdb = ?", imdb)
        return rows[0] if rows else None

    def list_name(self, list_id):
        row = self.db.execute(f"SELECT {self.name} AS name FROM lists WHERE id = ?", (list_id,)).fetchone()
        return row["name"] if row else ""

    def titles(self, list_id):
        return self._all(f"SELECT {TITLE} FROM items i JOIN titles t ON t.imdb = i.imdb WHERE i.list_id = ? "
                         "ORDER BY i.position", list_id)

    def find_lists(self, query):
        """Searches the names in both languages, whichever one is shown."""
        words = search_key(query).split()
        if not words:
            return []
        where = " AND ".join(["fold(name || ' ' || name_el) LIKE ? ESCAPE '\\'"] * len(words))
        return self._all(f"SELECT id, {self.name} AS name, titles FROM lists WHERE {where} ORDER BY fold({self.name})", *map(_like, words))

    def find_titles(self, query):
        words = search_key(query).split()
        if not words:
            return []
        where = " AND ".join(["t.key LIKE ? ESCAPE '\\'"] * len(words))
        return self._all(f"SELECT {TITLE} FROM titles t WHERE {where} ORDER BY t.votes DESC LIMIT {SEARCH_LIMIT}",
                         *map(_like, words))
