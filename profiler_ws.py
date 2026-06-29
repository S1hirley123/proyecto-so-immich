#!/usr/bin/env python3
"""
profiler_ws.py - Perfilador de Working Set para contenedores Immich
Proyecto 6 - Sistemas Operativos V Ciclo

¿Qué es el Working Set?
  La cantidad de RAM que un proceso necesita ACTIVAMENTE en un momento dado.
  Si el sistema no puede proveerlo, ocurre thrashing (intercambio excesivo).

¿Qué mide este script?
  - RAM usada por cada contenedor (VmRSS via podman stats)
  - RAM total del sistema (/proc/meminfo)
  - Presión de memoria PSI (/proc/pressure/memory)
  - Detecta automáticamente si hay riesgo de thrashing

Salida: working_set.csv con una fila por segundo
"""

import csv
import time
import datetime
import subprocess
import signal
import sys
import os

CSV_FILE     = "/home/shirley/proyecto-so/working_set.csv"
PSI_FILE     = "/proc/pressure/memory"
MEMINFO_FILE = "/proc/meminfo"
INTERVALO    = 1  # segundos entre muestras

CONTENEDORES = [
    "immich_server",
    "immich_machine_learning",
    "immich_postgres",
    "immich_redis",
]

UMBRAL_THRASHING_PSI  = 5.0   # % PSI some_avg10 → alerta de presión
UMBRAL_RAM_LIBRE_MB   = 500   # MB libres mínimos antes de alertar

running = True

def signal_handler(sig, frame):
    global running
    print("\n[!] Deteniendo profiler. Datos en:", CSV_FILE)
    running = False

signal.signal(signal.SIGINT, signal_handler)


# ── Lectura de /proc/meminfo ──────────────────────────────────────────────────
def leer_meminfo():
    datos = {}
    with open(MEMINFO_FILE) as f:
        for linea in f:
            partes = linea.split()
            if len(partes) >= 2:
                clave = partes[0].rstrip(":")
                valor = int(partes[1])          # siempre en kB
                datos[clave] = valor
    return {
        "mem_total_mb":     datos.get("MemTotal",     0) // 1024,
        "mem_libre_mb":     datos.get("MemFree",      0) // 1024,
        "mem_disponible_mb":datos.get("MemAvailable", 0) // 1024,
        "swap_total_mb":    datos.get("SwapTotal",    0) // 1024,
        "swap_usado_mb":   (datos.get("SwapTotal",    0)
                          - datos.get("SwapFree",     0)) // 1024,
        "cache_mb":         datos.get("Cached",       0) // 1024,
    }


# ── Lectura de PSI ────────────────────────────────────────────────────────────
def leer_psi():
    resultado = {}
    try:
        with open(PSI_FILE) as f:
            for linea in f:
                partes = linea.split()
                tipo = partes[0]
                for campo in partes[1:]:
                    k, v = campo.split("=")
                    resultado[f"{tipo}_{k}"] = (
                        float(v) if k != "total" else int(v)
                    )
    except Exception:
        pass
    return resultado


# ── Lectura de podman stats ───────────────────────────────────────────────────
def leer_stats_contenedores():
    """
    Ejecuta 'podman stats --no-stream' y parsea la RAM de cada contenedor.
    Devuelve dict: {nombre: {"ram_mb": float, "ram_limite_mb": float, "ram_pct": float}}
    """
    resultado = {c: {"ram_mb": 0.0, "ram_limite_mb": 0.0, "ram_pct": 0.0}
                 for c in CONTENEDORES}
    try:
        out = subprocess.check_output(
            ["podman", "stats", "--no-stream",
             "--format", "{{.Name}},{{.MemUsage}},{{.MemPerc}}"],
            stderr=subprocess.DEVNULL, text=True
        )
        for linea in out.strip().splitlines():
            partes = linea.split(",")
            if len(partes) < 3:
                continue
            nombre = partes[0].strip()
            if nombre not in resultado:
                continue

            # MemUsage viene como "243.1MB / 8.213GB"
            uso_str = partes[1].strip()
            ram_mb  = parsear_bytes_a_mb(uso_str.split("/")[0].strip())
            lim_mb  = parsear_bytes_a_mb(uso_str.split("/")[1].strip())

            # MemPerc viene como "2.96%"
            pct = float(partes[2].strip().replace("%", ""))

            resultado[nombre] = {
                "ram_mb":         ram_mb,
                "ram_limite_mb":  lim_mb,
                "ram_pct":        pct,
            }
    except Exception as e:
        pass
    return resultado


def parsear_bytes_a_mb(texto):
    """Convierte '243.1MB', '1.2GB', '512kB' → float en MB."""
    texto = texto.strip()
    try:
        if texto.endswith("GB"):
            return float(texto[:-2]) * 1024
        elif texto.endswith("MB"):
            return float(texto[:-2])
        elif texto.lower().endswith("kb"):
            return float(texto[:-2]) / 1024
        elif texto.endswith("B"):
            return float(texto[:-1]) / (1024 * 1024)
        return float(texto)
    except Exception:
        return 0.0


# ── Detector de thrashing ─────────────────────────────────────────────────────
def detectar_thrashing(psi, meminfo):
    """
    Heurística de thrashing:
      - PSI some_avg10 > umbral  (tareas bloqueadas esperando RAM)
      - RAM disponible < umbral  (sistema casi sin memoria libre)
    """
    psi_some = psi.get("some_avg10", 0.0)
    ram_disp = meminfo.get("mem_disponible_mb", 9999)
    swap_uso = meminfo.get("swap_usado_mb", 0)

    if psi_some >= UMBRAL_THRASHING_PSI and ram_disp < UMBRAL_RAM_LIBRE_MB:
        return "THRASHING"
    elif psi_some >= UMBRAL_THRASHING_PSI:
        return "PRESION_ALTA"
    elif ram_disp < UMBRAL_RAM_LIBRE_MB:
        return "RAM_BAJA"
    elif swap_uso > 100:
        return "SWAP_ACTIVO"
    return "NORMAL"


# ── Main ──────────────────────────────────────────────────────────────────────
def main():
    encabezados = [
        "timestamp",
        # Sistema global
        "mem_total_mb", "mem_disponible_mb", "swap_usado_mb", "cache_mb",
        # PSI
        "psi_some_avg10", "psi_some_avg60", "psi_full_avg10", "psi_full_avg60",
        "psi_some_total",
        # Working set por contenedor
        "ws_server_mb", "ws_ml_mb", "ws_postgres_mb", "ws_redis_mb",
        "ws_total_mb",
        # Estado
        "estado",
    ]

    archivo_nuevo = not os.path.exists(CSV_FILE)

    print("=" * 65)
    print("  PERFILADOR DE WORKING SET — Proyecto SO #6")
    print("=" * 65)
    print(f"  CSV de salida : {CSV_FILE}")
    print(f"  Intervalo     : {INTERVALO}s")
    print(f"  Umbral PSI    : {UMBRAL_THRASHING_PSI}%")
    print(f"  Umbral RAM    : {UMBRAL_RAM_LIBRE_MB} MB libres")
    print(f"  Ctrl+C para detener\n")
    print(f"{'Hora':<10} {'Disp MB':>8} {'PSI%':>7} "
          f"{'Server':>8} {'ML':>8} {'PG':>8} {'Redis':>7} "
          f"{'Total':>8} {'Estado':<15}")
    print("-" * 85)

    with open(CSV_FILE, "a", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=encabezados)
        if archivo_nuevo:
            writer.writeheader()

        while running:
            try:
                ts      = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                mem     = leer_meminfo()
                psi     = leer_psi()
                stats   = leer_stats_contenedores()
                estado  = detectar_thrashing(psi, mem)

                ws_server   = stats["immich_server"]["ram_mb"]
                ws_ml       = stats["immich_machine_learning"]["ram_mb"]
                ws_postgres = stats["immich_postgres"]["ram_mb"]
                ws_redis    = stats["immich_redis"]["ram_mb"]
                ws_total    = ws_server + ws_ml + ws_postgres + ws_redis

                fila = {
                    "timestamp":        ts,
                    "mem_total_mb":     mem["mem_total_mb"],
                    "mem_disponible_mb":mem["mem_disponible_mb"],
                    "swap_usado_mb":    mem["swap_usado_mb"],
                    "cache_mb":         mem["cache_mb"],
                    "psi_some_avg10":   psi.get("some_avg10", 0.0),
                    "psi_some_avg60":   psi.get("some_avg60", 0.0),
                    "psi_full_avg10":   psi.get("full_avg10", 0.0),
                    "psi_full_avg60":   psi.get("full_avg60", 0.0),
                    "psi_some_total":   psi.get("some_total", 0),
                    "ws_server_mb":     round(ws_server,   1),
                    "ws_ml_mb":         round(ws_ml,       1),
                    "ws_postgres_mb":   round(ws_postgres, 1),
                    "ws_redis_mb":      round(ws_redis,    1),
                    "ws_total_mb":      round(ws_total,    1),
                    "estado":           estado,
                }

                writer.writerow(fila)
                f.flush()

                # Color en terminal según estado
                COLOR = {
                    "NORMAL":       "\033[32m",   # verde
                    "SWAP_ACTIVO":  "\033[33m",   # amarillo
                    "RAM_BAJA":     "\033[33m",   # amarillo
                    "PRESION_ALTA": "\033[31m",   # rojo
                    "THRASHING":    "\033[1;31m", # rojo negrita
                }
                RESET = "\033[0m"
                color = COLOR.get(estado, "")

                print(
                    f"{ts[11:19]:<10} "
                    f"{mem['mem_disponible_mb']:>8} "
                    f"{psi.get('some_avg10',0):>7.2f} "
                    f"{ws_server:>8.1f} "
                    f"{ws_ml:>8.1f} "
                    f"{ws_postgres:>8.1f} "
                    f"{ws_redis:>7.1f} "
                    f"{ws_total:>8.1f} "
                    f"{color}{estado:<15}{RESET}"
                )

                time.sleep(INTERVALO)

            except Exception as e:
                print(f"[ERROR] {e}")
                time.sleep(INTERVALO)


if __name__ == "__main__":
    main()
