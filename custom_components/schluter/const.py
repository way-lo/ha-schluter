"""Constants for the schluter integration."""

from datetime import timedelta

DOMAIN = "schluter"
ZERO_WATTS = 0

# How often the cloud's recorded energy usage is re-read.
ENERGY_UPDATE_INTERVAL = timedelta(minutes=15)

# Regulation modes as the Schluter cloud reports them. The aioschluter library
# names 2 "MANUAL" and 3 "AWAY", but observed behaviour on a DITRA-HEAT-E-WiFi
# is different:
#   1 = following the programmed schedule
#   2 = temporary hold at ComfortTemperature, until ComfortEndTime
#       (the next scheduled change when set from the app/website)
#   3 = permanent hold at ManualTemperature, until the schedule is resumed
MODE_SCHEDULE = 1
MODE_TEMPORARY_HOLD = 2
MODE_PERMANENT_HOLD = 3

PRESET_SCHEDULE = "On schedule"
PRESET_TEMPORARY = "Temporary hold"
PRESET_PERMANENT = "Permanent hold"

# Extra refreshes after a command. The cloud applies a mode change at once but
# the thermostat reports its new set point a little later.
FOLLOWUP_REFRESH_DELAYS = (15, 45)

# Near-instant updates (long-polling the cloud's notification endpoint).
UPDATE_INTERVAL = 1  # minutes between polls when push is not working
PUSH_POLL_INTERVAL = 5  # minutes between polls while push is working
PUSH_REQUEST_TIMEOUT = 120  # seconds; the server answers within about a minute
PUSH_RECONNECT_MIN_DELAY = 5  # seconds
PUSH_RECONNECT_MAX_DELAY = 300  # seconds
