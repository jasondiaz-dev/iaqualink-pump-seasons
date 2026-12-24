# iAquaLink Pump Seasons for Home Assistant

Switch the variable speed pumps on a Jandy AquaLink RS between **winter** and **summer** speeds, and see their live
speed and power.

Why: on an AquaLink RS the freeze protection speed is only a minimum. If a pump's normal speed is higher, freeze
protection runs at the normal speed. To keep the pumps gentle in a freeze, for example so home batteries last through an
outage, the normal speed has to come down for the winter too. This does both, and checks that they stuck.

## What you need

- An AquaLink RS with an iAquaLink web connection that works in the iAquaLink app
- At least one variable speed pump set up on the controller, with speeds in RPM. Tested with Jandy ePumps only
- Home Assistant 2026.10 or newer

It works next to Home Assistant's own iAquaLink integration and does not touch it.

> **Early version.** Tested against a simulated controller. On a real one, reading has been checked; switching has not yet.

## Before you start

**Write down your current speeds** (iAquaLink web portal: Menu, System Setup, VSP Setup, Speed Setup), including each
pump's Freeze Protect Speed. It is the only way back if something goes wrong.

## Setup

1. With [HACS](https://hacs.xyz): open HACS, choose **Custom repositories** in the three-dot menu, add
   `https://github.com/jasondiaz-dev/iaqualink-pump-seasons` with type **Integration**, then download
   **iAquaLink Pump Seasons** and restart Home Assistant.
   Without HACS: copy `custom_components/iaqualink_pumps` into the `custom_components` folder of your Home Assistant
   configuration, and restart.
2. Settings, Devices & services, Add integration, **iAquaLink Pump Seasons**. Sign in with your iAquaLink account.
3. Choose your second pump, if you have one, and which season your speeds are for now.
4. On the device page, set the speeds for the other season. Nothing is sent to the pumps yet.
5. Press **Switch to winter** or **Switch to summer** when the season changes.

A switch takes a minute or two. It turns running pumps off, saves the new speeds, reads them back, and turns the same
pumps on again. You get a notification with the result.

## How low can the winter speed go?

Water has to keep moving in every exposed pipe. Turn the pumps on at the new speed and look at every return, spillover
and waterfall: each needs steady flow, not a drip. Pipes without flow can freeze and burst whatever the speed is.

## Dashboard card that asks first

```yaml
type: entities
title: Pool season
entities:
  - sensor.pool_pumps_season
  - binary_sensor.pool_pumps_speeds_differ_from_season
  - sensor.pool_pumps_filter_pump_speed
  - sensor.pool_pumps_filter_pump_power
  - type: button
    name: Switch to winter
    icon: mdi:snowflake
    action_name: Switch
    tap_action:
      action: perform-action
      perform_action: button.press
      target:
        entity_id: button.pool_pumps_switch_to_winter
      confirmation:
        text: Switch the pool pumps to winter speeds?
  - type: button
    name: Switch to summer
    icon: mdi:white-balance-sunny
    action_name: Switch
    tap_action:
      action: perform-action
      perform_action: button.press
      target:
        entity_id: button.pool_pumps_switch_to_summer
      confirmation:
        text: Switch the pool pumps to summer speeds?
  - button.pool_pumps_check_speeds
```

## If something looks wrong

- **Unfinished**: a switch stopped partway. The notification says what changed. Press **Check speeds**, or switch again.
- **Speeds differ from season**: the last check found other speeds on the controller, for example after a power cut or an
  edit on the keypad. Its details list each difference. Press the switch button for the season you want.
- **A pump was left off**: if a switch stops after turning a pump off, it stays off, and the notification and the Season
  sensor name it. Turn it on again yourself.
- A switch will not start while freeze protection, the spa or a heater is on.

## Limits

- Unofficial, and not connected with Jandy, Zodiac or Fluidra. It uses the iAquaLink web portal, and a change there can
  break it.
- It needs the internet. The speeds live on the controller, so freeze protection works without it.
- Do not use the iAquaLink app, the web portal or the wall keypad during a switch or a check. Each press checks the
  controller's screen first, but someone else's press in the same half second cannot be ruled out.
- Status is read every 5 minutes, so short runs can be missed.
- Your password is stored by Home Assistant like that of any other integration.

## Development

`scripts/test.sh` runs the tests against a simulated controller. [docs/protocol.md](docs/protocol.md) explains how the
portal works. MIT licence.
