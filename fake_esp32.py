import argparse
import asyncio
import json
import math
import time
import websockets

WS_URL = "wss://gait-backend-elj0.onrender.com/ws/telemetry"


async def simulate_esp32(
    ws_url: str,
    rut: str | None,
    patient_id: int | None,
    session_id: int | None,
    device_id: str,
):
    print(f"Conectando a {ws_url} ...")
    async with websockets.connect(ws_url) as websocket:
        print(
            f"Conectado | RUT: {rut or '-'} | patient_id: {patient_id if patient_id is not None else '-'} "
            f"| session_id: {session_id if session_id is not None else 'auto'} | device: {device_id}"
        )
        print("Enviando telemetría a 30 Hz (Ctrl+C para detener)...")

        start_time = time.time()
        dt = 1.0 / 30.0

        while True:
            elapsed = time.time() - start_time
            # Alterna ~3s anómalo y ~3s normal para probar rachas de alerta
            is_anomalous = int(elapsed) % 6 > 3

            if is_anomalous:
                fsr_heel = 100
                fsr_metatarsal = 2500
                knee_flexion = 2600
                gyro_x = int(2200 * math.cos(2 * math.pi * 0.8 * elapsed))
            else:
                fsr_heel = int(1800 + 250 * math.sin(2 * math.pi * 0.8 * elapsed))
                fsr_metatarsal = int(1600 + 250 * math.cos(2 * math.pi * 0.8 * elapsed))
                knee_flexion = int(1600 + 400 * math.sin(2 * math.pi * 0.8 * elapsed))
                gyro_x = int(900 * math.cos(2 * math.pi * 0.8 * elapsed))

            packet = {
                "device_id": device_id,
                "timestamp": round(elapsed, 3),
                "data": {
                    "gyro_x": gyro_x,
                    "gyro_y": 0,
                    "gyro_z": 0,
                    "accel_x": 0,
                    "accel_y": 0,
                    "accel_z": 0,
                    "fsr_heel": fsr_heel,
                    "fsr_metatarsal": fsr_metatarsal,
                    "knee_flexion": knee_flexion,
                },
            }

            if rut:
                packet["rut"] = rut
            if patient_id is not None:
                packet["patient_id"] = patient_id
            if session_id is not None:
                packet["session_id"] = session_id

            await websocket.send(json.dumps(packet))
            await asyncio.sleep(dt)


def parse_args():
    parser = argparse.ArgumentParser(
        description="Simulador de telemetría ESP32 a 30 Hz sin ID fijo."
    )
    parser.add_argument("--rut", type=str, default=None, help="RUT del paciente (ej. 11111111-1)")
    parser.add_argument("--patient-id", type=int, default=None, help="ID numérico del paciente en BD")
    parser.add_argument("--session-id", type=int, default=None, help="ID de sesión específico (opcional)")
    parser.add_argument("--device-id", type=str, default="ESP32_SIM", help="Identificador del dispositivo")
    parser.add_argument("--ws-url", type=str, default=WS_URL, help="URL del WebSocket")
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    try:
        asyncio.run(
            simulate_esp32(
                ws_url=args.ws_url,
                rut=args.rut,
                patient_id=args.patient_id,
                session_id=args.session_id,
                device_id=args.device_id,
            )
        )
    except KeyboardInterrupt:
        print("\nSimulación detenida por el usuario.")