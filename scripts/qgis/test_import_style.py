from qgis.core import QgsStyle

STYLE_PATH = r"\\jaeckli.local\dfs\Mitarbeiter\Proj\CH\ZH\_ZH\241023 Revision GK Greifensee\G_GIS\03_Geometrie\Symbolbaukasten KdP\QGIS\Phaenomene.xml"

default_style = QgsStyle.defaultStyle()

print("File exists:", os.path.exists(STYLE_PATH))
print("File size:",   os.path.getsize(STYLE_PATH) if os.path.exists(STYLE_PATH) else "N/A")
print("Absolute path:", os.path.abspath(STYLE_PATH))

# # Check return value — True means success, False means it failed
success = default_style.importXml(STYLE_PATH)
print("Import success:", success)

# If it failed, check what's already in the style
print("Existing symbols:", default_style.symbolNames())