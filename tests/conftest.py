"""Falešný portál: nahrazuje jen stahování stránek, zbytek klienta běží doopravdy."""

from __future__ import annotations

import re
from datetime import date
from unittest.mock import patch

import pytest

from custom_components.bvk_vodomer import client as c

FORM = '<input type="hidden" name="__VIEWSTATE" value="a&amp;b">' + "".join(
    f'<input name="{c.LOGIN_FIELD}{f}">' for f in ("edEmail", "edPassword", "btnLogin")
)


class Portal:
    def __init__(self) -> None:
        self.password = "heslo"
        self.down = False
        self.total = "123.45600"
        self.days: dict[date, int] = {}
        self.unit = "l"
        self.logins = 0
        self.months: list[tuple[int, int]] = []

    def fetch(self, url, data=None, referer=None):
        if self.down:
            raise c.BvkError("HTTP 503")
        if url == c.BVK_URL:
            if data is None:
                return url, FORM
            self.logins += 1
            assert data["__VIEWSTATE"] == "a&b"
            ok = data[f"{c.LOGIN_FIELD}edPassword"] == self.password
            return url, "Odhlášení" if ok else FORM
        if url == c.PLACES_URL and data is None:
            rows = "".join(
                f"<tr onclick=\"javascript:__doPostBack(&#39;g$gv&#39;,&#39;Show${i}&#39;)\"><td>x</td></tr>"
                for i in range(2)
            )
            return url, f'<input type="hidden" name="__VIEWSTATE" value="v"><table>{rows}</table>'
        if url == c.PLACES_URL:  # chytrý vodoměr má jen druhé místo
            if data["__EVENTARGUMENT"] != "Show$1":
                return url, "<p>detail</p>"
            return url, f'<a href="{c.EMIS_URL}Login.aspx?token=TAJNE&amp;langue=cs-CZ" href="#">x</a>'
        if "token=" in url:
            assert url.endswith("token=TAJNE&langue=cs-CZ")
            return f"{c.EMIS_URL}Site.aspx", (
                '<span id="ctl00_PHTitre_LabelTitreSite">60200-1234567</span>'
                f"<script>if (val > {self.total}) {{}}</script>"
                "Posledn&#237; odečet z <span>31.12.2026 22:29</span>"
            )
        m = re.search(r"Annee=(\d+)&Mois=(\d+)$", url)
        ym = (int(m[1]), int(m[2]))
        self.months.append(ym)
        days = {d: v for d, v in self.days.items() if (d.year, d.month) == ym}
        if not days:
            return url, "<p>Bez dat</p>"
        rows = "".join(
            f"<tr><td>{d:%d.%m.%Y}</td><td><span>"
            f"{v if self.unit == 'l' else str(v / 1000).replace('.', ',')}</span></td></tr>"
            for d, v in sorted(days.items())
        )
        return url, (
            f'<table><tr><td><table id="x_TableTableau"><tr><th>Den</th>'
            f"<th>Celková spotřeba (v {self.unit})</th></tr>{rows}</table></td></tr></table>"
        )


@pytest.fixture
def portal():
    fake = Portal()
    with patch.object(c.BvkClient, "_fetch", lambda self, *a, **k: fake.fetch(*a, **k)):
        yield fake


@pytest.fixture(autouse=True)
def _integration(recorder_mock, enable_custom_integrations):
    """Recorder musí vzniknout dřív než hass."""
