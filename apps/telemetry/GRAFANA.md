# Adding Grafana Dashboards
telemetry.lhre.org/grafana/ (dm any of the Telemetry members for password access)

Dashboards in `analysis/database/dashboards/<car>/<mode>/*.json` are auto-provisioned by Grafana when `stack/server_devtool.sh` starts ingest (options 1/2/3/4/Q/W/Z).

## Realtime Dashboards
1. Create a regular new dashboard
2. Select "Real Time Data" as Data Source
3. Set the Topic to "grafana_data_<car_name>" (e.g. "grafana_data_angelique")
4. If all the fields appear on the dashboard:
- Time Series / If there are no default options to select only one value:
    1. Add an Override in the dashboard settings.
    2. Select "Fields with name matching regex".
    3. Type `^(?!name_of_property$).+` (i.e. `^(?!gps_heading$).+`). This essentially selects all the fields but the one you are looking for.
    4. Add an Override Property
    5. "Series > Hide in Area". This enables us to hide all the datapoints that we don't need.

`orion/real-time/orion_live_gps.json` (Live GPS) samples the stream at
`sampleIntervalMs: 20` for the 50 Hz GPS experiment (the receiver does 10/50/100
Hz). The kafka datasource does not take a template variable there, so the
value is literal in each of the five panels; to go back to 5 Hz, replace
`"sampleIntervalMs": 20,` with `200,` across the file.

## Retrospective Dashboards
1. Create a regular new dashboard.
2. Select the adequate datasource (Angelique, Telemetry...).
3. Write the corresponding SQL query (recommend asking an LLM to generate it based on your needs).

Copy the SQL of a panel in `orion/retrospect`. Orion records 100 packets each
second, so these habits decide if a panel takes 1 second or 15 seconds:

- For a live panel, read only the visible time:
  `packet.time BETWEEN $__from AND $__to`. The panel sends its query again at
  each refresh.
- For an array column such as `cells_v`, reduce each packet to one row in a
  `CROSS JOIN LATERAL`, then group by time. `UNNEST` of 140 cells before the
  `GROUP BY` makes 140 times the rows.
- Put the `LIMIT` in front of a window function or a join, not after it.
- Join only the tables whose columns you show.

Two settings decide if a live dashboard keeps up with the car:

- In a **Real Time Data** (Kafka) panel, set **Fields** to the fields that the
  panel shows. With no fields set, each panel gets every field of every message.
  Eight such panels draw about 1 frame each second.
  Do not hide the other fields with an override. It compares display names, so
  it also hides a field that the panel renames.
- For a refresh faster than 5 seconds, add the interval to
  `timepicker.refresh_intervals` in the dashboard JSON. Grafana ignores an
  interval that is not in the list, and then the dashboard never refreshes.

`//apps/telemetry/stack/tests:live_dashboards_test` checks both for Orion.

The dashboards in `orion/retrospect` open on the latest run, because **All**
reads the whole database. Keep `includeAll` off in the `Zoom` variable: if it is
on, Grafana opens on **All**. The **All** entry is a static option instead.

`//apps/telemetry/stack/tests:orion_dashboard_sql_test` runs each Orion query.
