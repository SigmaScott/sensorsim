# pyright: reportMissingImports=false, reportMissingModuleSource=false, reportUnknownVariableType=false, reportUnknownMemberType=false, reportUnknownArgumentType=false, reportUnknownParameterType=false, reportUnknownLambdaType=false, reportUnusedImport=false, reportUnusedFunction=false, reportUnusedParameter=false, reportUntypedBaseClass=false, reportUntypedFunctionDecorator=false, reportAny=false, reportExplicitAny=false, reportUnannotatedClassAttribute=false, reportDeprecated=false, reportUnusedCallResult=false
from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, field_validator, model_validator


PinChannelType = Literal["inadc", "inp", "in", "out"]
WidgetStyle = Literal["slider", "knob"]


class MqttConfig(BaseModel):
    host: str = "localhost"
    port: int = 1883
    username: str | None = None
    password: str | None = None


class DeviceConfig(BaseModel):
    id: str = "cham-1"
    web_port: int = 8080


class ChannelConfig(BaseModel):
    pin: int = Field(ge=1, le=18)
    type: PinChannelType
    name: str | None = None
    unit_label: str | None = None
    min_value: float | None = None
    max_value: float | None = None
    default_value: float | int | None = None
    widget_style: WidgetStyle = "slider"
    state_0_label: str = "Off"
    state_1_label: str = "On"
    state_0_color: str = "#3f4956"
    state_1_color: str = "#22d3a3"
    state_0_lit: bool = False
    state_1_lit: bool = True

    @model_validator(mode="after")
    def validate_pin_type(self) -> "ChannelConfig":
        if self.type == "inadc" and not (1 <= self.pin <= 8):
            raise ValueError("inadc channels are only valid for pins 1-8")
        if self.type == "inp" and not (9 <= self.pin <= 18):
            raise ValueError("inp channels are only valid for pins 9-18")
        if self.type in {"in", "out"} and not (1 <= self.pin <= 18):
            raise ValueError("in/out channels are only valid for pins 1-18")

        if self.type == "inadc":
            if self.min_value is None:
                self.min_value = 0.0
            if self.max_value is None:
                self.max_value = 100.0
            if self.max_value <= self.min_value:
                raise ValueError("max_value must be greater than min_value for inadc")
            if self.default_value is None:
                self.default_value = self.min_value
            self.default_value = float(self.default_value)
            self.default_value = min(max(self.default_value, self.min_value), self.max_value)
            self.widget_style = "knob" if self.widget_style == "knob" else "slider"
        else:
            # Digital channels always use 0/1 state.
            default = int(self.default_value) if self.default_value is not None else 0
            self.default_value = 1 if default else 0
            # Keep ADC-specific fields unset for digital channels.
            self.min_value = None
            self.max_value = None
            self.unit_label = None if self.unit_label in ("", None) else self.unit_label

        return self


class AppConfig(BaseModel):
    mqtt: MqttConfig = Field(default_factory=MqttConfig)
    device: DeviceConfig = Field(default_factory=DeviceConfig)
    channels: list[ChannelConfig] = Field(default_factory=list)
    layout_order: list[int] = Field(default_factory=lambda: list(range(1, 19)))

    @field_validator("layout_order")
    @classmethod
    def validate_layout_order(cls, value: list[int]) -> list[int]:
        expected = set(range(1, 19))
        items = set(value)
        if len(value) != 18 or items != expected:
            raise ValueError("layout_order must include each pin 1-18 exactly once")
        return value

    @field_validator("channels")
    @classmethod
    def ensure_unique_pins(cls, value: list[ChannelConfig]) -> list[ChannelConfig]:
        pins = [c.pin for c in value]
        if len(pins) != len(set(pins)):
            raise ValueError("channels contains duplicate pin definitions")
        return value

    def get_channel(self, pin: int) -> ChannelConfig | None:
        for channel in self.channels:
            if channel.pin == pin:
                return channel
        return None

    def set_channel(self, channel: ChannelConfig) -> None:
        updated = False
        for idx, existing in enumerate(self.channels):
            if existing.pin == channel.pin:
                self.channels[idx] = channel
                updated = True
                break
        if not updated:
            self.channels.append(channel)
        self.channels.sort(key=lambda item: item.pin)

    def delete_channel(self, pin: int) -> None:
        self.channels = [c for c in self.channels if c.pin != pin]


def default_config() -> AppConfig:
    return AppConfig()


def load_config(path: str | Path = "config.yaml") -> AppConfig:
    config_path = Path(path)
    if not config_path.exists():
        cfg = default_config()
        save_config(cfg, config_path)
        return cfg

    with config_path.open("r", encoding="utf-8") as handle:
        raw: dict[str, Any] = yaml.safe_load(handle) or {}
    return AppConfig.model_validate(raw)


def save_config(config: AppConfig, path: str | Path = "config.yaml") -> None:
    config_path = Path(path)
    config_path.parent.mkdir(parents=True, exist_ok=True)
    payload = config.model_dump(mode="python")
    with config_path.open("w", encoding="utf-8") as handle:
        yaml.safe_dump(payload, handle, sort_keys=False)
