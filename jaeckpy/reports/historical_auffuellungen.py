"""
historical_auffuellungen.py
=============================
künstliche Auffüllungen / Oberflächenschichten is excluded from the static
Untergrund_vorlage.docx lookup (per instruction: this category is too
materially diverse for one generic template row). Instead, matching for
this category is done directly against historical Jäckli project data —
the actual material descriptions and reported Baugrundwerte from past
Tabelle 2s.

Extend this list whenever a new project's Tabelle 2 + Auffüllungen
material descriptions become available (e.g. from a new
Baugrundwerte_gesamt PDF). Each entry is one historically reported row.
"""

# Each entry: (material_desc, raumlast, kohaesion(extr,mean) or None,
#              phi(extr,mean), me(extr,mean) or None, me_prime(extr,mean) or None)
HISTORICAL_AUFFUELLUNGEN = [
    {
        "desc": "leicht (tonig-)siltiger Sand, wenig Kies",
        "raumlast": 19, "kohaesion": (0, 0), "phi": (26, 28),
        "me": None, "me_prime": None,
        "source": "Freihofstrasse 12a, Küsnacht",
    },
    {
        "desc": "leicht siltiger Kies, viel Sand",
        "raumlast": 20, "kohaesion": (0, 0), "phi": (30, 32),
        "me": None, "me_prime": None,
        "source": "Freihofstrasse 12a, Küsnacht",
    },
    {
        "desc": "siltig-sandig",
        "raumlast": 19, "kohaesion": (0, 0), "phi": (25, 27),
        "me": None, "me_prime": None,
        "source": "Plattenstrasse 48, Horgen",
    },
    {
        "desc": "sandig-kiesig",
        "raumlast": 19.5, "kohaesion": (0, 0), "phi": (28, 30),
        "me": None, "me_prime": None,
        "source": "Plattenstrasse 48, Horgen",
    },
    {
        "desc": "tonig-siltig",
        "raumlast": 19, "kohaesion": (1, 3), "phi": (23, 25),
        "me": None, "me_prime": None,
        "source": "Frohalpstrasse 91, Zürich-Wollishofen",
    },
    {
        "desc": "siltig-sandig",
        "raumlast": 19, "kohaesion": (0, 0), "phi": (25, 27),
        "me": None, "me_prime": None,
        "source": "Frohalpstrasse 91, Zürich-Wollishofen",
    },
    {
        "desc": "tonig-siltiger Sand mit Kies",
        "raumlast": 19, "kohaesion": (0, 2), "phi": (25, 27),
        "me": None, "me_prime": None,
        "source": "Mühlegasse 6, Wangen-Brüttisellen",
    },
    {
        "desc": "tonig-siltiger Sand und Kies",
        "raumlast": 19.5, "kohaesion": (0, 0), "phi": (26, 28),
        "me": None, "me_prime": None,
        "source": "Leimbachstrasse 36, Zürich-Leimbach",
    },
    {
        "desc": "toniger Silt bis siltiger Ton mit Sand",
        "raumlast": 19, "kohaesion": (1, 3), "phi": (23, 25),
        "me": None, "me_prime": None,
        "source": "Leimbachstrasse 36, Zürich-Leimbach",
    },
]
