#!/usr/bin/env python3
"""
Experimento PSI en AWS EC2
Aplica memory.high al contenedor immich_server_new y mide presion de memoria.
"""
import subprocess, time, os, csv
from datetime import datetime
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.gridspec as gridspec

CONTAINER   = "immich_server_new"
DIRECTORIO  = "/home/ubuntu/experimento-psi"
GRAFICAS    = "/home/ubuntu/experimento-psi/graficas"
FOTOS_DIR   = "/mnt/fotos-immich"

NIVELES = [
    ("Sin limite",  "max"),
    ("700 MB",      str(700  * 1024 * 1024)),
    ("550 MB",      str(550  * 1024 * 1024)),
    ("450 MB",      str(450  * 1024 * 1024)),
    ("350 MB",      str(350  * 1024 * 1024)),
]

DURACION = 30   # segundos por nivel
INTERVALO = 2   # segundos entre mediciones

os.makedirs(GRAFICAS, exist_ok=True)

# ── Utilidades ──────────────────────────────────────────────────────────────

def obtener_cgroup_path():
    pid = subprocess.check_output(
        ["sudo", "docker", "inspect", CONTAINER, "--format", "{{.State.Pid}}"],
        text=True
    ).strip()
    with open(f"/proc/{pid}/cgroup") as f:
        for linea in f:
            if linea.startswith("0::"):
                rel = linea.strip().split("::")[1]
                return f"/sys/fs/cgroup{rel}/memory.high"
    raise RuntimeError("No se encontro cgroup v2 para el contenedor")

def aplicar_limite(ruta, valor):
    subprocess.run(["sudo", "tee", ruta], input=valor + "\n", text=True,
                   capture_output=True)

def leer_psi():
    some = full = 0.0
    with open("/proc/pressure/memory") as f:
        for linea in f:
            partes = linea.split()
            for campo in partes[1:]:
                k, v = campo.split("=")
                if k == "avg10":
                    if partes[0] == "some": some = float(v)
                    if partes[0] == "full": full = float(v)
    return some, full

def leer_ram_mb():
    datos = {}
    with open("/proc/meminfo") as f:
        for linea in f:
            p = linea.split()
            if len(p) >= 2:
                datos[p[0].rstrip(":")] = int(p[1])
    total = datos.get("MemTotal", 0) // 1024
    disp  = datos.get("MemAvailable", 0) // 1024
    return total, total - disp, disp

def generar_carga():
    """Genera fotos nuevas para que Immich las indexe (carga de memoria)."""
    script = f"""
import os, random
from PIL import Image, ImageDraw
os.makedirs("{FOTOS_DIR}", exist_ok=True)
existentes = len([f for f in os.listdir("{FOTOS_DIR}") if f.endswith(".jpg")])
for i in range(existentes, existentes + 30):
    img = Image.new("RGB", (1920, 1080),
        color=(random.randint(0,255), random.randint(0,255), random.randint(0,255)))
    draw = ImageDraw.Draw(img)
    for _ in range(20):
        x = random.randint(0,1920); y = random.randint(0,1080)
        draw.ellipse([x-50,y-50,x+50,y+50],
            fill=(random.randint(0,255),random.randint(0,255),random.randint(0,255)))
    img.save(f"{FOTOS_DIR}/foto_{{i:04d}}.jpg", quality=95)
print(f"Generadas 30 fotos en {FOTOS_DIR}")
"""
    subprocess.Popen(["python3", "-c", script])

# ── Experimento principal ────────────────────────────────────────────────────

def main():
    print("=" * 60)
    print("  EXPERIMENTO PSI — AWS EC2")
    print(f"  Contenedor: {CONTAINER}")
    print(f"  Inicio: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print("=" * 60)

    cgroup_path = obtener_cgroup_path()
    print(f"\n[OK] cgroup memory.high: {cgroup_path}")

    resultados = []   # (nivel_nombre, lista_some, lista_full, lista_ram_usada)
    csv_filas  = []

    for nombre, valor in NIVELES:
        print(f"\n{'─'*50}")
        print(f"  Nivel: {nombre}  (memory.high = {valor})")
        print(f"{'─'*50}")

        aplicar_limite(cgroup_path, valor)
        print(f"  [OK] Limite aplicado")

        generar_carga()
        print(f"  [OK] Carga de fotos iniciada")
        time.sleep(3)

        somes, fulls, rams = [], [], []
        t0 = time.time()
        medicion = 0

        while time.time() - t0 < DURACION:
            some, full = leer_psi()
            total, usada, disp = leer_ram_mb()
            somes.append(some)
            fulls.append(full)
            rams.append(usada)
            medicion += 1
            ts = datetime.now().strftime("%H:%M:%S")
            print(f"  [{ts}] PSI some={some:.2f}%  full={full:.2f}%  RAM usada={usada} MB")
            csv_filas.append({
                "nivel": nombre,
                "ts": ts,
                "psi_some": some,
                "psi_full": full,
                "ram_usada_mb": usada,
                "ram_total_mb": total,
            })
            time.sleep(INTERVALO)

        avg_some = sum(somes) / len(somes)
        avg_full = sum(fulls) / len(fulls)
        print(f"\n  PROMEDIO PSI some={avg_some:.2f}%  full={avg_full:.2f}%")
        resultados.append((nombre, somes, fulls, rams))

    # Restaurar sin limite
    aplicar_limite(cgroup_path, "max")
    print("\n[OK] memory.high restaurado a max (sin limite)")

    # ── Guardar CSV ────────────────────────────────────────────────────────
    csv_path = f"{DIRECTORIO}/resultados_psi.csv"
    with open(csv_path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["nivel","ts","psi_some","psi_full","ram_usada_mb","ram_total_mb"])
        w.writeheader()
        w.writerows(csv_filas)
    print(f"\n[OK] CSV guardado: {csv_path}")

    # ── Gráficas ───────────────────────────────────────────────────────────
    colores = ["#58a6ff","#3fb950","#d29922","#f85149","#a371f7"]

    # Gráfica 1: PSI Some por nivel (línea de tiempo)
    fig, ax = plt.subplots(figsize=(12, 5))
    fig.patch.set_facecolor("#0d1117")
    ax.set_facecolor("#161b22")
    for i, (nombre, somes, fulls, _) in enumerate(resultados):
        ax.plot(range(len(somes)), somes, label=nombre, color=colores[i], linewidth=2)
    ax.set_title("PSI some_avg10 por Nivel de memory.high", color="#e6edf3", fontsize=13, fontweight="bold")
    ax.set_xlabel("Medición (cada 2s)", color="#8b949e")
    ax.set_ylabel("PSI some_avg10 (%)", color="#8b949e")
    ax.tick_params(colors="#8b949e")
    ax.legend(facecolor="#21262d", labelcolor="#e6edf3", framealpha=0.8)
    ax.grid(color="#21262d", linestyle="--", alpha=0.6)
    for spine in ax.spines.values(): spine.set_color("#30363d")
    plt.tight_layout()
    plt.savefig(f"{GRAFICAS}/1_psi_some_por_nivel.png", dpi=120, facecolor="#0d1117")
    plt.close()

    # Gráfica 2: PSI Full por nivel
    fig, ax = plt.subplots(figsize=(12, 5))
    fig.patch.set_facecolor("#0d1117")
    ax.set_facecolor("#161b22")
    for i, (nombre, somes, fulls, _) in enumerate(resultados):
        ax.plot(range(len(fulls)), fulls, label=nombre, color=colores[i], linewidth=2)
    ax.set_title("PSI full_avg10 por Nivel de memory.high", color="#e6edf3", fontsize=13, fontweight="bold")
    ax.set_xlabel("Medición (cada 2s)", color="#8b949e")
    ax.set_ylabel("PSI full_avg10 (%)", color="#8b949e")
    ax.tick_params(colors="#8b949e")
    ax.legend(facecolor="#21262d", labelcolor="#e6edf3", framealpha=0.8)
    ax.grid(color="#21262d", linestyle="--", alpha=0.6)
    for spine in ax.spines.values(): spine.set_color("#30363d")
    plt.tight_layout()
    plt.savefig(f"{GRAFICAS}/2_psi_full_por_nivel.png", dpi=120, facecolor="#0d1117")
    plt.close()

    # Gráfica 3: Promedio PSI Some por nivel (barras)
    nombres   = [r[0] for r in resultados]
    avg_somes = [sum(r[1])/len(r[1]) for r in resultados]
    avg_fulls = [sum(r[2])/len(r[2]) for r in resultados]
    x = range(len(nombres))
    fig, ax = plt.subplots(figsize=(10, 5))
    fig.patch.set_facecolor("#0d1117")
    ax.set_facecolor("#161b22")
    bars1 = ax.bar([i - 0.2 for i in x], avg_somes, width=0.4, label="PSI some avg", color="#58a6ff")
    bars2 = ax.bar([i + 0.2 for i in x], avg_fulls, width=0.4, label="PSI full avg", color="#f85149")
    ax.set_title("Promedio PSI por Nivel de Restriccion de Memoria", color="#e6edf3", fontsize=13, fontweight="bold")
    ax.set_xticks(list(x))
    ax.set_xticklabels(nombres, color="#8b949e", rotation=15)
    ax.set_ylabel("PSI promedio (%)", color="#8b949e")
    ax.tick_params(colors="#8b949e")
    ax.legend(facecolor="#21262d", labelcolor="#e6edf3", framealpha=0.8)
    ax.grid(axis="y", color="#21262d", linestyle="--", alpha=0.6)
    for spine in ax.spines.values(): spine.set_color("#30363d")
    for bar in bars1:
        if bar.get_height() > 0:
            ax.text(bar.get_x()+bar.get_width()/2, bar.get_height()+0.01, f"{bar.get_height():.2f}%",
                    ha="center", va="bottom", fontsize=8, color="#8b949e")
    plt.tight_layout()
    plt.savefig(f"{GRAFICAS}/3_promedio_psi_barras.png", dpi=120, facecolor="#0d1117")
    plt.close()

    # Gráfica 4: RAM usada por nivel
    fig, ax = plt.subplots(figsize=(12, 5))
    fig.patch.set_facecolor("#0d1117")
    ax.set_facecolor("#161b22")
    for i, (nombre, _, _, rams) in enumerate(resultados):
        ax.plot(range(len(rams)), rams, label=nombre, color=colores[i], linewidth=2)
    ax.set_title("RAM del Sistema Usada por Nivel de memory.high", color="#e6edf3", fontsize=13, fontweight="bold")
    ax.set_xlabel("Medición (cada 2s)", color="#8b949e")
    ax.set_ylabel("RAM usada (MB)", color="#8b949e")
    ax.tick_params(colors="#8b949e")
    ax.legend(facecolor="#21262d", labelcolor="#e6edf3", framealpha=0.8)
    ax.grid(color="#21262d", linestyle="--", alpha=0.6)
    for spine in ax.spines.values(): spine.set_color("#30363d")
    plt.tight_layout()
    plt.savefig(f"{GRAFICAS}/4_ram_usada_por_nivel.png", dpi=120, facecolor="#0d1117")
    plt.close()

    print(f"\n[OK] 4 graficas guardadas en {GRAFICAS}/")
    print("\n" + "=" * 60)
    print("  EXPERIMENTO COMPLETADO")
    print("=" * 60)

if __name__ == "__main__":
    main()
