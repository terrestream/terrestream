"""Local monitor approval, legacy pairing, rediscovery and reauthentication."""

import asyncio
from dataclasses import asdict
from typing import Any

import probatio
from homeassistant import config_entries
from homeassistant.config_entries import ConfigFlowResult
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
)
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from terrestream_local import Client, Credentials, pair_device
from terrestream_local.errors import AuthenticationError, ClientError

from .approval import ApprovalError, PendingApproval, begin_approval
from .const import DOMAIN
from .migration import CLOUD_DEVICE_ID, CLOUD_DOMAIN, cloud_history_devices


def _cloud_device_selector(choices: dict[str, str]) -> SelectSelector:
    options: list[SelectOptionDict] = [
        {"value": device_id, "label": label}
        for device_id, label in sorted(
            choices.items(), key=lambda item: item[1].casefold()
        )
    ]
    return SelectSelector(SelectSelectorConfig(options=options))


class ConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._host = ""
        self._expected_uuid: str | None = None
        self._pending: PendingApproval | None = None
        self._approval_task: asyncio.Task[Credentials] | None = None
        self._approval_input: dict[str, Any] = {}

    async def async_step_zeroconf(
        self, discovery_info: ZeroconfServiceInfo
    ) -> ConfigFlowResult:
        self._host = discovery_info.host
        self._expected_uuid = discovery_info.properties.get("uuid")
        if not self._expected_uuid:
            return self.async_abort(reason="invalid_discovery")
        await self.async_set_unique_id(self._expected_uuid)
        entry = self.hass.config_entries.async_entry_for_domain_unique_id(
            DOMAIN, self._expected_uuid
        )
        if entry:
            # Discovery metadata alone never authorizes an endpoint change.
            client = Client(
                async_get_clientsession(self.hass),
                self._host,
                Credentials(**entry.data["credentials"]),
            )
            try:
                await client.identity()
            except ClientError:
                return self.async_abort(reason="cannot_connect")
            if entry.data["host"] != self._host:
                self.hass.config_entries.async_update_entry(
                    entry, data={**entry.data, "host": self._host}
                )
                await self.hass.config_entries.async_reload(entry.entry_id)
            return self.async_abort(reason="already_configured")
        if discovery_info.properties.get("approval") == "1":
            return await self.async_step_approval()
        return await self.async_step_code()

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> ConfigFlowResult:
        self._host = entry_data["host"]
        self._expected_uuid = entry_data["credentials"]["uuid"]
        if entry_data.get("pairing_method") == "approval":
            return await self.async_step_approval()
        return await self.async_step_code()

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._get_reconfigure_entry()
        errors = {}
        schema: dict[Any, Any] = {
            probatio.Required("host", default=entry.data["host"]): str
        }
        pending_cloud = entry.data.get("legacy_source") == CLOUD_DOMAIN
        choices = cloud_history_devices(self.hass) if pending_cloud else {}
        if choices:
            schema[probatio.Required(CLOUD_DEVICE_ID)] = _cloud_device_selector(choices)
        if user_input is not None:
            if pending_cloud and user_input.get(CLOUD_DEVICE_ID) not in choices:
                errors["base"] = "select_cloud_device"
            else:
                try:
                    client = Client(
                        async_get_clientsession(self.hass),
                        user_input["host"],
                        Credentials(**entry.data["credentials"]),
                    )
                    await client.identity()
                except (ClientError, ValueError):
                    errors["base"] = "cannot_connect"
                else:
                    updates = {"host": user_input["host"]}
                    if pending_cloud:
                        updates[CLOUD_DEVICE_ID] = user_input[CLOUD_DEVICE_ID]
                    return self.async_update_reload_and_abort(
                        entry, data_updates=updates
                    )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=probatio.Schema(schema),
            errors=errors,
        )

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return self.async_show_menu(step_id="user", menu_options=["approval", "code"])

    async def async_step_approval(
        self, user_input: dict[str, Any] | None = None, *, error: str | None = None
    ) -> ConfigFlowResult:
        errors = {"base": error} if error else {}
        choices = (
            {}
            if self.source == config_entries.SOURCE_REAUTH
            else cloud_history_devices(self.hass)
        )
        if user_input is not None:
            if (
                user_input.get("legacy_source") == CLOUD_DOMAIN
                and user_input.get(CLOUD_DEVICE_ID) not in choices
            ):
                errors["base"] = "select_cloud_device"
            else:
                self._host = user_input["host"].strip()
                try:
                    self._pending = await begin_approval(
                        self.hass,
                        async_get_clientsession(self.hass),
                        self._host,
                        self._expected_uuid,
                    )
                except ApprovalError as exc:
                    errors["base"] = exc.reason
                except (ClientError, ValueError):
                    errors["base"] = "approval_unavailable"
                else:
                    self._approval_input = user_input
                    self._approval_task = self.hass.async_create_task(
                        self._pending.wait()
                    )
                    return await self.async_step_wait_for_approval()
        schema: dict[Any, Any] = {probatio.Required("host", default=self._host): str}
        self._history_fields(schema, choices)
        return self.async_show_form(
            step_id="approval", data_schema=probatio.Schema(schema), errors=errors
        )

    async def async_step_wait_for_approval(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        assert self._pending is not None and self._approval_task is not None
        if self._approval_task.done():
            return self.async_show_progress_done(next_step_id="finish_approval")
        return self.async_show_progress(
            step_id="wait_for_approval",
            progress_action="approve_on_monitor",
            progress_task=self._approval_task,
            description_placeholders={"words": self._pending.words},
        )

    async def async_step_finish_approval(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        assert self._approval_task is not None
        task, self._approval_task = self._approval_task, None
        self._pending = None
        try:
            credentials = task.result()
        except ApprovalError as exc:
            return await self.async_step_approval(error=exc.reason)
        except (asyncio.CancelledError, ClientError, ValueError):
            return await self.async_step_approval(error="approval_unavailable")
        return await self._save_pairing(credentials, self._approval_input, "approval")

    async def async_step_code(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors = {}
        reauth = self.source == config_entries.SOURCE_REAUTH
        choices = {} if reauth else cloud_history_devices(self.hass)
        source = (
            (user_input or {}).get("legacy_source", "none") if not reauth else "none"
        )
        selection = (user_input or {}).get(CLOUD_DEVICE_ID)
        if source == CLOUD_DOMAIN and selection not in choices:
            errors["base"] = "select_cloud_device"
        elif user_input is not None:
            try:
                credentials, _client = await pair_device(
                    async_get_clientsession(self.hass),
                    user_input["host"],
                    user_input["code"],
                    expected_uuid=self._expected_uuid,
                )
            except AuthenticationError:
                errors["base"] = "invalid_auth"
            except (ClientError, ValueError):
                errors["base"] = "cannot_connect"
            else:
                return await self._save_pairing(credentials, user_input, "code")
        schema: dict[Any, Any] = {
            probatio.Required("host", default=self._host): str,
            probatio.Required("code"): str,
        }
        self._history_fields(schema, choices)
        return self.async_show_form(
            step_id="code", data_schema=probatio.Schema(schema), errors=errors
        )

    def _history_fields(self, schema: dict[Any, Any], choices: dict[str, str]) -> None:
        if self.source != config_entries.SOURCE_REAUTH:
            schema[probatio.Optional("legacy_source", default="none")] = SelectSelector(
                SelectSelectorConfig(
                    options=["none", "mqtt", CLOUD_DOMAIN],
                    translation_key="legacy_source",
                )
            )
        if choices:
            schema[probatio.Optional(CLOUD_DEVICE_ID)] = _cloud_device_selector(choices)

    async def _save_pairing(
        self, credentials: Credentials, user_input: dict[str, Any], method: str
    ) -> ConfigFlowResult:
        await self.async_set_unique_id(credentials.uuid)
        data = {
            "host": user_input["host"].strip(),
            "credentials": asdict(credentials),
            "pairing_method": method,
        }
        if self.source == config_entries.SOURCE_REAUTH:
            return self.async_update_reload_and_abort(
                self._get_reauth_entry(), data_updates=data, reason="reauth_successful"
            )
        self._abort_if_unique_id_configured()
        data["legacy_source"] = user_input.get("legacy_source", "none")
        if data["legacy_source"] == CLOUD_DOMAIN:
            data[CLOUD_DEVICE_ID] = user_input[CLOUD_DEVICE_ID]
        return self.async_create_entry(
            title=f"Terrestream {credentials.uuid[-6:]}", data=data
        )
