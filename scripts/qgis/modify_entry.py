layer = iface.activeLayer()
with edit(layer):
    for feature in layer.getFeatures():
        if feature["Kategorie"] == "Gefahrenquelle Steinschlag":
            feature["Kategorie"] = "St"
            layer.updateFeature(feature)