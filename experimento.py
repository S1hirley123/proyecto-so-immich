#!/usr/bin/env python3
"""
experimento.py - Experimento controlado de presión de memoria
Proyecto 6 - Sistemas Operativos V Ciclo

EJECUTAR COMO ROOT: sudo python3 experimento.py

¿Qué hace?
  Aplica 5 niveles distintos de memory.high al contenedor immich_server,
  genera carga con fotos en cada nivel, mide PSI y working set durante
  30 segundos por nivel, luego genera 4 gráficas PNG para el informe.

Niveles del experimento:
  Nivel 1: sin límite (max)   → baseline, sin presión
  Nivel 2: 1500 MB            → holgado
  Nivel 3: 900 MB             → ajustado
  Nivel 4: 650 MB             → apretado (cerca del working set real)
  Nivel 5: 500 MB             → bajo presión (thrashing esperado)

Salidas:
  experimento_resultados.csv  → datos de todas las mediciones
  graficas/                   → 4 imágenes PNG para el informe
"""

import os
import sys
import csv
import time
import signal
import datetime
import subprocess

import matplotlib
matplotlib.use("Agg")          # sin pantalla (modo headless)
import matplotlib.pyplot as plt
import matplotlib.gridspec as gridspec
import pandas as pd

# ── Configuración ─────────────────────────────────────────────────────────────
PROYECTO_DIR     = "/home/shirley/proyecto-so"
CSV_RESULTADOS   = f"{PROYECTO_DIR}/experimento_resultados.csv"
GRAFICAS_DIR     = f"{PROYECTO_DIR}/graficas"
GENERAR_FOTOS    = f"{PROYECTO_DIR}/generar_fotos.py"
PSI_FILE         = "/proc/pressure/memory"

USUARIO_PODMAN   = "shirley"
CONTENEDOR       = "immich_server"

DURACION_SEG     = 30     # segundos de medición por nivel
FOTOS_POR_NIVEL  = 40     # fotos generadas durante cada nivel
INTERVALO_SEG    = 2      # intervalo entre muestras PSI

# Niveles: (etiqueta, MB o "max")
NIVELES = [
    ("sin_limite",  "max"),
    ("1500_MB",     1500),
    ("900_MB",       900),
    ("650_MB",       650),
    ("500_MB",       500),
]

running = True

def signal_handler(sig, frame):
    global running
    print("\n[!] Experimento interrumpido. Restaurando límite...")
    aplicar_limite("max")
    running = False

signal.signal(signal.SIGINT, signal_handler)


# ── Helpers de cgroup ─────────────────────────────────────────────────────────
def obtener_pid():
    try:
        out = subprocess.check_output(
            ["sudo", "-u", USUARIO_PODMAN, "podman", "inspect",
             CONTENEDOR, "--format", "{{.State.Pid}}"],
            text=True, stderr=subprocess.DEVNULL
        ).strip()
        return int(out) if out.isdigit() else None
    except Exception:
        return None

def obtener_ruta_memory_high():
    pid = obtener_pid()
    if not pid:
        return None
    try:
        with open(f"/proc/{pid}/cgroup") as f:
            for linea in f:
                if linea.startswith("0::"):
                    cgroup_rel = linea.strip().split("::")[1]
                    ruta = f"/sys/fs/cgroup{cgroup_rel}/memory.high"
                    if os.path.exists(ruta):
                        return ruta
    except Exception:
        pass
    return None

def aplicar_limite(valor_mb):
    ruta = obtener_ruta_memory_high()
    if not ruta:
        print("  [!] No se encontró memory.high, saltando...")
        return False
    try:
        if valor_mb == "max":
            open(ruta, "w").write("max")
            print(f"  [cgroup] memory.high → max (sin límite)")
        else:
            bytes_val = valor_mb * 1024 * 1024
            open(ruta, "w").write(str(bytes_val))
            print(f"  [cgroup] memory.high → {valor_mb} MB ({bytes_val} bytes)")
        return True
    except Exception as e:
        print(f"  [ERROR] Escribiendo memory.high: {e}")
        return False

def leer_memory_current():
    ruta = obtener_ruta_memory_high()
    if not ruta:
        return 0
    ruta_cur = ruta.replace("memory.high", "memory.current")
    try:
        return int(open(ruta_cur).read().strip()) // (1024 * 1024)
    except Exception:
        return 0


# ── Helpers PSI ───────────────────────────────────────────────────────────────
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

def leer_ram_sistema():
    datos = {}
    try:
        with open("/proc/meminfo") as f:
            for linea in f:
                p = linea.split()
                if len(p) >= 2:
                    datos[p[0].rstrip(":")] = int(p[1])
    except Exception:
        pass
    return {
        "disponible_mb": datos.get("MemAvailable", 0) // 1024,
        "swap_mb":       (datos.get("SwapTotal", 0) - datos.get("SwapFree", 0)) // 1024,
    }


# ── Fase de medición ──────────────────────────────────────────────────────────
def medir_nivel(etiqueta, limite_mb, writer, csvfile):
    print(f"\n{'='*60}")
    print(f"  NIVEL: {etiqueta}  |  Límite: {limite_mb} MB")
    print(f"{'='*60}")

    # Aplicar límite
    aplicar_limite(limite_mb)
    time.sleep(2)   # dar tiempo al kernel para estabilizar

    # Lanzar generador de carga en background como shirley
    proc_fotos = subprocess.Popen(
        ["sudo", "-u", USUARIO_PODMAN, "python3",
         GENERAR_FOTOS, str(FOTOS_POR_NIVEL)],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    print(f"  [carga] Generando {FOTOS_POR_NIVEL} fotos en background...")

    muestras = []
    t_inicio  = time.time()
    t_fin     = t_inicio + DURACION_SEG

    print(f"\n  {'Seg':>4} {'PSI some%':>10} {'PSI full%':>10} "
          f"{'Uso MB':>8} {'RAM disp MB':>12} {'Swap MB':>8}")
    print(f"  {'-'*58}")

    while time.time() < t_fin and running:
        psi   = leer_psi()
        ram   = leer_ram_sistema()
        uso   = leer_memory_current()
        seg   = int(time.time() - t_inicio)
        ts    = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        s10 = psi.get("some_avg10", 0.0)
        f10 = psi.get("full_avg10",  0.0)

        print(f"  {seg:>4} {s10:>10.2f} {f10:>10.2f} "
              f"{uso:>8} {ram['disponible_mb']:>12} {ram['swap_mb']:>8}")

        fila = {
            "timestamp":        ts,
            "nivel":            etiqueta,
            "limite_mb":        str(limite_mb),
            "segundo":          seg,
            "psi_some_avg10":   s10,
            "psi_some_avg60":   psi.get("some_avg60", 0.0),
            "psi_full_avg10":   f10,
            "psi_full_avg60":   psi.get("full_avg60",  0.0),
            "memoria_uso_mb":   uso,
            "ram_disponible_mb":ram["disponible_mb"],
            "swap_usado_mb":    ram["swap_mb"],
        }
        writer.writerow(fila)
        csvfile.flush()
        muestras.append(fila)

        time.sleep(INTERVALO_SEG)

    # Terminar generador de fotos
    try:
        proc_fotos.terminate()
        proc_fotos.wait(timeout=5)
    except Exception:
        pass

    # Resumen del nivel
    if muestras:
        psi_vals = [m["psi_some_avg10"] for m in muestras]
        uso_vals = [m["memoria_uso_mb"]  for m in muestras]
        print(f"\n  RESUMEN nivel {etiqueta}:")
        print(f"    PSI some_avg10 → min:{min(psi_vals):.2f}%  "
              f"max:{max(psi_vals):.2f}%  "
              f"prom:{sum(psi_vals)/len(psi_vals):.2f}%")
        print(f"    Uso RAM        → min:{min(uso_vals)} MB  "
              f"max:{max(uso_vals)} MB")

    return muestras


# ── Generación de gráficas ────────────────────────────────────────────────────
def generar_graficas():
    print("\n" + "="*60)
    print("  GENERANDO GRÁFICAS...")
    print("="*60)

    os.makedirs(GRAFICAS_DIR, exist_ok=True)

    try:
        df = pd.read_csv(CSV_RESULTADOS)
    except Exception as e:
        print(f"[ERROR] No se pudo leer el CSV: {e}")
        return

    niveles_orden = [n[0] for n in NIVELES]
    colores = ["#2ecc71", "#3498db", "#f39c12", "#e67e22", "#e74c3c"]

    # ── Gráfica 1: PSI some_avg10 por nivel (líneas de tiempo) ───────────────
    fig, ax = plt.subplots(figsize=(12, 5))
    for i, nivel in enumerate(niveles_orden):
        datos = df[df["nivel"] == nivel]
        if not datos.empty:
            ax.plot(datos["segundo"], datos["psi_some_avg10"],
                    label=nivel.replace("_", " "),
                    color=colores[i], linewidth=2, marker="o", markersize=3)
    ax.set_title("PSI some_avg10 (%) por nivel de memory.high\nProyecto SO #6 — Immich + Podman rootless",
                 fontsize=13, pad=12)
    ax.set_xlabel("Segundos transcurridos")
    ax.set_ylabel("PSI some avg10 (%)")
    ax.legend(loc="upper left")
    ax.grid(True, alpha=0.3)
    ax.axhline(y=5, color="red", linestyle="--", alpha=0.4, label="Umbral 5%")
    fig.tight_layout()
    ruta1 = f"{GRAFICAS_DIR}/1_psi_por_nivel.png"
    fig.savefig(ruta1, dpi=150)
    plt.close(fig)
    print(f"  [✓] {ruta1}")

    # ── Gráfica 2: PSI promedio por nivel (barras) ────────────────────────────
    resumen = df.groupby("nivel")["psi_some_avg10"].mean().reindex(niveles_orden)
    fig, ax = plt.subplots(figsize=(9, 5))
    bars = ax.bar(resumen.index, resumen.values,
                  color=colores[:len(resumen)], edgecolor="white", linewidth=0.8)
    for bar, val in zip(bars, resumen.values):
        ax.text(bar.get_x() + bar.get_width()/2, bar.get_height() + 0.05,
                f"{val:.2f}%", ha="center", va="bottom", fontsize=10, fontweight="bold")
    ax.set_title("PSI some_avg10 promedio por nivel de memory.high\nA mayor restricción → mayor presión",
                 fontsize=13, pad=12)
    ax.set_xlabel("Nivel de memory.high")
    ax.set_ylabel("PSI some_avg10 promedio (%)")
    ax.set_xticklabels([n.replace("_", "\n") for n in resumen.index], fontsize=9)
    ax.grid(True, axis="y", alpha=0.3)
    fig.tight_layout()
    ruta2 = f"{GRAFICAS_DIR}/2_psi_promedio_barras.png"
    fig.savefig(ruta2, dpi=150)
    plt.close(fig)
    print(f"  [✓] {ruta2}")

    # ── Gráfica 3: Uso de RAM (MB) por nivel ──────────────────────────────────
    fig, ax = plt.subplots(figsize=(12, 5))
    for i, nivel in enumerate(niveles_orden):
        datos = df[df["nivel"] == nivel]
        if not datos.empty:
            ax.plot(datos["segundo"], datos["memoria_uso_mb"],
                    label=nivel.replace("_", " "),
                    color=colores[i], linewidth=2)
    ax.set_title("Uso de RAM del contenedor immich_server por nivel\nProyecto SO #6",
                 fontsize=13, pad=12)
    ax.set_xlabel("Segundos transcurridos")
    ax.set_ylabel("RAM usada (MB)")
    ax.legend(loc="upper left")
    ax.grid(True, alpha=0.3)
    fig.tight_layout()
    ruta3 = f"{GRAFICAS_DIR}/3_ram_uso_por_nivel.png"
    fig.savefig(ruta3, dpi=150)
    plt.close(fig)
    print(f"  [✓] {ruta3}")

    # ── Gráfica 4: Panel completo (4 métricas combinadas) ─────────────────────
    fig = plt.figure(figsize=(14, 10))
    fig.suptitle("Análisis completo del experimento PSI\nProyecto 6 — Sistemas Operativos V Ciclo",
                 fontsize=14, fontweight="bold")
    gs = gridspec.GridSpec(2, 2, figure=fig, hspace=0.45, wspace=0.35)

    # Sub 1: PSI some por nivel
    ax1 = fig.add_subplot(gs[0, 0])
    for i, nivel in enumerate(niveles_orden):
        d = df[df["nivel"] == nivel]
        if not d.empty:
            ax1.plot(d["segundo"], d["psi_some_avg10"],
                     color=colores[i], label=nivel.replace("_"," "), linewidth=1.5)
    ax1.set_title("PSI some_avg10 por nivel")
    ax1.set_xlabel("Segundos")
    ax1.set_ylabel("PSI %")
    ax1.legend(fontsize=7)
    ax1.grid(True, alpha=0.3)

    # Sub 2: PSI full por nivel
    ax2 = fig.add_subplot(gs[0, 1])
    for i, nivel in enumerate(niveles_orden):
        d = df[df["nivel"] == nivel]
        if not d.empty:
            ax2.plot(d["segundo"], d["psi_full_avg10"],
                     color=colores[i], label=nivel.replace("_"," "), linewidth=1.5)
    ax2.set_title("PSI full_avg10 por nivel")
    ax2.set_xlabel("Segundos")
    ax2.set_ylabel("PSI %")
    ax2.legend(fontsize=7)
    ax2.grid(True, alpha=0.3)

    # Sub 3: RAM disponible
    ax3 = fig.add_subplot(gs[1, 0])
    for i, nivel in enumerate(niveles_orden):
        d = df[df["nivel"] == nivel]
        if not d.empty:
            ax3.plot(d["segundo"], d["ram_disponible_mb"],
                     color=colores[i], label=nivel.replace("_"," "), linewidth=1.5)
    ax3.set_title("RAM disponible del sistema")
    ax3.set_xlabel("Segundos")
    ax3.set_ylabel("MB disponibles")
    ax3.legend(fontsize=7)
    ax3.grid(True, alpha=0.3)

    # Sub 4: Barras de PSI promedio
    ax4 = fig.add_subplot(gs[1, 1])
    resumen2 = df.groupby("nivel")["psi_some_avg10"].agg(["mean","max"]).reindex(niveles_orden)
    x = range(len(resumen2))
    ax4.bar([i - 0.2 for i in x], resumen2["mean"], width=0.35,
            label="Promedio", color="#3498db", alpha=0.8)
    ax4.bar([i + 0.2 for i in x], resumen2["max"],  width=0.35,
            label="Máximo",   color="#e74c3c", alpha=0.8)
    ax4.set_title("PSI promedio vs máximo por nivel")
    ax4.set_xticks(list(x))
    ax4.set_xticklabels([n.replace("_","\n") for n in resumen2.index], fontsize=7)
    ax4.set_ylabel("PSI %")
    ax4.legend(fontsize=8)
    ax4.grid(True, axis="y", alpha=0.3)

    ruta4 = f"{GRAFICAS_DIR}/4_panel_completo.png"
    fig.savefig(ruta4, dpi=150)
    plt.close(fig)
    print(f"  [✓] {ruta4}")

    # Copiar gráficas a Windows para abrirlas fácil
    win_dir = "/mnt/c/Users/USER/Desktop/graficas_so"
    try:
        os.makedirs(win_dir, exist_ok=True)
        import shutil
        for png in [ruta1, ruta2, ruta3, ruta4]:
            shutil.copy(png, win_dir)
        print(f"\n  [✓] Gráficas copiadas al escritorio Windows: graficas_so/")
    except Exception:
        pass


# ── Main ──────────────────────────────────────────────────────────────────────
def main():
    if os.geteuid() != 0:
        print("[ERROR] Ejecuta como root:")
        print("        sudo python3 experimento.py")
        sys.exit(1)

    print("\n" + "="*60)
    print("  EXPERIMENTO CONTROLADO DE MEMORIA PSI")
    print("  Proyecto 6 — Sistemas Operativos V Ciclo")
    print("="*60)
    print(f"  Niveles     : {len(NIVELES)}")
    print(f"  Duración    : {DURACION_SEG}s por nivel")
    print(f"  Fotos/nivel : {FOTOS_POR_NIVEL}")
    print(f"  Total       : ~{len(NIVELES) * DURACION_SEG // 60} minutos")
    print(f"  CSV salida  : {CSV_RESULTADOS}")
    print(f"  Gráficas    : {GRAFICAS_DIR}/")
    print(f"\n  Ctrl+C para detener en cualquier momento\n")

    encabezados = [
        "timestamp", "nivel", "limite_mb", "segundo",
        "psi_some_avg10", "psi_some_avg60",
        "psi_full_avg10",  "psi_full_avg60",
        "memoria_uso_mb", "ram_disponible_mb", "swap_usado_mb",
    ]

    with open(CSV_RESULTADOS, "w", newline="") as csvfile:
        writer = csv.DictWriter(csvfile, fieldnames=encabezados)
        writer.writeheader()

        for etiqueta, limite_mb in NIVELES:
            if not running:
                break
            medir_nivel(etiqueta, limite_mb, writer, csvfile)
            # Pausa entre niveles para que el sistema se estabilice
            if running:
                print(f"\n  [*] Pausa 5s antes del siguiente nivel...")
                time.sleep(5)

    # Restaurar sin límite al terminar
    print("\n[*] Restaurando memory.high a max...")
    aplicar_limite("max")

    # Generar gráficas
    generar_graficas()

    print("\n" + "="*60)
    print("  EXPERIMENTO COMPLETADO")
    print("="*60)
    print(f"  Datos    : {CSV_RESULTADOS}")
    print(f"  Gráficas : {GRAFICAS_DIR}/")
    print(f"  Windows  : C:\\Users\\USER\\Desktop\\graficas_so\\")
    print("\n  Archivos generados:")
    print("    1_psi_por_nivel.png      → PSI en el tiempo por nivel")
    print("    2_psi_promedio_barras.png → comparación entre niveles")
    print("    3_ram_uso_por_nivel.png  → uso de RAM por nivel")
    print("    4_panel_completo.png     → resumen de 4 métricas")


if __name__ == "__main__":
    main()
