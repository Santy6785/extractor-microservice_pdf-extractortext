# Seguridad: escaneo de vulnerabilidades, SBOM y excepciones

Este documento describe cómo se escanea el Extractor, cómo leer los reportes, qué bloquea el CI y cómo gestionar excepciones con vencimiento.

## Qué se escanea

| Objeto | Herramienta | Salida |
|---|---|---|
| Imagen Docker (`extractor:ci`) | Grype | JSON, SARIF |
| Dependencias del proyecto (`uv.lock`, `pyproject.toml`) | Grype (`dir:`) | JSON, SARIF |
| SBOM de la imagen | Syft | CycloneDX JSON, SPDX JSON |
| Secretos en la imagen exportada | Gitleaks (`dir`) | JSON |
| Secretos en el historial del repositorio | Gitleaks (`git`) | JSON |

El workflow es `.github/workflows/security.yml`. Corre en cada push a `main`, en cada pull request, semanalmente (lunes 06:17 UTC) y a demanda. Los reportes se publican como artifact `security-reports-<sha>` durante 30 días. Los SARIF de la imagen y de las dependencias se suben a Code Scanning en categorías separadas; si el repositorio no tiene GitHub Advanced Security, esos pasos no bloquean.

## Política de severidad

| Severidad | Con fix disponible | Sin fix |
|---|---|---|
| Critical | **Bloquea** | **Bloquea** (salvo excepción vigente) |
| High | **Bloquea** | Reporta, no bloquea |
| Medium, Low, Negligible | Reporta | Reporta |

Los gates del workflow son `--fail-on critical` y `--fail-on high --only-fixed`, para la imagen y para las dependencias. Un hallazgo High sin fix no bloquea, pero aparece en el reporte y en Code Scanning.

## Escaneo local con Docker (Windows PowerShell)

Requisitos: Docker Desktop en ejecución, Python 3.11+ y el repositorio abierto en PowerShell. Ejecutar todos los comandos desde la raíz del repositorio para que Grype encuentre `.grype.yaml`.

### 1. Validar excepciones antes de escanear

```powershell
python scripts/security_exceptions.py --check
uv run pytest -q tests/unit/test_security_exceptions.py
```

El comando de validación falla si hay campos inválidos, IDs duplicados, fechas incorrectas, excepciones vencidas, vencimientos superiores a 90 días o diferencias entre `security/exceptions.json` y `.grype.yaml`.

Para regenerar el archivo derivado después de editar la fuente:

```powershell
python scripts/security_exceptions.py --write
python scripts/security_exceptions.py --check
```

### 2. Construir y exportar la imagen

```powershell
docker build --pull -t extractor:local .
New-Item -ItemType Directory -Force reports | Out-Null
docker save extractor:local -o reports/image.tar
```

### 3. Grype: imagen Docker y dependencias Python

Los siguientes comandos generan JSON y SARIF para ambas fuentes. Los archivos quedan en `reports/`.

```powershell
# Imagen Docker: JSON y SARIF
docker run --rm -v "${PWD}:/work" -w /work anchore/grype:v0.122.1 docker-archive:/work/reports/image.tar -o json --file /work/reports/grype-image.json
docker run --rm -v "${PWD}:/work" -w /work anchore/grype:v0.122.1 docker-archive:/work/reports/image.tar -o sarif --file /work/reports/grype-image.sarif

# Dependencias Python y archivos de lock: JSON y SARIF
docker run --rm -v "${PWD}:/work" -w /work anchore/grype:v0.122.1 dir:/work --exclude './.git/**' --exclude './reports/**' -o json --file /work/reports/grype-deps.json
docker run --rm -v "${PWD}:/work" -w /work anchore/grype:v0.122.1 dir:/work --exclude './.git/**' --exclude './reports/**' -o sarif --file /work/reports/grype-deps.sarif
```

### 4. Ejecutar los gates bloqueantes del CI

La política es Critical con o sin fix y High solo cuando hay fix disponible. Repetir los cuatro comandos; un resultado distinto de cero indica que el gate encontró vulnerabilidades que bloquean CI.

```powershell
# Imagen Docker
docker run --rm -v "${PWD}:/work" -w /work anchore/grype:v0.122.1 docker-archive:/work/reports/image.tar --fail-on critical
docker run --rm -v "${PWD}:/work" -w /work anchore/grype:v0.122.1 docker-archive:/work/reports/image.tar --fail-on high --only-fixed

# Dependencias Python
docker run --rm -v "${PWD}:/work" -w /work anchore/grype:v0.122.1 dir:/work --exclude './.git/**' --exclude './reports/**' --fail-on critical
docker run --rm -v "${PWD}:/work" -w /work anchore/grype:v0.122.1 dir:/work --exclude './.git/**' --exclude './reports/**' --fail-on high --only-fixed
```

### 5. SBOM con Syft

```powershell
docker run --rm -v "${PWD}:/work" -w /work anchore/syft:v1.57.2 docker-archive:/work/reports/image.tar -o cyclonedx-json=/work/reports/sbom.cdx.json -o spdx-json=/work/reports/sbom.spdx.json
```

### 6. Gitleaks: imagen y repositorio

```powershell
# Exportar el filesystem de la imagen a reports/rootfs
$containerId = docker create extractor:local
New-Item -ItemType Directory -Force reports/rootfs | Out-Null
docker export $containerId -o reports/image-rootfs.tar
docker rm $containerId
tar -xf reports/image-rootfs.tar -C reports/rootfs

# Secretos en la imagen
docker run --rm -v "${PWD}/reports/rootfs:/src:ro" -v "${PWD}/reports:/out" zricethezav/gitleaks:v8.30.1 dir /src --redact --exit-code 1 -f json -r /out/gitleaks-image.json

# Secretos en el historial Git (requiere el historial local completo)
docker run --rm -v "${PWD}:/repo" zricethezav/gitleaks:v8.30.1 git /repo --redact --exit-code 1 -f json -r /repo/reports/gitleaks-repo.json
```

### 7. Limpiar archivos temporales (opcional)

```powershell
Remove-Item reports/image.tar, reports/image-rootfs.tar -ErrorAction SilentlyContinue
```

## Cómo leer un reporte

Cada hallazgo de Grype tiene:

- **`vulnerability.id`**: CVE o GHSA. Buscarlo en la base de la fuente indicada.
- **`vulnerability.severity`**: Critical, High, Medium, Low o Negligible.
- **`vulnerability.fix.state`**: `fixed` (hay versión que lo corrige, ver `fix.versions`), `not-fixed`, `wont-fix` o `unknown`.
- **`artifact.name` y `artifact.version`**: paquete afectado. `artifact.locations` indica dónde está (en la imagen o en `uv.lock`).

Priorizar: primero Critical, luego High con fix. Un hallazgo `unknown` no se trata como "sin fix": hay que verificarlo.

## Remediación

1. **Imagen base:** actualizar el tag de `python:3.11-slim-bookworm` y, para reproducibilidad, fijar su digest (ver comentario en el `Dockerfile`).
2. **Dependencias Python:** actualizar solo el paquete afectado, sin tocar el resto:
   ```powershell
   uv lock --upgrade-package <paquete>
   uv run pytest -q
   ```
   Después, reconstruir la imagen y volver a escanear.
3. **Herramientas del workflow:** las versiones de Grype, Syft, Gitleaks y de las acciones están fijadas. Actualizarlas en un PR aparte, con el escaneo en verde.
4. Si no hay fix y el riesgo es aceptable, usar una excepción (siguiente sección).

## Excepciones con vencimiento

Las excepciones viven en `security/exceptions.json`. `.grype.yaml` se genera desde ese archivo y no se edita a mano.

Cada entrada requiere:

```json
{
  "id": "EXC-001",
  "vulnerability": "CVE-2025-0000",
  "package": { "name": "paquete", "version": "1.2.3" },
  "justification": "Por qué el riesgo es aceptable y qué compensa la exposición",
  "owner": "responsable del servicio",
  "created": "2026-12-01",
  "expires": "2026-12-31"
}
```

Reglas:

- `expires` máximo 90 días después de `created`.
- Al vencer, `--check` falla en el CI y la excepción deja de aplicarse. Obliga a remediar o a renovar la excepción con una justificación nueva.
- Las excepciones se aprueban en el PR que las introduce. Justificar siempre con el motivo técnico.

Comandos:

```powershell
python scripts/security_exceptions.py --write   # regenera .grype.yaml
python scripts/security_exceptions.py --check   # lo que corre el CI
```

## Línea base

Resultados del escaneo local de la imagen `extractor:ci` **antes** de aplicar la remediación (base `python:3.11-slim-bookworm`, Grype sobre la imagen):

| Hallazgo | Paquete | Versión actual | Corrección | Severidad | Estado |
|---|---|---|---|---|---|
| GHSA-58pv-8j8x-9vj2 | jaraco.context | 5.3.0 | 6.1.0 | High | Corregido en Dockerfile |
| GHSA-8rrh-rw8j-w5fx | wheel | 0.45.1 | 0.46.2 | High | Corregido en Dockerfile |
| 3 GHSA (pip) | pip | 24.0 | 26.2.0 | Medium | Corregido en Dockerfile |
| GHSA-h35f-9h28-mq5c | setuptools | 79.0.1 | 84.1.0 | Medium | Corregido en Dockerfile |
| CVE-2025-6020 | libpam-modules, libpam-modules-bin, libpam-runtime, libpam0g (1.5.2-6+deb12u2) | 1.5.2-6+deb12u2 | 1.5.2-6+deb12u3 | High | Corregido en Dockerfile (`apt-get upgrade`) |
| CVE-2026-5450 | libc6, libc-bin (2.36-9+deb12u14) | 2.36-9+deb12u14 | Sin parche en Debian 12 | Critical | Excepción `EXC-001`/`EXC-002` (vence 2027-02-26) |
| CVE-2025-7458 | libsqlite3-0 (3.40.1-2+deb12u2) | 3.40.1-2+deb12u2 | Sin parche en Debian 12 | Critical | Excepción `EXC-003` (vence 2027-02-26) |

Resultados post-remediación (verificados localmente sobre `extractor:local`, reconstruida desde `b4c9a2a`):

| Gate | Comando | Resultado |
|---|---|---|
| 1. Imagen, bloqueo por Critical | Grype `--fail-on critical -c .grype.yaml` | `EXIT=0`. 0 Critical activas; las 3 entradas de CVE-2026-5450 (`libc6`, `libc-bin`) y CVE-2025-7458 (`libsqlite3-0`) están exceptuadas hasta 2027-02-26 |
| 2. Imagen, bloqueo por High con fix | Grype `--only-fixed --fail-on high -c .grype.yaml` | `EXIT=0`. 0 Critical/High con fix disponible. Quedan 14 hallazgos Medium/Low/Negligible sobre el binario `python 3.11.18`; su fix requiere migrar a Python 3.12 o 3.13 |
| 3. Dependencias Python | Grype sobre `uv.lock` `--fail-on high -c .grype.yaml` | `EXIT=0`. Sin hallazgos en `uv.lock` |
| SBOM | Syft `cyclonedx-json` | Generado correctamente (2,13 MB) |
| Secretos | Gitleaks sobre 53 commits | Sin leaks |

Notas:

- Los pins de `pip`, `setuptools`, `wheel` y `jaraco.context` del Dockerfile fueron aceptados por el build de la imagen.
- El owner de las excepciones es Lautaro Bardaro (commit `99114cd`).
- Los 14 hallazgos Medium/Low/Negligible sobre Python quedan fuera del gate. Se resuelven con la migración de rama de Python, que está fuera de este cambio.
- Las excepciones se revisan antes del 2027-02-26, o antes si Debian publica parche para libc o sqlite.

## Control de secretos

- La imagen no recibe secretos en build: no hay `ARG` ni `ENV` con credenciales. `INTERNAL_TOKEN`, `CONSUL_HTTP_TOKEN` y `REDIS_URL` llegan solo en runtime.
- `.dockerignore` excluye `.env`, `.env.*` (salvo `.env.example`), claves y certificados.
- Los escaneos usan `--redact` para que los valores detectados no aparezcan en los logs.
- El contenedor corre como usuario no root (UID 10001), con `cap_drop: ALL`, `cap_add: NET_BIND_SERVICE` (puerto 80) y `no-new-privileges`.

## Limitaciones conocidas

- La línea base de hallazgos está en la sección [Línea base](#línea-base); los totales finales quedan pendientes hasta el escaneo posterior a la remediación.
- El Dockerfile fija la base por distribución, no por digest, hasta que se complete el paso indicado en el archivo.
