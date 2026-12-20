import asyncio
import json
import logging
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect

from app import database as database_module
from app.services import label_templates as label_templates_service
from app.services import receipt_templates as receipt_templates_service
from app.services.print_gateway import (
    ENGINE_BARTENDER,
    StationConn,
    gateway,
    normalize_engine_info,
    normalize_protocol_printers,
)
from app.services.settings_change import notify_settings_updated

logger = logging.getLogger(__name__)
AUTH_TIMEOUT_SECONDS = 10
PING_INTERVAL_SECONDS = 30


async def print_gateway_ws(websocket: WebSocket) -> None:
    await websocket.accept()
    station: StationConn | None = None
    ping_task: asyncio.Task | None = None
    try:
        raw = await asyncio.wait_for(websocket.receive_text(), AUTH_TIMEOUT_SECONDS)
        message = _parse_message(raw)
        if not message or message.get("type") != "auth":
            await _send_json(websocket, {"type": "auth_failed", "message": "auth_required"})
            await websocket.close()
            return

        token = message.get("token")
        station_id = message.get("stationId")
        if not isinstance(token, str) or not isinstance(station_id, str) or not station_id.strip():
            await _send_json(websocket, {"type": "auth_failed", "message": "invalid_token"})
            await websocket.close()
            return

        clean_station_id = station_id.strip()
        station_name_raw = message.get("stationName")
        clean_station_name = station_name_raw.strip() if isinstance(station_name_raw, str) else ""
        location_id = message.get("locationId")
        printers = normalize_protocol_printers(message.get("printers"))
        engine, bt_version, bt_docs = normalize_engine_info(
            message.get("engine"), message.get("bartender")
        )

        async with database_module.async_session_factory() as session:
            company_id = await label_templates_service.company_id_for_print_token(session, token)
            if company_id is None:
                await _send_json(websocket, {"type": "auth_failed", "message": "invalid_token"})
                await websocket.close()
                return

        station = StationConn(
            company_id=company_id,
            station_id=clean_station_id,
            station_name=clean_station_name,
            location_id=location_id.strip() if isinstance(location_id, str) and location_id.strip() else None,
            printers=printers,
            websocket=websocket,
            engine=engine,
            bartender_version=bt_version,
            bartender_documents=bt_docs,
        )
        await gateway.register(station)

        fallback = await _fallback_bartender_station(company_id, clean_station_id) if engine != ENGINE_BARTENDER else None
        async with database_module.async_session_factory() as session:
            settings, engine_changed = await label_templates_service.apply_station_engine(
                session,
                company_id,
                station_id=clean_station_id,
                station_name=clean_station_name,
                engine=engine,
                version=bt_version,
                documents=bt_docs,
                fallback_station=fallback,
            )
            receipt_settings = await receipt_templates_service.get_receipt_templates(
                session, company_id
            )
            if engine_changed:
                await notify_settings_updated(
                    session,
                    company_id,
                    scope="company",
                    namespace="label_print",
                )
            await session.commit()

        pending = await gateway.pending_payloads(
            company_id, station.station_id, printers, station_engine=engine
        )
        await _send_json(
            websocket,
            {
                "type": "hello",
                "templates": [
                    *label_templates_service.protocol_templates(settings),
                    *receipt_templates_service.protocol_templates(receipt_settings),
                ],
                "jobs": pending,
            },
        )
        ping_task = asyncio.create_task(_ping_loop(websocket))

        while True:
            incoming = _parse_message(await websocket.receive_text())
            if not incoming:
                continue
            kind = incoming.get("type")
            if kind == "printers":
                printers = normalize_protocol_printers(incoming.get("printers"))
                # Preserve the station's current engine only if an older agent omits "engine" on "printers"
                if "engine" in incoming or "bartender" in incoming:
                    engine, bt_version, bt_docs = normalize_engine_info(
                        incoming.get("engine"), incoming.get("bartender")
                    )
                else:
                    engine = station.engine
                    bt_version = station.bartender_version
                    bt_docs = station.bartender_documents

                station.printers = printers
                station.engine = engine
                station.bartender_version = bt_version
                station.bartender_documents = bt_docs
                await gateway.update_printers(
                    company_id,
                    station.station_id,
                    printers,
                    engine=engine,
                    bartender_version=bt_version,
                    bartender_documents=bt_docs,
                )

                fallback = (
                    await _fallback_bartender_station(company_id, station.station_id)
                    if engine != ENGINE_BARTENDER
                    else None
                )
                async with database_module.async_session_factory() as session:
                    _, engine_changed = await label_templates_service.apply_station_engine(
                        session,
                        company_id,
                        station_id=station.station_id,
                        station_name=station.station_name,
                        engine=engine,
                        version=bt_version,
                        documents=bt_docs,
                        fallback_station=fallback,
                    )
                    if engine_changed:
                        await notify_settings_updated(
                            session,
                            company_id,
                            scope="company",
                            namespace="label_print",
                        )
                    await session.commit()

                newly_claimable = await gateway.pending_payloads(
                    company_id,
                    station.station_id,
                    printers,
                    station_engine=engine,
                    include_in_flight_for_self=False,
                )
                for job_payload in newly_claimable:
                    await _send_json(websocket, {"type": "print", "job": job_payload})
            elif kind == "result":
                job_id = incoming.get("jobId")
                if isinstance(job_id, str) and job_id:
                    ok = incoming.get("ok") is True
                    error = incoming.get("error")
                    error_text = error if isinstance(error, str) else None
                    status = await gateway.record_result(company_id, job_id, ok, error_text)
                    if not ok:
                        logger.warning(
                            "Print job %s failed on station %s (company %s, status %s): %s",
                            job_id,
                            station.station_id,
                            company_id,
                            status,
                            error_text,
                        )
            elif kind == "ping":
                await _send_json(websocket, {"type": "pong"})
    except (WebSocketDisconnect, TimeoutError, asyncio.TimeoutError):
        return
    except Exception:
        logger.exception("Print gateway connection failed")
    finally:
        if ping_task is not None:
            ping_task.cancel()
        if station is not None:
            await gateway.unregister(station.company_id, station.station_id, websocket)


async def _fallback_bartender_station(
    company_id: int, exclude_station_id: str
) -> dict[str, Any] | None:
    others = await gateway.active_bartender_stations(
        company_id, exclude_station_id=exclude_station_id
    )
    if not others:
        return None
    chosen = others[0]
    return {
        "station_id": chosen.station_id,
        "station_name": chosen.station_name,
        "version": chosen.bartender_version,
        "documents": chosen.bartender_documents,
    }


async def _ping_loop(websocket: WebSocket) -> None:
    try:
        while True:
            await asyncio.sleep(PING_INTERVAL_SECONDS)
            await _send_json(websocket, {"type": "ping"})
    except Exception:
        return


def _parse_message(raw: str) -> dict | None:
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


async def _send_json(websocket: WebSocket, payload: dict) -> None:
    await websocket.send_text(json.dumps(payload))
