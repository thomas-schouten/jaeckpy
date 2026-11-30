# Archiv

Alter oder ersetzter Code. Wird nicht mehr gepflegt und ist nicht Teil des Pakets `jaeckpy`;
nur zum Nachschlagen aufbewahrt.

| Datei | Ersetzt durch |
|---|---|
| `jfunc.py` | `jaeckpy.GWData.GroundwaterData` (früher `gw_data.py` / `py_logger.py`) |
| `241049_plot_GWSP_jfunc.py` | `scripts/projects/241049_plot_GWSP.py` |
| `plot_pump_test.py` | `jaeckpy.GWData.PumpTestFitting` |
| `polygonise_hangmuren.py` | `scripts/hangmuren/digitise_hangmuren.py` + `jaeckpy.Geo` |
| `polygonise_raster.py` | `scripts/hangmuren/digitise_hangmuren.py` + `jaeckpy.Geo` |
| `download_swisstlm3d.py` | funktionierte nicht; swissTLM3D direkt bei swisstopo herunterladen |
| `geocode.py` | `jaeckpy.Maps.geocode` |
| `print_maps_zh.py`, `capture_script.py` | `jaeckpy.Maps.PrintClient`, `jaeckpy.Maps.load_print_template` (Duplikate) |
| `clean_template.py` | leer |
| `Untitled-1.py` | fast identisch mit `scripts/geo/xlsx2geojson.py` |
| `generate_gis_folder.txt` | `jaeckpy.func.make_gis_folder` |
