from qgis.core import QgsProject

for layer in QgsProject.instance().mapLayers().values():
    renderer = layer.renderer()
    if renderer is None or renderer.type() != "RuleRenderer":
        continue
    print(f"\nLayer: {layer.name()}")
    for rule in renderer.rootRule().children():
        sym = rule.symbol()
        if sym is None:
            continue
        
        if rule.label() != "G-Fels-kl":
            continue 
            
        print(f"  Rule: {rule.label()}")
        sl = sym.symbolLayer(0)
        print(f"    Outer layer type: {sl.layerType()}")
        if hasattr(sl, 'subSymbol') and sl.subSymbol():
            sub_sl = sl.subSymbol().symbolLayer(0)
            print(f"    Sub layer type: {sub_sl.layerType()}")
            print(f"    Stroke colour: {sub_sl.strokeColor().name()}")
            print(f"    Fill colour:   {sub_sl.color().name()}")