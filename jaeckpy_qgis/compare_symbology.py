from qgis.core import QgsStyle
import base64

default_style = QgsStyle.defaultStyle()

svgs = {}
for symbol_name in ["G-Fels-kl", "G-Fels-gr"]:
    symbol = default_style.symbol(symbol_name)
    if symbol is None:
        print(f"{symbol_name}: NOT FOUND")
        continue

    sl = symbol.symbolLayer(0).subSymbol().symbolLayer(0)
    raw = sl.path()
    b64 = raw.replace("base64:", "")
    svgs[symbol_name] = base64.b64decode(b64).decode("utf-8")

if len(svgs) == 2:
    if svgs["G-Fels-kl"] == svgs["G-Fels-gr"]:
        print("SVGs are IDENTICAL")
    else:
        # Find what's different
        for i, (a, b) in enumerate(zip(svgs["G-Fels-kl"], svgs["G-Fels-gr"])):
            if a != b:
                print(f"First difference at char {i}:")
                print(f"  G-Fels-kl: ...{svgs['G-Fels-kl'][i-20:i+20]}...")
                print(f"  G-Fels-gr: ...{svgs['G-Fels-gr'][i-20:i+20]}...")
                break