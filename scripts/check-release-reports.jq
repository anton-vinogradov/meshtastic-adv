# build.yml runs the host, firmware and USB checks in separate jobs. Older
# tags ran all nine checks again in the USB job.
def host: ["syntax/python", "syntax/shell", "host/unit", "host/sanitizers"];
def firmware: ["firmware/build-hil", "firmware/build-release", "firmware/size-release", "firmware/size-hil"];
def usb: ["hardware/usb-cardputer"];

def passed(stages):
  .suite == "meshtastic-adv-verification" and .status == "passed" and
  (.results | type) == "array" and .planned == (.results | length) and
  ([.results[].name] | sort) == (stages | sort) and
  all(.results[]; .status == "passed" and .returncode == 0);

length == 3 and
(.[0] | passed(host)) and
(.[1] | passed(firmware)) and
(.[2] | passed(usb) or passed(host + firmware + usb))
