from sqlalchemy import Column, DateTime, Float, ForeignKey, Integer, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from database import Base


class Patient(Base):
    __tablename__ = "patients"

    id = Column(Integer, primary_key=True, index=True)
    rut = Column(String, unique=True, index=True, nullable=False)
    name = Column(String, index=True, nullable=False)
    contact = Column(String, nullable=True)  # Opcional: correo o teléfono
    pathology = Column(String, default="Paciente sano")  # ej: "Parkinson", "ACV", "Sano"

    sessions = relationship("GaitSession", back_populates="patient")


class GaitSession(Base):
    __tablename__ = "gait_sessions"

    id = Column(Integer, primary_key=True, index=True)
    patient_id = Column(Integer, ForeignKey("patients.id"))
    start_time = Column(DateTime(timezone=True), server_default=func.now())

    patient = relationship("Patient", back_populates="sessions")
    telemetry_data = relationship("TelemetryRecord", back_populates="session")


class TelemetryRecord(Base):
    __tablename__ = "telemetry_records"

    id = Column(Integer, primary_key=True, index=True)
    session_id = Column(Integer, ForeignKey("gait_sessions.id"))
    timestamp = Column(Float)

    # La columna JSONB para guardar la telemetría del ESP32 a 30Hz
    sensor_data = Column(JSONB)

    session = relationship("GaitSession", back_populates="telemetry_data")