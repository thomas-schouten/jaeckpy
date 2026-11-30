"""
Static reference table from Untergrund_vorlage.docx (Tabelle 2).
Each row: material description + per-parameter (extreme, mean) tuples,
matching the template's '(Xextr) Xm' notation, e.g. "(10) 15" -> (10, 15).
None = '-' (not applicable, e.g. ME for non-cohesive surface layers)
"""

TEMPLATE_TABLE = {
    "Oberflächenschichten": [
        {
            "desc": "toniger Silt/Feinsand",
            "raumlast": 19,
            "kohaesion": (2, 5), "phi": (25, 27),
            "me": None, "me_prime": None,
        },
    ],
    "Verlandungssedimente": [
        {
            "desc": "toniger Silt bis siltiger Ton mit Sand und Kies",
            "raumlast": 19,
            "kohaesion": (3, 5), "phi": (22, 24),
            "me": (5, 5), "me_prime": (15, 15),
        },
        {
            "desc": "Torf",
            "raumlast": 14,
            "kohaesion": (0, 0), "phi": (19, 21),
            "me": (0.5, 2), "me_prime": (5, 5),
        },
    ],
    "Schotter": [
        {
            "desc": "siltig-sandiger Kies",
            "raumlast": 21,
            "kohaesion": (1, 3), "phi": (36, 38),
            "me": (45, 50), "me_prime": (150, 150),
            "note": "a) scheinbare Kohäsion infolge natürlicher Bodenfeuchtigkeit",
        },
        {
            "desc": "sandiger Kies, dicht gelagert",
            "raumlast": 21,
            "kohaesion": (4, 8), "phi": (37, 39),
            "me": (50, 80), "me_prime": (250, 250),
            "note": "b) technische Kohäsion infolge hoher Lagerungsdichte",
        },
        {
            "desc": "Sand",
            "raumlast": 20,
            "kohaesion": (2, 4), "phi": (30, 32),
            "me": (20, 30), "me_prime": (60, 60),
            "note": "a) scheinbare Kohäsion infolge natürlicher Bodenfeuchtigkeit",
        },
    ],
    "tonig-siltige Seeablagerungen": [
        {
            "desc": "toniger Silt bis siltiger Ton, z.T. vereinzelt Kies",
            "raumlast": 19,
            "kohaesion": (3, 5), "phi": (23, 25),
            "me": (5, 8), "me_prime": (25, 25),
            "note": "su = 30-50 kN/m² (undrainierte Scherfestigkeit)",
        },
    ],
    "Moräne": [
        {
            "desc": "toniger Silt/Feinsand mit Kies, Steinen, Blöcken, aufgelockert",
            "raumlast": 20,
            "kohaesion": (3, 5), "phi": (29, 31),
            "me": (25, 30), "me_prime": (90, 90),
            "lagerungsdichte": ["sehr locker", "locker"],
        },
        {
            "desc": "toniger Silt/Feinsand mit Kies, Steinen, Blöcken, dicht gelagert",
            "raumlast": 22,
            "kohaesion": (10, 15), "phi": (30, 32),
            "me": (50, 70), "me_prime": (200, 200),
            "lagerungsdichte": ["mitteldicht", "dicht", "sehr dicht"],
        },
    ],
    "Molasse": [
        {
            "desc": "verwitterter Mergel und Sandstein",
            "raumlast": 23,
            "kohaesion": (10, 20), "phi": (29, 31),
            "me": (60, 80), "me_prime": (240, 240),
            "note": "*) in mergeliger Schichtfuge: phi'=15°, c'=0",
        },
        {
            "desc": "verwitterter Mergel",
            "raumlast": 23,
            "kohaesion": None, "phi": None,
            "me": None, "me_prime": None,
            "note": "c) in horizontalen Schichtflächen Null; d) Extremfälle 10-14°",
        },
        {
            "desc": "verwitterter Sandstein",
            "raumlast": 24,
            "kohaesion": None, "phi": None,
            "me": None, "me_prime": None,
        },
        {
            "desc": "unverwitterter Mergel",
            "raumlast": 24,
            "kohaesion": None, "phi": None,
            "me": None, "me_prime": None,
        },
        {
            "desc": "unverwitterter Sandstein",
            "raumlast": 25,
            "kohaesion": None, "phi": None,
            "me": None, "me_prime": None,
        },
        {
            "desc": "unverwitterter Mergel und Sandstein",
            "raumlast": 25,
            "kohaesion": None, "phi": None,
            "me": "praktisch inkompressibel", "me_prime": "praktisch inkompressibel",
        },
    ],
}

# Synonyms: layer labels as they appear in Rammdiagramme -> template category
CATEGORY_SYNONYMS = {
    "oberflächenschichten": "Oberflächenschichten",
    "künstliche auffüllungen": "Oberflächenschichten",
    "künstliche auffüllungen / oberflächenschichten": "Oberflächenschichten",
    "gehängeablagerungen": "Oberflächenschichten",
    "künstliche auffüllungen / gehängeablagerungen": "Oberflächenschichten",
    "schwemmsedimente": "Verlandungssedimente",
    "verlandungssedimente": "Verlandungssedimente",
    "nacheiszeitliche seeablagerungen": "tonig-siltige Seeablagerungen",
    "seeablagerungen": "tonig-siltige Seeablagerungen",
    "bachschutt": "Schotter",
    "schotter": "Schotter",
    "moräne": "Moräne",
    "verschwemmte moräne": "Moräne",
    "moräne / verwitterte molasse": "Moräne",
    "molasse": "Molasse",
    "verwitterte molasse": "Molasse",
    "unverwitterte molasse": "Molasse",
    "mutmassliche unverwitterte molasse": "Molasse",
    "obere süsswassermolasse": "Molasse",
}
