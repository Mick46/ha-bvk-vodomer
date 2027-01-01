"""Konstanty integrace BVK Vodoměr."""

from datetime import timedelta

from homeassistant.const import Platform

DOMAIN = "bvk_vodomer"
PLATFORMS = [Platform.SENSOR]

CONF_PRICE = "price"
CONF_VALID_FROM = "valid_from"
# options: {"prices": {"2027-01-01": 121.68}}, klíčem je první den platnosti
CONF_PRICES = "prices"

# Vodoměr posílá data jen párkrát denně, častější dotazy by portál zbytečně zatěžovaly.
SCAN_INTERVAL = timedelta(hours=4)
# Kolik měsíců denní spotřeby stáhnout do statistik při prvním běhu.
HISTORY_MONTHS = 48
# Po tolika odmítnutých přihlášeních za sebou si HA řekne o nové heslo a přestane to zkoušet.
MAX_LOGIN_FAILURES = 2
