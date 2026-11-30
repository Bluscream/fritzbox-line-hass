# FRITZ!Box Line Monitor – open tasks

- [x] Real `docInfo`/`docOv` captured on a synced line (2026-11-30): state `ready`, CMTS vendor
      reported by the box as "unbekannt", 3.1 fields plc/fft/activesub confirmed. Fixed: DOCSIS 3.0
      channels carry `mse` (negative dB) instead of `mer`, so worst MER now covers all channels;
      cable state text falls back to `trainState` once ready.
- [ ] Verify DSL detection on a DSL box (only tested against the captured 7590 `dslStat`).
- [x] Published: https://github.com/Bluscream/fritzbox-line-hass, release v0.1.0 (2026-11-30).
- [x] Old MQTT entities (13) and `mqtt_/fritzbox_extended.yaml.disabled` deleted (2026-11-30).
- [x] Phone call counters (`dino/phonecalls`, counts only), DynDNS / MyFRITZ! / VPN / port forwards (`netMoni`) – 2026-11-30.
- [ ] Call type 3 (rare, no duration) is counted as `other`; identify it (rejected/blocked?).
- [x] DVB-C (2026-11-30): `dvbTun` HTML page → TV/radio station counts, network, per-tuner
      status (`Live-TV streams`). Never call `dvb/tuner.lua` (`scan=` starts a channel search).
- [ ] DVB-C: capture the tuner table while something is streaming, to parse programme/frequency
      fields instead of the raw status text.
- [ ] DVB-C spectrum (`dvbSig`, per-frequency signal strength/SNR/modulation) only exists after a
      manual "Spektrum erstellen" that occupies the tuner — maybe a button entity, opt-in.
- [ ] REST endpoints returning JSON arrays (e.g. `dino/misc/wanStatus`) are rejected by `_decode`; widen if one is ever needed.
