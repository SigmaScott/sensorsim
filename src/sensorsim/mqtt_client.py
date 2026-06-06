# pyright: reportMissingImports=false, reportMissingModuleSource=false, reportUnknownVariableType=false, reportUnknownMemberType=false, reportUnknownArgumentType=false, reportUnknownParameterType=false, reportUnknownLambdaType=false, reportUnusedImport=false, reportUnusedFunction=false, reportUnusedParameter=false, reportUntypedBaseClass=false, reportUntypedFunctionDecorator=false, reportAny=false, reportExplicitAny=false, reportUnannotatedClassAttribute=false, reportDeprecated=false, reportUnusedCallResult=false
from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable

import aiomqtt

from .config import AppConfig
from .simulation import SimulationEngine


logger = logging.getLogger(__name__)

OutputCallback = Callable[[int, int], Awaitable[None]]
ConnectionCallback = Callable[[bool], Awaitable[None]]


class MqttClient:
    def __init__(
        self,
        config: AppConfig,
        simulation: SimulationEngine,
        on_output: OutputCallback | None = None,
        on_connection_change: ConnectionCallback | None = None,
    ) -> None:
        self.config = config
        self.simulation = simulation
        self._on_output = on_output
        self._on_connection_change = on_connection_change
        self._runner_task: asyncio.Task[None] | None = None
        self._client: aiomqtt.Client | None = None
        self._connected = False
        self._lock = asyncio.Lock()

    def set_callbacks(
        self,
        on_output: OutputCallback | None = None,
        on_connection_change: ConnectionCallback | None = None,
    ) -> None:
        self._on_output = on_output
        self._on_connection_change = on_connection_change

    @property
    def connected(self) -> bool:
        return self._connected

    async def start(self) -> None:
        if self._runner_task and not self._runner_task.done():
            return
        self._runner_task = asyncio.create_task(self._connect_loop(), name="sensorsim-mqtt")

    async def stop(self) -> None:
        if self._runner_task:
            self._runner_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._runner_task
            self._runner_task = None

    async def _set_connected(self, connected: bool) -> None:
        if self._connected == connected:
            return
        self._connected = connected
        if self._on_connection_change:
            await self._on_connection_change(connected)

    async def _connect_loop(self) -> None:
        while True:
            mqtt_cfg = self.config.mqtt
            try:
                async with aiomqtt.Client(
                    hostname=mqtt_cfg.host,
                    port=mqtt_cfg.port,
                    username=mqtt_cfg.username,
                    password=mqtt_cfg.password,
                    identifier=f"sensorsim-{self.config.device.id}",
                ) as client:
                    self._client = client
                    await self._set_connected(True)
                    await self.publish_status(self.simulation.online)
                    if self.simulation.online:
                        await self.publish_all_values()

                    for pin in range(1, 19):
                        topic = f"vchameleon/{self.config.device.id}/pin/{pin}/output"
                        await client.subscribe(topic)

                    async for message in client.messages:
                        await self._handle_message(message.topic.value, message.payload)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.warning("MQTT disconnected, reconnecting in 5s: %s", exc)
            finally:
                self._client = None
                await self._set_connected(False)
            await asyncio.sleep(5)

    async def _handle_message(self, topic: str, payload: bytes) -> None:
        parts = topic.split("/")
        if len(parts) != 5:
            return
        if parts[0] != "vchameleon" or parts[1] != self.config.device.id or parts[2] != "pin":
            return
        if parts[4] != "output":
            return

        try:
            pin = int(parts[3])
            value = int(payload.decode("utf-8").strip())
        except ValueError:
            return

        state = 1 if value else 0
        self.simulation.set_output_state(pin, state)
        if self._on_output:
            await self._on_output(pin, state)

    async def publish_status(self, online: bool) -> None:
        if not self._connected or not self._client:
            return
        payload = "online" if online else "offline"
        topic = f"physical/{self.config.device.id}/status"
        async with self._lock:
            await self._client.publish(topic, payload=payload, qos=0)

    async def publish_pin(self, pin: int) -> None:
        if not self._connected or not self._client or not self.simulation.online:
            return
        channel = self.config.get_channel(pin)
        if not channel:
            return

        if channel.type == "out":
            return

        if channel.type == "inadc":
            topic = f"physical/{self.config.device.id}/pin/{pin}/adc"
            payload = str(self.simulation.get_adc_raw(pin))
        else:
            topic = f"physical/{self.config.device.id}/pin/{pin}/state"
            payload = str(1 if int(self.simulation.values.get(pin, 0)) else 0)

        async with self._lock:
            await self._client.publish(topic, payload=payload, qos=0)

    async def publish_all_values(self) -> None:
        if not self._connected or not self._client or not self.simulation.online:
            return
        for pin in range(1, 19):
            await self.publish_pin(pin)
