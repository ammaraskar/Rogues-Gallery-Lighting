# NSPanel

Custom firmware for a Sonoff NSPanel that acts as a lighting controller on the
wall that normal people can interact with.

It's ESPHome ([nspanel.yaml](nspanel.yaml)) with three external components:

* [qlcplus](components/qlcplus): connects to the QLC+ web console on the Pi and
  presses virtual console buttons by caption.
* [nspanel_lui](components/nspanel_lui): talks to the touchscreen, which runs the
  [NSPanel Lovelace UI](https://github.com/joBr99/nspanel-lovelace-ui) TFT, and
  flashes it ("Update display firmware" button in the panel's web UI).
* [lights_ui](components/lights_ui): the screen: Warm / Neutral / Cool, Colour
  (colour wheel + brightness), Off.

Either hardware button: lights off → **Warm** house lights; anything running →
**All off**.

The colour picker needs the "Custom colour" button and "Custom colour picker"
Animation widget on the QLC+ console (see `custom_matrix` in
[make_workspace.py](../qlcplus/make_workspace.py)).

## Building

Built and flashed from the ESPHome Device Builder, which holds the Wi-Fi
secrets (`wifi_ssid`, `wifi_password`). To push local changes there:

```sh
esphome bundle nspanel.yaml   # then import the bundle in the Device Builder (drop secrets.yaml from it)
```

`esphome config nspanel.yaml` validates locally with a placeholder `secrets.yaml`.

Away from the dashboard (e.g. at the venue), download the OTA firmware from it
and upload the `.bin` on the panel's web page. If neither Wi-Fi network is in
range the panel starts a "Stage Lights Panel" hotspot (`nspanel_ap_password`);
join it to pick a network.
