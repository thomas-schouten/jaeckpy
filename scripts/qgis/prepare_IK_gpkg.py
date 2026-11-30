from osgeo import ogr, osr

gpkg_path = r"//jaeckli.local/dfs/Mitarbeiter/Proj/CH/ZH/_ZH/241023 Revision GK Greifensee/G_GIS/03_Geometrie/241023_Intensitaetskarten_Greifensee_TEST.gpkg"

PROCESSES   = ["Hm", "St", "Rs", "Rp"]
RECURRENCES = [30, 100, 300, 1000]
EPSG        = 2056

ds = ogr.Open(gpkg_path, update=1)

# Delete all existing layers
for i in range(ds.GetLayerCount() - 1, -1, -1):
    ds.DeleteLayer(i)

srs = osr.SpatialReference()
srs.ImportFromEPSG(EPSG)

# Field definitions per layer type
RECURRENCE_FIELDS = [
    ("pq_id",        ogr.OFTInteger),
    ("p_typ",        ogr.OFTInteger),
    ("diagonalfeld", ogr.OFTInteger),
    ("change_date",  ogr.OFTString),
]

RP_FIELDS = [
    ("pq_id",       ogr.OFTInteger),
    ("int",         ogr.OFTInteger),
    ("change_date", ogr.OFTString),
]

for process in PROCESSES:
    recurrences = [None] if process == "Rp" else RECURRENCES
    for rec in recurrences:
        layer_name = f"{process}_ik" if rec is None else f"{process}_ik{rec}"
        layer = ds.CreateLayer(layer_name, srs=srs, geom_type=ogr.wkbPolygon)

        fields = RP_FIELDS if process == "Rp" else RECURRENCE_FIELDS + [
            (f"int_{rec}", ogr.OFTInteger)
        ]

        for field_name, field_type in fields:
            layer.CreateField(ogr.FieldDefn(field_name, field_type))

        print(f"Created: {layer_name} with fields {[f[0] for f in fields]}")

ds = None
print("Done.")