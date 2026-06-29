#!/usr/bin/env python3
"""
monitor_psi.py - Monitor de Presión de Memoria (PSI) para Linux
Proyecto 6 - Sistemas Operativos V Ciclo

Lee /proc/pressure/memory cada segundo y guarda los datos en CSV.

Formato de /proc/pressure/memory:
  some avg10=X avg60=X avg300=X total=X
  full avg10=X avg60=X avg300=X total=X

  some = al menos una tarea esperando memoria
  full = TODAS las tareas esperando memoria (situación crítica)
  avgN = promedio móvil en N segundos (%)
  total = microsegundos acumulados en espera
"""

import csv
import time
import datetime
import os
import signal
import sys

PSI_FILE = "/proc/pressure/memory"
CSV_FILE = "/home/shirley/proyecto-so/psi_memoria.csv"
INTERVALO_SEGUNDOS = 1

running = True

def signal_handler(sig, frame):
    global running
    print("\n[!] Deteniendo monitor... datos guardados en:", CSV_FILE)
    running = False

def parsear_psi(linea):
    """Parsea una línea de /proc/pressure/memory y retorna un dict."""
    partes = linea.split()
    tipo = partes[0]  # 'some' o 'full'
    valores = {}
    for parte in partes[1:]:
        clave, valor = parte.split("=")
        valores[f"{tipo}_{clave}"] = float(valor) if clave != "total" else int(valor)
    return valores

def leer_psi():
    """Lee y parsea /proc/pressure/memory."""
    with open(PSI_FILE, "r") as f:
        lineas = f.readlines()
    datos = {}
    for linea in lineas:
        linea = linea.strip()
        if linea:
            datos.update(parsear_psi(linea))
    return datos

def main():
    signal.signal(signal.SIGINT, signal_handler)

    if not os.path.exists(PSI_FILE):
        print(f"[ERROR] {PSI_FILE} no existe. ¿Estás en Linux con kernel >= 4.20?")
        sys.exit(1)

    encabezados = [
        "timestamp",
        "some_avg10", "some_avg60", "some_avg300", "some_total",
        "full_avg10", "full_avg60", "full_avg300", "full_total"
    ]

    archivo_nuevo = not os.path.exists(CSV_FILE)

    print(f"[*] Monitoreando PSI de memoria cada {INTERVALO_SEGUNDOS}s")
    print(f"[*] Guardando datos en: {CSV_FILE}")
    print(f"[*] Presiona Ctrl+C para detener\n")
    print(f"{'Hora':<12} {'some_avg10':>12} {'some_avg60':>12} {'full_avg10':>12} {'full_avg60':>12}")
    print("-" * 60)

    with open(CSV_FILE, "a", newline="") as csvfile:
        writer = csv.DictWriter(csvfile, fieldnames=encabezados)
        if archivo_nuevo:
            writer.writeheader()

        while running:
            try:
                datos = leer_psi()
                ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

                fila = {
                    "timestamp":    ts,
                    "some_avg10":   datos.get("some_avg10", 0.0),
                    "some_avg60":   datos.get("some_avg60", 0.0),
                    "some_avg300":  datos.get("some_avg300", 0.0),
                    "some_total":   datos.get("some_total", 0),
                    "full_avg10":   datos.get("full_avg10", 0.0),
                    "full_avg60":   datos.get("full_avg60", 0.0),
                    "full_avg300":  datos.get("full_avg300", 0.0),
                    "full_total":   datos.get("full_total", 0),
                }

                writer.writerow(fila)
                csvfile.flush()

                print(
                    f"{ts[11:]:<12} "
                    f"{fila['some_avg10']:>12.2f} "
                    f"{fila['some_avg60']:>12.2f} "
                    f"{fila['full_avg10']:>12.2f} "
                    f"{fila['full_avg60']:>12.2f}"
                )

                time.sleep(INTERVALO_SEGUNDOS)

            except Exception as e:
                print(f"[ERROR] {e}")
                time.sleep(INTERVALO_SEGUNDOS)

if __name__ == "__main__":
    main()
