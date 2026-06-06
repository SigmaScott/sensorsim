# pyright: reportMissingImports=false, reportMissingModuleSource=false, reportUnknownVariableType=false, reportUnknownMemberType=false, reportUnknownArgumentType=false, reportUnknownParameterType=false, reportUnknownLambdaType=false, reportUnusedImport=false, reportUnusedFunction=false, reportUnusedParameter=false, reportUntypedBaseClass=false, reportUntypedFunctionDecorator=false, reportAny=false, reportExplicitAny=false, reportUnannotatedClassAttribute=false, reportDeprecated=false, reportUnusedCallResult=false
from __future__ import annotations

import asyncio
from typing import Awaitable, Callable

from .config import AppConfig


ChangeCallback = Callable[[int, float | int], Awaitable[None]]
TickCallback = Callable[[], Awaitable[None]]
OnlineCallback = Callable[[bool], Awaitable[None]]


class SimulationEngine:
    def __init__(
        self,
        config: AppConfig,
        on_change: ChangeCallback | None = None,
        on_tick: TickCallback | None = None,
        on_online_change: OnlineCallback | None = None,
    ) -> None:
        self.config = config
        self.values: dict[int, float | int] = {pin: 0 for pin in range(1, 19)}
        self.output_states: dict[int, int] = {pin: 0 for pin in range(1, 19)}
        self.online: bool = True
        self._on_change = on_change
        self._on_tick = on_tick
        self._on_online_change = on_online_change
        self._periodic_task: asyncio.Task[None] | None = None
        self.reset_values_from_config()

    def reset_values_from_config(self) -> None:
        self.values = {pin: 0 for pin in range(1, 19)}
        for channel in self.config.channels:
            if channel.type == "inadc":
                if channel.default_value is not None:
                    self.values[channel.pin] = float(channel.default_value)
                else:
                    self.values[channel.pin] = float(channel.min_value or 0.0)
            elif channel.type in {"inp", "in", "out"}:
                self.values[channel.pin] = 1 if int(channel.default_value or 0) else 0

    def set_callbacks(
        self,
        on_change: ChangeCallback | None = None,
        on_tick: TickCallback | None = None,
        on_online_change: OnlineCallback | None = None,
    ) -> None:
        self._on_change = on_change
        self._on_tick = on_tick
        self._on_online_change = on_online_change

    async def start(self) -> None:
        if self._periodic_task and not self._periodic_task.done():
            return
        self._periodic_task = asyncio.create_task(self._periodic_loop(), name="sensorsim-periodic")

    async def stop(self) -> None:
        if self._periodic_task:
            self._periodic_task.cancel()
            try:
                await self._periodic_task
            except asyncio.CancelledError:
                pass
            self._periodic_task = None

    async def _periodic_loop(self) -> None:
        while True:
            await asyncio.sleep(5)
            if self.online and self._on_tick:
                await self._on_tick()

    def get_channel_type(self, pin: int) -> str | None:
        channel = self.config.get_channel(pin)
        return channel.type if channel else None

    async def set_value(self, pin: int, value: float | int, force: bool = False) -> float | int:
        if pin < 1 or pin > 18:
            raise ValueError("Pin must be in range 1-18")

        channel = self.config.get_channel(pin)
        if not channel:
            self.values[pin] = float(value)
            if self.online and self._on_change:
                await self._on_change(pin, self.values[pin])
            return self.values[pin]

        new_value: float | int
        if channel.type == "inadc":
            low = float(channel.min_value if channel.min_value is not None else 0.0)
            high = float(channel.max_value if channel.max_value is not None else 100.0)
            new_value = min(max(float(value), low), high)
        else:
            new_value = 1 if int(value) else 0

        old_value = self.values.get(pin)
        self.values[pin] = new_value
        if self.online and self._on_change and (force or old_value != new_value):
            await self._on_change(pin, new_value)
        return new_value

    def get_adc_raw(self, pin: int) -> int:
        channel = self.config.get_channel(pin)
        if not channel or channel.type != "inadc":
            return int(self.values.get(pin, 0))

        current = float(self.values.get(pin, 0.0))
        low = float(channel.min_value if channel.min_value is not None else 0.0)
        high = float(channel.max_value if channel.max_value is not None else 100.0)
        if high <= low:
            return 0
        normalized = (current - low) / (high - low)
        normalized = min(max(normalized, 0.0), 1.0)
        return int(round(normalized * 255))

    async def set_online(self, is_online: bool) -> None:
        if self.online == is_online:
            return
        self.online = is_online
        if self._on_online_change:
            await self._on_online_change(is_online)
        if self.online and self._on_tick:
            await self._on_tick()

    def set_output_state(self, pin: int, state: int) -> None:
        if pin < 1 or pin > 18:
            return
        self.output_states[pin] = 1 if int(state) else 0

    def snapshot(self) -> dict[str, object]:
        return {
            "online": self.online,
            "values": {pin: self.values.get(pin, 0) for pin in range(1, 19)},
            "output_states": {pin: self.output_states.get(pin, 0) for pin in range(1, 19)},
            "adc_raw": {pin: self.get_adc_raw(pin) for pin in range(1, 19)},
        }
