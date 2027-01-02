# Adding Grafana Dashboards
telemetry.lhre.org/grafana/ (dm any of the Telemetry members for password access)

Dashboards in `analysis/database/dashboards/<car>/<mode>/*.json` are auto-provisioned by Grafana when `stack/server_devtool.sh` starts ingest (options 1/2/3/4/Q/W/Z).

## Change a dashboard from this repo
Grafana does not save changes over a dashboard from this repo. The JSON file is
the only source. You can still edit the panels on the site to try a change.

- To keep the change for the team, edit the dashboard on the site and click
  **Save**. Under **Advanced options**, select the **Classic** model, which is
  the format of the files here. Copy the JSON into the file in
  `analysis/database/dashboards`, and open a PR.
- To keep the change for yourself, open the menu next to **Save**, select
  **Save as copy** and give a new name. Grafana keeps copies when it restarts or a file changes.
  Copies exist only on that server.

## Realtime Dashboards
1. Create a regular new dashboard
2. Select "Real Time Data" as Data Source
3. Set the Topic to "grafana_data_<car_name>" (e.g. "grafana_data_angelique")
4. Set **Fields** to the fields that the panel shows. The reason is below.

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
- For a scatter plot of a full run, keep one point in each cell of a grid. See
  `driver_style.json`. The browser stops for seconds to draw 500,000 points.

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

`//apps/telemetry/stack/tests:orion_dashboard_sql_test` runs each Orion query.
