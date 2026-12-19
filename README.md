# Indego Bike Share: 2026 Trips Database and Station Maps

Two scripts that turn Indego's public trip files into a PostgreSQL/PostGIS database and a set of
PDF station maps made in ArcGIS Pro.

| Script | Runs in | What it does |
|---|---|---|
| `IndegoData.py` | regular Python | Loads the 2026 trip CSVs into PostgreSQL: trips, bikes, bike types, plans and station locations, with station names from Indego's live feed |
| `arcgis_station_maps.py` | ArcGIS Pro's Python | Reads the station statistics view through a database connection and exports one PDF map per statistic |
| `indego_database.sql` | pgAdmin (Query Tool) | Creates the tables and the station statistics view |

```
trip CSVs  ──►  IndegoData.py  ──►  PostgreSQL tables  ──►  indego_station_stats view  ──►  arcgis_station_maps.py  ──►  PDF maps
```

---

## Folder layout

```
C:\IndegoBike\
    IndegoData.py
    arcgis_station_maps.py
    indego_database.sql      tables + statistics view
    IndegoMaps.aprx          ArcGIS Pro project (create it once, see below)
    indego.sde               database connection file made in ArcGIS Pro
    trips\                   trip CSVs from https://www.rideindego.com/about/data/
        indego-trips-2026-q1.csv
        indego-trips-2026-q2.csv
        indego-trips-2026-Q3.csv
    maps_by_field\           created by the map script: one PDF per statistic
```

---

## Requirements

**Database**
- PostgreSQL with the PostGIS extension, database `indego` on `localhost:5432`
- The tables and view described in [Database](#database), created with `indego_database.sql`

**For `IndegoData.py`**
- Python 3 with: `pip install pandas requests sqlalchemy psycopg2-binary`
- Internet access (station names come from Indego's live feed)

**For `arcgis_station_maps.py`**
- ArcGIS Pro 3.x. A Basic license (including ArcGIS for Personal Use) is enough, because the
  database connection is made in the Catalog pane rather than with the Create Database Connection tool
- Signed in to ArcGIS Pro, so the Light Gray Canvas basemap can load

---

## Setup (once)

1. **Download the trip files** from https://www.rideindego.com/about/data/, unzip them, and put the
   CSVs in `C:\IndegoBike\trips`. `IndegoData.py` reads every file with `2026` in its name.
2. **Create the database tables and the statistics view:** in pgAdmin, create a database named
   `indego`, open the Query Tool on it, and run `indego_database.sql`. It's safe to run again
   later: existing tables and data are kept, and the view is rebuilt.
3. **Create the ArcGIS Pro project:** in ArcGIS Pro, make an empty map project and save it as
   `C:\IndegoBike\IndegoMaps.aprx`.
4. **Create the database connection in ArcGIS Pro:** Catalog pane > right-click **Databases** >
   **New Database Connection**
   - Database Platform: PostgreSQL, Instance: `localhost`
   - Authentication: Database authentication, user `postgres` and password, **Save user/password** checked
   - Database: `indego`

   Rename the new connection to `indego.sde` and save or copy it to `C:\IndegoBike\indego.sde`.
5. **Optional:** set the `PGPASSWORD` environment variable so `IndegoData.py` doesn't ask for the
   password each run (PowerShell: `setx PGPASSWORD "your_password"`, then open a new window).

---

## How to run

**1. Load the trips** (regular Python):
```
python C:\IndegoBike\IndegoData.py
```

**2. Update the statistics view** in pgAdmin, so it includes the new trips
(rerunning `indego_database.sql` also works, but takes longer):
```sql
REFRESH MATERIALIZED VIEW CONCURRENTLY public.indego_station_stats;
```

**3. Make the maps.** Close the project in ArcGIS Pro first (the script saves it), then run from the
ArcGIS Pro **Python Command Prompt**:
```
python C:\IndegoBike\arcgis_station_maps.py
```

Both scripts are safe to rerun.

---

## `IndegoData.py`: load the trips

### Steps
1. **Reads** every `*2026*.csv` in `TRIPS_FOLDER` into one DataFrame. Dates are parsed file by file
   (each file uses one date format), and trips that appear in two files are kept once (`trip_id`).
2. **Collects the unique values** the lookup tables need:
   - coordinates (`lat`, `lon`) from trip starts and ends
   - bikes, each with the type from its latest trip
   - pass types (passholder type + plan duration)
3. **Inserts what's missing** into the lookup tables. Inserts use `INSERT ... WHERE NOT EXISTS`, so
   reruns add nothing and auto-increment IDs don't skip numbers:
   - `indego_plans`, `indego_stations` (coordinates), `indego_bike_types`
   - `indego_bikes` is inserted or updated on `bike_id`; a newer known type replaces the stored one,
     and a blank type never overwrites a known one
4. **Adds station names** from the live feed (`bts-status.bicycletransit.workers.dev/phl`). For each
   coordinate, it uses the station ID with the most trips there that is in the feed. This handles
   spots used by an old and a new station ID (e.g. 3182 and 3477 at 17th & Sansom). The
   `station_name` column is added to `indego_stations` if it's missing, and names are refreshed every run.
5. **Swaps values for IDs** in the trips DataFrame:
   - `passholder_type` + `plan_duration` → `plan_id`
   - `start_lat` / `start_lon` → `start_coord_id`, `end_lat` / `end_lon` → `end_coord_id`
   - drops `bike_type` (stored per bike), `duration` and `trip_route_category`
6. **Inserts the new trips** into `indego_trips` with PostgreSQL `COPY` (bulk load). Trips already in
   the table for the same date range are skipped first.

### Settings (top of the file)
| Setting | Default | Meaning |
|---|---|---|
| `TRIPS_FOLDER` | `C:\IndegoBike\trips` | Folder with the trip CSVs |
| `DB_USER`, `DB_HOST`, `DB_PORT`, `DB_NAME` | `postgres`, `localhost`, `5432`, `indego` | Database connection |
| `FEED_URL` | Indego live feed | Source of station names |

Password: the `PGPASSWORD` environment variable, or typed when asked.

### Blank values (by design)
- `start_coord_id` / `end_coord_id`: trips with no coordinates, mainly ends at Virtual Station 3000
- `plan_id`: trips whose pass type has no name in the file (the 2026 files have 4- and 7-day passes like this)
- `station_name`: coordinates whose station isn't in the live feed (e.g. retired stations)

---

## `arcgis_station_maps.py`: PDF maps

### Steps
1. **Opens** `IndegoMaps.aprx`, deletes the map and layout from an earlier run, and creates:
   - map **"Station stats"**: Light Gray Canvas basemap without the place-name layer, plus the
     `indego_station_stats` view read as a query layer through `indego.sde`
   - layout **"Station stats layout"**: letter portrait, map frame, title, source line, small legend
     in the bottom-left corner
2. **Finds every number column** in the view (except `coord_id`) and makes one map per column.
3. **For each statistic:**
   - **Filter:** hides stations with fewer than `MIN_TRIPS` trips, except on the trip-count maps
     (`total_trips`, `trip_starts`, `trip_ends`). Start/end maps use all trips at the station;
     the rest use trip starts.
   - **Symbols:** graduated symbols, 5 classes, 1 pt to 5 pt, one blue color.
   - **Classes:** percentage maps get classes calculated from the data: equal-count limits
     rounded to clean numbers, from 0% to 100%. Other maps use ArcGIS's quantile classes.
   - **Legend labels:** written into the layer definition (CIM), with units (`%`, `min`, `mi`,
     `trips`, hours as `8:00`) and only as many decimals as needed.
   - **Text:** readable title from `TITLES`, and a source line with the trip date range read from
     `indego_trips`.
   - **Export:** `maps_by_field\<statistic>.pdf` at 300 dpi.
4. **Saves the project**, so the map and layout can be opened and adjusted in ArcGIS Pro.

### Settings (top of the file)
| Setting | Default | Meaning |
|---|---|---|
| `PROJECT` | `C:\IndegoBike\IndegoMaps.aprx` | ArcGIS Pro project |
| `SDE` | `C:\IndegoBike\indego.sde` | Database connection file |
| `VIEW` | `public.indego_station_stats` | Statistics view |
| `OUTPUT` | `C:\IndegoBike\maps_by_field` | Folder for the PDFs |
| `TITLES` | | Title and legend unit per statistic; unlisted fields use their name |
| `MIN_TRIPS` | `100` | Stations with fewer trips are hidden on rate/median maps |
| `MAP_NAME`, `LAYOUT_NAME` | `Station stats`, `Station stats layout` | Names of what the script creates |

### Messages you may see
These steps are wrapped so a failure doesn't stop the export:
- `(legend styling skipped: ...)`: the legend keeps ArcGIS's default style
- `(legend labels skipped: ...)`: the legend shows ArcGIS's own labels
- `(date range for the source line skipped: ...)`: the source line has no dates

---

## Database

`indego_database.sql` creates these objects in `public` (the scripts don't create them):

| Object | Key | Columns used |
|---|---|---|
| `indego_plans` | `plan_id` (auto) | `passholder_type`, `plan_duration` (unique together) |
| `indego_stations` | `coord_id` (auto) | `lat`, `lon` (unique together), `geometry` (point built from lat/lon), `station_name` |
| `indego_bike_types` | `bike_type_id` (auto) | `name` (unique) |
| `indego_bikes` | `bike_id` | `bike_type_id` → `indego_bike_types` |
| `indego_trips` | `trip_id` | `start_time`, `end_time`, `start_station`, `end_station`, `bike_id` → bikes, `plan_id` → plans, `start_coord_id` / `end_coord_id` → stations |
| `indego_station_stats` | `coord_id` | materialized view: one row per station location with its point and statistics |

### Statistics in the view
| Field | Meaning |
|---|---|
| `total_trips`, `trip_starts`, `trip_ends` | Trips starting or ending at the station (a round trip counts once in the total) |
| `pct_start`, `pct_end` | Share of the station's trips that start / end there |
| `pct_weekend`, `pct_roundtrip`, `pct_commute` | % weekend, round, and weekday rush-hour trips |
| `pct_member`, `pct_electric` | % on an Indego30/Indego365 pass, % on an electric bike |
| `pct_morning`, `pct_midday`, `pct_evening`, `pct_night` | % of trips by time of day |
| `peak_hour` | Start hour with the most trips |
| `top_destination`, `pct_top_destination` | Most common other end station and its share of trips |
| `median_minutes` | Typical trip time |
| `avg_miles` | Average straight-line distance to the end station (round trips excluded) |

Start-based statistics use trips that start at the station.

---

## Notes and limits

- **2026 only:** `IndegoData.py` reads files with `2026` in the name. Older files have other
  column names and data issues (e.g. copied end coordinates in 2018 Q3/Q4) that this script doesn't handle.
- **Refresh the view after loading trips;** the maps read the view, not the trips table.
- **Distances are straight lines** between stations, not the routes ridden.
- **"Member"** means an Indego30 or Indego365 pass; walk-up and day-pass trips are non-member.
- **Percentage classes are recalculated on every run,** so maps of different years can have slightly
  different class limits.
- **`exportToPDF`** is the older ArcGIS export method; it still works in ArcGIS Pro 3.4+.
