import json
import re
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sqlalchemy import Column, ForeignKey, Integer, String, UniqueConstraint, select

import models
from database import Base, SessionLocal, engine

app = FastAPI(title="Gait Biofeedback API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class PatientThreshold(Base):
    __tablename__ = "patient_thresholds"
    __table_args__ = (UniqueConstraint("rut", name="uq_patient_thresholds_rut"),)

    id = Column(Integer, primary_key=True, index=True)
    rut = Column(String, ForeignKey("patients.rut"), nullable=False, index=True)
    knee_flexion = Column(Integer, nullable=False, default=2500)
    fsr_heel = Column(Integer, nullable=False, default=1500)
    fsr_metatarsal = Column(Integer, nullable=False, default=1500)


def normalize_rut(raw: Optional[str]) -> str:
    if not raw:
        return ""
    cleaned = re.sub(r"[^0-9kK]", "", raw).upper()
    return cleaned.replace("K", "0")


def contar_rachas_alerta(records: list) -> int:
    """Cuenta transiciones de estado normal -> anómalo para no inflar alertas a 30 Hz."""
    rachas = 0
    en_alerta = False

    for rec in records:
        data = rec.sensor_data or {}
        fsr_heel = float(data.get("fsr_heel", 1800) or 1800)
        fsr_meta = float(data.get("fsr_metatarsal", 1600) or 1600)
        knee = float(data.get("knee_flexion", 1500) or 1500)

        es_anomalo = (fsr_heel < 300 and fsr_meta > 2000) or (knee > 2400)
        if es_anomalo and not en_alerta:
            rachas += 1
            en_alerta = True
        elif not es_anomalo:
            en_alerta = False

    return rachas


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
        for connection in list(self.active_connections):
            try:
                await connection.send_text(message)
            except Exception:
                pass


manager = ConnectionManager()


class PatientLoginRequest(BaseModel):
    rut: str


class PatientRegisterRequest(BaseModel):
    rut: str
    name: str
    contact: Optional[str] = None
    pathology: Optional[str] = "Paciente sano"


class PathologyUpdateRequest(BaseModel):
    pathology: str


class ThresholdUpdateRequest(BaseModel):
    rut: Optional[str] = None
    knee_flexion: int
    fsr_heel: int
    fsr_metatarsal: int


@app.on_event("startup")
async def startup():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    print("Tablas de la base de datos verificadas/creadas con éxito.")


@app.get("/")
def read_root():
    return {
        "status": "Backend Gait Biofeedback Operativo",
        "websocket_route": "/ws/telemetry",
    }


@app.get("/patients")
async def list_patients():
    async with SessionLocal() as db_session:
        res = await db_session.execute(
            select(models.Patient).order_by(models.Patient.id.asc())
        )
        pacientes = res.scalars().all()
        return {
            "patients": [
                {
                    "id": p.id,
                    "rut": p.rut,
                    "name": p.name,
                    "contact": p.contact,
                    "pathology": p.pathology,
                }
                for p in pacientes
            ]
        }


@app.post("/patients/login")
async def login_patient(payload: PatientLoginRequest):
    rut_norm = normalize_rut(payload.rut)
    if not rut_norm:
        raise HTTPException(status_code=400, detail="RUT inválido.")

    async with SessionLocal() as db_session:
        res = await db_session.execute(
            select(models.Patient).where(models.Patient.rut == rut_norm)
        )
        paciente = res.scalar_one_or_none()
        if paciente is None:
            raise HTTPException(status_code=404, detail="Paciente no encontrado.")

        return {
            "patient": {
                "id": paciente.id,
                "rut": paciente.rut,
                "name": paciente.name,
                "contact": paciente.contact,
                "pathology": paciente.pathology,
            }
        }


@app.post("/patients/register", status_code=201)
async def register_patient(payload: PatientRegisterRequest):
    rut_norm = normalize_rut(payload.rut)
    name = payload.name.strip()
    if not rut_norm:
        raise HTTPException(status_code=400, detail="RUT inválido.")
    if not name:
        raise HTTPException(status_code=400, detail="El nombre es obligatorio.")

    async with SessionLocal() as db_session:
        res = await db_session.execute(
            select(models.Patient).where(models.Patient.rut == rut_norm)
        )
        existente = res.scalar_one_or_none()
        if existente is not None:
            raise HTTPException(status_code=409, detail="Ese RUT ya está registrado.")

        nuevo = models.Patient(
            rut=rut_norm,
            name=name,
            contact=payload.contact.strip() if payload.contact else None,
            pathology=(payload.pathology or "Paciente sano").strip(),
        )
        db_session.add(nuevo)
        await db_session.commit()
        await db_session.refresh(nuevo)

        return {
            "patient": {
                "id": nuevo.id,
                "rut": nuevo.rut,
                "name": nuevo.name,
                "contact": nuevo.contact,
                "pathology": nuevo.pathology,
            }
        }


@app.patch("/patients/{rut}/pathology")
async def update_patient_pathology(rut: str, payload: PathologyUpdateRequest):
    rut_norm = normalize_rut(rut)
    if not rut_norm:
        raise HTTPException(status_code=400, detail="RUT inválido.")

    async with SessionLocal() as db_session:
        res = await db_session.execute(
            select(models.Patient).where(models.Patient.rut == rut_norm)
        )
        paciente = res.scalar_one_or_none()
        if paciente is None:
            raise HTTPException(status_code=404, detail="Paciente no encontrado.")

        paciente.pathology = payload.pathology.strip() or "Paciente sano"
        await db_session.commit()
        await db_session.refresh(paciente)

        return {
            "patient": {
                "id": paciente.id,
                "rut": paciente.rut,
                "name": paciente.name,
                "contact": paciente.contact,
                "pathology": paciente.pathology,
            }
        }


@app.get("/patients/{rut}/thresholds")
async def get_patient_thresholds(rut: str):
    rut_norm = normalize_rut(rut)
    if not rut_norm:
        raise HTTPException(status_code=400, detail="RUT inválido.")

    async with SessionLocal() as db_session:
        res = await db_session.execute(
            select(PatientThreshold).where(PatientThreshold.rut == rut_norm)
        )
        registro = res.scalar_one_or_none()
        if registro is None:
            return {
                "rut": rut_norm,
                "thresholds": {
                    "knee_flexion": 2500,
                    "fsr_heel": 1500,
                    "fsr_metatarsal": 1500,
                },
            }

        return {
            "rut": rut_norm,
            "thresholds": {
                "knee_flexion": registro.knee_flexion,
                "fsr_heel": registro.fsr_heel,
                "fsr_metatarsal": registro.fsr_metatarsal,
            },
        }


@app.put("/patients/{rut}/thresholds")
async def save_patient_thresholds(rut: str, payload: ThresholdUpdateRequest):
    rut_norm = normalize_rut(rut or payload.rut)
    if not rut_norm:
        raise HTTPException(status_code=400, detail="RUT inválido.")

    knee = max(0, min(4095, int(payload.knee_flexion)))
    heel = max(0, min(4095, int(payload.fsr_heel)))
    meta = max(0, min(4095, int(payload.fsr_metatarsal)))

    async with SessionLocal() as db_session:
        res_p = await db_session.execute(
            select(models.Patient).where(models.Patient.rut == rut_norm)
        )
        paciente = res_p.scalar_one_or_none()
        if paciente is None:
            paciente = models.Patient(
                rut=rut_norm,
                name=f"Usuario {rut_norm}",
                contact=None,
                pathology="Paciente sano",
            )
            db_session.add(paciente)
            await db_session.flush()

        res_t = await db_session.execute(
            select(PatientThreshold).where(PatientThreshold.rut == rut_norm)
        )
        registro = res_t.scalar_one_or_none()
        if registro is None:
            registro = PatientThreshold(
                rut=rut_norm,
                knee_flexion=knee,
                fsr_heel=heel,
                fsr_metatarsal=meta,
            )
            db_session.add(registro)
        else:
            registro.knee_flexion = knee
            registro.fsr_heel = heel
            registro.fsr_metatarsal = meta

        await db_session.commit()
        await db_session.refresh(registro)

        return {
            "status": "ok",
            "rut": rut_norm,
            "thresholds": {
                "knee_flexion": registro.knee_flexion,
                "fsr_heel": registro.fsr_heel,
                "fsr_metatarsal": registro.fsr_metatarsal,
            },
        }


async def _asegurar_sesion(
    db_session,
    session_id: Optional[int] = None,
    patient_id: int = 1,
    rut: Optional[str] = None,
) -> int:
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


@app.get("/sessions/history")
async def get_sessions_history():
    async with SessionLocal() as db_session:
        result = await db_session.execute(
            select(models.GaitSession, models.Patient)
            .join(models.Patient, models.GaitSession.patient_id == models.Patient.id)
            .order_by(models.GaitSession.id.desc())
            .limit(50)
        )
        rows = result.all()
        sessions_data = []

        for sesion, paciente in rows:
            res_records = await db_session.execute(
                select(models.TelemetryRecord).where(
                    models.TelemetryRecord.session_id == sesion.id
                )
            )
            records = res_records.scalars().all()
            total_muestras = len(records)

            segundos = max(1, round(total_muestras / 30)) if total_muestras > 0 else 0
            duracion_txt = (
                f"{segundos} s" if segundos < 60 else f"{max(1, round(segundos / 60))} min"
            )

            records_ordenados = sorted(
                records,
                key=lambda r: (r.timestamp if r.timestamp is not None else 0.0, r.id),
            )
            alertas_count = contar_rachas_alerta(records_ordenados)

            sessions_data.append(
                {
                    "id": sesion.id,
                    "fecha": (
                        sesion.start_time.strftime("%Y-%m-%d")
                        if getattr(sesion, "start_time", None)
                        else "Hoy"
                    ),
                    "rut": paciente.rut,
                    "paciente": paciente.name,
                    "patologia": paciente.pathology,
                    "duracion": duracion_txt,
                    "alertas": alertas_count,
                }
            )

        return {"sessions": sessions_data}


@app.get("/patients/{rut}/sessions")
async def get_patient_sessions(rut: str):
    rut_norm = normalize_rut(rut)
    if not rut_norm:
        raise HTTPException(status_code=400, detail="RUT inválido.")

    async with SessionLocal() as db_session:
        res_p = await db_session.execute(
            select(models.Patient).where(models.Patient.rut == rut_norm)
        )
        paciente = res_p.scalar_one_or_none()
        if paciente is None:
            return {"sessions": []}

        res_s = await db_session.execute(
            select(models.GaitSession)
            .where(models.GaitSession.patient_id == paciente.id)
            .order_by(models.GaitSession.id.desc())
            .limit(30)
        )
        sesiones = res_s.scalars().all()
        out = []

        for sesion in sesiones:
            res_r = await db_session.execute(
                select(models.TelemetryRecord).where(
                    models.TelemetryRecord.session_id == sesion.id
                )
            )
            records = res_r.scalars().all()
            total_muestras = len(records)
            segundos = max(1, round(total_muestras / 30)) if total_muestras > 0 else 0
            duracion_txt = (
                f"{segundos} s" if segundos < 60 else f"{max(1, round(segundos / 60))} min"
            )
            records_ordenados = sorted(
                records,
                key=lambda r: (r.timestamp if r.timestamp is not None else 0.0, r.id),
            )
            alertas_count = contar_rachas_alerta(records_ordenados)

            out.append(
                {
                    "id": sesion.id,
                    "fecha": (
                        sesion.start_time.strftime("%Y-%m-%d")
                        if getattr(sesion, "start_time", None)
                        else "Hoy"
                    ),
                    "paciente": paciente.name,
                    "patologia": paciente.pathology,
                    "duracion": duracion_txt,
                    "alertas": alertas_count,
                }
            )

        return {"sessions": out}


@app.websocket("/ws/telemetry")
async def websocket_telemetry(websocket: WebSocket):
    await manager.connect(websocket)
    try:
        while True:
            data = await websocket.receive_text()
            await manager.broadcast(data)

            try:
                payload = json.loads(data)
                raw_session_id = payload.get("session_id")
                session_id = int(raw_session_id) if raw_session_id is not None else None
                patient_id = int(payload.get("patient_id", 1))
                rut = payload.get("rut")

                async with SessionLocal() as db_session:
                    sesion_id_real = await _asegurar_sesion(
                        db_session,
                        session_id=session_id,
                        patient_id=patient_id,
                        rut=rut,
                    )
                    nuevo_registro = models.TelemetryRecord(
                        session_id=sesion_id_real,
                        timestamp=float(payload.get("timestamp", 0.0)),
                        sensor_data=payload.get("data", {}),
                    )
                    db_session.add(nuevo_registro)
                    await db_session.commit()
            except Exception as e:
                print(f"Error guardando en BD: {e}")

    except WebSocketDisconnect:
        manager.disconnect(websocket)