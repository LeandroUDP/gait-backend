import json
import models
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from database import engine, Base, SessionLocal

app = FastAPI(title="Gait Biofeedback API")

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

@app.websocket("/ws/telemetry")
async def websocket_telemetry(websocket: WebSocket):
    await manager.connect(websocket)
    try:
        while True:
            # 1. Recibe el texto del ESP32
            data = await websocket.receive_text()
            
            # 2. Retransmite a la app móvil de Flutter
            await manager.broadcast(data)
            
            # 3. Guarda silenciosamente en PostgreSQL (RF7)
            try:
                payload = json.loads(data)
                async with SessionLocal() as db_session:
                    nuevo_registro = models.TelemetryRecord(
                        session_id=1,  # ID de sesión fijo para la fase de prototipo
                        timestamp=payload.get("timestamp", 0.0),
                        sensor_data=payload.get("data", {})
                    )
                    db_session.add(nuevo_registro)
                    await db_session.commit()
            except Exception as e:
                print(f"Error guardando en BD: {e}")
                
    except WebSocketDisconnect:
        manager.disconnect(websocket)

@app.get("/")
def read_root():
    return {"status": "Backend Gait Biofeedback Operativo", "websocket_route": "/ws/telemetry"}