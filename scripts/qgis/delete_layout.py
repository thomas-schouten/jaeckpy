manager = QgsProject.instance().layoutManager()

layout_name = "A3_Landscape"

for layout in manager.printLayouts():
    if layout.name() == layout_name:
        manager.removeLayout(layout)
        print(f"Deleted layout: {layout_name}")