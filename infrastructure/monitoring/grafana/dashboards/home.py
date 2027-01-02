"""Home dashboards: energy & water, climate, devices (TimescaleDB tsdb)."""

from lib import (BAD, GOOD, HEL, MONTH, MUTED, RANGE, SLOTS, TODAY, WARN, Dashboard, agg, barchart, bargauge,
                 bucket, by_name, fixed_colors, in_list, latest, lit, organize, picture, prom, reduce_rows, since, stat,
                 state_timeline, status_history, table, thresholds, timeseries, tsdb, value_map, values, where)

# SwitchBot BLE sensors (device_id -> place). Unlisted ids are neighbours'.
INDOOR = {
    "D7353530665A": "Living room", "D63534385106": "Office", "D83535301C43": "Upstairs office",
    "C76A05062842": "Bedroom", "D7353530520F": "Second bedroom", "D83431306571": "Upstairs bathroom",
    "CE2A82463674": "Downstairs bathroom",
}
OUTDOOR = {
    "D83534387029": "Front yard", "D9353438450D": "Backyard", "D4343037362D": "Patio",
    "C76A03460A73": "Storage", "C76A0246647E": "Car", "A4C138FD13EF": "Patio display",
}
COLD = {"C76A0306280B": "Fridge", "D43535302778": "Freezer"}
PRINTING = {
    "CE2A83062A34": "Filament dryer", "C76A00462055": "AMS 1", "C76A05065C4E": "AMS 2",
    "CE2A82463295": "Drybox 1", "D9343130222A": "Drybox 2", "CE2A8486490B": "Drybox 3",
}
ALL_BLE = {**INDOOR, **OUTDOOR, **COLD, **PRINTING}
OUTSIDE_ID = "D83534387029"

# Tuya smart plugs, each pinned to a categorical slot.
PLUGS = ["Fridge", "Freezer", "PC", "Sim racing rig", "3D printer", "Outdoor heater 1", "Outdoor heater 2",
         "Car heater"]
PLUG_COLORS = {name: SLOTS[i] for i, name in enumerate(PLUGS)}



def ble(field, names, every=None, rng=RANGE, fn="mean"):
    """One series per place; both BLE gateways report each sensor, so the mean merges them."""
    return f'''
SELECT {bucket(every)}, place, {agg(fn, field)} AS "Value"
FROM mqtt_consumer JOIN {values(names, "device_id", "place")} USING (device_id)
WHERE {where(rng)} AND device_id IN {in_list(names)} AND {field} IS NOT NULL
GROUP BY 1, 2 ORDER BY 1'''


def ble_now(field, names, interval="3 hours"):
    """The latest window of ble() per place."""
    return latest(ble(field, names, rng=since(interval)), "place")


def power(every=None, rng=RANGE, devices=None):
    """Mean W per Tuya plug (raw_19 is tenths of a watt), labelled `device`."""
    dev = f" AND name IN {in_list(devices)}" if devices else ""
    return f'''
SELECT {bucket(every)}, name AS device, avg(raw_19) / 10.0 AS "Value"
FROM mqtt_consumer
WHERE integration_id = 'tuya' AND raw_19 IS NOT NULL AND {where(rng)}{dev}
GROUP BY 1, 2 ORDER BY 1'''


def daily_energy(devices=None):
    """kWh per plug and Helsinki day: hourly mean W (= Wh) summed."""
    return f'''
SELECT time_bucket('1 day', time, {HEL}) AS time, device, sum("Value") / 1000 AS "Value"
FROM ({power("1 hour", devices=devices)}) h
GROUP BY 1, 2 ORDER BY 1'''


PLUGS_NOW = '''
SELECT sum(w) AS "Value" FROM (
  SELECT DISTINCT ON (name) raw_19 / 10.0 AS w FROM mqtt_consumer
  WHERE integration_id = 'tuya' AND raw_19 IS NOT NULL AND time > now() - interval '10 minutes'
  ORDER BY name, time DESC) l'''

PLUG_ENERGY_TODAY = f'''
SELECT sum("Value") / 1000 AS "Value" FROM ({power("1 hour", rng=TODAY)}) h'''


def prices(rng=RANGE):
    """Nord Pool spot price (c/kWh incl. VAT), hourly mean."""
    return f'''
SELECT time_bucket('1 hour', time) AS time, avg(price) AS "Value"
FROM nordpool_price WHERE {where(rng)}
GROUP BY 1 ORDER BY 1'''


def cost(rng=RANGE):
    """Hourly € per plug: mean W over an hour is Wh; price is c/kWh."""
    return f'''
WITH energy AS ({power("1 hour", rng=rng)}),
price AS ({prices(rng)})
SELECT time, device, energy."Value" / 1000 * price."Value" / 100 AS "Value"
FROM energy JOIN price USING (time) ORDER BY 1'''


def total(query):
    """Sum of every row of a query (Flux group() |> sum())."""
    return f'SELECT sum("Value") AS "Value" FROM ({query}) q'


def daily_cost():
    return f'''
SELECT time_bucket('1 day', time, {HEL}) AS time, device, sum("Value") AS "Value"
FROM ({cost()}) c GROUP BY 1, 2 ORDER BY 1'''


PRICE_TODAY_TOMORROW = prices(TODAY + " AND {t} < date_trunc('day', now(), 'Europe/Helsinki') + interval '2 days'")
PRICE_NOW = f'''
SELECT * FROM ({prices("{t} > now() - interval '2 hours' AND {t} <= now()")}) p ORDER BY time DESC LIMIT 1'''
PRICE_BY_HOUR = '''
SELECT time_bucket('1 day', time, 'Europe/Helsinki') AS time,
       to_char(time_bucket('1 hour', time) AT TIME ZONE 'Europe/Helsinki', 'HH24') AS hour, avg(price) AS "Value"
FROM nordpool_price WHERE time > now() - interval '30 days' AND time <= now()
GROUP BY 1, 2 ORDER BY 1'''


def water(rng=RANGE, every="1 hour", extra=""):
    """Litres per period, from the meter's `rate` field (litres since the previous reading)."""
    return f'''
SELECT {bucket(every)}, sum(rate) AS "Value"
FROM mqtt_consumer
WHERE integration_id IS NULL AND device_id IS NULL AND name = 'watermeter' AND {where(rng)}
  AND rate > -20 AND rate < 20{extra}
GROUP BY 1 ORDER BY 1'''


WATER_TODAY = f'SELECT sum("Value") AS "Value" FROM ({water(TODAY)}) w'
# The meter camera reads only the dials (litres, wrapping at 1000). Whole m³ are counted from the newest reading in
# water_meter_reading: +1 per wrap, -1 when jitter or a misread crosses back.
WATER_METER = '''
SELECT max(d.time) AS time,
       floor(max(r.m3)) + count(*) FILTER (WHERE d.litres - d.previous < -500)
         - count(*) FILTER (WHERE d.litres - d.previous > 500) + last(d.litres, d.time) / 1000 AS "Value"
FROM (SELECT time, m3 FROM water_meter_reading ORDER BY time DESC LIMIT 1) r
CROSS JOIN LATERAL (
  SELECT time, total_consumption AS litres, lag(total_consumption) OVER (ORDER BY time) AS previous
  FROM mqtt_consumer
  WHERE integration_id IS NULL AND device_id IS NULL AND name = 'watermeter' AND total_consumption IS NOT NULL
    AND time >= r.time) d
HAVING count(*) > 0'''
NIGHT = " AND extract(hour FROM time AT TIME ZONE 'Europe/Helsinki') BETWEEN 2 AND 4"

# Weather model of daily electricity use, fitted on Datahub 2021–2024 against FMI daily mean temperature (R² 0.8).
ELEC_BASE, ELEC_SLOPE, ELEC_BALANCE = 19.9, 1.86, 10.5


def electricity(every=None, rng=RANGE):
    """Metered whole-house kWh (Datahub, hourly), optionally summed per period as series "Used"."""
    if not every:
        return f'''
SELECT time, kwh AS "Value" FROM electricity WHERE {where(rng)} ORDER BY 1'''
    return f'''
SELECT {bucket(every)}, 'Used' AS series, sum(kwh) AS "Value"
FROM electricity WHERE {where(rng)}
GROUP BY 1 ORDER BY 1'''


def expected_electricity(rng=RANGE):
    """Daily kWh the weather model expects, stamped at local midnight like electricity("1 day")."""
    return f'''
SELECT time_bucket('1 day', time, {HEL}) AS time, 'Expected from weather' AS series,
       {ELEC_BASE} + {ELEC_SLOPE} * greatest({ELEC_BALANCE} - value, 0) AS "Value"
FROM fmi_daily WHERE param = 'tday' AND {where(rng)} ORDER BY 1'''


def lights(rng=RANGE):
    """Estimated kWh per Helsinki day and light, standby included: watts from table light_power times the logged
    on-time and brightness. LIFX and Twinkly publish once a minute only while on, so their samples are on-time. The
    GX53 downlights (esphome) publish on change only; each state lasts until the next (at most a day)."""
    return f'''
WITH days AS (
  SELECT DISTINCT time_bucket('1 day', time, {HEL}) AS time FROM light_hourly WHERE {where(rng)}),
used AS (
  SELECT time_bucket('1 day', time, {HEL}) AS time, integration_id, device_id,
         sum(on_share * share) AS on_h, sum(level * share) AS level_h
  FROM (SELECT *, CASE WHEN integration_id = 'zigbee2mqtt' THEN 1 ELSE least(n / 55.0, 1) END AS share
        FROM light_hourly WHERE {where(rng)}) h
  GROUP BY 1, 2, 3
  UNION ALL
  SELECT time_bucket('1 day', time, {HEL}), 'esphome', device_id, sum(h) FILTER (WHERE state = 'ON'),
         sum(h * power(least(brightness / 255.0, 1), 2.2)) FILTER (WHERE state = 'ON')
  FROM (SELECT time, device_id, state, brightness, extract(epoch FROM least(
                 lead(time, 1, now()) OVER (PARTITION BY device_id ORDER BY time), time + interval '1 day') - time) / 3600 AS h
        FROM mqtt_consumer WHERE integration_id = 'esphome' AND state IS NOT NULL AND {where(rng)}) s
  GROUP BY 1, 3)
SELECT d.time, p.device_id AS light,
       (24 * p.standby_w + coalesce(u.on_h, 0) * (p.base_w - p.standby_w)
        + coalesce(u.level_h, 0) * (p.max_w - p.base_w)) / 1000 AS "Value"
FROM days d CROSS JOIN light_power p LEFT JOIN used u USING (time, integration_id, device_id)'''


# The sauna warms the upstairs bathroom by 6-15 °C within three hours; nothing else warmed it by more than 3 °C in
# 2024-09 to 2026-12. Session energy (kWh above the house's usual level) was close to 0.53 kWh per °C of that rise.
SAUNA_SENSOR = next(k for k, v in INDOOR.items() if v == "Upstairs bathroom")
SAUNA_SINCE, SAUNA_RISE, SAUNA_KWH_PER_C = "2024-09-10", 5, 0.53


def sauna(rng=RANGE):
    """Sauna sessions with their estimated kWh: from the bathroom sensor since it was installed, before that from the
    house meter. Stamped 90 minutes before the bathroom's peak, about when the heater was turned on."""
    return f'''
SELECT time - interval '90 minutes' AS time, rise * {SAUNA_KWH_PER_C} AS "Value" FROM (
  SELECT time, c - low AS rise, c = peak AND c > coalesce(before, 0) AS top FROM (
    SELECT time, c, min(c) OVER (ORDER BY time RANGE BETWEEN interval '3 hours' PRECEDING AND CURRENT ROW) AS low,
           max(c) OVER (ORDER BY time RANGE BETWEEN interval '3 hours' PRECEDING AND interval '3 hours' FOLLOWING) AS peak,
           max(c) OVER (ORDER BY time RANGE BETWEEN interval '3 hours' PRECEDING AND interval '10 minutes' PRECEDING) AS before
    FROM (SELECT time_bucket('10 minutes', time) AS time, avg(tempc) AS c FROM mqtt_consumer
          WHERE device_id = '{SAUNA_SENSOR}' AND tempc IS NOT NULL AND time >= '{SAUNA_SINCE}' AND {where(rng)}
          GROUP BY 1) t) w) p
WHERE top AND rise >= {SAUNA_RISE}
UNION ALL
SELECT * FROM ({sauna_from_meter(f"{{t}} < '{SAUNA_SINCE}' AND {rng}")}) m'''


def sauna_from_meter(rng):
    """Sessions guessed from the hourly house meter alone: afternoon and evening peaks over 3 kWh/h above the hours
    around them. In hard frost the heat pump's electric heater can pass for one."""
    return f'''
SELECT time, kwh AS "Value" FROM (
  SELECT time, load - base AS peak, load >= before AND load > after AS top,
         extract(hour FROM time AT TIME ZONE {HEL}) AS hour,
         (SELECT sum(x - base) FILTER (WHERE x - base > 0.5) FROM unnest(ARRAY[prev, load, next]) x) AS kwh
  FROM (
    SELECT time, load, lag(load) OVER w AS prev, lead(load) OVER w AS next,
           (least(lag(load, 2) OVER w, lag(load, 3) OVER w) + least(lead(load, 2) OVER w, lead(load, 3) OVER w)) / 2 AS base,
           max(load) OVER (ORDER BY time ROWS BETWEEN 3 PRECEDING AND 1 PRECEDING) AS before,
           max(load) OVER (ORDER BY time ROWS BETWEEN 1 FOLLOWING AND 3 FOLLOWING) AS after
    FROM (SELECT time, kwh AS load FROM electricity WHERE {where(rng)}) l
    WINDOW w AS (ORDER BY time)) h) p
WHERE top AND peak > 3 AND kwh > 4 AND hour BETWEEN 15 AND 22'''


# A shower lifts the bathroom's humidity by 12 to 60 points within ten minutes. Checked against the water meter for
# 2025-03 to 2026-12: 95 % of those jumps had a steady flow, and few smaller ones exist, so the limit is not critical.
SHOWER_RISE, SHOWER_FLOW = 12, 3  # points in 10 minutes, L/min


def showers(select, rng=RANGE):
    """`select` from table `showers`, one row per upstairs shower: first and last minute of water, minutes with the
    water running and litres. The
    bathroom's humidity finds the shower, and the water flows that overlap the jump measure it. Jumps without 3 minutes
    of flow (sauna, steam) are left out. Humidity is halfway back ten minutes after a shower, so water that was off for that long starts a new
    one, and shorter pauses belong to the same shower."""
    return f'''
WITH humidity AS (
  SELECT time_bucket('1 minute', time) AS time, avg(hum) AS hum FROM mqtt_consumer
  WHERE device_id = '{SAUNA_SENSOR}' AND hum IS NOT NULL AND {where(rng)} GROUP BY 1),
rises AS (
  SELECT time, time - lag(time) OVER (ORDER BY time) > interval '25 minutes' AS fresh FROM (
    SELECT time, hum - min(hum) OVER (ORDER BY time RANGE BETWEEN interval '10 minutes' PRECEDING AND CURRENT ROW) AS rise
    FROM humidity) r
  WHERE rise >= {SHOWER_RISE}),
jumps AS (
  SELECT min(time) - interval '12 minutes' AS since, max(time) AS until
  FROM (SELECT time, count(*) FILTER (WHERE fresh) OVER (ORDER BY time) AS n FROM rises) r GROUP BY n),
flowing AS (
  SELECT time, "Value" AS l, time - lag(time) OVER (ORDER BY time) > interval '2 minutes' AS fresh
  FROM ({water(rng, "1 minute")}) w WHERE "Value" >= {SHOWER_FLOW}),
flows AS (
  SELECT min(time) AS time, max(time) AS until, count(*) AS minutes, sum(l) AS litres
  FROM (SELECT time, l, count(*) FILTER (WHERE fresh) OVER (ORDER BY time) AS n FROM flowing) f
  GROUP BY n HAVING count(*) >= 3),
matched AS (
  SELECT DISTINCT ON (f.time) f.*, j.since
  FROM flows f JOIN jumps j ON f.until >= j.since AND f.time <= j.until ORDER BY f.time, j.since),
showers AS (
  SELECT min(time) AS time, max(until) AS until, sum(minutes)::double precision AS minutes, sum(litres) AS litres
  FROM (SELECT time, until, minutes, litres, count(*) FILTER (WHERE fresh) OVER (ORDER BY time) AS n
        FROM (SELECT *, since > lag(since) OVER w OR time - lag(until) OVER w >= interval '10 minutes' AS fresh
              FROM matched WINDOW w AS (ORDER BY time)) f) m
  GROUP BY n)
{select}'''


# Minutes from the last water until the bathroom has lost 80 % of the humidity a shower added, compared with the half
# hour before it. Left out: showers followed by another before that, and those not dry within four hours.
DRYING = """
WITH around AS MATERIALIZED (
  SELECT s.time, s.until, h.time AS t, h.hum
  FROM (SELECT *, lead(time) OVER (ORDER BY time) AS next FROM showers) s
  CROSS JOIN LATERAL generate_series(s.time - interval '40 minutes', least(s.until + interval '4 hours', s.next),
                                     interval '1 minute') m(time)
  JOIN humidity h ON h.time = m.time),
levels AS (
  SELECT time, max(hum) FILTER (WHERE t BETWEEN time AND until + interval '10 minutes') AS peak,
         percentile_cont(0.5) WITHIN GROUP (ORDER BY hum) FILTER (WHERE t <= time - interval '10 minutes') AS before
  FROM around GROUP BY 1)
SELECT time, extract(epoch FROM min(t) - until)::double precision / 60 AS minutes
FROM around JOIN levels USING (time)
WHERE t > until AND peak - before >= 10 AND hum <= before + 0.2 * (peak - before)
GROUP BY time, until"""


# Floorplan colours: blue below, grey at and orange above this indoor temperature, full colour this many °C away.
PLAN_NEUTRAL, PLAN_SPAN = 22.5, 3.0


def floorplan(plan):
    """The homectl floorplan `plan` as an SVG data URI in column `svg`: rooms coloured by their sensor, and every light
    with its state, at the end of the dashboard's time range. The layout is read from homectl (view `floorplan`), so it
    isn't in this repository. The URI needs its plain `://`, or Grafana takes it for a file of its own."""
    def lerp(cold, neutral, warm):
        return f"round({neutral} + abs(k) * (CASE WHEN k < 0 THEN {cold} ELSE {warm} END - {neutral}))"

    now = "$__timeTo()::timestamptz"  # written out everywhere: TimescaleDB only skips chunks for constants

    def last(cols, cond, window):
        return (f"LEFT JOIN LATERAL (SELECT {cols} FROM mqtt_consumer m WHERE {cond} AND m.time <= {now} "
                f"AND m.time > {now} - interval '{window}' ORDER BY m.time DESC LIMIT 1)")

    sensor = "m.device_id = d.id AND"
    places = {**INDOOR, **OUTDOOR}
    return f'''
WITH plan AS MATERIALIZED (SELECT grid FROM floorplan WHERE id = {lit(plan)}),
devices AS MATERIALIZED (
  SELECT split_part(d->>'deviceKey', '/', 1) AS integration, substr(d->>'deviceKey', strpos(d->>'deviceKey', '/') + 1) AS id,
         d->>'deviceName' AS name, (d->>'x')::double precision AS x, (d->>'y')::double precision AS y
  FROM plan, jsonb_array_elements(grid->'devices') d),
tiles AS (
  SELECT t AS kind, (x - 1)::int AS x, (y - 1)::int AS y
  FROM plan, jsonb_array_elements(grid->'tiles') WITH ORDINALITY r(r, y), jsonb_array_elements_text(r) WITH ORDINALITY c(t, x)
  WHERE t <> 'empty'),
room_tiles AS MATERIALIZED (
  SELECT g.key AS room, (t->>'x')::int AS x, (t->>'y')::int AS y
  FROM plan, jsonb_each(grid->'groups') g, jsonb_array_elements(g.value) t),
sensors AS MATERIALIZED (
  SELECT d.id, n.place, d.x, d.y, t.tempc, h.hum, r.room,
         greatest(-1, least(1, (t.tempc - {PLAN_NEUTRAL}) / {PLAN_SPAN})) AS k
  FROM devices d JOIN {values(places, "id", "place")} USING (id)
  {last("m.tempc", sensor + " m.tempc IS NOT NULL", "3 hours")} t ON true
  {last("m.hum", sensor + " m.hum IS NOT NULL", "3 hours")} h ON true
  LEFT JOIN room_tiles r ON d.id IN {in_list(INDOOR)} AND r.x = floor(d.x) AND r.y = floor(d.y)),
rooms AS (
  SELECT s.*, b.cx, b.cy FROM sensors s
  JOIN (SELECT room, (min(x) + max(x) + 1) / 2.0 AS cx, (min(y) + max(y) + 1) / 2.0 AS cy FROM room_tiles GROUP BY 1) b USING (room)),
lights AS (
  SELECT d.x, d.y, coalesce(CASE WHEN d.integration IN ('lifx', 'twinkly') THEN s.time > {now} - interval '5 minutes'
                                 ELSE s.state = 'ON' END, false) AS lit
  FROM (SELECT replace(integration, 'esphome-gx53', 'esphome') AS integration,
                             CASE integration WHEN 'zigbee2mqtt' THEN name ELSE id END AS id, x, y FROM devices) d
  JOIN light_power p ON p.integration_id = d.integration AND p.device_id = d.id
  {last("m.time, m.state", "m.integration_id = d.integration AND m.device_id = d.id AND m.brightness IS NOT NULL", "2 days")} s ON true),
shapes AS (
  SELECT 1 AS n, CASE kind WHEN 'wall' THEN 'rgb(150,153,160)' WHEN 'window' THEN 'rgb(110,175,215)' ELSE 'rgb(48,50,56)' END AS fill, x, y FROM tiles
  UNION ALL
  SELECT 2, format('rgb(%s,%s,%s)', {lerp(36, 74, 190)}, {lerp(98, 76, 84)}, {lerp(180, 82, 30)}), t.x, t.y
  FROM rooms JOIN room_tiles t USING (room) WHERE k IS NOT NULL),
paths AS (
  SELECT n, format('<path fill="%s" d="%s"/>', fill, string_agg(format('M%s %sh%sv1h-%sz', x, y, w, w), '')) AS svg
  FROM (SELECT n, fill, y, min(x) AS x, count(*) AS w
        FROM (SELECT *, x - row_number() OVER (PARTITION BY n, fill, y ORDER BY x) AS run FROM shapes) s GROUP BY n, fill, y, run) r
  GROUP BY n, fill),
labels AS (
  SELECT true AS inside, cx AS x, cy AS y, regexp_replace(initcap(place), '^(Upstairs|Downstairs) ', '') AS place, tempc, hum FROM rooms
  UNION ALL
  SELECT false, x, y, place, tempc, hum FROM sensors WHERE room IS NULL),
parts AS (
  SELECT n, svg FROM paths
  UNION ALL
  SELECT 3, CASE WHEN lit THEN format('<circle cx="%s" cy="%s" r="1.3" fill="rgb(255,210,90)" opacity=".3" stroke="none"/><circle cx="%s" cy="%s" r=".55" fill="rgb(255,210,90)" stroke="none"/>', x, y, x, y)
                 ELSE format('<circle cx="%s" cy="%s" r=".35" fill="none" stroke="rgb(165,168,175)" stroke-width=".12"/>', x, y) END FROM lights
  UNION ALL
  SELECT 4, format('<text x="%s" y="%s" font-size=".95">%s</text>', x, y - CASE WHEN inside THEN 1.2 ELSE 0.5 END, place)
         || CASE WHEN inside THEN format('<text x="%s" y="%s" font-size="1.8" font-weight="600">%s</text><text x="%s" y="%s" font-size=".95">%s</text>',
                                         x, y + 0.6, c, x, y + 1.9, h)
                 ELSE format('<text x="%s" y="%s" font-size="1.2" font-weight="600">%s</text>', x, y + 0.8, c) END
  FROM (SELECT *, coalesce(to_char(tempc, 'FM990.0') || '°', '–') AS c, coalesce(round(hum) || ' %', '') AS h FROM labels) l)
SELECT 'data:image/svg+xml;charset=utf-8,' || replace(replace(replace(replace(format(
         '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 -2 %s %s"><g shape-rendering="crispEdges">%s</g><g font-family="sans-serif" text-anchor="middle" fill="white" stroke="rgb(20,20,24)" stroke-width=".25" paint-order="stroke">%s</g></svg>',
         (SELECT (grid->>'width')::int FROM plan),
         (SELECT greatest((grid->>'height')::int, (SELECT max(y) + 2.5 FROM sensors)) + 2.5 FROM plan),
         string_agg(svg, '' ORDER BY n) FILTER (WHERE n < 3), string_agg(svg, '' ORDER BY n) FILTER (WHERE n > 2)),
       '%', '%25'), '<', '%3C'), '>', '%3E'), '"', '%22') AS svg
FROM parts'''


def car_heater(every, rng=RANGE):
    """Hours the car's engine heater was on per period: minutes over 100 W."""
    return f'''
SELECT {bucket(every)}, count(*) / 60.0 AS hours, sum(w) / 60000 AS kwh
FROM (SELECT time_bucket('1 minute', time) AS time, avg(raw_19) / 10 AS w FROM mqtt_consumer
      WHERE integration_id = 'tuya' AND name = 'Car heater' AND raw_19 IS NOT NULL AND {where(rng)} GROUP BY 1) m
WHERE w > 100 GROUP BY 1 ORDER BY 1'''


def cold_appliance(name):
    """Daily mean watts of the fridge's or freezer's plug and the mean temperature inside."""
    sensor = next(k for k, v in COLD.items() if v == name)
    return f'''
SELECT time_bucket('1 day', time, {HEL}) AS time, avg(raw_19) / 10 AS "Power", avg(tempc) AS "Temperature"
FROM mqtt_consumer
WHERE {where(RANGE)} AND ((integration_id = 'tuya' AND name = {lit(name)} AND raw_19 IS NOT NULL)
                          OR (device_id = {lit(sensor)} AND tempc IS NOT NULL))
GROUP BY 1 ORDER BY 1'''


def electricity_split(rng=RANGE):
    """kWh per Helsinki day by consumer: heat pump (its own meter, table nibe), its electric heater, the plugs,
    the lights and the sauna (both estimated) and what is left of the house meter. Only days with 24 metered hours (23 when the clocks change)."""
    return f'''
WITH hours AS (
  SELECT e.time, e.kwh, n.pump, n.heater, p.pc, p.plugs
  FROM electricity e
  JOIN (SELECT time_bucket('1 hour', time) AS time, avg(value) FILTER (WHERE id = '32486') AS pump,
               avg(value) FILTER (WHERE id = '43084') AS heater
        FROM nibe WHERE id IN ('32486', '43084') AND {where(rng)} GROUP BY 1) n USING (time)
  LEFT JOIN (SELECT time, sum("Value") FILTER (WHERE device = 'PC') / 1000 AS pc,
                    sum("Value") FILTER (WHERE device <> 'PC') / 1000 AS plugs
             FROM ({power("1 hour", rng=rng)}) w GROUP BY 1) p USING (time)
  WHERE {where(rng, "e.time")} AND n.pump IS NOT NULL),
days AS (
  SELECT time_bucket('1 day', time, {HEL}) AS time, sum(kwh) AS house, sum(pump) AS pump,
         coalesce(sum(heater), 0) AS heater, coalesce(sum(pc), 0) AS pc, coalesce(sum(plugs), 0) AS plugs,
         24 * percentile_cont(0.2) WITHIN GROUP (ORDER BY kwh - pump - coalesce(pc, 0) - coalesce(plugs, 0))
           - (SELECT 24 * sum(standby_w) / 1000 FROM light_power) AS floor
  FROM hours GROUP BY 1 HAVING count(*) >= 23),
light AS (SELECT time, sum("Value") AS lights FROM ({lights(rng)}) l GROUP BY 1),
steam AS (SELECT time_bucket('1 day', time, {HEL}) AS time, sum("Value") AS sauna FROM ({sauna(rng)}) s GROUP BY 1)
SELECT time, series, v AS "Value"
FROM days JOIN light USING (time) LEFT JOIN steam USING (time)
CROSS JOIN LATERAL (SELECT house - pump - pc - plugs - lights - coalesce(sauna, 0) AS rest) x
CROSS JOIN LATERAL (VALUES
  (1, 'Heat pump', pump - heater), (2, 'Electric heater', heater), (3, 'PC', pc), (4, 'Other plugs', plugs),
  (5, 'Lights (estimate)', lights), (6, 'Sauna (estimate)', coalesce(sauna, 0)),
  (7, 'Always on, not measured', least(floor, rest)), (8, 'Other, not measured', rest - least(floor, rest))) s(n, series, v)
ORDER BY time, n'''


def electricity_cost(every, rng=RANGE):
    """€ per period for the whole house at the spot price, without margin, transfer or electricity tax."""
    return f'''
SELECT time_bucket('{every}', e.time, {HEL}) AS time, sum(e.kwh * p."Value") / 100 AS "Value"
FROM electricity e JOIN ({prices(rng)}) p USING (time)
WHERE {where(rng, "e.time")} GROUP BY 1 ORDER BY 1'''


# Mean daily kWh in 5 °C bands of outdoor temperature, one row per band and one column per year.
ELEC_YEARS = range(2021, 2028)
ELEC_BY_TEMP = f'''
WITH days AS (
  SELECT e.time, e."Value" AS kwh, f.value AS t, extract(year FROM e.time AT TIME ZONE {HEL})::int AS y
  FROM ({electricity("1 day", rng="{t} >= '2021-01-01'")}) e
  JOIN (SELECT time_bucket('1 day', time, {HEL}) AS time, avg(value) AS value
        FROM fmi_daily WHERE param = 'tday' GROUP BY 1) f USING (time))
SELECT (floor(t / 5) * 5)::int || ' to ' || (floor(t / 5) * 5 + 5)::int || ' °C' AS "Outdoor",
       {", ".join(f'avg(kwh) FILTER (WHERE y = {y}) AS "{y}"' for y in ELEC_YEARS)}
FROM days GROUP BY floor(t / 5) ORDER BY floor(t / 5)'''


def fingrid(series, every=None, rng=RANGE, fn="mean"):
    """Fingrid 3-minute data, one series per name, relabelled."""
    return f'''
SELECT {bucket(every)}, n.label AS series, {agg(fn, "value")} AS "Value"
FROM fingrid JOIN {values(series, "code", "label")} ON fingrid.series = n.code
WHERE {where(rng)} AND fingrid.series IN {in_list(series)}
GROUP BY 1, 2 ORDER BY 1'''


def fingrid_now(series):
    """The latest value of each series, within half an hour."""
    return f'''
SELECT * FROM (
  SELECT DISTINCT ON (fingrid.series) time, n.label AS series, value AS "Value"
  FROM fingrid JOIN {values(series, "code", "label")} ON fingrid.series = n.code
  WHERE time > now() - interval '30 minutes' AND fingrid.series IN {in_list(series)}
  ORDER BY fingrid.series, time DESC) l ORDER BY time'''


FINGRID_OTHER = '''
SELECT * FROM (
  SELECT $__timeGroupAlias(time, $__interval), 'Other' AS series,
         avg(value) FILTER (WHERE series = 'production') - avg(value) FILTER (WHERE series = 'nuclear')
         - avg(value) FILTER (WHERE series = 'hydro') - avg(value) FILTER (WHERE series = 'wind') AS "Value"
  FROM fingrid
  WHERE $__timeFilter(time) AND series IN ('production', 'nuclear', 'hydro', 'wind')
  GROUP BY 1) o
WHERE "Value" IS NOT NULL ORDER BY 1'''


def household_co2(rng=RANGE):
    """kg CO₂ per hour: metered kWh × the hour's consumption CO₂ intensity (backfilled hourly + live 3-min)."""
    return f'''
WITH co2 AS (
  SELECT hour, avg(c) AS c FROM (
    SELECT time_bucket('1 hour', time) AS hour, value AS c
    FROM fingrid_hourly WHERE series = 'co2_consumption' AND {where(rng)}
    UNION ALL
    SELECT time_bucket('1 hour', time), avg(value)
    FROM fingrid WHERE series = 'co2_consumption' AND {where(rng)} GROUP BY 1) u
  GROUP BY 1)
SELECT e.time, e.kwh * co2.c / 1000 AS "Value"
FROM electricity e JOIN co2 ON co2.hour = e.time
WHERE {where(rng, "e.time")} ORDER BY 1'''


SPOT_NOW = tsdb(PRICE_NOW)
SPOT_TODAY_TOMORROW = tsdb(PRICE_TODAY_TOMORROW)
COST_TODAY = tsdb(total(cost(TODAY)), fmt="table")
COST_MONTH = tsdb(total(cost(MONTH)), fmt="table")


# Verisure alarm (verisure-bridge -> MQTT -> telegraf-cloud): table verisure, tag topic, text field.
ALARM = value_map([("armed_away", "Armed away", SLOTS[1]), ("armed_home", "Armed stay", SLOTS[3]),
                   ("armed", "Armed", SLOTS[1]), ("disarmed", "Disarmed", MUTED)])
ALARM_MODE = "topic = 'home/verisure/mode' AND time > now() - interval '365 days'"


def alarm(last=False):
    """The alarm mode over the range, carrying the state from before the range in (points only exist on
    change). Text values, so table format."""
    if last:
        return tsdb(f'''
SELECT time, value AS "Value" FROM verisure WHERE {ALARM_MODE} ORDER BY time DESC LIMIT 1''', fmt="table")
    return tsdb(f'''
(SELECT $__timeFrom()::timestamptz AS time, value AS "Value" FROM verisure
 WHERE {ALARM_MODE} AND time < $__timeFrom() ORDER BY time DESC LIMIT 1)
UNION ALL
(SELECT time, value FROM verisure WHERE {ALARM_MODE} AND $__timeFilter(time))
ORDER BY 1''', fmt="table")


def overview_house_extra(d, showers_left, co2_now):
    """Second line of house tiles on the overview."""
    d.add(stat("Alarm", [alarm(last=True)], graph=False, mappings=ALARM, color_mode="background",
               fields="/^Value$/",
               thr=thresholds(MUTED), desc="Verisure, from the app's push notifications (verisure-bridge).",
               links=[{"title": "Devices", "url": "/d/home-devices"}]), 3, 4)
    d.add(state_timeline("Alarm, last 24 h", [alarm()], mappings=ALARM, color={"mode": "thresholds"},
                         display_name="Alarm",
                         thr=thresholds(MUTED), time_from="24h", show_values="auto"), 9, 4)
    d.add(showers_left, 3, 4)
    d.add(co2_now, 3, 4)


PLUG_OVERRIDES = fixed_colors(PLUG_COLORS)
BY_DEVICE = "${__field.labels.device}"
BY_PLACE = "${__field.labels.place}"
PRICE_THR = thresholds(GOOD, (6, WARN), (12, BAD))


def energy_dashboard():
    d = Dashboard("home-energy", "Home · Energy & water", folder="Home", tags=["home"], time="now-24h",
                  description="Smart-plug power, what it costs at the Nord Pool spot price, and water use.")

    d.row("Right now")
    d.add(stat("Spot price now", [SPOT_NOW],
               unit="c/kWh", decimals=2, thr=PRICE_THR, graph=False,
               desc="Nord Pool hourly spot price for Finland (excl. transfer and margin)."), 4, 4)
    d.add(stat("Metered plugs now", [tsdb(PLUGS_NOW, fmt="table")], unit="watt", decimals=0, graph=False,
               desc="Sum of the Tuya smart plugs only, not the whole house."), 4, 4)
    d.add(stat("Plug energy today", [tsdb(PLUG_ENERGY_TODAY, fmt="table")],
               unit="kwatth", decimals=2, graph=False), 4, 4)
    d.add(stat("Plug cost today", [COST_TODAY],
               unit="currencyEUR", decimals=2, graph=False), 4, 4)
    d.add(stat("Plug cost this month", [COST_MONTH],
               unit="currencyEUR", decimals=2, graph=False), 4, 4)
    d.add(stat("Water today", [tsdb(WATER_TODAY, fmt="table")],
               unit="litre", decimals=0, graph=False), 4, 4)

    d.row("Electricity price")
    d.add(barchart("Spot price today and tomorrow", [SPOT_TODAY_TOMORROW],
        unit="c/kWh", decimals=1, thr=PRICE_THR, color={"mode": "thresholds"}, x_field="_time",
        label_spacing=100, display_name="Price",
        desc="Tomorrow's prices appear after Nord Pool publishes them, around 14:00."), 14, 8)
    d.add(status_history("Price by hour of day (last 30 days)", [tsdb(PRICE_BY_HOUR)], unit="c/kWh", decimals=1, color={"mode": "continuous-blues"},
        display_name="${__field.labels.hour}:00", row_height=1, interval="1d", time_from="30d",
        desc="Each row is an hour of the day, each column a day; darker is more expensive."), 10, 8)

    d.row("Power")
    d.add(timeseries("Power by plug", [tsdb(power())], unit="watt", stack=True, fill=40, gradient="none",
                     display_name=BY_DEVICE, overrides=PLUG_OVERRIDES, legend="right", legend_calcs=["mean", "max"],
                     decimals=0), 16, 9)
    d.add(bargauge("Cost by plug this month", [tsdb(f'''
SELECT max(time) AS time, device, sum("Value") AS "Value" FROM ({cost(MONTH)}) c GROUP BY 2 ORDER BY 1''')],
        unit="currencyEUR", decimals=2, display_name=BY_DEVICE, color={"mode": "fixed", "fixedColor": SLOTS[0]},
        reduce="sum", desc="Spot-price cost of each plug's metered energy since the 1st."), 8, 9)
    d.add(timeseries("Daily energy by plug", [tsdb(daily_energy())], unit="kwatth", bars=True, stack=True,
                     display_name=BY_DEVICE, overrides=PLUG_OVERRIDES, time_from="30d", decimals=2), 12, 8)
    d.add(timeseries("Daily cost by plug", [tsdb(daily_cost())],
                     unit="currencyEUR", bars=True, stack=True, display_name=BY_DEVICE, overrides=PLUG_OVERRIDES,
                     time_from="30d", decimals=2), 12, 8)

    d.row("Fridge & freezer health")
    d.add(timeseries("Compressor duty cycle", [tsdb(f'''
SELECT time_bucket('1 day', time, {HEL}) AS time, name AS device,
       avg(CASE WHEN raw_19 > 200 THEN 100.0 ELSE 0 END) AS "Value"
FROM mqtt_consumer
WHERE integration_id = 'tuya' AND raw_19 IS NOT NULL AND name IN ('Fridge', 'Freezer') AND $__timeFilter(time)
GROUP BY 1, 2 ORDER BY 1''')],
                     unit="percent", minv=0, maxv=100, display_name=BY_DEVICE, overrides=PLUG_OVERRIDES,
                     time_from="60d", points="always", fill=0,
                     desc="Share of each day the compressor drew over 20 W. A steady climb means a door seal "
                          "or condenser problem; a one-day spike means a door was left open."), 12, 8)
    d.add(timeseries("Fridge & freezer temperature", [tsdb(ble("tempc", COLD))], unit="celsius", decimals=1,
                     display_name=BY_PLACE, overrides=fixed_colors({"Fridge": SLOTS[0], "Freezer": SLOTS[1]}),
                     time_from="7d", fill=0,
                     desc="Fridge should sit at 2–6 °C, the freezer at −16 °C or colder."), 12, 8)

    for name, slot in (("Fridge", 0), ("Freezer", 1)):
        d.add(timeseries(f"{name}: power and temperature", [tsdb(cold_appliance(name))], unit="watt", decimals=0, minv=0,
                         time_from="1y", fill=0, overrides=fixed_colors({"Power": SLOTS[slot], "Temperature": MUTED})
                         + [by_name("Temperature", unit="celsius", decimals=1, custom__axisPlacement="right", min=None)],
                         desc="Daily means. More power at the same temperature means a worn seal or compressor, a dusty "
                              "condenser or a warmer room; more power and a colder inside means the setting was "
                              "changed."), 12, 8)

    d.row("Car heater")
    d.add(timeseries("Car heater per day", [
        tsdb(f'SELECT time, kwh AS "Energy" FROM ({car_heater("1 day")}) c'),
        tsdb(f'SELECT time_bucket(\'1 day\', time, {HEL}) AS time, avg(value) AS "Outdoors" FROM fmi_daily '
             f"WHERE param = 'tday' AND {where(RANGE)} GROUP BY 1 ORDER BY 1")],
        unit="kwatth", decimals=1, time_from="120d", fill=0,
        overrides=[by_name("Energy", custom__drawStyle="bars", custom__fillOpacity=80, custom__lineWidth=1, min=0,
                           color={"mode": "fixed", "fixedColor": PLUG_COLORS["Car heater"]}),
                   by_name("Outdoors", unit="celsius", custom__axisPlacement="right",
                           color={"mode": "fixed", "fixedColor": MUTED})],
        desc="Engine block heater, with the day's mean temperature at the FMI station."), 14, 8)
    d.add(barchart("Car heater time by outdoor temperature", [tsdb(f'''
SELECT (floor(f.t / 5) * 5)::int || ' to ' || (floor(f.t / 5) * 5 + 5)::int || ' °C' AS "Outdoor",
       avg(c.hours) * 60 AS "Minutes per day used"
FROM ({car_heater("1 day", since("2 years"))}) c
JOIN (SELECT time_bucket('1 day', time, {HEL}) AS time, avg(value) AS t FROM fmi_daily
      WHERE param = 'tday' AND {where(since("2 years"))} GROUP BY 1) f USING (time)
GROUP BY floor(f.t / 5) ORDER BY floor(f.t / 5)''', fmt="table")],
        unit="suffix: min", decimals=0, minv=0, x_field="Outdoor", color={"mode": "fixed", "fixedColor": PLUG_COLORS["Car heater"]},
        show_values="auto", desc="Mean over the days it was used, last two years."), 10, 8)

    d.row("Whole house electricity (Datahub)")
    d.add(stat("Last 12 months", [tsdb(total(electricity(rng=since("365 days"))), fmt="table")], unit="kwatth",
               decimals=1, graph=False, desc="From Fingrid Datahub exports, imported with scripts/datahub-import.py. "
                                             "Datahub data arrives 1–2 days late and only when imported."), 4, 6)
    d.add(stat("Expected from weather", [tsdb(total(expected_electricity(since("365 days"))), fmt="table")],
               unit="kwatth", decimals=1, graph=False, thr=thresholds(MUTED),
               desc=f"What the 2021–2024 house would have used in the same weather: {ELEC_BASE} kWh/day plus "
                    f"{ELEC_SLOPE} kWh for each degree the daily mean is below {ELEC_BALANCE} °C."), 4, 6)
    d.add(timeseries("Electricity per day", [tsdb(electricity("1 day")), tsdb(expected_electricity())],
                     unit="kwatth", decimals=0, time_from="1y", display_name="${__field.labels.series}",
                     overrides=fixed_colors({"Used": SLOTS[0], "Expected from weather": MUTED})
                     + [by_name("Used", custom__drawStyle="bars", custom__fillOpacity=80, custom__lineWidth=1)],
                     desc="Bars: the house's metered use. Line: what the weather model expects."), 16, 6)
    # 30-day means of daily use and of the expectation (each over its own days), stamped at the window's end
    # like Flux's timedMovingAverage.
    d.add(timeseries("Use vs weather-expected (30-day)", [tsdb(f'''
WITH used AS ({electricity("1 day")}),
exp AS ({expected_electricity()}),
days AS (SELECT time FROM used UNION SELECT time FROM exp),
win AS (
  SELECT d.time + interval '1 day' AS time,
         avg(used."Value") OVER w AS u, avg(exp."Value") OVER w AS e
  FROM days d LEFT JOIN used USING (time) LEFT JOIN exp USING (time)
  WINDOW w AS (ORDER BY d.time RANGE BETWEEN interval '29 days' PRECEDING AND CURRENT ROW))
SELECT time, u / e AS "Value" FROM win WHERE u IS NOT NULL AND e IS NOT NULL ORDER BY 1''')],
                     unit="percentunit", decimals=0, time_from="6y", display_name="Used ÷ expected",
                     color={"mode": "fixed", "fixedColor": SLOTS[3]}, thresholds_style="dashed",
                     thr=thresholds(MUTED, (1, MUTED)),
                     desc="Above 100 % means more electricity than the 2021–2024 house used in the same "
                          "weather: a new always-on load, the electric heater, or a less efficient heat pump."), 12, 8)
    d.add(timeseries("Night base load", [tsdb(f'''
SELECT time_bucket('1 week', time, {HEL}) AS time, percentile_cont(0.5) WITHIN GROUP (ORDER BY kwh) AS "Value"
FROM electricity
WHERE $__timeFilter(time) AND extract(hour FROM time AT TIME ZONE 'Europe/Helsinki') BETWEEN 2 AND 4
GROUP BY 1 ORDER BY 1''')],
                     unit="kwatt", decimals=2, time_from="6y", display_name="02–05 median",
                     color={"mode": "fixed", "fixedColor": SLOTS[4]},
                     desc="Median hourly use between 02 and 05, per week. In summer this is the always-on load "
                          "(fridge, freezer, network, homelab, ventilation)."), 12, 8)

    d.add(timeseries("Where the electricity goes", [tsdb(electricity_split())],
                     unit="kwatth", bars=True, stack=True, decimals=1, display_name="${__field.labels.series}",
                     time_from="90d", legend="right", legend_calcs=["mean"],
                     overrides=fixed_colors({"Heat pump": SLOTS[0], "Electric heater": SLOTS[1], "PC": SLOTS[2],
                                             "Other plugs": SLOTS[3], "Lights (estimate)": SLOTS[6], "Sauna (estimate)": SLOTS[7],
                                             "Always on, not measured": SLOTS[4],
                                             "Other, not measured": MUTED}),
                     desc="Per day, for days with imported Datahub data. The last two are the house meter minus the "
                          "heat pump, the plugs, the lights and the sauna. Always on is the level of the day's quietest hours (homelab, "
                          "network, standby); other is what comes on top (cooking, laundry, TV). "
                          "Heat pump history starts 2026-10-27."), 24, 9)
    d.add(timeseries("Homelab power (estimate)", [
        prom("1.1 * max by (host) (avg_over_time(node_hwmon_power_watt[15m])) + 10", legend="{{host}}"),
        prom('15 * max by (host) (up{job="proxmox-node", host="mulberry"})', legend="{{host}}"),
        prom("vector(42)", legend="NAS"), prom("vector(55)", legend="Network")],
                     unit="watt", stack=True, fill=40, gradient="none", decimals=0, legend="right", legend_calcs=["mean"],
                     desc="Rough: hosts with a power sensor are chip power + 10 % + 10 W for the rest of the machine. "
                          "mulberry, the NAS and the network gear are fixed guesses. Part of \"Always on, not measured\"."), 24, 8)
    d.add(timeseries("Electricity cost per month", [tsdb(electricity_cost("1 month"))],
                     unit="currencyEUR", bars=True, decimals=0, display_name="Cost", time_from="6y",
                     color={"mode": "fixed", "fixedColor": SLOTS[1]},
                     desc="Hourly metered use at that hour's spot price incl. VAT, also for months when the contract "
                          "was something else. Without margin, transfer and electricity tax."), 12, 9)
    d.add(table("Daily use at the same outdoor temperature", [tsdb(ELEC_BY_TEMP, fmt="table")],
                unit="kwatth", decimals=1,
                desc="Mean kWh per day by outdoor temperature. Read across a row: a rise means the house uses more "
                     "in the same weather. Bands with few days are noisy."), 12, 9)

    d.add(bargauge("Lights that use the most (last 30 days)", [tsdb(f'''
SELECT light, sum("Value") AS "Value"
FROM ({lights(since("30 days"))}) l GROUP BY 1 ORDER BY 2 DESC LIMIT 15''', fmt="table")],
                   unit="kwatth", decimals=1, values=True, color={"mode": "fixed", "fixedColor": SLOTS[6]},
                   desc="Estimated from on-time and brightness, standby included. Hue watts are Powercalc's measurements; "
                        "light strips, GX53, LIFX and Twinkly are guesses (docs/monitoring.md)."), 12, 10)
    d.add(timeseries("Sauna sessions per month (estimate)", [tsdb(f'''
SELECT time_bucket('1 month', time, {HEL}) AS time, count(*) AS "Value" FROM ({sauna()}) s GROUP BY 1 ORDER BY 1''')],
                     bars=True, decimals=0, display_name="Sessions", time_from="6y",
                     color={"mode": "fixed", "fixedColor": SLOTS[7]},
                     desc="Counted from the upstairs bathroom warming up, since September 2024. Before that, from evening peaks "
                          "in the house meter, where the heat pump's electric heater adds false ones in hard frost."), 12, 10)

    d.add(timeseries("Air conditioner per month", [tsdb(f'''
SELECT time_bucket('1 month', time, {HEL}) AS time,
       CASE mode WHEN 'cool' THEN 'Cooling' WHEN 'dry' THEN 'Drying' WHEN 'heat' THEN 'Heating' ELSE 'Other' END AS series,
       sum(kwh) AS "Value"
FROM ac_energy WHERE {where(RANGE)} GROUP BY 1, 2 HAVING sum(kwh) > 0 ORDER BY 1''')],
                     unit="kwatth", decimals=1, bars=True, stack=True, display_name="${__field.labels.series}",
                     time_from="5y", overrides=fixed_colors({"Cooling": SLOTS[0], "Drying": SLOTS[2], "Heating": SLOTS[1],
                                                             "Other": MUTED}),
                     desc="The unit's own energy report from MELCloud, since July 2022, in steps of 0.1 kWh."), 24, 8)

    d.row("Finnish grid (Fingrid)")
    d.add(stat("CO₂ now", [tsdb(fingrid_now({"co2_consumption": "Consumed"}))], unit="suffix: g/kWh", decimals=0,
               graph=False, thr=thresholds(GOOD, (50, WARN), (100, BAD)),
               desc="Grams of CO₂ per kWh of electricity consumed in Finland, including imports (Fingrid, 3 min)."),
          4, 5)
    d.add(stat("Grid state", [tsdb(fingrid_now({"system_state": "System", "shortage_status": "Shortage"}))],
               graph=False, text_mode="value_and_name", color_mode="background", display_name="${__field.labels.series}",
               mappings=value_map([(0, "Normal", GOOD), (1, "Normal", GOOD), (2, "Endangered", WARN),
                                   (3, "Disturbed", BAD), (4, "Serious", BAD), (5, "Restoring", WARN)]),
               overrides=[by_name("Shortage", mappings=value_map([(0, "No shortage", GOOD), (1, "Possible", WARN),
                                                                  (2, "High risk", BAD), (3, "Shortage", BAD)]))],
               thr=thresholds(MUTED), desc="Fingrid's power system state and electricity shortage status."), 8, 5)
    d.add(stat("Your CO₂, last 12 months", [tsdb(total(household_co2(since("365 days"))), fmt="table")],
               unit="masskg", decimals=0, graph=False, thr=thresholds(SLOTS[4]),
               desc="Metered use each hour times that hour's CO₂ intensity of consumption."), 6, 5)
    d.add(stat("Import / export", [tsdb(fingrid_now({"net_import": "Net import"}))], unit="megwatt", decimals=0,
               graph=False, thr=thresholds(SLOTS[0]), desc="Positive: Finland imports electricity; negative: exports."),
          6, 5)
    d.add(timeseries("Production by source", [tsdb(fingrid({"nuclear": "Nuclear", "hydro": "Hydro", "wind": "Wind"})),
                                               tsdb(FINGRID_OTHER)],
                     unit="megwatt", stack=True, fill=60, gradient="none", decimals=0, legend="right",
                     display_name="${__field.labels.series}",
                     overrides=fixed_colors({"Nuclear": SLOTS[6], "Hydro": SLOTS[0], "Wind": SLOTS[2],
                                             "Other": MUTED}), time_from="7d"), 16, 8)
    d.add(timeseries("CO₂ intensity", [tsdb(fingrid({"co2_consumption": "Consumed", "co2_production": "Produced"}))],
                     decimals=0, fill=0, display_name="${__field.labels.series}", time_from="7d",
                     overrides=fixed_colors({"Consumed": SLOTS[4], "Produced": SLOTS[3]}),
                     desc="gCO₂/kWh. Consumed includes imports."), 8, 8)
    d.add(timeseries("Your electricity CO₂ per month", [tsdb(f'''
SELECT time_bucket('1 month', time, {HEL}) AS time, sum("Value") AS "Value"
FROM ({household_co2()}) c GROUP BY 1 ORDER BY 1''')],
                     unit="masskg", bars=True, decimals=0, display_name="CO₂", time_from="6y",
                     color={"mode": "fixed", "fixedColor": SLOTS[4]},
                     desc="The Finnish grid got much cleaner after Olkiluoto 3 and the wind build-out: "
                          "similar use, a third of the emissions."), 24, 7)

    d.row("Water")
    d.add(stat("Water meter", [tsdb(WATER_METER)], unit="m3", decimals=3, graph=False, display_name="Reading",
               desc="The full meter reading: the camera's litres plus whole m³ counted since the last reading "
                    "entered by hand (docs/monitoring.md)."), 4, 8)
    d.add(timeseries("Water per hour", [tsdb(water())],
                     unit="litre", bars=True, display_name="Water", decimals=0,
                     color={"mode": "fixed", "fixedColor": SLOTS[0]}), 8, 8)
    d.add(timeseries("Water per day", [tsdb(water(every="1 day"))],
                     unit="litre", bars=True, display_name="Water", decimals=0, time_from="60d",
                     color={"mode": "fixed", "fixedColor": SLOTS[0]}), 6, 8)
    d.add(timeseries("Night-time water (02–05)", [tsdb(water(every="1 day", extra=NIGHT))],
                     unit="litre", bars=True, display_name="Night use", decimals=1, time_from="60d",
                     thr=thresholds(GOOD, (5, WARN), (20, BAD)), color={"mode": "thresholds"},
                     desc="Water used between 02:00 and 05:00. A few litres every night points at a "
                          "running toilet or a dripping tap."), 6, 8)

    month = since("30 days")
    d.add(stat("Showers per day (30 days)", [tsdb(showers('SELECT count(*) / 30.0 AS "Value" FROM showers', month),
                                                  fmt="table")], decimals=1, graph=False,
               desc="Upstairs showers: a sharp rise in the bathroom's humidity while the water runs."), 6, 4)
    d.add(stat("Typical shower (30 days)", [tsdb(showers(
        'SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY minutes) AS "Value" FROM showers', month), fmt="table")],
               unit="m", decimals=0, graph=False, desc="Median minutes with the water running."), 6, 4)
    d.add(stat("Water per shower (30 days)", [tsdb(showers('SELECT avg(litres) AS "Value" FROM showers', month), fmt="table")],
               unit="litre", decimals=0, graph=False), 6, 4)
    d.add(stat("Showers' share of all water (30 days)", [tsdb(showers(
        f'SELECT 100 * sum(litres) / (SELECT sum("Value") FROM ({water(month)}) w) AS "Value" FROM showers', month),
        fmt="table")], unit="percent", decimals=0, graph=False), 6, 4)
    d.add(timeseries("Shower length", [tsdb(showers('SELECT time, minutes AS "Value" FROM showers ORDER BY 1'))],
                     unit="m", decimals=0, display_name="Minutes", time_from="90d", line=0, fill=0, points="always",
                     color={"mode": "fixed", "fixedColor": SLOTS[0]},
                     desc="One dot per upstairs shower, from the water meter. Other water use at the same time is "
                          "included. Pauses under 10 minutes count as the same shower."), 14, 8)
    d.add(timeseries("Showers per month", [tsdb(showers(f'''
SELECT time_bucket('1 month', time, {HEL}) AS time, count(*) AS "Value" FROM showers GROUP BY 1 ORDER BY 1'''))],
                     bars=True, decimals=0, display_name="Showers", time_from="1y",
                     color={"mode": "fixed", "fixedColor": SLOTS[0]}), 10, 8)
    return d


def climate_dashboard():
    d = Dashboard("home-climate", "Home · Climate", folder="Home", tags=["home"], time="now-48h",
                  description="SwitchBot temperature/humidity sensors indoors, outdoors and around the 3D printer.")

    d.row("Floorplan")
    for plan, title in (("default", "Downstairs and outdoors"), ("upstairs", "Upstairs")):
        d.add(picture(title, [tsdb(floorplan(plan), fmt="table")], "svg",
                      desc="Temperature where each sensor is and humidity indoors, at the end of the dashboard's time range, so "
                           "moving the range shows an earlier moment. Rooms turn blue below "
                           f"{PLAN_NEUTRAL:g} °C and orange above it. Yellow dots are lights that are on, rings are "
                           "lights that are off; rooms without a sensor stay grey. The layout comes from homectl."), 12, 20)

    d.row("Now")
    d.add(stat("Indoors", [tsdb(ble_now("tempc", INDOOR))],
               unit="celsius", decimals=1, display_name=BY_PLACE, graph=False, text_mode="value_and_name",
               thr=thresholds(SLOTS[0], (19, GOOD), (24, WARN), (26, BAD)), color_mode="value"), 16, 4)
    d.add(stat("Outdoors", [tsdb(ble_now("tempc", {OUTSIDE_ID: "Outside"}))],
               unit="celsius", decimals=1, graph=False, display_name="Outside",
               thr=thresholds(SLOTS[0])), 4, 4)
    d.add(stat("Indoor humidity", [tsdb(f'SELECT avg("Value") AS "Value" FROM ({ble_now("hum", INDOOR)}) l',
                                        fmt="table")], unit="humidity", decimals=0, graph=False,
               thr=thresholds(WARN, (30, GOOD), (60, WARN)), desc="Average of the indoor sensors; 30–60 % is comfortable."), 4, 4)

    d.row("Indoors")
    d.add(timeseries("Temperature", [tsdb(ble("tempc", INDOOR))], unit="celsius", decimals=1, fill=0,
                     display_name=BY_PLACE, overrides=fixed_colors(dict(zip(INDOOR.values(), SLOTS))),
                     legend="right", legend_calcs=["min", "max", "lastNotNull"]), 16, 9)
    d.add(table("Today", [tsdb(ble("tempc", INDOOR, rng=TODAY, every="10 minutes"))],
                unit="celsius", decimals=1, display_name=BY_PLACE,
                transformations=[reduce_rows(["min", "max"]),
                                 organize(rename={"Field": "Room", "Min": "Low", "Max": "High"})],
                sort=("Room", False)), 8, 9)
    d.add(timeseries("Relative humidity", [tsdb(ble("hum", INDOOR))], unit="humidity", decimals=0, fill=0,
                     display_name=BY_PLACE, overrides=fixed_colors(dict(zip(INDOOR.values(), SLOTS))),
                     legend="right"), 16, 8)
    d.add(timeseries("Outdoor air heated to 22 °C", [tsdb(f'''
SELECT * FROM (
  SELECT $__timeGroupAlias(time, $__interval), avg(hum) * exp(0.0624 * (avg(tempc) - 22)) AS "Value"
  FROM mqtt_consumer
  WHERE $__timeFilter(time) AND device_id = {lit(OUTSIDE_ID)} AND (tempc IS NOT NULL OR hum IS NOT NULL)
  GROUP BY 1) o
WHERE "Value" IS NOT NULL ORDER BY 1''')],
                     unit="humidity", decimals=0, display_name="RH at 22 °C", fill=10,
                     thr=thresholds(BAD, (25, WARN), (35, GOOD)), thresholds_style="line+area",
                     color={"mode": "fixed", "fixedColor": SLOTS[0]},
                     desc="What outdoor air becomes once warmed indoors: when this is low, ventilation "
                          "dries the house out and a humidifier helps."), 8, 8)

    d.add(timeseries("Bathroom drying time after a shower", [
        tsdb(showers(f'''
, dry AS MATERIALIZED ({DRYING})
SELECT time, minutes AS "Shower", NULL::double precision AS "Monthly median" FROM dry
UNION ALL
SELECT to_timestamp(avg(extract(epoch FROM time))), NULL, percentile_cont(0.5) WITHIN GROUP (ORDER BY minutes)
FROM dry GROUP BY date_trunc('month', time, {HEL}) ORDER BY 1'''))],
        unit="suffix: min", decimals=0, minv=0, maxv=120, fill=0, time_from="1y",
        overrides=fixed_colors({"Shower": SLOTS[0], "Monthly median": SLOTS[1]})
        + [by_name("Shower", custom__drawStyle="points", custom__pointSize=4)],
        desc="Minutes from the end of an upstairs shower until 80 % of the added humidity is gone. A lasting rise means "
             "weaker ventilation: a dirty valve or filter, or a fan problem. Showers that took over two hours are cut off."), 24, 8)

    d.add(timeseries("Air conditioner", [tsdb(f'''
SELECT {bucket(None)}, avg(room_temperature) AS "Room", avg(set_temperature) FILTER (WHERE power) AS "Target while on"
FROM (SELECT time, room_temperature, set_temperature, power FROM ac
      UNION ALL
      SELECT time, room_temperature, set_temperature, hours_heat + hours_cool + hours_dry + hours_fan + hours_auto > 0
      FROM ac_daily) a
WHERE {where(RANGE)} GROUP BY 1 ORDER BY 1''')], unit="celsius", decimals=1, fill=0,
                     overrides=fixed_colors({"Room": SLOTS[0], "Target while on": SLOTS[1]}),
                     desc="From MELCloud every 15 minutes, daily means before 2027. The room temperature is measured at the indoor unit, near the "
                          "ceiling. The target shows only while the unit is on."), 24, 7)

    d.row("Outdoors")
    d.add(timeseries("Temperature", [tsdb(ble("tempc", OUTDOOR))], unit="celsius", decimals=1, fill=0,
                     display_name=BY_PLACE, overrides=fixed_colors(dict(zip(OUTDOOR.values(), SLOTS))),
                     legend="right", legend_calcs=["min", "max", "lastNotNull"]), 16, 8)
    d.add(timeseries("Daily range outside", [tsdb(ble("tempc", {OUTSIDE_ID: "Low"}, every="1 day", fn="min")),
                                             tsdb(ble("tempc", {OUTSIDE_ID: "High"}, every="1 day", fn="max"))],
                     unit="celsius", decimals=1, display_name=BY_PLACE, time_from="60d", fill=0, points="always",
                     overrides=fixed_colors({"Low": SLOTS[0], "High": SLOTS[1]})), 8, 8)

    d.row("Weather (FMI)")
    d.add(barchart("Forecast, next 48 hours", [tsdb(fmi_forecast("Temperature"))], unit="celsius", decimals=0,
                   thr=thresholds(SLOTS[0], (0, SLOTS[2]), (15, SLOTS[1])), color={"mode": "thresholds"},
                   label_spacing=100, desc="The Finnish Meteorological Institute's forecast for home, updated hourly."),
          16, 7)
    d.add(barchart("Rain, next 48 hours", [tsdb(fmi_forecast("Precipitation1h"))], unit="lengthmm",
                   decimals=1, color={"mode": "fixed", "fixedColor": SLOTS[0]}, label_spacing=100), 8, 7)
    d.add(timeseries("Outside: own sensor vs FMI", [
        tsdb(ble("tempc", {OUTSIDE_ID: "Front yard sensor"})),
        tsdb(fmi_observed({"t2m": "FMI Espoo Tapiola"}))],
        unit="celsius", decimals=1, fill=0, display_name=BY_PLACE,
        overrides=fixed_colors({"Front yard sensor": SLOTS[1], "FMI Espoo Tapiola": SLOTS[0]}),
        desc="The front-yard SwitchBot next to the nearest official station, about 4 km away. Sun on the "
             "sensor shows up as afternoon peaks."), 12, 8)
    d.add(timeseries("Wind", [tsdb(fmi_observed({"ws_10min": "Wind", "wg_10min": "Gusts"}))], unit="velocityms",
                     decimals=1, fill=0, display_name=BY_PLACE,
                     overrides=fixed_colors({"Wind": SLOTS[0], "Gusts": SLOTS[3]})), 6, 8)
    d.add(timeseries("Rain", [tsdb(fmi_observed({"r_1h": "Rain"}, every="1 hour", fn="max"))], unit="lengthmm",
                     decimals=1, bars=True, display_name="Rain", color={"mode": "fixed", "fixedColor": SLOTS[0]},
                     desc="Hourly precipitation at the station."), 6, 8)

    return d


def fmi_observed(params, every=None, fn="mean"):
    """FMI station observations, one series per param, labelled `place`."""
    return f'''
SELECT {bucket(every)}, place, {agg(fn, "value")} AS "Value"
FROM fmi_observation JOIN {values(params, "param", "place")} USING (param)
WHERE $__timeFilter(time) AND param IN {in_list(params)}
GROUP BY 1, 2 ORDER BY 1'''


def fmi_forecast(param):
    """The latest FMI forecast for home, from the current hour on."""
    return f'''
SELECT time, value AS "Value" FROM fmi_forecast
WHERE param = {lit(param)} AND time >= date_trunc('hour', now()) AND time < now() + interval '48 hours'
ORDER BY 1'''


def batteries():
    """Last battery report per device in the last 14 days: our BLE sensors and every Zigbee device."""
    return f'''
WITH ble AS (
  SELECT DISTINCT ON (device_id) place AS device, 'SwitchBot (BLE)' AS kind, batt AS battery, time AS seen
  FROM mqtt_consumer JOIN {values(ALL_BLE, "device_id", "place")} USING (device_id)
  WHERE time > now() - interval '14 days' AND device_id IN {in_list(ALL_BLE)} AND batt IS NOT NULL
  ORDER BY device_id, time DESC),
zigbee AS (
  SELECT DISTINCT ON (device_id) device_id AS device, 'Zigbee' AS kind, battery, time AS seen
  FROM mqtt_consumer
  WHERE time > now() - interval '14 days' AND integration_id = 'zigbee2mqtt' AND battery IS NOT NULL
  ORDER BY device_id, time DESC)
SELECT device, kind, battery, seen, extract(epoch FROM now() - seen) / 3600 AS hours
FROM (SELECT * FROM ble UNION ALL SELECT * FROM zigbee) b'''


LOW_BATTERY = 3  # matches the "Battery low" alert in grafana-alerting.sops.yaml
# The BLE sensors the alert checks: all but the patio display.
BATTERY_BLE = {k: v for k, v in ALL_BLE.items() if k != "A4C138FD13EF"}


def low_batteries():
    """Count of devices at or below LOW_BATTERY, as the alert sees them: BLE sensors by their 24 h mean
    (smoothing cold dips), Zigbee devices by their last report in 3 days."""
    return f'''
SELECT count(*) AS "Value" FROM (
  SELECT avg(batt) AS level
  FROM mqtt_consumer
  WHERE device_id IN {in_list(BATTERY_BLE)} AND batt IS NOT NULL AND time > now() - interval '24 hours'
  GROUP BY device_id
  UNION ALL
  (SELECT DISTINCT ON (device_id) battery
   FROM mqtt_consumer
   WHERE integration_id = 'zigbee2mqtt' AND battery IS NOT NULL AND time > now() - interval '3 days'
   ORDER BY device_id, time DESC)) l
WHERE level <= {LOW_BATTERY}'''


def devices_dashboard():
    d = Dashboard("home-devices", "Home · Devices", folder="Home", tags=["home"], time="now-7d", refresh="5m",
                  description="Batteries, radio links and silent sensors.")

    d.row("Alarm")
    d.add(state_timeline("Verisure alarm", [alarm()], mappings=ALARM, color={"mode": "thresholds"},
                         display_name="Alarm",
                         thr=thresholds(MUTED), show_values="auto",
                         desc="Mode from Verisure's API, looked up on each arm/disarm push. 'Armed' means the push "
                              "arrived but the mode lookup did not answer."), 24, 4)

    d.row("Batteries")
    d.add(table("Batteries (lowest first)", [tsdb(batteries() + "\nORDER BY battery", fmt="table")], cell_height="sm",
                overrides=[
                    by_name("battery", unit="percent", displayName="Battery", min=0, max=100,
                            thresholds=thresholds(BAD, (15, WARN), (30, GOOD)),
                            custom__cellOptions={"type": "gauge", "mode": "basic", "valueDisplayMode": "text"},
                            custom__width=260),
                    by_name("seen", unit="dateTimeFromNow", displayName="Last report"),
                    by_name("hours", displayName="Hours silent", decimals=1,
                            thresholds=thresholds(GOOD, (3, WARN), (24, BAD)),
                            custom__cellOptions={"type": "color-text"}),
                    by_name("device", displayName="Device"),
                    by_name("kind", displayName="Type"),
                ], transformations=[organize(order=["device", "kind", "battery", "seen", "hours"])]), 14, 16)
    d.add(stat(f"At or below {LOW_BATTERY} %", [tsdb(low_batteries(), fmt="table")],
               graph=False, thr=thresholds(GOOD, (1, WARN)), nulls="0",
               desc="Devices to swap batteries in soon, by the same rule as the Battery low alert "
                    "(BLE sensors by their 24 h mean)."), 5, 4)
    d.add(stat("Silent for 24 h+", [tsdb(f"SELECT count(*) AS hours FROM ({batteries()}) b WHERE hours > 24",
                                         fmt="table")],
               graph=False, thr=thresholds(GOOD, (1, BAD)), nulls="0",
               desc="Battery devices that reported nothing for a day: dead battery or out of range."), 5, 4)
    d.add(bargauge("Weakest Zigbee links", [tsdb('''
SELECT device_id AS device, avg(linkquality) AS "Value"
FROM mqtt_consumer
WHERE time > now() - interval '1 day' AND integration_id = 'zigbee2mqtt' AND linkquality IS NOT NULL
GROUP BY 1 ORDER BY 2 LIMIT 12''', fmt="table")], unit="none", decimals=0, minv=0, maxv=255,
                   display_name="${__field.labels.device}", values=True,
                   thr=thresholds(BAD, (40, WARN), (80, GOOD)),
                   desc="Average link quality over the last day (0–255). Under ~40 the device needs a closer router."),
          10, 12)
    d.row("BLE sensors")
    d.add(timeseries("Sensor batteries", [tsdb(ble("batt", ALL_BLE, every="12 hours"))], unit="percent", minv=0,
                     maxv=100, display_name=BY_PLACE, time_from="30d", fill=0, legend="right"), 24, 9)
    return d


def overview_house(d):
    """House tiles for the top-level overview dashboard."""
    d.add(stat("Spot price", [SPOT_NOW], unit="c/kWh",
               decimals=2, thr=PRICE_THR, graph=False,
               links=[{"title": "Energy", "url": "/d/home-energy"}]), 3, 4)
    d.add(stat("Plugs now", [tsdb(PLUGS_NOW, fmt="table")], unit="watt", decimals=0, graph=False), 3, 4)
    d.add(stat("Plug cost today", [COST_TODAY],
               unit="currencyEUR", decimals=2, graph=False), 3, 4)
    d.add(stat("Water today", [tsdb(WATER_TODAY, fmt="table")], unit="litre",
               decimals=0, graph=False), 3, 4)
    d.add(stat("Outside", [tsdb(ble_now("tempc", {OUTSIDE_ID: "Outside"}))],
               unit="celsius", decimals=1, graph=False, display_name="Outside",
               links=[{"title": "Climate", "url": "/d/home-climate"}]), 3, 4)
    d.add(stat("Indoors (avg)", [tsdb(f'SELECT avg("Value") AS "Value" FROM ({ble_now("tempc", INDOOR)}) l',
                                      fmt="table")],
               unit="celsius", decimals=1, graph=False, thr=thresholds(SLOTS[0], (19, GOOD), (25, WARN))), 3, 4)
    d.add(stat("Freezer", [tsdb(ble_now("tempc", {"D43535302778": "Freezer"}))],
               unit="celsius", decimals=1, graph=False, thr=thresholds(GOOD, (-15, WARN), (-10, BAD))), 3, 4)
    d.add(stat("Low batteries", [tsdb(low_batteries(), fmt="table")], graph=False,
               thr=thresholds(GOOD, (1, WARN)), nulls="0", links=[{"title": "Devices", "url": "/d/home-devices"}]), 3, 4)
