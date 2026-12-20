import asyncio
import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app import database as database_module
from app.models.print_job import (
    PRINT_JOB_DEAD,
    PRINT_JOB_FAILED,
    PRINT_JOB_PENDING,
    PRINT_JOB_SENT,
    PrintJob,
)

PRINTER_KIND_LABEL = "label"
PRINTER_KIND_RECEIPT = "receipt"
ENGINE_HTML = "html"
ENGINE_BARTENDER = "bartender"
MAX_ATTEMPTS = 3
JOB_TTL = timedelta(hours=24)
PRUNE_AFTER = timedelta(days=7)
MAX_ERROR_LENGTH = 2000
DELIVERABLE_STATUSES = (PRINT_JOB_PENDING, PRINT_JOB_SENT, PRINT_JOB_FAILED)


def _names_match(left: str | None, right: str | None) -> bool:
    return (left or "").strip().casefold() == (right or "").strip().casefold()


def matching_printer_name(names: list[str], printer_name: str) -> str | None:
    for name in names:
        if _names_match(name, printer_name):
            return name
    return None


def job_printer_kind(payload: dict[str, Any] | None) -> str:
    if not isinstance(payload, dict):
        return PRINTER_KIND_LABEL
    kind = str(payload.get("kind") or "").strip().lower()
    return kind or PRINTER_KIND_LABEL


def normalize_engine_name(raw: Any) -> str:
    if isinstance(raw, str) and raw.strip().lower() == ENGINE_BARTENDER:
        return ENGINE_BARTENDER
    return ENGINE_HTML


def normalize_engine_info(
    raw_engine: Any, raw_bartender: Any = None
) -> tuple[str, str | None, list[dict[str, Any]]]:
    engine = normalize_engine_name(raw_engine)
    if engine != ENGINE_BARTENDER:
        return ENGINE_HTML, None, []
    if not isinstance(raw_bartender, dict):
        return ENGINE_BARTENDER, None, []

    raw_version = raw_bartender.get("version")
    version = (
        raw_version.strip()[:80]
        if isinstance(raw_version, str) and raw_version.strip()
        else None
    )

    raw_docs = raw_bartender.get("documents")
    documents: list[dict[str, Any]] = []
    seen_docs: set[str] = set()
    if isinstance(raw_docs, list):
        for item in raw_docs[:200]:
            if not isinstance(item, dict):
                continue
            name = item.get("name")
            if not isinstance(name, str) or not name.strip():
                continue
            clean_name = name.strip()[:160]
            doc_key = clean_name.casefold()
            if doc_key in seen_docs:
                continue
            seen_docs.add(doc_key)

            raw_sources = item.get("dataSources")
            if raw_sources is None:
                raw_sources = item.get("data_sources")
            sources: list[str] = []
            seen_sources: set[str] = set()
            if isinstance(raw_sources, list):
                for src in raw_sources[:200]:
                    if not isinstance(src, str) or not src.strip():
                        continue
                    clean_src = src.strip()[:120]
                    src_key = clean_src.casefold()
                    if src_key in seen_sources:
                        continue
                    seen_sources.add(src_key)
                    sources.append(clean_src)

            documents.append({"name": clean_name, "data_sources": sources})

    return ENGINE_BARTENDER, version, documents


def job_required_engine(payload: dict[str, Any] | None) -> str | None:
    if job_printer_kind(payload) != PRINTER_KIND_LABEL:
        return None
    if isinstance(payload, dict):
        return normalize_engine_name(payload.get("engine"))
    return ENGINE_HTML


def _station_matches_engine(station_engine: str | None, required_engine: str | None) -> bool:
    if required_engine is None:
        return True
    return normalize_engine_name(station_engine) == normalize_engine_name(required_engine)


@dataclass
class StationConn:
    company_id: int
    station_id: str
    station_name: str
    location_id: str | None
    printers: list[dict[str, Any]]
    websocket: Any
    engine: str = ENGINE_HTML
    bartender_version: str | None = None
    bartender_documents: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class PrintGateway:
    stations: dict[str, StationConn] = field(default_factory=dict)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def reset(self) -> None:
        self.stations.clear()

    async def register(self, station: StationConn) -> None:
        station.engine = normalize_engine_name(station.engine)
        async with self.lock:
            self.stations[self._key(station.company_id, station.station_id)] = station

    async def unregister(self, company_id: int, station_id: str, websocket: Any) -> None:
        async with self.lock:
            key = self._key(company_id, station_id)
            current = self.stations.get(key)
            if current is not None and current.websocket is websocket:
                self.stations.pop(key, None)

    async def update_printers(
        self,
        company_id: int,
        station_id: str,
        printers: list[dict[str, Any]],
        *,
        engine: str | None = None,
        bartender_version: str | None = None,
        bartender_documents: list[dict[str, Any]] | None = None,
    ) -> None:
        async with self.lock:
            current = self.stations.get(self._key(company_id, station_id))
            if current is not None:
                current.printers = printers
                if engine is not None:
                    current.engine = normalize_engine_name(engine)
                    current.bartender_version = (
                        bartender_version if current.engine == ENGINE_BARTENDER else None
                    )
                    current.bartender_documents = (
                        list(bartender_documents or [])
                        if current.engine == ENGINE_BARTENDER
                        else []
                    )

    async def active_bartender_stations(
        self, company_id: int, *, exclude_station_id: str | None = None
    ) -> list[StationConn]:
        async with self.lock:
            stations = [
                station
                for station in self.stations.values()
                if station.company_id == company_id
                and normalize_engine_name(station.engine) == ENGINE_BARTENDER
                and (not exclude_station_id or station.station_id != exclude_station_id)
            ]
        stations.sort(key=lambda s: s.station_id)
        return stations

    async def pending_payloads(
        self,
        company_id: int,
        station_id: str,
        printers: list[dict[str, Any]],
        *,
        station_engine: str | None = None,
        include_in_flight_for_self: bool = True,
    ) -> list[dict[str, Any]]:
        """Claim deliverable jobs for a (re)connecting station and return their payloads."""
        async with self.lock:
            stations = self._company_stations(company_id, None)
            current_station = self.stations.get(self._key(company_id, station_id))
        effective_engine = normalize_engine_name(
            station_engine if station_engine is not None else (current_station.engine if current_station else ENGINE_HTML)
        )
        online_ids = {station.station_id for station in stations}
        now = _utcnow()
        payloads: list[dict[str, Any]] = []
        async with database_module.async_session_factory() as session:
            rows = (
                await session.scalars(
                    select(PrintJob)
                    .where(
                        PrintJob.company_id == company_id,
                        PrintJob.status.in_(DELIVERABLE_STATUSES),
                        PrintJob.attempts < MAX_ATTEMPTS,
                        PrintJob.expires_at > now,
                    )
                    .order_by(PrintJob.created_at, PrintJob.id)
                )
            ).all()
            for job in rows:
                if job.station_id and job.station_id != station_id:
                    continue
                assigned = job.assigned_station_id
                if assigned and assigned != station_id and assigned in online_ids:
                    continue
                if (
                    not include_in_flight_for_self
                    and job.status == PRINT_JOB_SENT
                    and assigned == station_id
                ):
                    continue
                kind = job_printer_kind(job.payload)
                req_engine = job_required_engine(job.payload)
                if not _station_matches_engine(effective_engine, req_engine):
                    continue
                scoped = [
                    s
                    for s in stations
                    if (not job.station_id or s.station_id == job.station_id)
                    and _station_matches_engine(s.engine, req_engine)
                ]
                resolved = _resolve_printer_name(
                    scoped, job.printer_name, kind, required_engine=req_engine
                )
                if resolved is None or not _has_printer(
                    printers,
                    resolved,
                    kind,
                    station_engine=effective_engine,
                    required_engine=req_engine,
                ):
                    continue
                if not _names_match(job.printer_name, resolved):
                    job.printer_name = resolved
                    job.payload = {**job.payload, "printerName": resolved}
                job.status = PRINT_JOB_SENT
                job.assigned_station_id = station_id
                payloads.append(job.payload)
            await session.commit()
        return payloads

    async def resolve_label_printer(
        self,
        company_id: int,
        printer_name: str,
        station_id: str | None,
        *,
        required_engine: str | None = None,
    ) -> tuple[str | None, list[str]]:
        return await self.resolve_printer(
            company_id,
            printer_name,
            station_id,
            PRINTER_KIND_LABEL,
            required_engine=required_engine,
        )

    async def resolve_printer(
        self,
        company_id: int,
        printer_name: str,
        station_id: str | None,
        kind: str,
        *,
        required_engine: str | None = None,
    ) -> tuple[str | None, list[str]]:
        async with self.lock:
            stations = [
                station
                for station in self._company_stations(company_id, station_id)
                if _station_matches_engine(station.engine, required_engine)
            ]
            return (
                _resolve_printer_name(
                    stations, printer_name, kind, required_engine=required_engine
                ),
                _online_printer_names(stations, kind, required_engine=required_engine),
            )

    def _company_stations(self, company_id: int, station_id: str | None) -> list[StationConn]:
        return [
            station
            for station in self.stations.values()
            if station.company_id == company_id
            and (not station_id or station.station_id == station_id)
        ]

    async def enqueue(
        self,
        session: AsyncSession,
        *,
        company_id: int,
        printer_name: str,
        station_id: str | None,
        jobs: list[dict[str, Any]],
    ) -> tuple[list[str], int]:
        now = _utcnow()
        await session.execute(delete(PrintJob).where(PrintJob.expires_at < now - PRUNE_AFTER))
        async with self.lock:
            stations = self._company_stations(company_id, station_id)
        planned: list[tuple[dict[str, Any], list[StationConn]]] = []
        for payload in jobs:
            kind = job_printer_kind(payload)
            req_engine = job_required_engine(payload)
            candidates = sorted(
                (
                    s
                    for s in stations
                    if _has_printer(
                        s.printers,
                        printer_name,
                        kind,
                        station_engine=s.engine,
                        required_engine=req_engine,
                    )
                ),
                key=lambda s: s.station_id,
            )
            session.add(
                PrintJob(
                    id=str(payload["id"]),
                    company_id=company_id,
                    station_id=station_id,
                    assigned_station_id=candidates[0].station_id if candidates else None,
                    printer_name=printer_name,
                    kind=kind,
                    payload=payload,
                    status=PRINT_JOB_SENT if candidates else PRINT_JOB_PENDING,
                    attempts=0,
                    expires_at=now + JOB_TTL,
                )
            )
            planned.append((payload, candidates))
        # Rows must be committed before sending: the station's result arrives on another session.
        await session.commit()

        delivered = 0
        for payload, candidates in planned:
            target = await _send_to_first(payload, candidates)
            if target is not None:
                delivered += 1
            if candidates and target is not candidates[0]:
                await session.execute(
                    update(PrintJob)
                    .where(PrintJob.id == str(payload["id"]), PrintJob.status == PRINT_JOB_SENT)
                    .values(
                        assigned_station_id=target.station_id if target else None,
                        status=PRINT_JOB_SENT if target else PRINT_JOB_PENDING,
                    )
                )
        await session.commit()
        return [str(payload["id"]) for payload, _ in planned], delivered

    async def record_result(
        self, company_id: int, job_id: str, ok: bool, error: str | None
    ) -> str | None:
        """Apply a station result. Returns the job's new status, or None if unknown."""
        async with database_module.async_session_factory() as session:
            job = await session.get(PrintJob, job_id)
            if job is None or job.company_id != company_id:
                return None
            if ok:
                await session.delete(job)
                status = "done"
            else:
                job.attempts += 1
                job.last_error = (error or "unknown error")[:MAX_ERROR_LENGTH]
                job.assigned_station_id = None
                job.status = PRINT_JOB_DEAD if job.attempts >= MAX_ATTEMPTS else PRINT_JOB_FAILED
                status = job.status
            await session.commit()
            return status

    async def broadcast_templates(self, company_id: int, templates: list[dict[str, Any]]) -> None:
        message = json.dumps({"type": "templates", "templates": templates})
        async with self.lock:
            stations = [station for station in self.stations.values() if station.company_id == company_id]
        for station in stations:
            await _safe_send(station.websocket, message)

    def list_stations(
        self,
        company_id: int,
        printer_name: str,
        kind: str = PRINTER_KIND_LABEL,
        *,
        required_engine: str | None = None,
    ) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for station in self.stations.values():
            if station.company_id != company_id:
                continue
            printers = [_public_printer(printer) for printer in station.printers]
            rows.append(
                {
                    "station_id": station.station_id,
                    "station_name": station.station_name,
                    "location_id": station.location_id,
                    "engine": normalize_engine_name(station.engine),
                    "online": True,
                    "matches_printer": _has_printer(
                        station.printers,
                        printer_name,
                        kind,
                        station_engine=station.engine,
                        required_engine=required_engine,
                    ),
                    "printers": printers,
                }
            )
        rows.sort(key=lambda item: (item["station_name"] or "", item["station_id"]))
        return rows

    @staticmethod
    def _key(company_id: int, station_id: str) -> str:
        return f"{company_id}:{station_id}"


def build_print_job(
    *,
    template_id: str,
    printer_name: str,
    copies: int,
    data: dict[str, Any],
    html: str | None = None,
    kind: str = PRINTER_KIND_LABEL,
    engine: str | None = None,
    document: str | None = None,
) -> dict[str, Any]:
    job_kind = (kind or PRINTER_KIND_LABEL).strip().lower() or PRINTER_KIND_LABEL
    is_bartender = (
        job_kind == PRINTER_KIND_LABEL
        and isinstance(engine, str)
        and engine.strip().lower() == ENGINE_BARTENDER
    )
    job: dict[str, Any] = {
        "id": str(uuid.uuid4()),
        "kind": job_kind,
        "printerName": printer_name,
        "templateId": template_id,
        "copies": max(1, min(int(copies), 99)),
        "data": data,
    }
    if is_bartender:
        job["engine"] = ENGINE_BARTENDER
        if isinstance(document, str) and document.strip():
            job["document"] = document.strip()
    else:
        if isinstance(engine, str) and engine.strip().lower() == ENGINE_HTML:
            job["engine"] = ENGINE_HTML
        if html:
            job["html"] = html
    return job


def normalize_protocol_printers(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    printers: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        kind = item.get("kind")
        if not isinstance(name, str) or not name.strip():
            continue
        if not isinstance(kind, str) or not kind.strip():
            continue
        printers.append(
            {
                "name": name.strip(),
                "kind": kind.strip().lower(),
                "enabled": bool(item.get("enabled", True)),
            }
        )
    return printers


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


async def _send_to_first(
    payload: dict[str, Any], candidates: list[StationConn]
) -> StationConn | None:
    message = json.dumps({"type": "print", "job": payload})
    for station in candidates:
        if await _safe_send(station.websocket, message):
            return station
    return None


def _enabled_printer_names(printers: list[dict[str, Any]], kind: str) -> list[str]:
    target = (kind or PRINTER_KIND_LABEL).strip().lower() or PRINTER_KIND_LABEL
    names: list[str] = []
    for printer in printers:
        if not printer.get("enabled"):
            continue
        if str(printer.get("kind") or "").lower() != target:
            continue
        name = str(printer.get("name") or "").strip()
        if name:
            names.append(name)
    return names


def _enabled_label_names(printers: list[dict[str, Any]]) -> list[str]:
    return _enabled_printer_names(printers, PRINTER_KIND_LABEL)


def _online_printer_names(
    stations: list[StationConn],
    kind: str,
    *,
    required_engine: str | None = None,
) -> list[str]:
    names: list[str] = []
    seen: set[str] = set()
    for station in stations:
        if not _station_matches_engine(station.engine, required_engine):
            continue
        for name in _enabled_printer_names(station.printers, kind):
            key = name.casefold()
            if key in seen:
                continue
            seen.add(key)
            names.append(name)
    return names


def _online_label_names(stations: list[StationConn]) -> list[str]:
    return _online_printer_names(stations, PRINTER_KIND_LABEL)


def _resolve_printer_name(
    stations: list[StationConn],
    printer_name: str,
    kind: str,
    *,
    required_engine: str | None = None,
) -> str | None:
    names = _online_printer_names(stations, kind, required_engine=required_engine)
    for name in names:
        if _names_match(name, printer_name):
            return name
    if len(names) == 1:
        return names[0]
    return None


def _resolve_label_printer_name(stations: list[StationConn], printer_name: str) -> str | None:
    return _resolve_printer_name(stations, printer_name, PRINTER_KIND_LABEL)


def _has_printer(
    printers: list[dict[str, Any]],
    printer_name: str,
    kind: str,
    *,
    station_engine: str | None = None,
    required_engine: str | None = None,
) -> bool:
    if not _station_matches_engine(station_engine, required_engine):
        return False
    return any(
        _names_match(name, printer_name)
        for name in _enabled_printer_names(printers, kind)
    )


def _has_label_printer(printers: list[dict[str, Any]], printer_name: str) -> bool:
    return _has_printer(printers, printer_name, PRINTER_KIND_LABEL)


def _public_printer(printer: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": str(printer.get("name") or ""),
        "kind": str(printer.get("kind") or ""),
        "enabled": bool(printer.get("enabled")),
    }


async def _safe_send(websocket: Any, message: str) -> bool:
    if websocket is None:
        return False
    try:
        await websocket.send_text(message)
    except Exception:
        return False
    return True


gateway = PrintGateway()
