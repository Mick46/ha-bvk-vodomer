# BVK Vodoměr

Integrace pro Home Assistant, která čte chytrý vodoměr **Brněnských vodáren a kanalizací**
ze zákaznického portálu [zis.bvk.cz](https://zis.bvk.cz/). Nepotřebuje prohlížeč ani žádnou další appku.

Neoficiální projekt, s BVK ani Suezem nesouvisí.

## Co umí

| Senzor | Jednotka |
| --- | --- |
| Stav vodoměru | m³ |
| Poslední odečet | datum a čas |
| Spotřeba za poslední den (datum je v atributu `date`) | l |
| Spotřeba tento a minulý měsíc | m³ |

Spotřebu po 6 hodinách navíc ukládá do dlouhodobých statistik se správným časem. Při prvním spuštění
stáhne až 48 měsíců historie. Data se obnovují každé 4 hodiny, portál sám je má se zpožděním.

## Instalace

1. HACS → vlastní repozitáře → `https://github.com/Mick46/ha-bvk-vodomer`, kategorie Integrace.
   Nebo ručně zkopíruj `custom_components/bvk_vodomer` do `/config/custom_components`.
2. Restartuj Home Assistant.
3. Nastavení → Zařízení a služby → Přidat integraci → **BVK Vodoměr**, zadej e-mail a heslo k portálu.

## Energy dashboard

V nastavení energií přidej zdroj vody a vyber **statistiku** „BVK vodoměr … spotřeba“
(`bvk_vodomer:spotreba_<číslo odběrného místa>`), ne senzor. Senzor by spotřebu připsal času,
kdy se data stáhla. Portál má úseky po 6 hodinách, v denním grafu je proto spotřeba v 0:00, 6:00, 12:00
a 18:00, vždy za následujících 6 hodin. Není to živý údaj, portál hodnoty zveřejňuje se zpožděním.

### Náklady

V nastavení integrace (ozubené kolo) zadej cenu za m³ a datum, od kdy platí. Integrace pak vytvoří
druhou statistiku „BVK vodoměr … náklady“ (`bvk_vodomer:naklady_<číslo odběrného místa>`), kterou
u zdroje vody vybereš jako statistiku celkových nákladů. Uložené ceny tam uvidíš v seznamu a můžeš je
upravit nebo smazat. Při zdražení přidej novou cenu s novým datem,
starší dny zůstanou za původní. Dny před první zadanou cenou se počítají podle ní.

## Přihlašovací údaje

Ukládají se v Home Assistantu a posílají jen na `zis.bvk.cz`. Když portál heslo odmítne,
integrace to přestane zkoušet a požádá o nové, aby se účet nezablokoval.

## Vývoj

```bash
pip install -r requirements_test.txt && pytest   # testy s falešným portálem
python3 tools/test_portal.py                     # skutečný portál, zeptá se na heslo
```

## Poděkování

Cestu portálem popsaly už projekty [koooop/bvk_water_monitor](https://github.com/koooop/bvk_water_monitor)
a [filipi992062/BVK-vodomer](https://github.com/filipi992062/BVK-vodomer).
