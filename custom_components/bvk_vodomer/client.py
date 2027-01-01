"""Klient portálu BVK (zis.bvk.cz) a navazujícího portálu eMIS (Suez Smart Solutions).

Nezávisí na Home Assistantu a používá jen standardní knihovnu. Je synchronní,
integrace ho volá v executoru.

Cesta k datům: přihlášení na zis.bvk.cz -> seznam odběrných míst -> detail místa
s odkazem na eMIS (pokaždé nový token) -> stav vodoměru a křivka spotřeby.
"""

from __future__ import annotations

import http.client
import http.cookiejar
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from html import unescape
from html.parser import HTMLParser

BVK_URL = "https://zis.bvk.cz/"
PLACES_URL = f"{BVK_URL}ConsumptionPlaceList.aspx"
EMIS_HOST = "cz-sitr.suezsmartsolutions.com"
EMIS_URL = f"https://{EMIS_HOST}/eMIS.SE_BVK/"
LOGIN_FIELD = "ctl00$ctl00$lvLoginForm$LoginDialog1$"
TIMEOUT_S = 30
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
    # portál volí jazyk (a formát čísel a dat) podle prohlížeče
    "Accept-Language": "cs-CZ,cs;q=0.9",
}


class BvkError(Exception):
    """Portál je nedostupný nebo vrátil něco nečekaného."""


class BvkAuthError(BvkError):
    """Portál odmítl přihlašovací údaje."""


@dataclass(frozen=True)
class Place:
    """Odběrné místo s chytrým vodoměrem. Odkaz obsahuje token, nesmí do logu."""

    number: str | None
    emis_link: str

    def __repr__(self) -> str:
        return "Place(...)"


@dataclass(frozen=True)
class Reading:
    """Aktuální stav vodoměru; last_reading je místní čas bez zóny."""

    meter_id: str
    total_m3: float
    last_reading: datetime | None


class _Page(HTMLParser):
    """Vytáhne z HTML pole formuláře, onclick atributy a odkazy."""

    def __init__(self, text: str) -> None:
        super().__init__()
        self.hidden: dict[str, str] = {}
        self.inputs: dict[str, str] = {}
        self.onclicks: list[str] = []
        self.links: list[str] = []
        self.feed(text)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a: dict[str, str] = {}
        for key, value in attrs:
            # odkaz na eMIS má href dvakrát; platí první, stejně jako v prohlížeči
            a.setdefault(key, value or "")
        if a.get("onclick"):
            self.onclicks.append(a["onclick"])
        if tag == "input" and a.get("name"):
            self.inputs[a["name"]] = a.get("value", "")
            if a.get("type", "").lower() == "hidden":
                self.hidden[a["name"]] = a.get("value", "")
        elif tag == "a" and a.get("href"):
            self.links.append(a["href"])

    @property
    def is_login(self) -> bool:
        return f"{LOGIN_FIELD}edPassword" in self.inputs


def parse_reading(text: str, fallback_id: str | None = None) -> Reading:
    """Úvodní stránka eMIS -> stav vodoměru."""
    # stav je jen ve skriptu, který kreslí počítadlo: if (val > 123.45600)
    total = re.search(r"\bval\s*>\s*(\d+(?:\.\d+)?)", text)
    if not total:
        raise BvkError("Na stránce eMIS není stav vodoměru")
    # nadpis „60200-1234567“, za pomlčkou je číslo odběrného místa
    title = re.search(r'id="[^"]*LabelTitreSite"[^>]*>\s*(?:\d+\s*-\s*)?(\d+)\s*<', text)
    meter_id = title[1] if title else fallback_id
    if not meter_id:
        raise BvkError("Na stránce eMIS není číslo odběrného místa")
    when = re.search(
        r"Poslední odečet z[\s\S]{0,200}?(\d{2}\.\d{2}\.\d{4})\s+(\d{2}:\d{2})", unescape(text)
    )
    return Reading(
        meter_id,
        float(total[1]),
        datetime.strptime(f"{when[1]} {when[2]}", "%d.%m.%Y %H:%M") if when else None,
    )


def parse_curve(text: str, year: int, month: int) -> dict[datetime, int]:
    """Graf křivky spotřeby -> {začátek úseku (místní čas bez zóny): litry}.

    BVK má úseky po 6 hodinách. Měsíc bez dat graf nemá.
    """
    points = re.findall(r"\['(\d{4}-\d\d-\d\d \d\d:\d\d)',\s*(\d+(?:\.\d+)?)", text)
    if not points:
        return {}
    # nadpis grafu: „Křivka spotřeby (v l - denní krok) pro měsíc …“
    unit = re.search(r'title:\s*"[^"]*\(v (l|m³|m3)\b', text)
    if not unit:
        raise BvkError("Neznámá jednotka v grafu křivky spotřeby")
    factor = 1 if unit[1] == "l" else 1000
    curve: dict[datetime, int] = {}
    for start, value in points:
        when = datetime.strptime(start, "%Y-%m-%d %H:%M")
        if (when.year, when.month) == (year, month):
            curve[when] = round(float(value) * factor)
    return curve


class BvkClient:
    """Jedno přihlášení k portálu. Pro každý odečet se vytváří nový klient."""

    def __init__(self, username: str, password: str) -> None:
        self._username = username
        self._password = password
        self._cookies = http.cookiejar.CookieJar()
        self._opener: urllib.request.OpenerDirector | None = None

    def _fetch(
        self, url: str, data: dict[str, str] | None = None, referer: str | None = None
    ) -> tuple[str, str]:
        """Vrátí (konečná adresa, HTML). Chyby nikdy neobsahují query, je v ní token."""
        if self._opener is None:  # až tady: načítání certifikátů patří do executoru
            self._opener = urllib.request.build_opener(
                urllib.request.HTTPCookieProcessor(self._cookies)
            )
        request = urllib.request.Request(
            url,
            urllib.parse.urlencode(data).encode() if data is not None else None,
            {**HEADERS, **({"Referer": referer} if referer else {})},
        )
        where = url.split("?")[0]
        try:
            with self._opener.open(request, timeout=TIMEOUT_S) as response:
                return response.geturl(), response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as err:
            raise BvkError(f"HTTP {err.code} na {where}") from None
        except (OSError, http.client.HTTPException) as err:
            reason = getattr(err, "reason", None) or type(err).__name__
            raise BvkError(f"Nelze načíst {where}: {reason}") from None

    def login(self) -> None:
        """Přihlásí se na zis.bvk.cz. Posílá heslo právě jednou."""
        form = _Page(self._fetch(BVK_URL)[1])
        if not form.is_login or "__VIEWSTATE" not in form.hidden:
            raise BvkError("Portál BVK nevrátil přihlašovací formulář")
        _, text = self._fetch(
            BVK_URL,
            {
                **form.hidden,
                f"{LOGIN_FIELD}edEmail": self._username,
                f"{LOGIN_FIELD}edPassword": self._password,
                f"{LOGIN_FIELD}btnLogin": "Vstoupit",
            },
            BVK_URL,
        )
        if _Page(text).is_login:
            raise BvkAuthError("Portál BVK odmítl přihlášení")

    def smart_places(self) -> list[Place]:
        """Odběrná místa, která mají v detailu odkaz na chytrý vodoměr."""
        page = _Page(self._fetch(PLACES_URL, referer=BVK_URL)[1])
        if page.is_login:
            raise BvkError("Portál BVK po přihlášení ztratil relaci")
        targets: list[tuple[str, str]] = []
        for onclick in page.onclicks:
            match = re.search(r"__doPostBack\('([^']+)','(Show\$\d+)'", onclick)
            if match and (match[1], match[2]) not in targets:
                targets.append((match[1], match[2]))

        places = []
        for target, argument in targets:
            _, text = self._fetch(
                PLACES_URL,
                {**page.hidden, "__EVENTTARGET": target, "__EVENTARGUMENT": argument},
                PLACES_URL,
            )
            detail = _Page(text)
            number = next((v for k, v in detail.inputs.items() if k.endswith("edCpEvNum")), "")
            for link in detail.links:
                if link.startswith(f"https://{EMIS_HOST}/") and "token=" in link:
                    places.append(Place(number.strip() or None, link))
                    break
        return places

    def open_meter(self, place: Place) -> Reading:
        """Přihlásí se do eMIS k danému místu; následující consumption() platí pro něj."""
        try:
            self._cookies.clear(EMIS_HOST)
        except KeyError:
            pass
        url, text = self._fetch(place.emis_link, referer=PLACES_URL)
        if "login.aspx" in url.lower():
            raise BvkError("Portál eMIS nepřijal token")
        return parse_reading(text, place.number)

    def consumption(self, months: list[tuple[int, int]]) -> dict[datetime, int]:
        """Spotřeba v litrech po úsecích za dané měsíce (rok, měsíc)."""
        curve: dict[datetime, int] = {}
        for year, month in months:
            url, text = self._fetch(
                f"{EMIS_URL}Site_Energie.aspx?Affichage=CourbeMois&Annee={year}&Mois={month}"
            )
            if "login.aspx" in url.lower():
                raise BvkError("Relace na portálu eMIS vypršela")
            curve.update(parse_curve(text, year, month))
        return curve
