import json
import re
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sqlalchemy import select

import models
from database import Base, SessionLocal, engine

app = FastAPI(title="Aplomo API")


def normalize_rut(raw_rut: str) -> str:
    """
    Normaliza el RUT:
    - Quita puntos, guiones y espacios
    - Convierte a mayúscula
    - Reemplaza 'K' por '0'
    """
    cleaned = re.sub(r"[^0-9kK]", "", raw_rut or "").upper()
    return cleaned.replace("K", "0")


class PatientRegisterRequest(BaseModel):
    rut: str
    name: str
    contact: Optional[str] = None
    pathology: Optional[str] = "Paciente sano"


class PatientLoginRequest(BaseModel):
    rut: str


class PathologyUpdateRequest(BaseModel):
    pathology: str


@app.on_event("startup")
async def startup():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        print("Tablas de la base de datos verificadas/creadas con éxito.")


app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class ConnectionManager:
    def __init__(self):
        self.active_connections: list[WebSocket] = []

    async def connect(self, websocket: WebSocket):
        await websocket.accept()
        self.active_connections.append(websocket)
        print(f"Nuevo dispositivo conectado. Total: {len(self.active_connections)}")

    def disconnect(self, websocket: WebSocket):
        if websocket in self.active_connections:
            self.active_connections.remove(websocket)
            print(f"Dispositivo desconectado. Total: {len(self.active_connections)}")

    async def broadcast(self, message: str):
        for connection in self.active_connections:
            try:
                await connection.send_text(message)
            except Exception:
                pass


manager = ConnectionManager()


def _serialize_patient(paciente: models.Patient) -> dict:
    return {
        "id": paciente.id,
        "rut": paciente.rut,
        "name": paciente.name,
        "contact": paciente.contact,
        "pathology": paciente.pathology,
    }


@app.post("/patients/register")
async def register_patient(body: PatientRegisterRequest):
    rut_norm = normalize_rut(body.rut)
    if not rut_norm:
        raise HTTPException(status_code=400, detail="RUT inválido.")
    if not body.name.strip():
        raise HTTPException(status_code=400, detail="El nombre es obligatorio.")

    contacto_limpio = body.contact.strip() if body.contact and body.contact.strip() else None
    patologia_limpia = (
        body.pathology.strip() if body.pathology and body.pathology.strip() else "Paciente sano"
    )

    async with SessionLocal() as db_session:
        res = await db_session.execute(
            select(models.Patient).where(models.Patient.rut == rut_norm)
        )
        existente = res.scalar_one_or_none()
        if existente is not None:
            raise HTTPException(
                status_code=409,
                detail="Ese RUT ya está registrado. Intenta iniciar sesión con tu RUT.",
            )

        nuevo_paciente = models.Patient(
            rut=rut_norm,
            name=body.name.strip(),
            contact=contacto_limpio,
            pathology=patologia_limpia,
        )
        db_session.add(nuevo_paciente)
        await db_session.commit()
        await db_session.refresh(nuevo_paciente)
        return {"patient": _serialize_patient(nuevo_paciente)}


@app.post("/patients/login")
async def login_patient(body: PatientLoginRequest):
    rut_norm = normalize_rut(body.rut)
    if not rut_norm:
        raise HTTPException(status_code=400, detail="RUT inválido.")

    async with SessionLocal() as db_session:
        res = await db_session.execute(
            select(models.Patient).where(models.Patient.rut == rut_norm)
        )
        paciente = res.scalar_one_or_none()
        if paciente is None:
            raise HTTPException(
                status_code=404,
                detail="No existe un paciente registrado con ese RUT.",
            )
        return {"patient": _serialize_patient(paciente)}


@app.patch("/patients/{rut}/pathology")
async def update_patient_pathology(rut: str, body: PathologyUpdateRequest):
    rut_norm = normalize_rut(rut)
    nueva_patologia = body.pathology.strip()
    if not nueva_patologia:
        raise HTTPException(status_code=400, detail="La patología no puede estar vacía.")

    async with SessionLocal() as db_session:
        res = await db_session.execute(
            select(models.Patient).where(models.Patient.rut == rut_norm)
        )
        paciente = res.scalar_one_or_none()
        if paciente is None:
            raise HTTPException(status_code=404, detail="Paciente no encontrado.")

        paciente.pathology = nueva_patologia
        await db_session.commit()
        await db_session.refresh(paciente)
        return {"patient": _serialize_patient(paciente)}


async def _asegurar_sesion(
    db_session,
    session_id: Optional[int] = None,
    patient_id: int = 1,
    rut: Optional[str] = None,
) -> int:
    # 1. Busca por RUT normalizado si viene en el payload; si no, busca o crea por patient_id
    paciente = None
    if rut:
        rut_norm = normalize_rut(rut)
        if rut_norm:
            res_rut = await db_session.execute(
                select(models.Patient).where(models.Patient.rut == rut_norm)
            )
            paciente = res_rut.scalar_one_or_none()

    if paciente is None:
        res_patient = await db_session.execute(
            select(models.Patient).where(models.Patient.id == patient_id)
        )
        paciente = res_patient.scalar_one_or_none()

    if paciente is None:
        paciente = models.Patient(
            id=patient_id,
            rut=f"TEMP{patient_id}",
            name=f"Paciente {patient_id}",
            contact=None,
            pathology="Paciente sano",
        )
        db_session.add(paciente)
        await db_session.flush()

    # 2. Si viene un session_id explícito, lo busca o crea
    if session_id is not None:
        res_session = await db_session.execute(
            select(models.GaitSession).where(models.GaitSession.id == session_id)
        )
        sesion = res_session.scalar_one_or_none()
        if sesion is None:
            sesion = models.GaitSession(
                id=session_id,
                patient_id=paciente.id,
            )
            db_session.add(sesion)
            await db_session.flush()
        return sesion.id

    # 3. Reutiliza la sesión más reciente del paciente si se creó hace menos de 5 minutos
    res_ultima = await db_session.execute(
        select(models.GaitSession)
        .where(models.GaitSession.patient_id == paciente.id)
        .order_by(models.GaitSession.id.desc())
        .limit(1)
    )
    ultima_sesion = res_ultima.scalar_one_or_none()
    if ultima_sesion is not None and getattr(ultima_sesion, "start_time", None) is not None:
        ahora = datetime.now(ultima_sesion.start_time.tzinfo or timezone.utc)
        if ahora - ultima_sesion.start_time <= timedelta(minutes=5):
            return ultima_sesion.id

    sesion = models.GaitSession(patient_id=paciente.id)
    db_session.add(sesion)
    await db_session.flush()
    return sesion.id


@app.websocket("/ws/telemetry")
async def websocket_telemetry(websocket: WebSocket):
    await manager.connect(websocket)
    try:
        while True:
            # 1. Recibe el texto del ESP32 o simulador
            data = await websocket.receive_text()

            # 2. Retransmite a la app móvil / web de Flutter
            await manager.broadcast(data)

            # 3. Guarda silenciosamente en PostgreSQL evitando sesiones duplicadas por trama
            try:
                payload = json.loads(data)
                raw_session_id = payload.get("session_id")
                session_id = int(raw_session_id) if raw_session_id is not None else None
                patient_id = int(payload.get("patient_id", 1))
                rut = payload.get("rut")

                async with SessionLocal() as db_session:
                    resolved_session_id = await _asegurar_sesion(
                        db_session,
                        session_id=session_id,
                        patient_id=patient_id,
                        rut=rut,
                    )
                    nuevo_registro = models.TelemetryRecord(
                        session_id=resolved_session_id,
                        timestamp=float(payload.get("timestamp", 0.0)),
                        sensor_data=payload.get("data", {}),
                    )
                    db_session.add(nuevo_registro)
                    await db_session.commit()
            except Exception as e:
                print(f"Error guardando en BD: {e}")

    except WebSocketDisconnect:
        manager.disconnect(websocket)


@app.get("/")
def read_root():
    return {
        "status": "Backend Aplomo Operativo",
        "websocket_route": "/ws/telemetry",
    }

@app.get("/sessions/history")
async def get_sessions_history():
    async with SessionLocal() as db_session:
        result = await db_session.execute(
            select(models.GaitSession, models.Patient)
            .join(models.Patient, models.GaitSession.patient_id == models.Patient.id)
            .order_by(models.GaitSession.id.desc())
            .limit(100)
        )
        rows = result.all()

        # Agrupa por paciente para no repetir filas idénticas del mismo paciente en pruebas
        agrupado_por_paciente: dict[int, dict] = {}

        for sesion, paciente in rows:
            res_records = await db_session.execute(
                select(models.TelemetryRecord).where(
                    models.TelemetryRecord.session_id == sesion.id
                )
            )
            records = res_records.scalars().all()
            total_muestras = len(records)

            alertas_count = 0
            for rec in records:
                s_data = rec.sensor_data or {}
                fsr_heel = float(s_data.get("fsr_heel", 1800) or 1800)
                fsr_meta = float(s_data.get("fsr_metatarsal", 1600) or 1600)
                knee = float(s_data.get("knee_flexion", 1500) or 1500)
                if (fsr_heel < 300 and fsr_meta > 2000) or knee > 2400:
                    alertas_count += 1

            fecha_txt = (
                sesion.start_time.strftime("%Y-%m-%d")
                if getattr(sesion, "start_time", None)
                else "Hoy"
            )

            if paciente.id not in agrupado_por_paciente:
                agrupado_por_paciente[paciente.id] = {
                    "id": sesion.id,
                    "fecha": fecha_txt,
                    "paciente": paciente.name,
                    "patologia": paciente.pathology,
                    "muestras": total_muestras,
                    "alertas": alertas_count,
                }
            else:
                agrupado_por_paciente[paciente.id]["muestras"] += total_muestras
                agrupado_por_paciente[paciente.id]["alertas"] += alertas_count

        sessions_data = []
        for item in agrupado_por_paciente.values():
            segundos = max(1, round(item["muestras"] / 30)) if item["muestras"] > 0 else 0
            duracion_txt = (
                f"{segundos} s" if segundos < 60 else f"{max(1, round(segundos / 60))} min"
            )
            sessions_data.append(
                {
                    "id": item["id"],
                    "fecha": item["fecha"],
                    "paciente": item["paciente"],
                    "patologia": item["patologia"],
                    "duracion": duracion_txt,
                    "alertas": item["alertas"],
                }
            )

        return {"sessions": sessions_data}