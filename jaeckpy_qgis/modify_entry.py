layer = iface.activeLayer()
with edit(layer):
    for feature in layer.getFeatures():
        if feature["code"] == "G-Fels-gr":
            feature["code"] = "Bl-ak"
            layer.updateFeature(feature)