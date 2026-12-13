# Venta Safari - Sistema Gastronómico Parque Safari 🦁🍴

Sistema web modular para la gestión gastronómica, control de cajas, comandas en tiempo real, asignación de personal y auditoría de locales en Parque Safari. Desarrollado en **Python & Django**.

---

## 🚀 Requisitos Previos

- **Python 3.10 o superior** instalado (verificar con `python --version`).
- `pip` (gestor de paquetes de Python).

---

## ⚡ Inicio Rápido en 1 Clic (Windows - Cualquier PC)

Si acabas de clonar el repositorio desde GitHub en Windows (`git clone ...`), no necesitas configurar nada manualmente:

1. **(Opcional) Crea el ícono en tu Escritorio:** haz doble clic en [scripts/crear_acceso_directo.bat](scripts/crear_acceso_directo.bat) para generar el acceso directo **Safari Pilar**.
2. **Enciende todo el sistema:** haz doble clic en [scripts/iniciar_safari_pilar.bat](scripts/iniciar_safari_pilar.bat) (o en el acceso directo del Escritorio).

El iniciador automático detecta Python, crea `venv\` e instala dependencias si faltan, genera `.env` local seguro si no existe, aplica migraciones, carga los datos iniciales (`poblar_safari`) cuando la base está vacía, levanta el servidor en `0.0.0.0:8000` y abre `http://127.0.0.1:8000/` en tu navegador.

> **Nota sobre Python en Windows:** Se recomienda **Python 3.10–3.14** (por ejemplo `winget install Python.Python.3.14`). Si tu equipo usa una versión experimental muy nueva (como Python 3.15 sin compilador/wheels para `cryptography`), instala Python 3.14 y borra `venv\` antes de volver a abrir el iniciador.

---

## 🛠️ Guía Manual de Instalación y Ejecución

Si prefieres ejecutar paso a paso desde consola (Windows, Linux o macOS):

### 1. Abrir una terminal en la carpeta del proyecto
Abre la consola (CMD, PowerShell o Terminal de VS Code) dentro de la carpeta raíz del proyecto.

### 2. (Recomendado) Crear y activar un entorno virtual

- En **Windows (PowerShell)**:
  ```powershell
  python -m venv venv
  .\venv\Scripts\Activate.ps1
  ```
  *(Si PowerShell bloquea scripts, ejecuta una vez: `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass`)*

- En **Windows (CMD)**:
  ```cmd
  python -m venv venv
  venv\Scripts\activate.bat
  ```

- En **Linux / macOS**:
  ```bash
  python3 -m venv venv
  source venv/bin/activate
  ```

### 3. Instalar las dependencias
Ejecuta el siguiente comando para instalar Django y las librerías necesarias:
```bash
pip install -r requirements.txt
```

### 4. Base de Datos e Inicialización Automática
Por seguridad, `.gitignore` excluye `.env` y `db.sqlite3` del repositorio. Al clonar el proyecto desde GitHub por primera vez (si usas el método manual), ejecuta:
```bash
python manage.py migrate
python manage.py poblar_safari
```
*(Si usas `scripts\iniciar_safari_pilar.bat`, ambos pasos se ejecutan automáticamente).*

### 5. Iniciar el Servidor de Desarrollo
Inicia el servidor local de Django:
```bash
python manage.py runserver
```

¡Listo! Abre tu navegador web en:
👉 **http://127.0.0.1:8000/**

---

## 👥 Cuentas de Acceso Demo Preconfiguradas

Todos los usuarios tienen la misma contraseña predeterminada: `safari123`

| Rol | Usuario | Contraseña | Punto de Venta Asignado |
| :--- | :--- | :--- | :--- |
| **Administrador General** | `rgomez` | `safari123` | Supervisión Global de Todos los Locales |
| **Administrador General** | `admin_safari` | `safari123` | Supervisión Global de Todos los Locales |
| **Cajero / Vendedor** | `cvalenzuela` | `safari123` | Restaurante Central Safari (ID 1) |
| **Cajero / Vendedor** | `dsilva` | `safari123` | Cafetería & Pastelería La Selva (ID 2) |
| **Cajero / Vendedor** | `csoto` | `safari123` | Barra Rápida & Kiosco Oasis (ID 3) |
| **Mesero** | `mmorales` | `safari123` | Restaurante Central Safari (ID 1) |
| **Mesero** | `eparedes` | `safari123` | Cafetería & Pastelería La Selva (ID 2) |
| **Mesero** | `rfuentes` | `safari123` | Barra Rápida & Kiosco Oasis (ID 3) |

---

## 📁 Estructura del Proyecto

```text
├── Venta_safari/             # Configuración central (settings, urls, asgi, wsgi)
├── ventas/                   # Aplicación principal
│   ├── management/commands/  # Comando administrativo `poblar_safari`
│   ├── migrations/           # Migraciones de base de datos
│   ├── templates/ventas/     # Plantillas HTML por zona operativa
│   ├── test_suites/          # Suite modular de pruebas automatizadas
│   ├── models.py             # Modelos de datos (PuntoVenta, Jornada, Caja, Ticket, etc.)
│   ├── views.py              # Vistas y controladores de lógica de negocio
│   └── urls.py               # Enrutamiento de URLs
├── scripts/                  # Iniciador portable 1-clic, acceso directo y diagnósticos
├── static/                   # Recursos estáticos por zona (`css/`, `js/`, `img/`)
├── manage.py                 # Gestor de comandos de Django
├── requirements.txt          # Lista de dependencias de Python
├── AI_CONTEXT.md             # Memoria técnica y documentación de arquitectura
└── README.md                 # Esta guía de uso e importación
```

---

## 🧪 Ejecutar Pruebas Automatizadas

Ejecuta la suite oficial completa con:
```bash
py manage.py test ventas
```
*(Todas las pruebas deben aprobar con resultado `OK`)*.
