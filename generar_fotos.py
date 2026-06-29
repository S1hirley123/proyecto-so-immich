#!/usr/bin/env python3
"""
generar_fotos.py - Generador de fotos de prueba para indexación masiva en Immich
Proyecto 6 - Sistemas Operativos V Ciclo

Genera imágenes JPEG variadas con PIL para estresar el sistema de IA de Immich
y provocar presión de memoria medible en /proc/pressure/memory.

Uso:
  python3 generar_fotos.py              # genera 200 fotos (default)
  python3 generar_fotos.py 500          # genera 500 fotos
"""

import sys
import os
import random
import datetime
from PIL import Image, ImageDraw, ImageFont

DESTINO = "/home/shirley/proyecto-so/library/upload"
TOTAL   = int(sys.argv[1]) if len(sys.argv) > 1 else 200
ANCHO   = 1920
ALTO    = 1080

PALETA = [
    (220,  60,  60), (255, 140,   0), (255, 215,   0),
    ( 60, 179, 113), ( 30, 144, 255), (138,  43, 226),
    (255,  20, 147), ( 64, 224, 208), (255, 165,   0),
    (  0, 128, 128),
]

TEMAS = ["paisaje", "ciudad", "retrato", "naturaleza", "abstracto",
         "arquitectura", "animales", "comida", "deportes", "viaje"]

def fondo_degradado(draw, w, h, c1, c2):
    for y in range(h):
        t = y / h
        r = int(c1[0] + (c2[0] - c1[0]) * t)
        g = int(c1[1] + (c2[1] - c1[1]) * t)
        b = int(c1[2] + (c2[2] - c1[2]) * t)
        draw.line([(0, y), (w, y)], fill=(r, g, b))

def agregar_formas(draw, w, h, color):
    n = random.randint(5, 20)
    for _ in range(n):
        forma = random.choice(["ellipse", "rectangle", "line"])
        x1, y1 = random.randint(0, w), random.randint(0, h)
        x2, y2 = random.randint(0, w), random.randint(0, h)
        if x1 > x2: x1, x2 = x2, x1
        if y1 > y2: y1, y2 = y2, y1
        alpha = random.randint(80, 200)
        c = (*color[:3], alpha)
        if forma == "ellipse":
            draw.ellipse([x1, y1, x2, y2], fill=c)
        elif forma == "rectangle":
            draw.rectangle([x1, y1, x2, y2], fill=c)
        else:
            draw.line([x1, y1, x2, y2], fill=c, width=random.randint(2, 10))

def generar_imagen(idx):
    c1 = random.choice(PALETA)
    c2 = random.choice(PALETA)
    tema = random.choice(TEMAS)

    img  = Image.new("RGBA", (ANCHO, ALTO), (0, 0, 0))
    draw = ImageDraw.Draw(img)

    fondo_degradado(draw, ANCHO, ALTO, c1, c2)
    agregar_formas(draw, ANCHO, ALTO, random.choice(PALETA))

    # Texto con metadatos visibles
    ts  = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    txt = f"Foto #{idx:04d} | {tema.upper()} | {ts}"
    draw.text((40, 40),  txt, fill=(255, 255, 255))
    draw.text((40, ALTO - 60), f"Proyecto SO - Immich PSI Test | Foto {idx}/{TOTAL}",
              fill=(200, 200, 200))

    # Ruido para evitar compresión perfecta (más trabajo para IA)
    px = img.load()
    for _ in range(random.randint(500, 2000)):
        x = random.randint(0, ANCHO - 1)
        y = random.randint(0, ALTO - 1)
        px[x, y] = (random.randint(0,255), random.randint(0,255),
                    random.randint(0,255), 255)

    return img.convert("RGB"), tema

def main():
    os.makedirs(DESTINO, exist_ok=True)
    print(f"[*] Generando {TOTAL} fotos en: {DESTINO}")
    print(f"[*] Resolución: {ANCHO}x{ALTO} px")
    print(f"[*] Ejecuta monitor_psi.py en otra terminal para ver la presión\n")

    inicio = datetime.datetime.now()

    for i in range(1, TOTAL + 1):
        img, tema = generar_imagen(i)
        nombre = f"foto_{i:04d}_{tema}.jpg"
        ruta   = os.path.join(DESTINO, nombre)
        img.save(ruta, "JPEG", quality=random.randint(75, 95))

        if i % 10 == 0 or i == TOTAL:
            elapsed = (datetime.datetime.now() - inicio).seconds
            velocidad = i / elapsed if elapsed > 0 else i
            restante  = int((TOTAL - i) / velocidad) if velocidad > 0 else 0
            print(f"  [{i:>4}/{TOTAL}] {nombre}  "
                  f"| {velocidad:.1f} fotos/s "
                  f"| ~{restante}s restantes")

    elapsed = (datetime.datetime.now() - inicio).seconds
    print(f"\n[✓] {TOTAL} fotos generadas en {elapsed}s")
    print(f"[✓] Carpeta: {DESTINO}")
    print(f"[!] Abre Immich en http://localhost:2283 y ve a Administration > Jobs")
    print(f"    para lanzar el trabajo 'Library' y forzar la indexación con IA.")

if __name__ == "__main__":
    main()
