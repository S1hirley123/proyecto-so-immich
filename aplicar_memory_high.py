#!/usr/bin/env python3
"""
aplicar_memory_high.py - Controlador de memory.high basado en PSI
Proyecto 6 - Sistemas Operativos V Ciclo

EJECUTAR COMO ROOT: sudo python3 aplicar_memory_high.py

¿Qué hace?
  Lee el PSI de /proc/pressure/memory cada 3 segundos y ajusta
  automáticamente el límite memory.high del contenedor immich_server
  en el cgroup del kernel, sin reiniciar el contenedor.

Lógica de control:
  PSI some_avg10 > 15%  → REDUCIR memory.high  (sistema bajo presión)
  PSI some_avg10 < 3%   → AUMENTAR memory.high  (hay margen disponible)
  Entre 3% y 15%        → MANTENER (zona estable)

¿Por qué memory.high y no memory.max?
  memory.max  → límite DURO: el kernel mata el proceso si lo supera (OOM)
  memory.high → límite SUAVE: el kernel frena y compacta memoria primero
  Para el experimento de SO, memory.high es más educativo porque permite
  observar cómo el kernel reacciona sin matar los procesos.

Uso:
  sudo python3 aplicar_memory_high.py              # modo automático
  sudo python3 aplicar_memory_high.py --limite 600 # fija 600 MB y sale
"""

import os
import sys
import time
import datetime
import subprocess
import csv
import signal

# ── Configuración ─────────────────────────────────────────────────────────────
CONTENEDOR       = "immich_server"
PSI_FILE         = "/proc/pressure/memory"
CSV_FILE         = "/home/shirley/proyecto-so/memory_high_log.csv"
INTERVALO_SEG    = 3        # cada cuántos segundos evaluar

LIMITE_MIN_MB    = 400      # nunca bajar de 400 MB (evita OOM)
LIMITE_MAX_MB    = 3000     # máximo que asignamos
PASO_MB          = 100      # cuánto subir/bajar en cada ajuste

PSI_UMBRAL_ALTO  = 15.0     # % → reducir límite
PSI_UMBRAL_BAJO  =  3.0     # % → aumentar límite

running = True

def signal_handler(sig, frame):
    global running
    print("\n[!] Deteniendo. Restaurando memory.high a 'max'...")
    ruta = obtener_ruta_memory_high(CONTENEDOR)
    if ruta:
        escribir_memory_high(ruta, "max")
        print(f"    memory.high restaurado a: max (sin límite)")
    print(f"    Log guardado en: {CSV_FILE}")
    running = False

signal.signal(signal.SIGINT, signal_handler)


# ── Cgroup helpers ────────────────────────────────────────────────────────────
def obtener_pid_host(nombre_contenedor):
    """
    Obtiene el PID del proceso principal del contenedor en el host.
    Prueba primero como usuario actual, luego como 'shirley' si falla
    (necesario cuando el script corre como root pero los contenedores
    son de un usuario rootless).
    """
    for usuario in [None, "shirley"]:
        try:
            cmd = ["podman", "inspect", nombre_contenedor,
                   "--format", "{{.State.Pid}}"]
            if usuario:
                cmd = ["sudo", "-u", usuario] + cmd
            out = subprocess.check_output(
                cmd, text=True, stderr=subprocess.DEVNULL
            ).strip()
            if out.isdigit() and int(out) > 0:
                return int(out)
        except Exception:
            continue
    return None

def obtener_ruta_memory_high(nombre_contenedor):
    """
    Construye la ruta al archivo memory.high del cgroup del contenedor.
    Lee /proc/[PID]/cgroup → obtiene ruta relativa → monta sobre /sys/fs/cgroup.

    En Podman rootless + cgroup v2, el proceso del contenedor está en:
      /sys/fs/cgroup/<cgroup_rel>/memory.high
    donde cgroup_rel viene de la línea '0::' en /proc/[PID]/cgroup.
    """
    pid = obtener_pid_host(nombre_contenedor)
    if not pid:
        print(f"[ERROR] No se encontró PID para {nombre_contenedor}")
        return None
    try:
        with open(f"/proc/{pid}/cgroup") as f:
            for linea in f:
                if linea.startswith("0::"):
                    cgroup_rel = linea.strip().split("::")[1]
                    # La ruta del proceso incluye /container al final
                    # memory.high está directamente en esa ruta
                    ruta = f"/sys/fs/cgroup{cgroup_rel}/memory.high"
                    if os.path.exists(ruta):
                        return ruta
    except Exception as e:
        print(f"[ERROR] Leyendo cgroup de PID {pid}: {e}")
    return None

def leer_memory_high(ruta):
    """Lee el valor actual de memory.high. Devuelve int en bytes o 'max'."""
    try:
        val = open(ruta).read().strip()
        return val if val == "max" else int(val)
    except Exception:
        return "max"

def escribir_memory_high(ruta, valor):
    """
    Escribe un nuevo valor en memory.high.
    valor puede ser int (bytes) o la cadena 'max'.
    """
    try:
        with open(ruta, "w") as f:
            f.write(str(valor))
        return True
    except PermissionError:
        print("[ERROR] Sin permisos para escribir en cgroup. Ejecuta como root.")
        return False
    except Exception as e:
        print(f"[ERROR] Escribiendo memory.high: {e}")
        return False

def leer_memory_current(ruta_high):
    """Lee el uso actual de memoria del contenedor."""
    ruta_cur = ruta_high.replace("memory.high", "memory.current")
    try:
        return int(open(ruta_cur).read().strip())
    except Exception:
        return 0


# ── PSI helper ────────────────────────────────────────────────────────────────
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


# ── Lógica de control ─────────────────────────────────────────────────────────
def decidir_accion(psi_some_avg10, limite_actual_mb):
    """
    Devuelve (nueva_accion, nuevo_limite_mb).
    Acciones: 'REDUCIR', 'AUMENTAR', 'MANTENER'
    """
    if psi_some_avg10 > PSI_UMBRAL_ALTO:
        nuevo = max(LIMITE_MIN_MB, limite_actual_mb - PASO_MB)
        return "REDUCIR", nuevo
    elif psi_some_avg10 < PSI_UMBRAL_BAJO:
        nuevo = min(LIMITE_MAX_MB, limite_actual_mb + PASO_MB)
        return "AUMENTAR", nuevo
    return "MANTENER", limite_actual_mb


# ── Main ──────────────────────────────────────────────────────────────────────
def main():
    # Modo fijo: --limite N
    if "--limite" in sys.argv:
        idx = sys.argv.index("--limite")
        mb  = int(sys.argv[idx + 1])
        ruta = obtener_ruta_memory_high(CONTENEDOR)
        if ruta:
            escribir_memory_high(ruta, mb * 1024 * 1024)
            print(f"[✓] memory.high fijado a {mb} MB en {ruta}")
        return

    if os.geteuid() != 0:
        print("[ERROR] Este script necesita ejecutarse como root:")
        print("        sudo python3 aplicar_memory_high.py")
        sys.exit(1)

    print("=" * 65)
    print("  CONTROLADOR memory.high — Proyecto SO #6")
    print("=" * 65)

    ruta_high = obtener_ruta_memory_high(CONTENEDOR)
    if not ruta_high:
        print(f"[ERROR] No se encontró memory.high para {CONTENEDOR}")
        sys.exit(1)

    print(f"  Contenedor   : {CONTENEDOR}")
    print(f"  Cgroup       : .../{os.path.basename(os.path.dirname(ruta_high))}/memory.high")
    print(f"  Límite mín   : {LIMITE_MIN_MB} MB")
    print(f"  Límite máx   : {LIMITE_MAX_MB} MB")
    print(f"  Paso ajuste  : {PASO_MB} MB")
    print(f"  PSI alto     : >{PSI_UMBRAL_ALTO}% → reducir límite")
    print(f"  PSI bajo     : <{PSI_UMBRAL_BAJO}% → aumentar límite")
    print(f"  CSV          : {CSV_FILE}")
    print(f"  Ctrl+C para detener y restaurar límite\n")

    encabezados = [
        "timestamp", "psi_some_avg10", "psi_full_avg10",
        "memory_high_mb", "memory_current_mb", "accion"
    ]
    archivo_nuevo = not os.path.exists(CSV_FILE)

    # Estado inicial
    val_actual = leer_memory_high(ruta_high)
    if val_actual == "max":
        limite_mb = LIMITE_MAX_MB   # empezamos desde el máximo definido
        escribir_memory_high(ruta_high, limite_mb * 1024 * 1024)
        print(f"[*] Límite inicial: {limite_mb} MB (era 'max')\n")
    else:
        limite_mb = val_actual // (1024 * 1024)
        print(f"[*] Límite inicial detectado: {limite_mb} MB\n")

    print(f"{'Hora':<10} {'PSI some%':>10} {'PSI full%':>10} "
          f"{'Limit MB':>9} {'Uso MB':>8} {'Acción':<12}")
    print("-" * 65)

    with open(CSV_FILE, "a", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=encabezados)
        if archivo_nuevo:
            writer.writeheader()

        while running:
            try:
                psi     = leer_psi()
                psi_s10 = psi.get("some_avg10", 0.0)
                psi_f10 = psi.get("full_avg10",  0.0)
                uso_b   = leer_memory_current(ruta_high)
                uso_mb  = uso_b // (1024 * 1024)
                ts      = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

                accion, nuevo_limite_mb = decidir_accion(psi_s10, limite_mb)

                if accion != "MANTENER" and nuevo_limite_mb != limite_mb:
                    escribir_memory_high(ruta_high, nuevo_limite_mb * 1024 * 1024)
                    limite_mb = nuevo_limite_mb

                COLOR = {
                    "REDUCIR":  "\033[31m",   # rojo
                    "AUMENTAR": "\033[32m",   # verde
                    "MANTENER": "\033[36m",   # cyan
                }
                RESET = "\033[0m"
                c = COLOR.get(accion, "")

                print(
                    f"{ts[11:19]:<10} "
                    f"{psi_s10:>10.2f} "
                    f"{psi_f10:>10.2f} "
                    f"{limite_mb:>9} "
                    f"{uso_mb:>8} "
                    f"{c}{accion:<12}{RESET}"
                )

                writer.writerow({
                    "timestamp":        ts,
                    "psi_some_avg10":   psi_s10,
                    "psi_full_avg10":   psi_f10,
                    "memory_high_mb":   limite_mb,
                    "memory_current_mb":uso_mb,
                    "accion":           accion,
                })
                f.flush()

                time.sleep(INTERVALO_SEG)

            except Exception as e:
                print(f"[ERROR] {e}")
                time.sleep(INTERVALO_SEG)


if __name__ == "__main__":
    main()
