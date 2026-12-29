# Glucose level monitor for M5Stack M5StickC Plus device

<img width="240" height="120" src="images/img1.jpg">&nbsp;&nbsp;
<img width="240" height="120" src="images/img2.jpg">
<br/>
<img width="240" height="120" src="images/img3.jpg">&nbsp;&nbsp;
<img width="240" height="120" src="images/img4.jpg">

With this application you can visualize glucose level readings stored in Nightscout cloud database on M5Stack M5StickC Plus devices.

In order to run this application you must create `config.json` configuration file based on [config.json.sample](config.json.sample) and upload it together with [boot.py](boot.py) and [main.py](main.py) to the M5Stack M5StickC Plus device (running UIFlow 1 firmware).

## Uploading to M5StickC Plus

1. Install `mpremote` if not already installed:
   ```bash
   pip3 install mpremote
   ```
2. Create `config.json` from [config.json.sample](config.json.sample) and upload the application files:
   ```bash
   mpremote connect /dev/ttyUSB0 fs cp boot.py :/flash/boot.py + fs cp main.py :/flash/main.py + fs cp config.json :/flash/config.json + reset
   ```
3. Optional — inspect device files or watch serial logs:
   ```bash
   mpremote connect /dev/ttyUSB0 fs ls :/flash
   screen /dev/ttyUSB0 115200
   ```

This application has been tested with xDrip+ application installed od Android mobile phone as source of glucose level readings from CGM system.

If you are interested in using my managed Nightscout cloud database instance to store glucose level readings from your GCM device or if you have any other questions related to this project please contact me at support@gms-world.net.

## Tested System Version

- **Hardware:** M5Stack M5StickC Plus (`ESP32-PICO-D4`, 4 MB flash)
- **Firmware:** UIFlow 1.x (MicroPython with `m5stack` API)
