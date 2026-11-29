# Dashboard cards

Each card has a **Language** field. Leave it on **Use integration language**
or select a language for that card. The override also applies to the manual
heating and absence dialogs opened from the corresponding dashboard cards.

## Heat retention

The integration loads the card automatically; no dashboard resource setup is
needed. Restart Home Assistant after updating, then refresh your browser.
Add the **ThermalPilot heat retention** card from the dashboard card picker.
If you previously added `/thermal_pilot/heat-retention-card.js` manually under
**Settings → Dashboards → Resources**, you can remove that resource entry;
existing cards keep the same configuration.
Its visual editor lets you set an optional title and choose columns; Room is
always included. Leave the title blank to show only the table. The card follows the integration's language setting unless you choose a card language. It refreshes
every minute and supports sorting by clicking the column headers. Garages stay
in their own group at the bottom. Dashboard viewers can read the table without
access to ThermalPilot's admin settings or heating controls.

Example manual card configuration:

```yaml
type: custom:thermal-pilot-heat-retention-card
title: Room heat retention  # Optional
columns:
  - loss_6h
  - drop_1c
  - cooling_speed
```

Omit `columns` to show all columns, or use `columns: []` for Room only.
Rooms still learning show a Learning badge and blank numeric cells. The former
Model column has been removed; old `model` column entries are ignored.
If more than one ThermalPilot integration is loaded, select the integration in
the card editor. Optional YAML keys are `entry_id`, `language` (`auto` or an integration language
code such as `fi`), `sort_by` (`room`, `loss_6h`,
`drop_1c`, or `cooling_speed`) and `sort_direction` (`asc` or `desc`).
The cooling-speed badges remain approximate model comparisons, not certified
energy-efficiency ratings.

## Heating plan

Add **ThermalPilot heating plan** from the dashboard card picker. The integration
loads it automatically. The card shows the Plan chart's legend, electricity
prices, hourly weather, room timelines, garages and zones. Explanatory text above and
below the chart is omitted. Its optional title is blank by default, and it uses
the integration's language unless a card language is selected. Hover, focus or tap a chart bar to see details.
The chart refreshes every minute and adapts to the card width. Room temperature
labels include an arrow when the current thermostat target is boosted or reduced.
Hover, focus, or tap the arrow to see the adjustment.

```yaml
type: custom:thermal-pilot-plan-chart-card
title: Heating plan  # Optional
show_weather: true
show_prices: true
show_cop: true
show_manual_controls: false
```

If multiple ThermalPilot integrations are loaded, choose one in the visual
editor, or specify its `entry_id` in YAML. The optional `language`
setting accepts `auto` (use the integration language) or a supported language
code such as `en` or `fi`.

Use the editor’s **Show weather forecast** and **Show electricity prices** switches
to show either chart, both, or just heating timelines. Both default to enabled.
Weather appears only when the configured weather source provides an hourly
forecast; daily forecasts are not expanded into invented hourly readings.
The weather timeline always fits the card width and reduces weather-label density
on narrow cards.


**Show heat pump COP chart** is available when the selected integration uses an
air-to-water heat pump with a configured COP sensor. It is enabled by default
and shows measured COP points and the dashed forecast above the weather.

**Show manual heating and cooling controls** is off by default and available
only to Home Assistant administrators. Enable it to use the same timed session
controls and device safeguards as the integration's Plan tab. The card shows
controls only for the modes supported by each controller.

## Manual heating

Add **ThermalPilot manual heating** from the dashboard card picker. Choose one
or more rooms and optionally enter a title for the group. Rooms appear
alphabetically by default. Drag the handles to save a custom order. New rooms
then appear at the end of that order.

Press a room button to open the same manual heating dialog as the Plan tab.
Use it to heat immediately or to schedule, change or cancel heating. The flame
fills when the room is heating. A clock marks a pending schedule. Hover over
or focus the button to see its target time and temperature.

Manual heating requires a Home Assistant administrator and uses the same
device limits and control settings as the integration.

## Away calendar

Add **ThermalPilot away calendar** from the dashboard card picker. It defaults
to the full width of a section. Set an optional title in the card editor.

The card shows five absences per page, with active periods first and upcoming
periods in start-time order. Use the calendar button to open ThermalPilot's
scheduling dialog and add, edit or cancel an absence. Viewing and managing the
calendar requires a Home Assistant administrator.

## Status

Add **ThermalPilot status** from the dashboard card picker. Set an optional title
in the card editor. The card is read-only and requires a Home Assistant
administrator because it displays room and presence information.

The card shows the current operating mode. Other badges appear when relevant,
including active absence, seasonal fallback, missing required sources, controller
errors, manual or scheduled heating and cooling, solar heating, and garage-door
warnings or heating protection. Hover, focus or tap a badge to see its details.

## History

Add **ThermalPilot history** from the dashboard card picker. The card uses the
same timeline as the integration's History tab. Choose an optional title and
language, and show or hide outdoor temperature and electricity prices from the
card editor. Rooms, zones, fireplaces and garages remain in the timeline.

Use **Hide past plans** and **Period** above the chart. The dashboard remembers
these options in the current browser independently of the integration's History
tab. The 14-day and 30-day periods use hourly summaries. Viewing history
requires a Home Assistant administrator, as in the integration's History tab.
