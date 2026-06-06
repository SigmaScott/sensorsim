# pyright: reportMissingImports=false, reportMissingModuleSource=false, reportUnknownVariableType=false, reportUnknownMemberType=false, reportUnknownArgumentType=false, reportUnknownParameterType=false, reportUnknownLambdaType=false, reportUnusedImport=false, reportUnusedFunction=false, reportUnusedParameter=false, reportUntypedBaseClass=false, reportUntypedFunctionDecorator=false, reportAny=false, reportExplicitAny=false, reportUnannotatedClassAttribute=false, reportDeprecated=false, reportUnusedCallResult=false
from __future__ import annotations

import argparse
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .config import load_config
from .mqtt_client import MqttClient
from .routes import WSManager, create_router
from .simulation import SimulationEngine


def create_app(config_path: str | Path = "config.yaml", port_override: int | None = None) -> FastAPI:
    config = load_config(config_path)
    if port_override is not None:
        config.device.web_port = int(port_override)

    ws_manager = WSManager()
    simulation = SimulationEngine(config)
    mqtt_client = MqttClient(config, simulation)

    async def on_change(pin: int, value: float | int) -> None:
        await mqtt_client.publish_pin(pin)
        await ws_manager.broadcast(
            {
                "type": "value_update",
                "pin": pin,
                "value": value,
                "adc_raw": simulation.get_adc_raw(pin),
            }
        )

    async def on_tick() -> None:
        await mqtt_client.publish_all_values()
        await ws_manager.broadcast(
            {
                "type": "snapshot_state",
                "state": simulation.snapshot(),
            }
        )

    async def on_online_change(online: bool) -> None:
        await mqtt_client.publish_status(online)
        await ws_manager.broadcast({"type": "online_status", "online": online})

    async def on_output(pin: int, state: int) -> None:
        await ws_manager.broadcast({"type": "output_state", "pin": pin, "state": state})

    async def on_connection_change(connected: bool) -> None:
        await ws_manager.broadcast({"type": "mqtt_status", "connected": connected})
        if connected and simulation.online:
            await mqtt_client.publish_status(True)
            await mqtt_client.publish_all_values()

    simulation.set_callbacks(on_change=on_change, on_tick=on_tick, on_online_change=on_online_change)
    mqtt_client.set_callbacks(on_output=on_output, on_connection_change=on_connection_change)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await simulation.start()
        await mqtt_client.start()
        try:
            yield
        finally:
            await mqtt_client.publish_status(False)
            await mqtt_client.stop()
            await simulation.stop()

    app = FastAPI(title="SensorSim", lifespan=lifespan)
    base_dir = Path(__file__).resolve().parent
    templates = Jinja2Templates(directory=str(base_dir / "templates"))

    app.mount("/static", StaticFiles(directory=str(base_dir / "static")), name="static")
    app.include_router(create_router())

    app.state.config = config
    app.state.config_path = str(config_path)
    app.state.simulation = simulation
    app.state.mqtt_client = mqtt_client
    app.state.ws_manager = ws_manager

    async def reload_mqtt() -> None:
        await mqtt_client.stop()
        await mqtt_client.start()

    app.state.reload_mqtt = reload_mqtt

    @app.get("/", response_class=HTMLResponse)
    async def index(request: Request) -> HTMLResponse:
        return templates.TemplateResponse(request, "index.html")

    return app


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="SensorSim web application")
    parser.add_argument("--config", default="config.yaml", help="Path to config YAML")
    parser.add_argument("--port", type=int, default=None, help="Override web port")
    parser.add_argument("--host", default="0.0.0.0", help="Bind host")
    return parser.parse_args()


def run() -> None:
    args = parse_args()
    app = create_app(config_path=args.config, port_override=args.port)
    port = args.port if args.port is not None else app.state.config.device.web_port
    uvicorn.run(app, host=args.host, port=port)


if __name__ == "__main__":
    run()
