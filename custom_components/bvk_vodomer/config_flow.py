"""Nastavení integrace: přihlašovací údaje k portálu BVK."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from datetime import date
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    DateSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
from homeassistant.util import dt as dt_util

from .client import BvkAuthError, BvkClient, BvkError
from .const import CONF_PRICE, CONF_PRICES, CONF_VALID_FROM, DOMAIN

_LOGGER = logging.getLogger(__name__)

PASSWORD = TextSelector(
    TextSelectorConfig(type=TextSelectorType.PASSWORD, autocomplete="current-password")
)
USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_USERNAME): TextSelector(
            TextSelectorConfig(type=TextSelectorType.EMAIL, autocomplete="username")
        ),
        vol.Required(CONF_PASSWORD): PASSWORD,
    }
)
REAUTH_SCHEMA = vol.Schema({vol.Required(CONF_PASSWORD): PASSWORD})


class BvkConfigFlow(ConfigFlow, domain=DOMAIN):
    """Přidání účtu a obnova hesla."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> BvkOptionsFlow:
        return BvkOptionsFlow()

    async def _async_check(self, username: str, password: str) -> dict[str, str]:
        client = BvkClient(username, password)
        try:
            await self.hass.async_add_executor_job(client.login)
            places = await self.hass.async_add_executor_job(client.smart_places)
        except BvkAuthError:
            return {"base": "invalid_auth"}
        except BvkError as err:
            _LOGGER.warning("Ověření účtu BVK selhalo: %s", err)
            return {"base": "cannot_connect"}
        return {} if places else {"base": "no_smart_meter"}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            username = user_input[CONF_USERNAME].strip()
            await self.async_set_unique_id(username.lower())
            self._abort_if_unique_id_configured()
            errors = await self._async_check(username, user_input[CONF_PASSWORD])
            if not errors:
                return self.async_create_entry(
                    title=username,
                    data={CONF_USERNAME: username, CONF_PASSWORD: user_input[CONF_PASSWORD]},
                )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                USER_SCHEMA, {CONF_USERNAME: (user_input or {}).get(CONF_USERNAME)}
            ),
            errors=errors,
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = await self._async_check(entry.data[CONF_USERNAME], user_input[CONF_PASSWORD])
            if not errors:
                return self.async_update_reload_and_abort(entry, data_updates=user_input)
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=REAUTH_SCHEMA,
            description_placeholders={"username": entry.data[CONF_USERNAME]},
            errors=errors,
        )


class BvkOptionsFlow(OptionsFlowWithReload):
    """Ceny vody: seznam uložených cen a jejich přidání, úprava a smazání."""

    _edited: str | None = None

    @property
    def _prices(self) -> dict[str, float]:
        return self.config_entry.options.get(CONF_PRICES, {})

    def _label(self, start: str) -> str:
        day = date.fromisoformat(start)
        price = f"{self._prices[start]:.2f}".replace(".", ",")
        return f"{day.day}. {day.month}. {day.year}: {price} {self.hass.config.currency}/m³"

    def _selector(self, multiple: bool) -> SelectSelector:
        return SelectSelector(
            SelectSelectorConfig(
                options=[
                    SelectOptionDict(value=start, label=self._label(start))
                    for start in sorted(self._prices, reverse=True)
                ],
                multiple=multiple,
                mode=SelectSelectorMode.LIST,
            )
        )

    def _save(self, prices: dict[str, float]) -> ConfigFlowResult:
        return self.async_create_entry(data={CONF_PRICES: dict(sorted(prices.items()))})

    def _price_form(self, step_id: str, price: float | None, start: str) -> ConfigFlowResult:
        schema = vol.Schema(
            {
                vol.Required(CONF_PRICE): NumberSelector(
                    NumberSelectorConfig(
                        min=0,
                        step="any",
                        mode=NumberSelectorMode.BOX,
                        unit_of_measurement=f"{self.hass.config.currency}/m³",
                    )
                ),
                vol.Required(CONF_VALID_FROM): DateSelector(),
            }
        )
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(
                schema, {CONF_PRICE: price, CONF_VALID_FROM: start}
            ),
        )

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if not self._prices:
            return await self.async_step_add()
        return self.async_show_menu(
            step_id="init",
            menu_options=["add", "edit", "delete"],
            description_placeholders={
                "prices": "\n".join(f"- {self._label(s)}" for s in sorted(self._prices, reverse=True))
            },
        )

    async def async_step_add(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self._save({**self._prices, user_input[CONF_VALID_FROM]: user_input[CONF_PRICE]})
        return self._price_form("add", None, f"{dt_util.now().year}-01-01")

    async def async_step_edit(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            self._edited = user_input[CONF_PRICE]
            return await self.async_step_edit_price()
        return self.async_show_form(
            step_id="edit", data_schema=vol.Schema({vol.Required(CONF_PRICE): self._selector(False)})
        )

    async def async_step_edit_price(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        assert self._edited is not None
        if user_input is not None:
            prices = {s: p for s, p in self._prices.items() if s != self._edited}
            return self._save({**prices, user_input[CONF_VALID_FROM]: user_input[CONF_PRICE]})
        return self._price_form("edit_price", self._prices[self._edited], self._edited)

    async def async_step_delete(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self._save(
                {s: p for s, p in self._prices.items() if s not in user_input[CONF_PRICES]}
            )
        return self.async_show_form(
            step_id="delete",
            data_schema=vol.Schema({vol.Required(CONF_PRICES): self._selector(True)}),
        )
