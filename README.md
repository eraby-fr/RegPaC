# RegPaC
## Requierments
This project support only Raspberry Pi 3B
You need to have : docker, docker-compose.
You also need FHEM deployed

## How to use it?
You just have to download the install.sh execute it.

```bash
wget -O install.sh https://raw.githubusercontent.com/eraby-fr/RegPaC/refs/heads/main/install.sh
```

It will wget the release tarball, extract the docker compose file and initial configuration, pull images and run it.

## Vacation mode
The suitcase button of the dashboard lowers both setpoints by an offset (−4 °C by default) until a return date, through `GET/POST/DELETE /vacation`.
The Tempo rules still apply on top, the result never goes below `vacation.min_setpoint` (frost protection, 12 °C by default), and the mode ends by itself at the return date.
The state is kept in the `vacation` section of `config.json`, so it survives a restart:

```json
"vacation": { "active": false, "offset": -4.0, "end": null, "started_at": null, "min_setpoint": 12.0 }
```

Changes are logged to `regpac_vacation-YYYY.log` (`Regpac_Vacation` in InfluxDB) and shown as a hatched band on the history chart.

## History chart (InfluxDB)
The dashboard's history card is served by `GET /history?range=6h|24h|48h|7d|30d`, which reads InfluxDB.
`config.json` needs an `influxdb` section; `rooms` maps each sensor name (as in `sensors[].name`) to its InfluxDB measurement:

```json
"influxdb": {
    "url": "http://192.168.0.200:8086",
    "database": "telegraph",
    "rooms": { "Salon": "Salon", "Chambre Charlie": "Charlie" }
}
```

It reads the room measurements, `Heater` (actuator), `Regpac_DBG_Setpoint` (applied setpoint) and `Regpac_Tempo` (billed Tempo colour, fallback for the api-couleur-tempo.fr history).
The `regpac` service shares `/tmp/fhem_logs` with Telegraf so that the `regpac_*.log` files reach InfluxDB.

## Initialize Influc V1
```bash
influx -precision rfc3339
CREATE DATABASE telegraph
SHOW DATABASES
```