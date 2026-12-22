# Sistema Check (MVP v1.0)

Aplicación web local para el registro y la consulta de asistencias laborales, desarrollada con **Arquitectura Hexagonal estricta** en Python/Flask y persistencia local en SQLite.

## Qué hace el MVP (y qué queda fuera)

### Incluido en v1.0-MVP
- **Autenticación y sesión segura:** inicio y cierre de sesión con contraseñas salteadas (`scrypt` vía Werkzeug), cookies `HttpOnly` y `SameSite=Lax`, CSRF previo a sesión (`secrets` + `hmac.compare_digest`), protección contra open redirects y revalidación en caliente de usuario activo (`fail-closed` con HTTP `503`).
- **Jerarquía y RBAC dinámico:** el rol de supervisor no se guarda en una columna (`is_admin` / `usr_role`), sino que se deriva de `Empleados.boss_id`. Nadie gestiona ni aprueba sus propias solicitudes.
- **Marcajes inmutables (`append-only`):** registro de `entrada` y `salida` con sellado UTC en servidor, agrupación laboral en `America/Mexico_City`, antirrebote de **60 s** por rechazo (sin insertar duplicados) y triggers SQLite `BEFORE UPDATE` / `BEFORE DELETE`.
- **Solicitudes de corrección y olvidos:** flujo de solicitud, aprobación y rechazo en cola FIFO con proyección combinada en lectura (sin ejecutar `UPDATE` ni `DELETE` sobre `Marcajes`). Sin reintentos tras `refused`.
- **Gestión de equipo y alta de cuentas:** tablero de reportes directos (`Asistencia empleados`), marcaje por supervisor, alta de cuenta (`Create_acc`) para empleados activos sin usuario y dashboards quincenales (`Mi dashboard` y `Dashboard empleados`).
- **Auditoría inmutable (`Factos`):** bitácora `append-only` protegida por triggers SQLite con catálogo fijo `Acciones` (IDs `1–11`), incluido `Request_cont` (*Contacto TI*).

### Fuera del alcance del MVP
Turnos versionados, registro/deducción de comidas, almacenamiento de duplicados como `"ignorado"`, `Change_pwd`, `Data_export` (ID `10` sembrado sin UI), envío real por SMTP, ratificación del empleado, `EXCEPTION_PENDING` (>14 h), cálculo de horas extra y tope semanal LFT de 40 h, permisos/vacaciones/incapacidades IMSS, lectores físicos/biometría, LDAP/AD, nómina/ERP, concurrencia avanzada (`WAL` / `BEGIN IMMEDIATE` / *Unit of Work*), migración a SQL Server Ledger, NOM-151, NOM-037 y despliegue productivo.

---

## Stack y requisitos locales

El proyecto no utiliza Node.js, npm, bundlers, frameworks JS/CSS ni CDNs externos.

- **Lenguaje:** Python `3.14.7` (entorno virtual local `env/`).
- **Dependencias directas (`requirements.txt`):**
  - `Flask==3.1.3`
  - `Flask-SQLAlchemy==3.1.1`
  - `SQLAlchemy==2.1.10`
  - `Werkzeug==3.1.9`
  - `tzdata==2026.6` *(necesaria en Windows para `zoneinfo` / `America/Mexico_City`)*
  - `pytest==9.2.0`
- **Dependencias transitivas fijadas:** `blinker==1.9.0`, `click==8.5.1`, `colorama==0.4.6`, `iniconfig==2.3.1`, `itsdangerous==2.2.0`, `Jinja2==3.1.6`, `MarkupSafe==3.0.4`, `packaging==26.4`, `pluggy==1.7.0`, `Pygments==2.21.0`, `typing_extensions==4.16.0`.

---

## Arranque rápido (Windows / PowerShell)

Desde la raíz del proyecto (`Plantilla flask/`):

```powershell
# 1. Crear entorno virtual (si aún no existe) e instalar dependencias
py -3.14 -m venv env
.\env\Scripts\python.exe -m pip install -r requirements.txt

# 2. (Opcional) Sobrescribir la contraseña de usuarios ficticios de desarrollo
$env:CHECK_DEV_SEED_PASSWORD = "TuPasswordDev2026!"

# 3. Ejecutar servidor local en [http://127.0.0.1:4000](http://127.0.0.1:4000)
.\env\Scripts\python.exe app.py
```

`app.py` delega la creación de la aplicación a `src.bootstrap.create_app()`, que por defecto usa `DevelopmentConfig`, crea `instance/database.db` con `PRAGMA foreign_keys = ON`, instala los triggers de `Factos` y `Marcajes` y ejecuta los seeds idempotentes.

> **Advertencia:** el servidor integrado de Flask es exclusivo para desarrollo local. Fuera de `DEBUG`/`TESTING`, `create_app()` exige una variable de entorno `SECRET_KEY` real y falla explícitamente si falta o coincide con las claves inseguras (`dev-check-change-me`, `test-secret-key`).

### Verificación técnica y pruebas

```powershell
# Compilación de sintaxis sin errores
.\env\Scripts\python.exe -m compileall -q app.py src tests

# Suite completa (unitarias + integración + pureza AST)
.\env\Scripts\python.exe -m pytest -q

# Solo verificación AST de pureza hexagonal y ausencia de SMTP
.\env\Scripts\python.exe -m pytest tests/unit/test_pureza_c5.py -q
```

**Resultado de referencia (`v1.0-MVP`, 2026-12-22):**
- `compileall`: `exit=0`
- `pytest -q`: `303 passed in 58.22s` (con 4 `RuntimeWarning` esperados emitidos por `src/bootstrap.py` al probar configuraciones `DEBUG=True` sin `SECRET_KEY` real)
- Pureza AST (`src/domain/`, `src/application/`, `tests/unit/`): `0` imports prohibidos (`flask`, `flask_sqlalchemy`, `sqlalchemy`, `sqlite3`, `werkzeug`).

---

## Credenciales y jerarquía del seed de desarrollo

El seed de datos ficticios solo se ejecuta cuando `SEED_DEV_ENABLED = True` (únicamente en `DevelopmentConfig`). En `TestingConfig` y `Config` base permanece desactivado y solo se carga el catálogo `Acciones` (`1–11`).

- **Variable de entorno:** `CHECK_DEV_SEED_PASSWORD`
- **Valor por defecto en desarrollo:** `CheckDev2026!` *(uso exclusivamente local; si queda vacía o solo con espacios, `create_app()` lanza `ValueError` de forma explícita).*

| `emp_num` | Nombre | Puesto | Región | `is_active` | `boss_id` | Usuario (`usr_name`) | Rol derivado |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `E001` | Laura Mendoza | Directora de Operaciones | `MX` | Activo (`True`) | `None` (raíz) | `laura.mendoza` | Supervisora de `E002` y `E005` (sin jefe para solicitar correcciones) |
| `E002` | Carlos Rivera | Gerente de Asistencia | `MX` | Activo (`True`) | `E001` | `carlos.rivera` | Supervisor de `E003` y `E004` / empleado ante `E001` |
| `E003` | Ana López | Analista | `MX` | Activo (`True`) | `E002` | `ana.lopez` | Empleada regular |
| `E004` | Diego Torres | Analista | `MX` | Activo (`True`) | `E002` | *(Sin cuenta)* | Listo para probar el alta `Create_acc` |
| `E005` | Sofía Vega | Ex-analista | `MX` | Inactivo (`False`) | `E001` | *(Sin cuenta)* | Bloqueada para marcaje y creación de cuenta |

---

## Configuración y variables de entorno

Definidas en `src/config/settings.py`:

| Clase | `DEBUG` | `TESTING` | Base de datos | `SEED_CATALOGO_ENABLED` | `SEED_DEV_ENABLED` | Política `SECRET_KEY` / cookie |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `Config` | `False` | `False` | `sqlite:///database.db` (`instance/database.db`) | `True` | `False` | `SECRET_KEY` obligatoria por entorno; `HttpOnly=True`, `SameSite="Lax"`, `SESSION_COOKIE_SECURE` desde env (default `False`) |
| `DevelopmentConfig` | `True` | `False` | `sqlite:///database.db` (`instance/database.db`) | `True` | `True` | Clave temporal local con `RuntimeWarning` si falta `SECRET_KEY`; usa `CHECK_DEV_SEED_PASSWORD` |
| `TestingConfig` | `False` | `True` | `sqlite:///:memory:` | `True` | `False` | `DEFAULT_TEST_SECRET_KEY` fija; `SESSION_COOKIE_SECURE=False` |

**Variables de entorno reconocidas:**
- `SECRET_KEY`: obligatoria fuera de `DEBUG`/`TESTING`.
- `SESSION_COOKIE_SECURE`: booleano textual (`true`/`false`/`1`/`0`/`yes`/`no`/`on`/`off`). Valor inválido falla al iniciar.
- `CHECK_DEV_SEED_PASSWORD`: contraseña de las cuentas ficticias de desarrollo (default `CheckDev2026!`).

**Constantes provisionales de jornada (centralizadas en `src/config/settings.py`):**
- `TIMEZONE = "America/Mexico_City"`
- `HORA_ENTRADA_BASE = time(9, 0)`
- `TOLERANCIA_MINUTOS = 15`
- `DIAS_HABILES = (0, 1, 2, 3, 4)` *(lunes a viernes)*
- `CORTES_QUINCENALES = ((1, 15), (16, None))` *(1–15 y 16–último día del mes)*
- `DEBOUNCE_SEGUNDOS = 60`

---

## Mapa del repositorio

```text
Plantilla flask/
├── app.py                          # Punto de entrada local (puerto 4000)
├── pytest.ini                      # pythonpath = . y testpaths = tests
├── requirements.txt                # Dependencias fijadas
├── .gitignore
├── README.md                       # Esta guía
├── src/
│   ├── bootstrap.py                # Factoría create_app() y raíz de composición
│   ├── config/settings.py          # Config, DevelopmentConfig, TestingConfig
│   ├── domain/                     # Entidades, normalizadores y reglas puras
│   ├── application/
│   │   ├── exceptions.py           # Excepciones de negocio y persistencia
│   │   ├── ports/                  # Interfaces ABC (identidad, auditoría, marcajes, solicitudes, seguridad)
│   │   └── use_cases/              # Casos de uso puros y proyección combinada
│   └── adapters/
│       ├── inbound/web/            # Blueprints web y web_equipo, CSRF y RBAC HTTP
│       └── outbound/
│           ├── persistence/        # ORM SQLAlchemy, UTCDateTime, triggers, repositorios y seed
│           └── security/           # HasherWerkzeug (scrypt)
├── templates/                      # 12 plantillas Jinja2 server-side (autoescape activo)
├── static/
│   ├── css/                        # tokens.css, base.css, layout.css, components.css
│   ├── img/logo-check.svg
│   └── js/app.js                   # JS vanilla ligero (menú móvil, Escape, anti-doble-clic)
└── tests/
    ├── unit/                       # Pruebas puras en memoria + test_pureza_c5.py
    └── integration/                # Esquema SQLite, triggers, FKs, seguridad HTTP y flujos E2E
```

*(El snapshot `v1.0-MVP` contiene 89 archivos con contenido y 11 archivos `__init__.py` vacíos de 0 bytes.)*

---

## Flujos principales por rol

- **Anónimo:** puede acceder a `/login` y registrar avisos en `/contacto-ti` (guardados en `Factos` con acción `9` `Request_cont`, sin envío SMTP real). No se renderiza el menú lateral `<aside>`.
- **Empleado regular:**
  - *Inicio* (`/`): consulta el estado del día y registra su `entrada` / `salida` (`POST /marcajes`).
  - *Asistencias* (`/asistencias`): historial proyectado por año/mes/quincena y acceso a solicitar corrección u olvido.
  - *Mis solicitudes* (`/solicitudes`): seguimiento con filtros por estado y fechas de creación.
  - *Mi dashboard* (`/dashboard`): indicadores, barras de proporción `<meter>` y detalle dividido en cortes quincenales.
- **Supervisor (cualquier empleado con reportes directos en `Empleados.boss_id`):** conserva todos los flujos de empleado y además ve:
  - *Solicitudes del equipo* (`/solicitudes#cola-equipo`): cola FIFO de pendientes para aprobar o rechazar + historial decidido.
  - *Asistencia empleados* (`/equipo`): lista de reportes directos, marcaje en nombre de un reporte activo, historial individual (`/equipo/<emp_num>/asistencias`) y alta de cuenta (`/equipo/<emp_num>/cuenta/nueva`).
  - *Dashboard empleados* (`/equipo/dashboard`): agregado de reportes directos o vista filtrada por `?emp_num=`.
