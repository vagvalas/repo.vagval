"""Menu texts in both languages.

Kodi's own strings.po always follows the language of Kodi. These follow the add-on's
setting, so the menus never end up in a different language than the list names.
"""
TEXTS = {
    "all_lists": ("All lists", "Όλες οι λίστες"),
    "by_genre": ("Lists by genre", "Λίστες ανά είδος"),
    "pick_genres": ("Combine genres", "Συνδυασμός ειδών"),
    "all_with": ("All movies and shows: {}", "Όλες οι ταινίες και σειρές: {}"),
    "top_with": ("The {} most popular: {}", "Οι {} πιο δημοφιλείς: {}"),
    "settings": ("Settings", "Ρυθμίσεις"),
    "open_with": ("Open with...", "Άνοιγμα με..."),
    "trailer": ("Trailer", "Τρέιλερ"),
    "views": ("Set up views", "Ρύθμιση προβολών"),
    "view_lists": ("Lists", "Λίστες"),
    "view_movies": ("Movies in a list", "Ταινίες μέσα σε λίστα"),
    "view_tvshows": ("Shows in a list", "Σειρές μέσα σε λίστα"),
    "view_menu": ("Menus", "Μενού"),
    "view_default": ("skin default", "προεπιλογή του skin"),
    "view_keep": ("Pick a view in the side menu, then press here to keep it",
                  "Διάλεξε προβολή από το πλαϊνό μενού και πάτα εδώ για να την κρατήσεις"),
    "view_kept": ("Kept \"{}\" for: {}", "Κρατήθηκε «{}» για: {}"),
    "view_unknown": ("Could not read the view. Close the side menu and press the first item.",
                     "Δεν βρέθηκε η προβολή. Κλείσε το πλαϊνό μενού και πάτα το πρώτο στοιχείο."),
    "views_forgotten": ("Kept views forgotten", "Οι αποθηκευμένες προβολές ξεχάστηκαν"),
    "find_lists": ("Search lists", "Αναζήτηση λίστας"),
    "find_titles": ("Search movies and shows", "Αναζήτηση ταινίας ή σειράς"),
    "lists_for": ("Lists: {}", "Λίστες: {}"),
    "titles_for": ("Search: {}", "Αναζήτηση: {}"),
    "no_results": ("Nothing found for \"{}\"", "Δεν βρέθηκε τίποτα για «{}»"),
    "votes": ("votes", "ψήφοι"),
    "directed": ("Directed by {}", "Σκηνοθεσία: {}"),
    "no_player": ("Install Umbrella, Red Light or Fen Light+ to open titles.",
                  "Για να ανοίγουν οι τίτλοι, εγκατάστησε το Umbrella, το Red Light ή το Fen Light+."),
    "cannot_open": ("None of your add-ons can open this one. Single episodes and video games cannot be opened from a list, "
                    "and some titles only open in Umbrella.",
                    "Κανένα από τα πρόσθετά σου δεν μπορεί να το ανοίξει. Τα μεμονωμένα επεισόδια και τα βιντεοπαιχνίδια δεν "
                    "ανοίγουν από τη λίστα, και κάποιοι τίτλοι ανοίγουν μόνο στο Umbrella."),
}
GENRES = {
    "Action": "Δράση", "Adventure": "Περιπέτεια", "Animation": "Κινούμενα σχέδια", "Biography": "Βιογραφία",
    "Comedy": "Κωμωδία", "Crime": "Έγκλημα", "Documentary": "Ντοκιμαντέρ", "Drama": "Δράμα", "Family": "Οικογενειακές",
    "Fantasy": "Φαντασία", "Film-Noir": "Φιλμ νουάρ", "Game-Show": "Τηλεπαιχνίδι", "History": "Ιστορικές", "Horror": "Τρόμος",
    "Music": "Μουσική", "Musical": "Μιούζικαλ", "Mystery": "Μυστήριο", "News": "Ειδήσεις", "Reality-TV": "Ριάλιτι",
    "Romance": "Ρομάντζο", "Sci-Fi": "Επιστημονική φαντασία", "Short": "Μικρού μήκους", "Sport": "Αθλητικά",
    "TV shows": "Σειρές", "Talk-Show": "Τοκ σόου", "Thriller": "Θρίλερ", "War": "Πόλεμος", "Western": "Γουέστερν",
    "Adult": "Ενηλίκων",
}


def wants_greek(setting, kodi_language):
    """setting: 0 follows Kodi, 1 English, 2 Greek. kodi_language is the two-letter code, e.g. "el"."""
    return setting == 2 or (setting == 0 and kodi_language == "el")


class Texts:
    def __init__(self, greek):
        self.greek = greek

    def __call__(self, name, *values):
        return TEXTS[name][self.greek].format(*values)

    def genre(self, name):
        return GENRES.get(name, name) if self.greek else name
