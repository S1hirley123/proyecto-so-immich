import asyncio
import json
import subprocess
import time
from datetime import datetime
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Request
from fastapi.responses import HTMLResponse, JSONResponse

app = FastAPI()
clients = {}   # websocket → correo
SESSION_TOKEN = "psi-dashboard-2025"
MAX_PSI_SESION = 0.0
INICIO_SERVIDOR = time.time()

# ── Métricas del sistema ──────────────────────────────────────────────────────

def leer_psi():
    try:
        some, full = 0.0, 0.0
        with open("/proc/pressure/memory") as f:
            for linea in f:
                partes = linea.split()
                for campo in partes[1:]:
                    k, v = campo.split("=")
                    if k == "avg10":
                        if partes[0] == "some": some = float(v)
                        if partes[0] == "full": full = float(v)
        return some, full
    except:
        return 0.0, 0.0

def leer_ram():
    try:
        datos = {}
        with open("/proc/meminfo") as f:
            for linea in f:
                p = linea.split()
                if len(p) >= 2:
                    datos[p[0].rstrip(":")] = int(p[1])
        total = datos.get("MemTotal", 0) // 1024
        disp  = datos.get("MemAvailable", 0) // 1024
        swap_total = datos.get("SwapTotal", 0) // 1024
        swap_libre = datos.get("SwapFree", 0) // 1024
        swap_usado = swap_total - swap_libre
        return total, total - disp, disp, swap_total, swap_usado
    except:
        return 0, 0, 0, 0, 0

def leer_docker_stats():
    try:
        r = subprocess.run(
            ["sudo", "docker", "stats", "immich_server_new", "--no-stream",
             "--format", "{{.MemUsage}}|{{.CPUPerc}}"],
            capture_output=True, text=True, timeout=4
        )
        partes = r.stdout.strip().split("|")
        mem_mb = 0
        cpu_pct = 0.0
        if len(partes) >= 1:
            mem_str = partes[0].split("/")[0].strip()
            if "GiB" in mem_str: mem_mb = round(float(mem_str.replace("GiB","").strip()) * 1024)
            elif "MiB" in mem_str: mem_mb = round(float(mem_str.replace("MiB","").strip()))
        if len(partes) >= 2:
            cpu_pct = float(partes[1].replace("%","").strip())
        return mem_mb, cpu_pct
    except:
        return 0, 0.0

def leer_limite():
    try:
        r = subprocess.run(
            ["sudo", "docker", "inspect", "immich_server_new", "--format", "{{.HostConfig.Memory}}"],
            capture_output=True, text=True, timeout=3
        )
        val = int(r.stdout.strip())
        return "Sin límite" if val == 0 else f"{val // (1024*1024)} MB"
    except:
        return "Sin límite"

def leer_disco_io():
    try:
        with open("/proc/diskstats") as f:
            for linea in f:
                p = linea.split()
                if p[2] in ("sda", "xvda", "nvme0n1", "vda"):
                    return int(p[5]), int(p[9])
        return 0, 0
    except:
        return 0, 0

def leer_fotos_immich():
    try:
        r = subprocess.run(
            ["sudo", "docker", "exec", "immich_postgres",
             "psql", "-U", "immich", "immich", "-t", "-c",
             "SELECT COUNT(*) FROM asset;"],
            capture_output=True, text=True, timeout=4
        )
        return int(r.stdout.strip())
    except:
        return 0

def uptime_servidor():
    segundos = int(time.time() - INICIO_SERVIDOR)
    h = segundos // 3600
    m = (segundos % 3600) // 60
    s = segundos % 60
    return f"{h:02d}:{m:02d}:{s:02d}"

# ── WebSocket broadcast ───────────────────────────────────────────────────────

async def broadcast(data):
    caidos = []
    for ws in list(clients):
        try:
            await ws.send_text(json.dumps(data))
        except:
            caidos.append(ws)
    for ws in caidos:
        clients.pop(ws, None)

_prev_lectura = None
_prev_escritura = None

async def loop_metricas():
    global MAX_PSI_SESION, _prev_lectura, _prev_escritura
    while True:
        some, full = leer_psi()
        total, usada, disp, swap_total, swap_usado = leer_ram()
        container_mb, cpu_pct = leer_docker_stats()
        lectura, escritura = leer_disco_io()

        if some > MAX_PSI_SESION:
            MAX_PSI_SESION = some

        io_lect = 0
        io_escr = 0
        if _prev_lectura is not None:
            io_lect = max(0, (lectura - _prev_lectura) * 512 // 1024)
            io_escr = max(0, (escritura - _prev_escritura) * 512 // 1024)
        _prev_lectura = lectura
        _prev_escritura = escritura

        data = {
            "ts":            datetime.now().strftime("%H:%M:%S"),
            "psi_some":      some,
            "psi_full":      full,
            "psi_max":       round(MAX_PSI_SESION, 2),
            "ram_total":     total,
            "ram_usada":     usada,
            "ram_disp":      disp,
            "swap_total":    swap_total,
            "swap_usado":    swap_usado,
            "container_mb":  container_mb,
            "cpu_pct":       round(cpu_pct, 1),
            "limite":        leer_limite(),
            "fotos":         leer_fotos_immich(),
            "io_lectura_kb": io_lect,
            "io_escritura_kb": io_escr,
            "uptime":        uptime_servidor(),
            "conexiones":    len(clients),
            "usuarios":      list(clients.values()),
        }
        await broadcast(data)
        await asyncio.sleep(2)

@app.on_event("startup")
async def startup():
    asyncio.create_task(loop_metricas())

# ── Endpoints ─────────────────────────────────────────────────────────────────

@app.post("/login")
async def login(req: Request):
    body = await req.json()
    if body.get("usuario") == "admin" and body.get("password") == "psi2025":
        return JSONResponse({"ok": True, "token": SESSION_TOKEN})
    return JSONResponse({"ok": False, "error": "Credenciales incorrectas"}, status_code=401)

@app.get("/login", response_class=HTMLResponse)
async def login_page():
    with open("/home/ubuntu/dashboard-psi/login.html") as f:
        return f.read()

@app.get("/monitor", response_class=HTMLResponse)
async def dashboard():
    with open("/home/ubuntu/dashboard-psi/index.html") as f:
        return f.read()

@app.websocket("/ws")
async def ws_endpoint(websocket: WebSocket):
    await websocket.accept()
    correo = "Anónimo"
    try:
        # primer mensaje = identificación del usuario
        ident = await asyncio.wait_for(websocket.receive_text(), timeout=5)
        data = json.loads(ident)
        if data.get("tipo") == "identificacion":
            correo = data.get("correo", "Anónimo")[:60]
    except:
        pass
    clients[websocket] = correo
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        clients.pop(websocket, None)
