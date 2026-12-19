import io
import os
from getpass import getpass
from pathlib import Path
import pandas as pd
import requests
from sqlalchemy import URL, create_engine, text
TRIPS_FOLDER = Path(r"C:\IndegoBike\trips")
DB_USER = "postgres"
DB_HOST = "localhost"
DB_PORT = 5432
DB_NAME = "indego"
FEED_URL = "https://bts-status.bicycletransit.workers.dev/phl"
# Each file uses one date format, so dates are parsed per file (fast)
files = sorted(TRIPS_FOLDER.glob("*2026*.csv"))
trips = pd.concat(
    (pd.read_csv(f, dtype={"bike_id": str}, parse_dates=["start_time", "end_time"]) for f in files),
    ignore_index=True,
).drop_duplicates("trip_id")
# Unique coordinate combos (trip starts and ends stacked together)
cols = ["lat", "lon"]
coords = (
    pd.concat([
        trips[["start_lat", "start_lon"]].set_axis(cols, axis=1),
        trips[["end_lat", "end_lon"]].set_axis(cols, axis=1),
    ])
    .dropna()
    .drop_duplicates()
    .sort_values(cols)
    .reset_index(drop=True)
)
# Trips per coordinate + station ID (to look up names in the live feed)
pts = pd.concat([
    trips[["start_station", "start_lat", "start_lon"]].set_axis(["station_id", "lat", "lon"], axis=1),
    trips[["end_station", "end_lat", "end_lon"]].set_axis(["station_id", "lat", "lon"], axis=1),
]).dropna()
coord_station = (
    pts.value_counts(["lat", "lon", "station_id"])
    .reset_index(name="n")
    .astype({"station_id": int})
)
# Unique bikes with their type (latest trip's type if a bike changed type)
bikes = (
    trips.sort_values("start_time")
    .drop_duplicates("bike_id", keep="last")[["bike_id", "bike_type"]]
    .sort_values("bike_id")
    .reset_index(drop=True)
)
# Unique pass types (passholder type + plan duration in days)
passes = (
    trips[["passholder_type", "plan_duration"]]
    .drop_duplicates()
    .sort_values(["passholder_type", "plan_duration"])
    .reset_index(drop=True)
)
# ---------------------------------------------------------------- pass types -> plan_id
engine = create_engine(URL.create(
    "postgresql+psycopg2",
    username=DB_USER,
    password=os.environ.get("PGPASSWORD") or getpass(f"PostgreSQL password for {DB_USER}: "),
    host=DB_HOST,
    port=DB_PORT,
    database=DB_NAME,
))
# Pass types without a name can't be stored as plans; those trips get a blank plan_id
named = passes.dropna(subset=["passholder_type", "plan_duration"])
with engine.begin() as conn:
    conn.execute(
        text("""
            INSERT INTO public.indego_plans (passholder_type, plan_duration)
            SELECT :passholder_type, :plan_duration
            WHERE NOT EXISTS (
                SELECT 1 FROM public.indego_plans
                WHERE passholder_type = :passholder_type AND plan_duration = :plan_duration
            )
        """),
        named.astype(object).to_dict("records"),
    )
    conn.execute(
        text("""
            INSERT INTO public.indego_stations (lat, lon)
            SELECT :lat, :lon
            WHERE NOT EXISTS (
                SELECT 1 FROM public.indego_stations WHERE lat = :lat AND lon = :lon
            )
        """),
        coords.astype(object).to_dict("records"),
    )
    conn.execute(
        text("""
            INSERT INTO public.indego_bike_types (name)
            SELECT :name
            WHERE NOT EXISTS (SELECT 1 FROM public.indego_bike_types WHERE name = :name)
        """),
        [{"name": t} for t in bikes["bike_type"].dropna().unique()],
    )
    bike_types = pd.read_sql("SELECT bike_type_id, name AS bike_type FROM public.indego_bike_types", conn)
    bike_rows = (bikes.merge(bike_types, on="bike_type", how="left")[["bike_id", "bike_type_id"]]
                 .astype({"bike_type_id": "Int64"}))
    conn.execute(
        text("""
            INSERT INTO public.indego_bikes AS b (bike_id, bike_type_id)
            VALUES (:bike_id, :bike_type_id)
            ON CONFLICT (bike_id) DO UPDATE
            SET bike_type_id = COALESCE(EXCLUDED.bike_type_id, b.bike_type_id)
        """),
        bike_rows.astype(object).where(bike_rows.notna(), None).to_dict("records"),
    )
    # Get the IDs back
    plans = pd.read_sql("SELECT plan_id, passholder_type, plan_duration FROM public.indego_plans", conn)
    coord_ids = pd.read_sql("SELECT coord_id, lat, lon FROM public.indego_stations", conn)
# ---------------------------------------------------------------- station names from live feed
r = requests.get(FEED_URL, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
r.raise_for_status()
feed = pd.DataFrame([
    {"station_id": int(f["properties"]["id"]), "station_name": f["properties"].get("name")}
    for f in r.json()["features"]
])
# For each coordinate, the station with the most trips there that is in the feed.
# (Some spots were used by an old and a new station ID, e.g. 3182 and 3477 at 17th & Sansom.)
names = (
    coord_ids.merge(coord_station, on=["lat", "lon"])    # coordinate -> station ID(s)
    .merge(feed, on="station_id")                        # keep IDs in the feed, add name
    .dropna(subset=["station_name"])
    .sort_values("n", ascending=False)
    .drop_duplicates("coord_id")
)

with engine.begin() as conn:
    conn.execute(text("ALTER TABLE public.indego_stations ADD COLUMN IF NOT EXISTS station_name text"))
    conn.execute(
        text("UPDATE public.indego_stations SET station_name = :station_name WHERE coord_id = :coord_id"),
        names[["coord_id", "station_name"]].astype(object).to_dict("records"),
    )
# bike_type now lives in the bike table: trips keep only bike_id.
# duration and trip_route_category are not kept.
trips = trips.drop(columns=["bike_type", "duration", "trip_route_category"])
# Replace passholder_type + plan_duration in trips with plan_id
trips = trips.merge(plans, on=["passholder_type", "plan_duration"], how="left")
trips = trips.drop(columns=["passholder_type", "plan_duration"])
# Replace start/end lat + lon in trips with start_coord_id / end_coord_id
for side in ["start", "end"]:
    ids = coord_ids.rename(columns={"coord_id": f"{side}_coord_id",
                                    "lat": f"{side}_lat", "lon": f"{side}_lon"})
    trips = trips.merge(ids, on=[f"{side}_lat", f"{side}_lon"], how="left")
    trips = trips.drop(columns=[f"{side}_lat", f"{side}_lon"])
for col in ["plan_id", "start_coord_id", "end_coord_id"]:
    trips[col] = trips[col].astype("Int64")
# ---------------------------------------------------------------- insert trips
TRIP_COLS = ["trip_id", "start_time", "end_time", "start_station", "end_station",
             "bike_id", "plan_id", "start_coord_id", "end_coord_id"]
with engine.begin() as conn:
    # Skip trips already in the table, so the script can be rerun safely
    existing = pd.read_sql(
        text("SELECT trip_id FROM public.indego_trips WHERE start_time BETWEEN :first AND :last"),
        conn, params={"first": trips["start_time"].min(), "last": trips["start_time"].max()},
    )
    new_trips = trips[~trips["trip_id"].isin(existing["trip_id"])]
    # Bulk load with COPY (much faster than row-by-row INSERTs)
    buf = io.StringIO()
    new_trips[TRIP_COLS].to_csv(buf, index=False, header=False, date_format="%Y-%m-%d %H:%M:%S")
    buf.seek(0)
    cur = conn.connection.dbapi_connection.cursor()
    cur.copy_expert(
        f"COPY public.indego_trips ({', '.join(TRIP_COLS)}) FROM STDIN WITH (FORMAT csv)", buf
    )

