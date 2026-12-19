-- =====================================================================
-- Indego bike share database: tables + station statistics view
-- (PostgreSQL + PostGIS)
--
-- Run once in pgAdmin's Query Tool on the "indego" database, before IndegoData.py.
-- Safe to run again: tables are only created if missing (existing data is kept),
-- and the statistics view is rebuilt.
--
-- Tables

--   indego_bike_types   bike_type_id + name (standard, electric)
--   indego_bikes        one row per bike            -> bike_types
--   indego_plans        passholder type + duration
--   indego_stations     one row per unique lat/lon (coord_id)
--   indego_trips        one row per trip            -> bikes, plans, stations
-- View
--   indego_station_stats  one row per station location with its statistics (for ArcGIS)
-- =====================================================================

CREATE EXTENSION IF NOT EXISTS postgis;

CREATE TABLE IF NOT EXISTS public.indego_stations (
    coord_id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    lat      double precision NOT NULL,
    lon      double precision NOT NULL,
    geometry geometry(Point, 4326)       -- PostGIS point, built automatically from lat/lon
             GENERATED ALWAYS AS (ST_SetSRID(ST_MakePoint(lon, lat), 4326)) STORED,
    station_name text,                   -- filled by IndegoData.py from Indego's live feed
    UNIQUE (lat, lon)
);
CREATE INDEX IF NOT EXISTS indego_stations_geometry_idx
    ON public.indego_stations USING GIST (geometry);


CREATE TABLE IF NOT EXISTS public.indego_bike_types (
    bike_type_id smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name         text NOT NULL UNIQUE                -- standard / electric
);

CREATE TABLE IF NOT EXISTS public.indego_bikes (
    bike_id      text PRIMARY KEY,                   -- text: keeps leading zeros ("05194")
    bike_type_id smallint REFERENCES public.indego_bike_types (bike_type_id)
    -- blank if the trip files never give this bike's type
);

CREATE TABLE IF NOT EXISTS public.indego_plans (
    plan_id         smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    passholder_type text     NOT NULL,               -- Indego30, Indego365, Day Pass, Walk-up, ...
    plan_duration   smallint NOT NULL,               -- days, e.g. 1, 30, 365
    UNIQUE (passholder_type, plan_duration)
);

CREATE TABLE IF NOT EXISTS public.indego_trips (
    trip_id             bigint    PRIMARY KEY,
    start_time          timestamp NOT NULL,          -- local Philadelphia time
    end_time            timestamp NOT NULL,
    start_station       bigint    NOT NULL,          -- Indego station ID
    end_station         bigint    NOT NULL,
    bike_id             text      NOT NULL REFERENCES public.indego_bikes (bike_id),
    plan_id             smallint  REFERENCES public.indego_plans (plan_id),  -- blank: no plan in file
    start_coord_id      integer   REFERENCES public.indego_stations (coord_id),  -- blank: no coordinates
    end_coord_id        integer   REFERENCES public.indego_stations (coord_id)
);

CREATE INDEX IF NOT EXISTS indego_trips_start_time_idx    ON public.indego_trips (start_time);
CREATE INDEX IF NOT EXISTS indego_trips_start_station_idx ON public.indego_trips (start_station);
CREATE INDEX IF NOT EXISTS indego_trips_end_station_idx   ON public.indego_trips (end_station);
CREATE INDEX IF NOT EXISTS indego_trips_bike_idx          ON public.indego_trips (bike_id);
CREATE INDEX IF NOT EXISTS indego_trips_plan_idx          ON public.indego_trips (plan_id);


-- =====================================================================
-- VIEW: station statistics for ArcGIS: one row per station location (coord_id)
-- with its point geometry. Most statistics are based on trips that START there;
-- trip_ends / pct_start / pct_end compare trips starting vs ending there.
--
-- A materialized view stores the results, so ArcGIS draws it instantly
-- instead of recalculating millions of trips on every pan/zoom.
-- After loading new trips, update it with:
--     REFRESH MATERIALIZED VIEW CONCURRENTLY public.indego_station_stats;
-- =====================================================================

DROP MATERIALIZED VIEW IF EXISTS public.indego_station_stats;

CREATE MATERIALIZED VIEW public.indego_station_stats AS
WITH trip AS (
    SELECT
        t.start_coord_id                                   AS coord_id,
        t.start_station = t.end_station                    AS is_round_trip,
        EXTRACT(ISODOW FROM t.start_time) IN (6, 7)        AS is_weekend,   -- Sat, Sun
        EXTRACT(HOUR FROM t.start_time)                    AS start_hour,
        EXTRACT(ISODOW FROM t.start_time) BETWEEN 1 AND 5  AS is_weekday,   -- Mon-Fri
        t.start_coord_id = t.end_coord_id                  AS same_coord,   -- ends where it started
        p.passholder_type IN ('Indego30', 'Indego365')     AS is_member,    -- NULL if no plan
        bt.name = 'electric'                               AS is_electric,  -- NULL if type unknown
        EXTRACT(EPOCH FROM t.end_time - t.start_time) / 60 AS minutes,
        -- Straight-line distance start -> end, in miles (not the route actually ridden)
        ST_Distance(s.geometry::geography, e.geometry::geography) / 1609.344 AS miles
    FROM public.indego_trips t
    JOIN public.indego_stations s ON s.coord_id = t.start_coord_id
    LEFT JOIN public.indego_stations e ON e.coord_id = t.end_coord_id
    LEFT JOIN public.indego_plans p ON p.plan_id = t.plan_id
    LEFT JOIN public.indego_bikes b ON b.bike_id = t.bike_id
    LEFT JOIN public.indego_bike_types bt ON bt.bike_type_id = b.bike_type_id
),
starts AS (
    SELECT
        coord_id,
        count(*)                                                          AS trip_starts,
        count(*) FILTER (WHERE same_coord)                                AS same_coord_trips,
        round(100.0 * avg(is_weekend::int), 1)                            AS pct_weekend,
        round(100.0 * avg(is_round_trip::int), 1)                         AS pct_roundtrip,
        -- Member = Indego30 / Indego365 pass; trips with no plan are left out
        round(100.0 * avg(is_member::int), 1)                             AS pct_member,
        -- Electric bike trips; trips on bikes of unknown type are left out
        round(100.0 * avg(is_electric::int), 1)                           AS pct_electric,
        -- Weekday trips starting 7:00-8:59 or 16:00-18:59
        round(100.0 * avg((is_weekday AND (start_hour BETWEEN 7 AND 8
                                           OR start_hour BETWEEN 16 AND 18))::int), 1) AS pct_commute,
        -- Start hour with the most trips (0-23)
        mode() WITHIN GROUP (ORDER BY start_hour)::int                    AS peak_hour,
        -- Time of day (by start time); the four add up to 100
        round(100.0 * avg((start_hour BETWEEN 6 AND 9)::int), 1)          AS pct_morning,   -- 6:00-9:59
        round(100.0 * avg((start_hour BETWEEN 10 AND 14)::int), 1)        AS pct_midday,    -- 10:00-14:59
        round(100.0 * avg((start_hour BETWEEN 15 AND 18)::int), 1)        AS pct_evening,   -- 15:00-18:59
        round(100.0 * avg((start_hour >= 19 OR start_hour < 6)::int), 1)  AS pct_night,     -- 19:00-5:59
        round((percentile_cont(0.5) WITHIN GROUP (ORDER BY minutes))::numeric, 1) AS median_minutes,
        -- Round trips are left out: start = end gives 0 miles, which would pull the average down
        round((avg(miles) FILTER (WHERE NOT is_round_trip))::numeric, 2)  AS avg_miles
    FROM trip
    GROUP BY coord_id
),
-- Most common OTHER station that trips from each station end at.
-- Trips back to the same spot are left out, otherwise most stations would list themselves.
dest AS (
    SELECT
        start_coord_id,
        end_coord_id,
        count(*)                                                          AS n,
        max(end_station)                                                  AS end_station,
        sum(count(*)) OVER (PARTITION BY start_coord_id)                  AS n_from,
        row_number() OVER (PARTITION BY start_coord_id
                           ORDER BY count(*) DESC, end_coord_id)          AS rnk
    FROM public.indego_trips
    WHERE start_coord_id IS NOT NULL AND end_coord_id IS NOT NULL   -- known end point only
      AND end_coord_id <> start_coord_id                             -- ends somewhere else
    GROUP BY start_coord_id, end_coord_id
),
top_dest AS (
    SELECT
        d.start_coord_id                                                  AS coord_id,
        -- Name from the stations table; Indego station ID if it has no name
        coalesce(st.station_name, 'Station ' || d.end_station)            AS top_destination,
        round(100.0 * d.n / d.n_from, 1)                                  AS pct_top_destination
    FROM dest d
    JOIN public.indego_stations st ON st.coord_id = d.end_coord_id
    WHERE d.rnk = 1
),
ends AS (
    SELECT end_coord_id AS coord_id, count(*) AS trip_ends
    FROM public.indego_trips
    WHERE end_coord_id IS NOT NULL
    GROUP BY end_coord_id
)
SELECT
    st.coord_id,
    st.station_name,
    -- Trips that start or end here (a trip that starts and ends here counts once)
    coalesce(s.trip_starts, 0) + coalesce(e.trip_ends, 0)
        - coalesce(s.same_coord_trips, 0)                                 AS total_trips,
    coalesce(s.trip_starts, 0)                                            AS trip_starts,
    coalesce(e.trip_ends, 0)                                              AS trip_ends,
    -- Share of all trips starting or ending here that START here / END here (add up to 100)
    round(100.0 * coalesce(s.trip_starts, 0)
          / (coalesce(s.trip_starts, 0) + coalesce(e.trip_ends, 0)), 1)   AS pct_start,
    round(100.0 * coalesce(e.trip_ends, 0)
          / (coalesce(s.trip_starts, 0) + coalesce(e.trip_ends, 0)), 1)   AS pct_end,
    s.pct_weekend,
    s.pct_roundtrip,
    s.pct_member,
    s.pct_electric,
    s.pct_commute,
    s.peak_hour,
    td.top_destination,
    td.pct_top_destination,
    s.pct_morning,
    s.pct_midday,
    s.pct_evening,
    s.pct_night,
    s.median_minutes,
    s.avg_miles,
    st.geometry
FROM public.indego_stations st
LEFT JOIN starts s USING (coord_id)
LEFT JOIN ends   e USING (coord_id)
LEFT JOIN top_dest td USING (coord_id)
WHERE s.coord_id IS NOT NULL OR e.coord_id IS NOT NULL;   -- stations with at least one trip

-- Unique ID (ArcGIS needs one; also lets REFRESH ... CONCURRENTLY work) + spatial index
CREATE UNIQUE INDEX indego_station_stats_coord_id_idx ON public.indego_station_stats (coord_id);
CREATE INDEX indego_station_stats_geom_idx ON public.indego_station_stats USING GIST (geometry);
