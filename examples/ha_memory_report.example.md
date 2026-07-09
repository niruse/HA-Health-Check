# Home Assistant memory audit

Generated: 2026-01-15 21:30:00

## Executive summary

- Host RAM: **7952 MB**; running containers use **3680 MB**
- HA core process RSS: **1.1 GB**
- Swap: **1180/2621 MB used**
- HA container memory peak (since boot): **3.2 GB**
- Restart rate: **8.6/day** (~29 unclean), median uptime **0.2 h**
- Recorder DB: **2610 MB**, 10,850,000 state rows
- Heaviest integrations (state footprint): **mobile_app** (340 ent), **unifi** (300 ent), **zha** (180 ent)
- Entities: **3120 live**, 3240 registered | custom components: **12**
- Live growth rate: **+28.5 MB/min**

_This is a fictional example report with synthetic data, included to show the output format. Run the tool against your own instance for real numbers._

## T1. Apps / add-ons (per-container memory)

Host: **7952 MB RAM**, **4 CPU cores**, Docker 29.5.3, kernel 6.18.34-haos-raspi
Containers: **18 running**, 4 stopped

| app / add-on | mem (real) | mem (cache incl.) | mem limit | cpu % | restarts | uptime |
|---|---:|---:|---:|---:|---:|---:|
| homeassistant | 1126 MB | 2210 MB | none | 24.0 | 0 | 12h 04m |
| Frigate NVR <br><small>addon_xxxxxxxx_frigate</small> | 512 MB | 690 MB | none | 18.5 | 0 | 20h 41m |
| Whisper | 288 MB | 291 MB | none | 0.2 | 0 | 20h 40m |
| Node-RED <br><small>addon_a0d7b954_nodered</small> | 190 MB | 220 MB | none | 1.1 | 0 | 20h 40m |
| Plex Media Server <br><small>addon_a0d7b954_plex</small> | 175 MB | 810 MB | none | 0.3 | 0 | 20h 41m |
| hassio_supervisor | 165 MB | 220 MB | none | 0.2 | 0 | 20h 42m |
| Mosquitto broker <br><small>addon_core_mosquitto</small> | 96 MB | 110 MB | none | 0.3 | 0 | 20h 41m |
| Piper | 44 MB | 46 MB | none | 2.6 | 0 | 20h 40m |
| ESPHome | 42 MB | 58 MB | none | 0.0 | 4 | 4h 33m |
| Zigbee2MQTT <br><small>addon_xxxxxxxx_zigbee2mqtt</small> | 38 MB | 52 MB | none | 0.4 | 0 | 20h 40m |
| Portainer | 53 MB | 108 MB | none | 0.0 | 0 | 20h 41m |
| File editor | 12 MB | 18 MB | none | 0.0 | 0 | 20h 41m |
| Terminal & SSH <br><small>addon_core_ssh</small> | 6 MB | 7 MB | none | 0.0 | 0 | 19h 24m |
| hassio_dns | 19 MB | 35 MB | none | 0.2 | 0 | 20h 42m |
| hassio_audio | 6 MB | 7 MB | none | 0.1 | 0 | 20h 42m |
| hassio_observer | 7 MB | 11 MB | none | 0.0 | 0 | 20h 42m |
| hassio_cli | 2 MB | 3 MB | none | 0.0 | 0 | 20h 42m |
| hassio_multicast | 1 MB | 2 MB | none | 0.1 | 0 | 20h 42m |
| **TOTAL (running)** | **3680 MB** | | | | | |

_"none" = no memory limit set on the add-on (it can grow until it eats the host). Set limits on the heaviest ones in the add-on config._

Containers with high restart counts:
- **ESPHome**: 4 restarts

Stopped containers (0 RAM, consider pruning): addon_xxxxxxxx_vscode, sample_container_1, sample_container_2, old_test_addon

## T2. Host + HA process view

Memory + swap:
```
              total        used        free      shared  buff/cache   available
Mem:           7952        3319         447           9        4185        4610
Swap:          2621        1180        1441
```

Load average: **1.42 1.38 1.20** (over 4 CPUs => OK)

Disk usage:
```
Filesystem                Size      Used Available Use% Mounted on
/dev/sda8                31.0G     18.4G     11.1G  62% /config
overlay                  31.0G     18.4G     11.1G  62% /
```

Container memory **peak since boot**: **3.2 GB** (highwater mark - how close it got to the limit)

Top processes inside HA container (RSS):

| pid | rss | cmd |
|---|---:|---|
| 71 | 1.1g | python3 -m homeassistant --config /config |
| 139 | 42m | /usr/local/bin/python3 (stream helper spawned by a custom component) |
| 210 | 12m | /bin/go2rtc -c /tmp/go2rtc/go2rtc.yaml |

Non-core helper processes over 50 MB (spawned by add-ons/custom components):
- 0 MB (none this sample)

## T3. HA Core: components, entities, per-integration footprint

HA **2026.1.2** | loaded components: **210** | live entities: **3120** | unavailable/unknown: **86**
Registered entities: **3240** (of which **42 disabled**) | devices: **412** | config entries: **68**

**Per-integration footprint** (state memory + entity/device counts - the closest
proxy to "RAM per integration"; integrations share one process so this is relative, not exact):

| integration | live entities | state footprint | disabled |
|---|---:|---:|---:|
| mobile_app | 340 | 150 KB | 12 |
| unifi | 300 | 152 KB | 30 |
| zha | 180 | 84 KB | 1 |
| esphome | 165 | 70 KB |  |
| hue | 120 | 55 KB |  |
| systemmonitor | 112 | 50 KB |  |
| template | 98 | 44 KB |  |
| sonos | 60 | 30 KB |  |
| cast | 42 | 20 KB |  |
| mqtt | 40 | 18 KB |  |

Config-entry runtime states: loaded=64, not_loaded=3, setup_retry=1

Integrations NOT fully loaded (retrying/error - waste RAM + CPU looping):
- `example_cloud` (Example Cloud) - **setup_retry** - Unable to connect

By entity domain (state size in live API):

| domain | entities | state size |
|---|---:|---:|
| sensor | 1680 | 780 KB |
| binary_sensor | 360 | 160 KB |
| switch | 310 | 120 KB |
| light | 140 | 62 KB |
| device_tracker | 100 | 60 KB |

Biggest single entities (large attributes bloat every state write + recorder row):
- 7.8 KB `sensor.network_client_map`
- 6.4 KB `sensor.solar_forecast_detail`
- 3.0 KB `sensor.backup_state`

## T4. Custom components, logs, config red flags

.storage (registries + restore_state, all kept in RAM): **9.4 MB**

Custom components (12) - #1 leak suspects, they skip HA quality review:

| component | version | disk size | pip reqs |
|---|---|---:|---:|
| `hacs` | 2.0.5 | 46.6 MB | 1 |
| `frigate` | 5.0.1 | 3.1 MB | 1 |
| `alarmo` | 1.10.4 | 2.6 MB |  |
| `spook` | 5.0.0 | 2.5 MB |  |
| `sample_integration` | 0.0.1 | 120 KB |  |
| `powercalc` | 1.13.0 | 900 KB | 2 |
| `localtuya` | 5.2.3 | 775 KB |  |
| `browser_mod` | 2.3.2 | 640 KB |  |
| `scheduler` | 3.3.1 | 520 KB |  |
| `waste_collection_schedule` | 2.x | 480 KB | 1 |
| `average` | 2.4.0 | 90 KB |  |
| `proof` | 0.0.1 | 40 KB |  |

Slowest integrations to set up at boot (heavy load often = heavy RAM):

| integration | setup time |
|---|---:|
| `frigate` | 12.4 s |
| `zha` | 8.1 s |
| `recorder` | 6.5 s |
| `unifi` | 3.2 s |

## T5. Recorder database: churn analysis

DB size: **2610 MB** (+ 28 MB WAL) | state rows: **10,850,000**

Row counts: states: 10,850,000 | state_attributes: 210,000 | statistics_short_term: 640,000 | events: 260,000 | statistics: 150,000 | states_meta: 3,240 | statistics_meta: 520

Distinct entities ever recorded: **3,240** (states_meta)

Disk space by table (largest):

| table | size | share |
|---|---:|---:|
| states | 870.0 MB | 35% |
| ix_states_context_id_bin | 310.0 MB | 12% |
| ix_states_metadata_id_last_updated_ts | 245.0 MB | 10% |
| ix_states_last_updated_ts | 215.0 MB | 9% |
| statistics_short_term | 158.0 MB | 6% |
| statistics | 156.0 MB | 6% |

Top churn entities (rows in retention window):

| rows | entity |
|---:|---|
| 620,000 | `sensor.router_cpu_utilization` |
| 410,000 | `sensor.router_memory_utilization` |
| 173,000 | `sensor.system_monitor_packets_out_eth0` |
| 173,000 | `sensor.system_monitor_packets_in_eth0` |
| 172,000 | `sensor.system_monitor_memory_use` |
| 160,000 | `sensor.system_monitor_processor_use` |

Churn by group:
- system_monitor: 5,400,000 rows
- sensor: 3,300,000 rows
- unifi: 1,350,000 rows
- media_player: 150,000 rows
- switch: 140,000 rows

## T6. History: restarts, crashes, memory trend

Restarts recorded: **258** over 30 days => **8.6/day** | unclean (crash) starts: **~29**

Restarts per day (last 14):
```
2026-01-02  ## (2)
2026-01-03  # (1)
2026-01-04  ############################ (28)
2026-01-05  ################################### (35)
2026-01-06  #### (4)
2026-01-07  ##### (5)
2026-01-08  ## (2)
2026-01-09  ######################## (24)
2026-01-10  ## (2)
2026-01-11  ############################## (30)
2026-01-12  ## (2)
2026-01-13  ############ (12)
2026-01-14  ######### (9)
2026-01-15  ##### (5)
```

Uptime between restarts: shortest **1m**, median **9m**, longest **11d 13h**
Restarts that happened within 1h of the previous one: **190** (these are almost certainly crashes, not manual).

Restarts by hour of day (spot recurring triggers - backups, camera activity, cron):
```
00:00  ####                           4
01:00  #                              1
02:00  ##                             2
03:00  ##############################  30
04:00  ######                         6
05:00  ###                            3
06:00  ####                           4
07:00  #####                          5
08:00  ########                       8
09:00  ##########                     10
10:00  #########                      9
11:00  ########                       8
12:00  ##########                     10
13:00  ###########                    11
14:00  ##########                     10
15:00  ##########                     10
16:00  #########                      9
17:00  ############                   12
18:00  ###########                    11
19:00  #############                  13
20:00  ############                   12
21:00  ###########                    11
22:00  ########                       8
23:00  #####                          5
```

Last 10 restarts:
- 2026-01-15 03:04:12
- 2026-01-15 03:16:40
- 2026-01-15 09:38:38
- 2026-01-15 12:31:28
- 2026-01-15 14:24:04
- 2026-01-15 16:16:36
- 2026-01-15 18:31:28
- 2026-01-15 19:38:38
- 2026-01-15 20:54:46
- 2026-01-15 21:12:03

Memory history from `sensor.system_monitor_memory_usage` (hourly means, last 14 days):
```
::::::::::::----+++------::----==-=-..::..::...:..::::.*%::::----+++--
min 34  avg 55  max 92
```
A sawtooth pattern here (climb -> drop at each restart time) confirms the leak cycle.

## T7. Live object growth (profiler)

Object types still growing after startup (sum of deltas over window):

| type | total objects | grew by |
|---|---:|---:|
| `dict` | 430,000 | +6,900 |
| `tuple` | 214,000 | +1,850 |
| `list` | 142,000 | +1,020 |
| `State` | 5,400 | +190 |
| `Context` | 6,100 | +160 |
| `HassJob` | 6,500 | +150 |
| `Event` | 3,800 | +120 |

NOTE: `profiler.memory` (guppy heap dump) is deliberately NOT used - on a swap-starved instance it can segfault HA (verified in the field).

## T8. Live memory monitor

Window: 30 min | start 1126 MB | end 1980 MB | growth **+28.5 MB/min** | restarts during window: 0
```
.:--==++**##%%@@
min 1126 MB   max 1980 MB
```

Samples (1 per ~2.5 min):
```
21:00:00  1126 MB
21:02:30  1198 MB
21:05:00  1274 MB
21:07:30  1355 MB
21:10:00  1440 MB
21:12:30  1521 MB
21:15:00  1602 MB
21:17:30  1690 MB
21:20:00  1775 MB
21:22:30  1858 MB
21:25:00  1920 MB
21:27:30  1980 MB
```

## Advice (prioritized)

### 1. [P1] 3 automation(s) fire every second

time_pattern /1 creates ~86,400 trigger evaluations/day each, plus event and recorder churn. Rework: trigger on the input_boolean turning on, then loop with a `repeat` + `delay` while it is on.

**Affected (3):**
- `Refresh Front Door QR (every 1 s)`
- `Refresh Garage QR (every 1 s)`
- `Refresh Gate QR (every 1 s)`

**Where to find it in Home Assistant:** **Settings -> Automations & Scenes -> Automations** - search each name below, open it, and switch the trigger from a time pattern to a state trigger. You can also edit them directly in `/config/automations.yaml` (File editor / Studio Code Server add-on). To confirm how often one runs, open the automation -> the 3-dot menu -> **Traces**.

### 2. [P1] Extremely noisy sensors flooding the recorder

These entities each wrote >100k rows in the retention window. Raise their scan interval or exclude them in recorder.yaml.

**Affected (6):**
- `sensor.router_cpu_utilization  (620,000 rows)`
- `sensor.router_memory_utilization  (410,000 rows)`
- `sensor.system_monitor_packets_out_eth0  (173,000 rows)`
- `sensor.system_monitor_packets_in_eth0  (173,000 rows)`
- `sensor.system_monitor_memory_use  (172,000 rows)`
- `sensor.system_monitor_processor_use  (160,000 rows)`

**Where to find it in Home Assistant:** **Settings -> Devices & Services -> Entities** tab - paste the entity ID in the search box; the row shows which integration owns it. To stop recording it, edit `/config/recorder.yaml` and add it under `recorder:` -> `exclude:` -> `entity_globs:`. See live write volume in **Developer Tools -> Statistics**.

### 3. [P1] HA restarts 8.6 times/day - this is a leak/crash cycle

Memory grows until swap is exhausted, then HA dies and the watchdog restarts it. Fix churn + custom components first; use --live/--wait-restart to measure the growth curve, then binary-search the leaking integration by disabling config entries in halves.

**Affected (30):**
- `2026-01-15 23:00:00`
- `2026-01-15 22:07:13`
- `2026-01-15 21:14:26`
- `2026-01-15 20:21:39`
- `2026-01-15 19:28:52`
- `2026-01-15 18:35:05`
- `2026-01-15 17:42:18`
- `2026-01-15 16:49:31`
- `2026-01-14 15:56:44`
- `2026-01-14 14:03:57`
- `2026-01-14 13:10:10`
- `2026-01-14 12:17:23`
- `2026-01-14 11:24:36`
- `2026-01-14 10:31:49`
- `2026-01-14 09:38:02`
- `2026-01-14 08:45:15`
- `2026-01-13 07:52:28`
- `2026-01-13 06:59:41`
- `2026-01-13 05:06:54`
- `2026-01-13 04:13:07`
- `2026-01-13 03:20:20`
- `2026-01-13 02:27:33`
- `2026-01-13 01:34:46`
- `2026-01-13 00:41:59`
- `2026-01-12 23:48:12`
- `2026-01-12 22:55:25`
- `2026-01-12 21:02:38`
- `2026-01-12 20:09:51`
- `2026-01-12 19:16:04`
- `2026-01-12 18:23:17`

**Where to find it in Home Assistant:** **Settings -> Devices & Services -> Entities** tab - paste the entity ID in the search box; the row shows which integration owns it. To stop recording it, edit `/config/recorder.yaml` and add it under `recorder:` -> `exclude:` -> `entity_globs:`. See live write volume in **Developer Tools -> Statistics**.

### 4. [P1] Active leak: +28 MB/min sustained

At this rate HA gains ~1.7 GB/hour. Run the profiler test (--profiler 5) during this growth, and binary-search integrations.

**Where to find it in Home Assistant:** **Settings -> System** and **Settings -> Devices & Services**.

### 5. [P2] 1 integration(s) stuck in error/retry state

Failed setups retry forever and hold memory. Reload or remove each one.

**Affected (1):**
- `example_cloud (Example Cloud) - setup_retry: Unable to connect`

**Where to find it in Home Assistant:** **Settings -> Devices & Services** - the integration card shows a red 'Retrying setup' or 'Failed to set up'. Click it -> the 3-dot menu -> **Reload**, or **Delete** if you no longer use it.

### 6. [P2] Some entities carry very large attributes

Big attribute blobs are re-serialised on every update and stored in every recorder row. Exclude their history or shrink the attributes.

**Affected (3):**
- `sensor.network_client_map  (7.8 KB)`
- `sensor.solar_forecast_detail  (6.4 KB)`
- `sensor.backup_state  (3.0 KB)`

**Where to find it in Home Assistant:** **Developer Tools -> States** - search the entity to see its attributes. Shrink them in the template/integration that creates it, or exclude its history in `/config/recorder.yaml`.

### 7. [P2] Very large install (210 components)

Every loaded integration adds baseline RAM. Review Settings > Devices & Services and remove integrations you no longer use.

**Affected (45):**
- `alarmo`
- `backup`
- `binary_sensor`
- `browser_mod`
- `camera`
- `cast`
- `climate`
- `cloud`
- `counter`
- `cover`
- `esphome`
- `fan`
- `frigate`
- `google_translate`
- `group`
- `hacs`
- `hue`
- `input_boolean`
- `input_number`
- `light`
- `lock`
- `media_player`
- `met`
- `mobile_app`
- `mqtt`
- `person`
- `powercalc`
- `radio_browser`
- `recorder`
- `scheduler`
- `sensor`
- `shopping_list`
- `sonos`
- `spook`
- `stt`
- `sun`
- `switch`
- `systemmonitor`
- `template`
- `timer`
- _... and 5 more (see the HTML report for the full paginated list)_

**Where to find it in Home Assistant:** **Settings -> Devices & Services** - every card is one integration. Remove unused ones via the card's 3-dot menu -> **Delete**.

### 8. [P2] Dev/leftover custom components detected

These folder names look like experiments left behind. Custom components are the #1 leak suspects - delete unused ones and restart.

**Affected (2):**
- `/config/custom_components/sample_integration`
- `/config/custom_components/proof`

**Where to find it in Home Assistant:** **Settings -> Devices & Services** - every card is one integration. Remove unused ones via the card's 3-dot menu -> **Delete**.

### 9. [P2] 12 custom components installed

Each adds RAM + leak risk (they skip HA's review process). Audit the list.

**Affected (12):**
- `hacs  2.0.5  (46.6 MB)`
- `frigate  5.0.1  (3.1 MB)`
- `alarmo  1.10.4  (2.6 MB)`
- `spook  5.0.0  (2.5 MB)`
- `powercalc  1.13.0  (900 KB)`
- `localtuya  5.2.3  (775 KB)`
- `browser_mod  2.3.2  (640 KB)`
- `scheduler  3.3.1  (520 KB)`
- `waste_collection_schedule  2.x  (480 KB)`
- `average  2.4.0  (90 KB)`
- `sample_integration  0.0.1  (120 KB)`
- `proof  0.0.1  (40 KB)`

**Where to find it in Home Assistant:** **Settings -> Devices & Services** - every card is one integration. Remove unused ones via the card's 3-dot menu -> **Delete**.

### 10. [P2] Recorder DB is 2.5 GB

After adding excludes, run service recorder.purge with repack: true to reclaim space.

**Affected (6):**
- `states  870.0 MB  (35%)`
- `ix_states_context_id_bin  310.0 MB  (12%)`
- `ix_states_metadata_id_last_updated_ts  245.0 MB  (10%)`
- `ix_states_last_updated_ts  215.0 MB  (9%)`
- `statistics_short_term  158.0 MB  (6%)`
- `statistics  156.0 MB  (6%)`

**Where to find it in Home Assistant:** **Settings -> Devices & Services -> Entities** tab - paste the entity ID in the search box; the row shows which integration owns it. To stop recording it, edit `/config/recorder.yaml` and add it under `recorder:` -> `exclude:` -> `entity_globs:`. See live write volume in **Developer Tools -> Statistics**.

### 11. [P3] 4 stopped containers left behind

Prune leftover/one-off containers to reclaim disk and reduce clutter.

**Affected (4):**
- `addon_xxxxxxxx_vscode`
- `sample_container_1`
- `sample_container_2`
- `old_test_addon`

**Where to find it in Home Assistant:** Edit `/config/recorder.yaml` (or `configuration.yaml`). Purge immediately from **Developer Tools -> Actions (Services)** -> run `recorder.purge` with the `repack` option enabled.

### 12. [P3] 54 disabled entities still registered

Disabled entities keep registry weight. Cleaning up removed devices trims it.

**Affected (54):**
- `switch.spare_plug_1  [zha, off: integration]`
- `switch.spare_plug_2  [zha, off: integration]`
- `switch.spare_plug_3  [zha, off: integration]`
- `switch.spare_plug_4  [zha, off: integration]`
- `switch.spare_plug_5  [zha, off: integration]`
- `switch.spare_plug_6  [zha, off: integration]`
- `switch.spare_plug_7  [zha, off: integration]`
- `switch.spare_plug_8  [zha, off: integration]`
- `switch.spare_plug_9  [zha, off: integration]`
- `switch.spare_plug_10  [zha, off: integration]`
- `switch.spare_plug_11  [zha, off: integration]`
- `switch.spare_plug_12  [zha, off: integration]`
- `switch.spare_plug_13  [zha, off: integration]`
- `switch.spare_plug_14  [zha, off: integration]`
- `switch.spare_plug_15  [zha, off: integration]`
- `switch.spare_plug_16  [zha, off: integration]`
- `switch.spare_plug_17  [zha, off: integration]`
- `switch.spare_plug_18  [zha, off: integration]`
- `switch.spare_plug_19  [zha, off: integration]`
- `switch.spare_plug_20  [zha, off: integration]`
- `switch.spare_plug_21  [zha, off: integration]`
- `switch.spare_plug_22  [zha, off: integration]`
- `switch.spare_plug_23  [zha, off: integration]`
- `switch.spare_plug_24  [zha, off: integration]`
- `switch.spare_plug_25  [zha, off: integration]`
- `switch.spare_plug_26  [zha, off: integration]`
- `switch.spare_plug_27  [zha, off: integration]`
- `switch.spare_plug_28  [zha, off: integration]`
- `switch.spare_plug_29  [zha, off: integration]`
- `switch.spare_plug_30  [zha, off: integration]`
- `switch.spare_plug_31  [zha, off: integration]`
- `switch.spare_plug_32  [zha, off: integration]`
- `switch.spare_plug_33  [zha, off: integration]`
- `switch.spare_plug_34  [zha, off: integration]`
- `switch.spare_plug_35  [zha, off: integration]`
- `switch.spare_plug_36  [zha, off: integration]`
- `switch.spare_plug_37  [zha, off: integration]`
- `switch.spare_plug_38  [zha, off: integration]`
- `switch.spare_plug_39  [zha, off: integration]`
- `switch.spare_plug_40  [zha, off: integration]`
- _... and 14 more (see the HTML report for the full paginated list)_

**Where to find it in Home Assistant:** **Settings -> Devices & Services -> Entities** tab -> filter icon -> **Status: Disabled**. These usually come from removed devices - delete the stale device to clear them.

### 13. [P3] 86 entities are unavailable/unknown

Dead entities from removed devices/integrations still load and get polled. Remove stale devices to cut baseline RAM. (showing the first 60)

**Affected (60):**
- `sensor.old_device_1_temperature  [unavailable]`
- `sensor.old_device_2_temperature  [unavailable]`
- `sensor.old_device_3_temperature  [unavailable]`
- `sensor.old_device_4_temperature  [unavailable]`
- `sensor.old_device_5_temperature  [unavailable]`
- `sensor.old_device_6_temperature  [unavailable]`
- `sensor.old_device_7_temperature  [unavailable]`
- `sensor.old_device_8_temperature  [unavailable]`
- `sensor.old_device_9_temperature  [unavailable]`
- `sensor.old_device_10_temperature  [unavailable]`
- `sensor.old_device_11_temperature  [unavailable]`
- `sensor.old_device_12_temperature  [unavailable]`
- `sensor.old_device_13_temperature  [unavailable]`
- `sensor.old_device_14_temperature  [unavailable]`
- `sensor.old_device_15_temperature  [unavailable]`
- `sensor.old_device_16_temperature  [unavailable]`
- `sensor.old_device_17_temperature  [unavailable]`
- `sensor.old_device_18_temperature  [unavailable]`
- `sensor.old_device_19_temperature  [unavailable]`
- `sensor.old_device_20_temperature  [unavailable]`
- `sensor.old_device_21_temperature  [unavailable]`
- `sensor.old_device_22_temperature  [unavailable]`
- `sensor.old_device_23_temperature  [unavailable]`
- `sensor.old_device_24_temperature  [unavailable]`
- `sensor.old_device_25_temperature  [unavailable]`
- `sensor.old_device_26_temperature  [unavailable]`
- `sensor.old_device_27_temperature  [unavailable]`
- `sensor.old_device_28_temperature  [unavailable]`
- `sensor.old_device_29_temperature  [unavailable]`
- `sensor.old_device_30_temperature  [unavailable]`
- `sensor.old_device_31_temperature  [unavailable]`
- `sensor.old_device_32_temperature  [unavailable]`
- `sensor.old_device_33_temperature  [unavailable]`
- `sensor.old_device_34_temperature  [unavailable]`
- `sensor.old_device_35_temperature  [unavailable]`
- `sensor.old_device_36_temperature  [unavailable]`
- `sensor.old_device_37_temperature  [unavailable]`
- `sensor.old_device_38_temperature  [unavailable]`
- `sensor.old_device_39_temperature  [unavailable]`
- `sensor.old_device_40_temperature  [unavailable]`
- _... and 20 more (see the HTML report for the full paginated list)_

**Where to find it in Home Assistant:** **Settings -> Devices & Services** - every card is one integration. Remove unused ones via the card's 3-dot menu -> **Delete**.


General playbook: 1) kill churn (noisy sensors, per-second automations), 2) shrink recorder (excludes, purge_keep_days 7-10, purge+repack), 3) remove unused custom components/integrations, 4) re-measure with --live, 5) if still leaking, binary-search integrations by disabling halves.
