import json
import models
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from database import engine, Base

app = FastAPI(title="Gait Biofeedback API")

# Esto le dice al servidor que construya la base de datos si no existe
@app.on_event("startup")
async def startup():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

# Habilitamos CORS para evitar bloqueos cuando conectemos el dashboard web
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Gestor de conexiones: permite tener conectados al ESP32, la app móvil y el dashboard web al mismo tiempo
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
        # Envía el mensaje a todos los dispositivos conectados simultáneamente
        for connection in self.active_connections:
            try:
                await connection.send_text(message)
            except Exception:
                pass

manager = ConnectionManager()

# Este es el "enchufe" al que se conectarán tanto el hardware como la app
@app.websocket("/ws/telemetry")
async def websocket_telemetry(websocket: WebSocket):
    await manager.connect(websocket)
    try:
        while True:
            # 1. El servidor espera recibir un texto (JSON) desde el ESP32
            data = await websocket.receive_text()
            
            # 2. Apenas lo recibe, lo dispara (broadcast) a la app de Flutter
            await manager.broadcast(data)
            
    except WebSocketDisconnect:
        manager.disconnect(websocket)

# Ruta base para comprobar desde el navegador que el servidor está encendido
@app.get("/")
def read_root():
    return {"status": "Backend Gait Biofeedback Operativo", "websocket_route": "/ws/telemetry"}