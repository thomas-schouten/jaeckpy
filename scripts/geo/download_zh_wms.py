# %%
"""Download a ZH WMS layer as a local GeoTIFF. Run on your own machine."""
from osgeo import gdal
# gdal.UseExceptions()

# %%
cap = "WMS:https://wms.zh.ch/OGDAwelWBwwwZH?SERVICE=WMS&VERSION=1.3.0&REQUEST=GetCapabilities"
ds = gdal.Open(cap)
for k, v in ds.GetMetadata("SUBDATASETS").items():
    if k.endswith("_NAME"):
        print(v.split("layers=")[-1])

# %%
WMS_URL = "https://wms.zh.ch/OGDAwelWBwwwZH"
LAYER   = "fliessgewaesser_aktiv" 
OUT_TIF = "/Users/thomas/Documents/_Jaeckli/241023 Revision GK Greifensee/Fluesse/ZH_Oeffentliche_Fliesgewaesser_2023.tif"

# LV95 / EPSG:2056. Set to the extent you actually need — the whole canton
# at fine resolution is huge. (minx, miny, maxx, maxy) in metres.
MINX, MINY, MAXX, MAXY = 2_689_347, 1_235_327, 2_711_553, 1_251_081
RES = 1.0                       # metres per pixel
print(MINX, MINY, MAXX, MAXY, RES)

# %%
xsize = int((MAXX - MINX) / RES)
ysize = int((MAXY - MINY) / RES)

xml = f"""<GDAL_WMS>
  <Service name="WMS">
    <Version>1.3.0</Version>
    <ServerUrl>{WMS_URL}?</ServerUrl>
    <Layers>{LAYER}</Layers>
    <CRS>EPSG:2056</CRS>
    <ImageFormat>image/png</ImageFormat>
  </Service>
  <DataWindow>
    <UpperLeftX>{MINX}</UpperLeftX>
    <UpperLeftY>{MAXY}</UpperLeftY>
    <LowerRightX>{MAXX}</LowerRightX>
    <LowerRightY>{MINY}</LowerRightY>
    <SizeX>{xsize}</SizeX>
    <SizeY>{ysize}</SizeY>
  </DataWindow>
  <BandsCount>4</BandsCount>
  <Cache/>
</GDAL_WMS>"""

print(MINX, MINY, MAXX, MAXY)          # must show your 2_689_347 … values
ds = gdal.Open(xml)
print(ds.GetGeoTransform())
print("size:", ds.RasterXSize, ds.RasterYSize)

# %%
gdal.Translate(OUT_TIF, gdal.Open(xml),
               creationOptions=["COMPRESS=DEFLATE", "TILED=YES"])
print("wrote", OUT_TIF)
