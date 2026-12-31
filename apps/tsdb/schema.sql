-- Schema of the tsdb database (TimescaleDB), see docs/monitoring.md.
-- Run once at bootstrap (postInitApplicationSQLRefs, as the superuser) and
-- safe to re-run: psql -v ON_ERROR_STOP=1 -d tsdb -f schema.sql
--
-- One hypertable per InfluxDB measurement, in Telegraf's outputs.postgresql
-- layout: a `time` column, one text column per tag and one typed column per
-- field. Telegraf (role tsdb) adds columns for new fields itself.
-- InfluxDB's nordpool bucket (measurement price) is table nordpool_price.
--
-- Tables whose writers re-send the same points (FMI, Fingrid, Datahub, Nord
-- Pool) have an upsert trigger: a re-sent point (same tags and time) replaces
-- the old one, as it did in InfluxDB. It is a trigger rather than a unique
-- index because TimescaleDB checks unique indexes on compressed chunks before
-- the trigger runs, and Telegraf can't send ON CONFLICT. The live
-- MQTT/NIBE/ESPHome tables are append-only.

BEGIN;
SET ROLE tsdb;

-- Re-sent point = same tags and time: the new row replaces the old one.
-- Rows already sent in the same statement are visible here, so duplicates
-- within one COPY are handled too.
CREATE OR REPLACE FUNCTION replace_point() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
  cond text := 'time = $1.time';
  col text;
BEGIN
  -- The InfluxDB backfill deletes its range first and sets this to skip the
  -- per-row lookup.
  IF current_setting('tsdb.skip_replace', true) = 'on' THEN
    RETURN NEW;
  END IF;
  FOREACH col IN ARRAY TG_ARGV LOOP
    cond := cond || format(' AND %1$I IS NOT DISTINCT FROM $1.%1$I', col);
  END LOOP;
  EXECUTE format('DELETE FROM %I.%I WHERE %s', TG_TABLE_SCHEMA, TG_TABLE_NAME, cond) USING NEW;
  RETURN NEW;
END $$;

CREATE OR REPLACE PROCEDURE tsdb_table(
  name text, columns text, chunk interval, segmentby text, index_cols text,
  upsert_key text DEFAULT NULL)
LANGUAGE plpgsql AS $$
BEGIN
  IF to_regclass(name) IS NOT NULL THEN
    RETURN;
  END IF;
  EXECUTE format('CREATE TABLE %I (time timestamptz NOT NULL, %s)', name, columns);
  PERFORM create_hypertable(name::regclass, by_range('time', chunk));
  EXECUTE format('CREATE INDEX %I ON %I (%s, time DESC)', name || '_series', name, coalesce(upsert_key, index_cols));
  IF upsert_key IS NOT NULL THEN
    EXECUTE format('CREATE TRIGGER replace_point BEFORE INSERT ON %I FOR EACH ROW EXECUTE FUNCTION replace_point(%s)',
                   name, (SELECT string_agg(quote_literal(trim(c)), ', ') FROM unnest(string_to_array(upsert_key, ',')) c));
  END IF;
  -- Columnstore: chunks older than 7 days are compressed, one segment per series.
  EXECUTE format('ALTER TABLE %I SET (timescaledb.enable_columnstore, timescaledb.segmentby = %L, timescaledb.orderby = %L)',
                 name, segmentby, 'time DESC');
  CALL add_columnstore_policy(name::regclass, after => interval '7 days');
END $$;

-- MQTT devices via telegraf-home. Tags as Telegraf sets them; fields are
-- added by Telegraf (and the backfill) as devices report them. A field whose
-- InfluxDB type differed in some weeks keeps those values in <field>_<type>
-- (for example sensor_value_string).
CALL tsdb_table('mqtt_consumer',
  'kind text, integration_id text, device_id text, topic text, name text, entity text, '
  'mac text, brand text, model text, model_id text, type text',
  '1 day', 'integration_id, device_id', 'device_id');
CREATE INDEX IF NOT EXISTS mqtt_consumer_integration ON mqtt_consumer (integration_id, time DESC);

CALL tsdb_table('esphome', 'component text, device_id text, entity text, topic text, value double precision',
  '7 days', 'device_id, entity', 'device_id, entity');
CALL tsdb_table('esphome_binary', 'component text, device_id text, entity text, topic text, value text',
  '7 days', 'device_id, entity', 'device_id, entity');

-- telegraf-cloud
CALL tsdb_table('nibe', 'id text, name text, unit text, value double precision',
  '7 days', 'id', 'id');
CALL tsdb_table('nibe_connection', 'device text, value text', '30 days', 'device', 'device');
CALL tsdb_table('verisure', 'topic text, value text', '30 days', 'topic', 'topic');
CALL tsdb_table('fmi_observation', 'param text NOT NULL, value double precision',
  '7 days', 'param', NULL, 'param');
CALL tsdb_table('fmi_forecast', 'param text NOT NULL, value double precision',
  '30 days', 'param', NULL, 'param');
CALL tsdb_table('fmi_daily', 'param text NOT NULL, value double precision',
  '365 days', 'param', NULL, 'param');
CALL tsdb_table('fingrid', 'series text NOT NULL, value double precision',
  '7 days', 'series', NULL, 'series');
CALL tsdb_table('fingrid_hourly', 'series text NOT NULL, value double precision',
  '90 days', 'series', NULL, 'series');

-- scripts/datahub-import.py (hourly, then 15-minute energy)
CALL tsdb_table('electricity', 'source text NOT NULL, resolution text NOT NULL, kwh double precision',
  '90 days', 'source, resolution', NULL, 'source, resolution');

-- Nord Pool spot price in c/kWh incl. VAT (nordpool-mqtt, spot-price-backfill.py)
CALL tsdb_table('nordpool_price', 'id text NOT NULL, price double precision',
  '90 days', 'id', NULL, 'id');

-- Air conditioner (apps/melcloud-poller). The daily kWh are re-sent until they are final. ac_daily is MELCloud history
-- loaded once: mean temperatures and hours per mode for the days before `ac` starts.
CALL tsdb_table('ac', 'device text, mode text, power boolean, room_temperature double precision, '
  'set_temperature double precision', '30 days', 'device', 'device');
CALL tsdb_table('ac_energy', 'device text NOT NULL, mode text NOT NULL, kwh double precision',
  '365 days', 'device, mode', NULL, 'device, mode');
CALL tsdb_table('ac_daily', 'device text NOT NULL, room_temperature double precision, set_temperature double precision, '
  'hours_heat double precision, hours_cool double precision, hours_dry double precision, '
  'hours_fan double precision, hours_auto double precision',
  '365 days', 'device', NULL, 'device');

-- Full water meter readings in m³, entered by hand (docs/monitoring.md). The camera reads only the dials below 1 m³.
CREATE TABLE IF NOT EXISTS water_meter_reading (
  time timestamptz PRIMARY KEY,
  m3 double precision NOT NULL
);

-- Lights: hourly on-share and light level (0-1, already raised to the bulbs' dimming curve), kept small enough for
-- dashboards. LIFX and Twinkly lights publish once a minute only while on, so `n` is their time on.
CREATE MATERIALIZED VIEW IF NOT EXISTS light_hourly WITH (timescaledb.continuous) AS
SELECT time_bucket('1 hour', time) AS time, integration_id, device_id, count(*) AS n,
       avg(CASE WHEN state = 'OFF' THEN 0 ELSE 1 END)::double precision AS on_share,
       avg(CASE WHEN state = 'OFF' THEN 0
                ELSE power(least(brightness / CASE integration_id WHEN 'zigbee2mqtt' THEN 254.0 ELSE 1.0 END, 1.0), 2.2)
           END)::double precision AS level
FROM mqtt_consumer
WHERE brightness IS NOT NULL AND integration_id IN ('zigbee2mqtt', 'lifx', 'twinkly')
GROUP BY 1, 2, 3
WITH NO DATA;
SELECT add_continuous_aggregate_policy('light_hourly', start_offset => interval '3 days',
  end_offset => interval '1 hour', schedule_interval => interval '1 hour', if_not_exists => true);

-- Watts per light, entered by hand (docs/monitoring.md): off, on at minimum brightness, on at full brightness.
CREATE TABLE IF NOT EXISTS light_power (
  integration_id text NOT NULL,
  device_id text NOT NULL,
  model text NOT NULL,
  standby_w double precision NOT NULL,
  base_w double precision NOT NULL,
  max_w double precision NOT NULL,
  PRIMARY KEY (integration_id, device_id)
);

RESET ROLE;

-- Grafana reads everything, including tables Telegraf creates later.
GRANT USAGE ON SCHEMA public TO grafana_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO grafana_ro;
ALTER DEFAULT PRIVILEGES FOR ROLE tsdb IN SCHEMA public GRANT SELECT ON TABLES TO grafana_ro;

-- homectl's widgets read only the sensor history and the spot prices.
GRANT USAGE ON SCHEMA public TO homectl_ro;
GRANT SELECT ON mqtt_consumer, nordpool_price TO homectl_ro;
COMMIT;
