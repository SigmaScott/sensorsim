# pyright: reportMissingImports=false, reportMissingModuleSource=false, reportUnknownVariableType=false, reportUnknownMemberType=false, reportUnknownArgumentType=false, reportUnknownParameterType=false, reportUnknownLambdaType=false, reportUnusedImport=false, reportUnusedFunction=false, reportUnusedParameter=false, reportUntypedBaseClass=false, reportUntypedFunctionDecorator=false, reportAny=false, reportExplicitAny=false, reportUnannotatedClassAttribute=false, reportDeprecated=false, reportUnusedCallResult=false
from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

from .config import AppConfig, ChannelConfig, DeviceConfig, MqttConfig, save_config


class LayoutUpdate(BaseModel):
    layout_order: list[int]


class DeviceUpdate(BaseModel):
    id: str | None = None
    web_port: int | None = None


class MqttUpdate(BaseModel):
    host: str | None = None
    port: int | None = None
    username: str | None = None
    password: str | None = None


class ValueUpdate(BaseModel):
    value: float | int


class OnlineUpdate(BaseModel):
    online: bool


class WSValueMessage(BaseModel):
    type: str | None = None
    pin: int = Field(ge=1, le=18)
    value: float | int


class WSManager:
    def __init__(self) -> None:
        self._clients: set[WebSocket] = set()
        self._lock = asyncio.Lock()

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        async with self._lock:
            self._clients.add(websocket)

    async def disconnect(self, websocket: WebSocket) -> None:
        async with self._lock:
            self._clients.discard(websocket)

    async def broadcast(self, message: dict[str, Any]) -> None:
        async with self._lock:
            clients = list(self._clients)
        dead: list[WebSocket] = []
        for client in clients:
            try:
                await client.send_json(message)
            except Exception:  # noqa: BLE001
                dead.append(client)
        if dead:
            async with self._lock:
                for client in dead:
                    self._clients.discard(client)


def create_router() -> APIRouter:
    router = APIRouter()

    @router.get("/api/config")
    async def get_config(request: Request) -> AppConfig:
        return request.app.state.config

    @router.put("/api/config/channel/{pin}")
    async def put_channel(pin: int, payload: dict[str, Any], request: Request) -> dict[str, Any]:
        if pin < 1 or pin > 18:
            raise HTTPException(status_code=400, detail="pin must be 1-18")

        config: AppConfig = request.app.state.config
        simulation = request.app.state.simulation
        cfg_path = request.app.state.config_path

        payload = dict(payload)
        payload["pin"] = pin
        try:
            channel = ChannelConfig.model_validate(payload)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        config.set_channel(channel)
        save_config(config, cfg_path)
        init_value = channel.default_value if channel.default_value is not None else 0
        await simulation.set_value(pin, init_value, force=True)
        await request.app.state.ws_manager.broadcast(
            {"type": "config_updated", "config": config.model_dump(mode="json")}
        )
        return {"ok": True, "channel": channel.model_dump(mode="json")}

    @router.delete("/api/config/channel/{pin}")
    async def delete_channel(pin: int, request: Request) -> dict[str, Any]:
        if pin < 1 or pin > 18:
            raise HTTPException(status_code=400, detail="pin must be 1-18")
        config: AppConfig = request.app.state.config
        simulation = request.app.state.simulation
        cfg_path = request.app.state.config_path

        config.delete_channel(pin)
        save_config(config, cfg_path)
        simulation.values[pin] = 0
        await request.app.state.ws_manager.broadcast(
            {
                "type": "config_updated",
                "config": config.model_dump(mode="json"),
            }
        )
        await request.app.state.ws_manager.broadcast(
            {
                "type": "value_update",
                "pin": pin,
                "value": simulation.values[pin],
                "adc_raw": simulation.get_adc_raw(pin),
            }
        )
        return {"ok": True}

    @router.put("/api/config/layout")
    async def put_layout(payload: LayoutUpdate, request: Request) -> dict[str, Any]:
        config: AppConfig = request.app.state.config
        expected = set(range(1, 19))
        order_set = set(payload.layout_order)
        if len(payload.layout_order) != 18 or order_set != expected:
            raise HTTPException(status_code=400, detail="layout_order must contain each pin 1-18")

        config.layout_order = payload.layout_order
        save_config(config, request.app.state.config_path)
        await request.app.state.ws_manager.broadcast(
            {"type": "config_updated", "config": config.model_dump(mode="json")}
        )
        return {"ok": True, "layout_order": config.layout_order}

    @router.put("/api/config/device")
    async def put_device(payload: DeviceUpdate, request: Request) -> dict[str, Any]:
        config: AppConfig = request.app.state.config
        current = config.device.model_dump(mode="python")
        if payload.id is not None:
            current["id"] = payload.id
        if payload.web_port is not None:
            current["web_port"] = payload.web_port

        config.device = DeviceConfig.model_validate(current)
        save_config(config, request.app.state.config_path)
        await request.app.state.reload_mqtt()
        await request.app.state.ws_manager.broadcast(
            {"type": "config_updated", "config": config.model_dump(mode="json")}
        )
        return {"ok": True, "device": config.device.model_dump(mode="json")}

    @router.put("/api/config/mqtt")
    async def put_mqtt(payload: MqttUpdate, request: Request) -> dict[str, Any]:
        config: AppConfig = request.app.state.config
        current = config.mqtt.model_dump(mode="python")
        if payload.host is not None:
            current["host"] = payload.host
        if payload.port is not None:
            current["port"] = payload.port
        if payload.username is not None:
            current["username"] = payload.username
        if payload.password is not None:
            current["password"] = payload.password

        config.mqtt = MqttConfig.model_validate(current)
        save_config(config, request.app.state.config_path)
        await request.app.state.reload_mqtt()
        await request.app.state.ws_manager.broadcast(
            {"type": "config_updated", "config": config.model_dump(mode="json")}
        )
        return {"ok": True, "mqtt": config.mqtt.model_dump(mode="json")}

    @router.post("/api/sim/value/{pin}")
    async def post_sim_value(pin: int, payload: ValueUpdate, request: Request) -> dict[str, Any]:
        simulation = request.app.state.simulation
        value = await simulation.set_value(pin, payload.value)
        return {"ok": True, "pin": pin, "value": value, "adc_raw": simulation.get_adc_raw(pin)}

    @router.post("/api/sim/online")
    async def post_sim_online(payload: OnlineUpdate, request: Request) -> dict[str, Any]:
        simulation = request.app.state.simulation
        await simulation.set_online(payload.online)
        return {"ok": True, "online": simulation.online}

    @router.websocket("/ws")
    async def websocket_endpoint(websocket: WebSocket) -> None:
        app = websocket.app
        ws_manager: WSManager = app.state.ws_manager
        simulation = app.state.simulation
        mqtt_client = app.state.mqtt_client
        await ws_manager.connect(websocket)
        try:
            await websocket.send_json(
                {
                    "type": "snapshot",
                    "config": app.state.config.model_dump(mode="json"),
                    "state": simulation.snapshot(),
                    "mqtt_connected": mqtt_client.connected,
                }
            )
            while True:
                data = await websocket.receive_json()
                try:
                    message = WSValueMessage.model_validate(data)
                except Exception:
                    continue

                if message.type not in (None, "set_value"):
                    continue
                value = await simulation.set_value(message.pin, message.value)
                await websocket.send_json(
                    {
                        "type": "value_ack",
                        "pin": message.pin,
                        "value": value,
                        "adc_raw": simulation.get_adc_raw(message.pin),
                    }
                )
        except WebSocketDisconnect:
            await ws_manager.disconnect(websocket)
        except Exception:  # noqa: BLE001
            await ws_manager.disconnect(websocket)

    return router
