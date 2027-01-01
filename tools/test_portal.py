#!/usr/bin/env python3
"""Vyzkouší klienta integrace proti skutečnému portálu, bez Home Assistanta.

Heslo se posílá jen na zis.bvk.cz, nikam se neukládá ani nevypisuje.
"""

import getpass
import importlib.util
import sys
from datetime import date
from pathlib import Path

path = Path(__file__).parents[1] / "custom_components/bvk_vodomer/client.py"
spec = importlib.util.spec_from_file_location("bvk_client", path)
bvk = importlib.util.module_from_spec(spec)
sys.modules["bvk_client"] = bvk
spec.loader.exec_module(bvk)

today = date.today()
last = today.year * 12 + today.month - 1
months = [(i // 12, i % 12 + 1) for i in range(last - 47, last + 1)]

client = bvk.BvkClient(input("E-mail: ").strip(), getpass.getpass("Heslo: "))
try:
    client.login()
    places = client.smart_places()
    print(f"Míst s chytrým vodoměrem: {len(places)}")
    for place in places:
        reading = client.open_meter(place)
        print(f"Vodoměr {reading.meter_id}: {reading.total_m3} m³, odečet {reading.last_reading}")
        curve = client.consumption(months)
        days = {}
        for start, liters in sorted(curve.items()):
            days[start.date()] = days.get(start.date(), 0) + liters
        if days:
            print(f"Historie: {len(days)} dní, {min(days)} až {max(days)}, "
                  f"celkem {sum(days.values()) / 1000:.3f} m³")
        for start in sorted(curve)[-8:]:
            print(f"  {start}  {curve[start]} l")
except bvk.BvkError as err:
    sys.exit(f"CHYBA: {err}")
