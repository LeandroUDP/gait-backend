import asyncio
import json
import time
import websockets

WS_URL = "wss://gait-backend-elj0.onrender.com/ws/telemetry"

async def simulate_esp32():
    print(f"Buscando servidor en la nube: {WS_URL} ...")
    try:
        async with websockets.connect(WS_URL) as websocket:
            print("¡Conectado exitosamente! Disparando telemetría a 30Hz...")
            start_time = time.time()
            
            while True:
                current_time = time.time() - start_time
                is_anomalous = int(current_time) % 6 > 3
                
                if is_anomalous:
                    fsr_heel = 100
                    fsr_metatarsal = 2500
                    knee_flexion = 2600
                else:
                    fsr_heel = 1800
                    fsr_metatarsal = 1600
                    knee_flexion = 1500

                packet = {
                    "device_id": "ESP32_FANTASMA",
                    "patient_id": 1,
                    "timestamp": current_time,
                    "data": {
                        "gyro_x": 0, "gyro_y": 0, "gyro_z": 0,
                        "accel_x": 0, "accel_y": 0, "accel_z": 0,
                        "fsr_heel": fsr_heel,
                        "fsr_metatarsal": fsr_metatarsal,
                        "knee_flexion": knee_flexion
                    }
                }
                
                await websocket.send(json.dumps(packet))
                await asyncio.sleep(0.033)
                
    except Exception as e:
        print(f"Error de conexión: {e}")

if __name__ == "__main__":
    asyncio.run(simulate_esp32())
