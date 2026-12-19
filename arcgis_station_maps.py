import math
import arcpy
from pathlib import Path

PROJECT = r"C:\IndegoBike\IndegoMaps.aprx"
SDE = r"C:\IndegoBike\indego.sde"              # database connection
VIEW = "public.indego_station_stats"           # stats view in the database
OUTPUT = Path(r"C:\IndegoBike\maps_by_field")
# Readable title and legend unit for each stat (stats not listed use their field name)
TITLES = {
    "total_trips":         ("Total trips", "trips"),
    "trip_starts":         ("Trip starts", "trips"),
    "trip_ends":           ("Trip ends", "trips"),
    "pct_start":           ("Share of trips starting here", "%"),
    "pct_end":             ("Share of trips ending here", "%"),
    "pct_weekend":         ("Weekend trips", "%"),
    "pct_roundtrip":       ("Round trips", "%"),
    "pct_member":          ("Member trips", "%"),
    "pct_electric":        ("Electric bike trips", "%"),
    "pct_commute":         ("Commute trips (weekdays 7-9 a.m. and 4-7 p.m.)", "%"),
    "peak_hour":           ("Busiest start hour", "hour"),
    "pct_top_destination": ("Share of trips to the top destination", "%"),
    "pct_morning":         ("Morning trips (6-10 a.m.)", "%"),
    "pct_midday":          ("Midday trips (10 a.m.-3 p.m.)", "%"),
    "pct_evening":         ("Evening trips (3-7 p.m.)", "%"),
    "pct_night":           ("Night trips (7 p.m.-6 a.m.)", "%"),
    "median_minutes":      ("Typical trip time (median)", "min"),
    "avg_miles":           ("Average trip distance (straight line)", "mi"),
}
MIN_TRIPS = 100                                # hide stations with fewer trips on rate/median maps
COUNT_STATS = {"total_trips", "trip_starts", "trip_ends"}   # these maps show every station
MAP_NAME = "Station stats"
LAYOUT_NAME = "Station stats layout"
PAGE_W, PAGE_H = 8.5, 11                       # letter, portrait, inches

aprx = arcpy.mp.ArcGISProject(PROJECT)
# ---------------------------------------------------------------- new map
for old in aprx.listLayouts(LAYOUT_NAME):      # remove the ones from an earlier run
    aprx.deleteItem(old)
for old in aprx.listMaps(MAP_NAME):
    aprx.deleteItem(old)
m = aprx.createMap(MAP_NAME, "MAP")
for lyr in m.listLayers():                     # swap the default basemap for a light gray one
    if lyr.isBasemapLayer:
        m.removeLayer(lyr)
m.addBasemap("Light Gray Canvas")
for lyr in m.listLayers():                     # remove the basemap's place names ("Philadelphia", ...)
    if lyr.isBasemapLayer and "Reference" in lyr.name:
        m.removeLayer(lyr)

# Stats view from the database connection
query_layer = arcpy.management.MakeQueryLayer(
    SDE, "station_stats", f"SELECT * FROM {VIEW}",
    "coord_id", "POINT", "4326", arcpy.SpatialReference(4326),
)[0]
layer = m.addLayer(query_layer)[0]

# ---------------------------------------------------------------- new layout (no legend)
def rect(x, y, w, h):
    pts = [(x, y), (x, y + h), (x + w, y + h), (x + w, y), (x, y)]
    return arcpy.Polygon(arcpy.Array([arcpy.Point(*p) for p in pts]))

lyt = aprx.createLayout(PAGE_W, PAGE_H, "INCH", LAYOUT_NAME)
# Map frame with 0.25 in side margins, so the stations are drawn larger on the page
mf = lyt.createMapFrame(rect(0.25, 0.4, PAGE_W - 0.5, PAGE_H - 1.4), m, "Map")
source = aprx.createTextElement(lyt, arcpy.Point(0.25, 0.15), "POINT", "Source", 8,
                                name="Source")
title = aprx.createTextElement(lyt, arcpy.Point(0.25, PAGE_H - 0.7), "POINT", "Title", 22,
                               name="Title")
# Small legend in the bottom-left corner of the map
legend = lyt.createMapSurroundElement(arcpy.Point(0.4, 0.55), "LEGEND", mf, name="Legend")

def cim(class_name):
    return arcpy.cim.CreateCIMObjectFromClassName(class_name, "V3")

def style_legend():
    """Anchor at bottom-left, white box, small text, grows to fit all 5 classes."""
    try:
        lyt_cim = lyt.getDefinition("V3")
        for el in lyt_cim.elements:
            if el.name != "Legend":
                continue
            el.anchor = "BottomLeftCorner"
            el.showTitle = False
            el.fittingStrategy = "AdjustFrame"
            fill = cim("CIMSolidFill")
            fill.color = cim("CIMRGBColor")
            fill.color.values = [255, 255, 255, 90]
            poly = cim("CIMPolygonSymbol")
            poly.symbolLayers = [fill]
            el.graphicFrame.backgroundSymbol = cim("CIMSymbolReference")
            el.graphicFrame.backgroundSymbol.symbol = poly
            el.graphicFrame.backgroundGapX = 4
            el.graphicFrame.backgroundGapY = 4
            for item in el.items:
                item.showHeading = False                 # no extra field-name line
                item.showLayerName = True                # heading = the stat's name
                item.layerNameSymbol.symbol.height = 9
                item.labelSymbol.symbol.height = 7.5
        lyt.setDefinition(lyt_cim)
    except Exception as e:
        print(f"  (legend styling skipped: {e})")
    lg = lyt.listElements("LEGEND_ELEMENT", "Legend")[0]
    lg.elementPositionX, lg.elementPositionY = 0.4, 0.55


def nice_breaks(values, n=5, top=None):
    """Upper bounds of n classes calculated from the data: equal-count (quantile) limits,
    rounded to a clean step (e.g. 25 instead of 24.83). The last class ends at `top`
    (100 for percentages) or the maximum value."""
    vals = sorted(values)
    qs = [vals[int(len(vals) * k / n)] for k in range(1, n)]        # 20th, 40th, ... percentile
    spread = (qs[-1] - qs[0]) or (vals[-1] - vals[0]) or 1
    raw_step = spread / 10
    magnitude = 10 ** math.floor(math.log10(raw_step))
    step = next(m * magnitude for m in (1, 2, 5, 10) if m * magnitude >= raw_step)
    bounds = []
    for q in qs:
        b = round(round(q / step) * step, 6)
        if not bounds or b > bounds[-1]:                            # keep classes distinct
            bounds.append(b)
    bounds.append(top if top is not None else max(vals))
    return bounds

def decimals_for(numbers):
    """Fewest decimals that keep neighboring class limits apart (0, 1 or 2)."""
    nums = sorted(set(numbers))
    gaps = [b - a for a, b in zip(nums, nums[1:])]
    smallest = min(gaps) if gaps else 1
    return 0 if smallest >= 1 else (1 if smallest >= 0.1 else 2)


def fmt(v, dec=0):
    """Legend numbers: 37,616 / 50.4 / 1.07"""
    return f"{v:,.{dec}f}"

# Zoom to the stations
# Zoom: fit all stations with a 5% margin, so the dots at the edges aren't cut off
ext = mf.getLayerExtent(layer, False, True)
mf.camera.setExtent(ext)
mf.camera.scale *= 1.05

# ---------------------------------------------------------------- one PDF per stat
POINT_COLOR = {"RGB": [27, 100, 190, 100]}     # blue, fully opaque
numeric = ("Integer", "SmallInteger", "BigInteger", "Double", "Single")
stats = [f.name for f in arcpy.ListFields(layer)
         if f.type in numeric and f.name != "coord_id"]
print(f"{len(stats)} stats from {VIEW}: {', '.join(stats)}")

# Date range of the trips behind the stats, for the source line
try:
    first, last = arcpy.ArcSDESQLExecute(SDE).execute(
        "SELECT to_char(min(start_time), 'Mon YYYY'), to_char(max(start_time), 'Mon YYYY') "
        "FROM public.indego_trips")[0]
    PERIOD = f", {first} - {last}" if first != last else f", {first}"
except Exception as e:
    print(f"  (date range for the source line skipped: {e})")
    PERIOD = ""


def with_unit(text, unit):
    if unit == "%":
        return f"{text}%"
    if unit == "hour":
        return text.replace(" - ", ":00 - ") + ":00"      # 8:00 - 15:00
    return f"{text} {unit}" if unit else text

OUTPUT.mkdir(exist_ok=True)
for stat in stats:
    # Hide stations with very few trips, where percentages and medians aren't reliable.
    # Trip-count maps keep every station. Starts vs. ends use all trips at the station.
    if stat in COUNT_STATS:
        layer.definitionQuery = ""
    elif stat in ("pct_start", "pct_end"):
        layer.definitionQuery = f"total_trips >= {MIN_TRIPS}"
    else:
        layer.definitionQuery = f"trip_starts >= {MIN_TRIPS}"

    # Size the stations by this stat: 5 classes, 1 pt (lowest) to 5 pt (highest)
    sym = layer.symbology
    if sym.renderer.type != "GraduatedSymbolsRenderer":
        sym.updateRenderer("GraduatedSymbolsRenderer")
    sym.renderer.classificationField = stat
    sym.renderer.classificationMethod = "Quantile"
    sym.renderer.breakCount = 5
    sym.renderer.minimumSymbolSize = 1
    sym.renderer.maximumSymbolSize = 5
    layer.symbology = sym

    # Percentage maps: classes calculated from the data, rounded to clean numbers
    is_pct = TITLES.get(stat, ("", ""))[1] == "%"
    if is_pct:
        where = layer.definitionQuery or None
        pct_values = [r[0] for r in arcpy.da.SearchCursor(layer, [stat], where) if r[0] is not None]
        bounds = nice_breaks(pct_values, 5, top=100)
        sym = layer.symbology
        sym.renderer.breakCount = len(bounds)
        layer.symbology = sym
        sym = layer.symbology
        sym.renderer.lowerBound = 0
        for brk, upper in zip(sym.renderer.classBreaks, bounds):
            brk.upperBound = upper                      # switches the classes to manual
        layer.symbology = sym

    # One color for every class (size carries the value); no outline on the dots.
    # Clean class labels for the legend, e.g. "23 - 27" instead of "23.000000 - 27.000000".
    # Read the values with the same filter as the map (hidden stations left out)
    where = layer.definitionQuery or None
    values = [r[0] for r in arcpy.da.SearchCursor(layer, [stat], where) if r[0] is not None]
    low = min(values)
    sym = layer.symbology
    breaks = list(sym.renderer.classBreaks)          # read once, then edit these objects
    uppers = [b.upperBound for b in breaks]
    for brk in breaks:
        brk.symbol.color = POINT_COLOR
        brk.symbol.outlineWidth = 0
    layer.symbology = sym

    # Legend labels, e.g. "49.5 - 50.1" or "759 - 2,011". Written into the layer's
    # definition (CIM), because ArcGIS replaces labels set through layer.symbology.
    if is_pct:
        low = 0                                         # percentage classes start at 0%
    dec = decimals_for([low] + uppers)
    title_text, unit = TITLES.get(stat, (stat.replace("_", " ").capitalize(), ""))
    labels = [with_unit(f"{fmt(low if i == 0 else uppers[i - 1], dec)} - {fmt(u, dec)}", unit)
              for i, u in enumerate(uppers)]
    try:
        lyr_cim = layer.getDefinition("V3")
        for cim_brk, text in zip(lyr_cim.renderer.breaks, labels):
            cim_brk.label = text
        layer.setDefinition(lyr_cim)
    except Exception as e:
        print(f"  (legend labels skipped: {e})")

    title.text = title_text
    layer.name = title_text                       # legend heading
    source.text = (f"Source: Indego trip data{PERIOD}."
                   + ("" if stat in COUNT_STATS else f"  Stations with fewer than {MIN_TRIPS} trips not shown."))
    style_legend()

    lyt.exportToPDF(
        str(OUTPUT / f"{stat}.pdf"),
        resolution=300,
        image_compression="ADAPTIVE",
        compress_vector_graphics=True,
    )
    print(f"  {stat}.pdf")

aprx.save()                                    # keep the new map and layout in the project
print(f"\n{len(stats)} maps saved to {OUTPUT}")
